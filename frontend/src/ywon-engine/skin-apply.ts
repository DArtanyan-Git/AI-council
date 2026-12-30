// Облик (скин) на живой модели three.js. Геометрию и краску считает skin-geometry.ts (та же, что запекает конвейер),
// здесь только перенос результата на сетки и кости. Облик меняется на лету без перезагрузки модели: исходные позиции,
// нормали и материалы запоминаются при первом применении и возвращаются при смене.
import * as THREE from 'three-ywon';
import type { RigTune, SkinRecipe } from './shared-types.ts';
import { bodyColors, buildAccessories, deformBody, type SkinRig } from './skin-geometry.ts';
import { boxOfBones, DOME_TOP_FRAC, fitAccessories, frameOf, FIT_BONES, type FitFrame, type FitGroup } from './rig-fit.ts';

interface Keep { mesh: THREE.SkinnedMesh; pos: Float32Array; nrm: Float32Array | null }

/** Скелет облика из кожи three.js: суставы в порядке skeleton.bones (как skin.joints в GLB). */
export function rigFromSkeleton(sk: THREE.Skeleton): SkinRig {
  const bones = sk.bones, inv = new THREE.Matrix4();
  return {
    names: bones.map((b) => b.name),
    parent: bones.map((b) => { for (let p = b.parent; p; p = p.parent) { const k = bones.indexOf(p as THREE.Bone); if (k >= 0) return k; } return -1; }),
    bind: sk.boneInverses.map((m) => { inv.copy(m).invert(); return [inv.elements[12]!, inv.elements[13]!, inv.elements[14]!] as [number, number, number]; }),
    ibm: sk.boneInverses.map((m) => Array.from(m.elements)),
  };
}

export class SkinApplier {
  private keeps: Keep[] = [];
  private body: THREE.SkinnedMesh | null = null;
  private bodyMat0 = { roughness: 1, metalness: 1 };
  private added: THREE.Mesh[] = [];
  private rig: SkinRig | null = null;
  private current: string | null = null;
  /** Посадка деталей по телу этого персонажа; пусто — детали как в рецепте (основная Ywon). */
  private frames: Partial<Record<FitGroup, FitFrame>> = {};

  /** fit — подстройка посадки деталей (character.json → rig_tune.attachments); null — тело основной Ywon, детали не пересчитываются. */
  constructor(root: THREE.Object3D, fit: RigTune['attachments'] | null = null) {
    root.traverse((o) => {
      const m = o as THREE.SkinnedMesh;
      if (!m.isSkinnedMesh) return;
      const g = m.geometry, n = g.getAttribute('normal');
      this.keeps.push({ mesh: m, pos: Float32Array.from(g.getAttribute('position').array as ArrayLike<number>), nrm: n ? Float32Array.from(n.array as ArrayLike<number>) : null });
      const mat = m.material as THREE.MeshStandardMaterial;
      if (!this.body && mat.name !== 'visor_export' && mat.name !== 'emblem_glow') { this.body = m; this.bodyMat0 = { roughness: mat.roughness, metalness: mat.metalness }; }
      this.rig ??= rigFromSkeleton(m.skeleton);
    });
    if (fit && this.rig) {
      for (const g of Object.keys(FIT_BONES) as FitGroup[]) {
        for (const k of this.keeps) {
          const a = k.mesh.geometry.getAttribute('skinIndex'), w = k.mesh.geometry.getAttribute('skinWeight');
          const box = a && w ? boxOfBones(this.rig.names, k.pos, a.array, w.array, FIT_BONES[g], g === 'head' ? DOME_TOP_FRAC : undefined) : null;
          if (box) { this.frames[g] = frameOf(g, box, fit[g]); break; }
        }
      }
    }
  }

  /** Для проверок: посадка деталей по группам (масштаб и точка привязки тела). */
  fitInfo(): Record<string, { scale: number; anchor: number[] }> {
    return Object.fromEntries(Object.entries(this.frames).map(([g, f]) => [g, { scale: Math.round(f.scale * 1000) / 1000, anchor: f.tgt.p.map((x) => Math.round(x * 1000) / 1000) }]));
  }

  /** Какой облик сейчас надет (id) или null — исходный. */
  get id(): string | null { return this.current; }
  get accessoryCount(): number { return this.added.length; }

