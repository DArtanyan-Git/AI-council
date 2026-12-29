import { createHall } from "./scene.js";
import { hasCast, loadCast, GENIES, glowOf, stills } from "./genies.js";
import { SHAPES, COLORS, NAMES, MODELS, TOPIC, ASK, R1, R2, VERDICT, PAST } from "./data.js";

const calm = matchMedia("(prefers-reduced-motion: reduce)").matches, touch = matchMedia("(hover: none)").matches;
const $ = (sel, root = document) => root.querySelector(sel), $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const sleep = (ms) => new Promise((r) => setTimeout(r, calm ? 0 : ms));
const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const PULL = { propose: 0.38, disagree: 0.05, partial: 0.8, agree: 0.97, "": 0.3 };
const SAY = { idle: "слушает", reading: "читает", thinking: "думает", speaking: "отвечает", done: "ответ готов", pass: "добавить нечего", quota: "лимит ещё 42 мин", handoff: "передаёт слово:" };
const TOOL = { web: "ищет:", peers: "читает", code: "пишет", file: "читает" };
const STANCE = { propose: "есть предложение", disagree: "возражает", partial: "за, но есть риск", agree: "за" };
// The mark, the seal of a verdict and the contour in the table are one shape: a circle of equal arcs.
const arcs = (n, r, c, gap, stroke) => Array.from({ length: n }, (_, k) => { const at = (d) => `${(c + Math.sin(d) * r).toFixed(2)} ${(c - Math.cos(d) * r).toFixed(2)}`, w = Math.PI * 2 / n, m = (k - (n - 1) / 2) * w, a = m - w / 2 + gap, z = m + w / 2 - gap; return n < 2 ? `<circle cx="${c}" cy="${c}" r="${r}" style="stroke:${stroke(k)}"/>` : `<path d="M${at(a)}A${r} ${r} 0 ${z - a > Math.PI ? 1 : 0} 1 ${at(z)}" style="stroke:${stroke(k)}"/>`; }).join("");
const LOGO = `<svg viewBox="0 0 32 32" fill="none" stroke-width="4.5" stroke-linecap="round">${arcs(3, 11.5, 16, 0.3, (k) => (k === 1 ? "var(--main)" : "var(--ink)"))}</svg>`;
const seal = () => `<div class="stamp" aria-hidden="true"><svg viewBox="0 0 120 120">${arcs(seats.length, 50, 60, 0.05, (k) => seats[k].color).replace(/<path /g, '<path class="arc" ')}<path d="M40 61l14 14 27-30"/></svg></div>`;

const newSeat = (k, name) => ({ id: "s" + k, k, name, model: MODELS[k], shape: SHAPES[k], hero: hasCast ? GENIES[k] : "", color: hasCast ? glowOf(GENIES[k]) : COLORS[k] });
let seats = [0, 1, 2].map((k) => newSeat(k, NAMES[k]));
const fresh = () => ({ status: "idle", detail: "", tool: "", verdict: "", pull: PULL[""], progress: 0, placed: false });
const state = { step: "idle", round: 0, handoff: null, seats: {} };
let hall, run = 0, follow = true;
const nm = (k) => `<b class="ref" data-name="s${k}">${esc(seats.find((s) => s.k === k)?.name || NAMES[k])}</b>`;
const rich = (s) => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\{(\d)\}/g, (_, k) => nm(+k));
const plain = (s) => s.replace(/\{(\d)\}/g, (_, k) => seats.find((x) => x.k === +k)?.name || NAMES[k]);
const seatOf = (id) => seats.find((s) => s.id === id);

