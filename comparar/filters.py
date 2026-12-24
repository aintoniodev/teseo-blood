"""Compara `comparar filters` (Blood) con `referencia filters` (Rust) byte a byte.

uso: python3 -I filters.py BLOOD RUST CARPETA_DE_PDF... [--seed 1] [--jobs 2] [--scale 0.6]

Casos: ASCIIHex, ASCII85, RunLength, LZW, Flate y Brotli con predictores (todas las combinaciones, válidas o no), CCITT
con un codificador de referencia en todas sus formas, `decode_mmr`, cadenas y sus `/Filter` y `/DecodeParms` rotos,
ruido, flujos sacados de los PDF de las carpetas; y de todo ello cortes y mutaciones. Cada archivo lleva muchos casos.
"""
import argparse, base64, concurrent.futures as cf, glob, hashlib, os, random, re, struct, subprocess, tempfile, time, zlib

SRC = "/tmp/teseo-blood/rust-nuevo/src"
U64 = 2**64 - 1

def ser(v):
    """Un valor de Python como texto PDF. `bytes` va tal cual, `str` es un nombre, `("ref", k)` una referencia."""
    if v is None:
        return b"null"
    if v is True:
        return b"true"
    if v is False:
        return b"false"
    if isinstance(v, int):
        return b"%d" % v
    if isinstance(v, float):
        return b"%.3f" % v
    if isinstance(v, str):
        return name(v.encode("latin-1"))
    if isinstance(v, bytes):
        return v
    if isinstance(v, tuple):
        return b"%d 0 R" % v[1]
    if isinstance(v, list):
        return b"[" + b" ".join(ser(x) for x in v) + b"]"
    return b"<<" + b" ".join(name(k.encode("latin-1")) + b" " + ser(x) for k, x in v.items()) + b">>"

def name(b):
    return b"/" + b"".join(bytes([c]) if chr(c).isalnum() and c < 128 else b"#%02x" % c for c in b)

def blob(b):
    return struct.pack("<I", len(b)) + b

def options(caps, row_bytes=0, height=0, fail_at=0):
    out = struct.pack("<I", len(caps))
    for limit, truncate in caps:
        out += struct.pack("<QB", limit, truncate)
    return out + struct.pack("<QQQ", row_bytes, height, fail_at)

def chain_case(dictionary, data, caps, objects=(), rows=(0, 0, 0), text=None):
    if text is None:
        text = b"[" + ser(dictionary) + b" " + b" ".join(ser(o) for o in objects) + b"]"
    return b"F" + blob(text) + blob(data) + blob(options(caps, *rows))

def mmr_case(data, columns, rows):
    return b"M" + blob(b"") + blob(data) + blob(struct.pack("<QQ", columns, rows))

def one(filt, parms=None):
    d = {"Filter": filt}
    if parms is not None:
        d["DecodeParms"] = parms
    return d

