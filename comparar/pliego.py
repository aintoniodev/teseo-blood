"""Compara `comparar pliego` (Blood) con `referencia pliego` (Rust): el motor de imágenes de Pliego, etapa a etapa.
Todos los reales van como bits y las imágenes como longitud y FNV-1a de 64 bits.

uso: python3 -I comparar/pliego.py BLOOD RUST [--seed 1] [--scale 1.0] [--keep DIR] [--only PREFIJOS]

Archivo de casos (little-endian): u32 n, y por caso u32 largo + cuerpo. El cuerpo empieza con u8 clase:
  1  números:    u32 n + n×u64 (bits de f64)
  2  páginas:    u8 n + páginas, opciones, u32 etapas, f64 intensidad, u32 lado de reducción
  3  registro:   u32 n + análisis fabricados, u32 m + m×(u32, u32)
  4  geometría:  página, proyección, muestreo, limpieza, composición y tinta con parámetros arbitrarios
Una página es u8 0 + receta sintética, o u8 1 + u32 ancho, alto y u8 modo (bytes, color, ruido o rectángulos).
`referencia` lanza `referencia-pliego`, que tiene que estar a su lado.
"""
import argparse, math, os, random, struct, subprocess, sys, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood")
p.add_argument("rust")
p.add_argument("--seed", type=int, default=1)
p.add_argument("--scale", type=float, default=1.0)
p.add_argument("--keep", help="guarda aquí el archivo de casos")
p.add_argument("--only", help="compara solo las líneas que empiezan así (lista separada por comas)")
a = p.parse_args()
t0 = time.time()
R = random.Random(a.seed)
NAN, INF = float("nan"), float("inf")


def n_of(k):
    return max(1, int(k * a.scale))


def u8(v):
    return struct.pack("<B", v)


def u32(v):
    return struct.pack("<I", v)


def u64(v):
    return struct.pack("<Q", v & 0xFFFFFFFFFFFFFFFF)


def f64(*v):
    return b"".join(struct.pack("<d", x) for x in v)


def f32(*v):
    return b"".join(struct.pack("<f", x) for x in v)


def opt(v):
    return u8(0) if v is None else u8(1) + v


def seed64():
    return u64(R.getrandbits(64))


# Números sueltos.

def numbers_case():
    xs = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 1.5, 2.5, -1.5, -2.5, 254.5, 255.0, 255.5, 256.0, -0.4999999999999999,
          0.49999999999999994, NAN, INF, -INF, 1e300, -1e300, 4503599627370495.5, 4503599627370496.0, 5e-324,
          0.005, -0.005, 1.005, 2.675, 0.125, 0.375, -0.125, -0.375, 1e15 + 0.125, 9.999999999999999e20, 1e21]
    xs += [k / 8 for k in range(-41, 42, 2)]
    for _ in range(n_of(600)):
        r = R.random()
        if r < 0.3:
            xs.append(struct.unpack("<d", struct.pack("<Q", R.getrandbits(64)))[0])
        elif r < 0.6:
            xs.append(R.uniform(-30, 300))
        elif r < 0.8:
            xs.append(R.randint(-100000, 100000) / 1000 + R.choice([0.0, 0.0005, 0.005, -0.005]))
        else:
            xs.append(R.randint(-2000, 2000) / 8)
    return u8(1) + u32(len(xs)) + f64(*xs)


# Páginas.

TEXT, RULED, PLATE, MIXED = 0, 1, 2, 3


def spec(w, h, style, seed, skew=0.0, paper=(236, 230, 216), ink=26, shadow=0.0, stain=0.0, noise=0.0, bleed=0.0,
         desk=None, truth=False):
    return (u8(0) + u32(w) + u32(h) + f64(skew) + u8(style) + bytes(paper) + u8(ink) + f64(shadow, stain, noise, bleed)
            + opt(None if desk is None else f64(*desk)) + u64(seed) + u8(truth))


def golden():
    return [
        spec(450, 600, TEXT, 11, skew=-2.3, shadow=0.5, stain=0.6, noise=2.5),
        spec(450, 600, RULED, 12, skew=1.4, shadow=0.4, noise=2.0),
        spec(450, 600, PLATE, 13, skew=-0.8, shadow=0.3, noise=1.5, bleed=0.12),
        spec(500, 650, TEXT, 14, skew=3.0, shadow=0.3, noise=2.0, desk=(0.3, 0.84)),
    ]


