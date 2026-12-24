"""Compara `comparar shading` (Blood) con `referencia shading` (Rust) byte a byte.

uso: python3 -I shading.py BLOOD RUST [CARPETA_DE_PDF...] [--seed 1] [--jobs 2] [--scale 1.0]

Casos: los sombreados de los PDF de las carpetas (los localiza `RUST shading-list`; de los documentos con miles se toma
una muestra), sombreados generados de los siete tipos, sus mutaciones y truncamientos, mallas de tipo 5 grandes que se
diezman, y los almacenes, el diezmado y la geometría llamados directamente. De cada uno salen el error o todo lo leído:
fondo y caja, los vértices de cada almacén con sus bits, la disposición interna del compacto y sus accesos, lo diezmado
con poco sitio y los colores en una rejilla con NaN, infinitos y geometría degenerada.
"""
import argparse, collections, concurrent.futures as cf, math, os, random, re, struct, subprocess, tempfile, time, zlib, base64

INF, NAN = float("inf"), float("nan")

def u32(n):
    return struct.pack("<I", n)

def u64(n):
    return struct.pack("<Q", n)

def f64(x):
    return struct.pack("<d", x)

def blob(b):
    return u32(len(b)) + b

def case(kind, body):
    return kind + blob(body)

# PDF.

def num(x):
    if isinstance(x, bool):
        return b"true" if x else b"false"
    if isinstance(x, int):
        return b"%d" % x
    if not math.isfinite(x):
        return b"1" + b"0" * 400 + b".0" if x > 0 else b"-1" + b"0" * 400 + b".0" if x < 0 else b"null"
    s = "%.17g" % x
    if "e" in s:
        s = ("%.400f" % x).rstrip("0")
        if s.endswith("."):
            s += "0"
    return s.encode()

def ser(v):
    if v is None:
        return b"null"
    if isinstance(v, bytes):
        return v
    if isinstance(v, str):
        return b"/" + v.encode()
    if isinstance(v, (bool, int, float)):
        return num(v)
    if isinstance(v, list):
        return b"[" + b" ".join(ser(x) for x in v) + b"]"
    return b"<<" + b" ".join(b"/" + k.encode() + b" " + ser(x) for k, x in v.items()) + b">>"

def ref(n):
    return b"%d 0 R" % n

def pdf(objects):
    """`objects`: lista de `(valor, flujo o None)`; el primero es el sombreado."""
    n = len(objects)
    tail = [({"Type": "Catalog", "Pages": ref(n + 2)}, None), ({"Type": "Pages", "Kids": [], "Count": 0}, None)]
    out = bytearray(b"%PDF-1.7\n")
    at = []
    for i, (value, stream) in enumerate(objects + tail):
        at.append(len(out))
        out += b"%d 0 obj\n" % (i + 1)
        if stream is None:
            out += ser(value)
        else:
            value = dict(value)
            value.setdefault("Length", len(stream))
            out += ser(value) + b"\nstream\n" + stream + b"\nendstream"
        out += b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(at) + 1)
    for o in at:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<</Size %d /Root %d 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(at) + 1, n + 1, x)
    return case(b"P", bytes(out))

# Piezas de los diccionarios.

def value(r):
    return r.choice([0.0, 1.0, -1.0, 0.5, 2.0, 100.0, -100.0, 1e-9, 1e12, 3, 7, r.uniform(-10, 10),
                     r.uniform(-1000, 1000), r.random()])

def odd_value(r):
    return r.choice([NAN, INF, -INF, 1e300, -1e300, 1e-300, "x", [], None, True, {}, value(r)])

def exp_fn(r, comps, outputs=None):
    n = comps if outputs is None else outputs
    d = {"FunctionType": 2, "Domain": [0, 1], "N": r.choice([1, 1.0, 2, 0.5, 3.3]),
         "C0": [r.random() for _ in range(n)], "C1": [r.random() for _ in range(n)]}
    if r.random() < 0.2:
        d["Range"] = [0, 1] * n
    return d

def type4(r, inputs, outputs):
    ops = [b"0.5 mul", b"1 exch sub", b"dup mul", b"abs", b"360 mul sin", b"sqrt", b"neg 1 add"]
    body = b"{ "
    if inputs == 2:
        body += r.choice([b"add 2 div ", b"mul ", b"exch pop ", b"sub abs "])
    for i in range(outputs):
        body += (b"dup " if i + 1 < outputs else b"") + r.choice(ops) + b" " + (b"exch " if i + 1 < outputs else b"")
    body += b"}"
    d = {"FunctionType": 4, "Domain": [0, 1] * inputs, "Range": [0, 1] * outputs}
    return d, body

