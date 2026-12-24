"""Compara `comparar crypt` (Blood) con `referencia crypt` (Rust) byte a byte.

uso: python3 -I crypt.py BLOOD RUST CARPETA_DE_PDF... [--seed 1] [--jobs 2]

Casos: primitivas (MD5, SHA-2, RC4, AES-CBC) de muchas longitudes; documentos inventados de todas las revisiones, con la
contraseña vacía bien calculada y con `/Encrypt` rotos; los PDF cifrados de las carpetas, también cortados y mutados; y
una muestra de los que no lo están.
"""
import argparse, concurrent.futures as cf, functools, hashlib, os, random, struct, subprocess, tempfile, time

# AES, solo cifrar.
def _xt(a):
    return ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 255

def _sbox():
    s = [0] * 256
    p = q = 1
    while True:
        p ^= _xt(p)
        q = (q ^ (q << 1)) & 255
        q = (q ^ (q << 2)) & 255
        q = (q ^ (q << 4)) & 255
        if q & 0x80:
            q ^= 9
        r = lambda n: ((q << n) | (q >> (8 - n))) & 255
        s[p] = q ^ r(1) ^ r(2) ^ r(3) ^ r(4) ^ 0x63
        if p == 1:
            break
    s[0] = 0x63
    return s

S = _sbox()
T0 = [(_xt(x) << 24) | (x << 16) | (x << 8) | (_xt(x) ^ x) for x in S]
T1, T2, T3 = ([((t >> n) | (t << (32 - n))) & 0xFFFFFFFF for t in T0] for n in (8, 16, 24))

