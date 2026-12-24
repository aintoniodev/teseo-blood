"""Compara `comparar stroke` (Blood) con `referencia stroke` (Rust) byte a byte: el trazo del modo exacto.

Uso: python3 -I comparar/stroke.py BLOOD RUST CARPETA_PDF... [--seed N] [--escala X] [--pdfs N] [--guardar ARCHIVO]
"""
import argparse, math, os, random, struct, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="*")
p.add_argument("--seed", type=int, default=1); p.add_argument("--escala", type=float, default=1.0)
p.add_argument("--pdfs", type=int, default=250); p.add_argument("--guardar")
a = p.parse_args()
R = random.Random(a.seed)
NAN, INF = float("nan"), float("inf")
BUTT, ROUND, SQUARE = 0, 1, 2
MOVE, LINE, CUBIC, CLOSE = 0, 1, 2, 3
skipped = {}

def u8(x): return struct.pack("<B", x)
def u32(x): return struct.pack("<I", x & 0xFFFFFFFF)
def u64(x): return struct.pack("<Q", x & 0xFFFFFFFFFFFFFFFF)
def f64(x): return struct.pack("<d", x)
def pt(q): return f64(q[0]) + f64(q[1])
def path_bytes(cmds): return u32(len(cmds)) + b"".join(u8(v) + b"".join(pt(q) for q in qs) for v, qs in cmds)
def style_bytes(s):
    w, cap, join, miter, dash, phase = s
    return f64(w) + u8(cap) + u8(join) + f64(miter) + u32(len(dash)) + b"".join(f64(v) for v in dash) + f64(phase)

# ---------------------------------------------------------------- generadores

def coordenadas():
    """Una clase de coordenadas para todo un trazado."""
    k = R.random()
    if k < .3: return "rejilla", lambda: float(R.randrange(-8, 9))
    if k < .72: return "normal", lambda: R.uniform(-10, 10)
    if k < .78: s = 10.0 ** R.randrange(-3, 4); return "escala", lambda: R.uniform(-10, 10) * s
    if k < .84: return "lejos", lambda: 1e6 + R.uniform(-10, 10)
    if k < .88: s = 10.0 ** R.choice([-150, -40, 40, 150]); return "extrema", lambda: R.uniform(-10, 10) * s
    if k < .93: return "raro", lambda: R.choice([0.0, -0.0, NAN, INF, -INF, 1e300, -1e300, 1.0, -2.0, R.uniform(-5, 5), R.uniform(-5, 5), R.uniform(-5, 5)])
    return "cuarto", lambda: R.randrange(-40, 41) / 4.0

def trazado():
    clase, c = coordenadas()
    curvas = clase not in ("raro", "extrema", "lejos")
    punto = lambda: (c(), c())
    cmds = []
    ultimo = None
    for _ in range(R.choice([1, 1, 1, 2, 3])):
        if R.random() < .9:
            ultimo = punto(); cmds.append((MOVE, [ultimo]))
        for _ in range(R.choice([0, 1, 1, 2, 2, 3, 4, 6])):
            k = R.random()
            if k < .08 and ultimo is not None: q = ultimo                                      # tramo de longitud cero
            elif k < .14 and len(cmds) >= 2 and cmds[-1][1] and cmds[-2][1]: q = cmds[-2][1][-1]  # giro de 180 grados
            elif k < .2 and ultimo is not None: q = (ultimo[0], c())
            else: q = punto()
            if curvas and R.random() < .2:
                if R.random() < .15 and ultimo is not None: cmds.append((CUBIC, [ultimo, q, q]))
                else: cmds.append((CUBIC, [punto(), punto(), q]))
            else:
                cmds.append((LINE, [q]))
            ultimo = q
        if R.random() < .35:
            cmds.append((CLOSE, []))
            if R.random() < .08: cmds.append((CLOSE, []))
    if R.random() < .03: cmds = [(CLOSE, [])] + cmds
    if R.random() < .02: cmds = []
    if clase == "cuarto" and R.random() < .2 and ultimo is not None: cmds += [(MOVE, [ultimo]), (CLOSE, [])]
    return clase, cmds

def puntos_de(cmds): return [q for _, qs in cmds for q in qs]

