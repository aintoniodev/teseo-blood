"""Compara `comparar batch` (Blood) con `referencia-batch` (Rust) byte a byte.

uso: python3 -I batch.py BLOOD RUST_BATCH RUST CARPETA_DE_PDF...|EXTRAIDAS [--seed 1] [--jobs 2] [--scale 1.0] [--no-eval]

`RUST_BATCH` es `referencia-batch/` (llega a lo privado de `src/function/batch`) y `RUST`, `referencia/`, que saca las
funciones de los PDF. Casos: todos los programas de tipo 4 de los PDF y sus mutaciones, programas al azar con todos los
operadores, bucles de periodo 1 a 9, pasos de escape escritos de varias maneras, trampas y ciclos, ceros con
signo (`ceros`) y trampas con el umbral justo en el valor de un punto (`umbral`). De cada uno salen el programa compilado
entero con todas las optimizaciones y con cada una apagada, los reconocimientos, los colores de cientos de puntos con sus
bits y los errores. Los casos `recto` van por el motor entero, como el dibujo: programas largos de enteros al azar,
con restos, divisores, desplazamientos, dominios, límites y mutaciones; salen el camino, las celdas de la tabla, si la
comparten dos funciones y los colores antes y después de calcularla. Los tipos 0, 2 y 3 no se compilan: van punto a punto por `eval`, que compara `function.py`.
"""
import argparse, collections, concurrent.futures as cf, math, os, random, re, struct, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import function as fn

u32 = fn.u32
SPECIAL = fn.SPECIAL
NAN = fn.NAN

def doubles(xs):
    return struct.pack("<%dd" % len(xs), *xs)

def pairs(xs):
    return u32(len(xs)) + doubles([x for p in xs for x in p])

def grid(r, domain, count=211):
    """Coordenadas: dentro del dominio, en sus bordes, algo fuera y valores difíciles."""
    out = []
    for _ in range(count):
        lo, hi = r.choice(domain) if domain else (0.0, 1.0)
        k = r.random()
        if k < 0.8 and lo <= hi and hi - lo < 1e300:
            out.append(lo + (hi - lo) * r.random())
        elif k < 0.88:
            out.append(r.choice([lo, hi, 0.0, -0.0, 0.5, 0.25, -0.75, 1.0, -1.0]))
        elif k < 0.93:
            out.append(r.uniform(-3, 3))
        else:
            out.append(r.choice(SPECIAL))
    return out

def program(r, text, domain, rng, points=300, flags=0, values=None):
    if isinstance(text, str):
        text = text.encode("latin-1")
    values = values or grid(r, domain)
    body = bytes([flags]) + u32(points) + u32(len(values)) + doubles(values) + pairs(domain) + pairs(rng) + text
    return b"P" + u32(len(body)) + body

# Pasos de escape con la pila `cx cy n zx zy`.

STEP = ("2 copy dup mul exch dup mul add 4 lt {2 copy mul 2 mul 3 1 roll dup mul exch dup mul exch sub 4 index add exch "
        "3 index add 3 -1 roll 1 add 3 1 roll} if")
TRAP = "2 copy 16000 mul sin exch 16000 mul sin mul 0.85 gt {exch pop 100 exch} if"
REWRITES = [
    (STEP, TRAP),
    ("2 copy 0 index mul exch 0 index mul exch add 4 exch gt {2 copy exch mul 2 exch mul 3 -2 roll dup mul 2 1 roll 0 index "
     "mul exch sub 4 index add 2 -1 roll 3 index add 3 2 roll 1 exch add 3 -2 roll} if",
     "2 copy 16000.0 mul sin exch 16000 exch mul sin exch mul .85 exch lt {2 1 roll pop +100 exch} if"),
    ("2 copy 0 index mul exch 1 copy mul exch add 4. lt {2 copy mul 2 mul 3 1 roll 1 copy mul exch 0 index mul exch sub 4 "
     "index add 2 1 roll 3 index add 3 -1 roll 1 add 3 1 roll} if",
     "2 copy 16000 mul sin 2 -1 roll 16000 mul sin mul 0.850 gt {2 1 roll pop 100 2 1 roll} if"),
    ("2 copy dup mul exch dup mul add 4 ge not {2 copy mul dup add 3 -2 roll dup mul exch dup mul sub neg 4 index add exch "
     "3 index add 3 -1 roll -1 sub 3 1 roll} if",
     "2 copy 16000 mul sin exch 16000 mul sin mul 0.85 le not {exch pop 100 exch} if"),
]
FORMULAS = [
    ("2 copy abs mul 1.98 mul", "exch sub", "sub neg"), ("2 copy mul 2.07 mul abs", "exch sub", "sub neg"),
    ("2 copy mul 1.93 mul", "exch sub abs", "sub neg abs"), ("2 copy mul -2 mul", "exch sub", "sub neg"),
    ("2 copy mul 2 mul", "exch sub", "sub neg"),
    ("2 copy mul 2 mul", "exch sub dup dup mul 1 index mul 0.05 mul add",
     "sub neg dup dup mul 1 index mul 0.05 mul add"),
    ("2 copy mul 3 index 37 lt {2 mul} {-2 mul} ifelse", "exch sub", "sub neg"),
    ("2 copy mul 90 mul sin", "exch sub 30 mul cos", "sub neg 30 mul cos"),
    ("2 copy mul 2 mul floor", "exch sub sqrt", "sub neg sqrt"),
    ("2 copy mul 2 mul round", "exch sub ceiling", "sub neg ceiling"),
    ("2 copy mul 2 mul truncate", "exch sub 1.5 div", "sub neg 1.5 div"),
    ("2 copy mul 2 mul cvi", "exch sub", "sub neg"), ("2 copy mul ln", "exch sub 2 exp", "sub neg 2 exp"),
]

def color(laps):
    return ("pop pop 3 1 roll pop pop dup %d ge {pop 0 0 0} {sqrt 40 mul dup sin 1 add 2 div exch dup 50 add sin 1 add 2 "
            "div exch 110 add sin 1 add 2 div} ifelse" % laps)

