"""Start the local API and the run worker (needs: pip install fastapi uvicorn). Bound to 127.0.0.1 only.

  .\\.venv\\Scripts\\python.exe scripts\\run_api.py        then open http://127.0.0.1:8000/   (the UI; API docs at /docs)
Uses BT_DATA_ROOT from .env; the run registry file is registry.sqlite next to the data folder (or BT_REGISTRY_PATH).
Finished runs are stored as results\\run_<id>.json next to the data folder (or BT_RESULTS_DIR). Reads reference\\spot_NIFTY.csv,
reference\\cost_rates.csv and instrument_problems.csv from the current folder (override with BT_SPOT_PATH, BT_RATES_PATH,
BT_PROBLEMS_PATH). Run it from the repo folder. --no-worker starts the API only.
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
import uvicorn  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from bt_api.app import create_app  # noqa: E402
from bt_api.worker import STRATEGIES  # noqa: E402

if __name__ == "__main__":
    load_dotenv()
    app = create_app(known_strategies=STRATEGIES, start_worker="--no-worker" not in sys.argv, ui_dist=REPO / "ui" / "dist")
    uvicorn.run(app, host="127.0.0.1", port=8000)
