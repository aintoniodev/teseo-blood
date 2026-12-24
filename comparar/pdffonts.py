"""Compara `comparar pdffonts` (Blood) con `referencia pdffonts` (Rust) byte a byte.

uso: python3 -I comparar/pdffonts.py BLOOD RUST [--arena DIR] [--semilla N]

Todas las fuentes de los PDF de la arena con cadenas sacadas de ellos, PDF generados con diccionarios de fuentes de toda
clase, programas y CMaps dañados, los CMaps predefinidos y los dos topes.
"""
import argparse, collections, glob, os, random, re, shutil, struct, subprocess, sys, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood")
p.add_argument("rust")
p.add_argument("--arena", default="/tmp/teseo-blood/arena/pdf-arena/out")
p.add_argument("--semilla", type=int, default=1)
p.add_argument("--todo", action="store_true", help="también los archivos que se saltan por lentos")
p.add_argument("--guarda", help="deja aquí los casos y las dos salidas")
args = p.parse_args()
t0 = time.time()
R = random.Random(args.semilla)
tmp = tempfile.mkdtemp(prefix="pdffonts-")


def write(name, data):
    path = os.path.join(tmp, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def strings_file(name, strings):
    return write(name, b"".join(s.hex().encode() + b"\n" for s in strings))


# ----- Cadenas y programas de los PDF reales -----

LITERAL = re.compile(rb"\(((?:\\.|[^\\()]){1,40})\)")
HEXSTR = re.compile(rb"<((?:[0-9A-Fa-f]{2}){1,40})>")
STREAM = re.compile(rb"stream\r?\n(.*?)\r?\n?endstream", re.S)


def harvest(path, programs):
    strings = []
    with open(path, "rb") as f:
        data = f.read(1 << 22)
    budget = 1 << 20
    for m in STREAM.finditer(data):
        if budget <= 0:
            break
        raw = m.group(1)
        try:
            body = zlib.decompressobj().decompress(raw, 1 << 18)
        except zlib.error:
            body = raw[: 1 << 18]
        budget -= len(body)
        head = body[:4]
        if len(body) < 1 << 18 and (head in (b"\x00\x01\x00\x00", b"OTTO", b"true") or body[:2] == b"%!"
                                    or head[:3] == b"\x01\x00\x04"):
            programs.append(body)
            continue
        if b"BT" not in body:
            continue
        for s in LITERAL.findall(body):
            strings.append(s)
        for s in HEXSTR.findall(body):
            strings.append(bytes.fromhex(s.decode()))
        if len(strings) > 400:
            break
    R.shuffle(strings)
    return strings[:12]


FIXED = [bytes(range(256)),
         b"".join(struct.pack(">H", i) for i in list(range(0, 80)) + [0x100, 0x101, 0x2000, 0x3042, 0x8140, 0xFFFF]),
         b"A B fi ff 012"]

cases = []
kinds = []


def case(kind, *fields):
    cases.append("\t".join((kind,) + tuple(str(f) for f in fields)))


programs = []
# Un diccionario de millones de claves: analizarlo es cuadrático también en Rust (minutos) y no tiene fuentes.
SLOW = set() if args.todo else {"diccionario_ancho.pdf"}
every = sorted(glob.glob(os.path.join(args.arena, "**", "*.pdf"), recursive=True))
pdfs = [x for x in every if os.path.basename(x) not in SLOW]
skipped = sorted({os.path.basename(x) for x in every} & SLOW)
for i, path in enumerate(pdfs):
    found = harvest(path, programs)
    case("D", path, strings_file(f"s{i}.txt", found + FIXED), 24)
real_count = len(cases)

# ----- Programas de fuente -----


def be16(v):
    return struct.pack(">H", v & 0xFFFF)


def be32(v):
    return struct.pack(">I", v & 0xFFFFFFFF)


def words(*v):
    return b"".join(be16(x) for x in v)


def box(x, y, w, h):
    return words(1, x, y, x + w, y + h, 3, 0) + bytes([1, 1, 1, 1]) + words(x, w, 0, -w) + words(y, 0, h, 0)


def sfnt(tables, tag=b"\x00\x01\x00\x00"):
    out = tag + words(len(tables), 0, 0, 0)
    at = 12 + 16 * len(tables)
    body = b""
    for name, data in tables:
        out += name + be32(0) + be32(at + len(body)) + be32(len(data))
        body += data
    return out + body


def truetype(cmaps, glyphs=None, post=None):
    if glyphs is None:
        matched = words(-1, 0, 0, 1000, 1000, 0x23, 1, 0, 0, 1, 1, 2, 0)
        glyphs = [b"", box(100, 0, 200, 300), box(0, 0, 500, 100), matched]
    head = bytearray(54)
    head[18:20] = be16(1000)
    head[50:52] = be16(1)
    maxp = bytearray(6)
    maxp[4:6] = be16(len(glyphs))
    loca, glyf = be32(0), b""
    for g in glyphs:
        glyf += g
        loca += be32(len(glyf))
    cmap = words(0, len(cmaps))
    at = 4 + 8 * len(cmaps)
    for platform, encoding, sub in cmaps:
        cmap += words(platform, encoding) + be32(at)
        at += len(sub)
    cmap += b"".join(sub for _, _, sub in cmaps)
    hhea = bytearray(36)
    hhea[34:36] = be16(len(glyphs))
    hmtx = b"".join(words(500 + 100 * (i % 4), 0) for i in range(len(glyphs)))
    tables = [(b"cmap", cmap), (b"glyf", glyf), (b"head", bytes(head)), (b"hhea", bytes(hhea)), (b"hmtx", hmtx),
              (b"loca", loca), (b"maxp", bytes(maxp))]
    if post:
        tables.append((b"post", post))
    return sfnt(tables)


def format0(gids):
    return words(0, 262, 0) + bytes(gids.get(i, 0) for i in range(256))


def format4(code, gid):
    return words(4, 32, 0, 4, 4, 1, 0, code, 0xFFFF, 0, code, 0xFFFF, gid - code, 1, 0, 0)


def format6(first, gids):
    return words(6, 10 + 2 * len(gids), 0, first, len(gids), *gids)


def format12(groups):
    return words(12, 0) + be32(16 + 12 * len(groups)) + be32(0) + be32(len(groups)) + b"".join(
        be32(a) + be32(b) + be32(g) for a, b, g in groups)


POST = be32(0x00020000) + bytes(28) + words(4, 0, 36, 258, 259) + bytes([5]) + b"alpha" + bytes([3]) + b"f_i"

BUILT = [
    truetype([(3, 1, format4(0x41, 1)), (1, 0, format6(0x41, [3]))]),
    truetype([(3, 0, format6(0xF041, [2]))]),
    truetype([(1, 0, format0({65: 1, 66: 2, 32: 3}))], post=POST),
    truetype([(3, 10, format12([(0x41, 0x43, 1), (0x1F600, 0x1F601, 2)])), (3, 1, format4(0x42, 2))]),
    truetype([(0, 3, format4(0x23, 1))]),
    truetype([]),
]


def mutate(data, n):
    out = []
    for _ in range(n):
        k = R.random()
        b = bytearray(data)
        if not b:
            out.append(bytes(b))
            continue
        if k < 0.3:
            out.append(bytes(b[: R.randrange(len(b))]))
            continue
        for _ in range(R.choice((1, 1, 2, 4, 16))):
            at = R.randrange(len(b)) if R.random() < 0.5 else R.randrange(min(len(b), 600))
            b[at] = R.choice((0, 1, 0x7F, 0x80, 0xFF, R.randrange(256)))
        out.append(bytes(b))
    return out


def framed(blobs):
    return b"".join(be32(len(b)) + b for b in blobs)


harvested = sorted(set(programs), key=len)
R.shuffle(harvested)
by_kind = collections.defaultdict(list)
for prog in harvested:
    kind = "type1" if prog[:2] == b"%!" else "cff" if prog[0] == 1 else "sfnt"
    if len(prog) < 60000 and len(by_kind[kind]) < 10:
        by_kind[kind].append(prog)
real_programs = [x for v in by_kind.values() for x in v]
blobs = list(BUILT) + real_programs + [b"", b"OTTO", b"\x00\x01\x00\x00", b"%!", b"\x01\x00\x04\x04", b"ttcf"]
for prog in BUILT:
    blobs += mutate(prog, 60)
for prog in real_programs:
    blobs += mutate(prog, 24)
case("M", write("programs.bin", framed(blobs)))
program_cases = len(blobs)

# ----- CMaps -----


def cmap_text():
    parts = []
    if R.random() < 0.5:
        parts.append(b"/WMode %d def" % R.choice((0, 1, 2, -1)))
    if R.random() < 0.3:
        parts.append(b"/%s usecmap" % R.choice(NAMES + [b"Identity-H", b"Identity-V", b"NoExiste-H", b"OneByte"]))

    def code():
        n = R.choice((1, 2, 2, 2, 3, 4, 5))
        h = bytes(R.choice((0, 1, 0x20, 0x41, 0x7E, 0x80, 0x81, 0xFF, R.randrange(256))) for _ in range(n))
        return b"<%s>" % h.hex().encode()

    def number():
        return R.choice((b"0", b"1", b"500", b"65535", b"70000", b"4294967295", b"4294967296", b"-1", b"+7", b"1.5", b"x"))

    for _ in range(R.randrange(1, 8)):
        k = R.choice((b"codespacerange", b"cidrange", b"cidchar", b"bfchar", b"notdefrange"))
        body = []
        for _ in range(R.randrange(0, 5)):
            if k == b"codespacerange":
                body += [code(), code()]
            elif k in (b"cidrange", b"notdefrange"):
                body += [code(), code(), number()]
            else:
                body += [code(), number()]
        parts.append(b"%d begin%s %s end%s" % (len(body), k, b" ".join(body), k))
    if R.random() < 0.3:
        parts.append(R.choice((b"(texto) << /a 1 >> [ 1 2 ]", b"% comentario\n", b"<0g>", b"/", b"<41", b")")))
    return b"\n".join(parts)


STEMS = ["", "Ext", "Add", "NWP", "EUC", "90ms-RKSJ", "90msp-RKSJ", "90pv-RKSJ", "83pv-RKSJ", "Add-RKSJ", "Ext-RKSJ",
         "GB-EUC", "GBpc-EUC", "GBK-EUC", "GBKp-EUC", "GBK2K", "B5pc", "ETen-B5", "ETenms-B5", "HKscs-B5", "KSC-EUC",
         "KSCms-UHC", "KSCms-UHC-HW", "KSCpc-EUC"]
STEMS += [f"Uni{a}-{b}" for a in ("JIS", "GB", "CNS", "KS") for b in ("UCS2", "UTF16")]
STEMS += ["UniJIS-UTF8", "UniJIS-UTF32", "UniGB-UTF8", "UniKS-UTF32", "UniJIS-UCS2-HW", "UniJISPro-UCS2-HW"]
NAMES = [((s + "-") if s else "").encode() + v for s in STEMS for v in (b"H",)]
NAMES += [b"V", b"90ms-RKSJ-V", b"UniJIS-UTF16-V", b"GBK2K-V"]
for name in NAMES + [b"Identity-H", b"Identity-V", b"", b"-H", b"X-H", b"Uni-H", b"UniXX-UCS2-H", b"EUC", b"90ms-RKSJ-X",
                     b"H-H", b"\xff-H", b"EUC-h"]:
    case("N", name.hex())
case("J")

texts = [cmap_text() for _ in range(260)]
for t in texts[:40]:
    texts += mutate(t, 3)
texts += [b"", b"/WMode 1 def", b"usecmap", b"begincidrange <00> <01> 5", b"1 begincidrange <0000> <ffffffff> 1 endcidrange",
          b"/90ms-RKSJ-H usecmap 1 begincidrange <41> <5a> 9 endcidrange"]
case("C", write("cmaps.bin", framed(texts)))
cmap_cases = len(texts)

# ----- PDF generados -----


class Pdf:
    def __init__(self):
        self.objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [] /Count 0 >>"]

    def add(self, body):
        self.objects.append(body)
        return b"%d 0 R" % len(self.objects)

    def stream(self, data, extra=b""):
        if R.random() < 0.5 and data:
            data, extra = zlib.compress(data), extra + b" /Filter /FlateDecode"
        return self.add(b"<< %s /Length %d >>\nstream\n%s\nendstream" % (extra, len(data), data))

    def bytes(self):
        out = bytearray(b"%PDF-1.7\n")
        offsets = []
        for i, body in enumerate(self.objects):
            offsets.append(len(out))
            out += b"%d 0 obj\n%s\nendobj\n" % (i + 1, body)
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets) + 1, xref)
        return bytes(out)


