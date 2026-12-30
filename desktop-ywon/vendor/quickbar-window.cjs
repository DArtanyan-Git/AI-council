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
  QUICK_ACTIONS: () => QUICK_ACTIONS,
  QuickBar: () => QuickBar
});
module.exports = __toCommonJS(stdin_exports);
var import_electron = require("electron");
var import_placement = require("./placement.cjs");
const QUICK_ACTIONS = ["bubble", "write", "view", "home", "stop", "more"];
class QuickBar {
  constructor(deps) {
    this.deps = deps;
  }
  deps;
  win = null;
  layout = null;
  ear = null;
  tailMid = null;
  hover = false;
  /** Точки уха и середины хвоста от окна персонажа; сбрасываются при смене окна. */
  setAnchors(a) {
    this.ear = a?.ear ?? null;
    this.tailMid = a?.tail ?? null;
    this.place();
  }
  /** Пересчитать: показать, спрятать или передвинуть. */
  place() {
    const o = this.deps.overlay();
    if (!o || !this.deps.wanted()) {
      this.hide();
      return;
    }
    const s = this.deps.settings();
    const l = (0, import_placement.quickBarLayout)({ overlay: o, mode: s.mode, size: s.size, workArea: this.deps.workArea(o), ear: this.ear, tailMid: this.tailMid });
    const w = this.ensure();
    this.layout = l;
    w.setBounds(l.win);
    this.send();
    if (!w.isVisible() && !w.webContents.isLoading()) w.showInactive();
    if (w.isVisible()) w.moveTop();
  }
  hide() {
    if (this.win && !this.win.isDestroyed() && this.win.isVisible()) this.win.hide();
    this.setHover(false);
  }
  /** Состояние кнопок (облачко показано, режим) — страница рисует по нему. */
  send() {
    if (!this.win || this.win.isDestroyed() || !this.layout) return;
    const s = this.deps.settings();
    this.win.webContents.send("quickbar:layout", { ...this.layout, bubbleShow: s.bubbleShow, mode: s.mode, glow: this.deps.glow() });
  }
  bounds() {
    return this.win && !this.win.isDestroyed() && this.win.isVisible() ? this.win.getBounds() : null;
  }
  isFrom(id) {
    return !!this.win && !this.win.isDestroyed() && this.win.webContents.id === id;
  }
  setHover(on) {
    this.hover = on;
    if (!this.win || this.win.isDestroyed()) return;
    if (on) this.win.setIgnoreMouseEvents(false);
    else this.win.setIgnoreMouseEvents(true, { forward: true });
  }
  /** Нажатие из страницы: id кнопки и её середина в координатах окна плашки. */
  press(a, local) {
    if (!this.win || this.win.isDestroyed()) return;
    this.deps.act(a, { x: Math.round(local.x), y: Math.round(local.y) }, this.win);
  }
  destroy() {
    if (this.win && !this.win.isDestroyed()) this.win.destroy();
    this.win = null;
  }
  ensure() {
    if (this.win && !this.win.isDestroyed()) return this.win;
    const w = new import_electron.BrowserWindow({
      width: 200,
      height: 220,
      transparent: true,
      frame: false,
      resizable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      hasShadow: false,
      focusable: false,
      show: false,
      backgroundColor: "#00000000",
      title: "Ywon \u2014 \u0431\u044B\u0441\u0442\u0440\u043E\u0435 \u043C\u0435\u043D\u044E",
      webPreferences: { preload: this.deps.preload, contextIsolation: true, sandbox: true, nodeIntegration: false }
    });
    this.win = w;
    w.setAlwaysOnTop(true, "screen-saver");
    w.setIgnoreMouseEvents(true, { forward: true });
    this.deps.lock(w);
    w.on("closed", () => {
      if (this.win === w) this.win = null;
    });
    w.webContents.on("render-process-gone", () => {
      if (this.win === w) {
        this.win = null;
        w.destroy();
      }
    });
    void w.loadURL("ywon://app/quickbar.html");
    w.webContents.once("did-finish-load", () => {
      this.send();
      if (this.deps.wanted() && this.deps.overlay()) w.showInactive();
    });
    return w;
  }
}
