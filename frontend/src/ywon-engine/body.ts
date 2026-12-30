// Живое тело поверх клипов (28.10.2026, замечания владельца по жестам).
// В клипах ключицы почти не двигаются, а кисти не двигаются совсем — отсюда «проваленное» плечо при поднятой руке,
// «деревянное» запястье при махании и печать ребром ладони. Поправки считаются каждый кадр после миксера:
//  1) ключица приподнимается за рукой, когда рука идёт вверх (рука при этом смотрит туда же, куда в клипе);
//  2) кисть чуть запаздывает за предплечьем и докручивается вдоль него — взмах запястьем;
//  3) пока Ywon работает (печатает), кисти разворачиваются ладонями вниз;
//  4) «вжух» — оборот вокруг себя с подскоком (радость, «готово»);
//  5) наклон по ходу движения окна (перетаскивание, переезд).
import * as THREE from 'three-ywon';
import type { CharacterState } from './shared-types.ts';

interface Arm {
  shoulder: THREE.Bone; upper: THREE.Bone; lower: THREE.Bone; hand: THREE.Bone;
  upperRest: THREE.Quaternion; restDirY: number;
  handPrev: THREE.Quaternion | null; side: 1 | -1;
}

/** Настройки — подобраны по кадрам; открыты для проверки. */
export const BODY_TUNE = {
  /** Доля подъёма руки, которую берёт на себя ключица (0 — как в клипе). */
  shoulderShare: 0.7,
  /** Наибольший подъём ключицы, рад. */
  shoulderMax: 0.9,
  /** Как быстро кисть догоняет предплечье (больше — меньше запаздывание). */
  wristFollow: 9,
  /** Наибольшее отставание кисти, рад. */
  wristLagMax: 0.6,
  /** Докрутка кисти вдоль предплечья за взмахом (доля угловой скорости, с). */
  wristTwist: 0.09,
  /** Поворот ладоней вниз при печати, рад (знак — для правой руки; левая зеркально). */
  typingPronate: -1.35,
  /** Махание: ладонь к зрителю — поворот кисти вдоль предплечья у машущей руки, рад. */
  wavePalm: 1.4,
  /** Наклон при движении: рад на 1000 px/с, и наибольший. */
  leanPerK: 0.16, leanMax: 0.3,
};

export class BodyMotion {
  private arms: Arm[] = [];
  private typingW = 0;
  private waveW = 0;
  private gesture: string | null = null;
  private spinT = -1;
  private spinDur = 0.95;
  private vel = new THREE.Vector2();
  private velTarget = new THREE.Vector2();
  private lean = new THREE.Vector2();
  private _v = new THREE.Vector3(); private _w = new THREE.Vector3(); private _q = new THREE.Quaternion();
  private _q2 = new THREE.Quaternion(); private _q3 = new THREE.Quaternion(); private _id = new THREE.Quaternion();
  private _p = new THREE.Vector3(); private _axis = new THREE.Vector3();
  private lowerPrev = new Map<THREE.Bone, THREE.Quaternion>();

  constructor(private readonly root: THREE.Object3D) {
    const by: Record<string, THREE.Bone> = {};
    root.traverse((o) => { if ((o as THREE.Bone).isBone) by[o.name] = o as THREE.Bone; });
    root.updateMatrixWorld(true);
    for (const [p, side] of [['left', 1], ['right', -1]] as const) {
      const shoulder = by[`${p}Shoulder`], upper = by[`${p}UpperArm`], lower = by[`${p}LowerArm`], hand = by[`${p}Hand`];
      if (!shoulder || !upper || !lower || !hand) continue;
      this.arms.push({ shoulder, upper, lower, hand, upperRest: upper.quaternion.clone(), restDirY: this.armDirY(upper, lower), handPrev: null, side });
    }
  }

  /** Кости, которые здесь правятся: движок возвращает их к клипу после кадра. */
  bones(): THREE.Bone[] { return this.arms.flatMap((a) => [a.shoulder, a.upper, a.hand]); }

  /** Скорость окна персонажа, px/с (x вправо, y вниз). */
  setMotion(vx: number, vy: number): void { this.velTarget.set(vx, vy); }
  spin(): void { this.spinT = 0; }
  /** Текущая реакция (wave, success…) — для поправок, которые нужны только ей. */
  setGesture(g: string | null): void { this.gesture = g; }
  spinning(): boolean { return this.spinT >= 0; }

  /** Вертикальная доля направления плеча → локтя в мире (−1 вниз … 1 вверх). */
  private armDirY(upper: THREE.Bone, lower: THREE.Bone): number {
    upper.getWorldPosition(this._v); lower.getWorldPosition(this._w);
    return this._w.sub(this._v).normalize().y;
  }