def pick(*v):
    return R.choice(v)


def maybe(p, v):
    return v if R.random() < p else b""


def indirect(pdf, value):
    return pdf.add(value) if R.random() < 0.2 else value


def number():
    return pick(b"0", b"1", b"250", b"500", b"600", b"1000", b"-500", b"722.5", b"0.001", b"100000", b"1" + b"0" * 30,
                b"-0", b"999999999999999999999")


def junk():
    return pick(b"null", b"true", b"/Nada", b"(x)", b"[1 2]", b"<< /A 1 >>", b"99 0 R", b"3.5", b"-7")


BASEFONTS = [b"Helvetica", b"Helvetica-Bold", b"Helvetica-Oblique", b"Arial", b"Arial,BoldItalic", b"ABCDEF+Arial-BoldMT",
             b"Times-Roman", b"Times#20New#20Roman", b"TimesNewRomanPS-ItalicMT", b"Courier", b"CourierNew,Bold", b"Symbol",
             b"ZapfDingbats", b"Wingdings", b"Wingdings2", b"Wingdings3", b"Webdings", b"MSGothic", b"MS-Mincho",
             b"Verdana", b"Garamond", b"Consolas", b"Cambria", b"Calibri", b"SimSun", b"Unknown", b"F#ff#fe", b"",
             b"Marlett", b"MonotypeSorts", b"Sans", b"Serif", b"Mono", b"Black", b"ArialNarrow", b"ArialNarrow,BoldItalic",
             b"Impact", b"Helvetica-Condensed", b"RobotoCondensed-Bold", b"Univers-Cond", b"Times-Condensed", b"Arial,Bold",
             b"Helvetica-BoldOblique", b"Times-Bold", b"Times-BoldItalic"]

