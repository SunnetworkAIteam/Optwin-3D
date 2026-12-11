// The twin viewer: the board viewer plus everything that makes it a digital twin —
// data layers projected onto the board, an exploded view, walking the board at street level,
// a guided tour, and dragging a part to test a new place.
// Coordinates: parts and layers are in model millimetres inside `this.world`; `data.up` points away from the board.
import * as THREE from "three";
import { Viewer, boxGeo, boxObj, clear, colourOf, label } from "../viewer.js";

const Y = new THREE.Vector3(0, 1, 0);
const WALKABLE_MM = 1.2; // parts lower than this are painted on the road and can be walked over
const EXPLODE_MS = 650;
// the walker: a pink penguin picture (front: image by Freepik; back: made from it), turned to face where it goes
const WALKER_IMG = { front: "/static/img/walker.png", back: "/static/img/walker_back.png" };
const WALKER_ASPECT = 455 / 512; // width / height of the pictures
const WALKER_TURN_MS = 180; // how long the quick turn between front and back takes
const WALK_JUMP_MS = 650; // one jump, take-off to landing
const WALK_IDLE_FACE_MS = 900; // standing still this long, the penguin turns to face you
const WALK_ZOOM_MIN = 0.35; // scroll in: close behind the penguin
const WALK_ZOOM_MAX = 3; // scroll out: a wide view of the board
const walkerTex = {};
function walkerTexture(side = "front") {
  if (!walkerTex[side]) {
    const t = new THREE.TextureLoader().load(WALKER_IMG[side]);
    t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = 4;
    walkerTex[side] = t;
  }
  return walkerTex[side];
}

export class TwinViewer extends Viewer {
  constructor(el) {
    super(el);
    this.layerG = new THREE.Group();
    this.explodeG = new THREE.Group();
    this.walkG = new THREE.Group();
    this.ghostG = new THREE.Group();
    this.zoneG = new THREE.Group(); // keep-out areas while testing moves
    this.pinG = new THREE.Group(); // earlier moves of the scenario being built
    this.pins = new Map();
    this.world.add(this.layerG, this.explodeG, this.walkG, this.ghostG, this.zoneG, this.pinG);
    this.layer = null; // the layer on screen ({name, parts: {id: {value, colour}}, ...})
    this.mode = "orbit";
    this.explodeK = 0; // 0 = assembled, 1 = fully exploded
    this.explodeTo = 0;
    this.keys = new Set();
    this.onNear = null; // walk mode: (part id or null) when the walker comes close to a part
    this.onDrag = null; // what-if: (part id, {x_mm, y_mm}, "move" | "end")
    this.onFrame = (dt) => this._step(dt);
    window.addEventListener("keydown", (e) => this._key(e, true));
    window.addEventListener("keyup", (e) => this._key(e, false));
    this._installDrag();
    this._installWalkMouse();
    this.walkPitch = 0.35;
  }

  // ------------------------------------------------------------------ board geometry helpers
  upModel() {
    return new THREE.Vector3(...(this.data?.up || [0, 0, 1])).normalize();
  }
  /** Board millimetres for a model-space point (uses the board axes from the server). */
  toBoardMm(p) {
    const ax = this.data?.axes;
    if (!ax) return { x_mm: p.x, y_mm: p.y };
    const o = new THREE.Vector3(...ax.origin),
      ex = new THREE.Vector3(...ax.x),
      ey = new THREE.Vector3(...ax.y);
    const d = p.clone().sub(o);
    return { x_mm: d.dot(ex) / ex.lengthSq(), y_mm: d.dot(ey) / ey.lengthSq() };
  }
  partHeight(p) {
    return Math.max(0, p.size[2] || 0);
  }

  async load(bid, data) {
    this.clearIsolate();
    this.setMode("orbit");
    this.explodeK = this.explodeTo = 0;
    clear(this.explodeG);
    this.setLayer(null);
    await super.load(bid, data);
  }

