// Откуда движок берёт файлы персонажа. У Ywon всё лежит в одной папке; у своего персонажа (пакет .ywonchar) в папке есть модель
// (с клипами и экраном-лицом внутри GLB) и, может быть, физика. Чего в пакете нет — лицо (атлас), карта состояний, рецепты клипов —
// берётся у Ywon: те же состояния, то же лицо, те же клипы. Чистая функция без three.js: проверяется в юнит-тестах.

import type { RigTune } from './shared-types.ts';

export interface CustomPackageFiles {
  model: string;
  physics?: string | null;
  animationMap?: string | null;
  /** Путь к face_atlas.json внутри папки пакета (рядом лежат картинки атласа). */
  faceAtlas?: string | null;
  clipRecipes?: string | null;
}

export interface CustomAssets { base: string; files: CustomPackageFiles; /** Подстройка под тело персонажа (встроенные модели; у пакета .ywonchar её нет). */ tune?: RigTune }

export interface CharacterUrls {
  model: string;
  physics: string;
  animationMap: string;
  faceAtlas: string;
  /** Папка, в которой лежит `face/` с картинками атласа (у Ywon или у пакета, вместе с атласом). */
  faceBase: string;
  clipRecipes: string;
}

const join = (base: string, file: string): string => `${base.replace(/\/+$/, '')}/${file.replace(/^\/+/, '')}`;

export function resolveCharacterUrls(ywonBase: string, custom?: CustomAssets | null, ywonModel = 'ywon.glb'): CharacterUrls {
  const own = (file: string | null | undefined, fallback: string): string => (custom && file ? join(custom.base, file) : join(ywonBase, fallback));
  const f = custom?.files;
  return {
    model: custom ? join(custom.base, custom.files.model) : join(ywonBase, ywonModel),
    physics: own(f?.physics, 'physics.json'),
    animationMap: own(f?.animationMap, 'animation_map.json'),
    faceAtlas: own(f?.faceAtlas, 'face/face_atlas.json'),
    faceBase: custom && f?.faceAtlas ? custom.base : ywonBase,
    clipRecipes: own(f?.clipRecipes, 'clip_recipes.json'),
  };
}

/** Файлы установленного персонажа по его папке (info.json рядом с моделью, пишет установщик). Нет файла или он негоден — null: окно показывает Ywon. */
export async function fetchCustomAssets(base: string, fetchFn: (url: string) => Promise<{ ok: boolean; json(): Promise<unknown> }> = (u) => fetch(u)): Promise<CustomAssets | null> {
  try {
    const r = await fetchFn(`${base}/info.json`);
    if (!r.ok) return null;
    const f = ((await r.json()) as { files?: Record<string, unknown> } | null)?.files;
    if (!f || typeof f.model !== 'string' || !f.model) return null;
    const s = (v: unknown): string | null => (typeof v === 'string' && v ? v : null);
    return { base, files: { model: f.model, physics: s(f.physics), animationMap: s(f.animationMap), faceAtlas: s(f.faceAtlas), clipRecipes: s(f.clipRecipes) } };
  } catch { return null; }
}
