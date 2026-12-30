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
  ConfirmCards: () => ConfirmCards
});
module.exports = __toCommonJS(stdin_exports);
var import_electron = require("electron");
const W = 420;
const MIN_REACTION_MS = 450;
class ConfirmCards {
  constructor(deps) {
    this.deps = deps;
    import_electron.ipcMain.on("confirm:answer", (e, key, answer) => {
      if (!this.win || this.win.isDestroyed() || e.sender.id !== this.win.webContents.id) return;
      const item = this.queue[0];
      if (!item || key !== item.key || key !== this.shownKey) return;
      if (Date.now() - this.shownAt < MIN_REACTION_MS) return;
      if (item.kind === "confirm") {
        if (answer !== "once" && answer !== "session" && answer !== "deny") return;
        if (answer === "session" && !item.req.allowSession) return;
        this.deps.onConfirmAnswer(item.req.token, answer);
      } else if (item.kind === "permit") {
        if (answer !== "allow" && answer !== "deny") return;
        this.deps.onPermitAnswer(item.key, answer === "allow");
      } else if (item.kind === "offer") {
        if (typeof answer !== "string") return;
        this.deps.onOfferAnswer?.(item.key, answer, false);
      } else {
        if (answer !== "yes" && answer !== "no") return;
        this.deps.onAskAnswer(item.key, answer);
      }
      this.remove(item.key);
    });
    import_electron.ipcMain.on("confirm:size", (e, h) => {
      if (!this.win || this.win.isDestroyed() || e.sender.id !== this.win.webContents.id) return;
      if (typeof h === "number" && Number.isFinite(h)) {
        const n = Math.max(120, Math.min(520, Math.round(h) + 4));
        if (n !== this.height) {
          this.height = n;
          this.place();
        }
      }
    });
  }
  deps;
  queue = [];
  win = null;
  height = 220;
  shownKey = null;
  shownAt = 0;
  ready = false;
  /** Сейчас на экране (для тестов и панели). */
  current() {
    return this.queue[0] ?? null;
  }
  size() {
    return this.queue.length;
  }
  /** Карточка ждёт ответа или её окно видно: ввод зрителя «Экрана ПК» в это время отбрасывается (иначе он нажал бы «Разрешить» сам). */
  blocking() {
    return this.queue.length > 0 || !!this.win && !this.win.isDestroyed() && this.win.isVisible();
  }
  push(item) {
    if (this.queue.some((x) => x.key === item.key)) return;
    this.queue.push(item);
    this.render();
    try {
      this.deps.onPushed?.(item);
    } catch {
    }
  }
  /** Все карточки в очереди (для пульта: телефон открылся и хочет увидеть, что ждёт ответа). */
  all() {
    return [...this.queue];
  }
  /**
   * Ответ с телефона: тот же путь, что и клик на ПК (те же обработчики, смотритель получает тот же ответ). Правила те же: допустимые ответы
   * по виду карточки, «на сеанс» — только если карточка это разрешает. Номер неизвестен (уже отвечена на ПК, срок вышел) — false.
   */
  answerRemote(key, answer) {
    const item = this.queue.find((x) => x.key === key);
    if (!item) return false;
    if (item.kind === "confirm") {
      if (answer !== "once" && answer !== "session" && answer !== "deny") return false;
      if (answer === "session" && !item.req.allowSession) return false;
      this.deps.onConfirmAnswer(item.req.token, answer);
    } else if (item.kind === "permit") {
      if (answer !== "allow" && answer !== "deny") return false;
      this.deps.onPermitAnswer(item.key, answer === "allow");
    } else if (item.kind === "offer") {
      if (answer !== "once" && answer !== "deny") return false;
      this.deps.onOfferAnswer?.(item.key, answer, true);
    } else {
      if (answer !== "yes" && answer !== "no") return false;
      this.deps.onAskAnswer(item.key, answer);
    }
    this.remove(item.key);
    return true;
  }
  /** Карточку закрыл смотритель (тайм-аут, стоп) или ядро (вопрос снят). */
  remove(key) {
    const was = this.queue[0]?.key;
    const had = this.queue.some((x) => x.key === key);
    this.queue = this.queue.filter((x) => x.key !== key);
    if (had) {
      try {
        this.deps.onGone?.(key);
      } catch {
      }
    }
    if (was === key || this.queue.length === 0) this.render();
    else this.sendShow();
  }
  /** Смотритель перезапущен — его карточки больше недействительны. */
  dropConfirms() {
    this.queue = this.queue.filter((x) => x.kind !== "confirm");
    this.render();
  }
  place() {
    const w = this.win;
    if (!w || w.isDestroyed()) return;
    const o = this.deps.anchor();
    const h = this.height;
    let side = "alone";
    let x, y;
    if (o) {
      const wa = import_electron.screen.getDisplayMatching(o).workArea;
      const left = o.x + Math.round(o.width * 0.2) - W;
      side = left >= wa.x ? "left" : "right";
      x = side === "left" ? left : o.x + Math.round(o.width * 0.8);
      y = o.y + Math.round(o.height * 0.38) - 34;
      x = Math.max(wa.x, Math.min(x, wa.x + wa.width - W));
      y = Math.max(wa.y, Math.min(y, wa.y + wa.height - h));
    } else {
      const wa = import_electron.screen.getPrimaryDisplay().workArea;
      x = wa.x + wa.width - W - 16;
      y = wa.y + wa.height - h - 16;
    }
    w.setBounds({ x, y, width: W, height: h });
    w.webContents.send("confirm:side", side);
  }
  ensure() {
    if (this.win && !this.win.isDestroyed()) return this.win;
    const w = new import_electron.BrowserWindow({
      width: W,
      height: this.height,
      transparent: true,
      frame: false,
      resizable: false,
      skipTaskbar: true,
      show: false,
      alwaysOnTop: true,
      hasShadow: false,
      focusable: true,
      backgroundColor: "#00000000",
      title: "Ywon \u0441\u043F\u0440\u0430\u0448\u0438\u0432\u0430\u0435\u0442",
      webPreferences: { preload: this.deps.preload, contextIsolation: true, sandbox: true, nodeIntegration: false }
    });
    this.win = w;
    this.ready = false;
    w.setAlwaysOnTop(true, "screen-saver");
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
        this.render();
      }
    });
    void w.loadURL("ywon://app/confirm.html");
    w.webContents.once("did-finish-load", () => {
      this.ready = true;
      this.render();
    });
    return w;
  }
  sendShow() {
    const w = this.win;
    if (!w || w.isDestroyed() || !this.ready) return;
    const item = this.queue[0] ?? null;
    if (item && item.key !== this.shownKey) {
      this.shownKey = item.key;
      this.shownAt = Date.now();
    }
    if (!item) this.shownKey = null;
    w.webContents.send("confirm:show", item, Math.max(0, this.queue.length - 1));
  }
  render() {
    if (this.queue.length === 0) {
      if (this.win && !this.win.isDestroyed()) {
        this.sendShow();
        this.win.hide();
      }
      this.shownKey = null;
      return;
    }
    const w = this.ensure();
    if (!this.ready) return;
    this.place();
    this.sendShow();
    if (!w.isVisible()) w.showInactive();
  }
  dispose() {
    this.queue = [];
    if (this.win && !this.win.isDestroyed()) this.win.destroy();
    this.win = null;
  }
}