function say(st) {
  if (st.status === "done" && st.verdict) return STANCE[st.verdict];
  return (st.status === "reading" ? TOOL[st.tool] : SAY[st.status]) + (st.detail ? " " + st.detail : "");
}
function paint() {
  document.body.dataset.step = state.step; hall.update(state);
  for (const s of seats) for (const el of $$(`[data-seat="${s.id}"]:is(.plate,.chip,.reply.live)`)) {
    const st = state.seats[s.id]; el.dataset.status = st.status; el.dataset.verdict = st.status === "done" ? st.verdict : ""; const line = $(".says", el); if (line) line.textContent = say(st);
  }
}
const seat = (id, patch) => { if (state.seats[id]) { Object.assign(state.seats[id], patch); paint(); } };

// ── messages ──
const face = (s) => `<img class="face" alt="" src="${s.img}">`;
function card(s, r, live) {
  const el = document.createElement("article"); el.className = "reply" + (live ? " live" : ""); el.dataset.seat = s.id; el.dataset.verdict = live ? "" : r.verdict;
  el.innerHTML = `<header>${face(s)}<div><b data-name="${s.id}">${esc(s.name)}</b><small>${esc(s.model)}</small></div><button class="ghost copy">Копировать</button></header>
    ${live ? `<p class="says"></p>` : ""}<p class="body">${live ? "" : rich(r.text)}</p>
    <footer ${live ? "hidden" : ""}>${r.tag ? `<strong class="stance">${r.tag}</strong>` : `<strong class="stance">${STANCE[r.verdict][0].toUpperCase() + STANCE[r.verdict].slice(1)}</strong>`}${r.points ? `<ul>${r.points.map((p) => `<li>${p}</li>`).join("")}</ul>` : ""}${r.risk ? `<p class="risk">Риск: ${r.risk}</p>` : ""}</footer>`;
  $(".copy", el).onclick = (e) => copy(e.target, plain(r.text)); return el;
}
async function copy(btn, text) { const was = btn.textContent; try { await navigator.clipboard.writeText(text); btn.textContent = "Скопировано"; } catch { btn.textContent = "Не удалось скопировать"; } setTimeout(() => (btn.textContent = was), 1600); }
function section(cls, nav, html) { const el = document.createElement("section"); el.className = cls; Object.assign(el.dataset, nav); el.innerHTML = html; $(".feed").append(el); rail(); return el; }
const askBlock = (text, topic, note = "") => section("ask", { nav: "ask", title: topic, note: "Вопрос" }, `<p>${esc(text)}</p>${note ? `<small>${note}</small>` : ""}`);
function roundBlock(n, note, lead) {
  const el = section("round", { nav: "round", title: `Раунд ${n}`, note }, `<div class="round-head"><h2>Раунд ${n}</h2><p>${lead}</p><div class="views" role="group" aria-label="Вид ответов"><button data-v="columns">Рядом</button><button data-v="feed">Лентой</button></div></div><div class="replies"></div>`);
  $$("[data-v]", el).forEach((b) => (b.onclick = () => setView(b.dataset.v))); setView(document.body.dataset.view); return el;
}
function verdictBlock(v) {
  const el = section("verdict", { nav: "verdict", title: v.title, note: "Итог" }, `${seal()}
    <div><h2>${v.title}</h2><ol>${v.steps.map((x) => `<li>${x}</li>`).join("")}</ol>${v.risk ? `<p class="risk">Особое мнение. ${rich(v.risk)}</p>` : ""}<div class="acts"><button class="ghost cp">Копировать целиком</button></div></div>`);
  $(".cp", el).onclick = (e) => copy(e.target, [v.title, ...v.steps.map((x, i) => `${i + 1}. ${x}`), v.risk && "Особое мнение. " + plain(v.risk)].filter(Boolean).join("\n")); return el;
}
const tally = (list) => { const n = (v) => list.filter((x) => x === v).length, word = (c, a, b, d) => c + " " + (c % 10 === 1 && c % 100 !== 11 ? a : c % 10 > 1 && c % 10 < 5 && (c % 100 < 10 || c % 100 > 20) ? b : d);
  return [n("propose") && word(n("propose"), "предложение", "предложения", "предложений"), n("agree") && n("agree") + " за", n("partial") && word(n("partial"), "оговорка", "оговорки", "оговорок"), n("disagree") && word(n("disagree"), "возражение", "возражения", "возражений")].filter(Boolean).join(", "); };
