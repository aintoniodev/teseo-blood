"""Abre y dibuja PDF enteros en modo exacto y compara los píxeles: `comparar dibujo` (Blood) contra `referencia-interp` (Rust).

uso: python3 -I dibujo.py BLOOD RUST_INTERP CARPETA_O_PDF... [--n 300] [--semilla 1] [--lados 24,61,120] [--jobs 3] [--ver DIR]

De cada PDF elegido toma la primera página y otra al azar, con un lado, unas muestras y una semilla al azar. Los que
tardan más de `--tope` segundos en Rust se cuentan aparte y no se comparan. `--ver` guarda los PPM de Blood y de Rust.
"""
import argparse, concurrent.futures as cf, os, random, subprocess, sys, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="+")
p.add_argument("--n", type=int, default=300); p.add_argument("--semilla", type=int, default=1)
p.add_argument("--lados", default="24,61,120"); p.add_argument("--jobs", type=int, default=3)
p.add_argument("--tope", type=float, default=20); p.add_argument("--ver"); p.add_argument("--muestras", default="1,2,3")
a = p.parse_args()
t0 = time.time()
rnd = random.Random(a.semilla)
SLOW = {"diccionario_ancho.pdf"}
files = []
for x in a.pdf:
    here = [os.path.join(d, f) for d, _, fs in os.walk(x, followlinks=True) for f in fs] if os.path.isdir(x) else [x]
    files += sorted(f for f in here if f.endswith(".pdf") and os.path.basename(f) not in SLOW)
if len(files) > a.n: files = rnd.sample(files, a.n)

def run(cmd, limit, env=None):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=limit, env=dict(os.environ, **(env or {})))
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired:
        return "tope", b""

def one(job):
    k, path, side, samples, seed, pages, threads = job
    with tempfile.TemporaryDirectory() as tmp:
        got = []
        for who, cmd in (("rust", [a.rust]), ("blood", [a.blood, "dibujo"])):
            folder = ""
            if a.ver:
                folder = os.path.join(os.path.abspath(a.ver), who, "%03d" % k); os.makedirs(folder, exist_ok=True)
            cases = os.path.join(tmp, who)
            open(cases, "w").write("%s\t%d\t%d\t%d\t%s\t%s\n" % (path, side, samples, seed, pages, folder))
            full = [a.rust, cases, "dibujo"] if who == "rust" else [a.blood, "dibujo", cases]
            got.append(run(full, a.tope if who == "rust" else a.tope * 6, {"TESEO_THREADS": threads}))
    return job, got

jobs = []
for k, f in enumerate(files):
    pages = "1" if rnd.random() < .5 else "1 %d" % rnd.randint(2, 40)
    jobs.append((k, f, int(rnd.choice(a.lados.split(","))), int(rnd.choice(a.muestras.split(","))), rnd.choice([0, 7, 123456]), pages, rnd.choice(["1", "4"])))

drawn = errors = panics = slow = bad = 0
with cf.ThreadPoolExecutor(a.jobs) as pool:
    for job, (r, b) in pool.map(one, jobs):
        if r[0] == "tope": slow += 1; continue
        lines = r[1].splitlines()
        # Donde Rust aborta no hay con qué comparar.
        if any(l.endswith(b"PANIC") for l in lines): panics += 1; continue
        drawn += sum(l.startswith(b"p ") and b" E " not in l for l in lines); errors += sum(b" E " in l for l in lines)
        if r != b:
            bad += 1
            print("DISTINTO", *job[1:])
            if bad <= 8:
                print("  rust ", r[0], r[1][:300]); print("  blood", b[0], b[1][:300], flush=True)
print("%d PDF, %d páginas dibujadas, %d errores iguales o comparados, %d en que Rust aborta, %d que en Rust pasan de %g s, %d distintos, %.0f s"
      % (len(jobs), drawn, errors, panics, slow, a.tope, bad, time.time() - t0))
sys.exit(1 if bad or not drawn else 0)
