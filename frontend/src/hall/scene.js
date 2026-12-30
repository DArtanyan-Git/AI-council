// The council chamber: a slim stone table under studio light, 2 to 5 equal members, one contour in the table that closes when they agree.
// The scene only shows what the round state says; it holds no logic of its own. Colours come from the CSS of the page.
import * as THREE from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { makeBody, drawFace, Spring, TAU, clamp } from "./bodies.js";
import { makeGenie, drawGenieFace, castReady, stills } from "./genies.js";
import { sheet, circle, outline, stone, soft, drawCard, CARD } from "./parts.js";
import { createBowl, loft, R, SEG, GROOVE } from "./bowl.js";

const V = (x = 0, y = 0, z = 0) => new THREE.Vector3(x, y, z);
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const THEMES = { // the light theme has no coloured light, no rim light and no glow
  dark: { hemi: 0.42, env: 0.3, key: 1.9, rim: 2.6, shade: 0.75 },
  light: { hemi: 0.75, env: 0.5, key: 1.55, rim: 0, shade: 0.2 },
};
const TOP = -0.42, FLOOR = -1.3, LIFT = 0.16, DEPTH = 1.6, TABLE = V(0, TOP, DEPTH - 0.7), CENTRE = V(0, TOP + 0.1, TABLE.z), OVER = V(0, TOP + 0.52, 0.4), TILT = 0.33;
// How a verdict shapes the member's part of the contour: how much of it is lit, how far it is pulled out, the gap for a remark in its middle.
const PART = { agree: { len: 0.965, pull: 0, hole: 0 }, partial: { len: 0.9, pull: 0.07, hole: 0.17 }, disagree: { len: 0.62, pull: 0.3, hole: 0 }, propose: { len: 0.74, pull: 0, hole: 0 } };
const SPACING = { 1: 0, 2: 3.3, 3: 3.1, 4: 2.75, 5: 2.65 };
const REST = { hx: 0, hy: 1.32, hz: 0, yaw: 0, pitch: 0, roll: 0, open: 0, by: 0.22, lean: 0, lx: -0.62, ly: 0.12, lz: 0.95, rx: 0.62, ry: 0.12, rz: 0.95, lt: 0, rt: 0, power: 1, eye: 1, lookX: 0, lookY: 0, angry: 0, happy: 0, talk: 0, ears: 0, fwd: 0, rise: 0 };
const spring = (values, k = 48) => new Spring(values, k, 2 * Math.sqrt(k)); // critically damped: arrives in 0.6 to 0.9 s and never overshoots
const flat = (color, opacity = 1, extra = {}) => new THREE.MeshBasicMaterial({ color, transparent: true, opacity, depthWrite: false, side: THREE.DoubleSide, toneMapped: false, ...extra });
const lum = (color, opacity, extra) => { const m = flat(color, opacity, extra); m.userData.lum = true; return m; }; // light in the dark theme, plain paint in the light one
const rowAt = (T) => Math.floor(T / 0.8) % 5;

