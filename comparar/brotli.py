"""Compara `comparar brotli` (Blood) con `referencia brotli` (Rust) byte a byte.

uso: python3 -I comparar/brotli.py BLOOD RUST CARPETA_src_DE_TESEO [--brotli RUTA] [--escala 1.0]

Los casos (tope y flujo) van muchos en un fichero. Hay flujos del compresor `brotli` (si está), los de `fixtures`,
todos los prefijos de flujos pequeños, miles de mutaciones, bytes al azar y flujos escritos aquí bit a bit, que pasan
por caminos que el compresor no usa. Un caso distinto, un aborto o un código de salida distinto hacen fallar.
"""
import argparse, os, random, shutil, struct, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("src")
p.add_argument("--brotli", default=shutil.which("brotli")); p.add_argument("--escala", type=float, default=1.0)
a = p.parse_args()
t0 = time.time()
r = random.Random(1)
BIG = 1 << 22
LIMITS = [0, 1, 2, 5, 64, 100, 1000, 4096, 1 << 16, BIG, (1 << 64) - 1]

def n(x):
    return max(1, int(x * a.escala))

# ---------------------------------------------------------------- escritor de flujos

COPY_BASE = [2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 18, 22, 30, 38, 54, 70, 102, 134, 198, 326, 582, 1094, 2118]
COPY_EXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 7, 8, 9, 10, 24]
ORDER = [1, 2, 3, 4, 0, 5, 17, 6, 16, 7, 8, 9, 10, 11, 12, 13, 14, 15]
# El código fijo de las longitudes del código de longitudes: valor -> (bits, cuántos).
FIXED = {0: (0, 2), 4: (1, 2), 3: (2, 2), 2: (3, 3), 1: (7, 4), 5: (15, 4)}
WORD_BITS = [0, 0, 0, 0, 10, 10, 11, 11, 10, 10, 10, 10, 10, 9, 9, 8, 7, 7, 8, 7, 7, 6, 6, 5, 5]

class Writer:
    """Bits del menos significativo al más: los bytes completos van a `out`, el resto queda en `v`."""
    def __init__(self):
        self.out = bytearray()
        self.v = 0
        self.n = 0

    def put(self, value, bits):
        assert 0 <= value < 1 << bits or bits == 0 and value == 0, (value, bits)
        self.v |= value << self.n
        self.n += bits
        while self.n >= 8:
            self.out.append(self.v & 255)
            self.v >>= 8
            self.n -= 8

    def align(self, fill=0):
        pad = -self.n % 8
        self.put(fill & ((1 << pad) - 1), pad)

    def raw(self, data):
        assert self.n == 0
        self.out += data

    def tail(self, data):
        """Bytes que siguen sin alinear."""
        for x in data:
            self.put(x, 8)

    def bytes(self):
        return bytes(self.out) + (bytes([self.v]) if self.n else b"")

def canonical(lengths):
    """símbolo -> (código invertido, largo)."""
    out, code, previous = {}, 0, 0
    for length, s in sorted((l, s) for s, l in enumerate(lengths) if l):
        code <<= length - previous
        previous = length
        out[s] = (int(format(code, "0%db" % length)[::-1], 2), length)
        code += 1
    return out

def tree(k, top, skew=False):
    """`k` largos de un código completo de profundidad máxima `top`."""
    depths, full = [0], []
    while len(depths) + len(full) < k:
        i = depths.index(max(depths)) if skew and r.random() < .8 else int(r.random() * len(depths))
        d = depths[i] + 1
        depths[i] = depths[-1]
        depths.pop()
        (depths if d < top else full).extend((d, d))
    depths += full
    r.shuffle(depths)
    return depths

