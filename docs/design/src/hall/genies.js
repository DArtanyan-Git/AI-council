// Council members as Ywon genies: light GLB models on the shared skeleton v2, one renderer, one copy of geometry and textures.
// Same interface as makeBody() in bodies.js, so the scene works with either. Without characters/ the build uses bodies.js.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";
import { clone } from "three/addons/utils/SkeletonUtils.js";
import cast from "council-cast"; // hall/cast.js or hall/no-cast.js, chosen by build.py
import { mind, clamp } from "./bodies.js";

export const hasCast = !!cast, castReady = () => !!models.ywon && !!models.ignis;
const S = 3.1, CROWN = 2.02, FACE = 256, // scale of a model one unit tall, height of the crown over the table
  V = (x = 0, y = 0, z = 0) => new THREE.Vector3(x, y, z);
const LOOKS = { ywon: { model: "ywon", glow: "#8a78ff" }, ignis: { model: "ignis", glow: "#ff7a2f" } };
for (const r of cast?.skins || []) LOOKS[r.id] = { model: "ywon", glow: r.glow, recipe: r };
const models = {}; let atlas = null;

export async function loadCast() {
  if (!cast) return;
  const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
  atlas = new Image(); atlas.src = cast.face;
  await Promise.all([atlas.decode(), ...["ywon", "ignis"].map(async (id) => {
    const { scene, animations } = await loader.parseAsync(cast[id].buffer.slice(cast[id].byteOffset, cast[id].byteOffset + cast[id].byteLength), "");
    scene.traverse((o) => { if (o.isMesh) for (const m of [o.material.map, o.material.normalMap, o.material.roughnessMap]) if (m) m.anisotropy = 4; });
    models[id] = { scene, clips: Object.fromEntries(animations.map((a) => [a.name, a])) };
  })]);
}

// ── looks: paint, proportions and details from skins.json, in model axes ──
const inTree = (bone, names) => { for (let b = bone; b; b = b.parent) if (names.includes(b.name)) return 1; return 0; };
const share = (mask, g, v) => { const j = g.attributes.skinIndex, w = g.attributes.skinWeight; let m = 0; for (let q = 0; q < 4; q++) if (mask[j.getComponent(v, q)]) m += w.getComponent(v, q); return Math.min(1, m); };
const linear = (hex) => new THREE.Color(hex);

function dress(mesh, recipe) {
  const { bones, boneInverses } = mesh.skeleton, g = mesh.geometry.clone(), n = g.attributes.position.count, own = [g];
  for (const p of recipe.proportions || []) {
    const mask = bones.map((b) => inTree(b, [p.bone]) && !inTree(b, ["leftHand", "rightHand", ...(p.except || [])])), i = bones.findIndex((b) => b.name === p.bone), c = V().setFromMatrixPosition(boneInverses[i].clone().invert());
    for (let v = 0; v < n; v++) { const m = share(mask, g, v); if (m > 0) for (const [k, a] of [["getX", "setX"], ["getY", "setY"], ["getZ", "setZ"]].entries()) { const o = c.getComponent(k), P = g.attributes.position; P[a[1]](v, o + (P[a[0]](v) - o) * (1 + m * (p.scale[k] - 1))); } }
  }
  if (mesh.userData.skin) {
    const base = linear(recipe.body.color || "#fff"), zones = (recipe.body.zones || []).map((z) => ({ c: linear(z.color), mask: bones.map((b) => inTree(b, z.bones)) })), col = new Float32Array(n * 3), c = new THREE.Color();
    for (let v = 0; v < n; v++) { c.copy(base); for (const z of zones) c.lerp(z.c, share(z.mask, g, v)); c.toArray(col, v * 3); }
    g.setAttribute("color", new THREE.BufferAttribute(col, 3)); mesh.material.vertexColors = true;
    mesh.material.roughness *= recipe.body.roughness ?? 1; mesh.material.metalness *= recipe.body.metalness ?? 1;
    for (const a of recipe.accessories || []) for (const side of a.mirror ? [1, -1] : [1]) {
      const [x, y, z] = a.size, geo = { sphere: () => new THREE.SphereGeometry(1, 20, 12).scale(x, y, z), box: () => new THREE.BoxGeometry(x, y, z), cone: () => new THREE.ConeGeometry(x, y, 20), cylinder: () => new THREE.CylinderGeometry(x, x, y, 20), torus: () => new THREE.TorusGeometry(x, y, 10, 40).rotateX(Math.PI / 2) }[a.shape]();
      const r = (a.rotate || [0, 0, 0]).map((d) => d * Math.PI / 180); geo.applyMatrix4(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(r[0], r[1] * side, r[2] * side, "ZYX"))).translate(a.at[0] * side, a.at[1], a.at[2]);
      const mat = new THREE.MeshStandardMaterial({ color: a.color, metalness: a.metalness ?? 0, roughness: a.roughness ?? 0.6, emissive: a.glow ? a.color : "#000", emissiveIntensity: (a.glow || 0) * 0.55 });
      const i = bones.findIndex((b) => b.name === (side < 0 ? a.bone.replace(/^left/, "right") : a.bone)), d = new THREE.Mesh(geo, mat); d.matrixAutoUpdate = false; d.matrix.copy(boneInverses[i]); d.castShadow = true; bones[i].add(d); own.push(geo, mat);
    }
  }
  mesh.geometry = g; return own;
}