function history() {
  $(".feed").innerHTML = "";
  for (const p of PAST) {
    askBlock(p.ask, p.topic);
    p.rounds.forEach(([lead, list], i) => { const el = roundBlock(i + 1, tally(seats.map((s) => list[s.k][0])), lead); seats.forEach((s) => $(".replies", el).append(card(s, { verdict: list[s.k][0], text: list[s.k][1] }))); });
    verdictBlock(p.verdict);
  }
}

// ── round ──
const toEnd = (el) => { if (follow) $(".feed-wrap").scrollTo({ top: el.offsetTop - 12, behavior: calm ? "auto" : "smooth" }); };
async function playRound(n, data, token) {
  Object.assign(state, { step: "run", round: n, handoff: null });
  const lead = n === 1 ? "Каждый отвечает, не видя остальных" : "Каждый видит позиции коллег и отвечает на возражения", box = roundBlock(n, "Идёт сейчас", lead);
  const cards = seats.map((s) => { const c = card(s, data[s.k], true); $(".replies", box).append(c); state.seats[s.id] = { ...state.seats[s.id], status: "idle", detail: "", progress: 0 }; return c; });
  if (n === 1) seats.forEach((s) => (state.seats[s.id] = fresh()));
  setMain("Остановить", stop); paint(); toEnd(n === 1 ? box.previousElementSibling : box);
  if (n === 1) await sleep(500);
  await Promise.all(seats.map(async (s, i) => {
    const r = data[s.k], el = cards[i], dead = () => token !== run; await sleep(i * 380); if (dead()) return;
    seat(s.id, n === 1 ? { status: "reading", tool: r.tool, detail: r.detail } : { status: "reading", tool: "peers", detail: "позиции коллег" }); await sleep(2600 + (i * 700) % 1500); if (dead()) return;
    seat(s.id, { status: "thinking", detail: "", tool: "" }); await sleep(1900 + (i * 900) % 1700); if (dead()) return;
    seat(s.id, { status: "speaking" }); const words = r.text.split(" "), body = $(".body", el);
    for (let k = calm ? words.length : 1; k <= words.length; k++) { if (dead()) return; body.innerHTML = rich(words.slice(0, k).join(" ")); state.seats[s.id].progress = k / words.length; if (k % 4 === 0) hall.update(state); await sleep(75); }
    $("footer", el).hidden = false; el.classList.remove("live"); $(".says", el)?.remove(); el.dataset.verdict = r.verdict;
    seat(s.id, { status: "done", progress: 1, verdict: r.verdict, pull: PULL[r.verdict], placed: n > 1 });
  }));
  if (token !== run) return;
  box.dataset.note = tally(seats.map((s) => data[s.k].verdict)); rail();
  await sleep(500); if (token !== run) return;
  seats.forEach((s) => (state.seats[s.id].placed = true)); state.step = n === 1 ? "split" : "agree"; paint();
  if (n === 1) setMain("Запустить раунд 2", () => playRound(2, R2, ++run)); else setMain("Свести итог", verdict);
}
async function verdict() {
  const token = ++run; setMain("Остановить", stop); state.step = "merge"; seats.forEach((s) => Object.assign(state.seats[s.id], { pull: 1, detail: "", status: "done" })); paint();
  await sleep(1500); if (token !== run) return; state.step = "verdict"; paint(); await sleep(900); if (token !== run) return;
  await hall.deliver(); if (token !== run) return;
  const v = seats.length > 1 ? VERDICT : { ...VERDICT, risk: "" }; toEnd(verdictBlock(v)); setMain("Передать в работу", work);
}
async function work() {
  const token = ++run, s = seats[0]; setMain("Остановить", stop); state.step = "idle"; seats.forEach((x) => (state.seats[x.id] = fresh())); paint();
  for (const f of ["queue.py", "settings.py", "worker.py"]) { seat(s.id, { status: "reading", tool: "code", detail: f }); await sleep(3200); if (token !== run) return; }
  seat(s.id, { status: "done", tool: "", detail: "" }); setMain("Начать заново", again);
}
function stop() { run++; state.step = "idle"; state.handoff = null; seats.forEach((s) => (state.seats[s.id] = fresh())); $$(".reply.live").forEach((el) => { $(".says", el).textContent = "остановлено"; el.classList.remove("live"); }); const box = $$(".round").at(-1); if (box?.dataset.note === "Идёт сейчас") box.dataset.note = "Остановлен"; rail(); paint(); setMain("Начать заново", again); }
async function begin(text, topic, note) {
  const token = ++run; Object.assign(state, { step: "idle", round: 0, handoff: null }); seats.forEach((s) => (state.seats[s.id] = fresh())); paint(); toEnd(askBlock(text, topic, note)); setMain("Остановить", stop);
  await hall.ask(); if (token === run) playRound(1, R1, token);
}
function again() { history(); follow = true; begin(ASK, TOPIC); }
function setMain(label, fn) { const b = $(".main"); b.textContent = label; b.onclick = () => { follow = true; fn(); }; }
function setView(v) { document.body.dataset.view = v; $$("[data-v]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.v === v)); }

// ── timeline: one dot per question, round and verdict ──
let marks = [];
function rail() {
  marks = $$(".feed [data-nav]"); $(".dots").innerHTML = marks.map((m, i) => `<button data-i="${i}" data-kind="${m.dataset.nav}" aria-label="${esc(m.dataset.title)}. ${esc(m.dataset.note)}"></button>`).join("");
  $(".jump").innerHTML = marks.map((m, i) => `<button data-i="${i}" data-kind="${m.dataset.nav}" tabindex="-1"><span>${esc(m.dataset.title)}</span><small>${m.dataset.nav === "ask" ? "" : esc(m.dataset.note)}</small></button>`).join(""); spot();
}
let here = 0;
function spot() { const y = $(".feed-wrap").scrollTop + 90, end = $(".feed-wrap"); here = Math.max(0, marks.findLastIndex((m) => m.offsetTop <= y)); if (end.scrollTop + end.clientHeight >= end.scrollHeight - 4) { const last = marks.findLastIndex((m) => m.offsetTop < end.scrollTop + end.clientHeight - 60); here = Math.max(here, last); } $$(".rail [data-i]").forEach((b) => b.toggleAttribute("aria-current", +b.dataset.i === here)); }
function go(i) { const m = marks[Math.max(0, Math.min(marks.length - 1, i))]; if (!m) return; follow = false; $(".feed-wrap").scrollTo({ top: m.offsetTop - 12, behavior: calm ? "auto" : "smooth" }); m.classList.remove("hit"); void m.offsetWidth; m.classList.add("hit"); }
function wireRail() {
  const r = $(".rail"), jump = $(".jump"); let timer;
  const show = (i) => { clearTimeout(timer); r.classList.add("open"); $$("[data-i]", r).forEach((b) => b.classList.toggle("aim", +b.dataset.i === i)); const item = $(`[data-i="${i}"]`, jump); if (item) jump.scrollTop = item.offsetTop - jump.clientHeight / 2 + item.offsetHeight / 2; };
  const hide = () => { timer = setTimeout(() => { r.classList.remove("open"); $$(".aim", r).forEach((b) => b.classList.remove("aim")); }, 220); };
  $(".dots").addEventListener("pointerover", (e) => e.target.dataset.i && show(+e.target.dataset.i)); $(".dots").addEventListener("focusin", (e) => e.target.dataset.i && show(+e.target.dataset.i));
  jump.addEventListener("pointerover", (e) => { clearTimeout(timer); const b = e.target.closest("[data-i]"); if (b) $$("[data-i]", r).forEach((x) => x.classList.toggle("aim", x.dataset.i === b.dataset.i)); });
  r.addEventListener("pointerleave", hide); r.addEventListener("focusout", (e) => !r.contains(e.relatedTarget) && hide());
  r.addEventListener("click", (e) => { const b = e.target.closest("[data-i]"); if (!b) return; if (touch && b.parentElement === $(".dots") && !r.classList.contains("open")) return show(+b.dataset.i); go(+b.dataset.i); if (touch) hide(); });
  document.addEventListener("pointerdown", (e) => touch && !r.contains(e.target) && hide());
  $(".feed-wrap").addEventListener("scroll", spot, { passive: true }); $(".feed-wrap").addEventListener("wheel", () => (follow = false), { passive: true }); $(".feed-wrap").addEventListener("touchmove", () => (follow = false), { passive: true });
  document.addEventListener("keydown", (e) => { if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) { e.preventDefault(); go(here + (e.key === "ArrowUp" ? -1 : 1)); } });
}

// ── room list: hover over the button to peek, click to pin ──
function wireSide() {
  const b = document.body, burger = $(".burger"), side = $(".side"); let timer;
  const peek = (on, wait = 0) => { clearTimeout(timer); timer = setTimeout(() => b.classList.toggle("side-peek", on && b.classList.contains("side-off")), wait); };
  const pin = (on) => { b.classList.toggle("side-off", !on); b.classList.remove("side-peek"); burger.setAttribute("aria-expanded", on); burger.title = on ? "Свернуть список комнат" : "Закрепить список комнат"; };
  for (const el of [burger, side]) { el.addEventListener("pointerenter", (e) => e.pointerType === "mouse" && peek(true, el === burger ? 90 : 0)); el.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && peek(false, 260)); }
  side.addEventListener("focusin", () => peek(true)); side.addEventListener("focusout", (e) => !side.contains(e.relatedTarget) && peek(false, 100));
  burger.onclick = () => { clearTimeout(timer); if (innerWidth < 760) return b.classList.toggle("side-peek"); pin(b.classList.contains("side-off")); };
  document.addEventListener("pointerdown", (e) => innerWidth < 760 && !side.contains(e.target) && !burger.contains(e.target) && b.classList.remove("side-peek"));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { b.classList.remove("side-peek"); settings(false); } }); pin(innerWidth >= 1100);
}

