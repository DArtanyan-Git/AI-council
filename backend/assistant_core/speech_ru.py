"""Russian speech normalization & stress marks ported from Ywon (packages/voice/src/speech-text.ts & stress.ts)."""

from __future__ import annotations

import re

ONES = [
    "ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
    "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
]
TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
HUNDREDS = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]

NAMES: dict[str, str] = {
    "ywon": "Ювон", "claude": "Клод", "code": "Код", "codex": "Кодекс", "cursor": "Курсор",
    "gemini": "Джемини", "github": "Гитхаб", "gitlab": "Гитлаб", "google": "Гугл",
    "openai": "Оупен эй ай", "anthropic": "Антропик", "windows": "Виндоус", "microsoft": "Майкрософт",
    "python": "Пайтон", "fastapi": "Фаст эй пи ай", "svelte": "Свелт", "typescript": "Тайпскрипт",
    "javascript": "Джаваскрипт", "node": "Нод", "chrome": "Хром", "youtube": "Ютуб",
    "telegram": "Телеграм", "ok": "окей", "okay": "окей", "email": "имейл", "wifi": "вай фай",
    "ollama": "Оллама", "openrouter": "Оупен роутер", "qwen": "Квен", "vosk": "Воск",
    "whisper": "Виспер", "cloudflare": "Клаудфлэр", "tailscale": "Тейлскейл", "tauri": "Таури",
    "notepad": "Блокнот", "react": "Реакт", "vue": "Вью", "docker": "Докер", "git": "Гит",
    "api": "эй пи ай", "mcp": "эм си пи", "sql": "эс кью эл", "json": "джейсон",
    "html": "эйч ти эм эл", "css": "си эс эс", "pdf": "пэ дэ эф", "excel": "Эксель",
    "notion": "Ноушен", "linear": "Линеар", "playwright": "Плейрайт", "whatsapp": "Вотсап",
    "iphone": "Айфон", "android": "Андроид", "linux": "Линукс", "macos": "Мак О Эс",
    "gpu": "джи пи ю", "cpu": "си пи ю", "tts": "ти ти эс", "stt": "эс ти ти",
    "llm": "эл эл эм", "ai": "эй ай", "ui": "ю ай", "ux": "ю экс", "url": "ю эр эл",
    "http": "эйч ти ти пи", "https": "эйч ти ти пи эс", "pwa": "пи дабл ю эй",
    "vscode": "Ви Эс Код", "slack": "Слэк", "discord": "Дискорд", "spotify": "Спотифай",
    "powershell": "Пауэршелл", "antigravity": "Антигравити", "council": "консилиум",
}

LETTERS: dict[str, str] = {
    "a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф", "g": "джи", "h": "эйч",
    "i": "ай", "j": "джей", "k": "кей", "l": "эл", "m": "эм", "n": "эн", "o": "оу", "p": "пи",
    "q": "кью", "r": "ар", "s": "эс", "t": "ти", "u": "ю", "v": "ви", "w": "дабл ю", "x": "экс",
    "y": "уай", "z": "зед",
}

COMBOS = [
    ("sh", "ш"), ("ch", "ч"), ("th", "т"), ("ph", "ф"), ("ck", "к"), ("oo", "у"),
    ("ee", "и"), ("qu", "кв"), ("x", "кс"), ("ya", "я"), ("yo", "ё"), ("yu", "ю"),
]
SINGLE: dict[str, str] = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х",
    "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н", "o": "о", "p": "п",
    "q": "к", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в", "w": "в", "y": "и", "z": "з",
}

STRESS_STEMS = (
    "варш+ав кр+аков к+иев жен+ев х+арьков мадр+ид барсел+он лиссаб+он кишин+ёв соф+и з+агреб "
    "иерусал+им тель-ав+ив м+ельбурн щ+ецин черн+игов черк+асс +ужгород укра+ин герм+ани тайл+анд "
    "кан+ад ам+ерик л+атви эст+они гр+узи арм+ени узбекист+ан б+ельги +австри евр+оп +ази +африк "
    "ют+уб инстагр+ам фейсб+ук вотс+ап г+угл м+аркетинг фен+омен б+ант ш+арф"
).split()
_ENDING_RE = re.compile(r"^(?:а|у|е|ы|и|я|ю|о|ом|ем|ой|ей|ою|ею|ам|ям|ами|ями|ах|ях|ов|)$")
_STRESS_RULES = [(s.replace("+", "").replace("ё", "е"), s) for s in STRESS_STEMS]


