// Council members: five head shapes on one shared kit (torso, two hands, a screen face, a mind that shows when the head opens).
import * as THREE from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";

export const TAU = Math.PI * 2;
export const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const FW = 256, FH = 150;

export class Spring {
  constructor(values, k = 70, c = 13) { this.x = { ...values }; this.goal = { ...values }; this.v = Object.fromEntries(Object.keys(values).map((n) => [n, 0])); this.k = k; this.c = c; }
  step(dt) { for (const n in this.x) { this.v[n] += ((this.goal[n] - this.x[n]) * this.k - this.v[n] * this.c) * dt; this.x[n] += this.v[n] * dt; } }
  snap() { for (const n in this.x) { this.x[n] = this.goal[n]; this.v[n] = 0; } }
}

export const glowTexture = (() => {
  const c = document.createElement("canvas"); c.width = c.height = 128;
  const g = c.getContext("2d"), r = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  r.addColorStop(0, "#fff"); r.addColorStop(0.25, "#ffffff80"); r.addColorStop(1, "#ffffff00");
  g.fillStyle = r; g.fillRect(0, 0, 128, 128);
  return new THREE.CanvasTexture(c);
})();
export const glow = (color, size, opacity = 1) => {
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTexture, color, opacity, blending: THREE.AdditiveBlending, depthWrite: false }));
  s.scale.setScalar(size); return s;
};
const lathe = (pts, seg = 48) => new THREE.LatheGeometry(pts.map(([x, y]) => new THREE.Vector2(x, y)), seg);
const disc = (r, h, b = 0.05) => lathe([[0, -h / 2], [r - b, -h / 2], [r - b * 0.3, -h / 2 + b * 0.3], [r, -h / 2 + b], [r, h / 2 - b], [r - b * 0.3, h / 2 - b * 0.3], [r - b, h / 2], [0, h / 2]]);

function visor(w, h, rx, ry, y, z) {
  const g = new THREE.PlaneGeometry(w, h, 28, 14), p = g.attributes.position;
  for (let i = 0; i < p.count; i++) {
    const a = p.getX(i) / rx, b = p.getY(i) / ry;
    p.setXYZ(i, rx * Math.sin(a), ry * Math.sin(b), rx * (Math.cos(a) - 1) + ry * (Math.cos(b) - 1));
  }
  g.computeVertexNormals(); g.translate(0, y, z); return g;
}
function crystal(points) {
  const s = new THREE.Shape(points.map(([x, y]) => new THREE.Vector2(x, y)));
  const g = new THREE.ExtrudeGeometry(s, { depth: 0.66, bevelEnabled: true, bevelSize: 0.09, bevelThickness: 0.09, bevelSegments: 5 });
  g.translate(0, 0, -0.33); return g;
}

