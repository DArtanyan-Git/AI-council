// Пулы вариантов клипов: у каждой роли (покой, речь, слушание…) несколько клипов, выбор случайный, но без повторов подряд,
// с памятью недавно показанного, весами и редкими «пасхалками». Чистая логика без three: проверяется юнитами.

export interface PoolEntry { id: string; weight: number; rare: boolean }

/** Роль готового клипа модели по имени. */
export function roleOfClipName(name: string): string {
  if (name.startsWith('talk_')) return 'talk';
  if (name.startsWith('point_')) return 'point';
  if (name === 'idle_hover') return 'idle';
  return name; // listen, think, work, success, error, wave, sleep
}

export class ClipPicker {
  private pools = new Map<string, PoolEntry[]>();
  private recent = new Map<string, string[]>();
  private readonly rng: () => number;
  /** Сколько последних клипов роли исключается из выбора (но не больше, чем в пуле минус один). */
  memory = 3;

  constructor(rng: () => number = Math.random) { this.rng = rng; }

  add(role: string, e: PoolEntry): void { const p = this.pools.get(role) ?? []; if (!p.some((x) => x.id === e.id)) p.push(e); this.pools.set(role, p); }
  size(role: string): number { return (this.pools.get(role) ?? []).filter((e) => !e.rare).length; }
  roles(): string[] { return [...this.pools.keys()]; }
  entries(role: string): PoolEntry[] { return [...(this.pools.get(role) ?? [])]; }

  /**
   * Выбрать клип роли. match — дополнительный отбор по имени (например, направление «покажи»). rare — можно ли брать редкие:
   * редкий клип берётся с вероятностью его веса. Недавние не повторяются; если выбирать не из чего — берётся любой подходящий.
   */
  pick(role: string, opts: { match?: (id: string) => boolean; rare?: boolean } = {}): string | null {
    let pool = (this.pools.get(role) ?? []).filter((e) => !opts.match || opts.match(e.id));
    if (!pool.length) return null;
    if (opts.rare) {
      // «Пасхалка» выпадает с вероятностью самого большого веса среди редких; какая именно — по весам (не та же, что только что)
      const rare = pool.filter((e) => e.rare && !this.wasRecent(role, e.id));
      if (rare.length && this.rng() < Math.max(...rare.map((e) => e.weight))) {
        let x = this.rng() * rare.reduce((a, e) => a + e.weight, 0);
        for (const e of rare) { x -= e.weight; if (x <= 0) return this.remember(role, e.id); }
        return this.remember(role, rare[rare.length - 1]!.id);
      }
    }
    pool = pool.filter((e) => !e.rare);
    if (!pool.length) return null;
    const mem = this.recent.get(role) ?? [];
    const k = Math.min(this.memory, pool.length - 1);
    const banned = new Set(mem.slice(mem.length - k));
    let free = pool.filter((e) => !banned.has(e.id));
    if (!free.length) free = pool;
    const total = free.reduce((a, e) => a + e.weight, 0);
    let x = this.rng() * total;
    for (const e of free) { x -= e.weight; if (x <= 0) return this.remember(role, e.id); }
    return this.remember(role, free[free.length - 1]!.id);
  }

  /** Редкий клип не повторяется только сразу вслед за самим собой (иначе при малом наборе все «пасхалки» оказались бы навсегда в памяти). */
  private wasRecent(role: string, id: string): boolean { return (this.recent.get(role) ?? []).slice(-1).includes(id); }
  private remember(role: string, id: string): string {
    const m = this.recent.get(role) ?? []; m.push(id); if (m.length > 12) m.shift(); this.recent.set(role, m);
    return id;
  }
  /** Сказать, что клип сыгран не через pick (например, стартовый). */
  note(role: string, id: string): void { this.remember(role, id); }
}