// ── members: rename, add, remove ──
function rename(id, value) {
  const s = seatOf(id), name = value.trim().replace(/\s+/g, " ").slice(0, 18), taken = seats.some((x) => x.id !== id && x.name.toLowerCase() === name.toLowerCase());
  if (!name || taken) return taken ? "Это имя уже занято" : "Введите имя"; s.name = name; $$(`[data-name="${id}"]`).forEach((el) => (el.textContent = name)); return "";
}
function editPlate(plate) {
  const id = plate.dataset.seat, b = $("[data-name]", plate), input = document.createElement("input"); input.value = seatOf(id).name; input.maxLength = 18; input.setAttribute("aria-label", "Имя участника"); b.hidden = true; b.after(input); input.focus(); input.select(); let done = false;
  const end = (save) => { if (done) return; const err = save ? rename(id, input.value) : ""; if (err) { input.setCustomValidity(err); input.reportValidity(); input.oninput = () => input.setCustomValidity(""); return; } done = true; input.remove(); b.hidden = false; };
  input.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") end(true); if (e.key === "Escape") end(false); }; input.onblur = () => { if (rename(id, input.value)) end(false); else end(true); };
}
function plates() {
  $(".plates").innerHTML = seats.map((s) => `<div class="plate" data-seat="${s.id}"><button title="Переименовать"><b data-name="${s.id}">${esc(s.name)}</b></button><span class="says"></span></div>`).join("");
  $$(".plate button").forEach((b) => (b.onclick = () => b.hidden || $("input", b.parentElement) || editPlate(b.parentElement)));
  $(".strip").innerHTML = seats.map((s) => `<div class="chip" data-seat="${s.id}"><canvas width="128" height="82" style="--c:${s.color}"></canvas><span><b data-name="${s.id}">${esc(s.name)}</b><span class="says"></span></span></div>`).join("");
}
function compose() {
  hall.setSeats(seats); seats.forEach((s) => { s.img = hall.portrait(s.id); if (s.hero) { s.still = new Image(); s.still.src = s.img; } state.seats[s.id] = fresh(); }); plates(); settingsList();
}
function change(fn) { fn(); compose(); again(); }
function settingsList() {
  const twins = new Set(seats.map((s) => s.model)).size < seats.length;
  $(".members").innerHTML = seats.map((s) => `<li data-id="${s.id}">${face(s)}<div><input value="${esc(s.name)}" maxlength="18" aria-label="Имя участника"><select aria-label="Модель">${MODELS.map((m) => `<option ${m === s.model ? "selected" : ""}>${m}</option>`).join("")}</select><small class="err"></small></div><button class="ghost del" ${seats.length < 3 ? "disabled" : ""}>Убрать</button></li>`).join("");
  $(".twins").hidden = !twins; $(".add").disabled = seats.length > 4; $(".add").textContent = seats.length > 4 ? "За столом пятеро, это максимум" : "Добавить участника";
  $$(".members li").forEach((li) => { const s = seatOf(li.dataset.id), input = $("input", li); input.oninput = () => ($(".err", li).textContent = rename(s.id, input.value)); input.onblur = () => { input.value = s.name; $(".err", li).textContent = ""; };
    $("select", li).onchange = (e) => { s.model = e.target.value; settingsList(); }; $(".del", li).onclick = () => change(() => (seats = seats.filter((x) => x !== s))); });
}
function addSeat() { const k = [0, 1, 2, 3, 4].find((i) => !seats.some((s) => s.k === i)), name = NAMES.find((n) => !seats.some((s) => s.name === n)); change(() => { seats = [...seats, newSeat(k, name)].sort((a, b) => a.k - b.k); }); }
function settings(on) { document.body.classList.toggle("tune", on); $(".tuner").inert = !on; if (on) { settingsList(); $(".members input").focus(); } }

