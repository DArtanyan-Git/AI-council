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
  QUICKBAR_BUTTONS: () => QUICKBAR_BUTTONS,
  REACTOR_PX: () => REACTOR_PX,
  bleed: () => bleed,
  clampInto: () => clampInto,
  computePlacement: () => computePlacement,
  cornerRect: () => cornerRect,
  dockedRect: () => dockedRect,
  overlaySize: () => overlaySize,
  quickBarLayout: () => quickBarLayout
});
module.exports = __toCommonJS(stdin_exports);
const SIZE_PX = { small: 170, medium: 260, large: 380 };
const MARGIN = 4;
function bleed(size, mode) {
  if (mode === "reactor") return { x: 0, top: 0, bottom: 0 };
  return { x: Math.round(size.width * 0.115), top: Math.round(size.height * 0.07), bottom: Math.round(size.height * 0.05) };
}
const grow = (a, b) => ({ x: a.x - b.x, y: a.y - b.top, width: a.width + 2 * b.x, height: a.height + b.top + b.bottom });
const REACTOR_PX = { small: 90, medium: 130, large: 180 };
function overlaySize(size, mode = "character") {
  if (mode === "reactor") return { width: REACTOR_PX[size], height: REACTOR_PX[size] };
  const px = SIZE_PX[size];
  return { width: Math.round(px * 1), height: Math.round(px * 1.3) };
}
function clampInto(r, area) {
  const width = Math.min(r.width, area.width), height = Math.min(r.height, area.height);
  return {
    width,
    height,
    x: Math.round(Math.min(Math.max(r.x, area.x), area.x + area.width - width)),
    y: Math.round(Math.min(Math.max(r.y, area.y), area.y + area.height - height))
  };
}
function cornerRect(corner, size, wa) {
  const right = wa.x + wa.width - size.width - MARGIN, left = wa.x + MARGIN;
  const bottom = wa.y + wa.height - size.height, top = wa.y + MARGIN;
  const x = corner.endsWith("right") ? right : left;
  const y = corner.startsWith("bottom") ? bottom : top;
  return { x, y, ...size };
}
function computePlacement(i) {
  const size = overlaySize(i.settings.size, i.settings.mode);
  const { placement } = i.settings;
  const area = grow(i.workArea, bleed(size, i.settings.mode ?? "character"));
  if (placement === "free" && i.settings.freePos) {
    return { ...clampInto({ ...i.settings.freePos, ...size }, area), effective: "free" };
  }
  if (placement === "docked" && i.panel) {
    return { ...dockedRect(i.panel, size, i.workArea, i.sit), effective: "docked" };
  }
  return { ...clampInto(cornerRect(i.settings.corner, size, area), area), effective: "corner" };
}
const fits = (r, a) => r.x >= a.x && r.y >= a.y && r.x + r.width <= a.x + a.width && r.y + r.height <= a.y + a.height;
function dockedRect(p, size, wa, sit = 0.82) {
  const candidates = [
    { x: p.x + p.width - size.width - 32, y: p.y - Math.round(size.height * sit), ...size },
    { x: p.x + p.width - Math.round(size.width * 0.18), y: p.y + 24, ...size },
    { x: p.x - Math.round(size.width * 0.82), y: p.y + 24, ...size }
  ];
  const ok = candidates.find((r) => fits(r, wa));
  if (ok) return ok;
  return clampInto({ x: p.x + p.width - size.width - 24, y: p.y + p.height - size.height - 24, ...size }, wa);
}
const QUICKBAR_BUTTONS = 5;
const QB_BTN = { small: 24, medium: 28, large: 30 };
const QB_TOGGLE = { small: 18, medium: 20, large: 22 };
const QB_PAD = 4, QB_GAP = 2, QB_TIP_H = 36, QB_SIDE = 56, QB_SPACE = 6;
function quickBarLayout(i) {
  const btn = QB_BTN[i.size], tg = QB_TOGGLE[i.size], o = i.overlay, wa = i.workArea;
  const thick = btn + 2 * QB_PAD;
  const len = QUICKBAR_BUTTONS * btn + (QUICKBAR_BUTTONS - 1) * QB_GAP + 2 * QB_PAD;
  const dir = o.x + o.width / 2 > wa.x + wa.width / 2 ? "left" : "right";
  let cx, cy;
  if (i.mode === "reactor") {
    cx = o.x + o.width * 0.82;
    cy = o.y + o.height * 0.82;
  } else {
    const tailX = i.tailMid ? i.tailMid.x : o.width * 0.46;
    const off = Math.max(26, (i.ear ? i.ear.x : o.width * 0.6) + 14 - tailX);
    cx = o.x + tailX + (dir === "left" ? -off : off);
    cy = o.y + (i.tailMid ? i.tailMid.y : o.height * 0.78);
  }
  const tip = cy + thick / 2 + QB_TIP_H <= wa.y + wa.height ? "bottom" : "top";
  const width = tg + QB_SPACE + len + QB_SIDE, height = thick + QB_TIP_H;
  const rowY = tip === "bottom" ? 0 : QB_TIP_H;
  const toggle = { x: dir === "left" ? width - tg : 0, y: rowY + (thick - tg) / 2, width: tg, height: tg };
  const bar = { x: dir === "left" ? width - tg - QB_SPACE - len : tg + QB_SPACE, y: rowY, width: len, height: thick };
  const win = clampInto({ x: Math.round(cx - tg / 2 - toggle.x), y: Math.round(cy - thick / 2 - rowY), width, height }, wa);
  return { win, toggle, bar, dir, tip, btn };
}
