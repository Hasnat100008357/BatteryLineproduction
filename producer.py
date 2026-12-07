from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent / "app"
sys.path.insert(0, str(APP_DIR))

from app.producer import main

if __name__ == "__main__":
    main()
