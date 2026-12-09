"""Part numbers from markings.

The marking the AI read on a part ("W25Q128JV", "RTL8125B") is matched against ``config/part_numbers.json``, giving
the manufacturer part number, manufacturer, part family and a short description. Add your own families to that file.
"""

from __future__ import annotations

import functools
import os
import re
from typing import Any

from l3d import config
from l3d.jsonio import read_json

PARTS_FILE = os.path.join(config.CONFIG_DIR, "part_numbers.json")


@functools.lru_cache(maxsize=1)
def _families(mtime: float) -> list[tuple[re.Pattern[str], dict[str, Any]]]:
    data = read_json(PARTS_FILE)
    return [(re.compile(f["pattern"], re.IGNORECASE), f) for f in data.get("families", [])]


def match_marking(marking: str | None) -> dict[str, Any] | None:
    """The part family a marking belongs to, with the part number as read, or ``None`` if it is not recognised."""
    text = (marking or "").strip()
    if len(text) < 3:
        return None
    for pattern, fam in _families(os.path.getmtime(PARTS_FILE)):
        m = pattern.search(text)
        if not m:
            continue
        description = fam["description"]
        for i, g in enumerate(m.groups(), start=1):
            description = description.replace("{" + str(i) + "}", g or "")
        return dict(
            mpn=m.group(0).upper().replace(" ", ""),
            manufacturer=fam["manufacturer"],
            family=fam["family"],
            type=fam.get("type"),
            description=description,
            source="matched from the marking",
        )
    return None


def identify(marking: str | None, part_type: str) -> dict[str, Any]:
    """What is known about a part's identity: the matched part number, or just its type."""
    return match_marking(marking) or dict(
        mpn=None, manufacturer=None, family=None, type=part_type, description=None, source=None
    )
