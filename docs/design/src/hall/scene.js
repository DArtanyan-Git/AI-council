// The council chamber: one lamp-lit table, 2 to 5 equal members, one shared solution assembled in the middle.
// The scene only shows what the round state says; it holds no logic of its own.
import * as THREE from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { makeBody, drawFace, glow, Spring, TAU, clamp } from "./bodies.js";
import { makeGenie, drawGenieFace, castReady, stills } from "./genies.js";

const V = (x = 0, y = 0, z = 0) => new THREE.Vector3(x, y, z);
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const THEMES = {
  dark: { cloth: "#2f7a62", rim: "#1f5444", pane: "#4b3e6d", moon: "#ffd479", hemi: 0.6, env: 0.24, lamp: 52, rimLight: 2.2, cone: 0.2, holo: 1 },
  light: { cloth: "#4aa587", rim: "#327a62", pane: "#b5ced3", moon: "#fff6d8", hemi: 1.3, env: 0.4, lamp: 34, rimLight: 1.1, cone: 0.1, holo: 1 },
};
const RISK = new THREE.Color("#ff5b49"), GOLD = new THREE.Color("#ffd479"), AMBER = new THREE.Color("#f0a01c"), CENTRE = V(0, 0.66, 0.42);
const REST = { hx: 0, hy: 1.32, hz: 0, yaw: 0, pitch: 0, roll: 0, open: 0, by: 0.22, lean: 0, lx: -0.62, ly: 0.12, lz: 0.95, rx: 0.62, ry: 0.12, rz: 0.95, lt: 0, rt: 0, power: 1, eye: 1, lookX: 0, lookY: 0, angry: 0, happy: 0, talk: 0, ears: 0, veil: 0, rise: 0 };

const flat = (color, opacity = 1, extra = {}) => new THREE.MeshBasicMaterial({ color, transparent: true, opacity, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, ...extra });
const shader = (uniforms, fragment, extra = {}) => new THREE.ShaderMaterial({ uniforms, transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending,
  vertexShader: "varying vec2 vUv; varying vec3 vN; varying vec3 vE; void main(){ vUv=uv; vec4 e=modelViewMatrix*vec4(position,1.); vN=normalize(normalMatrix*normal); vE=normalize(-e.xyz); gl_Position=projectionMatrix*e; }",
  fragmentShader: "varying vec2 vUv; varying vec3 vN; varying vec3 vE;" + fragment, ...extra });

function shard(n, i, color) {
  const prof = [[0, -0.56], [0.27, -0.38], [0.54, 0.02], [0.36, 0.3], [0, 0.42]], len = TAU / n, from = i * len;
  const body = new THREE.LatheGeometry(prof.map(([x, y]) => new THREE.Vector2(x, y)), n === 5 ? 2 : 12 / n, from, len).toNonIndexed(); body.computeVertexNormals();
  const mat = new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 0.35, roughness: 0.14, flatShading: true, side: THREE.DoubleSide });
  const g = new THREE.Group(); g.add(new THREE.Mesh(body, mat));
  for (const a of [from, from + len]) { const cut = new THREE.Mesh(new THREE.ShapeGeometry(new THREE.Shape(prof.map(([x, y]) => new THREE.Vector2(x, y)))), mat); cut.rotation.y = a - Math.PI / 2; g.add(cut); }
  g.traverse((o) => (o.castShadow = true)); g.userData.mat = mat; return g;
}

function sheetCanvas(ctx, color, title, rows, web) {
  ctx.clearRect(0, 0, 220, 270); ctx.fillStyle = color + "38"; ctx.strokeStyle = color; ctx.lineWidth = 4; ctx.beginPath(); ctx.roundRect(4, 4, 212, 262, 16); ctx.fill(); ctx.stroke();
  ctx.fillStyle = "#fff"; ctx.font = '600 23px "Onest Variable",sans-serif'; ctx.fillText(title, 18, 38, 184);
  for (let i = 0; i < rows; i++) { const y = 62 + i * 20, ind = [0, 16, 16, 32, 32, 16, 0, 16, 32, 16][i % 10], w = [120, 96, 132, 80, 110, 60, 140, 100, 90, 124][(i * 7 + title.length) % 10]; ctx.fillStyle = i % 3 ? color : "#ffffffd0"; ctx.beginPath(); ctx.roundRect(18 + ind, y, Math.min(w, 180 - ind), 8, 4); ctx.fill(); }
}

