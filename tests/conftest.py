import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.environ.setdefault("BOARD_STORE", tempfile.mkdtemp(prefix="ml_test_store_"))
for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "APP_PASSWORD"):
    os.environ[k] = ""  # tests never call paid APIs