GLYPHS = [b"A", b"B", b"space", b"a", b"zero", b"fi", b"fl", b"f_f_i", b"uni0041", b"uni00410042", b"u1F600", b"g3",
          b"G5", b"glyph2", b"index1", b"cid7", b"alpha", b"Euro", b".notdef", b"nbspace", b"a1", b"a100", b"bullet",
          b"H18533", b"square4", b"unknownname", b"uniD800", b"u110000", b"A.sc", b"circlecopyrt", b"afii10017"]


def encoding(pdf):
    k = R.random()
    if k < 0.3:
        return b""
    if k < 0.45:
        return b"/Encoding /" + pick(b"WinAnsiEncoding", b"MacRomanEncoding", b"StandardEncoding", b"MacExpertEncoding",
                                     b"NULL", b"Identity-H", b"PDFDocEncoding")
    if k < 0.5:
        return b"/Encoding " + junk()
    body = b""
    if R.random() < 0.6:
        body += b"/BaseEncoding " + pick(b"/WinAnsiEncoding", b"/MacRomanEncoding", b"/MacExpertEncoding", b"/Nada", junk())
    if R.random() < 0.85:
        items = []
        for _ in range(R.randrange(1, 10)):
            items.append(pick(b"0", b"31", b"32", b"65", b"100", b"200", b"254", b"255", b"256", b"-3", b"65.5"))
            for _ in range(R.randrange(0, 6)):
                items.append(b"/" + pick(*GLYPHS))
            if R.random() < 0.05:
                items.append(junk())
        body += b" /Differences " + indirect(pdf, b"[" + b" ".join(items) + b"]") if R.random() < 0.95 else b" /Differences 7"
    return b"/Encoding " + indirect(pdf, b"<< " + body + b" >>")


