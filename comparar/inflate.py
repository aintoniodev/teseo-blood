"""Compara `comparar inflate` (Blood) con `referencia inflate` (Rust): cada flujo pasa por todas las entradas del
inflado en paralelo con 1, 2, 3 y 8 hilos.

Si un flujo falla, lo que dice Rust puede depender de qué hilo llega antes. Por eso Rust repite y escribe todo lo que le
sale; Blood tiene que dar siempre lo mismo, y ha de ser una de esas respuestas. Si no está entre ellas, se repite ese
caso muchas más veces en Rust antes de darlo por distinto.

Al final compila `trap` como biblioteca y comprueba que un trap en un hilo, en quien recibe o en quien lee no deja a nadie
esperando (`--only traps`, solo eso).

uso: python3 -I comparar/inflate.py BLOOD RUST CARPETA_DE_PDF... [--jobs 2] [--seed 1] [--scale 0.15] [--only GRUPO]
"""
import argparse, concurrent.futures as cf, os, random, struct, subprocess, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="*")
p.add_argument("--jobs", type=int, default=2); p.add_argument("--seed", type=int, default=1)
p.add_argument("--scale", type=float, default=0.15); p.add_argument("--keep")
p.add_argument("--only"); p.add_argument("--insist", type=int, default=400)
a = p.parse_args()
t0 = time.time()
WORDS = [b"q", b"Q", b"cm", b"re", b"f", b" 0 0 1 ", b"123.45 ", b"<</Type/Page>>", b"endobj\n", b"BT /F1 12 Tf (hola) Tj ET\n"]


def n_(x):
    return max(1, int(x * a.scale))


