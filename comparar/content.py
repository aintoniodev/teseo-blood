"""Compara `comparar content` (Blood) con `referencia content` (Rust) byte a byte.

uso: python3 -I content.py BLOOD RUST [CORPUS] [--seed 1] [--jobs 2] [--scale 1.0]

CORPUS tiene `conforme`, `hostil` y `reales` con PDF (por defecto, los de la arena); solo se leen.

Casos de léxico: flujos de contenido de esos PDF partidos en trozos al azar, con rangos acotados al azar, enteros,
cortados y mutados; contenidos generados (cadenas, comentarios, nombres, arrays, números con muchas cifras y justo a
medio camino entre dos `f64`) e imágenes en línea. Casos de fuente: todos los programas TrueType y OpenType
incrustados, las dos fuentes que van con Teseo, sus cortes y mutaciones (también dirigidas a cada tabla) y fuentes
generadas con glifos, `cmap` y `post` al azar.
"""
import argparse, concurrent.futures as cf, decimal, hashlib, os, random, re, struct, subprocess, tempfile, time, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = "/tmp/teseo-blood/rust-nuevo/assets"
CORPUS = "/tmp/teseo-blood/arena/pdf-arena/out"
SFNT = (b"\0\1\0\0", b"true", b"ttcf", b"OTTO")
CONTENT = re.compile(rb"(\sre\s|\bBT\b|\scm\s|\s[mlSfn]\s|\sDo\b)")
INLINE = re.compile(rb"(^|\s)BI(\s|$)")


# Cuántas veces se pisa lo que se recupera de un contenido dañado, contado en la salida de Rust.
FLAWS = {
    "arrays con basura o sin cerrar": lambda o: re.finditer(rb"^a\d+\+\d+!", o, re.M),
    "arrays sin cerrar que son error": lambda o: re.finditer("array sin cerrar".encode(), o),
    "EI pegado a los datos": lambda o: (m for m in re.finditer(rb"^I <.*> (\d+) (\d+) (\d+) [0-9a-f]+$", o, re.M) if int(m[3]) - int(m[2]) == 2 and m[1] != m[2]),
    "EI tras una imagen rota": lambda o: (m for m in re.finditer(rb"^P (\d+) (\d+)\nI E ", o, re.M) if m[1] != m[2]),
    "imagen rota sin EI": lambda o: (m for m in re.finditer(rb"^P (\d+) (\d+)\nI E ", o, re.M) if m[1] == m[2]),
}


def scan(root):
    """Programas de fuente y flujos con pinta de contenido, sin repetir y en orden fijo."""
    fonts, contents = {}, {}
    for folder in ("conforme", "hostil", "reales"):
        base = os.path.join(root, folder)
        names = sorted(os.path.join(r, f) for r, _, fs in os.walk(base) for f in fs if f.endswith(".pdf"))
        found = contents.setdefault(folder, {})
        for path in names:
            with open(path, "rb") as h:
                data = h.read()
            count = 0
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
                raw = data[m.end() : end]
                if any(k in head for k in (b"FlateDecode", b"/Fl ", b"/Fl]", b"/Fl/", b"/Fl>")):
                    try:
                        raw = zlib.decompressobj().decompress(raw, 8 << 20)
                    except zlib.error:
                        continue
                if raw[:4] in SFNT:
                    fonts.setdefault(hashlib.sha1(raw).digest(), raw)
                elif count < 40 and CONTENT.search(raw[:20000]):
                    count += 1
                    found.setdefault(hashlib.sha1(raw).digest(), raw)
    return list(fonts.values()), {k: list(v.values()) for k, v in contents.items()}


def blob(b):
    return struct.pack("<I", len(b)) + b


def case(kind, body):
    return kind + blob(body)


# ------------------------------------------------------------------ léxico


def split(r, text):
    out, rest = [], text
    for _ in range(r.choice((0, 0, 1, 1, 2, 3, 5))):
        cut = r.randrange(len(rest) + 1)
        out.append(rest[:cut])
        rest = rest[cut:]
    return out + [rest]


def lex_case(r, text, ranges=None):
    chunks = split(r, text)
    if ranges is None:
        ranges = r.choice((0, 1, 2, 3))
    body = struct.pack("<I", len(chunks)) + b"".join(blob(c) for c in chunks)
    body += struct.pack("<I", ranges)
    n = len(text)
    for _ in range(ranges):
        a, b = sorted((r.randrange(n + 3), r.randrange(n + 3)))
        if r.random() < 0.25:
            a = 0
        body += struct.pack("<II", a, b)
    return case(b"L", body)


