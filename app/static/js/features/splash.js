// Product page (from the logo), one screen. A real-looking micro-ATX board stands on a glowing platform; above it floats
// its digital twin, the same board drawn in teal light. Only the boards turn: a quarter turn every five seconds, and
// the scene leans toward the pointer. Pointing at a step (Extract, Understand, Analyze, Suggest) shows that step on the
// twin. Everything is drawn in code (no model files). Built on the Haptwin splash design.
import * as THREE from "three";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { $, crumbs } from "../core/dom.js";
import { onPage, where } from "../core/router.js";

const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
const B = 244; // micro-ATX: 244 × 244 mm
const TEAL = new THREE.Color(0x22f0d6);
const ICE = new THREE.Color(0xb8fff4);
const HOLO_Y = 118; // the twin floats this high above the board (mm)
const TURN_EVERY = 5; // seconds between turns
const TURN_TAKES = 1.8; // seconds a turn takes

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const easeInOut = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);

// ------------------------------------------------------------------ the board: every part, in mm from the top-left
function layout() {
  const P = [];
  const add = (kind, x, y, w, d, h, o = {}) => P.push({ kind, x, y, w, d, h, ...o });
  // rear I/O along the left edge (ports face out over the edge)
  add("usb", -3, 12, 22, 16, 15);
  add("rj45", -3, 32, 24, 18, 14);
  add("usb", -3, 54, 22, 16, 15);
  add("usb", -3, 74, 22, 16, 15);
  add("hdmi", -3, 94, 18, 14, 8);
  add("audio", -3, 112, 22, 24, 20);
  // CPU socket, power and memory
  add("socket", 92, 48, 58, 58, 6);
  for (let i = 0; i < 7; i++) add("choke", 66 + i * 11, 30, 8, 8, 6);
  for (let i = 0; i < 6; i++) add("choke", 74, 44 + i * 11, 8, 8, 6);
  for (let i = 0; i < 8; i++) add("cap", 96 + i * 7, 112, 5, 5, 9);
  for (let i = 0; i < 5; i++) add("cap", 158, 54 + i * 9, 5, 5, 9);
  for (let i = 0; i < 4; i++) add("dimm", 176 + i * 10, 16, 6, 136, 9);
  add("atx24", 230, 100, 10, 52, 12);
  add("atx8", 40, 4, 20, 9, 11);
  add("fan", 120, 8, 10, 5, 7);
  // expansion and storage
  add("pcie16", 30, 166, 92, 8, 11);
  add("pcie1", 30, 192, 28, 8, 11);
  add("pcie16", 30, 216, 92, 8, 11);
  add("m2", 136, 192, 76, 7, 3);
  add("sata", 228, 168, 11, 36, 9);
  add("battery", 150, 140, 20, 20, 3.2);
  add("chip", 180, 210, 18, 18, 2.2); // chipset
  // controllers and small parts
  for (const [x, y, s] of [
    [34, 142, 8],
    [52, 142, 6],
    [140, 216, 7],
    [200, 160, 9],
    [212, 228, 6],
    [130, 230, 5],
    [60, 112, 6],
    [200, 186, 5],
    [26, 236, 5],
    [154, 120, 4],
  ])
    add("chip", x, y, s, s, 1.4);
  for (let i = 0; i < 4; i++) add("header", 30 + i * 30, 236, 14, 5, 7);
  for (const [x, y] of [
    [100, 140],
    [112, 140],
    [124, 140],
    [60, 160],
    [190, 160],
    [220, 150],
  ])
    add("cap", x, y, 5, 5, 8);
  return P;
}

