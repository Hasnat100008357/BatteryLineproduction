from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent / "app"
sys.path.insert(0, str(APP_DIR))

from app.prod import *

if __name__ == "__main__":
    import random

    random.seed(42)
    ProductionLine().run(target_shipped=5)
