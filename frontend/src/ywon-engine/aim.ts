// Точное наведение руки на цель (вместо четырёх фиксированных клипов «покажи»).
// Двухзвенная обратная кинематика (плечо → локоть → запястье) с подсказкой положения локтя, разворот кисти
// пальцем на цель и лёгкий подъём ключицы навстречу цели. Результат смешивается с клипом по весу, который плавно
// растёт и спадает: рука не «прыгает» ни на цель, ни обратно.
import * as THREE from 'three-ywon';
import { Smooth, clamp } from './smooth.ts';
import type { Side } from './hand-poses.ts';

/** Длина кисти до кончика указательного, м (рост модели 1,0). Кончик пальца, а не запястье, касается цели. */
const FINGER_LEN = 0.075;
/** Какую долю полной длины руки используем, чтобы не выпрямлять локоть до щелчка. */
const REACH = 0.97;

export interface AimDebug { side: Side; weight: number; reach: number; /** Расстояние от кончика пальца до цели, м. */ err: number; /** Угол между направлением «плечо → кончик» и «плечо → цель», градусы. */ dirErrDeg: number }

export class ArmAim {
  readonly side: Side;
  private sgn: 1 | -1;
  private upper: THREE.Bone; private lower: THREE.Bone; private hand: THREE.Bone;
  private clavicle: THREE.Bone | null;
  weight = new Smooth(0);
  private want = false;
  private target = new THREE.Vector3();
  private lastErr = 0;
  private lastDirErr = 0;
  /** Скорость набора и спада веса, 1/с. */
  omegaIn = 11; omegaOut = 7;
  // рабочие
  private S = new THREE.Vector3(); private E = new THREE.Vector3(); private H = new THREE.Vector3(); private G = new THREE.Vector3();
  private u = new THREE.Vector3(); private pole = new THREE.Vector3(); private perp = new THREE.Vector3();
  private qa = new THREE.Quaternion(); private qb = new THREE.Quaternion(); private qc = new THREE.Quaternion();
  private v1 = new THREE.Vector3(); private v2 = new THREE.Vector3(); private v3 = new THREE.Vector3(); private v4 = new THREE.Vector3();
  private rest = { u: new THREE.Quaternion(), l: new THREE.Quaternion(), h: new THREE.Quaternion() };

  constructor(root: THREE.Object3D, side: Side) {
    const by: Record<string, THREE.Bone> = {};
    root.traverse((o) => { if ((o as THREE.Bone).isBone) by[o.name] = o as THREE.Bone; });
    const u = by[`${side}UpperArm`], l = by[`${side}LowerArm`], h = by[`${side}Hand`];
    if (!u || !l || !h) throw new Error(`нет костей руки: ${side}`);
    this.side = side; this.sgn = side === 'left' ? 1 : -1;
    this.upper = u; this.lower = l; this.hand = h; this.clavicle = by[`${side}Clavicle`] ?? null;
  }

  bones(): THREE.Bone[] { return [this.upper, this.lower, this.hand]; }
  active(): boolean { return this.want || this.weight.x > 0.002; }

  /** Цель в мировых координатах модели; null — отпустить. */
  setTarget(p: THREE.Vector3 | null): void {
    if (p) { this.target.copy(p); this.want = true; } else this.want = false;
  }

  debug(): AimDebug { return { side: this.side, weight: this.weight.x, reach: this.reach(), err: this.lastErr, dirErrDeg: this.lastDirErr }; }
  private reach(): number { this.upper.getWorldPosition(this.S); this.lower.getWorldPosition(this.E); this.hand.getWorldPosition(this.H); return this.S.distanceTo(this.E) + this.E.distanceTo(this.H); }

  update(dt: number): void {
    const w = this.weight.step(this.want ? 1 : 0, this.want ? this.omegaIn : this.omegaOut, dt);
    if (w < 0.002) { if (!this.want) this.weight.set(0); return; }
    const wc = clamp(w, 0, 1);
    this.upper.updateWorldMatrix(true, true);
    this.solve(wc);
    this.liftClavicle(wc);
  }

