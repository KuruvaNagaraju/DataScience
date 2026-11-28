"""Central configuration (env-overridable, no secrets in code)."""
import logging
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = Path(os.environ.get("SC_DATA_PATH", ROOT / "data" / "supply_chain_mock_data.xlsx"))
LLM_MODEL = os.environ.get("AGENT_LLM_MODEL", "claude-sonnet-5-5")
USE_LLM = os.environ.get("AGENT_USE_LLM", "0") == "1"  # opt-in; offline by default
MIN_ROUTE_SCORE = 0.5       # below this BM25 score nothing is considered a match
LOW_SAMPLE_POS = 3          # warn if fewer POs than this feed a calculation

logging.basicConfig(level=os.environ.get("AGENT_LOG", "WARNING"),
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("agent")