def window(r, text, most):
    if len(text) <= most:
        return text
    at = r.randrange(len(text) - most)
    return text[at : at + most]


PIECES = [
    b"0", b"1", b"-12.5", b"+.000001545356", b".5", b"4.", b"1234567890123456.7", b"0.0000018605500", b"-0", b"-0.0", b"1.2.3",
    b"--5", b"+", b"-", b".", b"1e5", b"7x", b"m", b"l", b"S", b"re", b"cm", b"q", b"Q", b"d", b"w", b"SC", b"T*", b"'", b'"',
    b"[", b"]", b"/Name", b"/A#20B", b"/A#2", b"/#zz", b"/", b"(lit (nest) \\) )", b"(a\\101\\7\\\r\nb\rc\r\nd)", b"(\\",
    b"<48 65>", b"<4>", b"<4g>", b"<<", b">>", b">", b")", b"%comment\n", b"%", b"{", b"}", b"true", b"false", b"null", b"Do",
    b"Tj", b"TJ", b"gs", b"cs", b"scn", b"Tr", b"BI", b"ID", b"EI", b"(", b"<", b"\x80", b"\xff", b"9223372036854775807",
    b"9223372036854775808", b"-9223372036854775809", b"4294967296", b"3.0",
]
SPACES = [b" ", b"\n", b"\t", b"\r\n", b"\r", b"\x0c", b"\x00", b""]


def halfway(r):
    """Un decimal largo: justo entre dos `f64` vecinos, o a un paso, o cualquiera."""
    kind = r.randrange(4)
    if kind == 0:
        digits = "".join(r.choice("0123456789") for _ in range(r.randrange(16, 45)))
        at = r.randrange(len(digits) + 1)
        text = digits[:at] + r.choice((".", "")) + digits[at:]
    else:
        bits = r.randrange(1, 0x7FEF_FFFF_FFFF_FFFF) if kind == 1 else (r.randrange(970, 1100) << 52) | r.getrandbits(52)
        a = struct.unpack("<d", struct.pack("<Q", bits))[0]
        b = struct.unpack("<d", struct.pack("<Q", bits + 1))[0]
        with decimal.localcontext() as c:
            c.prec = 1200
            text = format((decimal.Decimal(a) + decimal.Decimal(b)) / 2, "f")
        if len(text) > 800:
            text = text[:800]
        if r.random() < 0.5:
            text = text[:-1] + r.choice("0123456789")
        if r.random() < 0.3:
            text = text + "0" * r.randrange(4) + r.choice(("", "1", "."))
    return (r.choice(("", "-", "+")) + text).encode()


def generated(r):
    out = []
    for _ in range(r.randrange(40)):
        out.append(halfway(r) if r.random() < 0.03 else r.choice(PIECES))
        out.append(r.choice(SPACES))
        if r.random() < 0.03:
            out.append(bytes([r.randrange(256)]))
    text = b"".join(out)
    if r.random() < 0.33:
        text = text[: r.randrange(len(text) + 1)]
    return text


def mutate(r, data, times=None):
    d = bytearray(data)
    for _ in range(times or r.choice((1, 1, 2, 3, 8))):
        if not d:
            break
        at = r.randrange(len(d))
        k = r.randrange(6)
        if k == 0:
            d[at] = r.randrange(256)
        elif k == 1:
            del d[at : at + r.randrange(1, 9)]
        elif k == 2:
            d[at:at] = r.choice(PIECES)
        elif k == 3:
            del d[at:]
        elif k == 4:
            d[at] = r.choice(b"()<>[]{}/%# \r\n")
        else:
            d[at:at] = d[at : at + r.randrange(1, 20)]
    return bytes(d)


