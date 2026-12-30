// Процедурные слои тела поверх клипов: позы кисти, наведение руки на цель, жесты в такт речи, дыхание плеч.
// Вызывается каждый кадр после клипов и BodyMotion. Всё плавное (пружины и огибающие), ничего не меняется рывком.
// Слой не знает про окно и звук: цель приходит в координатах модели, жесты — списком от планировщика (gestures.ts).
import * as THREE from 'three-ywon';
import { ArmAim } from './aim.ts';
import { GESTURE_SPEC, type Gesture, type GestureKind } from './gestures.ts';
import { HandPoseLayer, type HandPoseName, type Side } from './hand-poses.ts';
import { envelope } from './smooth.ts';

type Rot = [number, number, number];
/** Добавочный поворот костей руки в мировых осях при полном размахе, рад (левая рука; правая — со знаком по z), и крен кисти вдоль пальцев. */
interface Offsets { upper: Rot; lower: Rot; hand: Rot; handRoll: number; clav: number }
export const GESTURE_OFFSETS: Record<GestureKind, Offsets> = {
  beat: { upper: [-0.1, 0, 0.06], lower: [-0.4, 0, 0], hand: [0.3, 0, 0], handRoll: 0, clav: 0.02 },
  open: { upper: [-0.2, 0, 0.3], lower: [-0.55, 0, 0], hand: [0, 0, 0], handRoll: 0.9, clav: 0.04 },
  emphasis: { upper: [-0.35, 0, 0.1], lower: [-0.55, 0, 0], hand: [0.5, 0, 0], handRoll: 0, clav: 0.12 },
  rise: { upper: [-0.3, 0, 0.2], lower: [-0.7, 0, 0], hand: [-0.2, 0, 0], handRoll: 0.9, clav: 0.06 },
  tick: { upper: [-0.18, 0, 0.08], lower: [-0.5, 0, 0], hand: [-0.15, 0, 0], handRoll: 0, clav: 0.03 },
  shrug: { upper: [0, 0, 0.25], lower: [-0.35, 0, 0], hand: [0, 0, 0], handRoll: 0.9, clav: 0.22 },
  thumbs: { upper: [-0.25, 0, 0.1], lower: [-0.85, 0, 0], hand: [0.1, 0, 0], handRoll: 0, clav: 0.05 },
  stop: { upper: [-0.3, 0, 0.12], lower: [-0.9, 0, 0], hand: [-0.45, 0, 0], handRoll: 0.25, clav: 0.06 },
  wide: { upper: [-0.1, 0, 0.55], lower: [-0.35, 0, 0], hand: [0, 0, 0], handRoll: 0.6, clav: 0.08 },
  pinch: { upper: [-0.22, 0, 0.06], lower: [-0.7, 0, 0], hand: [0.15, 0, 0], handRoll: 0, clav: 0.03 },
};

interface Playing extends Gesture { startedAt: number }

export class ProceduralLayers {
  readonly hands: HandPoseLayer;
  readonly aim: Record<Side, ArmAim | null>;
  private arms: Record<Side, { upper: THREE.Bone; lower: THREE.Bone; hand: THREE.Bone; clav: THREE.Bone | null } | null>;
  private playing: Playing[] = [];
  private clock = 0;
  private aimSide: Side | null = null;
  private aimUntil = 0;
  private aimTarget: THREE.Vector3 | null = null;
  private tmpQ = new THREE.Quaternion(); private tmpQ2 = new THREE.Quaternion(); private tmpV = new THREE.Vector3();
  /** Дыхание плеч: размах, рад, и частота, Гц. */
  breath = { amp: 0.018, hz: 0.24 };

  constructor(root: THREE.Object3D) {
    const by: Record<string, THREE.Bone> = {};
    root.traverse((o) => { if ((o as THREE.Bone).isBone) by[o.name] = o as THREE.Bone; });
    const arm = (s: Side) => { const u = by[`${s}UpperArm`], l = by[`${s}LowerArm`], h = by[`${s}Hand`]; return u && l && h ? { upper: u, lower: l, hand: h, clav: by[`${s}Clavicle`] ?? null } : null; };
    this.arms = { left: arm('left'), right: arm('right') };
    this.hands = new HandPoseLayer(root);
    this.aim = { left: this.arms.left ? new ArmAim(root, 'left') : null, right: this.arms.right ? new ArmAim(root, 'right') : null };
  }

  /** Кости, которые слой правит поверх клипа: после кадра их нужно вернуть к значениям клипа. */
  bones(): THREE.Bone[] {
    return (['left', 'right'] as const).flatMap((s) => { const a = this.arms[s]; return a ? [a.upper, a.lower, a.hand] : []; });
  }

  // ---- наведение ----
  /**
   * Навести руку на точку в мировых координатах модели. Рука выбирается по стороне цели и держится, пока цель не уйдёт
   * заметно на другую; через holdMs (если задано) рука сама опускается.
   */
  aimAt(p: THREE.Vector3 | null, holdMs = 0): void {
    if (!p) { this.aimTarget = null; this.aimSide = null; this.aimUntil = 0; return; }
    this.aimTarget = p.clone();
    const want: Side = this.aimSide && Math.abs(p.x) < 0.08 ? this.aimSide : p.x >= 0 ? 'left' : 'right';
    this.aimSide = want;
    this.aimUntil = holdMs > 0 ? this.clock + holdMs / 1000 : 0;
  }
  aiming(): Side | null { return this.aimSide; }

