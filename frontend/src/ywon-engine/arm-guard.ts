// Упор рук в корпус (мужской Ignis: плотная броня). Клипы и жесты сделаны под тонкую Ywon, у плотного персонажа кисть на пути
// к груди уходит внутрь тела. Каждый кадр, после всех слоёв, проверяется локоть, предплечье, запястье и кончик кисти против карты
// корпуса (torso.ts); если точка внутри — предплечье отводится от груди (вокруг локтя), а если внутри локоть — рука вокруг плеча.
// Работает только у персонажа с rig_tune.pose_limits в character.json; у Ywon слоя нет.
import * as THREE from 'three-ywon';
import { buildTorso, torsoPenetration, type TorsoMap } from './torso.ts';

/** Настройки упора (character.json → rig_tune.pose_limits), метры модели. */
export interface PoseLimits {
  /** Радиус кисти, предплечья и локтя: насколько центр кости должен стоять от поверхности корпуса. */
  hand_radius: number; forearm_radius: number; elbow_radius: number;
  /** Дополнительный зазор до брони. */
  margin: number;
  /** Длина кисти до кончиков пальцев от кости кисти. */
  tip_reach: number;
}
export const POSE_LIMITS_DEFAULT: PoseLimits = { hand_radius: 0.04, forearm_radius: 0.045, elbow_radius: 0.05, margin: 0.01, tip_reach: 0.06 };
/** Кости, чьи вершины считаются корпусом (по главному весу). */
const TORSO_BONES = ['hips', 'spine', 'chest', 'upperChest'];

interface Arm { upper: THREE.Bone; lower: THREE.Bone; hand: THREE.Bone }

export class ArmGuard {
  private arms: Arm[] = [];
  private inv = new THREE.Matrix4();
  private rot = new THREE.Quaternion();
  private a = new THREE.Vector3(); private b = new THREE.Vector3(); private c = new THREE.Vector3(); private d = new THREE.Vector3();
  private q1 = new THREE.Quaternion(); private q2 = new THREE.Quaternion();
  /** Для проверок: наибольшая глубина за последний кадр до и после исправления, по рукам [левая, правая], и сколько раз рука отведена. */
  last = { depth: [0, 0], after: [0, 0], fixes: 0 };

  private constructor(private readonly chest: THREE.Bone, private readonly torso: TorsoMap, private readonly t: PoseLimits, arms: Arm[]) { this.arms = arms; }

  /** Собрать упор по модели; null — у модели нет рук, груди или вершин корпуса. */
  static create(root: THREE.Object3D, limits: Partial<PoseLimits>): ArmGuard | null {
    const t = { ...POSE_LIMITS_DEFAULT, ...limits };
    const by: Record<string, THREE.Bone> = {};
    root.traverse((o) => { if ((o as THREE.Bone).isBone) by[o.name] = o as THREE.Bone; });
    const chest = by.chest;
    if (!chest) return null;
    root.updateMatrixWorld(true);
    const pts: number[] = [], v = new THREE.Vector3();
    root.traverse((o) => {
      const m = o as THREE.SkinnedMesh;
      if (!m.isSkinnedMesh) return;
      const ci = m.skeleton.bones.indexOf(chest);
      if (ci < 0) return;
      const want = new Set(TORSO_BONES.map((n) => m.skeleton.bones.findIndex((b) => b.name === n)).filter((i) => i >= 0));
      const pos = m.geometry.getAttribute('position'), ji = m.geometry.getAttribute('skinIndex')?.array, wt = m.geometry.getAttribute('skinWeight')?.array;
      if (!ji || !wt) return;
      for (let i = 0; i < pos.count; i++) {
        let best = 0;
        for (let q = 1; q < 4; q++) if (wt[i * 4 + q]! > wt[i * 4 + best]!) best = q;
        if (!want.has(ji[i * 4 + best]!)) continue;
        v.fromBufferAttribute(pos, i).applyMatrix4(m.bindMatrix).applyMatrix4(m.skeleton.boneInverses[ci]!);
        pts.push(v.x, v.y, v.z);
      }
    });
    const torso = buildTorso(pts);
    if (!torso) return null;
    const arms: Arm[] = [];
    for (const s of ['left', 'right']) { const upper = by[`${s}UpperArm`], lower = by[`${s}LowerArm`], hand = by[`${s}Hand`]; if (upper && lower && hand) arms.push({ upper, lower, hand }); }
    return arms.length ? new ArmGuard(chest, torso, t, arms) : null;
  }

