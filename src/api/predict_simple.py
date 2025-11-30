from __future__ import annotations
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pathlib import Path
import joblib
import pandas as pd
from pandas.tseries.offsets import BDay
from sqlalchemy import create_engine, text
import os
from typing import Dict, Any
from src.config.logging_config import logger
from datetime import date as _date, datetime as _datetime

app = FastAPI(title="TCS Forecast")

# config: feature columns must match training
FEATURE_COLS = [
    "return_lag1","return_lag2","return_lag3","return_lag4","return_lag5",
    "sma_7","sma_21","mom_7","vol_14","volume"
]

SHORT_MODEL_PATH = Path("models/short_model.pkl")
LONG_MODEL_PATH  = Path("models/long_model.pkl")
DB_URL = os.getenv("DATABASE_URL")

# ---------- helpers ----------

def fmt_pct(x: float) -> float:
    """Return percentage (float) with 3 decimals, e.g. 0.0123 -> 1.23"""
    try:
        return round(float(x) * 100.0, 3)
    except Exception:
        return None


def _mask_url(u: str) -> str:
    if not u:
        return "<EMPTY>"
    # simple mask: hide password between : and @
    try:
        before, after = u.split("@", 1)
        if ":" in before:
            userpart = before.split(":", 1)[0]
            return f"{userpart}:****@{after}"
    except Exception:
        pass
    # fallback: show prefix + length
    return f"{u[:40]}... (len={len(u)})"

def get_engine():
    DB = os.getenv("DATABASE_URL")
    logger.info("predict_simple.get_engine: reading DATABASE_URL (masked)=%s", _mask_url(DB))
    if not DB:
        # explicit, helpful error for debugging and user
        raise RuntimeError("DATABASE_URL environment variable not set for API process. See README for how to export .env or set env var.")

    try:
        engine = create_engine(DB)
        return engine
    except ArgumentError as e:
        # log the full repr to help debugging (but avoid dumping secret unmasked in normal logs)
        logger.error("SQLAlchemy ArgumentError while parsing DATABASE_URL. repr(DB)=%s", repr(DB))
        # surface a clearer RuntimeError to API handlers
        raise RuntimeError("Invalid DATABASE_URL: SQLAlchemy could not parse it. Check value printed in logs (masked).") from e
    
def load_model(path: Path):
    if not path.exists():
        return None
    try:
        return joblib.load(path)
    except Exception as e:
        raise RuntimeError(f"Failed to load model {path}: {e}")

def get_last_feature_row(table: str, required_cols: list):
    """
    Fetch the last row (by date ascending) from `table` that has non-null
    values for all required_cols. Returns (row_series, last_date, last_close)
    Where last_close comes from features_daily.close fallback.
    """
    engine = get_engine()
    # first try to get last row from dataset table that has the feature cols
    feature_cols_sql = ", ".join(required_cols + ["date"])
    sql = f"""
    SELECT {feature_cols_sql}
    FROM {table}
    WHERE {" AND ".join([f"{c} IS NOT NULL" for c in required_cols])}
    ORDER BY date DESC
    LIMIT 1
    """
    with engine.connect() as conn:
        df = pd.read_sql(text(sql), conn)
        # last close (try features_daily)
        close_q = "SELECT close FROM features_daily ORDER BY date DESC LIMIT 1"
        try:
            last_close = conn.execute(text(close_q)).scalar()
        except Exception:
            last_close = None

    if df.empty:
        return None, None, last_close
    row = df.iloc[0]
    last_date = pd.to_datetime(row["date"]).date()
    return row, last_date, last_close

def predict_from_row(model, row_series, feature_cols):
    X = pd.DataFrame([row_series[feature_cols].astype(float).values], columns=feature_cols)
    pred = model.predict(X)[0]
    return float(pred)

