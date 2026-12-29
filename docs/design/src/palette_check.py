"""WCAG 2 contrast of both themes in hall/palettes.css. Writes ../palette-check.md, exits with 1 if a pair fails."""

import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
PAIRS = [  # text or mark, surface, minimum, where it is used
    *[("ink", s, 4.5, "основной текст") for s in ("bg", "side", "card", "field", "active", "air")],
    *[("soft", s, 4.5, "вторичный текст") for s in ("bg", "card", "field", "air")],
    ("side-soft", "side", 4.5, "вторичный текст в панелях"), ("side-soft", "field", 4.5, "поиск и список участников"), ("side-soft", "active", 4.5, "подпись выбранной комнаты"),
    ("on-main", "main", 4.5, "текст главной кнопки"),
    *[("risk-text", s, 4.5, "текст риска") for s in ("bg", "card", "air", "side", "field")],
    ("risk", "bg", 3, "метка риска"), ("risk-text", "stone", 3, "метка риска на столе"), ("ok", "stone", 3, "контур стола при согласии"), ("ok", "lens", 3, "печать в чаше стола"),
    ("main", "bg", 3, "рамка фокуса, метки"), ("main", "card", 3, "рамка итога"), ("main", "field", 3, "рамка фокуса в поле"),
    ("second", "card", 3, "дополнительный акцент"), ("second", "bg", 3, "метка итога на шкале раундов"), ("ok", "card", 3, "печать согласия"), ("ok", "bg", 3, "печать согласия"),
]


def luminance(value):
    c = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


css = (HERE / "hall" / "palettes.css").read_text(encoding="utf-8")
palettes = {t: dict(re.findall(r"--([\w-]+):(#[0-9a-f]{6})", body)) for t, body in re.findall(r":root\[data-theme=(\w+)\]\{([^}]+)\}", css)}
keys, failed = sorted(palettes), []
rows = []
for text, surface, need, use in PAIRS:
    cells = []
    for key in keys:
        value = contrast(palettes[key][text], palettes[key][surface])
        ok = value >= need
        if not ok:
            failed.append((key, text, surface, round(value, 2)))
        cells.append(f"{value:.2f}" if ok else f"**{value:.2f} ✗**")
    rows.append(f"| `{text}` на `{surface}` | {use} | {need} | " + " | ".join(cells) + " |")
name = {"dark": "тёмная", "light": "светлая"}
report = f"""# Контраст палитры «Обсидиан, кость и нефрит»

Файл создаёт `docs/design/src/palette_check.py` из `hall/palettes.css`. Формула WCAG 2.x: обычный текст от 4,5:1, крупный текст и элементы интерфейса от 3:1.

Итог: {"все пары проходят" if not failed else f"не проходят {len(failed)}"} ({len(PAIRS)} пар × {len(keys)} темы).

| Пара | Где | Минимум | {" | ".join(name[t] for t in keys)} |
|---|---|---|{"---|" * len(keys)}
{chr(10).join(rows)}
"""
(HERE.parent / "palette-check.md").write_text(report, encoding="utf-8", newline="\n")
print(len(PAIRS) * len(keys), "pairs,", len(failed), "failed")
for item in failed:
    print(item)
sys.exit(bool(failed))
