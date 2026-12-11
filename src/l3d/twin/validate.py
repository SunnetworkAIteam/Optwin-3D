"""Virtual validation: run the pack's checks on the twin, explain each finding and propose a fix that is proven on
the twin before it is shown.

Neuro-symbolic by design:

* **Findings** come from the checks in ``assess`` (heat vs rating, board temperature, clearance, height limit,
  keep-outs, board edge, crowding).
* **Causes** are computed, not guessed: which parts put the heat there (each source's share in °C, from the heat
  model) and which change in the version history made it worse (who moved what, in which version).
* **Fixes** are searched, not suggested: candidate spots from the placement engine are tried as scenarios, and only a
  move that clears the finding without creating a new one is offered, with its effect measured.
* **The AI only writes the summary** from those facts, and that summary passes the grounding guardrail: a part id,
  part number or temperature it can't trace to the facts is marked as not verified.

The last run is kept in the board's folder for the printable report, and every run is in the audit trail.
"""

from __future__ import annotations

import html
import json
import os
import time
from typing import Any

import numpy as np

from l3d import actor
from l3d.ai import llm
from l3d.jsonio import read_json, write_json
from l3d.storage import store
from l3d.twin import assess, packs

MAX_FIXES = 6  # findings that get a searched fix (each fix tries a few scenarios)
SPOTS = 8  # candidate spots tried per part, nearest first


def _path(bid: str) -> str:
    return os.path.join(store.board_dir(bid), "validation.json")


def last(bid: str) -> dict[str, Any] | None:
    p = _path(bid)
    return read_json(p) if os.path.exists(p) else None


# ------------------------------------------------------------------ causes
def heat_sources(s: assess.State, cid: int, top: int = 3) -> list[dict[str, Any]]:
    """Which parts put the heat on part ``cid``: each source's °C at the part's hottest point."""
    L, k = s.L, s.L.k
    ds = s.labels[::k, ::k]
    me = ds == cid
    if not me.any():
        return []
    Tm = np.where(me, np.nan_to_num(s.T, nan=-np.inf), -np.inf)
    hot = np.unravel_index(int(np.argmax(Tm)), Tm.shape)
    out = []
    for oid, f in s.facts.items():
        if f["heat_w"] <= 0:
            continue
        fld = assess._field(L, ds == oid, f["type"], f["heat_w"])
        if not fld:
            continue
        (rs, cs), vals = fld
        if rs.start <= hot[0] < rs.stop and cs.start <= hot[1] < cs.stop:
            add = float(vals[hot[0] - rs.start, hot[1] - cs.start])
            if add >= 0.5:
                out.append(dict(id=oid, name=f["name"], watts=f["heat_w"], adds_c=round(add, 1), self=oid == cid))
    out.sort(key=lambda x: -x["adds_c"])
    return out[:top]


def _history_cause(bid: str, cid: int, related: list[int]) -> dict[str, Any] | None:
    """The latest version that moved ``cid`` or one of ``related`` closer to it, with who did it."""
    vs = store.twin_versions(bid)
    if len(vs) < 2:
        return None
    rows = {v["n"]: {r["id"]: r for r in (store.twin_version_rows(bid, v["n"]) or [])} for v in vs[-12:]}
    nums = sorted(rows)
    for a, b in zip(reversed(nums[:-1]), reversed(nums[1:]), strict=False):
        ra, rb = rows[a], rows[b]
        if cid not in ra or cid not in rb:
            continue
        for oid in [cid, *related]:
            if oid not in ra or oid not in rb or None in (ra[oid].get("x_mm"), rb[oid].get("x_mm")):
                continue
            moved = np.hypot(rb[oid]["x_mm"] - ra[oid]["x_mm"], rb[oid]["y_mm"] - ra[oid]["y_mm"])
            if moved < 1:
                continue
            if oid != cid:
                d0 = np.hypot(ra[oid]["x_mm"] - ra[cid]["x_mm"], ra[oid]["y_mm"] - ra[cid]["y_mm"])
                d1 = np.hypot(rb[oid]["x_mm"] - rb[cid]["x_mm"], rb[oid]["y_mm"] - rb[cid]["y_mm"])
                if d1 >= d0 - 1:
                    continue
                text = f"#{oid} moved {d0 - d1:.0f} mm closer in v{b}"
            else:
                text = f"#{cid} was moved {moved:.0f} mm in v{b}"
            ev = next((e for e in store.events(board=bid, part=oid, limit=20) if e["version"] == b), None)
            reason = next((v["reason"] for v in vs if v["n"] == b), "")
            return dict(version=b, part=oid, text=text + (f" by {ev['username']}" if ev else ""), reason=reason)
    return None


