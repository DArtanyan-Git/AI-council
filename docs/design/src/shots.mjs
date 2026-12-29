// Screenshots and frame rate of the built prototype in a real headless Chrome on the real GPU. Usage: node shots.mjs [name filter] [--out dir]
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync, rmSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url)), args = process.argv.slice(2), oi = args.indexOf("--out"), out = resolve(oi < 0 ? join(here, "../shots") : args.splice(oi, 2)[1]), filter = new RegExp(args[0] || ".");
const page = (f) => pathToFileURL(join(here, "..", f)).href, NEW = "concept-b3-council-chamber-genies.html", OLD = "concept-b2-council-chamber-genies.html";
const wide = [1600, 1000], jobs = [], add = (name, o) => jobs.push({ name, file: NEW, size: wide, seats: 5, theme: "dark", act: "", wait: 2600, ...o });
for (const theme of ["dark", "light"]) {
  for (const seats of [3, 5]) { add(`${theme}-${seats}-discussion`, { theme, seats, wait: 6500 }); add(`${theme}-${seats}-risk`, { theme, seats, act: "За, но есть риск" }); add(`${theme}-${seats}-verdict`, { theme, seats, act: "Итог", wait: 6500 }); }
  add(`${theme}-5-agreement`, { theme, act: "Согласие" });
  for (const seats of [2, 4]) add(`${theme}-${seats}-discussion`, { theme, seats, wait: 6500 });
  add(`${theme}-5-dispute`, { theme, act: "Спор" }); add(`${theme}-5-handoff`, { theme, act: "Передаёт слово", wait: 1100 }); add(`${theme}-5-reading`, { theme, size: [1280, 800], wait: 3400 });
  add(`${theme}-5-compact`, { theme, compact: true, wait: 5000 }); add(`${theme}-5-mobile`, { theme, size: [390, 844], wait: 5000 }); add(`${theme}-3-mobile`, { theme, seats: 3, size: [390, 844], act: "За, но есть риск" });
  add(`before-${theme}-5-dispute`, { theme, file: OLD, act: "Спор" });
}
const chrome = [process.env.CHROME, "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome"].find((p) => p && existsSync(p));
const dir = mkdtempSync(join(tmpdir(), "hall-")), soft = process.argv.includes("--software"), todo = jobs.filter((j) => filter.test(j.name)); mkdirSync(out, { recursive: true });
const proc = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${dir}`, "--no-first-run", "--hide-scrollbars", ...(soft ? ["--disable-gpu"] : ["--use-angle=" + (process.platform === "win32" ? "d3d11" : "default"), "--ignore-gpu-blocklist"]), "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
const wsUrl = await new Promise((ok, no) => { let t = ""; proc.stderr.on("data", (d) => { t += d; const m = t.match(/ws:\/\/\S+/); if (m) ok(m[0]); }); setTimeout(() => no(new Error("Chrome did not start")), 20000); });
const ws = new WebSocket(wsUrl); await new Promise((r) => (ws.onopen = r)); let id = 0; const waits = new Map(), notes = [];
ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id) { const [ok, no] = waits.get(m.id); waits.delete(m.id); m.error ? no(new Error(m.error.message)) : ok(m.result); } else if (m.method === "Runtime.exceptionThrown") notes.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text); else if (m.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(m.params.type)) notes.push(m.params.args.map((a) => a.value).join(" ")); };
const send = (method, params = {}, sessionId) => new Promise((ok, no) => { waits.set(++id, [ok, no]); ws.send(JSON.stringify({ id, method, params, sessionId })); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
try {
  const { targetId } = await send("Target.createTarget", { url: "about:blank" }), { sessionId: S } = await send("Target.attachToTarget", { targetId, flatten: true }); await send("Runtime.enable", {}, S); await send("Page.enable", {}, S);
  const run = async (expression) => { const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true }, S); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description); return r.result.value; };
  for (const j of todo) {
    await send("Emulation.setDeviceMetricsOverride", { width: j.size[0], height: j.size[1], deviceScaleFactor: 1, mobile: false }, S);
    await send("Page.navigate", { url: `${page(j.file)}?theme=${j.theme}` }, S);
    await run(`new Promise((ok, no) => { setTimeout(() => no(new Error("the page did not start")), 25000); const t = setInterval(() => { const m = document.querySelector(".main"); if (window.council && m && m.textContent === "Остановить") { clearInterval(t); ok(); } }, 50); })`);
    await run(`(() => { const now = document.querySelectorAll(".plate").length; for (let i = now; i < ${j.seats}; i++) document.querySelector(".add").click(); if (${j.seats} < now) { document.querySelector(".tune-open").click(); document.querySelector(".members li:last-child .del").click(); document.querySelector(".close").click(); } document.querySelector(".demo").style.display = "none"; ${j.compact ? 'document.querySelector(".fold").click();' : ""} })()`);
    if (j.act) await run(`[...document.querySelectorAll(".demo button")].find((b) => b.textContent === ${JSON.stringify(j.act)}).click()`);
    await sleep(j.wait); const { data } = await send("Page.captureScreenshot", { format: "webp", quality: 88 }, S); writeFileSync(join(out, j.name + ".webp"), Buffer.from(data, "base64"));
    const over = await run(`(() => { const b = [...document.querySelectorAll(".plate")].map((p) => p.getBoundingClientRect()).filter((r) => r.width).sort((a, c) => a.left - c.left), w = document.querySelector(".scene").getBoundingClientRect(); return b.some((r, i) => i && r.left < b[i - 1].right) || b.some((r) => r.left < w.left || r.right > w.right); })()`);
    console.log(j.name, over ? "CAPTIONS OVERLAP" : "ok", JSON.stringify(await run("council.hall.stats.fps")), notes.splice(0).join(" | ").slice(0, 300));
  }
} catch (e) { console.error(e.message, notes.join("\n").slice(0, 900)); process.exitCode = 1; } finally { ws.close(); proc.kill(); await sleep(800); try { rmSync(dir, { recursive: true, force: true }); } catch { /* Chrome may still hold the folder, the OS clears it */ } }
