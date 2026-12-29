"""Assemble the concepts into self-contained HTML files. Usage: npm ci && python build.py [hall|genies|a|b|c ...]

"hall" is the open build with the figures from hall/bodies.js. "genies" seats the Ywon characters
from characters/ (own licence, made by characters.mjs); a fork without that folder builds "hall" only.
"""

import base64
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
MODULES = HERE / "node_modules"
CONCEPTS = {
    "a": ("concept-a-star-atlas", "Звёздный атлас", [("Old Standard TT", "@fontsource/old-standard-tt", "old-standard-tt", ["400"]), ("Golos Text Variable", "@fontsource-variable/golos-text", "golos-text", ["wght"])]),
    "b": ("concept-b-forest-council", "Лесной совет", [("Unbounded Variable", "@fontsource-variable/unbounded", "unbounded", ["wght"]), ("Onest Variable", "@fontsource-variable/onest", "onest", ["wght"])]),
    "c": ("concept-c-score", "Партитура", [("Geologica Variable", "@fontsource-variable/geologica", "geologica", ["wght"])]),
}
CONCEPTS["hall"] = ("concept-b3-council-chamber", "Зал совета", CONCEPTS["b"][2])  # b2 stays as the "before" picture, its source is in git: 58fb509
CONCEPTS["genies"] = ("concept-b3-council-chamber-genies", "Зал совета", CONCEPTS["b"][2])
RANGE = {"cyrillic": "U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116", "latin": "U+0000-00FF,U+2000-206F,U+20AC,U+2212"}


def faces(fonts):
    for family, package, stem, weights in fonts:
        for weight in weights:
            for subset, span in RANGE.items():
                data = base64.b64encode((MODULES / package / "files" / f"{stem}-{subset}-{weight}-normal.woff2").read_bytes()).decode()
                span_w = "100 900" if weight == "wght" else weight
                yield f'@font-face{{font-family:"{family}";font-weight:{span_w};font-display:block;src:url(data:font/woff2;base64,{data}) format("woff2");unicode-range:{span}}}'


read = lambda name: (HERE / name).read_text(encoding="utf-8")


def bundle(cast):
    exe = next(MODULES.glob("@esbuild/*/esbuild.exe"), None) or next(MODULES.glob("@esbuild/*/bin/esbuild"))
    out = subprocess.run([exe, HERE / "hall" / "app.js", "--bundle", "--minify", "--format=iife", "--charset=utf8", "--legal-comments=inline",
                          f"--alias:council-cast=./hall/{cast}.js", "--loader:.glb=binary", "--loader:.webp=dataurl"], capture_output=True, check=True, cwd=HERE)
    return out.stdout.decode("utf-8").replace("</script", "<\\/script")


for key in sys.argv[1:] or [k for k in CONCEPTS if k != "genies" or (HERE.parents[2] / "characters" / "ywon.glb").exists()]:
    name, title, fonts = CONCEPTS[key]
    if key in ("hall", "genies"):
        css, js = "\n".join(map(read, ("core.css", "hall/palettes.css", "hall/hall.css"))), bundle("cast" if key == "genies" else "no-cast")
    else:
        css, js = read("core.css") + "\n" + read(key + ".css"), read("core.js") + "\n" + read(key + ".js")
    html = (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>AI Council: {title}</title><style>{''.join(faces(fonts))}\n{css}</style></head>"
            f"<body><script>{js}</script></body></html>")
    (HERE.parent / f"{name}.html").write_text(html, encoding="utf-8", newline="\n")
    print(name, f"{len(html) // 1024} KB")