def widths(pdf):
    out = b""
    if R.random() < 0.7:
        out += b" /FirstChar " + pick(b"0", b"32", b"65", b"200", b"-4", b"300", b"65.7", junk())
    if R.random() < 0.7:
        items = [number() if R.random() < 0.95 else junk() for _ in range(pick(0, 1, 3, 26, 95, 256, 300))]
        out += b" /Widths " + indirect(pdf, b"[" + b" ".join(items) + b"]")
    elif R.random() < 0.1:
        out += b" /Widths " + junk()
    return out


def to_unicode(pdf, two_bytes):
    k = R.random()
    if k < 0.45:
        return b""
    if k < 0.52:
        return b" /ToUnicode /" + pick(b"Identity-H", b"Identity-V", b"Otro")
    w = 4 if two_bytes else 2

    def code():
        return b"<%0*x>" % (w, pick(0, 1, 2, 3, 32, 35, 65, 66, 67, 97, 200, 255))

    def text():
        return b"<%s>" % "".join(pick("0041", "0066", "00660069", "0066006600690000", "0020", "00A0", "D83DDE00", "3042",
                                      "4E00", "0000", "FB01", "DC00", "0041004200430044004500460047004800490050")
                                 for _ in range(pick(1, 1, 1, 2))).encode()

    body = b"".join(b"1 beginbfchar %s %s endbfchar\n" % (code(), text()) for _ in range(R.randrange(1, 8)))
    if R.random() < 0.5:
        body += b"1 beginbfrange <%0*x> <%0*x> <0041> endbfrange\n" % (w, 3, w, 60)
    if R.random() < 0.1:
        body = body[: R.randrange(len(body))]
    return b" /ToUnicode " + pdf.stream(body)


