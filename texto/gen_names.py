#!/usr/bin/env python3
"""Genera `names.blood` a partir de la tabla `EXTRA_NAMES` de `src/text/unicode.rs`.

`python3 -I texto/gen_names.py RUTA/src/text/unicode.rs > texto/names.blood`
"""
import re
import sys

source = open(sys.argv[1], encoding="utf-8").read()
start = source.index('const EXTRA_NAMES: &str = "\\') + len('const EXTRA_NAMES: &str = "\\')
table = source[start:source.index('";', start)].replace("\\\n", "")
words = table.split()
pairs = {}
for name, code in zip(words[::2], words[1::2]):
    pairs.setdefault(name, int(code, 16))  # el primero gana, como `entry().or_insert`
# La licencia de la tabla va con ella.
notice = source[source.index("// Adobe Glyph List (extracto)"):source.index("/// Nombres de la Adobe Glyph List que no cubre")]

names = sorted(pairs, key=lambda n: n.encode())
print("/// Generado por `gen_names.py` desde `src/text/unicode.rs`; no se edita a mano.")
print("namespace texto")
print()
print(notice.rstrip())
print()
print("/// Nombres de la Adobe Glyph List que no cubre `font.name_to_unicode`, ordenados por sus bytes.")
print(f"const EXTRA_NAMES: [str; {len(names)}] = [")
for i in range(0, len(names), 8):
    print("    " + " ".join(f'"{n}",' for n in names[i:i + 8]))
print("]")
print()
print("/// El código de cada nombre de `EXTRA_NAMES`.")
print(f"const EXTRA_CODES: [u32; {len(names)}] = [")
for i in range(0, len(names), 10):
    print("    " + " ".join(f"0x{pairs[n]:x}," for n in names[i:i + 10]))
print("]")