def _plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and not (10 <= n100 < 20):
        return few
    return many


def _triple(n: int, feminine: bool) -> list[str]:
    out: list[str] = []
    if n >= 100:
        out.append(HUNDREDS[n // 100])
    r = n % 100
    if r >= 20:
        out.append(TENS[r // 10])
        u = r % 10
        if u:
            out.append("одна" if feminine and u == 1 else "две" if feminine and u == 2 else ONES[u])
    elif r > 0:
        out.append("одна" if feminine and r == 1 else "две" if feminine and r == 2 else ONES[r])
    return out


def number_words(n: int) -> str:
    if n < 0 or n >= 1_000_000_000_000:
        return " ".join(ONES[int(d)] for d in str(abs(n)) if d.isdigit())
    if n == 0:
        return "ноль"
    parts: list[str] = []
    rest = n
    for size, names, fem in (
        (1_000_000_000, ("миллиард", "миллиарда", "миллиардов"), False),
        (1_000_000, ("миллион", "миллиона", "миллионов"), False),
        (1_000, ("тысяча", "тысячи", "тысяч"), True),
    ):
        g = rest // size
        if g:
            parts.extend(_triple(g, fem))
            parts.append(_plural(g, *names))
            rest %= size
    parts.extend(_triple(rest, False))
    return " ".join(parts)


def _latin_word(w: str) -> str:
    low = w.lower()
    if low in NAMES:
        return NAMES[low]
    if re.fullmatch(r"[A-Z]{2,5}", w):
        return " ".join(LETTERS[c] for c in low if c in LETTERS)
    s = low
    for a, b in COMBOS:
        s = s.replace(a, b)
    return "".join(SINGLE.get(c, c if "а" <= c <= "я" or c == "ё" else "") for c in s)


def apply_stress(text: str, *, keep_plus: bool = True) -> str:
    """Apply Russian stress corrections (`+` before stressed vowel) from Ywon's stress dictionary."""
    def _repl(m: re.Match[str]) -> str:
        raw = m.group(0)
        if "+" in raw:
            return raw if keep_plus else raw.replace("+", "")
        w = raw.lower().replace("ё", "е")
        for plain, marked in _STRESS_RULES:
            if w.startswith(plain) and _ENDING_RE.match(w[len(plain):]):
                out = marked + raw[len(plain):]
                return out if keep_plus else out.replace("+", "")
        return raw

    return re.sub(r"[А-Яа-яЁё+]+(?:-[А-Яа-яЁё+]+)*", _repl, text)


def prepare_speech_ru(text: str, *, keep_stress_marks: bool = False) -> str:
    """Clean markdown, expand numbers/units/acronyms/IT names to natural Russian speech with stress rules."""
    t = re.sub(r"<[^>]+>[\s\S]*?</[^>]+>", " ", text or "")
    t = re.sub(r"```[\s\S]*?```", " фрагмент кода ", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", " ссылка ", t)
    t = re.sub(r"[#*_~|>]+", " ", t)
    t = t.replace("C++", "Си плюс плюс").replace("c++", "Си плюс плюс")
    t = re.sub(r"(\d{1,2}):(\d{2})\b", lambda m: f"{number_words(int(m.group(1)))} {'ноль ноль' if int(m.group(2)) == 0 else (f'ноль {number_words(int(m.group(2)))}' if int(m.group(2)) < 10 else number_words(int(m.group(2))))}", t)
    t = re.sub(r"\$\s*(\d+)", lambda m: f"{number_words(int(m.group(1)))} {_plural(int(m.group(1)), 'доллар', 'доллара', 'долларов')}", t)
    t = re.sub(r"(\d+)\s*%", lambda m: f"{number_words(int(m.group(1)))} {_plural(int(m.group(1)), 'процент', 'процента', 'процентов')}", t)
    t = re.sub(r"\b(\d+)\b", lambda m: number_words(int(m.group(1))), t)
    t = re.sub(r"[A-Za-z]+", lambda m: _latin_word(m.group(0)), t)
    t = re.sub(r"\s+", " ", t).strip()
    return apply_stress(t, keep_plus=keep_stress_marks)
