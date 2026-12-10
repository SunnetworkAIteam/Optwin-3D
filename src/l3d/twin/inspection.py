"""Inspection: compare a new photo of a board against its digital twin and flag what is wrong.

    1. Align   the new photo to the twin's photo (ORB features + homography), so framing, zoom and a small
               rotation do not matter.
    2. Compare every twin part's area in both photos (colour difference in Lab, structure by correlation):
               missing part, damaged / discoloured (possible burn), or changed.
    3. Detect  (full mode only) parts in the new photo with the AI and match them to the twin: a different part
               fitted, a part shifted, or something extra on the board.

Quick mode (1 + 2) needs no AI and costs nothing; full mode adds step 3.
"""

from __future__ import annotations

import io
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

MAX_SIDE = 1600
MIN_MATCHES = 25
MISSING_SCORE = 0.35  # structure correlation below this, with a big colour change, means the part is gone
CHANGED_DE = 22.0  # mean colour difference (ΔE) that counts as changed
BURN_DL = -18.0  # darker by this much lightness counts as discoloured / burnt
SHIFT_FRACTION = 0.25  # a shift above 25 % of the part's size counts as misplaced
SEVERITY = {
    "missing": "fail",
    "wrong part": "fail",
    "damaged": "fail",
    "shifted": "warn",
    "changed": "warn",
    "extra": "warn",
}


def _cv():
    import cv2

    return cv2


def _small(img: Image.Image) -> tuple[np.ndarray, float]:
    k = min(1.0, MAX_SIDE / max(img.size))
    im = img.convert("RGB")
    if k < 1:
        im = im.resize((int(img.width * k), int(img.height * k)), Image.Resampling.LANCZOS)
    return np.asarray(im), k


def align(reference: Image.Image, new: Image.Image) -> dict[str, Any]:
    """Warp ``new`` onto ``reference``. Returns the warped image (RGB array), the homography and match quality."""
    cv2 = _cv()
    ref, _ = _small(reference)
    cur, _ = _small(new)
    g1 = cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY)
    g2 = cv2.cvtColor(cur, cv2.COLOR_RGB2GRAY)
    orb = cv2.ORB_create(5000)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    H, inliers, method = None, 0, "same framing assumed"
    if d1 is not None and d2 is not None and len(k1) > MIN_MATCHES and len(k2) > MIN_MATCHES:
        matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        pairs = matcher.knnMatch(d2, d1, k=2)
        good = [m for m, *rest in pairs if rest and m.distance < 0.75 * rest[0].distance]
        if len(good) >= MIN_MATCHES:
            src = np.array([k2[m.queryIdx].pt for m in good], np.float32).reshape(-1, 1, 2)
            dst = np.array([k1[m.trainIdx].pt for m in good], np.float32).reshape(-1, 1, 2)
            H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
            inliers = int(mask.sum()) if mask is not None else 0
            if H is not None and inliers >= MIN_MATCHES:
                method = f"aligned on {inliers} matching features"
            else:
                H = None
    if H is None:
        warped = cv2.resize(cur, (ref.shape[1], ref.shape[0]), interpolation=cv2.INTER_AREA)
    else:
        warped = cv2.warpPerspective(cur, H, (ref.shape[1], ref.shape[0]), borderMode=cv2.BORDER_REPLICATE)
    return dict(reference=ref, warped=warped, homography=H, inliers=inliers, method=method)


def _region(arr: np.ndarray, box: list[float], pad: float = 0.0) -> np.ndarray:
    h, w = arr.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = (x2 - x1) * pad, (y2 - y1) * pad
    c0, c1 = max(0, int((x1 - bw) * w)), min(w, int(np.ceil((x2 + bw) * w)))
    r0, r1 = max(0, int((y1 - bh) * h)), min(h, int(np.ceil((y2 + bh) * h)))
    return arr[r0:r1, c0:c1]


