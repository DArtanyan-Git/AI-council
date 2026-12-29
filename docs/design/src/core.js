// Shared demo logic of the three concepts: one scenario, one state machine. Each concept brings its own scene and CSS.
(() => {
const SEATS = [
  { id: "orion", name: "Орион", role: "Архитектор", model: "Opus", quota: "5 ч: 42%" },
  { id: "vera", name: "Вера", role: "Критик", model: "DeepSeek R1", quota: "бесплатно" },
  { id: "max", name: "Макс", role: "Инженер", model: "Codex", quota: "5 ч: 40%" },
];
const R1 = {
  orion: { read: "storage.py", verdict: "propose", tag: "Предлагает PostgreSQL", text: "Очередь в той же базе, где и данные: задача ставится в одной транзакции с заказом и не теряется при сбое. `SELECT … FOR UPDATE SKIP LOCKED` держит тысячи задач в секунду, у вас их десятки.", points: ["Одна база вместо двух", "Задачи не теряются"] },
  vera: { read: "docker-compose.yml", verdict: "disagree", tag: "Возражает", text: "Долгие задачи держат соединения, а пул у вас всего на 10. Отчёт на 15 минут остановит оформление заказов. Сначала покажите замер, потом выбирайте.", points: ["Пул исчерпается", "Нет замеров нагрузки"], risk: "Отчёты на 15 минут займут пул соединений" },
  max: { read: "worker.py", verdict: "propose", tag: "Предлагает Redis", text: "Redis с готовой библиотекой: повторы, расписание и панель уже есть. Мой опыт: своя очередь поверх SQL через полгода обрастает теми же функциями.", points: ["Готовые повторы и расписание", "Два дня работы"] },
};
const R2 = {
  orion: { verdict: "agree", tag: "Согласен с условием", text: "Принимаю возражение Веры: у очереди будет отдельный пул на 4 соединения, а отчёты уйдут в отдельный процесс.", points: ["Отдельный пул для очереди"] },
  vera: { verdict: "partial", tag: "Согласна, риск остаётся", text: "С отдельным пулом согласна. Риск не снят: если отчётов станет больше 20 в час, вернёмся к Redis.", points: ["Порог: 20 отчётов в час"], risk: "Больше 20 отчётов в час потребуют Redis" },
  max: { verdict: "agree", tag: "Согласен", text: "Беру готовую библиотеку поверх PostgreSQL: повторы и расписание там есть. Второй сервис не нужен.", points: ["Готовая библиотека поверх PostgreSQL"] },
};
const VERDICT = {
  title: "Очередь в PostgreSQL, отдельный пул соединений",
  steps: ["Поставить библиотеку очереди поверх PostgreSQL", "Выделить очереди свой пул на 4 соединения", "Вынести отчёты в отдельный процесс"],
  risk: "Вера: если отчётов станет больше 20 в час, вернуться к Redis.",
};
const PHRASE = { idle: "ждёт", reading: "читает", thinking: "думает", speaking: "отвечает", done: "ответ готов", pass: "добавить нечего", quota: "лимит, вернётся через 42 мин", handoff: "передаёт слово" };
const $ = (sel, root = document) => root.querySelector(sel);
const sleep = (ms) => new Promise((r) => setTimeout(r, calm ? 0 : ms));
const code = (s) => s.replace(/`([^`]+)`/g, "<code>$1</code>");
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;

const state = {
  step: "idle", round: 0, handoff: null, history: [],
  seats: Object.fromEntries(SEATS.map((s) => [s.id, { status: "idle", detail: "", verdict: "", pull: 0.35 }])),
};
let scene, run = 0;

function paint() {
  document.body.dataset.step = state.step;
  for (const s of SEATS) {
    const st = state.seats[s.id];
    const chip = $(`.chip[data-seat=${s.id}]`);
    chip.dataset.status = st.status; chip.dataset.verdict = st.verdict;
    $(".chip-say", chip).textContent = PHRASE[st.status] + (st.detail ? " " + st.detail : "");
  }
  scene.update(state, SEATS);
  $(".mini").innerHTML = scene.mini ? scene.mini(state) : "";
}
const PULL = { propose: 0.3, disagree: 0.05, partial: 0.78, agree: 0.95, "": 0.35 };
function seat(id, patch) { Object.assign(state.seats[id], patch); paint(); }

function card(s, r, round) {
  const el = document.createElement("article");
  el.className = "reply"; el.dataset.seat = s.id; el.dataset.verdict = r.verdict; el.id = `m-${round}-${s.id}`;
  el.innerHTML = `<header><span class="face">${scene.face(s.id)}</span><div><b>${s.name}</b><small>${s.role}, ${s.model}</small></div>
    <button class="ghost copy" title="Скопировать ответ целиком">Копировать</button></header>
    <p class="body"></p>
    <footer hidden><strong class="stance">${r.tag}</strong><ul>${r.points.map((p) => `<li>${p}</li>`).join("")}</ul>
    ${r.risk ? `<p class="risk">Риск: ${r.risk}</p>` : ""}</footer>`;
  $(".copy", el).onclick = async (e) => { try { await navigator.clipboard.writeText(r.text); } catch {} e.target.textContent = "Скопировано"; };
  return el;
}

async function playRound(round, data, token) {
  state.step = "run"; state.round = round;
  const box = document.createElement("section");
  box.className = "round"; box.dataset.round = round;
  box.innerHTML = `<div class="round-head"><h2>Раунд ${round}</h2><p>${round === 1 ? "Каждый отвечает, не видя остальных" : "Каждый видит позиции коллег и отвечает на возражения"}</p>
    <div class="views" role="group" aria-label="Вид ответов"><button data-view="columns">Рядом</button><button data-view="feed">Лентой</button></div></div><div class="replies"></div>`;
  box.querySelectorAll("[data-view]").forEach((b) => (b.onclick = () => setView(b.dataset.view)));
  $(".feed").append(box); setView(document.body.dataset.view);
  setMain("Остановить", stop);
  await Promise.all(SEATS.map(async (s, i) => {
    const r = data[s.id];
    await sleep(i * 250);
    if (token !== run) return;
    if (r.read) { seat(s.id, { status: "reading", detail: r.read, verdict: "" }); await sleep(1300 + i * 350); }
    if (token !== run) return;
    seat(s.id, { status: "thinking", detail: "" }); await sleep(900 + i * 500);
    if (token !== run) return;
    const el = card(s, r, round);
    const list = $(".replies", box);
    const next = [...list.children].find((c) => SEATS.findIndex((x) => x.id === c.dataset.seat) > i);
    list.insertBefore(el, next || null);
    seat(s.id, { status: "speaking" });
    const words = r.text.split(" "), body = $(".body", el);
    for (let k = 1; k <= words.length; k++) {
      if (token !== run) return;
      if (calm) k = words.length;
      body.innerHTML = code(words.slice(0, k).join(" ")); await sleep(38);
    }
    $("footer", el).hidden = false;
    seat(s.id, { status: "done", verdict: r.verdict, pull: PULL[r.verdict] });
  }));
  if (token !== run) return;
  state.history.push({ round, seats: Object.fromEntries(SEATS.map((s) => [s.id, { pull: PULL[data[s.id].verdict], risk: data[s.id].risk }])) });
  state.step = round === 1 ? "split" : "agree"; paint();
  if (round === 1) setMain("Запустить раунд 2", () => playRound(2, R2, ++run)); else setMain("Свести итог", verdict);
  if (scrolled) $(".feed-wrap").scrollTo({ top: box.offsetTop - 12, behavior: calm ? "auto" : "smooth" });
}
let scrolled = false;

async function verdict() {
  const token = ++run;
  state.step = "run"; setMain("Остановить", stop);
  seat("orion", { status: "thinking", detail: "над итогом" }); await sleep(1400);
  if (token !== run) return;
  SEATS.forEach((s) => Object.assign(state.seats[s.id], { status: "done", detail: "", pull: 1 }));
  state.step = "verdict"; paint();
  const el = document.createElement("section");
  el.className = "verdict";
  el.innerHTML = `<div class="seal" aria-hidden="true">${scene.seal()}</div><div><h2>${VERDICT.title}</h2>
    <ol>${VERDICT.steps.map((x) => `<li>${x}</li>`).join("")}</ol><p class="risk">Особое мнение. ${VERDICT.risk}</p>
    <div class="acts"><button class="second">Сохранить в проект</button><button class="ghost">Копировать целиком</button></div></div>`;
  $(".feed").append(el);
  setMain("Передать в работу", () => {});
  $(".feed-wrap").scrollTo({ top: el.offsetTop - 12, behavior: calm ? "auto" : "smooth" });
}

function stop() {
  run++; state.step = "idle";
  SEATS.forEach((s) => Object.assign(state.seats[s.id], { status: "idle", detail: "" }));
  paint(); setMain("Начать заново", reset);
}
function reset() {
  run++; $(".feed").querySelectorAll(".round,.verdict").forEach((x) => x.remove());
  Object.assign(state, { step: "idle", round: 0, history: [], handoff: null });
  SEATS.forEach((s) => (state.seats[s.id] = { status: "idle", detail: "", verdict: "", pull: 0.35 }));
  paint(); setMain("Запустить раунд 1", () => playRound(1, R1, ++run));
}
function setMain(label, fn) { const b = $(".main"); b.textContent = label; b.onclick = (e) => { e.preventDefault(); scrolled = true; fn(); }; }
function setView(v) {
  document.body.dataset.view = v;
  document.querySelectorAll("[data-view]").forEach((b) => b.tagName === "BUTTON" && b.setAttribute("aria-pressed", b.dataset.view === v));
}

const DEMO = {
  "Читает": () => seat("orion", { status: "reading", detail: "server.py" }),
  "Думает": () => seat("vera", { status: "thinking", detail: "" }),
  "Отвечает": () => seat("max", { status: "speaking", detail: "" }),
  "Передаёт слово": () => { state.handoff = ["orion", "max"]; seat("orion", { status: "handoff", detail: "Максу" }); setTimeout(() => { state.handoff = null; seat("orion", { status: "done", detail: "" }); }, 2600); },
  "Пас": () => seat("max", { status: "pass", detail: "" }),
  "Лимит": () => seat("vera", { status: "quota", detail: "" }),
  "Спор": () => { state.step = "split"; seat("orion", { pull: 0.3, verdict: "propose", status: "done" }); seat("vera", { pull: 0.05, verdict: "disagree", status: "done" }); seat("max", { pull: 0.3, verdict: "propose", status: "done" }); },
  "Согласие": () => { state.step = "agree"; SEATS.forEach((s) => seat(s.id, { pull: 0.95, verdict: "agree", status: "done" })); },
};

window.Council = {
// Eases every number in `cur` towards `goal` and redraws, so threads follow the bodies they are tied to.
follow(cur, draw) {
  let goal = { ...cur }, busy = false;
  const tick = () => {
    let moving = false;
    for (const k in goal) { const d = goal[k] - cur[k]; if (Math.abs(d) > 0.002 * (Math.abs(goal[k]) + 1)) { cur[k] += d * 0.07; moving = true; } else cur[k] = goal[k]; }
    draw(cur); busy = moving; if (moving) requestAnimationFrame(tick);
  };
  return (next) => { Object.assign(goal, next); if (calm) { Object.assign(cur, goal); draw(cur); } else if (!busy) { busy = true; requestAnimationFrame(tick); } };
},
say: (st) => PHRASE[st.status] + (st.detail ? " " + st.detail : ""),
start(sc) {
  scene = sc;
  document.body.innerHTML = `
  <div class="app">
    <nav class="side" aria-label="Комнаты">
      <div class="brand"><span class="mark">${sc.logo}</span><b>AI Council</b></div>
      <button class="search">Найти в чатах <kbd>Ctrl K</kbd></button>
      <button class="new">Новый совет</button>
      <ul class="rooms"><li><button aria-current="true">Очередь фоновых задач<small>идёт обсуждение</small></button></li>
        <li><button>Вход через телефон<small>итог готов</small></button></li>
        <li><button>Ревью модуля оплаты<small>итог готов</small></button></li>
        <li><button>Почему падает импорт<small>2 раунда</small></button></li></ul>
      <div class="side-foot"><button>Помощь и Доктор</button><button>Настройки</button></div>
    </nav>
    <main>
      <header class="bar"><button class="ghost burger" aria-label="Показать или скрыть комнаты">☰</button><h1>Очередь фоновых задач</h1>
        <button class="ghost theme">Светлая тема</button><button class="ghost">Настроить совет</button></header>
      <section class="scene" aria-label="Зал совета"><div class="stage" aria-hidden="true"></div>
        <div class="strip">${SEATS.map((s) => `<div class="chip" data-seat="${s.id}"><span class="face">${sc.face(s.id)}</span><span><b>${s.name}</b><span class="chip-say"></span><small class="chip-quota">${s.quota}</small></span></div>`).join("")}<div class="mini" aria-hidden="true"></div></div>
        <button class="ghost fold" aria-expanded="true">Свернуть зал</button></section>
      <div class="feed-wrap" tabindex="0"><div class="feed"><section class="ask"><p>Где хранить очередь фоновых задач: в Redis, PostgreSQL или SQLite? Сейчас письма и отчёты отправляются прямо из запроса, и сайт подвисает.</p></section></div></div>
      <form class="composer"><textarea rows="1" aria-label="Сообщение совету" placeholder="Уточните задачу или позовите @участника"></textarea>
        <button type="button" class="ghost" title="Прикрепить файл">Файл</button><button type="button" class="ghost mic" title="Надиктовать">Диктовка</button><button class="main" type="button"></button></form>
      <div class="statusline"><button>Профиль: Баланс</button><button>Папка shop-api: только чтение</button><button>Интернет включён</button><span>Контекст 18%</span><span>Из кэша 74%</span><span>$0.04</span></div>
    </main>
  </div>
  <details class="demo"><summary>Состояния сцены</summary><div>${Object.keys(DEMO).map((k) => `<button>${k}</button>`).join("")}<button data-reset>С начала</button></div></details>`;
  document.body.dataset.view = innerWidth < 760 ? "feed" : "columns";
  const theme = (t) => { document.documentElement.dataset.theme = t; $(".theme").textContent = t === "dark" ? "Светлая тема" : "Тёмная тема"; };
  theme(new URLSearchParams(location.search).get("theme") || sc.theme);
  $(".theme").onclick = () => theme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  const fold = (on) => { document.body.dataset.scene = on ? "compact" : "full"; $(".fold").textContent = on ? "Развернуть зал" : "Свернуть зал"; $(".fold").setAttribute("aria-expanded", !on); };
  $(".fold").onclick = () => fold(document.body.dataset.scene !== "compact");
  fold(innerWidth < 760);
  $(".burger").onclick = () => document.body.classList.toggle("side-off");
  document.body.classList.toggle("side-off", innerWidth < 1000);
  document.querySelectorAll(".demo button").forEach((b) => (b.onclick = () => (b.dataset.reset !== undefined ? reset() : (run++, DEMO[b.textContent](), setMain("С начала", reset)))));
  sc.mount($(".stage"), SEATS); reset();
  const token = ++run;
  playRound(1, R1, token);
} };
})();