def tamano(cmds):
    xs = [q for q in puntos_de(cmds) if math.isfinite(q[0]) and math.isfinite(q[1])]
    if not xs: return (0.0, 0.0, 1.0, 1.0)
    return (min(q[0] for q in xs), min(q[1] for q in xs), max(q[0] for q in xs), max(q[1] for q in xs))

def diagonal(cmds):
    x0, y0, x1, y1 = tamano(cmds)
    return math.hypot(x1 - x0, y1 - y0)

def estilo(esc, hair):
    k = R.random()
    if hair: w = 0.0 if R.random() < .93 else R.choice([1.0, -1.0, NAN])
    elif k < .45: w = R.uniform(.02, .5) * esc
    elif k < .65: w = float(R.choice([1, 2, 4])) * (1.0 if esc < 1000 else esc / 20)
    elif k < .72: w = R.choice([1e-9, 1e-12, 1e-150, 1e-300, 5e-324]) * R.choice([1, esc])
    elif k < .8: w = R.choice([1e3, 1e9, 1e150, 1e300]) * R.choice([1, esc])
    elif k < .82: w = R.choice([0.0, -0.0, -1.0, NAN, INF, -INF])
    else: w = R.uniform(.5, 3) * esc
    cap, join = R.randrange(3), R.randrange(3)
    miter = R.choice([10.0, 10.0, 1.0, 1.0000001, 1.4142135623730951, 2.0, 4.0, 0.0, -1.0, INF, NAN, 1e12, R.uniform(1, 5)])
    dash, phase = [], 0.0
    if R.random() < .5:
        def v():
            k = R.random()
            if k < .25: return 0.0
            if k < .5: return float(R.randrange(1, 5)) * (esc / 8 if esc > 20 or esc < .5 else 1)
            if k < .95: return R.uniform(.02, .6) * esc
            return R.choice([1e-3 * esc, 100 * esc, -0.0, 1e-300, 1e300])
        dash = [v() for _ in range(R.choice([1, 1, 2, 2, 2, 3, 4, 5, 6]))]
        if R.random() < .06: dash[R.randrange(len(dash))] = R.choice([-1.0, NAN, INF, -INF])
        if R.random() < .04: dash = [R.choice([0.0, -0.0])] * len(dash)
        if R.random() < .07: dash = [0.0 if i % 2 == 0 else x for i, x in enumerate(dash)]   # solo puntos
        if R.random() < .04: dash = [x if i % 2 == 0 else 0.0 for i, x in enumerate(dash)]   # sin huecos
        total = sum(x for x in dash if math.isfinite(x))
        k = R.random()
        if k < .4: phase = 0.0
        elif k < .7: phase = R.uniform(-4, 4) * (total or 1)
        elif k < .8 and dash: phase = R.choice([1, -1]) * sum(dash[:R.randrange(len(dash)) + 1])
        elif k < .95: phase = R.choice([1e9, -1e9, -1e-300, 1e300, -0.0]) 
        else: phase = R.choice([NAN, INF])
    return (w, cap, join, miter, dash, phase)

def matriz():
    k = R.random()
    if k < .15: return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if k < .3: s = R.uniform(.1, 30); return (s, 0.0, 0.0, -s, 0.0, 0.0)
    if k < .45: return (10.0 ** R.randrange(0, 4), 0.0, 0.0, 10.0 ** -R.randrange(0, 4), 0.0, 0.0)
    if k < .55: t = R.uniform(0, 6.28); s = R.uniform(.2, 8); return (s * math.cos(t), s * math.sin(t), -s * math.sin(t), s * math.cos(t), 0.0, 0.0)
    if k < .66: return (R.uniform(-5, 5), R.uniform(-5, 5), R.uniform(-5, 5), R.uniform(-5, 5), 0.0, 0.0)
    if k < .76: x, y = R.uniform(-5, 5), R.uniform(-5, 5); return (x, y, 2 * x, 2 * y, 0.0, 0.0)   # singular
    if k < .82: return R.choice([(1.0, 0.0, 0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0, 0.0, 0.0)])
    if k < .9: s = 10.0 ** R.choice([-200, -8, 8, 200]); return (s, 0.0, 0.0, s, 0.0, 0.0)
    if k < .93: return (R.choice([NAN, INF, 1.0]), 0.0, R.choice([0.0, NAN]), R.choice([INF, -INF, 1.0]), 0.0, 0.0)
    return (1.0, R.uniform(-3, 3), 0.0, 1.0, 0.0, 0.0)