export function createHall(stage, onAnchor) {
  let renderer = null;
  try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" }); } catch { /* no WebGL: faces still animate in the compact strip */ }
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(23, 3, 0.1, 60);
  if (renderer) {
    renderer.shadowMap.enabled = true; renderer.shadowMap.autoUpdate = false; renderer.shadowMap.type = THREE.PCFShadowMap; renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.05;
    stage.append(renderer.domElement);
    scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
  }
  // ── room ──
  const hemi = new THREE.HemisphereLight("#cdbcff", "#3b5a4c", 1), lamp = new THREE.SpotLight("#ffe0a8", 90, 0, 0.95, 0.7, 2), back = new THREE.DirectionalLight("#9db8ff", 2), front = new THREE.DirectionalLight("#fff1e0", 0.9);
  lamp.position.set(0, 5.1, 1.1); lamp.target.position.set(0, 0, -0.3); lamp.castShadow = true; lamp.shadow.mapSize.set(1024, 1024); lamp.shadow.radius = 5; lamp.shadow.bias = -0.0006; lamp.shadow.normalBias = 0.03;
  back.position.set(-3, 4, -6); front.position.set(2, 3, 9); scene.add(hemi, lamp, lamp.target, back, front);
  const paneMat = new THREE.MeshBasicMaterial({ toneMapped: false }), moonMat = new THREE.MeshBasicMaterial({ toneMapped: false });
  const arch = new THREE.Shape(); arch.moveTo(-0.7, -4); arch.lineTo(0.7, -4); arch.lineTo(0.7, 1); arch.absarc(0, 1, 0.7, 0, Math.PI); arch.lineTo(-0.7, -4);
  const panes = [-1, 1].map((s) => { const p = new THREE.Mesh(new THREE.ShapeGeometry(arch, 32), paneMat); p.userData.s = s; scene.add(p); return p; });
  const moon = new THREE.Mesh(new THREE.CircleGeometry(0.2, 40), moonMat); moon.position.set(0.2, 0.85, 0.02); panes[0].add(moon);
  const shade = new THREE.Group(), cap = new THREE.Mesh(new THREE.SphereGeometry(0.62, 40, 16, 0, TAU, 0, Math.PI / 2), new THREE.MeshStandardMaterial({ color: "#ffd479", emissive: "#ffb648", emissiveIntensity: 0.55, roughness: 0.5, side: THREE.DoubleSide }));
  cap.scale.y = 0.62; const bulb = new THREE.Mesh(new THREE.SphereGeometry(0.17, 20, 14), new THREE.MeshBasicMaterial({ color: "#fff3cf" })), cord = new THREE.Mesh(new THREE.CylinderGeometry(0.018, 0.018, 4), new THREE.MeshBasicMaterial({ color: "#1c1530" })); cord.position.y = 2.3;
  const halo = glow("#ffcf73", 2.6, 0.5); shade.add(cap, bulb, cord, halo); shade.position.set(0, 2.78, -3.2); scene.add(shade);
  const coneU = { k: { value: 0.2 } }, cone = new THREE.Mesh(new THREE.CylinderGeometry(0.5, 3, 3.1, 48, 1, true), shader(coneU, "uniform float k; void main(){ float e=abs(dot(vN,vE)); gl_FragColor=vec4(1.,.83,.48,k*pow(vUv.y,1.4)*smoothstep(0.,.75,e)); }", { side: THREE.FrontSide }));
  cone.position.set(0, 1.35, -1.6); cone.scale.z = 0.6; scene.add(cone);
  // ── table ──
  const table = new THREE.Group(), clothMat = new THREE.MeshStandardMaterial({ roughness: 0.85 }), rimMat = new THREE.MeshStandardMaterial({ roughness: 0.95 });
  const top = new THREE.Mesh(new THREE.CylinderGeometry(1, 1, 0.1, 128), clothMat), edge = new THREE.Mesh(new THREE.CylinderGeometry(1.035, 0.99, 0.24, 128), rimMat), foot = new THREE.Mesh(new THREE.CylinderGeometry(0.86, 0.7, 1.2, 96), rimMat);
  top.position.y = -0.05; edge.position.y = -0.135; foot.position.y = -0.8; table.add(top, edge, foot); top.receiveShadow = edge.receiveShadow = true; scene.add(table);
  const well = new THREE.Group(), glass = new THREE.Mesh(new THREE.CircleGeometry(0.74, 64), new THREE.MeshStandardMaterial({ color: "#0d1c17", roughness: 0.35, envMapIntensity: 0.4 })), wellRing = new THREE.Mesh(new THREE.RingGeometry(0.74, 0.8, 80), flat("#ffd479", 0.9, { blending: THREE.NormalBlending }));
  const inlay = new THREE.Mesh(new THREE.RingGeometry(0.9, 0.908, 128), flat("#ffe2a0", 0.4)); inlay.rotation.x = -Math.PI / 2; inlay.position.y = 0.004; table.add(inlay); well.add(glass, wellRing); well.rotation.x = -Math.PI / 2; well.position.set(CENTRE.x, 0.006, CENTRE.z); scene.add(well);
  const beamU = { k: { value: 0 }, c: { value: GOLD.clone() } }, column = new THREE.Mesh(new THREE.CylinderGeometry(0.95, 0.7, 1.9, 48, 1, true), shader(beamU, "uniform float k; uniform vec3 c; void main(){ gl_FragColor=vec4(c,k*pow(1.-vUv.y,1.6)*.55); }")); column.position.set(CENTRE.x, 0.95, CENTRE.z); scene.add(column);
  const core = glow("#ffd479", 0.1, 0); core.position.copy(CENTRE); core.material.depthTest = false; core.renderOrder = -1; scene.add(core);
  // ── effect pools ──
  const ripples = Array.from({ length: 6 }, () => { const r = new THREE.Mesh(new THREE.RingGeometry(0.93, 1, 96), flat("#fff", 0)); r.rotation.x = -Math.PI / 2; r.position.set(CENTRE.x, 0.02, CENTRE.z); r.userData.a = 9; scene.add(r); return r; });
  const ripple = (color, delay = 0) => { const r = ripples.reduce((a, b) => (a.userData.a > b.userData.a ? a : b)); r.material.color.set(color); Object.assign(r.userData, { a: -delay }); };
  const BITS = 320, bits = new THREE.InstancedMesh(new THREE.BoxGeometry(0.05, 0.05, 0.05), new THREE.MeshBasicMaterial({ transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }), BITS), pool = Array.from({ length: BITS }, () => ({ a: 1, d: 1 })); let bit = 0;
  bits.frustumCulled = false; bits.setColorAt(0, GOLD); scene.add(bits);
  const emit = (from, to, color, { dur = 0.8, arc = 0.35, spread = 0.12, size = 1 } = {}) => { const j = () => (Math.random() - 0.5) * 2 * spread; Object.assign(pool[bit = (bit + 1) % BITS], { from: from.clone().add(V(j(), j(), j())), to: to.clone().add(V(j(), j(), j()).multiplyScalar(0.6)), color: new THREE.Color(color), a: 0, d: dur * (0.8 + Math.random() * 0.4), arc: arc * (0.5 + Math.random()), size: size * (0.5 + Math.random() * 0.9) }); };
  const SEG = 9, sparks = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.021, 0.021, 1, 5), flat("#ff6a55", 1), SEG * 8); sparks.frustumCulled = false; scene.add(sparks);
  const baton = new THREE.Group(); baton.add(new THREE.Mesh(new THREE.SphereGeometry(0.15, 24, 16), new THREE.MeshBasicMaterial({ color: "#fff6dc" })), glow("#ffd479", 1.3, 0.95)); baton.visible = false; scene.add(baton);
  const docCanvas = document.createElement("canvas"); docCanvas.width = 220; docCanvas.height = 270; const docTex = new THREE.CanvasTexture(docCanvas); docTex.colorSpace = THREE.SRGBColorSpace;
  { const g = docCanvas.getContext("2d"); g.fillStyle = "#fff7e3"; g.beginPath(); g.roundRect(0, 0, 220, 270, 14); g.fill(); g.fillStyle = "#2f7a62"; g.beginPath(); g.arc(110, 74, 40, 0, TAU); g.fill(); g.strokeStyle = "#fff"; g.lineWidth = 10; g.lineCap = g.lineJoin = "round"; g.beginPath(); g.moveTo(92, 75); g.lineTo(105, 89); g.lineTo(130, 60); g.stroke(); g.fillStyle = "#cdbf9c"; for (let i = 0; i < 6; i++) { g.beginPath(); g.roundRect(28, 140 + i * 19, [164, 150, 160, 120, 156, 90][i], 8, 4); g.fill(); } }
  const doc = new THREE.Mesh(new THREE.PlaneGeometry(1, 1.23), new THREE.MeshBasicMaterial({ map: docTex, transparent: true, side: THREE.DoubleSide, toneMapped: false, depthTest: false })); doc.visible = false; doc.renderOrder = 5; scene.add(doc);

  let seats = [], state = null, step = "", spread = 4.2, theme = THEMES.dark, awake = true, compact = false, listen = 0, merged = 0, toss = null, delivery = null, question = null, warm = 0;
  const mouse = { x: 0, y: 0 }, cam = { x: 0, y: 0, f: 0 };
  addEventListener("pointermove", (e) => { mouse.x = e.clientX / innerWidth - 0.5; mouse.y = e.clientY / innerHeight - 0.5; });

  function holo(color) {
    const g = new THREE.Group(), c = document.createElement("canvas"); c.width = 220; c.height = 270;
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
    const page = new THREE.Mesh(new THREE.PlaneGeometry(0.88, 1.08), new THREE.MeshBasicMaterial({ map: tex, transparent: true, side: THREE.DoubleSide, depthWrite: false, toneMapped: false }));
    const scan = new THREE.Mesh(new THREE.PlaneGeometry(0.9, 0.05), flat("#fff", 0.85)); scan.position.z = 0.015;
    const globe = new THREE.Group(), wire = new THREE.LineSegments(new THREE.WireframeGeometry(new THREE.IcosahedronGeometry(0.42, 2)), new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.55 }));
    const pings = Array.from({ length: 5 }, (_, i) => { const p = glow("#fff", 0.3); p.position.setFromSphericalCoords(0.43, 0.7 + i * 0.42, i * 2.1); return p; });
    globe.add(wire, new THREE.Mesh(new THREE.SphereGeometry(0.4, 32, 20), new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.16 })), ...pings);
    g.add(page, scan, globe); g.scale.setScalar(0.001); return { g, c: c.getContext("2d"), tex, page, scan, globe, pings, key: "" };
  }

  function dispose(o) { o.traverse((m) => { m.geometry?.dispose(); for (const x of [m.material].flat()) if (x) { x.map?.image !== undefined && x.map.dispose?.(); x.dispose(); } }); }
  function setSeats(list) {
    for (const s of seats) if (s.body.genie) { scene.remove(s.body.root); s.body.dispose(); }
    for (const s of seats) for (const o of [s.body.genie ? new THREE.Group() : s.body.root, s.shard, s.holo.g, s.veil, s.inlay, s.beam, s.charge]) { scene.remove(o); dispose(o); }
    const n = list.length;
    seats = list.map((cfg, i) => {
      const body = cfg.hero && castReady() ? makeGenie(cfg.hero) : makeBody(cfg.shape, cfg.color), s = { id: cfg.id, hero: cfg.hero, i, u: n === 1 ? 0 : i / (n - 1) * 2 - 1, body, sp: new Spring(REST), hold: 0, blink: 2 + Math.random() * 3, glance: 0, gaze: null, st: { status: "idle", verdict: "", pull: 0.3, progress: 0 }, since: 0, t0: Math.random() * 9 };
      const color = "#" + body.light.getHexString();
      s.shard = shard(n, i, cfg.color); s.sh = new Spring({ x: 0, y: 0, z: 0, s: 0, spin: 0 }, 46, 11);
      s.holo = holo(color); s.holoS = new Spring({ s: 0 }, 60, 12);
      s.veilU = { k: { value: 0 }, c: { value: body.light.clone() }, t: { value: 0 } };
      s.veil = new THREE.Mesh(new THREE.SphereGeometry(1.34, 48, 32), shader(s.veilU, "uniform float k,t; uniform vec3 c; void main(){ float f=pow(1.-abs(dot(vN,vE)),2.6); float w=.5+.5*sin(vUv.y*70.-t*2.5); gl_FragColor=vec4(c,k*(f*.85+w*.035)); }", { side: THREE.FrontSide }));
      s.inlayU = { c: { value: body.light.clone() }, t: { value: 0 }, dir: { value: 0 }, k: { value: 0.35 } };
      s.inlay = new THREE.Mesh(new THREE.PlaneGeometry(1, 0.055), shader(s.inlayU, "uniform float t,dir,k; uniform vec3 c; void main(){ float p=fract(vUv.x*1.5-t*dir); float g=dir==0.?0.:smoothstep(.55,1.,p); gl_FragColor=vec4(c,(k+g*1.2)*smoothstep(0.,.3,.5-abs(vUv.y-.5))); }"));
      s.beam = new THREE.Mesh(new THREE.BufferGeometry().setAttribute("position", new THREE.BufferAttribute(new Float32Array(9), 3)), flat(color, 0)); s.beam.frustumCulled = false;
      s.charge = new THREE.Group(); s.arc = new THREE.Mesh(new THREE.TorusGeometry(0.95, 0.035, 10, 80, TAU * 0.3), flat("#ffd479", 0.95)); s.charge.add(new THREE.Mesh(new THREE.TorusGeometry(0.95, 0.02, 8, 80), flat("#fff", 0.18)), s.arc); s.charge.rotation.x = Math.PI / 2; s.charge.visible = false;
      scene.add(body.root, s.shard, s.holo.g, s.veil, s.inlay, s.beam, s.charge); return s;
    });
    frames = -120; slow = 0; trial = null; capped = false; place(); if (state) update(state);
  }

  function place() {
    const n = seats.length, az = 1.75; table.scale.set(spread + 0.35, 1, az + 0.25);
    const reach = { 2: 0.55, 3: 0.86, 4: 0.96, 5: 1 }[n] || 0.5;
    for (const s of seats) {
      const x = s.u * reach * spread, z = -Math.sqrt(Math.max(0, 1 - (x / (spread + 0.35)) ** 2)) * az - 0.62;
      s.pos = V(x, 0, z); s.yaw = Math.atan2(-x, 4.6 - z); s.side = n < 3 && x > 0.1 ? -1 : 1; // from three seats on all sheets open to the same side, so neighbours never share a gap
      s.scale = 1 - (z + 2.4) * 0.05;
      s.body.root.position.copy(s.pos); s.body.root.rotation.y = s.yaw; s.body.root.scale.setScalar(s.scale);
      s.veil.position.set(x, 1.05, z + 0.1); s.charge.position.set(x, 0.62, z);
      s.dir = V(x, 0, z).sub(CENTRE).setY(0).normalize();
      const a = CENTRE.clone().addScaledVector(s.dir, 0.84), b = V(x, 0, z).addScaledVector(s.dir, -0.72); a.y = b.y = 0.012;
      s.inlay.position.copy(a).lerp(b, 0.5); s.inlay.scale.x = a.distanceTo(b); s.inlay.rotation.set(-Math.PI / 2, 0, Math.atan2(a.z - b.z, b.x - a.x) + Math.PI);
      s.label = V(x * 0.88, 0, 0.8 + 0.42 * (1 - Math.abs(s.u)));
    }
  }

  const world = (s, x, y, z) => s.body.root.localToWorld(V(x, y, z));
  const headOf = (s) => s.body.genie ? s.body.headAt() : world(s, s.sp.x.hx, s.sp.x.hy, s.sp.x.hz + 0.4);
  const holoPos = (s) => world(s, s.side * 1.12, 1.12, 0.62);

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
      if (solo) { look = "shard"; g.happy = 1; g.lx = -0.36; g.rx = 0.36; g.ly = g.ry = 0.42; g.lz = g.rz = 0.98; g.lt = g.rt = -0.3; }
      else if (st.verdict === "disagree") { look = speaker || "centre"; g.angry = 1; g.eye = 0.92; g.lean = -0.12; g.hz = -0.1; g.lx = 0.2; g.ly = 0.5; g.lz = 0.62; g.rx = -0.2; g.ry = 0.6; g.rz = 0.68; g.lt = g.rt = -0.2; if (T < 1.5) g.yaw = Math.sin(T * 13) * 0.32 * (1 - T / 1.5); }
      else if (st.verdict === "agree") { look = "centre"; g.happy = T % 6 < 4 ? 1 : 0; g.lx = -0.3; g.rx = 0.3; g.ly = g.ry = 0.5; g.lz = g.rz = 1.32; g.lt = g.rt = -0.4; g.lean = 0.2; g.hz = 0.14; if (T < 1.2) g.pitch = Math.sin(T * 12) * 0.2 * (1 - T / 1.2); }
      else if (st.verdict === "partial") { look = "centre"; g.eye = 0.8; g.lx = -0.34; g.ly = 0.5; g.lz = 1.25; g.rx = 0.62; g.ry = 0.92; g.rz = 0.66; g.rt = -1.4; g.roll = 0.13; g.lean = 0.08; }
      else if (st.verdict === "propose") { look = speaker || (T % 5 < 2.5 ? "centre" : s.gaze); g.lz = 1.1; g.ly = 0.34; g.lx = -0.42; g.lt = -0.5; }
    }
    if (toss && toss.to === s && t - toss.t < 1.7) { look = "baton"; g.eye = 1.3; g.lx = -0.3; g.rx = 0.3; g.ly = g.ry = 0.95; g.lz = g.rz = 0.95; g.lt = g.rt = -1; g.happy = t - toss.t > 1.25 ? 1 : 0; }
    if (listen && ["idle", "done"].includes(st.status)) { look = "user"; g.ears = 1; g.eye = 1.15; g.happy = 0; g.angry = 0; g.lean = 0.12; g.roll = listen > 1 ? Math.sin(k * 3) * 0.07 : 0.06 * (s.i % 2 ? 1 : -1); }
    if (state.step === "merge" || state.step === "verdict") {
      const V2 = state.step === "verdict"; look = V2 && delivery ? "doc" : "centre"; g.angry = 0; g.happy = V2 ? 1 : 0; g.lx = -0.3; g.rx = 0.3; g.ly = g.ry = V2 && T < 1.6 ? 1.75 + Math.sin(t * 9 + s.i) * 0.1 : V2 ? 0.14 : 0.62; g.lz = g.rz = V2 ? 0.95 : 1.4; if (V2 && T < 1.6) { g.lx = -0.9; g.rx = 0.9; g.lz = g.rz = 0.3; g.hy += Math.abs(Math.sin(t * 7 + s.i)) * 0.12; } g.lt = g.rt = V2 ? 0 : -0.7; g.lean = V2 ? 0 : 0.2; g.open = 0; g.talk = 0;
    }
    if (question && ["idle", "reading"].includes(st.status) && t - question.t < 1.4) look = "question";
    const at = { centre: CENTRE, holo: holoPos(s), user: V(0, -1.2, 9), baton: baton.position, doc: doc.position, shard: V(s.sh.x.x, s.sh.x.y, s.sh.x.z), question: question?.p }[look] || (look?.body ? headOf(look) : null);
    if (at) { const p = s.body.root.worldToLocal(at.clone()).sub(V(0, 1.32, 0)); g.yaw += clamp(Math.atan2(p.x, Math.max(0.35, p.z)), -0.95, 0.95) * 0.85; g.pitch += clamp(-Math.atan2(p.y, Math.hypot(p.x, p.z)), -0.45, 0.5) * 0.6; }
    else g.yaw += -s.yaw * 0.35;
    if (t > s.blink) { if (t < s.blink + 0.12) g.eye = 0; else s.blink = t + 2 + Math.random() * 4; }
    g.veil = solo ? 1 : 0;
    g.rise = st.status === "quota" ? -0.3 : state.step === "verdict" && T < 2.4 ? 0.62 : 0;
  }

  // Purposeful hands of a genie, in seat space; everything else in the arms comes from the clips.
  function genieHands(s, t) {
    const st = s.st, T = t - s.since, W = (x, y, z) => world(s, x, y, z), near = s.side > 0 ? "r" : "l", both = (x, y, z) => ({ l: W(-x, y, z), r: W(x, y, z) });
    if (state.step === "verdict") return null;
    if (state.step === "merge") return { l: CENTRE.clone().add(V(-0.3, 0.3, 0)), r: CENTRE.clone().add(V(0.3, 0.3, 0)) };
    if (toss && toss.to === s && t - toss.t < 1.7) return both(0.17, 1.0, 0.85);
    if (st.status === "reading" && (!st.tool || st.tool === "file" || st.tool === "web")) return { [near]: holoPos(s).add(V(0, st.tool === "web" ? Math.sin(T * 3) * 0.15 : 0.25 - ((T * 0.42) % 1) * 0.5, 0)) };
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
    const x = s.sp.x, b = s.body, st = s.st;
    if (b.genie) { b.power(clamp(x.power)); b.move({ x, st, state, T: t - s.since, t: t + s.t0, dt, hands: genieHands(s, t), listening: listen || seats.some((o) => o !== s && o.st.status === "speaking") && state.round > 1 }); }
    else moveToy(s, x, t, dt);
    s.veilU.k.value = clamp(x.veil) * 0.42; s.veilU.t.value = t; s.veil.visible = x.veil > 0.02; s.veil.scale.set(1, clamp(x.veil, 0.05, 1.1), 1);
    // sheet, globe, scanning beam
    const file = st.status === "reading" && st.tool !== "peers", H = s.holo; s.holoS.goal.s = file ? 1 : 0; s.holoS.step(dt); H.g.visible = s.holoS.x.s > 0.02;
    const reading = st.status === "reading";
    if (H.g.visible) {
      const web = st.tool === "web", codeMode = st.tool === "code", T = t - s.since; H.g.position.copy(holoPos(s)); H.g.position.y += Math.sin(t * 1.7) * 0.03 - (1 - s.holoS.x.s) * 0.9; H.g.scale.setScalar(Math.max(0.001, s.holoS.x.s) * s.scale); H.g.rotation.set(-0.12, s.yaw * 0.4, 0);
      if (file) { H.page.visible = H.scan.visible = !web; H.globe.visible = web; }
      const rows = codeMode ? 1 + Math.floor(T * 3.2) % 10 : 10, key = (st.detail || "") + rows; if (!web && file && key !== H.key) { H.key = key; sheetCanvas(H.c, "#" + b.light.getHexString(), st.detail || "", rows); H.tex.needsUpdate = true; }
      H.scan.position.y = codeMode ? 0.24 - rows * 0.08 : 0.3 - ((T * 0.42) % 1) * 0.78; H.globe.rotation.set(0.35, t * 0.9, 0); H.pings.forEach((p, i) => p.scale.setScalar(0.12 + 0.34 * Math.max(0, Math.sin(t * 3 - i * 1.3)) ** 2));
    }
    const eye = b.genie ? headOf(s) : world(s, x.hx + Math.sin(x.yaw) * 0.66, x.hy, x.hz + Math.cos(x.yaw) * 0.66), target = st.tool === "peers" ? CENTRE : H.g.position; s.beam.material.opacity += ((reading && st.tool !== "code" ? 0.24 : 0) - s.beam.material.opacity) * 0.15; s.beam.visible = s.beam.material.opacity > 0.01;
    if (s.beam.visible && reading) { const y = st.tool === "peers" ? Math.sin(t * 3) * 0.3 : st.tool === "web" ? 0 : H.scan.position.y * s.scale, w = st.tool === "web" ? 0.36 : 0.4, a = s.beam.geometry.attributes.position; a.setXYZ(0, eye.x, eye.y, eye.z); a.setXYZ(1, target.x - w, target.y + y, target.z); a.setXYZ(2, target.x + w, target.y + y + (st.tool === "web" ? 0.25 : 0.02), target.z); a.needsUpdate = true; }
    const every = (hz) => Math.floor(t * hz) !== Math.floor((t - dt) * hz);
    if (reading && st.tool !== "code" && every(16)) emit(target.clone().add(V(0, st.tool ? 0 : H.scan.position.y, 0)), headOf(s), b.light, { dur: 0.7, arc: 0.25, spread: 0.22, size: 0.8 });
    if (reading && st.tool === "code" && every(18)) emit(world(s, 0, 0.2, 1.02), H.g.position, b.light, { dur: 0.6, spread: 0.2, size: 0.9 });
    // own piece of the solution
    const held = st.status === "speaking" && state.round <= 1 || st.status === "done" && x.veil > 0.5, placed = st.placed || (state.step !== "run" && st.verdict), sh = s.sh.goal;
    if (st.status === "speaking" && every(20)) emit(headOf(s).add(V(0, -0.22, 0)), placed ? s.shard.position : world(s, 0, 0.78, 1.0), b.light, { dur: 0.55, arc: 0.1, spread: 0.1 });
    if (held || placed || st.status === "speaking") {
      const h = world(s, 0, 0.78, 1.0), apart = 1 - st.pull, c = CENTRE.clone().addScaledVector(s.dir, apart * 1.15); c.x += s.u * apart * 0.55; c.z += apart * 0.35; c.y += apart * 0.02 + Math.sin(t * 1.6 + s.i) * 0.05 * apart;
      const p = placed ? c : h; if (st.verdict === "disagree" && placed && state.step !== "merge") { p.x += Math.sin(t * 31) * 0.022; p.y += Math.sin(t * 27) * 0.022; }
      Object.assign(sh, { x: p.x, y: p.y, z: p.z, s: placed ? 0.88 + 0.14 * merged : 0.25 + 0.5 * (st.progress || 0), spin: placed ? 0 : 1 });
    } else { sh.s = 0; if (s.sh.x.s < 0.02) { const h = world(s, 0, 0.78, 1.0); Object.assign(s.sh.x, { x: h.x, y: h.y, z: h.z }); Object.assign(sh, { x: h.x, y: h.y, z: h.z }); } }
    s.sh.step(dt); const q = s.sh.x; s.shard.visible = q.s > 0.02; s.shard.position.set(q.x, q.y, q.z); s.shard.scale.setScalar(Math.max(0.001, q.s));
    s.shard.rotation.set(q.spin * 0.3, spin + q.spin * t * 1.5 + (1 - st.pull) * 0.5 * (placed ? 1 : 0), 0);
    const M = s.shard.userData.mat; M.emissive.copy(b.color).lerp(RISK, st.verdict === "disagree" && placed ? 0.35 + 0.35 * Math.sin(t * 7) : 0).lerp(AMBER, merged); M.color.copy(b.color).lerp(AMBER, merged * 0.85); M.emissiveIntensity = 0.3 + merged * 0.12;
    // inlay carries thoughts between the seat and the well
    const flow = reading && st.tool === "peers" ? 1 : st.status === "speaking" && state.round > 1 || (question && t - question.t < 2) ? (question ? 1 : -1) : 0; s.inlayU.dir.value = flow; s.inlayU.t.value = t * 1.3; s.inlayU.c.value.copy(b.light).lerp(RISK, st.verdict === "disagree" && placed ? 0.85 : 0); s.inlayU.k.value = 0.3 + 0.4 * (placed ? 1 : 0);
    s.charge.visible = st.status === "quota"; if (s.charge.visible) { s.arc.rotation.z = t * 0.5; s.charge.position.y = 0.6 + Math.sin(t) * 0.04; }
    if (calm || (beat + s.i) % 2 === 0) (b.genie ? drawGenieFace : drawFace)(b, x, st, t + s.t0); // screens refresh at half rate
  }

  let spin = 0, beat = 0;
  function world3(t, dt) {
    const sum = seats.reduce((a, s) => a + (s.st.placed || s.st.verdict ? s.st.pull : 0), 0) / Math.max(1, seats.length), one = state.step === "merge" || state.step === "verdict";
    warm += ((one ? 1 : sum) - warm) * Math.min(1, dt * 2); merged += ((one ? 1 : 0) - merged) * Math.min(1, dt * 2.4); spin += dt * (warm > 0.85 ? 0.5 + merged * 1.1 : 0) ; if (warm < 0.5) spin *= 1 - Math.min(1, dt * 3);
    lamp.intensity = theme.lamp * (0.9 + warm * 0.25); coneU.k.value = theme.cone * (0.7 + warm * 1.3); halo.material.opacity = 0.35 + warm * 0.4;
    beamU.k.value = 0.2 * warm + merged * 0.16; core.material.opacity = 0.16 * warm + merged * 0.16; core.scale.setScalar(1.4 + merged * 2 + Math.sin(t * 2.4) * 0.08);
    wellRing.material.opacity = 0.45 + 0.4 * Math.abs(Math.sin(t * (listen ? 4 : 0.8)));
    shade.rotation.z = Math.sin(t * 0.6) * 0.02;
    for (const r of ripples) { const u = r.userData; u.a += dt / 1.3; const a = clamp(u.a); r.visible = u.a > 0 && u.a < 1; const e = 1 - (1 - a) ** 2.4; r.scale.set(0.8 + e * (spread - 0.75), 0.8 + e * 0.75, 1); r.material.opacity = (1 - a) * 0.8; }
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), e = new THREE.Euler();
    pool.forEach((p, i) => { p.a += dt / p.d; if (!p.from || p.a >= 1) { m.makeScale(0, 0, 0); bits.setMatrixAt(i, m); return; } const a = p.a * p.a * (3 - 2 * p.a), at = p.from.clone().lerp(p.to, a); at.y += Math.sin(a * Math.PI) * p.arc; m.compose(at, q.setFromEuler(e.set(p.a * 5, p.a * 4, 0)), V(1, 1, 1).multiplyScalar(p.size * Math.sin(Math.min(1, p.a * 1.15) * Math.PI) ** 0.5)); bits.setMatrixAt(i, m); bits.setColorAt(i, p.color); });
    bits.instanceMatrix.needsUpdate = true; bits.instanceColor.needsUpdate = true;
    // discharge between the pieces that do not fit together
    let n = 0; const angry = !one && state.step !== "run" ? seats.filter((s) => s.st.verdict === "disagree") : [];
    for (const s of angry) for (const o of seats) { if (o === s || o.st.verdict === "disagree" && o.i < s.i || n >= 8 || Math.sin(t * 9 + o.i * 2.3 + s.i) < -0.75) continue; const a = s.shard.position, b = o.shard.position; let prev = a.clone(); for (let k = 1; k <= SEG; k++) { const p = a.clone().lerp(b, k / SEG), w = Math.sin(k / SEG * Math.PI) * 0.17; if (k < SEG) p.add(V((Math.random() - 0.5) * w * 2, (Math.random() - 0.5) * w * 2, (Math.random() - 0.5) * w)); const d = p.clone().sub(prev), l = d.length(); m.compose(prev.clone().addScaledVector(d, 0.5), q.setFromUnitVectors(V(0, 1, 0), d.normalize()), V(1, l, 1)); sparks.setMatrixAt(n * SEG + k - 1, m); prev = p; } n++; }
    sparks.count = n * SEG; sparks.instanceMatrix.needsUpdate = true; sparks.visible = n > 0;
    if (toss) { const T = t - toss.t, a = clamp((T - 0.45) / 0.85); const A = headOf(toss.from).add(V(0, -0.1, 0.4)), B = world(toss.to, 0, 0.98, 1.0); baton.visible = T < 1.75; baton.position.copy(A).lerp(B, a); baton.position.y += Math.sin(a * Math.PI) * 1.05; baton.scale.setScalar(Math.min(1, T * 4) * clamp((1.75 - T) * 4)); if (a > 0 && a < 1) emit(baton.position, baton.position.clone().add(V(0, -0.35, 0)), GOLD, { dur: 0.5, arc: 0, spread: 0.06 }); if (a >= 1 && !toss.hit) { toss.hit = true; for (let i = 0; i < 24; i++) emit(B, B.clone().add(V(Math.random() - 0.5, Math.random() - 0.3, Math.random() - 0.5).multiplyScalar(1.5)), GOLD, { dur: 0.6 }); } if (T > 1.9) { toss = null; baton.visible = false; } }
    if (question) { const T = t - question.t, a = clamp(T / 0.75); question.p.set(0, -1.1, 4).lerp(CENTRE, a); question.p.y += Math.sin(a * Math.PI) * 1.2; if (a < 1) for (let i = 0; i < 3; i++) emit(question.p, question.p.clone().add(V(0, -0.2, 0.2)), GOLD, { dur: 0.5, arc: 0, spread: 0.08, size: 1.6 }); else if (!question.hit) { question.hit = true; ripple("#ffd479"); ripple("#ffffff", 0.18); for (const s of seats) for (let i = 0; i < 10; i++) emit(CENTRE, headOf(s), s.body.light, { dur: 0.75, arc: 0.7 }); question.done(); } if (T > 2) question = null; }
    if (delivery) { const T = t - delivery.t, a = clamp(T / 0.7), b = clamp((T - 0.95) / 0.75); doc.visible = T < 1.75; const up = CENTRE.clone().add(V(0, 0.55, 0.7)); doc.position.copy(CENTRE).lerp(up, a).lerp(V(0, -1.6, 4.2), b * b); doc.scale.set(a * 0.95, Math.max(0.02, clamp(a * 1.6 - 0.6)) * 0.95, 1).multiplyScalar(1 + b * 0.5); doc.rotation.set(-0.15 + b * 0.5, (1 - a) * 5, Math.sin(b * 3) * 0.12); if (T > 1.35 && !delivery.told) { delivery.told = true; delivery.done(); } if (T > 1.8) { delivery = null; doc.visible = false; } }
  }

  function frame(t, dt) {
    beat++;
    for (const s of seats) { pose(s, t); if (calm) s.sp.snap(); else s.sp.step(dt); }
    for (const s of seats) { apply(s, t, dt); if (calm) { s.sh.snap(); s.holoS.snap(); apply(s, t, 0); } }
    world3(t, dt);
    const talk = seats.find((s) => s.st.status === "speaking" || s.st.status === "handoff"); cam.f += ((talk && state.round > 1 ? talk.pos.x * 0.1 : 0) - cam.f) * Math.min(1, dt * 1.6); cam.x += (mouse.x * 0.7 - cam.x) * Math.min(1, dt * 3); cam.y += (-mouse.y * 0.3 - cam.y) * Math.min(1, dt * 3);
    camera.position.set(cam.x + cam.f, camY + cam.y, camZ); camera.lookAt(cam.f, lookY, -0.3);
    if (!renderer || compact) return;
    if (calm || beat % 3 === 0) renderer.shadowMap.needsUpdate = true; // soft shadows at a third of the rate cost nothing to the eye
    renderer.render(scene, camera);
    for (const s of seats) { const p = s.label.clone().project(camera); onAnchor(s.id, (p.x + 1) / 2 * width, (1 - p.y) / 2 * height); }
  }

  let last = 0, clock = 0, slow = 0, frames = -120, trial = null, capped = false, ratio = Math.min(devicePixelRatio, 2), camY = 3.0, camZ = 9.6, lookY = 0.93, width = 1, height = 1;
  function tick(now) {
    if (!awake || document.hidden) return; requestAnimationFrame(tick);
    const raw = (now - last) / 1000; last = now; const dt = Math.min(raw, 1 / 30); clock += dt; frame(clock, dt);
    if (raw > 0.12 || ++frames <= 0) return; slow = slow ? slow * 0.98 + raw * 0.02 : raw;
    // A weak GPU gets fewer pixels, then no shadows. If a step did not help, the limit is not ours (30 Hz screen, power saving): take it back and stop.
    if (trial && frames > 90) { if (slow > trial.slow * 0.9) { ratio = trial.ratio; lamp.castShadow = trial.shadow; capped = true; resize(); } trial = null; }
    else if (!trial && !capped && !compact && frames > 60 && slow > 0.0235) { trial = { slow, ratio, shadow: lamp.castShadow }; frames = -30; slow = 0; if (ratio > 0.8) { ratio = Math.max(0.75, ratio * 0.75); resize(); } else lamp.castShadow = false; }
  }
  function resize() {
    if (!renderer || !stage.clientWidth) return; width = stage.clientWidth; height = stage.clientHeight;
    renderer.setPixelRatio(ratio); renderer.setSize(width, height, false); camera.aspect = width / height;
    const half = Math.tan(camera.fov * Math.PI / 360) * 9.6 * camera.aspect, want = clamp(half - 1.55, 2.5, 4.9);
    camZ = 9.6 * Math.max(1, (want + 1.55) / half);
    camera.updateProjectionMatrix(); spread = want; panes.forEach((p) => p.position.set(p.userData.s * Math.min(spread * 1.13, half * 1.12), 2.0, -5)); place(); if (calm && state) frame(clock, 0);
  }
  new ResizeObserver(resize).observe(stage);
  const wake = () => { if (calm) return; last = performance.now(); requestAnimationFrame(tick); };
  document.addEventListener("visibilitychange", () => { if (!document.hidden && awake) wake(); });

  function update(next) {
    const before = step; step = next.step; state = next; // the caller mutates one object, so remember the step here
    for (const s of seats) { const st = next.seats[s.id]; if (!st) continue; if (st.status !== s.st.status || st.verdict !== s.st.verdict || before !== next.step && next.step !== "run") s.since = clock; s.st = { ...st }; }
    if (next.handoff && (!toss || toss.key !== next.handoff.join())) toss = { key: next.handoff.join(), t: clock, from: seats.find((s) => s.id === next.handoff[0]), to: seats.find((s) => s.id === next.handoff[1]) };
    if (before !== next.step) { if (next.step === "agree") { ripple("#8df0c8"); ripple("#8df0c8", 0.25); } if (next.step === "split") ripple("#ff7a66"); if (next.step === "verdict") { ripple("#ffd479"); ripple("#fff", 0.2); for (const s of seats) for (let i = 0; i < 14; i++) emit(CENTRE, CENTRE.clone().add(V((Math.random() - 0.5) * 5, Math.random() * 2, (Math.random() - 0.5) * 2)), i % 2 ? GOLD : s.body.light, { dur: 1.3, arc: 0.6, size: 1.5 }); } }
    if (calm && seats.length) { clock += 1; frame(clock, 0); }
  }
  function setTheme(name) { theme = THEMES[name]; clothMat.color.set(theme.cloth); rimMat.color.set(theme.rim); paneMat.color.set(theme.pane); moonMat.color.set(theme.moon); hemi.intensity = theme.hemi; scene.environmentIntensity = theme.env; back.intensity = theme.rimLight; if (calm && state) frame(clock, 0); }

  function lights() {
    const studio = new THREE.Scene(), eye = new THREE.PerspectiveCamera(24, 1, 0.1, 20), key = new THREE.DirectionalLight("#fff0d8", 2.6), rim = new THREE.DirectionalLight("#b7c8ff", 1.6); studio.environment = scene.environment; studio.environmentIntensity = 0.5; key.position.set(1.5, 3, 4); rim.position.set(-3, 2, -2); studio.add(key, rim, new THREE.AmbientLight("#fff", 0.6)); return { studio, eye };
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
    ask: () => new Promise((done) => { if (calm || compact || !renderer) return done(); question = { t: clock, p: V(0, -1, 4), done }; }),
    deliver: () => new Promise((done) => { if (calm || compact || !renderer) return done(); delivery = { t: clock, done }; }),
    start: wake, get stats() { return { fps: slow ? Math.round(1 / slow) : null, ratio, shadows: lamp.castShadow, gpu: renderer && (() => { const g = renderer.getContext(), e = g.getExtension("WEBGL_debug_renderer_info"); return e && g.getParameter(e.UNMASKED_RENDERER_WEBGL); })() }; },
  };
}
