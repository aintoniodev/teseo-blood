"""Compara `comparar accum` (Blood) con `referencia accum` (Rust): el rasterizador con acumulador (tramos, coberturas y
contadores), la caché de coberturas (aciertos y vaciados) y el trazo rápido (todos los tramos del contorno, el tono y el
texto de los errores), con los bits de cada real.

uso: python3 -I comparar/accum.py BLOOD RUST [--seed 1] [--scale 1.0] [--pdfs 45] [--keep DIR]

Formato de los casos (little-endian), uno tras otro:
  'L' u8 reglas, 4×i32 región, u32 n + n×4×f32 tramos
  'P' u8 reglas, 4×i32 región, 6×f64 matriz, trazado
  'K' 4×i32 región, 6×f64 matriz, f64 ancho, u8 extremo, u8 unión, f64 inglete, u32 n + n×f64 guiones, f64 fase, trazado
  trazado: u32 n + n verbos, u32 n + n×(f64, f64) puntos
`reglas`: bit 0 nonzero, bit 1 par-impar.
"""
import argparse, math, os, random, re, struct, subprocess, sys, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood")
p.add_argument("rust")
p.add_argument("--seed", type=int, default=1)
p.add_argument("--scale", type=float, default=1.0)
p.add_argument("--pdfs", type=int, default=45)
p.add_argument("--corpus", default="/tmp/teseo-blood/arena/pdf-arena/out")
p.add_argument("--keep", help="guarda aquí los archivos de casos")
a = p.parse_args()
t0 = time.time()
# Ningún trozo tarda tanto, ni con la máquina cargada, salvo que un caso no acabe.
LIMIT = 300
R = random.Random(a.seed)

VERBS = {"M": 0, "L": 1, "C": 2, "Z": 3}
ARITY = (1, 1, 3, 0)
NAN, INF = float("nan"), float("inf")
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def n_of(k):
    return max(1, int(k * a.scale))


def f32(x):
    try:
        return struct.unpack("<f", struct.pack("<f", x))[0]
    except OverflowError:
        return math.copysign(INF, x)


def pack_path(commands):
    verbs = bytes(VERBS[c[0]] for c in commands)
    points = [pt for c in commands for pt in c[1:]]
    return (struct.pack("<I", len(verbs)) + verbs + struct.pack("<I", len(points))
            + b"".join(struct.pack("<2d", *q) for q in points))


def path_case(region, matrix, commands, rules=3):
    return b"P" + bytes([rules]) + struct.pack("<4i6d", *region, *matrix) + pack_path(commands)


def line_case(region, lines, rules=3):
    return (b"L" + bytes([rules]) + struct.pack("<4i", *region) + struct.pack("<I", len(lines))
            + b"".join(struct.pack("<4f", *(f32(v) for v in l)) for l in lines))


def stroke_case(region, matrix, style, commands):
    width, cap, join, miter, dash, phase = style
    return (b"K" + struct.pack("<4i6d", *region, *matrix) + struct.pack("<dBBdI", width, cap, join, miter, len(dash))
            + struct.pack(f"<{len(dash)}d", *dash) + struct.pack("<d", phase) + pack_path(commands))


def parse(case):
    """Un caso `P` o `K` otra vez en piezas, para mutarlo."""
    kind = case[:1]
    at = 2 if kind == b"P" else 1
    rules = case[1] if kind == b"P" else 0
    region = struct.unpack_from("<4i", case, at)
    matrix = struct.unpack_from("<6d", case, at + 16)
    at += 64
    style = None
    if kind == b"K":
        width, cap, join, miter, n = struct.unpack_from("<dBBdI", case, at)
        at += 22
        dash = list(struct.unpack_from(f"<{n}d", case, at))
        phase = struct.unpack_from("<d", case, at + 8 * n)[0]
        at += 8 * n + 8
        style = (width, cap, join, miter, dash, phase)
    nv = struct.unpack_from("<I", case, at)[0]
    verbs = case[at + 4:at + 4 + nv]
    at += 4 + nv
    at += 4
    commands, names = [], "MLCZ"
    for v in verbs:
        pts = [struct.unpack_from("<2d", case, at + 16 * i) for i in range(ARITY[v])]
        at += 16 * ARITY[v]
        commands.append((names[v], *pts))
    return kind, rules, region, matrix, style, commands


def size_of_case(data, at):
    """Cuánto ocupa el caso `P` o `K` que empieza en `at`."""
    start = at
    if data[at:at + 1] == b"P":
        at += 66
    else:
        at += 65
        n = struct.unpack_from("<I", data, at + 18)[0]
        at += 22 + 8 * n + 8
    at += 4 + struct.unpack_from("<I", data, at)[0]
    at += 4 + 16 * struct.unpack_from("<I", data, at)[0]
    return at - start


def polygon(points):
    return [(*points[i], *points[(i + 1) % len(points)]) for i in range(len(points))]