# ---------------------------------------------------------------- lo que en Rust no acaba

def periodo(dash):
    v = dash * 2 if len(dash) % 2 else dash
    return v, sum(v)

def descartar(cmds, style, mode, extra, m=None):
    """Motivo para no probar la entrada en ninguno de los dos, o None."""
    w, cap, join, miter, dash, phase = style
    pts = puntos_de(cmds)
    # Una caja cuyo ancho desborda a infinito deja la rejilla con 0x0 celdas y Rust entra en pánico al consultarla
    # (`compara_panico` comprueba que Blood aborta igual).
    lejos = [abs(c) for q in pts for c in q if math.isfinite(c)]
    if mode == 2 and lejos and m is not None: lejos = [max(lejos) * max((abs(v) for v in m if math.isfinite(v)), default=0.0) * 2]
    alcance = max(lejos, default=0.0) + (abs(w) * min(max(abs(miter), 1.0), 1e17) if math.isfinite(w) and math.isfinite(miter) else abs(w) if math.isfinite(w) else 0.0)
    if alcance > 4e307: return "Rust entra en pánico: rejilla sin celdas"
    # Lo mismo con un solo punto tan lejos que el radio se pierde al sumarlo: la caja no mide nada.
    radio = 1.0 if mode == 2 else abs(w) if math.isfinite(w) else 0.0
    if len(set(q for q in pts if all(map(math.isfinite, q)))) <= 1 and max(lejos, default=0.0) > 1e6 and max(lejos) > radio * 1.8e16:
        return "Rust entra en pánico: rejilla sin celdas"
    finito = all(math.isfinite(c) for q in pts for c in q)
    if any(v == CUBIC for v, _ in cmds):
        grande = max((abs(c) for q in pts for c in q), default=0.0)
        d = diagonal(cmds)
        if not finito or grande > 1e100: return "curva con coordenadas no finitas"
        if d > 0 and d < 1e-3 * grande: return "curva diminuta lejos del origen"
        if 0 < d < 1e-100: return "curva diminuta"
        if mode == 1 and not (math.isfinite(extra) and extra >= 1e-7 * d and extra > 0): return "curva sin tolerancia"
    if not dash or not all(math.isfinite(v) and v >= 0 for v in dash) or not any(dash) or not math.isfinite(phase): return None
    v, per = periodo(dash)
    # Un encendido que se pierde al redondear cuenta como cero: el patrón se queda sin tramos, el tope no cuenta
    # nada y Rust da vueltas sin fin (con 1e16 vueltas `k + 1.0 == k`). Blood hace lo mismo.
    sin_encendido = all(x <= per * 1e-15 for x in v[::2])
    huecos = any(x > 0 for x in v[1::2])
    hair = mode == 2
    cortado = huecos and (hair or (sin_encendido and cap != BUTT))
    if not cortado or not math.isfinite(per) or per <= 0: return None
    largo, prev, start = 0.0, None, None
    for verb, qs in cmds:
        if verb == MOVE: prev = start = qs[0]; continue
        if verb == CLOSE:
            if prev is not None and start is not None: largo += math.hypot(start[0] - prev[0], start[1] - prev[1]); prev = start
            continue
        for q in qs:
            if prev is None: prev = start = q
            largo += math.hypot(q[0] - prev[0], q[1] - prev[1]); prev = q
    off = abs(phase % per)
    vueltas = (largo + off) / per
    if not math.isfinite(vueltas): return "guiones sobre una longitud no finita" if sin_encendido else None
    if sin_encendido: return "guiones de longitud cero casi sin fin" if vueltas > 2e4 else None
    coste = vueltas * len(v)
    tope = extra if hair else 4_000_000
    return "guiones demasiado caros de construir" if 2e4 < coste <= min(tope, 1e8) else None

