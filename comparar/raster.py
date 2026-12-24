"""Compara `comparar raster` (Blood) con `referencia raster` (Rust): tramos, coberturas y bits del aplanado, con las
dos reglas de relleno.

uso: python3 -I comparar/raster.py BLOOD RUST [--seed 1] [--scale 1.0] [--pdfs 45] [--keep DIR]

Formato de los casos (little-endian), uno tras otro:
  'P' u8 reglas, 4×i32 región, 6×f64 matriz, u32 n + n verbos, u32 n + n×(f64, f64) puntos
  'L' u8 reglas, 4×i32 región, u32 n + n×4×f32 tramos
  'W' i32 ancho, u32 r0, u32 r1, u32 n + n×4×f32 tramos        (`fill_rows`)
  'S' u8 ancho, u32 n + n×u32 claves                           (la ordenación inestable)
`reglas`: bit 0 nonzero, bit 1 par-impar.
"""
import argparse, math, os, random, struct, subprocess, sys, tempfile, time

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
R = random.Random(a.seed)

VERBS = {"M": 0, "L": 1, "C": 2, "Z": 3}
NAN, INF = float("nan"), float("inf")


def n_of(k):
    return max(1, int(k * a.scale))


def f32(x):
    """El valor más cercano en f32 (los enormes, a infinito)."""
    try:
        return struct.unpack("<f", struct.pack("<f", x))[0]
    except OverflowError:
        return math.copysign(INF, x)


def path_case(region, matrix, commands, rules=3):
    verbs = bytes(VERBS[c[0]] for c in commands)
    points = [pt for c in commands for pt in c[1:]]
    return (b"P" + bytes([rules]) + struct.pack("<4i6d", *region, *matrix) + struct.pack("<I", len(verbs)) + verbs
            + struct.pack("<I", len(points)) + b"".join(struct.pack("<2d", *q) for q in points))


def pack_lines(lines):
    return struct.pack("<I", len(lines)) + b"".join(struct.pack("<4f", *(f32(v) for v in l)) for l in lines)


def line_case(region, lines, rules=3):
    return b"L" + bytes([rules]) + struct.pack("<4i", *region) + pack_lines(lines)


def rows_case(width, r0, r1, lines):
    return b"W" + struct.pack("<iII", width, r0, r1) + pack_lines(lines)


def sort_case(keys, wide):
    return b"S" + bytes([wide]) + struct.pack("<I", len(keys)) + struct.pack(f"<{len(keys)}I", *keys)


IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def polygon(points):
    """Los tramos de un polígono cerrado."""
    return [(*points[i], *points[(i + 1) % len(points)]) for i in range(len(points))]


def coordinate(limit, specials):
    r = R.random()
    if specials and r < specials:
        return R.choice([NAN, INF, -INF, 1e300, -1e300, 1e19, -1e19, -0.0, 0.0, 5e-324, 1e-45, 3.5e38, -3.5e38, float(limit)])
    if r < 0.2:
        return float(R.randint(-2, limit + 2))
    if r < 0.28:
        return R.randint(0, limit) + R.choice([0.5, 0.25, 1e-7, -1e-7, 1 / 3])
    if r < 0.34:
        return R.uniform(-3 * limit, 4 * limit)
    return R.uniform(-1, limit + 1)


