// 3D viewer: one board (GLB model or PLY scan), numbered part markers, pick boxes, type / heat colours, free space,
// option boxes from the assistant, camera presets, linked cameras (compare), screenshots. Model units: mm, Z up.
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { PLYLoader } from "three/addons/loaders/PLYLoader.js";
import { CSS2DRenderer, CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";

const EDGES = [0, 1, 1, 2, 2, 3, 3, 0, 4, 5, 5, 6, 6, 7, 7, 4, 0, 4, 1, 5, 2, 6, 3, 7];
const TRIS = [
  0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7,
];
const PALETTE = [
  "#5B8DEF",
  "#F59F00",
  "#37B24D",
  "#E64980",
  "#7950F2",
  "#15AABF",
  "#FD7E14",
  "#82C91E",
  "#BE4BDB",
  "#FA5252",
  "#20C997",
  "#FCC419",
];
const typeColour = {};
export function colourOf(type) {
  if (!typeColour[type]) typeColour[type] = PALETTE[Object.keys(typeColour).length % PALETTE.length];
  return typeColour[type];
}
export function heatColour(t) {
  const x = Math.max(0, Math.min(1, ((t ?? 25) - 25) / 65));
  return new THREE.Color().setHSL(0.62 - 0.62 * x, 0.85, 0.5).getStyle();
}
export function boxGeo(corners) {
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(corners.flat()), 3));
  g.setIndex(TRIS);
  g.computeVertexNormals();
  return g;
}
export function boxObj(corners, colour, opacity = 0.35, lines = true) {
  const g = new THREE.Group();
  if (opacity > 0)
    g.add(
      new THREE.Mesh(
        boxGeo(corners),
        new THREE.MeshBasicMaterial({
          color: colour,
          transparent: true,
          opacity,
          side: THREE.DoubleSide,
          depthWrite: false,
        }),
      ),
    );
  if (lines) {
    const lg = new THREE.BufferGeometry();
    lg.setAttribute("position", new THREE.BufferAttribute(new Float32Array(corners.flat()), 3));
    lg.setIndex(EDGES);
    g.add(
      new THREE.LineSegments(lg, new THREE.LineBasicMaterial({ color: colour, depthTest: false, transparent: true })),
    );
  }
  return g;
}
export function label(text, pos, cls, onclick) {
  const el = document.createElement("div");
  el.className = "mk " + (cls || "");
  el.textContent = text;
  el.style.pointerEvents = "auto";
  if (onclick)
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      onclick();
    });
  const o = new CSS2DObject(el);
  o.position.set(...pos);
  return o;
}
export function clear(g) {
  while (g.children.length) {
    const c = g.children.pop();
    c.traverse?.((o) => {
      if (o.element) o.element.remove();
      o.geometry?.dispose?.();
    });
  }
}