def rejilla_enorme(cmds, style, mode, extra):
    """Un trazo ancho sobre curvas aplanadas al detalle: miles de primitivas que ocupan media rejilla (cientos de
    millones de entradas en los dos lenguajes). Se generan pocas."""
    if not any(v == CUBIC for v, _ in cmds) or mode == 1: return False
    d = diagonal(cmds)
    w = style[0]
    if mode == 2:
        a_, b_, c_, d_ = extra[0][:4]
        x0, y0, x1, y1 = tamano(cmds)
        d = math.hypot(a_ * (x1 - x0), b_ * (x1 - x0)) + math.hypot(c_ * (y1 - y0), d_ * (y1 - y0))
        w = 1.0
    return math.isfinite(w) and math.isfinite(d) and abs(w) > .03 * d

# ---------------------------------------------------------------- consultas

def serie(n, lo, hi, libre):
    k = R.random()
    if k < .5: t = [lo + (hi - lo) * (i + .5) / n for i in range(n)]
    elif k < .7: t = [float(math.floor(lo)) + i * .5 for i in range(n)]
    else: t = sorted(R.uniform(lo, hi) for _ in range(n))
    if libre and R.random() < .06:
        i = R.randrange(n); t[i] = R.choice([NAN, INF, -INF, t[0], 1e300])
    return t

def consultas(cmds, style, solido, n_series=5, n_puntos=8):
    w = style[0]
    r = abs(w) / 2 if math.isfinite(w) and w != 0 else 1.0
    x0, y0, x1, y1 = tamano(cmds)
    esc = max(x1 - x0, y1 - y0, 1e-300)
    r = min(r, 4 * esc)
    pts = [q for q in puntos_de(cmds) if math.isfinite(q[0]) and math.isfinite(q[1])] or [(0.0, 0.0)]
    def cerca():
        q = R.choice(pts)
        if R.random() < .5:
            q2 = R.choice(pts); s = R.random()
            q = (q[0] + (q2[0] - q[0]) * s, q[1] + (q2[1] - q[1]) * s)
        k = R.random()
        if k < .2: return q
        if k < .4: return (q[0] + R.choice([-r, 0.0, r]), q[1] + R.choice([-r, 0.0, r]))
        return (q[0] + R.uniform(-1.6, 1.6) * r, q[1] + R.uniform(-1.6, 1.6) * r)
    def direccion():
        k = R.random()
        if k < .35: return (1.0, 0.0)
        if k < .45: return (0.0, 1.0)
        if k < .75: t = R.uniform(0, 6.28); return (math.cos(t), math.sin(t))
        if k < .8: return (0.0, 0.0)
        if k < .85: return (R.choice([1e-320, -1e-320, 1e-200]), 1.0)
        if k < .9 and solido: return (R.choice([NAN, INF, 1.0]), R.choice([NAN, -INF, 0.0]))
        return (R.uniform(-3, 3), R.uniform(-3, 3))
    out = []
    alcance = esc + 2 * r
    for _ in range(n_series):
        d = direccion(); q = cerca()
        n = R.choice([1, 1, 2, 7, 16, 40, 100])
        norma = math.hypot(*d) if all(map(math.isfinite, d)) else 1.0
        largo = alcance / norma if norma > 1e-100 else 1.0
        t = serie(n, -largo, largo, solido)
        o = q if R.random() < .8 else (R.uniform(x0 - r, x1 + r), R.uniform(y0 - r, y1 + r))
        out.append(u8(0) + pt(o) + pt(d) + u32(n) + b"".join(f64(v) for v in t))
    for _ in range(n_puntos):
        q = cerca() if R.random() < .85 else (R.uniform(x0 - r, x1 + r), R.uniform(y0 - r, y1 + r))
        d = direccion()
        at = 0.0 if R.random() < .5 else R.uniform(-1, 1)
        o = (q[0] - d[0] * at, q[1] - d[1] * at)
        out.append(u8(0) + pt(o) + pt(d) + u32(1) + f64(at))
    for _ in range(1 if R.random() < .7 else 0):
        d = (1.0, 0.0) if R.random() < .7 else direccion()
        n = R.choice([1, 2, 3, 31, 64, 65, 128]) if R.random() < .4 else R.randrange(1, 20)
        lanes = b""
        for _ in range(n):
            q = cerca(); x = R.choice([0.0, .5, R.uniform(-3, 3)])
            o = (q[0] - d[0] * x, q[1] - d[1] * x)
            if R.random() < .05: q = cerca()
            lanes += pt(q) + pt(o) + f64(x)
        mask = R.getrandbits(128) if R.random() < .7 else (1 << 128) - 1
        mask &= (1 << n) - 1
        out.append(u8(1) + pt(d) + u32(n) + lanes + u64(mask) + u64(mask >> 64))
    return u32(len(out)) + b"".join(out)