def _cause(s: assess.State, issue: dict[str, Any]) -> dict[str, Any]:
    cid = issue["parts"][0] if issue["parts"] else None
    out: dict[str, Any] = {}
    if cid is None:
        return out
    if issue["check"] in ("heat_rating", "board_temp"):
        srcs = heat_sources(s, cid)
        amb = s.L.rules["ambient_c"]
        out["sources"] = srcs
        who = lambda x: "its own" if x["self"] else f"#{x['id']} {x['name']}"  # noqa: E731
        parts = [f"{who(x)} {x['watts']:g} W adds {x['adds_c']:g} °C" for x in srcs]
        out["text"] = f"Ambient {amb:g} °C; " + "; ".join(parts) if parts else f"Ambient {amb:g} °C"
        hist = _history_cause(s.bid, cid, [x["id"] for x in srcs if not x["self"]])
    else:
        hist = _history_cause(s.bid, cid, issue["parts"][1:])
    if hist:
        out["history"] = hist
    return out


# ------------------------------------------------------------------ fixes
def _resolves(issue: dict[str, Any], after: list[dict[str, Any]]) -> bool:
    keys = {(i["check"], tuple(i["parts"])) for i in after if i["status"] == issue["status"]}
    if issue["check"] == "board_temp":
        return not any(i["check"] == "board_temp" and i["status"] == issue["status"] for i in after)
    return (issue["check"], tuple(issue["parts"])) not in keys


def candidates(s: assess.State, cid: int, n: int = SPOTS, min_apart_mm: float = 6.0) -> list[tuple[float, float]]:
    """Free spots where part ``cid`` fits (with clearance, outside keep-outs), nearest first, a few mm apart."""
    from scipy import ndimage as ndi

    from l3d.twin import placement

    L = s.L
    c = L.comp(cid)
    g = max(1, int(round(1.0 / L.px)))  # 1 mm search grid
    rs = placement.rules(s.bid)
    gap = max(float(rs.get("min_gap_mm") or 0), L.gap)
    occ = (s.labels > 0) & (s.labels != cid)
    for ko in rs.get("keepouts") or []:
        occ |= placement._keepout_mask(L, ko)
    grow = max(1, int(np.ceil(gap / L.px)))
    free = (
        L.region
        & ~ndi.binary_dilation(occ[::g, ::g], iterations=max(1, int(np.ceil(grow / g))))[
            : L.region[::g, ::g].shape[0], : L.region[::g, ::g].shape[1]
        ]
        .repeat(g, 0)
        .repeat(g, 1)[: L.region.shape[0], : L.region.shape[1]]
    )
    if L.keep:
        free &= L.edge_dist >= L.keep
    cf = free[::g, ::g]
    hh = int(np.ceil(c["length_mm"] / 2 / (L.px * g)))
    hw = int(np.ceil(c["width_mm"] / 2 / (L.px * g)))
    fits = ndi.binary_erosion(cf, structure=np.ones((2 * hh + 1, 2 * hw + 1), bool), border_value=0)
    rr, cc = np.nonzero(fits)
    if not len(rr):
        return []
    rr, cc = rr * g, cc * g
    d = np.hypot(rr - c["row"], cc - c["col"]) * L.px
    out: list[tuple[float, float]] = []
    picked: list[tuple[int, int]] = []
    for i in np.argsort(d):
        if d[i] < 1.0:
            continue
        if any(np.hypot(rr[i] - pr, cc[i] - pc) * L.px < min_apart_mm for pr, pc in picked):
            continue
        picked.append((int(rr[i]), int(cc[i])))
        out.append(L.mm(float(rr[i]), float(cc[i])))
        if len(out) >= n:
            break
    return out


