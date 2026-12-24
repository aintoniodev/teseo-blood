"""Compara `comparar function` (Blood) con `referencia function` (Rust) byte a byte.

uso: python3 -I function.py BLOOD RUST CARPETA_DE_PDF... [--seed 1] [--jobs 2] [--scale 1.0]

Casos: los objetos función de los PDF de las carpetas (los saca `RUST function-extract`), sus mutaciones de árbol y de
bytes, funciones generadas de los tipos 0, 2, 3 y 4, y programas de tipo 4 al azar con todos los operadores, `if`
anidados, segmentos repetidos, los límites de la pila, programas enormes, números difíciles de redondear y basura. De
cada uno salen el error o el programa compilado, el veredicto del análisis, `eval` sobre una rejilla con NaN, infinitos,
-0,0 y los bordes del dominio, y `bend_bound`.
"""
import argparse, collections, concurrent.futures as cf, copy, decimal, math, os, random, re, struct, subprocess
import tempfile, time, zlib

INF, NAN = float("inf"), float("nan")
SPECIAL = [NAN, INF, -INF, -0.0, 0.0, 1.0, -1.0, 0.5, 2.0, -0.5, 1e-300, -1e-300, 1e300, 5e-324, 2147483647.0,
           -2147483648.0, 2147483648.0, 90.0, 180.0, 270.0, 360.0, 0.49999999999999994, 1.5, 2.5, -2.5,
           4503599627370497.0, 100.0, -7.25]
WEIRD_BITS = [0x7FF8000000000001, 0xFFF8000000000000, 0x0000000000000001, 0x8000000000000001]

def f64_bits(x):
    return struct.pack("<d", x)

def u32(n):
    return struct.pack("<I", n)

def blob(b):
    return u32(len(b)) + b

# Objetos PDF: `Name`, `Ref`, `Hex` (cadena), int, float, bool, None, list y dict (clave -> valor).

class Name(str):
    pass

class Ref(int):
    pass

class Hex(str):
    pass

def name_text(s):
    return b"/" + b"".join(bytes([c]) if chr(c).isalnum() and c < 128 else b"#%02x" % c for c in s.encode("latin-1"))

def number_text(x):
    if not math.isfinite(x):
        return b"null"
    s = repr(float(x))
    if "e" in s:
        s = format(decimal.Decimal(s), "f")
    if "." not in s:
        s += ".0"
    return s.encode()

def ser(v):
    if v is None:
        return b"null"
    if v is True:
        return b"true"
    if v is False:
        return b"false"
    if isinstance(v, Ref):
        return b"%d 0 R" % int(v)
    if isinstance(v, int):
        return b"%d" % v
    if isinstance(v, float):
        return number_text(v)
    if isinstance(v, Name):
        return name_text(v)
    if isinstance(v, Hex):
        return b"<" + v.encode() + b">"
    if isinstance(v, list):
        return b"[" + b"".join(ser(x) + b" " for x in v) + b"]"
    return b"<<" + b"".join(name_text(k) + b" " + ser(x) + b" " for k, x in v.items()) + b">>"

TOKEN = re.compile(rb"\s*(<<|>>|\[|\]|/[^\s/<>\[\]]*|<[0-9a-f]*>|\d+ 0 R(?![A-Za-z])|[^\s/<>\[\]]+)")

def parse(text):
    """Lee la forma canónica que escribe `function-extract`."""
    toks = TOKEN.findall(text)
    at = 0

    def value():
        nonlocal at
        t = toks[at]
        at += 1
        if t == b"<<":
            d = {}
            while toks[at] != b">>":
                key = value()
                d[str(key)] = value()
            at += 1
            return d
        if t == b"[":
            a = []
            while toks[at] != b"]":
                a.append(value())
            at += 1
            return a
        if t.startswith(b"/"):
            return Name(re.sub(rb"#([0-9a-f]{2})", lambda m: bytes([int(m[1], 16)]), t[1:]).decode("latin-1"))
        if t.startswith(b"<"):
            return Hex(t[1:-1].decode())
        if t.endswith(b"R"):
            return Ref(t.split()[0])
        if t in (b"true", b"false"):
            return t == b"true"
        if t == b"null":
            return None
        return float(t) if b"." in t else int(t)

    return value()

# Plan de evaluación.

