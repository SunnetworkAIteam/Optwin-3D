"""The chatbot. It understands a message, calls TOOLS (the calculations in service.py), and explains the results.

AI model (ML_CHAT_MODEL, default Claude Sonnet 5.5; Groq as fallback) picks the tools and writes the answer from the
tool results only. Without any key (or if the AI fails) a built-in reader picks the tool from keywords.
Every reply also carries 'viewer' data: which board to show, which parts to highlight, option boxes to draw in 3D.
"""

import contextlib
import json
import re

from l3d import actor, service
from l3d.ai import guard, llm
from l3d.analysis.advisor import find_type
from l3d.storage import store

MARK = {"ok": "✅", "warn": "⚠️", "fail": "❌", "info": "ℹ️"}
SESSIONS: dict[str, dict] = {}


def session(sid):
    """The in-memory state of one chat (current board, last result), created on first use."""
    return SESSIONS.setdefault(sid, dict(board=None, last=None))


# ------------------------------------------------------------------ resolving words to things
def resolve_board(text, s):
    """The board a tool should act on: the one named in ``text``, else the chat's board, else the latest ready board."""
    if text:
        b = store.find_board(str(text))
        if b:
            return b["id"]
    if s.get("board") and service.ready(s["board"]):
        return s["board"]
    boards = [b for b in store.list_boards() if b["status"] == "ready"]
    return boards[-1]["id"] if boards else None


def resolve_part(bid, text):
    """'#12', '12', 'U3', 'C12', 'the regulator', 'shield can' -> component id on that board."""
    if text is None:
        return None
    t = str(text).strip().lower()
    a = service.analysis(bid)
    comps = a["components"]
    m = re.search(r"#\s*(\d+)|\b(?:part|component|no\.?)\s*(\d+)\b|^(\d+)$", t)
    if m:
        k = int(next(g for g in m.groups() if g))
        if any(c["id"] == k for c in comps):
            return k
    auto = {r["ref"].rstrip("?").lower(): r["id"] for r in service.bom(bid) if r["id"]}
    for tok in re.findall(r"\b[a-z]{1,3}\d{1,4}\b", t):
        for c in comps:
            if (c.get("ref") or "").lower() == tok:
                return c["id"]
        if tok in auto:
            return auto[tok]
    for c in comps:
        if c.get("name") and len(c["name"]) > 3 and c["name"].lower() in t:
            return c["id"]
    from l3d.photo.vision import canonical

    present = {c["type"] for c in comps}
    cands = [canonical(t), find_type(t)]
    if re.search(r"\bcpu\b|processor", t) and not re.search(r"power|eps|connector", t):
        cands = ["cpu socket", "soc"] + cands
    for typ in cands:
        if typ and typ in present:
            same = [c for c in comps if c["type"] == typ]
            return max(same, key=lambda c: (c.get("heat_w") or 0, c["area_mm2"]))["id"]
    words = [w for w in re.findall(r"[a-z]{3,}", t) if w not in ("the", "part", "chip", "with", "from", "board")]
    for c in comps:
        if c.get("name") and any(w in c["name"].lower() for w in words):
            return c["id"]
    return None


def _size(text):
    m = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[x×*]\s*(\d+(?:\.\d+)?)(?:\s*(?:mm)?\s*[x×*]\s*(\d+(?:\.\d+)?))?", text or ""
    )
    return [float(g) for g in m.groups() if g] if m else None


def _label(bid):
    b = store.get_board(bid)
    return f"{b['name']} (PCB {store.board_letter(bid)})"


# ------------------------------------------------------------------ formatting
def _fmt_result(res, title=None):
    L = []
    if title:
        L.append(f"**{title}**\n")
    L.append(f"**{res['verdict']}**")
    if res.get("reasons"):
        L += [""] + [f"- {r}" for r in res["reasons"]]
    if res.get("checks"):
        L += ["", "| Check | | Detail |", "|---|---|---|"] + [
            f"| {c[0]} | {MARK.get(c[1], '')} | {c[2]} |" for c in res["checks"]
        ]
    if res.get("fixes"):
        L += ["", "**To make it work:**"] + [f"- {f}" for f in res["fixes"]]
    opts = res.get("options") or []
    if opts:
        o = opts[0]
        L += [
            "",
            f"**Option 1 (best):** x {o['x_mm']}, y {o['y_mm']} mm, {o['w_mm']} × {o['h_mm']} mm",
            "| Check | | Detail |",
            "|---|---|---|",
        ] + [f"| {c[0]} | {MARK.get(c[1], '')} | {c[2]} |" for c in o["checks"]]
        if len(opts) > 1:
            L.append(
                "\nOther options: "
                + "; ".join(
                    f"**{p['rank']}**: x {p['x_mm']}, y {p['y_mm']} mm (~{p['temp_after_c']:.0f} °C)" for p in opts[1:]
                )
            )
        L.append('\n*Options are shown on the twin. Say "apply option 1" to save it to the model as a new version.*')
    if res.get("spots"):
        L += ["", "| Spot | Size (mm) | °C | What fits |", "|---|---|---|---|"]
        L += [
            f"| S{s['id']} | {s['w_mm']} × {s['h_mm']} | {s['temp_c']} | {', '.join(s['fits'][:6]) or '-'} |"
            for s in res["spots"]
        ]
    return "\n".join(L)


def _viewer(bid, res=None, highlight=None):
    v = dict(board=bid, highlight=list(highlight or []), options=[])
    if res:
        if res.get("target"):
            v["highlight"].append(res["target"])
        if res.get("action", {}).get("target") if isinstance(res.get("action"), dict) else None:
            v["highlight"].append(res["action"]["target"])
        v["options"] = [
            dict(rank=o["rank"], box=o.get("box"), pos=o.get("pos"), x_mm=o["x_mm"], y_mm=o["y_mm"])
            for o in res.get("options", [])
        ]
        if res.get("hits"):
            v["highlight"] += res["hits"]
        if res.get("spots"):
            v["spots"] = True
    return v