/** Hundreds of tiny surface-mount parts (resistors, capacitors) in the free space between the big ones. */
function smdParts(parts) {
  let seed = 23;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const sizes = [
    [1.6, 0.8, 0.5],
    [2, 1.25, 0.6],
    [3.2, 1.6, 0.8],
    [2.5, 2.5, 1.1],
  ];
  const out = [];
  for (let i = 0; i < 2600 && out.length < 460; i++) {
    const [w, d, h] = sizes[Math.floor(rnd() * sizes.length)];
    const turn = rnd() > 0.5;
    const W = turn ? d : w,
      D = turn ? w : d;
    // clustered: near the big parts, like a real board
    const host = parts[Math.floor(rnd() * parts.length)];
    const x = host.x + host.w / 2 + (rnd() - 0.5) * (host.w + 30),
      y = host.y + host.d / 2 + (rnd() - 0.5) * (host.d + 30);
    if (x < 4 || y < 4 || x > B - 4 || y > B - 4) continue;
    const hit = (q) => x + W > q.x - 1 && x < q.x + q.w + 1 && y + D > q.y - 1 && y < q.y + q.d + 1;
    if (parts.some(hit) || out.some((q) => hit({ x: q.x - 0.4, y: q.y - 0.4, w: q.w + 0.8, d: q.d + 0.8 }))) continue;
    out.push({ x, y, w: W, d: D, h, tan: rnd() > 0.62 });
  }
  return out;
}
/** One instanced mesh holding every tiny part (fast: one draw call). */
function smdMesh(smd, material, color) {
  const m = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), material, smd.length);
  const o = new THREE.Object3D();
  smd.forEach((q, i) => {
    o.position.set(q.x + q.w / 2, q.h / 2, q.y + q.d / 2);
    o.scale.set(q.w, q.h, q.d);
    o.updateMatrix();
    m.setMatrixAt(i, o.matrix);
    if (color) m.setColorAt(i, color(q));
  });
  return m;
}

// ------------------------------------------------------------------ the printed circuit board, drawn on a canvas
function pcbTexture(parts, holo) {
  const k = 8,
    c = document.createElement("canvas");
  c.width = c.height = B * k;
  const g = c.getContext("2d");
  let seed = 11;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  if (holo) {
    g.fillStyle = "rgba(34,240,214,0.16)";
  } else {
    const gr = g.createLinearGradient(0, 0, c.width, c.height);
    gr.addColorStop(0, "#17663d");
    gr.addColorStop(1, "#0e4a2f");
    g.fillStyle = gr;
  }
  g.fillRect(0, 0, c.width, c.height);
  // traces: orthogonal runs with 45° turns
  g.lineCap = "round";
  for (let i = 0; i < (holo ? 220 : 520); i++) {
    g.strokeStyle = holo ? `rgba(160,255,240,${0.18 + rnd() * 0.25})` : `rgba(70,170,110,${0.35 + rnd() * 0.3})`;
    g.lineWidth = (0.3 + rnd() * 0.45) * k;
    let x = rnd() * c.width,
      y = rnd() * c.height;
    g.beginPath();
    g.moveTo(x, y);
    for (let s = 0; s < 4; s++) {
      const len = (6 + rnd() * 40) * k,
        dir = Math.floor(rnd() * 4);
      if (dir === 0) x += len;
      else if (dir === 1) y += len;
      else if (dir === 2) {
        x += len * 0.6;
        y += len * 0.6;
      } else y -= len;
      g.lineTo(x, y);
    }
    g.stroke();
  }
  // vias
  g.fillStyle = holo ? "rgba(200,255,248,0.7)" : "rgba(212,176,90,0.85)";
  for (let i = 0; i < (holo ? 200 : 700); i++) {
    g.beginPath();
    g.arc(rnd() * c.width, rnd() * c.height, (0.3 + rnd() * 0.25) * k, 0, 7);
    g.fill();
  }
  // silkscreen outlines and pads under every part
  g.strokeStyle = holo ? "rgba(200,255,248,0.9)" : "rgba(240,246,242,0.8)";
  g.lineWidth = 0.35 * k;
  for (const p of parts) {
    if (p.x < 0) continue;
    g.strokeRect((p.x - 1) * k, (p.y - 1) * k, (p.w + 2) * k, (p.d + 2) * k);
    if (p.kind === "chip") {
      g.fillStyle = holo ? "rgba(200,255,248,0.8)" : "rgba(214,178,94,0.95)";
      const n = Math.max(3, Math.round(p.w / 1.2));
      for (let i = 0; i < n; i++) {
        const o = (i + 0.5) * (p.w / n);
        g.fillRect((p.x + o - 0.25) * k, (p.y - 1.4) * k, 0.5 * k, 1.1 * k);
        g.fillRect((p.x + o - 0.25) * k, (p.y + p.d + 0.3) * k, 0.5 * k, 1.1 * k);
      }
    }
  }
  // small resistors and capacitors scattered over the board
  for (let i = 0; i < (holo ? 90 : 260); i++) {
    const x = rnd() * B,
      y = rnd() * B;
    if (parts.some((p) => x > p.x - 2 && x < p.x + p.w + 2 && y > p.y - 2 && y < p.y + p.d + 2)) continue;
    g.fillStyle = holo ? "rgba(170,255,240,0.55)" : rnd() > 0.5 ? "#2a2c2e" : "#8a6a3a";
    g.fillRect(x * k, y * k, 1.6 * k, 0.8 * k);
  }
  // mounting holes and a little silkscreen text
  for (const [x, y] of [
    [6, 6],
    [238, 6],
    [6, 238],
    [238, 238],
    [168, 92],
    [6, 150],
  ]) {
    g.fillStyle = holo ? "rgba(200,255,248,0.9)" : "#c9a65a";
    g.beginPath();
    g.arc(x * k, y * k, 3.4 * k, 0, 7);
    g.fill();
    g.fillStyle = holo ? "rgba(0,0,0,0)" : "#0a2a1c";
    if (!holo) {
      g.beginPath();
      g.arc(x * k, y * k, 1.8 * k, 0, 7);
      g.fill();
    }
  }
  if (!holo) {
    g.fillStyle = "rgba(240,246,242,0.85)";
    g.font = `600 ${4.5 * k}px "Instrument Sans", sans-serif`;
    g.fillText("PCIEX16_1", 32 * k, 162 * k);
    g.fillText("PCIEX1", 32 * k, 188 * k);
    g.fillText("DDR4_A1  A2  B1  B2", 172 * k, 158 * k);
    g.fillText("M.2", 138 * k, 188 * k);
  }
  // the board edge
  g.strokeStyle = holo ? "rgba(220,255,250,1)" : "rgba(0,0,0,0)";
  g.lineWidth = 1.4 * k;
  if (holo) g.strokeRect(0.7 * k, 0.7 * k, (B - 1.4) * k, (B - 1.4) * k);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}
