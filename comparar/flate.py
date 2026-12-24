"""Compara `comparar flate` (Blood) con `referencia flate` (Rust) sobre muchos casos por archivo.

uso: python3 -I comparar/flate.py BLOOD RUST CARPETA_DE_PDF... [--jobs 2] [--seed 1] [--scale 1.0]
"""
import argparse, concurrent.futures as cf, os, random, struct, subprocess, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="*")
p.add_argument("--jobs", type=int, default=2); p.add_argument("--seed", type=int, default=1)
p.add_argument("--scale", type=float, default=1.0); p.add_argument("--keep")
a = p.parse_args()
t0 = time.time()
R = random.Random(a.seed)


def n_(x):
    return max(1, int(x * a.scale))


# Datos sin comprimir de varias formas.
WORDS = [b"q", b"Q", b"cm", b"re", b"f", b" 0 0 1 ", b"123.45 ", b"<</Type/Page>>", b"endobj\n", b"BT /F1 12 Tf (hola) Tj ET\n"]


def data(r, size):
    kind = r.randrange(8)
    if kind == 0:
        return r.randbytes(size)
    if kind == 1:
        return (b"".join(r.choice(WORDS) for _ in range(size // 5 + 1)))[:size]
    if kind == 2:
        out = bytearray()
        while len(out) < size:
            out += bytes([r.randrange(256)]) * r.choice([1, 2, 3, 5, 17, 40, 300, 2000])
        return bytes(out[:size])
    if kind == 3:  # imagen: filas parecidas con un poco de ruido
        width = r.choice([3, 4, 7, 15, 16, 17, 31, 33, 100, 1000, 3000])
        row = bytearray(r.randbytes(width))
        out = bytearray()
        while len(out) < size:
            for _ in range(r.randrange(1 + width // 20)):
                row[r.randrange(width)] = r.randrange(256)
            out += row
        return bytes(out[:size])
    if kind == 4:
        alpha = bytes(r.randrange(256) for _ in range(r.choice([1, 2, 3, 4, 16])))
        return bytes(r.choices(alpha, k=size))
    if kind == 5:  # copias lejanas
        base = r.randbytes(r.choice([100, 5000, 32768, 40000]))
        out = bytearray(base)
        while len(out) < size:
            i = r.randrange(len(base))
            out += base[i:i + r.randint(3, 400)]
        return bytes(out[:size])
    if kind == 6:  # residuo de predictor
        return bytes(r.choices([0, 1, 255, 2, 254, 3, 253, 9], [40, 15, 15, 8, 8, 4, 4, 1], k=size))
    out = bytearray()
    while len(out) < size:
        out += data_simple(r, r.randrange(1, 3000))
    return bytes(out[:size])


def data_simple(r, size):
    return r.choice([r.randbytes(size), bytes(size), (b"abc" * size)[:size], (b"El veloz murcielago " * size)[:size]])


def deflate(r, raw, level=None, strategy=None):
    level = r.randrange(10) if level is None else level
    strategy = r.choice([zlib.Z_DEFAULT_STRATEGY, zlib.Z_FILTERED, zlib.Z_HUFFMAN_ONLY, zlib.Z_RLE, zlib.Z_FIXED]) if strategy is None else strategy
    c = zlib.compressobj(level, zlib.DEFLATED, r.choice([9, 12, 15, 15, 15]), r.choice([1, 8, 9]), strategy)
    out = []
    if r.random() < 0.2 and raw:
        at = 0
        while at < len(raw):
            step = r.randrange(1, max(2, len(raw) // 3))
            out.append(c.compress(raw[at:at + step]))
            out.append(c.flush(r.choice([zlib.Z_SYNC_FLUSH, zlib.Z_FULL_FLUSH, zlib.Z_PARTIAL_FLUSH, zlib.Z_BLOCK])))
            at += step
    else:
        out.append(c.compress(raw))
    out.append(c.flush())
    return b"".join(out)


def a_size(r):
    k = r.random()
    if k < 0.3:
        return r.randrange(0, 40)
    if k < 0.65:
        return r.randrange(40, 3000)
    if k < 0.93:
        return r.randrange(3000, 40_000)
    if k < 0.99:
        return r.randrange(40_000, 150_000)
    return r.randrange(150_000, 500_000)


# Flujos DEFLATE escritos a mano: longitudes de código al azar, válidas o no, y símbolos cualesquiera.
LEN_BASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
LEN_EXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0]
DIST_BASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577]
DIST_EXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13]
ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]


class Bits:
    def __init__(self):
        self.out, self.v, self.n = bytearray(), 0, 0

    def put(self, value, count):
        self.v |= (value & ((1 << count) - 1)) << self.n
        self.n += count
        if self.n >= 64:
            self.out += (self.v & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little")
            self.v >>= 64
            self.n -= 64

    def code(self, c):  # el código ya viene con los bits invertidos
        self.put(c[0], c[1])

    def align(self):
        self.out += self.v.to_bytes((self.n + 7) // 8, "little")
        self.v = self.n = 0

    def done(self):
        self.align()
        return bytes(self.out)


def canonical(lengths):
    count = [0] * 16
    for x in lengths:
        if x:
            count[x] += 1
    nxt, code = [0] * 16, 0
    for b in range(1, 16):
        code = (code + count[b - 1]) << 1
        nxt[b] = code
    codes = {}
    for s, x in enumerate(lengths):
        if x:
            codes[s] = (int(format(nxt[x] & ((1 << x) - 1), "0%db" % x)[::-1], 2), x)
            nxt[x] += 1
    return codes


def complete_lengths(r, n, most=15, deep=False):
    """Longitudes de un código completo de `n` símbolos."""
    if n == 1:
        return [1]
    leaves = [1, 1]
    while len(leaves) < n:
        options = [i for i, x in enumerate(leaves) if x < most]
        i = max(options, key=lambda j: leaves[j]) if deep and r.random() < 0.7 else r.choice(options)
        leaves[i] += 1
        leaves.append(leaves[i])
    r.shuffle(leaves)
    return leaves


def table(r, size, used, deep):
    lengths = [0] * size
    symbols = sorted(used)
    for s, x in zip(symbols, complete_lengths(r, len(symbols), 15, deep)):
        lengths[s] = x
    k = r.random()
    if k < 0.02 and symbols:
        lengths[r.choice(symbols)] = 0
    elif k < 0.04:
        lengths[r.randrange(size)] = r.randrange(1, 16)
    return lengths


def run_lengths(r, lengths):
    """Las longitudes como símbolos 0..18 con sus bits extra."""
    out, i = [], 0
    while i < len(lengths):
        run = 1
        while i + run < len(lengths) and lengths[i + run] == lengths[i]:
            run += 1
        if lengths[i] == 0 and run >= 3 and r.random() < 0.9:
            take = min(run, 138)
            out.append((18, take - 11, 7) if take >= 11 else (17, take - 3, 3))
        elif i and lengths[i - 1] == lengths[i] and run >= 3 and r.random() < 0.8:
            take = min(run, 6)
            out.append((16, take - 3, 2))
        else:
            take = 1
            out.append((lengths[i], 0, 0))
        i += take
    return out


def dynamic_block(r, w, last, history):
    literals = r.choice([1, 2, 3, 10, 60, 200, 256])
    lit_symbols = set(r.sample(range(256), literals))
    profile = r.randrange(4)  # qué longitudes de copia: cortas, largas, mezcla, ninguna
    pool = [range(257, 268), range(268, 286), range(257, 286), []][profile]
    len_symbols = set(r.sample(list(pool), r.randrange(1, len(pool) + 1))) if pool else set()
    used = lit_symbols | len_symbols | {256}
    if r.random() < 0.03:
        used |= {r.choice([286, 287])}
    if r.random() < 0.03:
        used -= {256}
    deep = r.random() < 0.4
    top = max(used) + 1
    hlit = max(257, top, r.choice([257, 286, 288, top]))
    litlen = table(r, hlit, used, deep)
    dist_count = r.choice([1, 2, 4, 10, 30, 30, 32])
    dist_used = set(r.sample(range(32 if r.random() < 0.05 else 30), min(dist_count, 30)))
    hdist = max(max(dist_used) + 1, r.choice([1, 30, 32]))
    dist = table(r, hdist, dist_used, deep)
    if r.random() < 0.05:
        dist = [0] * hdist
        if r.random() < 0.5:
            dist[r.randrange(hdist)] = 1
    seq = run_lengths(r, litlen + dist)
    if r.random() < 0.02:
        seq[r.randrange(len(seq))] = r.choice([(16, 3, 2), (17, 7, 3), (18, 127, 7)])
    if r.random() < 0.01:
        seq[0] = (16, 0, 2)
    cl_used = {s for s, _, _ in seq}
    while len(cl_used) < 2:
        cl_used.add(r.randrange(19))
    cl = [0] * 19
    for s, x in zip(sorted(cl_used), complete_lengths(r, len(cl_used), 7)):
        cl[s] = x
    if r.random() < 0.01:
        cl[r.randrange(19)] = r.randrange(8)
    w.put(last, 1)
    w.put(2, 2)
    w.put(hlit - 257, 5)
    w.put(hdist - 1, 5)
    hclen = 19
    while hclen > 4 and cl[ORDER[hclen - 1]] == 0:
        hclen -= 1
    w.put(hclen - 4, 4)
    for s in ORDER[:hclen]:
        w.put(cl[s], 3)
    cl_codes = canonical(cl)
    for s, extra, bits in seq:
        if s not in cl_codes:
            w.put(r.getrandbits(7), 7)
            continue
        w.code(cl_codes[s])
        w.put(extra, bits)
    symbols(r, w, canonical(litlen), canonical(dist), history)


def fixed_block(r, w, last, history):
    w.put(last, 1)
    w.put(1, 2)
    litlen = [8] * 144 + [9] * 112 + [7] * 24 + [8] * 8
    symbols(r, w, canonical(litlen), canonical([5] * 32), history)


def symbols(r, w, litlen, dist, history):
    literals = [s for s in litlen if s < 256]
    copies = [s for s in litlen if s > 256]
    dists = list(dist)
    k = r.random()
    count = r.choice([0, 1, 3, 10, 100, 600]) if k < 0.6 else r.randrange(300) if k < 0.97 else r.choice([3000, 8000, 30000])
    share = r.choice([0.02, 0.2, 0.5, 0.9, 1.0])
    allow_bad = r.random() < 0.15
    for _ in range(count):
        if copies and dists and history[0] > 0 and r.random() < share:
            s = r.choice(copies)
            if s > 285:
                if not allow_bad:
                    continue
                w.code(litlen[s])
                continue
            usable = [d for d in dists if d < 30 and DIST_BASE[d] <= history[0]]
            if allow_bad and r.random() < 0.002:
                usable = dists
            if not usable:
                continue
            d = r.choice(usable)
            w.code(litlen[s])
            extra = r.getrandbits(LEN_EXTRA[s - 257])
            w.put(extra, LEN_EXTRA[s - 257])
            w.code(dist[d])
            if d < 30:
                room = min(history[0] - DIST_BASE[d], (1 << DIST_EXTRA[d]) - 1)
                dextra = r.randint(0, max(room, 0))
                if allow_bad and r.random() < 0.002:
                    dextra = r.getrandbits(13)
                w.put(dextra, DIST_EXTRA[d])
            history[0] += LEN_BASE[s - 257] + extra
        elif literals:
            s = r.choice(literals) if r.random() < 0.5 else literals[0]
            for _ in range(r.choice([1, 1, 1, 2, 5, 40, 300]) if r.random() < 0.1 else 1):
                w.code(litlen[s])
                history[0] += 1
    if 256 in litlen:
        w.code(litlen[256])


def stored_block(r, w, last, history, size=None):
    w.put(last, 1)
    w.put(0, 2)
    w.align()
    size = r.choice([0, 0, 1, 5, 137, 4000, 65535]) if size is None else size
    w.put(size, 16)
    w.put((size ^ 0xFFFF) if r.random() > 0.02 else r.getrandbits(16), 16)
    w.align()
    w.out += r.randbytes(size)
    history[0] += size


def crafted(r):
    w, history = Bits(), [0]
    blocks = r.choice([1, 1, 1, 2, 3, 6])
    for i in range(blocks):
        last = int(i == blocks - 1)
        k = r.random()
        if k < 0.6:
            dynamic_block(r, w, last, history)
        elif k < 0.8:
            fixed_block(r, w, last, history)
        elif k < 0.99:
            stored_block(r, w, last, history)
        else:
            w.put(last, 1)
            w.put(3, 2)
    body = w.done()
    # El Adler correcto solo se conoce si el flujo es válido; si no, da igual lo que vaya.
    stream = b"\x78\x9c" + body
    try:
        d = zlib.decompressobj(-15)
        adler = zlib.adler32(d.decompress(body))
    except zlib.error:
        adler = r.getrandbits(32)
    if r.random() < 0.05:
        adler ^= 1 << r.randrange(32)
    return stream + struct.pack(">I", adler) + (r.randbytes(r.randrange(12)) if r.random() < 0.2 else b"")


def mutate(r, stream):
    s = bytearray(stream)
    for _ in range(r.choice([1, 1, 1, 2, 4, 10])):
        if not s:
            break
        i = r.randrange(len(s)) if r.random() < 0.7 else r.randrange(min(len(s), 80))
        k = r.random()
        if k < 0.45:
            s[i] ^= 1 << r.randrange(8)
        elif k < 0.65:
            s[i] = r.getrandbits(8)
        elif k < 0.75:
            del s[i:i + r.randint(1, 5)]
        elif k < 0.83:
            s[i:i] = r.randbytes(r.randint(1, 5))
        elif k < 0.88:
            s[i:i + r.randint(1, 60)] = bytes([r.choice([0, 255])]) * r.randint(1, 60)
        elif k < 0.93:
            s[-r.randint(1, min(len(s), 6))] ^= 1 << r.randrange(8)
        else:
            del s[i:]
    return bytes(s)


def real_streams(dirs, r, want):
    files = sorted(os.path.join(d, f) for c in dirs for d, _, fs in os.walk(c) for f in fs if f.endswith(".pdf"))
    r.shuffle(files)
    out, used, total = [], 0, 0
    for name in files:
        if len(out) >= want or total > 10_000_000 * a.scale:
            break
        if os.path.getsize(name) > 30_000_000:
            continue
        with open(name, "rb") as f:
            text = f.read()
        found, at = [], 0
        while len(found) < 200:
            i = text.find(b"stream", at)
            if i < 0:
                break
            at = i + 6
            start = at + (2 if text[at:at + 2] == b"\r\n" else 1)
            if text[start:start + 1] != b"\x78":
                continue
            end = text.find(b"endstream", start)
            if end < 0:
                break
            found.append(text[start:end])
            at = end + 9
        if found:
            used += 1
        for s in r.sample(found, min(len(found), 6)):
            if len(s) < 400_000:
                out.append(s)
                total += len(s)
    return out, used, len(files)


def build():
    groups = {}
    r = R
    valid = []
    for _ in range(n_(900)):
        valid.append(deflate(r, data(r, a_size(r))))
    for level in range(10):
        for strategy in (zlib.Z_DEFAULT_STRATEGY, zlib.Z_FILTERED, zlib.Z_HUFFMAN_ONLY, zlib.Z_RLE, zlib.Z_FIXED):
            for size in (0, 1, 8, 500, 5000) + ((70_000,) if level in (0, 1, 6, 9) else ()):
                valid.append(deflate(r, data(r, size), level, strategy))
    groups["validos"] = valid
    short = []
    for s in r.sample([v for v in valid if 8 < len(v) < 120], n_(25)):
        short += [s[:i] for i in range(len(s))]
    for _ in range(n_(1200)):
        s = r.choice(valid)
        short.append(s[:r.randrange(len(s) + 1)] if r.random() < 0.7 else s[:max(0, len(s) - r.randrange(10))])
    groups["cortados"] = short
    small = [v for v in valid if len(v) < 6000]
    groups["mutados"] = [mutate(r, r.choice(small if r.random() < 0.95 else valid)) for _ in range(n_(4000))]
    groups["escritos"] = [crafted(r) for _ in range(n_(1200))]
    brief = [c for c in groups["escritos"] if len(c) < 20_000]
    groups["escritos_mutados"] = [mutate(r, r.choice(brief)) for _ in range(n_(1500))]
    heads = [bytes([c, f]) for c in range(256) for f in range(256) if (c * 256 + f) % 31 == 0]
    groups["cabeceras"] = [h + b"\x03\x00\x00\x00\x00\x01" for h in heads] + [r.randbytes(r.randrange(0, 12)) for _ in range(n_(600))]
    real, used, files = real_streams(a.pdf, r, n_(1500))
    groups["reales"] = real
    groups["reales_mutados"] = [mutate(r, r.choice(real)) for _ in range(n_(600))] if real else []
    # Mayores que la ventana de 4 MiB de `WindowDecoder`.
    noise = r.randbytes(4_400_000)
    big = [zlib.compress(noise, 0), zlib.compress(noise, 1)]
    half = bytes(x & 15 for x in r.randbytes(1 << 20)) * 8 + noise[:200_000]
    c = zlib.compressobj(6, zlib.DEFLATED, 15, 8, zlib.Z_HUFFMAN_ONLY)
    big.append(c.compress(half) + c.flush())
    # Más de una ventana de bloques vacíos: un solo trozo de salida no cabe en el margen.
    empty = b"\x00\x00\x00\xff\xff"
    tail = zlib.compressobj(6, zlib.DEFLATED, -15)
    text = b"hola mundo " * 3000
    big.append(b"\x78\x9c" + empty * 900_000 + tail.compress(text) + tail.flush() + struct.pack(">I", zlib.adler32(text)))
    big.append(b"\x78\x9c" + empty * 300_000 + big[0][2:])
    big.append(big[1][:len(big[1]) - 3])
    big.append(mutate(r, big[2]))
    groups["grandes"] = big
    return groups, used, files


def run(job):
    name, path, count = job
    out = []
    for exe in (a.blood, a.rust):
        t = time.time()
        r = subprocess.run([exe, "flate", path], capture_output=True)
        out.append((r.returncode, r.stdout, r.stderr, time.time() - t))
    return name, path, count, out


with tempfile.TemporaryDirectory(prefix="flate") as tmp:
    if a.keep:
        tmp = a.keep
        os.makedirs(tmp, exist_ok=True)
    groups, used, files = build()
    jobs = []
    for name, cases in groups.items():
        path = os.path.join(tmp, name + ".casos")
        with open(path, "wb") as f:
            for case in cases:
                f.write(struct.pack("<II", len(case), R.getrandbits(32)) + case)
        jobs.append((name, path, len(cases)))
    total = sum(j[2] for j in jobs)
    print(f"{total} casos en {len(jobs)} archivos, {used} PDF con flujos zlib de {files}, generados en {time.time() - t0:.0f} s", flush=True)
    diffs = lines = errors = 0
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for name, path, count, ((cb, ob, eb, tb), (cr, orr, er, tr)) in ex.map(run, jobs):
            lb, lr = ob.split(b"\n"), orr.split(b"\n")
            lines += len(lr) - 1
            errors += sum(1 for x in lr if b" E " in x)
            bad = []
            case = None
            seen = set()
            for i in range(max(len(lb), len(lr))):
                x = lb[i] if i < len(lb) else b"<nada>"
                y = lr[i] if i < len(lr) else b"<nada>"
                if y.startswith(b"caso "):
                    case = y
                if x != y:
                    bad.append((case, x, y))
                    seen.add(case)
            if cb or cr:
                print(f"FALLO {name}: salida {cb} (Blood) {cr} (Rust), en {case}\n  {eb[-300:]!r}\n  {er[-300:]!r}")
                diffs += 1
            diffs += len(seen)
            for case, x, y in bad[:4]:
                print(f"DISTINTO {name} {case}\n  Blood {x[:300]!r}\n  Rust  {y[:300]!r}")
            print(f"  {name}: {count} casos, {len(lr) - 1} lineas, {len(seen)} distintos, Blood {tb:.1f} s, Rust {tr:.1f} s", flush=True)
    print(f"{total} casos, {lines} lineas, {errors} lineas con error, {diffs} distintos, {time.time() - t0:.0f} s")
    raise SystemExit(diffs != 0)