# ------------------------------------------------------------------ tools
def t_list_boards(s, **_):
    """Tool: table of every board with status, part count, free space and hottest part."""
    bs = store.list_boards()
    if not bs:
        return dict(
            text="No PCBs yet. Import a capture, CAD model or 3D scan (GLB, STEP, OBJ, STL, PLY or E57) from the Workspace to begin."
        )
    L = ["| PCB | Name | Status | Parts | Free | Hottest |", "|---|---|---|---|---|---|"]
    k = 0
    for b in bs:
        sm = b["summary"] or {}
        letter = chr(ord("A") + k) if b["status"] == "ready" else "-"
        k += b["status"] == "ready"
        L.append(
            f"| {letter} | {b['name']}{' (v' + str(b['version']) + ')' if b['version'] > 1 else ''} | {b['status']} | "
            f"{sm.get('components', '-')} | {sm.get('free_pct', '-')}% | {sm.get('max_temp_c', '-')} °C |"
        )
    return dict(text="\n".join(L))


def t_show_board(s, board=None, **_):
    """Tool: open a board in the viewer and summarise its size, parts and free space."""
    bid = resolve_board(board, s)
    if not bid:
        return dict(text="I couldn't find that PCB.")
    s["board"] = bid
    sm = service.analysis(bid)["summary"]
    return dict(
        text=f"Showing **{_label(bid)}**: {sm['face_size_mm'][0]:.0f} × {sm['face_size_mm'][1]:.0f} mm, {sm['components']} parts on the "
        f"{sm['main_face']} side (+{sm.get('other_side_components', 0)} on the other side), {sm['free_pct']}% free, "
        f"hottest about {sm['max_temp_c']} °C.",
        viewer=_viewer(bid),
    )


def t_get_bom(s, board=None, part_type=None, **_):
    """Tool: the board's parts list (BOM), optionally only one part type."""
    bid = resolve_board(board, s)
    if not bid:
        return dict(text="No PCBs yet. Import one from the Workspace to begin.")
    s["board"] = bid
    rows = service.bom(bid)
    if part_type:
        typ = find_type(part_type.lower()) or part_type.lower()
        rows = [r for r in rows if r["type"] == typ]
    from l3d.analysis import bom as bom_mod

    g = bom_mod.grouped(rows)
    text = (
        f"**BOM of {_label(bid)}: {len(rows)} items**\n\n"
        + bom_mod.grouped_markdown(g)
        + "\n\n"
        + bom_mod.as_markdown(rows, limit=40)
        + "\n\n*Full list in the BOM tab (download CSV).*"
    )
    return dict(
        text=text,
        viewer=_viewer(bid, highlight=[r["id"] for r in rows if r["id"] and part_type]),
        data=dict(count=len(rows), grouped=g),
    )


def t_part_info(s, part, board=None, **_):
    """Tool: everything about one part (size, height, heat, gaps, neighbours)."""
    bid = resolve_board(board, s)
    cid = resolve_part(bid, part)
    if not cid:
        return dict(text=f"I couldn't find '{part}' on {_label(bid)}. Use its number (#12) or reference (U3).")
    c = next(c for c in service.analysis(bid)["components"] if c["id"] == cid)
    L = service.layout(bid)
    nb = L.neighbours(c, 5)
    txt = (
        f"**#{c['id']} {c.get('ref') or ''} {c.get('name') or c['type']}** ({c['type']}, {c.get('type_source')}"
        f"{', ' + format(c['type_confidence'], '.0%') if c.get('type_source') == 'shape match' and c.get('type_confidence') else ''})\n\n"
        f"- Size {c['width_mm']} × {c['length_mm']} × {abs(c['height_mm'])} mm, {c['shape']}, area {c['area_mm2']} mm²\n"
        f"- Position x {c['x_mm']}, y {c['y_mm']} mm; {c.get('edge_gap_mm')} mm from the edge; nearest part {c.get('nearest_gap_mm')} mm\n"
        f"- Heat {c.get('heat_w', 0)} W, about {c.get('temp_est_c')} °C\n"
        + (
            "- Neighbours within 5 mm: "
            + ", ".join(f"#{o['id']} {o.get('ref') or o['type']} ({d} mm)" for o, d in nb[:6])
            if nb
            else ""
        )
    )
    return dict(text=txt, viewer=_viewer(bid, highlight=[cid]))


def t_what_if(s, question, board=None, **_):
    """Tool: answer a free-text layout question (add / move / resize / remove a part) with checked options."""
    bid = resolve_board(board, s)
    if not bid:
        return dict(text="No PCBs yet. Import one from the Workspace to begin.")
    s["board"] = bid
    res, L = service.what_if(bid, question)
    act = res["action"]
    if act["action"] == "add" and act.get("type") in service.LIB and res.get("options"):
        t = service.LIB[act["type"]]
        s["last"] = dict(
            kind="mount",
            board=bid,
            options=res["options"],
            part=dict(
                name=act["type"], type=act["type"], w=t["w"], d=t["d"], h=t["h"], heat_w=t["heat_w"], shape="box"
            ),
        )
    ai = None
    from l3d.analysis.advisor import reason_with_groq

    try:
        ai = reason_with_groq(res, L)
    except Exception:
        ai = None
    text = _fmt_result(res)
    if ai and "error" not in ai:
        text = f"**AI review:** {ai.get('recommendation', '')}\n\n" + text
    return dict(text=text, viewer=_viewer(bid, res), data=res)