// Each head: solid parts, the screen, and open(amount, time, body) that uncovers the mind in its own way.
const HEADS = {
  orb(m, lit) {
    const R = 0.64, cut = 0.3, th = Math.acos(cut / R);
    const base = new THREE.Mesh(new THREE.SphereGeometry(R, 48, 32, 0, TAU, th, Math.PI - th), m), cap = new THREE.Mesh(new THREE.SphereGeometry(R, 48, 16, 0, TAU, 0, th), m);
    const rim = new THREE.Mesh(new THREE.TorusGeometry(Math.sin(th) * R, 0.022, 10, 64), lit); rim.rotation.x = Math.PI / 2; rim.position.y = cut;
    const halo = new THREE.Mesh(new THREE.TorusGeometry(0.86, 0.035, 12, 80), m), bead = new THREE.Mesh(new THREE.SphereGeometry(0.075, 16, 12), lit);
    bead.position.x = 0.86; const ring = new THREE.Group(); ring.add(halo, bead); const tilt = new THREE.Group(); tilt.rotation.set(1.32, 0.22, 0); tilt.add(ring);
    return { parts: [base, cap, rim, tilt], screen: visor(0.94, 0.55, 0.67, 0.67, -0.03, 0.66), top: 0.66,
      open(o, t, dt) { cap.position.y = o * 0.46; cap.rotation.z = -o * 0.22; ring.rotation.z += dt * (0.35 + o * 5); } };
  },
  cube(m, lit) {
    const base = new THREE.Mesh(new RoundedBoxGeometry(1.18, 0.7, 0.98, 6, 0.2), m), cap = new THREE.Mesh(new RoundedBoxGeometry(1.18, 0.3, 0.98, 6, 0.14), m);
    base.position.y = -0.14; const seam = new THREE.Mesh(new RoundedBoxGeometry(1.02, 0.08, 0.84, 3, 0.035), lit); seam.position.y = 0.21;
    const ears = [-1, 1].map((s) => { const e = new THREE.Mesh(new THREE.CylinderGeometry(0.17, 0.17, 0.14, 32), m), l = new THREE.Mesh(new THREE.CylinderGeometry(0.08, 0.08, 0.16, 24), lit); e.add(l); e.rotation.z = Math.PI / 2; e.position.set(s * 0.64, -0.1, 0); return e; });
    return { parts: [base, cap, seam, ...ears], screen: visor(0.95, 0.54, 3, 3, -0.14, 0.545), top: 0.54,
      open(o) { cap.position.y = 0.38 + o * 0.44; cap.rotation.y = o * Math.PI / 4; } };
  },
  stack(m, lit) {
    const band = new THREE.Mesh(disc(0.64, 0.54, 0.09), m); band.position.y = -0.1;
    const plates = [[0.56, 0.15, 0.27], [0.42, 0.14, 0.45], [0.54, 0.13, -0.47]].map(([r, h, y]) => { const p = new THREE.Mesh(disc(r, h), m); for (let i = 0; i < 6; i++) { const b = new THREE.Mesh(new THREE.SphereGeometry(0.028, 10, 8), lit); b.position.set(Math.cos(i / 6 * TAU) * r, 0, Math.sin(i / 6 * TAU) * r); p.add(b); } p.userData.y = y; return p; });
    const rod = new THREE.Mesh(new THREE.CylinderGeometry(0.05, 0.05, 1, 20), lit); rod.position.y = 0.0;
    return { parts: [band, rod, ...plates], screen: visor(0.95, 0.52, 0.66, 9, -0.1, 0.665), top: 0.53,
      open(o, t, dt) { plates[0].position.y = 0.27 + o * 0.3; plates[1].position.y = 0.45 + o * 0.56; plates[2].position.y = -0.47; rod.scale.y = 0.95 + o * 0.6; rod.position.y = o * 0.3; plates.forEach((p, i) => (p.rotation.y += dt * (i % 2 ? -1 : 1) * (0.2 + o * 4))); } };
  },
  wide(m, lit) {
    const pts = [[0, 0.72]]; for (let a = 0; a <= 10; a++) pts.push([Math.sin(a / 10 * Math.PI / 2) * 0.47, 0.25 + Math.cos(a / 10 * Math.PI / 2) * 0.47]); pts.push([0.47, 0.02], [0.4, 0]); pts.reverse();
    const half = [-1, 1].map((s) => { const h = new THREE.Mesh(lathe(pts), m); h.rotation.z = -s * Math.PI / 2; const g = new THREE.Group(); g.add(h);
      const fin = new THREE.Mesh(new THREE.CapsuleGeometry(0.065, 0.26, 6, 16), m), tip = new THREE.Mesh(new THREE.SphereGeometry(0.05, 14, 10), lit); tip.position.y = 0.2; fin.add(tip); fin.position.set(s * 0.36, 0.5, 0); g.add(fin); g.userData = { s, fin }; return g; });
    const core = new THREE.Mesh(new THREE.CylinderGeometry(0.36, 0.36, 0.1, 40), lit); core.rotation.z = Math.PI / 2;
    return { parts: [...half, core], screen: visor(0.94, 0.55, 2.6, 0.62, 0, 0.52), top: 0.5,
      open(o, t, dt, b) { half.forEach((g) => { const { s, fin } = g.userData; g.position.x = s * o * 0.3; fin.rotation.z = -s * (0.35 - 0.3 * b.ears + Math.sin(t * 2 + s) * 0.05); fin.position.y = 0.5 + b.ears * 0.05; }); } };
  },
  gem(m, lit) {
    const base = new THREE.Mesh(crystal([[-0.4, -0.5], [0.4, -0.5], [0.57, -0.08], [0.5, 0.08], [-0.5, 0.08], [-0.57, -0.08]]), m), cap = new THREE.Mesh(crystal([[-0.46, 0.02], [0.46, 0.02], [0.2, 0.3], [-0.2, 0.3]]), m);
    const seam = new THREE.Mesh(new RoundedBoxGeometry(0.94, 0.05, 0.62, 3, 0.02), lit); seam.position.y = 0.2;
    return { parts: [base, cap, seam], screen: visor(0.92, 0.52, 3, 3, -0.18, 0.475), top: 0.72,
      open(o, t) { cap.position.y = 0.25 + o * 0.4; cap.rotation.y = o * (Math.PI / 2 + Math.sin(t * 1.4) * 0.35); } };
  },
};