def cabecera(cmds, style, mode, extra, full=0):
    head = u8(ord("T")) + u8(full) + path_bytes(cmds) + style_bytes(style) + u8(mode)
    if mode == 1: head += f64(extra)
    if mode == 2: head += b"".join(f64(v) for v in extra[0]) + u64(extra[1])
    return head

def caso_trazo():
    while True:
        clase, cmds = trazado()
        x0, y0, x1, y1 = tamano(cmds)
        esc = max(x1 - x0, y1 - y0) or 1.0
        if not math.isfinite(esc): esc = 1.0
        k = R.random()
        mode = 2 if k < .25 else 1 if k < .34 else 0
        if mode == 0 and any(v == CUBIC for v, _ in cmds) and R.random() < .8: mode = 1
        style = estilo(esc, mode == 2)
        extra = None
        if mode == 1:
            extra = R.choice([1e-1, 1e-2, 1e-4]) * (diagonal(cmds) or 1.0)
            if R.random() < .1 and not any(v == CUBIC for v, _ in cmds): extra = R.choice([0.0, NAN, INF, -1.0])
        elif mode == 2:
            extra = (matriz(), 4_000_000 if R.random() < .85 else R.choice([0, 1, 3, 17, 200]))
        if rejilla_enorme(cmds, style, mode, extra) and R.random() < .995: continue
        why = descartar(cmds, style, mode, extra[1] if mode == 2 else extra, extra[0] if mode == 2 else None)
        if why: skipped[why] = skipped.get(why, 0) + 1; continue
        solido = not style[4]
        return cabecera(cmds, style, mode, extra) + consultas(cmds, style, solido)

def caso_denso():
    """Muchas primitivas: árbol hondo, ordenaciones de más de veinte intervalos y rejilla grande."""
    n = R.randrange(20, 160)
    s = R.uniform(5, 50)
    grid = R.random() < .4
    c = (lambda: float(R.randrange(0, 12))) if grid else (lambda: R.uniform(0, s))
    cmds = [(MOVE, [(c(), c())])]
    for _ in range(n):
        if R.random() < .1: cmds.append((MOVE, [(c(), c())]))
        cmds.append((CUBIC, [(c(), c()), (c(), c()), (c(), c())]) if R.random() < .03 else (LINE, [(c(), c())]))
    if R.random() < .3: cmds.append((CLOSE, []))
    dash = [] if R.random() < .6 else [R.uniform(.3, 4), R.uniform(.3, 4)]
    if dash and R.random() < .2: dash = [0.0, R.uniform(1, 4)]
    style = (R.uniform(.05, 3) if not grid else float(R.choice([1, 2])), R.randrange(3), R.randrange(3), 10.0, dash, R.uniform(0, 5) if dash else 0.0)
    why = descartar(cmds, style, 0, None)
    if why: skipped[why] = skipped.get(why, 0) + 1; return caso_denso()
    return cabecera(cmds, style, 0, None) + consultas(cmds, style, not dash, n_series=12, n_puntos=20)

def entrada_cache(path_id, style_id, cmds, style, m):
    return u32(path_id) + u32(style_id) + path_bytes(cmds) + style_bytes(style) + b"".join(f64(v) for v in m)

def caso_cache():
    pool = []
    for i in range(R.randrange(1, 40)):
        while True:
            _, cmds = trazado()
            style = estilo(10.0, True)
            m = matriz()
            why = descartar(cmds, style, 2, 4_000_000, m)
            if not why and not rejilla_enorme(cmds, style, 2, (m, 0)): break
        pool.append(entrada_cache(R.randrange(3), R.randrange(3), cmds, style, m))
    seq = [R.choice(pool) for _ in range(R.randrange(1, 100))]
    return u8(ord("H")) + u32(len(seq)) + b"".join(seq)

