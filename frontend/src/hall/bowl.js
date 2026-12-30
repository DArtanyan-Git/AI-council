// The middle of the table: a shallow glass bowl with a groove along its edge. Every member owns an equal part of the groove.
// One contour drives everything here. Who disagrees pulls the edge towards themself and breaks it; when all agree it is a circle without seams.
import * as THREE from "three";
import { TAU, clamp } from "./bodies.js";
import { soft } from "./parts.js";

export const R = 1, SEG = 240, GROOVE = 0.1; // radius of the closed contour, steps around it, half width of the groove
const MAX = 5, STEPS = 28, SIDES = 10, WHITE = new THREE.Color("#fff");
const smooth = (v) => { const k = clamp(v); return k * k * (3 - 2 * k); }, turn = (a) => a - TAU * Math.round(a / TAU);

// A grid of `rows` points at every angle, rewritten in place by set(). Angles run clockwise from the far side of the table.
export function loft(rows, { seg = SEG, colour = false } = {}) {
  const g = new THREE.BufferGeometry(), n = (seg + 1) * rows, index = [];
  for (let i = 0; i < seg; i++) for (let j = 0; j < rows - 1; j++) { const a = i * rows + j, b = a + rows; index.push(a, b, a + 1, b, b + 1, a + 1); }
  g.setIndex(index); g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(n * 3), 3)); g.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(n * 2), 2));
  g.setAttribute("normal", new THREE.BufferAttribute(new Float32Array(n * 3).map((_, i) => (i % 3 === 1 ? 1 : 0)), 3)); if (colour) g.setAttribute("color", new THREE.BufferAttribute(new Float32Array(n * 4), 4));
  g.userData.set = (point) => { const p = g.attributes.position, uv = g.attributes.uv; for (let i = 0, k = 0; i <= seg; i++) for (let j = 0; j < rows; j++, k++) { const [x, y, z] = point(i, j); p.setXYZ(k, x, y, z); uv.setXY(k, x / 2.6, z / 2.6); } p.needsUpdate = uv.needsUpdate = true; };
  return g;
}

