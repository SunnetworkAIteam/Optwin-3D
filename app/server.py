"""Start the Optwin web app.

    python app/server.py          -> http://localhost:8000

Settings come from .env (see .env.example): PORT, HOST (0.0.0.0 when deployed), backups and more.
"""

from __future__ import annotations

import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from l3d import config
from l3d.ai import llm
from l3d.api import create_app

app = create_app()


def _print_banner(port: int) -> None:
    print(f"\n  Optwin is running:  http://localhost:{port}")
    for role, info in llm.status().items():
        if info["model"]:
            state = "ready" if info["ready"] else "NO KEY (set it in .env)"
            print(f"  {role:7s} {info['model']:22s} {state}")
    print()


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = config.app_config()
    _print_banner(cfg.port)
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")


if __name__ == "__main__":
    main()