def program_entry(pdf, k=None):
    k = k or pick("ttf", "ttf", "real", "real", "mutant")
    if k == "ttf":
        data = pick(*BUILT)
    elif k == "real" and real_programs:
        data = pick(*real_programs)
    else:
        data = mutate(pick(*(BUILT + real_programs)), 1)[0]
    key = b"FontFile2" if data[:1] == b"\x00" else b"FontFile" if data[:2] == b"%!" else b"FontFile3"
    if R.random() < 0.1:
        key = pick(b"FontFile", b"FontFile2", b"FontFile3")
    return b" /" + key + b" " + pdf.stream(data)


def descriptor(pdf, embed):
    if R.random() < 0.25 and embed < 0.5:
        return b""
    body = b"<< /Type /FontDescriptor"
    if R.random() < 0.85:
        body += b" /Flags " + pick(b"0", b"1", b"2", b"4", b"6", b"32", b"34", b"64", b"70", b"96", b"262144", b"-1", junk())
    if R.random() < 0.4:
        body += b" /MissingWidth " + pick(number(), junk())
    if R.random() < 0.3:
        body += b" /StemV " + number() + b" /ItalicAngle " + pick(b"0", b"-12", b"12") + b" /FontWeight " + pick(b"400", b"700", b"900")
    if R.random() < 0.2:
        body += b" /FontName /" + pick(*BASEFONTS)
    if R.random() < 0.25:
        body += b" /FontStretch " + pick(b"/Condensed", b"/SemiCondensed", b"/Normal", b"/Expanded", b"/Condense", junk())
    if R.random() < embed:
        body += program_entry(pdf)
    return b" /FontDescriptor " + pdf.add(body + b" >>")