// ── face: the Ywon atlas, recoloured, eyes and mouth chosen from the state ──
const EYES = { open: 0, half: 1, closed: 2, happy: 3, surprised: 4, focused: 5, thinking: 6, sleepy: 8, sad: 11 }, MOUTH = { closed: 12, A: 13, E: 14, O: 16, U: 17, MBP: 18, smile: 19, big: 20, frown: 21, flat: 22 };
const tint = (color) => { const c = document.createElement("canvas"); c.width = c.height = 1024; const g = c.getContext("2d"); g.drawImage(atlas, 0, 0); g.globalCompositeOperation = "source-in"; g.fillStyle = color; g.fillRect(0, 0, 1024, 1024); return c; };
function mood(f, st, t) {
  const say = ["A", "MBP", "E", "O", "closed", "A", "U", "E"][Math.floor(t * 9) % 8];
  let eyes = "open", mouth = "smile";
  if (st.status === "quota") [eyes, mouth] = ["closed", "MBP"];
  else if (st.status === "thinking") [eyes, mouth] = ["thinking", "flat"];
  else if (f.happy > 0.5) [eyes, mouth] = ["happy", "big"];
  else if (f.angry > 0.5) [eyes, mouth] = ["focused", "frown"];
  else if (f.eye > 1.2) [eyes, mouth] = ["surprised", "O"];
  else if (st.status === "reading") [eyes, mouth] = [t % 5 < 3.4 ? "open" : "thinking", "closed"];
  else if (st.status === "pass") [eyes, mouth] = ["half", "flat"];
  else if (st.verdict === "partial") [eyes, mouth] = ["half", "flat"];
  if (f.eye < 0.3 && st.status !== "quota") eyes = "closed";
  if (f.talk > 0.3) mouth = say;
  return [EYES[eyes], MOUTH[mouth]];
}
export function drawGenieFace(b, f, st, t) {
  if (!b.canvas || !b.faceMap) return;
  const [e, m] = mood(f, st, t), dx = Math.round(clamp(f.lookX, -1, 1) * 9), dy = Math.round(clamp(f.lookY, -1, 1) * 9), key = [e, m, dx, dy].join(); if (key === b.faceKey) return; b.faceKey = key;
  const g = b.canvas.getContext("2d"), cell = (i, x, y) => g.drawImage(b.faceMap, (i % 5) * 204, Math.floor(i / 5) * 204, 204, 204, x, y, FACE, FACE);
  g.fillStyle = "#07050d"; g.fillRect(0, 0, FACE, FACE); cell(e, dx, dy); cell(m, dx * 0.6, dy * 0.6); b.tex.needsUpdate = true;
}

