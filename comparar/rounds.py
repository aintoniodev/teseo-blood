"""Compara `comparar rounds` (Blood) con `referencia-batch rounds` (Rust) byte a byte.

uso: python3 -I rounds.py BLOOD RUST_BATCH RUST [PDF o CARPETA ...] [--seed 1] [--jobs 2] [--only grupos] [--scale 1.0]

`RUST_BATCH` es `referencia-batch`, que llega a lo privado de `src/function/rounds`, y `RUST`, `referencia`, que saca las
funciones de los PDF. De cada función salen: si se reconoce, las rondas, los tramos con sus bits, lo que iría a la GPU,
los colores de sus puntos (también contra el intérprete) y, si se pide, la tabla de celdas. Casos: los de las pruebas de
Rust, rondas al azar de todos los núcleos, los límites (LIMIT, MIN_ROUNDS, MIN_RUN, MAX_CELLS, MIN_WORK), programas que
casi son rondas, colas que fallan, mutaciones y los programas de tipo 4 de los PDF. Los casos con tabla se repiten sin GPU.
"""
import argparse, concurrent.futures as cf, math, os, random, re, struct, subprocess, sys, tempfile, time

NAN = float("nan")
INF = float("inf")
LIMIT = 1 << 24
CELDAS = 1 << 22
TRABAJO = 1 << 31

def u32(n):
    return struct.pack("<I", n)

def pairs(xs):
    return u32(len(xs)) + b"".join(struct.pack("<dd", a, b) for a, b in xs)

UNIT = [(0.0, 1.0)] * 3

def case(text, domain, values, rng=UNIT, pixels=0, threads=8, flags=0, grid=False):
    if isinstance(text, str):
        text = text.encode()
    body = (bytes([flags]) + u32(pixels) + u32(threads) + pairs(domain) + pairs(rng) + bytes([1 if grid else 0])
            + u32(len(values)) + struct.pack("<%dd" % len(values), *values) + text)
    return b"R" + u32(len(body)) + body

def square(top):
    return [(0.0, float(top))] * 2

OPENING = "cvi exch cvi exch"
CLOSING = "exch 4092 div exch 4092 div 1 2 index sub"

FORMS = [
    "dup dup mul K add 3 -1 roll add M mod",
    "0 index dup mul K add 3 2 roll exch add M mod",
    "dup dup mul -K sub 3 -1 roll add M mod",
    "exch 1 index dup mul add K add M mod",
    "exch 1 index 0 index mul K add add M mod",
    "1 index 1 index dup mul add K add 3 -1 roll pop M mod",
]

def key(i):
    return (i * 1237 + 911) % 4093

def form(i, f=None, k=None, m=4093):
    text = FORMS[i % len(FORMS)] if f is None else FORMS[f]
    return text.replace("K", str(key(i) if k is None else k)).replace("M", str(m))

def program(n, step=form, opening=OPENING, closing=CLOSING):
    return "{ %s %s %s }" % (opening, " ".join(step(i) for i in range(n)), closing)

def points(r, domain, count):
    """Muestras de píxel: de tres en tres en la misma celda, con bordes, valores fuera y difíciles."""
    out = []
    hard = [NAN, INF, -INF, -0.0, 0.0, -1.0, -0.5, 0.999999999999, 1e300, -1e300, 5e-324, 2.5]
    cell = None
    for i in range(count):
        if i % 3 == 0 or cell is None:
            cell = [r.uniform(lo, hi) for lo, hi in domain]
        p = [min(c + r.choice([0.0, 0.25, 0.5]), hi + 2) for c, (lo, hi) in zip(cell, domain)]
        k = r.random()
        if k < 0.03:
            p[r.randrange(2)] = r.choice(hard)
        elif k < 0.07:
            j = r.randrange(2)
            p[j] = r.choice([domain[j][0], domain[j][1], domain[j][0] - 0.5, domain[j][1] + 0.5,
                             math.nextafter(domain[j][1], INF), math.floor(domain[j][1]) - 0.0000001])
        elif k < 0.10:
            p = [math.floor(v) for v in p]
        out.extend(p)
    return out

COUNTS = [0, 1, 2, 47, 48, 49, 191, 192, 193, 385, 633]

# Restos que dejan todo por debajo de 4096.
SMALL = ["4096 mod", "4095 and", "4093 mod", "2 mod", "0 and", "1 and", "251 mod", "1024 mod", "4090 and", "2730 and",
         "64 mod", "4095 exch and"]
MIXES = ["add", "xor", "or"]
MODULAR = (["add"], ["4093 mod"])
MASKED = (["add", "xor"], ["4095 and", "4096 mod"])