def runs(lengths):
    """Los largos como `(símbolo del código de largos, bits de más, cuántos)`, con las repeticiones 16 y 17."""
    last = max(i for i, l in enumerate(lengths) if l)
    out, i, previous = [], 0, 8
    while i <= last:
        v = lengths[i]
        j = i
        while j <= last and lengths[j] == v:
            j += 1
        count = j - i
        i = j
        if v and v != previous:
            out.append((v, 0, 0)); previous = v; count -= 1
        if count >= 3 and (v == 0 or v == previous) and r.random() < .8:
            extra = 3 if v == 0 else 2
            left, digits = count - 3, []
            while True:
                digits.append(left & ((1 << extra) - 1))
                left >>= extra
                if not left:
                    break
                left -= 1
            out += [(17 if v == 0 else 16, x, extra) for x in reversed(digits)]
        else:
            out += [(v, 0, 0)] * count
            if v:
                previous = v
    return out

def put_code(w, size, lengths=None, symbols=None):
    """Escribe un código sobre `symbols` (o con esos `lengths`) y devuelve símbolo -> (código, largo)."""
    if symbols is None:
        symbols = [s for s, l in enumerate(lengths) if l]
    width = (size - 1).bit_length()
    k = len(symbols)
    shape = None if lengths is None else [lengths[s] for s in symbols]
    if k == 1 or (k <= 4 and r.random() < .7 and lengths is None):
        w.put(1, 2); w.put(k - 1, 2)
        order = symbols[:]
        r.shuffle(order)
        for s in order:
            w.put(s, width)
        by = {1: [0], 2: [1, 1], 3: [1, 2, 2]}.get(k)
        if k == 4:
            pick = r.randrange(2)
            w.put(pick, 1)
            by = [1, 2, 3, 3] if pick else [2, 2, 2, 2]
        if k == 1:
            return {order[0]: (0, 0)}
        all_ = [0] * size
        for s, l in zip(order, by):
            all_[s] = l
        return canonical(all_)
    if shape is None:
        lengths = [0] * size
        for s, l in zip(symbols, tree(k, 15, r.random() < .25)):
            lengths[s] = l
    seq = runs(lengths)
    need = sorted({s for s, _, _ in seq})
    meta = [0] * 18
    if len(need) == 1:
        meta[need[0]] = r.randint(1, 5)
    else:
        for s, l in zip(need, tree(len(need), 5)):
            meta[s] = l
    skips = [0] + [x for x in (2, 3) if not any(meta[s] for s in ORDER[:x])]
    skip = r.choice(skips)
    w.put(skip, 2)
    space = 32
    for s in ORDER[skip:]:
        w.put(*FIXED[meta[s]])
        if meta[s]:
            space -= 32 >> meta[s]
            if space <= 0:
                break
    codes = canonical(meta) if len(need) > 1 else {need[0]: (0, 0)}
    space = 32768
    for s, x, bits in seq:
        w.put(*codes[s])
        w.put(x, bits)
    return canonical(lengths)

def put_var(w, value):
    if value == 1:
        w.put(0, 1)
        return
    bits = (value - 1).bit_length() - 1
    w.put(1, 1); w.put(bits, 3); w.put(value - 1 - (1 << bits), bits)

def put_window(w, bits, large=False):
    if large:
        w.put(1, 1); w.put(0, 3); w.put(1, 3); w.put(0, 1); w.put(bits, 6)
    elif bits == 16:
        w.put(0, 1)
    elif bits > 17:
        w.put(1, 1); w.put(bits - 17, 3)
    else:
        w.put(1, 1); w.put(0, 3); w.put(0 if bits == 17 else bits - 8, 3)

