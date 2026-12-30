"""Genera `adobe_data.blood`: los CMap predefinidos de Adobe (https://github.com/adobe-type-tools/cmap-resources, licencia BSD de
tres cláusulas, en NOTICE), cada uno como sus diferencias con otro, comprimidos y en base64.

uso: python3 -I gen_adobe.py /ruta/a/cmap-resources [CARPETA_DE_SALIDA]

Los de Unicode van todos por su código UTF-16: los UTF-8 y UTF-32 de una colección dicen lo mismo que su UTF-16 y solo cambia cómo
se lee el código. No se edita a mano.
"""
import base64, glob, os, re, sys, zlib

ORDEN = {"Japan1": 1, "GB1": 2, "CNS1": 3, "Korea1": 4, "KR": 5}


def lee(ruta):
    t = re.sub(r"%.*", "", open(ruta, encoding="latin1").read())

    def bloques(que, n):
        for b in re.findall(f"begin{que}(.*?)end{que}", t, re.S):
            w = b.split()
            assert len(w) % n == 0
            yield from (w[i:i + n] for i in range(0, len(w), n))
    cod = lambda s: (len(s) // 2 - 1, int(s[1:-1], 16))
    tramos = lambda que: [(*cod(a), cod(b)[1], int(c)) for a, b, c in bloques(que + "range", 3)] + [(*cod(a), cod(a)[1], int(c)) for a, c in bloques(que + "char", 2)]
    padre = re.search(r"/(\S+)\s+usecmap", t)
    return padre and padre[1], [(*cod(a), cod(b)[1]) for a, b in bloques("codespacerange", 2)], tramos("cid"), tramos("notdef")


def varint(n):
    o = b""
    while n > 127:
        o += bytes([n & 127 | 128])
        n >>= 7
    return o + bytes([n])


zigzag = lambda n: varint(2 * n if n >= 0 else -2 * n - 1)


def columnas(tramos, fijo):
    """Primero dónde empieza cada tramo (desde el final del anterior), luego cuánto mide y luego su CID: por columnas se comprime mejor."""
    A, B, C, pl, pe, pc = b"", b"", b"", 0, 0, 0
    for l, a, b, c in tramos:
        A += varint(l - pl) + varint(a - (pe if l == pl else 0))
        B += varint(b - a)
        C += zigzag(c - pc)
        pl, pe, pc = l, b, c if fijo else c + b - a + 1
    return varint(len(tramos)) + A + B + C


def main():
    raiz, salida = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.abspath(__file__))
    T = {}
    for d in ("Adobe-Japan1-7", "Adobe-GB1-6", "Adobe-CNS1-7", "Adobe-Korea1-2", "Adobe-KR-9"):
        for f in sorted(glob.glob(f"{raiz}/{d}/CMap/*")):
            n = os.path.basename(f)
            if not n.startswith("Adobe-"):
                T[n] = (ORDEN[d.split("-")[1]], *lee(f))

    def forma(n):
        return 0 if not n.startswith("Uni") else 8 if "UTF8" in n else 32 if "UTF32" in n else 16

    def u16(l, c, f):
        if f in (0, 16):
            return l, c
        e = c.to_bytes(l, "big").decode("utf-8" if f == 8 else "utf-32-be").encode("utf-16-be")
        return len(e), int.from_bytes(e, "big")

    todo = {}

    def entero(n):
        if n not in todo:
            _, padre, _, cid, _ = T[n]
            d = dict(entero(padre)) if padre else {}
            for l, a, b, c in cid:
                for i in range(b - a + 1):
                    d[u16(l, a + i, forma(n))] = c + i
            todo[n] = d
        return todo[n]

    def espacios(n):
        _, padre, e, _, nada = T[n]
        if forma(n):
            return [(2, 0, 0xd7ff), (4, 0xd800dc00, 0xdbffdfff), (2, 0xe000, 0xffff)], [(2, 0, 31, 1)]
        return (e or espacios(padre)[0], nada or espacios(padre)[1]) if padre else (e, nada)

    def base(n):
        b = n[:-1]
        if n.startswith("Uni"):
            v = n[-1]
            for a, z in (("UniJISPro-UCS2-HW-V", "UniJIS-UCS2-HW-V"), ("UniJISPro-UCS2-V", "UniJIS-UCS2-V"), ("UniJISPro-UTF8-V", "UniJIS-UTF16-V"),
                         ("UniJISX02132004-UTF32-" + v, "UniJIS2004-UTF16-" + v), ("UniJISX0213-UTF32-" + v, "UniJIS-UTF16-" + v), ("UniJIS-UCS2-HW-" + v, "UniJIS-UCS2-" + v)):
                if n == a:
                    return z
            if forma(n) in (8, 32):
                return re.sub("UTF8|UTF32", "UTF16", n)
            if n[-1] == "H" and "UCS2" in n:
                return n.replace("UCS2", "UTF16")
            if n == "UniJIS2004-UTF16-H":
                return "UniJIS-UTF16-H"
        if n == "V" or n.endswith("-V"):
            return b + "H"
        return {"GBKp-EUC-H": "GBK-EUC-H", "GBpc-EUC-H": "GB-EUC-H", "GBTpc-EUC-H": "GBT-EUC-H", "HKdlb-B5-H": "HKdla-B5-H", "HKm471-B5-H": "HKm314-B5-H",
                "GBK2K-H": "GBK-EUC-H", "KSCms-UHC-HW-H": "KSCms-UHC-H", "UniAKR-UTF16-H": None}.get(n)

    def tramos(n):
        yo, b = entero(n), base(n)
        suyo = entero(b) if b else {}
        o = []
        for k in sorted(yo.keys() | suyo.keys()):
            c = yo.get(k, 0)                    # un código que el otro tenía y este no: sin letra
            if b and suyo.get(k) == c or not b and c == 0:
                continue
            l, a = k
            if o and o[-1][0] == l and o[-1][2] + 1 == a and c and o[-1][3] and o[-1][3] + a - o[-1][1] == c:
                o[-1][2] = a
            else:
                o.append([l, a, a, c])
        return o

    nombres, indice, blobs, vistos = list(T), [], [], {}
    for n in nombres:
        b, r = base(n), tramos(n)
        assert b is None or b in T
        ns, nn = espacios(n)
        k = varint(len(ns)) + b"".join(varint(l) + a.to_bytes(4, "big") + z.to_bytes(4, "big") for l, a, z in ns) + columnas(r, False) + columnas(sorted(nn), True)
        k = base64.b64encode(zlib.compress(k, 9)).decode()
        i = vistos.setdefault(k, len(blobs))
        if i == len(blobs):
            blobs.append(k)
        indice.append("%s %d %d %d %d" % (n, T[n][0], forma(n), i, nombres.index(b) if b else 999))
    t = ["/// Los CMap predefinidos de Adobe (cmap-resources). Copyright 1990-2023 Adobe, licencia BSD de tres cláusulas: está en NOTICE.", "///",
         "/// Generado con `gen_adobe.py`. No se edita a mano.", "namespace pdffonts", "",
         "/// Uno por línea: nombre, colección, forma del código (8, 16 y 32, los de Unicode), bloque de datos y línea de aquel del que parte (999, ninguno).",
         "fn adobe_names() -> [u8] from {} {", '    b"', *indice, '"', "}", "", "fn adobe_count() -> u64 { %d }" % len(indice), ""]
    for i, k in enumerate(blobs):
        t += ["priv fn adobe_%d() -> [u8] from {} {" % i, '    b"', *(k[j:j + 120] for j in range(0, len(k), 120)), '"', "}", ""]
    t += ["fn adobe_block(i: u64) -> [u8] from {} {", "    match i {", *("        %d => adobe_%d()" % (i, i) for i in range(len(blobs))), '        _ => b""', "    }", "}", ""]
    with open(os.path.join(salida, "adobe_data.blood"), "w") as f:
        f.write("\n".join(t))
    print(len(T), "CMaps,", len(blobs), "bloques,", sum(map(len, blobs)), "bytes en base64")
    for i, k in sorted(enumerate(blobs), key=lambda x: -len(x[1]))[:14]: print(len(k), [l.split()[0] for l in indice if int(l.split()[3]) == i][:3])


main()
