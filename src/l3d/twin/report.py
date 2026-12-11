"""The PCB report: one printable page with everything a reviewer needs about one PCB, and the written overview.

The report is a self-contained HTML document (picture and logo embedded), laid out for A4 and US Letter, with a
"Save as PDF" button that uses the browser's own print to PDF. Everything in it comes from the measured analysis,
the BOM, comments and the last inspection; the overview is written from those numbers by rules, so it costs nothing
and never states a number the app did not calculate.
"""

from __future__ import annotations

import base64
import datetime as dt
import html
import io
import os
from typing import Any

from PIL import Image

from l3d.storage import store
from l3d.twin import bom_page, home

PICTURE_MAX_PX = 1400  # long side of the embedded picture: sharp in print, small enough to send by email
TOP_HOT = 5  # hottest parts listed
TOP_LINES = 60  # BOM lines printed (the CSV and Excel exports always hold all of them)


def _e(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _num(v: Any, digits: int = 1) -> str:
    if v is None:
        return "–"
    return f"{v:,.{digits}f}" if isinstance(v, float) and digits else f"{v:,}" if isinstance(v, int) else str(v)


def _money(v: float | None) -> str:
    if v is None:
        return "–"
    return f"${v:,.2f}" if v >= 0.1 else f"${v:.4f}".rstrip("0")


def _brand(name: str) -> str:
    """The product name with its highlighted part ("twin" in Optwin, else the Q of the earlier name)."""
    n = _e(name)
    if n.lower().endswith("win"):
        return n[:-3] + "<i>" + n[-3:] + "</i>"
    return n.replace("Q", "<i>Q</i>", 1)


def _date(t: float) -> str:
    d = dt.datetime.fromtimestamp(t)
    return f"{d:%B} {d.day}, {d.year}"


def _data_uri(path: str, max_px: int = PICTURE_MAX_PX) -> str | None:
    if not os.path.exists(path):
        return None
    im = Image.open(path)
    im.thumbnail((max_px, max_px))
    buf = io.BytesIO()
    if im.mode in ("RGBA", "LA", "P"):
        im.save(buf, "PNG", optimize=True)
        kind = "png"
    else:
        im.convert("RGB").save(buf, "JPEG", quality=85)
        kind = "jpeg"
    return f"data:image/{kind};base64,{base64.b64encode(buf.getvalue()).decode()}"


def overview(board: dict[str, Any], rows: list[dict[str, Any]], totals: dict[str, Any]) -> list[str]:
    """A short written overview of the PCB, sentence by sentence, from measured numbers only."""
    s = board.get("summary") or {}
    size = s.get("face_size_mm") or s.get("size_mm") or [None, None]
    check = (s.get("check") or {}) if isinstance(s.get("check"), dict) else {}
    kind = " ".join(x for x in (check.get("brand"), check.get("form_factor")) if x)
    parts = [r for r in rows if r["kind"] == "part"]
    out = []
    what = f"a {kind} PCB" if kind else "a PCB"
    src = "a 2D capture" if s.get("source") == "photo" else "a 3D model"
    if size[0]:
        out.append(f"{board['name']} is {what} of {size[0]:.0f} × {size[1]:.0f} mm, measured from {src}.")
    else:
        out.append(f"{board['name']} is {what}, measured from {src}.")
    out.append(f"The twin holds {totals['parts']} parts in {totals['types']} types.")
    funcs = [f for f in totals.get("functions", []) if f["function"] != bom_page.OTHER]
    if funcs:
        big = sorted(funcs, key=lambda f: -f["parts"])[:3]
        out.append("Most parts serve " + ", ".join(f"{f['function'].lower()} ({f['parts']})" for f in big) + ".")
    hot = max((r for r in parts if r.get("temp_c") is not None), key=lambda r: r["temp_c"], default=None)
    if hot:
        out.append(
            f"The hottest part is {hot['ref']} ({hot['name']}) at about {hot['temp_c']:.0f} °C; "
            f"all parts together give off about {totals['total_heat_w']:.0f} W."
        )
    if s.get("free_pct") is not None:
        out.append(f"{s['free_pct']}% of the PCB surface is available for new components.")
    if totals.get("total_cost") is not None:
        how = "with your prices" if totals.get("priced_by_you") else "at typical prices"
        out.append(f"The parts cost an estimated {_money(totals['total_cost'])} {how}.")
    if totals.get("at_risk"):
        n = totals["at_risk"]
        out.append(f"{n} part{' is' if n == 1 else 's are'} flagged for review (heat, clearance or low confidence).")
    else:
        out.append("No part is flagged for review.")
    return out


def build(bid: str) -> str:
    """The PCB report as a self-contained HTML page."""
    from l3d.twin import service as twin  # late: the twin service imports this module's neighbours

    board = store.get_board(bid) or {}
    bom = twin.bom(bid)
    rows, totals, lines = bom["rows"], bom["summary"], bom["grouped"]
    folder = store.board_dir(bid)
    picture = _data_uri(os.path.join(folder, "photo.jpg")) or _data_uri(os.path.join(folder, "components.png"))
    logo = None  # the product logo is being chosen; the report shows the name only
    settings = store.get_settings()
    numbers = home._board_numbers(bid, home._stamp(bid))
    s = board.get("summary") or {}
    size = s.get("face_size_mm") or [None, None]
    parts = [r for r in rows if r["kind"] == "part"]
    hot = sorted((r for r in parts if r.get("temp_c") is not None), key=lambda r: -r["temp_c"])[:TOP_HOT]
    flagged = [r for r in parts if r["risks"]]
    threads = [c for c in store.list_comments(bid) if c["parent"] is None and not c["resolved"]]
    insp = home._last_inspection(bid)
    now = _date(dt.datetime.now().timestamp())
    analyzed = _date(board.get("created", 0))

    kpis = [
        ("Size", f"{size[0]:.0f} × {size[1]:.0f} mm" if size[0] else "–"),
        ("Parts", f"{totals['parts']} in {totals['types']} types"),
        ("Est. parts cost", _money(totals.get("total_cost"))),
        ("Total heat", f"{_num(totals['total_heat_w'])} W"),
        ("Coverage", f"{round(numbers['coverage'] * 100)}%" if numbers.get("coverage") else "–"),
        ("Flagged", str(totals["at_risk"])),
    ]
    func_rows = "".join(
        f"<tr><td>{_e(f['function'])}</td><td class=n>{f['parts']}</td><td class=n>{f['types']}</td>"
        f"<td class=n>{_num(f['heat_w'])} W</td><td class=n>{_money(f['cost'])}</td></tr>"
        for f in totals.get("functions", [])
    )
    bom_rows = "".join(
        f"<tr><td class=n>{g['qty']}</td><td class=refs>{_e(g['refs'])}</td><td>{_e(g['name'] or g['type'])}</td>"
        f"<td>{_e(g['value'] or '')}</td><td>{_e(g['mpn'] or '')}</td><td>{_e(g['package'] or '')}</td>"
        f"<td class=n>{_money(g['unit_cost'])}</td><td class=n>{_money(g['ext_cost'])}</td></tr>"
        for g in lines[:TOP_LINES]
    )
    more = (
        f"<p class=note>{len(lines) - TOP_LINES} more lines are in the CSV and Excel exports.</p>"
        if len(lines) > TOP_LINES
        else ""
    )
    hot_rows = "".join(
        f"<tr><td>{_e(r['ref'])}</td><td>{_e(r['name'])}</td><td class=n>{r['temp_c']:.0f} °C</td>"
        f"<td class=n>{_num(r['heat_w'])} W</td></tr>"
        for r in hot
    )
    flag_items = "".join(
        f"<li><b>{_e(r['ref'])} {_e(r['name'])}</b>: {_e('; '.join(r['risks']))}</li>" for r in flagged[:12]
    )
    comment_items = "".join(
        f"<li><b>{'Part #' + str(c['part']) if c['part'] is not None else 'PCB'}</b>: {_e(c['text'])} "
        f"<span class=note>({'Admin' if c['role'] == 'admin' else 'User'})</span></li>"
        for c in threads[:12]
    )
    insp_text = ""
    if insp:
        counts = ", ".join(f"{n} {k}" for k, n in sorted(insp["counts"].items())) or "no problems"
        when = _date(insp["t"])
        insp_text = f"<section><h2>Last inspection</h2><p>{_e(when)}: {_e(counts)}.</p></section>"

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(board.get("name", bid))}: PCB report</title>
<style>
:root{{--ink:#16201b;--muted:#5b675f;--line:#dde3de;--accent:#17694f;--soft:#e6f1ec;--orange:#f26b1d}}
*{{box-sizing:border-box}}
body{{margin:0;background:#eef1ef;color:var(--ink);font:14px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif}}
.page{{max-width:900px;margin:24px auto;background:#fff;padding:40px 48px;border-radius:12px;box-shadow:0 2px 16px rgba(0,0,0,.06)}}
header{{display:flex;align-items:center;gap:12px;border-bottom:2px solid var(--ink);padding-bottom:14px}}
header img{{width:38px;height:38px}}
.brand{{font-weight:800;font-size:20px}}.brand i{{font-style:normal;color:var(--orange)}}
header .meta{{margin-left:auto;text-align:right;color:var(--muted);font-size:12.5px}}
h1{{font-size:26px;margin:22px 0 2px;letter-spacing:-.01em}}
.sub{{color:var(--muted);margin:0 0 18px}}
.hero{{display:grid;grid-template-columns:1.1fr 1fr;gap:22px;align-items:start}}
.hero img{{width:100%;border-radius:8px;border:1px solid var(--line)}}
.kpis{{display:grid;grid-template-columns:1fr 1fr;gap:8px}}
.kpi{{border:1px solid var(--line);border-radius:8px;padding:8px 10px}}
.kpi b{{display:block;font-size:16px}}.kpi span{{font-size:12px;color:var(--muted)}}
h2{{font-size:16px;margin:26px 0 8px;padding-bottom:4px;border-bottom:1px solid var(--line)}}
.overview p{{margin:0 0 4px}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}
th{{text-align:left;font-weight:600;color:var(--muted);border-bottom:1.5px solid var(--ink);padding:5px 6px}}
td{{border-bottom:1px solid var(--line);padding:5px 6px;vertical-align:top}}
.n{{text-align:right;white-space:nowrap}}.refs{{max-width:200px;word-break:break-word;color:var(--muted)}}
.total td{{font-weight:700;border-top:1.5px solid var(--ink)}}
ul{{margin:0;padding-left:18px}}li{{margin:3px 0}}
.note{{color:var(--muted);font-size:12px}}
footer{{margin-top:28px;padding-top:10px;border-top:1px solid var(--line);color:var(--muted);font-size:11.5px}}
.bar{{position:sticky;top:0;display:flex;justify-content:center;gap:8px;padding:10px;background:#eef1ef}}
.bar button{{font:inherit;font-weight:600;padding:9px 18px;border-radius:8px;border:1px solid var(--accent);background:var(--accent);color:#fff;cursor:pointer}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:22px}}
@media print{{body{{background:#fff}}.page{{margin:0;box-shadow:none;border-radius:0;padding:0;max-width:none}}.bar{{display:none}}
  h2{{break-after:avoid}}tr{{break-inside:avoid}}@page{{margin:14mm}}}}
@media (max-width:700px){{.page{{padding:22px 18px}}.hero,.two{{grid-template-columns:1fr}}}}
</style></head><body>
<div class="bar"><button onclick="window.print()">Save as PDF</button></div>
<main class="page">
<header>{f'<img src="{logo}" alt="">' if logo else ""}<span class="brand">{
        _brand(settings.get("brand", "Optwin"))
    }</span>
<div class="meta">PCB report<br>{_e(now)}</div></header>
<h1>{_e(board.get("name", bid))}</h1>
<p class="sub">Analyzed from {"a 2D capture" if s.get("source") == "photo" else "a 3D model"} on {_e(analyzed)}{
        f", AI model {_e(board.get('model'))}" if board.get("model") else ""
    }</p>
<div class="hero">
  <div>{f'<img src="{picture}" alt="The PCB">' if picture else ""}</div>
  <div class="kpis">{"".join(f'<div class="kpi"><b>{_e(v)}</b><span>{_e(k)}</span></div>' for k, v in kpis)}</div>
</div>
<section class="overview"><h2>Overview</h2>{"".join(f"<p>{_e(p)}</p>" for p in overview(board, rows, totals))}</section>
<section><h2>By function</h2><table><tr><th>Function</th><th class=n>Parts</th><th class=n>Types</th><th class=n>Heat</th><th class=n>Est. cost</th></tr>
{func_rows}<tr class="total"><td>Total</td><td class=n>{totals["parts"]}</td><td class=n>{
        totals["types"]
    }</td><td class=n>{_num(totals["total_heat_w"])} W</td><td class=n>{
        _money(totals.get("total_cost"))
    }</td></tr></table></section>
<section><h2>Bill of materials</h2><table><tr><th class=n>Qty</th><th>References</th><th>Part</th><th>Value</th><th>Part number</th><th>Package</th><th class=n>Unit</th><th class=n>Line</th></tr>
{bom_rows}</table>{more}
<p class="note">{
        "Prices you entered are used where you set them; the rest are typical prices for the part type."
        if totals.get("priced_by_you")
        else "Prices are typical prices for each part type until real prices are entered on the BOM page."
    }</p></section>
<div class="two">
<section><h2>Hottest parts</h2>{
        f"<table><tr><th>Ref</th><th>Part</th><th class=n>Temp.</th><th class=n>Heat</th></tr>{hot_rows}</table>"
        if hot_rows
        else "<p class=note>No heat data.</p>"
    }</section>
<section><h2>Flagged for review</h2>{
        f"<ul>{flag_items}</ul>" if flag_items else "<p class=note>Nothing flagged.</p>"
    }</section>
</div>
<section><h2>Open comments</h2>{
        f"<ul>{comment_items}</ul>" if comment_items else "<p class=note>No open comments.</p>"
    }</section>
{insp_text}
<footer>Sizes, positions and free space are measured on the Optwin digital twin; heat, life and prices are typical estimates unless
edited. Check datasheets and quotes before production decisions.</footer>
</main></body></html>"""