function canvasTexture(w, h, draw) {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}
const backdrop = () =>
  canvasTexture(1024, 640, (g, w, h) => {
    g.fillStyle = "#010605";
    g.fillRect(0, 0, w, h);
    const r = g.createRadialGradient(w * 0.6, h * 0.55, 10, w * 0.6, h * 0.55, w * 0.6);
    r.addColorStop(0, "#08302b");
    r.addColorStop(0.5, "#041815");
    r.addColorStop(1, "#010605");
    g.fillStyle = r;
    g.fillRect(0, 0, w, h);
  });
const radial = (stops) =>
  canvasTexture(256, 256, (g) => {
    const r = g.createRadialGradient(128, 128, 4, 128, 128, 128);
    stops.forEach(([o, c]) => r.addColorStop(o, c));
    g.fillStyle = r;
    g.fillRect(0, 0, 256, 256);
  });
function roundRect(w, d, r) {
  const s = new THREE.Shape(),
    x = -w / 2,
    y = -d / 2;
  s.moveTo(x + r, y);
  s.lineTo(x + w - r, y);
  s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + d - r);
  s.quadraticCurveTo(x + w, y + d, x + w - r, y + d);
  s.lineTo(x + r, y + d);
  s.quadraticCurveTo(x, y + d, x, y + d - r);
  s.lineTo(x, y + r);
  s.quadraticCurveTo(x, y, x + r, y);
  return s;
}
function glowLoop(w, d, r, y, color, opacity = 1) {
  const pts = roundRect(w, d, r)
    .getPoints(12)
    .map((p) => new THREE.Vector3(p.x, y, p.y));
  return new THREE.LineLoop(
    new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineBasicMaterial({ color: color, transparent: true, opacity }),
  );
}

// ------------------------------------------------------------------ materials of the real board
const M = {
  metal: () => new THREE.MeshStandardMaterial({ color: 0xb4bac0, metalness: 0.85, roughness: 0.32 }),
  black: () => new THREE.MeshStandardMaterial({ color: 0x15181b, metalness: 0.1, roughness: 0.5 }),
  blue: () => new THREE.MeshStandardMaterial({ color: 0x2c6fe0, metalness: 0.1, roughness: 0.45 }),
  grey: () => new THREE.MeshStandardMaterial({ color: 0x8f969c, metalness: 0.2, roughness: 0.5 }),
  gold: () => new THREE.MeshStandardMaterial({ color: 0xd8ac4c, metalness: 0.95, roughness: 0.3 }),
  choke: () => new THREE.MeshStandardMaterial({ color: 0x3b4046, metalness: 0.55, roughness: 0.4 }),
  chip: () => new THREE.MeshStandardMaterial({ color: 0x111316, metalness: 0.2, roughness: 0.35 }),
};