/** The stage backdrop: a soft radial glow behind the PCB instead of a flat fill (lightly dithered: no banding). */
function stageBackdrop() {
  const n = 512,
    c = document.createElement("canvas");
  c.width = c.height = n;
  const g = c.getContext("2d");
  const grd = g.createRadialGradient(n / 2, n * 0.42, n * 0.04, n / 2, n / 2, n * 0.72);
  grd.addColorStop(0, "#1d302b");
  grd.addColorStop(1, "#0a1311");
  g.fillStyle = grd;
  g.fillRect(0, 0, n, n);
  const img = g.getImageData(0, 0, n, n);
  for (let i = 0; i < img.data.length; i += 4) {
    const d = (Math.random() - 0.5) * 3;
    img.data[i] += d;
    img.data[i + 1] += d;
    img.data[i + 2] += d;
  }
  g.putImageData(img, 0, 0);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/** A soft contact shadow texture: dark in the middle, fading to nothing at the edges. */
let shadowTex = null;
function contactShadow() {
  if (shadowTex) return shadowTex;
  const n = 256,
    c = document.createElement("canvas");
  c.width = c.height = n;
  const g = c.getContext("2d");
  const grd = g.createRadialGradient(n / 2, n / 2, 0, n / 2, n / 2, n / 2);
  grd.addColorStop(0, "rgba(0,0,0,0.6)");
  grd.addColorStop(0.55, "rgba(0,0,0,0.35)");
  grd.addColorStop(1, "rgba(0,0,0,0)");
  g.fillStyle = grd;
  g.fillRect(0, 0, n, n);
  shadowTex = new THREE.CanvasTexture(c);
  return shadowTex;
}

export class Viewer {
  constructor(el) {
    this.el = el;
    this.opts = { labels: true, types: false, heat: false, free: false };
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    el.appendChild(this.renderer.domElement);
    this.labels = new CSS2DRenderer();
    Object.assign(this.labels.domElement.style, { position: "absolute", inset: "0", pointerEvents: "none" });
    el.appendChild(this.labels.domElement);
    this.scene = new THREE.Scene();
    this.scene.background = stageBackdrop();
    this.camera = new THREE.PerspectiveCamera(35, 1, 0.1, 1e6);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x334455, 1.5));
    const sun = new THREE.DirectionalLight(0xffffff, 1.5);
    sun.position.set(1, 3, 2);
    this.scene.add(sun);
    const fill = new THREE.DirectionalLight(0xffffff, 0.5);
    fill.position.set(-2, 1, -1);
    this.scene.add(fill);
    const rim = new THREE.DirectionalLight(0xbfe8da, 0.7); // from behind: a cool edge that lifts the PCB off the stage
    rim.position.set(-2, 1.2, -3);
    this.scene.add(rim);
    this.world = new THREE.Group();
    this.world.rotation.x = -Math.PI / 2;
    this.scene.add(this.world);
    this.overlay = new THREE.Group();
    this.markers = new THREE.Group();
    this.picks = new THREE.Group();
    this.typesG = new THREE.Group();
    this.world.add(this.overlay, this.markers, this.picks, this.typesG);
    this.model = null;
    this.data = null;
    this.radius = 50;
    this.centre = new THREE.Vector3();
    this.originals = new Map();
    this.onPick = null;
    this.linked = null;
    this._sync = false;
    this.lastViewer = null;
    new ResizeObserver(() => this.resize()).observe(el);
    this.resize();
    const ray = new THREE.Raycaster(),
      m = new THREE.Vector2();
    let down = null;
    this.renderer.domElement.addEventListener("pointerdown", (e) => (down = [e.clientX, e.clientY]));
    this.renderer.domElement.addEventListener("pointerup", (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4 || !this.onPick) return;
      const r = this.renderer.domElement.getBoundingClientRect();
      m.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(m, this.camera);
      const hit = ray.intersectObjects(this.picks.children, false);
      if (hit.length) {
        // the smallest part under the cursor wins (a chip on a heatsink...)
        hit.sort((a, b) => a.object.userData.area - b.object.userData.area || a.distance - b.distance);
        this.onPick(hit[0].object.userData.id);
      }
    });
    this.controls.addEventListener("change", () => this._mirror());
    this.onHover = null; // (part id or null, pointer event) while the pointer moves over the board
    let hoverAt = 0;
    this.renderer.domElement.addEventListener("pointermove", (e) => {
      if (!this.onHover || e.buttons || performance.now() - hoverAt < 50) return;
      hoverAt = performance.now();
      const r = this.renderer.domElement.getBoundingClientRect();
      m.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(m, this.camera);
      const hit = ray.intersectObjects(this.picks.children, false);
      hit.sort((a, b) => a.object.userData.area - b.object.userData.area || a.distance - b.distance);
      this.onHover(hit.length ? hit[0].object.userData.id : null, e);
    });
    this.renderer.domElement.addEventListener("pointerleave", (e) => this.onHover?.(null, e));
    this.onFrame = null; // called every drawn frame with the seconds since the last one
    this.anim = null; // a running camera flight
    this.active = true;
    let last = performance.now();
    const loop = () => {
      requestAnimationFrame(loop);
      const now = performance.now(),
        dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      if (!this.visible()) return;
      this._fly(now);
      this.onFrame?.(dt);
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
      this.labels.render(this.scene, this.camera);
      if (now - (this._dcAt || 0) > 120) {
        this._dcAt = now;
        this.declutter();
      }
    };
    loop();
  }
  /**
   * Hide part numbers that would overlap: labels are placed in priority order (the selected part, then larger parts)
   * and one that would cover an already placed label or a comment pin is hidden. Zooming in reveals more.
   * Hidden parts stay clickable on the model.
   */
  declutter() {
    const marks = this.markers.children;
    if (!marks.length) return;
    const w = this.el.clientWidth,
      h = this.el.clientHeight;
    if (!w || !h) return;
    const v = new THREE.Vector3(),
      sizes = (this._labelSizes ||= new Map()),
      area = (this._areaById ||= new Map((this.data?.parts || []).map((p) => [String(p.id), p.size[0] * p.size[1]])));
    const rect = (o) => {
      const el = o.element;
      if (el.style.display === "none") return null; // behind the camera
      o.getWorldPosition(v).project(this.camera);
      const key = el.className.includes("cpin") ? "pin" + el.textContent.length : el.textContent.length;
      if (!sizes.has(key) && el.offsetWidth) sizes.set(key, [el.offsetWidth, el.offsetHeight]);
      const [bw, bh] = sizes.get(key) || [22, 16];
      const x = (v.x * 0.5 + 0.5) * w,
        y = (-v.y * 0.5 + 0.5) * h,
        pad = 2;
      return [x - bw / 2 - pad, y - bh / 2 - pad, x + bw / 2 + pad, y + bh / 2 + pad];
    };
    const placed = [];
    const free = (r) => !placed.some((q) => r[0] < q[2] && r[2] > q[0] && r[1] < q[3] && r[3] > q[1]);
    for (const o of [...(this.commentsG?.children || []), ...this.overlay.children]) {
      const r = o.element && rect(o);
      if (r) placed.push(r);
    }
    const order = [...marks].sort(
      (a, b) =>
        b.element.classList.contains("hi") - a.element.classList.contains("hi") ||
        (area.get(b.element.dataset.id) || 0) - (area.get(a.element.dataset.id) || 0),
    );
    for (const o of order) {
      const r = rect(o);
      const show = !r || o.element.classList.contains("hi") || free(r);
      if (r && show) placed.push(r);
      o.element.classList.toggle("mk-off", !show);
    }
  }
  visible() {
    // only draw when on screen (saves the GPU when several viewers exist)
    if (!this.active || !this.el.clientWidth) return false;
    for (let e = this.el; e; e = e.parentElement) {
      if (e.classList?.contains("hidden") || e.style?.visibility === "hidden") return false;
    }
    return true;
  }
  resize() {
    const w = this.el.clientWidth,
      h = this.el.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
    this.camera.aspect = w / h;
    // a panel covering the right of the stage: shift the picture so its centre is the centre of what is visible
    if (this.inset) this.camera.setViewOffset(w, h, this.inset / 2, 0, w, h);
    else this.camera.clearViewOffset();
    this.camera.updateProjectionMatrix();
  }
  /** Tell the viewer how many pixels on its right are covered by a panel (0 when none). */
  setInset(px) {
    if ((this.inset || 0) === px) return;
    this.inset = px;
    this.resize();
  }
  up() {
    return new THREE.Vector3(...(this.data?.up || [0, 0, 1])).applyQuaternion(this.world.quaternion).normalize();
  }
  setView(v) {
    const up = this.up();
    const dirs = {
      top: up.clone(),
      bottom: up.clone().negate(),
      front: new THREE.Vector3(0, 0, 1),
      back: new THREE.Vector3(0, 0, -1),
      right: new THREE.Vector3(1, 0, 0),
      left: new THREE.Vector3(-1, 0, 0),
      iso: new THREE.Vector3(0.75, 0, 1)
        .normalize()
        .multiplyScalar(0.8)
        .add(up.clone().multiplyScalar(0.95))
        .normalize(),
    };
    const d = (dirs[v] || dirs.iso).clone();
    const dist = (this.radius / Math.sin(THREE.MathUtils.degToRad(this.camera.fov / 2))) * 1.02;
    this.camera.up.copy(Math.abs(d.dot(up)) > 0.95 ? new THREE.Vector3(0, 0, -1) : up);
    this.camera.position.copy(this.centre).add(d.multiplyScalar(dist));
    this.camera.near = dist / 200;
    this.camera.far = dist * 100;
    this.camera.updateProjectionMatrix();
    this.controls.target.copy(this.centre);
    this.controls.update();
  }
  async load(bid, data) {
    this.data = data;
    if (this.model) {
      this.world.remove(this.model);
      this.model = null;
    }
    this.originals.clear();
    const url = `/api/boards/${bid}/model?t=${Date.now()}`;
    if ((data.viewer_file || "").endsWith(".ply")) {
      const g = await new PLYLoader().loadAsync(url);
      g.computeBoundingBox();
      const z0 = g.boundingBox.min.z,
        z1 = g.boundingBox.max.z,
        p = g.attributes.position,
        col = new Float32Array(p.count * 3),
        c = new THREE.Color();
      for (let i = 0; i < p.count; i++) {
        c.setHSL(0.6 - (0.6 * (p.getZ(i) - z0)) / Math.max(1e-6, z1 - z0), 0.7, 0.55);
        col.set([c.r, c.g, c.b], i * 3);
      }
      g.setAttribute("color", new THREE.BufferAttribute(col, 3));
      this.model = new THREE.Points(
        g,
        new THREE.PointsMaterial({ size: Math.max(0.12, (z1 - z0) / 200), vertexColors: true }),
      );
    } else if (data.viewer_file) {
      const gl = await new GLTFLoader().loadAsync(url);
      this.model = gl.scene;
      this.model.traverse((o) => {
        if (o.isMesh) {
          o.material = o.material.clone();
          o.material.side = THREE.DoubleSide;
          this.originals.set(o, o.material.clone());
        }
      });
    }
    if (this.model) this.world.add(this.model);
    this.world.updateMatrixWorld(true);
    const bb = new THREE.Box3().setFromObject(this.model || this.world);
    bb.getCenter(this.centre);
    this.radius = Math.max(5, bb.getSize(new THREE.Vector3()).length() / 2);
    this._ground(bb);
    this.buildParts();
    this.setView("iso");
  }
  /** A soft shadow under the PCB, facing up (so it is invisible from below). */
  _ground(bb) {
    if (this.groundMesh) {
      this.scene.remove(this.groundMesh);
      this.groundMesh.geometry.dispose();
    }
    const up = this.up(),
      size = bb.getSize(new THREE.Vector3()).toArray(),
      a = up.toArray().map(Math.abs),
      k = a.indexOf(Math.max(...a)); // the axis the PCB faces
    const [gw, gl] = k === 0 ? [size[2], size[1]] : k === 1 ? [size[0], size[2]] : [size[0], size[1]];
    const mesh = new THREE.Mesh(
      new THREE.PlaneGeometry(gw * 1.35, gl * 1.35),
      new THREE.MeshBasicMaterial({ map: contactShadow(), transparent: true, depthWrite: false, toneMapped: false }),
    );
    mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), up);
    mesh.position.copy(this.centre).addScaledVector(up, -(size[k] / 2 + this.radius * 0.01));
    mesh.renderOrder = -1;
    this.scene.add(mesh);
    this.groundMesh = mesh;
  }
  buildParts() {
    this._areaById = null; // part sizes for label priority, rebuilt on the next declutter
    clear(this.picks);
    clear(this.typesG);
    if (!this.data) return;
    for (const p of this.data.parts) {
      const mesh = new THREE.Mesh(boxGeo(p.box), new THREE.MeshBasicMaterial({ side: THREE.DoubleSide }));
      mesh.visible = false;
      mesh.userData = { id: p.id, area: p.size[0] * p.size[1] };
      this.picks.add(mesh);
    }
    this.drawMarkers();
    this.drawTypes();
    this.apply(this.lastViewer);
  }
  /** Comment pins: a numbered speech bubble over every part with open comments (``counts``: part id to count). */
  setCommentPins(counts, onClick) {
    if (!this.commentsG) {
      this.commentsG = new THREE.Group();
      this.world.add(this.commentsG);
    }
    clear(this.commentsG);
    this.commentCounts = counts || {};
    if (!this.data) return;
    const up = this.data.up || [0, 0, 1];
    for (const p of this.data.parts) {
      const n = this.commentCounts[p.id];
      if (!n) continue;
      const pin = label(
        String(n),
        p.pos.map((v, i) => v + up[i] * 0.6),
        "cpin",
        () => onClick?.(p.id),
      );
      pin.element.title = `${n} open comment${n > 1 ? "s" : ""} on #${p.id} ${p.name || ""}`;
      this.commentsG.add(pin);
    }
  }
  drawMarkers() {
    clear(this.markers);
    if (!this.data || !this.opts.labels) return;
    const up = this.data.up || [0, 0, 1];
    const many = this.data.parts.length > 250;
    for (const p of this.data.parts) {
      if (many && p.size[0] * p.size[1] < 6) continue; // hide numbers on tiny parts when crowded (still clickable)
      const l = label(
        String(p.id),
        p.pos.map((v, i) => v + up[i] * 0.4),
        "",
        () => this.onPick?.(p.id),
      );
      if (this.opts.heat) {
        l.element.style.background = heatColour(p.temp_c);
        l.element.title = `${p.temp_c ?? "-"} °C`;
      } else if (this.opts.types) l.element.style.background = colourOf(p.type);
      l.element.dataset.id = p.id;
      this.markers.add(l);
    }
  }
  drawTypes() {
    clear(this.typesG);
    if (!this.data || !(this.opts.types || this.opts.heat)) return;
    for (const p of this.data.parts) {
      const c = this.opts.heat ? heatColour(p.temp_c) : colourOf(p.type);
      this.typesG.add(boxObj(p.box, c, 0.45, false));
    }
  }
  set(k, v) {
    this.opts[k] = v;
    this.drawMarkers();
    this.drawTypes();
    this.apply(this.lastViewer);
  }
  apply(v) {
    this.lastViewer = v;
    clear(this.overlay);
    this.el.querySelectorAll(".mk.hi").forEach((e) => e.classList.remove("hi"));
    if (this.opts.free && this.data)
      for (const s of this.data.free_spots) {
        this.overlay.add(boxObj(s.box, 0x37b24d, 0.3));
        const c = s.box.slice(4).reduce((a, b) => a.map((x, i) => x + b[i] / 4), [0, 0, 0]);
        this.overlay.add(label("S" + s.id, c, "spot"));
      }
    if (!v || !this.data) return;
    const byId = Object.fromEntries(this.data.parts.map((p) => [p.id, p]));
    for (const id of v.highlight || []) {
      const p = byId[id];
      if (!p) continue;
      this.overlay.add(boxObj(p.box, 0xffd43b, 0.22));
      this.el.querySelector(`.mk[data-id="${id}"]`)?.classList.add("hi");
    }
    for (const o of v.options || []) {
      if (!o.box) continue;
      this.overlay.add(boxObj(o.box, o.rank === 1 ? 0x37b24d : 0xf59f00, 0.55));
      this.overlay.add(label(String(o.rank), o.pos || o.box[4], "opt r" + o.rank));
    }
  }
  /** Fly the camera to a part (animated unless the user prefers reduced motion). */
  focus(id, ms = 700, tight = false) {
    const p = this.data?.parts.find((q) => q.id === id);
    if (!p) return;
    const c = new THREE.Vector3(...p.pos).applyMatrix4(this.world.matrixWorld);
    const off = this.camera.position.clone().sub(this.controls.target);
    const r = tight
      ? Math.max(22, Math.max(p.size[0], p.size[1]) * 1.6)
      : Math.max(30, Math.max(p.size[0], p.size[1]) * 4);
    off.setLength(r / Math.sin(THREE.MathUtils.degToRad(this.camera.fov / 2)));
    this.flyTo(c.clone().add(off), c, ms);
  }
  /** Animate the camera to a position looking at a target. */
  flyTo(position, target, ms = 700) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) ms = 0;
    this.anim = {
      t0: performance.now(),
      ms: Math.max(1, ms),
      p0: this.camera.position.clone(),
      q0: this.controls.target.clone(),
      p1: position.clone(),
      q1: target.clone(),
    };
  }
  _fly(now) {
    const a = this.anim;
    if (!a) return;
    const t = Math.min(1, (now - a.t0) / a.ms),
      k = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    this.camera.position.lerpVectors(a.p0, a.p1, k);
    this.controls.target.lerpVectors(a.q0, a.q1, k);
    if (t >= 1) this.anim = null;
  }
  /** Colour parts by id (`{id: "#hex"}`), e.g. added / missing / moved in a comparison. */
  paint(colours, opacity = 0.6) {
    clear(this.typesG);
    if (!this.data || !colours) return;
    for (const p of this.data.parts) if (colours[p.id]) this.typesG.add(boxObj(p.box, colours[p.id], opacity, true));
    this.markers.children.forEach((l) => {
      const c = colours[+l.element.dataset.id];
      if (c) l.element.style.background = c;
    });
  }
  colour(hex) {
    let best = null,
      area = -1;
    this.model?.traverse((o) => {
      if (!o.isMesh) return;
      o.geometry.computeBoundingBox();
      const s = o.geometry.boundingBox.getSize(new THREE.Vector3());
      const a = [s.x * s.y, s.y * s.z, s.x * s.z].sort((p, q) => q - p)[0];
      if (a > area) {
        area = a;
        best = o;
      }
    });
    if (!best) return;
    best.material.vertexColors = false;
    best.material.map = null;
    best.material.color = new THREE.Color(hex);
    best.material.needsUpdate = true;
  }
  resetColours() {
    this.originals.forEach((mat, o) => (o.material = mat.clone()));
  }
  spin(on) {
    this.controls.autoRotate = on;
    this.controls.autoRotateSpeed = 1.2;
  }
  screenshot(name) {
    const a = document.createElement("a");
    a.download = (name || "pcb") + ".png";
    a.href = this.renderer.domElement.toDataURL("image/png");
    a.click();
  }
  link(other) {
    this.linked = other;
  }
  _mirror() {
    if (!this.linked || this._sync) return;
    const o = this.linked;
    o._sync = true;
    const off = this.camera.position
      .clone()
      .sub(this.controls.target)
      .multiplyScalar(o.radius / this.radius);
    o.camera.position.copy(o.controls.target).add(off);
    o.camera.up.copy(this.camera.up);
    o.controls.update();
    o._sync = false;
  }
  clearBoard() {
    if (this.model) this.world.remove(this.model);
    this.model = null;
    this.data = null;
    clear(this.markers);
    clear(this.overlay);
    clear(this.picks);
    clear(this.typesG);
  }
}

