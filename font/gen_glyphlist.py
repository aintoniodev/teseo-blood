"""Genera `glyphlist.blood`: los nombres de la Adobe Glyph List que no están en las otras tablas de esta carpeta.

uso: python3 -I gen_glyphlist.py glyphlist.txt

`glyphlist.txt` es la de https://github.com/adobe-type-tools/agl-aglfn (versión 2.0). Se quedan fuera los nombres de varios
caracteres y los de uso privado, que no dicen qué carácter son."""
import os, re, sys

here = os.path.dirname(os.path.abspath(__file__))


def names(file, table):
    text = open(os.path.join(here, file), encoding="utf-8").read()
    return set(re.findall(r'"([^"]+)"', re.search(r"const %s: .*?= \[(.*?)\n\]" % table, text, re.S)[1]))


known = names("tables.blood", "STANDARD_STRINGS") | names("names.blood", "EXTRA_NAMES") | names("tables.blood", "SYMBOL_NAMES") | {"Euro", "nbspace"}
rows = []
for line in open(sys.argv[1], encoding="ascii"):
    if line[0] == "#" or ";" not in line: continue
    name, codes = line.strip().split(";")
    if " " in codes or 0xE000 <= int(codes, 16) <= 0xF8FF or name in known: continue
    assert re.fullmatch(r"[A-Za-z0-9]+", name)
    rows.append((name.encode(), int(codes, 16)))
rows.sort()
assert len({n for n, _ in rows}) == len(rows)


def lines(items, per):
    return "\n".join("    " + ", ".join(items[i:i + per]) + "," for i in range(0, len(items), per))


with open(os.path.join(here, "glyphlist.blood"), "w", encoding="utf-8") as out:
    out.write('''/// El resto de la Adobe Glyph List: los nombres que no están en `STANDARD_STRINGS`, `EXTRA_NAMES` ni `SYMBOL_NAMES`, por orden
/// de bytes, con su carácter. El cirílico, el hebreo y el árabe de las fuentes de Adobe van aquí (`afii10017`…).
///
/// Generado por `gen_glyphlist.py`. No se edita a mano. Copyright 2002-2019 Adobe, licencia BSD de tres cláusulas: el texto
/// está en `names.blood`.
namespace font

priv const GLYPH_LIST: [str; %d] = [
%s
]

/// El carácter de cada nombre de `GLYPH_LIST`.
priv const GLYPH_LIST_CODES: [u16; %d] = [
%s
]
''' % (len(rows), lines(['"%s"' % n.decode() for n, _ in rows], 8), len(rows), lines(["0x%x" % c for _, c in rows], 12)))
print(len(rows))
