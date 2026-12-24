"""Compara `comparar scene` (Blood) con `referencia scene` (Rust) byte a byte: escena, máscaras, mezclas y geometría exacta.

uso: python3 -I scene.py BLOOD RUST [CARPETA_DE_PDF...] [--pdfs 240] [--escala 1.0]
"""
import argparse, math, os, random, struct, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="*")
p.add_argument("--pdfs", type=int, default=180); p.add_argument("--escala", type=float, default=1.0); p.add_argument("--semilla", type=int, default=1)
a = p.parse_args()
t0 = time.time()
R = random.Random(a.semilla)
NAN, INF = float("nan"), float("inf")
RAROS = [0.0, -0.0, NAN, INF, -INF, 1e300, -1e300, 1e-300, 5e-324, 1.0, -1.0, 2.0**63, 1e7, 1e18]

def u8(x): return struct.pack("<B", x)
def u32(x): return struct.pack("<I", x & 0xFFFFFFFF)
def u64(x): return struct.pack("<Q", x)
def f64(x): return struct.pack("<d", x)
def f32(x):
    try: return struct.pack("<f", x)
    except OverflowError: return struct.pack("<f", math.copysign(INF, x))
def pt(q): return f64(q[0]) + f64(q[1])
def mat(m): return b"".join(f64(v) for v in m)
def rect(r): return b"".join(f64(v) for v in r)
def blob(b): return u32(len(b)) + b
def veces(xs, f): return u32(len(xs)) + b"".join(f(x) for x in xs)
IDENT = (1, 0, 0, 1, 0, 0)

def coord(raro=0.0):
    k = R.random()
    if k < raro: return R.choice(RAROS)
    if k < raro + .5: return float(R.randint(-4, 4))          # rejilla: cuerdas, vértices repetidos y colinealidad
    if k < raro + .6: return R.randint(-8, 8) / 8.0
    return R.uniform(-100, 100)

def punto(raro=0.0): return (coord(raro), coord(raro))

def matriz(raro=0.0):
    k = R.random()
    if k < .3: return IDENT
    if k < .4: return (1, 2, 2, 4, 3, 1)                       # sin inversa
    if k < .5: return (0, 0, 0, 0, coord(), coord())
    return tuple(coord(raro) if R.random() < .8 else R.uniform(-3, 3) for _ in range(6))

def ordenes(n, raro=0.0, curve=True, colineal=True):
    """Lista de órdenes de trazado: (código, puntos)."""
    out, last = [], (0.0, 0.0)
    for _ in range(n):
        k = R.random()
        if k < .18: out.append((0, [punto(raro)]))
        elif k < .42: out.append((1, [punto(raro)]))
        elif k < .72:
            to = punto(raro)
            c1, c2 = punto(raro), punto(raro)
            if colineal and R.random() < .35:                   # controles sobre la cuerda, en orden o no
                u, v = R.choice([0, .25, .5, 1, 1.5, -.5]), R.choice([0, .5, .75, 1, 2])
                c1 = (last[0] + u * (to[0] - last[0]), last[1] + u * (to[1] - last[1]))
                c2 = (last[0] + v * (to[0] - last[0]), last[1] + v * (to[1] - last[1]))
            if R.random() < .05: c1 = c2 = to = last
            out.append((2 if curve and R.random() < .7 else 3, [c1, c2, to]))
        elif k < .84: out.append((4, []))
        elif k < .92: out.append((5, [punto(raro), punto(raro)]))
        else: out.append((1, [last]))
        if out[-1][1]: last = out[-1][1][-1]
    return out

def cmd_bytes(cmds): return veces(cmds, lambda c: u8(c[0]) + b"".join(pt(q) for q in c[1]))

def caso_path():
    raro = R.choice([0, 0, 0, .05, .3])
    cmds = ordenes(R.randint(0, 14), raro)
    cut = R.randint(0, len(cmds))
    if cut < len(cmds) and R.random() < .25:                    # «el punto actual» en la costura
        op, q = cmds[cut]
        if op in (2, 3): cmds[cut] = (3, [(NAN, q[0][1]), q[1], q[2]])
    tol = NAN if R.random() < .7 else R.choice([1e-3, .5, 10.0, 1e-6, 0.0, -1.0, INF, 1e-2])
    body = cmd_bytes(cmds)
    return b"P" + body[:4] + u32(cut) + f64(tol) + body[4:]