def ring(cx, cy, r, n, turn=1, wobble=0.0, phase=0.0):
    pts = []
    for i in range(n):
        t = phase + turn * 2 * math.pi * i / n
        rr = r + (R.uniform(-wobble, wobble) if wobble else 0.0)
        pts.append((cx + rr * math.cos(t), cy + rr * math.sin(t)))
    return pts


def closed(points):
    return [("M", points[0])] + [("L", q) for q in points[1:]] + [("Z",)]


def coordinate(limit, specials=0.0):
    r = R.random()
    if specials and r < specials:
        return R.choice([NAN, INF, -INF, 1e300, -1e300, 1e19, -1e19, -0.0, 0.0, 5e-324, 1e-45, 3.5e38, -3.5e38, float(limit)])
    if r < 0.25:
        return float(R.randint(-2, limit + 2))
    if r < 0.34:
        return R.randint(0, limit) + R.choice([0.5, 0.25, 1e-7, -1e-7, 1 / 3, 1 / 65535])
    if r < 0.39:
        return R.uniform(-3 * limit, 4 * limit)
    return R.uniform(-1, limit + 1)


def random_region(w, h):
    x0 = R.choice([0, 0, 0, R.randint(-5, 40), R.randint(0, 2000)])
    y0 = R.choice([0, 0, 0, R.randint(-5, 40), R.randint(0, 2000) // 16 * 16])
    if R.random() < 0.03:
        return R.choice([(x0, y0, x0, y0 + h), (x0, y0, x0 + w, y0), (x0 + w, y0, x0, y0 + h), (5, 9, 4, 8)])
    return (x0, y0, x0 + w, y0 + h)


def random_matrix():
    r = R.random()
    if r < 0.5:
        return IDENTITY
    if r < 0.7:
        return (R.uniform(0.1, 4), 0.0, 0.0, R.choice([-1, 1]) * R.uniform(0.1, 4), R.uniform(-20, 20), R.uniform(-20, 60))
    if r < 0.95:
        t, s, k = R.uniform(0, 6.3), R.uniform(0.05, 5), R.uniform(-1, 1)
        return (s * math.cos(t), s * math.sin(t), -s * math.sin(t) + k, s * math.cos(t), R.uniform(-20, 40), R.uniform(-20, 40))
    return tuple(R.choice([0.0, 1.0, -1.0, 1e19, 1e-19, NAN, INF, 1e300, 1e-300]) for _ in range(6))


def random_path(w, h, contours, sides, specials=0.0, curves=0.35):
    cmds = []
    size = max(w, h)
    for _ in range(contours):
        cx, cy = R.uniform(0, w), R.uniform(0, h)
        reach = R.choice([0.3, 1.5, 6, size / 3, size])
        local = R.random() < 0.5

        def point():
            if local and R.random() > specials:
                return (cx + R.uniform(-reach, reach), cy + R.uniform(-reach, reach))
            return (coordinate(w, specials), coordinate(h, specials))

        if R.random() < 0.93:
            cmds.append(("M", point()))
        for _ in range(R.randint(1, sides)):
            r = R.random()
            if r < curves:
                cmds.append(("C", point(), point(), point()))
            elif r < 0.96:
                q = point()
                if cmds and R.random() < 0.15:
                    last = cmds[-1][-1] if len(cmds[-1]) > 1 else q
                    q = (q[0], last[1]) if R.random() < 0.5 else (last[0], q[1])
                cmds.append(("L", q))
            else:
                cmds.append(("Z",))
                cmds.append(("L", point()))
        if R.random() < 0.6:
            cmds.append(("Z",))
    return cmds


SIZES = [(16, 16), (32, 24), (64, 16), (65, 20), (63, 7), (200, 16), (160, 120), (129, 33), (400, 16), (1, 40), (90, 90), (600, 3)]


# ---- acumulador ----

def acc_paths():
    w, h = R.choice(SIZES)
    contours, sides = R.choice([(2, 8), (3, 12), (1, 40), (8, 5), (4, 6), (6, 20)])
    specials = R.choice([0, 0, 0, 0, 0.01, 0.1])
    curves = 0.35 if specials == 0 or R.random() < 0.04 else 0.0
    return path_case(random_region(w, h), random_matrix(), random_path(w, h, contours, sides, specials, curves))


def acc_rings():
    """Anillos, contornos repetidos y solapados, con los dos sentidos."""
    w, h = R.choice(SIZES[:9])
    cmds = []
    cx, cy = R.choice([(w / 2, h / 2), (float(w // 2), float(h // 2)), (R.uniform(0, w), R.uniform(0, h))])
    base = R.uniform(1, max(w, h) * 0.7)
    for k in range(R.randint(2, 6)):
        n = R.choice([4, 6, 12, 16, 40])
        r = base * R.choice([1.0, 0.98, 0.6, 1.3, 0.999999, 0.3])
        dx = R.choice([0.0, 0.0, 0.5, 1e-7, R.uniform(-3, 3)])
        pts = ring(cx + dx, cy, r, n, R.choice([1, -1]), R.choice([0, 0, 0.5]))
        if R.random() < 0.3:
            pts = [(round(x * 2) / 2, round(y * 2) / 2) for x, y in pts]
        cmds += closed(pts)
        if R.random() < 0.3:
            cmds += closed(pts if R.random() < 0.5 else pts[::-1])
    return path_case((0, 0, w, h), IDENTITY, cmds)


def acc_borders():
    """Puntos en las fronteras de las celdas: enteros, medios y sus vecinos."""
    w, h = R.choice(SIZES[:7])
    step = R.choice([1.0, 0.5, 0.25, 1.0])

    def c(limit):
        v = R.randint(-1, int((limit + 1) / step)) * step
        if R.random() < 0.15:
            v = f32(v) + R.choice([1, -1]) * R.choice([2 ** -20, 2 ** -18, 1e-7])
        return v

    lines = []
    for _ in range(R.randint(3, 20)):
        k = R.choice([3, 4, 4, 5, 7])
        pts = [(c(w), c(h))]
        for _ in range(k - 1):
            last = pts[-1]
            r = R.random()
            pts.append((last[0], c(h)) if r < 0.25 else (c(w), last[1]) if r < 0.45 else (c(w), c(h)))
        lines += polygon(pts)
        if R.random() < 0.15:
            lines += polygon(pts[::-1] if R.random() < 0.5 else pts)
    return line_case((0, 0, w, h), lines)


def acc_crossing():
    """Aristas que se cruzan dentro de las celdas: tiradas que hay que resolver."""
    w, h = R.choice([(4, 4), (16, 16), (1, 8), (8, 2), (64, 8), (130, 4)])
    lines = []
    cx, cy = R.uniform(0, w), R.uniform(0, h)
    for _ in range(R.choice([3, 4, 6, 9, 16, 30])):
        k = R.choice([3, 4, 5, 8])
        reach = R.choice([0.4, 1.5, 6])
        near = R.random() < 0.6
        pts = [((cx + R.uniform(-reach, reach), cy + R.uniform(-reach, reach)) if near
                else (R.uniform(-1, w + 1), R.uniform(-1, h + 1))) for _ in range(k)]
        lines += polygon(pts)
    return line_case((0, 0, w, h), lines)


def acc_raw():
    """Tramos sueltos, sin recortar ni cerrar, con especiales."""
    w, h = R.choice(SIZES)
    n = R.choice([12, 13, 20, 40, 65, 90, 200])
    specials = R.choice([0, 0, 0.02, 0.2])
    lines = []
    while len(lines) < n:
        pts = [(coordinate(w, specials), coordinate(h, specials)) for _ in range(R.randint(3, 7))]
        poly = polygon(pts)
        lines += poly if R.random() < 0.85 else poly[:-1]
        if R.random() < 0.12:
            lines += poly
    return line_case((0, 0, w, h), lines)


def acc_dense():
    """Muchas aristas por celda: la acumulación se rinde a mitad y vuelve a las franjas."""
    w = R.choice([8, 40, 130])
    h = R.choice([1, 3, 17, 40])
    lines = []
    for _ in range(R.choice([20, 60, 200, 700])):
        x, y = R.uniform(0, w), R.uniform(0, h)
        s = R.choice([0.01, 0.5, 3])
        lines += polygon([(x, y), (x + R.uniform(-s, s), y + R.uniform(-s, s)), (x + R.uniform(-s, s), y + R.uniform(-s, s))])
    return line_case((0, 0, w, h), lines)


def acc_tall():
    """Figuras altas con pocas filas sucias dentro."""
    w, h = R.choice([(30, 100), (12, 400), (60, 200)])
    cmds = closed(ring(w / 2, h / 2, min(w, h) * 0.45, 24))
    for _ in range(R.randint(1, 8)):
        y = R.uniform(0, h)
        cmds += closed([(R.uniform(0, w), y + R.uniform(-1, 1)) for _ in range(R.choice([3, 4, 5]))])
    if R.random() < 0.4:
        cmds += closed([(2.0, -5.0), (w - 2.0, h + 5.0), (w - 2.5, h + 5.0)])
    return path_case((0, 0, w, h), IDENTITY, cmds)


def acc_huge_region():
    """Más celdas de las que admite el acumulador (y justo en el límite)."""
    out = []
    for w, h in [(2048, 2048), (2048, 2049), (4194304, 1), (1, 4194304), (1 << 20, 5)]:
        cmds = []
        for _ in range(3):
            x, y = R.uniform(0, min(w, 50)), R.uniform(0, min(h, 50))
            cmds += closed([(x + R.uniform(0, 5), y + R.uniform(0, 5)) for _ in range(5)])
        out.append(path_case((0, 0, w, h), IDENTITY, cmds, R.choice([1, 2])))
    return out


# ---- caché ----

def cache_cases():
    """Cada figura tres o cuatro veces (a la segunda se guarda), con cambios de matriz, región o un bit."""
    out = []
    for _ in range(n_of(60)):
        w, h = R.choice(SIZES[:8])
        n = R.choice([14, 15, 16, 17, 30, 64, 200])
        pts = ring(w / 2, h / 2, R.uniform(2, max(w, h) / 2), n, wobble=2.0)
        cmds = [("M", pts[0])] + [("L", q) for q in pts[1:]]
        region, matrix, rules = (0, 0, w, h), IDENTITY, R.choice([1, 2, 3])
        same = path_case(region, matrix, cmds, rules)
        out += [same, same, same, same]
        r = R.random()
        if r < 0.25:
            out.append(path_case((0, 0, w - 1 if w > 1 else 2, h), matrix, cmds, rules))
        elif r < 0.5:
            out.append(path_case(region, (1.0, 0.0, -0.0, 1.0, 0.0, 0.0), cmds, rules))
        elif r < 0.75:
            moved = list(cmds)
            x, y = moved[-1][1]
            moved[-1] = ("L", (math.nextafter(x, INF), y))
            out.append(path_case(region, matrix, moved, rules))
        out.append(same)
    return out


def cache_evictions():
    """Más de 8 MB de entradas: se vacía todo, y los aciertos dicen cuándo."""
    def big(i, n):
        pts = [(8 + 7 * math.cos(2 * math.pi * k / n) + (k % 3) * 0.01 + i * 1e-3, 8 + 7 * math.sin(2 * math.pi * k / n))
               for k in range(n)]
        return path_case((0, 0, 16, 16), IDENTITY, [("M", pts[0])] + [("L", q) for q in pts[1:]], 1)

    out = []
    first = big(0, 8192)
    over = big(0, 8193)
    out += [first, first, first, over, over, over]
    for i in range(1, 75):
        c = big(i, 8192 - R.randint(0, 40))
        out += [c, c]
        if i % 9 == 0:
            out += [first, big(1, 8192), c]
    out += [first, first, first]
    return out


def cache_cap():
    """Miles de entradas pequeñas y luego todas otra vez, de la más nueva a la más vieja: los aciertos dicen en qué
    entrada se vació el almacén, y cualquier byte de más o de menos en la cuenta la mueve."""
    def small(i):
        pts = ring(4.0, 4.0, 3.0 + (i % 97) * 1e-3, 16, phase=i * 1e-4)
        return path_case((0, 0, 8, 8), IDENTITY, [("M", pts[0])] + [("L", q) for q in pts[1:]], 1)

    shapes = [small(i) for i in range(14000)]
    return [c for s in shapes for c in (s, s)] + shapes[::-1]


# ---- trazo ----

def random_dash(w, fine=True):
    r = R.random()
    if not fine and 0.82 <= r < 0.93:
        r = 0.6
    if r < 0.55:
        return [], 0.0
    if r < 0.82:
        n = R.choice([1, 2, 2, 3, 4, 7])
        # Los guiones diminutos sobre trazados largos son millones de tramos: solo en los lienzos pequeños.
        small = [R.uniform(0.01, 0.5), R.uniform(0.001, 0.1)] if w <= 16 else [R.uniform(0.3, 1.0)]
        dash = [R.choice([0.0, 1.0, 2.0, 3.5, 6.0, R.uniform(0.5, 9), R.choice(small)]) for _ in range(n)]
        phase = R.choice([0.0, 0.0, R.uniform(0, 30), 1.0, -3.0, 1e9, R.uniform(-1e3, 1e3)])
        return dash, phase
    if r < 0.93:
        # Más finos que `FINE_PERIOD`: se dibujan como tono.
        period = R.choice([1 / 16, 1 / 32, 0.01, 0.003, 0.0625] + ([1 / 16 + 1e-12] if w <= 16 else []))
        on = R.uniform(0, 1)
        return [period * on, period * (1 - on)], R.choice([0.0, R.uniform(0, 1)])
    return R.choice([([0.0, 0.0], 0.0), ([-1.0], 0.0), ([1.0, -2.0], 0.0), ([NAN], 0.0), ([INF], 0.0), ([1.0], NAN), ([1.0], INF),
                     ([0.0], 0.0), ([0.0, 1.0], 0.0), ([1.0, 0.0], 0.5), ([1e300, 1e300], 0.0), ([1.0] * 9, 2.0)])


def random_style(w, allow_dash=True, fine=True, widest=300.0):
    width = R.choice([0.0, 0.2, 1.0, 1.0, 2.0, 3.7, 8.0, R.uniform(0.001, 20), float(w), R.choice([1e-9, 1e-3, 40.0, 300.0])])
    cap, join = R.randrange(3), R.randrange(3)
    miter = R.choice([10.0, 10.0, 1.0, 1.4142135623730951, 0.0, -1.0, 2.0, R.uniform(1, 20), 1e9, INF, NAN])
    dash, phase = random_dash(w, fine) if allow_dash else ([], 0.0)
    return (min(width, widest), cap, join, miter, dash, phase)


def stroke_matrix():
    r = R.random()
    if r < 0.4:
        return IDENTITY
    if r < 0.55:
        s = R.uniform(0.1, 5)
        return (s, 0.0, 0.0, R.choice([s, -s]), R.uniform(-20, 20), R.uniform(-20, 60))
    if r < 0.85:
        t, s, k = R.uniform(0, 6.3), R.uniform(0.05, 5), R.uniform(-2, 2)
        return (s * math.cos(t), s * math.sin(t), -s * math.sin(t) + k, s * math.cos(t), R.uniform(-20, 40), R.uniform(-20, 40))
    if r < 0.93:
        # Singulares.
        x, y = R.uniform(-3, 3), R.uniform(-3, 3)
        return R.choice([(x, y, 2 * x, 2 * y, 5.0, 5.0), (1.0, 0.0, 0.0, 0.0, 0.0, 8.0), (0.0, 0.0, 0.0, 0.0, 4.0, 4.0),
                         (0.0, x, 0.0, y, 8.0, 8.0), (1e-300, 0.0, 0.0, 1e-300, 1.0, 1.0)])
    if r < 0.945:
        return (R.uniform(20, 100), 0.0, 0.0, R.uniform(0.01, 0.05), 0.0, 0.0)
    if r < 0.955:
        return tuple(R.choice([0.0, 1.0, -1.0, 1e19, 1e-19, NAN, INF]) for _ in range(6))
    return IDENTITY


def stroke_region(w, h):
    r = R.random()
    if r < 0.6:
        return (0, 0, w, h)
    if r < 0.8:
        y = R.randrange(0, max(1, h), 16)
        return (0, y, w, y + 16)
    return random_region(w, h)


def bounded(m):
    """Si la matriz deja las longitudes en un margen en que los guiones terminan pronto."""
    return all(math.isfinite(v) and abs(v) < 1e4 for v in m)


def stroke_paths():
    w, h = R.choice(SIZES[:9])
    contours, sides = R.choice([(1, 1), (1, 3), (1, 8), (3, 5), (2, 20), (6, 3)])
    specials = R.choice([0, 0, 0, 0, 0, 0.02])
    m = stroke_matrix()
    small = contours * sides <= 9
    style = random_style(w, allow_dash=specials == 0 and bounded(m), fine=small, widest=300.0 if small else 40.0)
    # Ni puntos enormes con guiones (no acaban) ni curvas enormes (millones de tramos).
    cmds = random_path(w, h, contours, sides, specials, 0.35 if specials == 0 else 0.0)
    if R.random() < 0.12:
        cmds += cmds
    return stroke_case(stroke_region(w, h), m, style, cmds)


def stroke_corners():
    """Las formas que deciden uniones y extremos: retrocesos, puntos repetidos, rectas, cerrados y degenerados."""
    w, h = R.choice(SIZES[:7])
    cx, cy = w / 2, h / 2
    q = lambda: (cx + R.choice([0.0, 1.0, -1.0, 5.0, -5.0, R.uniform(-9, 9)]), cy + R.choice([0.0, 1.0, -1.0, 5.0, R.uniform(-9, 9)]))
    cmds = []
    for _ in range(R.randint(1, 4)):
        p0, p1, p2 = q(), q(), q()
        back = (2 * p0[0] - p1[0], 2 * p0[1] - p1[1])
        kind = R.randrange(10)
        if kind == 0:
            cmds += [("M", p0), ("L", p0)]
        elif kind == 1:
            cmds += [("M", p0), ("Z",)]
        elif kind == 2:
            cmds += [("M", p0), ("L", p1), ("L", p0)]
        elif kind == 3:
            cmds += [("M", p0), ("L", p1), ("L", back), ("Z",)]
        elif kind == 4:
            cmds += [("M", p0), ("C", p0, p0, p1), ("L", p1), ("C", p1, p2, p2)]
        elif kind == 5:
            cmds += [("M", p0), ("C", p1, back, p0), ("Z",)]
        elif kind == 6:
            cmds += [("M", p0), ("C", p1, p2, q()), ("C", q(), q(), p0), ("Z",)]
        elif kind == 7:
            cmds += [("M", p0), ("L", (p0[0] + 1e-12, p0[1])), ("L", p1), ("L", (p1[0], p1[1] + 1e-9))]
        elif kind == 8:
            cmds += [("M", p0), ("L", p1), ("L", p2), ("L", p0), ("Z",), ("L", q())]
        else:
            cmds += [("M", p0), ("M", p1), ("L", p2)]
    if R.random() < 0.3:
        cmds += cmds
    return stroke_case(stroke_region(w, h), R.choice([IDENTITY, IDENTITY, stroke_matrix()]),
                       random_style(w, allow_dash=R.random() < 0.6), cmds)


def stroke_bands():
    """Figuras altas vistas por bandas de 16 filas, con guiones (sin cuerdas) y sin ellos."""
    w, h = 96, 160
    style = random_style(w, fine=R.random() < 0.02, widest=12.0)
    cmds = random_path(w, h, R.randint(1, 4), 12, 0.0, 0.5)
    m = R.choice([IDENTITY, stroke_matrix()])
    y = R.randrange(0, h, 16)
    out = [stroke_case((0, y, w, y + 16), m, style, cmds)]
    out.append(stroke_case((0, 0, w, h), m, style, cmds))
    return out


def stroke_long():
    """Muchos puntos: polilíneas y curvas largas, que pasan por los filtros de filas y solapes."""
    w, h = R.choice([(200, 100), (64, 64)])
    n = R.choice([100, 400, 1500])
    step = R.choice([0.01, 0.3, 4.0])
    x, y = w / 2, h / 2
    cmds = [("M", (x, y))]
    for _ in range(n):
        x = min(max(x + R.uniform(-step, step), -20), w + 20)
        y = min(max(y + R.uniform(-step, step), -20), h + 20)
        if R.random() < 0.15:
            cmds.append(("C", (x, y + step), (x + step, y), (x, y)))
        else:
            cmds.append(("L", (x, y)))
        if R.random() < 0.03:
            cmds.append(("M", (x, y)))
    return stroke_case(stroke_region(w, h), IDENTITY, random_style(w, fine=False, widest=8.0), cmds)


def stroke_overlaps():
    """Subtrazados que se pisan: el mismo dos veces, al revés, en paralelo y cruzados."""
    w, h = R.choice(SIZES[:7])
    base = [(R.uniform(0, w), R.uniform(0, h)) for _ in range(R.randint(2, 6))]
    cmds = []
    for _ in range(R.randint(2, 7)):
        dx, dy = R.choice([(0.0, 0.0), (0.0, 0.0), (0.3, 0.0), (0.0, 1.0), (R.uniform(-2, 2), R.uniform(-2, 2))])
        pts = [(x + dx, y + dy) for x, y in base]
        if R.random() < 0.4:
            pts.reverse()
        cmds += [("M", pts[0])] + [("L", q) for q in pts[1:]]
        if R.random() < 0.3:
            cmds.append(("Z",))
    return stroke_case((0, 0, w, h), IDENTITY, random_style(w, allow_dash=R.random() < 0.3), cmds)


def stroke_huge():
    """Coordenadas y anchos enormes, sin guiones (con ellos Rust puede no acabar)."""
    w, h = R.choice(SIZES[:5])
    huge = R.choice([1e6, 1e12, 1e19, 1e39, 1e154, 1e300, 1.7e308])
    pts = [(R.choice([-huge, 0.0, huge, w / 2, huge / 3]), R.choice([-huge, 0.0, huge, h / 2])) for _ in range(R.randint(2, 4))]
    cmds = [("M", pts[0])] + [("L", q) for q in pts[1:]]
    width = R.choice([0.0, 1.0, 5.0, huge, huge / 1e3])
    return stroke_case((0, 0, w, h), IDENTITY, (width, R.randrange(3), R.randrange(3), 10.0, [], 0.0), cmds)


def known_bugs():
    """El pánico conocido de Rust (`coverage.rs:1527`, par-impar con una fila enorme), que Blood repite abortando."""
    lines = []
    for _ in range(9000):
        x, y = R.uniform(0, 300), R.uniform(0, 0.8)
        lines += polygon([(x - 0.2, y), (x + 0.2, y), (x + R.uniform(-0.3, 0.3), y + R.uniform(0.02, 0.2))])
    after = line_case((0, 0, 16, 16), polygon(ring(8, 8, 6, 16)))
    return [line_case((0, 0, 300, 1), lines, 2), after]


# ---- PDF reales y sus mutaciones ----

def real_cases():
    pdfs = []
    for corpus in ("conforme", "hostil", "reales"):
        found = []
        for d, _, files in os.walk(os.path.join(a.corpus, corpus)):
            found += [os.path.join(d, f) for f in files if f.endswith(".pdf")]
        found.sort()
        found = [f for f in found if os.path.getsize(f) <= 1_500_000]
        pdfs += R.sample(found, min(a.pdfs // 3, len(found)))
    R.shuffle(pdfs)
    cases, used, start = [], 0, time.time()
    for pdf in pdfs:
        if time.time() - start > 8 or len(cases) > 2500:
            break
        try:
            r = subprocess.run([a.rust, "accum-paths", "14", pdf], capture_output=True, timeout=6)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode or not r.stdout or len(r.stdout) > 4_000_000:
            continue
        data, at = r.stdout, 0
        while at < len(data):
            n = size_of_case(data, at)
            cases.append(data[at:at + n])
            at += n
        used += 1
    return cases, used, len(pdfs)


def mutate(case):
    """El mismo caso truncado o con algo cambiado. Los guiones se quitan si aparecen números enormes."""
    kind, rules, region, matrix, style, cmds = parse(case)
    if len(cmds) > 4000:
        cmds = cmds[:4000]
    huge = False
    for _ in range(R.randint(1, 3)):
        r = R.random()
        if r < 0.3 and len(cmds) > 1:
            cmds = cmds[:R.randrange(1, len(cmds))]
        elif r < 0.4 and len(cmds) > 2:
            i = R.randrange(len(cmds))
            cmds = cmds[:i] + cmds[i + 1:]
        elif r < 0.55 and cmds:
            i = R.randrange(len(cmds))
            if len(cmds[i]) > 1:
                value = R.choice([NAN, INF, -INF, 1e300, -0.0, R.uniform(-100, 2000)])
                huge |= not (math.isfinite(value) and abs(value) < 1e5)
                j = R.randrange(1, len(cmds[i]))
                q = list(cmds[i][j])
                q[R.randrange(2)] = value
                cmds[i] = cmds[i][:j] + (tuple(q),) + cmds[i][j + 1:]
        elif r < 0.65:
            cmds = cmds + cmds[::-1][:R.randint(0, min(40, len(cmds)))]
        elif r < 0.75:
            dx, dy = R.uniform(-8, 8), R.uniform(-8, 8)
            region = (region[0] + int(dx), region[1] + int(dy), region[2] + int(dx) + R.randint(-3, 3), region[3] + int(dy))
        elif r < 0.85:
            matrix = tuple(v * R.choice([1.0, 1.0, -1.0, 0.0, 0.5, 1.0000001]) for v in matrix)
        elif style is not None:
            width, cap, join, miter, dash, phase = style
            s = random_style(64)
            style = R.choice([(s[0], cap, join, miter, dash, phase), (width, s[1], s[2], s[3], dash, phase),
                              (width, cap, join, miter, s[4], s[5])])
        else:
            rules = 3
    if kind == b"P":
        if huge or not all(math.isfinite(v) for v in matrix):
            cmds = [c if c[0] != "C" else ("L", c[3]) for c in cmds]
        return path_case(region, matrix, cmds, rules)
    if huge or not bounded(matrix):
        style = style[:4] + ([], 0.0)
        cmds = [c if c[0] != "C" else ("L", c[3]) for c in cmds]
    return stroke_case(region, matrix, style, cmds)


# ---- comparación ----

total = different = traps = compared = panics = hangs = 0
panic_places = {}
accum_totals = [0, 0, 0, 0]
cache_hits = stroke_errors = stroke_tones = 0


def compare(name, cases, tmp):
    global total, different, traps, compared, panics, hangs, cache_hits, stroke_errors, stroke_tones
    t = time.time()
    total += len(cases)
    first = 0
    while first < len(cases):
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            f.write(b"".join(cases[first:]))
        try:
            rr = subprocess.run([a.rust, "accum", path], capture_output=True, timeout=LIMIT)
        except subprocess.TimeoutExpired as e:
            done = (e.stdout or b"").count(b"caso ")
            hangs += 1
            print(f"la referencia no acaba: {name}, caso {first + done} (se salta)", flush=True)
            if a.keep:
                with open(os.path.join(a.keep, f"colgado{hangs}"), "wb") as f:
                    f.write(cases[first + done])
            del cases[first + done]
            continue
        try:
            rb = subprocess.run([a.blood, "accum", path], capture_output=True, timeout=LIMIT)
        except subprocess.TimeoutExpired as e:
            different += 1
            done = (e.stdout or b"").count(b"caso ")
            print(f"Blood no acaba: {name}, caso {first + done}", flush=True)
            if a.keep:
                with open(os.path.join(a.keep, "colgado_blood"), "wb") as f:
                    f.write(cases[first + done])
            break
        compared += len(rr.stdout)
        blood = rb.stdout.split(b"caso ")[1:]
        rust = rr.stdout.split(b"caso ")[1:]
        cache_hits += rr.stdout.count(b"\nk h\n")
        stroke_errors += rr.stdout.count(b"\nE ")
        stroke_tones += len(re.findall(rb"\nt (?!1065353216\n)", rr.stdout))
        last = None
        for block in rust:
            at = block.rfind(b"\nc ")
            if at >= 0:
                last = block[at + 3:].split()[:4]
        if last:
            for i in range(4):
                accum_totals[i] += int(last[i])
        for i in range(len(rust)):
            x = blood[i] if i < len(blood) else b""
            if x != rust[i]:
                different += 1
                if different <= 8:
                    u, v = x.split(b"\n"), rust[i].split(b"\n")
                    j = next((j for j, (c, d) in enumerate(zip(u, v)) if c != d), min(len(u), len(v)))
                    print(f"DIFIERE {name} caso {first + i} ({cases[first + i][:1].decode()}) línea {j}: "
                          f"blood {u[j][:120] if j < len(u) else None!r} rust {v[j][:120] if j < len(v) else None!r}")
                    if a.keep:
                        with open(os.path.join(a.keep, f"difiere{different}"), "wb") as f:
                            f.write(cases[first + i])
        if rr.returncode == 0 and rb.returncode == 0:
            if len(blood) != len(rust):
                different += 1
                print(f"DIFIERE {name}: {len(blood)} casos en Blood y {len(rust)} en Rust")
            break
        # Rust entra en pánico (101) en el mismo caso en que Blood aborta: coinciden, y se sigue en el siguiente.
        if rr.returncode == 101 and rb.returncode == 101 and b"panicked" in rr.stderr and len(blood) == len(rust):
            panics += 1
            where = re.search(rb"panicked at (\S+)", rr.stderr)
            where = where.group(1).decode().split("/src/")[-1] if where else "?"
            panic_places[where] = panic_places.get(where, 0) + 1
            if a.keep:
                with open(os.path.join(a.keep, "panico_" + re.sub(r"\W", "_", where)), "wb") as f:
                    f.write(cases[first + len(rust)])
            first += len(rust) + 1
            continue
        if rb.returncode:
            traps += 1
            print(f"Blood salió con {rb.returncode} en {name}, caso {first + len(blood)}: {rb.stderr[-600:]!r}")
            if a.keep:
                with open(os.path.join(a.keep, f"aborto{traps}"), "wb") as f:
                    f.write(cases[first + len(blood)])
        if rr.returncode:
            different += 1
            print(f"la referencia falló en {name} ({rr.returncode}), caso {first + len(rust)}: {rr.stderr[-600:]!r}")
            if a.keep:
                with open(os.path.join(a.keep, f"referencia{different}"), "wb") as f:
                    f.write(cases[first + len(rust)])
        break
    if os.environ.get("ACCUM_TIMES"):
        print(f"  {name}: {len(cases)} casos, {time.time() - t:.1f} s", flush=True)


with tempfile.TemporaryDirectory(prefix="accum") as tmp:
    if a.keep:
        tmp = a.keep
        os.makedirs(tmp, exist_ok=True)
    real, used, offered = real_cases()
    for i in range(0, len(real), 400):
        compare(f"reales{i // 400}", real[i:i + 400], tmp)
    if real:
        compare("mutados", [mutate(R.choice(real)) for _ in range(n_of(700))], tmp)
    groups = [("trazados", acc_paths, 600), ("anillos", acc_rings, 500), ("bordes", acc_borders, 900), ("cruces", acc_crossing, 700),
              ("sueltos", acc_raw, 300), ("densos", acc_dense, 150), ("altos", acc_tall, 150)]
    for name, make, k in groups:
        compare(name, [make() for _ in range(n_of(k))], tmp)
    compare("enormes", acc_huge_region(), tmp)
    compare("conocidos", known_bugs(), tmp)
    compare("cache", cache_cases(), tmp)
    compare("vaciados", cache_evictions(), tmp)
    compare("tope", cache_cap(), tmp)
    groups = [("trazos", stroke_paths, 2500), ("esquinas", stroke_corners, 2000), ("solapes", stroke_overlaps, 700),
              ("largos", stroke_long, 120), ("trazos_enormes", stroke_huge, 300)]
    for name, make, k in groups:
        # En trozos: un caso que no acaba o que aborta no obliga a repetir los miles anteriores.
        cases = [make() for _ in range(n_of(k))]
        for i in range(0, len(cases), 250):
            compare(f"{name}{i // 250}", cases[i:i + 250], tmp)
    compare("bandas", [c for _ in range(n_of(150)) for c in stroke_bands()], tmp)

places = ", ".join(f"{k} ×{v}" for k, v in sorted(panic_places.items())) or "ninguno"
print(f"acumulador (suma por archivo): aceptadas {accum_totals[0]}, rechazadas {accum_totals[1]}, resueltas {accum_totals[2]}, "
      f"filas exactas {accum_totals[3]}; aciertos de caché {cache_hits}; errores de trazo {stroke_errors}, tonos < 1 {stroke_tones}")
print(f"pánicos comunes: {panics} ({places}); la referencia no acaba: {hangs}")
print(f"casos {total} ({len(real)} de trazados de {used} PDF), {compared / 1e6:.0f} MB comparados, diferencias {different}, "
      f"abortos {traps}, {time.time() - t0:.0f} s")
sys.exit(1 if different or traps else 0)