def bit_round(r, mixes, rests):
    mix, rest = r.choice(mixes), r.choice(rests)
    k = r.choice([0, 1, 4095, r.randrange(4096)])
    c = r.choice([1, 2, 4094, 4095, 1 + r.randrange(4095)])
    shift = r.randrange(12)
    poly = r.choice(["dup dup mul %d add" % k] * 2 + ["dup %d mul %d add" % (c, k), "dup %d bitshift %d add" % (shift, k)])
    if r.random() < 0.5:
        return "%s 3 -1 roll %s %s" % (poly, mix, rest)
    return "exch 1 index %s %s %s" % (poly[len("dup "):], mix, rest)

def runs_program(r, runs, top="16777216"):
    body = [bit_round(r, mixes, rests) for count, mixes, rests in runs for _ in range(count)]
    return "{ cvi exch cvi exch %s exch %s div exch %s div 1 2 index sub }" % (" ".join(body), top, top)

def mixed(r, m=3001):
    forms = [
        "dup 1 copy mul K add 3 2 roll add M mod",
        "dup C mul K add 3 -1 roll add M mod",
        "dup C exch mul K exch add 3 2 roll exch add M mod",
        "0 index dup mul K exch add 3 -1 roll exch add M mod",
        "dup dup add K add 3 -1 roll add M mod",
    ]
    def step(i):
        c = (i * 733) % 2999 + 2
        f = forms[(i * 7 + i // 5) % len(forms)]
        return f.replace("C", str(c)).replace("K", str(key(i) % 3001)).replace("M", str(m))
    return step

def reference_cases(r, scale):
    """Los de `rounds/tests.rs` y `mixed_tests.rs`."""
    out = []
    dom = square(1000)
    for f in range(len(FORMS)):
        out.append(case(program(80, lambda i: form(i, f)), dom, points(r, dom, 633)))
    for n in [101, 127, 128]:
        out.append(case(program(n), dom, points(r, dom, 400)))
    out.append(case(program(90, lambda i: form(i, m=251 if i % 3 == 0 else 4093)), dom, points(r, dom, 400)))
    out.append(case(program(100, lambda i: "dup dup mul 5 add 3 -1 roll add 4093 mod 1 add" if i == 70 else form(i)),
                    dom, points(r, dom, 300)))
    out.append(case(program(131, mixed(r)), dom, points(r, dom, 500)))
    for head in ["dup 1 mul 7 add 3 -1 roll add 3001 mod", "exch dup 1 mul 7 add 3 -1 roll add 3001 mod",
                 "dup 1 mul 3 -1 roll xor 3001 mod", "dup dup mul 3 -1 roll or 4095 and", "dup 1 mul 3 -1 roll add 4095 and"]:
        step = mixed(r)
        out.append(case(program(90, lambda i: head if i == 0 else step(i)), dom, points(r, dom, 300)))
    five = lambda i: ("dup dup mul 3 mul 1 index 11 mul add %d add 3 -1 roll add 1009 mod" % (i % 97))
    out.append(case(program(80, five), dom, points(r, dom, 300)))
    out.append(case(program(80, lambda i: five(i).replace("1009", "3001")), dom, points(r, dom, 50)))
    big, small = "dup 1 mul 3 -1 roll xor 65535 and ", "dup 1 mul 3 -1 roll or 7 and "
    modular = "dup dup mul 5 add 3 -1 roll add 251 mod "
    out.append(case("{ cvi exch cvi exch %s%s%sexch 65535 div exch 65535 div dup }" % (big * 70, small, modular * 40),
                    dom, points(r, dom, 500)))
    halves = [(90, *MODULAR), (101, *MASKED)]
    every = [(40, *MODULAR), (33, *MASKED), (3, *MODULAR), (45, MIXES, SMALL), (35, ["add"], ["251 mod"])]
    for seed in range(3):
        out.append(case(runs_program(r, halves), dom, points(r, dom, 400)))
    for seed in range(4):
        out.append(case(runs_program(r, every * (1 + seed % 2)), dom, points(r, dom, 400)))
    out.append(case(runs_program(r, [(40, ["add", "xor"], ["4095 and"]), (41, ["xor", "add"], ["255 and"]),
                                     (39, ["xor"], ["1023 and"]), (38, ["or"], ["4095 and"])]), dom, points(r, dom, 400)))
    return out

def random_cases(r, scale):
    out = []
    kinds = [MODULAR, MASKED, (["add"], ["251 mod"]), (["add"], ["3 mod", "5 mod", "63 mod"]), (["add"], ["64 mod", "65 mod"]),
             (MIXES, SMALL), (["xor"], ["65535 and"]), (["add"], ["65536 mod"]), (["or"], ["4095 and"]),
             (["add"], ["4091 mod", "4093 mod", "4095 mod"]), (["add", "xor"], ["0 and"]), (["add"], ["1 and"])]
    for n in range(int(170 * scale)):
        runs = []
        for _ in range(r.choice([1, 1, 2, 3, 5])):
            mixes, rests = r.choice(kinds)
            if r.random() < 0.6 and len(rests) > 1 and rests[0].endswith("and") is False:
                rests = [r.choice(rests)]
            runs.append((r.choice([1, 2, 3, 31, 32, 33, 34, 64, r.randrange(1, 90)]), mixes, rests))
        total = sum(n for n, _, _ in runs)
        if total < 64 and n % 4:
            runs.append((64 - total + r.choice([0, 1, 40]), *r.choice(kinds)))
        top = r.choice([1000, 1000, 255, 4092, 1, 0, 2, 37])
        dom = square(top)
        out.append(case(runs_program(r, runs, r.choice(["16777216", "4095"])), dom, points(r, dom, r.choice(COUNTS)),
                        r.choice([UNIT, UNIT, [(0.25, 0.5)] * 3, [(-1e9, 1e9)] * 3])))
    # Solo `y² + k`, solo lineales y constantes cero, que eligen núcleo en la CPU y en la GPU.
    for k in [0, 1, 4092]:
        for f in ["dup dup mul %d add 3 -1 roll add 4093 mod", "dup 1 mul %d add 3 -1 roll add 4093 mod",
                  "dup 4092 mul %d add 3 -1 roll add 4093 mod"]:
            out.append(case(program(70, lambda i: f % k), square(1000), points(r, square(1000), 300)))
    # Entradas cambiadas, la misma dos veces y dominios raros.
    for opening in ["cvi exch cvi", "exch cvi exch cvi exch", "cvi 1 index cvi 3 -1 roll pop", "floor cvi exch truncate cvi exch",
                    "cvi cvi exch cvi exch", "exch cvi dup 3 -1 roll pop", "cvi exch pop dup"]:
        for dom in [square(1000), [(3.5, 190.9), (0.0, 1000.0)], [(7.0, 7.0), (0.0, 0.0)], [(0.0, 300.0), (100.0, 101.5)]]:
            out.append(case(program(70, opening=opening), dom, points(r, dom, 200)))
            out.append(case(program(70, mixed(r), opening=opening), dom, points(r, dom, 100)))
    return out

def limit_cases(r, scale):
    out = []
    big = LIMIT - 1

    def add(text, dom=square(1000), count=130):
        out.append(case(text, dom, points(r, dom, count)))

    # MIN_ROUNDS.
    for n in [1, 2, 62, 63, 64, 65, 66]:
        add(program(n))
        add(program(n, mixed(r)))
        add(runs_program(r, [(n, *MASKED)]))
    # MIN_RUN a los dos lados de cada núcleo.
    for n in [1, 30, 31, 32, 33]:
        for a, b in [(MODULAR, MASKED), (MASKED, MODULAR), (MASKED, (["xor"], ["255 and"])), (MODULAR, (MIXES, SMALL))]:
            add(runs_program(r, [(70, *a), (n, *b), (40, *a)]))
            add(runs_program(r, [(n, *b), (70, *a)]))
            add(runs_program(r, [(70, *a), (n, *b)]))
    # El módulo y el dominio que llegan a 2^24.
    for m in [4091, 4093, 4094, 4095, 4096, 4097, 4099, 5003]:
        add(program(70, lambda i: form(i, 0, m=m)), square(1000))
        add(program(70, lambda i: form(i, 0, k=0, m=m)), square(m - 2))
    for top in [4093, 4094, 4095, 4096, 4097, 5000]:
        add(program(70), square(top))
        add(program(70, lambda i: "dup dup mul 3 -1 roll add 4093 mod"), square(top))
    for hi in [float(LIMIT - 1), float(LIMIT) - 0.5, float(LIMIT), 1e30]:
        add(program(70, lambda i: "dup 1 mul 3 -1 roll xor 4095 and"), [(0.0, hi), (0.0, 1000.0)])
    for lo in [-1e-300, -1.0, -0.0]:
        add(program(70), [(lo, 1000.0), (0.0, 1000.0)])
    for mask in [big, big - 1, LIMIT, 65535, 65536, 0, 1, 3, -1, -2]:
        for mix in MIXES:
            add("{ cvi exch cvi exch %s exch %d div exch %d div dup }"
                % (" ".join(["dup 1 mul 3 -1 roll %s %d and" % (mix, mask)] * 70), big, big))
    for m in [1, 0, -1, 2, 3, 4, big, LIMIT, LIMIT + 1, 65536, 1 << 30, 2147483647, -2147483648]:
        add("{ cvi exch cvi exch %s add }" % " ".join(["dup 1 mul 3 -1 roll xor %d mod" % m] * 70))
    for mix in ["xor", "or"]:
        for k in [0, 4095, big - 4095, big - 4094, big]:
            add("{ cvi exch cvi exch %s exch 4095 div exch 4095 div dup }"
                % " ".join(["dup 1 mul %d add 3 -1 roll %s 4095 and" % (k, mix)] * 70))
    for k in [big - 2 * 4095 - 1, big - 2 * 4095, big - 2 * 4095 + 1]:
        for rest in ["4095 and", "4093 mod", "4095 mod"]:
            add("{ cvi exch cvi exch %s exch 4095 div exch 4095 div dup }"
                % " ".join(["dup 1 mul %d add 3 -1 roll add %s" % (k, rest)] * 70), square(4092))
    for places in [-1, 0, 11, 12, 13, 23, 24, 31, 32]:
        add(runs_program(r, [(70, ["xor"], ["4095 and"])]).replace("bitshift", "bitshift", 1))
        add("{ cvi exch cvi exch %s }" % " ".join(["dup %d bitshift 5 add 3 -1 roll xor 4095 and" % places] * 70) + "")
    # Coeficientes que se salen solo al multiplicar.
    for a in [1, 2, 3, 16, 17, 1000]:
        for m in [1009, 1025, 2049, 4093]:
            add(program(70, lambda i: "dup dup mul %d mul %d add 3 -1 roll add %d mod" % (a, i % 9, m)))
            add(program(70, lambda i: "dup %d mul 1 index dup mul add 3 -1 roll add %d mod" % (a, m)))
    # Dos módulos, con los dos últimos distintos.
    for before, last in [(4093, 251), (251, 4093), (3, 4093), (4093, 3), (63, 64 + 1)]:
        add(program(90, lambda i: form(i, m=before if i == 88 else last if i == 89 else 4093)), square(300))
    # El módulo mínimo de la GPU.
    for m in [61, 63, 65, 67]:
        add(program(70, lambda i: form(i, 0, k=i % m, m=m)), square(300))
    return out

def near_cases(r, scale):
    """Casi rondas: no se deben reconocer (o sí, y hasta donde)."""
    out = []
    dom = square(1000)
    bad = [
        "dup dup mul 9000 sub 3 -1 roll add 4093 mod", "dup dup mul neg 3 -1 roll add 4093 mod",
        "dup dup mul 5.0 add 3 -1 roll add 4093 mod", "dup -5 mul 9 add 3 -1 roll add 3001 mod",
        "exch 5 add 1 index dup mul xor 4095 and", "dup dup mul 3 add 3 -1 roll xor -2 and",
        "dup -3 bitshift 3 add 3 -1 roll xor 4095 and", "dup dup mul 3 add 3 -1 roll xor", "dup dup mul 3 -1 roll add",
        "dup dup mul add 4093 mod", "dup dup mul 3 -1 roll add 4093 idiv", "dup dup mul 3 -1 roll add 4093 mod cvr cvi",
        "dup dup mul 3 -1 roll add 4093 mod abs", "dup dup mul 3 -1 roll add 4093 mod round",
        "dup dup mul 3 -1 roll add 4093 mod floor", "dup dup mul 3 -1 roll add 4093 mod truncate cvi",
        "dup dup mul 3 -1 roll add 4093 mod ceiling", "1 index dup mul 3 -1 roll add 4093 mod",
        "dup dup mul 3 -1 roll add 4093 mod exch", "dup dup mul 3 -1 roll add 4093 mod dup pop",
        "dup dup mul 3 -1 roll add 4093 mod 0 add", "dup dup mul 3 -1 roll add 4093 mod 1 mul",
        "dup dup mul 3 -1 roll add 4093 mod 0 mul add", "true pop dup dup mul 3 -1 roll add 4093 mod",
        "1.5 pop dup dup mul 3 -1 roll add 4093 mod", "dup dup mul 3 -1 roll add 2 2 roll 4093 mod",
        "dup dup dup mul mul 3 -1 roll add 4093 mod", "dup 0 mul 3 -1 roll add 4093 mod",
        "dup 3 -1 roll add 4093 mod", "dup dup add 3 -1 roll add 4093 mod", "2 copy add 3 1 roll pop pop 4093 mod",
        "{ } pop dup dup mul 3 -1 roll add 4093 mod", "true { } if dup dup mul 3 -1 roll add 4093 mod",
    ]
    for text in bad:
        for at in [0, 1, 40, 64, 79]:
            body = text.replace("{ } pop ", "") if at == 0 else text
            out.append(case(program(80, lambda i: body if i == at else form(i)), dom, points(r, dom, 60)))
        out.append(case(program(80, lambda i: text), dom, points(r, dom, 30), flags=0))
    # Sin `cvi`, con una sola entrada convertida o con constantes en la pila.
    for opening in ["", "exch", "cvi", "exch cvi exch", "floor exch floor exch", "cvi exch floor exch",
                    "cvi exch cvi exch 7", "7 3 1 roll cvi exch cvi exch", "cvi exch cvi exch 1 index", "cvi exch cvi exch 0.5"]:
        for n in [63, 70]:
            out.append(case(program(n, opening=opening), dom, points(r, dom, 40)))
    # Constantes que quedan debajo en la pila y salen en `salida`.
    for below, closing in [("5", "add add 9000 div dup dup"), ("-3 7", "add add add 9000 div dup dup"),
                           ("2.5", "add add 9000 div dup dup"), ("true", "add exch pop 9000 div dup dup")]:
        out.append(case(program(70, opening="%s 3 1 roll cvi exch cvi exch" % below, closing=closing), dom,
                        points(r, dom, 40)))
    # Pila desbordada en el camino.
    for copies in [120, 126, 127, 128, 200]:
        out.append(case(program(70, lambda i: ("%d copy %s " % (2, "pop pop") + form(i)) if i != 66 else
                                " ".join(["dup"] * copies + ["pop"] * copies + [form(i)])), dom, points(r, dom, 20)))
    return out

TAILS = [
    "add", "exch pop", "pop", "", "add add", "div", "exch div", "1 index div", "sub sqrt", "add 0 div", "mod", "1 add mod",
    "idiv", "eq", "lt", "exch 100 sub ln", "exch 100 sub log", "2000 sub sqrt", "add cvi 7 mod", "0.5 exp exch 2 exp",
    "atan", "exch sin exch cos add", "exch 4092 div exch 4092 div 1 2 index sub", "true", "2147483647 add", "65536 mul dup mul",
    "1e308 mul 10 mul", "pop pop", "pop pop pop", "clear", "dup 4096 copy", "-1 index", "5 copy", "2 index 2 index 2 index",
    "exch not", "bitshift", "add cvr 1.5 mul round", "neg abs ceiling", "3 1 roll 2 index", "and or", "xor 1 bitshift",
    "dup dup dup dup dup", "2 100 roll", "1 2 index sub 3 1 roll", "exch 4092 div exch 4092 div 0.5",
]

def tail_cases(r, scale):
    out = []
    dom = square(1000)
    for tail in TAILS:
        for rng in [UNIT, [(-1e12, 1e12)] * 3]:
            out.append(case(program(70, closing=tail), dom, points(r, dom, 250), rng))
    # Con salto en la cola no se reconoce, salvo que las rondas sigan detrás.
    for tail in ["true { 1 add } if add dup dup", "add dup 100 lt {pop 0} {pop 1} ifelse dup dup"]:
        out.append(case(program(70, closing=tail), dom, points(r, dom, 80)))
    out.append(case(program(70, opening="cvi exch cvi exch true { 1 pop } if"), dom, points(r, dom, 80)))
    # Rondas en segmentos distintos, con bloques entre medias.
    body = " ".join(form(i) for i in range(40))
    more = " ".join(form(i) for i in range(40, 80))
    for mid in ["true { } if", "false { pop } if", "1 1 eq { 0 pop } { 2 pop } ifelse"]:
        out.append(case("{ %s %s %s %s %s }" % (OPENING, body, mid, more, CLOSING), dom, points(r, dom, 80)))
        out.append(case("{ %s %s %s %s %s %s }" % (OPENING, body, more, mid, CLOSING, ""), dom, points(r, dom, 80)))
    # Errores al leer.
    for text in ["", "{", "{ add ", "{ frob }", "{ 1 2 }", "{ pop pop }", "{ %s }" % " ".join(["pop"] * 3)]:
        out.append(case(text, dom, points(r, dom, 3)))
    out.append(case(program(70), [(1.0, 0.0), (0.0, 1.0)], []))
    out.append(case(program(70), [(0.0, NAN), (0.0, 1.0)], []))
    out.append(case(program(70), dom, [], [(1.0, 0.0)] * 3))
    out.append(case(program(70), dom, points(r, dom, 9), [(0.0, 1.0)] * 2))
    out.append(case(program(70), dom, points(r, dom, 9), [(0.0, 1.0)] * 4))
    out.append(case(program(70), [(0.0, 1000.0)] * 3, points(r, dom, 9)))
    out.append(case(program(70), [(0.0, 1000.0)], points(r, dom, 9)))
    return out

def mutated(r, cases, scale):
    """Cambia, quita o repite palabras de programas que ya funcionan."""
    words = ["add", "sub", "mul", "dup", "exch", "pop", "neg", "abs", "1", "0", "2.5", "-3", "cvi", "mod", "and", "xor", "or",
             "bitshift", "floor", "3 -1 roll", "3 1 roll", "2 copy", "1 index", "4093", "16777216", "true", "div"]
    out = []
    for c in r.sample(cases, min(len(cases), int(160 * scale))):
        body = c[5:]
        at = 9
        for _ in range(2):
            at += 4 + 16 * struct.unpack_from("<I", body, at)[0]
        at += 5 + 8 * struct.unpack_from("<I", body, at + 1)[0]
        tokens = re.findall(rb"[{}]|[^\s{}]+", body[at:])
        if len(tokens) < 8 or len(tokens) > 20000:
            continue
        for _ in range(3):
            t = list(tokens)
            # Cerca del final, para que casi siempre queden rondas suficientes delante.
            for _ in range(r.choice([1, 1, 1, 2, 3])):
                i = r.randrange(1, len(t) - 1)
                if r.random() < 0.6:
                    i = max(1, len(t) - 2 - r.randrange(min(len(t) - 2, 60)))
                k = r.randrange(4)
                if k == 0:
                    del t[i]
                elif k == 1:
                    t.insert(i, r.choice(words).encode())
                elif k == 2 and t[i] not in (b"{", b"}"):
                    t[i] = r.choice(words).encode()
                else:
                    t[i:i] = t[i:i + r.randrange(1, 9)]
                if len(t) < 8:
                    break
            full = body[:at] + b" ".join(t)
            out.append(b"R" + u32(len(full)) + full)
    return out

def table_cases(r, scale):
    """La tabla de celdas: sus umbrales, los núcleos, los hilos y la GPU."""
    out = []

    def add(text, dom, pixels, threads=8, grid=False, count=150):
        if grid:
            out.append(case(text, dom, [0.25, 0.5], pixels=pixels, threads=threads, grid=True))
        else:
            out.append(case(text, dom, points(r, dom, count), pixels=pixels, threads=threads))

    # MIN_WORK justo (65536 celdas por 32768 rondas), una ronda menos y el umbral de píxeles.
    dom = square(255)
    exact = program(32768)
    cells = 65536
    add(exact, dom, cells)
    add(program(32767), dom, cells, count=60)
    add(exact, dom, cells // 2, count=60)
    add(exact, dom, cells // 2 - 1, count=60)
    add(exact, dom, 0, count=60)
    # Toda la malla, con un dominio que no es cuadrado ni empieza en cero.
    skew = [(0.0, 300.0), (3.0, 190.0)]
    cells = 301 * 188
    rounds = TRABAJO // cells + 1
    add(program(rounds), skew, cells, grid=True)
    add(program(rounds), skew, cells)
    add(program(rounds, mixed(r)), skew, cells, threads=3)
    add(program(rounds, mixed(r)), skew, cells, threads=1, grid=True)
    for before, last in [(4093, 251), (251, 4093)]:
        add(program(40000, lambda i: form(i, m=before if i == 39998 else last if i == 39999 else 4093)), square(300), 90601)
    # Cada núcleo y sus pasos intermedios.
    every = [(400, *MODULAR), (330, *MASKED), (3, *MODULAR), (450, MIXES, SMALL), (350, ["add"], ["251 mod"])]
    add(runs_program(r, every * 16), square(300), 90601, threads=2)
    add(runs_program(r, [(24000, *MASKED)]), square(300), 90601)
    add(runs_program(r, [(24000, ["add"], ["61 mod"])]), square(300), 90601, count=200)
    add(runs_program(r, [(24000, ["add"], ["64 mod"])]), square(300), 90601, count=200)
    # MAX_CELLS justo y con una columna más.
    huge = program(512, lambda i: form(i, 0, k=key(i) % 2047, m=2048))
    add(huge, square(2047), CELDAS // 2, grid=True)
    add(huge, [(0.0, 2048.0), (0.0, 2047.0)], CELDAS)
    add(huge, square(2047), CELDAS // 2 - 1)
    # Sin reconocer las dos entradas como distintas: la misma dos veces.
    add(program(TRABAJO // 90601 + 1, opening="cvi exch pop dup"), square(300), 90601, count=200)
    # La cola falla en algunas celdas.
    add(program(rounds, closing="exch div dup dup"), skew, cells, grid=True)
    add(program(rounds, closing="100 sub sqrt exch pop dup dup"), skew, cells, threads=2, grid=True)
    return out

def extract(rust, paths, work):
    """Los programas de tipo 4 de los PDF. Un PDF sin `FunctionType` a la vista, sin objetos comprimidos y sin nombres con
    `#` no puede tener ninguno; `diccionario_ancho.pdf` tarda muchos minutos en Rust."""
    files, skipped = [], 0
    ready = paths[0] if len(paths) == 1 and os.path.isfile(paths[0]) and not paths[0].lower().endswith(".pdf") else None
    for path in [] if ready else paths:
        found = [path] if os.path.isfile(path) else [os.path.join(b, n) for b, _, ns in os.walk(path) for n in ns]
        for name in found:
            if not name.lower().endswith(".pdf"):
                continue
            with open(name, "rb") as h:
                data = h.read()
            if os.path.basename(name) != "diccionario_ancho.pdf" and any(m in data for m in (b"FunctionType", b"ObjStm", b"#")):
                files.append(name)
            else:
                skipped += 1
    files.sort()
    out = ready or os.path.join(work, "extraidas.bin")
    if not ready:
        subprocess.run([rust, "function-extract", out] + files, check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=600)
    with open(out, "rb") as h:
        data = h.read()
    at = 0

    def take(n):
        nonlocal at
        at += n
        return data[at - n:at]

    def count():
        return struct.unpack("<I", take(4))[0]

    def pair_list():
        return tuple(struct.unpack("<dd", take(16)) for _ in range(count()))

    programs = {}
    while at < len(data):
        for _ in range(count()):
            take(count())
            if take(1) == b"\x01":
                take(count())
        if take(1) == b"\x01":
            text = take(count())
            programs.setdefault((text, pair_list(), pair_list()), None)
    return list(programs), len(files), skipped

def real_cases(r, rust, paths, work):
    """`paths`: PDF y carpetas, o un solo archivo con lo que ya extrajo `function-extract`."""
    programs, read, skipped = extract(rust, paths, work)
    out = []
    for text, domain, rng in programs:
        if len(domain) == 2:
            values = points(r, list(domain), 130 if len(text) > 200000 else 300)
        else:
            values = [r.uniform(-1, 2) for _ in range(20)]
        out.append(case(text, list(domain), values, list(rng), flags=1 if len(text) > 4 << 20 else 0))
        # Y con la tabla, si la página los mereciera.
        if len(domain) == 2 and len(text) > 1 << 18 and all(0 <= lo and hi < 3000 for lo, hi in domain):
            cells = math.prod(int(hi) - int(lo) + 1 for lo, hi in domain)
            out.append(case(text, list(domain), values, list(rng), pixels=cells))
    note = "%d PDF leídos, %d sin funciones, %d programas de tipo 4, el mayor de %d bytes" % (
        read, skipped, len(programs), max((len(p[0]) for p in programs), default=0))
    return out, note

def sin_plegado(blood, rust):
    """Los tramos plegados solo existen en Blood: en esos casos se quitan de los dos lados los tramos de esa clase, con sus
    bits, y se compara lo demás (rondas, colores contra Rust y contra el intérprete, y la tabla)."""
    if b"tramo F" not in blood:
        return blood, rust
    corta = lambda v: re.sub(rb"^(tramo [MF]|gpu) [^\n]*\n(?:(?:[ \t]|largo )[^\n]*\n|\n)?|^sin reducir [^\n]*\n?", b"", v, flags=re.M)
    return corta(blood), corta(rust)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust_batch")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="*")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--limit", type=float, default=600.0)
    p.add_argument("--only", default="")
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    env = dict(os.environ)
    env.pop("TESEO_GPU", None)
    env.pop("TESEO_THREADS", None)
    with tempfile.TemporaryDirectory(prefix="rounds") as t:
        groups = {
            "pruebas": reference_cases(r, a.scale),
            "azar": random_cases(r, a.scale),
            "limites": limit_cases(r, a.scale),
            "casi": near_cases(r, a.scale),
            "colas": tail_cases(r, a.scale),
        }
        groups["mutados"] = mutated(r, [c for g in ("pruebas", "azar", "limites") for c in groups[g]], a.scale)
        groups["tabla"] = table_cases(r, a.scale)
        note = "sin PDF"
        if a.pdf:
            groups["reales"], note = real_cases(r, a.rust, a.pdf, t)
        ran = [g for g in groups if not a.only or g in a.only.split(",")]
        jobs = []
        for group in ran:
            cases = groups[group]
            # La tabla usa todos los hilos: sus casos van de uno en uno y también sin GPU.
            size = 40
            for k in range(0, len(cases), size):
                path = os.path.join(t, "%04d-%s" % (len(jobs), group))
                with open(path, "wb") as h:
                    h.write(b"".join(cases[k:k + size]))
                jobs.append((group, path, cases[k:k + size], env))
            if group == "tabla":
                path = os.path.join(t, "%04d-%s" % (len(jobs), group))
                with open(path, "wb") as h:
                    h.write(b"".join(cases))
                jobs.append(("tabla sin GPU", path, cases, dict(env, TESEO_GPU="0")))

        def run(job):
            out, spent = [], []
            for command in ([a.blood, "rounds", job[1]], [a.rust_batch, "rounds", job[1]]):
                began = time.time()
                try:
                    x = subprocess.run(command, capture_output=True, timeout=a.limit, env=job[3])
                    out.append((x.returncode, x.stdout, x.stderr))
                except subprocess.TimeoutExpired as e:
                    out.append(("plazo", e.stdout or b"", b""))
                spent.append(time.time() - began)
            return job, out, spent

        split = re.compile(rb"^caso \d+\n", re.M)
        total = bad = wrong_interp = 0
        seen = dict.fromkeys(["reconocidas", "sin reconocer", "errores", "tramos M", "tramos B", "tramos G", "gpu no",
                              "pasos gpu", "tablas", "sin tabla", "puntos", "sin color"], 0)
        clock = {}
        patterns = [("reconocidas", rb"^rondas "), ("sin reconocer", rb"^no$"), ("errores", rb"^E "), ("tramos M", rb"^tramo M"),
                    ("tramos B", rb"^tramo B"), ("tramos G", rb"^tramo G"), ("gpu no", rb"^gpu no"), ("pasos gpu", rb"^gpu \d"),
                    ("tablas", rb"^tabla si"), ("sin tabla", rb"^tabla no")]
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for (group, path, pack, _), ((cb, ob, eb), (cr, orr, er)), spent in ex.map(run, jobs):
                total += len(pack)
                clock[group] = [p + q for p, q in zip(clock.get(group, [0, 0]), spent)]
                for k, pattern in patterns:
                    seen[k] += len(re.findall(pattern, orr, re.M))
                seen["puntos"] += sum(int(x) for x in re.findall(rb" sin color \d+ de (\d+)", orr))
                seen["sin color"] += sum(int(x) for x in re.findall(rb" sin color (\d+) de", orr))
                wrong_interp += len(re.findall(rb"^interprete [1-9]", orr, re.M)) + len(re.findall(rb"^costura 1", orr, re.M))
                if ob == orr and cb == 0 and cr == 0:
                    continue
                x, y = split.split(ob)[1:], split.split(orr)[1:]
                x, y = zip(*(sin_plegado(p, q) for p, q in zip(x, y))) if len(x) == len(y) and x else (x, y)
                wrong = [i for i in range(len(pack)) if i >= len(x) or i >= len(y) or x[i] != y[i]]
                if not wrong and len(x) == len(y) == len(pack) and cb == 0 and cr == 0:
                    seen["plegados"] = seen.get("plegados", 0) + sum(b"tramo F" in v for v in split.split(ob)[1:])
                    continue
                bad += max(len(wrong), 1)
                print(f"DISTINTO {group} salida {cb}/{cr}: {len(wrong)} casos de {len(pack)}, primero {wrong[:5]}")
                if wrong:
                    i = wrong[0]
                    saved = os.path.join(tempfile.gettempdir(), "rounds-distinto-%s" % group.replace(" ", "-"))
                    with open(saved, "wb") as h:
                        h.write(pack[i])
                    left = x[i].split(b"\n") if i < len(x) else []
                    right = y[i].split(b"\n") if i < len(y) else []
                    j = next((j for j in range(min(len(left), len(right))) if left[j] != right[j]), min(len(left), len(right)))
                    print("  caso en", saved, "linea", j, "\n  blood", [v[:300] for v in left[j:j + 1]], eb[-600:],
                          "\n  rust ", [v[:300] for v in right[j:j + 1]], er[-600:])
        print("  " + note)
        print("  segundos Blood/Rust: " + ", ".join("%s %.0f/%.0f" % (g, *v) for g, v in clock.items()))
        print("  " + ", ".join("%d %s" % (v, k) for k, v in seen.items()))
        counts = ", ".join(f"{len(groups[g])} {g}" for g in ran)
        print(f"{total} casos ({counts}), {bad} distintos, {wrong_interp} contra el intérprete de Rust, {time.time() - t0:.0f} s")
        if total == 0 or any(not groups[g] for g in ran):
            raise SystemExit("FALLO: algún grupo no tiene casos")
        raise SystemExit(bad != 0 or wrong_interp != 0)

if __name__ == "__main__":
    main()
