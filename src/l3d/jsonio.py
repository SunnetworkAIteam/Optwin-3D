"""Small JSON file helpers that always close the file and always use UTF-8.

Writes are atomic: the data goes to a temporary file in the same folder, which then replaces the target in one
step. A crash or power cut mid-write leaves the previous version intact instead of a half-written file.
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any


def read_json(path: str) -> Any:
    """Read a JSON file (UTF-8)."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: str, data: Any, **dump_kwargs: Any) -> None:
    """Write ``data`` to ``path`` atomically; ``dump_kwargs`` go to ``json.dump`` (e.g. ``indent=1, default=float``)."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, **dump_kwargs)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