export function createHall(stage, onAnchor) {
  let renderer = null;
  try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" }); } catch { /* no WebGL: portraits in the folded strip stand in */ }
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(24, 3, 0.1, 80);
  if (renderer) {
    renderer.shadowMap.enabled = true; renderer.shadowMap.autoUpdate = false; renderer.shadowMap.type = THREE.PCFShadowMap; renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.05;
    stage.append(renderer.domElement);
    const pmrem = new THREE.PMREMGenerator(renderer), room = new RoomEnvironment(); scene.environment = pmrem.fromScene(room, 0.04).texture; pmrem.dispose(); room.dispose();
  }
  // ── studio light: nothing of it is visible ──
  const hemi = new THREE.HemisphereLight("#ffffff", "#8b8f90", 1), key = new THREE.DirectionalLight("#fff6ea", 2), rimL = new THREE.DirectionalLight("#e4eef2", 2), rimR = new THREE.DirectionalLight("#ffeeda", 1.6);
  key.position.set(1.6, 7.5, 6); key.target.position.set(0, 0, -0.4); key.castShadow = true; key.shadow.mapSize.set(2048, 1024); key.shadow.radius = 6; key.shadow.bias = -0.0006; key.shadow.normalBias = 0.03;
  Object.assign(key.shadow.camera, { left: -7, right: 7, top: 3.5, bottom: -3.5, near: 1, far: 18 }); rimL.position.set(-5, 4.5, -7); rimR.position.set(5, 4.5, -7); scene.add(hemi, key, key.target, rimL, rimR);
  // ── table ──
  const topMat = new THREE.MeshStandardMaterial({ map: stone, roughness: 0.62, metalness: 0.08, side: THREE.DoubleSide }), edgeMat = new THREE.MeshStandardMaterial({ roughness: 0.38, metalness: 0.45, side: THREE.DoubleSide }), bowl = createBowl();
  const table = new THREE.Group(), topMesh = new THREE.Mesh(loft(3), topMat), edgeMesh = new THREE.Mesh(new THREE.BufferGeometry(), edgeMat), dividers = new THREE.Mesh(new THREE.BufferGeometry(), lum("#fff", 0.22));
  topMesh.frustumCulled = false; topMesh.receiveShadow = edgeMesh.receiveShadow = true; table.position.copy(TABLE); table.add(topMesh, edgeMesh, dividers, bowl.group); scene.add(table);
  const blob = (parent, y) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), flat("#000", 0, { map: soft })); m.rotation.x = -Math.PI / 2; m.position.y = y; m.renderOrder = -2; parent.add(m); return m; };
  // Grounded studio floor plane (no walls): adds spatial depth and catches soft ambient shadows under table & figures.
  const floorMat = new THREE.MeshStandardMaterial({ color: "#15191d", roughness: 0.92, metalness: 0.02, transparent: true, opacity: 0.55, map: soft });
  const floorDisc = new THREE.Mesh(new THREE.CircleGeometry(10.5, 64), floorMat);
  floorDisc.rotation.x = -Math.PI / 2;
  floorDisc.position.set(0, FLOOR - 0.02, TABLE.z - 0.4);
  floorDisc.receiveShadow = true;
  floorDisc.renderOrder = -4;
  scene.add(floorDisc);
  const under = blob(scene, FLOOR);
  const oneS = spring({ unity: 0, sealed: 0 }, 30); let rim = []; // rim: outer edge of the stone, the inner one follows the bowl
  const fitTop = () => topMesh.geometry.userData.set((i, j) => { const [x, z] = bowl.column(i, GROOVE), o = rim[i], k = j / 2; return [x + (o[0] - x) * k, 0, z + (o[2] - z) * k]; });
  // ── the word goes over ──
  let link = null;
  const dropLink = () => { if (link) { scene.remove(link); dispose(link); link = null; } };

  let seats = [], state = null, step = "", stepAt = 0, tone = THEMES.dark, dark = true, ink = {}, awake = true, compact = false, listen = 0, toss = null, question = null, glowNow = 0;

  function dispose(o) { o.traverse((m) => { m.geometry?.dispose(); for (const x of [m.material].flat()) if (x) { x.map?.isCanvasTexture && x.map !== soft && x.map !== stone && x.map.dispose(); x.dispose(); } }); }
  const paintLum = (root) => root.traverse((o) => { if (o.material?.userData?.lum) o.material.blending = dark ? THREE.AdditiveBlending : THREE.NormalBlending; });
  // The mind over the head is drawn with light; on a light background it becomes a plain drawing in the member's colour.
  function tuneMind(b) { b.brain.traverse((o) => { if (o === b.brain || !o.material) return; if (o.isSprite) o.material.opacity = dark ? 0.55 : 0; else if (o.isLine) { o.material.blending = dark ? THREE.AdditiveBlending : THREE.NormalBlending; o.material.color.copy(dark ? b.light : shadeOf(b)); } else o.material.color.copy(dark ? new THREE.Color("#fff") : shadeOf(b)); }); }
  const shadeOf = (b) => b.color.clone().multiplyScalar(0.72);

  function setSeats(list) {
    dropLink(); toss = null;
    for (const s of seats) { scene.remove(s.body.root); s.body.genie ? s.body.dispose() : dispose(s.body.root); for (const o of [s.card.mesh, s.inlay, s.blob]) { o.removeFromParent(); dispose(o); } }
    const n = list.length;
    seats = list.map((cfg, i) => {
      const body = cfg.hero && castReady() ? makeGenie(cfg.hero, cfg.color) : makeBody(cfg.shape, cfg.color), mid = (i - (n - 1) / 2) * TAU / n, half = Math.PI / n;
      const s = { id: cfg.id, hero: cfg.hero, i, mid, half, u: n === 1 ? 0 : i / (n - 1) * 2 - 1, side: 1, body, sp: spring(REST, 60), blink: 2 + Math.random() * 3, glance: 0, gaze: null, st: { status: "idle", verdict: "", progress: 0 }, since: 0, t0: Math.random() * 9 };
      s.out = V(Math.sin(mid), 0, -Math.cos(mid)); s.home = V();
      s.part = spring({ len: 0, pull: 0, hole: 0 }, 40); s.colour = body.color.clone();
      const c = document.createElement("canvas"); [c.width, c.height] = CARD; const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
      s.card = { mesh: new THREE.Mesh(new THREE.PlaneGeometry(0.74, 0.56), flat("#fff", 1, { map: tex })), g: c.getContext("2d"), tex, key: "", in: spring({ s: 0 }, 70) }; s.card.mesh.renderOrder = 4;
      s.inlay = new THREE.Mesh(new THREE.BufferGeometry(), lum("#fff", 0.4)); s.glowK = 0.4;
      table.add(s.inlay); s.blob = blob(scene, FLOOR); tuneMind(body);
      scene.add(body.root, s.card.mesh); return s;
    });
    paintLum(scene); frames = -120; slow = 0; trial = null; capped = false; resize(); if (state) update(state);
  }

  // Finds a still camera for this window and this number of members, then sets the table and the seats.
  function place() {
    const n = seats.length || 3, e = TILT, zOf = (u) => -0.95 - 0.5 * (1 - u * u), half = Math.tan(camera.fov * Math.PI / 360), foot = Math.min(0.17, 46 / height), narrow = width < 560;
    let want = SPACING[n] * (n - 1) / 2, least = (narrow ? 1.35 : 1.9) * (n - 1) / 2, side = narrow ? 1.35 : 1.5, D = 8, y = 0, reach = 0;
    for (; D < 34; D += 0.25) { // step back until head, table and caption fit in height, and the members in width
      const at = (py, pz, ty) => { const dy = py - ty - D * Math.sin(e), dz = pz - D * Math.cos(e), f = -(dy * Math.sin(e) + dz * Math.cos(e)); return (dy * Math.cos(e) - dz * Math.sin(e)) / f / half; };
      let lo = -3, hi = 4; for (let i = 0; i < 22; i++) { y = (lo + hi) / 2; at(LIFT + 2.74, zOf(0), y) > 0.97 ? (lo = y) : (hi = y); }
      reach = Math.min(want, half * camera.aspect * (D * 1.03 + 0.9) - side);
      if (at(TOP - 0.12, TABLE.z + DEPTH, y) > -1 + foot * 2 && reach >= least) break;
    }
    camera.position.set(0, y + D * Math.sin(e), D * Math.cos(e)); camera.lookAt(0, y, 0); camera.updateMatrixWorld();
    const A = Math.max(1.7, reach + 0.35), far = camera.position.distanceTo(V(0, 1, zOf(1)));
    edgeMesh.geometry.dispose(); dividers.geometry.dispose();
    rim = Array.from({ length: SEG + 1 }, (_, i) => outline(A, DEPTH, 0.03, 0)(i / SEG * TAU)); bowl.stretch(clamp((A - 0.35) / (R + PART.disagree.pull), 1, 1.35)); drawBowl(); fitTop();
    edgeMesh.geometry = sheet([[0.03, 0], [0.012, -0.006], [0.002, -0.02], [0, -0.034], [0, -0.07], [0.02, -0.095], [0.09, -0.11], [0.5, -0.115]].map(([inset, h]) => outline(A, DEPTH, inset, h)));
    const cut = []; for (const s of seats) { const a = s.mid + s.half, p = [bowl.edge(a)].map(([x, z, ox, oz]) => [x + ox * (GROOVE + 0.07), 0.004, z + oz * (GROOVE + 0.07)])[0], q = outline(A, DEPTH, 0.17, 0.004)(a), nx = (q[2] - p[2]), nz = p[0] - q[0], l = Math.hypot(nx, nz) || 1, w = 0.0045; const c = [p, q].flatMap((v) => [[v[0] + nx / l * w, v[1], v[2] + nz / l * w], [v[0] - nx / l * w, v[1], v[2] - nz / l * w]]); cut.push(c[0], c[1], c[2], c[2], c[1], c[3]); }
    dividers.geometry = new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute((n > 1 ? cut : []).flat(), 3));
    under.scale.set(A * 2.5, DEPTH * 2.9, 1); under.position.z = TABLE.z - 0.25;
    for (const s of seats) {
      const x = s.u * reach, z = zOf(s.u); s.pos = V(x, LIFT, z); s.scale = V(x, 1, z).distanceTo(camera.position) / far; s.yaw = Math.atan2(-x, 5.6 - z); s.side = s.u > 0.9 && reach + 1.55 > half * camera.aspect * D ? -1 : 1;
      s.body.root.position.copy(s.pos); s.body.root.rotation.y = s.yaw; s.body.root.scale.setScalar(s.scale); s.body.root.updateMatrixWorld(true);
      const [hx, hz] = bowl.edge(s.mid); s.home.set(TABLE.x + hx, TOP, TABLE.z + hz);
      s.inlay.geometry.dispose(); s.inlay.geometry = sheet([outline(A, DEPTH, 0.07, 0.005), outline(A, DEPTH, 0.1, 0.005)], s.mid - s.half + 0.035, s.mid + s.half - 0.035, 64);
      s.tight = n > 1 && (2 * reach / (n - 1) < 2.05 || narrow && n > 3); s.blob.position.set(x, FLOOR, z); s.blob.scale.set(1.7, 0.95, 1); s.label = V(x, TOP, z);
    }
    const xs = seats.map((s) => (s.label.clone().project(camera).x + 1) / 2 * width), gap = Math.min(...xs.slice(1).map((x, i) => x - xs[i]), 260); // captions never touch
    stage.parentElement?.style.setProperty("--slot", Math.floor(gap - 6) + "px");
  }

  const world = (s, x, y, z) => s.body.root.localToWorld(V(x, y, z));
  const headOf = (s) => s.body.genie ? s.body.headAt() : world(s, s.sp.x.hx, s.sp.x.hy, s.sp.x.hz + 0.4);
  const cardPos = (s) => s.tight ? world(s, 0, 0.62, 0.95) : world(s, s.side * 1.08, 1.12, 0.5); // no room beside: the card is held in front

  // Turns the state of one seat into goals for its springs. This is the whole vocabulary of gestures.
  function pose(s, t) {
    const g = s.sp.goal, st = s.st, T = t - s.since, k = t + s.t0; Object.assign(g, REST);
    g.hy += Math.sin(k * 1.3) * 0.025; g.by += Math.sin(k * 1.3 - 0.5) * 0.015; g.ears = 0.4;
    let look = s.gaze;
    const speaker = state.round > 1 && seats.find((o) => o !== s && o.st.status === "speaking"), solo = state.round === 1 && state.step === "run";
    if (t > s.glance) { s.glance = t + 2 + Math.random() * 3; const others = seats.filter((o) => o !== s), r = Math.random(); s.gaze = solo ? null : r < 0.4 ? others[Math.floor(Math.random() * others.length)] : r < 0.75 ? "centre" : null; }
    if (st.status === "idle" || st.status === "done") { if (speaker) { look = speaker; g.ears = 1; } }
    if (st.status === "reading") {
      const peers = st.tool === "peers", sweep = ((T * 0.75) % 1), row = Math.floor(T * 0.75);
      look = peers ? "centre" : "holo"; g.lookX = (sweep * 2 - 1) * 0.55; g.lookY = 0.1; g.hz = 0.1; g.ears = 0.7; g.roll = -s.side * 0.05;
      const near = s.side > 0 ? "r" : "l", tap = Math.max(0, Math.sin(T * 7)) * 0.07;
      if (!peers && st.tool !== "code") { g[near + "x"] = s.side * 1.0; g[near + "y"] = st.tool === "web" ? 0.62 + Math.sin(T * 3) * 0.12 : 0.52; g[near + "z"] = 0.72 + (st.tool === "web" ? tap : 0); g[near + "t"] = -0.7; }
      if (peers) { g.lz = g.rz = 1.15; g.lean = 0.14; }
      if (st.tool === "code") { g.lx = -0.3; g.rx = 0.3; g.lz = g.rz = 1.02; g.ly = 0.14 + Math.max(0, Math.sin(T * 19)) * 0.11; g.ry = 0.14 + Math.max(0, Math.sin(T * 19 + 2.4)) * 0.11; g.pitch = 0.08; }
      s.row = row;
    } else if (st.status === "thinking") {
      look = null; g.open = clamp(T * 2.2); g.eye = 0.86; g.lookX = s.side * 0.6 * Math.sin(T * 0.7); g.lookY = -0.75; g.pitch = -0.1; g.roll = Math.sin(T * 0.8) * 0.09;
      g.rx = 0.27; g.ry = 0.66 + Math.sin(T * 5) * 0.015; g.rz = 0.72; g.rt = -1.1; g.lx = -0.2; g.ly = 0.3; g.lz = 0.78;
    } else if (st.status === "speaking") {
      look = state.round > 1 ? "centre" : null; g.talk = 1; g.ears = 1; g.hy += Math.abs(Math.sin(T * 4.6)) * 0.05; g.roll = Math.sin(T * 2.3) * 0.07; g.yaw = Math.sin(T * 1.1) * 0.16; g.lean = 0.08;
      const a = Math.sin(T * 3.1), b = Math.sin(T * 2.6 + 1);
      g.lx = -0.5 - a * 0.1; g.ly = 0.5 + a * 0.17; g.lz = 0.98; g.lt = -0.5; g.rx = 0.5 + b * 0.1; g.ry = 0.5 + b * 0.17; g.rz = 0.98; g.rt = -0.5;
    } else if (st.status === "handoff") {
      look = seats.find((o) => o.id === state.handoff?.[1]) || null; const wind = T < 0.45;
      const h = look && look.pos.x < s.pos.x ? "l" : "r"; g[h + "y"] = wind ? 1.0 : 0.85; g[h + "z"] = wind ? 0.1 : 1.35; g[h + "x"] = (h === "l" ? -1 : 1) * (wind ? 1.05 : 0.7); g.lean = wind ? -0.14 : 0.18; g.eye = 1.1;
    } else if (st.status === "pass") {
      look = "centre"; g.eye = 0.55; const up = T < 1.1; g.hy = up ? 1.36 : 1.12; g.by = up ? 0.26 : 0.12; g.ears = 0;
      if (up) { g.lx = -0.72; g.rx = 0.72; g.ly = g.ry = 0.72; g.lz = g.rz = 0.75; g.lt = g.rt = -1.3; g.roll = Math.sin(T * 6) * 0.1; } else { g.lx = -0.28; g.rx = 0.28; g.lz = g.rz = 0.74; g.ly = g.ry = 0.2; }
    } else if (st.status === "quota") {
      look = null; g.power = 0.22; g.hy = 1.1 + Math.sin(k * 0.9) * 0.012; g.by = 0.06; g.pitch = 0.24; g.roll = s.side * 0.2; g.ears = 0; g.lx = -0.55; g.rx = 0.55; g.ly = g.ry = 0.1; g.lz = g.rz = 0.82;
    } else if (st.status === "done") {
      if (solo) { look = "arc"; g.happy = 1; g.lx = -0.36; g.rx = 0.36; g.ly = g.ry = 0.42; g.lz = g.rz = 0.98; g.lt = g.rt = -0.3; }
      else if (st.verdict === "disagree") { look = speaker || "centre"; g.angry = 1; g.eye = 0.92; g.lean = -0.12; g.hz = -0.1; g.lx = 0.2; g.ly = 0.5; g.lz = 0.62; g.rx = -0.2; g.ry = 0.6; g.rz = 0.68; g.lt = g.rt = -0.2; if (T < 1.5) g.yaw = Math.sin(T * 8) * 0.2 * (1 - T / 1.5); }
      else if (st.verdict === "agree") { look = "centre"; g.happy = T % 6 < 4 ? 1 : 0; g.lx = -0.3; g.rx = 0.3; g.ly = g.ry = 0.5; g.lz = g.rz = 1.32; g.lt = g.rt = -0.4; g.lean = 0.2; g.hz = 0.14; if (T < 1.2) g.pitch = Math.sin(T * 12) * 0.2 * (1 - T / 1.2); }
      else if (st.verdict === "partial") { look = "centre"; g.eye = 0.8; g.lx = -0.34; g.ly = 0.5; g.lz = 1.25; g.rx = 0.62; g.ry = 0.92; g.rz = 0.66; g.rt = -1.4; g.roll = 0.13; g.lean = 0.08; }
      else if (st.verdict === "propose") { look = speaker || (T % 5 < 2.5 ? "centre" : s.gaze); g.lz = 1.1; g.ly = 0.34; g.lx = -0.42; g.lt = -0.5; }
    }
    if (toss && toss.to === s && t - toss.t < 1.7) { look = toss.from; g.eye = 1.12; g.lx = -0.4; g.rx = 0.4; g.ly = g.ry = 0.5; g.lz = g.rz = 1.1; g.lt = g.rt = -0.7; g.lean = 0.1; g.ears = 1; }
    if (listen && ["idle", "done"].includes(st.status)) { look = "user"; g.ears = 1; g.eye = 1.15; g.happy = 0; g.angry = 0; g.lean = 0.12; g.roll = listen > 1 ? Math.sin(k * 3) * 0.07 : 0.06 * (s.i % 2 ? 1 : -1); }
    if (state.step === "merge" || state.step === "verdict") {
      const V2 = state.step === "verdict"; look = "centre"; g.angry = 0; g.happy = V2 ? 1 : 0; g.lx = -0.3; g.rx = 0.3; g.ly = g.ry = V2 && T < 1.6 ? 1.75 + Math.sin(t * 9 + s.i) * 0.1 : V2 ? 0.14 : 0.62; g.lz = g.rz = V2 ? 0.95 : 1.4; if (V2 && T < 1.6) { g.lx = -0.9; g.rx = 0.9; g.lz = g.rz = 0.3; g.hy += Math.abs(Math.sin(t * 7 + s.i)) * 0.12; } g.lt = g.rt = V2 ? 0 : -0.7; g.lean = V2 ? 0 : 0.2; g.open = 0; g.talk = 0;
    }
    if (question && ["idle", "reading"].includes(st.status) && t - question.t < 1.4) look = "question";
    const at = { centre: CENTRE, holo: cardPos(s), user: V(0, 0.4, 9), arc: s.home, question: CENTRE }[look] || (look?.body ? headOf(look) : null);
    if (at) { const p = s.body.root.worldToLocal(at.clone()).sub(V(0, 1.32, 0)); g.yaw += clamp(Math.atan2(p.x, Math.max(0.35, p.z)), -0.95, 0.95) * 0.85; g.pitch += clamp(-Math.atan2(p.y, Math.hypot(p.x, p.z)), -0.45, 0.5) * 0.6; }
    else g.yaw += -s.yaw * 0.35;
    if (t > s.blink) { if (t < s.blink + 0.12) g.eye = 0; else s.blink = t + 2 + Math.random() * 4; }
    g.fwd = st.status === "speaking" ? 0.42 : st.status === "handoff" ? 0.2 : 0;
    g.rise = st.status === "quota" ? -0.22 : state.step === "verdict" && T < 1.8 ? 0.2 : 0;
  }

  // Purposeful hands of a genie, in seat space; everything else in the arms comes from the clips.
  function genieHands(s, t) {
    const st = s.st, T = t - s.since, W = (x, y, z) => world(s, x, y, z), near = s.side > 0 ? "r" : "l", both = (x, y, z) => ({ l: W(-x, y, z), r: W(x, y, z) });
    if (state.step === "verdict") return null;
    if (state.step === "merge") return { l: OVER.clone().add(V(-0.3, 0.25, 0)), r: OVER.clone().add(V(0.3, 0.25, 0)) };
    if (toss && toss.to === s && t - toss.t > 0.5 && t - toss.t < 1.8) return { [toss.from.pos.x < s.pos.x ? "l" : "r"]: W(toss.from.pos.x < s.pos.x ? -0.42 : 0.42, 0.95, 0.75) };
    if (st.status === "reading" && (!st.tool || st.tool === "file" || st.tool === "web")) return { [near]: cardPos(s).add(V(-s.side * 0.3, 0.1 - rowAt(T) * 0.05, 0.05)) };
    if (st.status === "speaking" && state.round <= 1) return { [s.side > 0 ? "l" : "r"]: W(-s.side * 0.12, 0.6, 0.85) };
    if (st.status === "handoff") { const to = seats.find((o) => o.id === state.handoff?.[1]), left = to && to.pos.x < s.pos.x; return { [left ? "l" : "r"]: T < 0.45 ? W(left ? -0.6 : 0.6, 2.1, -0.2) : to ? headOf(to) : W(0, 1.2, 1.2) }; }
    if (st.status === "pass") return T < 1.2 ? both(0.8, 1.15, 0.35) : null;
    if (st.status !== "done" || listen) return null;
    if (state.round === 1 && state.step === "run") return both(0.2, 0.62, 0.85);
    if (st.verdict === "disagree" && T > 1.6) return { l: W(0.24, 0.98, 0.42), r: W(-0.24, 0.9, 0.48) };
    if (st.verdict === "partial") return { r: W(0.55, 1.95, 0.45) };
    return null;
  }
  function moveToy(s, x, t, dt) {
    const b = s.body, st = s.st;
    b.head.position.set(x.hx, x.hy, x.hz + x.lean * 0.6); b.head.rotation.set(x.pitch + x.lean * 0.3, x.yaw, x.roll, "YXZ");
    b.torso.position.set(0, x.by, x.lean * 0.25); b.torso.rotation.x = x.lean;
    b.hands[0].position.set(x.lx, x.ly, x.lz); b.hands[1].position.set(x.rx, x.ry, x.rz); b.hands[0].rotation.set(x.lt, 0.12, 0); b.hands[1].rotation.set(x.rt, -0.12, 0);
    b.kit.open(clamp(x.open, 0, 1.15), t, dt, x); b.brain.visible = x.open > 0.04; b.brain.scale.setScalar(Math.max(0.001, x.open)); b.brain.position.y = b.kit.top * 0.45 + x.open * 0.22; b.brain.rotation.y = t * 1.6; b.brain.userData.tick(t);
    b.power(clamp(x.power)); b.lit.emissiveIntensity *= 1 + 0.35 * Math.sin(t * (st.status === "speaking" ? 12 : 2) + s.t0);
  }

  function apply(s, t, dt) {
    const x = s.sp.x, b = s.body, st = s.st, T = t - s.since, k = dt ? Math.min(1, dt * 6) : 1, one = state.step === "merge" || state.step === "verdict";
    b.root.position.set(s.pos.x * (1 - x.fwd * 0.05), s.pos.y, s.pos.z + x.fwd); b.root.updateMatrixWorld(true);
    if (b.genie) { b.power(clamp(x.power)); b.move({ x, st, state, T, t: t + s.t0, dt, hands: genieHands(s, t), listening: listen || seats.some((o) => o !== s && o.st.status === "speaking") && state.round > 1 }); }
    else moveToy(s, x, t, dt);
    // what is being read
    const reads = st.status === "reading" && st.tool !== "peers", C = s.card; C.in.goal.s = reads ? 1 : 0; C.in.step(dt); C.mesh.visible = C.in.x.s > 0.02;
    if (C.mesh.visible) {
      const a = C.in.x.s; C.mesh.position.copy(cardPos(s)).add(V(0, (a - 1) * 0.16, 0)); C.mesh.scale.setScalar((0.9 + 0.1 * a) * s.scale * (s.tight ? 0.85 : 1)); C.mesh.material.opacity = clamp(a); C.mesh.quaternion.copy(camera.quaternion);
      const row = calm ? 2 : rowAt(T), id = [st.tool, row, ink.card, dark].join(); if (reads && id !== C.key) { C.key = id; drawCard(C.g, { fill: ink.card, ink: ink.ink, line: "#" + (dark ? b.light : shadeOf(b)).getHexString() }, st.tool, row); C.tex.needsUpdate = true; }
    }
    // own part of the contour: grows with the answer, then takes the shape of the verdict
    const formed = st.status === "speaking" || st.status === "done" && st.verdict, placed = one || st.placed || (state.step !== "run" && st.verdict);
    Object.assign(s.part.goal, one || placed && allAgree() ? { len: 1, pull: 0, hole: 0 } : placed ? PART[st.verdict] || PART.propose : { len: formed ? 0.16 + 0.58 * (st.progress || 0) : 0, pull: 0, hole: 0 }); s.part.step(dt);
    const against = clamp(s.part.x.pull / PART.disagree.pull * 1.4 - 0.4); s.colour.copy(b.color).lerp(ink.risk, against * (calm ? 0.35 : 0.3 + 0.22 * Math.sin(t * 2.4)));
    // own sector of the inlay
    const busy = ["reading", "thinking", "speaking", "handoff"].includes(st.status) || toss?.to === s, done = st.status === "done" && st.verdict && !one, to = one ? ink.ok : done && st.verdict === "disagree" ? ink.mark : busy || done ? (dark ? b.color : shadeOf(b)) : ink.main;
    s.inlay.material.color.lerp(to, k); s.glowK += ((st.status === "quota" ? 0.12 : busy || one ? 0.95 : done ? 0.75 : 0.4) - s.glowK) * k; s.inlay.material.opacity = s.glowK;
    s.blob.material.opacity = tone.shade * 0.8;
    if (calm || (beat + s.i) % 2 === 0) (b.genie ? drawGenieFace : drawFace)(b, x, st, t + s.t0); // screens refresh at half rate
  }

  let beat = 0;
  const allAgree = () => seats.length > 1 && seats.every((s) => s.st.status === "done" && s.st.verdict === "agree") && state.step !== "run";
  let seal = { wave: null, waveK: 0, tick: 0 };
  function drawBowl() { return bowl.draw(seats.map((s) => ({ mid: s.mid, half: s.half, colour: s.colour, ...s.part.x })), { ...oneS.x, ...seal, glow: glowNow, sealColour: ink.ok, glowColour: ink.main, remark: ink.mark }); }
  function shared(t, dt) {
    const T = calm ? 9 : t - stepAt, sealed = state.step === "verdict", p = clamp((T - 0.1) / 1.1);
    Object.assign(oneS.goal, { unity: sealed || state.step === "merge" || allAgree() ? 1 : 0, sealed: sealed && T > 0.45 ? 1 : 0 }); calm ? oneS.snap() : oneS.step(dt);
    seal = { wave: sealed && !calm && p < 1 ? p * p * (3 - 2 * p) * TAU - Math.PI : null, waveK: Math.sin(p * Math.PI), tick: sealed ? clamp((T - 0.9) * 2.5) : 0 }; under.material.opacity = tone.shade; // one wave of light runs along the contour, then the tick appears in the glass
    const asked = question ? Math.sin(clamp((t - question.t) / 1.1) * Math.PI) : 0; glowNow += (Math.max(asked, listen ? 0.7 : 0, sealed ? 0.45 : 0) - glowNow) * (dt ? Math.min(1, dt * 7) : 1);
    if (question) { if (t - question.t > 0.7 && !question.hit) { question.hit = true; question.done(); } if (t - question.t > 1.4) question = null; }
    if (toss) {
      const H = t - toss.t;
      if (!link && (calm || H > 0.35)) { const a = headOf(toss.from).add(V(0, -0.8, 0.45)), b = headOf(toss.to).add(V(0, -0.8, 0.45)), mid = V((a.x + b.x) / 2, TOP + 0.05, TABLE.z + 0.5); link = new THREE.Mesh(new THREE.TubeGeometry(new THREE.QuadraticBezierCurve3(a, mid, b), 72, 0.016, 6), flat(dark ? toss.from.body.color : shadeOf(toss.from.body), 0.95)); link.frustumCulled = false; scene.add(link); }
      if (link) { const ease = (v) => 1 - (1 - clamp(v)) ** 3, a = calm ? 0 : ease((H - 1.35) / 0.6), b = calm ? 1 : ease((H - 0.35) / 0.75); link.geometry.setDrawRange(Math.floor(a * 72) * 36, Math.max(0, Math.ceil(b * 72) - Math.floor(a * 72)) * 36); }
      if (calm ? !state.handoff : H > 2) { toss = null; dropLink(); }
    }
  }

  function frame(t, dt) {
    beat++;
    for (const s of seats) { pose(s, t); if (calm) s.sp.snap(); else s.sp.step(dt); }
    shared(t, dt);
    for (const s of seats) { apply(s, t, dt); if (calm) { s.part.snap(); s.card.in.snap(); apply(s, t, 0); } }
    if (!renderer || compact) return;
    if (drawBowl()) fitTop();
    if (calm || beat % 3 === 0) renderer.shadowMap.needsUpdate = true; // soft shadows at a third of the rate cost nothing to the eye
    renderer.render(scene, camera);
    for (const s of seats) onAnchor(s.id, (s.label.clone().project(camera).x + 1) / 2 * width);
  }

  let last = 0, clock = 0, slow = 0, frames = -120, trial = null, capped = false, ratio = Math.min(devicePixelRatio, 2), width = 1, height = 1;
  function tickFrame(now) {
    if (!awake || document.hidden) return; requestAnimationFrame(tickFrame);
    const raw = (now - last) / 1000; last = now; const dt = Math.min(raw, 1 / 30); clock += dt; frame(clock, dt);
    if (raw > 0.12 || ++frames <= 0) return; slow = slow ? slow * 0.98 + raw * 0.02 : raw;
    // A weak GPU gets fewer pixels, then no shadows. If a step did not help, the limit is not ours (30 Hz screen, power saving): take it back and stop.
    if (trial && frames > 90) { if (slow > trial.slow * 0.9) { ratio = trial.ratio; key.castShadow = trial.shadow; capped = true; resize(); } trial = null; }
    else if (!trial && !capped && !compact && frames > 60 && slow > 0.0235) { trial = { slow, ratio, shadow: key.castShadow }; frames = -30; slow = 0; if (ratio > 0.8) { ratio = Math.max(0.75, ratio * 0.75); resize(); } else key.castShadow = false; }
  }
  function resize() {
    if (!renderer || !stage.clientWidth) { if (seats.length && !seats[0].pos) place(); return; } width = stage.clientWidth; height = stage.clientHeight;
    renderer.setPixelRatio(ratio); renderer.setSize(width, height, false); camera.aspect = width / height; camera.updateProjectionMatrix(); place(); if (calm && state) frame(clock, 0);
  }
  new ResizeObserver(resize).observe(stage);
  const wake = () => { if (calm) return; last = performance.now(); requestAnimationFrame(tickFrame); };
  document.addEventListener("visibilitychange", () => { if (!document.hidden && awake) wake(); });

  function update(next) {
    const before = step; step = next.step; state = next; if (before !== step) stepAt = clock; // the caller mutates one object, so remember the step here
    for (const s of seats) { const st = next.seats[s.id]; if (!st) continue; if (st.status !== s.st.status || st.verdict !== s.st.verdict || before !== next.step && next.step !== "run") s.since = clock; s.st = { ...st }; }
    if (next.handoff && (!toss || toss.key !== next.handoff.join())) { dropLink(); toss = { key: next.handoff.join(), t: clock, from: seats.find((s) => s.id === next.handoff[0]), to: seats.find((s) => s.id === next.handoff[1]) }; if (!toss.from || !toss.to) toss = null; }
    if (calm && seats.length) { clock += 1; frame(clock, 0); }
  }
  // Reads the palette from CSS, so a theme or palette changes in place, without reloading anything.
  function setTheme(name) {
    dark = name === "dark"; tone = THEMES[name]; const css = getComputedStyle(document.documentElement), hex = (n) => css.getPropertyValue("--" + n).trim(), col = (n) => new THREE.Color(hex(n));
    ink = { main: col("main"), ok: col("ok"), risk: col("risk"), mark: col("risk-text"), card: hex("card"), ink: hex("ink") };
    topMat.color.copy(col("stone")); edgeMat.color.copy(col("stone-edge")); floorMat.color.copy(dark ? col("air") : col("stone")); floorMat.opacity = dark ? 0.52 : 0.36; bowl.setTheme(dark, { lens: col("lens"), groove: col("groove") }); topMat.roughness = dark ? 0.72 : 0.9; topMat.metalness = 0; topMat.envMapIntensity = dark ? 0.4 : 0.8; key.shadow.intensity = dark ? 0.9 : 0.55; edgeMat.metalness = dark ? 0.45 : 0; edgeMat.roughness = dark ? 0.38 : 0.7;
    hemi.intensity = tone.hemi; key.intensity = tone.key; key.color.set(dark ? "#fff6ea" : "#ffffff"); rimL.intensity = tone.rim; rimR.intensity = tone.rim * 0.7; rimL.visible = rimR.visible = dark; scene.environmentIntensity = tone.env; dividers.material.color.copy(dark ? ink.main : col("ink")); dividers.material.opacity = dark ? 0.2 : 0.16;
    paintLum(scene); for (const s of seats) tuneMind(s.body); if (calm && state) frame(clock, 0);
  }

  function lights() {
    const studio = new THREE.Scene(), eye = new THREE.PerspectiveCamera(24, 1, 0.1, 20), key = new THREE.DirectionalLight("#fff0d8", 2.6), rim = new THREE.DirectionalLight("#eef3f6", 1.6); studio.environment = scene.environment; studio.environmentIntensity = 0.5; key.position.set(1.5, 3, 4); rim.position.set(-3, 2, -2); studio.add(key, rim, new THREE.AmbientLight("#fff", 0.6)); return { studio, eye };
  }
  function bust(s, out, g) {
    const b = s.body, { studio, eye } = lights(), rest = { ...REST, by: 0, yaw: 0 }; studio.add(b.root); b.root.position.set(0, 0, 0); b.root.rotation.y = 0.35; b.root.scale.setScalar(1); b.power(1);
    b.move({ x: rest, st: { status: "idle" }, state: { step: "idle" }, T: 9, t: 0, dt: 0 }); drawGenieFace(b, rest, { status: "idle" }, 0); const h = b.headAt(); eye.position.set(0, h.y + 0.1, s.hero === "ignis" ? 2.6 : 3.1); eye.lookAt(h.x, h.y + 0.02, 0);
    renderer.setPixelRatio(1); renderer.setSize(144, 144, false); renderer.render(studio, eye); g.drawImage(renderer.domElement, 0, 0); scene.add(b.root); resize(); return out.toDataURL("image/webp", 0.9);
  }

  // A still picture of a member for message cards, taken with the same model as the scene.
  function portrait(id) {
    const s = seats.find((x) => x.id === id), out = document.createElement("canvas"); out.width = out.height = 144; const g = out.getContext("2d");
    if (!renderer && stills[s.hero]) return stills[s.hero];
    if (s.body.genie) return bust(s, out, g);
    Object.assign(s.sp.goal, REST); s.body.kit.open(0, 0, 0, REST); s.body.brain.visible = false; s.body.power(1); drawFace(s.body, { ...REST, lookX: 0 }, { status: "idle" }, 0);
    if (!renderer) { g.fillStyle = "#" + s.body.color.getHexString(); g.beginPath(); g.roundRect(4, 20, 136, 104, 34); g.fill(); g.drawImage(s.body.canvas, 14, 36, 116, 70); return out.toDataURL(); }
    const { studio, eye } = lights();
    const { head } = s.body, pos = head.position.clone(), rot = head.rotation.clone(); studio.add(head); head.position.set(0, 0, 0); head.rotation.set(0.04, 0.3, 0); eye.position.set(0, 0.25, 4.7); eye.lookAt(0, 0.06, 0);
    renderer.setPixelRatio(1); renderer.setSize(144, 144, false); renderer.render(studio, eye); g.drawImage(renderer.domElement, 0, 0);
    s.body.root.add(head); head.position.copy(pos); head.rotation.copy(rot); resize(); return out.toDataURL();
  }

  return {
    has3d: !!renderer, setSeats, update, setTheme, portrait, faceOf: (id) => seats.find((s) => s.id === id)?.body.canvas,
    setCompact(on) { compact = on; if (!on) resize(); }, setListening(mode) { listen = mode; if (calm && state) frame(clock, 0); },
    ask: () => new Promise((done) => { if (calm || compact || !renderer) return done(); question = { t: clock, done }; }),
    deliver: () => new Promise((done) => { if (calm || compact || !renderer) return done(); setTimeout(done, 900); }), // the contour closes, then the card appears in the feed
    start: wake, get stats() { return { fps: slow ? Math.round(1 / slow) : null, ratio, shadows: key.castShadow, gpu: renderer && (() => { const g = renderer.getContext(), e = g.getExtension("WEBGL_debug_renderer_info"); return e && g.getParameter(e.UNMASKED_RENDERER_WEBGL); })(), ...(renderer && { calls: renderer.info.render.calls, triangles: renderer.info.render.triangles, geometries: renderer.info.memory.geometries, textures: renderer.info.memory.textures }) }; },
  };
}