  update(dt: number, state: CharacterState, typing = state === 'working'): void {
    const T = BODY_TUNE;
    this.root.updateMatrixWorld(true);
    this.typingW += ((typing ? 1 : 0) - this.typingW) * (1 - Math.exp(-dt * 5));
    this.waveW += ((this.gesture === 'wave' ? 1 : 0) - this.waveW) * (1 - Math.exp(-dt * 8));
    for (const a of this.arms) this.arm(a, dt, T);
    this.body(dt, T);
  }

  private arm(a: Arm, dt: number, T: typeof BODY_TUNE): void {
    // 1) Ключица за рукой: насколько локоть выше, чем в покое (0…1), — такая доля поворота руки уходит в ключицу.
    const raise = THREE.MathUtils.clamp((this.armDirY(a.upper, a.lower) - a.restDirY) / 1.4, 0, 1);
    if (raise > 0.02) {
      const restDir = this._v.copy(a.lower.position).applyQuaternion(a.upperRest).normalize();
      const curDir = this._w.copy(a.lower.position).applyQuaternion(a.upper.quaternion).normalize();
      this._q.setFromUnitVectors(restDir, curDir);
      const share = Math.min(T.shoulderShare * raise, T.shoulderMax / Math.max(1e-3, 2 * Math.acos(Math.min(1, Math.abs(this._q.w)))));
      this._q2.copy(this._id).slerp(this._q, share);
      a.shoulder.quaternion.multiply(this._q2);
      // рука смотрит туда же, что и в клипе: ключица повернулась — плечевая кость обратно на столько же
      a.upper.quaternion.premultiply(this._q2.invert());
      a.shoulder.updateMatrixWorld(true);
    }

    // 3) Печать: ладонями вниз — поворот кисти вдоль предплечья.
    if (this.typingW > 0.01) {
      this._axis.copy(a.hand.position).normalize(); // ось кости кисти в осях предплечья ~ вдоль Y кисти
      this._q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), T.typingPronate * -a.side * this.typingW);
      a.hand.quaternion.multiply(this._q);
    }

    // Махание (машет правая рука): ладонь развёрнута к зрителю, как машут люди.
    if (this.waveW > 0.01 && a.side === -1) {
      a.hand.quaternion.multiply(this._q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), T.wavePalm * this.waveW));
    }

    // 2) Взмах запястьем: кисть догоняет предплечье с запаздыванием и докручивается по угловой скорости предплечья.
    a.lower.updateMatrixWorld(true);
    const lowerW = a.lower.getWorldQuaternion(this._q3);
    const prevLower = this.lowerPrev.get(a.lower);
    let twist = 0;
    if (prevLower && dt > 0) {
      const d = this._q.copy(prevLower).invert().multiply(lowerW);
      const ang = 2 * Math.acos(Math.min(1, Math.abs(d.w)));
      twist = THREE.MathUtils.clamp(ang / dt * T.wristTwist, 0, 0.5) * Math.sign(d.x + d.z || 1);
    }
    this.lowerPrev.set(a.lower, lowerW.clone());
    if (twist) a.hand.quaternion.multiply(this._q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), twist * -a.side));
    a.hand.updateMatrixWorld(true);
    const target = a.hand.getWorldQuaternion(new THREE.Quaternion());
    if (!a.handPrev) a.handPrev = target.clone();
    a.handPrev.slerp(target, 1 - Math.exp(-dt * T.wristFollow));
    // не дальше wristLagMax от того, что в клипе
    const lag = 2 * Math.acos(Math.min(1, Math.abs(a.handPrev.dot(target))));
    if (lag > T.wristLagMax) a.handPrev.slerp(target, 1 - T.wristLagMax / lag);
    const parentW = a.lower.getWorldQuaternion(this._q2);
    a.hand.quaternion.copy(parentW.invert().multiply(a.handPrev));
  }

  private body(dt: number, T: typeof BODY_TUNE): void {
    // 5) Наклон по ходу движения: вправо — верх клонится вправо, вниз — вперёд.
    this.vel.lerp(this.velTarget, 1 - Math.exp(-dt * 8));
    this.velTarget.multiplyScalar(Math.exp(-dt * 4)); // окно остановилось — скорость гаснет сама
    const lx = THREE.MathUtils.clamp(this.vel.x / 1000 * T.leanPerK, -T.leanMax, T.leanMax);
    const ly = THREE.MathUtils.clamp(this.vel.y / 1000 * T.leanPerK, -T.leanMax, T.leanMax);
    this.lean.lerp(new THREE.Vector2(lx, ly), 1 - Math.exp(-dt * 6));
    // 4) «Вжух»: оборот вокруг себя, плавный разгон и торможение, подскок.
    let spinY = 0, hop = 0;
    if (this.spinT >= 0) {
      this.spinT += dt;
      const t = Math.min(1, this.spinT / this.spinDur);
      const e = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
      spinY = e * Math.PI * 2;
      hop = Math.sin(Math.PI * t) * 0.06;
      if (t >= 1) this.spinT = -1;
    }
    this.root.rotation.set(this.lean.y, spinY, -this.lean.x);
    this.root.position.y = hop;
  }
}