// ── motion ──
// The state picks a clip from the shared set; gaze, lean and purposeful hands are added on top.
function clipFor(st, state, T, listening) {
  const v = st.verdict;
  if (state.step === "verdict") return T < 1.6 ? "success" : "idle_hover";
  if (state.step === "merge") return "idle_hover";
  if (st.status === "thinking") return "think"; if (st.status === "quota") return "sleep";
  if (st.status === "reading") return st.tool === "code" ? "work" : st.tool === "peers" ? "listen" : "idle_hover";
  if (st.status === "speaking") return ["talk_a", "talk_b", "talk_c"][Math.floor(T / 2) % 3];
  if (st.status === "done" && state.step !== "idle") { if (v === "disagree" && T < 1.6) return "error"; if (v === "agree" && T < 1.6) return "success"; }
  return listening ? "listen" : "idle_hover";
}
const q1 = new THREE.Quaternion(), q2 = new THREE.Quaternion(), q3 = new THREE.Quaternion(), e1 = new THREE.Euler();
const at = (o, v) => v.setFromMatrixPosition(o.matrixWorld);
// Rotates a bone in world space by the turn that carries direction a to direction b, eased by k.
function swing(bone, a, b, k) {
  q1.setFromUnitVectors(a.normalize(), b.normalize()); q2.identity().slerp(q1, k); bone.parent.getWorldQuaternion(q3);
  bone.quaternion.premultiply(q3.clone().invert().multiply(q2).multiply(q3)); bone.updateWorldMatrix(false, true);
}
// Two-bone reach: the elbow goes down and outwards, the hand arrives at the target or points at it.
function reach(arm, target, pole, k) {
  if (k < 0.01) return;
  const a = at(arm.upper, V()), b = at(arm.lower, V()), c = at(arm.hand, V()), l1 = a.distanceTo(b), l2 = b.distanceTo(c), dir = target.clone().sub(a), d = clamp(dir.length(), Math.abs(l1 - l2) * 1.05, (l1 + l2) * 0.985); dir.normalize();
  const x = (l1 * l1 - l2 * l2 + d * d) / (2 * d), side = pole.clone().addScaledVector(dir, -pole.dot(dir)).normalize(), elbow = a.clone().addScaledVector(dir, x).addScaledVector(side, Math.sqrt(Math.max(0, l1 * l1 - x * x))), end = a.clone().addScaledVector(dir, d);
  swing(arm.upper, b.sub(a), elbow.clone().sub(a), k);
  at(arm.lower, b); at(arm.hand, c); swing(arm.lower, c.sub(b), end.sub(b), k);
}

