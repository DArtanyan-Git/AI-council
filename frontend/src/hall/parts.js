// Geometry and textures of the hall: the table, contact shadows, the reading card.
import * as THREE from "three";
import { TAU } from "./bodies.js";

// A surface swept through angles: every row is angle -> [x, y, z]. Angles run clockwise from the far side of the table.
export function sheet(rows, from = 0, to = TAU, seg = 160) {
  const pos = [], uv = [], index = [], n = rows.length;
  for (let i = 0; i <= seg; i++) for (const row of rows) { const [x, y, z] = row(from + (to - from) * i / seg); pos.push(x, y, z); uv.push(x / 2.6, z / 2.6); }
  for (let i = 0; i < seg; i++) for (let j = 0; j < n - 1; j++) { const a = i * n + j, b = a + n; index.push(a, b, a + 1, b, b + 1, a + 1); }
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); g.setIndex(index); g.computeVertexNormals(); return g;
}
export const circle = (r, y) => (a) => [Math.sin(a) * r, y, -Math.cos(a) * r];
// A point of the table outline moved inwards by `inset`, measured along the normal so that a line keeps its width at the narrow ends.
export const outline = (a, b, inset, y) => (t) => { const nx = b * Math.sin(t), nz = -a * Math.cos(t), l = Math.hypot(nx, nz) || 1; return [a * Math.sin(t) - nx / l * inset, y, -b * Math.cos(t) - nz / l * inset]; };

const canvas = (w, h, draw) => { const c = document.createElement("canvas"); c.width = w; c.height = h; draw(c.getContext("2d"), w, h); return c; };
// Grain of the stone: light multiplies the colour of the table, so one picture serves every palette.
export const stone = (() => {
  let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const t = new THREE.CanvasTexture(canvas(512, 512, (g, w, h) => {
    g.fillStyle = "#f1f1f1"; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 150; i++) { const y = rnd() * h, a = 0.012 + rnd() * 0.035, d = 1 + rnd() * 9; g.fillStyle = rnd() < 0.5 ? `rgba(0,0,0,${a})` : `rgba(255,255,255,${a * 1.6})`; g.beginPath(); g.moveTo(0, y); for (let x = 0; x <= w; x += 32) g.lineTo(x, y + Math.sin(x / w * TAU + i) * 5); for (let x = w; x >= 0; x -= 32) g.lineTo(x, y + d + Math.sin(x / w * TAU + i) * 5); g.fill(); }
    for (let i = 0; i < 5200; i++) { g.fillStyle = rnd() < 0.55 ? `rgba(0,0,0,${0.03 + rnd() * 0.09})` : `rgba(255,255,255,${0.05 + rnd() * 0.16})`; const s = 0.5 + rnd() * 1.3; g.fillRect(rnd() * w, rnd() * h, s * (1 + rnd() * 2), s); }
  })); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t;
})();
export const soft = new THREE.CanvasTexture(canvas(128, 128, (g) => { const r = g.createRadialGradient(64, 64, 0, 64, 64, 64); for (const [k, a] of [[0, 1], [0.35, 0.72], [0.65, 0.26], [0.85, 0.06], [1, 0]]) r.addColorStop(k, `rgba(255,255,255,${a})`); g.fillStyle = r; g.fillRect(0, 0, 128, 128); }));

// The card a member reads: what kind of source and how far, without words too small to read (the caption under the member has them).
export const CARD = [264, 200];
export function drawCard(g, { fill, line, ink }, kind, row) {
  const [w, h] = CARD; g.clearRect(0, 0, w, h); g.beginPath(); g.roundRect(3, 3, w - 6, h - 6, 26); g.globalAlpha = 0.86; g.fillStyle = fill; g.fill(); g.globalAlpha = 1; g.strokeStyle = line; g.lineWidth = 3; g.stroke();
  g.lineWidth = 6; g.lineCap = g.lineJoin = "round"; g.beginPath();
  if (kind === "web") { g.arc(45, 45, 17, 0, TAU); g.moveTo(28, 45); g.lineTo(62, 45); g.moveTo(45, 28); g.ellipse(45, 45, 7.5, 17, 0, -Math.PI / 2, TAU - Math.PI / 2); }
  else if (kind === "code") { g.moveTo(39, 31); g.lineTo(26, 45); g.lineTo(39, 59); g.moveTo(53, 31); g.lineTo(66, 45); g.lineTo(53, 59); }
  else { g.moveTo(33, 27); g.lineTo(49, 27); g.lineTo(60, 38); g.lineTo(60, 63); g.lineTo(33, 63); g.closePath(); }
  g.stroke(); g.fillStyle = ink; g.globalAlpha = 0.55; g.beginPath(); g.roundRect(84, 39, 112, 11, 5.5); g.fill();
  for (let i = 0; i < 5; i++) {
    if (kind === "code" && i > row) break;
    const x = 28 + (kind === "code" ? [0, 20, 20, 40, 0][i] : 0), l = [196, 164, 184, 128, 172][i] - (x - 28), on = i === row; g.globalAlpha = on ? 1 : 0.3; g.fillStyle = on ? line : ink; g.beginPath(); g.roundRect(x, 82 + i * 21, l, 10, 5); g.fill();
  }
  g.globalAlpha = 1;
}
