"""Compara `comparar` (Blood) con `referencia` (Rust) byte a byte.

uso: python3 -I comparar.py BLOOD RUST CARPETA_DE_PDF... [--mb 4] [--jobs 3]
"""
import argparse, concurrent.futures as cf, os, random, subprocess, tempfile, time
p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="+")
p.add_argument("--mb", type=float, default=4); p.add_argument("--jobs", type=int, default=3)
a = p.parse_args()
t0 = time.time()
TROZOS = [b"(", b")", b"<", b">", b"<<", b">>", b"[", b"]", b"/", b"/A", b"/B#20c", b"/#", b"#4", b"%x\n", b"{", b"}", b" ", b"\r\n", b"\r", b"\0",
          b" obj", b" obj", b"1 0 R", b"4294967296 0 R", b"5 65536 R", b"5 -1 R", b"R", b"true", b"false", b"null", b"nullo", b"+", b"-", b".", b"+.", b"-0", b"-0.0", b"-.5",
          b"4.", b"--5", b"1.2.3", b"999999999999999999", b"9223372036854775807", b"-9223372036854775808", b"9223372036854775808", b"+12345678901234567890",
          b"9007199254740992.5", b"9007199254740993.", b"0.00000000000000000000001", b"0.0000000000000000000000001234", b"1" * 330 + b".", b"." + b"3" * 60,
          b"\\", b"\\n", b"\\(", b"\\8", b"\\7", b"\\101", b"\\777", b"\\\r\n", b"4a", b"4", b"g", b"\xc3\xa9", b"abc", b"[" * 257, b"<</A" * 257]

def sopa(r, n):
    out = []
    for _ in range(n):
        k = r.random()
        if k < .7: out.append(r.choice(TROZOS))
        elif k < .85: out.append(("%s%d.%0*d" % (r.choice(["", "-", "+"]), r.getrandbits(r.choice([4, 20, 52, 54, 60])), r.randint(1, 24), r.getrandbits(40))).encode())
        else: out.append(bytes(r.getrandbits(8) for _ in range(r.randint(1, 6))))
        if r.random() < .5: out.append(b" ")
    return b"".join(out)

def anchos(r):
    """Diccionarios de más de 32 claves, con repetidas, nulos y anidados: es donde entra el índice por claves."""
    out = []
    for _ in range(r.randint(3, 12)):
        n = r.choice([31, 32, 33, 34, 40, 64, 65, 100, 300, 1000, 3000])
        claves = [b"K%d" % i for i in range(n)] + [b"A" * r.randint(1, 9), b"", b"Root", b"Size", b"B#20c"]
        d = [b"1 0 obj\n<<"]
        for _ in range(r.randint(n, n * 2)):
            d += [b"/", r.choice(claves), b" ", r.choice([b"1 ", b"null ", b"2 0 R ", b"/X ", b"(v) ", b"[1 2] ", b"<</K1 3>> ", b"%d " % r.getrandbits(30)])]
        d.append(b">>\n")
        out.append(b"".join(d))
    return b"".join(out)

def muta(r, b):
    b = bytearray(b)
    for _ in range(max(4, len(b) // 400)):
        i = r.randrange(len(b)); k = r.random()
        if k < .4: b[i] = r.getrandbits(8)
        elif k < .8: b[i:i + 1] = r.choice(TROZOS[:-2])
        else: del b[i:i + r.randint(1, 9)]
    return bytes(b)

def run(args):
    b, r = (subprocess.run([x, *args], capture_output=True) for x in (a.blood, a.rust))
    return args, b.returncode, r.returncode, b.stdout == r.stdout, r.stdout.count(b"\n"), r.stdout.count(b"E error"), len(r.stdout)

with tempfile.TemporaryDirectory(prefix="comparar") as t:
    pdfs = sorted(os.path.join(d, f) for c in a.pdf for d, _, fs in os.walk(c) for f in fs if f.endswith(".pdf"))
    todos = len(pdfs); pdfs = [f for f in pdfs if os.path.getsize(f) <= a.mb * 1e6]
    jobs = [("geom", "200000"), ("cifras", "2000000")] + [("sintaxis", f) for f in pdfs]
    r = random.Random(1)
    for i in range(60):
        f = f"{t}/sopa{i}"; open(f, "wb").write(sopa(r, 6000)); jobs.append(("sintaxis", f))
    for i in range(40):
        f = f"{t}/ancho{i}"; open(f, "wb").write(anchos(r) if i < 30 else muta(r, anchos(r))); jobs.append(("sintaxis", f))
    small = [f for f in pdfs if 200 < os.path.getsize(f) < 200_000]
    for i, f in enumerate(r.sample(small, min(300, len(small)))):
        g = f"{t}/mutado{i}"; open(g, "wb").write(muta(r, open(f, "rb").read())); jobs.append(("sintaxis", g))
    for v in ("", "x", "1 obj", " obj"):
        g = f"{t}/corto{len(jobs)}"; open(g, "w").write(v); jobs.append(("sintaxis", g))
    bad = lines = errs = size = 0; por = {}
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for args, cb, cr, same, n, e, s in ex.map(run, jobs):
            lines += n; errs += e; size += s; por[args[0]] = por.get(args[0], 0) + n
            if not same or cb or cr: bad += 1; print("DISTINTO" if not same else "FALLO", cb, cr, *args)
print(f"{len(jobs)} casos ({len(pdfs)} de {todos} PDF), {lines} lineas {por}, {errs} errores iguales, {size/1e6:.0f} MB, {bad} distintos, {time.time()-t0:.0f} s")
raise SystemExit(bad != 0)