def compare_part(ref: np.ndarray, cur: np.ndarray, box: list[float]) -> dict[str, float] | None:
    """Colour and structure difference of one part's area in two aligned photos (``None`` if it is too small)."""
    cv2 = _cv()
    a, b = _region(ref, box), _region(cur, box)
    if a.size == 0 or a.shape != b.shape or min(a.shape[:2]) < 4:
        return None
    lab_a = cv2.cvtColor(a, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab_b = cv2.cvtColor(b, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab_a[..., 0] *= 100 / 255
    lab_b[..., 0] *= 100 / 255
    de = float(np.sqrt(((lab_a.mean((0, 1)) - lab_b.mean((0, 1))) ** 2).sum()))
    dl = float(lab_b[..., 0].mean() - lab_a[..., 0].mean())
    ga = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gb = cv2.cvtColor(b, cv2.COLOR_RGB2GRAY).astype(np.float32)
    ga, gb = ga - ga.mean(), gb - gb.mean()
    denom = float(np.sqrt((ga**2).sum() * (gb**2).sum()))
    corr = float((ga * gb).sum() / denom) if denom > 1e-6 else (1.0 if de < 5 else 0.0)
    return dict(delta_e=round(de, 1), delta_l=round(dl, 1), structure=round(corr, 3))


def classify(diff: dict[str, float]) -> str | None:
    """Turn a part's difference numbers into a finding (``None`` = looks the same)."""
    if diff["delta_l"] <= BURN_DL and diff["structure"] > MISSING_SCORE:
        return "damaged"
    if diff["delta_e"] >= CHANGED_DE and diff["structure"] < MISSING_SCORE:
        return "missing"
    if diff["delta_e"] >= CHANGED_DE or diff["structure"] < MISSING_SCORE:
        return "changed"
    return None


def _project_box(box: list[float], H: np.ndarray | None, new_size: tuple[int, int], ref_size: tuple[int, int]):
    """A 0–1 box from the new photo, in the twin photo's 0–1 coordinates."""
    if H is None:
        return box
    cv2 = _cv()
    (nw, nh), (rw, rh) = new_size, ref_size
    pts = np.array(
        [
            [box[0] * nw, box[1] * nh],
            [box[2] * nw, box[1] * nh],
            [box[2] * nw, box[3] * nh],
            [box[0] * nw, box[3] * nh],
        ],
        np.float32,
    )
    out = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), H).reshape(-1, 2)
    return [float(out[:, 0].min() / rw), float(out[:, 1].min() / rh), float(out[:, 0].max() / rw), float(out[:, 1].max() / rh)]  # fmt: skip