// Small viewer for one part: real size in mm, textured with the photo close-up when there is one, dimensions, 360° spin.
export class MiniViewer {
  constructor(el) {
    this.el = el;
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    el.appendChild(this.renderer.domElement);
    this.labels = new CSS2DRenderer();
    Object.assign(this.labels.domElement.style, { position: "absolute", inset: "0", pointerEvents: "none" });
    el.appendChild(this.labels.domElement);
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0e1917);
    this.camera = new THREE.PerspectiveCamera(35, 1, 0.1, 1e5);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.autoRotate = true;
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x334455, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    sun.position.set(2, 4, 3);
    this.scene.add(sun);
    this.g = new THREE.Group();
    this.scene.add(this.g);
    this.observer = new ResizeObserver(() => this.resize());
    this.observer.observe(el);
    this.resize();
    const loop = () => {
      requestAnimationFrame(loop);
      if (!this.el.clientWidth || !this.el.offsetParent || this.el.closest("#detail:not(.open)")) return;
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
      this.labels.render(this.scene, this.camera);
    };
    loop();
  }
  /** Move this viewer into another element (re-uses the same WebGL context). */
  attach(el) {
    if (el === this.el) return;
    el.append(this.renderer.domElement, this.labels.domElement);
    this.observer.disconnect();
    this.el = el;
    this.observer.observe(el);
    this.resize();
  }
  resize() {
    const w = this.el.clientWidth,
      h = this.el.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }
  show(p, cropUrl) {
    clear(this.g);
    const [w, d, h0] = p.size,
      h = Math.max(0.3, h0);
    const col = colourOf(p.type);
    const side = new THREE.MeshStandardMaterial({ color: col, roughness: 0.6, metalness: 0.1 });
    let top = side;
    if (cropUrl) {
      const tex = new THREE.TextureLoader().load(cropUrl);
      tex.colorSpace = THREE.SRGBColorSpace;
      top = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.7 });
    }
    let mesh;
    if (p.shape === "circle") {
      mesh = new THREE.Mesh(new THREE.CylinderGeometry(w / 2, w / 2, h, 48), [side, top, side]);
      mesh.scale.z = d / w;
    } else {
      mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), [side, side, top, side, side, side]);
    }
    mesh.position.y = h / 2;
    this.g.add(mesh);
    const pcb = new THREE.Mesh(
      new THREE.BoxGeometry(w * 1.8 + 4, 1.6, d * 1.8 + 4),
      new THREE.MeshStandardMaterial({ color: 0x1d4d33, roughness: 0.9 }),
    );
    pcb.position.y = -0.8;
    this.g.add(pcb);
    const e = new THREE.LineSegments(
      new THREE.EdgesGeometry(mesh.geometry),
      new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.35 }),
    );
    e.position.copy(mesh.position);
    e.scale.copy(mesh.scale);
    this.g.add(e);
    const L = (t, pos) => {
      const el = document.createElement("div");
      el.className = "mk dim";
      el.textContent = t;
      const o = new CSS2DObject(el);
      o.position.set(...pos);
      this.g.add(o);
    };
    L(`W ${w} mm`, [0, 0.1, d / 2 + Math.max(2, d * 0.15)]);
    L(`L ${d} mm`, [w / 2 + Math.max(2, w * 0.15), 0.1, 0]);
    L(`H ${h0} mm`, [-w / 2, h + Math.max(1, h * 0.2), -d / 2]);
    const r = Math.max(w, d, h) * 1.6 + 4;
    this.camera.position.set(r * 0.9, r * 0.75, r * 0.9);
    this.camera.near = r / 100;
    this.camera.far = r * 100;
    this.camera.updateProjectionMatrix();
    this.controls.target.set(0, h / 3, 0);
    this.controls.update();
  }
}