export function makeGenie(id) {
  const look = LOOKS[id], src = models[look.model], root = new THREE.Group(), color = new THREE.Color(look.glow), light = color.clone().lerp(new THREE.Color("#fff"), 0.3), own = [], mats = [], bone = {};
  const model = clone(src.scene); model.scale.setScalar(S); root.add(model);
  model.traverse((o) => { if (o.isBone) bone[o.name] = o; });
  const canvas = document.createElement("canvas"); canvas.width = canvas.height = FACE;
  const tex = new THREE.CanvasTexture(canvas); tex.colorSpace = THREE.SRGBColorSpace; tex.flipY = false; own.push(tex);
  const meshes = []; model.traverse((o) => { if (o.isSkinnedMesh) meshes.push(o); });
  for (const m of meshes) m.skeleton = meshes[0].skeleton; // clone() gives every part its own skeleton, one upload per genie is enough
  let visor = false, emblem = null;
  for (const m of meshes) {
    const kind = m.material.name; m.material = m.material.clone(); own.push(m.material); m.frustumCulled = false; m.castShadow = kind !== "emblem_glow";
    if (kind === "visor_export") { visor = true; Object.assign(m.material, { map: null, emissiveMap: tex, emissiveIntensity: 0.95, roughness: 0.2, toneMapped: false }); m.material.color.set("#07050d"); m.material.emissive.set("#fff"); }
    else if (kind === "emblem_glow") { emblem = m.material; emblem.emissive.copy(color); }
    else { m.userData.skin = true; m.receiveShadow = true; m.material.envMapIntensity = 1.4; mats.push(m.material); }
    if (look.recipe) own.push(...dress(m, look.recipe));
  }
  if (!visor) { // Ignis has a closed helmet: the voice is a glowing grille, the mood is the light in the eyes
    const i = meshes[0].skeleton.bones.indexOf(bone.head), geo = new THREE.BoxGeometry(0.04, 0.008, 0.014), mat = new THREE.MeshStandardMaterial({ color: "#120a06", emissive: "#ff7a2f" }); emblem = mat; own.push(geo, mat);
    const base = meshes[0].skeleton.boneInverses[i].clone().multiply(new THREE.Matrix4().makeTranslation(0, 0.915, 0.066)), grille = new THREE.Mesh(geo, mat); grille.matrixAutoUpdate = false; grille.matrix.copy(base); bone.head.add(grille); emblem.userData = { base, grille };
  }
  const brain = mind(light); brain.scale.setScalar(0.001); root.add(brain);
  const mixer = new THREE.AnimationMixer(model), acts = {}; let now = null;
  const play = (name, fade = 0.3) => { if (now === name) return; const a = acts[name] ||= mixer.clipAction(src.clips[name]), once = name === "success" || name === "error"; a.reset(); a.setLoop(once ? THREE.LoopOnce : THREE.LoopRepeat); a.clampWhenFinished = once; a.play(); if (now) a.crossFadeFrom(acts[now], fade, false); now = name; };
  play("idle_hover"); mixer.setTime(Math.random() * 4); let blend = { l: 0, r: 0 };
  const up = look.model === "ywon" ? 0.065 : 0.03; // from the head bone to the middle of the face
  const arms = { l: { upper: bone.rightUpperArm, lower: bone.rightLowerArm, hand: bone.rightHand, s: -1 }, r: { upper: bone.leftUpperArm, lower: bone.leftLowerArm, hand: bone.leftHand, s: 1 } }; // l and r as seen by the viewer
  const tail = Array.from({ length: 10 }, (_, i) => bone["ywon_tail_" + String(i + 1).padStart(2, "0")]), grey = new THREE.Color("#55585b");
  // The mixer skips bones whose clip value did not change, so our additions are taken off before every update.
  const touched = [bone.head, bone.neck, bone.chest, ...tail, ...["l", "r"].flatMap((k) => [arms[k].upper, arms[k].lower])].map((b) => ({ b, q: b.quaternion.clone() }));
  const body = {
    genie: true, id, root, color, light, canvas, tex, brain, bone, faceMap: visor && atlas ? tint("#" + color.clone().lerp(new THREE.Color("#fff"), 0.12).getHexString()) : null,
    headAt: () => at(bone.head, V()).add(V(0, up * S, 0)),
    power(p) { for (const m of mats) m.color.set("#fff").lerp(grey, 1 - p); if (emblem && visor) emblem.emissiveIntensity = 0.08 + 0.75 * p; },
    // x: springs of the seat, T: seconds in this state, hands: {l, r} world points or null
    move({ x, st, state, T, t, dt, hands, listening }) {
      for (const k of touched) k.b.quaternion.copy(k.q);
      play(clipFor(st, state, T, listening)); mixer.update(dt); for (const k of touched) k.q.copy(k.b.quaternion);
      model.position.set(0, CROWN - S + x.by - 0.22 + x.rise, x.lean * 0.5); model.rotation.x = x.lean * 0.45; model.updateMatrixWorld(true);
      bone.head.quaternion.multiply(q1.setFromEuler(e1.set(x.pitch * 0.55, x.yaw * 0.62, x.roll, "YXZ"))); bone.neck.quaternion.multiply(q1.setFromEuler(e1.set(x.pitch * 0.25, x.yaw * 0.25, 0, "YXZ"))); bone.chest.quaternion.multiply(q1.setFromEuler(e1.set(0, x.yaw * 0.16, 0)));
      tail.forEach((b, i) => b?.quaternion.multiply(q1.setFromEuler(e1.set(Math.sin(t * 1.7 - i * 0.55) * 0.05, 0, Math.sin(t * 1.3 - i * 0.5) * 0.06)))); bone.hips.updateWorldMatrix(true, true);
      for (const k of ["l", "r"]) { const h = hands?.[k]; blend[k] += ((h ? 1 : 0) - blend[k]) * Math.min(1, dt * 7 || 1); if (h) arms[k].goal = h.clone(); if (arms[k].goal) reach(arms[k], arms[k].goal, V(arms[k].s * 0.7, -1, -0.3).applyQuaternion(root.quaternion), blend[k]); }
      const o = x.open; brain.visible = o > 0.04; brain.scale.setScalar(Math.max(0.001, o * 0.72)); brain.position.set(0, CROWN + x.by - 0.22 + x.rise + 0.36, 0); brain.rotation.y = t * 1.6; brain.userData.tick(t);
      if (!visor) { const v = x.talk * Math.abs(Math.sin(t * 13) * Math.cos(t * 7.1)); emblem.emissiveIntensity = (0.4 + 3 * v) * x.power; emblem.userData.grille.matrix.copy(emblem.userData.base).multiply(new THREE.Matrix4().makeScale(1, 0.5 + v * 1.2, 1)); }
    },
    dispose() { mixer.stopAllAction(); mixer.uncacheRoot(model); own.forEach((o) => o.dispose()); meshes[0].skeleton.dispose(); brain.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); }); },
  };
  return body;
}
export const GENIES = ["ywon", "ignis", "sunny", "frost", "rose"], glowOf = (id) => LOOKS[id]?.glow, stills = cast?.stills || {};