# ---------- endpoints ----------
@app.post("/predict/short")
def predict_short() -> Dict[str, Any]:
    """
    Predict next-day return (y_day1) and estimated next-day close.
    Returns JSON with: horizon, today_date, predict_date, pred_return, est_next_close.
    """
    model = load_model(SHORT_MODEL_PATH)
    if model is None:
        raise HTTPException(status_code=404, detail="Short model not found")

    row, last_date, last_close = get_last_feature_row("dataset_short", FEATURE_COLS)
    if row is None:
        raise HTTPException(status_code=404, detail="No valid feature row found in dataset_short")

    # predict return
    try:
        pred_return = predict_from_row(model, row, FEATURE_COLS)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Prediction error: {e}")

 # compute predicted close (if last_close present)
    est_next_close = None
    pct_return = None
    if last_close is not None:
        est_next_close = float(last_close * (1.0 + pred_return))
        # percent return relative to last_close
        pct_return = fmt_pct(pred_return)

    # compute predict date:
    # Option A: predict next business day after the last feature date (unchanged, reproducible)
    last_ts = pd.Timestamp(last_date)
    predict_ts_from_feature = (last_ts + BDay(1)).date()

    # System date (real today) and next business day from system date (for friendly display)
    system_date = _date.today()
    system_next_bd = (pd.Timestamp(system_date) + BDay(1)).date()

    # Build response: include both feature_date (used by model) and system_date (today)
    note = None
    if system_date != last_date:
        note = (
            f"Model used feature row dated {last_date}. System date is {system_date}. "
            "Feature may be stale — run data refresh if you need prediction from most recent market data."
        )

    return {
        "horizon": "short",
        "system_date": str(system_date),               # real-time system date
        "feature_date": str(last_date),                # date of feature row used for prediction
        "predict_date_from_feature": str(predict_ts_from_feature),  # date used for prediction
        "predict_date_from_system": str(system_next_bd),           # user-friendly next bd from system date
        "pred_return": float(pred_return),             # fractional return (e.g. 0.0023)
        "pct_return": pct_return,                      # percent (e.g. 0.23)
        "today_rate": float(last_close) if last_close is not None else None,
        "est_next_close": est_next_close,
        "note": note,
    }

@app.post("/predict/long")
def predict_long() -> Dict[str, Any]:
    """
    Predict long-term return (y_63) and estimated close after ~63 business days.
    """
    model = load_model(LONG_MODEL_PATH)
    if model is None:
        logger.error("Long model not found when calling /predict/long")
        raise HTTPException(status_code=404, detail="Long model not found")

    row, last_date, last_close = get_last_feature_row("dataset_long", FEATURE_COLS)
    if row is None:
        logger.warning("No feature row in dataset_long for /predict/long")
        raise HTTPException(status_code=404, detail="No valid feature row found in dataset_long")

    try:
        pred_return = predict_from_row(model, row, FEATURE_COLS)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Prediction error: {e}")

    # compute predicted close & percent
    est_future_close = None
    pct_return = None
    if last_close is not None:
        est_future_close = float(last_close * (1.0 + pred_return))
        pct_return = fmt_pct(pred_return)

    # predict date from feature (63 business days ahead)
    last_ts = pd.Timestamp(last_date)
    predict_ts_from_feature = (last_ts + BDay(63)).date()

    # system date and system + 63bd for display
    system_date = _date.today()
    system_future_bd = (pd.Timestamp(system_date) + BDay(63)).date()

    note = None
    if system_date != last_date:
        note = (
            f"Model used feature row dated {last_date}. System date is {system_date}. "
            "Feature may be stale — run data refresh if you need prediction from most recent market data."
        )

    return {
        "horizon": "long",
        "system_date": str(system_date),
        "feature_date": str(last_date),
        "predict_date_from_feature_63bd": str(predict_ts_from_feature),
        "predict_date_from_system_63bd": str(system_future_bd),
        "pred_return_63": float(pred_return),
        "pct_return_63": pct_return,
        "today_rate": float(last_close) if last_close is not None else None,
        "est_close_63bd": est_future_close,
        "note": note,
    }

# Convenience GET wrappers for demo (browser)
@app.get("/predict/short")
def predict_short_get():
    try:
        return JSONResponse(content=predict_short())
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/predict/long")
def predict_long_get():
    try:
        return JSONResponse(content=predict_long())
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/health")
def health():
    return {"status": "ok"}