def _expand(key):
    nk = 8 if len(key) >= 32 else 4
    whole = key[: len(key) // 4 * 4]
    w = [int.from_bytes(whole[4 * i:4 * i + 4], "big") if 4 * i < len(whole) else 0 for i in range(nk)]
    rcon = 1
    sub = lambda t: (S[t >> 24] << 24) | (S[t >> 16 & 255] << 16) | (S[t >> 8 & 255] << 8) | S[t & 255]
    for i in range(nk, 4 * (nk + 7)):
        t = w[i - 1]
        if i % nk == 0:
            t = sub(((t << 8) | (t >> 24)) & 0xFFFFFFFF) ^ (rcon << 24)
            rcon = _xt(rcon)
        elif nk == 8 and i % nk == 4:
            t = sub(t)
        w.append(w[i - nk] ^ t)
    return w, nk + 6

def cbc_encrypt(key, iv, data):
    w, nr = _expand(key)
    p = int.from_bytes(iv, "big")
    out = bytearray()
    for at in range(0, len(data) - 15, 16):
        x = int.from_bytes(data[at:at + 16], "big") ^ p
        a, b, c, d = (x >> 96) ^ w[0], (x >> 64 & 0xFFFFFFFF) ^ w[1], (x >> 32 & 0xFFFFFFFF) ^ w[2], (x & 0xFFFFFFFF) ^ w[3]
        for r in range(4, 4 * nr, 4):
            a, b, c, d = (
                T0[a >> 24] ^ T1[b >> 16 & 255] ^ T2[c >> 8 & 255] ^ T3[d & 255] ^ w[r],
                T0[b >> 24] ^ T1[c >> 16 & 255] ^ T2[d >> 8 & 255] ^ T3[a & 255] ^ w[r + 1],
                T0[c >> 24] ^ T1[d >> 16 & 255] ^ T2[a >> 8 & 255] ^ T3[b & 255] ^ w[r + 2],
                T0[d >> 24] ^ T1[a >> 16 & 255] ^ T2[b >> 8 & 255] ^ T3[c & 255] ^ w[r + 3],
            )
        f = lambda a, b, c, d: (S[a >> 24] << 24) | (S[b >> 16 & 255] << 16) | (S[c >> 8 & 255] << 8) | S[d & 255]
        r = 4 * nr
        p = ((f(a, b, c, d) ^ w[r]) << 96) | ((f(b, c, d, a) ^ w[r + 1]) << 64) | ((f(c, d, a, b) ^ w[r + 2]) << 32) | (f(d, a, b, c) ^ w[r + 3])
        out += p.to_bytes(16, "big")
    return bytes(out)

def rc4(key, data):
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 255
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = bytearray(data)
    for k in range(len(out)):
        i = (i + 1) & 255
        j = (j + s[i]) & 255
        s[i], s[j] = s[j], s[i]
        out[k] ^= s[(s[i] + s[j]) & 255]
    return bytes(out)

md5 = lambda b: hashlib.md5(b).digest()
PAD = bytes.fromhex("28bf4e5e4e758a4164004e56fffa01082e2e00b6d0683e802f0ca9fe6453697a")

@functools.lru_cache(maxsize=None)
def hash_r(revision, salt, user=b""):
    h = hashlib.sha256(salt + user).digest()
    if revision == 5:
        return h
    n = 0
    while True:
        e = cbc_encrypt(h[:16], h[16:32], (h + user) * 64)
        h = (hashlib.sha256, hashlib.sha384, hashlib.sha512)[sum(e[:16]) % 3](e).digest()
        n += 1
        if n >= 64 and e[-1] <= n - 32:
            return h[:32]

# Primitivas.
def primitives(r):
    out, n = [b"PRIM"], 0
    def add(kind, key, data):
        nonlocal n
        n += 1
        out.append(bytes([kind]) + struct.pack("<I", len(key)) + key + struct.pack("<I", len(data)) + data)
    for kind in range(4):
        for size in list(range(0, 300)) + [447, 448, 511, 512, 4095, 4096, 65535, 70001] + [r.randrange(300, 9000) for _ in range(60)]:
            add(kind, b"", r.randbytes(size))
    for size in list(range(1, 45)) + [128, 255, 256, 257, 300]:
        for length in (0, 1, 15, 32, 257, r.randrange(2000)):
            add(4, r.randbytes(size), r.randbytes(length))
    for kind in (5, 6):
        for size in list(range(0, 41)) + [48, 60, 64, 240, 300] + [16, 32] * 60:
            add(kind, r.randbytes(size), r.randbytes(16) + r.randbytes(r.choice([0, 1, 15, 16, 17, 31, 32, 48, 160, r.randrange(700)])))
    return b"".join(out), n

# Documentos.
def hx(b):
    return b"<" + b.hex().encode() + b">"

def name(b):
    return b"/" + b"".join(bytes([c]) if chr(c).isalnum() and c < 128 else b"#%02x" % c for c in b)

def ser(v):
    if isinstance(v, dict):
        return b"<< " + b" ".join(name(k) + b" " + ser(x) for k, x in v.items()) + b" >>"
    if isinstance(v, list):
        return b"[ " + b" ".join(ser(x) for x in v) + b" ]"
    return v

class Doc:
    def __init__(self):
        self.objs = []
        self.num = 0

    def new(self, value, raw=None, num=None, gen=0):
        if num is None:
            self.num += 1
            num = self.num
        self.objs.append((num, gen, value, raw))
        return b"%d %d R" % (num, gen)

    def bytes(self, trailer):
        out = [b"%PDF-1.7\n"]
        for num, gen, value, raw in self.objs:
            out.append(b"%d %d obj\n" % (num, gen) + ser(value))
            if raw is not None:
                out.append(b"\nstream" + (b"\r\n" if num % 3 else b"\n") + raw + b"\nendstream")
            out.append(b"\nendobj\n")
        out.append(b"trailer\n" + ser(trailer) + b"\n%%EOF\n")
        return b"".join(out)

def ascii_name(r):
    return bytes(r.choice(b"AbStdCF01 #/\x80\xc3\xa9\xe2\x82\xed\xa0\xf0\x9f\xf4\x90\xff\xc0") for _ in range(r.randrange(0, 9)))

def junk(r, d):
    return r.choice([b"null", b"true", b"false", b"0", b"1", b"-1", b"4", b"5", b"6", b"40", b"128", b"3.5", b"9223372036854775807",
                     b"-9223372036854775808", b"4294967292", b"4294967296", b"()", b"<00>", hx(r.randbytes(r.choice([15, 31, 32, 47, 48]))),
                     b"/Identity", b"/StdCF", b"/Standard", name(ascii_name(r)), b"[]", b"[ /Crypt ]", {}, {b"Name": b"/StdCF"},
                     b"%d 0 R" % r.randrange(900000, 900009), b"77 0 R", b"1 7 R"])

# El resumen de R6 cuesta en Python: las sales salen de un fondo y cada una se calcula una vez.
SALTS = [hashlib.md5(b"sal %d" % i).digest()[:8] for i in range(12)]

def encrypted_doc(r, broken):
    d = Doc()
    version, revision = r.choice([(1, 2), (1, 3), (2, 2), (2, 3), (2, 3), (2, 4), (4, 2), (4, 3), (4, 4), (4, 4), (4, 4), (5, 5), (5, 6)])
    ident = r.randbytes(r.choice([0, 1, 16, 16, 16, 32, 70]))
    enc = {b"Filter": b"/Standard", b"V": b"%d" % version, b"R": b"%d" % revision}
    metadata = True
    if version >= 4 and r.random() < .35:
        enc[b"EncryptMetadata"] = b"false"
        metadata = False
    elif r.random() < .2:
        enc[b"EncryptMetadata"] = r.choice([b"true", b"false", b"null", b"0"])
        metadata = version < 4 or enc[b"EncryptMetadata"] != b"false"
    wrong = r.random() < .08
    # Cifrado solo para los adjuntos: sin contraseña que valga, `/StmF` y `/StrF` en `Identity` abren igual.
    embedded = version == 4 and r.random() < .15
    if embedded:
        wrong = True
    # Solo la contraseña de propietario es la vacía.
    as_owner = version == 5 and r.random() < .3
    if version != 5:
        bits = 128 if version == 4 else 40
        if version == 2:
            choice = r.choice([None, 40, 48, 56, 64, 96, 128, 128, 5, 7, 16])
            if choice is not None:
                enc[b"Length"] = b"%d" % choice
                bits = choice * 8 if choice <= 16 else choice
        elif r.random() < .2:
            enc[b"Length"] = junk(r, d)
        owner = r.randbytes(r.choice([32, 32, 32, 40]))
        p = r.choice([-44, -4, 0, -3904, 4294967252, r.randrange(-2**31, 2**31), r.randrange(-2**62, 2**62)])
        length = 5 if revision == 2 else bits // 8
        data = PAD + owner[:32] + struct.pack("<I", p & 0xFFFFFFFF) + ident
        if revision >= 4 and not metadata:
            data += b"\xff" * 4
        key = md5(data)
        if revision >= 3:
            for _ in range(50):
                key = md5(key[:length])
        key = key[:length]
        if revision == 2:
            user = rc4(key, PAD)
        else:
            user = md5(PAD + ident)
            for i in range(20):
                user = rc4(bytes(b ^ i for b in key), user)
            user += r.randbytes(r.choice([16, 16, 20]))
        if wrong:
            user = bytes([user[0] ^ 1]) + user[1:]
        enc.update({b"O": hx(owner), b"U": hx(user), b"P": b"%d" % p})
    else:
        vsalt, ksalt = r.choice(SALTS), r.choice(SALTS)
        check = hash_r(revision, vsalt)
        key = r.randbytes(32)
        if wrong:
            check = bytes([check[0] ^ 1]) + check[1:]
        wrapped = cbc_encrypt(hash_r(revision, ksalt), bytes(16), key)
        enc.update({b"U": hx(check + vsalt + ksalt + r.randbytes(r.choice([0, 0, 3]))), b"UE": hx(wrapped + r.randbytes(r.choice([0, 0, 5]))),
                    b"Length": b"256", b"P": b"-4"})
        if as_owner:
            user = r.randbytes(48)
            check = hash_r(revision, vsalt, user)
            if wrong:
                check = bytes([check[0] ^ 1]) + check[1:]
            wrapped = cbc_encrypt(hash_r(revision, ksalt, user), bytes(16), key)
            enc.update({b"U": hx(user), b"O": hx(check + vsalt + ksalt), b"OE": hx(wrapped)})
    methods = {b"Identity": "identity"}
    stm = strf = "rc4"
    if version >= 4:
        good = {b"V2": "rc4", b"AESV2": "aes128"} if version == 4 else {b"AESV3": "aes256"}
        cf_dict = {}
        for n in [b"StdCF"] + [ascii_name(r) for _ in range(r.choice([0, 0, 1, 3]))]:
            cfm = r.choice(list(good) + list(good) + [b"V2", b"AESV2", b"AESV3", b"None"])
            cf_dict[n] = {b"CFM": b"/" + cfm, b"Length": b"16"}
            if n != b"Identity":
                methods[n] = good.get(cfm)
        if broken and r.random() < .06:
            for i in range(r.choice([62, 63, 64, 70])):
                cf_dict[b"F%d" % i] = {} if r.random() < .99 else b"1"
                methods[b"F%d" % i] = None
        enc[b"CF"] = cf_dict
        picks = []
        for key_name in (b"StmF", b"StrF"):
            roll = r.random()
            if roll < .7:
                pick = b"StdCF"
            elif roll < .8:
                pick = b"Identity"
            elif roll < .9:
                pick = None
            else:
                pick = r.choice(list(cf_dict) + [ascii_name(r)])
            if pick is not None:
                enc[key_name] = name(pick)
            picks.append("identity" if pick is None else methods.get(pick))
        if embedded:
            picks = []
            for key_name in (b"StmF", b"StrF"):
                if r.random() < .5:
                    enc[key_name] = b"/Identity"
                else:
                    enc.pop(key_name, None)
                picks.append("identity")
        stm, strf = picks
    if broken:
        for _ in range(r.choice([1, 1, 1, 2, 3])):
            k = r.choice(list(enc) + [b"CF", b"StmF", b"StrF", b"EncryptMetadata", b"Length"])
            roll = r.random()
            if roll < .25:
                enc.pop(k, None)
            elif roll < .7:
                enc[k] = junk(r, d)
            elif roll < .8 and isinstance(enc.get(k), dict) and enc[k]:
                inner = r.choice(list(enc[k]))
                enc[k][inner] = junk(r, d) if r.random() < .6 or not isinstance(enc[k][inner], dict) else {b"CFM": junk(r, d)}
            elif k in enc and isinstance(enc[k], bytes) and enc[k].startswith(b"<"):
                enc[k] = hx(bytes.fromhex(enc[k][1:-1].decode())[:r.choice([0, 15, 31, 32, 47])])
    # Algunos valores, indirectos.
    for k in list(enc):
        if r.random() < .08 and not (isinstance(enc[k], bytes) and enc[k].endswith(b" R")):
            enc[k] = d.new(enc[k])
    enc_ref = d.new(enc)

    def object_key(method, num, gen):
        data = key + struct.pack("<I", num)[:3] + struct.pack("<H", gen) + (b"sAlT" if method == "aes128" else b"")
        return md5(data)[: min(len(key) + 5, 16)]

    def encrypt(method, num, gen, plain):
        if method == "rc4":
            return rc4(object_key(method, num, gen), plain)
        if method not in ("aes128", "aes256"):
            return plain if method == "identity" else r.randbytes(len(plain))
        k = object_key(method, num, gen) if method == "aes128" else key
        roll = r.random()
        if roll < .05:
            return r.randbytes(r.choice([0, 1, 15, 16, 17, 31]))
        pad = 16 - len(plain) % 16
        body = plain + bytes([pad]) * pad
        if roll < .10:
            body = plain + bytes(pad)
        elif roll < .15:
            body = plain + bytes([17]) * pad
        elif roll < .20:
            body = plain + r.randbytes(pad - 1) + bytes([r.randrange(0, 18)])
        elif roll < .23:
            body = plain + bytes([32]) * (pad + 16)
        elif roll < .27:
            body = bytes([16]) * 16
        elif roll < .30:
            body = r.randbytes(16 * r.randrange(1, 4))
        iv = r.randbytes(16)
        tail = r.randbytes(r.randrange(1, 16)) if r.random() < .1 else b""
        return iv + cbc_encrypt(k, iv, body) + tail

    def plain():
        return r.randbytes(r.choice([0, 1, 5, 15, 16, 17, 31, 32, 33, r.randrange(120)]))

    def value(num, gen, depth=0):
        roll = r.random()
        if roll < .45 or depth > 3:
            return hx(encrypt(strf, num, gen, plain()))
        if roll < .55:
            return [value(num, gen, depth + 1) for _ in range(r.randrange(4))]
        if roll < .72:
            out = {ascii_name(r): value(num, gen, depth + 1) for _ in range(r.randrange(4))}
            if r.random() < .2:
                out[b"ByteRange"] = b"[0 1 2 3]"
            if r.random() < .3:
                out[b"Contents"] = value(num, gen, depth + 1)
            if r.random() < .1:
                out[b"Type"] = r.choice([b"/XRef", b"/Sig", b"9 0 R"])
            return out
        return r.choice([b"null", b"true", b"12", b"-3.5", b"/Name#20x", b"3 0 R"])

    for _ in range(r.randrange(2, 7)):
        num = d.num + 1
        d.num = num
        gen = r.choice([0, 0, 0, 1, 255, 256, 65535])
        d.new(value(num, gen), num=num, gen=gen)
    for _ in range(r.randrange(1, 7)):
        num = d.num + 1
        d.num = num
        gen = r.choice([0, 0, 0, 3, 65535])
        head = {}
        method = stm
        roll = r.random()
        if roll < .12:
            head[b"Type"] = b"/Metadata"
            if not metadata:
                method = "identity"
        elif roll < .16:
            head[b"Type"] = b"/XRef"
            method = "identity"
        if r.random() < .45:
            target = r.choice(list(methods) + [b"Identity", b"StdCF", ascii_name(r)])
            parms = {b"Name": name(target)}
            if r.random() < .15:
                parms[b"Name"] = d.new(parms[b"Name"])
            if r.random() < .15:
                parms = {} if r.random() < .5 else {b"Name": r.choice([b"3", b"(x)", b"null"]), b"K": b"1"}
                target = b"Identity"
            form = r.randrange(5)
            named = False
            if form == 0:
                head[b"Filter"], head[b"DecodeParms"], named = b"/Crypt", parms, True
            elif form == 1:
                head[b"Filter"], head[b"DecodeParms"], named = [b"/Crypt", b"/FlateDecode"], [parms, b"null"], True
            elif form == 2:
                head[b"Filter"], head[b"DecodeParms"], named = [b"/Fl", b"/Crypt"], [b"null", parms], True
            elif form == 3:
                head[b"Filter"] = r.choice([b"/Crypt", b"[ /Crypt ]"])
                target, named = b"Identity", True
            else:
                head[b"Filter"] = r.choice([b"/FlateDecode", b"/AHx", b"[ ]", b"null"])
            if named and method == stm and head.get(b"Type") != b"/XRef" and not (head.get(b"Type") == b"/Metadata" and not metadata):
                method = methods.get(target)
            if broken and r.random() < .5:
                k = r.choice([b"Filter", b"DecodeParms"])
                head[k] = r.choice([junk(r, d), [junk(r, d)], [junk(r, d), junk(r, d)], [b"/Crypt"] * r.choice([31, 32, 33]),
                                    [b"/Crypt", b"900001 0 R"], d.new(junk(r, d))])
            elif r.random() < .15:
                k = r.choice([b"Filter", b"DecodeParms"])
                if k in head:
                    head[k] = d.new(head[k])
        if r.random() < .2:
            head[b"Extra"] = hx(encrypt(strf, num, gen, plain()))
        raw = encrypt(method, num, gen, r.randbytes(r.choice([0, 1, 16, 33, r.randrange(400)])))
        length = len(raw) + (r.choice([1, 2, -1, -5, 16]) if r.random() < .08 else 0)
        head[b"Length"] = b"%d" % length
        if r.random() < .1:
            head[b"Length"] = d.new(head[b"Length"])
        d.new(head, raw, num=num, gen=gen)
        # La misma cabeza con otro número de generación: lo guardado va por número.
        if r.random() < .08:
            d.new(head, r.randbytes(len(raw)), num=num, gen=gen ^ 1)
    trailer = {b"Encrypt": enc_ref if r.random() < .9 else enc, b"ID": [hx(ident), hx(ident)]}
    if r.random() < .06 or broken and r.random() < .25:
        k = r.choice([b"Encrypt", b"ID"])
        trailer[k] = r.choice([junk(r, d), [], [b"1"], [b"900002 0 R"], [d.new(hx(ident))], d.new([hx(ident)]), None])
        if trailer[k] is None:
            del trailer[k]
    return d.bytes(trailer)

def overlapping(r, method):
    """Flujos que se solapan: el tope de lo guardado salta."""
    d = Doc()
    ident = r.randbytes(16)
    owner = r.randbytes(32)
    data = PAD + owner + struct.pack("<I", 0xFFFFFFD4) + ident
    key = md5(data)
    for _ in range(50):
        key = md5(key[:16])
    user = md5(PAD + ident)
    for i in range(20):
        user = rc4(bytes(b ^ i for b in key), user)
    enc = {b"Filter": b"/Standard", b"V": b"4", b"R": b"4", b"O": hx(owner), b"U": hx(user + bytes(16)), b"P": b"-44",
           b"CF": {b"StdCF": {b"CFM": b"/" + method}}, b"StmF": b"/StdCF"}
    ref = d.new(enc)
    size = 600_000
    for i in range(8):
        d.new({b"Length": b"%d" % (size - 20000 * r.randrange(3))}, r.randbytes(40))
    d.new({b"Length": b"%d" % size}, r.randbytes(size))
    d.new({b"Length": b"10"}, r.randbytes(10))
    return d.bytes({b"Encrypt": ref, b"ID": [hx(ident)]})

def mutate(r, data):
    b = bytearray(data)
    at = b.find(b"Standard")
    for _ in range(r.choice([1, 1, 2, 4, 12])):
        if at >= 0 and r.random() < .7:
            i = max(0, min(len(b) - 1, at + r.randrange(-250, 350)))
        else:
            i = r.randrange(len(b))
        roll = r.random()
        if roll < .4:
            b[i] = r.choice(b"0123456789/<>[]() R")
        elif roll < .7:
            b[i] = r.getrandbits(8)
        elif roll < .85:
            del b[i:i + r.randint(1, 6)]
        else:
            b[i:i] = r.choice([b" 0 ", b" null ", b"<>", b" 900003 0 R ", b"#80", b"9"])
    if r.random() < .15:
        del b[r.randrange(1, len(b)):]
    return bytes(b)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="*")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--docs", type=int, default=1100)
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    real, plain = [], []
    for folder in a.pdf:
        for base, _, files in os.walk(folder):
            for f in sorted(files):
                path = os.path.join(base, f)
                if f.endswith(".pdf") and os.path.getsize(path) <= 4e6:
                    with open(path, "rb") as h:
                        (real if b"/Encrypt" in h.read() else plain).append(path)
    real.sort()
    plain.sort()
    with tempfile.TemporaryDirectory(prefix="crypt") as t:
        jobs = []
        def put(kind, data, label=None):
            path = os.path.join(t, "%05d-%s" % (len(jobs), kind))
            with open(path, "wb") as h:
                h.write(data)
            jobs.append((kind, path, label or path))
        prim, nprim = primitives(r)
        put("primitivas", prim)
        for i in range(a.docs):
            put("inventado" if i % 2 == 0 else "roto", encrypted_doc(r, i % 2 == 1))
        for method in (b"V2", b"AESV2"):
            put("solapado", overlapping(r, method))
        for path in real:
            jobs.append(("real", path, path))
        small = [f for f in real if os.path.getsize(f) < 200_000]
        for i in range(300 if small else 0):
            f = small[i % len(small)]
            with open(f, "rb") as h:
                data = h.read()
            put("cortado" if i % 6 == 0 else "mutado", data[: r.randrange(1, len(data))] if i % 6 == 0 else mutate(r, data))
        for path in r.sample(plain, min(60, len(plain))):
            jobs.append(("sin-cifrar", path, path))

        def run(job):
            kind, path, label = job
            out = []
            for binary in (a.blood, a.rust):
                try:
                    x = subprocess.run([binary, "crypt", path], capture_output=True, timeout=60)
                    out.append((x.returncode, x.stdout, x.stderr))
                except subprocess.TimeoutExpired:
                    out.append(("plazo", b"", b""))
            return job, out

        bad = lines = errors = opened = panics = 0
        counts, texts, keep = {}, set(), []
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for (kind, path, label), ((cb, ob, eb), (cr, orr, er)) in ex.map(run, jobs):
                counts[kind] = counts.get(kind, 0) + 1
                lines += orr.count(b"\n")
                opened += orr.startswith(b"cifrado")
                errors += orr.count(b"E ")
                for line in orr.split(b"\n"):
                    if b"E " in line:
                        texts.add(line[line.index(b"E ") + 2:][:40])
                if cr == 101 and cb != 0:
                    panics += 1
                    continue
                if ob != orr or cb != 0 or cr != 0:
                    bad += 1
                    if bad <= 10:
                        x, y = ob.split(b"\n"), orr.split(b"\n")
                        i = next((i for i in range(min(len(x), len(y))) if x[i] != y[i]), min(len(x), len(y)))
                        saved = os.path.join(tempfile.gettempdir(), "crypt-distinto-%d" % bad)
                        with open(path, "rb") as h, open(saved, "wb") as g:
                            g.write(h.read())
                        print("DISTINTO", cb, cr, saved, label, "linea", i, "\n  blood", x[i:i + 1], eb[-300:], "\n  rust ", y[i:i + 1], er[-300:])
        total = len(jobs) - 1 + nprim
        print(f"{total} casos ({nprim} primitivas; {', '.join(f'{v} {k}' for k, v in counts.items())}), {opened} abiertos, "
              f"{lines} lineas, {errors} errores, {len(texts)} textos distintos, {panics} panicos en Rust, {bad} distintos, {time.time() - t0:.0f} s")
        raise SystemExit(bad != 0)

main()
