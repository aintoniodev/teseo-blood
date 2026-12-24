"""Compara `comparar platform` (Blood) con `referencia platform` (Rust) y prueba el cortafuegos de traps.

uso: python3 -I comparar/platform.py BLOOD RUST [CARPETA_DE_PDF...] [--sin-trap] [--seed 1]

Archivos que abrir, leer y aconsejar (normales, vacíos, cortados, mutados, ausentes, ilegibles, directorios,
enlaces rotos…), el texto de cada error del sistema, las regiones paralelas con 1, 2 y 8 hilos, las reglas de
`TESEO_THREADS`, el recuento de núcleos con archivos de cgroup y de afinidad inventados, las cuentas del ajuste del
despertar y de las pausas con números dados, y un estrés con pausas de 1 a 16 hilos.

`--bench` mide en vez de comparar, en Blood y en Rust: una región vacía seguida y tras 5, 50 y 500 ms parado, y el giro
con el coste de despertar fijado en 3 ms (esta máquina despierta en microsegundos y sola no giraría). El cortafuegos se prueba en una biblioteca estática llamada desde C; necesita `blood` y `clang`.
"""
import argparse, os, random, shutil, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="*")
p.add_argument("--sin-trap", action="store_true"); p.add_argument("--seed", type=int, default=1)
p.add_argument("--bench", action="store_true")
p.add_argument("--solo-ajuste", action="store_true", help="sin los archivos ni el cortafuegos")
a = p.parse_args()
t0 = time.time()
R = random.Random(a.seed)
here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="platform")
files = os.path.join(tmp, "f")
os.mkdir(files)
locked = []


def path(name):
    return os.path.join(files, name).encode()


def write(name, data, mode=None):
    with open(path(name), "wb") as f:
        f.write(data)
    if mode is not None:
        os.chmod(path(name), mode)
        locked.append(path(name))
    return path(name)


def real_pdfs():
    found = sorted(os.path.join(d, f) for c in a.pdf for d, _, fs in os.walk(c) for f in fs if f.endswith(".pdf"))
    R.shuffle(found)
    out = []
    for name in found:
        if 2000 < os.path.getsize(name) < 4_000_000:
            with open(name, "rb") as f:
                out.append(f.read())
        if len(out) == 8:
            break
    return out, len(found)


def inputs():
    """(rutas legibles con su tamaño, rutas que dan error o casos raros)."""
    good, odd = [], []
    pdfs, total = real_pdfs()
    for i, data in enumerate(pdfs):
        good.append((write(f"real{i}.pdf", data), len(data)))
        cut = data[:R.randrange(len(data))]
        good.append((write(f"cortado{i}.pdf", cut), len(cut)))
        bad = bytearray(data)
        for _ in range(40):
            bad[R.randrange(len(bad))] = R.randrange(256)
        good.append((write(f"mutado{i}.pdf", bytes(bad)), len(bad)))
    for n in (0, 1, 7, 4095, 4096, 4097, 16383, 16384, 16385, 32768, 100_000, 1 << 20, 5_000_001):
        good.append((write(f"azar{n}", R.randbytes(n)), n))
    os.mkdir(path("carpeta"))
    os.mkdir(path("llena"))
    for i in range(200):
        write(f"llena/{i:04}", b"x")
    os.mkdir(path("cerrada"))
    write("cerrada/dentro", b"x")
    os.chmod(path("cerrada"), 0)
    locked.append(path("cerrada"))
    write("ilegible", b"secreto", mode=0)
    write("solo_escritura", b"secreto", mode=0o200)
    os.symlink(path("real0.pdf") if pdfs else path("azar4096"), path("enlace"))
    os.symlink(path("no-esta"), path("roto"))
    os.symlink(path("bucle2"), path("bucle1"))
    os.symlink(path("bucle1"), path("bucle2"))
    odd += [path(x) for x in ("no-esta", "no/esta", "carpeta", "llena", "cerrada", "cerrada/dentro", "ilegible",
                              "solo_escritura", "enlace", "roto", "bucle1", "azar0/x", "azar4096/", "n" * 300)]
    odd += [path("/".join(["d" * 200] * 8)), b"", b".", b"..", b"/", b"/dev/null", b"/dev/zero", b"a\0b",
            path("no-es-utf8-\xff\xfe".encode("latin-1").decode("latin-1")), files.encode() + b"/\xff\xfe"]
    return good, odd, total