class Scene {
  constructor(el) {
    this.el = el;
    this.r = new THREE.WebGLRenderer({ antialias: true });
    this.r.setPixelRatio(Math.min(2, window.devicePixelRatio));
    this.r.outputColorSpace = THREE.SRGBColorSpace;
    this.r.toneMapping = THREE.ACESFilmicToneMapping;
    this.r.toneMappingExposure = 1.0;
    el.appendChild(this.r.domElement);
    this.scene = new THREE.Scene();
    this.scene.background = backdrop();
    const pm = new THREE.PMREMGenerator(this.r);
    this.scene.environment = pm.fromScene(new RoomEnvironment(this.r), 0.04).texture;
    pm.dispose();
    this.camera = new THREE.PerspectiveCamera(30, 1, 1, 6000);
    const key = new THREE.DirectionalLight(0xffffff, 2.2);
    key.position.set(-200, 420, 300);
    const rim = new THREE.DirectionalLight(0x22f0d6, 1.2);
    rim.position.set(300, 160, -320);
    const fromTwin = new THREE.PointLight(0x22f0d6, 0.7, 380, 1.5);
    fromTwin.position.set(0, HOLO_Y * 0.55, 0);
    this.scene.add(key, rim, fromTwin, new THREE.AmbientLight(0xa8c8c2, 0.3));

    this.root = new THREE.Group(); // leans a touch with the pointer
    this.spin = new THREE.Group(); // only the boards turn
    this.root.add(this.spin);
    this.scene.add(this.root);
    this.parts = layout();
    this.smd = smdParts(this.parts);
    this._platform();
    this._real();
    this._twin();
    this._lines();

    this.composer = new EffectComposer(this.r);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.composer.addPass(new UnrealBloomPass(new THREE.Vector2(256, 256), 0.55, 0.4, 0.85));
    this.composer.addPass(new OutputPass());

    this.tilt = new THREE.Vector2();
    this.tiltWant = new THREE.Vector2();
    window.addEventListener("pointermove", (e) => {
      const r = el.getBoundingClientRect();
      // while another page is open this canvas has no size: dividing by it would break the scene (NaN)
      if (!this.running || r.width < 1 || r.height < 1) return;
      this.tiltWant.set(
        clamp(((e.clientX - r.left) / r.width - 0.5) * 2, -1, 1),
        clamp(((e.clientY - r.top) / r.height - 0.5) * 2, -1, 1),
      );
    });
    this.focus = null;
    this.lift = 0;
    this.mover = this.twinParts.find((x) => x.p.kind === "battery") || this.twinParts[0];
    this.t0 = performance.now();
    this.clock = new THREE.Clock();
    new ResizeObserver(() => this.resize()).observe(el);
    this.resize();
    this.running = false;
  }
  /** A group in board millimeters (x right, z down the board, y up), centered on the turning axis. */
  _boardGroup(y) {
    const g = new THREE.Group();
    g.position.set(-B / 2, y, -B / 2);
    this.spin.add(g);
    return g;
  }
  _platform() {
    const SZ = B + 44;
    const pad = new THREE.Mesh(
      new THREE.ExtrudeGeometry(roundRect(SZ, SZ, 18), {
        depth: 8,
        bevelEnabled: true,
        bevelSize: 2,
        bevelThickness: 2,
        bevelSegments: 3,
      }),
      new THREE.MeshStandardMaterial({ color: 0x07110f, roughness: 0.3, metalness: 0.7, envMapIntensity: 0.5 }),
    );
    pad.rotation.x = Math.PI / 2;
    pad.position.y = -4;
    const rim = glowLoop(SZ + 5, SZ + 5, 20, -2, TEAL, 1);
    const rim2 = glowLoop(SZ + 9, SZ + 9, 22, -13, 0x14b8a2, 0.8);
    const pool = new THREE.Mesh(
      new THREE.PlaneGeometry(SZ * 2.6, SZ * 2.6),
      new THREE.MeshBasicMaterial({
        map: radial([
          [0, "rgba(34,240,214,0.42)"],
          [0.3, "rgba(34,200,180,0.12)"],
          [1, "rgba(34,200,180,0)"],
        ]),
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      }),
    );
    pool.rotation.x = -Math.PI / 2;
    pool.position.y = -15;
    this.root.add(pool, pad, rim, rim2);
    this.rim = rim;
    // light curving across the floor round the platform
    this.swirls = [];
    const curve = (pts, op) => {
      const c = new THREE.CatmullRomCurve3(pts.map(([x, z]) => new THREE.Vector3(x, -14, z)));
      const l = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(c.getPoints(140)),
        new THREE.LineBasicMaterial({ color: TEAL, transparent: true, opacity: op }),
      );
      this.root.add(l);
      this.swirls.push(l);
    };
    const R = SZ * 0.5;
    curve(
      [
        [-R * 1.35, -R * 0.3],
        [-R * 1.3, R * 1.1],
        [0, R * 1.55],
        [R * 1.4, R * 1.15],
        [R * 1.65, -R * 0.15],
        [R * 1.15, -R * 1.35],
      ],
      0.5,
    );
    curve(
      [
        [-R * 1.2, -R * 1.05],
        [-R * 0.9, -R * 1.6],
        [R * 0.2, -R * 1.85],
        [R * 1.35, -R * 1.5],
        [R * 1.9, -R * 0.5],
      ],
      0.3,
    );
  }
  _box(kind, p, mats) {
    const g = new THREE.Group();
    const at = (m, x, y, z) => {
      m.position.set(x, y, z);
      g.add(m);
      return m;
    };
    const box = (w, h, d, mat, x, y, z) => at(new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat), x, y, z);
    const { w, d, h } = p;
    if (kind === "cap" || kind === "battery") {
      const r = w / 2;
      at(new THREE.Mesh(new THREE.CylinderGeometry(r, r, h, 28), kind === "cap" ? mats.chip : mats.metal), 0, h / 2, 0);
      if (kind === "cap")
        at(new THREE.Mesh(new THREE.CylinderGeometry(r * 0.92, r * 0.92, 0.3, 28), mats.metal), 0, h + 0.1, 0);
    } else if (kind === "usb") {
      box(w, h, d, mats.metal, 0, h / 2, 0);
      for (const y of [h * 0.3, h * 0.72]) box(1, h * 0.16, d * 0.62, mats.blue, -w / 2 - 0.3, y, 0);
    } else if (kind === "rj45") {
      box(w, h, d, mats.metal, 0, h / 2, 0);
      box(1, h * 0.45, d * 0.6, mats.black, -w / 2 - 0.3, h * 0.35, 0);
    } else if (kind === "socket") {
      box(w, 2.5, d, mats.black, 0, 1.25, 0);
      for (const [x, z, ww, dd] of [
        [0, -d / 2 + 2, w, 4],
        [0, d / 2 - 2, w, 4],
        [-w / 2 + 2, 0, 4, d],
        [w / 2 - 2, 0, 4, d],
      ])
        box(ww, h - 2.5, dd, mats.metal, x, 2.5 + (h - 2.5) / 2, z);
      box(w - 12, 0.8, d - 12, mats.gold, 0, 2.9, 0);
      box(2, 2, d + 6, mats.metal, w / 2 + 3, 1.5, 0); // the lever
    } else if (kind === "dimm") {
      box(w, h, d, mats.black, 0, h / 2, 0);
      box(w + 1, h + 1.5, 6, mats.grey, 0, (h + 1.5) / 2, -d / 2 + 3);
      box(w + 1, h + 1.5, 6, mats.grey, 0, (h + 1.5) / 2, d / 2 - 3);
    } else if (kind === "pcie16") {
      box(w, h, d, mats.black, 0, h / 2, 0);
      box(w * 0.75, h + 0.6, d + 1, mats.metal, -w * 0.08, (h + 0.6) / 2, 0); // the steel armour
    } else if (kind === "audio") {
      box(w, h, d, mats.black, 0, h / 2, 0);
      for (let i = 0; i < 3; i++)
        at(
          new THREE.Mesh(new THREE.CylinderGeometry(2.2, 2.2, 1, 16), [mats.blue, mats.grey, mats.gold][i]),
          -w / 2 - 0.4,
          h * (0.25 + i * 0.25),
          0,
        ).rotation.z = Math.PI / 2;
    } else {
      const mat =
        kind === "choke"
          ? mats.choke
          : kind === "hdmi"
            ? mats.metal
            : kind === "chip" || kind === "m2"
              ? mats.chip
              : mats.black;
      box(w, h, d, mat, 0, h / 2, 0);
    }
    g.position.set(p.x + w / 2, 0, p.y + d / 2);
    return g;
  }
  /** The real board: green PCB, every part in its own material. */
  _real() {
    const b = this._boardGroup(0);
    const pcb = new THREE.Mesh(new THREE.BoxGeometry(B, 1.8, B), [
      new THREE.MeshStandardMaterial({ color: 0x0d3a25, roughness: 0.6 }),
      new THREE.MeshStandardMaterial({ color: 0x0d3a25, roughness: 0.6 }),
      new THREE.MeshStandardMaterial({
        map: pcbTexture(this.parts, false),
        roughness: 0.55,
        metalness: 0.1,
        envMapIntensity: 0.25,
      }),
      new THREE.MeshStandardMaterial({ color: 0x0d3a25, roughness: 0.6 }),
      new THREE.MeshStandardMaterial({ color: 0x0d3a25, roughness: 0.6 }),
      new THREE.MeshStandardMaterial({ color: 0x0d3a25, roughness: 0.6 }),
    ]);
    pcb.position.set(B / 2, -0.9, B / 2);
    b.add(pcb);
    const mats = Object.fromEntries(Object.entries(M).map(([k, f]) => [k, f()]));
    for (const p of this.parts) b.add(this._box(p.kind, p, mats));
    const dark = new THREE.Color(0x1a1c1f),
      tan = new THREE.Color(0x9c7a46);
    b.add(
      smdMesh(this.smd, new THREE.MeshStandardMaterial({ roughness: 0.45, metalness: 0.25 }), (q) =>
        q.tan ? tan : dark,
      ),
    );
  }
  /** The twin: the same board in teal light. Glass board with its traces, parts as lit glass with bright edges. */
  _twin() {
    const t = (this.twin = this._boardGroup(HOLO_Y));
    const glass = new THREE.Mesh(
      new THREE.BoxGeometry(B, 2.4, B),
      new THREE.MeshBasicMaterial({
        map: pcbTexture(this.parts, true),
        transparent: true,
        opacity: 0.95,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        toneMapped: false,
      }),
    );
    glass.position.set(B / 2, 0, B / 2);
    t.add(glass);
    const edge = new THREE.LineSegments(
      new THREE.EdgesGeometry(new THREE.BoxGeometry(B, 2.4, B)),
      new THREE.LineBasicMaterial({ color: ICE, transparent: true, opacity: 1 }),
    );
    edge.position.copy(glass.position);
    t.add(edge);
    const fill = new THREE.MeshBasicMaterial({
      color: TEAL,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      toneMapped: false,
    });
    const line = new THREE.LineBasicMaterial({ color: ICE, transparent: true, opacity: 0.85 });
    this.twinMats = { fill, line };
    this.twinParts = [];
    // step effects: a heat glow over the processor (Analyze), a bright copy for the parts being explained
    // (Understand) and a green outline for a part being moved (Suggest)
    const sock = this.parts.find((p) => p.kind === "socket");
    this.heat = new THREE.Mesh(
      new THREE.PlaneGeometry(150, 150),
      new THREE.MeshBasicMaterial({
        map: radial([
          [0, "rgba(255,120,40,0.95)"],
          [0.35, "rgba(255,170,40,0.45)"],
          [1, "rgba(255,170,40,0)"],
        ]),
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        toneMapped: false,
        opacity: 0,
      }),
    );
    this.heat.rotation.x = -Math.PI / 2;
    this.heat.position.set(sock.x + sock.w / 2, 3, sock.y + sock.d / 2);
    t.add(this.heat);
    this.bright = new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 1 });
    this.green = new THREE.LineBasicMaterial({ color: 0x6cff9e, transparent: true, opacity: 1 });
    const tiny = smdMesh(this.smd, fill);
    tiny.position.y = 1.2;
    t.add(tiny);
    for (const p of this.parts) {
      const geo =
        p.kind === "cap" || p.kind === "battery"
          ? new THREE.CylinderGeometry(p.w / 2, p.w / 2, p.h, 20)
          : new THREE.BoxGeometry(p.w, p.h, p.d);
      const g = new THREE.Group();
      g.add(new THREE.Mesh(geo, fill), new THREE.LineSegments(new THREE.EdgesGeometry(geo, 30), line));
      g.position.set(p.x + p.w / 2, 1.2 + p.h / 2, p.y + p.d / 2);
      t.add(g);
      this.twinParts.push({ p, g, home: g.position.clone() });
    }
  }
  /** Thin data lines rising from the twin, a bright dot at the top of each. */
  _lines() {
    let seed = 7;
    const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    const pos = [],
      cols = [],
      dots = [];
    for (let i = 0; i < 18; i++) {
      // along the edges of the twin, like the reference
      const side = i % 4,
        f = rnd();
      const x = side < 2 ? f * B : side === 2 ? 0 : B,
        z = side < 2 ? (side ? B : 0) : f * B;
      const y0 = side % 2 ? -HOLO_Y * (0.55 + rnd() * 0.4) : 2; // some start down at the real board
      const y1 = 22 + rnd() * 55;
      pos.push(x - B / 2, HOLO_Y + y0, z - B / 2, x - B / 2, HOLO_Y + y1, z - B / 2);
      cols.push(0.05, 0.35, 0.32, 0.6, 1, 0.94);
      dots.push(x - B / 2, HOLO_Y + y1, z - B / 2);
    }
    const lg = new THREE.BufferGeometry();
    lg.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    lg.setAttribute("color", new THREE.Float32BufferAttribute(cols, 3));
    this.spin.add(
      new THREE.LineSegments(
        lg,
        new THREE.LineBasicMaterial({
          vertexColors: true,
          transparent: true,
          opacity: 0.8,
          depthWrite: false,
          blending: THREE.AdditiveBlending,
        }),
      ),
    );
    const dg = new THREE.BufferGeometry();
    dg.setAttribute("position", new THREE.Float32BufferAttribute(dots, 3));
    this.dots = new THREE.Points(
      dg,
      new THREE.PointsMaterial({
        color: ICE,
        size: 3.4,
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      }),
    );
    this.spin.add(this.dots);
  }
  /** What each step shows on the twin while its card is pointed at. */
  _steps(time, dt) {
    const f = this.focus;
    const want = f === "analyze" ? 0.75 + 0.25 * Math.sin(time * 3) : 0;
    this.heat.material.opacity += (want - this.heat.material.opacity) * Math.min(1, dt * 5);
    for (const x of this.twinParts) {
      const edges = x.g.children[1];
      const known = f === "understand" && ["socket", "dimm", "pcie16", "m2", "chip"].includes(x.p.kind) && x.p.w > 8;
      const moving = f === "suggest" && x === this.mover;
      edges.material = moving ? this.green : known ? this.bright : this.twinMats.line;
      const to = moving ? x.home.clone().add(new THREE.Vector3(0, 0, -30 + 18 * Math.sin(time * 1.6))) : x.home;
      x.g.position.lerp(to, Math.min(1, dt * 4));
    }
  }
  resize() {
    const w = this.el.clientWidth,
      h = this.el.clientHeight;
    if (!w || !h) return;
    this.r.setSize(w, h);
    this.composer?.setSize(w, h);
    this.camera.aspect = w / h;
    this.wide = w / h;
    // words on the left, steps along the bottom: the scene sits right of center and a little high
    if (this.wide > 1.25) this.camera.setViewOffset(w, h, -w * 0.17, h * 0.1, w, h);
    else this.camera.clearViewOffset();
    this.camera.updateProjectionMatrix();
  }
  start() {
    if (this.running) return;
    this.running = true;
    this.clock.getDelta();
    const run = (this.runId = (this.runId || 0) + 1);
    const loop = () => {
      if (!this.running || run !== this.runId) return; // a newer loop has taken over
      requestAnimationFrame(loop);
      this.frame(Math.min(0.05, this.clock.getDelta()));
    };
    loop();
  }
  stop() {
    this.running = false;
  }
  frame(dt) {
    const time = (performance.now() - this.t0) / 1000;
    this.tilt.lerp(this.tiltWant, Math.min(1, dt * 3));
    const yaw = -0.62,
      pitch = 0.5,
      dist = this.wide < 1 ? 1400 : 1080;
    const target = new THREE.Vector3(0, HOLO_Y * 0.5, 0);
    this.camera.position.set(
      Math.sin(yaw) * Math.cos(pitch) * dist,
      target.y + Math.sin(pitch) * dist,
      Math.cos(yaw) * Math.cos(pitch) * dist,
    );
    this.camera.lookAt(target);
    this.root.rotation.x = this.tilt.y * 0.035;
    this.root.rotation.z = -this.tilt.x * 0.025;
    // only the boards turn: a quarter turn every few seconds, eased
    if (!REDUCED) {
      const k = Math.floor(time / TURN_EVERY),
        into = time - k * TURN_EVERY,
        rest = TURN_EVERY - TURN_TAKES;
      const step = into < rest ? 0 : easeInOut((into - rest) / TURN_TAKES);
      this.spin.rotation.y = -(k + step) * (Math.PI / 2);
    }
    const float = REDUCED ? 0 : Math.sin(time * 1.1) * 2.5;
    this.lift += ((this.focus === "extract" ? 34 : 0) - this.lift) * Math.min(1, dt * 4);
    this.twin.position.y = HOLO_Y + float + this.lift;
    this._steps(time, dt);
    const shimmer = REDUCED ? 1 : 0.9 + 0.1 * Math.sin(time * 2.2);
    this.twinMats.fill.opacity = 0.22 * shimmer;
    this.rim.material.opacity = 0.75 + 0.25 * Math.sin(time * 1.8);
    this.swirls.forEach((l, i) => (l.material.opacity = (i ? 0.3 : 0.5) * (0.7 + 0.3 * Math.sin(time * 0.9 + i))));
    this.dots.material.opacity = 0.7 + 0.3 * Math.sin(time * 2.4);
    this.composer.render();
    this._tags();
  }
  /** Labels in one column right of the boards: the first level with the twin, the last level with the board, the
   *  middle one halfway. Worked out once per screen size, with the scene at rest, so the words stay still while the
   *  boards turn, float and lean. The column clears the boards at every angle of their turn. */
  _tags() {
    if (!this.tagEls) this.tagEls = [...document.querySelectorAll(".hz-tag")];
    const w = this.el.clientWidth,
      h = this.el.clientHeight;
    if (this.tagSize === `${w}x${h}`) return;
    this.tagSize = `${w}x${h}`;
    const lean = this.root.rotation.clone();
    this.root.rotation.set(0, 0, 0); // measure the scene at rest
    this.root.updateMatrixWorld(true);
    const R = B * 0.72; // half the board's diagonal, plus a little
    const px = (x, y, z) => {
      const v = this.root.localToWorld(new THREE.Vector3(x, y, z)).project(this.camera);
      return [((v.x + 1) / 2) * w, ((1 - v.y) / 2) * h];
    };
    let right = 0;
    const edge = { [HOLO_Y]: [0, 0], 0: [0, 0] }; // the right-most point at each height
    for (let i = 0; i < 24; i++) {
      const a = (i / 24) * Math.PI * 2;
      for (const y of [HOLO_Y, 0]) {
        const p = px(Math.cos(a) * R, y, Math.sin(a) * R);
        if (p[0] > edge[y][0]) edge[y] = p;
        right = Math.max(right, p[0]);
      }
    }
    this.root.rotation.copy(lean);
    this.root.updateMatrixWorld(true);
    right = Math.min(right + 16, w - 250); // keep the words on screen
    const yTop = edge[HOLO_Y][1],
      yBottom = edge[0][1],
      n = this.tagEls.length;
    this.tagEls.forEach((el, i) => {
      const y = n > 1 ? yTop + ((yBottom - yTop) * i) / (n - 1) : yTop;
      el.style.transform = `translate3d(${right}px, ${y}px, 0) translateY(-50%)`;
    });
  }
}