def _new_spec(s, bid, with_part=None, with_type=None, with_size=None, scale=None, target=None):
    """What to put in: an uploaded part, a library type, a size, or a scale of the old part."""
    if with_part:
        p = store.find_catalog_part(with_part)
        if p:
            return service.catalog_spec(p)
    c = next(c for c in service.analysis(bid)["components"] if c["id"] == target) if target else None
    typ = (find_type(with_type.lower()) if with_type else None) or (c["type"] if c else None)
    t = service.LIB.get(typ, {})
    size = with_size if isinstance(with_size, list) else _size(with_size) if with_size else None
    if size:
        w, d = size[0], size[1]
        h = size[2] if len(size) > 2 else (abs(c["height_mm"]) if c and typ == c["type"] else t.get("h", 1.0))
    elif scale and c:
        w, d, h = c["width_mm"] * scale, c["length_mm"] * scale, abs(c["height_mm"])
    elif typ and t and (not c or typ != c["type"]):
        w, d, h = t["w"], t["d"], t["h"]
    else:
        return None
    heat = (c.get("heat_w", 0) if c and typ == c["type"] else t.get("heat_w", 0.0)) or 0.0
    return dict(name=f"{w:g}×{d:g} mm {typ}", type=typ, w=w, d=d, h=h, heat_w=heat, shape="box")


def t_replace_part(s, part, board=None, with_part=None, with_type=None, with_size=None, scale=None, **_):
    """Tool: check replacing a part with another part, type or size (fit, space, height, heat, rules)."""
    bid = resolve_board(board, s)
    cid = resolve_part(bid, part)
    if not cid:
        return dict(text=f"Which part on {_label(bid)}? I couldn't find '{part}'. Use #number or reference (U3).")
    new = _new_spec(s, bid, with_part, with_type, with_size, scale, cid)
    if not new:
        return dict(
            text='Replace it with what? Give a size ("with a 19x19 chip"), a part type, or an uploaded part\'s name.'
        )
    res, _L = service.replace(bid, cid, new)
    s["board"] = bid
    if res.get("options"):
        s["last"] = dict(kind="mount", board=bid, options=res["options"], part=new)
    return dict(text=_fmt_result(res, f"Replace on {_label(bid)}"), viewer=_viewer(bid, res), data=res)


def t_mount_part(s, part=None, board=None, near=None, side=None, **_):
    """Tool: where an uploaded single part can be mounted on the board."""
    bid = resolve_board(board, s)
    p = store.find_catalog_part(part or "it")
    if not p:
        return dict(text="Upload the part first (**Upload part**: its 3D model), then ask where to mount it.")
    spec = service.catalog_spec(p)
    near_t = find_type(near.lower()) if near else None
    res, _L = service.mount(bid, spec, near_t, side)
    s["board"] = bid
    s["last"] = dict(kind="mount", board=bid, options=res.get("options", []), part=spec)
    return dict(text=_fmt_result(res, f"Mount {p['name']} on {_label(bid)}"), viewer=_viewer(bid, res), data=res)


def t_compare(s, board_a=None, board_b=None, **_):
    """Tool: compare two boards (defaults to the two most recent ready boards)."""
    boards = [b for b in store.list_boards() if b["status"] == "ready"]
    a = resolve_board(board_a, s) if board_a else (boards[-2]["id"] if len(boards) > 1 else None)
    b = (
        store.find_board(board_b)["id"]
        if board_b and store.find_board(board_b)
        else (next((x["id"] for x in reversed(boards) if x["id"] != a), None))
    )
    if not a or not b or a == b:
        return dict(text='I need two PCBs to compare. Add another one, or name them: "compare PCB A and PCB B".')
    r = service.compare(a, b)
    txt = (
        f"**Compare {_label(a)} vs {_label(b)}**\n\n" + r["markdown"] + "\n\n" + "\n".join(f"- {n}" for n in r["notes"])
    )
    return dict(text=txt, viewer=dict(board=a, compare=b, highlight=[], options=[]), data=r)


def t_swap(s, part_a, board_b, part_b, board_a=None, **_):
    """Tool: check putting a part from one board in place of a part on another."""
    a = resolve_board(board_a, s)
    bb = store.find_board(board_b) if board_b else None
    if not bb:
        return dict(text=f"I couldn't find PCB '{board_b}'.")
    ca, cb = resolve_part(a, part_a), resolve_part(bb["id"], part_b)
    if not ca or not cb:
        return dict(
            text=f"I couldn't find {'the part on ' + _label(a) if not ca else 'the part on ' + _label(bb['id'])}."
        )
    res, _L = service.swap(a, ca, bb["id"], cb)
    s["board"] = a
    return dict(
        text=_fmt_result(res, f"Put {_label(bb['id'])}'s part #{cb} on {_label(a)} in place of #{ca}"),
        viewer=_viewer(a, res),
        data=res,
    )


def t_riser(s, board=None, width_mm=6.35, height_mm=6.35, apply=False, **_):
    """Tool: check (or, with ``apply``, add) a riser around the board edge."""
    bid = resolve_board(board, s)
    if apply:
        nb = service.apply_riser(bid, float(width_mm or 6.35), float(height_mm or 6.35))
        s["board"] = nb
        return dict(
            text=f"Adding a {float(width_mm or 6.35):g} mm riser to {_label(bid)}. The new version is being analysed now "
            f'(it appears in your PCB list; then ask "compare" to see the before and after).',
            viewer=dict(board=nb, pending=True, highlight=[], options=[]),
        )
    res, _L = service.riser_check(bid, float(width_mm or 6.35))
    s["last"] = dict(kind="riser", board=bid, width=float(width_mm or 6.35), height=float(height_mm or 6.35))
    return dict(
        text=_fmt_result(res, f"Riser on {_label(bid)}")
        + '\n\n*Say "apply the riser" to add it to the 3D model as a new version.*',
        viewer=_viewer(bid, res),
        data=res,
    )


