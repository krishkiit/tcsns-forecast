import os
import logging

# Create logs folder
LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)

LOG_FILE = os.path.join(LOG_DIR, "tcs-stock.log")

# Configure global logging once
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[
        logging.StreamHandler(), 
        logging.FileHandler(LOG_FILE, mode="a") 
    ]
)

# Provide a logger to be imported everywhere
logger = logging.getLogger("tcsns")