  // ---- жесты ----
  playGestures(list: Gesture[]): void {
    this.playing = list.map((g) => ({ ...g, startedAt: this.clock + g.t / 1000 }));
  }
  stopGestures(): void { this.playing = []; }
  /** Для проверок: сколько жестов ещё впереди или идёт. */
  pendingGestures(): number { return this.playing.length; }

  update(dt: number): void {
    this.clock += dt;
    if (this.aimUntil && this.clock > this.aimUntil) { this.aimTarget = null; this.aimSide = null; this.aimUntil = 0; }
    // цель и вес наведения
    for (const s of ['left', 'right'] as const) {
      const a = this.aim[s]; if (!a) continue;
      a.setTarget(this.aimSide === s ? this.aimTarget : null);
    }
    // позы кисти: наведение — указательным пальцем; жест — своей позой; иначе расслаблена
    const pose: Record<Side, HandPoseName> = { left: 'relaxed', right: 'relaxed' };
    const active = this.playing.filter((g) => this.clock >= g.startedAt && this.clock < g.startedAt + g.dur / 1000);
    const off: Record<Side, { upper: Rot; lower: Rot; hand: Rot; roll: number; clav: number }> = {
      left: { upper: [0, 0, 0], lower: [0, 0, 0], hand: [0, 0, 0], roll: 0, clav: 0 }, right: { upper: [0, 0, 0], lower: [0, 0, 0], hand: [0, 0, 0], roll: 0, clav: 0 },
    };
    for (const g of active) {
      const e = envelope(this.clock - g.startedAt, g.dur / 1000, g.dur * 0.0003, g.dur * 0.0004);
      const o = GESTURE_OFFSETS[g.kind];
      for (const s of g.side === 'both' ? (['left', 'right'] as const) : [g.side]) {
        const sg = s === 'left' ? 1 : -1, k = e * g.amp, t = off[s];
        (['upper', 'lower', 'hand'] as const).forEach((b) => { t[b][0] += o[b][0] * k; t[b][2] += o[b][2] * k * sg; });
        t.roll += o.handRoll * k * sg; t.clav += o.clav * k;
        if (e > 0.2) pose[s] = GESTURE_SPEC[g.kind].pose;
      }
    }
    for (const s of ['left', 'right'] as const) if (this.aimSide === s && this.aim[s] && this.aim[s]!.weight.x > 0.15) pose[s] = 'point';
    (['left', 'right'] as const).forEach((s) => this.hands.setPose(s, pose[s]));
    this.hands.update(dt);

    // жесты и дыхание: добавочные повороты (рука под наведением в них не участвует)
    const breath = Math.sin(this.clock * Math.PI * 2 * this.breath.hz) * this.breath.amp;
    for (const s of ['left', 'right'] as const) {
      const a = this.arms[s]; if (!a) continue;
      const sg = s === 'left' ? 1 : -1, aimW = this.aim[s]?.weight.x ?? 0, k = 1 - Math.min(1, aimW * 1.4);
      const o = off[s];
      if (k > 0.01 && (o.upper.some(Boolean) || o.lower.some(Boolean) || o.hand.some(Boolean) || o.roll)) {
        a.upper.updateWorldMatrix(true, false);
        this.rotateWorld(a.upper, o.upper, k); this.rotateWorld(a.lower, o.lower, k); this.rotateWorld(a.hand, o.hand, k);
        if (o.roll) { a.hand.quaternion.multiply(this.tmpQ.setFromAxisAngle(this.tmpV.set(0, 1, 0), o.roll * k)); a.hand.updateWorldMatrix(false, true); }
      }
      if (a.clav && aimW < 0.01) a.clav.quaternion.setFromAxisAngle(this.tmpV.set(0, 0, 1), sg * (breath + o.clav));
    }
    // наведение — поверх всего, по своему весу
    this.aim.left?.update(dt); this.aim.right?.update(dt);
  }

  /** Поворот кости вокруг мировых осей x, y, z на углы r (с долей k). Кости идут от плеча к кисти, мировые матрицы обновляются по пути. */
  private rotateWorld(bone: THREE.Bone, r: Rot, k: number): void {
    if (!(r[0] || r[1] || r[2])) return;
    const q = this.tmpQ.setFromEuler(new THREE.Euler(r[0] * k, r[1] * k, r[2] * k, 'XYZ'));
    const w = bone.getWorldQuaternion(this.tmpQ2).premultiply(q);
    const parent = bone.parent;
    if (parent) { const pq = parent.getWorldQuaternion(new THREE.Quaternion()).invert(); bone.quaternion.copy(pq.multiply(w)); } else bone.quaternion.copy(w);
    bone.updateWorldMatrix(false, true);
  }
}