const DEMO = {
  "Читает файл": () => seat(seats[0].id, { status: "reading", tool: "file", detail: "server.py" }),
  "Ищет в интернете": () => seat(seats.at(-1).id, { status: "reading", tool: "web", detail: "лимиты Redis" }),
  "Думает": () => seat(seats[1].id, { status: "thinking", detail: "" }),
  "Отвечает": () => { state.round = 1; seat(seats[0].id, { status: "speaking", detail: "", progress: 1 }); },
  "Пишет код": () => seat(seats[1].id, { status: "reading", tool: "code", detail: "queue.py" }),
  "Передаёт слово": () => { const [a, b] = [seats[0], seats.at(-1)]; state.handoff = [a.id, b.id]; seat(a.id, { status: "handoff", detail: b.name }); const t = run; setTimeout(() => { state.handoff = null; if (t === run) seat(a.id, { status: "idle", detail: "" }); }, 2300); },
  "Нечего добавить": () => seat(seats.at(-1).id, { status: "pass", detail: "" }),
  "Лимит исчерпан": () => seat(seats[1].id, { status: "quota", detail: "", left: "42 мин" }),
  "Спор": () => { state.step = "split"; state.round = 2; seats.forEach((s) => Object.assign(state.seats[s.id], { status: "done", placed: true, verdict: R1[s.k].verdict, pull: PULL[R1[s.k].verdict] })); paint(); },
  "За, но есть риск": () => { state.step = "agree"; state.round = 2; seats.forEach((s) => Object.assign(state.seats[s.id], { status: "done", placed: true, verdict: R2[s.k].verdict, pull: PULL[R2[s.k].verdict] })); paint(); },
  "Согласие": () => { state.step = "agree"; state.round = 2; seats.forEach((s) => Object.assign(state.seats[s.id], { status: "done", placed: true, verdict: "agree", pull: PULL.agree })); paint(); },
  "Итог": () => { state.step = "agree"; state.round = 2; seats.forEach((s) => Object.assign(state.seats[s.id], { status: "done", placed: true, verdict: R2[s.k].verdict })); paint(); follow = true; verdict(); },
};