def put_length(w, last, length, stored=None):
    w.put(int(last), 1)
    if last:
        w.put(0, 1)
    nibbles = max(4, ((length - 1).bit_length() + 3) // 4)
    w.put(nibbles - 4, 2); w.put(length - 1, 4 * nibbles)
    if not last:
        w.put(int(stored is not None), 1)
        if stored is not None:
            w.align(); w.raw(stored)

def put_metadata(w, data):
    w.put(0, 1); w.put(3, 2); w.put(0, 1)
    count = 0 if not data else max(1, ((len(data) - 1).bit_length() + 7) // 8)
    w.put(count, 2)
    if count:
        w.put(len(data) - 1, 8 * count)
    w.align(); w.raw(data)

def pick_symbols(size, low=None):
    k = r.choice([1, 2, 3, 4, 5, 8, 16, 30]) if r.random() < .93 else r.choice([64, 200, 704])
    pool = range(size) if low is None or r.random() < .2 else low
    return sorted(r.sample(pool, min(k, len(pool))))

# Órdenes con copias cortas, que son las que alcanzan el diccionario.
SHORT = [cell + (i << 3) + c for cell in (0, 64, 128, 192, 256, 320, 384) for i in range(8) for c in range(8)]

def put_map(w, size, types):
    trees = r.choice([1, 1, 2, 3, 5, r.randint(2, 40)])
    put_var(w, trees)
    if trees < 2:
        return trees
    max_run = r.choice([0, r.randint(1, 8)])
    w.put(int(max_run > 0), 1)
    if max_run:
        w.put(max_run - 1, 4)
    symbols, at = [], 0
    while at < size:
        if max_run and r.random() < .3 and size - at >= 2:
            s = r.randint(1, min(max_run, (size - at).bit_length() - 1))
            x = r.randrange(min(1 << s, size - at - (1 << s) + 1))
            symbols.append((s, x)); at += (1 << s) + x
        elif r.random() < .3:
            symbols.append((0, 0)); at += 1
        else:
            symbols.append((max_run + r.randint(1, trees - 1), 0)); at += 1
    used = sorted({s for s, _ in symbols})
    codes = put_code(w, trees + max_run, symbols=used)
    for s, x in symbols:
        w.put(*codes[s])
        if 0 < s <= max_run:
            w.put(x, s)
    w.put(r.randrange(2), 1)
    return trees

def put_compressed(w, large):
    """Cabecera de un metabloque comprimido, al azar pero bien formada."""
    types = []
    for _ in range(3):
        k = r.choice([1, 1, 1, 2, 3, 4, r.randint(2, 12)]) if r.random() < .99 else r.randint(13, 256)
        put_var(w, k)
        types.append(k)
        if k >= 2:
            kinds = put_code(w, k + 2, symbols=sorted(r.sample(range(k + 2), min(k + 2, r.randint(1, 6)))))
            symbols = sorted(r.sample(range(8), r.randint(1, 4))) if r.random() < .9 else pick_symbols(26)
            lengths = put_code(w, 26, symbols=symbols)
            s = r.choice(list(lengths))
            w.put(*lengths[s])
            extra = [2] * 4 + [3] * 4 + [4] * 4 + [5] * 4 + [6, 6, 7, 8, 9, 10, 11, 12, 13, 24]
            w.put(r.getrandbits(extra[s]), extra[s])
    postfix, direct = r.randrange(4), r.choice([0, 0, r.randrange(16)])
    w.put(postfix, 2); w.put(direct, 4)
    direct <<= postfix
    for _ in range(types[0]):
        w.put(r.randrange(4), 2)
    literal_trees = put_map(w, 64 * types[0], types[0])
    distance_trees = put_map(w, 4 * types[2], types[2])
    for _ in range(literal_trees):
        put_code(w, 256, symbols=pick_symbols(256))
    for _ in range(types[1]):
        put_code(w, 704, symbols=pick_symbols(704, SHORT))
    alphabet = 16 + direct + ((124 if large else 48) << postfix)
    for _ in range(distance_trees):
        low = list(range(16 + direct)) + list(range(16 + direct, min(alphabet, 16 + direct + (24 << postfix))))
        put_code(w, alphabet, symbols=pick_symbols(alphabet, low))

def generated():
    w = Writer()
    large = r.random() < .1
    put_window(w, r.randint(10, 30) if large else r.randint(10, 24), large)
    for _ in range(r.randrange(3)):
        k = r.random()
        if k < .5:
            data = r.randbytes(r.choice([1, 3, 64, 1200, r.randint(1, 70000 if r.random() < .05 else 300)]))
            put_length(w, False, len(data), stored=data)
        else:
            put_metadata(w, r.randbytes(r.choice([0, 1, 5, 300])))
    last = r.random() < .5
    put_length(w, last, r.choice([1, 10, 100, 1000, 5000, 1 << 16, r.randint(1, 1 << 24)]))
    put_compressed(w, large)
    body = r.randbytes(r.choice([0, 3, 20, 100, 400, 2000]))
    w.tail(body)
    return w.bytes()

def words(pairs, noise):
    """Un flujo que escribe cada `(largo, transformación, índice)` del diccionario: ventana de 1008 bytes ya llena, así
    que la distancia de cada palabra es fija."""
    w = Writer()
    put_window(w, 10)
    put_length(w, False, len(noise), stored=noise)
    put_length(w, False, 1 << 24)
    for _ in range(3):
        put_var(w, 1)
    w.put(0, 2); w.put(0, 4); w.put(0, 2)
    put_var(w, 1); put_var(w, 1)
    put_code(w, 256, symbols=[65])
    cell = lambda c: 128 + c if c < 8 else 192 + c - 8
    symbols = [cell(c) for c in range(16)]
    commands = put_code(w, 704, lengths=[4 if s in symbols else 0 for s in range(704)])
    distances = put_code(w, 64, lengths=[6] * 64)
    for length, transform, index in pairs:
        c = max(i for i in range(16) if COPY_BASE[i] <= length)
        w.put(*commands[cell(c)])
        w.put(length - COPY_BASE[c], COPY_EXTRA[c])
        d = 1008 + 1 + (transform << WORD_BITS[length]) + index
        for rest in range(48):
            extra = 1 + (rest >> 1)
            offset = ((2 + (rest & 1)) << extra) - 4
            if offset < d <= offset + (1 << extra):
                w.put(*distances[16 + rest])
                w.put(d - offset - 1, extra)
                break
    return w.bytes()

def stalls(inserted, empties):
    """Órdenes que no escriben nada (`empties`), luego una que sí: con más de `MAX_STALLS` se corta antes de llegar."""
    w = Writer()
    put_window(w, 10)
    put_length(w, False, 1008, stored=bytes(range(256)) * 3 + bytes(240))
    if inserted:
        put_length(w, False, inserted, stored=r.randbytes(inserted))
    put_length(w, False, 100)
    for _ in range(3):
        put_var(w, 1)
    w.put(0, 2); w.put(0, 4); w.put(0, 2)
    put_var(w, 1); put_var(w, 1)
    put_code(w, 256, symbols=[65])
    put_code(w, 704, symbols=[128 + 2])  # sin insertar, copia de 4, con distancia
    def far(d):
        for rest in range(48):
            extra = 1 + (rest >> 1)
            offset = ((2 + (rest & 1)) << extra) - 4
            if offset < d <= offset + (1 << extra):
                return 16 + rest, d - offset - 1, extra
    # Transformación 54 (quitar 9 del principio) sobre palabras de 4: no queda nada. La 0 las escribe tal cual.
    nothing, word = far(1008 + 1 + (54 << WORD_BITS[4])), far(1008 + 1)
    lengths = [0] * 64
    lengths[nothing[0]] = lengths[word[0]] = 1
    codes = put_code(w, 64, lengths=lengths)
    for symbol, x, extra in [nothing] * empties + [word]:
        w.put(*codes[symbol])
        w.put(x, extra)
    return w.bytes()

# ---------------------------------------------------------------- casos

def mutate(b):
    b = bytearray(b)
    for _ in range(r.choice([1, 1, 1, 2, 4, 16])):
        if not b:
            break
        i = r.randrange(len(b) if r.random() < .5 else min(len(b), 40))
        k = r.random()
        if k < .4:
            b[i] ^= 1 << r.randrange(8)
        elif k < .7:
            b[i] = r.getrandbits(8)
        elif k < .8:
            del b[i:i + r.randint(1, 9)]
        elif k < .9:
            b[i:i] = r.randbytes(r.randint(1, 9))
        else:
            del b[i:]
    return bytes(b)

fixtures = [open(f"{a.src}/brotli/fixtures/{f}", "rb").read() for f in sorted(os.listdir(f"{a.src}/brotli/fixtures"))]

def plain_inputs():
    text = b"".join(open(os.path.join(d, f), "rb").read() for d, _, fs in sorted(os.walk(a.src)) for f in sorted(fs) if f.endswith(".rs"))
    words_ = text.split()
    out = [b"", b"a", b"abc" * 600, bytes(5000), r.randbytes(300), r.randbytes(70000), text[:200], text[:3000], text[5000:45000],
           b"The quick brown fox is not here. However, the information about the government and the development of the "
           b"international community was considered.",
           "Información del año: la niña comió piñata. ¿Cuándo? Ελληνικά кириллица 中文字符 — “comillas”. ".encode() * 40,
           b'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Home</title></head><body><div class="a">' * 20,
           b" ".join(r.choice(words_) for _ in range(6000)),
           b"".join(bytes(r.choice(al) for _ in range(1500)) for al in [b"etao", b"0123", bytes([200, 201, 202, 203])] * 4)]
    return out

def compressed():
    out = []
    if not a.brotli:
        return out
    inputs = plain_inputs()
    for i, data in enumerate(inputs):
        settings = [(q, r.choice([10, 16, 18, 22, 24])) for q in range(12)] + [(11, w) for w in (10, 13, 17, 24)] + [(5, "L22"), (11, "L30")]
        for q, w in settings:
            if q >= 10 and len(data) > 45000 and w != 22 and r.random() < .7:
                continue
            flags = [f"--large_window={w[1:]}"] if isinstance(w, str) else [f"--lgwin={w}"]
            res = subprocess.run([a.brotli, "-c", f"-q", str(q), *flags], input=data, capture_output=True, check=True)
            out.append((res.stdout, data))
    return out

def batches():
    real = compressed()
    streams = [s for s, _ in real]
    yield "comprimidos", [(BIG, s) for s in streams], [d for _, d in real]
    yield "topes", [(l, s) for s, d in r.sample(real, min(n(60), len(real))) for l in LIMITS + [max(0, len(d) - 1), len(d), len(d) + 1]], None
    yield "fixtures", [(l, s) for s in fixtures for l in LIMITS], None
    small = sorted({s for s, _ in real if 8 < len(s) < 400}) + [f for f in fixtures if len(f) < 400]
    cut = r.sample(small, min(n(25), len(small)))
    yield "cortados", [(l, s[:i]) for s in cut for i in range(len(s) + 1) for l in (BIG, r.choice(LIMITS))], None
    long = [s for s in streams + fixtures if len(s) >= 400]
    yield "cortados largos", [(1 << 17, s[:r.randrange(len(s))]) for s in (r.choice(long) for _ in range(n(400)))], None
    pool = [s for s in streams + fixtures if len(s) < 3000]
    yield "mutados", [(r.choice([1 << 16, BIG, r.choice(LIMITS)]), mutate(r.choice(pool))) for _ in range(n(8000))], None
    yield "mutados largos", [(1 << 17, mutate(r.choice(long))) for _ in range(n(300))], None
    noise = [(r.choice(LIMITS), r.randbytes(r.randrange(r.choice([4, 30, 300])))) for _ in range(n(6000))]
    # Con un principio de flujo válido, el ruido llega a las tablas.
    noise += [(1 << 16, bytes([r.choice([0x0b, 0x1b, 0x8b, 0x6b, 0x3f])]) + r.randbytes(r.randrange(400))) for _ in range(n(4000))]
    noise += [(1 << 16, bytes([0x11, r.randrange(64)]) + r.randbytes(r.randrange(400))) for _ in range(n(1000))]
    yield "al azar", noise, None
    gen = [generated() for _ in range(n(2500))]
    yield "escritos", [(r.choice([1 << 16, 1 << 16, 1 << 20, r.choice(LIMITS[:-2])]), s) for s in gen], None
    yield "escritos tocados", [(1 << 16, mutate(s) if r.random() < .5 else s[:r.randrange(len(s))]) for s in r.sample(gen, min(n(1500), len(gen)))], None
    noise_ = r.randbytes(1008)
    every = [(l, 0, i) for l in range(4, 25) for i in range(1 << WORD_BITS[l])]
    all_ = [(l, t, r.randrange(1 << WORD_BITS[l])) for t in range(121) for l in range(4, 25) for _ in range(n(6))]
    r.shuffle(all_)
    dic = [(BIG, words(every[i:i + 3000], noise_)) for i in range(0, len(every), 3000)]
    dic += [(BIG, words(all_[i:i + 3000], noise_)) for i in range(0, len(all_), 3000)]
    dic += [(BIG, words([(l, t, 0)], noise_)) for l, t in [(25, 0), (3, 0), (4, 121), (24, 120), (4, 200)] if l <= 24 and l >= 4]
    dic += [(l, dic[0][1]) for l in LIMITS + list(range(1005, 1040))]
    yield "diccionario", dic, None
    yield "paradas", [(l, stalls(i, k)) for i in (0, 7) for k in (65535, 65536, 65537, 70000) for l in (BIG,)] + [(l, stalls(7, 65537)) for l in (0, 500, 1008, 1015)], None

def records(out):
    res, at = [], 0
    while at < len(out):
        end = out.find(b"\n", at)
        if end < 0:
            res.append(out[at:]); break
        if out[at:at + 2] == b"O ":
            end += 1 + int(out[at + 2:end])
        res.append(out[at:end])
        at = end + 1
    return res

total = bad = errors = empty = produced = 0
kinds = {}
with tempfile.TemporaryDirectory(prefix="comparar-brotli") as t:
    for name, cases, originals in batches():
        path = f"{t}/casos"
        with open(path, "wb") as f:
            for limit, s in cases:
                f.write(struct.pack("<QI", limit, len(s)) + s)
        rust, blood = (subprocess.run([x, "brotli", path], capture_output=True) for x in (a.rust, a.blood))
        rr, rb = records(rust.stdout), records(blood.stdout)
        if rust.returncode or len(rr) != len(cases):
            raise SystemExit(f"la referencia falló en {name}: código {rust.returncode}, {len(rr)} de {len(cases)}\n{rust.stderr.decode()[-2000:]}")
        differing = [i for i in range(len(cases)) if i >= len(rb) or rr[i] != rb[i]]
        for i in differing[:3]:
            limit, s = cases[i]
            print(f"DISTINTO {name}[{i}] tope={limit} flujo={s[:80].hex()} ({len(s)} B)\n  rust  {rr[i][:80]!r}\n  blood {rb[i][:80] if i < len(rb) else None!r}")
        if blood.returncode or blood.stdout != rust.stdout:
            print(f"FALLO {name}: código {blood.returncode} {blood.stderr.decode()[-600:]}")
            bad += max(1, len(differing))
        if originals is not None:
            for i, d in enumerate(originals):
                assert rr[i] == b"O %d\n" % len(d) + d, f"la referencia no devuelve el original en {i}"
        total += len(cases)
        for x in rr:
            if x.startswith(b"E "):
                errors += 1
                kinds[x[2:].decode()] = kinds.get(x[2:].decode(), 0) + 1
            else:
                size = len(x) - x.index(b"\n") - 1
                produced += size
                empty += size == 0
        size = sum(len(x) for x in rr)
        print(f"  {name}: {len(cases)} casos, {size / 1e6:.1f} MB, {sum(x.startswith(b'E ') for x in rr)} errores, {len(differing)} distintos, {time.time() - t0:.0f} s", flush=True)
print(f"brotli: {total} casos, {produced / 1e6:.0f} MB decodificados, {errors} errores {kinds}, {empty} vacíos sin error, {bad} distintos, {time.time() - t0:.0f} s")
raise SystemExit(bad != 0)