def file_cases(good, odd):
    out = [b"errno\t%d" % n for n in list(range(0, 130)) + [200, 1000, 65535, 2147483647]]
    for f in odd:
        out += [b"open\t" + f, b"read\t" + f + b"\t0\t16", b"advise\t" + f + b"\t1\t0\t1", b"release\t" + f + b"\t0\t4096"]
    for f, n in good:
        out.append(b"open\t" + f)
        points = [0, 1, n // 2, max(n - 1, 0), n, n + 1, 4096, 16384, R.randrange(n + 1), 1 << 40, (1 << 63) + 5]
        for _ in range(8):
            out.append(b"read\t%s\t%d\t%d" % (f, R.choice(points), R.choice([0, 1, 100, 4096, 70_000])))
        for _ in range(10):
            x, y = R.choice(points), R.choice(points)
            if R.random() < 0.7:
                x, y = min(x, y), max(x, y)
            out.append(b"advise\t%s\t%d\t%d\t%d" % (f, R.randrange(4), x, y))
        for _ in range(4):
            # Desde más allá de 2^63 el `next_multiple_of` de Rust da la vuelta: no se compara.
            x, y = R.choice(points[:-1]), R.choice(points)
            out.append(b"release\t%s\t%d\t%d" % (f, x, y))
        out.append(b"release\t%s\t0\t%d" % (f, n))
        if n < 200_000:
            for _ in range(3):
                x, y = R.choice(points), R.choice(points)
                out.append(b"vec\t%s\t%d\t%d\t%d\t%d" % (f, R.choice(points), R.choice([0, 5, 5000]), min(x, y), max(x, y) if R.random() < 0.8 else min(x, y) // 2))
    return out


def parallel_cases():
    out = [b"map\t%d" % n for n in (0, 1, 2, 3, 7, 8, 9, 31, 32, 33, 100, 1000, 4097, 20_000)]
    for n in (0, 1, 2, 5, 37, 1000, 1001, 4096):
        for size in (1, 3, 37, 1000, 5000):
            out.append(b"chunks\t%d\t%d" % (n, size))
    out += [b"nested\t%d\t%d" % (x, y) for x in (0, 1, 2, 9, 64) for y in (0, 1, 3, 16)]
    out += [b"nested\t200\t50", b"map\t200000", b"chunks\t300000\t7"]
    return out


def hexa(b):
    return b.hex().encode()


def cpus_case(files, affinity=b"x", online=8):
    out = [b"cpus", affinity, str(online).encode()]
    for path_, kind, data in files:
        out += [hexa(path_), str(kind).encode(), hexa(data)]
    return b"\t".join(out)


def cpus_cases():
    """Jerarquías de cgroup v1 y v2 inventadas, con todo lo raro que `available_parallelism` mira."""
    pick = R.choice
    numbers = [b"0", b"1", b"50000", b"100000", b"200000", b"250000", b"399999", b"800000", b"+300000", b"-1", b"max", b"",
               b" 200000 ", b"2e5", b"0x10", b"18446744073709551615", b"18446744073709551616", "\u0661".encode()]
    good = [b"100000", b"200000", b"250000", b"800000", b"+300000", b"1600000"]
    periods = [b"100000"] * 6 + [b"50000", b"0", b"1", b"", b"max", b"+100000"]
    groups = [b"/", b"/a", b"/a/b", b"/a/b/c", b"//sys/fs/cgroup/a", b"//etc", b"//", b"/a/../b", b"/./a/.", b"/a//b/", b"xa/b",
              b"/kubepods/pod:1", b"/\xff", b"./a"]

    def cpu_max():
        r = R.random()
        if r < 0.75:
            return pick(numbers + good * 4) + b" " + pick(periods) + pick([b"", b"\n", b"\r\n", b"\nbasura 1\n", b" extra\n"])
        return pick([b"", b"\n", b"100000\n", b"100000\r", b"100000  100000", b"\t100000 100000", b"200000 100000\xff", b"max 100000\n",
                     b"300000 100000\r", b" 100000 100000", b"a b"])

    def cfs(values):
        return pick([b"", b" ", b"\n", "\u00a0".encode(), b"\t"]) + pick(values + (good * 4 if values is numbers else [])) + pick([b"", b"\n", b" \r\n", "\u3000".encode()])

    def cgroup_line():
        controllers = pick([b"", b"", b"cpu", b"cpu,cpuacct", b"cpuacct,cpu", b"cpuset", b"memory", b"name=systemd", b"\xffcpu", b"cpu,"])
        line = pick([b"0", b"1", b"12", b""]) + b":" + controllers
        r = R.random()
        if r < 0.9:
            line += b":" + pick(groups)
        elif r < 0.95:
            line = pick([b"", b"sin dos puntos", b"0"])
        return line

    def join(*parts):
        return b"/".join(x.strip(b"/") if i else x.rstrip(b"/") for i, x in enumerate(parts) if x.strip(b"/") or i == 0)

    def ancestors(base, group):
        parts = [x for x in group.split(b"/") if x not in (b"", b".")]
        return [join(base, *parts[:k]) for k in range(len(parts) + 1)]

    def mount_line(sub_, point):
        head = [b"36", b"35", b"0:30", sub_, point]
        opts = pick([b"rw,cpu,cpuacct", b"rw,cpu", b"cpu", b"rw,cpuset", b"rw,memory", b"rw,cpuacct"])
        mid = pick([[b"rw,relatime", b"-"], [b"rw", b"shared:1", b"-"], [b"rw"], [], [b"-"]])
        kind = pick([b"cgroup"] * 5 + [b"cgroup2", b"ext4"])
        line = b" ".join(head + mid + [kind, b"cgroup", opts])
        if R.random() < 0.08:
            line = b" ".join(line.split(b" ")[: R.randrange(8)])
        if R.random() < 0.08:
            line = line.replace(b" ", b"  ", 1)
        return pick([b""] * 6 + [b"  ", "\u2003".encode()]) + line + pick([b""] * 6 + [b" ", b"\r"])

    out = []
    for _ in range(3000):
        lines = [cgroup_line() for _ in range(pick([0, 1, 1, 1, 2, 2, 3, 5]))]
        if R.random() < 0.5:
            # Media jerarquía bien formada, para llegar a los archivos de dentro.
            lines = [b"0::" + pick(groups) if R.random() < 0.5 else b"4:cpu,cpuacct:" + pick(groups)]
        # La ruta vacía tras el segundo `:` es un pánico en Rust: se prueba aparte.
        lines = [x for x in lines if not (x.count(b":") >= 2 and x.split(b":", 2)[2] == b"")]
        files = []
        if R.random() < 0.95:
            files.append((b"/proc/self/cgroup", pick([0] * 30 + [1, 2]), b"\n".join(lines) + pick([b"\n", b"\n", b""])))
        seen = [x.split(b":", 2)[2][1:] for x in lines if x.count(b":") >= 2] or [b"a"]
        group = pick(seen)
        if R.random() < 0.9:
            top = group if group.startswith(b"/") else b"/sys/fs/cgroup/" + group
            if R.random() < 0.92:
                files.append((join(top, b"cgroup.controllers"), pick([0, 0, 0, 1, 2]), b"cpu\n"))
            for level in ancestors(b"/sys/fs/cgroup", group) + ancestors(b"/sys/fs", b"")[:1]:
                if R.random() < 0.7:
                    files.append((level + b"/cpu.max", pick([0] * 20 + [1, 2]), cpu_max()))
        mounts = [b"/sys/fs/cgroup/cpu", b"/sys/fs/cgroup/cpu,cpuacct"]
        custom = pick([b"/mnt/cg", b"/c", b"/", b"rel/cg", b"/sys/fs/cgroup/otro"])
        sub_ = pick([b"/", b"/", b"/a", b"/a/b", b"/kubepods", b"/z", b"a", b"//a/", b"/a/b/c/d"])
        if R.random() < 0.6:
            text = b"\n".join([mount_line(pick([b"/", sub_]), pick([custom, b"/otra"])) for _ in range(pick([1, 1, 2, 4]))] + [b""] * pick([0, 1, 2]))
            if R.random() < 0.05:
                text = b"\xff " + text
            files.append((b"/proc/self/mountinfo", pick([0] * 20 + [1, 2]), text))
            mounts.append(custom)
        for mount in mounts:
            if R.random() < 0.45:
                base = mount.rstrip(b"/") or b""
                trimmed = group
                if mount == custom and sub_.startswith(b"/") and group.startswith(sub_.strip(b"/")):
                    trimmed = group[len(sub_.strip(b"/")):].lstrip(b"/") if R.random() < 0.8 else group
                for level in ancestors(base or b"/", trimmed):
                    level = level.rstrip(b"/")
                    if R.random() < 0.75:
                        files.append((level + b"/cpu.cfs_quota_us", pick([0] * 20 + [1, 2]), cfs(numbers)))
                    if R.random() < 0.85:
                        files.append((level + b"/cpu.cfs_period_us", pick([0] * 20 + [2]), cfs(periods)))
        R.shuffle(files)
        affinity = pick([b"x", b"0", b"1", b"2", b"4", b"10", b"64", b"1024"])
        out.append(cpus_case(files, affinity, pick([-1, 0, 1, 2, 8, 10, 256])))
    return out


def tune_cases():
    """Sucesiones de cuentas del ajuste, con los números junto a cada umbral."""
    edges = [0, 1, 999, 1000, 399_999, 400_000, 400_001, 7_000, 3_000_000, 9_999_999, 10_000_000, 10_000_001, 19_999_999,
             20_000_000, 20_000_001, 199_999_999, 200_000_000, 200_000_001, 10**15]

    def ns():
        return R.choice(edges) if R.random() < 0.7 else R.randrange(50_000_000)

    out = []
    for _ in range(2500):
        now = R.choice([0, 0, 5, 1_000_000, 10**12])
        ops = []
        for _ in range(R.randrange(1, 40)):
            now += R.choice([0, 1, 100, 9_999_999, 10_000_000, 10_000_001, 199_999_999, 200_000_000, R.randrange(30_000_000)])
            kind = R.choice("lllcpppbbrss")
            if kind in "lc":
                ops.append(f"{kind},{ns()}")
            elif kind in "pbr":
                ops.append(f"{kind},{max(0, now + R.choice([0, 0, -1, 1, -5_000_000]))}")
            else:
                start = max(0, now - ns() % 10**9)
                ops.append(f"s,{start},{now},{ns()},{R.randrange(2)}")
        out.append("\t".join(["tune"] + ops).encode())
    out += [("\t".join(["median"] + [str(ns()) for _ in range(n)])).encode() for n in range(10) for _ in range(30)]
    return out


def pause_cases():
    seeds = [0, 1, 2, 7, 2**32, 2**63, 2**64 - 1] + [R.randrange(2**64) for _ in range(60)]
    return [b"pause\t%d\t%d\t%d" % (s, R.choice([0, 1, 2, 15, 1000]), R.randrange(1, 600)) for s in seeds]


def stress_cases():
    """Miles de regiones pequeñas con 1 a 16 hilos; el coste fijado hace que giren (o no)."""
    return [b"stress\t%d\t%d\t%d\t%d" % (w, 300, R.randrange(1, 1000), c)
            for w in range(1, 17) for c in (R.choice([0, 450_000]), 3_000_000)]


def run(exe, cases, env):
    name = os.path.join(tmp, "casos")
    with open(name, "wb") as f:
        f.write(b"".join(c + b"\n" for c in cases))
    full = {k: v for k, v in os.environ.items() if k != "TESEO_THREADS"}
    full.update(env)
    try:
        r = subprocess.run([exe, "platform", name], capture_output=True, env=full, timeout=120, cwd=files)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as e:
        return "colgado", e.stdout or b"", e.stderr or b""


count = diffs = errors = 0


def panic_parity():
    """Con la ruta del grupo vacía, `available_parallelism` de Rust entra en pánico: Blood acaba en un trap."""
    case = cpus_case([(b"/proc/self/cgroup", 0, b"0::\n")])
    cb, _, _ = run(a.blood, [case], {})
    cr, _, _ = run(a.rust, [case], {})
    print(f"ruta de grupo vacía: Blood sale con {cb}, Rust con {cr}", flush=True)
    return 0 if cb == 101 and cr == 101 else 1


def bench():
    """Mediana de las medianas de varias tandas alternas: ns de una región vacía tras estar parado."""
    cores = os.cpu_count()
    print(f"{cores} núcleos, carga {' '.join(f'{x:.0f}' for x in os.getloadavg())}: máquina cargada, los tiempos son orientativos")
    print("reparto  hilos  parado   |  Blood p50 /   p90  |   Rust p50 /   p90   (µs)  | despertar medido B/R (µs)")
    for mode in (b"todos", b"reparte"):
        for width in (4, 10):
            for gap, reps, rounds in ((0, 2000, 5), (5_000, 100, 5), (50_000, 30, 5), (500_000, 8, 3)):
                got = {a.blood: [], a.rust: []}
                for _ in range(rounds):
                    for exe in (a.blood, a.rust):
                        case = b"bench\t%s\t%d\t%d\t%d" % (mode, width, gap, reps)
                        code, out, err = run(exe, [case], {"TESEO_THREADS": str(width)})
                        if code != 0:
                            raise SystemExit(f"{exe} salió con {code}: {err[-300:]!r}")
                        got[exe].append([int(x) for x in out.split()[2:]])
                def mid(exe, k):
                    v = sorted(x[k] for x in got[exe])
                    return v[len(v) // 2]
                print(f"{mode.decode():8} {width:5}  {gap // 1000:4} ms  | {mid(a.blood, 0) / 1000:9.1f} / {mid(a.blood, 1) / 1000:7.1f} | "
                      f"{mid(a.rust, 0) / 1000:9.1f} / {mid(a.rust, 1) / 1000:7.1f}        | {mid(a.blood, 2)} / {mid(a.rust, 2)}", flush=True)


def bench_spin():
    """El giro antes de dormir: el coste fijado (0 o 3 ms), cada medida en su proceso y alternando Blood y Rust."""
    configs = [(c, g, 0) for g in (0, 1_000, 4_000, 20_000) for c in (0, 3_000_000)] + [(c, 20_000, 1) for c in (0, 3_000_000)]
    got = {(exe, k): [] for exe in (a.blood, a.rust) for k in configs}
    for _ in range(5):
        for k in configs:
            for exe in (a.blood, a.rust):
                code, out, err = run(exe, [b"spin\t%d\t%d\t%d" % k], {})
                if code != 0:
                    raise SystemExit(f"{exe} salió con {code}: {err[-300:]!r}")
                w = out.split()
                got[exe, k].append((int(w[3]), int(w[5]), int(w[7])))

    def mid(exe, k, i):
        v = sorted(x[i] for x in got[exe, k])
        return v[len(v) // 2]

    print(f"giro, 4 hilos, carga {os.getloadavg()[0]:.0f} (µs)")
    print("coste  parado  rouse | Blood p50 /    p90 /    cpu |  Rust p50 /    p90 /    cpu")
    for k in configs:
        cells = [f"{mid(exe, k, 0):6} / {mid(exe, k, 1):6} / {mid(exe, k, 2):6}" for exe in (a.blood, a.rust)]
        print(f"{k[0] // 1_000_000:2} ms {k[1] // 1000:4} ms  {'sí' if k[2] else 'no':5} | {cells[0]} | {cells[1]}", flush=True)


def compare(label, cases, env):
    global count, diffs, errors
    cb, ob, eb = run(a.blood, cases, env)
    cr, orr, er = run(a.rust, cases, env)
    lb, lr = ob.split(b"\n"), orr.split(b"\n")
    bad = [i for i in range(max(len(lb), len(lr))) if (lb[i:i + 1] or [None]) != (lr[i:i + 1] or [None])]
    count += len(cases)
    errors += sum(1 for x in lr if b" E " in x)
    if cb != 0 or cr != 0 or len(lr) - 1 != len(cases):
        diffs += 1
        print(f"FALLO {label}: salida {cb} (Blood) {cr} (Rust), {len(lr) - 1} de {len(cases)} líneas\n  {eb[-400:]!r}\n  {er[-400:]!r}")
    diffs += len(bad)
    for i in bad[:5]:
        print(f"DISTINTO {label} {cases[i] if i < len(cases) else None!r}\n  Blood {(lb[i:i + 1] or [None])[0]!r}\n  Rust  {(lr[i:i + 1] or [None])[0]!r}")
    return orr


def trap_test():
    """El cortafuegos: tres de cada ocho páginas acaban en un trap y el resto sale bien."""
    top = os.path.dirname(here)
    lib, exe = os.path.join(tmp, "libtrap.a"), os.path.join(tmp, "trap")
    env = dict(os.environ, BLOOD_JOBS="2", PATH=os.path.expanduser("~/.blood/bin") + ":" + os.environ["PATH"])
    for cmd in (["blood", "build", "trap", "--emit", "staticlib", "-o", lib], ["clang", "-O2", os.path.join(top, "trap/host.c"), lib, "-o", exe]):
        r = subprocess.run(cmd, cwd=top, env=env, capture_output=True)
        if r.returncode:
            print(f"FALLO trap: {cmd[0]} salió con {r.returncode}\n{r.stdout[-2000:]!r}\n{r.stderr[-2000:]!r}")
            return 1
    bad = 0
    for width in (1, 2, 8):
        r = subprocess.run([exe, str(width), "100"], capture_output=True, timeout=90)
        want = b"paginas 800 fallidas 300 mascara 104 codigo 0\n"
        if r.returncode or r.stdout != want:
            print(f"FALLO trap con {width} hilos: salida {r.returncode} {r.stdout!r} {r.stderr[-400:]!r}")
            bad += 1
    print(f"cortafuegos: 3 anchos, 2400 páginas, {bad} fallos")
    return bad


try:
    if a.bench:
        bench()
        bench_spin()
        raise SystemExit(0)
    if not a.solo_ajuste:
        good, odd, total = inputs()
        cases = file_cases(good, odd)
        compare("archivos", cases, {})
        print(f"archivos: {len(cases)} casos sobre {len(good)} legibles y {len(odd)} raros ({total} PDF vistos)", flush=True)
        par = parallel_cases()
        outs = {w: compare(f"paralelo {w} hilos", par, {"TESEO_THREADS": w} if w else {}) for w in ("1", "2", "8", "")}
        if len(set(outs.values())) != 1:
            print("FALLO: la salida paralela cambia con el número de hilos")
            diffs += 1
        print(f"paralelo: {len(par)} casos con 1, 2, 8 hilos y los de la máquina", flush=True)
        values = ["1", "3", " 3 ", "+4", "0", "", " ", "-1", "+", "abc", "1_0", "3 4", "007", "\t5\n", "\u00a05\u3000", "\u20285",
                  "\u200b5", "\u00855", "18446744073709551616", "99999999999999999999", "0x10", "2.0", b"\xff3", "١"]
        for v in values:
            compare(f"TESEO_THREADS={v!r}", [b"probe", b"map\t100"], {"TESEO_THREADS": v})
        compare("sin TESEO_THREADS", [b"probe"], {})
        print(f"hilos: {len(values) + 1} valores de TESEO_THREADS", flush=True)
    cpus = cpus_cases()
    got = compare("núcleos", cpus, {})
    limited = sum(1 for x in got.split(b"\n") if x and x.split()[2] != b"18446744073709551615")
    print(f"núcleos: {len(cpus)} jerarquías de cgroup, {limited} con cuota", flush=True)
    diffs += panic_parity()
    tune = tune_cases()
    compare("ajuste", tune, {})
    pauses = pause_cases()
    compare("pausas", pauses, {})
    print(f"ajuste: {len(tune)} sucesiones de cuentas; pausas: {len(pauses)} semillas", flush=True)
    stress = stress_cases()
    compare("estrés", stress, {})
    print(f"estrés: {len(stress)} pools de 1 a 16 hilos, unas {len(stress) * 900} regiones con pausas", flush=True)
    if not a.sin_trap and not a.solo_ajuste:
        diffs += trap_test()
finally:
    for x in locked:
        os.chmod(x, 0o700)
    shutil.rmtree(tmp)

print(f"{count} casos, {errors} líneas con error, {diffs} diferencias, {time.time() - t0:.0f} s")
raise SystemExit(diffs != 0)
