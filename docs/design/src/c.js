// C. Score: every expert is a voice drawn over time. Lines part in a dispute and merge into one in agreement.
(() => {
const C = { orion: "var(--orion)", vera: "var(--vera)", max: "var(--max)" }, IDS = ["orion", "vera", "max"];
const glyph = { orion: `<rect x="-13" y="-13" width="26" height="26" fill="var(--orion)"/>`, vera: `<path d="M0-16L16 12H-16Z" fill="var(--vera)"/>`, max: `<circle r="14" fill="var(--max)"/>` };
const MID = 125, X = [30, 370, 690, 900], LANE = { orion: -1, vera: 0, max: 1 };
// Height of a voice after a round. A dissenting voice leaves the staff, agreement closes the gaps.
const level = (id, pull) => { if (id === "vera") return pull < 0.2 ? -108 : 0; const near = 1 - pull; return LANE[id] * (pull < 0.2 ? 92 : 13 + near * 62); };
let svg, move, last;
const bend = (x0, y0, x1, y1) => { const m = (x0 + x1) / 2; return `C${m} ${y0} ${m} ${y1} ${x1} ${y1}`; };
function draw(c) {
  if (!last) return;
  for (const id of IDS) {
    let d = `M${X[0]} ${MID + LANE[id] * 72}`, x = X[0], y = MID + LANE[id] * 72;
    last.history.forEach((h, i) => { const ny = MID + level(id, h.seats[id].pull); d += bend(x, y, X[i + 1], ny); x = X[i + 1]; y = ny; });
    const hx = Math.max(c[id + "x"], x + 1), hy = c[id + "y"]; if (hx > x + 2) d += bend(x, y, hx, hy);
    svg.querySelector("#v-" + id).setAttribute("d", d); svg.querySelector("#h-" + id).setAttribute("transform", `translate(${hx} ${hy})`);
  }
}
Council.start({
  theme: "light",
  logo: `<svg viewBox="0 0 28 28" fill="none" stroke-width="3.500" stroke-linecap="round"><path d="M2 4C14 4 12 14 26 14" stroke="var(--orion)"/><path d="M2 14H26" stroke="var(--vera)"/><path d="M2 24C14 24 12 14 26 14" stroke="var(--max)"/></svg>`,
  face: (id) => `<svg viewBox="-20 -20 40 40">${glyph[id]}</svg>`,
  mount(el, seats) {
    el.innerHTML = `<svg viewBox="0 0 1000 250"><g class="bars"></g><g class="risks"></g>${seats.map((s) => `<path class="voice" id="v-${s.id}" stroke="${C[s.id]}"/>`).join("")}<path class="one"/><path class="arc"/>
      ${seats.map((s) => `<g class="head" id="h-${s.id}"><g transform="translate(20 0)"><path class="wave" stroke="${C[s.id]}"/></g>${glyph[s.id]}<text class="lab" x="26" y="-3">${s.name}</text><text class="lab2 say" x="26" y="14"></text></g>`).join("")}</svg>`;
    svg = el.firstChild; const start = {}; IDS.forEach((id) => { start[id + "x"] = X[0]; start[id + "y"] = MID + LANE[id] * 72; }); move = Council.follow(start, draw);
  },
  update(state) {
    last = state; const n = state.history.length, goal = {}, end = state.step === "verdict";
    IDS.forEach((id, i) => {
      const st = state.seats[id], working = ["reading", "thinking", "speaking"].includes(st.status), part = { reading: 0.25, thinking: 0.45, speaking: 0.7, done: 1 }[st.status] ?? 0;
      const demo = !n && !state.round && st.status === "done", fromX = X[n], toX = X[Math.min(n + 1, 3)];
      const settled = n && !working ? state.history[n - 1].seats[id].pull : st.pull;
      goal[id + "x"] = end ? 800 : n && !(state.step === "run" && state.round > n) ? X[n] : fromX + (toX - fromX) * (demo ? 1 : part);
      goal[id + "y"] = end ? MID : MID + (st.status === "done" || (n && !working) ? level(id, st.verdict ? st.pull : settled) : LANE[id] * (n ? 40 : 72));
      const h = svg.querySelector("#h-" + id); h.setAttribute("class", "head " + st.status);
      const tight = state.step === "agree" || (n && Math.abs(level("orion", state.seats.orion.pull)) < 25 && !working && st.status === "done");
      h.querySelector(".say").textContent = tight || end ? "" : Council.say(st);
      const lab = h.querySelector(".lab"); lab.setAttribute("x", tight ? 26 + i * 62 : 26); lab.setAttribute("y", tight ? 5 - level(id, st.pull) : -3); lab.style.opacity = end ? 0 : 1;
      const w = h.querySelector(".wave"), long = Math.max(st.detail.length * 7 + 75, 90);
      w.setAttribute("d", st.status === "speaking" ? `M${long} 0q6-16 12 0t12 0 12 0 12 0 12 0` : st.status === "thinking" ? `M${long} 0h60` : ""); 
      h.style.opacity = end && id !== "vera" ? 0 : "";
      if (end) h.style.display = "none"; else h.style.display = "";
    });
    const rounds = Math.max(state.round, 1);
    svg.querySelector(".bars").innerHTML = [1, 2].map((r) => `<path class="bar-l" d="M${X[r]} 8V242"/><text class="bar-t" x="${X[r] - 10}" y="${246}" text-anchor="end" opacity="${r <= rounds ? 1 : 0.4}">Раунд ${r}</text>`).join("");
    const last2 = state.history[1];
    svg.querySelector(".risks").innerHTML = last2 ? `<path class="riskl" d="M${X[1]} ${MID - 108}C${X[1] + 90} ${MID - 108} 520 ${MID - 88} 640 ${MID - 88}H985"/><text class="riskt" x="985" y="${MID - 98}" text-anchor="end">Риск Веры не снят: больше 20 отчётов в час</text>` : "";
    svg.querySelector(".one").setAttribute("d", end ? `M800 ${MID}H975` : "");
    const h = state.handoff; svg.querySelector(".arc").setAttribute("d", h ? `M${goal[h[0] + "x"]} ${goal[h[0] + "y"]}C${goal[h[0] + "x"] - 120} ${goal[h[0] + "y"]} ${goal[h[1] + "x"] - 120} ${goal[h[1] + "y"]} ${goal[h[1] + "x"] - 18} ${goal[h[1] + "y"]}` : "");
    move(goal);
  },
  mini(state) {
    return `<svg viewBox="0 -22 120 44" fill="none" stroke-width="3.500" stroke-linecap="round">${IDS.map((id) => `<path d="M3 ${LANE[id] * 17}C60 ${LANE[id] * 17} 60 ${level(id, state.seats[id].pull) / 6} 117 ${level(id, state.seats[id].pull) / 6}" stroke="${C[id]}"/>`).join("")}</svg>`;
  },
  seal: () => `<svg viewBox="0 0 120 120" fill="none" stroke-width="8" stroke-linecap="round"><path d="M4 20C60 20 40 60 84 60" stroke="var(--orion)"/><path d="M4 60H84" stroke="var(--vera)"/><path d="M4 100C60 100 40 60 84 60" stroke="var(--max)"/><path d="M84 60H112" stroke="var(--ink)" stroke-width="14"/></svg>`,
});
})();