def caps_for(r, size, many=False, huge=False):
    """Topes alrededor del tamaño de la salida y algunos sueltos, con y sin truncar."""
    near = [0, 1, max(size - 1, 0), size, size + 1, size // 2, r.randrange(size + 2), 100, 4096, 1 << 20, 1 << 24]
    if huge:
        near += [U64, U64 - 1, 1 << 30]
    picks = r.sample(near, 6 if many else 3)
    return [(c, r.getrandbits(1)) for c in picks] + [(1 << 22, 1)]

def mutate(r, data):
    b = bytearray(data)
    for _ in range(r.choice([1, 1, 2, 4, 12])):
        if not b:
            b += bytes([r.getrandbits(8)])
            continue
        i = r.randrange(len(b))
        roll = r.random()
        if roll < .35:
            b[i] ^= 1 << r.randrange(8)
        elif roll < .6:
            b[i] = r.getrandbits(8)
        elif roll < .75:
            del b[i:i + r.randint(1, 6)]
        elif roll < .9:
            b[i:i] = r.randbytes(r.randint(1, 6))
        else:
            b[i:i] = b[i:i + r.randint(1, 30)]
    return bytes(b)

def damage(r, data):
    if r.random() < .4 and data:
        return data[:r.randrange(len(data))]
    return mutate(r, data)

def payload(r, most=3000):
    n = r.choice([0, 1, 2, 3, 4, 5, 7, 8, 63, 64, 65, r.randrange(most), r.randrange(most)])
    roll = r.random()
    if roll < .3:
        return r.randbytes(n)
    if roll < .5:
        return bytes(n)
    if roll < .7:
        out = bytearray()
        while len(out) < n:
            out += bytes([r.getrandbits(8)]) * r.choice([1, 2, 3, 127, 128, 129, 130, 300])
        return bytes(out[:n])
    words = [r.randbytes(r.randrange(1, 9)) for _ in range(8)]
    out = bytearray()
    while len(out) < n:
        out += r.choice(words)
    return bytes(out[:n])

# Codificadores.
def spaced(r, text):
    if r.random() < .5:
        return text
    out = bytearray()
    for c in text:
        out.append(c)
        if r.random() < .08:
            out += r.choice([b" ", b"\n", b"\r", b"\t", b"\f", b"\0", b"\x0b", b"\xa0"] if r.random() < .1 else [b" ", b"\n", b"\r", b"\t", b"\f", b"\0"])
    return bytes(out)

def hex_encode(r, data):
    text = data.hex().encode()
    if r.random() < .5:
        text = bytes(c ^ 32 if 97 <= c <= 102 and r.random() < .5 else c for c in text)
    if r.random() < .15 and text:
        text = text[:-1]
    return spaced(r, text) + r.choice([b">", b">", b"", b">zz", b" >"])

def a85_encode(r, data):
    text = base64.a85encode(data)
    if r.random() < .3:
        text = b"<~" + text
    if r.random() < .2:
        text = r.choice([b" ", b"\n\n", b"\0\r"]) + text
    return spaced(r, text) + r.choice([b"~>", b"~>", b"~>", b"", b"~", b"~>uu{", b"z", b"!", b"!!", b"!~>", b"uuuu", b"uuuuu~>", b"s8W-!~>", b"s8W-\"~>"])

def run_encode(r, data):
    out = bytearray()
    i = 0
    while i < len(data):
        same = 1
        while i + same < len(data) and same < 128 and data[i + same] == data[i]:
            same += 1
        if same > 1 and r.random() < .9:
            out += bytes([257 - same, data[i]])
            i += same
        else:
            n = min(r.choice([1, 2, 5, 127, 128]), len(data) - i)
            out.append(n - 1)
            out += data[i:i + n]
            i += n
    return bytes(out) + r.choice([b"\x80", b"\x80", b"", b"\x80abc"])

def lzw_encode(r, data, early, clears=True, sometimes=0.0):
    out, acc, held = bytearray(), 0, 0
    def emit(code, width):
        nonlocal acc, held
        acc = ((acc << width) | code) & 0xFFFFFFFFFF
        held += width
        while held >= 8:
            held -= 8
            out.append(acc >> held & 255)
    table, nxt, width, cur = {}, 258, 9, None
    emit(256, width)
    for byte in data:
        if cur is None:
            cur = byte
            continue
        if (cur, byte) in table:
            cur = table[cur, byte]
            continue
        emit(cur, width)
        if nxt < 4096:
            table[cur, byte] = nxt
        nxt += 1
        if nxt - 1 + early >= 1 << width and width < 12:
            width += 1
        if (clears and nxt >= 4094) or r.random() < sometimes:
            emit(256, width)
            table, nxt, width = {}, 258, 9
        cur = byte
    if cur is not None:
        emit(cur, width)
        nxt += 1
        if nxt - 1 + early >= 1 << width and width < 12:
            width += 1
    if r.random() < .8:
        emit(257, width)
        emit(0, 7)
    return bytes(out)

def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c

def png_encode(r, data, row, pixel):
    out, above = bytearray(), bytearray(row)
    fixed = r.choice([None, None, None, 0, 1, 2, 3, 4])
    for y in range(0, len(data), row):
        line = data[y:y + row]
        tag = fixed if fixed is not None else r.randrange(5)
        out.append(tag)
        for i, v in enumerate(line):
            left = line[i - pixel] if i >= pixel else 0
            up = above[i]
            corner = above[i - pixel] if i >= pixel else 0
            guess = (0, left, up, (left + up) // 2, paeth(left, up, corner))[tag]
            out.append((v - guess) & 255)
        above[:len(line)] = line
    return bytes(out)

def stored(data):
    out = bytearray(b"\x78\x01")
    at = 0
    while True:
        block = data[at:at + 0xFFFF]
        at += len(block)
        last = at == len(data)
        out += bytes([last]) + struct.pack("<HH", len(block), len(block) ^ 0xFFFF) + block
        if last:
            break
    return bytes(out) + struct.pack(">I", zlib.adler32(data))

def deflate(r, data):
    if r.random() < .15:
        return stored(data)
    c = zlib.compressobj(r.choice([1, 6, 9]), zlib.DEFLATED, 15, 9, r.choice([0, 0, zlib.Z_FIXED, zlib.Z_RLE, zlib.Z_HUFFMAN_ONLY]))
    return c.compress(data) + c.flush()

# CCITT: el codificador de referencia de las pruebas de Rust.
def fax_tables():
    src = open(SRC + "/filters/ccitt/tables.rs", encoding="utf-8").read()
    out = []
    for n in ("WHITE_CODES", "BLACK_CODES", "EXTENDED_CODES"):
        body = re.search(r"const %s: \[&str; \d+\] = \[(.*?)\];" % n, src, re.S)
        out.append(re.findall(r'"([01]+)"', body.group(1)))
    return out

WHITE, BLACK, EXTENDED = fax_tables()
EOL = "000000000001"

def t4_run(out, run, black):
    codes = BLACK if black else WHITE
    while run >= 2560:
        out.append(EXTENDED[12])
        run -= 2560
    if run >= 1792:
        i = (run - 1792) // 64
        out.append(EXTENDED[i])
        run -= 1792 + 64 * i
    elif run >= 64:
        out.append(codes[63 + run // 64])
        run %= 64
    out.append(codes[run])

def changes(row):
    out, before = [], 0
    for x, v in enumerate(row):
        if v != before:
            out.append(x)
            before = v
    return out

def first_after(lst, after, width):
    return next((x for x in lst if x > after), width)

def encode_2d(out, row, ref):
    width = len(row)
    ch, rch = changes(row), changes(ref)
    a0, color = -1, 0
    while a0 < width:
        a1 = first_after(ch, a0, width)
        b1 = next((x for x in rch if x > a0 and ref[x] != color), width)
        b2 = first_after(rch, b1, width)
        if b2 < a1:
            out.append("0001")
            a0 = b2
        elif abs(a1 - b1) <= 3:
            out.append({0: "1", 1: "011", 2: "000011", 3: "0000011", -1: "010", -2: "000010", -3: "0000010"}[a1 - b1])
            a0, color = a1, color ^ 1
        else:
            a2 = first_after(ch, a1, width)
            out.append("001")
            t4_run(out, a1 - max(a0, 0), color == 1)
            t4_run(out, a2 - a1, color == 0)
            a0 = a2

def encode_1d(out, row):
    at, black, width = 0, False, len(row)
    while at < width:
        end = at
        while end < width and (row[end] == 1) == black:
            end += 1
        t4_run(out, end - at, black)
        at, black = end, not black

def to_bytes(bits):
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big") if bits else b""

def fax_encode(rows, width, k, eol, align, fill, end_block):
    parts, length = [], 0
    def add(s):
        nonlocal length
        parts.append(s)
        length += len(s)
    reference = bytes(width)
    for y, row in enumerate(rows):
        if k >= 0 and eol:
            if fill:
                add("0" * ((-(length + 12)) % 8))
            add(EOL)
        if align and (k < 0 or not eol):
            add("0" * (-length % 8))
        one_d = k == 0 or (k > 0 and y % k == 0)
        if k > 0:
            add("1" if one_d else "0")
        out = []
        if k < 0 or (k > 0 and not one_d):
            encode_2d(out, row, reference)
        else:
            encode_1d(out, row)
        add("".join(out))
        reference = row
    if end_block:
        for _ in range(2 if k < 0 else 6):
            add(EOL)
            if k > 0:
                add("1")
    return to_bytes("".join(parts))

SIZES = [1, 2, 3, 6, 7, 9, 31, 63, 64, 65, 127, 128, 200, 1727, 1728, 1729, 2560, 2561]

def fax_rows(r, width, height):
    rows = []
    for y in range(height):
        pick = r.randrange(8)
        if y == 0 or pick == 0:
            row, color = bytearray(), r.getrandbits(1)
            while len(row) < width:
                row += bytes([color]) * min(r.choice(SIZES), 1 + r.randrange(width), width - len(row))
                color ^= 1
        elif pick in (1, 2):
            row = bytes([pick - 1]) * width
        else:
            row = bytearray(rows[-1])
            if pick > 4:
                for _ in range(r.randint(1, 4)):
                    at = r.choice([0, width - 1, r.randrange(width)])
                    for j in range(at, min(width, at + 1 + r.randrange(70))):
                        row[j] ^= 1
        rows.append(bytes(row))
    return rows

def fax_sample(r):
    width = r.choice([1, 2, 7, 8, 9, 16, 17, 64, 65, 513, 1728, 1729, 2600, r.randint(1, 300), r.randint(1, 100), r.choice([5000, 12000])])
    height = r.randint(1, 4 if width > 3000 else 20)
    rows = fax_rows(r, width, height)
    k = r.choice([-1, -1, -1, 0, 0, 2, 3, 4, 1, -2, -100, 1000000])
    eol, align, end_block = r.random() < .4, r.random() < .3, r.random() < .5
    fill = r.random() < .5
    data = fax_encode(rows, width, k, eol, align, fill, end_block)
    parms = {"K": k, "Columns": width}
    if r.random() < .6:
        parms["Rows"] = r.choice([height, height, height - 1, height + 3, 0, -5, 2 * height, 1])
    if r.random() < .4:
        parms["BlackIs1"] = r.getrandbits(1) == 1
    if align or r.random() < .08:
        parms["EncodedByteAlign"] = align if r.random() < .9 else not align
    if eol or r.random() < .1:
        parms["EndOfLine"] = eol if r.random() < .9 else not eol
    if not end_block and r.random() < .3 or r.random() < .05:
        parms["EndOfBlock"] = r.getrandbits(1) == 1
    if width == 1728 and r.random() < .5:
        del parms["Columns"]
    if r.random() < .08:
        parms[r.choice(["K", "Columns", "Rows", "BlackIs1", "EncodedByteAlign", "EndOfLine", "EndOfBlock"])] = r.choice(
            [None, True, 0, -1, 1, "x", 1.5, b"(1)", 1 << 20, (1 << 20) + 1, 1 << 62, -(1 << 63), (1 << 63) - 1])
    stride = (width + 7) // 8
    return data, parms, width, height, stride * height

# Predictores.
def predictor_cases(r, count):
    cases = []
    kinds = [1, 2, 10, 11, 12, 13, 14, 15, 0, 3, 9, 16, -1, 1 << 40, None, "x", 2.0]
    colors = [None, 1, 2, 3, 4, 5, 31, 32, 0, 33, -1, 1 << 40]
    depths = [None, 1, 2, 4, 8, 16, 0, 3, 7, 32, -8, 1 << 40]
    columns = [None, 1, 2, 3, 5, 7, 8, 9, 17, 100, 0, -1, 1 << 21, 1 << 26, (1 << 26) + 1, 1 << 29, 1 << 62, (1 << 63) - 1]
    good_colors, good_depths, good_columns = [1, 1, 2, 3, 4, 5, 32], [1, 2, 4, 8, 8, 8, 16], [1, 2, 3, 5, 7, 8, 9, 17, 100, 333]
    for i in range(count):
        wild = i % 5 == 0
        parms = {}
        for key, odd, good in (("Predictor", kinds, [2, 10, 11, 12, 13, 14, 15]), ("Colors", colors, good_colors),
                               ("BitsPerComponent", depths, good_depths), ("Columns", columns, good_columns)):
            value = r.choice(odd if wild else good)
            if value is not None or (wild and r.random() < .5):
                parms[key] = value
        kind = parms.get("Predictor", 1)
        c = parms.get("Colors", 1)
        b = parms.get("BitsPerComponent", 8)
        n = parms.get("Columns", 1)
        small = all(isinstance(v, int) for v in (c, b, n)) and 0 < c <= 32 and 0 < b <= 16 and 0 < n <= 4000
        row = (c * b * n + 7) // 8 if small else r.randint(1, 40)
        row = max(row, 1)
        pixel = max((c * b + 7) // 8, 1) if small else 1
        length = r.choice([0, 1, row - 1, row, row + 1, 2 * row, 3 * row, r.randrange(5 * row + 2), 11 * row])
        length = min(length, 20000)
        data = payload(r, 2) if length == 0 else r.randbytes(length)
        roll = r.random()
        if isinstance(kind, int) and 10 <= kind <= 15:
            encoded = png_encode(r, data, row, pixel) if roll < .7 else r.randbytes(length)
            if .6 < roll < .8 and encoded:
                b2 = bytearray(encoded)
                b2[r.randrange(len(b2))] = r.choice([0, 1, 2, 3, 4, 5, 9, 255])
                encoded = bytes(b2)
            if roll > .9 and encoded:
                encoded = encoded[:r.randrange(len(encoded))]
        else:
            encoded = data
        which = r.random()
        if which < .7:
            filt, raw = "FlateDecode", deflate(r, encoded)
        else:
            early = r.choice([0, 1])
            filt, raw = "LZWDecode", lzw_encode(r, encoded, early)
            parms["EarlyChange"] = early
        if r.random() < .15:
            raw = damage(r, raw)
        caps = caps_for(r, len(data), many=r.random() < .2)
        rows = (0, 0, 0)
        if r.random() < .6:
            want = row if r.random() < .85 else r.choice([0, row + 1, max(row - 1, 0), 1])
            height = r.choice([1, len(data) // row, len(data) // row + 1, len(data) // row + 3, 2])
            rows = (want, min(height, 3000), r.choice([0, 0, 0, 1, 2, 5]))
        cases.append(chain_case(one(filt, parms), raw, caps, rows=rows))
    return cases

FULL = ["ASCIIHexDecode", "ASCII85Decode", "LZWDecode", "FlateDecode", "RunLengthDecode", "CCITTFaxDecode", "BrotliDecode", "Crypt"]
SHORT = {"ASCIIHexDecode": "AHx", "ASCII85Decode": "A85", "LZWDecode": "LZW", "FlateDecode": "Fl", "RunLengthDecode": "RL", "CCITTFaxDecode": "CCF"}

def simple_cases(r, count):
    cases = []
    enc = {
        "ASCIIHexDecode": hex_encode,
        "ASCII85Decode": a85_encode,
        "RunLengthDecode": run_encode,
        "FlateDecode": deflate,
    }
    for i in range(count):
        filt = r.choice(["ASCIIHexDecode", "ASCII85Decode", "RunLengthDecode", "LZWDecode", "FlateDecode", "Crypt"])
        data = payload(r, 30000 if i % 40 == 0 else 2000)
        parms = None
        if filt == "LZWDecode":
            early = r.choice([0, 1, 1])
            raw = lzw_encode(r, data, early, sometimes=r.choice([0, 0, .002, .05]))
            parms = r.choice([{"EarlyChange": early}, {"EarlyChange": early}, {} if early else {"EarlyChange": 0},
                              {"EarlyChange": r.choice([2, -1, None, True, "x", 0.0, early])}])
        elif filt == "Crypt":
            raw = data
        else:
            raw = enc[filt](r, data)
        roll = r.random()
        if roll < .25:
            raw = damage(r, raw)
        elif roll < .29:
            raw = r.randbytes(r.randrange(200))
        written = SHORT.get(filt, filt) if r.random() < .3 else filt
        cases.append(chain_case(one(written, parms), raw, caps_for(r, len(data), many=r.random() < .2, huge=True)))
    # LZW con la tabla llena y sin borrados, y largas.
    for early in (0, 1):
        for clears in (True, False):
            data = r.randbytes(9000)
            raw = lzw_encode(r, data, early, clears=clears)
            for cut in (raw, raw[:len(raw) // 2], mutate(r, raw)):
                cases.append(chain_case(one("LZWDecode", {"EarlyChange": early}), cut, caps_for(r, len(data), many=True)))
    return cases

def noise_cases(r, count):
    cases = []
    alphabets = [None, b"0123456789abcdefABCDEF >\n\0z", b"!\"#uvz~<> \n5s8W-", bytes(range(120, 140)), b"\x80\x81\xff\x00\x01\x7f", b"\x00\x00\x00\x01\x10\x80"]
    for _ in range(count):
        filt = r.choice(FULL)
        alphabet = r.choice(alphabets)
        n = r.choice([0, 1, 2, 3, r.randrange(100), r.randrange(1200)])
        raw = r.randbytes(n) if alphabet is None else bytes(r.choice(alphabet) for _ in range(n))
        if filt == "FlateDecode" and r.random() < .7:
            raw = b"\x78\x9c" + raw
        parms = None
        if filt == "CCITTFaxDecode":
            parms = {"K": r.choice([-1, 0, 1, 4]), "Columns": r.choice([1, 8, 72, 1728, r.randint(1, 3000)])}
            for key in ("BlackIs1", "EncodedByteAlign", "EndOfLine", "EndOfBlock"):
                if r.random() < .25:
                    parms[key] = r.getrandbits(1) == 1
            if r.random() < .3:
                parms["Rows"] = r.choice([0, 1, 10, 1 << 40, (1 << 63) - 1])
        cases.append(chain_case(one(filt, parms), raw, [(r.choice([0, 1, 100, 5000, 1 << 20]), r.getrandbits(1)), (1 << 18, 1), (1 << 22, 0)]))
    return cases

def fax_cases(r, count):
    cases = []
    for i in range(count):
        data, parms, width, height, size = fax_sample(r)
        if r.random() < .35:
            data = damage(r, data)
        caps = caps_for(r, size, many=r.random() < .2)
        cases.append(chain_case(one(r.choice(["CCITTFaxDecode", "CCF"]), parms), data, caps))
    return cases

def mmr_cases(r, count):
    cases = []
    for i in range(count):
        width = r.choice([1, 8, 9, 64, 65, 513, 1728, r.randint(1, 300)])
        height = r.randint(1, 20)
        rows = fax_rows(r, width, height)
        data = fax_encode(rows, width, -1, False, False, False, r.random() < .7)
        data += r.choice([b"", b"", r.randbytes(5)])
        if r.random() < .4:
            data = damage(r, data)
        if r.random() < .05:
            data = r.randbytes(r.randrange(60))
        columns = width if r.random() < .9 else r.choice([0, 1, width + 1, 1 << 20, (1 << 20) + 1, U64])
        count_rows = r.choice([height, height, height, height - 1, height + 4, 0, 1])
        if columns > 100000:
            count_rows = min(count_rows, 3)
        cases.append(mmr_case(data, columns, count_rows))
    return cases

def libtiff_cases(r):
    src = open(SRC + "/filters/tests.rs", encoding="utf-8").read()
    cases = []
    for prefix, width, height in (("SMALL", 37, 12), ("WIDE", 5500, 14)):
        for suffix, k in (("G31", 0), ("G32", 4), ("G4", -1)):
            raw = bytes.fromhex(re.search(r'const %s_%s: &str = "([0-9a-f]+)";' % (prefix, suffix), src).group(1))
            size = (width + 7) // 8 * height
            for black in (False, True):
                parms = {"K": k, "Columns": width, "Rows": height, "BlackIs1": black}
                cases.append(chain_case(one("CCITTFaxDecode", parms), raw, [(1 << 22, 0), (size, 0), (size - 1, 1), (100, 0)]))
            for i in range(60):
                parms = {"K": r.choice([k, k, k, -1, 0, 4]), "Columns": r.choice([width, width, width - 1, width + 1])}
                if r.random() < .5:
                    parms["Rows"] = height
                cases.append(chain_case(one("CCITTFaxDecode", parms), damage(r, raw), [(1 << 20, 0), (r.randrange(size + 1), r.getrandbits(1))]))
                if k == -1 and i < 30:
                    cases.append(mmr_case(damage(r, raw), width, height))
    return cases

def brotli_cases(r, count):
    streams = []
    for path in sorted(glob.glob(SRC + "/brotli/fixtures/*.br")):
        if os.path.getsize(path) < 200000:
            with open(path, "rb") as h:
                streams.append(h.read())
    streams.append(bytes.fromhex("8f028002010202010103"))
    cases = []
    for i in range(count):
        raw = r.choice(streams)
        if i % 3:
            raw = damage(r, raw)
        parms = None
        if r.random() < .5:
            parms = {"Predictor": r.choice([1, 2, 10, 12, 15, 3]), "Columns": r.choice([1, 2, 5, 16]), "Colors": r.choice([1, 3])}
        cases.append(chain_case(one("BrotliDecode", parms), raw, [(r.choice([0, 1, 4, 100, 5000]), r.getrandbits(1)), (1 << 20, r.getrandbits(1))]))
    return cases

def encode_stage(r, filt, data):
    if filt == "ASCIIHexDecode":
        return hex_encode(r, data), None
    if filt == "ASCII85Decode":
        return a85_encode(r, data), None
    if filt == "RunLengthDecode":
        return run_encode(r, data), None
    if filt == "Crypt":
        return data, r.choice([None, {"Name": "StdCF"}, {"Name": ("ref", 1)}, {}])
    parms = None
    if r.random() < .4:
        colors, columns = r.choice([1, 3]), r.choice([1, 4, 10, 31])
        kind = r.choice([2, 10, 12, 14, 15])
        row = colors * columns
        if kind >= 10:
            data = png_encode(r, data, row, colors)
        parms = {"Predictor": kind, "Colors": colors, "Columns": columns}
    if filt == "FlateDecode":
        return deflate(r, data), parms
    early = r.choice([0, 1])
    return lzw_encode(r, data, early), dict(parms or {}, EarlyChange=early)

def junk(r):
    return r.choice([None, True, False, 0, 1, -1, 3.5, b"(FlateDecode)", b"<00>", "Fl", "FlateDecode", "DCT", "DCTDecode", "JPXDecode",
                     "Identity", "A\xff\xfe", "\xc3\xa9", "a b#", "\xed\xa0\x80", "\xf0\x9f", [], ["Fl"], {}, {"Predictor": 2},
                     ("ref", 1), ("ref", 2), ("ref", 50), ("ref", 900000), ("ref", 900001)])

def chain_cases(r, count):
    cases = []
    kinds = ["ASCIIHexDecode", "ASCII85Decode", "RunLengthDecode", "FlateDecode", "FlateDecode", "LZWDecode", "Crypt"]
    for i in range(count):
        data = payload(r, 1500)
        names, parms = [], []
        raw = data
        for _ in range(r.choice([0, 1, 2, 2, 2, 3, 3, 4])):
            filt = r.choice(kinds)
            raw, p = encode_stage(r, filt, raw)
            names.insert(0, SHORT.get(filt, filt) if r.random() < .25 else filt)
            parms.insert(0, p)
        if i % 9 == 0 and names:
            fax, p, *_ = fax_sample(r)
            names, parms, raw = names + ["CCITTFaxDecode"], parms + [p], fax
            for stage in reversed(range(len(names) - 1)):
                raw, parms[stage] = encode_stage(r, names[stage] if names[stage] in kinds else "FlateDecode", raw)
                names[stage] = names[stage] if names[stage] in kinds else "FlateDecode"
        objects = [junk(r), junk(r)]
        d = {}
        if names:
            d["Filter"] = names if len(names) > 1 or r.random() < .3 else names[0]
        if any(p is not None for p in parms) or r.random() < .2:
            d["DecodeParms"] = parms if len(parms) != 1 or r.random() < .3 else parms[0]
        # Referencias indirectas en cualquier nivel.
        def hide(v):
            if r.random() < .1:
                objects.append(v)
                return ("ref", len(objects))
            return v
        if "Filter" in d:
            if isinstance(d["Filter"], list):
                d["Filter"] = [hide(x) for x in d["Filter"]]
            d["Filter"] = hide(d["Filter"])
        if "DecodeParms" in d:
            v = d["DecodeParms"]
            if isinstance(v, list):
                v = [hide({k: hide(x) for k, x in p.items()} if isinstance(p, dict) else p) for p in v]
            elif isinstance(v, dict):
                v = {k: hide(x) for k, x in v.items()}
            d["DecodeParms"] = hide(v)
        broken = r.random()
        if broken < .2:
            key = r.choice(["Filter", "DecodeParms"])
            roll = r.random()
            if roll < .4:
                d[key] = junk(r)
            elif roll < .55:
                d[key] = [junk(r) for _ in range(r.randint(1, 3))]
            elif roll < .65 and isinstance(d.get(key), list) and d[key]:
                d[key][r.randrange(len(d[key]))] = junk(r)
            elif roll < .72 and isinstance(d.get(key), list):
                d[key] = d[key][:-1] if r.random() < .5 else d[key] + [None]
            elif roll < .82:
                d["Filter"] = [r.choice(["Crypt", "Fl", "AHx"])] * r.choice([31, 32, 33, 40])
                if r.random() < .3:
                    d["Filter"][r.randrange(len(d["Filter"]))] = junk(r)
            elif roll < .9:
                d[key] = ("ref", r.choice([900000, 900007]))
            else:
                d.pop(key, None)
        if r.random() < .12:
            raw = damage(r, raw)
        cases.append(chain_case(d, raw, caps_for(r, len(data), many=r.random() < .2), objects=objects,
                                rows=(r.choice([1, 4, 30]), r.choice([0, 0, 0, 5, 60]), r.choice([0, 0, 3]))))
    # Texto del caso cortado o mutado: lo ve cada lexer antes que `parse`.
    for _ in range(count // 10):
        text = bytearray(b"[<</Filter [/AHx /Fl] /DecodeParms [null <</Predictor 12 /Columns 4 /K 2 0 R>>]>> 1 7 (x)]")
        for _ in range(r.randint(1, 4)):
            text[r.randrange(1, len(text))] = r.choice(b"/<>[]()0123456789 R #")
        cases.append(chain_case(None, hex_encode(r, deflate(r, b"\x00abcd\x02abcd")), [(100, 0)], text=bytes(text)))
    return cases

def row_cases(r, count):
    """`for_each_row` sobre flujos de varios trozos, cortados o dañados por cualquier sitio."""
    cases = []
    for i in range(count):
        big = i % 20 == 0
        row = r.choice([1, 3, 16, 100, 1001, 4096]) if not big else r.choice([3000, 70000])
        height = r.randint(1, 400 if row < 200 else 12) if not big else r.randint(2, max(600000 // row, 3))
        data = bytes(payload(r, 2) or b"\x01")
        data = (data * (row * height // len(data) + 1))[:row * height] if r.random() < .5 else r.randbytes(row * height)
        tagged = r.random() < .6
        parms = {"Predictor": r.choice([10, 12, 15]), "Columns": row} if tagged else r.choice([None, {"Predictor": 2, "Columns": row}])
        encoded = png_encode(r, data, row, 1) if tagged else data
        if tagged and r.random() < .1:
            b = bytearray(encoded)
            b[r.randrange(height) * (row + 1)] = r.choice([5, 9, 255])
            encoded = bytes(b)
        raw = deflate(r, encoded)
        if r.random() < .6:
            raw = damage(r, raw)
        asked = height + r.choice([0, 0, 0, 1, -1, 5])
        cases.append(chain_case(one("Fl", parms), raw, [(1 << 22, 1)], rows=(row, max(asked, 1), r.choice([0, 0, 0, 0, 1, 3]))))
    return cases

def intermediate_cases(r):
    """El tope de las etapas intermedias: el doble más 1 MiB, sin pasar de 1 GiB o del pedido."""
    cases = []
    zeros = bytes(3 << 20)
    packed = zlib.compress(zeros)
    double = stored(packed)
    for limit in (0, 1, 100, 1 << 19, (1 << 20) - 1, 1 << 20, 3 << 19, 3 << 20, 1 << 22):
        cases.append(chain_case({"Filter": ["Fl", "Crypt"]}, packed, [(limit, 0), (limit, 1)]))
        cases.append(chain_case({"Filter": ["Fl", "Fl"]}, double, [(limit, 0), (limit, 1)]))
        cases.append(chain_case({"Filter": ["Fl", "AHx"]}, zlib.compress(b"41" * (limit + 1200000 if limit < 4 << 20 else 100)), [(limit, 0), (limit, 1)]))
    cases.append(chain_case({"Filter": ["AHx", "A85"]}, hex_encode(r, b"9jqo^~>"), [(U64, 0), (U64 - 1, 1), (1 << 63, 0)]))
    return cases

def large_cases(r):
    """Flujos de 8 MiB o más: Rust reparte Flate entre núcleos y aquí va en serie."""
    data = r.randbytes(6 << 20) + bytes(1 << 20) + r.randbytes(3 << 20)
    raw = zlib.compress(data, 6)
    size = len(data)
    caps = [(size, 0), (size - 1, 0), (size // 2, 1), (1 << 30, 0), (100, 1)]
    cases = [chain_case(one("Fl"), raw, caps)]
    cases.append(chain_case(one("Fl"), raw + b"junk", caps))
    cases.append(chain_case(one("Fl"), raw[:-1], caps))
    cases.append(chain_case(one("Fl"), raw[:-7], caps))
    cases.append(chain_case(one("Fl"), raw[:8 << 20] + b"\0" * 100, caps))
    cases.append(chain_case(one("Fl"), raw[:-4] + b"\0\0\0\0", caps))
    broken = bytearray(raw)
    broken[5 << 20] ^= 0xFF
    cases.append(chain_case(one("Fl"), bytes(broken), caps))
    pred = png_encode(r, data[:9 << 20], 3001, 3)
    cases.append(chain_case(one("Fl", {"Predictor": 15, "Colors": 3, "Columns": 1000, "BitsPerComponent": 8}), zlib.compress(pred, 1) , [(9 << 20, 0), (1 << 20, 1)], rows=(3000, 4000, 0)))
    return cases

# Flujos de PDF de verdad.
OBJ = re.compile(rb"(?<![0-9])(\d{1,10})\s+(\d{1,5})\s+obj\b")
REF = re.compile(rb"(?<![0-9])(\d{1,10})\s+(\d{1,5})\s+R(?![A-Za-z0-9])")

def dict_at(data, start):
    """El diccionario que empieza en `start` (tras `obj`), o nada. Devuelve el texto y dónde acaba."""
    at = start
    while at < len(data) and data[at] in b" \r\n\t\f\0":
        at += 1
    if data[at:at + 2] != b"<<":
        return None
    depth, i, end = 0, at, min(len(data), at + 6000)
    while i < end:
        c = data[i:i + 2]
        if c == b"<<":
            depth += 1
            i += 2
        elif c == b">>":
            depth -= 1
            i += 2
            if depth == 0:
                return data[at:i], i
        elif data[i] == 40:
            level, i = 1, i + 1
            while i < end and level:
                if data[i] == 92:
                    i += 1
                elif data[i] == 40:
                    level += 1
                elif data[i] == 41:
                    level -= 1
                i += 1
        else:
            i += 1
    return None

def streams_of(path):
    with open(path, "rb") as h:
        data = h.read()
    bodies = {}
    heads = list(OBJ.finditer(data))
    for m in heads:
        bodies[int(m.group(1))] = m.end()

    def body_of(num):
        start = bodies.get(num)
        if start is None:
            return b"null"
        d = dict_at(data, start)
        if d:
            return d[0]
        end = data.find(b"endobj", start, start + 20000)
        return data[start:end].strip() if end > start else b"null"

    for m in heads:
        found = dict_at(data, m.end())
        if not found:
            continue
        text, i = found
        tail = re.compile(rb"\s*stream(\r\n|\n|\r)?").match(data, i)
        if not tail or b"/Filter" not in text:
            continue
        begin = tail.end()
        end = None
        length = re.search(rb"/Length\s+(\d+)(\s+\d+\s+R)?", text)
        if length:
            n = int(length.group(1))
            if length.group(2):
                num = re.match(rb"\s*(\d+)", body_of(n))
                n = int(num.group(1)) if num else None
            if n is not None and begin + n <= len(data):
                end = begin + n
        if end is None:
            end = data.find(b"endstream", begin)
        if end <= begin:
            continue
        # Las referencias de `/Filter` y `/DecodeParms` pasan a la tabla del caso.
        objects = []
        def renumber(match):
            body = body_of(int(match.group(1)))
            body = REF.sub(b"null", body)
            objects.append(body)
            return b"%d 0 R" % len(objects)
        keep = {}
        for key in (b"/Filter", b"/DecodeParms"):
            at = text.find(key)
            if at >= 0:
                rest = text[at + len(key):]
                value = re.match(rb"\s*(\[(?:[^\[\]]|\[[^\]]*\])*\]|<<(?:[^<>]|<<[^<>]*>>|<[^<>]*>)*>>|\d+\s+\d+\s+R|/[^\s/<>\[\]()]+|null)", rest)
                if value:
                    keep[key] = REF.sub(renumber, value.group(1))
        if b"/Filter" not in keep:
            continue
        dictionary = b"<<" + b" ".join(k + b" " + v for k, v in keep.items()) + b">>"
        case_text = b"[" + dictionary + b" " + b" ".join(objects) + b"]"
        if len(case_text) < 4000:
            yield case_text, data[begin:end]

def real_cases(r, folders, most):
    paths = []
    for folder in folders:
        for base, _, files in os.walk(folder):
            paths += [os.path.join(base, f) for f in files if f.endswith(".pdf")]
    paths.sort()
    r.shuffle(paths)
    seen, by_kind, jbig2 = set(), {}, 0
    for path in paths:
        if os.path.getsize(path) > 30e6:
            continue
        taken = {}
        for text, raw in streams_of(path):
            if b"JBIG2" in text:
                jbig2 += 1
            if len(raw) > 300000:
                continue
            kind = re.sub(rb"\d+", b"#", text)
            if taken.get(kind, 0) >= 3:
                continue
            key = hashlib.md5(text + raw).digest()
            if key in seen:
                continue
            seen.add(key)
            taken[kind] = taken.get(kind, 0) + 1
            by_kind.setdefault(kind, []).append((text, raw, path))
        if len(seen) > 6 * most:
            break
    # Primero las formas raras.
    picked = []
    groups = sorted(by_kind.values(), key=len)
    for group in groups:
        r.shuffle(group)
    i = 0
    while len(picked) < most and any(i < len(g) for g in groups):
        picked += [g[i] for g in groups if i < len(g)][:most - len(picked)]
        i += 1
    cases = []
    total = 0
    for n, (text, raw, path) in enumerate(picked):
        rows = (0, 0, 0)
        cols = re.search(rb"/Columns\s+(\d+)", text)
        if (b"/Fl" in text) and r.random() < .5:
            colors = re.search(rb"/Colors\s+(\d+)", text)
            bits = re.search(rb"/BitsPerComponent\s+(\d+)", text)
            row = r.choice([1, 7, 100, 1000])
            if cols:
                row = (int(cols.group(1)) * int(colors.group(1) if colors else 1) * int(bits.group(1) if bits else 8) + 7) // 8
            if 0 < row < 100000:
                rows = (row, r.choice([1, 10, 200, 3000]), r.choice([0, 0, 0, 7]))
        cases.append(chain_case(None, raw, [(1 << 24, 1), (r.choice([0, 1, 100, 4096, 65536]), r.getrandbits(1)), (1 << 22, 0)], rows=rows, text=text))
        if len(raw) < 100000 and r.random() < .7:
            cases.append(chain_case(None, damage(r, raw), [(1 << 22, 1), (r.randrange(1, 200000), 0)], rows=rows, text=text))
    return cases, len(picked), len(by_kind), jbig2

# Todos los textos que dan `filters.rs` y sus módulos, y alguno de Flate y Brotli: si uno deja de salir, la
# comprobación ya no mira ese camino y falla.
TEXTS = ["el flujo descomprimido pasa de", "demasiados filtros encadenados", "/DecodeParms no casa con /Filter",
         "/Filter en array no es nombre", "/Filter no v\u00e1lido", "elemento de /DecodeParms no v\u00e1lido",
         "par\u00e1metro de filtro no entero", "no admitido: filtro ", "ASCIIHexDecode: d\u00edgito no v\u00e1lido",
         "ASCII85Decode: grupo fuera de rango", "ASCII85Decode: car\u00e1cter no v\u00e1lido",
         "ASCII85Decode: grupo final de una cifra", "LZWDecode: c\u00f3digo fuera de la tabla", "no admitido: Predictor ",
         "par\u00e1metros del predictor fuera de rango", "tipo de fila PNG desconocido",
         "CCITTFaxDecode: /Columns fuera de rango", "CCITTFaxDecode: c\u00f3digo no v\u00e1lido",
         "CCITTFaxDecode: ninguna fila legible", "JBIG2Decode: anchura MMR no v\u00e1lida",
         "imagen truncada: failed to fill whole buffer", "imagen truncada: valor no v\u00e1lido: flate", "basta", "sin objeto ",
         "flate: ", "BrotliDecode: datos cortados", "BrotliDecode: datos no v\u00e1lidos"]

def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="*")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=0.6)
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    n = lambda k: max(int(k * a.scale), 1)
    groups = {
        "simples": simple_cases(r, n(2500)),
        "predictores": predictor_cases(r, n(3500)),
        "fax": fax_cases(r, n(2000)),
        "libtiff": libtiff_cases(r),
        "mmr": mmr_cases(r, n(800)),
        "cadenas": chain_cases(r, n(2500)),
        "ruido": noise_cases(r, n(2500)),
        "brotli": brotli_cases(r, n(300)),
        "topes": intermediate_cases(r),
        "filas": row_cases(r, n(900)),
        "grandes": large_cases(r),
    }
    real, picked, kinds, jbig2 = real_cases(r, a.pdf, n(900))
    groups["reales"] = real

    with tempfile.TemporaryDirectory(prefix="filters") as t:
        files = []
        for group, cases in groups.items():
            batch, size = [], 0
            for c in cases + [None]:
                if c is None or len(batch) >= 400 or size + len(c or b"") > 4 << 20:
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
                    x = subprocess.run([binary, "filters", job[1]], capture_output=True, timeout=600)
                    out.append((x.returncode, x.stdout, x.stderr))
                except subprocess.TimeoutExpired:
                    out.append(("plazo", b"", b""))
            return job, out

        split = re.compile(rb"^caso \d+\n", re.M)
        total = bad = errors = lines = panics = 0
        texts = set()
        stats = {}
        unseen = [x.encode() for x in TEXTS]
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for (group, path, batch), ((cb, ob, eb), (cr, orr, er)) in ex.map(run, files):
                total += len(batch)
                lines += orr.count(b"\n")
                errors += orr.count(b" E ")
                panics += orr.count(b"PANIC\n")
                for found in re.findall(rb" E ([^\n]*)", orr):
                    texts.add(re.sub(rb"\d+", b"#", found[:50]))
                unseen = [x for x in unseen if x not in orr]
                s = stats.setdefault(group, [0, 0, 0, 0])
                s[0] += sum(1 for m in re.finditer(rb"^[CM] (\d+) ", orr, re.M) if m.group(1) != b"0")
                s[1] += len(re.findall(rb"^[CM] E ", orr, re.M))
                s[2] += len(re.findall(rb"^ E ", orr, re.M))
                s[3] += len(re.findall(rb"^R [1-9]", orr, re.M))
                if ob == orr and cb == 0 and cr == 0:
                    continue
                x, y = split.split(ob)[1:], split.split(orr)[1:]
                wrong = [i for i in range(len(batch)) if i >= len(x) or i >= len(y) or x[i] != y[i]]
                bad += max(len(wrong), 1)
                print(f"DISTINTO {group} salida {cb}/{cr}: {len(wrong)} casos, primero {wrong[:5]}")
                if wrong:
                    i = wrong[0]
                    saved = os.path.join(tempfile.gettempdir(), "filters-distinto-%s" % group)
                    with open(saved, "wb") as h:
                        h.write(batch[i])
                    left, right = x[i].split(b"\n") if i < len(x) else [], y[i].split(b"\n") if i < len(y) else []
                    j = next((j for j in range(min(len(left), len(right))) if left[j] != right[j]), min(len(left), len(right)))
                    print("  caso en", saved, "linea", j, "\n  blood", left[j:j + 1], eb[-400:], "\n  rust ", right[j:j + 1], er[-400:])
        for group, s in stats.items():
            print(f"  {group}: {s[0]} salidas con bytes, {s[1]} decodificaciones con error, {s[2]} casos que caen antes (parse), {s[3]} recorridos con filas")
        counts = ", ".join(f"{len(v)} {k}" for k, v in groups.items())
        print(f"{total} casos ({counts}; {picked} flujos reales de {kinds} formas, {jbig2} JBIG2 vistos), {lines} lineas, "
              f"{errors} errores, {len(texts)} textos distintos, {panics} panicos en Rust, {bad} distintos, {time.time() - t0:.0f} s")
        for x in unseen:
            print("SIN PROBAR:", x.decode())
        raise SystemExit(bad != 0 or bool(unseen))

main()
