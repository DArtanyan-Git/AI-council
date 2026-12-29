// Light copies of the Ywon characters for the council chamber. Reads the Ywon repository, never writes to it.
// Usage: node characters.mjs <path to ywon-widget> [triangles]
// The result goes to characters/ in the repository root and has its own licence: characters/CHARACTERS_LICENSE.md.
import { mkdir, readFile, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { NodeIO } from "@gltf-transform/core";
import { ALL_EXTENSIONS, EXTMeshoptCompression } from "@gltf-transform/extensions";
import { dedup, prune, quantize, reorder, resample, textureCompress, weld } from "@gltf-transform/functions";
import { MeshoptDecoder, MeshoptEncoder, MeshoptSimplifier } from "meshoptimizer";
import sharp from "sharp";

const [source, limit = "12000"] = process.argv.slice(2);
if (!source) { console.error("node characters.mjs <path to ywon-widget> [triangles]"); process.exit(1); }
const out = join(import.meta.dirname, "../../../characters"), SKINS = ["frost", "sunny", "rose"];
await Promise.all([MeshoptDecoder.ready, MeshoptEncoder.ready, MeshoptSimplifier.ready]); await mkdir(out, { recursive: true });
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({ "meshopt.decoder": MeshoptDecoder, "meshopt.encoder": MeshoptEncoder });
const count = (doc) => doc.getRoot().listMeshes().flatMap((m) => m.listPrimitives()).reduce((n, p) => n + p.getIndices().getCount() / 3, 0);

// Simplifies by position, normal and UV together, so armour edges and texture seams survive.
function simplify(prim, target) {
  const f32 = (name) => { const a = prim.getAttribute(name), n = a.getElementSize(), r = new Float32Array(a.getCount() * n), e = []; for (let i = 0; i < a.getCount(); i++) { a.getElement(i, e); r.set(e.slice(0, n), i * n); } return r; };
  const pos = f32("POSITION"), nrm = f32("NORMAL"), uv = f32("TEXCOORD_0"), n = pos.length / 3, attr = new Float32Array(n * 5);
  for (let i = 0; i < n; i++) attr.set([nrm[i * 3], nrm[i * 3 + 1], nrm[i * 3 + 2], uv[i * 2], uv[i * 2 + 1]], i * 5);
  const [index, error] = MeshoptSimplifier.simplifyWithAttributes(new Uint32Array(prim.getIndices().getArray()), pos, 3, attr, 5, [0.4, 0.4, 0.4, 1, 1], null, target * 3, 0.08, []);
  prim.getIndices().setArray(index); return error;
}

for (const id of ["ywon", "ignis"]) {
  const from = join(source, "characters", id, `${id}.glb`), doc = await io.read(from), before = count(doc);
  await doc.transform(weld(), dedup());
  const prims = doc.getRoot().listMeshes().flatMap((m) => m.listPrimitives()), rest = prims.slice(1).reduce((n, p) => n + p.getIndices().getCount() / 3, 0);
  const error = simplify(prims[0], Number(limit) - rest);
  for (const m of doc.getRoot().listMaterials()) {
    m.setExtension("KHR_materials_specular", null).setDoubleSided(false);
    if (m.getName() === "visor_export") m.setEmissiveTexture(null); // the face is drawn live, see hall/genies.js
  }
  await doc.transform(
    resample(), prune({ keepExtras: true, keepAttributes: true }),
    textureCompress({ encoder: sharp, targetFormat: "webp", resize: [1024, 1024], quality: 86 }),
    reorder({ encoder: MeshoptEncoder }), quantize({ pattern: /^(NORMAL|JOINTS_0|WEIGHTS_0)$/ }), // positions stay in model axes: skins need them
  );
  doc.createExtension(EXTMeshoptCompression).setRequired(true).setEncoderOptions({ method: EXTMeshoptCompression.EncoderMethod.QUANTIZE });
  await io.write(join(out, `${id}.glb`), doc);
  const kb = async (p) => Math.round((await stat(p)).size / 1024);
  console.log(`${id}: ${before} -> ${count(doc)} triangles (error ${error.toFixed(4)}), ${await kb(from)} -> ${await kb(join(out, `${id}.glb`))} KB, clips ${doc.getRoot().listAnimations().length}`);
}
const { skins } = JSON.parse(await readFile(join(source, "characters", "skins.json"), "utf8"));
await writeFile(join(out, "skins.json"), JSON.stringify(skins.filter((s) => SKINS.includes(s.id))));
await sharp(join(source, "characters", "ywon", "face", "face_atlas_small.png")).webp({ lossless: true }).toFile(join(out, "face.webp"));