def random_spec(w=None, h=None, truth=None, desk=None):
    w = w or R.randint(150, 620)
    h = h or int(w * R.uniform(0.7, 1.6))
    paper = R.choice([(236, 230, 216), (250, 250, 250), (219, 202, 160), (200, 200, 204),
                      tuple(R.randint(120, 255) for _ in range(3))])
    if desk is None:
        desk = R.random() < 0.3
    return spec(w, h, R.randrange(4), R.getrandbits(40), skew=R.choice([0.0, R.uniform(-4, 4), R.uniform(-12, 12)]),
                paper=paper, ink=R.choice([26, 26, R.randint(0, 130)]),
                shadow=R.choice([0.0, R.random()]), stain=R.choice([0.0, R.random()]),
                noise=R.choice([0.0, R.uniform(0, 6)]), bleed=R.choice([0.0, 0.0, R.uniform(0, 0.4)]),
                desk=(R.uniform(0, 0.5), R.uniform(0.55, 0.95)) if desk else None,
                truth=(R.random() < 0.1) if truth is None else truth)


def raw(w, h, mode, body):
    return u8(1) + u32(w) + u32(h) + u8(mode) + body


def flat(w, h, color):
    return raw(w, h, 1, bytes(color))


def noise_page(w, h):
    return raw(w, h, 2, seed64())


def bytes_page(w, h):
    return raw(w, h, 0, R.randbytes(w * h * 3))


def rect(x0, y0, x1, y1, c):
    return struct.pack("<4I", x0, y0, x1, y1) + bytes(c)


def rects(w, h, bg, items, amount):
    return raw(w, h, 3, bytes(bg) + u32(len(items)) + b"".join(items) + u8(amount) + seed64())