def data(r, size, kind=None):
    kind = r.randrange(7) if kind is None else kind
    if kind == 0:  # ruido: bloques guardados
        return r.randbytes(size)
    if kind == 1:  # texto de una página
        return b"".join(r.choices(WORDS, k=size // 5 + 1))[:size]
    if kind == 2:  # rachas: mucha expansión, trozos que paran por el tope
        out = bytearray()
        while len(out) < size:
            out += bytes([r.randrange(256)]) * r.choice([1, 3, 17, 300, 5000, 60000])
        return bytes(out[:size])
    if kind == 3:  # copias lejanas de una base: las marcas no se acaban nunca
        base = r.randbytes(r.choice([5000, 20000, 32000]))
        out = bytearray(base)
        while len(out) < size:
            i = r.randrange(len(base))
            out += base[i:i + r.randint(3, 400)]
        return bytes(out[:size])
    if kind == 4:  # flujos dentro de bloques guardados: comienzos de bloque falsos
        out = bytearray()
        while len(out) < size:
            out += zlib.compress(b"".join(r.choices(WORDS, k=r.randrange(50, 3000))), 9)[2:-4]
        return bytes(out[:size])
    if kind == 5:  # residuo de predictor
        return bytes(r.choices([0, 1, 255, 2, 254, 3, 253, 9], [40, 15, 15, 8, 8, 4, 4, 1], k=size))
    out = bytearray()
    while len(out) < size:
        out += data(r, r.randrange(1, 30000), r.randrange(6))
    return bytes(out[:size])


def deflate(r, raw, dictionary=None):
    level = r.choice([0, 1, 3, 6, 6, 9])
    strategy = r.choice([zlib.Z_DEFAULT_STRATEGY] * 3 + [zlib.Z_FILTERED, zlib.Z_HUFFMAN_ONLY, zlib.Z_RLE, zlib.Z_FIXED])
    args = (level, zlib.DEFLATED, -15, r.choice([1, 8, 9]), strategy)
    c = zlib.compressobj(*args) if dictionary is None else zlib.compressobj(*args, dictionary)
    out, at = [], 0
    if r.random() < 0.35 and raw:
        while at < len(raw):
            step = r.randrange(1, max(2, len(raw) // r.choice([2, 5, 30])))
            out += [c.compress(raw[at:at + step]), c.flush(r.choice([zlib.Z_SYNC_FLUSH, zlib.Z_FULL_FLUSH, zlib.Z_PARTIAL_FLUSH, zlib.Z_BLOCK]))]
            at += step
    else:
        out.append(c.compress(raw))
    out.append(c.flush())
    return b"\x78\x9c" + b"".join(out) + struct.pack(">I", zlib.adler32(raw))


def mutate(r, stream):
    s = bytearray(stream)
    for _ in range(r.choice([1, 1, 1, 2, 4])):
        if not s:
            break
        i = r.randrange(len(s))
        k = r.random()
        if k < 0.5:
            s[i] ^= 1 << r.randrange(8)
        elif k < 0.65:
            del s[i:i + r.randint(1, 5)]
        elif k < 0.75:
            s[i:i] = r.randbytes(r.randint(1, 5))
        elif k < 0.85:
            s[i:i + r.randint(1, 600)] = bytes([r.choice([0, 255])]) * r.randint(1, 600)
        else:
            s[-r.randint(1, min(len(s), 4))] ^= 1 << r.randrange(8)
    return bytes(s)


def far(r):
    """Copias que empiezan antes del flujo: el fallo sale al entregar, no al decodificar. A veces hay otro más adelante."""
    words = r.randbytes(r.choice([300, 9000, 32000]))
    raw = b"".join(words[(i := r.randrange(len(words))):i + 40] if r.random() < 0.02 else r.choice(WORDS) for _ in range(r.randrange(2000, 40000)))
    s = deflate(r, raw, words)
    return mutate(r, s) if r.random() < 0.6 else s


def cut(r, s):
    k = r.random()
    return s[:max(0, len(s) - r.randrange(1, 9))] if k < 0.4 else s[:r.randrange(len(s) + 1)] if k < 0.9 else s + r.randbytes(r.randrange(1, 9))


def image(r, big):
    """Un flujo de filas con predictor y sus parámetros. `big`: pasa del megabyte, así que se reparte entre hilos."""
    kind, colors, bits = r.choice([2, 10, 12, 15, 15, 15]), r.choice([1, 1, 2, 3, 3, 4, 5]), r.choice([1, 2, 4, 8, 8, 8, 16])
    columns = r.choice([1, r.randrange(1, 40), r.randrange(40, 3000), r.randrange(3000, 30000)] + ([5_000_000 // colors] if big and bits == 8 else []))
    row = (columns * colors * bits + 7) // 8
    size = r.randrange(1_200_000, 13_000_000) if big else r.randrange(1, 90_000)
    rows = min(size // row + 1, 60_000 if big else 4000)
    if big and rows * row < 1_200_000:
        return image(r, big)
    noise = r.randbytes(200_000)
    plain = r.choice([noise, bytes(r.choices([0, 1, 255, 2], k=50_000))])
    plain = plain * ((row * 2 + 1) // len(plain) + 2)
    # Todas las filas con el mismo filtro, mezclados, o tramos largos que miran a la de arriba.
    mode, out = r.randrange(4), []
    tags = [r.randrange(5)] if mode == 0 else [0, 1, 2, 3, 4] if mode == 1 else [2, 3, 4]
    for y in range(rows):
        i = r.randrange(len(plain) - row)
        tag = r.randrange(2) if mode == 3 and y % 1500 == 7 else r.choice(tags)
        if r.random() < 0.00002:
            tag = r.randrange(5, 256)
        out.append((bytes([tag]) if kind > 2 else b"") + plain[i:i + row])
    raw = b"".join(out)
    whole = rows * row
    expected = r.choice([whole, whole, whole, whole - r.randrange(min(whole, 2 * row)), r.randrange(1, whole + 1), whole + 1, whole + row])
    c = zlib.compressobj(r.choice([0, 1]) if big else r.choice([0, 1, 6]), zlib.DEFLATED, -15)
    s = b"\x78\x9c" + c.compress(raw) + c.flush() + struct.pack(">I", zlib.adler32(raw))
    if r.random() < 0.2:
        s = r.choice([cut, mutate])(r, s)
    return struct.pack("<5I", kind, colors, bits, columns, expected) + s


def real_streams(r):
    files = sorted(os.path.join(d, f) for c in a.pdf for d, _, fs in os.walk(c) for f in fs if f.endswith(".pdf"))
    r.shuffle(files)
    out, used, total = [], 0, 0
    for name in files:
        if total > 7_000_000 * a.scale:
            break
        if os.path.getsize(name) > 30_000_000:
            continue
        with open(name, "rb") as f:
            text = f.read()
        found, at = [], 0
        while len(found) < 60 and (i := text.find(b"stream", at)) >= 0:
            at = i + 6
            start = at + (2 if text[at:at + 2] == b"\r\n" else 1)
            if text[start:start + 1] != b"\x78":
                continue
            end = text.find(b"endstream", start)
            if end < 0:
                break
            found.append(text[start:end])
            at = end + 9
        found = [s for s in found if 1100 < len(s) < 1_500_000]
        used += bool(found)
        for s in r.sample(found, min(len(found), 3)):
            out.append(s)
            total += len(s)
    return out, used, len(files)


def build():
    """Cada grupo sale de su propia semilla: pedir uno solo da los mismos casos."""
    g, used, files = {}, 0, 0
    wants = lambda *names: not a.only or a.only in names
    dice = lambda name: random.Random(f"{a.seed} {name}")
    size = lambda r: r.choice([r.randrange(0, 3000), r.randrange(3000, 60_000), r.randrange(60_000, 400_000)])
    if wants("validos", "cortados", "mutados"):
        r = dice("validos")
        g["validos"] = [deflate(r, data(r, size(r))) for _ in range(n_(420))]
        pool = [s for s in g["validos"] if len(s) > 1100]
        r = dice("cortados")
        g["cortados"] = [cut(r, r.choice(pool)) for _ in range(n_(260))]
        r = dice("mutados")
        g["mutados"] = [mutate(r, r.choice(pool)) for _ in range(n_(300))]
    if wants("lejanos"):
        r = dice("lejanos")
        g["lejanos"] = [far(r) for _ in range(n_(170))]
    if wants("grandes", "grandes_rotos"):
        r = dice("grandes")
        big = g["grandes"] = [deflate(r, data(r, r.randrange(1_500_000, 6_000_000), k % 7)) for k in range(n_(14))]
        r = dice("grandes_rotos")
        g["grandes_rotos"] = [r.choice([cut, mutate])(r, r.choice(big)) for _ in range(n_(14))]
    if wants("reales", "reales_rotos"):
        r = dice("reales")
        g["reales"], used, files = real_streams(r)
        r = dice("reales_rotos")
        g["reales_rotos"] = [r.choice([cut, mutate, mutate])(r, r.choice(g["reales"])) for _ in range(n_(40))] if g["reales"] else []
    if wants("imagenes"):
        r = dice("imagenes")
        g["imagenes"] = [image(r, False) for _ in range(n_(400))]
    if wants("imagenes_grandes"):
        r = dice("imagenes_grandes")
        g["imagenes_grandes"] = [image(r, True) for _ in range(n_(40))]
    return g, used, files


def call(exe, path, repeat=None):
    env = dict(os.environ, **({"REPETIR": str(repeat)} if repeat else {}))
    t = time.time()
    mode = "inflate-image" if os.path.basename(path).startswith("imagenes") else "inflate"
    r = subprocess.run([exe, mode, path], capture_output=True, env=env)
    return r.returncode, r.stdout.split(b"\n"), r.stderr, time.time() - t


def one(job):
    name, path, count = job
    return name, path, count, call(a.blood, path), call(a.rust, path)


def trap_test(tmp):
    """Siete páginas por vuelta: fallan justo las que tienen que fallar y las demás salen bien, sin quedarse colgado."""
    top = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    lib, exe = os.path.join(tmp, "libtrap.a"), os.path.join(tmp, "trap")
    env = dict(os.environ, BLOOD_JOBS="2", PATH=os.path.expanduser("~/.blood/bin") + ":" + os.environ["PATH"])
    for cmd in (["blood", "build", "trap", "--emit", "staticlib", "-o", lib], ["clang", "-O2", os.path.join(top, "trap/host_inflate.c"), lib, "-o", exe]):
        r = subprocess.run(cmd, cwd=top, env=env, capture_output=True)
        if r.returncode:
            print(f"FALLO traps: {cmd[0]} salió con {r.returncode}\n{r.stdout[-2000:]!r}\n{r.stderr[-2000:]!r}")
            return 1
    bad = 0
    # Con un hilo todo va en serie: el del inflado que falla no existe.
    for width, times, mask in ((1, 60, 52), (2, 80, 54), (3, 80, 54), (8, 80, 54)):
        r = subprocess.run([exe, str(width), "20"], capture_output=True, timeout=90)
        want = b"paginas 140 fallidas %d mascara %d codigo 0\n" % (times, mask)
        if r.returncode or r.stdout != want:
            print(f"FALLO traps con {width} hilos: salida {r.returncode} {r.stdout!r} {r.stderr[-400:]!r}")
            bad += 1
    print(f"traps: 4 anchos, 560 páginas, {bad} fallos", flush=True)
    return bad


def pack(path, cases):
    with open(path, "wb") as f:
        for case, seed in cases:
            f.write(struct.pack("<I", len(case) - 20) + case if os.path.basename(path).startswith("imagenes") else struct.pack("<II", len(case), seed) + case)


with tempfile.TemporaryDirectory(prefix="inflate") as tmp:
    if a.keep:
        tmp = a.keep
        os.makedirs(tmp, exist_ok=True)
    groups, used, files = build()
    jobs, seeded = [], {}
    for name, cases in groups.items():
        cases = seeded[name] = [(c, zlib.crc32(c) ^ a.seed) for c in cases]
        step = 8 if name == "imagenes_grandes" else 70
        for k in range(0, len(cases), step):
            if a.only and a.only != name:
                continue
            path = os.path.join(tmp, f"{name}.{k}.casos")
            pack(path, cases[k:k + step])
            jobs.append((f"{name}.{k}", path, len(cases[k:k + step])))
    total = sum(j[2] for j in jobs)
    print(f"{total} casos en {len(jobs)} archivos, {used} PDF con flujos zlib de {files}, generados en {time.time() - t0:.0f} s", flush=True)
    diffs = lines = errors = racy = insisted = 0
    spent, asked = {}, {}
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for name, path, count, (cb, lb, eb, tb), (cr, lr, er, tr) in ex.map(one, jobs):
            if cb or cr or len(lb) != len(lr):
                print(f"FALLO {name}: salida {cb} (Blood) {cr} (Rust), {len(lb)} y {len(lr)} líneas, en {[x for x in lb if x.startswith(b'caso')][-1:]}\n  {eb[-300:]!r}\n  {er[-300:]!r}")
                diffs += 1
            case, seen = 0, set()
            for x, y in zip(lb, lr):
                if y.startswith(b"caso "):
                    case = int(y[5:])
                    continue
                lines += 1
                (kx, *mine), (ky, *theirs) = x.split(b"\t"), y.split(b"\t")
                errors += b" E " in y or b"\tE " in y
                racy += len(theirs) > 1
                if kx == ky and len(mine) <= 1 and set(mine) <= set(theirs):
                    continue
                # Solo se insiste donde Rust falla: un flujo bueno tiene una única respuesta.
                if kx == ky and len(mine) == 1 and any(b"E " in t for t in theirs):
                    # Una sola vuelta por caso, con todas sus respuestas.
                    if (name, case) not in asked:
                        insisted += 1
                        whole = seeded[name.split(".")[0]][int(name.split(".")[1]) + case]
                        pack(path + ".uno", [whole])
                        asked[name, case] = dict(z.split(b"\t", 1) for z in call(a.rust, path + ".uno", a.insist)[1] if b"\t" in z)
                    theirs = asked[name, case][kx].split(b"\t")
                    if mine[0] in theirs:
                        continue
                if len(seen) < 3:
                    print(f"DISTINTO {name} caso {case} {kx!r}\n  Blood {[t[:200] for t in mine[:4]]}\n  Rust  {[t[:200] for t in theirs[:6]]}", flush=True)
                seen.add(case)
            diffs += len(seen)
            s = spent.setdefault(name.split(".")[0], [0, 0, 0.0, 0.0])
            for i, v in enumerate((count, len(seen), tb, tr)):
                s[i] += v
    if a.only in (None, "traps"):
        diffs += trap_test(tmp)
    for name, (count, bad, tb, tr) in spent.items():
        print(f"  {name}: {count} casos, {bad} distintos, Blood {tb:.1f} s, Rust {tr:.1f} s")
    print(f"{total} casos, {lines} respuestas, {errors} con error, {racy} en las que Rust da varias, {insisted} vueltas a pedir, {diffs} distintos, {time.time() - t0:.0f} s")
    raise SystemExit(diffs != 0)