def _iou(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def inspect(
    twin_photo: Image.Image,
    new_photo: Image.Image,
    components: list[dict[str, Any]],
    detections: list[dict[str, Any]] | None = None,
    mm_per_unit: tuple[float, float] = (1.0, 1.0),
) -> dict[str, Any]:
    """Every finding for a new photo of a twin's board. ``detections`` (full mode) are AI parts in the new photo."""
    al = align(twin_photo, new_photo)
    ref, cur = al["reference"], al["warped"]
    findings: list[dict[str, Any]] = []
    checked = 0
    for c in components:
        box = c.get("img_box")
        if not box:
            continue
        diff = compare_part(ref, cur, box)
        if diff is None:
            continue
        checked += 1
        kind = classify(diff)
        if kind:
            findings.append(dict(part=c["id"], ref=c.get("ref"), name=c.get("name") or c["type"], type=c["type"], kind=kind, box=box, **diff))  # fmt: skip
    if detections is not None:
        new_size = (new_photo.width, new_photo.height)
        k = min(1.0, MAX_SIDE / max(twin_photo.size))
        ref_size = (int(twin_photo.width * k), int(twin_photo.height * k))
        scale = min(1.0, MAX_SIDE / max(new_photo.size))
        H = al["homography"]
        if H is not None:  # homography was estimated on the downscaled images
            S_new = np.diag([scale, scale, 1.0])
            H = H @ S_new
        projected = [dict(d, box=_project_box(list(d["box"]), H, new_size, ref_size) if H is not None else list(d["box"])) for d in detections]  # fmt: skip
        already = {f["part"] for f in findings}
        used = set()
        for c in components:
            box = c.get("img_box")
            if not box:
                continue
            best, bj = 0.0, None
            for j, d in enumerate(projected):
                if j in used:
                    continue
                s = _iou(box, d["box"])
                if s > best:
                    best, bj = s, j
            if bj is None or best < 0.2:
                if c["id"] not in already and c.get("identified", True):
                    findings.append(dict(part=c["id"], ref=c.get("ref"), name=c.get("name") or c["type"], type=c["type"], kind="missing", box=box, note="not detected by the AI in the new capture"))  # fmt: skip
                continue
            used.add(bj)
            d = projected[bj]
            if d["type"] != c["type"] and d["type"] != "unknown" and c["id"] not in already:
                findings.append(dict(part=c["id"], ref=c.get("ref"), name=c.get("name") or c["type"], type=c["type"], kind="wrong part", box=box, note=f"looks like: {d.get('name') or d['type']}"))  # fmt: skip
                continue
            cx_c, cy_c = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            cx_d, cy_d = (d["box"][0] + d["box"][2]) / 2, (d["box"][1] + d["box"][3]) / 2
            size = max(box[2] - box[0], box[3] - box[1])
            shift = float(np.hypot(cx_d - cx_c, cy_d - cy_c))
            if size and shift > SHIFT_FRACTION * size and c["id"] not in already:
                mm = round(float(np.hypot((cx_d - cx_c) * mm_per_unit[0], (cy_d - cy_c) * mm_per_unit[1])), 1)
                findings.append(dict(part=c["id"], ref=c.get("ref"), name=c.get("name") or c["type"], type=c["type"], kind="shifted", box=box, shift_mm=mm))  # fmt: skip
        for j, d in enumerate(projected):
            if j not in used and d.get("conf", 1) >= 0.6:
                findings.append(dict(part=None, ref=None, name=d.get("name") or d["type"], type=d["type"], kind="extra", box=d["box"], note="not on the twin"))  # fmt: skip
    for f in findings:
        f["severity"] = SEVERITY[f["kind"]]
    order = {"fail": 0, "warn": 1}
    findings.sort(key=lambda f: (order[f["severity"]], f["kind"]))
    counts: dict[str, int] = {}
    for f in findings:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    fails = sum(1 for f in findings if f["severity"] == "fail")
    return dict(
        verdict="fail" if fails else "warn" if findings else "pass",
        findings=findings,
        counts=counts,
        checked=checked,
        alignment=dict(method=al["method"], inliers=al["inliers"]),
        warped=al["warped"],
    )


def annotate(warped: np.ndarray, findings: list[dict[str, Any]]) -> bytes:
    """The aligned new photo with every finding boxed and labelled, as JPEG."""
    img = Image.fromarray(warped)
    d = ImageDraw.Draw(img)
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(12, img.width // 90))
    except OSError:
        font = ImageFont.load_default()
    colours = dict(fail=(230, 57, 70), warn=(245, 159, 0))
    for n, f in enumerate(findings, 1):
        x1, y1, x2, y2 = (
            f["box"][0] * img.width,
            f["box"][1] * img.height,
            f["box"][2] * img.width,
            f["box"][3] * img.height,
        )
        col = colours[f["severity"]]
        d.rectangle([x1 - 3, y1 - 3, x2 + 3, y2 + 3], outline=col, width=4)
        label = f"{n} {f['kind']}"
        tw = d.textlength(label, font=font)
        d.rectangle([x1 - 3, y1 - 26, x1 + tw + 8, y1 - 3], fill=col)
        d.text((x1 + 2, y1 - 24), label, fill=(255, 255, 255), font=font)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def _px_box(box: list[float], W: int, H: int) -> tuple[int, int, int, int]:
    return int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)


def defect_photo(photo: Image.Image, components: list[dict[str, Any]], seed: int = 3) -> tuple[Image.Image, list[dict]]:
    """A test photo of the same board with a few planted defects (for trying inspection without a real defect).

    Removes two parts, scorches one and shifts one, then rotates and rescales the photo slightly so the
    alignment step has work to do. Returns the photo and the list of planted defects.
    """
    rng = np.random.default_rng(seed)
    img = photo.convert("RGB").copy()
    W, H = img.size
    d = ImageDraw.Draw(img)
    candidates = [c for c in components if c.get("img_box") and c["width_mm"] * c["length_mm"] > 30]
    picks = list(rng.choice(len(candidates), size=min(4, len(candidates)), replace=False))
    planted = []
    for n, idx in enumerate(picks):
        c = candidates[int(idx)]
        x1, y1, x2, y2 = (c["img_box"][0] * W, c["img_box"][1] * H, c["img_box"][2] * W, c["img_box"][3] * H)
        if n < 2:  # missing: paint the board colour over it
            ring = np.asarray(img.crop((int(max(0, x1 - 12)), int(y1), int(max(1, x1 - 2)), int(y2))))
            colour = tuple(int(v) for v in ring.reshape(-1, 3).mean(0)) if ring.size else (28, 38, 32)
            d.rectangle([x1 - 1, y1 - 1, x2 + 1, y2 + 1], fill=colour)
            planted.append(dict(part=c["id"], kind="missing"))
        elif n == 2:  # scorched: darken and brown the brightest remaining part, so the burn is visible
            used = {int(i) for i in picks}
            bright = max(
                (k for k in range(len(candidates)) if k not in used),
                key=lambda k: np.asarray(photo.crop(_px_box(candidates[k]["img_box"], W, H))).mean(),
                default=int(idx),
            )
            c = candidates[bright]
            x1, y1, x2, y2 = _px_box(c["img_box"], W, H)
            patch = img.crop((int(x1), int(y1), int(x2), int(y2)))
            arr = np.asarray(patch).astype(np.float32) * 0.35 + np.array([20, 8, 0], np.float32)
            img.paste(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)), (int(x1), int(y1)))
            planted.append(dict(part=c["id"], kind="damaged"))
        else:  # shifted: move it by half its size
            patch = img.crop((int(x1), int(y1), int(x2), int(y2)))
            dx = int(0.5 * (x2 - x1)) + 6
            d.rectangle([x1, y1, x2, y2], fill=(28, 38, 32))
            img.paste(patch, (int(x1) + dx, int(y1)))
            planted.append(dict(part=c["id"], kind="shifted"))
    img = img.rotate(1.5, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=(205, 208, 212))
    img = img.resize((int(W * 0.92), int(H * 0.92)), Image.Resampling.LANCZOS)
    return img, planted