STATE = "add 2 div abs 1 index %d ge {1 add} if exch pop exch pop exch pop dup dup"

def formula_step(radius, p, q):
    return ("2 copy dup mul exch dup mul add %s {%s 3 1 roll dup mul exch dup mul %s 4 index add exch 3 index add "
            "3 -1 roll 1 add 3 1 roll} if" % (radius, p, q))

NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)$")

def rewrite(r, text, p):
    """Otra escritura del mismo paso, como hace la Pluma de la arena."""
    tokens = re.findall(r"[{}]|[^\s{}]+", text)
    out, i = [], 0
    while i < len(tokens):
        a = tokens[i]
        b = tokens[i + 1] if i + 1 < len(tokens) else ""
        c = tokens[i + 2] if i + 2 < len(tokens) else ""
        if NUMBER.match(a) and NUMBER.match(b) and c == "roll":
            n, j = int(a), int(b)
            out += [a, str(r.choice([j, j - n if j > 0 else j + n])), "roll"]
            i += 3
        elif NUMBER.match(a) and b in ("add", "mul", "sub", "lt", "ge", "gt") and r.random() < p:
            out += {"add": [a, "exch", "add"], "mul": [a, "exch", "mul"], "sub": [a, "neg", "add"],
                    "lt": [a, "exch", "gt"], "ge": [a, "exch", "le"], "gt": [a, "le", "not"]}[b]
            i += 2
        elif a in ("add", "mul") and (i == 0 or not NUMBER.match(tokens[i - 1])) and r.random() < p / 2:
            out += ["exch", a]
            i += 1
        elif a == "exch" and r.random() < p / 2:
            out += ["2", r.choice(["1", "-1"]), "roll"]
            i += 1
        elif a == "dup" and r.random() < p / 2:
            out += r.choice([["0", "index"], ["1", "copy"]])
            i += 1
        else:
            out.append(a)
            i += 1
    return " ".join(out)