def inline_case(r):
    def pick(*xs):
        return r.choice(xs)

    w, h = pick(0, 1, 2, 3, 8, 4000000000, 9223372036854775807), pick(0, 1, 2, 3, 4000000000)
    space = pick(b"/G", b"/RGB", b"/CMYK", b"/DeviceGray", b"/I", b"/CS0", b"/Bad", b"/Mine", b"[/I /RGB 1 <00ff>]", b"[/Indexed /DeviceRGB 1 (ab)]", b"7", None)
    bits = pick(1, 2, 4, 8, 16, 32, -1, None)
    data = bytes(r.choice(b"ab EIQ\n\x00\xff()/<%[]\x80" ) for _ in range(r.randrange(30)))
    filt = pick(None, None, None, b"/AHx", b"/Fl", b"/RL", b"/A85", b"/LZW", b"/DCT", b"[/AHx /RL]", b"[/A85 /Fl]", b"/Nada", b"7")
    if filt in (b"/Fl", b"[/A85 /Fl]"):
        packed = zlib.compress(data, r.choice((0, 6)))
        if filt == b"[/A85 /Fl]":
            import base64

            packed = base64.a85encode(packed) + b"~>"
        data = packed if r.random() < 0.8 else packed[: r.randrange(len(packed) + 1)]
    elif filt in (b"/AHx", b"[/AHx /RL]"):
        data = data.hex().encode() + pick(b">", b"")
    entries = []
    for short, long, value in (
        (b"W", b"Width", b"%d" % w),
        (b"H", b"Height", b"%d" % h),
        (b"CS", b"ColorSpace", space),
        (b"BPC", b"BitsPerComponent", None if bits is None else b"%d" % bits),
        (b"F", b"Filter", filt),
        (b"IM", b"ImageMask", pick(None, None, None, b"true", b"false", b"1")),
        (b"L", b"Length", pick(None, None, None, b"%d" % len(data), b"0", b"5", b"999999999999", b"-1", b"(x)")),
        (b"DP", b"DecodeParms", pick(None, None, None, b"<< /Predictor 12 /Columns 2 >>", b"null", b"[null]")),
        (b"D", b"Decode", pick(None, None, b"[1 0]")),
        (b"I", b"Interpolate", pick(None, b"true")),
    ):
        if value is not None and r.random() < 0.95:
            entries.append(b"/" + pick(short, long) + b" " + value)
    r.shuffle(entries)
    if r.random() < 0.1:
        entries += entries[:1]
    if r.random() < 0.02:
        entries = entries + [b"/K%d %d" % (i, i) for i in range(70)]
    body = b" " + b" ".join(entries) + pick(b" ID ", b" ID\r\n", b" ID\n", b" ID", b" ") + data + pick(b"\nEI", b" EI", b"EI", b" EI Q", b"\nEI\x00", b"", b" E")
    body += pick(b"", b" Q", b" 0 0 1 1 re f", b" \x01\x02 zz", b" /Nm Do", b" [1] 2 d", b" (s) Tj", b" 3 xx EI Q", b"\nEI Q")
    text = pick(b"q ", b"", b"1 0 0 1 0 0 cm ") + b"BI" + body
    if r.random() < 0.15:
        text = mutate(r, text, 1)
    # Sin partir más de la cuenta: la imagen se lee del trozo en curso.
    if r.random() < 0.7:
        chunks = [text]
        return case(b"L", struct.pack("<I", len(chunks)) + blob(text) + struct.pack("<I", 0))
    return lex_case(r, text)


INSIDE = [b"1", b"-2.5", b"/N", b"(s)", b"(] d)", b"<41>", b"true", b"null", b"[2 [3]]", b"<< /a [1] >>", b">>", b"zz", b"{", b"Do2", b"%] c\n"]
CLOSERS = [b"d", b"TJ", b"Tc", b"n", b"re", b"re", b"q", b"T*", b"'", b"scn", b"BI", b"BI /W 1 /H 1 /CS /G /BPC 8 ID ] EI", b"EI", b"ID"]


def broken_array(r):
    """Arrays con basura o sin `]`: lo que cierra uno abierto es el primer operador."""
    out = []
    for _ in range(r.choice((1, 1, 2, 3))):
        out.append(b"[")
        for _ in range(r.randrange(6)):
            out.append(r.choice(INSIDE))
        for _ in range(r.choice((0, 1, 1, 2, 3))):
            out.append(r.choice(CLOSERS))
            out += [r.choice(INSIDE) for _ in range(r.randrange(3))]
        if r.random() < 0.4:
            out.append(b"]")
        out.append(r.choice((b"0 d", b"TJ", b"", b"q", b"(", b"<", b"<<", b"[ 1", b"]")))
    text = b"".join(p + r.choice((b" ", b" ", b" ", b"\n", b"")) for p in out)
    return text if r.random() < 0.8 else text[: r.randrange(len(text) + 1)]