def functions(r, objects, inputs, comps):
    """Devuelve el valor de /Function, añadiendo a `objects` lo que haga falta (desde el objeto 2)."""
    def add(d, stream=None):
        objects.append((d, stream))
        return ref(len(objects) + 1)
    k = r.random()
    if inputs == 1 and k < 0.45:
        return add(exp_fn(r, comps)) if r.random() < 0.5 else exp_fn(r, comps)
    if inputs == 1 and k < 0.6:
        return {"FunctionType": 3, "Domain": [0, 1], "Functions": [exp_fn(r, comps), exp_fn(r, comps)],
                "Bounds": [r.random()], "Encode": [0, 1, 0, 1] if r.random() < 0.9 else [0, 1, 1, 0]}
    if inputs == 1 and k < 0.75:
        return [exp_fn(r, comps, 1) for _ in range(comps)]
    if k < 0.97:
        if r.random() < 0.3:
            return [add(*type4(r, inputs, 1)) for _ in range(comps)]
        return add(*type4(r, inputs, comps))
    return r.choice([exp_fn(r, 3 - (comps == 3) * 1), "x", [], None, 3, [exp_fn(r, 1, 1)] * 2])

def add_object(objects, d, stream=None):
    """Añade un objeto (desde el 2) y devuelve su referencia."""
    objects.append((d, stream))
    return ref(len(objects) + 1)

def white(r):
    return r.choice([[0.9505, 1.0, 1.089], [0.9505, 1.0, 1.089], [0.9642, 1, 0.8249], [1, 1, 1], [0.3, 1, 2.5],
                     [r.uniform(0.2, 1.5), 1, r.uniform(0.2, 1.5)], [0, 0, 0], [1, 0, 1], [-1, 1, 1], [1, 1], "x"])

def calibrated(r, gray):
    d = {"WhitePoint": white(r)} if r.random() < 0.97 else {}
    if r.random() < 0.6:
        g = lambda: r.choice([1, 2.2, 1.8, r.uniform(0.3, 4), 1, 0, -1, "x"])
        d["Gamma"] = g() if gray else [g() for _ in range(3 if r.random() < 0.95 else 2)]
    if not gray and r.random() < 0.6:
        d["Matrix"] = r.choice([[0.4124, 0.2126, 0.0193, 0.3576, 0.7152, 0.1192, 0.1805, 0.0722, 0.9505],
                                [r.uniform(-1, 2) for _ in range(9)], [1, 0, 0, 0, 1, 0, 0, 0, 1], [1, 2], [NAN] * 9])
    return d

def base_space(r, objects, deep=False):
    """Un espacio que puede ser base de índices o alternativa de tinta, y sus componentes."""
    k = r.randrange(9)
    if k == 0:
        return "DeviceRGB", 3
    if k == 1:
        return "DeviceGray", 1
    if k == 2:
        return "DeviceCMYK", 4
    if k == 3:
        return ["CalGray", calibrated(r, True)], 1
    if k == 4:
        return ["CalRGB", calibrated(r, False)], 3
    if k == 5:
        d = {"WhitePoint": white(r)}
        if r.random() < 0.6:
            d["Range"] = r.choice([[-100, 100, -100, 100], [-128, 127, -128, 127], [0, 1, 0, 1], [1, 0, 0, 1]])
        return ["Lab", d], 3
    if k in (6, 7):
        n = r.choice([1, 3, 4, 4, 3, 1, 2])
        d = {"N": n}
        if r.random() < 0.2:
            d["Alternate"] = r.choice(["DeviceCMYK", "DeviceRGB", "DeviceGray", "Pattern", "x", 3])
        return ["ICCBased", add_object(objects, d, b"")], n
    if deep:
        return "DeviceCMYK", 4
    return tint_space(r, objects)

def tint_space(r, objects):
    alternate, n = base_space(r, objects, True)
    if r.random() < 0.6:
        name = r.choice(["Spot", "Spot", "All", "None", "Black", "Cyan"])
        fn = exp_fn(r, n)
        return ["Separation", name, alternate, add_object(objects, fn) if r.random() < 0.3 else fn], 1
    k = r.choice([1, 2, 2, 3, 4, 5, 6])
    names = [r.choice(["Cyan", "Magenta", "Yellow", "Black", "Spot", "None"]) for _ in range(k)]
    body = b"{ " + b"add " * (k - 1) + b"%d div " % k
    for i in range(n):
        body += (b"dup " if i + 1 < n else b"") + r.choice([b"0.5 mul", b"1 exch sub", b"dup mul"]) + b" "
        body += b"exch " if i + 1 < n else b""
    fn = add_object(objects, {"FunctionType": 4, "Domain": [0, 1] * k, "Range": [0, 1] * n}, body + b"}")
    return ["DeviceN", names, alternate, fn], k

