/** Days and times of messages. The server keeps them in UTC, a person sees the clock of the computer. */
const day = (iso: string) => new Date(iso).toDateString();

/** Messages before which the feed shows a line with the date: the first one of every day. */
export function dayStarts(messages: { id: number; created_at: string }[]): Set<number> {
  return new Set(messages.filter((m, i) => m.created_at && (!i || day(m.created_at) !== day(messages[i - 1].created_at))).map((m) => m.id));
}

export function dayLabel(iso: string, locale: string): string {
  const date = new Date(iso), now = new Date();
  const days = Math.round((new Date(now.toDateString()).getTime() - new Date(date.toDateString()).getTime()) / 86_400_000);
  const full = date.toLocaleDateString(locale, { day: "numeric", month: "long", ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
  if (days !== 0 && days !== 1) return full;
  const near = new Intl.RelativeTimeFormat(locale, { numeric: "auto" }).format(-days, "day");
  return `${near[0].toUpperCase()}${near.slice(1)}, ${full}`;
}

export const clock = (iso: string, locale: string) => new Date(iso).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
export const moment = (iso: string, locale: string) => new Date(iso).toLocaleString(locale, { dateStyle: "long", timeStyle: "medium" });
