// A. Star atlas: experts are celestial bodies, agreement is how close they come to the shared star.
(() => {
const C = { orion: "var(--orion)", vera: "var(--vera)", max: "var(--max)" };
const planet = {
  orion: `<circle r="17" fill="var(--orion)"/><path d="M-15-8Q0-3 15-8M-17 1Q0 6 17 1" stroke="var(--sky)" stroke-width="2" fill="none" opacity=".5"/><ellipse rx="30" ry="8" fill="none" stroke="var(--orion)" stroke-width="2.5" transform="rotate(-18)"/>`,
  vera: `<circle r="18" fill="var(--vera)"/><path d="M4-17.500A18 18 0 0 1 4 17.500A22 22 0 0 0 4-17.500" fill="var(--sky)" opacity=".55"/><circle cx="-7" cy="-5" r="3" fill="var(--sky)" opacity=".4"/><circle cx="-3" cy="7" r="2" fill="var(--sky)" opacity=".4"/>`,
  max: `<circle cx="-6" r="13" fill="var(--max)"/><circle cx="13" cy="-7" r="6.500" fill="var(--max)"/><path d="M-6 0L13-7" stroke="var(--max)" stroke-width="2"/>`,
};
const FROM = { orion: [165, 118], vera: [835, 100], max: [655, 206] }, TO = { orion: [408, 128], vera: [592, 128], max: [500, 206] }, SUN = [500, 128];
let svg, move, last;
const pos = (c, id) => [c[id + "x"], c[id + "y"]];
function draw(c) {
  for (const id in FROM) {
    const [x, y] = pos(c, id), mx = (x + SUN[0]) / 2, my = (y + SUN[1]) / 2 - Math.abs(x - SUN[0]) * 0.1;
    svg.querySelector("#b-" + id).setAttribute("transform", `translate(${x} ${y})`);
    svg.querySelector("#t-" + id).setAttribute("d", `M${x} ${y}Q${mx} ${my} ${SUN}`);
  }
  const arc = svg.querySelector(".arc"), h = last?.handoff;
  if (h) { const a = pos(c, h[0]), b = pos(c, h[1]); arc.setAttribute("d", `M${a}Q${(a[0] + b[0]) / 2} ${Math.min(a[1], b[1]) - 110} ${b}`); } else arc.setAttribute("d", "");
}
Council.start({
  theme: "dark",
  logo: `<svg viewBox="-14 -14 28 28"><circle r="12" fill="none" stroke="var(--line)"/><circle r="3.500" fill="var(--star)"/><circle cx="-9" cy="-7" r="3" fill="var(--orion)"/><circle cx="10" cy="-5" r="3" fill="var(--vera)"/><circle cx="2" cy="12" r="2.500" fill="var(--max)"/></svg>`,
  face: (id) => `<svg viewBox="-32 -32 64 64">${planet[id]}</svg>`,
  mount(el, seats) {
    let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    const stars = Array.from({ length: 90 }, () => `<circle class="sky-star" cx="${rnd() * 1400 - 200}" cy="${rnd() * 290}" r="${0.6 + rnd() * 1.3}"/>`).join("");
    const ticks = Array.from({ length: 72 }, (_, i) => { const a = i * Math.PI / 36, k = i % 6 ? 1.02 : 1.05; return `<path class="tick" d="M${500 + 430 * Math.cos(a)} ${128 + 190 * Math.sin(a)}L${500 + 430 * k * Math.cos(a)} ${128 + 190 * k * Math.sin(a)}"/>`; }).join("");
    el.innerHTML = `<svg viewBox="0 0 1000 290">${stars}${[95, 215, 330, 430].map((r) => `<ellipse class="orbit" cx="500" cy="128" rx="${r}" ry="${r * 0.44}"/>`).join("")}${ticks}
      ${seats.map((s) => `<path class="thread" id="t-${s.id}" stroke="${C[s.id]}"/>`).join("")}<path class="arc"/>
      <g class="center" transform="translate(500 128)"><path class="rays" d="M0-24V-46M0 24V46M-24 0H-46M24 0H46M-17-17L-28-28M17 17L28 28M17-17L28-28M-17 17L-28 28"/><circle class="sun" r="7"/></g>
      ${seats.map((s) => `<g class="body" id="b-${s.id}" style="color:${C[s.id]}"><circle class="halo" r="20"/>${planet[s.id]}<text class="lab" y="44" text-anchor="middle">${s.name}</text><text class="lab2 say" y="61" text-anchor="middle"></text></g>`).join("")}</svg>`;
    svg = el.firstChild;
    const start = {}; for (const id in FROM) { start[id + "x"] = FROM[id][0]; start[id + "y"] = FROM[id][1]; }
    move = Council.follow(start, draw);
  },
  update(state) {
    last = state; const goal = {}; let sum = 0;
    for (const id in FROM) {
      const st = state.seats[id], p = st.pull; sum += p;
      goal[id + "x"] = FROM[id][0] + (TO[id][0] - FROM[id][0]) * p; goal[id + "y"] = FROM[id][1] + (TO[id][1] - FROM[id][1]) * p;
      const b = svg.querySelector("#b-" + id), t = svg.querySelector("#t-" + id);
      b.setAttribute("class", "body" + (st.status === "thinking" ? " think" : "") + (["pass", "quota"].includes(st.status) ? " dim" : ""));
      b.querySelector(".say").textContent = state.step === "verdict" ? "" : Council.say(st);
      t.setAttribute("class", "thread" + (st.status === "speaking" ? " on" : "") + (st.verdict === "disagree" ? " risky" : ""));
    }
    const near = sum > 2.5; svg.querySelector(".center").classList.toggle("near", near); svg.querySelector(".sun").setAttribute("r", 6 + sum * 4);
    move(goal);
  },
  mini(state) {
    const x = { orion: -1, vera: 1, max: 0 };
    return `<svg viewBox="-60 -22 120 44">${Object.keys(x).map((id) => { const d = 1 - state.seats[id].pull, px = x[id] * (10 + 44 * d), py = id === "max" ? 8 + 12 * d : -2; return `<path d="M${px} ${py}L0 0" stroke="${C[id]}" stroke-width="1.500"/><circle cx="${px}" cy="${py}" r="4.500" fill="${C[id]}"/>`; }).join("")}<circle r="4" fill="var(--star)"/></svg>`;
  },
  seal: () => `<svg viewBox="-85 -85 170 170"><circle r="80" fill="none" stroke="var(--line)"/><circle r="72" fill="none" stroke="var(--line)" stroke-dasharray="1 5.280" stroke-width="7"/><ellipse rx="58" ry="25" fill="none" stroke="var(--line)"/><path d="M0-22V-44M0 22V44M-22 0H-44M22 0H44M-15-15L-30-30M15 15L30 30M15-15L30-30M-15 15L-30 30" stroke="var(--star)" stroke-width="2"/><circle r="15" fill="var(--star)"/><circle cx="-31" cy="-5" r="8" fill="var(--orion)"/><circle cx="31" cy="-5" r="8" fill="var(--vera)"/><circle cy="33" r="8" fill="var(--max)"/></svg>`,
});
})();
