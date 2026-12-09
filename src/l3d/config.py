"""Application configuration: every filesystem path and environment setting, defined in one place.

Paths are resolved from the project root, so the app works from any working directory.
Settings come from environment variables; a ``.env`` file in the project root is loaded once at import
(values already set in the real environment win, except empty ones).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

# ------------------------------------------------------------------ paths
PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
CONFIG_DIR = os.path.join(PROJECT_ROOT, "config")
STATIC_DIR = os.path.join(PROJECT_ROOT, "app", "static")
ENV_FILE = os.path.join(PROJECT_ROOT, ".env")

COMPONENT_LIBRARY_FILE = os.path.join(CONFIG_DIR, "component_library.json")
MOTHERBOARD_LIBRARY_FILE = os.path.join(CONFIG_DIR, "motherboard_library.json")
SKU_CATALOG_FILE = os.path.join(CONFIG_DIR, "sku_catalog.json")
MODEL_PRICES_FILE = os.path.join(CONFIG_DIR, "model_prices.json")

_ENV_LINE = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def load_env(path: str = ENV_FILE) -> None:
    """Load ``KEY=value`` lines from a .env file into ``os.environ``.

    Supports quoted values and trailing ``# comments``. A variable that is already set to a non-empty
    value in the environment is left untouched.
    """
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            match = _ENV_LINE.match(line)
            if not match or line.lstrip().startswith("#") or os.environ.get(match.group(1)):
                continue
            value = match.group(2)
            if value[:1] in "\"'" and value[:1] and value.count(value[0]) >= 2:  # quoted: keep what is inside
                value = value[1 : value.index(value[0], 1)]
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip()  # drop a trailing comment
            os.environ[match.group(1)] = value


load_env()


def store_dir() -> str:
    """Folder that holds the database, every board's files and the AI response cache."""
    return os.environ.get("BOARD_STORE", os.path.join(PROJECT_ROOT, "store"))


# ------------------------------------------------------------------ tunable settings
@dataclass(frozen=True)
class AppConfig:
    """Runtime settings read from the environment (see ``.env.example`` for what each one does)."""

    host: str
    port: int
    max_upload_mb: float
    workers: int
    detect_passes: int
    verify_enabled: bool
    ai_parallel: int

    @classmethod
    def from_env(cls) -> AppConfig:
        """Read every setting from the environment, with defaults."""
        env = os.environ.get
        return cls(
            host=env("HOST", "127.0.0.1"),
            port=int(env("PORT", 8000)),
            max_upload_mb=float(env("ML_MAX_UPLOAD_MB", 300)),
            workers=int(env("ML_WORKERS", 2)),
            detect_passes=int(env("ML_PASSES", 2)),
            verify_enabled=env("ML_VERIFY", "1") != "0",
            ai_parallel=int(env("ML_AI_PARALLEL", 3)),
        )


def app_config() -> AppConfig:
    """Current settings. Read at call time, so tests and a changed environment take effect."""
    return AppConfig.from_env()