def text_named_font(pdf):
    """TrueType cuyos nombres no dicen ningún carácter: el glifo sale de su `ToUnicode` (o, si no, del código)."""
    program = truetype([(3, 1, format6(0x41, pick([1, 2, 3], [3, 2, 1], [2, 0, 3])))])
    codes = R.sample(range(65, 75), R.randrange(1, 7))
    names = [pick(b"g2", b"G5", b"zz", b"index1", b"cid7", b"a1", b"space", b".notdef", b"uni0041", b"B", b"\xff") for _ in codes]
    diffs = b" ".join(b"%d /%s" % (c, n.replace(b"\xff", b"#ff")) for c, n in zip(codes, names))
    enc = b" /Encoding << /Differences [" + diffs + b"] >>"
    body = b"".join(b"1 beginbfchar <%02x> <%s> endbfchar\n" % (c, pick(b"0041", b"0042", b"0043", b"0044", b"00410042", b"", b"D83DDE00"))
                    for c in codes + [65, 66])
    text = pick(b" /ToUnicode " + pdf.stream(body), b" /ToUnicode " + pdf.stream(body), b"", b" /ToUnicode /Identity-H", b" /ToUnicode 99 0 R")
    if R.random() < 0.1:
        enc = b""
    descriptor = pdf.add(b"<< /Type /FontDescriptor /Flags " + pick(b"32", b"32", b"32", b"4") + b" /FontFile2 " + pdf.stream(program) + b" >>")
    subtype = pick(b"TrueType", b"TrueType", b"TrueType", b"Type1")
    return pdf.add(b"<< /Type /Font /Subtype /" + subtype + b" /BaseFont /T /FontDescriptor " + descriptor + enc + text + b" >>")


def simple_font(pdf):
    if R.random() < 0.12:
        return text_named_font(pdf)
    subtype = pick(b"Type1", b"TrueType", b"TrueType", b"MMType1", b"Type1C", b"")
    body = b"<< /Type /Font" + (b" /Subtype /" + subtype if subtype else b"")
    if R.random() < 0.9:
        body += b" /BaseFont " + (b"/" + pick(*BASEFONTS) if R.random() < 0.95 else junk())
    body += b" " + encoding(pdf) + widths(pdf) + descriptor(pdf, 0.6) + to_unicode(pdf, False)
    return pdf.add(body + b" >>")


def cid_widths(pdf):
    out = b""
    if R.random() < 0.6:
        out += b" /DW " + pick(number(), junk())
    if R.random() < 0.6:
        items = []
        for _ in range(R.randrange(1, 8)):
            first = pick(b"0", b"1", b"3", b"35", b"100", b"65535", b"-1")
            if R.random() < 0.5:
                items += [first, b"[" + b" ".join(number() for _ in range(R.randrange(0, 5))) + b"]"]
            else:
                items += [first, pick(b"0", b"2", b"40", b"120", b"70000"), number()]
            if R.random() < 0.07:
                items.append(junk())
        out += b" /W " + indirect(pdf, b"[" + b" ".join(items) + b"]")
    return out


def cid_vertical(pdf):
    out = b""
    if R.random() < 0.4:
        out += b" /DW2 " + pick(b"[880 -1000]", b"[500 -900]", b"[1]", b"[1 2 3]", junk())
    if R.random() < 0.4:
        items = []
        for _ in range(R.randrange(1, 5)):
            first = pick(b"0", b"1", b"3", b"35", b"100")
            if R.random() < 0.5:
                items += [first, b"[" + b" ".join(number() for _ in range(pick(0, 3, 6, 4))) + b"]"]
            else:
                items += [first, pick(b"0", b"2", b"40"), number(), number(), number()]
        out += b" /W2 [" + b" ".join(items) + b"]"
    return out


ORDERINGS = [b"Identity", b"Japan1", b"GB1", b"CNS1", b"Korea1", b"Otro"]


