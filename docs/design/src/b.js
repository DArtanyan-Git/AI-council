// B. Forest council: an owl, a fox and a beaver at a lamp-lit table. Notes on the table slide together as they agree.
(() => {
const eyes = (x, y, r, white = "#fff") => `<circle cx="${-x}" cy="${y}" r="${r}" fill="${white}"/><circle cx="${x}" cy="${y}" r="${r}" fill="${white}"/><g class="pupils"><circle cx="${-x}" cy="${y}" r="${r * 0.5}" fill="#221a33"/><circle cx="${x}" cy="${y}" r="${r * 0.5}" fill="#221a33"/><circle cx="${-x + 2}" cy="${y - 2}" r="1.500" fill="#fff"/><circle cx="${x + 2}" cy="${y - 2}" r="1.500" fill="#fff"/></g>`;
const lids = (x, y, r, fill) => `<g class="lids"><circle cx="${-x}" cy="${y}" r="${r + 0.8}" fill="${fill}"/><circle cx="${x}" cy="${y}" r="${r + 0.8}" fill="${fill}"/><path d="M${-x - r + 2} ${y + 1}q${r - 2} 5 ${2 * r - 4} 0M${x - r + 2} ${y + 1}q${r - 2} 5 ${2 * r - 4} 0" stroke="#221a33" stroke-width="2.500" fill="none" stroke-linecap="round"/></g>`;
const animal = {
  orion: { body: `<path d="M-46 78C-50 26-30 10 0 10S50 26 46 78Z" fill="#8a6cc7"/><path d="M-24 78C-26 44-14 30 0 30S26 44 24 78Z" fill="#e2d5f7"/><path d="M-10 46l5 6 5-6 5 6 5-6M-10 60l5 6 5-6 5 6 5-6" stroke="#a98be0" stroke-width="2.500" fill="none"/>`,
    head: `<path d="M-42-46L-22-34H22L42-46C46-20 44 20 0 22S-46-20-42-46Z" fill="#a98be0"/><path d="M-32-22C-30-34-6-34 0-20 6-34 30-34 32-22 34 4 12 12 0 4-12 12-34 4-32-22Z" fill="#d6c5f5"/>${eyes(16, -13, 12)}${lids(16, -13, 12, "#a98be0")}<g fill="none" stroke="#2e2347" stroke-width="2.500"><circle cx="-16" cy="-13" r="14"/><circle cx="16" cy="-13" r="14"/><path d="M-2-13h4"/></g><path d="M-6-3L0-8 6-3 0 5Z" fill="#ffb84d"/><path class="jaw" d="M-5 4Q0 14 5 4Z" fill="#c9771d"/>` },
  vera: { body: `<path d="M-40 78C-44 32-24 12 0 12S44 32 40 78Z" fill="#d96f33"/><path d="M-17 14C-20 40-10 58 0 78 10 58 20 40 17 14Z" fill="#fff1e2"/>`,
    head: `<path d="M-40-52L-14-32H14L40-52C45-22 34 2 0 26-34 2-45-22-40-52Z" fill="#f08a4b"/><path d="M-35-42L-20-31-32-24ZM35-42L20-31 32-24Z" fill="#5a2c17"/><path d="M-38-14C-24-12-10-6 0 8 10-6 24-12 38-14 32 4 18 14 0 26-18 14-32 4-38-14Z" fill="#fff1e2"/>${eyes(15, -13, 7.5)}${lids(15, -13, 7.5, "#f08a4b")}<path d="M-25-25l15 5M25-29L10-23" stroke="#5a2c17" stroke-width="3.500" stroke-linecap="round"/><ellipse cy="9" rx="5.500" ry="4" fill="#3a1d10"/><path class="jaw" d="M-6 14Q0 23 6 14Z" fill="#a03a2a"/>` },
  max: { body: `<path d="M-46 78C-50 30-28 12 0 12S50 30 46 78Z" fill="#9c6638"/><path d="M-26 78V38H26V78Z" fill="#3f78b5"/><path d="M-26 40L-32 16M26 40L32 16" stroke="#3f78b5" stroke-width="7"/><rect x="-10" y="48" width="20" height="14" rx="3" fill="#2f5f93"/>`,
    head: `<circle cx="-30" cy="-34" r="10" fill="#9c6638"/><circle cx="30" cy="-34" r="10" fill="#9c6638"/><rect x="-39" y="-42" width="78" height="64" rx="32" fill="#c98d5a"/><path d="M-37-28C-34-52 34-52 37-28Z" fill="#ffd042"/><rect x="-43" y="-32" width="86" height="7" rx="3.500" fill="#e0ab17"/><path d="M-5-47h10v18H-5Z" fill="#e0ab17"/>${eyes(17, -12, 7.5)}${lids(17, -12, 7.5, "#c98d5a")}<ellipse cy="5" rx="19" ry="12" fill="#ecc79c"/><ellipse cy="-1" rx="8" ry="5" fill="#4a2b14"/><path class="jaw" d="M-7 11h14v5q-7 4-14 0Z" fill="#7a3324"/><path d="M-6 11h5.500v9H-6ZM.500 11H6v9H.500Z" fill="#fff"/>` },
};
const SEAT_X = { orion: 230, vera: 500, max: 770 }, NOTE_C = { orion: "#c9b3f2", vera: "#ffb48a", max: "#ffe08a" };
const FROM = { orion: [250, 240], vera: [500, 208], max: [750, 240] }, TO = { orion: [474, 246], vera: [500, 232], max: [526, 246] };
let svg, move, last;
const face = (id) => `<svg viewBox="-50 -58 100 88"><g>${animal[id].head}</g></svg>`;
function draw(c) { for (const id in FROM) svg.querySelector("#n-" + id).setAttribute("transform", `translate(${c[id + "x"]} ${c[id + "y"]}) rotate(${c[id + "r"]})`); }
function bubble(st, step) {
  if (step === "verdict" || st.status === "idle" || st.status === "speaking") return "";
  if (st.status === "thinking" && !st.detail) return `<g class="say-b dots"><rect x="34" y="-84" width="54" height="28" rx="14"/><circle cx="50" cy="-70" r="4"/><circle cx="61" cy="-70" r="4"/><circle cx="72" cy="-70" r="4"/></g>`;
  const t = st.status === "quota" ? "лимит, 42 мин" : st.status === "done" ? { propose: "есть идея", disagree: "возражаю", partial: "да, но", agree: "за" }[st.verdict] || "готово" : Council.say(st), w = t.length * 7.6 + 24;
  return `<g class="say-b"><rect x="34" y="-84" width="${w}" height="28" rx="14"/><text x="46" y="-65">${t}</text></g>`;
}
Council.start({
  theme: "dark",
  logo: `<svg viewBox="-50 -58 100 88">${animal.orion.head}</svg>`,
  face,
  mount(el, seats) {
    el.innerHTML = `<svg viewBox="0 0 1000 310">
      <g fill="var(--wall2)"><rect x="70" y="26" width="86" height="104" rx="43"/><rect x="844" y="26" width="86" height="104" rx="43"/></g><circle cx="125" cy="62" r="14" fill="var(--lamp)" opacity=".55"/>
      <path class="glow" d="M500 40L250 262H750Z"/><path d="M500 0V14" stroke="var(--ink)" stroke-width="3"/><path d="M462 40C464 18 480 12 500 12S536 18 538 40Z" fill="var(--lamp)"/>
      ${seats.map((s) => `<g transform="translate(${SEAT_X[s.id]} ${s.id === "vera" ? 134 : 146})"><g class="who" id="w-${s.id}">${animal[s.id].body}<g class="head">${animal[s.id].head}</g><g class="doc"><rect x="-26" y="30" width="52" height="38" rx="4" fill="var(--paper)"/><path d="M-18 40h36M-18 48h36M-18 56h22" stroke="#9a93ad" stroke-width="3"/></g></g><g class="say"></g></g>`).join("")}
      <ellipse cx="500" cy="262" rx="440" ry="76" fill="var(--cloth2)"/><ellipse cx="500" cy="252" rx="440" ry="72" fill="var(--cloth)"/><ellipse cx="500" cy="246" rx="86" ry="22" fill="var(--lamp)" opacity=".3"/>
      <path class="arc"/>
      ${seats.map((s) => `<g class="note" id="n-${s.id}"><rect x="-24" y="-13" width="48" height="26" rx="4" fill="${NOTE_C[s.id]}"/><path d="M-16-4h32M-16 4h20" stroke="#0003" stroke-width="3"/></g>`).join("")}
      ${seats.map((s) => { const x = { orion: 190, vera: 500, max: 810 }[s.id], y = s.id === "vera" ? 283 : 266; return `<text class="nm" x="${x}" y="${y}" text-anchor="middle">${s.name}</text><text class="nm2" x="${x}" y="${y + 15}" text-anchor="middle">${s.role}</text>`; }).join("")}</svg>`;
    svg = el.firstChild;
    const start = {}; for (const id in FROM) { start[id + "x"] = FROM[id][0]; start[id + "y"] = FROM[id][1]; start[id + "r"] = 0; }
    move = Council.follow(start, draw);
  },
  update(state) {
    last = state; const goal = {}; let sum = 0;
    for (const id in FROM) {
      const st = state.seats[id], p = st.pull; sum += p;
      goal[id + "x"] = FROM[id][0] + (TO[id][0] - FROM[id][0]) * p; goal[id + "y"] = FROM[id][1] + (TO[id][1] - FROM[id][1]) * p;
      goal[id + "r"] = { orion: -14, vera: 0, max: 14 }[id] * p + (st.verdict === "disagree" ? 12 : 0);
      const w = svg.querySelector("#w-" + id); w.setAttribute("class", "who " + st.status); w.nextElementSibling.innerHTML = bubble(st, state.step);
    }
    svg.classList.toggle("warm", sum > 2.5);
    const h = state.handoff;
    svg.querySelector(".arc").setAttribute("d", h ? `M${SEAT_X[h[0]]} 80Q500 -30 ${SEAT_X[h[1]]} 80` : "");
    move(goal);
  },
  mini(state) {
    const x = { orion: -1, vera: 0, max: 1 };
    return `<svg viewBox="-60 -22 120 44"><ellipse rx="58" ry="20" fill="var(--cloth)"/>${Object.keys(x).map((id) => `<rect x="${x[id] * (9 + 32 * (1 - state.seats[id].pull)) - 9}" y="-6" width="18" height="12" rx="2" fill="${NOTE_C[id]}"/>`).join("")}</svg>`;
  },
  seal: () => `<svg viewBox="0 0 200 150"><ellipse cx="100" cy="120" rx="94" ry="24" fill="#ffffff22"/>${[["orion", 44, 74], ["max", 156, 74], ["vera", 100, 62]].map(([id, x, y]) => `<g transform="translate(${x} ${y}) scale(.78)">${animal[id].head}</g>`).join("")}<g transform="translate(100 118)"><rect x="-34" y="-16" width="68" height="32" rx="5" fill="#fff7e3"/><path d="M-14 0l9 9 18-18" stroke="#2f7a62" stroke-width="6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></g></svg>`,
});
})();