def plan(r, domain=(), points=20, flags=0, boxes=3):
    vals = []
    edges = []
    for x in domain:
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            x = float(x) if abs(x) < 1e308 else 1.0
            edges.append(x)
    for x in edges[:8]:
        vals += [x, math.nextafter(x, INF), math.nextafter(x, -INF)]
    for a, b in zip(edges[0::2], edges[1::2]):
        for _ in range(4):
            vals.append(a + (b - a) * r.random() if math.isfinite(b - a) else r.random())
    vals += r.sample(SPECIAL, 12)
    vals += [r.uniform(-2, 2) for _ in range(5)] + [r.random() for _ in range(5)]
    r.shuffle(vals)
    out = bytes([flags]) + u32(len(vals))
    out += b"".join(f64_bits(x) for x in vals)
    if r.random() < 0.05:
        out = out[:-8] + struct.pack("<Q", r.choice(WEIRD_BITS))
    out += u32(points) + u32(boxes)
    for k in range(boxes):
        for i in range(2):
            if len(edges) >= 2:
                j = (i % (len(edges) // 2)) * 2
                lo, hi = edges[j], edges[j + 1]
            else:
                lo, hi = 0.0, 1.0
            if k == 1:
                a, b = lo + (hi - lo) * r.random(), lo + (hi - lo) * r.random()
                lo, hi = min(a, b), max(a, b)
            slope = (hi - lo) / r.choice([1.0, 16.0, 256.0, 1024.0])
            if k == 2:
                lo, hi, slope = (r.choice(SPECIAL + [lo, hi]), r.choice(SPECIAL + [lo, hi]),
                                 r.choice(SPECIAL + [slope, slope]))
            out += f64_bits(lo) + f64_bits(hi) + f64_bits(slope)
    return out

def pack_case(cls, body):
    return cls + blob(body)

def graph_case(r, objects, points=20, flags=None):
    """`objects`: lista de `(valor, bytes del flujo o None)`; el primero es la función."""
    n = len(objects)
    tail = [({"Type": Name("Catalog"), "Pages": Ref(n + 2)}, None),
            ({"Type": Name("Pages"), "Kids": [Ref(n + 3)], "Count": 1}, None),
            ({"Type": Name("Page"), "Parent": Ref(n + 2), "MediaBox": [0, 0, 10, 10]}, None)]
    root = objects[0][0]
    domain = root.get("Domain") if isinstance(root, dict) else None
    domain = domain if isinstance(domain, list) else [0.0, 1.0]
    if flags is None:
        flags = r.choice([0, 0, 0, 0, 1, 2, 3])
    out = plan(r, domain, points, flags) + u32(n + 3)
    for value, stream in objects + tail:
        if stream is not None and isinstance(value, dict):
            value = dict(value)
            value["Length"] = len(stream)
            out += blob(ser(value)) + b"\x01" + blob(stream)
        else:
            out += blob(ser(value)) + b"\x00"
    return pack_case(b"F", out)

def program_case(r, text, domain, rng, points=20, flags=0):
    def pairs(p):
        return u32(len(p)) + b"".join(f64_bits(a) + f64_bits(b) for a, b in p)
    flat = [x for p in domain for x in p]
    return pack_case(b"P", plan(r, flat, points, flags) + pairs(domain) + pairs(rng) + text)

def exponential_case(r, domain, n, c0, c1, rng, flags=0):
    def reals(xs):
        return u32(len(xs)) + b"".join(f64_bits(x) for x in xs)
    body = plan(r, domain, 20, flags) + f64_bits(domain[0]) + f64_bits(domain[1]) + f64_bits(n) + reals(c0) + reals(c1)
    body += bytes([rng is not None]) + u32(len(rng or [])) + b"".join(f64_bits(a) + f64_bits(b) for a, b in rng or [])
    return pack_case(b"T", body)

# Programas de tipo 4.

def hard_number(r):
    kind = r.randrange(10)
    if kind == 0:
        return "%d.%d" % (r.randrange(10 ** r.randrange(1, 25)), r.randrange(10 ** r.randrange(1, 40)))
    if kind == 1:
        return "%d.%se%d" % (r.randrange(10), "".join(r.choice("0123456789") for _ in range(r.randrange(1, 40))),
                             r.randrange(-340, 310))
    if kind == 2:
        # A medio camino entre dos reales vecinos, y un pelo por encima.
        x = r.choice([1.0, 2.0 ** r.randrange(-40, 80), r.random() * 10 ** r.randrange(-20, 30)])
        with decimal.localcontext() as c:
            c.prec = 1200
            mid = (decimal.Decimal(x) + decimal.Decimal(math.nextafter(x, INF))) / 2
            s = format(mid, "f")
        if "." not in s:
            s += ".0"
        return s + r.choice(["", "", "1", "0000000000000000000000001"])
    if kind == 3:
        return r.choice(["4.9e-324", "2.4703282292062327e-324", "2.4703282292062328e-324", "1.7976931348623157e308",
                         "1.7976931348623159e308", "2.2250738585072011e-308", "2.2250738585072014e-308", "1e400",
                         "1e-400", "0e999999999999999999999", "1e999999999999999999999", "9007199254740993.0",
                         "-0.0", "-0", "+0", ".5", "5.", "-.5", "+3", "000012"])
    if kind == 4:
        return str(r.choice([1, -1]) * r.choice([2147483646, 2147483647, 2147483648, 2147483649, 4294967296,
                                                 9223372036854775807, 9223372036854775808, 18446744073709551616,
                                                 10 ** 30]))
    if kind == 5:
        return str(r.randrange(-100, 100))
    if kind == 6:
        return "%.17g" % (r.uniform(-1, 1) * 10 ** r.randrange(-30, 30))
    if kind == 7:
        return r.choice(["0", "1", "2", "8", "31", "32", "33", "-31", "-32", "-33", "90", "360", "0.0", "-1.0"])
    if kind == 8:
        return "%dE%+d" % (r.randrange(1, 10 ** 20), r.randrange(-30, 30))
    return "%.3f" % r.uniform(-4, 4)

BINARY = ["add", "sub", "mul", "div", "idiv", "mod", "atan", "exp", "eq", "ne", "gt", "ge", "lt", "le", "and", "or",
          "xor", "bitshift"]
UNARY = ["neg", "abs", "ceiling", "floor", "round", "truncate", "sqrt", "sin", "cos", "ln", "log", "cvi", "cvr", "not"]
NUMERIC = "ir"

class Typed:
    """Programa que casi siempre pasa el análisis: lleva la cuenta de los tipos de la pila."""

    def __init__(self, r, stack):
        self.r, self.stack, self.out = r, stack, []

    def literal(self, want=None):
        r = self.r
        t = want or r.choice("iirrrb")
        if t == "b":
            self.out.append(r.choice(["true", "false"]))
        elif t == "i":
            self.out.append(str(r.choice([0, 1, 2, 3, 7, -1, 31, -32, 2147483647, r.randrange(-99, 99)])))
        else:
            self.out.append(r.choice(["0.5", "1.0", "-1.5", "3.25", "1e3", "0.0", "-0.0", "%.6f" % r.uniform(-3, 3)]))
        self.stack.append(t)

    def fits(self, op):
        s = self.stack
        if op in UNARY:
            if not s:
                return False
            if op == "not":
                return s[-1] in "ib"
            return s[-1] in NUMERIC
        if len(s) < 2:
            return False
        a, b = s[-2], s[-1]
        if op in ("idiv", "mod", "bitshift"):
            return a == "i" and b == "i"
        if op in ("eq", "ne"):
            return True
        if op in ("and", "or", "xor"):
            return a + b in ("ii", "bb")
        return a in NUMERIC and b in NUMERIC

    def result(self, op):
        s = self.stack
        if op in UNARY:
            t = s.pop()
            s.append("i" if op == "cvi" else "r" if op in ("sqrt", "sin", "cos", "ln", "log", "cvr") else t)
            return
        b, a = s.pop(), s.pop()
        if op in ("add", "sub", "mul"):
            s.append("i" if a == b == "i" else "r")
        elif op in ("div", "atan", "exp"):
            s.append("r")
        elif op in ("eq", "ne", "gt", "ge", "lt", "le"):
            s.append("b")
        else:
            s.append(a)

    def step(self, depth):
        r, s, out = self.r, self.stack, self.out
        kind = r.randrange(100)
        if kind < 16 or not s:
            self.literal()
        elif kind < 46:
            op = r.choice(BINARY + UNARY)
            if r.random() < 0.01 or self.fits(op):
                out.append(op)
                if self.fits(op):
                    self.result(op)
            else:
                self.literal(r.choice("ir"))
        elif kind < 54:
            out.append("dup")
            s.append(s[-1])
        elif kind < 58:
            out.append("pop")
            s.pop()
        elif kind < 64 and len(s) >= 2:
            out.append("exch")
            s[-1], s[-2] = s[-2], s[-1]
        elif kind < 68:
            n = r.randrange(0, min(len(s), 5) + 1)
            out.append("%d copy" % n)
            if n:
                s.extend(s[-n:])
        elif kind < 73:
            n = r.randrange(0, min(len(s), 6))
            out.append("%d index" % n)
            s.append(s[-1 - n])
        elif kind < 80:
            n = r.randrange(0, min(len(s), 6) + 1)
            j = r.choice([0, 1, -1, 2, -2, 3, 7, -7, 1000, -2147483648])
            out.append("%d %d roll" % (n, j))
            if n:
                k = j % n
                top = s[-n:]
                s[-n:] = top[n - k:] + top[:n - k]
        elif kind < 92 and depth < 4:
            self.block(depth)
        elif kind < 93:
            # Pila corta, índices fuera y conteos que no son constantes.
            out.append(r.choice(["300 copy", "-1 index", "-1 copy", "400 1 roll", "dup copy", "dup index",
                                 "dup dup roll", "1.5 copy", "true 1 roll", "255 index"]))
        else:
            self.out.append(hard_number(r))
            s.append("r")

    def condition(self):
        r = self.r
        if self.stack and self.stack[-1] in NUMERIC and r.random() < 0.8:
            self.out.append("dup %s %s" % (r.choice(["0", "0.5", "-1", "1"]), r.choice(["gt", "lt", "eq", "ge"])))
        else:
            self.out.append(r.choice(["true", "false", "0.5 0.25 gt"]))

    def arm(self, start, target, depth):
        self.stack = list(start)
        self.out.append("{")
        for _ in range(self.r.randrange(0, 6)):
            self.step(depth + 1)
        if self.r.random() > 0.04:
            while len(self.stack) > target:
                self.out.append("pop")
                self.stack.pop()
            while len(self.stack) < target:
                self.literal(self.r.choice("ir"))
        self.out.append("}")
        return self.stack

    def block(self, depth):
        self.condition()
        start = list(self.stack)
        target = len(start)
        if self.r.random() < 0.5:
            end = self.arm(start, target, depth)
            self.out.append("if")
        else:
            if self.r.random() < 0.3:
                target = max(0, target + self.r.choice([-1, 1]))
            self.arm(start, target, depth)
            end = self.arm(start, target, depth)
            self.out.append("ifelse")
        self.stack = list(end)

    def finish(self, outputs):
        if self.r.random() < 0.05:
            return
        while len(self.stack) < outputs:
            self.literal("r")
        while len(self.stack) > outputs + (self.r.random() < 0.1):
            self.out.append("pop")
            self.stack.pop()
        n = len(self.stack)
        if "b" in self.stack:
            for _ in range(n):
                if self.stack[-1] == "b":
                    self.out.append("{ 1 } { 0 } ifelse")
                    self.stack[-1] = "i"
                self.out.append("%d 1 roll" % n)
                self.stack = self.stack[-1:] + self.stack[:-1]

def typed_program(r, inputs, outputs, steps):
    p = Typed(r, ["r"] * inputs)
    for _ in range(steps):
        p.step(0)
    p.finish(outputs)
    return "{ " + " ".join(p.out) + " }"

def repeated_program(r, inputs, outputs, times):
    """Segmentos de primer nivel repetidos: comparten forma."""
    p = Typed(r, ["r"] * inputs + ["r"] * r.randrange(0, 3))
    chunks = []
    for _ in range(r.randrange(1, 4)):
        start = len(p.out)
        before = len(p.stack)
        for _ in range(r.randrange(0, 4)):
            p.step(1)
        while len(p.stack) > before:
            p.out.append("pop")
            p.stack.pop()
        while len(p.stack) < before:
            p.literal("r")
        p.block(1)
        chunks.append(" ".join(p.out[start:]))
    p.out = []
    p.finish(outputs)
    body = []
    for _ in range(times):
        body.append(r.choice(chunks) + r.choice([" ", " ", "\n", " % x {\n"]))
    return "{ " + "".join(body) + " ".join(p.out) + " }"

GARBAGE = ["{", "}", "{", "}", "if", "ifelse", "1", "2.5", "add", "dup", "pop", "exch", "true", "false", "gt", "%c{}\n",
           "%", "\n", "\r", "\t", "\0", "\f", "foo", "1.2.3", "-3", "}if", "{}", "--1", "1-", "+", ".", "1e", "e5",
           "1e+", "0x10", "8#17", "inf", "nan", "Add", "addx", "roll", "copy", "index", "(", ")", "[", "]", "<", ">",
           "/x", "\xff", "\xc3\xa9", "\x80"]

def garbage_program(r):
    s = "".join(r.choice(GARBAGE) + r.choice([" ", " ", " ", ""]) for _ in range(r.randrange(0, 30)))
    if r.random() < 0.8:
        s = "{ " + s + (" }" if r.random() < 0.8 else "")
    return s

def mutate_bytes(r, data):
    b = bytearray(data)
    for _ in range(r.choice([1, 1, 1, 2, 3, 8])):
        if not b:
            break
        kind = r.randrange(6)
        i = r.randrange(len(b))
        if kind == 0:
            del b[i:]
        elif kind == 1:
            b[i] = r.choice(b"{}% 0123456789.-+eiftrue") if r.random() < 0.8 else r.randrange(256)
        elif kind == 2:
            del b[i:i + r.randrange(1, 12)]
        elif kind == 3:
            b[i:i] = r.choice(GARBAGE).encode("latin-1") + b" "
        elif kind == 4:
            b[i:i] = b[i:i + r.randrange(1, 40)]
        else:
            del b[:i]
    return bytes(b)

def intervals(r, n, bad=0.06):
    out = []
    for _ in range(n):
        lo, hi = r.choice([(0.0, 1.0), (0.0, 1.0), (-1.0, 1.0), (-1000.0, 1000.0), (0.5, 0.5), (-0.0, 0.0),
                           (0.0, -0.0), (-1e308, 1e308), (0.0, 360.0), (-5.0, 3.0)])
        if r.random() < bad:
            lo, hi = r.choice(SPECIAL), r.choice(SPECIAL)
        out.append((lo, hi))
    return out

def arity(r):
    m = r.choice([1, 1, 1, 2, 2, 3, 4])
    n = r.choice([1, 1, 2, 3, 3, 4])
    if r.random() < 0.02:
        m = r.choice([0, 255, 256, 257, 33])
    if r.random() < 0.02:
        n = r.choice([0, 40, 257])
    return m, n

def stack_limit_program(r):
    n = r.choice([200, 253, 254, 255, 256, 257, 300])
    head = " ".join(str(i) for i in range(n))
    op = r.choice(["dup", "dup dup", "1 copy", "2 copy", "128 copy", "255 index", "256 index", "%d 1 roll" % n,
                   "256 -1 roll", "%d copy" % (256 - n if n < 256 else 0), "0 index", "add add", ""])
    tail = " ".join(["add"] * r.randrange(0, 5))
    if r.random() < 0.5:
        return "{ %s %s %s }" % (head, op, tail)
    return "{ %s dup 0 gt { %s } if %s }" % (head, op, tail)

def program_cases(r, scale):
    out = []

    def add(text, m, n, points=20, flags=None):
        if flags is None:
            flags = r.choice([0, 0, 0, 0, 1, 2]) if n == 1 else 0
        out.append(program_case(r, text.encode("latin-1"), intervals(r, m), intervals(r, n), points, flags))

    for _ in range(int(3500 * scale)):
        m, n = arity(r)
        add(typed_program(r, min(m, 8), min(n, 8), r.choice([1, 3, 6, 10, 20, 40])), m, n)
    for _ in range(int(150 * scale)):
        m, n = arity(r)
        add(repeated_program(r, min(m, 4), min(n, 4), r.choice([2, 5, 17, 40, 120])), m, n, 10)
    for k in range(int(6 * scale) or 1):
        add(repeated_program(r, 2, 3, [700, 3000, 12000][k % 3]), 2, 3, 4)
    for _ in range(int(80 * scale)):
        add(stack_limit_program(r), r.choice([1, 2, 5]), r.choice([1, 3, 200]), 3)
    # Una sola operación sobre las entradas: cada operador con todos los valores difíciles.
    for op in UNARY + ["dup", "pop 1"]:
        for prefix in ["", "cvi ", "0 gt "]:
            add("{ %s%s }" % (prefix, op), 1, 1, 60)
    for op in BINARY + ["exch"]:
        for prefix in ["", "cvi exch cvi exch ", "0 gt exch 0 gt exch ", "cvi ", "exch cvi exch "]:
            add("{ %s%s }" % (prefix, op), 2, 1, 80)
    for _ in range(int(500 * scale)):
        nums = [hard_number(r) for _ in range(r.randrange(1, 12))]
        add("{ %s }" % " ".join(nums), 1, r.randrange(1, len(nums) + 1), 2)
    for _ in range(int(1500 * scale)):
        add(garbage_program(r), 1, 1, 4)
    for _ in range(int(1200 * scale)):
        m, n = r.choice([1, 2]), r.choice([1, 2, 3])
        text = typed_program(r, m, n, r.choice([3, 8, 20]))
        add(mutate_bytes(r, text.encode("latin-1")).decode("latin-1"), m, n, 6)
    # Lectura sin llaves exteriores, que va por el lector general.
    for _ in range(int(150 * scale)):
        add(typed_program(r, 1, 1, 6)[1:-1], 1, 1, 6)
    return out

def real_value(r):
    return r.choice([0.0, 1.0, 0.5, -1.0, 2.0, r.uniform(-3, 3), r.random(), 1e300, -0.0, 100.0])

def exponential_cases(r, scale):
    out = []
    for _ in range(int(800 * scale)):
        k = r.choice([0, 1, 1, 3, 3, 4])
        c0 = [real_value(r) for _ in range(k)]
        c1 = [real_value(r) for _ in range(k if r.random() < 0.9 else k + 1)]
        if r.random() < 0.05 and c0:
            c0[0] = r.choice(SPECIAL)
        domain = intervals(r, 1, 0.15)[0]
        n = r.choice([0.0, 1.0, 2.0, 3.0, 0.5, -1.0, -2.0, 2.4, 1e300, -0.0, NAN, INF, r.uniform(-4, 4)])
        rng = None if r.random() < 0.5 else intervals(r, k if r.random() < 0.85 else k + 1, 0.05)
        out.append(exponential_case(r, list(domain), n, c0, c1, rng, r.choice([0, 0, 1, 2])))
    return out

def flat(pairs):
    return [x for p in pairs for x in p]

def build(r, objects, depth, m=None, n=None):
    """Añade a `objects` una función al azar y devuelve su índice (desde 0)."""
    index = len(objects)
    objects.append(None)
    kind = r.choice([0, 2, 2, 3, 4] if depth < 4 else [2])
    if kind == 3:
        m = 1
    m = m or r.choice([1, 1, 2, 3])
    n = n or r.choice([1, 1, 3, 4])
    domain = flat(intervals(r, m, 0.03))
    d = {"FunctionType": kind, "Domain": domain}
    stream = None
    if kind == 2:
        d["Domain"] = domain[:2]
        if r.random() < 0.8 or n != 1:
            d["C0"] = [real_value(r) for _ in range(n)]
            d["C1"] = [r.choice([real_value(r), 1]) for _ in range(n)]
        d["N"] = r.choice([1, 1.0, 2.0, 0.5, -1.0, 3])
        if r.random() < 0.3:
            d["Range"] = flat(intervals(r, n, 0.03))
    elif kind == 4:
        d["Range"] = flat(intervals(r, n, 0.03))
        stream = typed_program(r, m, n, r.choice([2, 6, 15])).encode()
    elif kind == 0:
        if r.random() < 0.03:
            m = r.choice([8, 9])
            d["Domain"] = [0, 1] * m
        if r.random() < 0.02:
            n = r.choice([32, 33])
        bits = r.choice([1, 2, 4, 8, 8, 8, 12, 16, 24, 32])
        size = [r.choice([1, 2, 3, 4, 5, 9, 17]) if m <= 3 else r.choice([1, 2]) for _ in range(m)]
        d["Range"] = flat(intervals(r, n, 0.03))
        d["BitsPerSample"] = bits
        d["Size"] = [s if r.random() < 0.9 else float(s) + 0.5 for s in size]
        if r.random() < 0.4:
            d["Encode"] = [r.choice([0, 1, s - 1, s, -1, 0.5, 100]) for s in size for _ in range(2)]
            # `/Encode` puede ir de mayor a menor: se deja sin ordenar a veces.
            if r.random() < 0.5:
                d["Encode"] = flat(tuple(sorted(d["Encode"][i:i + 2])) for i in range(0, 2 * m, 2))
        if r.random() < 0.4:
            d["Decode"] = flat(intervals(r, n, 0.03))
            if r.random() < 0.4:
                d["Decode"] = [x for i in range(0, len(d["Decode"]) - 1, 2) for x in d["Decode"][i:i + 2][::-1]]
        for key in ("Encode", "Decode"):
            v = d.get(key, [])
            REVERSED[key] += any(isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > b
                                 for a, b in zip(v[::2], v[1::2]))
        need = (math.prod(size) * n * bits + 7) // 8
        length = need + r.choice([0, 0, 0, 0, 1, 7, -1, -need])
        stream = r.randbytes(max(length, 0))
        if r.random() < 0.25:
            stream = zlib.compress(stream)
            d["Filter"] = Name("FlateDecode")
            if r.random() < 0.2:
                stream = stream[:r.randrange(len(stream) + 1)]
    else:
        d["Domain"] = domain[:2]
        k = r.choice([1, 2, 2, 3, 5])
        parts = []
        for _ in range(k):
            if parts and r.random() < 0.2:
                parts.append(r.choice(parts))
            else:
                parts.append(Ref(build(r, objects, depth + 1, 1, n if r.random() < 0.95 else None) + 1))
        if r.random() < 0.03:
            parts.append(Ref(index + 1))
        d["Functions"] = parts
        lo, hi = domain[0], domain[1]
        span = hi - lo if math.isfinite(hi - lo) else 1.0
        cuts = sorted(lo + span * r.random() for _ in range(k - 1))
        if r.random() < 0.1:
            cuts = cuts + [r.choice(SPECIAL[1:])] if r.random() < 0.5 else cuts[::-1]
        d["Bounds"] = [float(x) if math.isfinite(x) else 1.0 for x in cuts]
        d["Encode"] = [r.choice([0, 1, 1, 0.0, 1.0, -1.0, 2.0]) for _ in range(2 * k if r.random() < 0.97 else 2 * k - 2)]
        if r.random() < 0.3:
            d["Range"] = flat(intervals(r, n, 0.03))
    objects[index] = (d, stream)
    return index

# Cuántas muestreadas salen con algún par de mayor a menor.
REVERSED = {"Encode": 0, "Decode": 0}

def mutate_graph(r, objects):
    objects = copy.deepcopy(objects)
    for _ in range(r.choice([1, 1, 1, 2, 3])):
        i = 0 if r.random() < 0.6 else r.randrange(len(objects))
        value, stream = objects[i]
        if stream is not None and r.random() < 0.35:
            stream = mutate_bytes(r, stream)
            objects[i] = (value, stream)
            continue
        if not isinstance(value, (dict, list)) or not value:
            continue
        holder = value
        key = r.choice(list(holder) if isinstance(holder, dict) else range(len(holder)))
        while isinstance(holder[key], (dict, list)) and holder[key] and r.random() < 0.6:
            holder = holder[key]
            key = r.choice(list(holder) if isinstance(holder, dict) else range(len(holder)))
        junk = [None, True, 0, 1, -1, 2, 3, 4, 5, 8, 9, 33, 0.0, -0.0, 0.5, 1e300, 2.5, 1000000000, 4294967296,
                Name("x"), Hex("00"), [], [1], [1, 0], [0, 1], [0, 1, 0, 1], {}, Ref(99999), Ref(1),
                Ref(len(objects))]
        kind = r.randrange(6)
        if kind == 0:
            del holder[key]
        elif kind == 1 and isinstance(holder, list):
            holder.insert(key, copy.deepcopy(holder[key]))
        elif kind == 2 and isinstance(holder[key], (int, float)) and not isinstance(holder[key], (bool, Ref)):
            x = holder[key]
            holder[key] = r.choice([x + 1, x - 1, -x, x * 2, x + 0.5, float(x)])
        elif kind == 3:
            # El mismo valor, pero tras una referencia.
            objects.append((holder[key], None))
            holder[key] = Ref(len(objects))
        else:
            holder[key] = copy.deepcopy(r.choice(junk))
    return objects

def generated_graphs(r, scale):
    out = []
    for _ in range(int(2200 * scale)):
        objects = []
        build(r, objects, 0)
        out.append(graph_case(r, objects))
        for _ in range(2):
            out.append(graph_case(r, mutate_graph(r, objects), 8))
    # Los límites de las funciones a trozos: anidamiento y número de partes.
    for depth in [7, 8, 9, 10]:
        objects = [({"FunctionType": 3, "Domain": [0, 1], "Functions": [Ref(i + 2)], "Bounds": [], "Encode": [0, 1]},
                    None) for i in range(depth)]
        objects.append(({"FunctionType": 2, "Domain": [0, 1], "N": 1}, None))
        out.append(graph_case(r, objects))
    for k in [1022, 1023, 1024, 1025]:
        objects = [({"FunctionType": 3, "Domain": [0, 1], "Functions": [Ref(2)] * k,
                     "Bounds": [i / k for i in range(1, k)], "Encode": [0, 1] * k}, None),
                   ({"FunctionType": 2, "Domain": [0, 1], "N": 1}, None)]
        out.append(graph_case(r, objects, 40, 0))
    out.append(graph_case(r, [({"FunctionType": 3, "Domain": [0, 1], "Functions": [Ref(1)], "Bounds": [],
                                "Encode": [0, 1]}, None)]))
    for root in [1, None, Name("x"), [], {}, {"FunctionType": None}, {"FunctionType": 1}, {"FunctionType": 2.0},
                 {"FunctionType": 7, "Domain": [0, 1]}, {"FunctionType": Ref(2)}]:
        out.append(graph_case(r, [(root, None), (2, None)]))
    return out

def extracted(r, rust, folders, work, scale):
    path = os.path.join(work, "extraidas.bin")
    info = subprocess.run([rust, "function-extract", path] + folders, capture_output=True, check=True, timeout=600)
    pdfs, opened, _ = map(int, info.stdout.split())
    with open(path, "rb") as h:
        data = h.read()
    at = 0

    def take(n):
        nonlocal at
        at += n
        return data[at - n:at]

    def count():
        return struct.unpack("<I", take(4))[0]

    def pair_list():
        return [struct.unpack("<dd", take(16)) for _ in range(count())]

    graphs, programs = [], {}
    while at < len(data):
        objects = []
        for _ in range(count()):
            text = take(count())
            stream = take(count()) if take(1) == b"\x01" else None
            objects.append((parse(text), stream))
        if take(1) == b"\x01":
            text = take(count())
            domain, rng = pair_list(), pair_list()
            programs.setdefault((text, tuple(domain), tuple(rng)), None)
        graphs.append(objects)

    # Todos los distintos hasta un tope; de ahí en adelante, una muestra.
    kinds = collections.Counter(str(g[0][0].get("FunctionType")) for g in graphs)
    r.shuffle(graphs)
    chosen = graphs[:int(2600 * scale)]
    out = [graph_case(r, g, 16) for g in chosen]
    for g in chosen[:int(900 * scale)]:
        out.append(graph_case(r, mutate_graph(r, g), 8))
    by_size = sorted(programs, key=lambda p: -len(p[0]))
    picked = by_size[:int(12 * scale) or 1] + r.sample(by_size[12:], min(len(by_size[12:]), int(500 * scale)))
    for text, domain, rng in picked:
        big = len(text) > 20000
        out.append(program_case(r, text, list(domain), list(rng), 3 if big else 16))
        out.append(program_case(r, mutate_bytes(r, text), list(domain), list(rng), 3))
        out.append(program_case(r, text[:r.randrange(len(text) + 1)], list(domain), list(rng), 3))
    note = (f"{pdfs} PDF ({opened} abiertos), {len(graphs)} funciones distintas "
            f"({', '.join(f'{v} de tipo {k}' for k, v in sorted(kinds.items()))}), {len(programs)} programas, "
            f"el mayor de {len(by_size[0][0]) if by_size else 0} bytes")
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

    with tempfile.TemporaryDirectory(prefix="function") as t:
        groups = {
            "programas": program_cases(r, a.scale),
            "tipo2": exponential_cases(r, a.scale),
            "objetos": generated_graphs(r, a.scale),
        }
        note = "sin PDF"
        if a.pdf:
            groups["reales"], note = extracted(r, a.rust, a.pdf, t, a.scale)
        files = []
        for group, cases in groups.items():
            batch, size = [], 0
            for c in cases + [None]:
                if c is None or len(batch) >= 500 or size + len(c) > 2 << 20:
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
            out = []
            for binary in (a.blood, a.rust):
                try:
                    x = subprocess.run([binary, "function", job[1]], capture_output=True, timeout=600)
                    out.append((x.returncode, x.stdout, x.stderr))
                except subprocess.TimeoutExpired:
                    out.append(("plazo", b"", b""))
            return job, out

        split = re.compile(rb"^caso \d+\n", re.M)
        total = bad = errors = built = lines = panics = evals = bends = 0
        texts = set()
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for (group, path, batch), ((cb, ob, eb), (cr, orr, er)) in ex.map(run, files):
                total += len(batch)
                lines += orr.count(b"\n")
                panics += orr.count(b"PANIC\n")
                built += len(re.findall(rb"^in=", orr, re.M))
                evals += len(re.findall(rb"^(?:=|E .* =)", orr, re.M))
                bends += len(re.findall(rb"^bend \d", orr, re.M))
                found = re.findall(rb"^(?:corta |analisis )?E ([^\n=]*)", orr, re.M)
                errors += len(found)
                texts.update(re.sub(rb"\d+", b"#", x[:50]) for x in found)
                if ob == orr and cb == 0 and cr == 0:
                    continue
                x, y = split.split(ob)[1:], split.split(orr)[1:]
                wrong = [i for i in range(len(batch)) if i >= len(x) or i >= len(y) or x[i] != y[i]]
                bad += max(len(wrong), 1)
                print(f"DISTINTO {group} salida {cb}/{cr}: {len(wrong)} casos, primero {wrong[:5]}")
                # Con FUNCTION_DETALLE, la primera línea distinta de cada caso.
                for i in wrong if os.environ.get("FUNCTION_DETALLE") else []:
                    u, v = (x[i] if i < len(x) else b"").split(b"\n"), (y[i] if i < len(y) else b"").split(b"\n")
                    j = next((j for j in range(min(len(u), len(v))) if u[j] != v[j]), min(len(u), len(v)))
                    print("    CASO", (u[j:j + 1] or [b""])[0][:100], "|", (v[j:j + 1] or [b""])[0][:60])
                if wrong:
                    i = wrong[0]
                    saved = os.path.join(tempfile.gettempdir(), "function-distinto-%s" % group)
                    with open(saved, "wb") as h:
                        h.write(batch[i])
                    left = x[i].split(b"\n") if i < len(x) else []
                    right = y[i].split(b"\n") if i < len(y) else []
                    j = next((j for j in range(min(len(left), len(right))) if left[j] != right[j]),
                             min(len(left), len(right)))
                    print("  caso en", saved, "linea", j, "\n  blood", [v[:300] for v in left[j:j + 1]], eb[-600:],
                          "\n  rust ", [v[:300] for v in right[j:j + 1]], er[-600:])
        print("  " + note)
        print(f"  muestreadas con pares de mayor a menor: Encode {REVERSED['Encode']}, Decode {REVERSED['Decode']}")
        counts = ", ".join(f"{len(v)} {k}" for k, v in groups.items())
        print(f"{total} casos ({counts}), {built} funciones evaluadas, {evals} puntos, {bends} cotas, {errors} errores de "
              f"{len(texts)} textos, {lines} lineas, {panics} panicos en Rust, {bad} distintos, {time.time() - t0:.0f} s")
        raise SystemExit(bad != 0)

if __name__ == "__main__":
    main()