def composite_font(pdf):
    if R.random() < 0.6:
        enc = b"/" + pick(b"Identity-H", b"Identity-H", b"Identity-V", *NAMES, b"NoExiste-H")
    elif R.random() < 0.9:
        enc = pdf.stream(pick(*texts[:120]) if R.random() < 0.6 else
                         b"/WMode %d def 1 begincodespacerange <0000> <ffff> endcodespacerange 2 begincidrange <0000> <0040> 0 "
                         b"<0041> <00ff> 3 endcidrange" % pick(0, 1))
    else:
        enc = junk()
    body = b"<< /Type /Font /Subtype /Type0 /Encoding " + enc
    if R.random() < 0.9:
        body += b" /BaseFont /" + pick(*BASEFONTS)
    body += to_unicode(pdf, True)
    cid = b"<< /Type /Font /Subtype /" + pick(b"CIDFontType0", b"CIDFontType2", b"CIDFontType2")
    if R.random() < 0.7:
        cid += b" /BaseFont /" + pick(*BASEFONTS)
    cid += cid_widths(pdf) + cid_vertical(pdf)
    if R.random() < 0.8:
        info = b"<< /Registry (Adobe) /Ordering (" + pick(*ORDERINGS) + b") /Supplement 0 >>"
        cid += b" /CIDSystemInfo " + indirect(pdf, info)
    k = R.random()
    if k < 0.25:
        cid += b" /CIDToGIDMap " + pdf.stream(b"".join(be16(pick(0, 1, 2, 3, 9, 65535)) for _ in range(pick(0, 1, 5, 80)))
                                              + maybe(0.3, b"\x01"))
    elif k < 0.35:
        cid += b" /CIDToGIDMap " + pick(b"/Identity", junk())
    cid += descriptor(pdf, pick(0.0, 0.85))
    ref = pdf.add(cid + b" >>")
    k = R.random()
    descendants = b"[" + ref + b"]" if k < 0.93 else pick(b"[]", ref, b"[5]", b"[" + ref + b" 7]", b"null")
    if R.random() < 0.97:
        body += b" /DescendantFonts " + descendants
    return pdf.add(body + b" >>")


def type3_font(pdf):
    proc = pdf.stream(b"500 0 d0 0 0 100 100 re f")
    body = b"<< /Type /Font /Subtype /Type3"
    if R.random() < 0.95:
        body += b" /FontMatrix " + pick(b"[0.001 0 0 0.001 0 0]", b"[1 0 0 1 0 0]", b"[0.01 0.002 0 -0.01 3 4]", b"[1 2 3]",
                                        junk())
    body += b" " + encoding(pdf)
    if R.random() < 0.95:
        procs = b"".join(b"/%s %s " % (g, pick(proc, proc, b"<< >>", b"99 0 R", proc)) for g in R.sample(GLYPHS, 8))
        body += b" /CharProcs " + indirect(pdf, b"<< " + procs + b">>")
    body += widths(pdf)
    k = R.random()
    res = b"<< /ProcSet [/PDF /Text] /XObject << /X 3 0 R >> /N %s /S (a\\(b) /B true /Z null >>" % pick(b"1.5", b"-7", b"1e3")
    if k < 0.3:
        body += b" /Resources " + res
    elif k < 0.55:
        body += b" /Resources " + pdf.add(res)
    elif k < 0.62:
        body += b" /Resources " + junk()
    if R.random() < 0.5:
        return pdf.add(body + b" >>")
    # Directo dentro de otro objeto: el ámbito es el del dueño.
    return pdf.add(b"<< /Fuentes [ " + body + b" >> ] >>")


ALL = [b"".join(struct.pack(">H", i) for i in range(0, 70)), bytes(range(256)), b"ABab !#$ 01", b"\x00\x41\x00\x23\x81"]
generated = []
for i in range(36):
    pdf = Pdf()
    make = (simple_font, composite_font, composite_font, type3_font if i % 3 == 0 else simple_font)[i % 4]
    for _ in range(45):
        make(pdf)
    extra = [bytes(R.randrange(256) for _ in range(24)) for _ in range(3)]
    path = write(f"g{i}.pdf", pdf.bytes())
    generated.append(path)
    case("D", path, strings_file(f"g{i}.txt", ALL + extra), 16)
generated_fonts = 36 * 45

# ----- Los topes -----

limit_pdf = Pdf()
limit_pdf.add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
case("L", write("limit.pdf", limit_pdf.bytes()), 3, 4100)

# Contornos guardados: un glifo de 30000 puntos y 320 compuestos que lo repiten pasan de `1 << 23`.
flags = bytes([1]) * 30000
big = words(1, 0, 0, 1000, 1000, 29999, 0) + flags + words(*([1, -1] * 15000)) + words(*([0, 1, -1] * 10000))
component = words(-1, 0, 0, 1000, 1000, 3, 1, 0, 0)
heavy = truetype([], glyphs=[b"", big] + [component] * 320)
points_pdf = Pdf()
prog = points_pdf.stream(heavy)
desc = points_pdf.add(b"<< /Type /FontDescriptor /Flags 4 /FontFile2 " + prog + b" >>")
cid = points_pdf.add(b"<< /Type /Font /Subtype /CIDFontType2 /FontDescriptor " + desc + b" >>")
points_pdf.add(b"<< /Type /Font /Subtype /Type0 /BaseFont /T /Encoding /Identity-H /DescendantFonts [" + cid + b"] >>")
case("D", write("points.pdf", points_pdf.bytes()), strings_file("points.txt", [b"".join(be16(i) for i in range(1, 322))]), 330)