def _fix(s: assess.State, issue: dict[str, Any], base_issues: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The shortest move, tried on the twin, that clears this finding without adding a new one."""
    if not issue["parts"] or issue["check"] in ("crowding",):
        return None
    if issue["check"] == "height":
        return _height_fix(s, issue)
    L = s.L
    target = issue["parts"][0]
    movers = [target]
    if issue["check"] in ("heat_rating", "board_temp"):
        movers += [x["id"] for x in heat_sources(s, target) if not x["self"]][:1]
    elif issue["check"] == "clearance" and len(issue["parts"]) > 1:
        movers = [min(issue["parts"][:2], key=lambda c: L.comp(c)["width_mm"] * L.comp(c)["length_mm"])]
    best = None
    for mid in movers:
        c = L.comp(mid)
        heat = issue["check"] in ("heat_rating", "board_temp")
        spots = candidates(s, mid, n=14, min_apart_mm=12.0) if heat else candidates(s, mid)  # heat needs range
        for x, y in spots:  # nearest first: the first spot that works is the smallest change
            trial = assess.build(s.bid, [dict(id=mid, x_mm=x, y_mm=y)])
            after = assess.issues(trial)
            if assess._new_issues(base_issues, after) or not _resolves(issue, after):
                continue
            sc = assess.score(trial)
            moved = round(float(np.hypot(x - (c.get("x_mm") or 0), y - (c.get("y_mm") or 0))), 1)
            cand = dict(kind="move", part=mid, name=s.facts[mid]["name"], x_mm=x, y_mm=y, moved_mm=moved,
                        temp_before=s.temps.get(target), temp_after=trial.temps.get(target),
                        hottest_after=sc["hottest_c"], free_pct_after=sc["free_pct"])  # fmt: skip
            if best is None or cand["moved_mm"] < best["moved_mm"]:
                best = cand
            break
    if best:
        bits = [
            f"Move #{best['part']} {best['name']} {best['moved_mm']:g} mm, to x {best['x_mm']:g}, y {best['y_mm']:g} mm"
        ]
        if (
            best["temp_before"] is not None
            and best["temp_after"] is not None
            and issue["check"] in ("heat_rating", "board_temp")
        ):
            bits.append(f"#{target} drops from {best['temp_before']:g} to {best['temp_after']:g} °C")
        bits.append("no new issues on the twin")
        best["text"] = "; ".join(bits)
    return best


def _height_fix(s: assess.State, issue: dict[str, Any]) -> dict[str, Any] | None:
    from l3d.analysis import engines

    cid = issue["parts"][0]
    typ = s.facts[cid]["type"]
    fn = engines.FUNCTION_OF.get(typ)
    limit = issue.get("limit") or 0
    if not fn:
        return None
    alts = [
        t
        for t, v in s.L.lib.items()
        if t != typ and engines.FUNCTION_OF.get(t) == fn and 0 < float(v.get("h") or 0) <= limit
    ]
    if not alts:
        return None
    return dict(kind="swap", part=cid, options=alts[:3],
                text=f"Use a lower-profile part with the same function: {', '.join(alts[:3])} (under {limit:g} mm)")  # fmt: skip


# ------------------------------------------------------------------ run
def run(bid: str, explain: bool = True) -> dict[str, Any]:
    """Run every check on the twin, with causes, proven fixes and a summary. Saved for the report."""
    from l3d import service
    from l3d.twin import trail

    t0 = time.time()
    pack = packs.pack_for(bid)
    s = assess.build(bid)
    found = assess.issues(s)
    sc = assess.score(s)
    for i, issue in enumerate(found):
        issue["id"] = i + 1
        if issue["status"] == "info":
            continue
        issue["cause"] = _cause(s, issue)
    for issue in [i for i in found if i["status"] != "info"][:MAX_FIXES]:
        fx = _fix(s, issue, found)
        if fx:
            issue["fix"] = fx
    counts = {k: sum(1 for i in found if i["status"] == k) for k in ("fail", "warn", "info")}
    vs = store.twin_versions(bid)
    board = store.get_board(bid) or {}
    result: dict[str, Any] = dict(
        board=bid, board_name=board.get("name"), pack=pack.key, version=vs[-1]["n"] if vs else None,
        t=time.time(), by=actor.user(), score=sc, counts=counts, issues=found,
        checks=[dict(key=c.key, label=c.label, explains=c.explains,
                     found=sum(1 for i in found if i["check"] == c.key and i["status"] != "info")) for c in pack.checks],
        rules=dict(s.L.rules), seconds=0.0,
    )  # fmt: skip
    result["summary"] = _summary(bid, result, explain)
    result["seconds"] = round(time.time() - t0, 2)
    write_json(_path(bid), _jsonable(result), indent=1)
    trail.record("validation.run", f"Validation: {counts['fail']} failing, {counts['warn']} warnings", bid,
                 after=dict(counts=counts, hottest_c=sc["hottest_c"], over_rating=sc["over_rating"],
                            violations=sc["violations"]),
                 source=result["summary"].get("by"), detail=dict(ai=result["summary"].get("ai")))  # fmt: skip
    service.save_llm_log()
    return _jsonable(result)


def _jsonable(x: Any) -> Any:
    return json.loads(json.dumps(x, default=lambda v: v.item() if hasattr(v, "item") else str(v)))


def _template(result: dict[str, Any]) -> str:
    """A short summary written from the check results (used when no AI model is set up)."""
    c, sc = result["counts"], result["score"]
    if not c["fail"] and not c["warn"]:
        return f"All checks pass. The hottest point is {sc['hottest_c']:g} °C and {sc['free_pct']:g}% of the board is free."
    found = [i for i in result["issues"] if i["status"] in ("fail", "warn")]
    head = (f"{c['fail']} failing check{'s' if c['fail'] != 1 else ''} and {c['warn']} warning{'s' if c['warn'] != 1 else ''} "
            f"found; the hottest point is {sc['hottest_c']:g} °C.")  # fmt: skip
    top = found[0]
    line = f" Most urgent: {top['text']}."
    fx = top.get("fix")
    if (
        fx
        and fx.get("kind") == "move"
        and fx.get("temp_after") is not None
        and top["check"] in ("heat_rating", "board_temp")
    ):
        line += f" Moving #{fx['part']} {fx['moved_mm']:g} mm brings it to {fx['temp_after']:g} °C with no new issues."
    elif fx:
        line += f" Fix: {fx['text']}."
    fixed = sum(1 for i in found if i.get("fix"))
    tail = f" {fixed} finding{'s have' if fixed != 1 else ' has'} a fix tested on the twin." if fixed else ""
    return head + line + tail


def _summary(bid: str, result: dict[str, Any], explain: bool) -> dict[str, Any]:
    """A short plain-English summary written by the AI from the facts, checked by the grounding rail."""
    from l3d.ai import guard

    text = _template(result)
    out: dict[str, Any] = dict(text=text, by="Optwin checks", flags=[])
    model = llm.role_model("chat") if explain else None
    board = store.get_board(bid) or {}
    if not model or board.get("note") == "demo" or not llm.available(model) or llm.provider(model) == "fake":
        return out
    facts = dict(
        counts=result["counts"], score=result["score"],
        findings=[{k: i.get(k) for k in ("status", "check", "text", "cause", "fix")}
                  for i in result["issues"] if i["status"] != "info"][:12],
        crowded=[i["zone"] for i in result["issues"] if i["check"] == "crowding"],
    )  # fmt: skip
    system = (
        "You are a senior hardware reliability engineer writing the summary of a design check for a PCB digital twin. "
        "Use only the facts given. Write 3 or 4 short sentences, at most 80 words, in plain American English: the overall "
        "verdict, the most urgent finding with its cause and its tested fix, and how many other findings have fixes. Refer to parts "
        "as #id with their name. Don't invent numbers, part numbers or parts. No headings or lists."
    )
    try:
        with llm.tagged(board=bid, feature="validation"):
            ai_text = llm.ask_text(model, system, "Facts (JSON): " + json.dumps(facts, default=str), max_tokens=300,
                                   kind="validation").strip()  # fmt: skip
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return out
    if ai_text and not ai_text.endswith((".", "!", "?")):
        ai_text = ai_text[: ai_text.rfind(".") + 1] or ai_text  # keep whole sentences only
    if not ai_text:
        return out
    flags = guard.check_output(ai_text, bid, evidence=json.dumps(facts, default=str))
    out.update(text=ai_text + (guard.flag_note(flags) if flags else ""), by=model, flags=flags,
               ai=dict(model=model), checks_text=text)  # fmt: skip
    if flags:
        from l3d.twin import trail

        trail.record("guardrail.flagged", f"{len(flags)} unverified item(s) marked in the validation summary", bid,
                     after=dict(flags=flags), source="grounding")  # fmt: skip
    return out


# ------------------------------------------------------------------ printable report
def report_html(bid: str) -> str:
    """The last validation as a printable page (Print → Save as PDF)."""
    r = last(bid)
    if not r:
        raise LookupError("Run the checks first")
    e = html.escape
    sc = r["score"]
    tone = {"fail": "Fails", "warn": "Warning", "info": "Note"}
    rows = []
    for i in r["issues"]:
        cause = i.get("cause") or {}
        cause_txt = e(cause.get("text") or "")
        if cause.get("history"):
            cause_txt += ("<br>" if cause_txt else "") + e(cause["history"]["text"])
        fix = e((i.get("fix") or {}).get("text") or "")
        rows.append(f"<tr class='{i['status']}'><td><span class='tag {i['status']}'>{tone[i['status']]}</span></td>"
                    f"<td>{e(packs.PCB.check(i['check']).label)}</td><td>{e(i['text'])}</td><td>{cause_txt or '–'}</td>"
                    f"<td>{fix or '–'}</td></tr>")  # fmt: skip
    checks = "".join(f"<li><b>{e(c['label'])}</b>: {e(c['explains'])} <span class='n'>{c['found'] or 'pass'}"
                     f"{'' if not c['found'] else ' found'}</span></li>" for c in r["checks"])  # fmt: skip
    summary_by = r["summary"]["by"]
    ai_note = (f"Summary written by {e(summary_by)} from the check results; part ids, part numbers and temperatures in it "
               "were verified against the twin." if summary_by != "Optwin checks" else "Summary generated from the check results.")  # fmt: skip
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Validation report: {e(r["board_name"] or bid)}</title>
<style>
body{{font:14px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#1d2623;margin:40px auto;max-width:1040px;padding:0 24px}}
header{{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:2px solid #17694f;padding-bottom:12px}}
h1{{font-size:24px;margin:0}} .brand{{font-weight:700;color:#17694f;font-size:15px}} .meta{{color:#56635f;font-size:13px}}
.kpis{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:20px 0}}
.kpi{{border:1px solid #dce2de;border-radius:8px;padding:10px 12px}} .kpi b{{display:block;font-size:20px}} .kpi span{{color:#56635f;font-size:12px}}
.summary{{background:#f3f5f2;border-radius:8px;padding:14px 16px;margin:12px 0}} .summary p{{margin:0}} .note{{color:#56635f;font-size:12px;margin-top:6px}}
table{{width:100%;border-collapse:collapse;margin-top:10px;font-size:13px}} th,td{{text-align:left;vertical-align:top;padding:8px;border-bottom:1px solid #e9ede9}}
th{{font-size:12px;color:#56635f;font-weight:600}} .tag{{font-size:11px;font-weight:700;padding:2px 7px;border-radius:10px;white-space:nowrap}}
.tag.fail{{background:#f9e3df;color:#a3301e}} .tag.warn{{background:#fbeed6;color:#8a5a0a}} .tag.info{{background:#eef1ef;color:#56635f}}
ul{{padding-left:18px}} li{{margin:3px 0}} .n{{color:#56635f}} h2{{font-size:16px;margin:26px 0 4px}}
.print{{position:fixed;top:16px;right:16px;padding:8px 14px;border-radius:6px;border:0;background:#17694f;color:#fff;font:inherit;cursor:pointer}}
@media print{{.print{{display:none}} body{{margin:0 auto}} tr{{break-inside:avoid}}}}
</style></head><body><button class="print" onclick="print()">Print or save as PDF</button>
<header><div><div class="brand">Optwin</div><h1>Validation report: {e(r["board_name"] or bid)}</h1>
<div class="meta">Checked by {e(r["by"])} in {r["seconds"]:g} s</div></div>
<div class="meta">{r["counts"]["fail"]} failing, {r["counts"]["warn"]} warnings, {r["counts"]["info"]} notes</div></header>
<div class="kpis"><div class="kpi"><b>{sc["hottest_c"]:g} °C</b><span>Hottest point</span></div>
<div class="kpi"><b>{sc["over_rating"]}</b><span>Parts over their rating</span></div>
<div class="kpi"><b>{sc["near_rating"]}</b><span>Within 10% of rating</span></div>
<div class="kpi"><b>{sc["free_pct"]:g}%</b><span>Free board area</span></div>
<div class="kpi"><b>{sc["violations"]}</b><span>Rule violations</span></div></div>
<div class="summary"><p>{e(r["summary"]["text"])}</p><div class="note">{ai_note}</div></div>
<h2>Findings</h2><table><tr><th></th><th>Check</th><th>Finding</th><th>Cause</th><th>Proposed fix (tested on the twin)</th></tr>
{"".join(rows) or '<tr><td colspan="5">All checks pass.</td></tr>'}</table>
<h2>What was checked</h2><ul>{checks}</ul>
<p class="note">Temperatures come from Optwin's heat model (each part's power spread over distance, plus ambient {r["rules"].get("ambient_c", "")} °C). It is
built for comparing options quickly, not as a replacement for a full thermal simulation. Fixes are moves found by the
placement engine and kept only when the twin shows the finding cleared with no new issue.</p>
</body></html>"""