def color_space(r, objects):
    """El valor de /ColorSpace y cuántos componentes toman sus colores."""
    k = r.random()
    if k < 0.3:
        return "DeviceRGB", 3
    if k < 0.45:
        return "DeviceGray", 1
    if k < 0.55:
        return "DeviceCMYK", 4
    if k < 0.7:
        base, n = base_space(r, objects)
        hival = r.choice([0, 1, 3, 15, 255, 256, -1])
        size = max(0, (hival + 1) * n + r.choice([0, 0, 0, 0, -1, 2]))
        table = bytes(r.randrange(256) for _ in range(min(size, 1600)))
        lookup = b"<" + table.hex().encode() + b">"
        if r.random() < 0.2:
            lookup = add_object(objects, {}, table)
        return ["Indexed", base, hival, lookup], 1
    if k < 0.95:
        return base_space(r, objects) if r.random() < 0.7 else tint_space(r, objects)
    return r.choice([("G", 1), ("RGB", 3), ("CMYK", 4), ("Pattern", 3), (["Pattern"], 3), (["CalRGB", {}], 3),
                     (["Indexed", "Pattern", 1, b"<0000>"], 1), (5, 3), ([], 3), (["ICCBased", ref(99)], 3)])

def common(r, comps, d):
    if r.random() < 0.25:
        d["Background"] = [r.random() for _ in range(comps if r.random() < 0.85 else r.randrange(5))]
    if r.random() < 0.25:
        d["BBox"] = [value(r) for _ in range(4 if r.random() < 0.85 else r.randrange(6))]
    return d

