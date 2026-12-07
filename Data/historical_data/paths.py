import os

_HIST_DIR = os.path.dirname(os.path.abspath(__file__))
HISTORICAL_DATA_PATH = os.path.join(_HIST_DIR, "data", "daily")
HISTORICAL_INTRADAY_DATA_PATH = os.path.join(_HIST_DIR, "data", "intraday")