document.body.innerHTML = `
<div class="app">
  <nav class="side" aria-label="Комнаты"><div class="brand"><span class="mark">${LOGO}</span><b>AI Council</b></div>
    <button class="search">Найти в чатах <kbd>Ctrl K</kbd></button><button class="new">Новый совет</button>
    <ul class="rooms"><li><button aria-current="true">Скорость сайта<small>идёт обсуждение</small></button></li><li><button>Вход через телефон<small>итог готов</small></button></li><li><button>Ревью модуля оплаты<small>итог готов</small></button></li><li><button>Почему падает импорт<small>2 раунда</small></button></li></ul>
    <div class="side-foot"><button>Помощь и Доктор</button><button>Настройки</button></div></nav>
  <main>
    <header class="bar"><button class="ghost burger" aria-label="Список комнат"><svg viewBox="0 0 20 20" width="20" height="20"><path d="M3 5.500h14M3 10h14M3 14.500h14" stroke="currentColor" stroke-width="1.800" stroke-linecap="round"/></svg></button><h1>Скорость сайта</h1><button class="ghost theme"></button><button class="ghost tune-open">Настроить совет</button></header>
    <section class="scene" aria-label="Зал совета"><div class="stage" aria-hidden="true"></div><div class="plates"></div><div class="strip"></div><button class="ghost fold" aria-expanded="true">Свернуть зал</button></section>
    <div class="talk"><nav class="rail" aria-label="Перемещение по обсуждению"><div class="dots"></div><div class="jump"></div></nav><div class="feed-wrap" tabindex="0"><div class="feed"></div></div></div>
    <form class="composer"><textarea rows="1" aria-label="Сообщение совету" placeholder="Уточните задачу или позовите @участника"></textarea><button type="button" class="ghost">Файл</button><button type="button" class="ghost mic" aria-pressed="false">Диктовка</button><button class="main" type="button"></button></form>
    <div class="statusline"><button>Профиль: Баланс</button><button>Папка shop-api: только чтение</button><button>Интернет включён</button><span>Контекст 18%</span><span>Из кэша 74%</span><span>$0.04</span></div>
  </main>
  <aside class="tuner" aria-label="Настройка совета" inert><header><h2>Совет</h2><button class="ghost close">Закрыть</button></header>
    <p>Все участники равны: одинаковая задача, одинаковый контекст, одинаковый голос. Имя влияет только на то, как вы к ним обращаетесь.</p><ul class="members"></ul><button class="add"></button><p class="twins" hidden>У двух участников одна модель, их ошибки могут совпадать.</p></aside>
</div>
<details class="demo"><summary>Посмотреть действия</summary><div>${Object.keys(DEMO).map((k) => `<button>${k}</button>`).join("")}<button data-again>Показать раунд с начала</button></div></details>`;

