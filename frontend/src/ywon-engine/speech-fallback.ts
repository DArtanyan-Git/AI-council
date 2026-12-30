// Рот у модели без лица-экрана и без морфов (мужской Ignis: закрытый шлем, один меш, ни blendShape, ни кости челюсти).
// Что есть у такой модели нечем двигать, поэтому запасной вариант из двух частей, обе от одной «открытости рта» 0…1:
//  1) светящаяся полоса-решётка на передней панели шлема: яркость и высота растут с громкостью речи (как у голосового динамика);
//  2) микро-кивок кости головы вперёд-вниз на доли градуса в такт слогам (вместо челюсти).
// Открытость берётся оттуда же, откуда у Ywon форма рта: дорожка речи, живая форма по спектру, громкость; без звука — ровный слоговой пульс.
import * as THREE from 'three-ywon';
import type { RigTune } from './shared-types.ts';

/** Насколько открыт рот при каждой форме (те же имена, что у атласа лица Ywon). */
export const VISEME_OPEN: Record<string, number> = { closed: 0, smile: 0, neutral: 0, MBP: 0.12, U: 0.3, I: 0.35, E: 0.6, O: 0.75, A: 1 };
export const openOf = (viseme: string | null | undefined): number => VISEME_OPEN[viseme ?? ''] ?? 0.4;

/** Плавное приближение: открывается быстро, закрывается медленнее — как у речи. */
export function followOpen(cur: number, target: number, dt: number): number {
  const rate = target > cur ? 28 : 14;
  return cur + (target - cur) * (1 - Math.exp(-rate * dt));
}

type MouthTune = NonNullable<RigTune['mouth']>;
export const MOUTH_DEFAULT = { color: '#FF7A2F', nod: 0.05, base: 0.25, peak: 3 };

export class SpeechFallback {
  private open = 0;
  private mat: THREE.MeshStandardMaterial;
  private mesh: THREE.Mesh;
  private base = new THREE.Matrix4(); private sc = new THREE.Matrix4();
  private q = new THREE.Quaternion(); private axis = new THREE.Vector3(1, 0, 0);

  private constructor(private readonly head: THREE.Bone, private readonly tune: MouthTune, ibm: THREE.Matrix4, color: string) {
    const [sx, sy, sz] = tune.size;
    this.mat = new THREE.MeshStandardMaterial({ color: 0x120a06, metalness: 0.2, roughness: 0.5, side: THREE.DoubleSide });
    this.mat.emissive.set(color); this.mat.emissiveIntensity = MOUTH_DEFAULT.base;
    this.mesh = new THREE.Mesh(new THREE.BoxGeometry(sx, sy, sz), this.mat);
    this.mesh.name = 'speech_glow'; this.mesh.frustumCulled = false; this.mesh.matrixAutoUpdate = false;
    // деталь задана в осях модели (центр tune.at): в оси кости головы её переводит матрица привязки
    this.base.copy(ibm).multiply(new THREE.Matrix4().makeTranslation(...tune.at));
    this.mesh.matrix.copy(this.base);
    head.add(this.mesh);
  }

  /** Собрать запасной рот; null — у модели нет кости головы или настроек рта. */
  static create(root: THREE.Object3D, tune: MouthTune | undefined, glow: string | null): SpeechFallback | null {
    if (!tune) return null;
    let head: THREE.Bone | null = null, ibm: THREE.Matrix4 | null = null;
    root.traverse((o) => {
      const m = o as THREE.SkinnedMesh;
      if (!m.isSkinnedMesh || ibm) return;
      const i = m.skeleton.bones.findIndex((b) => b.name === 'head');
      if (i >= 0) { head = m.skeleton.bones[i]!; ibm = m.skeleton.boneInverses[i]!.clone(); }
    });
    return head && ibm ? new SpeechFallback(head, tune, ibm, tune.color ?? glow ?? MOUTH_DEFAULT.color) : null;
  }

  /** Цвет свечения полосы (при смене цвета свечения персонажа). */
  setColor(hex: string): void { this.mat.emissive.set(hex); }
  /** Для проверок: текущая открытость и яркость полосы. */
  state(): { open: number; glow: number; nodRad: number } { return { open: Math.round(this.open * 1000) / 1000, glow: Math.round(this.mat.emissiveIntensity * 100) / 100, nodRad: Math.round(this.open * (this.tune.nod ?? MOUTH_DEFAULT.nod) * 1000) / 1000 }; }

  /** Каждый кадр после клипов и взгляда: target — открытость рта сейчас (0 — молчит). Кивок кладётся на кость головы поверх клипа. */
  update(dt: number, target: number): void {
    this.open = followOpen(this.open, target, dt);
    this.mat.emissiveIntensity = MOUTH_DEFAULT.base + (MOUTH_DEFAULT.peak - MOUTH_DEFAULT.base) * this.open;
    // полоса «раскрывается» по высоте: узкая щель в тишине, в полную высоту на широкой гласной
    this.mesh.matrix.copy(this.base).multiply(this.sc.makeScale(1, 0.35 + 0.65 * this.open, 1));
    if (this.open > 0.002) this.head.quaternion.multiply(this.q.setFromAxisAngle(this.axis, this.open * (this.tune.nod ?? MOUTH_DEFAULT.nod)));
  }

  dispose(): void { this.mesh.removeFromParent(); this.mesh.geometry.dispose(); this.mat.dispose(); }
}