# ----- Correr y comparar -----


def run(binary, tag):
    """Corre los casos; tras una trampa sigue con los que quedan. Devuelve la salida de cada caso y las trampas."""
    outputs = [b""] * len(cases)
    traps = []
    start = 0
    while start < len(cases):
        listing = write(f"cases-{tag}-{start}.txt", ("\n".join(cases[start:]) + "\n").encode())
        out_path = os.path.join(tmp, f"{tag}-{start}.out")
        with open(out_path, "wb") as out, open(out_path + ".err", "wb") as err:
            code = subprocess.call([binary, "pdffonts", listing], stdout=out, stderr=err)
        with open(out_path, "rb") as f:
            data = f.read()
        parts = re.split(rb"(?m)^# (\d+)\n", data)
        last = -1
        for k, body in zip(parts[1::2], parts[2::2]):
            last = int(k)
            outputs[start + last] = body
        if code == 0:
            break
        with open(out_path + ".err", "rb") as f:
            why = f.read(300).decode("utf-8", "replace").strip()
        traps.append((start + max(last, 0), code, why))
        start += max(last, 0) + 1
    return outputs, traps


import concurrent.futures

with concurrent.futures.ThreadPoolExecutor(2) as pool:
    fb = pool.submit(run, os.path.abspath(args.blood), "blood")
    fr = pool.submit(run, os.path.abspath(args.rust), "rust")
    (blood, blood_traps), (rust, rust_traps) = fb.result(), fr.result()

differences = [k for k in range(len(cases)) if blood[k] != rust[k]]
for k in differences[:8]:
    a, b = blood[k].split(b"\n"), rust[k].split(b"\n")
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    head = [l for l in b[: i + 1] if l.startswith(b"O ")][-1:]
    x, y = a[i] if i < len(a) else b"<fin>", b[i] if i < len(b) else b"<fin>"
    at = next((j for j, (c, d) in enumerate(zip(x, y)) if c != d), min(len(x), len(y)))
    print(f"caso {k} ({cases[k][:200]}) {head} línea {i}, columna {at}\n  blood: {x[max(at - 80, 0):at + 80]}\n  rust:  {y[max(at - 80, 0):at + 80]}")
for name, traps in (("blood", blood_traps), ("rust", rust_traps)):
    for k, code, why in traps[:5]:
        print(f"TRAMPA {name} en el caso {k} (código {code}): {cases[k][:200]}\n  {why}")

everything = b"".join(rust)
lines = everything.count(b"\n")
tally = collections.Counter(re.findall(rb"F [0-9a-f]* [HV]\n(T3|\w+ \w+)", everything))
panics = everything.count(b" PANIC\n")
summary = (f"{len(cases)} casos ({real_count} PDF de la arena, {generated_fonts} fuentes generadas, {program_cases} programas, "
           f"{cmap_cases} CMaps), {everything.count(b'O ')} diccionarios, {lines} líneas, {len(differences)} diferencias, "
           f"{len(blood_traps)} trampas, {panics} pánicos de Rust, {time.time() - t0:.0f} s")
print("fuentes volcadas:", ", ".join(f"{k.decode()} {v}" for k, v in sorted(tally.items())))
print("topes:", everything.count(b"demasiados contornos"), "contornos de más,",
      everything.count(b"demasiadas fuentes sin incrustar"), "fuentes de más")
if skipped:
    print("saltados por lentos (--todo para incluirlos):", ", ".join(skipped))
print(summary)
if args.guarda:
    shutil.copytree(tmp, args.guarda, dirs_exist_ok=True)
shutil.rmtree(tmp)
sys.exit(1 if differences or blood_traps or rust_traps else 0)
