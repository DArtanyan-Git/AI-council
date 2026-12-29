"""Assemble the three concepts into self-contained HTML files. Usage: python build.py <folder with node_modules/@fontsource*>"""

import base64
import sys
from pathlib import Path

HERE = Path(__file__).parent
MODULES = Path(sys.argv[1]) / "node_modules"
CONCEPTS = {
    "a": ("concept-a-star-atlas", "Звёздный атлас", [("Old Standard TT", "@fontsource/old-standard-tt", "old-standard-tt", ["400"]), ("Golos Text Variable", "@fontsource-variable/golos-text", "golos-text", ["wght"])]),
    "b": ("concept-b-forest-council", "Лесной совет", [("Unbounded Variable", "@fontsource-variable/unbounded", "unbounded", ["wght"]), ("Onest Variable", "@fontsource-variable/onest", "onest", ["wght"])]),
    "c": ("concept-c-score", "Партитура", [("Geologica Variable", "@fontsource-variable/geologica", "geologica", ["wght"])]),
}
RANGE = {"cyrillic": "U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116", "latin": "U+0000-00FF,U+2000-206F,U+20AC,U+2212"}


def faces(fonts):
    for family, package, stem, weights in fonts:
        for weight in weights:
            for subset, span in RANGE.items():
                data = base64.b64encode((MODULES / package / "files" / f"{stem}-{subset}-{weight}-normal.woff2").read_bytes()).decode()
                span_w = "100 900" if weight == "wght" else weight
                yield f'@font-face{{font-family:"{family}";font-weight:{span_w};font-display:block;src:url(data:font/woff2;base64,{data}) format("woff2");unicode-range:{span}}}'


read = lambda name: (HERE / name).read_text(encoding="utf-8")
for key, (name, title, fonts) in CONCEPTS.items():
    html = (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>AI Council: {title}</title><style>{''.join(faces(fonts))}\n{read('core.css')}\n{read(key + '.css')}</style></head>"
            f"<body><script>{read('core.js')}\n{read(key + '.js')}</script></body></html>")
    (HERE.parent / f"{name}.html").write_text(html, encoding="utf-8", newline="\n")
    print(name, f"{len(html) // 1024} KB")
