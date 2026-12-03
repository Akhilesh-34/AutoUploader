import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from app.dashboard import run_app

if __name__ == "__main__":
    run_app()
