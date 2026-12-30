// Позы кисти: библиотека поз пальцев скелета v2 и слой, который плавно переводит кисть из позы в позу.
// Углы — сгиб к ладони в радианах по суставам: большой (3), указательный (3), «варежка» — остальные четыре вместе (2).
// Модель в покое чуть согнута, поэтому «расслаблена» — нулевые углы, остальное отсчитывается от неё.
import * as THREE from 'three-ywon';
import { Smooth } from './smooth.ts';

export type HandPoseName = 'relaxed' | 'open' | 'point' | 'fist' | 'pinch' | 'thumbsUp' | 'cup';
export type Side = 'left' | 'right';

/** Порядок: Thumb1, Thumb2, Thumb3, Index1, Index2, Index3, Mitten1, Mitten2. */
export const FINGER_BONES = ['Thumb1', 'Thumb2', 'Thumb3', 'Index1', 'Index2', 'Index3', 'Mitten1', 'Mitten2'] as const;

export const HAND_POSES: Record<HandPoseName, readonly number[]> = {
  relaxed: [0, 0, 0, 0, 0, 0, 0, 0],
  open: [-0.25, -0.15, -0.1, -0.18, -0.12, -0.08, -0.2, -0.15],
  point: [0.45, 0.6, 0.35, -0.05, -0.02, 0, 1.25, 1.4],
  fist: [0.5, 0.7, 0.5, 1.2, 1.4, 0.9, 1.3, 1.5],
  pinch: [0.35, 0.5, 0.4, 0.55, 0.75, 0.5, 0.5, 0.6],
  thumbsUp: [-0.3, -0.2, -0.1, 1.2, 1.4, 0.9, 1.3, 1.5],
  cup: [0.1, 0.2, 0.1, 0.35, 0.4, 0.25, 0.45, 0.5],
};

/** Знак сгиба вокруг оси z кисти: правая кисть зеркальна левой (скелет v2: ось пальцев — y, ладонь смотрит в +x левой). */
const CURL_SIGN: Record<Side, number> = { left: -1, right: 1 };
const AXIS_Z = new THREE.Vector3(0, 0, 1);

export class HandPoseLayer {
  private bones: Record<Side, (THREE.Bone | undefined)[]>;
  private angles: Record<Side, Smooth[]>;
  private target: Record<Side, readonly number[]> = { left: HAND_POSES.relaxed, right: HAND_POSES.relaxed };
  private pose: Record<Side, HandPoseName> = { left: 'relaxed', right: 'relaxed' };
  /** Скорость перехода, 1/с: ~9 — около 0,2 с до позы. */
  omega = 9;
  private q = new THREE.Quaternion();

  constructor(root: THREE.Object3D) {
    const by: Record<string, THREE.Bone> = {};
    root.traverse((o) => { if ((o as THREE.Bone).isBone) by[o.name] = o as THREE.Bone; });
    const get = (s: Side) => FINGER_BONES.map((f) => by[`${s}${f}`]);
    this.bones = { left: get('left'), right: get('right') };
    this.angles = { left: FINGER_BONES.map(() => new Smooth()), right: FINGER_BONES.map(() => new Smooth()) };
  }

  /** Есть ли у модели пальцы скелета v2 (у старых персонажей нет — слой молчит). */
  available(): boolean { return this.bones.left.every(Boolean) && this.bones.right.every(Boolean); }

  setPose(side: Side | 'both', pose: HandPoseName): void {
    for (const s of side === 'both' ? (['left', 'right'] as const) : [side]) { this.target[s] = HAND_POSES[pose]; this.pose[s] = pose; }
  }
  current(side: Side): HandPoseName { return this.pose[side]; }
  /** Для проверок: текущие углы суставов. */
  anglesOf(side: Side): number[] { return this.angles[side].map((a) => a.x); }

  update(dt: number): void {
    for (const s of ['left', 'right'] as const) {
      this.bones[s].forEach((b, i) => {
        const a = this.angles[s][i]!.step(this.target[s][i]!, this.omega, dt);
        if (b) b.quaternion.setFromAxisAngle(AXIS_Z, CURL_SIGN[s] * a);
      });
    }
  }

  /** Для проверок: мгновенно в позу. */
  snap(side: Side | 'both', pose: HandPoseName): void {
    this.setPose(side, pose);
    for (const s of side === 'both' ? (['left', 'right'] as const) : [side]) this.angles[s].forEach((a, i) => a.set(HAND_POSES[pose][i]!));
    this.update(0);
    for (const s of side === 'both' ? (['left', 'right'] as const) : [side]) this.bones[s].forEach((b, i) => { if (b) b.quaternion.setFromAxisAngle(AXIS_Z, CURL_SIGN[s] * HAND_POSES[pose][i]!); });
  }
}