  /** Глубина точки (мировой) в корпусе и направление наружу в мировых осях; null — снаружи. */
  private pen(p: THREE.Vector3, rad: number, out: THREE.Vector3): number {
    const l = this.d.copy(p).applyMatrix4(this.inv), r = torsoPenetration(this.torso, l.x, l.y, l.z, rad + this.t.margin);
    if (!r) return 0;
    out.set(r.nx, 0, r.nz).applyQuaternion(this.rot);
    return r.depth;
  }

  /** Повернуть кость вокруг pivot так, чтобы точка point сместилась на disp (малым углом). */
  private swing(bone: THREE.Bone, pivot: THREE.Vector3, point: THREE.Vector3, disp: THREE.Vector3): void {
    const arm = this.a.copy(point).sub(pivot), len = arm.length();
    if (len < 1e-4) return;
    const axis = this.b.copy(arm).cross(disp), al = axis.length();
    if (al < 1e-9) return;
    const angle = Math.min(0.6, Math.atan2(disp.length(), len));
    this.q1.setFromAxisAngle(axis.multiplyScalar(1 / al), angle);
    bone.getWorldQuaternion(this.q2).premultiply(this.q1);
    const parent = bone.parent!.getWorldQuaternion(this.rot2).invert();
    bone.quaternion.copy(parent.multiply(this.q2));
    bone.updateWorldMatrix(false, true);
  }
  private rot2 = new THREE.Quaternion();

  /** Наибольшая глубина по точкам руки сейчас (для проверок). */
  private maxDepth(arm: Arm): number {
    const T = this.t, n = this.c, el = new THREE.Vector3(), wr = new THREE.Vector3(), tip = new THREE.Vector3();
    arm.upper.updateWorldMatrix(true, true);
    arm.lower.getWorldPosition(el); arm.hand.getWorldPosition(wr); tip.set(0, T.tip_reach, 0).applyMatrix4(arm.hand.matrixWorld);
    return Math.max(this.pen(el, T.elbow_radius, n), this.pen(el.clone().add(wr).multiplyScalar(0.5), T.forearm_radius, n), this.pen(wr, T.hand_radius, n), this.pen(tip, T.hand_radius * 0.8, n));
  }

  update(): void {
    this.chest.updateWorldMatrix(true, false);
    this.inv.copy(this.chest.matrixWorld).invert();
    this.chest.getWorldQuaternion(this.rot);
    const T = this.t, n = this.c, el = new THREE.Vector3(), wr = new THREE.Vector3(), sh = new THREE.Vector3(), mid = new THREE.Vector3(), tip = new THREE.Vector3();
    this.last = { depth: [0, 0], after: [0, 0], fixes: 0 };
    this.arms.forEach((arm, ai) => {
      for (let it = 0; it < 4; it++) {
        arm.upper.updateWorldMatrix(true, true);
        arm.upper.getWorldPosition(sh); arm.lower.getWorldPosition(el); arm.hand.getWorldPosition(wr);
        tip.set(0, T.tip_reach, 0).applyMatrix4(arm.hand.matrixWorld);
        mid.copy(el).add(wr).multiplyScalar(0.5);
        let moved = false;
        const de = this.pen(el, T.elbow_radius, n);
        this.last.depth[ai] = Math.max(this.last.depth[ai]!, de);
        if (de > 0) { this.swing(arm.upper, sh, el, n.clone().multiplyScalar(de)); moved = true; arm.upper.updateWorldMatrix(true, true); arm.lower.getWorldPosition(el); arm.hand.getWorldPosition(wr); tip.set(0, T.tip_reach, 0).applyMatrix4(arm.hand.matrixWorld); mid.copy(el).add(wr).multiplyScalar(0.5); }
        // предплечье: самая глубокая из трёх точек отводит предплечье вокруг локтя
        let worst = 0, wp = mid, wn = new THREE.Vector3();
        for (const [p, r] of [[mid, T.forearm_radius], [wr, T.hand_radius], [tip, T.hand_radius * 0.8]] as const) {
          const dd = this.pen(p, r, n);
          this.last.depth[ai] = Math.max(this.last.depth[ai]!, dd);
          if (dd > worst) { worst = dd; wp = p; wn = n.clone(); }
        }
        if (worst > 0) { this.swing(arm.lower, el, wp, wn.multiplyScalar(worst)); moved = true; }
        if (!moved) break;
        this.last.fixes++;
      }
      this.last.after[ai] = this.maxDepth(arm);
    });
  }
}
