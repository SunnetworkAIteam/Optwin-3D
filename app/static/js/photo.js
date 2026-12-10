// Photo editor: the board photo with every detected part as a box. Click to select & edit, drag a box to move it,
// drag its corner to resize, drag on empty space to add a new part. Changes are collected as "ops" and saved together.
const COL = { good: "#2F9E44", mid: "#F08C00", bad: "#E03131", sel: "#FFD43B", new: "#4C9AFF" };

export class PhotoEditor {
  constructor(canvas, wrap) {
    this.c = canvas;
    this.wrap = wrap;
    this.ctx = canvas.getContext("2d");
    this.img = null;
    this.parts = [];
    this.ops = [];
    this.sel = null;
    this.filter = "all";
    this.onSelect = null;
    this.onChange = null;
    this.view = { s: 1, x: 0, y: 0 };
    new ResizeObserver(() => this.fit()).observe(wrap);
    let drag = null;
    const pt = (e) => {
      const r = canvas.getBoundingClientRect();
      return [
        (e.clientX - r.left - this.view.x) / this.view.s / this.W,
        (e.clientY - r.top - this.view.y) / this.view.s / this.H,
      ];
    };
    canvas.addEventListener("pointerdown", (e) => {
      if (!this.img) return;
      canvas.setPointerCapture(e.pointerId);
      const [x, y] = pt(e);
      const corner = this.sel && this._near(this.sel.box[2], this.sel.box[3], x, y);
      const hit = corner ? this.sel : this.hit(x, y);
      if (e.button === 1 || e.altKey) {
        drag = { pan: true, sx: e.clientX, sy: e.clientY, vx: this.view.x, vy: this.view.y };
        return;
      }
      if (corner) drag = { mode: "resize", p: this.sel, x0: x, y0: y, b: [...this.sel.box] };
      else if (hit) {
        this.select(hit);
        drag = { mode: "move", p: hit, x0: x, y0: y, b: [...hit.box] };
      } else {
        this.select(null);
        drag = { mode: "new", x0: x, y0: y, box: [x, y, x, y] };
      }
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!drag) return;
      if (drag.pan) {
        this.view.x = drag.vx + e.clientX - drag.sx;
        this.view.y = drag.vy + e.clientY - drag.sy;
        this.draw();
        return;
      }
      const [x, y] = pt(e),
        dx = x - drag.x0,
        dy = y - drag.y0;
      if (drag.mode === "move") drag.p.box = [drag.b[0] + dx, drag.b[1] + dy, drag.b[2] + dx, drag.b[3] + dy];
      else if (drag.mode === "resize")
        drag.p.box = [
          drag.b[0],
          drag.b[1],
          Math.max(drag.b[0] + 0.002, drag.b[2] + dx),
          Math.max(drag.b[1] + 0.002, drag.b[3] + dy),
        ];
      else drag.box = [Math.min(drag.x0, x), Math.min(drag.y0, y), Math.max(drag.x0, x), Math.max(drag.y0, y)];
      drag.moved = true;
      this.draw(drag.mode === "new" ? drag.box : null);
    });
    canvas.addEventListener("pointerup", () => {
      if (!drag) return;
      const d = drag;
      drag = null;
      if (d.pan) return;
      if (d.moved && (d.mode === "move" || d.mode === "resize")) {
        this.push({ op: "move", id: d.p.id, box: d.p.box.map((v) => +v.toFixed(5)) }, d.p, d.b);
      }
      if (d.mode === "new" && d.moved && (d.box[2] - d.box[0]) * this.W > 4 && (d.box[3] - d.box[1]) * this.H > 4) {
        const p = {
          id: "new" + Date.now(),
          name: "New component",
          type: "unknown",
          box: d.box,
          conf: 1,
          identified: true,
          isNew: true,
        };
        this.parts.push(p);
        this.push(
          { op: "add", box: d.box.map((v) => +v.toFixed(5)), type: "unknown", name: "New component", tmp: p.id },
          p,
          null,
        );
        this.select(p);
      }
      this.draw();
    });
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const r = canvas.getBoundingClientRect(),
          mx = e.clientX - r.left,
          my = e.clientY - r.top,
          k = e.deltaY < 0 ? 1.15 : 1 / 1.15;
        this.view.x = mx - (mx - this.view.x) * k;
        this.view.y = my - (my - this.view.y) * k;
        this.view.s *= k;
        this.draw();
      },
      { passive: false },
    );
  }
  _near(px, py, x, y) {
    return Math.abs(px - x) * this.W * this.view.s < 9 && Math.abs(py - y) * this.H * this.view.s < 9;
  }
  async load(url, parts) {
    this.img = await new Promise((ok, bad) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = bad;
      i.src = url;
    });
    this.W = this.img.naturalWidth;
    this.H = this.img.naturalHeight;
    this.parts = parts.map((p) => ({ ...p, box: [...p.box] }));
    this.ops = [];
    this.sel = null;
    this.fit();
    this.changed();
  }
  fit() {
    const w = this.wrap.clientWidth,
      h = this.wrap.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(2, window.devicePixelRatio);
    this.c.width = w * dpr;
    this.c.height = h * dpr;
    this.c.style.width = w + "px";
    this.c.style.height = h + "px";
    this.dpr = dpr;
    if (this.img) {
      const s = Math.min(w / this.W, h / this.H) * 0.97;
      this.view = { s, x: (w - this.W * s) / 2, y: (h - this.H * s) / 2 };
    }
    this.draw();
  }
  shown(p) {
    if (this.filter === "low") return p.conf < 0.75 || !p.identified;
    if (this.filter === "unk") return !p.identified || p.unknown;
    return true;
  }
  hit(x, y) {
    let best = null,
      ba = 9;
    for (const p of this.parts) {
      if (!this.shown(p)) continue;
      const [a, b, c, d] = p.box;
      if (x >= a && x <= c && y >= b && y <= d) {
        const ar = (c - a) * (d - b);
        if (ar < ba) {
          ba = ar;
          best = p;
        }
      }
    }
    return best;
  }
  draw(ghost) {
    const ctx = this.ctx;
    if (!this.c.width) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.c.width, this.c.height);
    if (!this.img) return;
    ctx.setTransform(
      this.dpr * this.view.s,
      0,
      0,
      this.dpr * this.view.s,
      this.dpr * this.view.x,
      this.dpr * this.view.y,
    );
    ctx.drawImage(this.img, 0, 0);
    const lw = 1.6 / this.view.s;
    ctx.font = `${Math.max(9, 11 / this.view.s)}px Inter, system-ui, sans-serif`;
    for (const p of this.parts) {
      if (!this.shown(p)) continue;
      const [a, b, c, d] = p.box,
        s = p === this.sel;
      ctx.strokeStyle = s
        ? COL.sel
        : p.isNew || p.edited
          ? COL.new
          : !p.identified
            ? COL.bad
            : p.conf >= 0.75
              ? COL.good
              : COL.mid;
      ctx.lineWidth = s ? lw * 2 : lw;
      ctx.strokeRect(a * this.W, b * this.H, (c - a) * this.W, (d - b) * this.H);
      if (s || this.view.s * (c - a) * this.W > 26) {
        ctx.fillStyle = ctx.strokeStyle;
        ctx.fillText(String(p.isNew ? "+" : p.id), c * this.W + 2 / this.view.s, b * this.H + 9 / this.view.s);
      }
      if (s) {
        ctx.fillStyle = COL.sel;
        const k = 5 / this.view.s;
        ctx.fillRect(c * this.W - k, d * this.H - k, 2 * k, 2 * k);
      }
    }
    if (ghost) {
      ctx.setLineDash([6 / this.view.s, 4 / this.view.s]);
      ctx.strokeStyle = COL.new;
      ctx.lineWidth = lw * 1.5;
      ctx.strokeRect(
        ghost[0] * this.W,
        ghost[1] * this.H,
        (ghost[2] - ghost[0]) * this.W,
        (ghost[3] - ghost[1]) * this.H,
      );
      ctx.setLineDash([]);
    }
  }
  select(p) {
    this.sel = p;
    this.draw();
    this.onSelect?.(p);
  }
  push(op, p, before) {
    this.ops.push({ ...op, _p: p, _before: before });
    this.changed();
  }
  changed() {
    this.onChange?.(this.ops.length);
  }
  rename(p, type, name) {
    p.type = type || p.type;
    p.name = name || p.name;
    p.identified = p.type !== "unknown";
    p.edited = true;
    const add = this.ops.find((o) => o.op === "add" && o.tmp === p.id);
    if (add) {
      add.type = p.type;
      add.name = p.name;
      this.changed();
    } else this.push({ op: "rename", id: p.id, type: p.type, name: p.name }, p, null);
    this.draw();
  }
  remove(p) {
    this.parts = this.parts.filter((q) => q !== p);
    const add = this.ops.findIndex((o) => o.op === "add" && o.tmp === p.id);
    if (add >= 0) {
      this.ops.splice(add, 1);
      this.changed();
    } else this.push({ op: "delete", id: p.id }, p, null);
    this.select(null);
  }
  undo() {
    const o = this.ops.pop();
    if (!o) return;
    if (o.op === "move" && o._before) o._p.box = o._before;
    if (o.op === "add") this.parts = this.parts.filter((q) => q !== o._p);
    if (o.op === "delete") this.parts.push(o._p);
    this.changed();
    this.select(null);
  }
  payload() {
    return this.ops.map(({ _p, _before, tmp, ...o }) => o);
  }
}
