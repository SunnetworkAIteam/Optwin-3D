"""Domain packs: what "a part", "a rule" and "a better design" mean for one kind of twin.

The scenario engine (``assess``), the checks (``validate``) and the scorecard are written against a pack, not against
PCBs. A pack names its units, the checks it runs and the numbers its scorecard tracks (with which direction is
better). Today the app ships the PCB pack and shows only that; a floor plan, a rack or a factory line would be another
pack with its own checks and metrics, reusing the same engine, audit trail, scenarios and report.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    unit: str
    better: str  # "lower" | "higher"
    tolerance: float = 0.0  # changes this small count as "same"
    digits: int = 1


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    explains: str  # one line for the report: what the check looks at


@dataclass(frozen=True)
class Pack:
    key: str
    name: str
    unit: str  # what one item is called ("part")
    units: str
    checks: tuple[Check, ...] = field(default_factory=tuple)
    metrics: tuple[Metric, ...] = field(default_factory=tuple)

    def metric(self, key: str) -> Metric:
        return next(m for m in self.metrics if m.key == key)

    def check(self, key: str) -> Check:
        return next(c for c in self.checks if c.key == key)


PCB = Pack(
    key="pcb",
    name="Printed circuit board",
    unit="part",
    units="parts",
    checks=(
        Check("heat_rating", "Heat vs rating", "each part's estimated temperature against its rated temperature"),
        Check("board_temp", "Board temperature", "the hottest point on the board against the board's limits"),
        Check("overlap", "Overlap", "parts that sit on top of each other or off the board"),
        Check("clearance", "Clearance", "the gap between neighboring parts against your minimum gap rule"),
        Check("height", "Height limit", "each part's height against your height limit"),
        Check("keepout", "Keep-out areas", "parts inside a keep-out area you defined"),
        Check("edge", "Board edge", "parts closer to the board edge than the edge keep-out (connectors excepted)"),
        Check("crowding", "Crowded zones", "zones of the board more than 45% covered by parts"),
    ),
    metrics=(
        Metric("hottest_c", "Hottest point", "°C", "lower", 0.2),
        Metric("over_rating", "Parts over their rating", "", "lower", 0, 0),
        Metric("near_rating", "Parts within 10% of their rating", "", "lower", 0, 0),
        Metric("free_pct", "Free board area", "%", "higher", 0.1),
        Metric("largest_free_mm2", "Largest free spot", "mm²", "higher", 1, 0),
        Metric("violations", "Rule violations", "", "lower", 0, 0),
    ),
)

PACKS = {PCB.key: PCB}


def pack_for(bid: str | None = None) -> Pack:
    """The pack for a twin. Every twin is a PCB today; the board's kind would pick the pack."""
    return PCB