// ------------------------------------------------------------------ page wiring
let scene = null;
const page = $("#page-splash");
// pointing at a step shows it on the twin
for (const li of document.querySelectorAll(".hz-cards li")) {
  li.addEventListener("pointerenter", () => scene && (scene.focus = li.dataset.show));
  li.addEventListener("pointerleave", () => scene && (scene.focus = null));
}

function webgl() {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}
onPage("splash", () => {
  crumbs([]);
  if (!scene) {
    if (!webgl()) page.classList.add("no-3d");
    else
      try {
        scene = new Scene($("#hz-canvas"));
      } catch (e) {
        console.error(e);
        page.classList.add("no-3d");
      }
  }
  scene?.start();
  alignCopy();
});
// the heading starts just left of the first step's line, so the page reads in one column
function alignCopy() {
  const first = document.querySelector(".hz-cards li span");
  const copy = document.querySelector(".hz-copy");
  if (!first || !copy || innerWidth <= 900) return copy?.style.removeProperty("left");
  const shift = first.getBoundingClientRect().left - 48 - copy.querySelector("h1").getBoundingClientRect().left;
  if (Math.abs(shift) > 0.5 && copy.offsetParent) copy.style.left = `${copy.offsetLeft + shift}px`;
}
window.addEventListener("resize", alignCopy);
setInterval(() => where().page === "splash" && alignCopy(), 400); // fonts and scrollbars can shift the steps
window.addEventListener("hashchange", () => {
  if (where().page !== "splash") scene?.stop();
});
