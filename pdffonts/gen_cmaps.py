"""Genera `predefined_data.blood` con las tablas comprimidas de `assets/cmaps`, en base64.

uso: python3 -I gen_cmaps.py /ruta/al/repositorio/de/teseo [CARPETA_DE_SALIDA]

No se edita a mano. Las tablas se siguen inflando al pedirlas, como en Rust.
"""
import base64, os, sys

repo = sys.argv[1]
out = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.abspath(__file__))

text = [
    "/// Tablas comprimidas de los CMap predefinidos (`assets/cmaps`), que Rust incluye con `include_bytes!`.",
    "///",
    "/// Generado con `gen_cmaps.py`. No se edita a mano.",
    "namespace pdffonts",
    "",
]
for name in ("sjis", "gbk", "big5", "uhc"):
    with open(os.path.join(repo, "assets/cmaps", name + ".bin"), "rb") as f:
        data = base64.b64encode(f.read()).decode()
    lines = [data[i:i + 120] for i in range(0, len(data), 120)]
    text.append("priv fn packed_%s() -> [u8] from {} {" % name)
    text.append('    b"')
    text.extend(lines)
    text.append('"')
    text.append("}")
    text.append("")

with open(os.path.join(out, "predefined_data.blood"), "w") as f:
    f.write("\n".join(text))
