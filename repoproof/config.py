"""Settings and hard limits. Secrets come from environment variables only."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_REPO = ROOT / "sample_repo"

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
DB_PATH = os.getenv("DB_PATH", str(ROOT / "repoproof.db"))

MAX_FILES = 60
MAX_FILE_BYTES = 50_000
MAX_README_CHARS = 12_000
MAX_CLAIMS = 10
MAX_GUARD_RETRIES = 2   # extra verifier attempts after a rejected quote
MAX_SEARCH_ROUNDS = 2   # retrieval passes before "not found" is accepted
MAX_ACTIVE_RUNS = 3
EVIDENCE_CHARS = 6_000  # keeps one verifier call well inside an 8K tokens/minute limit