def t_apply(s, option=1, **_):
    """Tool: apply the last checked option (a mount position or a riser) as a new board version."""
    last = s.get("last")
    if not last:
        return dict(text="There is nothing to apply yet: ask where to mount a part, or about a riser, first.")
    if last["kind"] == "riser":
        return t_riser(s, board=last["board"], width_mm=last["width"], height_mm=last["height"], apply=True)
    opts = last.get("options") or []
    o = next((o for o in opts if o["rank"] == int(option or 1)), None)
    if not o:
        return dict(text=f"There is no option {option}.")
    nb = service.apply_option(last["board"], o, last["part"])
    s["board"] = nb
    return dict(
        text=f"Adding **{last['part']['name']}** at option {o['rank']} (x {o['x_mm']}, y {o['y_mm']} mm) to "
        f'{_label(last["board"])}. The new version is being analysed now; ask "compare" to see before vs after.',
        viewer=dict(board=nb, pending=True, highlight=[], options=[]),
    )


def t_rename(s, part, new_type=None, new_name=None, board=None, **_):
    """Tool: correct a part's type and/or name."""
    bid = resolve_board(board, s)
    cid = resolve_part(bid, part)
    if not cid:
        return dict(text=f"I couldn't find '{part}'.")
    typ = (find_type(new_type.lower()) or new_type.lower()) if new_type else None
    if typ and typ not in service.LIB:
        return dict(text=f"I don't know the part type '{new_type}'. Known types: {', '.join(service.LIB)}.")
    c = service.rename(bid, cid, typ, new_name)
    return dict(
        text=f"Saved: #{cid} is now **{c.get('name') or c['type']}** ({c['type']}). Heat and BOM updated; this correction is stored.",
        viewer=_viewer(bid, highlight=[cid]),
    )


def t_list_parts(s, **_):
    """Tool: table of uploaded single parts."""
    ps = store.list_catalog()
    if not ps:
        return dict(text="No single parts uploaded yet. Use **Upload part** with the part's 3D model.")
    L = ["| Part | Type | Size W×D×H (mm) | Heat |", "|---|---|---|---|"]
    L += [f"| {p['name']} | {p['type']} | {p['w']:g} × {p['d']:g} × {p['h']:g} | {p['heat_w']:g} W |" for p in ps]
    return dict(text="\n".join(L))