export function mind(color) {
  const g = new THREE.Group(), nodes = [], N = 16;
  for (let i = 0; i < N; i++) { const y = 1 - (i + 0.5) / N * 2, r = Math.sqrt(1 - y * y), a = i * 2.4; nodes.push(new THREE.Vector3(Math.cos(a) * r, y * 0.8, Math.sin(a) * r).multiplyScalar(0.3)); }
  const links = []; nodes.forEach((a, i) => [...nodes].sort((p, q) => a.distanceTo(p) - a.distanceTo(q)).slice(1, 4).forEach((b) => links.push(a, b)));
  const line = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(links), new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.75, blending: THREE.AdditiveBlending, depthWrite: false }));
  const dots = nodes.map((p) => { const d = new THREE.Mesh(new THREE.SphereGeometry(0.036, 10, 8), new THREE.MeshBasicMaterial({ color: "#fff" })); d.position.copy(p); g.add(d); return d; });
  g.add(line, glow(color, 1.3, 0.75));
  g.userData.tick = (t) => dots.forEach((d, i) => d.scale.setScalar(0.5 + 1.3 * Math.max(0, Math.sin(t * 5 - i * 0.8)) ** 3));
  return g;
}

function hand(m, side) {
  const g = new THREE.Group(), palm = new THREE.Mesh(new THREE.SphereGeometry(0.17, 24, 16), m); palm.scale.set(1, 0.68, 1.05); g.add(palm);
  for (let i = -1; i <= 1; i++) { const f = new THREE.Mesh(new THREE.CapsuleGeometry(0.052, 0.1, 6, 12), m); f.rotation.x = Math.PI / 2; f.position.set(i * 0.1, 0, 0.2 - Math.abs(i) * 0.03); g.add(f); }
  const th = new THREE.Mesh(new THREE.CapsuleGeometry(0.052, 0.07, 6, 12), m); th.rotation.set(Math.PI / 2, 0, side * 0.9); th.position.set(-side * 0.17, 0.02, 0.08); g.add(th);
  return g;
}

export function makeBody(shape, colorHex) {
  const color = new THREE.Color(colorHex), light = color.clone().lerp(new THREE.Color("#fff"), 0.35), root = new THREE.Group(), head = new THREE.Group();
  const shell = new THREE.MeshPhysicalMaterial({ color, roughness: 0.42, clearcoat: 0.55, clearcoatRoughness: 0.3, side: THREE.DoubleSide });
  const soft = new THREE.MeshStandardMaterial({ color: light, roughness: 0.45 });
  const lit = new THREE.MeshStandardMaterial({ color: "#14171a", emissive: light, emissiveIntensity: 1.2 });
  const kit = (HEADS[shape] || HEADS.orb)(shell, lit);
  const canvas = document.createElement("canvas"); canvas.width = FW; canvas.height = FH;
  const tex = new THREE.CanvasTexture(canvas); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
  const face = new THREE.Mesh(kit.screen, new THREE.MeshStandardMaterial({ map: tex, emissiveMap: tex, emissive: "#fff", emissiveIntensity: 0.95, roughness: 0.16, transparent: true, alphaTest: 0.02 }));
  head.add(...kit.parts, face);
  const brain = mind(light); brain.position.y = 0.3; head.add(brain);
  const torso = new THREE.Group();
  torso.add(new THREE.Mesh(lathe([[0, -0.6], [0.3, -0.58], [0.47, -0.25], [0.44, 0.08], [0.33, 0.27], [0.2, 0.33], [0, 0.34]]), shell));
  const collar = new THREE.Mesh(new THREE.TorusGeometry(0.24, 0.035, 12, 48), lit); collar.rotation.x = Math.PI / 2; collar.position.y = 0.34; torso.add(collar);
  const heart = new THREE.Mesh(new THREE.SphereGeometry(0.07, 20, 14), lit); heart.position.set(0, 0.06, 0.42); torso.add(heart);
  const hands = [hand(soft, -1), hand(soft, 1)];
  root.add(torso, head, ...hands);
  root.traverse((o) => { if (o.isMesh && o.material !== face.material) { o.castShadow = true; o.receiveShadow = true; } });
  const grey = new THREE.Color("#6b6f73");
  return { shape, root, head, torso, hands, brain, kit, canvas, tex, light, color, lit,
    power(p) { shell.color.copy(grey).lerp(color, p); soft.color.copy(grey).lerp(light, p); lit.emissiveIntensity = 0.08 + 1.2 * p; } };
}