# Un trazo denso sobre una retícula cuyo árbol de cajas agota las dieciséis rondas de la selección y cae en la mediana
# de medianas.
RESERVA = (
    "M8,2;L10,8;L2,2;L10,3;L0,5;L10,11;L7,0;L9,10;L3,9;L3,1;M7,1;L10,8;L8,5;L8,6;L6,8;L2,4;L5,7;L3,10;L0,"
    "10;L1,3;M0,10;L5,3;L4,1;M0,8;L9,6;C10,0 4,0 0,5;L10,1;M1,2;L3,7;L6,1;L3,2;L10,6;L0,5;L6,5;L3,4;L8,4;"
    "L8,1;L8,8;L9,2;M6,4;L4,3;L10,7;L8,10;C5,9 4,2 5,8;L10,10;L4,1;L2,3;M10,6;L7,4;M4,7;L8,11;L3,9;L10,5;"
    "M7,0;L3,6;L4,1;L10,10;L0,7;L11,8;L11,11;L2,9;M9,11;L0,9;L10,7;L11,10;L10,7;M0,1;L6,0;L6,2;L2,2;L4,11"
    ";L6,9;M6,5;L3,3;L1,1;L11,11;L0,4;L0,9;M1,1;L1,5;L4,7;M0,11;L3,8;L9,6;L4,4;L9,2;L1,1;L9,5;L7,6;L8,7;L"
    "4,8;L3,9;L10,9;L4,9;L3,3;L10,0;L0,6;C11,8 9,7 9,11;L11,11;L3,1;L9,8;L11,8;L0,9;L10,10;L10,8;L2,9;L1,"
    "11;L6,3;L6,6;L6,4;L2,4;L11,4;L11,8;L6,0;L2,9;L11,9;L8,11;L5,10;L9,1;L9,8;L9,4;L8,11;L4,5;L0,0;L6,7;L"
    "2,6;L2,5;L2,5;L2,1;L11,0;L11,3;L5,2;L1,0;M4,3;L5,4;M5,1;L1,10;L2,5;L4,11;L10,6;L8,7;L2,7;M6,7;L4,6;L"
    "4,11;L10,9;L6,7;L6,4;L3,5;L7,1;L8,9"
)

def caso_reserva():
    verbos = {"M": MOVE, "L": LINE, "C": CUBIC, "Z": CLOSE}
    cmds = [(verbos[c[0]], [tuple(map(float, q.split(","))) for q in c[1:].split()]) for c in RESERVA.split(";")]
    return cabecera(cmds, (2.0, 0, 2, 10.0, [], 0.0), 0, None, 0) + u32(1) + u8(0) + pt((0.0, 5.0)) + pt((1.0, 0.0)) + u32(1) + f64(5.0)

def caso_tope():
    """El tope de primitivas de la página."""
    raya = lambda length: [(MOVE, [(0.0, 0.0)]), (LINE, [(length, 0.0)])]
    st = (0.0, BUTT, 0, 10.0, [1.0, 1.0], 0.0)
    m = lambda s: (s, 0.0, 0.0, s, 0.0, 0.0)
    seq = [entrada_cache(0, 0, raya(100.0), st, m(1.0))]
    seq += [entrada_cache(1, 0, raya(300000.0), st, m(1.0 + i)) for i in range(8)]
    seq += [entrada_cache(0, 0, raya(100.0), st, m(1.0)), entrada_cache(2, 0, raya(1.0), st, m(1.0))]
    one = entrada_cache(0, 0, raya(3000000.0), st, m(1.0))
    return [u8(ord("H")) + u32(len(seq)) + b"".join(seq), u8(ord("H")) + u32(2) + one + entrada_cache(1, 0, raya(1.0), st, m(1.0))]

def compara_panico(t):
    """Donde Rust entra en pánico, Blood aborta; y los dos han escrito lo anterior."""
    global bad, cases
    big = [(v, [(x, 0.0)]) for x in (-1.7e308, 1.7e308) for v in (MOVE, LINE)]
    st = (2.0, ROUND, 0, 10.0, [], 0.0)
    antes = cabecera([(MOVE, [(0.0, 0.0)]), (LINE, [(1.0, 0.0)])], st, 0, None) + u32(0)
    malo = cabecera(big, st, 0, None) + u32(1) + u8(0) + pt((0.0, 0.0)) + pt((1.0, 0.0)) + u32(1) + f64(0.0)
    lejos = cabecera([(LINE, [(3.5e150, 7e150)])], (.2, ROUND, 0, 10.0, [], 0.0), 0, None) + u32(1) + u8(0) + pt((3.5e150, 7e150)) + pt((1.0, 0.0)) + u32(1) + f64(0.0)
    for nombre, registro in (("panico", malo), ("panico-punto", lejos)):
        f = os.path.join(t, nombre)
        open(f, "wb").write(antes + registro)
        cb, ob, _ = corre(a.blood, f)
        cr, orr, _ = corre(a.rust, f)
        cases += 2
        if cb == 0 or cr == 0 or ob != orr:
            bad += 1; print(f"DISTINTO {nombre}: salidas {cb}/{cr}\n  blood: {ob[:200]!r}\n  rust : {orr[:200]!r}")