def serie(n=None):
    n = R.choice([0, 1, 2, 3, 8, 30, 64]) if n is None else n
    k = R.random()
    if k < .5:
        t, at = [], float(R.randint(-12, 2))
        step = R.choice([.5, 1.0, .25])
        for _ in range(n): t.append(at); at += step
    elif k < .9: t = sorted(R.uniform(-50, 50) for _ in range(n))
    else: t = sorted(R.choice([-1e18, -1e6, -1.0, -0.0, 0.0, 1.0, 1.0, 1e6, 1e18, R.uniform(-9, 9)]) for _ in range(n))
    return veces(t, f64)

def recta(raro=0.0):
    k = R.random()
    d = R.choice([(1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (1.0, 1.0), (0.6, 0.8), (0.0, 0.0)]) if k < .5 else (R.uniform(-2, 2), R.uniform(-2, 2))
    if k > .95: d = R.choice([(1e-17, 0.0), (1e-300, 1e-300), (NAN, 1.0), (INF, 0.0), (1e300, 1.0), (5e-324, 1.0)])
    return punto(raro), d

def caso_fill():
    cmds = ordenes(R.randint(0, 14), R.choice([0, 0, 0, .04]), curve=False)
    runs = []
    puntos = [q for _, qs in cmds for q in qs if all(math.isfinite(v) and abs(v) < 1e3 for v in q)]
    for _ in range(R.randint(1, 6)):
        o, d = recta(.03)
        if puntos and R.random() < .7:                          # la recta pasa por un vértice o entre dos
            u, v, k, f = R.choice(puntos), R.choice(puntos), R.choice([0, 1, 4, 7.5]), R.choice([0, 0, .5, R.random()])
            o = (u[0] + f * (v[0] - u[0]) - k * d[0], u[1] + f * (v[1] - u[1]) - k * d[1])
        runs.append(pt(o) + pt(d) + mat(IDENT if R.random() < .75 else matriz(.03)) + serie())
    return b"F" + cmd_bytes(cmds) + u8(R.random() < .5) + u32(len(runs)) + b"".join(runs)

def caja(raro):
    q = punto(raro)
    if R.random() < .3: return (q[0], q[1], q[0] + R.choice([0, 1, 2]), q[1] + R.choice([0, 1, 2]))
    return (q[0], q[1], q[0] + R.uniform(0, 8), q[1] + R.uniform(0, 8))

def caso_arbol():
    """Muchas cajas, con empates y NaN: aquí los candidatos dependen de la forma del árbol, que es la de Rust."""
    paso = R.choice([1, 2, 4, 1000])
    def x(): return NAN if R.random() < .02 else INF if R.random() < .005 else float(R.randrange(40) // paso) if paso < 1000 else 0.0
    def c():
        a, b = x(), x()
        if R.random() < .08: return (NAN, b, NAN, b + 1) if R.random() < .5 else (a, NAN, a + 1, NAN)
        return (a, b, a + R.choice([0, 1]), b + R.choice([0, 1]))
    boxes = [c() for _ in range(R.choice([9, 17, 18, 33, 63, 64, 65, 200, 513, 1500]))]
    if R.random() < .3: boxes.sort(key=lambda r: (r[0] + r[2]) if r[0] == r[0] else 0, reverse=R.random() < .5)
    qs = [pt((float(R.randint(-5, 45)), float(R.randint(-5, 45)))) + pt(recta()[1]) + f64(-INF) + f64(R.choice([INF, 20.0])) for _ in range(10)]
    return b"B" + veces(boxes, rect) + u32(len(qs)) + b"".join(qs)

def caso_boxes():
    raro = R.choice([0, 0, 0, .02])
    boxes = [caja(raro) for _ in range(R.choice([0, 1, 2, 7, 8, 9, 17, 80, 400]))]
    qs = []
    for _ in range(12):
        o, d = recta(.02)
        lo = R.choice([-INF, -1e9, R.uniform(-20, 20), 0.0])
        hi = R.choice([INF, 1e9, R.uniform(-5, 40), 3.0])
        qs.append(pt(o) + pt(d) + f64(lo) + f64(hi))
    return b"B" + veces(boxes, rect) + u32(len(qs)) + b"".join(qs)

def coord32(raro):
    if R.random() < raro: return R.choice([0.0, -0.0, NAN, INF, -INF, 3e38, 1e-45])
    return float(R.randint(-3, 3)) if R.random() < .4 else R.uniform(-10, 10)

def vertice(raro): return f32(coord32(raro)) + f32(coord32(raro)) + bytes(R.choice([0, 255, R.randrange(256)]) for _ in range(3))

def caso_mesh():
    cols, rows = R.randint(1, 9), R.randint(1, 9)
    n = cols * rows
    if R.random() < .08: n += R.choice([-1, 1, 3])
    if R.random() < .02: cols, rows, n = 0xFFFFFFFF, 0xFFFFFFFF, 4
    raro = R.choice([0, 0, 0, .05])
    verts = [vertice(raro) for _ in range(max(n, 0))]
    runs = []
    for _ in range(4):
        o, d = recta(0)
        o = (o[0] / 8 if o[0] == o[0] else o[0], o[1] / 8 if o[1] == o[1] else o[1])
        runs.append(pt(o) + pt(d) + serie())
    return b"M" + u32(cols) + u32(rows) + u32(len(verts)) + b"".join(verts) + u32(len(runs)) + b"".join(runs)

COLORES = [0.0, -0.0, 1.0, 0.5, 0.25, 0.75, NAN, INF, -INF, -1.0, 2.0, 1e-45, 1 - 2**-24, 0.5 + 2**-24, 3e38]
def canal(): return R.choice(COLORES) if R.random() < .45 else (R.randrange(256) / 255.0 if R.random() < .5 else R.random())
def color(): return b"".join(f32(canal()) for _ in range(3))
def color_bits(): return b"".join(u32(R.getrandbits(32)) if R.random() < .15 else f32(canal()) for _ in range(3))

def caso_blend(n): return b"X" + u32(n) + b"".join(color_bits() + color_bits() for _ in range(n))

def params_bytes():
    alpha = R.random() < .3
    back = f32(0) * 3 if R.random() < .4 else color()
    if R.random() < .5: return u8(alpha) + back + u8(1) + u32(R.choice([1, 2, 5, 10, 4096, 4097, R.getrandbits(20)]))
    return u8(alpha) + back + u8(0)

def caso_mask():
    samples = [color() + f32(canal()) + u8(R.random() < .5) for _ in range(30)]
    return b"K" + params_bytes() + u32(len(samples)) + b"".join(samples)

NOMBRES = [b"Helvetica", b"Times-Roman", b"", b"\x00\x1b[31m", b"A", b"B", b"C", b"D", b"E", b"F", b"G", b"H", b"I", b"J", b"a" * 63, b"a" * 64, b"a" * 65,
           b"\xc3\xa9" * 40, b"\xc2\x80", b"\xc2\x9f", b"\xc2\xa0", b"\x7f", b"\xff\xfe", b"\xe0\x80\x80", b"\xed\xa0\x80", b"\xf0\x9f\x98\x80", b"\xf4\x90\x80\x80",
           b"\xe2\x82", b"a\xc3", b"\x80\x80", b"\xc0\xaf", b"\xf0\x80\x80\x41", b"sin nombre", b"x" * 61 + b"\xf0\x9f\x98\x80"]

def nombre():
    if R.random() < .6: return R.choice(NOMBRES)
    if R.random() < .5: return bytes(R.choice([R.randrange(256), 0xC3, 0xA9, 0xE2, 0x82, 0xAC, 0x80, 0xF0, 0xED, 0xC2, 0x41, 0x0A]) for _ in range(R.randint(1, 70)))
    return bytes(R.randrange(32, 127) for _ in range(R.randint(1, 5)))

def caso_lost():
    ops = []
    for _ in range(R.randint(0, 24)):
        if R.random() < .8: ops.append(u8(0) + blob(nombre()))
        else: ops.append(u8(1) + veces([nombre() for _ in range(R.randint(0, 12))], blob))
    return b"L" + u32(len(ops)) + b"".join(ops)

def imagen(w=None, h=None):
    w = R.choice([0, 1, 2, 3, 5]) if w is None else w
    h = R.choice([0, 1, 2, 4]) if h is None else h
    masked = R.random() < .6
    n = w * h * 3
    if R.random() < .2: n = max(0, n - 1)
    if R.random() < .03: w, h = 0xFFFFFFFF, 0xFFFFFFFF
    body = u32(w) + u32(h) + u8(R.random() < .5) + u8(masked) + blob(bytes(R.randrange(256) for _ in range(n)))
    if masked:
        aw, ah = R.choice([0, 1, 2, 7]), R.choice([0, 1, 3])
        m = aw * ah - (R.random() < .2)
        body += u32(aw) + u32(ah) + u8(R.random() < .5) + u8(R.random() < .5) + blob(bytes(R.randrange(256) for _ in range(max(0, m))))
    return body

def caso_image():
    pts = [punto(.2) if R.random() < .4 else (R.random(), R.random()) for _ in range(20)]
    return b"I" + imagen() + veces(pts, pt)

# ---------------------------------------------------------------- escenas

def escena_al_azar():
    nn = R.randint(1, 4)
    hoja = lambda: nn if R.random() < .93 else R.randrange(nn)   # celdas y máscaras apuntan casi siempre a la hoja
    s = dict(root=0, nodes=[], paths=[], states=[], clips=[], strokes=[], matrices=[IDENT], paints=[], tilings=[], runs=[], glyphs=[],
             shadings=[], images=[], lost=(0, []), ais=False, omitidas=0)
    s["paths"] = [ordenes(R.randint(0, 5), .05, curve=False) for _ in range(R.randint(1, 4))]
    s["matrices"] += [matriz(.05) for _ in range(R.randint(0, 3))]
    s["strokes"] = [dict(width=coord(.05), cap=R.randrange(3), join=R.randrange(3), miter=R.choice([10.0, 1.0, -0.0, NAN]),
                         dash=[coord(.05) for _ in range(R.choice([0, 0, 1, 2, 4]))], phase=R.choice([0.0, -0.0, 3.5, NAN])) for _ in range(R.randint(1, 2))]
    for i in range(R.randint(1, 3)):
        parent = R.randrange(i) if i and R.random() < .6 else None
        s["clips"].append(dict(parent=parent, path=R.randrange(len(s["paths"])), m=matriz(), rule=R.random() < .5))
    for _ in range(R.randint(1, 2)):
        s["tilings"].append(dict(cell=hoja(), m=matriz(), bbox=caja(.05), xs=coord(.05), ys=coord(.05)))
    for _ in range(R.randint(1, 3)):
        s["paints"].append(("mark", None) if R.random() < .06 else
                           ("rgb", [canal() for _ in range(3)]) if R.random() < .8 else ("tiling", R.randrange(len(s["tilings"]))))
    for _ in range(R.randint(1, 3)):
        mask = None
        if s["states"] and R.random() < .3:                     # el estado 0 no lleva máscara: es el de la hoja
            mask = dict(node=hoja(), m=matriz(), params=params_bytes() if R.random() < .5 else None)
        s["states"].append(dict(clip=R.randrange(len(s["clips"])) if R.random() < .5 else None, blend=R.randrange(16),
                                fa=R.choice([1.0, .5, 0.0, -0.0, NAN]), sa=R.choice([1.0, .25]), mask=mask))
    s["states"][0]["mask"] = None
    s["glyphs"] = [(R.randrange(50), coord(.05)) for _ in range(R.randint(0, 6))]
    for _ in range(R.randint(1, 2)):
        first = R.randint(0, len(s["glyphs"]))
        s["runs"].append(dict(m=matriz(), paint=R.randrange(len(s["paints"])), first=first, end=R.randint(first, len(s["glyphs"]))))
    for _ in range(R.randint(1, 2)):
        cols, rows = 2, R.randint(2, 3)
        s["shadings"].append(dict(cols=cols, rows=rows, verts=[vertice(.05) for _ in range(cols * rows)],
                                  bg=color() if R.random() < .4 else None, bbox=caja(.05) if R.random() < .4 else None))
    s["images"] = [imagen(R.randint(1, 2), 1) for _ in range(R.randint(1, 2))]
    for n in range(nn):
        ops = []
        for _ in range(R.randint(0, 7)):
            st = R.randrange(len(s["states"])); m = R.randrange(len(s["matrices"])); k = R.randrange(6)
            if k == 0: ops.append([0, R.randrange(len(s["paths"])), m, R.random() < .5, R.randrange(len(s["paints"])), st])
            elif k == 1: ops.append([1, R.randrange(len(s["paths"])), m, R.randrange(len(s["strokes"])), R.randrange(len(s["paints"])), st])
            elif k == 2: ops.append([2, R.randrange(len(s["shadings"])), m, st])
            elif k == 3: ops.append([3, R.randrange(len(s["images"])), m, st])
            elif k == 4: ops.append([4, R.randrange(len(s["runs"])), st])
            elif n + 1 < nn or R.random() < .15: ops.append([5, R.randrange(n + 1, nn) if n + 1 < nn and R.random() < .93 else R.randrange(nn), m, st])
        s["nodes"].append(dict(bbox=caja(.05) if R.random() < .4 else None, group=(R.random() < .5, R.random() < .5) if R.random() < .4 else None, ops=ops))
    s["paints"][0] = ("rgb", [canal() for _ in range(3)])
    s["nodes"].append(dict(bbox=None, group=None, ops=[[0, R.randrange(len(s["paths"])), 0, False, 0, 0] for _ in range(R.randint(0, 2))]))
    fonts = [nombre() for _ in range(R.randint(0, 3))] if R.random() < .2 else []
    s["lost"] = (R.choice([0, 1, 5, 2**64 - 1]) if fonts or R.random() < .2 else 0, fonts)
    if R.random() < .08: s["ais"] = True
    if R.random() < .1: s["omitidas"] = R.choice([1, 2, 7, 2**32 - 1])
    return s

def op_bytes(o):
    k = o[0]
    if k == 0: return u8(0) + u32(o[1]) + u32(o[2]) + u8(o[3]) + u32(o[4]) + u32(o[5])
    return u8(k) + b"".join(u32(v) for v in o[1:])

def opt(x, f): return u8(0) if x is None else u8(1) + f(x)

def escena_bytes(s):
    o = u32(s["root"])
    o += veces(s["nodes"], lambda n: opt(n["bbox"], rect) + opt(n["group"], lambda g: u8(g[0]) + u8(g[1])) + veces(n["ops"], op_bytes))
    o += veces(s["paths"], cmd_bytes)
    o += veces(s["states"], lambda x: opt(x["clip"], u32) + u8(x["blend"]) + f32(x["fa"]) + f32(x["sa"]) +
               opt(x["mask"], lambda m: u32(m["node"]) + mat(m["m"]) + opt(m["params"], lambda b: b)))
    o += veces(s["clips"], lambda c: opt(c["parent"], u32) + u32(c["path"]) + mat(c["m"]) + u8(c["rule"]))
    o += veces(s["strokes"], lambda x: f64(x["width"]) + u8(x["cap"]) + u8(x["join"]) + f64(x["miter"]) + veces(x["dash"], f64) + f64(x["phase"]))
    o += veces(s["matrices"], mat)
    o += veces(s["paints"], lambda q: u8(0) + b"".join(f32(v) for v in q[1]) if q[0] == "rgb" else u8(1) + u32(q[1]) if q[0] == "tiling" else u8(2))
    o += veces(s["tilings"], lambda t: u32(t["cell"]) + mat(t["m"]) + rect(t["bbox"]) + f64(t["xs"]) + f64(t["ys"]))
    o += veces(s["runs"], lambda r: mat(r["m"]) + u32(r["paint"]) + u32(r["first"]) + u32(r["end"]))
    o += veces(s["glyphs"], lambda g: u32(g[0]) + f32(g[1]))
    o += veces(s["shadings"], lambda x: u32(x["cols"]) + u32(x["rows"]) + u32(len(x["verts"])) + b"".join(x["verts"]) + opt(x["bg"], lambda c: c) + opt(x["bbox"], rect))
    o += u32(len(s["images"])) + b"".join(s["images"])
    o += u64(s["lost"][0]) + veces(s["lost"][1], blob)
    o += u8(s["ais"]) + u32(s["omitidas"])
    return o

def renumera(s):
    """La misma escena con otras posiciones en las tablas: `same_scene` debe seguir dando verdadero."""
    import copy
    t = copy.deepcopy(s)
    def baraja(tabla, fijo=0):
        n = len(t[tabla])
        orden = list(range(n))
        cola = orden[fijo:]; R.shuffle(cola); orden[fijo:] = cola
        nuevo = [None] * n
        for viejo, pos in enumerate(orden): nuevo[pos] = t[tabla][viejo]
        t[tabla] = nuevo
        return orden
    paths, matrices, strokes, paints, states = baraja("paths"), baraja("matrices", 1), baraja("strokes"), baraja("paints", 1), baraja("states", 1)
    for n in t["nodes"]:
        for o in n["ops"]:
            k = o[0]
            if k in (0, 1): o[1] = paths[o[1]]
            if k in (0, 1, 2, 3, 5): o[2] = matrices[o[2]]
            if k == 0: o[4], o[5] = paints[o[4]], states[o[5]]
            elif k == 1: o[3], o[4], o[5] = strokes[o[3]], paints[o[4]], states[o[5]]
            elif k in (2, 3, 5): o[3] = states[o[3]]
            else: o[2] = states[o[2]]
    for c in t["clips"]: c["path"] = paths[c["path"]]
    for r in t["runs"]: r["paint"] = paints[r["paint"]]
    return t

def muta(s):
    import copy
    t = copy.deepcopy(s)
    for _ in range(R.choice([1, 1, 1, 2])):
        k = R.randrange(18)
        n = R.choice(t["nodes"])
        if k == 0 and n["ops"]: n["ops"].pop(R.randrange(len(n["ops"])))
        elif k == 1 and n["ops"]:
            o = R.choice(n["ops"]); i = R.randrange(1, len(o))
            o[i] = (not o[i]) if isinstance(o[i], bool) else R.choice([o[i] + 1, 0, 1, 7, 0xFFFFFFFF])
        elif k == 2: n["group"] = None if n["group"] else (True, False)
        elif k == 3: n["bbox"] = None if n["bbox"] else (0.0, 0.0, 1.0, 1.0)
        elif k == 4: t["root"] = R.choice([0, 1, len(t["nodes"]), 0xFFFFFFFF])
        elif k == 5:
            x = R.choice(t["states"]); x[R.choice(["blend"])] = R.randrange(16)
            if R.random() < .5: x["clip"] = R.choice([None, 0, len(t["clips"])])
            if R.random() < .5: x["fa"] = R.choice([1.0, 0.0, -0.0, NAN])
            if R.random() < .3: x["mask"] = R.choice([None, dict(node=R.choice([0, len(t["nodes"])]), m=matriz(), params=R.choice([None, params_bytes()]))])
        elif k == 6 and t["clips"]:
            i = R.randrange(len(t["clips"])); c = t["clips"][i]
            c[R.choice(["rule"])] ^= True
            if R.random() < .6: c["parent"] = R.choice([None, i, len(t["clips"]) - 1, len(t["clips"])])
            if R.random() < .2: c["path"] = len(t["paths"])
        elif k == 7:
            x = R.choice(t["strokes"]); f = R.choice(["width", "miter", "phase", "dash", "cap", "join"])
            if f == "dash": x["dash"] = x["dash"][:-1] if x["dash"] and R.random() < .5 else x["dash"] + [1.0]
            elif f in ("cap", "join"): x[f] = (x[f] + 1) % 3
            else: x[f] = R.choice([-0.0, 0.0, NAN, x[f]])
        elif k == 8:
            i = R.randrange(len(t["paints"]))
            t["paints"][i] = R.choice([("rgb", [canal() for _ in range(3)]), ("tiling", 0), ("tiling", len(t["tilings"]))])
        elif k == 9 and t["tilings"]:
            x = R.choice(t["tilings"]); f = R.choice(["cell", "xs", "ys", "bbox", "m"])
            x[f] = R.choice([0, len(t["nodes"])]) if f == "cell" else caja(0) if f == "bbox" else matriz() if f == "m" else coord(.1)
        elif k == 10 and t["runs"]:
            x = R.choice(t["runs"]); f = R.choice(["paint", "first", "end"])
            x[f] = R.choice([0, 1, len(t["glyphs"]), len(t["glyphs"]) + 1, len(t["paints"])])
        elif k == 11 and t["glyphs"]:
            i = R.randrange(len(t["glyphs"])); g, x = t["glyphs"][i]
            t["glyphs"][i] = (g, -x) if R.random() < .5 else (g + 1, x)
        elif k == 12: t["paths"][R.randrange(len(t["paths"]))] = ordenes(R.randint(0, 4), .05, curve=False)
        elif k == 13 and R.random() < .5: t["matrices"] = R.choice([[], t["matrices"][1:], [matriz()] + t["matrices"][1:]])
        elif k == 14: t["shadings"][0]["bg"] = R.choice([None, color()])
        elif k == 15: t["images"][0] = imagen(R.randint(1, 2), 1)
        elif k == 16: t["paints"][R.randrange(len(t["paints"]))] = ("mark", None)
        elif k == 17: t["ais"] = not t["ais"]
        else: n["ops"].append([5, R.choice([0, len(t["nodes"]) - 1, len(t["nodes"])]), 0, 0])
    return t

def caso_scene():
    s = escena_al_azar()
    k = R.random()
    other = renumera(s) if k < .4 else muta(s) if k < .9 else muta(renumera(s))
    if R.random() < .15: s = muta(s); other = renumera(s) if R.random() < .5 and valida_rangos(s) else other
    return b"S" + escena_bytes(s) + escena_bytes(other)

def valida_rangos(s):
    try:
        renumera(s); return True
    except (IndexError, TypeError):
        return False

# ---------------------------------------------------------------- ejecución

def corre(binary, mode, path, timeout=120):
    r = subprocess.run([binary, mode, path], capture_output=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr

bad = cases = lines = size = 0
def compara(nombre, data, records, t):
    global bad, cases, lines, size
    f = os.path.join(t, nombre)
    open(f, "wb").write(data)
    cb, ob, eb = corre(a.blood, "scene", f)
    cr, orr, er = corre(a.rust, "scene", f)
    cases += records; lines += orr.count(b"\n"); size += len(orr)
    if cb == 0 and cr == 0 and ob == orr: return
    bad += 1
    x, y = ob.split(b"\n"), orr.split(b"\n")
    i = next((i for i, (u, v) in enumerate(zip(x, y)) if u != v), min(len(x), len(y)))
    u, v = (x + [b""])[i] if i < len(x) else b"", y[i] if i < len(y) else b""
    j = next((j for j, (c, d) in enumerate(zip(u, v)) if c != d), min(len(u), len(v)))
    print(f"DISTINTO {nombre}: salidas {cb}/{cr}, línea {i}, byte {j}\n  blood: {u[max(0, j - 60):j + 80]!r}\n  rust : {v[max(0, j - 60):j + 80]!r}\n  {eb[-300:]!r}")

with tempfile.TemporaryDirectory(prefix="escena") as t:
    # Primero los PDF: con la máquina cargada no deben quedarse sin turno.
    pdfs = sorted(os.path.join(d, f) for c in a.pdf for d, _, fs in os.walk(c) for f in fs if f.endswith(".pdf"))
    total = len(pdfs)
    pdfs = [f for f in pdfs if os.path.getsize(f) <= 600_000]
    pdfs = R.sample(pdfs, min(a.pdfs, len(pdfs)))
    usados = reales = 0
    kinds = {}
    for i in range(0, len(pdfs), 12):
        if time.time() - t0 > 20: break
        lote = pdfs[i:i + 12]
        try:
            r = subprocess.run([a.rust, "scene-dump", *lote], capture_output=True, timeout=20)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode or not r.stdout: continue
        if len(r.stdout) > 30_000_000: continue
        usados += len(lote); reales += len(r.stdout)
        compara(f"real{i}", r.stdout, len(lote), t)
    n = lambda k: max(1, int(k * a.escala))
    grupos = [("path", caso_path, n(8000)), ("fill", caso_fill, n(4000)), ("boxes", caso_boxes, n(400)), ("tree", caso_arbol, n(250)), ("mesh", caso_mesh, n(1000)),
              ("mask", caso_mask, n(800)), ("lost", caso_lost, n(1500)), ("image", caso_image, n(1500)), ("scene", caso_scene, n(6000))]
    for nombre_, f, k in grupos:
        compara(nombre_, b"".join(f() for _ in range(k)), k, t)
    compara("blend", caso_blend(n(30000)), n(30000), t)

print(f"{cases} casos ({usados} PDF de {total}, {reales / 1e6:.0f} MB de casos reales), {lines} lineas, {size / 1e6:.0f} MB de salida, {bad} distintos, {time.time() - t0:.0f} s")
raise SystemExit(bad != 0)