  /** Надеть облик; null — вернуть исходный вид. Без нужной кости в модели облик не надевается (исходный вид остаётся), ошибка пишется в консоль. */
  apply(recipe: SkinRecipe | null): void {
    if (!this.rig || (recipe?.id ?? null) === this.current) return;
    this.reset();
    if (!recipe) return;
    try {
      const rig = this.rig;
      for (const k of this.keeps) {
        const g = k.mesh.geometry, pos = g.getAttribute('position'), nrm = g.getAttribute('normal');
        const p = Float32Array.from(k.pos), n = k.nrm ? Float32Array.from(k.nrm) : null;
        const jn = g.getAttribute('skinIndex').array, wt = g.getAttribute('skinWeight').array;
        if (recipe.proportions?.length) {
          deformBody(rig, p, n, jn, wt, recipe.proportions);
          (pos.array as Float32Array).set(p); pos.needsUpdate = true;
          if (n && nrm) { (nrm.array as Float32Array).set(n); nrm.needsUpdate = true; }
          g.computeBoundingSphere(); g.computeBoundingBox();
        }
        if (k.mesh === this.body) {
          const col = bodyColors(rig, p.length / 3, jn, wt, recipe.body);
          const mat = k.mesh.material as THREE.MeshStandardMaterial;
          if (col) { g.setAttribute('color', new THREE.BufferAttribute(col, 3)); mat.vertexColors = true; mat.needsUpdate = true; }
          if (recipe.body.roughness !== undefined) mat.roughness = this.bodyMat0.roughness * recipe.body.roughness;
          if (recipe.body.metalness !== undefined) mat.metalness = this.bodyMat0.metalness * recipe.body.metalness;
        }
      }
      const bones = this.keeps[0]!.mesh.skeleton.bones;
      for (const a of buildAccessories(rig, fitAccessories(recipe.accessories, this.frames))) {
        const geo = new THREE.BufferGeometry();
        geo.setAttribute('position', new THREE.BufferAttribute(a.positions, 3));
        geo.setAttribute('normal', new THREE.BufferAttribute(a.normals, 3));
        geo.setIndex(new THREE.BufferAttribute(a.indices, 1));
        const mat = new THREE.MeshStandardMaterial({ metalness: a.material.metalness, roughness: a.material.roughness, side: THREE.DoubleSide });
        mat.color.setRGB(...a.material.color, THREE.LinearSRGBColorSpace);
        if (a.material.emissive) { mat.emissive.setRGB(...a.material.emissive, THREE.LinearSRGBColorSpace); mat.emissiveIntensity = a.material.emissiveStrength; }
        const mesh = new THREE.Mesh(geo, mat);
        mesh.name = `skin_${a.id}`; mesh.frustumCulled = false; mesh.matrixAutoUpdate = false;
        mesh.matrix.fromArray(rig.ibm[a.joint] as number[]); // из осей модели в оси кости: деталь ходит за костью жёстко
        bones[a.joint]!.add(mesh);
        this.added.push(mesh);
      }
      this.current = recipe.id;
    } catch (e) {
      console.warn(`облик «${recipe.id}» не надет:`, e);
      this.reset();
    }
  }

  private reset(): void {
    for (const k of this.keeps) {
      const g = k.mesh.geometry, pos = g.getAttribute('position'), nrm = g.getAttribute('normal');
      (pos.array as Float32Array).set(k.pos); pos.needsUpdate = true;
      if (k.nrm && nrm) { (nrm.array as Float32Array).set(k.nrm); nrm.needsUpdate = true; }
      g.computeBoundingSphere(); g.computeBoundingBox();
      if (g.getAttribute('color')) g.deleteAttribute('color');
      if (k.mesh === this.body) {
        const mat = k.mesh.material as THREE.MeshStandardMaterial;
        if (mat.vertexColors) { mat.vertexColors = false; mat.needsUpdate = true; }
        mat.roughness = this.bodyMat0.roughness; mat.metalness = this.bodyMat0.metalness;
      }
    }
    for (const m of this.added) { m.removeFromParent(); m.geometry.dispose(); (m.material as THREE.Material).dispose(); }
    this.added = []; this.current = null;
  }
}