export function createBowl() {
  const group = new THREE.Group(), still = (geometry, material) => { const m = new THREE.Mesh(geometry, material); m.frustumCulled = false; group.add(m); return m; };
  const plain = (extra) => new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, toneMapped: false, ...extra });
  const glass = still(loft(6), new THREE.MeshStandardMaterial({ roughness: 0.2, metalness: 0.1, side: THREE.DoubleSide })), groove = still(loft(5, { colour: true }), new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.7, side: THREE.DoubleSide }));
  const wash = still(loft(9, { colour: true }), plain({ vertexColors: true, transparent: true, depthWrite: false })); glass.receiveShadow = groove.receiveShadow = true;
  const glow = still(new THREE.PlaneGeometry(1, 1), plain({ map: soft, transparent: true, opacity: 0, depthWrite: false })); glow.rotation.x = -Math.PI / 2; glow.position.y = 0.01; glow.scale.setScalar(R * 2.2);
  const tick = still(new THREE.ShapeGeometry(new THREE.Shape([[-0.2, 0.02], [-0.15, 0.07], [-0.05, -0.03], [0.17, 0.19], [0.22, 0.14], [-0.05, -0.13]].map(([x, y]) => new THREE.Vector2(x, y)))), plain({ transparent: true, opacity: 0, depthWrite: false }));
  tick.rotation.x = -Math.PI / 2; tick.position.set(-0.02, 0.012, 0.04); tick.scale.set(1.7, 2.5, 1); tick.renderOrder = 2;
  // two halves for every member, so that a remark can open a gap in the middle of the part
  const light = new THREE.BufferGeometry(), count = MAX * 2 * (STEPS + 1) * SIDES, index = [];
  for (let b = 0; b < MAX * 2; b++) for (let i = 0; i < STEPS; i++) for (let j = 0; j < SIDES; j++) { const o = b * (STEPS + 1) * SIDES + i * SIDES, a = o + j, c = o + (j + 1) % SIDES; index.push(a, c, a + SIDES, c, c + SIDES, a + SIDES); }
  light.setIndex(index); for (const name of ["position", "color"]) light.setAttribute(name, new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  still(light, plain({ vertexColors: true }));
  const beads = Array.from({ length: MAX }, () => { const m = still(new THREE.SphereGeometry(1, 20, 12), plain()); m.visible = false; return m; });

  let parts = [], look = {}, dark = true, shape = "", paint = "", wide = 1;
  const px = new Float32Array(SEG + 1), pz = new Float32Array(SEG + 1), nx = new Float32Array(SEG + 1), nz = new Float32Array(SEG + 1), c1 = new THREE.Color(), ground = new THREE.Color();
  const bump = (p, a) => { const d = Math.abs(turn(a - p.mid)); return d < p.half ? Math.cos(d / p.half * Math.PI / 2) ** 2 : 0; };
  const radius = (a) => R + parts.reduce((sum, p) => sum + (p.pull ? p.pull * bump(p, a) : 0), 0);
  function edge(a) { // a point of the contour and the direction out of the bowl
    const r = radius(a), d = (radius(a + 0.01) - radius(a - 0.01)) / 0.02, s = Math.sin(a) * wide, c = Math.cos(a), tx = c * wide * r + s * d, tz = Math.sin(a) * r - c * d, l = Math.hypot(tx, tz); return [s * r, -c * r, tz / l, -tx / l];
  }
  function colourAt(a, k, out) { // near a border two members share a colour once they are one
    const p = parts[k], d = turn(a - p.mid), next = parts[(k + (d > 0 ? 1 : parts.length - 1)) % parts.length];
    out.copy(p.colour).lerp(next.colour, smooth((Math.abs(d) / p.half - 0.25) / 0.75) * 0.5 * look.unity).lerp(look.sealColour, look.sealed);
    return look.wave === null ? out : out.lerp(WHITE, Math.exp(-((turn(a - look.wave) / 0.42) ** 2)) * 0.75 * look.waveK);
  }
  const deep = (f) => -0.022 - 0.06 * (1 - f * f), IN = [0.001, 0.4, 0.66, 0.85, 0.96], INNER = [0, 0.05, 0.16, 0.36, 0.55], OUTER = [[0, 0.6], [0.12, 0.3], [0.24, 0.09], [0.4, 0]];

  function reshape() {
    for (let i = 0; i <= SEG; i++) [px[i], pz[i], nx[i], nz[i]] = edge(i / SEG * TAU);
    const off = (i, o, y) => [px[i] + nx[i] * o, y, pz[i] + nz[i] * o], fr = [1, 0.84, 0.62, 0.4, 0.2, 0.001];
    glass.geometry.userData.set((i, j) => { const [x, , z] = off(i, -GROOVE, 0); return [x * fr[j], deep(fr[j]), z * fr[j]]; }); glass.geometry.computeVertexNormals();
    groove.geometry.userData.set((i, j) => off(i, [-GROOVE, 0.012 - GROOVE, 0, GROOVE - 0.012, GROOVE][j], [-0.022, -0.03, -0.04, -0.03, 0.001][j]));
    wash.geometry.userData.set((i, j) => { if (j >= IN.length) return off(i, OUTER[j - IN.length][0], 0.007); const [x, , z] = off(i, -GROOVE, 0); return [x * IN[j], deep(IN[j]) + 0.014, z * IN[j]]; });
  }
  function repaint() {
    const wc = wash.geometry.attributes.color, gc = groove.geometry.attributes.color;
    for (let i = 0; i <= SEG; i++) {
      const a = i / SEG * TAU, k = Math.max(0, parts.findIndex((p) => Math.abs(turn(a - p.mid)) <= p.half + 1e-4)), p = parts[k], reach = p.half * p.len, d = Math.abs(turn(a - p.mid));
      c1.copy(ground); if (d < p.half * 0.94 && d >= p.hole) c1.lerp(p.colour, (dark ? 0.035 : 0.26) * (1 - clamp(p.pull / 0.2)) * (1 - look.sealed)); for (let j = 0; j < 5; j++) gc.setXYZW(i * 5 + j, c1.r, c1.g, c1.b, 1); // an empty place keeps a trace of its owner
      colourAt(a, k, c1); const on = p.len < 0.02 ? 0 : p.len > 0.995 ? 1 : smooth((reach - d) / 0.16 + 0.5), strength = on * (dark ? 0.62 : 0.4) * (1 + 0.35 * look.sealed);
      for (let j = 0; j < 9; j++) wc.setXYZW(i * 9 + j, c1.r, c1.g, c1.b, strength * (j < IN.length ? INNER[j] : dark ? OUTER[j - IN.length][1] : 0));
    }
    wc.needsUpdate = gc.needsUpdate = true;
    const pos = light.attributes.position, col = light.attributes.color; let v = 0;
    for (let k = 0; k < MAX; k++) for (const side of [-1, 1]) {
      const p = parts[k], on = p && p.len > 0.02, from = on ? p.hole : 0, to = on ? Math.max(from, p.half * p.len) : 0, span = Math.max(1e-4, to - from), tip = Math.min(0.06 / R, span / 2, (1 - (p?.len ?? 1)) * (p?.half ?? 0) * 2), root = Math.min(0.06 / R, span / 2, from);
      for (let i = 0; i <= STEPS; i++) {
        // steps gather at the ends, where the bar is round
        const u = (1 - Math.cos(i / STEPS * Math.PI)) / 2 * span, e = tip && span - u < tip ? 1 - (span - u) / tip : root && u < root ? 1 - u / root : 0, s = Math.sqrt(Math.max(0, 1 - e * e)), a = p ? p.mid + side * (from + u) : 0;
        const [x, z, ox, oz] = on ? edge(a) : [0, 0, 0, 0]; if (on) colourAt(a, k, c1);
        for (let j = 0; j < SIDES; j++, v++) {
          const q = (j + 0.5) / SIDES * TAU, w = Math.cos(q) * 0.068 * s, h = Math.sin(q), b = h > 0 ? 0.78 + 0.27 * h : 0.55; pos.setXYZ(v, x + ox * w, on ? -0.008 + h * 0.036 * s : -1, z + oz * w); col.setXYZ(v, c1.r * b, c1.g * b, c1.b * b);
        }
      }
    }
    pos.needsUpdate = col.needsUpdate = true;
    beads.forEach((m, k) => { const p = parts[k], s = p ? clamp(p.hole / 0.15) : 0; m.visible = s > 0.05; if (!m.visible) return; const [x, z] = edge(p.mid); m.position.set(x, 0, z); m.scale.set(0.07 * s, 0.055 * s, 0.07 * s); m.material.color.copy(look.remark); });
  }

  return {
    group, stretch(k) { wide = k; shape = ""; }, // the bowl is long like the table, as far as the table lets it
    edge, column: (i, o) => [px[i] + nx[i] * o, pz[i] + nz[i] * o],
    // parts: { mid, half, len 0..1, pull, hole, colour }. Returns true when the outline moved and the table has to follow.
    draw(next, state) {
      parts = next; look = state; tick.material.color.copy(state.sealColour); tick.material.opacity = state.tick; tick.visible = state.tick > 0.01; glow.material.opacity = state.glow * (dark ? 0.35 : 0.25); glow.visible = state.glow > 0.01; glow.material.color.copy(state.glowColour);
      const s = parts.map((p) => p.pull.toFixed(3)).join(), c = s + parts.map((p) => p.len.toFixed(3) + p.hole.toFixed(3) + p.colour.getHexString()).join() + wide + state.unity.toFixed(3) + state.sealed.toFixed(3) + state.wave + state.sealColour.getHexString() + dark, moved = s + parts.length !== shape;
      if (moved) { shape = s + parts.length; reshape(); } if (parts.length && c !== paint) { paint = c; repaint(); } return moved;
    },
    setTheme(isDark, { lens, groove: g }) {
      dark = isDark; glass.material.color.copy(lens); glass.material.roughness = dark ? 0.16 : 0.32; glass.material.envMapIntensity = dark ? 1.5 : 1; ground.copy(g); paint = ""; groove.material.envMapIntensity = dark ? 0.15 : 0.9; groove.material.roughness = dark ? 1 : 0.8;
      for (const m of [wash, glow]) m.material.blending = dark ? THREE.AdditiveBlending : THREE.NormalBlending;
    },
  };
}