def gradient(r, kind):
    objects = []
    cs, comps = color_space(r, objects)
    d = {"ShadingType": kind, "ColorSpace": cs}
    if kind == 1:
        if r.random() < 0.6:
            d["Domain"] = r.choice([[0, 1, 0, 1], [-1, 1, -2, 2], sorted([value(r), value(r)]) + sorted([value(r), value(r)]),
                                    [value(r) for _ in range(4)], [1, 0, 0, 1], [0, 1]])
        if r.random() < 0.5:
            d["Matrix"] = [value(r) for _ in range(6 if r.random() < 0.9 else 5)]
        d["Function"] = functions(r, objects, 2, comps)
    else:
        n = 4 if kind == 2 else 6
        c = [value(r) for _ in range(n)]
        if kind == 3 and r.random() < 0.93:
            c[2], c[5] = abs(c[2]), abs(c[5])
        degenerate = r.random()
        if degenerate < 0.08:
            c[n // 2:] = c[:n // 2]
        elif degenerate < 0.2 and kind == 3:
            c = r.choice([[0, 0, 0, 0, 0, 10], [0, 0, 10, 0, 0, 1], [0, 0, 1, 10, 0, 1], [0, 0, 0, 10, 0, 10],
                          [0, 0, 5, 3, 4, 10], [0, 0, -1, 1, 0, 2], [0, 0, 1, 0, 0, 1], [0, 0, 2, 1, 0, 1]])
        elif degenerate < 0.27:
            c[r.randrange(n)] = odd_value(r)
        elif degenerate < 0.3:
            c = c[:r.randrange(n)]
        d["Coords"] = c
        if r.random() < 0.4:
            d["Domain"] = r.choice([[0, 1], [0, 1], [-1, 2], [0, 100], [1, 0], sorted([value(r), value(r)]),
                                    [value(r), value(r)], [2, 2], [0]])
        if r.random() < 0.7:
            d["Extend"] = r.choice([[True, True], [False, True], [True, False], [False, False], [1, 0], [True]])
        d["Function"] = functions(r, objects, 1, comps)
    common(r, comps, d)
    if r.random() < 0.08:
        key = r.choice(list(d))
        if r.random() < 0.5:
            del d[key]
        else:
            d[key] = odd_value(r)
    if r.random() < 0.02:
        d["ShadingType"] = r.choice([0, 8, -1, 2.5, "x"])
    return pdf([(d, None)] + objects)

# Flujos de bits.

class Bits:
    def __init__(self):
        self.v, self.n, self.out = 0, 0, bytearray()

    def put(self, x, bits):
        self.v = (self.v << bits) | (x & ((1 << bits) - 1))
        self.n += bits
        while self.n >= 8:
            self.n -= 8
            self.out.append((self.v >> self.n) & 255)
        self.v &= (1 << self.n) - 1

    def align(self):
        if self.n:
            self.put(0, 8 - self.n)

    def data(self):
        self.align()
        return bytes(self.out)

def decode_array(r, comps):
    out = r.choice([[0, 100, 0, 100], [-50, 50, -1000, 1000], [100, 0, 0, 1], [0, 1e-3, 0, 1e6], [0, 0, 0, 100]])[:]
    out += [0, 1] * comps if r.random() < 0.8 else [x for _ in range(comps) for x in r.choice([[1, 0], [-1, 2], [0, 0]])]
    if r.random() < 0.04:
        out[r.randrange(len(out))] = odd_value(r)
    if r.random() < 0.03:
        out = out[:-r.randrange(1, 4)]
    return out

def predictor(r, data, row):
    """PNG: un byte de filtro por fila."""
    out = bytearray()
    prev = bytearray(row)
    for at in range(0, len(data), row):
        line = bytearray(data[at:at + row])
        kind = r.choice([0, 1, 2])
        out.append(kind)
        for i, x in enumerate(line):
            if kind == 1:
                out.append((x - (line[i - 1] if i else 0)) & 255)
            elif kind == 2:
                out.append((x - prev[i]) & 255)
            else:
                out.append(x)
        prev[:len(line)] = line
    return bytes(out)

def filtered(r, d, data, row=0, kind=None):
    if kind is None:
        kind = r.choice(["raw", "raw", "flate", "flate", "flate", "hex", "a85", "chain", "pred"])
    if kind == "flate":
        d["Filter"] = "FlateDecode"
        return zlib.compress(data, r.choice([0, 1, 6]))
    if kind == "hex":
        d["Filter"] = "ASCIIHexDecode"
        return data.hex().encode() + b">"
    if kind == "a85":
        d["Filter"] = "ASCII85Decode"
        return base64.a85encode(data) + b"~>"
    if kind == "chain":
        d["Filter"] = ["ASCIIHexDecode", "FlateDecode"]
        return zlib.compress(data).hex().encode() + b">"
    if kind == "pred" and row:
        d["Filter"] = "FlateDecode"
        d["DecodeParms"] = {"Predictor": 12, "Columns": row}
        return zlib.compress(predictor(r, data, row))
    return data

def damage(r, data):
    b = bytearray(data)
    k = r.random()
    if not b:
        return bytes(b)
    if k < 0.45:
        return bytes(b[:r.randrange(len(b))])
    if k < 0.9:
        for _ in range(r.choice([1, 1, 2, 8])):
            b[r.randrange(len(b))] ^= 1 << r.randrange(8)
        return bytes(b)
    return bytes(b) + bytes(r.randrange(256) for _ in range(r.randrange(1, 40)))

# Mallas de formato libre (tipos 4, 6 y 7).

def freeform(r, kind):
    objects = []
    cs, comps = color_space(r, objects)
    bpc = r.choice([1, 2, 4, 8, 8, 12, 16, 16, 24, 32])
    bpcomp = r.choice([1, 2, 4, 8, 8, 12, 16])
    bpf = r.choice([2, 4, 8, 8])
    d = {"ShadingType": kind, "ColorSpace": cs, "BitsPerCoordinate": bpc, "BitsPerComponent": bpcomp, "BitsPerFlag": bpf}
    with_fn = r.random() < 0.3
    n = 1 if with_fn else comps
    d["Decode"] = decode_array(r, n)
    if not with_fn and isinstance(cs, list) and cs and cs[0] == "Indexed" and len(d["Decode"]) == 6 and r.random() < 0.8:
        d["Decode"][4:] = [0, r.choice([cs[2], 255, (1 << bpcomp) - 1])]
    if with_fn:
        d["Function"] = functions(r, objects, 1, comps)
    common(r, comps, d)
    bits = Bits()
    mask = (1 << bpc) - 1
    near = r.randrange(mask + 1)

    def point():
        for _ in range(2):
            x = r.randrange(mask + 1) if r.random() < 0.7 else near + r.randrange(-3, 4)
            bits.put(min(mask, max(0, x)), bpc)

    def color():
        for _ in range(n):
            bits.put(r.randrange(1 << bpcomp), bpcomp)

    for i in range(r.choice([0, 1, 1, 2, 3, 5, 9, 20])):
        flag = 0 if i == 0 and r.random() < 0.95 else r.choice([0, 1, 2, 3, 1, 2])
        if r.random() < 0.01:
            flag = r.randrange(1 << bpf)
        if kind == 4:
            for k in range(3 if flag == 0 else 1):
                bits.put(flag if k == 0 or r.random() < 0.9 else r.randrange(4), bpf)
                point()
                color()
                bits.align()
        else:
            bits.put(flag, bpf)
            for _ in range((12 if flag == 0 else 8) + (4 if kind == 7 else 0)):
                point()
            for _ in range(4 if flag == 0 else 2):
                color()
            bits.align()
    data = bits.data()
    if r.random() < 0.15:
        data = damage(r, data)
    if r.random() < 0.06:
        key = r.choice([k for k in d])
        if r.random() < 0.5:
            del d[key]
        else:
            d[key] = r.choice([0, 3, 33, -1, 2.5, "x", [], 7, 64])
    stream = filtered(r, d, data)
    if r.random() < 0.03:
        stream = damage(r, stream)
    return pdf([(d, stream)] + objects)

# Retículas (tipo 5).

def smooth_grid(r, cols, rows, noise, rough=0.0):
    out = bytearray()
    sx, sy = 60000 // max(cols, 2), 60000 // max(rows, 2)
    phase = r.randrange(100)
    for y in range(rows):
        for x in range(cols):
            px = 100 + x * sx + (r.randrange(-noise, noise + 1) if noise else 0)
            py = 100 + y * sy + (r.randrange(-noise, noise + 1) if noise else 0)
            # Residuos en el borde de lo que cabe: ±16 en la posición y -3..3 en el color.
            if rough and r.random() < rough:
                px += r.choice([-1, 1]) * r.choice([15, 16, 17, 40, 1000])
            if rough and r.random() < rough:
                py += r.choice([-1, 1]) * r.choice([14, 15, 16, 17, 18])
            c = [(x + phase) % 256, (y * 2) % 256, (x + y) // 2 % 256]
            if rough and r.random() < rough:
                c[r.randrange(3)] = r.randrange(256)
            for i in range(3):
                if rough and r.random() < rough:
                    c[i] = (c[i] + r.choice([-4, -3, -2, -1, 1, 2, 3, 4])) % 256
            out += struct.pack(">HH3B", px & 0xffff, py & 0xffff, *c)
    return bytes(out)

def lattice(r):
    objects = []
    cs, comps = color_space(r, objects)
    with_fn = r.random() < 0.2
    fn_comps = comps
    if with_fn:
        comps = 1
    bpc = r.choice([16] * 8 + [8, 8, 24, 32, 12, 4, 1])
    bpcomp = r.choice([8] * 8 + [16, 16, 4, 12, 1])
    cols = r.choice([2, 3, 8, 9, 10, 16, 17, 33, 40, 65, 130])
    rows = r.choice([1, 2, 3, 5, 9, 20])
    if (2 * bpc + comps * bpcomp) % 8 and r.random() < 0.9:
        bpc, bpcomp = r.choice([(16, 8), (24, 8), (8, 8), (32, 16), (12, 8)])
    d = {"ShadingType": 5, "ColorSpace": cs, "BitsPerCoordinate": bpc, "BitsPerComponent": bpcomp, "VerticesPerRow": cols}
    d["Decode"] = decode_array(r, comps)
    if with_fn:
        d["Function"] = functions(r, objects, 1, fn_comps)
    if not with_fn and isinstance(cs, list) and cs and cs[0] == "Indexed" and len(d["Decode"]) == 6 and r.random() < 0.8:
        d["Decode"][4:] = [0, r.choice([cs[2], 255, (1 << bpcomp) - 1])]
    if bpc == 16 and bpcomp == 8 and comps == 3:
        data = smooth_grid(r, cols, rows, r.choice([0, 2, 30]), r.choice([0.0, 0.0, 0.02, 0.5]))
    else:
        bits = Bits()
        for _ in range(cols * rows):
            bits.put(r.randrange(1 << bpc), bpc)
            bits.put(r.randrange(1 << bpc), bpc)
            for _ in range(comps):
                bits.put(r.randrange(1 << bpcomp), bpcomp)
            bits.align() if r.random() < 0.002 else None
        data = bits.data()
    if r.random() < 0.2:
        data = damage(r, data)
    if r.random() < 0.07:
        key = r.choice([k for k in d])
        if r.random() < 0.5:
            del d[key]
        else:
            d[key] = r.choice([0, 1, 3, 33, -1, 2.5, "x", [], 4294967295, 4294967296, 1 << 40])
    common(r, fn_comps, d)
    stream = filtered(r, d, data, row=cols * 5)
    if r.random() < 0.08:
        stream = damage(r, stream)
    return pdf([(d, stream)] + objects)

def big_lattice(r, cols, rows, kind, rough=0.0, harm=None):
    d = {"ShadingType": 5, "ColorSpace": "DeviceRGB", "BitsPerCoordinate": 16, "BitsPerComponent": 8,
         "VerticesPerRow": cols, "Decode": [0, 1000, 0, 1000, 0, 1, 0, 1, 0, 1]}
    data = smooth_grid(r, cols, rows, 1, rough)
    stream = filtered(r, d, data, row=cols * 5, kind=kind)
    if harm == "cut":
        stream = stream[:len(stream) * 2 // 3]
    elif harm == "flip":
        b = bytearray(stream)
        b[r.randrange(len(b) // 4, len(b))] ^= 1 << r.randrange(8)
        stream = bytes(b)
    elif harm == "tail":
        stream = filtered(r, d, data + b"\x01\x02", kind=kind)
    elif harm == "partial":
        stream = filtered(r, d, data[:-cols * 5 // 2], kind=kind)
    return pdf([(d, stream)])

def bigs(r, scale):
    out = [big_lattice(r, 260, 260, "flate"), big_lattice(r, 401, 300, "flate"), big_lattice(r, 300, 260, "flate", 0.3),
           big_lattice(r, 300, 260, "raw"), big_lattice(r, 300, 260, "pred"), big_lattice(r, 9, 9000, "a85"),
           big_lattice(r, 300, 260, "chain"), big_lattice(r, 40000, 3, "flate"), big_lattice(r, 2, 40000, "flate"),
           big_lattice(r, 300, 260, "flate", 0.002, "cut"), big_lattice(r, 300, 260, "flate", 0.0, "tail"),
           big_lattice(r, 300, 260, "flate", 0.0, "partial"), big_lattice(r, 257, 260, "hex", 0.01)]
    out += [big_lattice(r, r.choice([64, 201]), r.choice([80, 330]), "flate", 0.001, "flip") for _ in range(int(12 * scale))]
    out += [big_lattice(r, r.choice([33, 300]), r.choice([64, 65, 129, 200]), "flate", r.choice([0, 0.02, 0.09]))
            for _ in range(int(10 * scale))]
    return out

# Llamadas directas.

def meshes_direct(r, n):
    out = []
    for _ in range(n):
        bpc = r.choice([16, 16, 8, 1, 7, 12, 24, 32, 0, 33, 4])
        bpcomp = r.choice([8, 8, 1, 4, 12, 16, 0, 17])
        comps = r.choice([3, 3, 1, 1, 2, 4])
        nd = 2 + comps if r.random() < 0.95 else r.randrange(8)
        vpr = r.choice([0, 1, 2, 3, 4, 9, 17, 4294967295])
        pairs = []
        for _ in range(nd):
            if r.random() < 0.06:
                pairs.append((r.choice([NAN, INF, -INF, 1e308, -1e308, -0.0]), r.choice([NAN, INF, 1e308, -1e308, 0.0])))
            else:
                pairs.append(r.choice([(0.0, 1.0), (-1e300, 1e300), (1.0, -1.0), (0.0, 1e39), (-3.5, 700.25), (0.0, 255.0)]))
        bits = 2 * bpc + bpcomp * comps
        count = max(1, vpr if vpr < 50 else 2) * r.randrange(0, 6)
        size = (count * bits + 7) // 8
        if r.random() < 0.25:
            size = r.randrange(0, 200)
        data = bytes(r.randrange(256) for _ in range(min(size, 4000)))
        body = u32(bpc) + u32(bpcomp) + u32(comps) + u32(nd) + b"".join(f64(a) + f64(b) for a, b in pairs) + u32(vpr)
        out.append(case(b"M", body + blob(data)))
    return out

def compact_direct(r, n):
    out = []
    for _ in range(n):
        cols = r.choice([1, 2, 8, 9, 10, 16, 17, 25, 33, 34, 63, 64, 65, 97, 129, 257, 300, 1000])
        rows = r.choice([0, 1, 2, 3, 63, 64, 65, 128, 130])
        rows = min(rows, 20000 // cols + 1) if cols > 100 else rows
        rough = r.choice([0.0, 0.0, 0.001, 0.01, 0.05, 0.15, 0.6])
        data = smooth_grid(r, cols, rows, r.choice([0, 1, 20]), rough)
        if r.random() < 0.3:
            data = bytes(r.randrange(256) for _ in range(len(data))) if len(data) < 3000 else data
        total = len(data)
        data += bytes(r.randrange(256) for _ in range(r.choice([0, 0, 3, cols * 5, cols * 70])))
        chunks, at = [], 0
        style = r.choice(["one", "rows", "small", "random"])
        while at < len(data):
            size = {"one": len(data), "rows": cols * 5 * r.choice([1, 3, 64]),
                    "small": r.choice([1, 4, 5, 6, 44, 45, 46, 500]), "random": r.randrange(1, 4000)}[style]
            if style == "small" and len(data) > 6000:
                size *= 16
            chunks.append((at, data[at:at + size]))
            at += size
        if r.random() < 0.5:
            r.shuffle(chunks)
        if r.random() < 0.03 and chunks:
            chunks.pop(r.randrange(len(chunks)))
        decode = [(0.0, 100.0), (-5.0, 5.0), (0.0, 1.0), (1.0, 0.0), (0.0, 0.5)]
        body = u32(cols) + u32(rows) + u32(len(chunks)) + b"".join(u64(a) + blob(b) for a, b in chunks) + u64(total)
        out.append(case(b"C", body + b"".join(f64(a) + f64(b) for a, b in decode)))
    return out

def thin_direct(r, n):
    out = []
    for i in range(n):
        width = r.choice([0, 1, 2, 3, 4, 5, 7, 16, 17, 100, 4194304 + 1 if i % 40 == 0 else 33])
        size = r.choice([1, 2, 5, 7, 12])
        rows = r.choice([0, 1, 2, 3, 4, 9, 16, 17, 100, 257])
        most = r.choice([0, 1, 2, 4, 9, 16, 50, 100, 1000, 100000])
        w = width if width < 1000 else 3
        data = bytes(r.randrange(256) for _ in range(min(w * size * rows, 60000)))
        if r.random() < 0.3:
            data += bytes(r.randrange(256) for _ in range(r.randrange(1, max(2, w * size))))
        room = r.choice([0, 1, 65535, 65536, 65537, 2097151, 2097152, 2097153, 1 << 25, 1 << 60])
        out.append(case(b"T", u32(width) + u32(size) + u32(most) + u64(room) + blob(data)))
    return out

def geometry_direct(r, n):
    out = []
    special = [NAN, INF, -INF, -0.0, 0.0, 1.0, -1.0, 1e-300, 1e300, 5e-324, 1e154, 1e-162, 0.5, 2.0, 3.0, 4.0, 5.0]

    def x():
        k = r.random()
        return r.choice(special) if k < 0.25 else float(r.randrange(-5, 6)) if k < 0.6 else r.uniform(-20, 20)

    for _ in range(n):
        c = [x() for _ in range(6)]
        k = r.random()
        if k < 0.15:
            c[3:5] = c[0:2]
        elif k < 0.3:
            # Círculos tangentes por dentro: `a` es cero.
            c = [0.0, 0.0, 1.0, 3.0, 4.0, 6.0]
        domain = [r.choice([0.0, 1.0, x()]), r.choice([1.0, 0.0, x()])]
        body = b"".join(f64(v) for v in c + domain) + bytes([r.randrange(2), r.randrange(2)])
        points = [(x(), x()) for _ in range(40)] + [(c[0], c[1]), (c[2], c[3]), (c[3], c[4])]
        body += u32(len(points)) + b"".join(f64(a) + f64(b) for a, b in points)
        out.append(case(b"G", body))
    return out

# Los PDF del disco.

def real_cases(r, rust, folders, scale):
    info = subprocess.run([rust, "shading-list"] + folders, capture_output=True, check=True, timeout=600)
    lines = info.stdout.split(b"\n")
    pdfs = int(lines[0].split(b"\t")[1])
    found = collections.defaultdict(list)
    for line in lines[1:]:
        if line:
            count, path, n = line.split(b"\t")
            found[path].append((int(n), int(count)))
    out, total, taken, sampled = [], 0, 0, 0
    for path, nums in sorted(found.items()):
        total += sum(c for _, c in nums)
        limit = max(1, int((25 if os.path.getsize(path) > 4 << 20 else 80) * scale))
        if len(nums) > limit:
            sampled += 1
            nums = sorted(r.sample(nums, limit))
        taken += sum(c for _, c in nums)
        out.append(case(b"R", blob(path) + u32(len(nums)) + b"".join(u32(n) for n, _ in nums)))
    note = (f"{pdfs} PDF, {len(found)} con sombreados, {total} sombreados, {taken} comparados "
            f"({sampled} documentos muestreados)")
    return out, note

def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="*")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=1.0)
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    s = a.scale

    with tempfile.TemporaryDirectory(prefix="shading") as t:
        groups = {
            "degradados": [gradient(r, 1 + i % 3) for i in range(int(900 * s))],
            "libres": [freeform(r, (4, 6, 7)[i % 3]) for i in range(int(900 * s))],
            "reticulas": [lattice(r) for _ in range(int(700 * s))],
            "grandes": bigs(r, s),
            "mallas": meshes_direct(r, int(700 * s)),
            "compacto": compact_direct(r, int(350 * s)),
            "diezmado": thin_direct(r, int(500 * s)),
            "geometria": geometry_direct(r, int(1500 * s)),
        }
        # Parte de los generados se leen como dentro de una máscara de luminosidad.
        for name in ("degradados", "libres", "reticulas"):
            groups[name] = [b"D" + c[1:] if r.random() < 0.35 else c for c in groups[name]]
        note = "sin PDF"
        if a.pdf:
            groups["reales"], note = real_cases(r, a.rust, a.pdf, s)
        files = []
        for group, cases in groups.items():
            batch, size = [], 0
            limit = {"grandes": 4, "reales": 1}.get(group, 150)
            for c in cases + [None]:
                if c is None or len(batch) >= limit or size + len(c) > 1 << 20:
                    if batch:
                        path = os.path.join(t, "%04d-%s" % (len(files), group))
                        with open(path, "wb") as h:
                            h.write(b"".join(batch))
                        files.append((group, path, batch))
                        batch, size = [], 0
                if c is not None:
                    batch.append(c)
                    size += len(c)

        def run(job):
            out, spent = [], []
            for binary in (a.blood, a.rust):
                t1 = time.time()
                try:
                    x = subprocess.run([binary, "shading", job[1]], capture_output=True, timeout=300)
                    out.append((x.returncode, x.stdout, x.stderr))
                except subprocess.TimeoutExpired:
                    out.append(("plazo", b"", b""))
                spent.append(time.time() - t1)
            return job, out, spent

        split = re.compile(rb"^caso \d+\n", re.M)
        total = bad = panics = lines = size = 0
        kinds = collections.Counter()
        errors = collections.Counter()
        paths = collections.Counter()
        clock = collections.defaultdict(lambda: [0.0, 0.0])
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for (group, path, batch), ((cb, ob, eb), (cr, orr, er)), spent in ex.map(run, files):
                total += len(batch)
                clock[group][0] += spent[0]
                clock[group][1] += spent[1]
                lines += orr.count(b"\n")
                size += len(orr)
                panics += orr.count(b"PANIC\n")
                kinds.update(re.findall(rb"^(store [DPC]|F |A |R |room )", orr, re.M))
                for c, out in zip(batch, split.split(orr)[1:]):
                    space = re.search(rb"/ColorSpace (?:\[)?/?(\w+)", c)
                    if c[:1] not in (b"P", b"D") or not space:
                        continue
                    shade = re.search(rb"/ShadingType (\d)", c)
                    if shade and re.search(rb"^bg", out, re.M):
                        paths[space[1].decode(), shade[1].decode()] += 1
                        if c[:1] == b"D":
                            paths["en mascara", shade[1].decode()] += 1
                        if re.search(rb"^fm 1", out, re.M):
                            paths["fm 1", shade[1].decode()] += 1
                errors.update(re.sub(rb"\d+", b"#", x[:60]) for x in re.findall(rb"(?:^|budget=\d+ )E ([^\n]*)", orr, re.M))
                if ob == orr and cb == 0 and cr == 0:
                    continue
                x, y = split.split(ob)[1:], split.split(orr)[1:]
                wrong = [i for i in range(len(batch)) if i >= len(x) or i >= len(y) or x[i] != y[i]]
                bad += max(len(wrong), 1)
                print(f"DISTINTO {group} salida {cb}/{cr}: {len(wrong)} casos, primero {wrong[:8]}")
                # Con SHADING_DETALLE, la primera línea distinta de cada caso.
                for i in wrong if os.environ.get("SHADING_DETALLE") else []:
                    u, v = (x[i] if i < len(x) else b"").split(b"\n"), (y[i] if i < len(y) else b"").split(b"\n")
                    j = next((j for j in range(min(len(u), len(v))) if u[j] != v[j]), min(len(u), len(v)))
                    print("    CASO", (u[j:j + 1] or [b""])[0][:100], "|", (v[j:j + 1] or [b""])[0][:60])
                if wrong:
                    i = wrong[0]
                    saved = os.path.join(tempfile.gettempdir(), "shading-distinto-%s" % group)
                    with open(saved, "wb") as h:
                        h.write(batch[i])
                    left = x[i].split(b"\n") if i < len(x) else []
                    right = y[i].split(b"\n") if i < len(y) else []
                    j = next((j for j in range(min(len(left), len(right))) if left[j] != right[j]),
                             min(len(left), len(right)))
                    u = left[j] if j < len(left) else b"<nada>"
                    v = right[j] if j < len(right) else b"<nada>"
                    k = next((k for k in range(min(len(u), len(v))) if u[k] != v[k]), min(len(u), len(v)))
                    print("  caso en", saved, "linea", j, "columna", k, "\n  blood", u[max(0, k - 80):k + 120],
                          eb[-600:], "\n  rust ", v[max(0, k - 80):k + 120], er[-600:])
        print("  " + note)
        print("  " + ", ".join(f"{k.decode().strip()}: {v}" for k, v in sorted(kinds.items())))
        by_space = collections.defaultdict(dict)
        for (space, shade), n in sorted(paths.items()):
            by_space[space][shade] = n
        print("  leídos por espacio y ShadingType: " + "; ".join(
            k + " " + " ".join(f"{t}:{n}" for t, n in v.items()) for k, v in by_space.items()))
        for text in ("malla sin funci", "espacio sin tintas", "Background no coincide", "espacio alternativo"):
            print(f"  '{text}': {sum(v for k, v in errors.items() if text.encode() in k)}")
        print("  errores: %d de %d textos" % (sum(errors.values()), len(errors)))
        if os.environ.get("SHADING_DETALLE"):
            for k, v in errors.most_common():
                print("    %5d %s" % (v, k.decode("latin-1")))
            for k, v in clock.items():
                print("    %s: blood %.1f s, rust %.1f s" % (k, v[0], v[1]))
        counts = ", ".join(f"{len(v)} {k}" for k, v in groups.items())
        print(f"{total} casos ({counts}), {lines} lineas, {size >> 20} MiB, {panics} panicos en Rust, {bad} distintos, "
              f"{time.time() - t0:.0f} s")
        raise SystemExit(bad != 0)

if __name__ == "__main__":
    main()