  // ------------------------------------------------------------------ layers
  /** Show a layer (from /api/boards/<id>/layers/<name>) or remove it with `null`. */
  setLayer(info) {
    clear(this.layerG);
    this.layer = info;
    if (info && this.data) {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(info.corners.flat()), 3));
      g.setAttribute("uv", new THREE.BufferAttribute(new Float32Array([0, 1, 1, 1, 1, 0, 0, 0]), 2));
      g.setIndex([0, 1, 2, 0, 2, 3]);
      const tex = new THREE.TextureLoader().load(info.image + "?t=" + Date.now());
      tex.colorSpace = THREE.SRGBColorSpace;
      const mesh = new THREE.Mesh(
        g,
        new THREE.MeshBasicMaterial({
          map: tex,
          transparent: true,
          depthWrite: false,
          side: THREE.DoubleSide,
          polygonOffset: true,
          polygonOffsetFactor: -2,
        }),
      );
      mesh.renderOrder = 2;
      this.layerG.add(mesh);
    }
    this.drawMarkers();
    this.drawTypes();
    this.apply(this.lastViewer);
  }
  layerColour(id) {
    return this.layer?.parts?.[id]?.colour || null;
  }
  drawTypes() {
    if (!this.layer) return super.drawTypes();
    clear(this.typesG);
    if (!this.data) return;
    for (const p of this.data.parts) {
      const c = this.layerColour(p.id);
      if (c) this.typesG.add(boxObj(p.box, c, 0.55, false));
    }
  }
  drawMarkers() {
    super.drawMarkers();
    if (!this.layer) return;
    this.markers.children.forEach((l) => {
      const c = this.layerColour(+l.element.dataset.id);
      if (c) {
        l.element.style.background = c;
        l.element.style.color = "#fff";
      }
    });
  }

  // ------------------------------------------------------------------ modes
  setMode(mode) {
    const was = this.mode;
    this.mode = mode;
    if (was === "walk" && mode !== "walk") this._leaveWalk();
    if (was === "explode" && mode !== "explode") this.explode(false);
    if (was === "whatif" && mode !== "whatif") {
      this.clearGhost();
      this.clearPins();
      clear(this.zoneG);
    }
    this.controls.enabled = mode !== "walk";
    this.renderer.domElement.style.cursor = mode === "whatif" ? "grab" : "";
    if (mode === "walk") this._enterWalk();
    if (mode === "explode") this.explode(true);
  }
  _key(e, down) {
    if (this.mode !== "walk" || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) return;
    const k = e.key.toLowerCase();
    if (down && k === " " && !e.repeat) {
      e.preventDefault();
      return this.jump();
    }
    if (["arrowup", "arrowdown", "arrowleft", "arrowright", "w", "a", "s", "d", "shift"].includes(k)) {
      e.preventDefault();
      if (down) this.keys.add(k);
      else this.keys.delete(k);
    }
    if (down && k === "enter" && this.near != null) this.onEnter?.(this.near);
  }
  _step(dt) {
    if (this.explodeK !== this.explodeTo) this._explodeStep(dt);
    if (this.mode === "walk" && this.walker) this._walkStep(dt);
  }

  // ------------------------------------------------------------------ exploded view
  explode(on) {
    this.explodeTo = on ? 1 : 0;
    if (on && !this.explodeG.children.length) this._buildExploded();
  }
  _buildExploded() {
    clear(this.explodeG);
    if (!this.data) return;
    const up = this.upModel();
    const maxH = Math.max(1, ...this.data.parts.map((p) => this.partHeight(p)));
    this.lifts = {};
    for (const p of this.data.parts) {
      if (this.partHeight(p) < 0.3) continue;
      const lift = this.radius * (0.06 + 0.32 * (this.partHeight(p) / maxH));
      this.lifts[p.id] = lift;
      const g = new THREE.Group();
      const solid = new THREE.Mesh(
        boxGeo(p.box),
        new THREE.MeshStandardMaterial({ color: colourOf(p.type), roughness: 0.55, metalness: 0.1 }),
      );
      g.add(solid, boxObj(p.box, 0xffffff, 0, true));
      const top = new THREE.Vector3(...p.pos);
      const lg = new THREE.BufferGeometry().setFromPoints([top, top.clone().add(up.clone().multiplyScalar(-lift))]);
      g.add(new THREE.Line(lg, new THREE.LineDashedMaterial({ color: 0xc9973f, dashSize: 2, gapSize: 2 })));
      g.children[2].computeLineDistances();
      g.userData = { id: p.id, lift };
      this.explodeG.add(g);
    }
  }
  _explodeStep(dt) {
    const dir = Math.sign(this.explodeTo - this.explodeK);
    this.explodeK = Math.max(0, Math.min(1, this.explodeK + (dir * dt * 1000) / EXPLODE_MS));
    const k = this.explodeK < 0.5 ? 2 * this.explodeK ** 2 : 1 - (-2 * this.explodeK + 2) ** 2 / 2;
    const up = this.upModel();
    for (const g of this.explodeG.children) g.position.copy(up).multiplyScalar(g.userData.lift * k);
    for (const m of this.picks.children) m.position.copy(up).multiplyScalar((this.lifts?.[m.userData.id] || 0) * k);
    for (const l of this.markers.children) {
      const base = l.userData.base || (l.userData.base = l.position.clone());
      l.position.copy(base).add(up.clone().multiplyScalar((this.lifts?.[+l.element.dataset.id] || 0) * k));
    }
    this.explodeG.visible = this.explodeK > 0;
    const parts = this.model?.getObjectByName?.("parts");
    if (parts) parts.visible = this.explodeK === 0;
    if (this.explodeK === 0) clear(this.explodeG);
  }

  // ------------------------------------------------------------------ walk the board
  _enterWalk() {
    if (!this.data) return;
    const up = this.upModel();
    const u = Math.abs(up.x) < 0.9 ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
    u.sub(up.clone().multiplyScalar(u.dot(up))).normalize();
    const v = new THREE.Vector3().crossVectors(up, u).normalize();
    const proj = (pt) => [pt.dot(u), pt.dot(v), pt.dot(up)];
    const bottoms = [];
    this.buildings = this.data.parts.map((p) => {
      const c = p.box.map((q) => proj(new THREE.Vector3(...q)));
      const zs = c.map((q) => q[2]);
      bottoms.push(Math.min(...zs));
      return {
        id: p.id,
        u0: Math.min(...c.map((q) => q[0])),
        u1: Math.max(...c.map((q) => q[0])),
        v0: Math.min(...c.map((q) => q[1])),
        v1: Math.max(...c.map((q) => q[1])),
        h: Math.max(...zs) - Math.min(...zs),
      };
    });
    bottoms.sort((a, b) => a - b);
    const surface = bottoms[Math.floor(bottoms.length / 2)] || 0;
    const corners = this.data.axes?.corners?.map((q) => proj(new THREE.Vector3(...q))) || [];
    const all = corners.length
      ? corners
      : this.buildings.flatMap((b) => [
          [b.u0, b.v0],
          [b.u1, b.v1],
        ]);
    this.bounds = {
      u0: Math.min(...all.map((q) => q[0])),
      u1: Math.max(...all.map((q) => q[0])),
      v0: Math.min(...all.map((q) => q[1])),
      v1: Math.max(...all.map((q) => q[1])),
    };
    const size = Math.max(this.bounds.u1 - this.bounds.u0, this.bounds.v1 - this.bounds.v0);
    this.walkBasis = { u, v, up, surface, size };
    this.walkerR = size * 0.006;
    // start on the first free spot found near the bottom-left corner
    let start = null;
    for (let a = 0.05; a < 0.95 && !start; a += 0.04)
      for (let b = 0.05; b < 0.95 && !start; b += 0.04) {
        const pu = this.bounds.u0 + a * (this.bounds.u1 - this.bounds.u0),
          pv = this.bounds.v0 + b * (this.bounds.v1 - this.bounds.v0);
        if (!this._blocked(pu, pv)) start = [pu, pv];
      }
    // the camera looks along the board; the penguin starts facing the camera, so you first see its front
    this.camYaw = Math.PI / 2;
    this.walkZoom = 1;
    this.walker = { u: start?.[0] ?? this.bounds.u0, v: start?.[1] ?? this.bounds.v0, heading: this.camYaw + Math.PI };
    this._idleSince = performance.now();
    clear(this.walkG);
    const s = this.walkerR;
    const body = new THREE.Group();
    // the walker: a pink penguin picture that always faces the camera, standing on its feet
    const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: walkerTexture("front"), transparent: true }));
    this._walkerSide = "front";
    sprite.center.set(0.5, 0.02);
    const h = s * 2.8; // a small walker, so the parts stay the focus
    sprite.scale.set(h * WALKER_ASPECT, h, 1);
    body.add(sprite);
    this.walkerSprite = sprite;
    this.walkerObj = body;
    this.walkG.add(body);
    this.near = null;
    this._walkStep(0);
  }
  /** A jump (Space): a higher hop with a little squash on take-off and landing. */
  jump() {
    if (!this.walker) return;
    const now = performance.now();
    if (this._jumpAt && now - this._jumpAt < WALK_JUMP_MS) return; // already in the air
    this._jumpAt = now;
  }
  /** Waddle and bob while walking, face the way it is going, hop on arrival. */
  _animateWalker(go, fwd) {
    const sp = this.walkerSprite;
    if (!sp) return;
    const now = performance.now() / 1000;
    const h = this.walkerR * 2.8;
    const moving = Math.abs(go) > 0.05;
    const step = now * 11;
    sp.material.rotation = moving ? Math.sin(step) * 0.12 : Math.sin(now * 1.6) * 0.03;
    let lift = moving ? Math.abs(Math.sin(step)) * h * 0.06 : 0;
    const hop = this._hopAt ? (performance.now() - this._hopAt) / 450 : 1;
    if (hop < 1) lift += Math.sin(hop * Math.PI) * h * 0.35;
    const jump = this._jumpAt ? (performance.now() - this._jumpAt) / WALK_JUMP_MS : 1;
    let squashY = 1;
    if (jump < 1) {
      lift += Math.sin(jump * Math.PI) * h * 0.9;
      if (jump < 0.12 || jump > 0.88) squashY = 0.86; // crouch before take-off and on landing
    }
    sp.position.y = lift;
    sp.scale.y = h * squashY;
    // face where it is heading: its back when walking away from the camera, its front when coming toward it,
    // mirrored for left and right, with a quick turn (squeeze and open) whenever the side shown changes
    const dir = fwd.clone().transformDirection(this.world.matrixWorld);
    const look = new THREE.Vector3();
    this.camera.getWorldDirection(look);
    const right = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 0);
    const away = dir.dot(look),
      side = dir.dot(right);
    const want = away > 0.15 ? "back" : away < -0.15 ? "front" : this._walkerSide || "back";
    if (want !== this._walkerSide) {
      this._walkerSide = want;
      this._turnAt = performance.now();
      sp.material.map = walkerTexture(want);
      sp.material.needsUpdate = true;
    }
    // the front picture looks left, the back picture (seen from behind) looks right
    if (Math.abs(side) > 0.2) this._walkerFlip = side > 0 === (want === "front") ? -1 : 1;
    const turn = this._turnAt ? Math.min(1, (performance.now() - this._turnAt) / WALKER_TURN_MS) : 1;
    const squeeze = Math.max(0.12, Math.abs(Math.cos(turn * Math.PI))); // 1 → thin (side on) → 1
    sp.scale.x = h * WALKER_ASPECT * (this._walkerFlip || 1) * (turn < 1 ? squeeze : 1);
  }
  _leaveWalk() {
    clear(this.walkG);
    this.walker = null;
    this.keys.clear();
    this.controls.enabled = true;
    this.onNear?.(null);
    this.setView("iso");
  }
  _blocked(pu, pv) {
    const r = this.walkerR || 0;
    const b = this.bounds;
    if (b && (pu < b.u0 + r || pu > b.u1 - r || pv < b.v0 + r || pv > b.v1 - r)) return true;
    return this.buildings.some(
      (q) => q.h > WALKABLE_MM && pu > q.u0 - r && pu < q.u1 + r && pv > q.v0 - r && pv < q.v1 + r,
    );
  }
  /** Walk (animated) to a part and face it, going around anything in the way; `onArrive` runs on arrival. */
  walkTo(id, onArrive) {
    if (!this.walker) return;
    const w = this.walker,
      q = this.buildings?.find((x) => x.id === id);
    if (!q) return onArrive?.();
    // every place the walker can actually reach from where it stands, then the reachable spot closest to the part
    const G = this._grid(),
      reach = this._reach(G);
    const cu = (q.u0 + q.u1) / 2,
      cv = (q.v0 + q.v1) / 2;
    let best = null;
    for (let k = 0; k < reach.length; k++) {
      if (!reach[k]) continue;
      const [u, v] = G.at(k % G.W, Math.floor(k / G.W));
      const edge = Math.hypot(Math.max(q.u0 - u, 0, u - q.u1), Math.max(q.v0 - v, 0, v - q.v1));
      const score = edge + 0.02 * Math.hypot(u - w.u, v - w.v); // closest to the part, then the shorter walk
      if (!best || score < best.score) best = { u, v, score };
    }
    if (!best) return onArrive?.();
    const path = this._findPath(w.u, w.v, best.u, best.v) || [[best.u, best.v]];
    const [pu, pv] = path.shift();
    w.target = { u: pu, v: pv, path, face: [cu, cv], onArrive, part: id, since: performance.now() };
  }
  /** The walking grid over the board: cell size, cell centers and which cells are free. */
  _grid() {
    const b = this.bounds;
    const c = Math.max(this.walkerR * 0.8, (b.u1 - b.u0) / 260);
    const W = Math.ceil((b.u1 - b.u0) / c),
      H = Math.ceil((b.v1 - b.v0) / c);
    const at = (i, j) => [b.u0 + (i + 0.5) * c, b.v0 + (j + 0.5) * c];
    const cell = (u, v) => [
      Math.min(W - 1, Math.max(0, Math.floor((u - b.u0) / c))),
      Math.min(H - 1, Math.max(0, Math.floor((v - b.v0) / c))),
    ];
    const free = new Int8Array(W * H).fill(-1); // -1 not checked yet, 0 blocked, 1 free
    const ok = (i, j) => {
      const k = j * W + i;
      if (free[k] < 0) free[k] = this._blocked(...at(i, j)) ? 0 : 1;
      return free[k] === 1;
    };
    return { W, H, at, cell, ok };
  }
  /** Which grid cells the walker can reach from where it stands (a flood fill). */
  _reach(G) {
    const { W, H, ok } = G;
    const seen = new Uint8Array(W * H);
    const [si, sj] = G.cell(this.walker.u, this.walker.v);
    const stack = [sj * W + si];
    seen[stack[0]] = 1;
    while (stack.length) {
      const k = stack.pop(),
        i = k % W,
        j = Math.floor(k / W);
      for (let di = -1; di <= 1; di++)
        for (let dj = -1; dj <= 1; dj++) {
          const ni = i + di,
            nj = j + dj;
          if ((!di && !dj) || ni < 0 || nj < 0 || ni >= W || nj >= H) continue;
          const nk = nj * W + ni;
          if (seen[nk] || !ok(ni, nj)) continue;
          if (di && dj && (!ok(i + di, j) || !ok(i, j + dj))) continue;
          seen[nk] = 1;
          stack.push(nk);
        }
    }
    return seen;
  }
  /** Walk to a point on the board (board-plane coordinates), going around anything in the way. */
  walkToPoint(u, v) {
    if (!this.walker) return;
    this._setRoute(u, v, {});
  }
  _setRoute(u, v, extra) {
    const w = this.walker;
    const path = this._findPath(w.u, w.v, u, v) || [[u, v]]; // no route: head straight and stop where blocked
    const [pu, pv] = path.shift();
    w.target = { u: pu, v: pv, path, ...extra, since: performance.now(), started: performance.now() };
  }
  /** True when the straight line between two points is free to walk. */
  _clear(u0, v0, u1, v1) {
    const step = this.walkerR * 0.5;
    const n = Math.max(1, Math.ceil(Math.hypot(u1 - u0, v1 - v0) / step));
    for (let i = 1; i <= n; i++) if (this._blocked(u0 + ((u1 - u0) * i) / n, v0 + ((v1 - v0) * i) / n)) return false;
    return true;
  }
  /** A walkable route on a grid (A*), straightened so the walker takes the fewest turns. */
  _findPath(su, sv, eu, ev) {
    if (this._clear(su, sv, eu, ev)) return [[eu, ev]];
    const { W, H, at, cell, ok } = this._grid();
    const [si, sj] = cell(su, sv),
      [ei, ej] = cell(eu, ev);
    const g = new Float32Array(W * H).fill(Infinity),
      from = new Int32Array(W * H).fill(-1);
    // a small binary heap of [score, cell] keeps the search fast on big boards
    const heap = [];
    const push = (s, k) => {
      heap.push([s, k]);
      let x = heap.length - 1;
      while (x > 0) {
        const p = (x - 1) >> 1;
        if (heap[p][0] <= heap[x][0]) break;
        [heap[p], heap[x]] = [heap[x], heap[p]];
        x = p;
      }
    };
    const pop = () => {
      const top = heap[0],
        last = heap.pop();
      if (heap.length) {
        heap[0] = last;
        let x = 0;
        for (;;) {
          const l = 2 * x + 1,
            r = l + 1;
          let m = x;
          if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
          if (r < heap.length && heap[r][0] < heap[m][0]) m = r;
          if (m === x) break;
          [heap[m], heap[x]] = [heap[x], heap[m]];
          x = m;
        }
      }
      return top;
    };
    const start = sj * W + si,
      end = ej * W + ei;
    g[start] = 0;
    push(0, start);
    let found = false,
      steps = 0;
    while (heap.length && steps++ < W * H * 2) {
      const k = pop()[1];
      if (k === end) {
        found = true;
        break;
      }
      const i = k % W,
        j = Math.floor(k / W);
      for (let di = -1; di <= 1; di++)
        for (let dj = -1; dj <= 1; dj++) {
          if (!di && !dj) continue;
          const ni = i + di,
            nj = j + dj;
          if (ni < 0 || nj < 0 || ni >= W || nj >= H) continue;
          const nk = nj * W + ni;
          if (nk !== end && !ok(ni, nj)) continue;
          if (di && dj && (!ok(i + di, j) || !ok(i, j + dj))) continue; // no cutting corners
          const ng = g[k] + (di && dj ? 1.414 : 1);
          if (ng >= g[nk]) continue;
          g[nk] = ng;
          from[nk] = k;
          push(ng + Math.hypot(ei - ni, ej - nj), nk);
        }
    }
    if (!found) return null;
    const cells = [];
    for (let k = end; k >= 0 && k !== start; k = from[k]) cells.unshift(at(k % W, Math.floor(k / W)));
    cells[cells.length - 1] = [eu, ev];
    // straighten: from each point, jump to the farthest point still in plain sight
    const out = [];
    let cu = su,
      cv = sv,
      x = 0;
    while (x < cells.length) {
      let far = x;
      for (let y = cells.length - 1; y > x; y--)
        if (this._clear(cu, cv, cells[y][0], cells[y][1])) {
          far = y;
          break;
        }
      out.push(cells[far]);
      [cu, cv] = cells[far];
      x = far + 1;
    }
    return out;
  }
  /** Mouse controls in walk mode: click the ground to walk there, drag to look around, scroll to zoom. */
  _installWalkMouse() {
    const el = this.renderer.domElement;
    const ray = new THREE.Raycaster(),
      m = new THREE.Vector2();
    let down = null;
    el.addEventListener("pointerdown", (e) => {
      if (this.mode !== "walk") return;
      down = { x: e.clientX, y: e.clientY, moved: false, yaw: this.camYaw, pitch: this.walkPitch };
    });
    el.addEventListener("pointermove", (e) => {
      if (this.mode !== "walk" || !down || !e.buttons) return;
      const dx = e.clientX - down.x,
        dy = e.clientY - down.y;
      if (Math.hypot(dx, dy) > 4) down.moved = true;
      if (!down.moved || !this.walker) return;
      // drag to swing the camera around the penguin (like a game), up and down to look from higher or lower
      this.camYaw = down.yaw - dx * 0.006;
      this.walkPitch = Math.min(1, Math.max(0, down.pitch + dy * 0.003));
      el.style.cursor = "grabbing";
    });
    el.addEventListener("pointerup", (e) => {
      if (this.mode !== "walk" || !down) return;
      const moved = down.moved;
      down = null;
      el.style.cursor = "";
      if (moved || !this.walker) return;
      const r = el.getBoundingClientRect();
      m.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(m, this.camera);
      if (ray.intersectObjects(this.picks.children, false).length) return; // a part: onPick handles it
      const B = this.walkBasis;
      const upW = B.up.clone().transformDirection(this.world.matrixWorld);
      const anchor = B.up.clone().multiplyScalar(B.surface).applyMatrix4(this.world.matrixWorld);
      const at = new THREE.Vector3();
      if (!ray.ray.intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(upW, anchor), at)) return;
      const local = at.applyMatrix4(new THREE.Matrix4().copy(this.world.matrixWorld).invert());
      this.walkToPoint(local.dot(B.u), local.dot(B.v));
    });
    el.addEventListener(
      "wheel",
      (e) => {
        if (this.mode !== "walk" || !this.walker) return;
        e.preventDefault();
        // scroll to zoom: in toward the penguin, or out for an overview
        const f = Math.exp(Math.sign(e.deltaY) * 0.14);
        this.walkZoom = Math.min(WALK_ZOOM_MAX, Math.max(WALK_ZOOM_MIN, (this.walkZoom || 1) * f));
      },
      { passive: false },
    );
  }
  _walkStep(dt) {
    const w = this.walker,
      B = this.walkBasis;
    const k = this.keys;
    // keys move relative to the camera (up = away from you, left = to the left), like a third-person game
    const side = (k.has("arrowleft") || k.has("a") ? 1 : 0) - (k.has("arrowright") || k.has("d") ? 1 : 0);
    const ahead = (k.has("arrowup") || k.has("w") ? 1 : 0) - (k.has("arrowdown") || k.has("s") ? 1 : 0);
    let go = 0;
    if (side || ahead) {
      w.target = null;
      const want = this.camYaw + Math.atan2(side, ahead);
      const diff = ((want - w.heading + Math.PI * 3) % (Math.PI * 2)) - Math.PI;
      w.heading += diff * Math.min(1, dt * 12); // turn quickly toward where it goes
      go = Math.abs(diff) < 1.6 ? 1 : 0.2;
    }
    // walking to a clicked point or a part: turn towards it and walk until close
    if (w.target) {
      const t = w.target,
        du_ = t.u - w.u,
        dv_ = t.v - w.v,
        dist = Math.hypot(du_, dv_);
      if (t.path?.length && (dist < this.walkerR * 1.2 || performance.now() - t.since > 8000)) {
        [t.u, t.v] = t.path.shift(); // on to the next turn of the route
        t.since = performance.now();
      } else if (dist < this.walkerR * 0.8 || performance.now() - t.since > 12000) {
        if (t.face) w.heading = Math.atan2(t.face[1] - w.v, t.face[0] - w.u);
        w.target = null;
        this._hopAt = performance.now(); // a happy hop on arrival
        if (t.part != null) {
          this.near = t.part; // arrived at the part that was clicked: no card for whatever is next to it
          this._holdNear = [w.u, w.v]; // keep it that way until the walker moves on
          this.apply({ highlight: [t.part], options: [] });
        }
        t.onArrive?.();
      } else {
        const want = Math.atan2(dv_, du_);
        const diff = ((want - w.heading + Math.PI * 3) % (Math.PI * 2)) - Math.PI;
        w.heading += Math.max(-1, Math.min(1, diff)) * Math.min(1, dt * 6);
        go = Math.abs(diff) < 1.2 ? Math.min(1, dist / (this.walkerR * 4) + 0.35) : 0;
      }
    }
    // standing still for a moment: turn around to face the camera
    if (go || w.target) this._idleSince = performance.now();
    else if (performance.now() - (this._idleSince || 0) > WALK_IDLE_FACE_MS) {
      const want = this.camYaw + Math.PI;
      const diff = ((want - w.heading + Math.PI * 3) % (Math.PI * 2)) - Math.PI;
      w.heading += diff * Math.min(1, dt * 5);
    }
    const speed = B.size * (k.has("shift") ? 0.3 : 0.14);
    const du = Math.cos(w.heading) * go * speed * dt,
      dv = Math.sin(w.heading) * go * speed * dt;
    const before = [w.u, w.v];
    if (!this._blocked(w.u + du, w.v + dv)) {
      w.u += du;
      w.v += dv;
    } else if (!this._blocked(w.u + du, w.v)) w.u += du;
    else if (!this._blocked(w.u, w.v + dv)) w.v += dv;
    if (w.target && go && before[0] === w.u && before[1] === w.v) w.target.since -= 200; // stuck: give up sooner
    const pos = B.u
      .clone()
      .multiplyScalar(w.u)
      .add(B.v.clone().multiplyScalar(w.v))
      .add(B.up.clone().multiplyScalar(B.surface));
    const fwd = B.u
      .clone()
      .multiplyScalar(Math.cos(w.heading))
      .add(B.v.clone().multiplyScalar(Math.sin(w.heading)));
    this.walkerObj.position.copy(pos);
    this.walkerObj.quaternion.setFromUnitVectors(Y, B.up);
    const local = new THREE.Vector3(1, 0, 0).applyQuaternion(this.walkerObj.quaternion);
    const angle = Math.atan2(new THREE.Vector3().crossVectors(local, fwd).dot(B.up), local.dot(fwd));
    this.walkerObj.rotateY(angle);
    this._animateWalker(go, fwd);
    // third-person camera following smoothly; dragging up and down raises or lowers it
    const wp = pos.clone().applyMatrix4(this.world.matrixWorld);
    const camDir = B.u
      .clone()
      .multiplyScalar(Math.cos(this.camYaw))
      .add(B.v.clone().multiplyScalar(Math.sin(this.camYaw)));
    const wf = camDir.transformDirection(this.world.matrixWorld);
    const wu = B.up.clone().transformDirection(this.world.matrixWorld);
    const pitch = this.walkPitch ?? 0.35,
      zoom = this.walkZoom || 1;
    const back = B.size * (0.1 + 0.12 * pitch) * zoom,
      high = B.size * (0.035 + 0.16 * pitch) * zoom;
    const camWant = wp.clone().sub(wf.clone().multiplyScalar(back)).add(wu.clone().multiplyScalar(high));
    const lookWant = wp
      .clone()
      .add(wf.clone().multiplyScalar(back * 0.8))
      .add(wu.clone().multiplyScalar(high * 0.1));
    const kSmooth = dt ? Math.min(1, dt * 7) : 1;
    this.camera.up.copy(wu);
    this.camera.position.lerp(camWant, kSmooth);
    this.controls.target.lerp(lookWant, kSmooth);
    this.camera.near = B.size / 2000;
    this.camera.updateProjectionMatrix();
    // nearest building ahead or beside the walker
    let best = null,
      bd = this.walkerR * 6;
    for (const q of this.buildings) {
      const du2 = Math.max(q.u0 - w.u, 0, w.u - q.u1),
        dv2 = Math.max(q.v0 - w.v, 0, w.v - q.v1);
      const d = Math.hypot(du2, dv2);
      if (d < bd && q.h > WALKABLE_MM * 0.5) {
        bd = d;
        best = q.id;
      }
    }
    if (this._holdNear && Math.hypot(w.u - this._holdNear[0], w.v - this._holdNear[1]) > this.walkerR)
      this._holdNear = null;
    if (best !== this.near && !w.target && !this._holdNear) {
      // only while walking freely: on the way to a clicked part, passing other parts shows nothing
      this.near = best;
      this.apply({ highlight: best != null ? [best] : [], options: [] });
      this.onNear?.(best);
    }
    this.onWalkFrame?.();
  }
  /** Draw the board, its parts and the walker on a small top-down map canvas. */
  drawMinimap(canvas) {
    if (!this.walker || !canvas) return;
    const b = this.bounds,
      ctx = canvas.getContext("2d");
    const W = canvas.width,
      H = canvas.height,
      pad = 8;
    const k = Math.min((W - 2 * pad) / (b.u1 - b.u0), (H - 2 * pad) / (b.v1 - b.v0));
    const ox = (W - k * (b.u1 - b.u0)) / 2,
      oy = (H - k * (b.v1 - b.v0)) / 2;
    const X = (u) => ox + (u - b.u0) * k,
      Yp = (v) => H - (oy + (v - b.v0) * k);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#1d3b33";
    ctx.fillRect(X(b.u0), Yp(b.v1), (b.u1 - b.u0) * k, (b.v1 - b.v0) * k);
    for (const q of this.buildings) {
      if (q.h <= WALKABLE_MM) continue;
      ctx.fillStyle = q.id === this.near ? "#c9973f" : "rgba(211,221,217,0.55)";
      ctx.fillRect(X(q.u0), Yp(q.v1), (q.u1 - q.u0) * k, (q.v1 - q.v0) * k);
    }
    const w = this.walker;
    if (w.target) {
      ctx.strokeStyle = "rgba(201,151,63,0.9)";
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(X(w.u), Yp(w.v));
      ctx.lineTo(X(w.target.u), Yp(w.target.v));
      ctx.stroke();
      ctx.setLineDash([]);
    }
    ctx.save();
    ctx.translate(X(w.u), Yp(w.v));
    ctx.rotate(-w.heading);
    ctx.fillStyle = "#c9973f";
    ctx.beginPath();
    ctx.moveTo(8, 0);
    ctx.lineTo(-5, 5);
    ctx.lineTo(-2, 0);
    ctx.lineTo(-5, -5);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
    this._map = { X0: ox, Y0: oy, k, H, b };
  }
  /** Walk to the point clicked on the minimap. */
  minimapClick(canvas, x, y) {
    const m = this._map;
    if (!m) return;
    const sx = canvas.width / canvas.clientWidth,
      sy = canvas.height / canvas.clientHeight;
    const u = m.b.u0 + (x * sx - m.X0) / m.k,
      v = m.b.v0 + (m.H - y * sy - m.Y0) / m.k;
    this.walkToPoint(u, v);
  }

  // ------------------------------------------------------------------ focus on one part
  /** Put one part in the spotlight: fly to it, dim the rest of the board, and slowly circle it. */
  isolate(id, { orbit = false } = {}) {
    this.clearIsolate();
    const p = this.data?.parts.find((q) => q.id === id);
    if (!p) return;
    this.isolated = id;
    this.model?.traverse((o) => {
      if (!o.isMesh || !o.material) return;
      for (const mat of [].concat(o.material)) {
        if (mat.userData.op == null) mat.userData.op = { opacity: mat.opacity, transparent: mat.transparent };
        mat.transparent = true;
        mat.opacity = 0.22;
        mat.needsUpdate = true;
      }
    });
    const g = new THREE.Group();
    g.add(
      new THREE.Mesh(
        boxGeo(p.box),
        new THREE.MeshStandardMaterial({ color: colourOf(p.type), roughness: 0.5, emissive: 0x2a1d05 }),
      ),
      boxObj(p.box, 0xc9973f, 0, true),
    );
    this.isolateG = g;
    this.world.add(g);
    this.markers.children.forEach((l) => (l.element.style.opacity = +l.element.dataset.id === id ? "1" : "0.18"));
    this.focus(id, 900, true);
    this.controls.autoRotate = orbit;
    this.controls.autoRotateSpeed = 0.9;
  }
  clearIsolate() {
    if (this.isolated == null) return;
    this.model?.traverse((o) => {
      if (!o.isMesh || !o.material) return;
      for (const mat of [].concat(o.material)) {
        const op = mat.userData.op;
        if (!op) continue;
        mat.opacity = op.opacity;
        mat.transparent = op.transparent;
        mat.needsUpdate = true;
      }
    });
    if (this.isolateG) this.world.remove(this.isolateG);
    this.isolateG = null;
    this.isolated = null;
    this.markers.children.forEach((l) => (l.element.style.opacity = ""));
    this.controls.autoRotate = false;
  }

  // ------------------------------------------------------------------ guided tour
  /** The parts a tour visits: the biggest "buildings" first. */
  tourStops(n = 10) {
    if (!this.data) return [];
    const ORDER = [
      "cpu socket",
      "soc",
      "ram slot",
      "pcie x16 slot",
      "vrm heatsink",
      "chipset heatsink",
      "m.2 slot",
      "24-pin atx power connector",
      "cpu power connector",
      "i/o ports",
      "sata ports",
      "lan chip",
      "audio chip",
      "bios chip",
    ];
    const rank = (p) => (ORDER.includes(p.type) ? ORDER.indexOf(p.type) : 100);
    return [...this.data.parts]
      .sort(
        (a, b) =>
          rank(a) - rank(b) ||
          b.size[0] * b.size[1] * Math.max(1, this.partHeight(b)) -
            a.size[0] * a.size[1] * Math.max(1, this.partHeight(a)),
      )
      .filter((p, i, all) => all.findIndex((q) => q.type === p.type) === i)
      .slice(0, n)
      .map((p) => p.id);
  }

  // ------------------------------------------------------------------ what-if drag
  _installDrag() {
    const ray = new THREE.Raycaster(),
      m = new THREE.Vector2();
    let drag = null;
    const toNdc = (e) => {
      const r = this.renderer.domElement.getBoundingClientRect();
      m.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(m, this.camera);
    };
    this.renderer.domElement.addEventListener("pointerdown", (e) => {
      if (this.mode !== "whatif" || !this.data) return;
      toNdc(e);
      const hit = ray.intersectObjects(this.picks.children, false);
      if (!hit.length) return;
      hit.sort((a, b) => a.object.userData.area - b.object.userData.area || a.distance - b.distance);
      const id = hit[0].object.userData.id;
      const p = this.data.parts.find((q) => q.id === id);
      const upW = this.upModel().transformDirection(this.world.matrixWorld);
      const anchor = new THREE.Vector3(...p.pos).applyMatrix4(this.world.matrixWorld);
      const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(upW, anchor);
      const start = new THREE.Vector3();
      ray.ray.intersectPlane(plane, start);
      drag = { id, p, plane, start, last: 0, good: null };
      this.ghostStatus = null;
      this.onDragStart?.(id);
      this.controls.enabled = false;
      this.renderer.domElement.style.cursor = "grabbing";
      this.renderer.domElement.setPointerCapture(e.pointerId);
    });
    this.renderer.domElement.addEventListener("pointermove", (e) => {
      if (!drag) return;
      toNdc(e);
      const at = new THREE.Vector3();
      if (!ray.ray.intersectPlane(drag.plane, at)) return;
      const inv = new THREE.Matrix4().copy(this.world.matrixWorld).invert();
      const want = this.snapDelta(at.clone().applyMatrix4(inv).sub(drag.start.clone().applyMatrix4(inv)));
      // feel: the part slides freely where it fits and drags heavily where it would collide
      if (this.ghostStatus !== "fail") drag.good = want.clone();
      const shown = this.ghostStatus === "fail" && drag.good ? drag.good.clone().lerp(want, 0.35) : want;
      this.showGhost(drag.p, shown);
      drag.delta = want;
      this.onDragMove?.(e);
      if (performance.now() - drag.last > 120) {
        drag.last = performance.now();
        this.onDrag?.(drag.id, this.toBoardMm(new THREE.Vector3(...drag.p.pos).add(want)), "move", e);
      }
    });
    const end = (e) => {
      if (!drag) return;
      const d = drag;
      drag = null;
      this.controls.enabled = true;
      this.renderer.domElement.style.cursor = "grab";
      if (d.delta) this.onDrag?.(d.id, this.toBoardMm(new THREE.Vector3(...d.p.pos).add(d.delta)), "end", e);
    };
    this.renderer.domElement.addEventListener("pointerup", end);
    this.renderer.domElement.addEventListener("pointercancel", end);
  }
  /** Snap a drag to whole millimetres on the board, so parts click into place. */
  snapDelta(delta) {
    const ax = this.data?.axes;
    if (!ax) return delta;
    const ex = new THREE.Vector3(...ax.x),
      ey = new THREE.Vector3(...ax.y);
    const mx = Math.round(delta.dot(ex) / ex.lengthSq()),
      my = Math.round(delta.dot(ey) / ey.lengthSq());
    return ex.multiplyScalar(mx).add(ey.multiplyScalar(my));
  }
  /** Show keep-out areas (red) while testing moves. */
  showZones(boxes) {
    clear(this.zoneG);
    for (const b of boxes) this.zoneG.add(boxObj(b, 0xc2412d, 0.28, true));
  }
  showGhost(p, delta, status) {
    clear(this.ghostG);
    const corners = p.box.map((q) => [q[0] + delta.x, q[1] + delta.y, q[2] + delta.z]);
    const colour = { ok: 0x2f8f5b, warn: 0xd9a21b, fail: 0xc2412d }[status || this.ghostStatus] || 0xc9973f;
    this.ghostG.add(boxObj(corners, colour, 0.55, true));
    this.ghost = { p, delta };
  }
  setGhostStatus(status) {
    this.ghostStatus = status;
    if (this.ghost) this.showGhost(this.ghost.p, this.ghost.delta, status);
  }
  clearGhost() {
    clear(this.ghostG);
    this.ghost = null;
    this.ghostStatus = null;
  }
  /** Show a part's ghost centered at board millimeters (x, y): a scenario move or a proposed fix. */
  ghostAtMm(id, x, y, status) {
    const p = this.data?.parts.find((q) => q.id === id),
      ax = this.data?.axes;
    if (!p || !ax) return;
    const cur = this.toBoardMm(new THREE.Vector3(...p.pos));
    const d = new THREE.Vector3(...ax.x)
      .multiplyScalar(x - cur.x_mm)
      .add(new THREE.Vector3(...ax.y).multiplyScalar(y - cur.y_mm));
    this.showGhost(p, d, status);
  }
  /** Keep the current ghost on screen as one move of the scenario being built. */
  pinGhost() {
    if (!this.ghost) return;
    const { p, delta } = this.ghost;
    this.unpinGhost(p.id);
    const corners = p.box.map((q) => [q[0] + delta.x, q[1] + delta.y, q[2] + delta.z]);
    const o = boxObj(corners, 0x5b84b1, 0.4, true);
    this.pinG.add(o);
    this.pins.set(p.id, o);
  }
  unpinGhost(id) {
    const o = this.pins.get(id);
    if (o) this.pinG.remove(o);
    this.pins.delete(id);
  }
  clearPins() {
    clear(this.pinG);
    this.pins.clear();
  }
  /** Show "fits here" spots for a part (green = best, amber = possible). */
  showSpots(spots) {
    this.apply({
      highlight: this.lastViewer?.highlight || [],
      options: spots.map((s) => ({ rank: s.rank, box: s.box, pos: s.box?.[4] })),
    });
  }
}

export { label };