def glued(r):
    """El `EI` pegado a los datos vale solo si cierra el contenido."""
    data = bytes(r.choice(b"abxEI\x00\x80(") for _ in range(r.randrange(1, 12)))
    size = r.choice((b"/W 2 /H 1 /CS /G /BPC 8", b"/W 2 /H 1 /CS /X", b"/W 1 /H 1 /CS /G /BPC 8 /F /AHx", b""))
    tail = r.choice((b"", b"\n", b" \r\n", b"\x00", b" Q", b"\nEI", b"I", b" EI Q", b"("))
    return b"q BI " + size + b" ID " + data + r.choice((b"EI", b"EI", b"E", b"xEI")) + tail


def lex_cases(r, contents, n):
    out = []
    streams = [s for group in contents.values() for s in group]
    with_bi = [s for s in streams if INLINE.search(s)]
    out += [lex_case(r, window(r, s, 12000), 1) for s in r.sample(with_bi, min(len(with_bi), n(150)))]
    for group in ("conforme", "hostil", "reales"):
        have = contents[group]
        out += [lex_case(r, window(r, s, 6000)) for s in r.sample(have, min(len(have), n(250)))]
    big = sorted(streams, key=len, reverse=True)[: n(12)]
    out += [lex_case(r, s[:150000], 2) for s in big]
    out += [lex_case(r, mutate(r, window(r, r.choice(streams), 1500))) for _ in range(n(1500))]
    out += [lex_case(r, window(r, r.choice(streams), r.randrange(1, 300))) for _ in range(n(700))]
    out += [lex_case(r, generated(r)) for _ in range(n(4000))]
    out += [lex_case(r, b" ".join(halfway(r) for _ in range(20)), 1) for _ in range(n(300))]
    out += [inline_case(r) for _ in range(n(4000))]
    out += [lex_case(r, broken_array(r)) for _ in range(n(4000))]
    out += [case(b"L", struct.pack("<I", 1) + blob(glued(r)) + struct.pack("<I", 0)) for _ in range(n(1500))]
    out += [lex_case(r, t) for t in (b"", b" ", b"%", b"(", b"<", b"<<", b"[", b"[[[[", b"<<<<", b"1" * 400, b"1" + b"0" * 309 + b".0", b"BI", b"BI ID", b"/#", b"#")]
    out.append(lex_case(r, b"1 " * 100 + b"re " + b"[" * 3000 + b"]" * 3000 + b" d", 1))
    return out


# ------------------------------------------------------------------ fuentes


def font_case(data, limit):
    return case(b"F", struct.pack("<I", limit) + data)


def tables(data):
    """Los tramos de las tablas, para mutar dentro de cada una."""
    out = {}
    try:
        base = struct.unpack_from(">I", data, 12)[0] if data[:4] == b"ttcf" else 0
        for i in range(struct.unpack_from(">H", data, base + 4)[0]):
            tag, _, offset, length = struct.unpack_from(">4sIII", data, base + 12 + 16 * i)
            if offset < len(data) and length:
                out[tag] = (offset, min(length, len(data) - offset), base + 12 + 16 * i)
    except struct.error:
        pass
    return out


def damage(r, data, spans):
    d = bytearray(data)
    k = r.randrange(8)
    if k == 0:
        return bytes(d[: r.randrange(len(d) + 1)])
    if k == 1:
        for _ in range(r.randrange(1, 6)):
            d[r.randrange(len(d))] ^= r.randrange(1, 256)
        return bytes(d)
    if k == 2 or not spans:
        for _ in range(r.randrange(1, 4)):
            at = r.randrange(min(len(d), 400))
            d[at] = r.choice((0, 1, 0x7F, 0x80, 0xFF, r.randrange(256)))
        return bytes(d)
    tag = r.choice([t for t in (b"head", b"maxp", b"loca", b"glyf", b"glyf", b"glyf", b"hhea", b"hmtx", b"cmap", b"cmap", b"cmap", b"post", b"post") if t in spans] or list(spans))
    offset, length, record = spans[tag]
    if k == 3:
        # Registro del directorio: desplazamiento o largo.
        struct.pack_into(">I", d, record + r.choice((8, 12)), r.choice((0, 1, offset + 1, length - 1, len(d) - 1, len(d), len(d) + 1, 0xFFFFFFFF, r.randrange(2 * len(d)))))
        return bytes(d)
    for _ in range(r.choice((1, 1, 2, 4, 16))):
        at = offset + (r.randrange(min(length, 60)) if r.random() < 0.4 else r.randrange(length))
        if r.random() < 0.6 and at + 2 <= len(d):
            struct.pack_into(">H", d, at, r.choice((0, 1, 2, 3, 4, 12, 0x7FFF, 0x8000, 0xFFFF, 0xFFFE, 0x0100, r.randrange(65536))))
        else:
            d[at] = r.randrange(256)
    return bytes(d)