def escape_program(r, plain, trapped, forms, tail, head="0 0 0"):
    lines = ["{ " + head]
    for i in range(plain + trapped):
        step, trap = r.choice(forms) if r.random() < 0.3 else forms[(i * 7 + i // 3) % len(forms)]
        lines.append(step)
        if i >= plain:
            lines.append(trap)
    return "\n".join(lines) + "\n" + tail + " }"

def tweak(r, forms):
    """Cambia lo mismo en todas las escrituras: constantes de la trampa o detalles del paso."""
    a, b = r.choice(["16000", "30000", "1", "90", "0.5", "1e9", "-700", "0", "123456"]), r.choice(["100", "2", "-2", "1", "-50"])
    u = r.choice(["0.85", "0.5", "0.99", "0", "1", "1.5", "-0.25", "0.2"])
    edits = [
        lambda s: re.sub(r"\b16000(\.0)?\b", a, s).replace("+100", b).replace("100", b),
        lambda s: re.sub(r"(?<!\d)0?\.850?\b", u, s),
        lambda s: re.sub(r"\b16000(\.0)?\b", a, re.sub(r"(?<!\d)0?\.850?\b", u, s)),
    ]
    odd = [("sin mul", "cos mul"), ("exch pop", "pop"), ("gt", "lt"), ("2 mul", "3 mul"), ("4 lt", "4 le"), ("4 lt", "5 lt"),
           ("1 add", "2 add"), ("3 index add", "3 index sub"), ("exch sub", "sub"), ("1 add", "1.0 add")]
    k = r.random()
    if k < 0.75:
        e = r.choice(edits)
        return [(s, e(t)) for s, t in forms]
    x, y = r.choice(odd)
    return [(s.replace(x, y), t.replace(x, y)) for s, t in forms]

FRACTAL = [(-0.8, 0.4), (-0.6, 0.6)]
WIDE = [(-2.1, 0.7), (-1.4, 1.4)]
UNIT3 = [(0.0, 1.0)] * 3
LOOSE3 = [(-1e9, 1e9)] * 3

def escape_cases(r, scale):
    out = []

    def laps():
        return r.choice([2, 3, 8, 20, 40, 65, 100, 230])

    def tail(n):
        return r.choice([color(n)] * 5 + [color(n + r.choice([-1, 1, 7])), STATE % n, "3 index atan dup 3 index",
                                          "pop pop pop", "3 1 roll 2 index", "pop pop 3 1 roll pop pop dup dup",
                                          "pop pop 3 1 roll pop pop 100 div dup dup", "add add dup dup"])

    for i in range(int(110 * scale)):
        n = laps()
        forms = r.choice([REWRITES, REWRITES[:1], [(rewrite(r, STEP, 0.1), "") for _ in range(4)]])
        if r.random() < 0.3:
            forms = tweak(r, forms)
        head = r.choice(["0 0 0"] * 6 + ["0 0.0 0.0", "1 2 index 2 index", "5 0 0", "0 0.1 0.2", "0 0 -0.0"])
        out.append(program(r, escape_program(r, n, 0, forms, tail(n), head), r.choice([FRACTAL, WIDE, WIDE]),
                           r.choice([UNIT3, UNIT3, LOOSE3]), 520))
    for i in range(int(120 * scale)):
        p, q, q2 = FORMULAS[i % len(FORMULAS)]
        radius = r.choice([("4 lt", "4 ge not"), ("30 lt", "30 ge not"), ("4 le", "4 gt not"), ("1e300 lt", "1e300 ge not")])
        t = r.choice(["", "", "", TRAP])
        n = laps()
        forms = [(formula_step(radius[0], p, q), t), (formula_step(radius[1], p, q2), t)]
        cut = r.choice([0, n // 2]) if t else 0
        out.append(program(r, escape_program(r, n - cut, cut, forms, tail(n)), r.choice([FRACTAL, WIDE]),
                           r.choice([UNIT3, LOOSE3]), 520))
    for i in range(int(150 * scale)):
        plain, trapped = r.choice([(0, 40), (3, 50), (30, 60), (100, 150), (5, 300), (0, 501), (400, 600), (1, 1), (60, 2)])
        forms = REWRITES if r.random() < 0.5 else [r.choice(REWRITES)]
        if r.random() < 0.55:
            forms = tweak(r, forms)
        out.append(program(r, escape_program(r, plain, trapped, forms, tail(plain + trapped)),
                           r.choice([FRACTAL, FRACTAL, WIDE]), UNIT3 if r.random() < 0.8 else LOOSE3, 520))
    # Los largos: el fractal de la arena entero y un trozo por debajo y por encima del tamaño de los trozos.
    out.append(program(r, escape_program(r, 10000, 0, REWRITES, color(10000)), WIDE, UNIT3, 1100))
    out.append(program(r, escape_program(r, 1500, 2500, REWRITES, color(4000)), FRACTAL, UNIT3, 4200))
    for n in [127, 128, 129, 4095, 4096, 4097]:
        out.append(program(r, escape_program(r, 80, 0, REWRITES, color(80)), WIDE, UNIT3, n))
    return out

# Bloques que conservan la altura y los tipos de la pila (`x y n`), para bucles de cualquier periodo.

def constant(r, ty):
    if ty == "i":
        return str(0 if r.random() < 0.12 else r.randint(-12, 12))
    if ty == "r":
        return repr(r.choice([0.0, 1.0, -1.0, 0.5, -2.5, 3.25, 10.0, -0.25, -0.0, 2.0, r.uniform(-4, 4), 1e300]))
    return r.choice(["true", "false"])

def condition(r, stack, depth=0):
    if r.random() < 0.6 and stack and stack[-1] != "b":
        k = r.randrange(len(stack))
        text = "%d index %s %s" % (k, constant(r, r.choice("ir")), r.choice(["gt", "ge", "lt", "le", "eq", "ne"]))
        if stack[-1 - k] == "b":
            text = "%d index" % k
    else:
        text = "%s %s %s" % (constant(r, r.choice("ir")), constant(r, r.choice("ir")), r.choice(["gt", "ge", "lt", "eq"]))
    if depth < 2 and r.random() < 0.3:
        if r.random() < 0.4:
            return text + " not"
        return text + " " + condition(r, stack + ["b"], depth + 1) + " " + r.choice(["and", "or", "xor"])
    return text

def preserving(r, stack, depth, n):
    out = []
    for _ in range(n):
        top = stack[-1]
        k = r.randrange(7)
        if k == 0:
            out.append(r.choice(["not"] if top == "b" else ["neg", "abs", "ceiling", "floor", "round", "truncate"]
                                + (["sin", "cos", "cvr"] if top == "r" else ["cvi", "not"])))
        elif k == 1 and depth < 2:
            out.append("%s {%s} if" % (condition(r, stack), preserving(r, stack, depth + 1, r.randint(1, 3))))
        elif k == 2 and depth < 2:
            out.append("%s {%s} {%s} ifelse" % (condition(r, stack), preserving(r, stack, depth + 1, r.randint(1, 2)),
                                                preserving(r, stack, depth + 1, r.randint(1, 2))))
        elif k == 3 and len(stack) > 1 and stack[-2] == top:
            out.append("exch")
        elif k == 4 and len(stack) > 2:
            j = r.randrange(1, len(stack))
            if top == "b":
                out.append(constant(r, "b") + " xor")
            elif top == "i":
                out.append("dup mul 7 mod" if r.random() < 0.5 else constant(r, "i") + r.choice([" bitshift", " and", " or"]))
            elif stack[-1 - j] == "b":
                out.append("0.5 mul")
            else:
                out.append("%d index %s" % (j, r.choice(["add", "sub", "mul", "div", "atan"])))
        elif top == "b":
            out.append(constant(r, "b") + " " + r.choice(["and", "or", "xor", "eq", "ne"]))
        else:
            ty = top if r.random() < 0.85 else r.choice("ir")
            out.append(constant(r, ty) + " " + r.choice(["add", "sub", "mul", "add", "mul"]))
    return " ".join(out)

def loop_cases(r, scale):
    out = []
    for i in range(int(420 * scale)):
        stack = r.choice([["r", "r", "i"], ["r", "r"], ["r", "r", "b"], ["r", "r", "i", "r"], ["r", "r", "r", "i", "b"]])
        extra = " ".join(constant(r, t) for t in stack[2:])
        period = [preserving(r, stack, 0, r.randint(1, 3)) for _ in range(1 + i % 9)]
        head = preserving(r, stack, 0, r.randint(0, 2))
        reps = r.choice([2, 3, 4, 7, 20, 70, 150])
        body = " ".join([" ".join(period)] * reps)
        rest = preserving(r, stack, 0, r.randint(0, 2))
        fix = " ".join(["pop"] * max(len(stack) - 3, 0) + ["1"] * max(3 - len(stack), 0))
        # Un booleano entre las tres salidas no es un color: se quita.
        if "b" in stack[:3] and len(stack) == 3:
            rest += " pop 2 copy add"
        out.append(program(r, "{ %s %s %s %s %s }" % (extra, head, body, rest, fix), [(-2.0, 2.0)] * 2,
                           r.choice([LOOSE3, UNIT3]), 260))
    # Contadores junto al límite de los enteros y ciclos exactos de periodo conocido.
    for start in [2147483640, -2147483640, 0]:
        for step in ["dup 0.5 lt { exch 1 add exch 0.0 add } if", "dup 0.5 lt { exch 3 sub exch 0.0 add } if"]:
            for n in [5, 100, 1000]:
                out.append(program(r, "{ %d 0.0 %s pop dup dup }" % (start, " ".join([step] * n)), [(-2.0, 2.0)] * 2,
                                   [(-1e12, 1e12)] * 3, 20))
    for step in ["dup 3.7 mul 1 exch sub mul", "0.1 add", "dup 1 sub dup 0 lt { 5 add } if exch pop",
                 "dup 3.2 mul 1 exch sub mul", "dup 3.5 mul 1 exch sub mul", "neg", "1 exch sub", "360 mul sin",
                 "dup 0.5 gt {0.5 sub} {0.25 add} ifelse", "2 mul dup 1 ge {1 sub} if", "exch", "dup add", "0.5 mul"]:
        for n in [2, 30, 1000]:
            out.append(program(r, "{ pop %s dup dup }" % " ".join([step] * n), [(-2.0, 2.0)] * 2, LOOSE3, 300))
    # Más variables de las que caben en un trozo: punto a punto.
    text = "{ pop\n" + "dup 0.5 lt {0.01 add} if\n" * 64
    text += "".join("dup %d lt {0.00%d add} if\n" % (k % 9 + 1, k % 9 + 1) for k in range(6000))
    out.append(program(r, text + "dup dup }", [(0.0, 1.0)] * 2, UNIT3, 30))
    return out

BINARY = ["add", "sub", "mul"]

def fused_cases(r, scale):
    """Cadenas de dos y tres operadores dentro de bucles cortos (los largos van por el núcleo general), con reales, con
    números de tipo variable, con desbordamientos, con guarda y sin ella."""
    out = []
    # El primer operador ya puede ser el interior de una pareja; con tres, la cadena entera.
    chains = [(a, b, c) for a in ["", *BINARY] for b in BINARY for c in BINARY + ["lt", "le", "gt", "ge"]]
    inits = ["1 index 1 index add", "dup 0 gt {cvi} if exch dup 0 gt {cvi} if exch 1 index 1 index mul",
             "1e200 mul exch 1e200 mul exch 1 index", "0 mul exch 0 mul exch 1 index"]
    for n, (a, b, c) in enumerate(chains):
        for kind in range(4):
            for guard in [0, 1, 0, 0] if c[0] in "lg" else [0, 1]:
                text = "%d index %d index" % (r.randrange(3), r.randrange(1, 4))
                if a:
                    text += " %s %d index" % (a, r.randrange(1, 4))
                text += " %s%s %d index %s%s" % (r.choice(["", "exch "]) if a else "", b, r.randrange(1, 4),
                                                 r.choice(["", "exch "]), c)
                if c in ("lt", "le", "gt", "ge"):
                    text += " {%s} {%s} ifelse" % (r.choice(["1.5", "2 index", "-0.25"]), r.choice(["0.5", "1 index neg", "2 index 0.5 mul"]))
                text += " exch pop"
                if guard:
                    text = "2 index 0.5 lt {%s} if" % text
                # Sin girar, `x` e `y` no cambian; girando, cada vuelta usa el resultado de la anterior en otro sitio.
                text += r.choice(["", " 3 1 roll", " exch"])
                laps = r.choice([2, 3, 5, 9])
                out.append(program(r, "{ %s %s }" % (inits[kind], " ".join([text] * laps)), [(-2.0, 2.0)] * 2,
                                   [(-1e308, 1e308)] * 3, 260))
    return r.sample(out, int(len(out) * min(1.0, scale)))

def random_cases(r, scale):
    out = []
    for _ in range(int(900 * scale)):
        m, n = fn.arity(r)
        m, n = min(m, 8), min(n, 8)
        out.append(program(r, fn.typed_program(r, m, n, r.choice([1, 3, 6, 10, 20, 40])), fn.intervals(r, m),
                           r.choice([fn.intervals(r, n), [(-1e9, 1e9)] * n]), 150))
    for _ in range(int(120 * scale)):
        m, n = r.choice([1, 2]), r.choice([1, 3])
        out.append(program(r, fn.repeated_program(r, m, n, r.choice([2, 5, 17, 40, 120])), fn.intervals(r, m),
                           [(-1e9, 1e9)] * n, 150))
    for op in fn.UNARY + ["dup"]:
        for prefix in ["", "cvi ", "0 gt ", "dup 0 gt {cvi} if "]:
            out.append(program(r, "{ %s%s }" % (prefix, op), [(-1e308, 1e308)], [(-1e308, 1e308)], 211, 0, SPECIAL))
    for op in fn.BINARY:
        for prefix in ["", "cvi exch cvi exch ", "0 gt exch 0 gt exch ", "cvi ", "exch cvi exch ", "dup 0 gt {cvi} if "]:
            out.append(program(r, "{ %s%s }" % (prefix, op), [(-1e308, 1e308)] * 2, [(-1e308, 1e308)], 400, 0, SPECIAL))
    return out

def edge_traps(r, scale):
    """Trampas cuyo umbral es justo el producto de senos de un punto (o el número de al lado) tras una vuelta: el último
    bit de cada seno decide el color."""
    out = []
    for i in range(int(60 * scale) or 1):
        x, y = r.uniform(-0.6, 0.3), r.uniform(-0.6, 0.6)
        k = r.choice([16000.0, 30000.0, 123.5])
        u = math.sin(x * k * 0.017453292519943295) * math.sin(y * k * 0.017453292519943295)
        u = r.choice([u, u, math.nextafter(u, 9), math.nextafter(u, -9)])
        n = r.choice([3, 60, 120])
        trap = "2 copy %r mul sin exch %r mul sin mul %r gt {exch pop 100 exch} if" % (k, k, u)
        text = "{ 0 0 0 %s pop pop 3 1 roll pop pop dup dup }" % " ".join([STEP + " " + trap] * n)
        out.append(program(r, text, [(-2.0, 2.0)] * 2, [(-1e3, 1e3)] * 3, 40, 0, [x, y] * 40))
    return out

def zero_cases(r, scale):
    """Ceros con signo: un valor que al evaluar es entero o real según la rama, por un factor negativo o cambiado de
    signo, da `0` si es entero y `-0.0` si es real. Se mira en la salida y a través de `atan`, en línea recta y dentro de
    bucles con y sin salida."""
    makes = ["dup %s gt {pop 0} if", "dup %s lt {pop 0} if", "dup %s gt {cvi} if", "dup %s lt {pop 0} {pop 0.0} ifelse",
             "dup %s gt {pop 0} {pop -3} ifelse", "dup %s gt {pop 0.0} {cvi} ifelse"]
    signs = ["-3 mul", "neg", "0 exch sub", "-0.5 mul", "-1 mul neg", "1 index mul", "neg 0 add", "-2 mul 0.0 add",
             "dup -1 mul mul", "abs neg", "dup mul neg"]
    sees = ["", "dup -1 atan", "-1 1 index atan", "dup -1.0 atan 1 index add", "0 1 index atan"]
    out = []
    for i in range(int(320 * scale)):
        step = " ".join([r.choice(makes) % r.choice(["0.5", "0", "-0.5", "1"]), r.choice(signs)])
        see = r.choice(sees)
        if i % 4 == 1:
            lap = "%s 1 index add" % step
        elif i % 4 == 2:
            # Sin sumas detrás: el cero llega con su signo hasta la salida. El `atan` hace que el motor lo tenga en cuenta.
            make = r.choice(makes) % r.choice(["0.5", "0", "-0.5", "1"])
            lap = r.choice(["%s %s" % (step, r.choice(["", "-1 mul"])), "%s %s" % (r.choice(["-3 mul", "neg", "-1 mul"]), make)])
            see = r.choice(["dup -1 atan pop", "1 index 2 atan pop", see])
        elif i % 4 == 3:
            lap = "dup 4 lt {%s 1 index 0.25 mul add} if" % step
        laps = " ".join([lap] * r.choice([3, 40, 90, 300])) if i % 4 else ""
        last = step if i % 4 == 0 or i % 4 != 2 and r.random() < 0.5 else ""
        text = "{ %s %s %s exch pop dup dup }" % (laps, last, see if see.endswith(" pop") else see and see + " exch pop")
        out.append(program(r, text, [(-2.0, 2.0)] * 2, [(-1e3, 1e3)] * 3, 300))
    return out

def cycle_cases(r, scale):
    """Certificados de ciclo: `c` por todo el conjunto, sobre todo cerca de los bulbos de periodo 1 a 8, y órbitas ya
    acercadas a su ciclo."""
    centers = [(0, 0), (-1, 0), (-0.1226, 0.7449), (-1.3107, 0), (-1.7549, 0), (-0.5044, 0.5628), (0.3796, 0.3349),
               (0.3890, 0.2159), (-1.6254, 0), (-1.3815, 0), (-0.1629, 1.0385), (0.3592, 0.6425), (-1.9408, 0)]
    out = []
    for _ in range(int(160 * scale) or 1):
        fx = r.choice([16000.0, 30000.0, 1.0, 90.0, 0.5, 1e8, -700.0, 0.0, 123456.0, 3000.0, r.uniform(-40000, 40000)])
        fy = r.choice([fx, fx, 16000.0, 200.0, 0.0])
        u = r.choice([0.85, 0.5, 0.99, 0.0, 1.0, 1.5, -0.25, 0.2, 1e-9])
        body = doubles([fx, fy, u]) + u32(60)
        for _ in range(60):
            if r.random() < 0.75:
                (x, y), size = r.choice(centers), r.choice([1e-3, 1e-2, 0.05, 0.2])
                cx, cy = x + r.gauss(0, size), y * r.choice([1, -1]) + r.gauss(0, size) * r.choice([0, 1])
            else:
                cx, cy = r.choice([r.uniform(-2, 1), 0.25, -0.75, -1.25, NAN]), r.choice([r.uniform(-1, 1), 0.0, -0.0])
            zx = zy = 0.0
            for _ in range(r.choice([0, 5, 128, 320, 768])):
                if zx * zx + zy * zy >= 4:
                    break
                zx, zy = zx * zx - zy * zy + cx, zx * zy * 2 + cy
            body += doubles([cx, cy, zx, zy])
        out.append(b"C" + u32(len(body)) + body)
    return out

def mutated(r, cases, scale):
    """Cambia, quita o repite palabras de programas que ya funcionan."""
    out = []
    words = ["add", "sub", "mul", "dup", "exch", "pop", "neg", "abs", "1", "0", "2.5", "lt", "gt", "not", "3 1 roll", "2 copy"]
    for case in r.sample(cases, min(len(cases), int(350 * scale))):
        body = case[5:]
        nv = struct.unpack_from("<I", body, 5)[0]
        at = 9 + 8 * nv
        for _ in range(2):
            at += 4 + 16 * struct.unpack_from("<I", body, at)[0]
        tokens = re.findall(rb"[{}]|[^\s{}]+", body[at:])
        if len(tokens) > 20000 or len(tokens) < 4:
            continue
        for _ in range(r.choice([1, 1, 2, 4])):
            if len(tokens) < 4:
                break
            i = r.randrange(1, len(tokens) - 1)
            k = r.randrange(4)
            if k == 0:
                del tokens[i]
            elif k == 1:
                tokens.insert(i, r.choice(words).encode())
            elif k == 2 and tokens[i] not in (b"{", b"}"):
                tokens[i] = r.choice(words).encode()
            else:
                tokens[i:i] = tokens[i:i + r.randrange(1, 9)]
        text = b" ".join(tokens)
        full = body[:at] + text
        out.append(b"P" + u32(len(full)) + full)
    return out

# Programas largos, rectos y de enteros (`straight.rs`), por el motor entero.

def straight_round(r):
    """Una ronda `x y -> y z` de forma al azar, con `z` en [0, 4096), como la de las pruebas de Rust."""
    k, c, s = r.randrange(4096), 1 + r.randrange(4095), 1 + r.randrange(11)
    poly = r.choice([
        f"dup dup mul {k} add", f"dup {c} mul {k} sub", f"dup -{s} bitshift {k} xor", f"dup not {c} and",
        f"dup {s} bitshift 1 index sub abs", f"dup neg {c} idiv {k} or", f"dup {k} sub -{c} mod neg",
        f"dup 2 copy pop mul {c} mod", f"{k} 1 index sub", f"dup {c} mul 1 index -{s} bitshift xor cvi",
        f"dup floor truncate ceiling round {k} add", f"dup 1 idiv {c} -1 idiv add", f"dup {c} 1 mod add {k} -1 mod or",
        f"dup 5 3 add 2 mul 7 sub mul 100 -3 bitshift xor", f"dup 1 index 0 copy pop 1 index 3 1 roll xor",
    ])
    mix = r.choice(["add", "sub", "xor", "or", "and"])
    rest = r.choice(["4095 and", "4093 mod abs", "-4096 mod abs", "-1 bitshift 4095 and", "not 4095 and",
                     "3 idiv 4095 and", "1 index 1 mod add 4095 and", "0 bitshift 4096 mod abs", "-7 idiv abs 4095 and"])
    roll = r.choice(["3 -1 roll", "3 2 roll", "2 index exch", "3 5 roll"])
    drop = " 3 -1 roll pop" if roll == "2 index exch" else ""
    return f"{poly} {roll} exch {mix} {rest}{drop}"

# Lo que no se compila, o casi: cada uno va en medio del programa, sobre la pila `x y`.
ODD = ["dup 100000 mul 100000 mul pop", "1 index mod", "dup 0 idiv pop", "dup 0 mod pop", "dup 2147483647 add pop",
       "2147483647 1 add pop", "dup -2147483648 idiv pop", "dup -2147483648 mod pop", "dup 2147483647 idiv 2147483647 mod add",
       "dup 32 bitshift add", "dup -32 bitshift add", "dup 31 bitshift pop", "dup -31 bitshift add", "1 31 bitshift add",
       "-8 -1 bitshift add", "dup 40000000 mul pop", "dup neg abs not pop", "-2147483648 neg pop", "-2147483648 abs pop",
       "-2147483648 -1 idiv pop", "-2147483648 -1 mod pop", "3 1000000 bitshift add", "dup 5 index pop",
       "dup 300 copy", "0 0 roll", "1 index -1 index pop", "cvr", "0.5 add", "dup 0 gt {1 add} if", "true pop", "dup sin pop"]

STRAIGHT_TAILS = ["exch 4095 div exch 4095 div 1 2 index sub", "exch 4095 div exch 4095 div dup 2 index mul",
                  "exch 4095 div exch 4095 div add 2 div dup dup", "exch 4095 div sin exch 4095 div cos 1 index mul",
                  "exch 0 div exch dup", "exch 4095 div exch 4095 div dup 0.5 gt {pop 0} if 1",
                  "pop dup 4095 div exch 2000 sub ln exch 7", "exch pop dup dup", "exch 4095 div exch sqrt 64 div 0"]

def straight_text(r, rounds, opening=None, odd=None, tail=None):
    opening = opening or r.choice(["cvi exch cvi exch", "truncate cvi exch floor cvi exch", "cvi exch floor cvi exch",
                                   "exch cvi exch cvi", "floor floor cvi exch truncate cvi exch"])
    body = [straight_round(r) for _ in range(rounds)]
    if odd is not None:
        body.insert(r.randrange(len(body) + 1), odd)
    tail = tail or r.choice(STRAIGHT_TAILS)
    return "{ %s %s %s }" % (opening, " ".join(body), tail)

def straight_points(r, hi, count=90):
    xs = []
    for _ in range(count):
        k = r.random()
        if k < 0.55:
            xs.append(float(r.randrange(int(min(hi, 1e6)) + 1)) + r.choice([0.0, 0.25, 0.5]))
        elif k < 0.8:
            xs.append(float(r.randrange(4)))
        elif k < 0.9:
            xs.append(r.choice([0.0, -0.0, hi, hi + 3.0, -5.0, hi - 0.5]))
        else:
            xs.append(r.choice([float("nan"), float("inf"), float("-inf"), 1e300, 0.999999]))
    return xs

def whole(r, first, second, domain, rng, points=300, samples=0, pixels=0, flags=1, values=None):
    values = values or straight_points(r, domain[0][1])
    body = (bytes([flags]) + u32(points) + u32(samples) + u32(pixels) + u32(len(values)) + doubles(values)
            + pairs(domain) + pairs(rng) + u32(len(first.encode())) + first.encode() + second.encode())
    return b"R" + u32(len(body)) + body

def straight_cases(r, scale):
    out = []
    unit = [(0.0, 1.0)] * 3

    def one(text, other=None, top=None, rng=None, domain=None, flags=None, points=None):
        top = top if top is not None else r.choice([1.0, 7.0, 40.0, 100.0, 255.0])
        domain = domain or [(0.0, float(top)), (0.0, float(r.choice([top, 3, 33, 100])))]
        cells = (int(min(domain[0][1], 1e7)) + 1) * (int(min(domain[1][1], 1e7)) + 1)
        samples = r.choice([cells, cells - 1, cells + 1, 4 * cells, 0])
        pixels = r.choice([cells, cells // 2, 0, 1 << 20])
        out.append(whole(r, text, other if other is not None else text, domain, rng or unit,
                         points or r.choice([1, 2, 63, 64, 65, 300, 700]), samples % (1 << 32), pixels,
                         r.choice([1, 1, 1, 0, 3]) if flags is None else flags))

    for _ in range(int(60 * scale)):
        text = straight_text(r, r.choice([230, 260, 400]))
        other = r.choice([text, text, straight_text(r, 230), text.replace("4095 and", "4094 and", 1),
                          text.replace(" add ", " sub ", 1), text.replace("4095 div", "4094 div", 1)])
        one(text, other)
    for odd in ODD:
        for _ in range(max(1, int(2 * scale))):
            one(straight_text(r, r.choice([240, 300]), odd=odd))
    for tail in STRAIGHT_TAILS:
        one(straight_text(r, 240, tail=tail), flags=1)
    for text in [straight_text(r, 240)]:
        # Dominios que no valen, y rangos de salida distintos.
        for domain in [[(-1.0, 40.0), (0.0, 40.0)], [(0.0, 2147483647.0), (0.0, 3.0)], [(0.0, 2147483646.0), (0.0, 3.0)],
                       [(0.5, 40.7), (2.25, 9.0)], [(0.0, 5000.0), (0.0, 5000.0)], [(7.0, 7.0), (0.0, 0.0)],
                       [(0.0, 3000.0), (0.0, 1500.0)]]:
            one(text, domain=domain, flags=0 if domain[0][1] > 2000 else 1)
        for rng in [[(0.2, 0.4)] * 3, [(1.0, 0.0)] * 3, [(-9.0, 9.0), (0.5, 0.5), (0.0, 1.0)]]:
            one(text, rng=rng)
    # El corte de las 2000 instrucciones, y colas demasiado largas o con saltos.
    for count in [1994, 1995, 1996, 1997, 1998, 1999, 2000, 2001, 2002, 2003]:
        one("{ cvi exch cvi exch %s add dup dup }" % ("dup pop " * (count // 2) + "not " * (count % 2)))
    for long in [995, 999, 1000, 1001, 1500]:
        one("{ cvi exch cvi exch %s cvr %s add dup dup }" % ("dup pop " * 1100, "dup pop " * long))
    one("{ cvi exch cvi exch %s cvr 0 gt {1} {2} ifelse dup dup }" % ("dup pop " * 1100))
    # Rondas reconocidas con una rara en medio (resto largo) y sin ella.
    known = "dup dup mul 7 add 3 -1 roll add 4093 mod "
    odd = "dup dup mul 9 add 3 -1 roll exch sub 4095 and "
    for before, after in [(100, 400), (100, 100), (2, 700), (400, 2)]:
        text = "{ cvi exch cvi exch %s%s%sexch 4095 div exch 4095 div dup }" % (known * before, odd, known * after)
        one(text, text, top=100)
        one(text.replace(odd, known), top=100)
        one(text, text.replace("9 add", "11 add"), top=60)
    # Mutaciones de un programa recto.
    words = ["add", "sub", "mul", "and", "or", "xor", "not", "neg", "abs", "mod", "idiv", "bitshift", "cvi", "floor",
             "pop", "dup", "exch", "index", "copy", "roll", "0", "1", "-1", "2", "4095", "2147483647", "-2147483648",
             "40000", "0.5", "div", "{", "}", "if", "ceiling", "round", "truncate"]
    base = straight_text(r, 220)
    for _ in range(int(150 * scale)):
        tokens = base.split(" ")
        for _ in range(r.choice([1, 1, 2, 4])):
            i = r.randrange(1, len(tokens) - 1)
            k = r.randrange(4)
            if k == 0:
                del tokens[i]
            elif k == 1:
                tokens.insert(i, r.choice(words))
            elif k == 2:
                tokens[i] = r.choice(words)
            else:
                tokens[i:i] = tokens[i:i + r.randrange(1, 9)]
        one(" ".join(tokens), base, flags=r.choice([0, 1]), points=70)
    return out

def extract(rust, folders, work):
    """Los objetos función de los PDF, en dos procesos. Un PDF sin `FunctionType` a la vista, sin objetos comprimidos y sin
    nombres con `#` no puede tener ninguna: se salta sin abrirlo (`diccionario_ancho.pdf` tarda muchos minutos)."""
    files, skipped = [], 0
    for folder in folders:
        for base, _, names in os.walk(folder):
            for name in names:
                if name.lower().endswith(".pdf"):
                    path = os.path.join(base, name)
                    data = open(path, "rb").read()
                    if any(mark in data for mark in (b"FunctionType", b"ObjStm", b"#")):
                        files.append(path)
                    else:
                        skipped += 1
    files.sort()
    outs = [os.path.join(work, f"extraidas-{k}.bin") for k in range(2)]
    runs = [subprocess.Popen([rust, "function-extract", outs[k]] + files[k::2], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL) for k in range(2)]
    for run in runs:
        if run.wait(timeout=600) != 0:
            raise SystemExit("function-extract ha fallado")
    print(f"PDF: {len(files)} leídos, {skipped} sin funciones", flush=True)
    return b"".join(open(path, "rb").read() for path in outs)

def extracted(r, rust, folders, work, scale):
    data = open(folders[0], "rb").read() if os.path.isfile(folders[0]) else extract(rust, folders, work)
    at = 0

    def take(n):
        nonlocal at
        at += n
        return data[at - n:at]

    def count():
        return struct.unpack("<I", take(4))[0]

    def pair_list():
        return tuple(struct.unpack("<dd", take(16)) for _ in range(count()))

    programs, graphs = {}, []
    while at < len(data):
        objects = []
        for _ in range(count()):
            text = take(count())
            objects.append((text, take(count()) if take(1) == b"\x01" else None))
        if take(1) == b"\x01":
            text = take(count())
            programs.setdefault((text, pair_list(), pair_list()), None)
        else:
            graphs.append(objects)
    out = []
    for text, domain, rng in programs:
        out.append(program(r, text, list(domain), list(rng), 600 if len(text) < 200000 else 260))
    note = "%d programas reales, el mayor de %d bytes" % (len(programs), max((len(p[0]) for p in programs), default=0))
    return out, note

def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust_batch")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="*")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--no-eval", action="store_true")
    p.add_argument("--limit", type=float, default=600.0)
    p.add_argument("--only", default="")
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    with tempfile.TemporaryDirectory(prefix="batch") as t:
        groups = {
            "azar": random_cases(r, a.scale),
            "fundidos": fused_cases(r, a.scale),
            "bucles": loop_cases(r, a.scale),
            "escape": escape_cases(r, a.scale),
            "ceros": zero_cases(r, a.scale),
            "umbral": edge_traps(r, a.scale),
            "recto": straight_cases(r, a.scale),
        }
        cycles = cycle_cases(r, a.scale)
        groups["mutados"] = mutated(r, [c for g in groups.values() for c in g if c[:1] == b"P" and len(c) < 200000], a.scale)
        groups["certificados"] = cycles
        if not a.pdf and "reales" in a.only.split(","):
            raise SystemExit("FALLO: `reales` necesita las carpetas de PDF")
        note = "sin PDF"
        if a.pdf:
            groups["reales"], note = extracted(r, a.rust, a.pdf, t, a.scale)
        files = []
        for group, cases in groups.items():
            if a.only and group not in a.only.split(","):
                continue
            pack, size = [], 0
            for c in cases + [None]:
                if c is None or len(pack) >= 60 or size + len(c) > 3 << 20:
                    if pack:
                        path = os.path.join(t, "%04d-%s" % (len(files), group))
                        with open(path, "wb") as h:
                            h.write(b"".join(pack))
                        files.append((group, path, pack))
                        pack, size = [], 0
                if c is not None:
                    if a.no_eval and c[:1] == b"P":
                        c = c[:5] + bytes([c[5] | 1]) + c[6:]
                    pack.append(c)
                    size += len(c)

        def run(job):
            out = []
            spent = []
            for command in ([a.blood, "batch", job[1]], [a.rust_batch, job[1]]):
                began = time.time()
                try:
                    x = subprocess.run(command, capture_output=True, timeout=a.limit)
                    out.append((x.returncode, x.stdout, x.stderr))
                except subprocess.TimeoutExpired as e:
                    out.append(("plazo", e.stdout or b"", b""))
                spent.append(time.time() - began)
            clock[job[0]] = [p + q for p, q in zip(clock[job[0]], spent)]
            return job, out

        clock = {g: [0.0, 0.0] for g in groups}
        split = re.compile(rb"^caso \d+\n", re.M)
        total = bad = 0
        # `{ cvi sin }` con seno vectorial aborta en Rust: aquí tiene que abortar también.
        lone = os.path.join(t, "aborta")
        with open(lone, "wb") as h:
            h.write(program(r, "{ cvi sin }", [(-9.0, 9.0)], [(-1.0, 1.0)], 20, 2))
        x = subprocess.run([a.blood, "batch", lone], capture_output=True)
        y = subprocess.run([a.rust_batch, lone], capture_output=True)
        if x.returncode == 0 or b"PANIC" not in y.stdout:
            bad += 1
            print("DISTINTO: `{ cvi sin }` aborta solo en uno", x.returncode, y.stdout[-200:])
        fused = set()
        seen = collections.Counter()
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for (group, path, pack), ((cb, ob, eb), (cr, orr, er)) in ex.map(run, files):
                total += len(pack)
                for key, pattern in [("programas", rb"^opciones 0\n[Cl]"), ("sin compilar", rb"^opciones 0\nno"),
                                     ("bucles", rb"^L"), ("nucleos", rb"^ nucleo"), ("trampas", rb"^T"),
                                     ("Mandelbrot", rb"^ m1"), ("planes", rb" plan "), ("ciclos", rb"^ ciclo"),
                                     ("certificados", rb"^ q"), ("de mas periodo", rb"^ q[2-8]"),
                                     ("escapes", rb"^escape 1"), ("errores", rb"^E "), ("fundidos", rb" [fg]\d"), ("panicos de Rust", rb"^PANIC")]:
                    seen[key] += len(re.findall(pattern, orr, re.M))
                for key, pattern in [("camino recto", rb"^camino recto"), ("camino rondas", rb"^camino rondas"),
                                     ("camino compilado", rb"^camino compilado"), ("camino escalar", rb"^camino escalar"),
                                     ("tablas", rb"^tabla 1$"), ("compartidas", rb"^compartir 1"),
                                     ("sin compartir", rb"^compartir 0"), ("con celdas", rb"^celdas \d")]:
                    seen[key] += len(re.findall(pattern, orr, re.M))
                fused.update(re.findall(rb"^ (t\d [fg][\d,]+)", orr, re.M))
                seen["puntos"] += sum(int(x) for x in re.findall(rb"^sin color \d+ de (\d+)", orr, re.M))
                seen["sin color"] += sum(int(x) for x in re.findall(rb"^sin color (\d+) de", orr, re.M))
                if ob == orr and cb == 0 and cr == 0:
                    continue
                x, y = split.split(ob)[1:], split.split(orr)[1:]
                wrong = [i for i in range(len(pack)) if i >= len(x) or i >= len(y) or x[i] != y[i]]
                bad += max(len(wrong), 1)
                print(f"DISTINTO {group} salida {cb}/{cr}: {len(wrong)} casos de {len(pack)}, primero {wrong[:5]}")
                if wrong:
                    i = wrong[0]
                    saved = os.path.join(tempfile.gettempdir(), "batch-distinto-%s" % group)
                    with open(saved, "wb") as h:
                        h.write(pack[i])
                    left = x[i].split(b"\n") if i < len(x) else []
                    right = y[i].split(b"\n") if i < len(y) else []
                    j = next((j for j in range(min(len(left), len(right))) if left[j] != right[j]),
                             min(len(left), len(right)))
                    print("  caso en", saved, "linea", j, "\n  blood", [v[:300] for v in left[j:j + 1]], eb[-600:],
                          "\n  rust ", [v[:300] for v in right[j:j + 1]], er[-600:])
        print("  " + note)
        ran = [g for g in groups if not a.only or g in a.only.split(",")]
        print("  motor entero: " + ", ".join("%d %s" % (seen[k], k) for k in [
            "camino recto", "camino rondas", "camino compilado", "camino escalar", "tablas", "compartidas", "sin compartir",
            "con celdas"]))
        if "recto" in ran and not all(seen[k] for k in ["camino recto", "camino rondas", "camino compilado", "tablas",
                                                       "compartidas", "sin compartir"]):
            raise SystemExit("FALLO: algún camino del motor entero no se ha probado")
        kinds = collections.Counter(x[:4].decode() for x in fused)
        print("  fusiones distintas (tipo y operadores): " + ", ".join("%s %d" % x for x in sorted(kinds.items())))
        print("  segundos Blood/Rust: " + ", ".join("%s %.0f/%.0f" % (g, *t) for g, t in clock.items()))
        print("  " + ", ".join("%d %s" % (v, k) for k, v in seen.items()))
        ran = [g for g in groups if not a.only or g in a.only.split(",")]
        counts = ", ".join(f"{len(groups[g])} {g}" for g in ran)
        print(f"{total} casos ({counts}), {bad} distintos, {time.time() - t0:.0f} s")
        if total == 0 or any(not groups[g] for g in ran):
            raise SystemExit("FALLO: algún grupo no tiene casos")
        raise SystemExit(bad != 0)

if __name__ == "__main__":
    main()
