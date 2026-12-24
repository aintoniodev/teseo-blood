"""Compara `comparar charstrings` (Blood) con `referencia charstrings` (Rust) byte a byte.

uso: python3 -I charstrings.py BLOOD RUST [CORPUS] [--seed 1] [--scale 1.0] [--keep]

CORPUS tiene `conforme`, `hostil` y `reales` con PDF (por defecto, los de la arena); solo se leen.

Casos: todos los programas CFF, Type 1 y OpenType-CFF incrustados en esos PDF, con todos sus glifos; CFF y Type 1
generados que pasan por todos los operadores y formatos, con los topes de pasos justo en el límite; cortes y mutaciones
de unos y otros; todas las tablas; fuentes sin incrustar con descriptores, codificaciones y anchuras al azar; y los CMap
`ToUnicode` de los PDF, generados y mutados.
"""
import argparse, concurrent.futures as cf, hashlib, os, random, re, struct, subprocess, tempfile, time, zlib, base64

CORPUS = "/tmp/teseo-blood/arena/pdf-arena/out"


def blob(b):
    return struct.pack("<I", len(b)) + b


def short(b):
    return struct.pack("<H", len(b)) + b


def case(kind, body):
    return kind + blob(body)


def font_case(data, names, limit=1 << 20):
    return case(b"F", struct.pack("<II", limit, len(names)) + b"".join(short(n[:200]) for n in names) + data)


# ------------------------------------------------------------------ PDF


def decode(head, raw):
    """Deshace los filtros que se ven en la cabecera del flujo, en su orden."""
    found = re.findall(rb"/(FlateDecode|Fl|ASCII85Decode|A85|ASCIIHexDecode|AHx)\b", head)
    for f in found:
        if f in (b"FlateDecode", b"Fl"):
            raw = zlib.decompressobj().decompress(raw, 8 << 20)
        elif f in (b"ASCII85Decode", b"A85"):
            text = raw.strip()
            if text.endswith(b"~>"):
                text = text[:-2]
            raw = base64.a85decode(text, ignorechars=b" \t\r\n\0")
        else:
            raw = bytes.fromhex(re.sub(rb"[^0-9A-Fa-f]", b"", raw.split(b">")[0]).decode())
    return raw


def kind_of(data):
    if data[:4] == b"OTTO":
        return "otf"
    if data[:4] in (b"\0\1\0\0", b"true", b"ttcf"):
        return "otf" if b"CFF " in data[:600] else None
    if data[:2] == b"\x01\x00" and len(data) > 8 and 4 <= data[2] <= 8 and 1 <= data[3] <= 4:
        return "cff"
    if (data[:2] == b"%!" or data[:2] == b"\x80\x01") and b"eexec" in data[:20000]:
        return "t1"
    return None


def scan(root):
    """Programas de fuente y CMap, sin repetir y en orden fijo."""
    fonts, cmaps = {}, {}
    for folder in ("conforme", "hostil", "reales"):
        base = os.path.join(root, folder)
        names = sorted(os.path.join(r, f) for r, _, fs in os.walk(base) for f in fs if f.endswith(".pdf"))
        for path in names:
            with open(path, "rb") as h:
                data = h.read()
            for m in re.finditer(rb"stream\r?\n", data):
                if data[m.start() - 3 : m.start()] == b"end":
                    continue
                end = data.find(b"endstream", m.end())
                if end < 0:
                    break
                head = data[max(0, m.start() - 600) : m.start()]
                head = head[head.rfind(b" obj") + 1 :]
                if any(k in head for k in (b"/Subtype/Image", b"/Subtype /Image", b"/ObjStm", b"/XRef")):
                    continue
                try:
                    raw = decode(head, data[m.end() : end])
                except (zlib.error, ValueError):
                    continue
                kind = kind_of(raw)
                if kind:
                    fonts.setdefault(hashlib.sha1(raw).digest(), (kind, raw))
                elif b"beginbfchar" in raw[:1 << 20] or b"beginbfrange" in raw[:1 << 20]:
                    cmaps.setdefault(hashlib.sha1(raw).digest(), raw)
    return list(fonts.values()), list(cmaps.values())


# ------------------------------------------------------------------ nombres de un programa


def index_at(d, pos):
    count = int.from_bytes(d[pos : pos + 2], "big")
    if count == 0:
        return [], pos + 2
    size = d[pos + 2]
    if not 1 <= size <= 4:
        raise ValueError
    offsets = [int.from_bytes(d[pos + 3 + i * size : pos + 3 + (i + 1) * size], "big") for i in range(count + 1)]
    base = pos + 3 + (count + 1) * size - 1
    return [d[base + a : base + b] for a, b in zip(offsets, offsets[1:])], base + offsets[-1]


def cff_names(d):
    try:
        _, pos = index_at(d, d[2])
        _, pos = index_at(d, pos)
        strings, _ = index_at(d, pos)
        return strings[:700]
    except (ValueError, IndexError):
        return []


def t1_names(d):
    at = d.find(b"eexec")
    if at < 0:
        return []
    rest = d[at + 5 :].lstrip(b" \t\r\n\0\x0c")
    if rest[:1] == b"\x80":
        rest = rest[6:]
    if re.fullmatch(rb"[0-9A-Fa-f]{4}", rest[:4]):
        digits = re.sub(rb"[^0-9A-Fa-f]", b"", rest[:400000])
        rest = bytes.fromhex(digits[: len(digits) & ~1].decode())
    plain = crypt(rest[:40000], 55665, decrypting=True)[4:]
    found = re.findall(rb"/([^\s/\[\]{}()<>%]{1,40})", plain)
    found += re.findall(rb"/([^\s/\[\]{}()<>%]{1,40})", d[:at])
    return list(dict.fromkeys(found))[:700]


COMMON = [b".notdef", b"space", b"A", b"a", b"Aacute", b"acute", b"zero", b"ffi", b"", b"nada", b"\xff\x00", b"A" * 127, b"B" * 128]


def names_of(kind, data, cache={}):
    key = (kind, data)
    if key not in cache:
        cache[key] = find_names(kind, data)
    return cache[key]


def find_names(kind, data):
    if kind == "t1":
        own = t1_names(data)
    elif kind == "otf":
        at = data.find(b"\x01\x00\x04")
        own = cff_names(data[at:]) if at >= 0 else []
    else:
        own = cff_names(data)
    return own + COMMON


# ------------------------------------------------------------------ CFF generado


