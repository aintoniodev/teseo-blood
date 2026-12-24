"""Genera `tables.blood`, `serif_data.blood` y `gyre_data.blood` a partir de las fuentes de Rust.

uso: python3 -I gen_tables.py /ruta/al/repositorio/de/teseo [CARPETA_DE_SALIDA]

No se editan a mano. La comparación `comparar charstrings` vuelca todas las tablas y las compara con las de Rust.
"""
import base64, os, re, sys

repo = sys.argv[1]
out = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.abspath(__file__))


def read(name):
    with open(os.path.join(repo, "src/fonts", name), encoding="utf-8") as f:
        return f.read()


def strip_comments(s):
    return re.sub(r"//[^\n]*", "", s)


def body(src, name):
    """El literal que sigue a `const NAME: TIPO =`, con los corchetes equilibrados."""
    m = re.search(r"\bconst %s\s*:\s*[^=]*=\s*" % name, src)
    assert m, name
    i = m.end()
    while src[i] in "& \n":
        i += 1
    if src[i] == '"':
        j = src.index('";', i)
        # La barra al final de línea se come el salto y la sangría.
        return re.sub(r"\\\n\s*", "", src[i + 1:j])
    depth, j = 0, i
    while True:
        if src[j] in "[(":
            depth += 1
        elif src[j] in "])":
            depth -= 1
            if depth == 0:
                return src[i + 1:j]
        j += 1


def ints(s):
    return [int(x, 0) for x in re.findall(r"-?(?:0x[0-9a-fA-F]+|\d+)", strip_comments(s))]


def array(name, ty, values, pub=False, per=16):
    lines = [", ".join(values[i:i + per]) for i in range(0, len(values), per)]
    return "%sconst %s: [%s; %d] = [\n    %s,\n]\n" % (
        "pub " if pub else "priv ", name, ty, len(values), ",\n    ".join(lines))


def numbers(name, ty, values, pub=False):
    return array(name, ty, [str(v) for v in values], pub)


def strings(name, values, pub=False):
    assert all('"' not in v and "\\" not in v and "$" not in v for v in values)
    return array(name, "str", ['"%s"' % v for v in values], pub, 10)


enc, met, ding, std = read("encoding.rs"), read("metrics.rs"), read("dingbats.rs"), read("standard.rs")
parts = [
    "/// Tablas de `encoding.rs`, `metrics.rs`, `dingbats.rs` y `standard.rs`.\n"
    "///\n"
    "/// Generado por `python3 -I gen_tables.py REPOSITORIO`. No se edita a mano.\n"
    "///\n"
    "/// Los nombres y códigos Unicode proceden de la Adobe Glyph List (Copyright 2002-2019 Adobe, licencia BSD de tres\n"
    "/// cláusulas; el texto está en `encoding.rs`); los anchos, de los AFM «Core 14» de Adobe (ver NOTICE).\n"
    "namespace font\n"
]

names = body(enc, "STANDARD_STRINGS").split(" ")
assert len(names) == 228
parts.append(strings("STANDARD_STRINGS", names))
uni = ints(body(enc, "STANDARD_UNICODE"))
assert len(uni) == 228
parts.append(numbers("STANDARD_UNICODE", "u16", uni))
high = ints(body(enc, "STANDARD_HIGH"))
assert len(high) == 54
parts.append(numbers("STANDARD_HIGH", "u8", high))
mac = ints(body(enc, "MAC_ROMAN_HIGH"))
assert len(mac) == 128
parts.append(numbers("MAC_ROMAN_HIGH", "u16", mac))
# En `win_ansi_unicode` la tabla es local.
win = ints(body(enc, "HIGH"))
assert len(win) == 32
parts.append(numbers("WIN_ANSI_HIGH", "u16", win))

afm = re.findall(r'"([^"]*)"', body(met, "NAMES"))
assert len(afm) == 315 and afm == sorted(afm)
parts.append(strings("NAMES", afm, True))
for t in ["TIMES_ROMAN", "TIMES_BOLD", "TIMES_ITALIC", "TIMES_BOLD_ITALIC", "HELVETICA_BOLD"]:
    w = ints(body(met, t))
    assert len(w) == 315, t
    parts.append(numbers(t, "u16", w, True))


def rows(src, name, n):
    found = re.findall(r'\(\s*(-?(?:0x[0-9a-fA-F]+|\d+))\s*,\s*"([^"]*)"\s*,\s*(\d+)\s*,?\s*\)', body(src, name))
    assert len(found) == n, (name, len(found))
    return [int(r[0], 0) for r in found], [r[1] for r in found], [int(r[2]) for r in found]