const EYES = { orb: [38, 52, 19], cube: [42, 42, 12], stack: [30, 58, 15], wide: [56, 34, 17], gem: [46, 46, 23] };
// Draws the screen face: eyes carry the mood, the lower line carries the voice.
export function drawFace(body, f, st, t) {
  const g = body.canvas.getContext("2d"), css = "#" + body.light.getHexString(), [ew, eh, er] = EYES[body.shape] || EYES.orb;
  g.clearRect(0, 0, FW, FH); g.fillStyle = "#0f1215"; g.beginPath(); g.roundRect(2, 2, FW - 4, FH - 4, 58); g.fill();
  g.save(); g.clip(); g.fillStyle = g.strokeStyle = css; g.lineCap = "round"; g.lineJoin = "round"; g.shadowColor = css; g.shadowBlur = 12;
  if (st.status === "quota") {
    g.lineWidth = 6; g.beginPath(); g.roundRect(84, 30, 80, 40, 10); g.stroke(); g.fillRect(170, 42, 7, 16);
    g.globalAlpha = 0.45 + 0.55 * Math.abs(Math.sin(t * 1.6)); g.fillRect(92, 38, 14, 24); g.globalAlpha = 1;
    g.font = '600 32px "Commissioner Variable",sans-serif'; g.textAlign = "center"; g.fillText(st.left || "пауза", FW / 2, 113);
  } else {
    const cy = 66 + f.lookY * 14 - f.talk * 12, open = clamp(f.eye, 0, 1.4);
    for (const s of [-1, 1]) {
      const x = FW / 2 + s * 44 + f.lookX * 20, h = Math.max(6, eh * open), w = ew * (1 + (1 - Math.min(1, open)) * 0.2);
      if (f.happy > 0.5) { g.lineWidth = 11; g.beginPath(); g.arc(x, cy + 13, 21, Math.PI * 1.12, Math.PI * 1.88); g.stroke(); continue; }
      g.beginPath(); g.roundRect(x - w / 2, cy - h / 2, w, h, Math.min(er, h / 2)); g.fill();
      if (f.angry > 0.05) { g.save(); g.shadowBlur = 0; g.fillStyle = "#0f1215"; g.beginPath(); g.moveTo(x - s * w, cy - h / 2 - 8 + f.angry * 32); g.lineTo(x + s * w, cy - h / 2 - 12); g.lineTo(x + s * w, cy - h); g.lineTo(x - s * w, cy - h); g.fill(); g.restore(); }
    }
    if (f.talk > 0.05) for (let i = -5; i <= 5; i++) { const a = f.talk * (7 + 26 * Math.abs(Math.sin(t * 11 + i * 1.7) * Math.cos(t * 6.3 + i)) * (1 - Math.abs(i) / 7)); g.beginPath(); g.roundRect(FW / 2 + i * 13 - 4, 114 - a / 2, 8, a, 4); g.fill(); }
    else if (st.status === "thinking") for (let i = -1; i <= 1; i++) { g.globalAlpha = 0.25 + 0.75 * Math.max(0, Math.sin(t * 5 - i)); g.beginPath(); g.arc(FW / 2 + i * 18, 118, 5, 0, TAU); g.fill(); }
    else if (st.status === "pass") { g.lineWidth = 7; g.beginPath(); g.moveTo(110, 114); g.lineTo(146, 114); g.stroke(); }
  }
  g.restore(); body.tex.needsUpdate = true;
}