def num2(r, v=None):
    """Un operando de charstring Type 2, en cualquiera de sus formas."""
    if v is None:
        k = r.random()
        if k < 0.55:
            v = r.randint(-107, 107)
        elif k < 0.75:
            v = r.choice((r.randint(108, 1131), -r.randint(108, 1131)))
        elif k < 0.85:
            v = r.randint(-32768, 32767)
        elif k < 0.95:
            return b"\xff" + r.getrandbits(32).to_bytes(4, "big")
        else:
            v = r.choice((0, 1, -1, 2, 3, 5, 6, 31, 32, -32768, 32767))
    if -107 <= v <= 107:
        return bytes([v + 139])
    if 108 <= v <= 1131:
        v -= 108
        return bytes([247 + v // 256, v % 256])
    if -1131 <= v <= -108:
        v = -v - 108
        return bytes([251 + v // 256, v % 256])
    return b"\x1c" + struct.pack(">h", max(-32768, min(32767, v)))


def esc(b):
    return bytes([12, b])


def bias(n):
    return 107 if n < 1240 else 1131 if n < 33900 else 32768


def nums(r, n):
    return b"".join(num2(r) for _ in range(n))


def type2_piece(r, ctx, depth):
    """Un trozo de programa: un operador con sus argumentos, casi siempre bien formados."""
    k = r.randrange(24)
    wrong = r.random() < 0.02
    extra = lambda n: max(0, n + r.choice((-1, 1, 2))) if wrong else n
    if k == 0:
        return nums(r, extra(2)) + b"\x15"
    if k == 1:
        return nums(r, extra(1)) + bytes([r.choice((4, 22))])
    if k == 2:
        return nums(r, extra(2 * r.randint(1, 4))) + b"\x05"
    if k == 3:
        return nums(r, r.randint(1, 7)) + bytes([r.choice((6, 7))])
    if k == 4:
        return nums(r, extra(6 * r.randint(1, 3))) + b"\x08"
    if k == 5:
        return nums(r, extra(6 * r.randint(0, 2) + 2)) + b"\x18"
    if k == 6:
        return nums(r, extra(2 * r.randint(0, 3) + 6)) + b"\x19"
    if k == 7:
        return nums(r, extra(4 * r.randint(1, 3) + r.randint(0, 1))) + bytes([r.choice((26, 27))])
    if k == 8:
        return nums(r, extra(4 * r.randint(1, 3) + r.randint(0, 1))) + bytes([r.choice((30, 31))])
    if k == 9:
        which = r.choice((34, 35, 36, 37))
        return nums(r, extra({34: 7, 35: 13, 36: 9, 37: 11}[which])) + esc(which)
    if k == 10:
        n = r.randint(1, 6)
        ctx["stems"] += n
        return nums(r, 2 * n + (r.random() < 0.1)) + bytes([r.choice((1, 3, 18, 23))])
    if k == 11:
        n = r.choice((0, 0, 1, 3, 9))
        ctx["stems"] += n
        mask = bytes(r.getrandbits(8) for _ in range((ctx["stems"] + 7) // 8))
        return nums(r, 2 * n) + bytes([r.choice((19, 20))]) + mask
    if k == 12 and depth < 3:
        which = r.choice(("g", "l"))
        total = ctx["g" + "count"] if which == "g" else ctx["lcount"]
        if total:
            i = r.randrange(total) if r.random() > 0.03 else r.choice((-1, total, total + 5))
            return num2(r, i - bias(total)) + bytes([29 if which == "g" else 10])
        return bytes([29 if which == "g" else 10]) if r.random() < 0.1 else b""
    if k == 13:
        # Aritmética; el resultado se gasta en un movimiento.
        op = r.choice((3, 4, 10, 11, 12, 15, 24))
        a = r.choice((num2(r), num2(r, 0), num2(r, 0) + num2(r, 0) + esc(12), num2(r, 1) + num2(r, 0) + esc(12)))
        return num2(r) + a + num2(r) + esc(op) + num2(r) + b"\x15"
    if k == 14:
        return num2(r) + num2(r) + esc(r.choice((5, 9, 14, 26))) + b"\x15"
    if k == 15:
        where = num2(r, r.choice((0, 1, 2, 17, 30, 31, -1)) if r.random() > 0.04 else r.choice((32, 200)))
        return num2(r) + where + esc(20) + num2(r) + where + esc(21) + b"\x15"
    if k == 16:
        return nums(r, 4) + esc(22) + num2(r) + b"\x15"
    if k == 17:
        return esc(23) + esc(23) + b"\x15"
    if k == 18:
        return num2(r) + esc(27) + b"\x15"
    if k == 19:
        return nums(r, 2) + esc(28) + b"\x15"
    if k == 20:
        n = r.randint(1, 6)
        i = r.randrange(n) if r.random() > 0.05 else r.choice((-3, n, n + 1))
        return nums(r, n) + num2(r, i) + esc(29) + num2(r) + b"\x15"
    if k == 21:
        n = r.randint(0, 6)
        count = r.choice((n, n, n, 0, -2)) if r.random() > 0.04 else n + 9
        return nums(r, n) + num2(r, count) + num2(r) + esc(30) + bytes([r.choice((5, 6))])
    if k == 22:
        return num2(r) + num2(r) + esc(18) + bytes([r.choice((5, 7, 21))])
    if k == 23:
        return r.choice((esc(r.randrange(256)), bytes([r.choice((0, 2, 9, 13, 15, 16, 17))]), b"\x0b", b"\x0e"))
    return b""


def type2_program(r, ctx, depth=0, subr=False):
    out = b""
    if not subr and r.random() < 0.5:
        out += num2(r)
    ctx = dict(ctx, stems=0)
    if not subr:
        out += nums(r, 2) + b"\x15"
    for _ in range(r.randint(0, 5) if subr else r.randint(0, 25)):
        out += type2_piece(r, ctx, depth)
    if subr:
        return out + (b"\x0b" if r.random() < 0.8 else b"")
    k = r.random()
    if k < 0.12:
        out += nums(r, 2) + num2(r, r.randint(0, 255)) + num2(r, r.randint(0, 255)) + b"\x0e"
    elif k < 0.9:
        out += b"\x0e"
    return out


def real(r):
    """Un operando real de DICT en BCD, con todos los nibbles posibles."""
    k = r.random()
    if k < 0.6:
        text = r.choice(("0.001", "-0.001", "1", "0", "1E-3", "2.5E2", "0.000976562", "-.5", "1000"))
    elif k < 0.7:
        text = "".join(r.choice("0123456789.-E") for _ in range(r.randint(1, 20)))
    elif k < 0.75:
        text = "9" * r.choice((60, 63, 64, 65, 66, 80))
    else:
        text = str(r.uniform(-1e4, 1e4))
    nib = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "E" and text[i + 1 : i + 2] == "-":
            nib.append(12)
            i += 2
            continue
        nib.append({".": 10, "E": 11, "-": 14}.get(c.upper(), None) if not c.isdigit() else int(c))
        i += 1
    nib = [n for n in nib if n is not None]
    if r.random() < 0.05:
        nib.insert(r.randrange(len(nib) + 1), 13)
    nib.append(15)
    if len(nib) % 2:
        nib.append(15)
    return b"\x1e" + bytes(nib[i] * 16 + nib[i + 1] for i in range(0, len(nib), 2))


def dint(v):
    return b"\x1d" + struct.pack(">i", v)


def dnum(r, v):
    """Un entero de DICT en una de sus formas."""
    k = r.random()
    if -107 <= v <= 107 and k < 0.5:
        return bytes([v + 139])
    if 108 <= abs(v) <= 1131 and k < 0.5:
        return num2(r, v)
    if -32768 <= v <= 32767 and k < 0.7:
        return b"\x1c" + struct.pack(">h", v)
    return dint(v)


def index(items, size=None):
    if not items:
        return b"\0\0"
    total = sum(map(len, items)) + 1
    need = max(1, (total.bit_length() + 7) // 8)
    size = max(size or need, need)
    offsets, at = [1], 1
    for x in items:
        at += len(x)
        offsets.append(at)
    return struct.pack(">HB", len(items), size) + b"".join(o.to_bytes(size, "big") for o in offsets) + b"".join(items)


def matrix_dict(r):
    if r.random() < 0.6:
        return b""
    vals = [r.choice((real(r), dnum(r, r.randint(-2, 2)))) for _ in range(r.choice((6, 6, 6, 5, 7)))]
    return b"".join(vals) + esc(7)


def make_cff(r, shape=None):
    """Una CFF entera. Devuelve el programa y los nombres que se le preguntan."""
    cid = r.random() < 0.3
    nglyphs = r.choice((1, 2, 5, 12, 30, 30, 60, 231, 300)) if r.random() < 0.97 else r.choice((0, 400))
    custom = [bytes(r.choice(b"abcdefgXY.") for _ in range(r.randint(0, 8))) for _ in range(r.choice((0, 3, 20)))]
    if r.random() < 0.1:
        custom += [b"n" * 127, b"m" * 128]
    ngsubrs = r.choice((0, 0, 1, 4, 12, 1239, 1240, 1300)) if r.random() < 0.97 else r.choice((33899, 33900))
    nlsubrs = r.choice((0, 0, 1, 4, 12, 1240, 200)) if r.random() < 0.97 else 33900
    ctx = {"gcount": ngsubrs, "lcount": nlsubrs, "stems": 0}

    def subrs(n):
        few = [type2_program(r, ctx, 1, True) for _ in range(min(n, 24))]
        return [few[i % len(few)] for i in range(n)]

    gsubrs = subrs(ngsubrs)
    lsubrs = subrs(nlsubrs)
    # Unos pocos programas repetidos: solo se piden los primeros 80 glifos.
    few = [type2_program(r, ctx) for _ in range(min(nglyphs, 24))]
    glyphs = [few[i % len(few)] for i in range(nglyphs)]
    for i in range(nglyphs):
        if r.random() < 0.05:
            glyphs[i] = r.choice((b"", b"\x0e", bytes(r.getrandbits(8) for _ in range(r.randint(1, 30)))))

    def sid():
        return r.choice((r.randint(0, 390), r.randint(391, 391 + max(0, len(custom) - 1)), r.randint(0, 420), 34, 124, 194))

    # charset
    predefined = r.choice((None, None, None, 0, 0, 1, 2)) if r.random() < 0.4 else None
    fmt = r.choice((0, 1, 2)) if r.random() < 0.97 else r.choice((3, 255))
    charset = bytes([fmt])
    left = max(0, nglyphs - 1)
    while left > 0:
        if fmt == 0:
            charset += struct.pack(">H", sid())
            left -= 1
        else:
            first = sid() if r.random() < 0.9 else 65530
            n = r.randint(1, max(1, min(left + 3, 255 if fmt == 1 else 1000)))
            charset += struct.pack(">H", first) + ((n - 1).to_bytes(1 if fmt == 1 else 2, "big"))
            left -= n
    # encoding
    enc_fmt = r.choice((0, 0, 1, 1))
    supplement = r.random() < 0.3
    encoding = bytes([enc_fmt | (0x80 if supplement else 0)])
    entries = [bytes([r.randint(0, 255)]) + (bytes([r.choice((0, 3, 9, 255))]) if enc_fmt == 1 else b"") for _ in range(r.choice((0, 1, 5, 40)))]
    encoding += bytes([len(entries)]) + b"".join(entries)
    if supplement:
        extra = r.randint(0, 6)
        encoding += bytes([extra]) + b"".join(bytes([r.randint(0, 255)]) + struct.pack(">H", sid()) for _ in range(extra))
    enc_offset = r.choice((None, None, 0, 1, -1, -1, -1))
    # FDSelect y FDArray
    nfd = r.choice((1, 2, 3, 3, 0)) if r.random() < 0.98 else r.choice((256, 257))
    sel_fmt = r.choice((0, 3, 3)) if r.random() < 0.97 else 2
    select = bytes([sel_fmt])
    if sel_fmt == 3:
        ranges = sorted(r.sample(range(1, max(2, nglyphs)), min(r.randint(0, 4), max(0, nglyphs - 1))))
        bounds = [0] + ranges + [nglyphs if r.random() < 0.9 else r.choice((0, nglyphs + 9, nglyphs // 2))]
        select += struct.pack(">H", len(bounds) - 1)
        for a, b in zip(bounds, bounds[1:]):
            select += struct.pack(">HB", a, r.randint(0, max(0, nfd))) + b""
        select += struct.pack(">H", bounds[-1])
    else:
        select += bytes(r.randint(0, max(0, min(nfd, 255))) for _ in range(nglyphs))

    def private_body(with_subrs, lsize):
        body = b""
        if r.random() < 0.7:
            body += r.choice((dnum(r, r.randint(-500, 1500)), real(r))) + b"\x14"
        if r.random() < 0.7:
            body += r.choice((dnum(r, r.randint(-500, 1500)), real(r))) + b"\x15"
        if with_subrs:
            # El desplazamiento de las subrutinas locales cuenta desde el diccionario privado.
            body += dint(len(body) + 6) + b"\x13"
        return body

    top_matrix = matrix_dict(r)
    fd_matrices = [matrix_dict(r) for _ in range(nfd)]
    privates = []
    for _ in range(nfd if cid else 1):
        has = nlsubrs > 0 and r.random() < 0.85
        privates.append((private_body(has, 0), index(lsubrs) if has else b""))
    ctype = r.choice((b"", b"", b"", dnum(r, 2) + esc(6))) if r.random() < 0.97 else dnum(r, 1) + esc(6)
    header = bytes([1, 0, 4, r.randint(1, 4)])
    if r.random() < 0.02:
        header = bytes([r.choice((0, 2)), 0, 4, 1])
    name_index = index([b"Gen"])
    strings = index(custom, r.choice((None, 1, 2, 4)))
    gindex = index(gsubrs, r.choice((None, None, 4)))
    cindex = index(glyphs, r.choice((None, None, 3)))

    def top(at):
        body = ctype + top_matrix
        if cid:
            body += dnum(r, 0) + dnum(r, 0) + dnum(r, 0) + esc(30)
        body += dint(at["chars"]) + b"\x11"
        if predefined is not None:
            body += dint(predefined) + b"\x0f"
        else:
            body += dint(at["charset"]) + b"\x0f"
        if cid:
            if "noarray" not in flags:
                body += dint(at["fdarray"]) + esc(36)
            if "noselect" not in flags:
                body += dint(at["select"]) + esc(37)
        else:
            if enc_offset is not None:
                body += dint(at["encoding"] if enc_offset == -1 else enc_offset) + b"\x10"
            if "noprivate" not in flags:
                body += dint(len(privates[0][0])) + dint(at["privates"][0]) + b"\x12"
        return body

    flags = set()
    if r.random() < 0.03:
        flags.add(r.choice(("noarray", "noselect", "noprivate")))
    names = ("chars", "charset", "encoding", "select", "fdarray")
    state = r.getstate()
    zero = {k: 0 for k in names}
    zero["privates"] = [0] * len(privates)
    size = len(top(zero))
    at = dict(zero)
    pos = len(header) + len(name_index) + len(index([b"\0" * size])) + len(strings) + len(gindex)
    tail = b""
    for key, part in (("chars", cindex), ("charset", charset), ("encoding", encoding), ("select", select)):
        at[key] = pos + len(tail)
        tail += part
    offsets = []
    for body, local in privates:
        offsets.append(pos + len(tail))
        tail += body + local
    at["privates"] = offsets
    if cid:
        dicts = []
        for i in range(nfd):
            body, _ = privates[i % len(privates)]
            dicts.append(fd_matrices[i] + dint(len(body)) + dint(offsets[i % len(privates)]) + b"\x12")
        at["fdarray"] = pos + len(tail)
        tail += index(dicts)
    r.setstate(state)
    body = top(at)
    assert len(body) == size
    program = header + name_index + index([body]) + strings + gindex + tail
    return program, custom + COMMON + [b"B", b"C", b"exclam"]


def simple_cff(glyphs, gsubrs=(), lsubrs=()):
    """Una CFF mínima con nombres, para programas escritos a mano."""
    header = bytes([1, 0, 4, 2])
    name_index, strings, gindex, cindex = index([b"x"]), b"\0\0", index(list(gsubrs)), index(list(glyphs))
    charset = b"\x02" + struct.pack(">HH", 1, max(0, len(glyphs) - 2))
    size = 6 + 6 + 11
    start = len(header) + len(name_index) + len(index([b"\0" * size])) + len(strings) + len(gindex)
    private = dint(12) + b"\x13" if lsubrs else b""
    local = b""
    if lsubrs:
        private = dint(6) + b"\x13"
        local = index(list(lsubrs))
    chars_at, set_at = start, start + len(cindex)
    priv_at = set_at + len(charset)
    body = dint(chars_at) + b"\x11" + dint(set_at) + b"\x0f" + dint(len(private)) + dint(priv_at) + b"\x12"
    return header + name_index + index([body]) + strings + gindex + cindex + charset + private + local


def sfnt_around(cff, r):
    tables = [(b"CFF ", cff)]
    if r.random() < 0.15:
        tables = r.choice(([(b"glyf", cff)], [(b"CFF ", cff[: len(cff) // 2])], [(b"head", b""), (b"CFF ", cff)]))
    head = r.choice((b"OTTO", b"OTTO", b"\0\1\0\0", b"true")) + struct.pack(">HHHH", len(tables), 0, 0, 0)
    pos = len(head) + 16 * len(tables)
    records, body = b"", b""
    for tag, data in tables:
        records += tag + struct.pack(">III", 0, pos + len(body), len(data))
        body += data
    return head + records + body


def type2_limits():
    """Topes justo en el límite: pasos, pila y anidamiento."""
    out = []
    steps = 1 << 19
    for extra in (-1, 0, 1):
        out.append(simple_cff([b"\x0e", b"\x01" * (steps - 1 + extra) + b"\x0e"]))
    for depth in (9, 10, 11):
        subrs = [bytes([(i + 1) - 107 + 139, 29, 11]) for i in range(depth - 1)] + [b"\x0b"]
        out.append(simple_cff([b"\x0e", bytes([139 - 107, 29, 14])], gsubrs=subrs))
    # Bomba de subrutinas: cada nivel llama ocho veces al siguiente.
    subrs = [bytes([(i + 1) - 107 + 139, 29]) * 8 + b"\x0b" for i in range(9)] + [b"\x01\x0b"]
    out.append(simple_cff([b"\x0e", bytes([139 - 107, 29]) * 8 + b"\x0e"], gsubrs=subrs))
    for n in (512, 513, 514):
        out.append(simple_cff([b"\x0e", bytes([140]) * n + b"\x0e"]))
        out.append(simple_cff([b"\x0e", bytes([140]) * n + b"\x05\x0e"]))
    # Puntos por glifo, justo en el tope, de una vez y sumando las dos partes de un `seac`.
    lines = lambda n: b"".join(bytes([140]) * (2 * min(256, n - i)) + b"\x05" for i in range(0, n, 256))
    for n in (65534, 65535, 65536):
        out.append(simple_cff([b"\x0e", bytes([139, 139, 21]) + lines(n) + b"\x0e"]))
        half = bytes([139, 139, 21]) + lines(n // 2) + b"\x0e"
        seac = bytes([140, 140]) + num2(random.Random(0), 65) + num2(random.Random(0), 66) + b"\x0e"
        out.append(simple_cff([b"\x0e"] + [half] * 40 + [seac]))
    # DICT con más operandos de la cuenta.
    for n in (48, 49):
        body = bytes([139]) * n + b"\x11"
        out.append(bytes([1, 0, 4, 1]) + index([b"x"]) + index([body]) + b"\0\0\0\0")
    # seac que se llama a sí mismo y a un glifo que no está.
    seac = bytes([140, 140, 171, 173, 14])
    out.append(simple_cff([b"\x0e"] + [seac] * 80))
    return out


# ------------------------------------------------------------------ Type 1 generado


def crypt(data, r, decrypting=False):
    out = bytearray(len(data))
    for i, p in enumerate(data):
        c = p ^ (r >> 8)
        out[i] = c
        r = (((p if decrypting else c) + r) * 52845 + 22719) & 0xFFFF
    return bytes(out)


def num1(r, v=None):
    if v is None:
        k = r.random()
        v = r.randint(-107, 107) if k < 0.6 else r.randint(-1131, 1131) if k < 0.85 else r.randint(-2**31, 2**31 - 1) if k < 0.9 else r.randint(-5000, 5000)
    if -107 <= v <= 107:
        return bytes([v + 139])
    if 108 <= v <= 1131:
        v -= 108
        return bytes([247 + v // 256, v % 256])
    if -1131 <= v <= -108:
        v = -v - 108
        return bytes([251 + v // 256, v % 256])
    return b"\xff" + struct.pack(">i", v)


def n1(r, n):
    return b"".join(num1(r) for _ in range(n))


def call_other(r, args, number):
    return b"".join(args) + num1(r, len(args)) + num1(r, number) + esc(16)


def flex(r):
    out = call_other(r, [], 1)
    points = 7 if r.random() > 0.04 else r.choice((0, 6, 8, 9))
    for _ in range(points):
        move = r.choice((n1(r, 2) + b"\x15", num1(r) + b"\x16", num1(r) + b"\x04"))
        out += move + call_other(r, [], 2)
    out += call_other(r, [num1(r, 50), num1(r), num1(r)][: r.choice((3, 3, 3, 1, 0))], 0)
    out += esc(17) + esc(17) + esc(33)
    return out


def type1_piece(r, nsubrs, depth):
    k = r.randrange(16)
    wrong = r.random() < 0.02
    extra = lambda n: max(0, n + r.choice((-1, 1, 2))) if wrong else n
    if k == 0:
        return n1(r, extra(2)) + b"\x15"
    if k == 1:
        return n1(r, extra(1)) + bytes([r.choice((4, 22, 6, 7))])
    if k == 2:
        return n1(r, extra(2)) + b"\x05"
    if k == 3:
        return n1(r, extra(6)) + b"\x08"
    if k == 4:
        return n1(r, extra(4)) + bytes([r.choice((30, 31))])
    if k == 5:
        return b"\x09"
    if k == 6:
        return n1(r, 2) + bytes([r.choice((1, 3))])
    if k == 7:
        return n1(r, 6) + esc(r.choice((1, 2))) if r.random() < 0.8 else esc(0)
    if k == 8 and depth < 3:
        if nsubrs == 0:
            return b"\x0a" if r.random() < 0.05 else b""
        i = r.randrange(nsubrs) if r.random() > 0.03 else r.choice((-1, nsubrs, nsubrs + 5))
        return num1(r, i) + b"\x0a"
    if k == 9:
        a = r.choice((num1(r), num1(r, 0), num1(r, 0) + num1(r, 0) + esc(12), num1(r, 1) + num1(r, 0) + esc(12)))
        return num1(r) + a + num1(r) + esc(12) + b"\x15"
    if k == 10:
        return flex(r)
    if k == 11:
        # Sustitución de hints: `subr# 1 3 callothersubr pop callsubr`.
        if not nsubrs or depth >= 3:
            return b""
        return call_other(r, [num1(r, r.randrange(nsubrs))], 3) + esc(17) + b"\x0a"
    if k == 12:
        n = r.randint(0, 3)
        tail = r.choice((b"\x05", b"\x15", b"")) if n == 2 or r.random() < 0.03 else b""
        return call_other(r, [num1(r) for _ in range(n)], r.choice((3, 4, 12, 13, 99, -1))) + esc(17) * n + tail
    if k == 13:
        return n1(r, 2) + esc(33)
    if k == 14 and r.random() < 0.3:
        return r.choice((esc(r.randrange(256)), bytes([r.choice((0, 2, 15, 17, 23, 29))]), b"\x0b", b"\x0e", esc(17) + b"\x05", num1(r, r.choice((0, 2, 9))) + num1(r, r.choice((0, 1, 2))) + esc(16)))
    if k == 15:
        return num1(r) + num1(r) + esc(12) + num1(r) + b"\x05"
    return b""


def type1_program(r, nsubrs, depth=0, subr=False):
    out = b""
    if not subr:
        k = r.random()
        if k < 0.75:
            out += n1(r, 2) + b"\x0d"
        elif k < 0.95:
            out += n1(r, 4) + esc(7)
    for _ in range(r.randint(0, 4) if subr else r.randint(0, 20)):
        out += type1_piece(r, nsubrs, depth)
    if subr:
        return out + (b"\x0b" if r.random() < 0.85 else b"")
    k = r.random()
    if k < 0.12:
        out += n1(r, 3) + num1(r, r.randint(0, 255)) + num1(r, r.randint(0, 255)) + esc(6)
    elif k < 0.9:
        out += b"\x0e"
    return out


def make_t1(r, glyphs=None, subrs=None, tweak=True):
    """Un Type 1 entero. Devuelve el programa y los nombres que se le preguntan."""
    odd = lambda common, rare, p=0.08: r.choice(rare) if tweak and r.random() < p else common
    len_iv = odd(4, (-1, 0, 1, 64, 100, -5, 2.5), 0.3)
    skip = -1 if len_iv < -0.5 and len_iv > -100 else max(-1, min(64, int(len_iv)))
    if len_iv == -5:
        skip = -1

    def seal(code):
        if skip < 0:
            return code
        return crypt(bytes(r.getrandbits(8) for _ in range(skip)) + code, 4330)

    letters = [b".notdef", b"space", b"A", b"B", b"C", b"acute", b"grave", b"Aacute", b"exclam", b"dotlessi"]
    if subrs is None:
        nsubrs = r.choice((0, 0, 1, 5, 12, 40))
        subrs = [type1_program(r, nsubrs, 1, True) for _ in range(nsubrs)]
    nsubrs = len(subrs)
    if glyphs is None:
        names = letters[: r.randint(1, len(letters))] + [b"g%d" % i for i in range(r.choice((0, 0, 4, 30)))]
        if r.random() < 0.1:
            names += [r.choice(names), r.choice(names)]
        glyphs = [(n, type1_program(r, nsubrs)) for n in names]
        for i in range(len(glyphs)):
            if r.random() < 0.04:
                glyphs[i] = (glyphs[i][0], r.choice((b"", b"\x0e", bytes(r.getrandbits(8) for _ in range(r.randint(1, 30))))))
    rd, nd, np = odd((b"RD", b"ND", b"NP"), ((b"-|", b"|-", b"|"), (b"RD", b"def", b"put")), 0.3)
    number = lambda v: str(v).encode()
    private = bytearray(b"dup /Private 8 dict dup begin\n" + odd(b"", (b"% comentario /lenIV 9\n",)))
    if len_iv != 4 or r.random() < 0.5:
        private += b"/lenIV " + number(len_iv) + b" def\n"
    if nsubrs or r.random() < 0.2:
        count = odd(number(nsubrs), (b"-1", b"0", b"nan", b"1e9", b"2.5", b"x", number(max(0, nsubrs - 1))))
        private += b"/Subrs " + count + b" array\n"
        for i, s in enumerate(subrs):
            code = seal(s)
            at = odd(number(i), (b"-3", b"99999", b"0.5", number(i) + b".0", b"+%d" % i), 0.02)
            private += b"dup " + at + b" " + number(len(code)) + b" " + rd + b" " + code + b" " + np + b"\n"
        private += nd + b"\n"
    if r.random() < 0.95 or not tweak:
        private += b"2 index /CharStrings %d dict dup begin\n" % len(glyphs)
        for name, g in glyphs:
            code = seal(g)
            length = odd(number(len(code)), (b"-1", number(len(code) + 100000), b"1e300", b"nan", b"x", number(len(code) - 1)), 0.01)
            private += b"/" + name + b" " + length + b" " + rd + b" " + code + b" " + nd + b"\n"
        private += b"end\n"
    private += b"end\nreadonly put\nnoaccess put\ndup /FontName get exch definefont pop\nmark currentfile closefile\n"

    clear = b"%!PS-AdobeFont-1.0\n11 dict begin\n/FontName /Gen def\n"
    if r.random() < 0.8:
        m = odd(b"0.001 0 0 0.001 0 0", (b"0.001 0 0.000167 0.001 0 0", b"1 0 0 1 0 0", b"0.001 0 0", b"a b c d e f", b"-0 nan inf 1 -nan 5", b"1e-3 0 0 1e-3 12.5 -7", b"+.001 0x1 0 .001 0 0"), 0.3)
        clear += b"/FontMatrix " + odd(b"[", (b"{", b"", b"[[")) + m + b"] readonly def\n"
    k = r.random()
    if k < 0.3:
        clear += b"/Encoding StandardEncoding def\n"
    elif k < 0.9:
        clear += b"/Encoding 256 array\n0 1 255 {1 index exch /.notdef put} for\n"
        for _ in range(r.randint(0, 20)):
            code = odd(number(r.randint(0, 255)), (b"-1", b"256", b"65.7", b"nan", b"x"))
            clear += b"dup " + code + b" " + odd(b"/", (b"",)) + r.choice(letters) + b" put\n"
        clear += odd(b"readonly def\n", (b"def\n", b"")) + odd(b"", (b"dup 66 /B put\n",))
    clear += b"currentdict end\ncurrentfile "
    lead = b"\x07\x11\x22\x33"
    sealed = crypt(lead + private, 55665)
    if r.random() < 0.35:
        text = sealed.hex().encode()
        if r.random() < 0.5:
            text = text.upper()
        sealed = b"\n".join(text[i : i + 64] for i in range(0, len(text), 64))
        sealed += odd(b"", (b"\n0", b"zz1234", b" 0000\n0000"), 0.2)
    else:
        while sealed[:1] in (b" ", b"\t", b"\r", b"\n", b"\0", b"\x0c"):
            lead = bytes(r.getrandbits(8) for _ in range(4))
            sealed = crypt(lead + private, 55665)
    head = clear + odd(b"eexec\n", (b"eexec", b"eexec \r\n\t", b"eexe\n"), 0.04)
    trailer = b"\n" + (b"0" * 64 + b"\n") * 2 + b"cleartomark\n"
    program = head + sealed + trailer
    if r.random() < 0.2:
        program = b""
        for kind, part in ((1, head), (2, sealed), (1, trailer)):
            length = len(part) if r.random() < 0.95 else len(part) + r.choice((-5, 1000, 2**31))
            program += bytes([0x80, kind]) + struct.pack("<I", length & 0xFFFFFFFF) + part
        program += b"\x80\x03"
    return program, [n for n, _ in glyphs] + letters + COMMON


def type1_limits(r):
    out = []
    steps = 1 << 19
    hsbw = num1(r, 0) + num1(r, 500) + b"\x0d"

    def font(glyphs, subrs=()):
        return make_t1(random.Random(7), glyphs, list(subrs), tweak=False)[0]

    for extra in (-1, 0, 1):
        out.append(font([(b".notdef", b"\x0e"), (b"A", b"\x09" * (steps - 1 + extra) + b"\x0e")]))
    for depth in (9, 10, 11):
        subrs = [num1(r, i + 1) + b"\x0a\x0b" for i in range(depth - 1)] + [b"\x0b"]
        out.append(font([(b"A", hsbw + num1(r, 0) + b"\x0a\x0e")], subrs))
    subrs = [(num1(r, i + 1) + b"\x0a") * 8 + b"\x0b" for i in range(9)] + [b"\x09\x0b"]
    out.append(font([(b"A", hsbw + (num1(r, 0) + b"\x0a") * 8 + b"\x0e")], subrs))
    for n in (63, 64, 65):
        out.append(font([(b"A", hsbw + num1(r, 1) * n + b"\x0e")]))
    for n in (65536, 65537):
        out.append(make_t1(random.Random(8), [(b"g%d" % i, b"\x0e") for i in range(n)], [], tweak=False)[0])
    seac = hsbw + n1(r, 3) + num1(r, 65) + num1(r, 66) + esc(6)
    out.append(font([(b"A", hsbw + b"\x0e"), (b"B", seac), (b"C", seac)]))
    out.append(font([(b"A", seac), (b"B", seac)]))
    return out


# ------------------------------------------------------------------ mutaciones


def mutate(r, data, times=1):
    out = bytearray(data)
    for _ in range(times):
        if not out:
            return bytes(out)
        i = r.randrange(len(out))
        k = r.random()
        if k < 0.35:
            out[i] = r.getrandbits(8)
        elif k < 0.5:
            out[i] ^= 1 << r.randrange(8)
        elif k < 0.65:
            out[i : i + r.choice((2, 4))] = r.choice((b"\0\0", b"\xff\xff", b"\x7f\xff\xff\xff", b"\0\0\0\1", b"\x80\0"))
        elif k < 0.75:
            del out[i : i + r.randint(1, 20)]
        elif k < 0.85:
            out[i:i] = bytes(r.getrandbits(8) for _ in range(r.randint(1, 8)))
        else:
            # Cerca del principio, donde están las cabeceras y los diccionarios.
            i = r.randrange(min(len(out), 200))
            out[i] = r.getrandbits(8)
    return bytes(out)


# ------------------------------------------------------------------ fuentes sin incrustar

BASES = [b"Times-Roman", b"Times-Bold", b"Times-Italic", b"Times-BoldItalic", b"Helvetica", b"Helvetica-Bold", b"Helvetica-Oblique",
         b"Helvetica-BoldOblique", b"Courier", b"Courier-Bold", b"Courier-Oblique", b"Symbol", b"ZapfDingbats", b"Wingdings",
         b"Wingdings2", b"Wingdings 3", b"Wingdings-Regular", b"Webdings", b"ABCDEF+Wingdings", b"ArialMT", b"Arial,Bold",
         b"Arial,BoldItalic", b"ABCDEF+Arial-ItalicMT", b"TimesNewRoman", b"TimesNewRomanPS-BoldItalicMT", b"CourierNew,Bold",
         b"SymbolMT", b"Dingbats", b"MonoSpace", b"Garamond-SemiBold", b"Verdana-Black", b"Georgia-Heavy", b"Sans", b"SansSerif",
         b"NotoSerif-Medium", b"Book", b"Consolas", b"MSGothic", b"LucidaConsole", b"Times", b"", b"Helvetica,Italic",
         b"Ab\xff\xc3\xb1-Bold", b"MathematicalPi", b"Marlett", b"MonotypeSorts", b"CMSY10", b"Cambria", b"DejaVuSerif-Oblique"]
GLYPHS = [b".notdef", b"space", b"A", b"a", b"Aacute", b"Euro", b"fi", b"fl", b"uni0041", b"uni2713", b"u1D400", b"uFFFFFF",
          b"a1", b"a2", b"a19", b"a71", b"a120", b"alpha", b"Omega", b"bullet", b"nbspace", b"sfthyphen", b"nada", b"G12", b"",
          b"quotesingle", b"zcaron", b"radicalex", b"arrowvertex", b"universal", b"hyphen", b"periodcentered", b"mu", b"Delta"]
VALUES = [0.0, -0.0, 1.0, 2.0, 4.0, 32.0, 34.0, 64.0, 70.0, 96.0, 262144.0, 400.0, 500.0, 600.0, 700.0, 900.0, -12.0, 250.5,
          1e30, -1e30, 4294967296.0, float("inf"), float("-inf"), float("nan"), -1.0, 3.9, 5e-324]
NARROW = [b"ArialNarrow", b"ArialNarrow,Bold", b"ArialNarrow-BoldItalic", b"Impact", b"RobotoCondensed-Bold", b"Univers-Cond",
          b"HelveticaNeue-CondensedBold", b"Helvetica-Narrow", b"Helvetica-Condensed", b"Times-Condensed", b"SymbolNarrow",
          b"Courier-Condensed", b"ABCDEF+Arial-BoldMT", b"Arial-Black", b"Helvetica-Heavy", b"Wingdings-Narrow", b"MyriadPro-BoldCond"]
STRETCHES = [b"Condensed", b"SemiCondensed", b"UltraCondensed", b"ExtraCondensed", b"Normal", b"Expanded", b"", b"condensed",
             b"Condense", b"CondensedX"]
FACE_NAMES = [b"space", b"A", b"a", b"Aacute", b"g", b"ampersand", b"at", b"Euro", b"fi", b"emdash", b".notdef", b"uni0416",
              b"afii10017", b"Zcaron", b"nada", b"", b"A.sc", b"quotedblleft", b"Lslash", b"Ntilde", b"zero"]


def face_cases(r):
    """Las ocho fuentes incluidas, una a una: cada carácter, cada nombre y glifos que no existen."""
    out = []
    for face in range(8):
        codes = list(range(0, 0x500)) + list(range(0x1E00, 0x2200)) + list(range(0x2200, 0x2600, 3)) + list(range(0xF000, 0xF100, 5))
        codes += [0xFB00, 0xFB01, 0xFB02, 0xFFFD, 0xFFFF, 0x10000, 0x10FFFF, 0xFFFFFFFF]
        gids = [0, 1, 2, 5, 100, 300, 350, 400, 700, 2000, 65535] + [r.randrange(65536) for _ in range(20)]
        body = bytes([face]) + struct.pack("<I", len(codes)) + struct.pack("<%dI" % len(codes), *codes)
        body += struct.pack("<H", len(gids)) + struct.pack("<%dH" % len(gids), *gids)
        body += struct.pack("<H", len(FACE_NAMES)) + b"".join(short(n) for n in FACE_NAMES)
        out.append(case(b"G", body))
    return out


def substitute_case(r):
    base = r.choice(BASES)
    if r.random() < 0.1:
        base = mutate(r, base, 2)
    has = r.random() < 0.95
    if r.random() < 0.3:
        base = r.choice(NARROW)
    body = short(base) + bytes([has])
    for present, pool in ((0.6, VALUES + [float(r.getrandbits(20))]), (0.4, VALUES), (0.3, VALUES), (0.2, VALUES)):
        if r.random() < present:
            body += b"\x01" + struct.pack("<d", r.choice(pool))
        else:
            body += b"\x00"
    # `FontStretch`: no está, es un nombre o no lo es.
    k = r.random()
    if k < 0.3:
        body += b"\x01" + short(r.choice(STRETCHES))
    else:
        body += b"\x02" if k < 0.35 else b"\x00"
    differences = []
    if r.random() < 0.5:
        for _ in range(r.randint(1, 30)):
            differences.append((r.choice((32, 65, 66, r.randrange(256))), r.choice(GLYPHS)))
    body += bytes([r.random() < 0.5, r.choice((0, 0, 1, 2, 3, 4))])
    body += struct.pack("<H", len(differences)) + b"".join(bytes([c]) + short(n) for c, n in differences)
    if r.random() < 0.4:
        first = r.choice((0, 32, 65, -5, 255, 300, -(2**63), 2**63 - 1))
        widths = [r.choice((0.0, 250.0, 500.0, 600.0, 1000.0, 3000.0, -100.0, float("nan"), float("inf"), float(r.randrange(2000)))) for _ in range(r.choice((0, 1, 95, 224, 256, 300)))]
        body += b"\x01" + struct.pack("<qH", first, len(widths)) + b"".join(struct.pack("<d", w) for w in widths)
    else:
        body += b"\x00"
    return case(b"S", body)


# ------------------------------------------------------------------ ToUnicode


def u_case(r, data):
    codes = set(range(0, 300, 7)) | {0, 1, 32, 65, 255, 256, 0xFFFF, 0x10000, 0xFFFFFF, 0xFFFFFFFF}
    for m in re.finditer(rb"<\s*([0-9A-Fa-f]{1,8})\s*>", data[:400000]):
        v = int(m.group(1), 16)
        codes.update((v, v + 1, max(0, v - 1)))
        if len(codes) > 2500:
            break
    codes = sorted(c for c in codes if c <= 0xFFFFFFFF)
    return case(b"U", struct.pack("<I", len(codes)) + struct.pack("<%dI" % len(codes), *codes) + data)


def hexstr(r):
    k = r.random()
    if k < 0.5:
        s = "%04X" % r.choice((r.randrange(0, 300), r.randrange(0x10000), 0xD800, 0xDBFF, 0xDC00, 0xDFFF, 0, 0xFFFF))
    elif k < 0.6:
        s = "%02x" % r.randrange(256)
    elif k < 0.75:
        s = "D8%02XDC%02X" % (r.randrange(256), r.randrange(256))
    elif k < 0.85:
        s = "".join(r.choice("0123456789abcdefABCDEF") for _ in range(r.randint(0, 12)))
    elif k < 0.9:
        s = "0041" * r.choice((2, 3, 64, 256, 257, 600))
    elif k < 0.95:
        s = "00 4\n1 zz"
    else:
        s = "F" * r.choice((7, 8, 9, 16))
    return ("<%s>" % s).encode()


def make_cmap(r):
    out = [b"/CIDInit /ProcSet findresource begin\nbegincmap\n"]
    for _ in range(r.randint(0, 8)):
        k = r.random()
        if k < 0.35:
            out.append(b"2 beginbfchar\n" + b"".join(hexstr(r) + b" " + r.choice((hexstr(r), hexstr(r), b"/A", b"/uni0041", b"[", b"12")) + b"\n" for _ in range(r.randint(0, 6))) + r.choice((b"endbfchar\n", b"endbfchar\n", b"")))
        elif k < 0.75:
            out.append(b"3 beginbfrange\n")
            for _ in range(r.randint(0, 5)):
                lo = r.choice((r.randrange(300), r.randrange(0x10000), 0xFFFF0000 + r.randrange(65536)))
                hi = lo + r.choice((0, 1, 5, 300, 65535, 70000, -1, 0x7FFFFFFF))
                target = r.choice((hexstr(r), hexstr(r), b"[ " + b" ".join(hexstr(r) for _ in range(r.randint(0, 8))) + b" ]", b"/x", b"[<0041>"))
                out.append(b"<%04X> <%04X> " % (lo & 0xFFFFFFFF, max(0, hi) & 0xFFFFFFFF) + target + b"\n")
            out.append(r.choice((b"endbfrange\n", b"endbfrange\n", b"")))
        elif k < 0.8:
            out.append(b"<0000> <FFFF> <0041>\n" * r.randint(1, 3))
        elif k < 0.85:
            out.append(r.choice((b"%comentario\n", b"(cadena) ", b"<< /a 1 >> ", b"[1 2 3] ", b"beginbfchar ", b"endbfrange ", b"\\", b"<", b">", b"beginbfrange <00> <FF>\n")))
        else:
            out.append(bytes(r.getrandbits(8) for _ in range(r.randint(1, 12))))
    out.append(b"endcmap\n")
    return b"".join(out)


# ------------------------------------------------------------------ ejecución


def build(a):
    r = random.Random(a.seed)
    scale = lambda n: max(1, int(n * a.scale))
    fonts, cmaps = scan(a.corpus)
    groups = {}
    groups["tablas"] = [case(b"T", b"")]
    groups["reales"] = [font_case(data, names_of(kind, data)) for kind, data in fonts]

    made = []
    for _ in range(scale(1200)):
        data, names = make_cff(r)
        if r.random() < 0.15:
            made.append(("otf", sfnt_around(data, r), names))
        else:
            made.append(("cff", data, names))
    for _ in range(scale(1400)):
        data, names = make_t1(r)
        made.append(("t1", data, names))
    groups["generadas"] = [font_case(data, names[:60], 80) for _, data, names in made]
    groups["topes"] = [font_case(d, [b"A"], 100) for d in type2_limits() + type1_limits(r)]

    broken = []
    small = [(k, d, names_of(k, d)) for k, d in fonts if len(d) < 60_000]
    for pool, n in ((small, scale(1200)), (made, scale(3500))):
        pool = [x for x in pool if len(x[1]) < 60_000]
        if not pool:
            continue
        for _ in range(n):
            kind, data, names = r.choice(pool)
            k = r.random()
            if k < 0.3:
                data = data[: r.randrange(len(data) + 1)]
            elif k < 0.4 and kind == "t1":
                # Dentro de la parte cifrada ya descifrada no se puede cortar, pero sí cambiar bytes de ella.
                at = data.find(b"eexec") + 6
                data = data[:at] + mutate(r, data[at:], r.randint(1, 4))
            else:
                data = mutate(r, data, r.choice((1, 1, 2, 3, 8)))
            broken.append(font_case(data, names[:12], 40))
    broken += [font_case(x, [b"A"]) for x in (b"", b"\x01", b"\x01\0", b"\x01\0\x04", b"\x01\0\x04\x01", b"%!", b"\x80", b"\x80\x01\xff\xff\xff\xff", b"eexec", b"OTTO", b"\0\1\0\0", b"true", b"ttcf", b"\x02\0\x04\x01")]
    groups["rotas"] = broken

    groups["caras"] = face_cases(r)
    groups["sustitutas"] = [substitute_case(r) for _ in range(scale(600))]
    maps = [u_case(r, c) for c in cmaps]
    maps += [u_case(r, mutate(r, r.choice(cmaps), r.choice((1, 3, 10)))) for _ in range(scale(200)) if cmaps]
    maps += [u_case(r, make_cmap(r)) for _ in range(scale(1500))]
    maps += [u_case(r, mutate(r, make_cmap(r), 3)) for _ in range(scale(500))]
    maps += [u_case(r, b"beginbfrange <00000000> <FFFFFFFF> <0041> endbfrange"), u_case(r, b"beginbfrange" + b" <0000> <FFFF> <0041>" * 6 + b" endbfrange"),
             u_case(r, b"beginbfchar" + b"".join(b" <%06X> <0041>" % i for i in range(263000)) + b" endbfchar")]
    groups["tounicode"] = maps
    return groups, len(fonts), len(cmaps)


MARK = re.compile(rb"(?m)^#(\d+) ([FTUSG])\n")


def run(binary, cases, folder, tag):
    """Salida de cada caso. Si el programa muere, se apunta en qué caso y se sigue con el siguiente."""
    out, died, start = [None] * len(cases), {}, 0
    while start < len(cases):
        path = os.path.join(folder, "%s.%d" % (tag, start))
        with open(path, "wb") as h:
            h.write(b"".join(cases[start:]))
        p = subprocess.run([binary, "charstrings", path], capture_output=True, timeout=600)
        os.unlink(path)
        marks = list(MARK.finditer(p.stdout))
        for m, nxt in zip(marks, marks[1:] + [None]):
            out[start + int(m.group(1))] = p.stdout[m.end() : nxt.start() if nxt else len(p.stdout)]
        if p.returncode == 0:
            break
        # La salida va por casos: el que mata no llega a escribir nada.
        done = len(marks)
        died[start + done] = (p.returncode, p.stderr[-600:].decode("utf-8", "replace"))
        start += done + 1
        if len(died) > 20:
            break
    return out, died


def first_difference(x, y):
    xs, ys = (x or b"").split(b"\n"), (y or b"").split(b"\n")
    for i, (p, q) in enumerate(zip(xs, ys)):
        if p != q:
            return i, p[:300], q[:300]
    return min(len(xs), len(ys)), b"<%d lineas>" % len(xs), b"<%d lineas>" % len(ys)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("corpus", nargs="?", default=CORPUS)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--keep", action="store_true", help="guarda en el directorio temporal los casos que difieren")
    a = p.parse_args()
    t0 = time.time()
    groups, nfonts, ncmaps = build(a)
    total = bad = lines = errors = size = deaths = 0
    taken = dict.fromkeys(("estrechas", "negras", "con remates", "glifo propio", "glifo de repuesto"), 0)
    kept = None
    with tempfile.TemporaryDirectory(prefix="charstrings") as folder:
        for name, cases in groups.items():
            with cf.ThreadPoolExecutor(2) as ex:
                b = ex.submit(run, a.blood, cases, folder, name + "-blood")
                r = ex.submit(run, a.rust, cases, folder, name + "-rust")
                (bo, bd), (ro, rd) = b.result(), r.result()
            wrong = 0
            for i, c in enumerate(cases):
                # Donde Rust aborta, Blood puede abortar; en lo demás, la misma salida.
                if i in rd and i in bd:
                    deaths += 1
                    continue
                if i in rd or i in bd or ro[i] is None or bo[i] != ro[i]:
                    wrong += 1
                    if wrong <= 4:
                        print("DISTINTO", name, "caso", i, "blood", bd.get(i), "rust", rd.get(i))
                        print("  linea %d\n  blood %r\n  rust  %r" % first_difference(bo[i], ro[i]))
                        if a.keep:
                            kept = kept or tempfile.mkdtemp(prefix="charstrings-fallos")
                            with open(os.path.join(kept, "%s-%d.case" % (name, i)), "wb") as h:
                                h.write(c)
            got = [x for x in ro if x is not None]
            for x in got:
                for m in re.finditer(rb"(?m)^F \d+ \d+ \d+ (\d+) \d+ (\d+) (\d+)$", x):
                    for key, group in (("con remates", 1), ("estrechas", 2), ("negras", 3)):
                        taken[key] += m.group(group) == b"1"
                taken["glifo propio"] += len(re.findall(rb"(?m)^(?:c \d+ \S+|g \d+) G\d+ ", x))
                taken["glifo de repuesto"] += len(re.findall(rb"(?m)^(?:c \d+ \S+|g \d+) S\d+ ", x))
            n = sum(x.count(b"\n") for x in got)
            print("%-11s %5d casos, %8d lineas, %d distintos, %d+%d abortos (blood+rust), %.0f s" % (name, len(cases), n, wrong, len(bd), len(rd), time.time() - t0))
            total += len(cases)
            bad += wrong
            lines += n
            errors += sum(x.count(b"E ") for x in got)
            size += sum(map(len, got))
    if kept:
        print("casos guardados en", kept)
    print("%d casos (%d programas y %d CMap de los PDF), %d lineas, %d lineas de error, %.0f MB, %d abortos en los dos, %d distintos, %.0f s"
          % (total, nfonts, ncmaps, lines, errors, size / 1e6, deaths, bad, time.time() - t0))
    print("caminos:", ", ".join("%s %d" % kv for kv in taken.items()))
    missing = [k for k, v in taken.items() if not v]
    if missing:
        print("SIN EJERCITAR:", ", ".join(missing))
    raise SystemExit(bad != 0 or bool(missing))


main()