def u16(*v):
    return b"".join(struct.pack(">H", x & 0xFFFF) for x in v)


def u32(*v):
    return b"".join(struct.pack(">I", x & 0xFFFFFFFF) for x in v)


def glyph(r, count):
    k = r.randrange(6)
    if k == 0:
        return b""
    if k <= 2:
        # Simple, casi siempre bien formado.
        contours = r.randrange(0, 4)
        ends, points = [], 0
        for _ in range(contours):
            points += r.randrange(1, 7)
            ends.append(points - 1)
        out = u16(contours, 0, 0, 100, 100) + u16(*ends) + u16(r.choice((0, 0, 2))) + b"\0\0"[: r.choice((0, 0, 2))]
        flags = []
        while len(flags) < points:
            f = r.randrange(64) & ~8
            if r.random() < 0.2:
                n = r.randrange(0, min(3, points - len(flags)))
                out += bytes([f | 8, n])
                flags += [f] * (n + 1)
            else:
                out += bytes([f])
                flags.append(f)
        for short, same in ((2, 16), (4, 32)):
            for f in flags:
                if f & short:
                    out += bytes([r.randrange(256)])
                elif not f & same:
                    out += u16(r.choice((0, 100, -100, 32767, -32768, r.randrange(65536))))
    else:
        out = u16(-1, 0, 0, 100, 100)
        parts = r.randrange(1, 4)
        for i in range(parts):
            flags = r.getrandbits(13) & ~0x20
            if r.random() < 0.6:
                flags |= 2
            if i + 1 < parts:
                flags |= 0x20
            child = r.randrange(count + 1) if r.random() < 0.95 else r.randrange(65536)
            out += u16(flags, child)
            if flags & 1:
                out += u16(r.choice((0, 1, 2, 5, 100, -3, r.randrange(65536))), r.choice((0, 1, 2, -7, r.randrange(65536))))
            else:
                out += bytes([r.choice((0, 1, 2, 5, 253, r.randrange(256))), r.choice((0, 1, 2, 250, r.randrange(256)))])
            scales = 1 if flags & 8 else 2 if flags & 0x40 else 4 if flags & 0x80 else 0
            out += u16(*(r.choice((0x4000, 0xC000, 0x2000, 0, 0x7FFF, r.randrange(65536))) for _ in range(scales)))
    if r.random() < 0.15:
        out = out[: r.randrange(len(out) + 1)]
    return out


def subtable(r):
    k = r.choice((0, 4, 4, 6, 12, 12, 2))
    near = lambda: r.choice((0, 32, 65, 66, 97, 0xF041, 0x4E00, 0xFFF0, 0xFFFF, r.randrange(65536)))
    if k == 0:
        return u16(0, 262, 0) + bytes(r.randrange(6) for _ in range(r.choice((256, 256, 100))))
    if k == 4:
        n = r.randrange(1, 5)
        starts = [near() for _ in range(n)]
        ends = [min(0xFFFF, s + r.choice((0, 1, 5, 300, 65535))) if r.random() < 0.95 else s - 1 for s in starts]
        deltas = [r.choice((0, 1, -1, 100, r.randrange(65536))) for _ in range(n)]
        ranges = [r.choice((0, 0, 0, 2, 4, 2 * n, r.randrange(64))) for _ in range(n)]
        return u16(4, 16 + 8 * n + 16, 0, 2 * n, 0, 0, 0) + u16(*ends) + u16(0) + u16(*starts) + u16(*deltas) + u16(*ranges) + u16(*(r.randrange(8) for _ in range(8)))
    if k == 6:
        gids = [r.randrange(8) for _ in range(r.randrange(6))]
        return u16(6, 10 + 2 * len(gids), 0, near(), len(gids) if r.random() < 0.9 else 60000) + u16(*gids)
    if k == 12:
        groups = []
        for _ in range(r.randrange(5)):
            start = r.choice((0, 65, 66, 0x1F600, 0xFFFFFFF0, r.randrange(1 << 32)))
            end = start + r.choice((0, 1, 2, 5, 70000, 300000, -1))
            groups.append(u32(start, end, r.choice((0, 1, 2, 65535, 65536, 0xFFFFFFFF))))
        return u16(12, 0) + u32(16 + 12 * len(groups), 0, len(groups) if r.random() < 0.9 else 0xFFFFFFFF) + b"".join(groups)
    return u16(2, 20, 0) + bytes(14)


