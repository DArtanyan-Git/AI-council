"""Natural-language Russian commitment & reminder detector ported from Ywon (commitment-detect.ts)."""

from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta, timezone
from typing import Any

_MONTHS = ["январ", "феврал", "март", "апрел", "ма[йяе]", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр"]
_MONTH_RE = f"({'|'.join(_MONTHS)})[а-я]*"
_WEEKDAYS = [
    (re.compile(r"^понедельник"), 0),
    (re.compile(r"^вторник"), 1),
    (re.compile(r"^сред"), 2),
    (re.compile(r"^четверг"), 3),
    (re.compile(r"^пятниц"), 4),
    (re.compile(r"^суббот"), 5),
    (re.compile(r"^воскресень"), 6),
]
_NUM = {
    "один": 1, "одну": 1, "два": 2, "две": 2, "пару": 2, "три": 3, "четыре": 4,
    "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
}

_TRIGGER = re.compile(
    r"(?:^|[^а-я])(?:напомн|заканчива|законч|кончает|истека|истеч|продли|оплат|заплат|платеж|верну|"
    r"отдать долг|купить|купи(?:[^а-я]|$)|встреч|созвон|поездк|поехать|поеду|едем|вылет|рейс|летим|лечу|"
    r"обещал|пообещал|сдать|записаться|позвонить|забрать|отправить|получить|подать|отнести|заказать|"
    r"починить|сходить|съездить|к\s+зубному|к\s+врачу|стоматолог|день\s+рождения)"
)
_NEGATIVE = re.compile(
    r"(?:^|[^а-я])(?:вчера|позавчера|прошл[а-я]*|надо было|нужно было|не надо|не нужно|не обязательно|"
    r"не\s+напомина[йюе]|без\s+напоминан|не\s+ставь\s+напоминан|отмени\s+напоминан|"
    r"(?:оплатил|заплатил|купил|продлил|сдал|съездил|сходил|встретил|созвонил|вернул|отдал|получил|"
    r"забрал|отправил|записал|позвонил|закончил|прошел|был)(?:а|о|и)?(?:сь|ся)?|истекл[аио]?)(?:[^а-я]|$)"
)
_QUESTION = re.compile(
    r"^(?:когда|сколько|что(?![-\s]*то(?:[^а-я]|$)|\s+ж(?:[^а-я]|$))|чего|какой|какая|какое|какие|"
    r"каком|где|почему|зачем|разве|ли|как(?!\s+раз(?:[^а-я]|$)))(?:[^а-я]|$)|(?:^|[^а-я])ли(?:[^а-я]|$)"
)


def _month_idx(word: str) -> int:
    for i, pat in enumerate(_MONTHS, start=1):
        if re.match(f"^{pat}", word):
            return i
    return 0


def detect_commitment(text: str, now: datetime | None = None) -> dict[str, Any] | None:
    """Detect a dated commitment or reminder in casual Russian/English speech without calling an LLM."""
    orig = re.sub(r"\s+", " ", (text or "").strip())[:500]
    t = orig.lower().replace("ё", "е")
    q = re.sub(r"^(?:[\s,]*(?:ювон|ywon|слушай|скажи|а|ну)(?=[\s,]|$))+[\s,]*", "", t)
    if not t or orig.endswith("?") or _QUESTION.search(q) or not _TRIGGER.search(t) or _NEGATIVE.search(t):
        return None

    now_dt = (now or datetime.now().astimezone())
    target: datetime | None = None
    span: tuple[int, int] | None = None

    # 1. Relative: "через N минут/часов/дней/недель/месяцев"
    m = re.search(r"(?:^|(?<=[^а-я]))через\s+(?:(\d{1,3}|[а-я]+)\s+)?(минут|мин|час|дн|день|недел|месяц)[а-я]*(?![а-я])", t)
    if m:
        raw_n = m.group(1)
        n = 1 if raw_n is None else (int(raw_n) if raw_n.isdigit() else _NUM.get(raw_n, 0))
        if n >= 1:
            u = m.group(2)
            if u.startswith("мин"):
                target = now_dt + timedelta(minutes=n)
            elif u.startswith("час"):
                target = now_dt + timedelta(hours=n)
            elif u.startswith("недел"):
                target = (now_dt + timedelta(days=7 * n)).replace(hour=10, minute=0, second=0, microsecond=0)
            elif u.startswith("месяц"):
                year = now_dt.year + (now_dt.month - 1 + n) // 12
                month = (now_dt.month - 1 + n) % 12 + 1
                day = min(now_dt.day, calendar.monthrange(year, month)[1])
                target = now_dt.replace(year=year, month=month, day=day, hour=10, minute=0, second=0, microsecond=0)
            else:
                target = (now_dt + timedelta(days=n)).replace(hour=10, minute=0, second=0, microsecond=0)
            span = m.span()

    # 2. "послезавтра", "завтра", "сегодня"
    if target is None:
        for pat, days in ((r"послезавтра", 2), (r"(?:до\s+|к\s+)?завтра(?:шнего дня)?", 1), (r"(?:до\s+конца\s+дня\s+)?сегодня", 0)):
            m2 = re.search(rf"(?:^|(?<=[^а-я])){pat}(?![а-я])", t)
            if m2:
                base = now_dt + timedelta(days=days)
                target = base.replace(hour=10 if days > 0 else min(23, now_dt.hour + 1), minute=0, second=0, microsecond=0)
                span = m2.span()
                break

    # 3. Weekday: "в пятницу", "к понедельнику"
    if target is None:
        m3 = re.search(r"(?:^|(?<=[^а-я]))(?:в|во|до|к|ко|на)\s+(понедельнику?|вторнику?|сред[аеу]|четвергу?|пятниц[аеу]|суббот[аеу]|воскресень[еяю])(?![а-я])", t)
        if m3:
            wd = next(w for rx, w in _WEEKDAYS if rx.match(m3.group(1)))
            diff = ((wd - now_dt.weekday() + 7) % 7) or 7
            target = (now_dt + timedelta(days=diff)).replace(hour=10, minute=0, second=0, microsecond=0)
            span = m3.span()

    # 4. Date like "15 ноября (2026)"
    if target is None:
        m4 = re.search(rf"(?:^|(?<=[^а-я0-9]))(?:(?:до|к|ко|в|во|на)\s+)?(\d{{1,2}})\s+{_MONTH_RE}(?:\s+(\d{{4}}))?(?![а-я])", t)
        if m4:
            day, mo = int(m4.group(1)), _month_idx(m4.group(2))
            yr = int(m4.group(3)) if m4.group(3) else now_dt.year
            if 1 <= mo <= 12 and 1 <= day <= calendar.monthrange(yr, mo)[1]:
                cand = now_dt.replace(year=yr, month=mo, day=day, hour=10, minute=0, second=0, microsecond=0)
                if not m4.group(3) and cand < now_dt:
                    cand = cand.replace(year=yr + 1)
                target = cand
                span = m4.span()

    if target is None:
        return None

    # Optional time HH:MM
    m_hm = re.search(r"(?:^|\s)(?:в|at)\s+(\d{1,2})[:.](\d{2})(?![\d.:])", t)
    if m_hm:
        target = target.replace(hour=min(23, int(m_hm.group(1))), minute=min(59, int(m_hm.group(2))), second=0, microsecond=0)

    # Never silently schedule a reminder in the past (e.g. "Напомни сегодня в 10:00" when it is already 18:15)
    if target <= now_dt:
        return None

    # Clean title
    title = f"{orig[:span[0]]} {orig[span[1]:]}" if span else orig
    title = re.sub(r"(?:^|\s)(?:в|at)\s+\d{1,2}[:.]\d{2}(?![\d.:])", " ", title, flags=re.I)
    title = re.sub(
        r"^(?:[\s,]*(?:ювон|ywon|слушай|кстати|так|ну|а|и|мне|нам|я|пожалуйста|напомни(?:те)?|запиши|не забыть|надо|нужно|бы|что)(?=[\s,.!:]|$))+",
        "",
        title,
        flags=re.I,
    )
    title = re.sub(r"\s+", " ", title).strip(" ,.;:!—–-")[:180]
    if len(title) < 3:
        title = orig[:180]
    title = title[0].upper() + title[1:]
    return {
        "title": title,
        "remind_at": target.astimezone(timezone.utc).isoformat(),
        "note": orig[:300],
    }