def random_region(w, h):
    x0 = R.choice([0, 0, 0, R.randint(-5, 40), R.randint(0, 2000)])
    y0 = R.choice([0, 0, 0, R.randint(-5, 40), R.randint(0, 2000) // 16 * 16])
    if R.random() < 0.04:
        return R.choice([(x0, y0, x0, y0 + h), (x0, y0, x0 + w, y0), (x0 + w, y0, x0, y0 + h), (5, 9, 4, 8)])
    return (x0, y0, x0 + w, y0 + h)


def random_matrix():
    r = R.random()
    if r < 0.5:
        return IDENTITY
    if r < 0.7:
        return (R.uniform(0.1, 4), 0.0, 0.0, R.choice([-1, 1]) * R.uniform(0.1, 4), R.uniform(-20, 20), R.uniform(-20, 60))
    if r < 0.97:
        t, s, k = R.uniform(0, 6.3), R.uniform(0.05, 5), R.uniform(-1, 1)
        return (s * math.cos(t), s * math.sin(t), -s * math.sin(t) + k, s * math.cos(t), R.uniform(-20, 40), R.uniform(-20, 40))
    return tuple(R.choice([0.0, 1.0, -1.0, 1e19, 1e-19, NAN, INF, 1e300]) for _ in range(6))


def random_path(w, h, contours, sides, specials, curves=0.35):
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


def case_paths():
    w, h = R.choice([(16, 16), (32, 24), (64, 16), (7, 5), (200, 16), (160, 120), (1, 1), (129, 3), (400, 16)])
    contours, sides = R.choice([(1, 3), (1, 6), (2, 8), (3, 12), (1, 40), (8, 5)])
    specials = R.choice([0, 0, 0, 0.02, 0.15])
    # Las cúbicas con puntos enormes dan hasta un millón de tramos cada una: pocas.
    curves = 0.35 if specials == 0 or R.random() < 0.04 else 0.0
    return path_case(random_region(w, h), random_matrix(), random_path(w, h, contours, sides, specials, curves))


def case_rect():
    w, h = R.randint(1, 60), R.randint(1, 40)
    region = random_region(w, h)

    def c(limit):
        r = R.random()
        if r < 0.3:
            return float(R.randint(-2, limit + 2))
        if r < 0.36:
            return R.choice([-0.0, 0.0, float(limit), 1e19, -1e19, 3.4e38, -3.4e38])
        if r < 0.45:
            return R.randint(0, limit) + R.choice([1e-6, -1e-6, 0.5, 1 / 65535, 0.5 / 65535])
        return R.uniform(-3, limit + 3)

    x0, x1, y0, y1 = c(w), c(w), c(h), c(h)
    if R.random() < 0.3:
        x1 = x0 + R.choice([0.0, 1e-6, 0.3, 1.0, -0.2])
    if R.random() < 0.3:
        y1 = y0 + R.choice([0.0, 1e-6, 0.3, 1.0, -0.2])
    lines = polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    r = R.random()
    if r < 0.2:
        R.shuffle(lines)
    elif r < 0.35:
        lines = [(l[2], l[3], l[0], l[1]) if R.random() < 0.5 else l for l in lines]
    elif r < 0.42:
        i = R.randrange(4)
        l = list(lines[i])
        l[R.randrange(4)] += R.choice([1e-3, 1.0, -0.5])
        lines[i] = tuple(l)
    elif r < 0.46:
        lines[R.randrange(4)] = lines[R.randrange(4)]
    elif r < 0.49:
        i = R.randrange(4)
        l = list(lines[i])
        l[R.randrange(4)] = R.choice([NAN, INF, -INF])
        lines[i] = tuple(l)
    return line_case(region, lines)


def raw_lines(w, h, n, specials=0.0):
    """Tramos sueltos, sin recortar: polilíneas cerradas con coincidencias y empates."""
    lines = []
    while len(lines) < n:
        k = R.randint(3, 7)
        pts = [(coordinate(w, specials), coordinate(h, specials)) for _ in range(k)]
        if R.random() < 0.2:
            pts = [(float(round(x)) if math.isfinite(x) else x, y) for x, y in pts]
        poly = polygon(pts)
        lines += poly
        r = R.random()
        if r < 0.12:
            lines += poly
        elif r < 0.2:
            lines += [(l[2], l[3], l[0], l[1]) for l in poly]
    return lines[:n] if R.random() < 0.3 else lines


def case_lines():
    w, h = R.choice([(16, 16), (64, 16), (300, 8), (5, 40), (140, 2)])
    n = R.choice([1, 2, 3, 5, 8, 11, 12, 13, 20, 40, 63, 64, 65, 66, 90])
    return line_case((0, 0, w, h), raw_lines(w, h, n, R.choice([0, 0, 0.03, 0.2])))


def case_moderate():
    w, h = R.choice([(64, 64), (200, 40), (30, 100), (500, 16), (130, 8), (90, 90)])
    n = R.randint(13, 500)
    size = R.choice([3, 10, 40])
    cmds = []
    for _ in range(max(1, n // 4)):
        cx, cy = R.uniform(-2, w + 2), R.uniform(-2, h + 2)
        pts = [(cx + R.uniform(-size, size), cy + R.uniform(-size, size)) for _ in range(4)]
        cmds += [("M", pts[0]), ("L", pts[1]), ("L", pts[2]), ("L", pts[3]), ("Z",)]
    return path_case((0, 0, w, h), IDENTITY, cmds)


def case_active():
    """Muchas incidencias: aristas altas, lista de activas fila a fila."""
    h = R.randint(60, 400)
    w = R.choice([12, 60, 150, 600])
    n = R.choice([60, 70, 90, 200, 400])
    lines = []
    for _ in range(n // 2):
        x = R.uniform(0, w)
        ya, yb = R.uniform(-5, h * 0.4), R.uniform(h * 0.6, h + 5)
        if R.random() < 0.2:
            ya, yb = float(round(ya)), float(round(yb))
        if R.random() < 0.05:
            ya = R.choice([-0.0, 0.0])
        x2 = x + R.uniform(-8, 8)
        half = R.uniform(0.02, 6)
        lines += polygon([(x, ya), (x + half, ya), (x2 + half, yb), (x2, yb)])[1::2]
        if R.random() < 0.3:
            lines += polygon([(x, ya), (x2, yb), (x + half, R.uniform(0, h))])
    return line_case((0, 0, w, h), lines)


def dense_row_lines(w, rows, n, style):
    lines = []
    levels = [R.random() * rows for _ in range(R.choice([2, 5, 12]))]
    columns = [float(R.randint(0, w)) for _ in range(6)]
    while len(lines) < n:
        x = R.uniform(-1, w + 1)
        if style == "full":
            # Sin parciales: todas cruzan las filas enteras.
            x2 = x + R.choice([0.0, R.uniform(-3, 3), R.uniform(-w, w)])
            lines.append((x, -3.0, x2, rows + 3.0) if R.random() < 0.5 else (x2, rows + 3.0, x, -3.0))
            continue
        if style == "tiny":
            y = R.uniform(0, rows)
            d = R.uniform(0.0005, 0.03)
            s = R.uniform(0.001, 2)
            lines += polygon([(x, y), (x + s, y), (x + R.uniform(-s, s), y + d)])
            continue
        if style == "columns":
            x = R.choice(columns) + R.choice([0.0, 0.0, 0.5, R.random()])
        if style == "levels":
            y0, y1 = R.choice(levels), R.choice(levels)
        else:
            y0, y1 = R.uniform(-0.3, rows), R.uniform(-0.3, rows + 0.3)
        x2 = x if style == "columns" and R.random() < 0.5 else x + R.uniform(-6, 6)
        if style == "slab":
            y0, y1 = -1.0, R.uniform(0, rows + 1)
        r = R.random()
        if r < 0.5:
            lines += polygon([(x, y0), (x2, y1), (x2 + R.uniform(0.01, 3), y1), (x + R.uniform(0.01, 3), y0)])
        else:
            lines += polygon([(x, y0), (x2, y1), (x + R.uniform(-4, 4), R.uniform(0, rows))])
        if R.random() < 0.1:
            lines += lines[-3:]
    return lines


def case_dense():
    w = R.choice([1, 8, 40, 100, 130, 300, 3000])
    rows = R.choice([1, 1, 2, 3])
    n = R.choice([66, 70, 100, 127, 128, 129, 130, 200, 300, 700, 1200])
    style = R.choice(["random", "random", "levels", "levels", "full", "columns", "tiny", "slab"])
    lines = dense_row_lines(w, rows, n, style)
    if R.random() < 0.5:
        return line_case((0, 0, w, rows), lines)
    cmds = []
    for l in lines:
        cmds += [("M", (l[0], l[1])), ("L", (l[2], l[3]))]
    return line_case((0, 0, w, rows), [tuple(l) for l in lines]) if R.random() < 0.5 else path_case((0, 0, w, rows), IDENTITY, cmds)


def big_case(kind):
    """Miles de aristas activas en una fila."""
    if kind == "cut-refused":
        # Más de 1024 cortes o 600 000 pares: franjas finas.
        return line_case((0, 0, 60, 1), dense_row_lines(60, 1, R.randint(1200, 3000), "random"))
    if kind == "tiny":
        return line_case((0, 0, 50, 2), dense_row_lines(50, 2, R.randint(600, 4000), "tiny"))
    if kind == "full":
        return line_case((0, 0, 200, 2), dense_row_lines(200, 2, R.randint(4100, 9000), "full"))
    if kind == "breaks":
        return line_case((0, 0, 120, 1), dense_row_lines(120, 1, R.randint(4200, 6000), "levels"))
    if kind == "breaks-random":
        return line_case((0, 0, 40, 1), dense_row_lines(40, 1, 4300, "random"))
    if kind == "inputs":
        return line_case((0, 0, 200, 1), dense_row_lines(200, 1, 13000, "random"), 1)
    if kind == "inputs-both":
        # Sin contornos cerrados (cada tramo suelto): la regla par-impar no toca la selección de finos.
        w = 200
        lines = []
        for _ in range(12000):
            x = R.uniform(0, w)
            y0, y1 = R.uniform(0, 0.5), R.uniform(0.5, 1)
            lines.append((x, y0, x + R.uniform(-3, 3), y1) if R.random() < 0.5 else (x, y1, x + R.uniform(-3, 3), y0))
        return line_case((0, 0, w, 1), lines)
    if kind == "thin":
        # Triángulos finos (contornos cerrados de menos de una fila) junto a figuras altas de los dos sentidos.
        w = 300
        lines = []
        reversed_share = R.choice([0.0, 0.0, 0.002])
        for _ in range(R.randint(6000, 9000)):
            x, y = R.uniform(0, w), R.uniform(0, 0.8)
            tri = [(x - 0.2, y), (x + 0.2, y), (x + R.uniform(-0.3, 0.3), y + R.uniform(0.02, 0.2))]
            if R.random() < reversed_share:
                tri.reverse()
            lines += polygon(tri)
        # Una figura alta de cada sentido y un agujero fino de sentido contrario.
        lines += polygon([(2.0, -1.0), (90.0, -1.0), (90.0, 2.0), (2.0, 2.0)])
        lines += polygon([(20.0, 0.3), (20.0, 0.7), (60.0, 0.7), (60.0, 0.3)])
        lines += polygon([(100.0, 0.1), (130.0, 2.0), (100.0, 2.0)])
        return line_case((0, 0, w, 1), lines, 1)
    raise ValueError(kind)


def case_events():
    """Filas de más de 128 columnas sin área densa: sucesos, con empates en la columna."""
    w = R.choice([200, 400, 1000, 4000])
    rows = R.choice([1, 2, 4])
    columns = [float(R.randint(0, w)) for _ in range(R.choice([3, 10, 60]))]
    lines = []
    for _ in range(R.choice([1, 2, 6, 15, 30, 40])):
        pts = []
        for _ in range(R.choice([3, 3, 4, 6])):
            x = R.choice(columns) + R.choice([0.0, 0.5, R.uniform(-2, 2), R.uniform(-60, 60)])
            pts.append((x, R.choice([-1.0, 0.0, R.uniform(0, rows), rows + 1.0, float(R.randint(0, rows))])))
        lines += polygon(pts)
    if R.random() < 0.3:
        lines = [l for l in lines for _ in range(2)][:64]
    return line_case((0, 0, w, rows), lines)


def case_cross():
    """Cruces dentro de la fila: el camino lento."""
    w = R.choice([1, 4, 30, 126, 128, 130, 400])
    lines = []
    for _ in range(R.choice([1, 2, 3, 6, 10, 20])):
        lines += polygon([(R.uniform(-2, w + 2), R.uniform(-0.2, 1.2)) for _ in range(R.choice([3, 4, 5]))])
    return line_case((0, 0, w, R.choice([1, 2])), lines)


def case_rows():
    w = R.randint(1, 200)
    r0 = R.randint(0, 50)
    r1 = r0 + R.randint(1, 12)
    n = R.choice([4, 9, 14, 30, 100])
    lines = raw_lines(w, r1 - r0, n, R.choice([0, 0.05]))
    # `fill` atajaría los rectángulos: no lo son.
    lines.append((0.5, 0.5, 1.5, 0.75))
    return rows_case(w, r0, r1, lines)


def keys(n, style):
    if style == "few":
        return [R.randrange(max(1, R.choice([1, 2, 3, 8]))) for _ in range(n)]
    if style == "random":
        return [R.randrange(1 << 31) for _ in range(n)]
    if style == "some":
        return [R.randrange(max(1, n // 2)) for _ in range(n)]
    if style == "asc":
        return sorted(R.randrange(n) for _ in range(n))
    if style == "desc":
        return list(range(n, 0, -1))
    if style == "desc-ties":
        return sorted((R.randrange(n // 2 + 1) for _ in range(n)), reverse=True)
    if style == "nearly":
        v = sorted(R.randrange(n) for _ in range(n))
        for _ in range(R.randint(1, 4)):
            i, j = R.randrange(n), R.randrange(n)
            v[i], v[j] = v[j], v[i]
        return v
    if style == "organ":
        return [min(i, n - i) for i in range(n)]
    if style == "saw":
        m = R.choice([2, 7, 16, 33])
        return [i % m for i in range(n)]
    raise ValueError(style)


def case_sort():
    n = R.choice([2, 3, 5, 8, 12, 17, 19, 20, 21, 25, 31, 32, 33, 34, 40, 48, 49, 63, 64, 65, 66, 96, 127, 128, 129, 200, 511, 513, 1000,
                  R.randint(2, 3000)])
    style = R.choice(["few", "random", "some", "some", "asc", "desc", "desc-ties", "nearly", "organ", "saw"])
    return sort_case(keys(n, style), R.randrange(2))


def killers():
    out = []
    for wide in (0, 1):
        for n in (64, 128, 500, 3000, 20000):
            r = subprocess.run([a.rust, "raster-killer", str(wide), str(n)], capture_output=True, check=True, timeout=60)
            k = list(struct.unpack(f"<{n}I", r.stdout))
            out.append(sort_case(k, wide))
            out.append(sort_case([x // 3 for x in k], wide))
    return out


BRANCHES = ["rectángulo de ejes", "figura de ≤12 aristas", "moderada (listas por fila)", "lista de activas", "fila pequeña: celdas",
            "fila pequeña: sucesos", "cruce → lento", "desborde → lento", "lento: celdas", "lento: sucesos", "lento: franja partida",
            "fila densa (>64)", "densa de >8192", "cortes exactos", "cortes rechazados", "franja cortada partida", "sin parciales",
            "franjas de menudas", ">4096: cortes", ">4096: 16 franjas f32", "128 franjas", "orden: inserción", "orden: inestable",
            "orden: dígitos", "sucesos: inserción", "sucesos: inestable", "finos apartados",
            "sublíneas (solo trazos: girado.py)", "fila densa abierta a la derecha"]
branches = [0] * len(BRANCHES)
total = different = traps = compared = panics = 0


def split(out):
    """Bloques por caso y la línea final de ramas."""
    stats = None
    at = out.rfind(b"\nramas ")
    if at >= 0:
        stats = [int(x) for x in out[at + 7:].split()]
        out = out[:at + 1]
    blocks = out.split(b"caso ")
    return blocks[1:], stats


def compare(name, cases, tmp):
    global total, different, traps, compared, panics
    t = time.time()
    total += len(cases)
    first = 0
    while first < len(cases):
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            f.write(b"".join(cases[first:]))
        rb = subprocess.run([a.blood, "raster", path], capture_output=True, timeout=600)
        rr = subprocess.run([a.rust, "raster", path], capture_output=True, timeout=600)
        compared += len(rr.stdout)
        blood, stats = split(rb.stdout)
        rust, _ = split(rr.stdout)
        if stats:
            for i, v in enumerate(stats):
                branches[i] += v
        for i in range(len(rust)):
            x = blood[i] if i < len(blood) else b""
            if x != rust[i]:
                different += 1
                if different <= 8:
                    u, v = x.split(b"\n"), rust[i].split(b"\n")
                    j = next((j for j, (c, d) in enumerate(zip(u, v)) if c != d), min(len(u), len(v)))
                    print(f"DIFIERE {name} caso {first + i} ({cases[first + i][:1].decode()}) línea {j}: "
                          f"blood {u[j][:120] if j < len(u) else None!r} rust {v[j][:120] if j < len(v) else None!r}")
        if rr.returncode == 0 and rb.returncode == 0:
            break
        # Rust entra en pánico (101) en el mismo caso en que Blood aborta: coinciden, y se sigue en el siguiente.
        if rr.returncode == 101 and rb.returncode == 101 and b"panicked" in rr.stderr and len(blood) == len(rust):
            panics += 1
            first += len(rust) + 1
            continue
        if rb.returncode:
            traps += 1
            print(f"Blood salió con {rb.returncode} en {name}, caso {first + len(blood)}: {rb.stderr[-600:]!r}")
        if rr.returncode:
            different += 1
            print(f"la referencia falló en {name} ({rr.returncode}), caso {first + len(rust)}: {rr.stderr[-600:]!r}")
        break
    if os.environ.get("RASTER_TIMES"):
        print(f"  {name}: {len(cases)} casos, {time.time() - t:.1f} s", flush=True)


def real_cases(tmp):
    pdfs = []
    for corpus in ("conforme", "hostil", "reales"):
        found = []
        for d, _, files in os.walk(os.path.join(a.corpus, corpus)):
            found += [os.path.join(d, f) for f in files if f.endswith(".pdf")]
        found.sort()
        found = [f for f in found if os.path.getsize(f) <= 1_500_000]
        pdfs += R.sample(found, min(a.pdfs // 3, len(found)))
    cases, used, start = [], 0, time.time()
    for pdf in pdfs:
        if time.time() - start > 8:
            break
        try:
            r = subprocess.run([a.rust, "raster-paths", "40", pdf], capture_output=True, timeout=6)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode or not r.stdout or len(r.stdout) > 6_000_000:
            continue
        data, at = r.stdout, 0
        while at < len(data):
            verbs = struct.unpack_from("<I", data, at + 66)[0]
            points = struct.unpack_from("<I", data, at + 70 + verbs)[0]
            end = at + 74 + verbs + 16 * points
            cases.append(data[at:end])
            at = end
        used += 1
    return cases, used, len(pdfs)


with tempfile.TemporaryDirectory(prefix="raster") as tmp:
    tmp = a.keep or tmp
    os.makedirs(tmp, exist_ok=True)
    real, used, offered = real_cases(tmp)
    # En trozos: un aborto señala su archivo y la salida no se acumula toda en memoria.
    for i in range(0, len(real), 400):
        compare(f"reales{i // 400}", real[i:i + 400], tmp)
    groups = [("rectangulos", case_rect, 3000), ("trazados", case_paths, 3000), ("tramos", case_lines, 2000),
              ("moderadas", case_moderate, 120), ("activas", case_active, 30), ("densas", case_dense, 700),
              ("sucesos", case_events, 900), ("cruces", case_cross, 1500), ("filas", case_rows, 500), ("orden", case_sort, 2500)]
    for name, make, k in groups:
        compare(name, [make() for _ in range(n_of(k))], tmp)
    compare("montones", killers(), tmp)
    big = [("cut-refused", 6), ("tiny", 6), ("full", 1), ("breaks", 3), ("breaks-random", 1), ("inputs", 2), ("inputs-both", 2), ("thin", 3)]
    for kind, k in big:
        compare(kind, [big_case(kind) for _ in range(n_of(k))], tmp)
    # La regla par-impar con contornos finos en una fila enorme: Rust entra en pánico (índice fuera de rango) y Blood aborta.
    path = os.path.join(tmp, "panico")
    lines = []
    for _ in range(9000):
        x, y = R.uniform(0, 300), R.uniform(0, 0.8)
        lines += polygon([(x - 0.2, y), (x + 0.2, y), (x + R.uniform(-0.3, 0.3), y + R.uniform(0.02, 0.2))])
    with open(path, "wb") as f:
        f.write(line_case((0, 0, 300, 1), lines, 2))
    codes = [subprocess.run([b, "raster", path], capture_output=True, timeout=120).returncode for b in (a.blood, a.rust)]
    panic = "los dos abortan" if codes[0] != 0 and codes[1] != 0 else f"códigos {codes[0]}/{codes[1]}"
    if (codes[0] == 0) != (codes[1] == 0):
        different += 1
        print(f"DIFIERE el caso de pánico: {panic}")

print("ramas (veces): " + ", ".join(f"{n} {v}" for n, v in zip(BRANCHES, branches)))
unused = [n for n, v in zip(BRANCHES, branches) if v == 0]
if unused:
    print("ramas sin ningún caso: " + ", ".join(unused))
print(f"par-impar con finos en fila enorme: {panic}; otros pánicos comunes: {panics}")
print(f"casos {total} ({len(real)} de trazados de {used} PDF), {compared / 1e6:.0f} MB comparados, diferencias {different}, "
      f"abortos {traps}, {time.time() - t0:.0f} s")
sys.exit(1 if different or traps else 0)
