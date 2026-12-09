"""Pictures and reports."""

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

INK, MUTED, GRID, ACCENT, BG = "#1F2A33", "#5B6770", "#D9DEE2", "#2A6FDB", "#F1F3F5"


def _rel(d):
    return (d - np.nanmin(d)) * 1000


def _vmax(rel):
    return max(1.0, float(np.nanpercentile(rel, 99)))


def save_view(depth, title, subtitle, path):
    """Save a depth view as an image with title and subtitle."""
    rel = _rel(depth)
    cmap = plt.get_cmap("Blues_r").copy()
    cmap.set_bad(BG)
    H, W = rel.shape
    fw = 9.0
    fh = max(2.6, fw * H / W * 0.86 + 1.3)
    fig = plt.figure(figsize=(fw, fh), dpi=110)
    ax = fig.add_axes([0.03, 0.08, 0.80, 1 - 0.08 - 1.0 / fh])
    im = ax.imshow(np.ma.masked_invalid(rel), cmap=cmap, vmin=0, vmax=_vmax(rel), interpolation="nearest")
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    fig.text(0.03, 1 - 0.38 / fh, title, color=INK, fontsize=13, fontweight="bold", va="center")
    fig.text(0.03, 1 - 0.70 / fh, subtitle, color=MUTED, fontsize=9, va="center")
    cax = fig.add_axes([0.86, 0.12, 0.018, 1 - 0.12 - 1.2 / fh])
    cb = fig.colorbar(im, cax=cax)
    cb.set_label("depth (mm) · darker = closer", color=MUTED, fontsize=8)
    cb.outline.set_visible(False)
    cb.ax.tick_params(colors=MUTED, labelsize=8)
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def contact_sheet(depths, title, path, dets=None, geoms=None):
    """All six face views in one image (this is what goes to Groq). Optional detection boxes."""
    rows = [("front", "back"), ("left", "right"), ("top", "bottom")]
    ratios = [
        max(depths[a].shape[0] / depths[a].shape[1], depths[b].shape[0] / depths[b].shape[1], 0.08) for a, b in rows
    ]
    fh = 12 * sum(ratios) / 2 + 1.8
    fig = plt.figure(figsize=(12, fh), dpi=100)
    gs = fig.add_gridspec(
        3, 2, height_ratios=ratios, hspace=0.32, wspace=0.06, top=1 - 0.9 / fh, bottom=0.02, left=0.02, right=0.98
    )
    for r, pair in enumerate(rows):
        for c, v in enumerate(pair):
            ax = fig.add_subplot(gs[r, c])
            d = depths[v]
            cmap = plt.get_cmap("Blues_r").copy()
            cmap.set_bad("white")
            rel = _rel(d)
            ax.imshow(np.ma.masked_invalid(rel), cmap=cmap, vmin=0, vmax=_vmax(rel), interpolation="nearest")
            ax.set_title(v.upper(), color=INK, fontsize=11, fontweight="bold", loc="left")
            ax.set_xticks([])
            ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_color(GRID)
            if dets is not None:
                g = geoms[v]
                for f in (x for x in dets if x["view"] == v):
                    q = np.array(f["centre"]) @ g["R"].T
                    col = (q[0] - g["lo"][0]) / g["px"] + g["pad"] - 0.5
                    row = g["H"] - 1 - ((q[1] - g["lo"][1]) / g["px"] + g["pad"] - 0.5)
                    w, h = (s / 1000 / g["px"] for s in f["size_mm"])
                    ax.add_patch(
                        plt.Rectangle(
                            (col - w / 2, row - h / 2),
                            w,
                            h,
                            fill=False,
                            lw=1.0,
                            ec="#E8590C" if f["kind"] == "recess" else "#2B8A3E",
                        )
                    )
    fig.suptitle(title, color=INK, fontsize=12, x=0.02, y=1 - 0.3 / fh, ha="left")
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def _style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.xaxis.grid(True, color=GRID, lw=0.8)
    ax.set_axisbelow(True)


def bars_by_object(rows, key, title, path, target=80):
    """Save a horizontal bar chart of ``key`` per object with a target line."""
    rows = sorted(rows, key=lambda r: r[key])
    fig, ax = plt.subplots(figsize=(8, 0.26 * len(rows) + 1.4), dpi=120)
    _style(ax)
    y = np.arange(len(rows))
    vals = [r[key] for r in rows]
    ax.barh(y, vals, color=ACCENT, height=0.7, edgecolor="white", linewidth=1)
    for yy, v in zip(y, vals, strict=False):
        ax.text(v + 0.8, yy, f"{v:.0f}%", va="center", color=INK, fontsize=7)
    ax.set_yticks(y)
    ax.set_yticklabels([r["object"] for r in rows], fontsize=7.5, color=MUTED)
    ax.axvline(target, color=INK, lw=1, ls="--")
    ax.text(target, len(rows) - 0.2, f" {target}% target", color=INK, fontsize=8, va="bottom")
    ax.set_xlim(0, 108)
    ax.set_title(title, loc="left", color=INK, fontsize=11, fontweight="bold")
    fig.tight_layout()
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def overview(rows, path):
    """One panel per measure (no shared double axis): each dot is one object, the line is the average."""
    keys = [
        ("points_seen_pct", "Points seen in a view"),
        ("surface_recovered_pct", "3D surface recovered"),
        ("recall_pct", "Parts found (recall)"),
        ("precision_pct", "Detections that are real (precision)"),
    ]
    fig, axs = plt.subplots(1, 4, figsize=(12, 3.2), dpi=120, sharey=True)
    rng = np.random.default_rng(1)
    for ax, (k, t) in zip(axs, keys, strict=False):
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.spines["left"].set_color(GRID)
        ax.spines["bottom"].set_color(GRID)
        ax.tick_params(colors=MUTED, labelsize=8)
        ax.yaxis.grid(True, color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        v = np.array([r[k] for r in rows if r.get(k) is not None], float)
        ax.scatter(rng.uniform(-0.25, 0.25, len(v)), v, s=22, color=ACCENT, edgecolor="white", linewidth=0.8, zorder=3)
        ax.axhline(v.mean(), color=INK, lw=1.5)
        ax.text(0.32, v.mean(), f"avg {v.mean():.1f}%", color=INK, fontsize=8, va="center")
        ax.set_xlim(-0.5, 0.9)
        ax.set_xticks([])
        ax.set_ylim(0, 103)
        ax.set_title(t, loc="left", color=INK, fontsize=9.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(path, facecolor="white")
    plt.close(fig)
