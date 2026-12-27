"""Genera `cursor_data.blood`: los recortes de TeX Gyre Cursor, el diseño de Courier.

El recorte lo hace `assets/tex-gyre/recortar.py` del repositorio, con los mismos caracteres que las otras TeX Gyre: solo
contornos, sin indicaciones de ajuste ni subrutinas, y otro nombre (GUST Font License: ver `cursor_licencia.txt`).

Uso: python3 -I gen_cursor.py REPOSITORIO CARPETA_CON_LOS_ORIGINALES
"""
import base64
import hashlib
import importlib.util
import os
import sys
import zlib

FACES = [("cursor_regular", "texgyrecursor-regular", "TeseoCursor-Regular"),
         ("cursor_bold", "texgyrecursor-bold", "TeseoCursor-Bold"),
         ("cursor_italic", "texgyrecursor-italic", "TeseoCursor-Italic"),
         ("cursor_bold_italic", "texgyrecursor-bolditalic", "TeseoCursor-BoldItalic")]

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("recortar", os.path.join(sys.argv[1], "assets/tex-gyre/recortar.py"))
cutter = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(cutter)

head = ["/// Recortes de TeX Gyre Cursor (GUST Font License, en `cursor_licencia.txt`): OpenType con CFF, comprimidos con zlib.",
        "///",
        "/// Son obras modificadas y por eso llevan otro nombre. En base64, como `gyre_data.blood`. Generado por",
        "/// `python3 -I gen_cursor.py REPOSITORIO ORIGINALES`. No se edita a mano. SHA-256 de los originales:",
        "///"]
parts = []
for fn, source, name in FACES:
    with open(os.path.join(sys.argv[2], source + ".otf"), "rb") as f:
        data = f.read()
    font, count = cutter.cut(data, name)
    packed = zlib.compress(font, 9)
    text = base64.b64encode(packed).decode()
    lines = "\n".join(text[i:i + 120] for i in range(0, len(text), 120))
    head.append("/// - `%s.otf`: %s" % (source, hashlib.sha256(data).hexdigest()))
    parts.append("""priv fn %s_encoded() -> [u8] from {} {
    b"
%s
"
}

/// El recorte `%s`, todavía comprimido.
pub fn %s(a: mem.Arena) -> [u8] from {} needs { mem.Mem } {
    unbase64(a, %s_encoded())
}
""" % (fn, lines, name, fn, fn))
    print(name, count, "glifos,", len(font), "bytes,", len(packed), "comprimidos")
with open(os.path.join(here, "cursor_data.blood"), "w") as f:
    f.write("\n".join(head) + "\nnamespace font\n\n" + "\n".join(parts))