  private solve(w: number): void {
    const { S, E, H, G, u, pole, perp, qa, qb, qc, v1, v2, v3 } = this;
    this.upper.getWorldPosition(S); this.lower.getWorldPosition(E); this.hand.getWorldPosition(H);
    const a = S.distanceTo(E), b = E.distanceTo(H);
    this.rest.u.copy(this.upper.quaternion); this.rest.l.copy(this.lower.quaternion); this.rest.h.copy(this.hand.quaternion);

    // Цель для запястья: кончик пальца у цели, если она в пределах руки; иначе рука тянется на 97% длины в её сторону.
    const toT = v1.subVectors(this.target, S); const dist = toT.length(); const dirT = toT.clone().divideScalar(Math.max(1e-6, dist));
    const maxReach = (a + b) * REACH;
    const wristDist = Math.min(maxReach, Math.max(Math.abs(a - b) + 0.02, dist - FINGER_LEN));
    G.copy(S).addScaledVector(dirT, wristDist);
    u.copy(dirT);
    // локоть: вниз, в сторону и чуть назад от линии плечо → запястье
    pole.set(this.sgn * 0.35, -0.8, -0.5).normalize();
    perp.copy(pole).addScaledVector(u, -pole.dot(u));
    if (perp.lengthSq() < 1e-6) perp.set(0, 0, -1);
    perp.normalize();
    const d = wristDist;
    const cosA = clamp((a * a + d * d - b * b) / (2 * a * d), -1, 1), sinA = Math.sqrt(1 - cosA * cosA);
    E.copy(S).addScaledVector(u, a * cosA).addScaledVector(perp, a * sinA);

    // плечевая кость: направление «плечо → локоть» как нужно
    this.lower.getWorldPosition(v2);
    const curU = v2.sub(S).normalize(), wantU = v3.subVectors(E, S).normalize();
    this.upper.getWorldQuaternion(qa);
    qb.setFromUnitVectors(curU, wantU); qa.premultiply(qb);
    this.setWorld(this.upper, qa, w, this.rest.u);
    this.upper.updateWorldMatrix(false, true);
    // предплечье: «локоть → запястье»
    this.lower.getWorldPosition(E); this.hand.getWorldPosition(v2);
    const curL = v2.sub(E).normalize(), wantL = v3.subVectors(G, E).normalize();
    this.lower.getWorldQuaternion(qa);
    qb.setFromUnitVectors(curL, wantL); qa.premultiply(qb);
    this.setWorld(this.lower, qa, w, this.rest.l);
    this.lower.updateWorldMatrix(false, true);
    // кисть: пальцы (ось y) на цель, ладонь вниз; если цель почти вертикальна — ладонью к телу
    this.hand.getWorldPosition(H);
    this.hand.getWorldQuaternion(qa);
    const yAxis = v1.set(0, 1, 0).applyQuaternion(qa);
    const wantY = v3.subVectors(this.target, H);
    if (wantY.lengthSq() < 1e-8) wantY.copy(dirT);
    wantY.normalize();
    qb.setFromUnitVectors(yAxis, wantY); qa.premultiply(qb);
    // крен: нормаль ладони (локальная +x левой, −x правой) к полу; у почти вертикальной цели — ладонью к телу
    const palm = v1.set(this.sgn, 0, 0).applyQuaternion(qa);
    const down = this.v4.set(0, -1, 0).addScaledVector(wantY, wantY.y); // проекция «вниз» на плоскость, перпендикулярную пальцам
    if (Math.abs(wantY.y) > 0.92 || down.lengthSq() < 1e-4) down.set(-this.sgn, 0, 0).addScaledVector(wantY, this.sgn * wantY.x);
    down.normalize();
    const pPlane = palm.addScaledVector(wantY, -palm.dot(wantY)).normalize();
    const ang = Math.atan2(v2.crossVectors(pPlane, down).dot(wantY), pPlane.dot(down));
    qc.setFromAxisAngle(wantY, ang); qa.premultiply(qc);
    this.setWorld(this.hand, qa, w, this.rest.h);
    this.hand.updateWorldMatrix(false, true);

    // невязка: где кончик пальца относительно цели (для проверок)
    this.hand.getWorldPosition(H);
    const tip = v1.set(0, FINGER_LEN, 0).applyMatrix4(this.hand.matrixWorld);
    this.lastErr = tip.distanceTo(this.target);
    this.upper.getWorldPosition(S);
    const dTip = tip.sub(S).normalize(), dTar = v2.subVectors(this.target, S).normalize();
    this.lastDirErr = THREE.MathUtils.radToDeg(dTip.angleTo(dTar));
  }

  /** Мировой поворот кости с весом: смесь исходного (клип) и решения. */
  private setWorld(bone: THREE.Bone, worldQ: THREE.Quaternion, w: number, orig: THREE.Quaternion): void {
    const parent = bone.parent;
    if (parent) { parent.getWorldQuaternion(this.qc).invert(); this.qb.copy(this.qc).multiply(worldQ); } else this.qb.copy(worldQ);
    bone.quaternion.copy(orig).slerp(this.qb, w);
  }

  /** Ключица приподнимается, когда цель выше плеча (сильнее — дальше вверх). Кость не из клипа: пишем целиком. */
  private liftClavicle(w: number): void {
    if (!this.clavicle) return;
    const dir = this.v1.subVectors(this.target, this.S).normalize();
    const lift = clamp(Math.asin(clamp(dir.y, -1, 1)), 0, 1.2) * 0.22 * w;
    this.clavicle.quaternion.setFromAxisAngle(this.v2.set(0, 0, 1), this.sgn * lift);
  }
}