# ---------------------------------------------------------------- reales

def lee_camino(b, at):
    n = struct.unpack_from("<I", b, at)[0]; at += 4
    cmds = []
    for _ in range(n):
        v = b[at]; at += 1
        qs = []
        for _ in range({0: 1, 1: 1, 2: 3, 3: 0}[v]):
            qs.append(struct.unpack_from("<dd", b, at)); at += 16
        cmds.append((v, qs))
    return cmds, at

def lee_volcado(b):
    at = 0
    while at < len(b):
        na, nb = struct.unpack_from("<II", b, at); at += 8
        path = b[at:at + na]; at += na
        if nb == 0:
            yield ("F", path, b[at], None); at += 1
        else:
            yield ("T", path, b[at:at + nb], struct.unpack_from("<6d", b, at + nb)); at += nb + 48

def estilo_de(b):
    w, cap, join, miter, n = struct.unpack_from("<dBBdI", b, 0)
    dash = list(struct.unpack_from("<%dd" % n, b, 22))
    return (w, cap, join, miter, dash, struct.unpack_from("<d", b, 22 + 8 * n)[0])

def filas(cmds, margen, pixeles, n_filas):
    """Series horizontales como las del dibujado: centros de píxel a lo ancho de la caja."""
    x0, y0, x1, y1 = tamano(cmds)
    x0 -= margen; y0 -= margen; x1 += margen; y1 += margen
    ancho = max(x1 - x0, 1e-9)
    paso = max(ancho, y1 - y0, 1e-9) / pixeles
    n = max(1, min(int(ancho / paso) + 1, pixeles))
    t = b"".join(f64((i + .5) * paso) for i in range(n))
    out = []
    for _ in range(n_filas):
        y = R.uniform(y0, y1)
        out.append(pt((x0, y)) + pt((1.0, 0.0)) + u32(n) + t)
    return out

def caso_real(kind, path, info, m):
    cmds, _ = lee_camino(path, 0)
    if kind == "F":
        if any(v == CUBIC for v, _ in cmds) and descartar(cmds, (1.0, 0, 0, 10.0, [], 0.0), 0, None): return None
        series = filas(cmds, 0.0, 200, 8)
        return u8(ord("F")) + path + u8(info) + u32(len(series)) + b"".join(series)
    style = estilo_de(info)
    mode, extra = 0, None
    if style[0] == 0:
        mode, extra = 2, ((2 * m[0], 2 * m[1], 2 * m[2], 2 * m[3], 0.0, 0.0), 4_000_000)
    why = descartar(cmds, style, mode, extra[1] if mode == 2 else None, extra[0] if mode == 2 else None)
    if why: skipped[why] = skipped.get(why, 0) + 1; return None
    head = cabecera(cmds, style, mode, extra)
    q = consultas(cmds, style, not style[4], n_series=2, n_puntos=6)
    extra_series = [u8(0) + s for s in filas(cmds, style[0] / 2 if math.isfinite(style[0]) else 0.0, 200, 6)]
    total = struct.unpack_from("<I", q, 0)[0] + len(extra_series)
    return head + u32(total) + b"".join(extra_series) + q[4:]

# ---------------------------------------------------------------- ejecución

