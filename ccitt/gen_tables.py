"""Genera `tables.blood` (listas de códigos y sus LUT) desde `src/filters/ccitt/tables.rs`.

uso: python3 -I gen_tables.py TABLES_RS > tables.blood
"""
import re, sys

LUT_BITS = 13
src = open(sys.argv[1], encoding="utf-8").read()

def codes(name):
    body = re.search(r"const %s: \[&str; (\d+)\] = \[(.*?)\];" % name, src, re.S)
    out = re.findall(r'"([01]+)"', body.group(2))
    assert len(out) == int(body.group(1))
    return out

white, black, extended = codes("WHITE_CODES"), codes("BLACK_CODES"), codes("EXTENDED_CODES")

def build(colour):
    table = [0] * (1 << LUT_BITS)
    def insert(code, run):
        shift = LUT_BITS - len(code)
        for j in range(1 << shift):
            table[(int(code, 2) << shift) + j] = run << 4 | len(code)
    for i, c in enumerate(colour):
        insert(c, i if i < 64 else (i - 63) * 64)
    for i, c in enumerate(extended):
        insert(c, 1792 + 64 * i)
    return table

print("""// Generado por gen_tables.py desde src/filters/ccitt/tables.rs; no editar.
namespace ccitt

/// Bits del código más largo.
pub const LUT_BITS: u32 = %d
""" % LUT_BITS)
for name, doc, values in [("WHITE_CODES", "Los códigos en texto, por longitud: 0..=63 y después 64, 128… hasta 1728.", white),
                          ("BLACK_CODES", "Los del negro, en el mismo orden.", black),
                          ("EXTENDED_CODES", "Relleno extendido, común a los dos colores: 1792, 1856… 2560.", extended)]:
    print("/// %s\npub const %s: [str; %d] = [" % (doc, name, len(values)))
    for i in range(0, len(values), 8):
        print("    " + " ".join('"%s",' % v for v in values[i:i + 8]))
    print("]\n")
for name, values in [("WHITE", build(white)), ("BLACK", build(black))]:
    print("/// Por cada prefijo de `LUT_BITS` bits: longitud del código en los 4 bits bajos y carrera en los demás; cero es un\n/// código que no existe.")
    print("pub const %s: [u16; %d] = [" % (name, len(values)))
    for i in range(0, len(values), 16):
        print("    " + " ".join("%d," % v for v in values[i:i + 16]))
    print("]\n")