def t_alternatives(s, part, board=None, **_):
    """Tool: catalog alternatives for a part, each checked on this board."""
    bid = resolve_board(board, s)
    cid = resolve_part(bid, part)
    if not cid:
        return dict(text=f"I couldn't find '{part}' on {_label(bid)}.")
    r = service.alternatives(bid, cid)
    if not r["rows"]:
        return dict(
            text=f"No alternatives in the catalog for a {r['current']['type']} yet. Add some in the Alternatives tab.",
            viewer=_viewer(bid, highlight=[cid]),
        )
    L = [
        f"**Alternatives for #{cid} ({r['current']['type']}, {r['current']['size']} mm, ~{r['current']['temp_c']} °C)** — "
        f"{r['total']} options in the catalog ({r['function']})",
        "",
        "| Option | Size W×D×H mm | Space saved | Height | Heat | Est. °C | Fits in place | Verdict |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for x in r["rows"]:
        L.append(
            f"| {x['name']} | {x['size']} | {x['area_saved_mm2']:+.0f} mm² | {x['height_change_mm']:+.1f} mm | {x['heat_w']:g} W | "
            f"{x['T_new']:.0f} | {'yes' if x['fits'] else 'no'} | {x['answer']} |"
        )
    best = r["rows"][0]
    L += [
        "",
        f"**Best fit:** {best['name']} — {best['answer']}"
        + (f"; watch: {'; '.join(best['problems'])}" if best["problems"] else "")
        + ".",
        "",
        f'*Values are typical (catalog); verify with the datasheet. Say "replace #{cid} with <option>" for the full check.*',
    ]
    s["board"] = bid
    return dict(text="\n".join(L), viewer=_viewer(bid, highlight=[cid]), data=r)


def t_look(s, question, board=None, part=None, **_):
    """Tool: ask the vision model about something only the photo shows (markings, labels)."""
    bid = resolve_board(board, s)
    cid = resolve_part(bid, part) if part else None
    try:
        ans = service.look(bid, question, cid)
    except Exception as e:
        return dict(text=f"Close-up analysis is unavailable right now ({e}).")
    return dict(text=ans, viewer=_viewer(bid, highlight=[cid] if cid else []))


def t_board_size(s, w_mm, l_mm, board=None, **_):
    """Tool: set a photo board's real size in mm and re-measure every part."""
    bid = resolve_board(board, s)
    if not service.detections(bid):
        return dict(text="This PCB was imported from a 3D model, so its dimensions are already exact.")
    sm = service.edit_parts(bid, [dict(op="board_size", w_mm=w_mm, l_mm=l_mm)])
    return dict(
        text=f"PCB size set to {float(w_mm):g} × {float(l_mm):g} mm. All components re-measured: {sm['components']} components, "
        f"{sm['free_pct']}% available area.",
        viewer=dict(board=bid, reload=True, highlight=[], options=[]),
    )


def t_delete(s, part, board=None, **_):
    """Tool: delete a wrongly detected part from a photo board."""
    bid = resolve_board(board, s)
    cid = resolve_part(bid, part)
    if not cid or not service.detections(bid):
        return dict(
            text="Components can only be deleted on PCBs imported from a 2D capture (3D models are measured directly)."
        )
    service.edit_parts(bid, [dict(op="delete", id=cid)])
    return dict(
        text=f"Deleted #{cid}. The 3D model and analysis are updated.",
        viewer=dict(board=bid, reload=True, highlight=[], options=[]),
    )


def t_panel(s, question, board=None, **_):
    """Ask the expert personas (thermal, manufacturing, reliability) about a board."""
    from l3d.twin import service as twin

    bid = resolve_board(board, s)
    res = twin.ask_panel(bid, question)
    text = "\n\n".join(f"**{a['icon']} {a['title']}:** {a['answer']}" for a in res["answers"])
    return dict(text=f"{text}\n\n**Panel's next steps:** {res['combined']}", viewer=_viewer(bid))


TOOLS = {
    "expert_panel": t_panel,
    "alternatives": t_alternatives,
    "look_at_board": t_look,
    "set_board_size": t_board_size,
    "delete_part": t_delete,
    "list_boards": t_list_boards,
    "show_board": t_show_board,
    "get_bom": t_get_bom,
    "part_info": t_part_info,
    "what_if": t_what_if,
    "replace_part": t_replace_part,
    "mount_part": t_mount_part,
    "compare_boards": t_compare,
    "swap_part": t_swap,
    "riser": t_riser,
    "apply_option": t_apply,
    "rename_part": t_rename,
    "list_uploaded_parts": t_list_parts,
}

_S = {"type": "string"}
SCHEMAS = [
    ("list_boards", "List all stored boards (A, B, C...) with status and key numbers.", {}),
    ("show_board", "Show/switch to a board in the 3D viewer.", {"board": _S}),
    ("get_bom", "Bill of materials: every part of a board (optionally one part type).", {"board": _S, "part_type": _S}),
    ("part_info", "Details of one part: size, position, heat, neighbours.", {"board": _S, "part": _S}),
    (
        "what_if",
        "Free space, add a library part, move, resize (smaller/bigger), remove, heatsink. Pass the user's question.",
        {"board": _S, "question": _S},
    ),
    (
        "replace_part",
        "Replace a part with another: an uploaded part (with_part), a part type (with_type), a size "
        "'WxD' or 'WxDxH' mm (with_size) or a scale (0.7 = 30% smaller). Checks fit, heat, neighbours, height, rules.",
        {"board": _S, "part": _S, "with_part": _S, "with_type": _S, "with_size": _S, "scale": {"type": "number"}},
    ),
    (
        "mount_part",
        "Where to mount an uploaded single part on a board (top options with checks).",
        {"board": _S, "part": _S, "near": _S, "side": _S},
    ),
    ("compare_boards", "Compare two stored boards.", {"board_a": _S, "board_b": _S}),
    (
        "swap_part",
        "Put a part from board B onto board A in place of a part on A (mix and match).",
        {"board_a": _S, "part_a": _S, "board_b": _S, "part_b": _S},
    ),
    (
        "riser",
        "Check (apply=false) or add (apply=true) a riser frame on the board edges (default 6.35 mm = 1/4 inch).",
        {"board": _S, "width_mm": {"type": "number"}, "height_mm": {"type": "number"}, "apply": {"type": "boolean"}},
    ),
    (
        "apply_option",
        "Apply a suggested option (mount the part there) as a new board version.",
        {"option": {"type": "integer"}},
    ),
    (
        "rename_part",
        "User correction of a part's type or name (e.g. '#7 is the BIOS chip').",
        {"board": _S, "part": _S, "new_type": _S, "new_name": _S},
    ),
    ("list_uploaded_parts", "List single parts the user uploaded.", {}),
    (
        "alternatives",
        "Alternative parts / SKUs (other vendors or sizes, e.g. Intel vs AMD socket, DDR5 SO-DIMM, M.2 2242) for a part: "
        "space saved, height, heat, fits in place.",
        {"board": _S, "part": _S},
    ),
    (
        "look_at_board",
        "Look at the board photo (or one part's close-up) to answer what the measurements cannot "
        "(printed text, brand, colour, condition).",
        {"board": _S, "part": _S, "question": _S},
    ),
    (
        "set_board_size",
        "Set the real board size in mm (photo boards) so every part is measured exactly.",
        {"board": _S, "w_mm": {"type": "number"}, "l_mm": {"type": "number"}},
    ),
    ("delete_part", "Delete a wrongly detected part (photo boards).", {"board": _S, "part": _S}),
    (
        "expert_panel",
        "Ask the expert panel (thermal engineer, manufacturing engineer, reliability engineer) for their views on "
        "a board, from the twin's facts.",
        {"board": _S, "question": _S},
    ),
]
REQUIRED = {
    "expert_panel": ["question"],
    "alternatives": ["part"],
    "look_at_board": ["question"],
    "set_board_size": ["w_mm", "l_mm"],
    "delete_part": ["part"],
    "part_info": ["part"],
    "what_if": ["question"],
    "replace_part": ["part"],
    "swap_part": ["part_a", "board_b", "part_b"],
    "rename_part": ["part"],
}


def run_tool(s, name, args):
    """Run one tool by name with the model's arguments; errors become a friendly message instead of an exception."""
    try:
        return TOOLS[name](s, **{k: v for k, v in (args or {}).items() if v not in (None, "")})
    except StopIteration:
        return dict(text="I couldn't find that part or PCB.")
    except Exception as e:
        return dict(text=f"That didn't work: {type(e).__name__}: {e}")


# ------------------------------------------------------------------ built-in reader (no Groq)
def route(msg):
    """Built-in keyword router: map a message to ``(tool name, arguments)`` when no AI model is available."""
    q = msg.lower().strip()
    if re.search(r"\b(expert panel|panel|experts?|thermal engineer|manufacturing engineer|reliability engineer)\b", q):
        return "expert_panel", dict(question=msg)
    m = re.search(
        r"^(?:look at|read|what is written on|what does it say on)\s*(?:part\s*)?(#\s*\d+|\b[a-z]{1,4}\d{1,4}\b)?", q
    )
    if m and m.group(0).strip():
        return "look_at_board", dict(part=m.group(1), question=msg)
    m = re.search(
        r"(alternatives?|alternate|other options?|skus?|cheaper|smaller options?|other vendors?|equivalents?)\s*(?:parts?\s*)?(?:for|to|of|on)?\s*(.+?)[?.!]*$",
        q,
    )
    if m and m.group(2).strip():
        return "alternatives", dict(part=m.group(2))
    m = re.search(r"board (?:size|is)\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*[x×*]\s*(\d+(?:\.\d+)?)", q)
    if m:
        return "set_board_size", dict(w_mm=float(m.group(1)), l_mm=float(m.group(2)))
    m = re.search(r"^(?:delete|remove the detection)\s+(#\s*\d+)", q)
    if m:
        return "delete_part", dict(part=m.group(1))
    m = re.search(r"(?:apply|use|go with|take)\s+(?:the\s+)?option\s*(\d)", q)
    if m:
        return "apply_option", dict(option=int(m.group(1)))
    if "riser" in q:
        return "riser", dict(
            apply=bool(re.search(r"\b(apply|add it|create|go ahead|do it|make it)\b", q)) or q.startswith("apply"),
            width_mm=float(re.search(r"(\d+(?:\.\d+)?)\s*mm", q).group(1))
            if re.search(r"(\d+(?:\.\d+)?)\s*mm", q)
            else 6.35,
        )
    if re.search(r"\b(list|show|which|my|all)\b.*\bboards\b|^boards$", q):
        return "list_boards", {}
    if re.search(r"uploaded parts|my parts|part catalog|catalogue", q):
        return "list_uploaded_parts", {}
    m = re.search(r"compare\s+(.+?)\s+(?:and|with|vs\.?|to)\s+(.+?)[?.]*$", q)
    if m:
        return "compare_boards", dict(board_a=m.group(1).strip(), board_b=m.group(2).strip())
    if q.startswith("compare"):
        return "compare_boards", {}
    m = re.search(
        r"(?:replace|swap)\s+(.+?)\s+(?:on|in|of)\s+(board\s*\w+|[\w\- ]+?)\s+(?:with|by|for)\s+(.+?)\s+(?:from|of|on)\s+(board\s*\w+|[\w\-]+)",
        q,
    )
    if m:
        return "swap_part", dict(part_a=m.group(1), board_a=m.group(2), part_b=m.group(3), board_b=m.group(4))
    m = re.search(r"(?:replace|swap)\s+(.+?)\s+(?:with|by|for)\s+(.+?)\s+from\s+(board\s*\w+|[\w\-]+)", q)
    if m:
        return "swap_part", dict(part_a=m.group(1), part_b=m.group(2), board_b=m.group(3))
    m = re.search(r"(?:replace|swap|change)\s+(.+?)\s+(?:with|by|for|to)\s+(.+?)[?.]*$", q)
    if m:
        tgt, new = m.group(1), m.group(2)
        size = _size(new)
        p = (
            store.find_catalog_part(new)
            if re.search(r"uploaded|the one|\bit\b|part b|new part", new) or not (size or find_type(new))
            else None
        )
        return "replace_part", dict(
            part=tgt,
            with_part=p["name"] if p else None,
            with_type=new if find_type(new) else None,
            with_size=new if size else None,
        )
    m = re.search(r"(#\s*\d+|\b[a-z]{1,3}\d{1,4}\b)\s+is\s+(?:a|an|the)?\s*(.+?)[.!]*$", q)
    if m and not re.search(r"\b(free|hot|where|how)\b", q):
        new = m.group(2)
        return "rename_part", dict(part=m.group(1), new_type=new if find_type(new) else None, new_name=new)
    if re.search(
        r"\b(bom|bill of materials?)\b|(list|show|give).*(parts|components)|how many parts|what parts|all the parts", q
    ):
        typ = None
        mm = re.search(r"(?:all|list|show)\s+(?:the\s+)?([a-z .\-]+?)s\b", q)
        if mm and find_type(mm.group(1)) and not re.search(r"\b(parts|components)\b", mm.group(1)):
            typ = mm.group(1)
        return "get_bom", dict(part_type=typ)
    if re.search(
        r"(where|can i).*(mount|place|put|fit|insert).*(uploaded|this part|the part|it\b|part b|new part)|^mount", q
    ) or (store.list_catalog() and re.search(r"\b(mount|insert)\b", q)):
        near = re.search(r"near (?:the )?([a-z0-9 .\-]+?)(?:\?|$|,| on )", q)
        side = next(
            (x for x in ("left", "right", "top", "bottom", "edge", "corner", "centre") if re.search(rf"\b{x}\b", q)),
            None,
        )
        name = re.search(r"(?:mount|place|put|insert)\s+(?:the\s+)?(.+?)(?:\s+on|\s+near|\?|$)", q)
        return "mount_part", dict(part=name.group(1) if name else "it", near=near.group(1) if near else None, side=side)
    m = re.search(r"(?:show|open|switch to|use)\s+(board\s*\w+|[\w\-]+)", q)
    if m and not re.search(r"free|space|option", q):
        return "show_board", dict(board=m.group(1))
    m = re.search(
        r"(?:what is|tell me about|details of|info on|about)\s+(#\s*\d+|\b[a-z]{1,3}\d{1,4}\b|the [a-z ]+)", q
    )
    if m:
        return "part_info", dict(part=m.group(1))
    return "what_if", dict(question=msg)


# ------------------------------------------------------------------ AI agent (Claude / Groq)
SYSTEM = (
    "You are the assistant inside a circuit-board layout product. Users upload boards (photos, CAD/3D models, 3D scans) "
    "and single parts. Use the tools for every fact: parts, sizes, free space, temperatures, fits, alternatives. NEVER invent "
    "numbers, parts or boards; only use numbers returned by tools. Boards are A, B, C... in upload order, or by name. Parts are "
    "'#12', a reference like 'U3', or a type. 'It' / 'the part I uploaded' = the last uploaded part. Structure every answer in two parts. First a line '**Summary**' with 2 or 3 sentences: the direct answer or verdict with the key number. Then a line '**Details**' with the full answer: verdict "
    "first, then the key reasons with numbers (space, heat, cooling, electrical, assembly), then what to do. Temperatures and "
    "catalog values are typical estimates; say so when it matters. Keep tables from the tools when they help. "
    "Context.selected_part is the part the user has selected on the twin ('this part'); mention parts as '#id' so the "
    "twin can fly to them. For opinions across fields (heat, cost, manufacturing, reliability) use expert_panel. "
    'Wording: always call an uploaded board a \'PCB\' ("this PCB", "your PCBs", "the PCB edge") and a part a '
    "'component'. Never use the words 'board', 'photo' or 'image' in replies; say 'PCB' and 'capture' instead. Use a "
    "professional tone and American English."
)

COMPARE_SYSTEM = (
    "\nThe user is on the Compare page. Context.comparing holds two runs, A and B (two AI runs of one board, or two "
    "different boards): their numbers and every part difference, already calculated. Here 'A' and 'B' mean these two "
    "runs, not boards by upload order. Answer comparison questions from Context.comparing; use tools only for details it "
    "does not hold. Write parts as 'A#12' or 'B#7' so both 3D views can show them. Lead with the answer, then the numbers."
)
COMPARE_LIST_MAX = 40  # parts listed per difference kind in the context (counts are always exact)


def compare_facts(a, b):
    """Everything the assistant may use about two compared runs: quality, accuracy, cost, time and part differences."""
    from l3d.twin import service as twin  # the twin layer imports this module's neighbours; import late

    r = twin.compare_runs(a, b)
    d = r["diff"]
    keep = ("name", "model", "quality", "accuracy", "cost_usd", "analysis_sec")

    def parts(items, side=None):
        out = [(f"#{p[side]['id']} {p[side]['name']}" if side else f"#{p['id']} {p['name']}") for p in items]
        return dict(count=len(items), parts=out[:COMPARE_LIST_MAX])

    return dict(
        same_input=r["same_input"],
        A={k: r["a"].get(k) for k in keep} | dict(id=a),
        B={k: r["b"].get(k) for k in keep} | dict(id=b),
        share_in_common=d["agreement"],
        in_both=parts(d.get("both", []), "a"),
        only_in_A=parts(d["only_a"]),
        only_in_B=parts(d["only_b"]),
        named_differently=[
            f"A#{e['a']['id']} {e['a']['type']} vs B#{e['b']['id']} {e['b']['type']}" for e in d["renamed"]
        ][:COMPARE_LIST_MAX],
        moved_or_resized=[f"A#{e['a']['id']} {e['a']['name']}: moved {e.get('shift_mm')} mm" for e in d["moved"]][
            :COMPARE_LIST_MAX
        ],
        board_summary=r["summary"].get("markdown"),
    )


def compare_brief(a, b):
    """A written comparison from the facts alone (used when no AI model is configured)."""
    f = compare_facts(a, b)
    qa, qb = f["A"]["quality"] or {}, f["B"]["quality"] or {}
    share = f["share_in_common"]
    lines = [
        f"**A: {f['A']['name']}** has {qa.get('parts')} parts; **B: {f['B']['name']}** has {qb.get('parts')}.",
        f"- In both: {f['in_both']['count']} parts"
        + (f" ({round(share * 100)}% in common)" if share is not None else ""),
        f"- Only in A: {f['only_in_A']['count']}, only in B: {f['only_in_B']['count']}",
    ]
    if f["same_input"]:
        lines.append(
            f"- Named differently: {len(f['named_differently'])}, moved or resized: {len(f['moved_or_resized'])}"
        )
    return "\n".join(lines)


def _agent_model():

    m = llm.role_model("chat")
    if llm.available(m):
        return m
    if llm.available("openai/gpt-oss-120b"):
        return "openai/gpt-oss-120b"
    return None


def _ai_chat(s, msg, sid):
    """The AI agent's answer (with tools), or ``(None, None)`` when no chat model is configured."""
    model = _agent_model()
    if not model:
        return None, None
    boards = [
        dict(
            letter=store.board_letter(b["id"]),
            id=b["id"],
            name=b["name"],
            parts=(b["summary"] or {}).get("components"),
            source=(b["summary"] or {}).get("source", "3d"),
        )
        for b in store.list_boards()
        if b["status"] == "ready"
    ]
    ctx = dict(
        boards=boards,
        current_board=s.get("board"),
        selected_part=f"#{s['part']}" if s.get("part") is not None else None,
        layer_on_screen=s.get("layer"),
        uploaded_parts=[p["name"] for p in store.list_catalog()],
        last_suggestion=(s.get("last") or {}).get("kind"),
    )
    system = SYSTEM
    if s.get("compare"):
        ctx["comparing"] = compare_facts(*s["compare"])
        system += COMPARE_SYSTEM
    hist = [{"role": h["role"], "content": h["content"][:1500]} for h in store.history(sid, 8)]
    last = {}

    def execute(name, args):
        """Run a tool for the AI agent and keep its full result for the viewer."""
        r = run_tool(s, name, args)
        last.update(r)
        return r["text"]

    text, results = llm.run_agent(
        model,
        system + "\nContext: " + json.dumps(ctx, default=str),
        hist,
        msg,
        [(n, d, p, REQUIRED.get(n, [])) for n, d, p in SCHEMAS],
        execute,
    )
    s["evidence"] = "\n".join(str(r) for r in results or []) + "\n" + json.dumps(ctx, default=str)
    if not text and results:
        text = results[-1]
    elif results and last.get("text") and last["text"] not in text:
        text += "\n\n<details><summary>Calculated details</summary>\n\n" + last["text"] + "\n\n</details>"
    return dict(text=text, viewer=last.get("viewer")), model


_THIS_PART = re.compile(r"\b(this|that|the selected|selected|the highlighted)\s+(part|component|one|chip)\b", re.I)


def with_selection(msg, part=None):
    """Make "this part" in a question mean the part selected on the twin (``#id``)."""
    if part is None:
        return msg
    return _THIS_PART.sub(f"#{part}", msg)


def chat(msg, sid="default", board=None, part=None, layer=None, compare=None):
    """Answer one chat message: AI agent with tools when a model is configured, otherwise the built-in router.

    ``part`` is the part selected on the twin ("this part"); ``layer`` the overlay on screen; ``compare`` the two run
    ids open on the Compare page, so questions are answered about that comparison. Every message and
    answer is saved to the store. Returns ``dict(text, viewer?, data?, by, focus?)``.
    """
    s = session(sid)
    if board:
        s["board"] = board
    s["part"], s["layer"] = part, layer
    s["compare"] = list(compare) if compare and len(compare) == 2 else None
    asked = msg
    feature = "part chat" if part is not None else "assistant"
    verdict = guard.check_input(asked)
    if not verdict.allowed:
        return _blocked(s, sid, asked, verdict, feature, part)
    msg = with_selection(msg, part)
    out, by = None, "built-in reader"
    s["evidence"] = ""
    try:
        with llm.tagged(session=sid, board=s.get("board"), feature=feature):  # count this answer's AI calls
            out, model = _ai_chat(s, msg, sid)
        if out:
            by = model
    except Exception as e:
        out = None
        by = f"built-in reader (AI failed: {type(e).__name__}: {str(e)[:80]})"
    finally:
        calls = []
        with contextlib.suppress(Exception):
            calls = [c for c in service.save_llm_log() if c.get("request_id") in (None, actor.request_id())]
    flags = []
    if out and calls:  # an AI wrote this answer: check it against the twin before showing it
        flags = guard.check_output(out.get("text") or "", s.get("board"), s.get("evidence") or "", asked)
        if flags:
            out["text"] = (out.get("text") or "") + guard.flag_note(flags)
    if not out and s["compare"]:
        out = dict(text=compare_brief(*s["compare"]))
    if not out:
        name, args = route(msg)
        with llm.tagged(session=sid, board=s.get("board")):
            out = run_tool(s, name, args)
    vb = (out.get("viewer") or {}).get("board") or s.get("board")
    store.log_chat(sid, "user", asked, board=vb)
    store.log_chat(sid, "assistant", out["text"], meta=dict(by=by), board=vb)
    out["by"] = by
    out.setdefault("viewer", None)
    out["focus"] = _first_part_mentioned(out, s.get("board"))
    out["guard"] = dict(checked=True, input_ms=verdict.ms, rails=verdict.rails, flags=flags)
    _trail_answer(s, sid, asked, feature, part, by, calls, flags, verdict)
    return out


def _blocked(s, sid, asked, verdict, feature, part):
    """A message the input rails stopped: answer with the reason, save it to the chat and the audit trail."""
    from l3d.twin import trail

    text = guard.blocked_message(verdict.kind)
    vb = s.get("board")
    store.log_chat(sid, "user", asked, board=vb)
    store.log_chat(sid, "assistant", text, meta=dict(by="Optwin safety rules", blocked=verdict.kind), board=vb)
    trail.record("guardrail.blocked", f"Blocked in the {feature}: {verdict.kind.replace('_', ' ')} ({verdict.by})", vb,
                 part, after=dict(message=asked[:500]), source=verdict.by,
                 detail=dict(session=sid, verdict=verdict.as_dict()))  # fmt: skip
    return dict(text=text, viewer=None, by="Optwin safety rules", focus=None,
                guard=dict(blocked=True, kind=verdict.kind, by=verdict.by, input_ms=verdict.ms, rails=verdict.rails))  # fmt: skip


def _trail_answer(s, sid, asked, feature, part, by, calls, flags, verdict):
    """Audit trail: an AI answer, with what it cost and how the safety checks went."""
    if not calls:
        return
    from l3d.twin import trail

    bid = s.get("board")
    cost = sum(c.get("cost_usd") or 0 for c in calls)
    toks = sum((c.get("tokens_in") or 0) + (c.get("tokens_out") or 0) for c in calls)
    detail = dict(session=sid, question=asked[:500], calls=[c["id"] for c in calls], tokens=toks,
                  cost_usd=round(cost, 5), rails=verdict.rails, input_ms=verdict.ms)  # fmt: skip
    trail.record("ai.answer", f"{feature.capitalize()} answered with {by}: {toks:,} tokens, ${cost:.4f}", bid, part,
                 source=by, detail=detail)  # fmt: skip
    if flags:
        trail.record("guardrail.flagged", f"{len(flags)} unverified item(s) marked in the answer: "
                     + ", ".join(f["value"] for f in flags), bid, part, after=dict(flags=flags), source="grounding",
                     detail=dict(session=sid))  # fmt: skip


def _first_part_mentioned(out, bid):
    """The part the answer is about (first highlighted, else the first '#id' in the text), for the camera to fly to."""
    viewer = out.get("viewer") or {}
    if viewer.get("highlight"):
        return viewer["highlight"][0]
    if not bid or not service.ready(bid):
        return None
    ids = {c["id"] for c in service.analysis(bid)["components"]}
    for m in re.finditer(r"#(\d+)\b", out.get("text") or ""):
        if int(m.group(1)) in ids:
            return int(m.group(1))
    return None