hall = createHall($(".stage"), (id, x) => { const p = $(`.plate[data-seat="${id}"]`); if (p) p.style.transform = `translateX(calc(-50% + ${x.toFixed(1)}px))`; });
// The theme lives in the address, so a link or a reload keeps it.
const query = new URLSearchParams(location.search), root = document.documentElement;
function dress(theme) {
  root.dataset.theme = theme; hall.setTheme(theme); $(".theme").textContent = theme === "dark" ? "Светлая тема" : "Тёмная тема";
  query.set("theme", theme); try { window.history.replaceState(null, "", "?" + query); } catch { /* a page opened from a file may refuse */ }
}
dress(query.get("theme") === "light" ? "light" : "dark"); $(".theme").onclick = () => dress(root.dataset.theme === "dark" ? "light" : "dark");
const fold = (on) => { document.body.dataset.scene = on ? "compact" : "full"; $(".fold").textContent = on ? "Развернуть зал" : "Свернуть зал"; $(".fold").setAttribute("aria-expanded", !on); hall.setCompact(on); };
$(".fold").onclick = () => fold(document.body.dataset.scene !== "compact"); fold(!hall.has3d); if (!hall.has3d) $(".fold").hidden = true;
// Folded hall and weak devices: a flat portrait that still answers to the state.
function stillFace(g, s) {
  const t = calm ? 0 : performance.now() / 1000, st = state.seats[s.id].status, nod = st === "speaking" ? Math.abs(Math.sin(t * 5)) * 4 : Math.sin(t * 1.6 + s.k) * 1.2;
  g.clearRect(0, 0, 128, 82); if (!s.still.complete || !s.still.naturalWidth) return; g.globalAlpha = st === "quota" ? 0.35 : 1; g.drawImage(s.still, 14, -20 - nod, 100, 100); g.globalAlpha = 1;
}
(function faces() { if (document.body.dataset.scene === "compact") $$(".chip canvas").forEach((c) => { const s = seatOf(c.parentElement.dataset.seat), g = c.getContext("2d"); if (s?.still) return stillFace(g, s); const f = hall.faceOf(s?.id); if (f) { g.clearRect(0, 0, 128, 75); g.drawImage(f, 7, 5, 114, 65); } }); setTimeout(() => requestAnimationFrame(faces), 40); })();
document.body.dataset.view = innerWidth < 760 ? "feed" : "columns";
wireSide(); wireRail();
$(".tune-open").onclick = () => settings(!document.body.classList.contains("tune")); $(".tuner .close").onclick = () => settings(false); $(".add").onclick = addSeat;
const box = $(".composer textarea"), mic = $(".mic"), hear = () => hall.setListening(mic.getAttribute("aria-pressed") === "true" ? 2 : document.activeElement === box && box.value ? 1 : 0);
box.oninput = hear; box.onfocus = hear; box.onblur = hear; mic.onclick = () => { mic.setAttribute("aria-pressed", mic.getAttribute("aria-pressed") !== "true"); hear(); };
box.onkeydown = (e) => { if (e.key !== "Enter" || e.shiftKey) return; e.preventDefault(); const text = box.value.trim(); if (!text) return; box.value = ""; hear(); follow = true; begin(text, text.length > 46 ? text.slice(0, 44).trimEnd() + "…" : text, "Прототип: ответы ниже записаны заранее"); };
$$(".demo button").forEach((b) => (b.onclick = () => { if (b.dataset.again !== undefined) return again(); if (state.step === "run") stop(); run++; Object.assign(state, { step: "idle", round: 0, handoff: null }); seats.forEach((s) => (state.seats[s.id] = fresh())); DEMO[b.textContent](); setMain("Начать заново", again); }));
window.council = { hall, state };
// The feed does not wait for the models: until they are unpacked the page shows the talk, the names and a ready button.
document.body.dataset.wait = ""; seats.forEach((s) => { s.img = stills[s.hero] || ""; state.seats[s.id] = fresh(); }); plates(); if (!hasCast || seats.every((s) => s.img)) history(); $(".feed-wrap").scrollTop = 1e6; setMain("Начать заново", again);
Promise.all([document.fonts.ready, hall.has3d && loadCast().catch((e) => console.error("персонажи не загрузились, сядут запасные фигуры:", e))]).then(() => { compose(); hall.start(); again(); $(".feed-wrap").scrollTop = 1e6; delete document.body.dataset.wait; window.council.ready = true; });