for t, n, ty in [("SYMBOL", 190, "i16"), ("DINGBATS", 13, "u8")]:
    codes, nm, widths = rows(met, t, n)
    parts.append(numbers(t + "_CODES", ty, codes, True))
    parts.append(strings(t + "_NAMES", nm, True))
    parts.append(numbers(t + "_WIDTHS", "u16", widths, True))

# Los polígonos de ZapfDingbats: puntos seguidos y dónde acaba cada fila.
shapes = strip_comments(body(ding, "SHAPES"))
points, ends = [], []
for poly in re.findall(r"&\[(.*?)\]", shapes, re.S):
    for x, y in re.findall(r"\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)", poly):
        points.append((int(x), int(y)))
    ends.append(len(points))
assert len(ends) == 13, len(ends)
parts.append(numbers("SHAPE_X", "i16", [p[0] for p in points]))
parts.append(numbers("SHAPE_Y", "i16", [p[1] for p in points]))
parts.append(numbers("SHAPE_ENDS", "u16", ends))
dw = ints(body(ding, "WIDTHS"))
assert len(dw) == 256
parts.append(numbers("DINGBAT_CODE_WIDTHS", "u16", dw, True))
cx, cy, r = [s.strip() for s in re.search(r"const CIRCLE: \(f64, f64, f64\) = \(([^)]*)\)", ding).group(1).split(",")]
kappa = re.search(r"const KAPPA: f64 = ([\d.]+);", ding).group(1)
parts.append("priv const CIRCLE_X: f64 = %s\npriv const CIRCLE_Y: f64 = %s\npriv const CIRCLE_R: f64 = %s\n"
             "priv const KAPPA: f64 = %s\n" % (cx, cy, r, kappa))

# Las letras griegas de Symbol.
for t in ["UPPER", "LOWER"]:
    letters = re.search(r'const %s: &str = "([^"]*)";' % t, std).group(1)
    assert len(letters) == 26
    parts.append(numbers("SYMBOL_" + t, "u16", [ord(c) for c in letters]))

with open(os.path.join(out, "tables.blood"), "w", encoding="utf-8") as f:
    f.write("\n".join(parts))

# Las fuentes que Rust incluye con `include_bytes!` (salvo Liberation Sans, que está en `liberation_data.blood`), en
# base64: un `b"…"` con bytes no ASCII no es un literal estático.
def encoded(path):
    with open(os.path.join(repo, "assets", path), "rb") as f:
        text = base64.b64encode(f.read()).decode()
    return "\n".join(text[i:i + 120] for i in range(0, len(text), 120))


def embedded(name, doc, path):
    return """priv fn %s_encoded() -> [u8] from {} {
    b"
%s
"
}

/// %s
pub fn %s(a: mem.Arena) -> [u8] from {} needs { mem.Mem } {
    unbase64(a, %s_encoded())
}
""" % (name, encoded(path), doc, name, name)


def data_file(out_name, head, faces):
    with open(os.path.join(out, out_name), "w") as f:
        f.write(head + """///
/// En base64, como `liberation_data.blood`. Generado por `python3 -I gen_tables.py REPOSITORIO`. No se edita a mano.
namespace font

""" + "\n".join(embedded(*face) for face in faces))


data_file("serif_data.blood",
          "/// TeseoSerif (`assets/liberation-serif/`, recorte de Liberation Serif, licencia OFL).\n",
          [("teseo_serif", "Los bytes de la fuente de repuesto con remates, descodificados en la arena.",
            "liberation-serif/TeseoSerif.ttf")])

GYRE = [("termes_regular", "TeseoTermes-Regular"), ("termes_bold", "TeseoTermes-Bold"),
        ("termes_italic", "TeseoTermes-Italic"), ("termes_bold_italic", "TeseoTermes-BoldItalic"),
        ("heros_bold", "TeseoSans-Bold"), ("condensed_regular", "TeseoCondensed-Regular"),
        ("condensed_bold", "TeseoCondensed-Bold")]
data_file("gyre_data.blood",
          "/// Recortes de TeX Gyre (`assets/tex-gyre/`, licencia GUST): OpenType con CFF, comprimidos con zlib.\n",
          [(fn, "El recorte `%s`, todavía comprimido." % face, "tex-gyre/%s.otf.z" % face) for fn, face in GYRE])
print("tables.blood, serif_data.blood y gyre_data.blood en", out)