def scan_like(w, h):
    """Papel con «renglones», a veces una lámina y sombras de lomo."""
    paper = tuple(R.randint(170, 250) for _ in range(3))
    items = []
    left, right = int(w * R.uniform(0.06, 0.2)), int(w * R.uniform(0.8, 0.94))
    top, bottom = int(h * R.uniform(0.06, 0.2)), int(h * R.uniform(0.75, 0.94))
    step = max(4, int(h * R.uniform(0.02, 0.045)))
    tall = max(1, step // 3)
    for y in range(top, bottom, step):
        x = left
        while x < right - 3:
            word = R.randint(3, max(4, w // 14))
            items.append(rect(x, y, min(x + word, right), y + tall, (R.randint(10, 80),) * 3))
            x += word + R.randint(2, 8)
    if R.random() < 0.4:
        x0, y0 = R.randint(left, max(left, right - 20)), R.randint(top, max(top, bottom - 20))
        items.append(rect(x0, y0, min(w, x0 + R.randint(w // 8, w // 2)), min(h, y0 + R.randint(h // 8, h // 2)),
                          tuple(R.randint(0, 200) for _ in range(3))))
    if R.random() < 0.5:
        edge = R.randint(1, max(2, w // 12))
        side = R.random() < 0.5
        for k in range(4):
            v = tuple(max(0, c - 25 * (4 - k)) for c in paper)
            x0 = k * edge // 4
            items.append(rect(x0, 0, x0 + edge // 4 + 1, h, v) if side else rect(w - x0 - edge // 4 - 1, 0, w - x0, h, v))
    if R.random() < 0.3:
        items.append(rect(int(w * 0.1), int(h * 0.97), int(w * 0.9), h, (12, 12, 12)))
    return rects(w, h, paper, items, R.choice([0, 2, 5]))


def on_desk(w, h):
    """Una hoja rectangular sobre una mesa de otro color."""
    desk = R.choice([(40, 36, 30), (92, 64, 44), (130, 132, 138), (25, 60, 40)])
    paper = R.choice([(232, 228, 215), (246, 246, 244), (214, 200, 168)])
    m = R.uniform(0.04, 0.26)
    x0, x1 = int(w * m), int(w * (1 - m * R.uniform(0.7, 1.3)))
    y0, y1 = int(h * m * R.uniform(0.5, 1.2)), int(h * (1 - m))
    items = [rect(x0, y0, x1, y1, paper)]
    step = max(5, (y1 - y0) // 24)
    for y in range(y0 + 2 * step, y1 - 2 * step, step):
        items.append(rect(x0 + (x1 - x0) // 10, y, x1 - (x1 - x0) // 10, y + step // 3, (30, 30, 32)))
    return rects(w, h, desk, items, R.choice([0, 1, 4]))


# Opciones: Adjustments, Override, Settings.

def options(strength=None, edge=None, resample=None):
    strength = strength if strength is not None else R.choice([1.0, 1.0, 0.0, R.random(), 1.6, -0.2])
    adjust = (u8(R.random() < 0.85) + u8(R.random() < 0.8) + u8(R.random() < 0.8) + u8(R.random() < 0.9) + f32(strength)
              + u8(R.random() < 0.6) + f32(R.choice([0.0, 25.0, 40.0, 100.0, R.uniform(0, 120)]))
              + f32(R.choice([0.0, 20.0, 55.0, 100.0, R.uniform(0, 120)]))
              + f32(R.choice([0.0, 30.0, 70.0, 100.0, R.uniform(0, 120)])))
    manual = (opt(f32(R.uniform(-6, 6)) if R.random() < 0.15 else None)
              + opt(f32(R.uniform(-0.1, 0.1)) if R.random() < 0.15 else None))
    edge = edge if edge is not None else R.choice([1440, 1440, 1440, 1440, 700, 300, 0, 3000])
    resample = resample if resample is not None else R.randrange(4)
    return adjust + manual + u8(resample) + u8(R.random() < 0.3) + u32(edge) + u32(R.choice([0, 0, 1, 2, 3, 7]))


def pages_case(pages, flags, **kw):
    strength = R.choice([1.0, 1.0, 0.5, 0.0, R.random()])
    return (u8(2) + u8(len(pages)) + b"".join(pages) + options(**kw) + u32(flags) + f64(strength)
            + u32(R.choice([1440, 500, 200, 37, 1, 0, 4000])))


# Análisis fabricados.

def bounds(l, t, r, b):
    return f64(l, t, r, b)


def random_bounds(spread=0.45):
    return bounds(R.uniform(0, spread), R.uniform(0, spread), R.uniform(1 - spread, 1), R.uniform(1 - spread, 1))


def corners(jitter=0.12):
    out = b""
    for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)):
        out += f64(abs(x - R.uniform(0, jitter)), abs(y - R.uniform(0, jitter)))
    return out


def analysis(layout=False):
    angle = R.choice([0.0, R.uniform(-4, 4)])
    color = [R.uniform(100, 255) for _ in range(3)]
    stock = None
    if R.random() < 0.85:
        stock = (f64(*color) + f64(R.choice([0.0, R.uniform(0, 8)])) + (random_bounds(0.12) if R.random() < 0.6 else bounds(0, 0, 1, 1))
                 + opt(random_bounds(0.1) if R.random() < 0.3 else None)
                 + seed64() + u8(R.randint(60, 230)) + u8(R.randint(0, 40))
                 + opt(seed64() + u8(R.randint(20, 200)) + u8(R.randint(0, 60)) if R.random() < 0.35 else None)
                 + opt(seed64() + u8(R.randint(20, 200)) + u8(R.randint(0, 60)) if R.random() < 0.35 else None))
    ink = f64(R.uniform(0, 150), R.random(), R.random()) if R.random() < 0.8 else None
    similar = R.choice([(0.14, 0.12, 0.86, 0.88), (0.2, 0.3, 0.8, 0.5)])
    wobble = lambda v: v + R.uniform(-0.02, 0.02)
    print_b = bounds(*(wobble(v) for v in similar)) if layout else random_bounds(0.3)
    bbox = bounds(*(wobble(v) for v in similar)) if layout else random_bounds(0.3)
    capture = None
    if R.random() < (0.3 if layout else 0.2):
        capture = f64(R.choice([0.7, 0.72, 0.75, 1.3, R.uniform(0.5, 1.6)]), R.uniform(0.5, 1)) + random_bounds(0.2)
    return (f32(angle, R.uniform(-0.05, 0.05), R.uniform(-0.05, 0.05)) + u8(R.random() < 0.2)
            + f64(*(color if R.random() < 0.8 else [R.uniform(0, 255) for _ in range(3)])) + opt(stock) + opt(ink)
            + opt(print_b if R.random() < 0.9 else None) + opt(bbox if R.random() < 0.9 else None) + u8(R.random() < 0.3)
            + opt(capture) + opt(corners() if capture or R.random() < 0.2 else None)
            + f64(R.choice([0.75, 0.76, 0.77, R.uniform(0.4, 2.0)]) if layout else R.uniform(0.4, 2.0)))


def register_case():
    n = R.randint(1, 9)
    pages = b"".join(analysis(layout=R.random() < 0.8) for _ in range(n))
    m = R.choice([n, n, 0, max(0, n - 2), n + 2])
    base = (R.choice([612, 1200, 900]), R.choice([792, 1600, 1100]))
    sizes = b""
    for _ in range(m):
        w, h = base if R.random() < 0.7 else (R.randint(1, 3000), R.randint(1, 3000))
        sizes += u32(w + R.choice([0, 0, 3, -3 if w > 3 else 0])) + u32(h + R.choice([0, 0, 5]))
    return u8(3) + u32(n) + pages + u32(m) + sizes


def registration():
    return (u8(R.random() < 0.85) + f64(R.uniform(0.6, 1.8), R.uniform(0.6, 1.8), R.uniform(-0.15, 0.15))
            + opt(f64(R.uniform(20, 500), R.uniform(20, 500)) if R.random() < 0.5 else None) + u8(R.random() < 0.3))


def geometry_case():
    w, h = R.choice([(1, 1), (2, 3), (3, 2), (R.randint(4, 40), R.randint(4, 40))] + [(R.randint(40, 420), R.randint(40, 420))] * 8)
    page = R.choice([noise_page, bytes_page, scan_like, on_desk])(w, h) if w >= 40 and h >= 40 else noise_page(w, h)
    color = [R.uniform(0, 255) for _ in range(3)]
    gw, gh = R.randint(1, 300), R.randint(1, 300)
    if R.random() < 0.3:
        gw, gh = w, h
    geometry = (u32(gw) + u32(gh) + f64(R.choice([1.0, R.uniform(0.5, 1.8)]), R.choice([1.0, R.uniform(0.5, 1.8)]))
                + f64(R.choice([0.0, R.uniform(-30, 30)]), R.choice([0.0, R.uniform(-30, 30)]))
                + f64(R.choice([0.0, R.uniform(-0.2, 0.2), R.uniform(-3.2, 3.2)])))
    region = f64(R.uniform(-20, 80), R.uniform(-20, 80), R.uniform(gw, 2 * gw + 40), R.uniform(gh, 2 * gh + 40)) if R.random() < 0.3 else None
    b = random_bounds() if R.random() < 0.8 else bounds(0, 0, 1, 1)
    body = (u8(4) + page + b + f64(R.choice([0.0, R.uniform(-8, 8)])) + corners(R.choice([0.0, 0.12, 0.3])) + f64(*color)
            + opt(f64(R.uniform(0, 8)) if R.random() < 0.6 else None) + u8(R.random() < 0.5) + geometry + opt(region)
            + u8(R.randrange(4)) + analysis() + f64(R.choice([1.0, R.random(), 0.0])) + options())
    for _ in range(2):
        body += opt(registration() if R.random() < 0.6 else None)
    return body


def cases():
    every = 1 | 2 | 4 | 8
    out = [numbers_case()]
    out += [pages_case([g], every, edge=1440) for g in golden()]
    out.append(pages_case(golden()[:3], 4, edge=1440))
    out.append(pages_case([spec(1275, 1650, MIXED, 21, skew=2.7, shadow=0.5, stain=0.5, noise=3.0, bleed=0.1)], every, edge=1440))
    out.append(pages_case([spec(900, 1200, MIXED, 22, skew=-1.9, shadow=0.4, noise=3.0, desk=(0.2, 0.84))], every, edge=1440))
    out.append(pages_case([spec(1500, 2000, TEXT, 23, skew=1.1, stain=0.4, noise=2.0)], 4, edge=1440, resample=3))
    # Varias hojas iguales, para que el registro encuentre un diseño común.
    for style in (TEXT, RULED):
        same = [spec(420, 560, style, R.getrandbits(30), skew=R.uniform(-1, 1), noise=1.5) for _ in range(4)]
        out.append(pages_case(same, 4, edge=1440))
    out += [pages_case([random_spec()], every) for _ in range(n_of(12))]
    out += [pages_case([random_spec(desk=True)], every) for _ in range(n_of(4))]
    # Hojas sobre una mesa que el detector sí encuentra, cerca y lejos.
    for fill in [(0.74, 0.9)] * n_of(10) + [(0.35, 0.6)] * n_of(6):
        near = fill[0] > 0.7
        sheet = spec(R.randint(420, 700) if near else R.randint(500, 800), R.randint(560, 900) if near else R.randint(650, 950),
                     R.randrange(4), R.getrandbits(30), skew=R.uniform(-4, 4), noise=R.uniform(0, 3), shadow=R.random() * 0.4,
                     desk=(R.uniform(0, 0.38), R.uniform(*fill)))
        out.append(pages_case([sheet], every))
    out += [pages_case([random_spec(truth=True) for _ in range(R.randint(2, 3))], 4) for _ in range(n_of(2))]
    out += [pages_case([scan_like(R.randint(340, 600), R.randint(340, 760))], every) for _ in range(n_of(8))]
    out += [pages_case([on_desk(R.randint(340, 620), R.randint(340, 760))], every) for _ in range(n_of(8))]
    for w, h in [(1, 1), (1, 2), (2, 1), (1, 37), (37, 1), (2, 2), (3, 3), (5, 7), (149, 150), (150, 149), (151, 151),
                 (339, 341), (340, 340), (1, 1600), (1600, 1), (2000, 3), (3, 2000)]:
        out.append(pages_case([noise_page(w, h)], every))
    out.append(pages_case([flat(400, 500, (255, 255, 255))], every))
    out.append(pages_case([flat(400, 500, (0, 0, 0))], every))
    out.append(pages_case([flat(400, 500, (228, 219, 190))], every))
    out.append(pages_case([flat(1, 1, (0, 0, 0))], every))
    out.append(pages_case([flat(600, 420, (128, 128, 128))], every))
    out.append(pages_case([noise_page(360, 380)], every))
    out.append(pages_case([flat(0, 5, (1, 2, 3))], every))
    out.append(pages_case([flat(5, 0, (1, 2, 3))], every))
    out.append(pages_case([noise_page(30, 20), flat(0, 0, (0, 0, 0))], every))
    out += [register_case() for _ in range(n_of(150))]
    out += [geometry_case() for _ in range(n_of(160))]
    return out


def run(binary, path, threads):
    env = dict(os.environ)
    env.pop("PLIEGO_THREADS", None)
    if threads:
        env["PLIEGO_THREADS"] = threads
    r = subprocess.run([binary, "pliego", path], capture_output=True, env=env, timeout=600)
    return r.returncode, r.stdout, r.stderr


def split(text):
    """La salida de cada caso, por separado."""
    out = []
    for line in text.decode("utf-8", "replace").split("\n"):
        if line.startswith("case "):
            out.append([])
        if out:
            if a.only and not line.startswith(tuple(a.only.split(",")) + ("case ",)):
                continue
            out[-1].append(line)
    return out


def main():
    built = cases()
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(a.keep or tmp, "pliego.cases")
        if a.keep:
            os.makedirs(a.keep, exist_ok=True)
        with open(path, "wb") as f:
            f.write(u32(len(built)) + b"".join(u32(len(c)) + c for c in built))
        code, out, err = run(a.rust, path, None)
        if code != 0:
            done = len(split(out))
            print(f"Rust terminó con {code} en el caso {done - 1}: {err.decode('utf-8', 'replace')[-800:]}")
        want = split(out)
        differences = 0
        traps = 0
        lines = sum(len(c) for c in want)
        for threads in ("1", "2", None):
            bcode, bout, berr = run(a.blood, path, threads)
            got = split(bout)
            label = threads or "todos"
            if bcode != code or (code == 0 and berr != err):
                traps += 1
                print(f"PLIEGO_THREADS={label}: salida {bcode} (Rust {code}) en el caso {len(got) - 1}: "
                      f"{berr.decode('utf-8', 'replace')[-600:]}")
            shown = 0
            for i in range(max(len(want), len(got))):
                w = want[i] if i < len(want) else []
                g = got[i] if i < len(got) else []
                if w != g:
                    differences += 1
                    if shown < 4:
                        shown += 1
                        k = next((k for k in range(min(len(w), len(g))) if w[k] != g[k]), min(len(w), len(g)))
                        print(f"PLIEGO_THREADS={label} caso {i} línea {k}:\n  rust  {w[k][:300] if k < len(w) else '(nada)'}"
                              f"\n  blood {g[k][:300] if k < len(g) else '(nada)'}")
    print(f"pliego: {len(built)} casos × 3 (PLIEGO_THREADS 1, 2, todos), {lines} líneas, "
          f"{differences} diferencias, {traps} salidas distintas, {time.time() - t0:.0f} s")
    sys.exit(1 if differences or traps or code != 0 else 0)


main()
