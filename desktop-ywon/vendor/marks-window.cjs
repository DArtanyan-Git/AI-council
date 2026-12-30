var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __export = (target, all) => {
  for (var name in all)
    __defProp(target, name, { get: all[name], enumerable: true });
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);
var stdin_exports = {};
__export(stdin_exports, {
  MarksWindow: () => MarksWindow
});
module.exports = __toCommonJS(stdin_exports);
var import_electron = require("electron");
class MarksWindow {
  constructor(deps) {
    this.deps = deps;
  }
  deps;
  win = null;
  ready = false;
  marks = /* @__PURE__ */ new Map();
  display = null;
  show(m) {
    const [x, y, w, h] = m.rect;
    const dip = typeof import_electron.screen.screenToDipRect === "function" ? import_electron.screen.screenToDipRect(null, { x, y, width: w, height: h }) : { x, y, width: w, height: h };
    const d = import_electron.screen.getDisplayMatching(dip);
    if (this.display && this.display.id !== d.id) this.clear();
    this.display = d;
    const old = this.marks.get(m.id);
    if (old) clearTimeout(old.timer);
    const timer = setTimeout(() => this.remove(m.id), Math.max(1e3, Math.min(31e4, m.durationMs)));
    this.marks.set(m.id, { m, dip, timer });
    while (this.marks.size > 3) {
      const oldest = this.marks.keys().next().value;
      this.remove(oldest);
    }
    if (m.kind !== "highlight") this.pointAt(dip);
    this.render();
  }
  remove(id) {
    const e = this.marks.get(id);
    if (!e) return;
    clearTimeout(e.timer);
    this.marks.delete(id);
    this.render();
  }
  clear() {
    for (const e of this.marks.values()) clearTimeout(e.timer);
    this.marks.clear();
    this.render();
  }
  ids() {
    return [...this.marks.keys()];
  }
  /** Цель указания или шага под этим прямоугольником. Подсветка целого окна не считается: Ywon почти всегда поверх него. */
  under(r) {
    return [...this.marks.values()].some(({ m, dip: t }) => m.kind !== "highlight" && t.x < r.x + r.width && t.x + t.width > r.x && t.y < r.y + r.height && t.y + t.height > r.y);
  }
  bounds() {
    return this.win && !this.win.isDestroyed() && this.win.isVisible() ? this.win.getBounds() : null;
  }
  pointAt(t) {
    const o = this.deps.anchor();
    if (!o) return;
    const dx = t.x + t.width / 2 - (o.x + o.width / 2), dy = t.y + t.height / 2 - (o.y + o.height / 2);
    this.deps.point(Math.abs(dx) >= Math.abs(dy) ? dx < 0 ? "left" : "right" : dy < 0 ? "up" : "down", { dx, dy });
  }
  ensure() {
    if (this.win && !this.win.isDestroyed()) return this.win;
    const w = new import_electron.BrowserWindow({
      transparent: true,
      frame: false,
      resizable: false,
      skipTaskbar: true,
      show: false,
      focusable: false,
      hasShadow: false,
      alwaysOnTop: true,
      backgroundColor: "#00000000",
      title: "Ywon \u043F\u043E\u043A\u0430\u0437\u044B\u0432\u0430\u0435\u0442",
      webPreferences: { preload: this.deps.preload, contextIsolation: true, sandbox: true, nodeIntegration: false }
    });
    this.win = w;
    this.ready = false;
    w.setAlwaysOnTop(true, "status");
    w.setIgnoreMouseEvents(true);
    this.deps.lock(w);
    w.on("closed", () => {
      if (this.win === w) {
        this.win = null;
        this.ready = false;
      }
    });
    w.webContents.on("render-process-gone", () => {
      if (this.win === w) {
        this.win = null;
        w.destroy();
      }
    });
    void w.loadURL("ywon://app/marks.html");
    w.webContents.once("did-finish-load", () => {
      this.ready = true;
      this.render();
    });
    return w;
  }
  render() {
    this.deps.changed?.();
    if (this.marks.size === 0) {
      if (this.win && !this.win.isDestroyed()) {
        this.send();
        this.win.hide();
      }
      this.display = null;
      return;
    }
    const w = this.ensure();
    if (!this.ready || !this.display) return;
    const b = this.display.bounds;
    w.setBounds(b);
    this.send();
    if (!w.isVisible()) w.showInactive();
  }
  send() {
    const w = this.win;
    if (!w || w.isDestroyed() || !this.ready) return;
    const b = this.display?.bounds ?? { x: 0, y: 0 };
    const o = this.deps.anchor();
    const marks = [...this.marks.values()].map(({ m, dip }) => ({
      id: m.id,
      kind: m.kind,
      label: m.label,
      x: Math.round(dip.x - b.x),
      y: Math.round(dip.y - b.y),
      w: Math.round(dip.width),
      h: Math.round(dip.height)
    }));
    const from = o ? { x: Math.round(o.x + o.width * 0.62 - b.x), y: Math.round(o.y + o.height * 0.45 - b.y) } : null;
    w.webContents.send("marks:state", { marks, from, color: this.deps.color() });
  }
  dispose() {
    this.clear();
    if (this.win && !this.win.isDestroyed()) this.win.destroy();
    this.win = null;
  }
}