def generated_font(r):
    count = r.randrange(1, 8)
    glyphs = [glyph(r, count) for _ in range(count)]
    long_loca = r.random() < 0.6
    glyf, offsets = b"", [0]
    for g in glyphs:
        if not long_loca and len(g) % 2:
            g += b"\0"
        glyf += g
        offsets.append(len(glyf))
    if r.random() < 0.15:
        offsets[r.randrange(len(offsets))] = r.randrange(len(glyf) + 50)
    loca = u32(*offsets) if long_loca else u16(*(o // 2 for o in offsets))
    head = bytearray(54)
    struct.pack_into(">H", head, 18, r.choice((1000, 1000, 2048, 16, 1, 0, 65535)))
    struct.pack_into(">H", head, 50, r.choice((0, 0, 0, 2)) if not long_loca else 1)
    if r.random() < 0.9:
        struct.pack_into(">H", head, 50, int(long_loca))
    maxp = bytearray(6)
    struct.pack_into(">H", maxp, 4, count if r.random() < 0.9 else r.randrange(20))
    subs = [(r.choice((3, 3, 0, 1, 2)), r.choice((0, 1, 10, 3)), subtable(r)) for _ in range(r.choice((0, 1, 2, 3, 3, 5, 34)))]
    cmap, offset = u16(0, len(subs)), 4 + 8 * len(subs)
    for platform, encoding, sub in subs:
        cmap += u16(platform, encoding) + u32(offset if r.random() < 0.97 else r.randrange(1 << 20))
        offset += len(sub)
    cmap += b"".join(s for _, _, s in subs)
    hhea = bytearray(36)
    metrics = r.randrange(0, count + 3)
    struct.pack_into(">H", hhea, 34, metrics)
    hmtx = b"".join(u16(r.randrange(2000), 0) for _ in range(metrics if r.random() < 0.9 else r.randrange(4)))
    listed = r.randrange(count + 3)
    post = u32(r.choice((0x20000, 0x20000, 0x30000))) + bytes(28) + u16(listed)
    post += u16(*(r.choice((0, 3, 34, 68, 97, 98, 257, 258, 259, 258, 260, r.randrange(400))) for _ in range(listed)))
    for _ in range(r.randrange(4)):
        name = r.choice((b"A", b"space", b"nada", b".notdef", b"g1", b"", b"z" * 255))
        post += bytes([len(name)]) + name
    if r.random() < 0.2:
        post = post[: r.randrange(len(post) + 1)]
    parts = [(b"cmap", cmap), (b"glyf", glyf), (b"head", bytes(head)), (b"hhea", bytes(hhea)), (b"hmtx", hmtx), (b"loca", loca), (b"maxp", bytes(maxp)), (b"post", post)]
    if r.random() < 0.2:
        parts.remove(r.choice(parts))
    if r.random() < 0.1 and parts:
        parts.append(r.choice(parts))
    r.shuffle(parts)
    directory, offset = b"", 12 + 16 * len(parts)
    for tag, body in parts:
        directory += tag + u32(0, offset, len(body))
        offset += len(body)
    font = r.choice((b"\0\1\0\0", b"\0\1\0\0", b"true", b"OTTO", b"zzzz")) + u16(len(parts), 0, 0, 0) + directory + b"".join(b for _, b in parts)
    if r.random() < 0.08:
        font = b"ttcf" + u32(0x10000, 1, 16) + font
    if r.random() < 0.1:
        font = damage(r, font, tables(font))
    return font


def font_cases(r, fonts, n):
    assets = []
    for folder, name in (("liberation-sans", "LiberationSans-Regular.ttf"), ("liberation-serif", "TeseoSerif.ttf")):
        with open(os.path.join(ASSETS, folder, name), "rb") as h:
            assets.append(h.read())
    out = [font_case(f, 100000) for f in assets]
    fonts = list(fonts)
    r.shuffle(fonts)
    out += [font_case(f, 500) for f in fonts]
    small = sorted(fonts, key=len)[: max(len(fonts) * 2 // 3, 1)]
    for count, pool, limit in ((n(60), assets[:1], 60), (n(300), assets[1:], 60), (n(1600), small, 40)):
        for _ in range(count if pool else 0):
            f = r.choice(pool)
            out.append(font_case(damage(r, f, tables(f)), limit))
    out += [font_case(generated_font(r), 50) for _ in range(n(5000))]
    out += [font_case(f, 50) for f in (b"", b"ttcf", b"\0\1\0\0", b"\0\1\0\0\0\0", b"ttcf" + u32(0, 0, 0xFFFFFFFF))]
    return out


# ------------------------------------------------------------------ pasada


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("corpus", nargs="?", default=CORPUS)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=1.0)
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    n = lambda k: max(int(k * a.scale), 1)
    fonts, contents = scan(a.corpus)
    groups = {"léxico": lex_cases(r, contents, n), "fuentes": font_cases(r, fonts, n)}
    print("corpus: %d programas de fuente, %d flujos (%.0f s)" % (len(fonts), sum(map(len, contents.values())), time.time() - t0))

    with tempfile.TemporaryDirectory(prefix="content") as t:
        files = []
        for group, cases in groups.items():
            batch, size = [], 0
            for c in cases + [None]:
                if c is None or len(batch) >= 500 or (batch and size + len(c) > 3 << 20):
                    if batch:
                        path = os.path.join(t, "%04d" % len(files))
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
                    x = subprocess.run([binary, "content", job[1]], capture_output=True, timeout=600)
                    out.append((x.returncode, x.stdout, x.stderr))
                except subprocess.TimeoutExpired:
                    out.append(("plazo", b"", b""))
            return job, out

        mark = re.compile(rb"^== \d+\n", re.M)
        total = bad = errors = lines = panics = size = 0
        paths = dict.fromkeys(FLAWS, 0)
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for (group, path, batch), ((cb, ob, eb), (cr, orr, er)) in ex.map(run, files):
                total += len(batch)
                size += len(orr)
                lines += orr.count(b"\n")
                errors += orr.count(b"E ")
                for name, found in FLAWS.items():
                    paths[name] += sum(1 for _ in found(orr))
                if cr != 0:
                    panics += 1
                if cb == 0 and cr == 0 and ob == orr:
                    continue
                left, right = mark.split(ob)[1:], mark.split(orr)[1:]
                wrong = [i for i in range(min(len(left), len(right))) if left[i] != right[i]]
                at = wrong[0] if wrong else min(len(left), len(right)) - (1 if cb != cr else 0)
                bad += max(len(wrong), 1)
                kept = os.path.join(tempfile.gettempdir(), "content-fallo-%s" % os.path.basename(path))
                with open(kept, "wb") as h:
                    h.write(batch[max(0, min(at, len(batch) - 1))])
                print("DIFERENCIA %s: salida Blood %s, Rust %s, caso %d, guardado en %s" % (group, cb, cr, at, kept))
                if eb:
                    print("  blood:", eb[-400:].decode("utf-8", "replace"))
                if er:
                    print("  rust:", er[-400:].decode("utf-8", "replace"))
                if wrong:
                    x, y = left[at].split(b"\n"), right[at].split(b"\n")
                    k = next((i for i in range(min(len(x), len(y))) if x[i] != y[i]), min(len(x), len(y)))
                    print("  línea %d\n  blood %r\n  rust  %r" % (k, x[k : k + 1], y[k : k + 1]))
    print(
        "content: %d casos (%s), %d líneas, %.0f MB, %d errores comparados, %d lotes con pánico en Rust, %d diferencias, %.0f s"
        % (total, ", ".join("%s %d" % (k, len(v)) for k, v in groups.items()), lines, size / 1e6, errors, panics, bad, time.time() - t0)
    )
    print("caminos nuevos: " + ", ".join("%s %d" % kv for kv in paths.items()))
    return 1 if bad or not all(paths.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