def corre(binary, path, timeout=240):
    r = subprocess.run([binary, "stroke", path], capture_output=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr

bad = cases = lines = size = 0
saved = open(a.guardar, "wb") if a.guardar else None
def compara(nombre, records, t):
    global bad, cases, lines, size
    data = b"".join(records)
    if saved: saved.write(data)
    f = os.path.join(t, nombre)
    open(f, "wb").write(data)
    cb, ob, eb = corre(a.blood, f)
    cr, orr, er = corre(a.rust, f)
    cases += len(records); lines += orr.count(b"\n"); size += len(orr)
    if cr != 0:
        bad += 1; print(f"LA REFERENCIA FALLA en {nombre}: {cr}\n{er[-600:]!r}"); return
    if cb == 0 and ob == orr: return
    bad += 1
    x, y = ob.split(b"\n"), orr.split(b"\n")
    i = next((i for i, (u, v) in enumerate(zip(x, y)) if u != v), min(len(x), len(y)) - 1)
    u, v = x[i] if i < len(x) else b"", y[i] if i < len(y) else b""
    j = next((j for j, (c, d) in enumerate(zip(u, v)) if c != d), min(len(u), len(v)))
    print(f"DISTINTO {nombre}: salidas {cb}/{cr}, línea {i}, byte {j} (líneas distintas: {sum(p != q for p, q in zip(x, y))})\n  blood: {u[:50]!r} … {u[max(0, j - 80):j + 80]!r}\n  rust : {v[:50]!r} … {v[max(0, j - 80):j + 80]!r}\n  {eb[-400:]!r}")
    # Con la geometría entera, la primera palabra distinta.
    if not nombre.startswith("cache") and i < len(records) and records[i][:1] == b"T":
        rec = records[i][:1] + b"\x01" + records[i][2:]
        g = os.path.join(t, "uno"); open(g, "wb").write(rec)
        p1, p2 = corre(a.blood, g)[1].split(), corre(a.rust, g)[1].split()
        k = next((k for k, (c, d) in enumerate(zip(p1, p2)) if c != d), None)
        if k is not None: print(f"  palabra {k}: blood {p1[k - 3:k + 4]} rust {p2[k - 3:k + 4]}")
        open(os.path.join(tempfile.gettempdir(), "stroke-caso.bin"), "wb").write(rec)

t0 = time.time()
with tempfile.TemporaryDirectory(prefix="trazo") as t:
    # Primero los PDF: con la máquina cargada no deben quedarse sin turno.
    pdfs = sorted(os.path.join(d, f) for c in a.pdf for d, _, fs in os.walk(c) for f in fs if f.endswith(".pdf"))
    total = len(pdfs)
    pdfs = [f for f in pdfs if os.path.getsize(f) <= 600_000]
    pdfs = R.sample(pdfs, min(a.pdfs, len(pdfs)))
    usados = 0
    pesados = 0
    reales = {"F": 0, "T": 0}
    for i in range(0, len(pdfs), 10):
        if time.time() - t0 > 15: break
        lote = pdfs[i:i + 10]
        try:
            r = subprocess.run([a.rust, "stroke-dump", *lote], capture_output=True, timeout=15)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode or not r.stdout or len(r.stdout) > 4_000_000: continue
        usados += len(lote)
        recs = []
        for kind, path, info, m in lee_volcado(r.stdout):
            if len(path) > 40_000: continue
            rec = caso_real(kind, path, info, m)
            if rec is None: continue
            # Un trazo ancho sobre curvas aplanadas al detalle construye decenas de miles de piezas y más de 1 GB de
            # rejilla: unos pocos bastan.
            if kind == "T" and info[:8] != bytes(8) and any(v == CUBIC for v, _ in lee_camino(path, 0)[0]):
                if pesados >= 10: continue
                pesados += 1
            recs.append(rec); reales[kind] += 1
        if recs: compara(f"real{i}", recs, t)
    n = lambda k: max(1, int(k * a.escala))
    for tanda in range(6):
        compara(f"trazo{tanda}", [caso_trazo() for _ in range(n(550))], t)
    compara("denso", [caso_denso() for _ in range(n(80))], t)
    compara("reserva", [caso_reserva()], t)
    compara("cache", [caso_cache() for _ in range(n(60))], t)
    compara("cache-tope", caso_tope(), t)
    compara_panico(t)

if saved: saved.close()
print(f"{cases} casos ({reales['T']} trazos y {reales['F']} rellenos reales de {usados} PDF de {total}), {lines} lineas, {size / 1e6:.0f} MB de salida, "
      f"{sum(skipped.values())} descartados en los dos {skipped}, {bad} distintos, {time.time() - t0:.0f} s")
raise SystemExit(bad != 0)
