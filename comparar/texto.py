#!/usr/bin/env python3
"""Compara `comparar texto` (Blood) con `referencia texto` (Rust) byte a byte.

uso: python3 -I comparar/texto.py BLOOD RUST [--arena DIR] [--semilla N] [--todo] [--guarda DIR]

Texto de páginas de la arena y búsquedas en él, páginas generadas que llegan a cada operador de texto, fuentes de toda
clase, formularios anidados y recursivos, los topes, contenido mutado, archivos cortados, nombres de glifo, textos
inventados para la búsqueda y los 1.112.064 valores Unicode. Con `--todo`, todas las páginas de todos los PDF.
"""
import argparse, concurrent.futures, glob, os, random, re, shutil, struct, subprocess, sys, tempfile, time, zlib

# El código de Rust: al lado, si esto está en el repositorio; si es una copia de trabajo, en el original.
SRC = "/tmp/teseo-blood/rust-nuevo/src"
if not os.path.isdir(SRC):
    SRC = "/tmp/teseo-blood/rust-nuevo/src"

p = argparse.ArgumentParser()
p.add_argument("blood")
p.add_argument("rust")
p.add_argument("--arena", default="/tmp/teseo-blood/arena/pdf-arena/out")
p.add_argument("--semilla", type=int, default=1)
p.add_argument("--todo", action="store_true", help="todas las páginas de todos los PDF de la arena")
p.add_argument("--guarda", help="deja aquí los casos y las dos salidas")
args = p.parse_args()
t0 = time.time()
R = random.Random(args.semilla)
tmp = tempfile.mkdtemp(prefix="texto-")

# Rust tarda minutos en leer su diccionario.
SKIPPED = ["diccionario_ancho.pdf"]


def write(name, data):
    path = os.path.join(tmp, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def hex_file(name, items):
    return write(name, b"".join(x.hex().encode() + b"\n" for x in items))


cases = []
counts = {}


def case(group, *fields):
    cases.append("\t".join(str(f) for f in fields))
    counts[group] = counts.get(group, 0) + 1


# ----- Consultas -----

QUERIES = [
    "", " ", "  ", "\n", "\u00ad", "-", "a", "A", "e", "E", "é", "É", "e\u0301", "de", "DE", "the", "The", "of the",
    "o", "ß", "ss", "SS", "æ", "Æ", "ae", "œ", "oe", "ñ", "n", "canon", "CAÑÓN", "fi", "ﬁ", "ff", "ﬀ", "ffi", "ﬃ",
    "fl", "st", "ﬆ", "ﬅ", "İ", "i", "ı", "İstanbul", "Σ", "σ", "ς", "Ω", "ω", "Д", "д", "中", "😀", "ǅ", "K", "\u212a",
    "a  b", "  a", "a  ", "a\u00a0b", "\u3000", "\u2028", "x" * 40, "0", "1", ".", ",", "(", "Þ", "þ", "×", "÷", "Ł", "ł",
    "Ŋ", "ŋ", "ſ", "Ǆ", "ǆ", "ᾼ", "Ⅻ", "ⓐ", "Ａ", "ａ", "𝐀", "inter", "internacional", "hyphenation", "tion",
]
queries = hex_file("queries.txt", [q.encode() for q in QUERIES])
few = hex_file("few.txt", [q.encode() for q in ["", "a", "e", " ", "de", "fi", "x", "lorem"]])

# ----- Unicode, nombres de glifo y búsquedas en textos inventados -----

step = 0x110000 // 8
for k in range(8):
    case("unicode", "U", k * step, (k + 1) * step)


def rust_words(path):
    with open(path, encoding="utf-8") as f:
        return re.findall(r'"([A-Za-z0-9_.]{1,24})"', f.read())


source = open(os.path.join(SRC, "text/unicode.rs"), encoding="utf-8").read()
table = source[source.index('EXTRA_NAMES: &str = "') + 22:]
table = table[:table.index('";')].replace("\\\n", "")
extra = table.split()[::2]
standard = rust_words(os.path.join(SRC, "fonts/encoding.rs"))
names = [w.encode() for w in extra + standard]
names += [f"afii{n}".encode() for n in range(10010, 10105)]
names += [b"afii+10017", b"afii010017", b"afii", b"afii-1", b"afii4294967296", b"afii4294967295", b"afiix", b"afii10017.sc",
          b"Euro", b"nbspace", b"uni0041", b"uni+041", b"uni-041", b"uniD800", b"uniFFFF", b"uni004", b"uni00410",
          b"u0041", b"u00041", b"u000041", b"u10FFFF", b"u110000", b"uFFFFFF", b"u+041", b"u041", b"u0000041", b"uni",
          b"u", b"", b".", b".notdef", b"a.", b"_", b"a_", b"_a", b"a__b", b"f_f_i", b"f_f_i.alt", b"a.b.c", b"g123",
          b"G1", b"cid123", b"\xff", b"A\x00", b"u\x80\x80", "é".encode(), b"a_uni20AC_u1F600"]
pool = names[:]
for _ in range(1500):
    kind = R.randrange(4)
    if kind == 0:
        names.append(b"_".join(R.choice(pool) for _ in range(R.randrange(1, 4))) + R.choice([b"", b".sc", b"."]))
    elif kind == 1:
        names.append(b"uni%04X" % R.randrange(0x10000))
    elif kind == 2:
        names.append(b"u%X" % R.randrange(0x130000))
    else:
        name = bytearray(R.choice(pool) or b"a")
        name[R.randrange(len(name))] = R.randrange(256)
        names.append(bytes(name))
names = [n for n in names if b"\n" not in n]
case("nombres", "N", hex_file("names.txt", names))

ALPHABET = ([ord(c) for c in "abcdefABCDEF .-aeiou"] + [10, 10, 32, 32, 45, 0xAD, 0xA0, 0x3000, 0x2028, 9]
            + [0xC0, 0xC9, 0xD1, 0xD7, 0xDE, 0xDF, 0xE9, 0xF1, 0xF7, 0xFF, 0x100, 0x130, 0x131, 0x152, 0x17F, 0x180,
               0x301, 0x36F, 0x370, 0x3A3, 0x3C2, 0x410, 0x4E2D, 0xFB00, 0xFB01, 0xFB06, 0xFFFD, 0x1F600, 0x10FFFF,
               0x2160, 0x24B6, 0xFF21, 0x1E9E, 0x2126, 0x212A, 0x212B, 0x10400, 0x0660, 0x0345])
lines = []
for k in range(400):
    words = []
    for _ in range(R.randrange(0, 120)):
        if R.random() < 0.04:
            # Un guion al final de línea, con o sin letra a cada lado.
            words += [str(R.choice([45, 0xAD])), R.choice(["10s", "10s", "10", "32s"])]
            continue
        c = R.choice(ALPHABET) if R.random() < 0.97 else R.randrange(0x3000)
        words.append(str(c) + ("s" if c in (10, 32) and R.random() < 0.7 else ""))
    lines.append(" ".join(words))
case("textos", "S", write("texts.txt", ("\n".join(lines) + "\n").encode()), queries, args.semilla)


# ----- PDF generados -----

class Pdf:
    def __init__(self):
        self.objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
        self.pages = []

    def add(self, body):
        self.objects.append(body if isinstance(body, bytes) else body.encode())
        return len(self.objects)

    def ref(self, body):
        return b"%d 0 R" % self.add(body)

    def stream(self, data, extra=b"", flate=False):
        if flate:
            data = zlib.compress(data)
            extra += b" /Filter /FlateDecode"
        return self.ref(b"<< " + extra + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")

    def page(self, resources, contents, attrs=b"/MediaBox [0 0 200 200]"):
        body = b"<< /Type /Page /Parent 2 0 R " + attrs + b" /Resources " + resources
        if contents is not None:
            body += b" /Contents " + contents
        self.pages.append(self.ref(body + b" >>"))

    def bytes(self):
        self.objects[1] = b"<< /Type /Pages /Kids [" + b" ".join(self.pages) + b"] /Count %d >>" % len(self.pages)
        out = bytearray(b"%PDF-1.7\n")
        offsets = []
        for i, body in enumerate(self.objects):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(self.objects) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(self.objects) + 1, xref)
        return bytes(out)


def words16(*values):
    return struct.pack(">%dH" % len(values), *[v & 0xffff for v in values])


def truetype(count, mapping):
    """TrueType de `count` glifos de caja, con una `cmap` de formato 12 para `mapping` (código -> glifo)."""
    glyph = words16(1, 50, 0, 550, 700, 3, 0) + b"\x01" * 4 + words16(50, 500, 0, -500) + words16(0, 0, 700, 0)
    glyphs = [b""] + [glyph] * count
    head = bytearray(54)
    head[18:20] = words16(1000)
    head[51] = 1
    loca = struct.pack(">I", 0)
    glyf = b""
    for g in glyphs:
        glyf += g
        loca += struct.pack(">I", len(glyf))
    groups = b"".join(struct.pack(">III", c, c, g) for c, g in sorted(mapping.items()))
    sub = struct.pack(">HHIII", 12, 0, 16 + len(groups), 0, len(mapping)) + groups
    cmap = words16(0, 1, 3, 10) + struct.pack(">I", 12) + sub
    hhea = bytearray(36)
    hhea[35] = len(glyphs)
    maxp = bytearray(6)
    maxp[5] = len(glyphs)
    tables = [(b"cmap", cmap), (b"glyf", glyf), (b"head", bytes(head)), (b"hhea", bytes(hhea)),
              (b"hmtx", words16(*[600, 0] * len(glyphs))), (b"loca", loca), (b"maxp", bytes(maxp))]
    out = b"\x00\x01\x00\x00" + words16(len(tables), 0, 0, 0)
    offset = 12 + 16 * len(tables)
    for tag, body in tables:
        out += tag + struct.pack(">III", 0, offset, len(body))
        offset += len(body)
    return out + b"".join(body for _, body in tables)


MAPPING = {0x41 + i: 1 + i for i in range(8)}
MAPPING.update({0x61: 1, 0x20: 9, 0xFB01: 2, 0xD800: 10, 0x110000: 11, 0x300000: 12, 0x1F600: 12})


def rnum():
    k = R.randrange(12)
    if k == 0:
        return R.choice(["0", "-0.0", "1", "-1", "1000", "-1000"])
    if k == 1:
        return R.choice(["100000000000000000000", "-99999999999999999999.5", "0.000000000001", "1" + "0" * 300 + ".0"])
    if k == 2:
        return "%d.%d" % (R.randrange(-300, 300), R.randrange(1000))
    if k in (3, 4):
        return "%.6f" % R.uniform(-2, 2)
    return str(R.randrange(-40, 200))


def rstring():
    n = R.choice([0, 1, 1, 2, 3, 4, 6, 8, 12, 30])
    data = bytes(R.choice([R.randrange(65, 74), R.randrange(32, 127), R.randrange(256), 32, 0]) for _ in range(n))
    if R.random() < 0.25:
        data = b"".join(struct.pack(">H", R.randrange(1, 14)) for _ in range(n))
    if R.random() < 0.5:
        return "<" + data.hex() + ("5" if R.random() < 0.05 else "") + ">"
    out = "("
    for b in data:
        if b in (40, 41, 92) or R.random() < 0.05:
            out += "\\%03o" % b
        else:
            out += chr(b)
    return out + ")"


def rarray(depth=0):
    items = []
    for _ in range(R.randrange(0, 8)):
        k = R.randrange(12)
        if k < 5:
            items.append(rstring())
        elif k < 9:
            items.append(rnum())
        elif k == 9 and depth < 2:
            items.append(rarray(depth + 1))
        elif k == 10:
            items.append(R.choice(["/N", "true", "null", "<< /A [1 (z)] >>", "foo", ")"]))
        else:
            items.append("% c ] (x\n")
    return "[" + " ".join(items) + R.choice(["]"] * 20 + [""])


BROKEN = [")", ">", "<zz>", "{", "}", "[", "]", "<<", ">>", "(open", "/#zz", "1.2.3", "+", "-", ".", "1e5", "true", "null",
          "0 0 R", "%x\n", "99999999999999999999", "ET", "BT", "W n", "f", "gs", "/G0 gs", "1 0 0 rg", "ID", "EI"]


def operator(fonts, forms, inside_forms=True):
    k = R.randrange(24)
    f = R.choice(fonts)
    if k < 3:
        return "%s Tj" % rstring()
    if k < 5:
        return "%s TJ" % rarray()
    if k == 5:
        return "%s %s" % (rstring(), R.choice(["'", "'", "'"]))
    if k == 6:
        return '%s %s %s "' % (rnum(), rnum(), rstring())
    if k < 9:
        return "/%s %s Tf" % (f, R.choice(["12", "8", "20", "0", "-10", "1.5", rnum()]))
    if k == 9:
        return "%s %s %s" % (rnum(), rnum(), R.choice(["Td", "TD"]))
    if k == 10:
        if R.random() < 0.7:
            angle = R.choice(["1 0 0 1", "0 1 -1 0", "-1 0 0 -1", "0.866 0.5 -0.5 0.866", "1 0 0 -1", "0 0 0 0", "2 0 0 2"])
            return "%s %d %d Tm" % (angle, R.randrange(0, 180), R.randrange(0, 180))
        return " ".join(rnum() for _ in range(6)) + " Tm"
    if k == 11:
        return "T*"
    if k == 12:
        return "%s %s" % (rnum(), R.choice(["Tc", "Tw", "Tz", "TL", "Ts"]))
    if k == 13:
        return R.choice(["q", "q", "Q"])
    if k == 14:
        return R.choice(["1 0 0 1 %d %d cm" % (R.randrange(-30, 30), R.randrange(-30, 30)), "0.5 0 0 0.5 10 10 cm",
                         " ".join(rnum() for _ in range(6)) + " cm", "1 0 0 1 cm"])
    if k == 15:
        return R.choice(["BT", "ET"])
    if k in (16, 17) and inside_forms:
        return "/%s Do" % R.choice(forms)
    if k == 18:
        data = bytes(R.choice([69, 73, 32, 10, R.randrange(256), 66, 84]) for _ in range(R.randrange(0, 30)))
        return "BI /W 2 /H 2 /CS /G /BPC 8 " + R.choice(["ID ", "ID\n", "ID", "/L 3 ID "]) + data.decode("latin-1") + R.choice(
            [" EI", " EI", "\nEI\n", "EI", " EI\x00"])
    if k == 19:
        return R.choice(BROKEN)
    if k == 20:
        return " ".join(rnum() for _ in range(R.choice([1, 3, 62, 63, 64, 65, 70]))) + " " + R.choice(
            ["Td", "Tm", "cm", "Tc", "TJ", '"', "Tf"])
    if k == 21:
        return R.choice(["<< /Type /X >> Do", "<< /A << /B 1 >> ET >>", "/Span << /ActualText (x) >> BDC", "EMC",
                         "[(a)] /x Tj", "(a) [1] TJ", "Tj", "TJ", "Do", "Tf", "/F0 Tf", "12 /F0 Tf"])
    return "BT /%s 12 Tf %d %d Td %s Tj ET" % (f, R.randrange(0, 190), R.randrange(0, 190), rstring())


def content(fonts, forms, length, inside_forms=True):
    parts = []
    while length > 0:
        # En trozos, casi todos encerrados en `q .. Q`: un operador disparatado no deja sin texto al resto.
        n = min(length, R.randrange(1, 9))
        length -= n
        chunk = ["BT /%s %s Tf %d %d Td" % (R.choice(fonts), R.choice([8, 12, 20]), R.randrange(150), R.randrange(190))]
        chunk += [operator(fonts, forms, inside_forms) for _ in range(n)]
        if R.random() < 0.8:
            chunk = ["q"] + chunk + ["ET Q"]
        parts += chunk
    return R.choice(["\n", " "]).join(parts).encode("latin-1")


def add_fonts(pdf):
    """Fuentes de toda clase. Devuelve sus entradas en el diccionario `/Font`."""
    program = pdf.stream(truetype(12, MAPPING), flate=R.random() < 0.5)
    ascent = R.choice([b"800", b"1300", b"1301", b"500", b"499", b"0", b"(x)", b"900.5"])
    descent = R.choice([b"-200", b"-600", b"-601", b"-50", b"-49", b"200", b"/a"])
    descriptor = pdf.ref(b"<< /Type /FontDescriptor /FontName /T /Flags %d /Ascent %s /Descent %s /MissingWidth %s "
                         b"/FontFile2 %s >>" % (R.choice([32, 4]), ascent, descent, R.choice([b"0", b"250", b"-3"]), program))
    bare = pdf.ref(b"<< /Type /FontDescriptor /Ascent %s /Descent %s /MissingWidth 444 >>" % (ascent, descent))
    widths = b"[" + b" ".join(b"%d" % R.randrange(0, 1200) for _ in range(R.choice([0, 3, 95, 224]))) + b"]"
    first = R.choice([b"32", b"32", b"0", b"65", b"-5", b"300", b"-1000000000000000000000000000000.0",
                      b"1000000000000000000000000000000.0", b"31.9", b"(x)"])
    differences = b"[" + R.choice([b"65", b"-3", b"200", b"70000", b"65.5"]) + b" " + b" ".join(
        R.choice([b"/A", b"/fi", b"/f_f_l", b"/uni0041", b"/g1", b"/.notdef", b"/a.sc", b"/afii10017", b"/Omega",
                  b"/space", b"/A#00", b"/uniD800", b"/u1F600", b"/fl", b"72", b"(s)", b"/ffi", pdf.ref(b"/B")])
        for _ in range(R.randrange(1, 14))) + b"]"
    encoding = R.choice([b"/WinAnsiEncoding", b"/MacRomanEncoding", b"/StandardEncoding", b"/Nothing",
                         b"<< /BaseEncoding /MacRomanEncoding /Differences " + differences + b" >>",
                         b"<< /Differences " + differences + b" >>", pdf.ref(b"<< /Differences " + differences + b" >>")])

    to_unicode_text = (
        b"begincmap 1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        b"4 beginbfchar <0004> <0064> <0007> <D800> <0008> <> <41> <FB01> endbfchar\n"
        b"3 beginbfrange <0001> <0003> <0061> <0005> <0006> [<0065> <00660069>] <0009> <000C> <D835DC00> endbfrange\n"
        b"1 beginbfrange <20> <30> <0020> endbfrange endcmap")
    to_unicode = pdf.stream(to_unicode_text, flate=R.random() < 0.5)

    cid_w = []
    for _ in range(R.choice([0, 1, 4, 20])):
        a = R.choice([0, 1, 2, 3, 5, 9, 65, 0x4100, -7])
        k = R.randrange(5)
        if k == 0:
            cid_w.append(b"%d [%d %d %d]" % (a, R.randrange(1500), R.randrange(1500), R.randrange(1500)))
        elif k == 1:
            cid_w.append(b"%d %d %d" % (a, a + R.choice([0, 1, 3, 100, -2]), R.randrange(1500)))
        elif k == 2:
            cid_w.append(b"%d %s" % (a, pdf.ref(b"[%d (x) %d]" % (R.randrange(900), R.randrange(900)))))
        elif k == 3:
            cid_w.append(pdf.ref(b"%d" % a) + b" " + pdf.ref(b"%d" % (a + 2)) + b" " + pdf.ref(b"%d" % R.randrange(900)))
        else:
            cid_w.append(R.choice([b"1e30 1000000000000000000000000000000.0 700", b"5 (x) 700", b"5", b"(x) [1]",
                                   b"4294967295 [1 2 3]", b"5 6 (x)"]))
    w = b"[" + b" ".join(cid_w) + b"]"
    cid_common = (b"/CIDSystemInfo << /Registry (Adobe) /Ordering (%s) /Supplement 0 >> /DW %s /W %s"
                  % (R.choice([b"Identity", b"Japan1"]), R.choice([b"600", b"1000", b"0", b"(x)"]), w))
    vertical = b" /DW2 [880 %d] /W2 [1 [-500 250 880 -900 300 800] 5 9 -700 100 700]" % -R.randrange(200, 1500)
    cid_embedded = pdf.ref(b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /T /FontDescriptor " + descriptor +
                           b" /CIDToGIDMap /Identity " + cid_common + vertical + b" >>")
    cid_bare = pdf.ref(b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /T /FontDescriptor " + bare + b" " + cid_common +
                       vertical + b" >>")

    def type0(cid, enc, uni=True, extra_keys=b""):
        body = b"<< /Type /Font /Subtype /Type0 /BaseFont /T /DescendantFonts [" + cid + b"]"
        if enc is not None:
            body += b" /Encoding " + enc
        if uni:
            body += b" /ToUnicode " + to_unicode
        return body + extra_keys + b" >>"

    own_cmap = pdf.stream(b"/CIDSystemInfo 1 dict def /WMode %d def 3 begincodespacerange <00> <7F> <8100> <81FF> "
                          b"<900000> <90FFFF> endcodespacerange 2 begincidrange <41> <49> 1 <8140> <8150> 5 endcidrange "
                          b"1 begincidchar <20> 9 endcidchar" % R.randrange(2))
    proc = pdf.stream(b"500 0 d0 0 0 500 500 re f")
    type3 = (b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 750 750] /FontMatrix [%s 0 0 0.001 0 0] /CharProcs << /a %s >> "
             b"/Encoding << /Differences [65 /a /a /b] >> /FirstChar 65 /LastChar 67 /Widths [500 700 900] >>"
             % (R.choice([b"0.001", b"0.01", b"-0.001", b"0"]), proc))
    name = R.choice([b"Helvetica", b"Times-Roman", b"Courier", b"Courier-Bold", b"Symbol", b"ZapfDingbats", b"Xyz,Courier"])
    fonts = [
        b"<< /Type /Font /Subtype /Type1 /BaseFont /" + name + b" >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /" + name + b" /Encoding " + encoding + b" >>",
        b"<< /Type /Font /Subtype /TrueType /BaseFont /T /FirstChar " + first + b" /Widths " + widths +
        b" /FontDescriptor " + descriptor + b" /Encoding " + encoding + b" >>",
        b"<< /Type /Font /Subtype /TrueType /BaseFont /T /FontDescriptor " + descriptor + b" >>",
        b"<< /Type /Font /Subtype /TrueType /BaseFont /T /FirstChar " + first + b" /Widths " + pdf.ref(widths) +
        b" /FontDescriptor " + bare + b" /ToUnicode " + to_unicode + b" >>",
        type0(cid_embedded, b"/Identity-H"),
        type0(cid_embedded, b"/Identity-V", uni=R.random() < 0.5),
        type0(cid_embedded, b"/Identity-H", uni=False),
        type0(cid_bare, R.choice([b"/Identity-H", b"/Identity-V", b"/90ms-RKSJ-H", b"/UniJIS-UCS2-V"]), uni=R.random() < 0.5),
        type0(cid_embedded, own_cmap, uni=R.random() < 0.5),
        # Las que `pdffonts` no carga: la extracción lee sus métricas por su cuenta.
        type0(cid_bare, R.choice([b"/Nothing-H", b"/Nothing-V"])),
        type0(cid_bare, None),
        type0(pdf.ref(b"17"), R.choice([b"/Identity-V", own_cmap])),
        b"<< /Type /Font /Subtype /Type0 /Encoding /Identity-H /W " + w + b" /ToUnicode " + to_unicode + b" >>",
        type3,
        b"<< /Type /Font /Subtype /Type3 >>",
        b"<< /Type /Font /Subtype /MMType1 /BaseFont /Courier /Widths [(x)] >>",
        b"<< >>",
        b"17",
    ]
    entries = []
    for i, font in enumerate(fonts):
        # Directas, indirectas y alguna que no es un diccionario.
        value = font if R.random() < 0.45 and font != b"17" else pdf.ref(font)
        entries.append(b"/F%d " % i + value)
    entries.append(b"/F%d 12" % len(fonts))
    entries.append(b"/F%d 999 0 R" % (len(fonts) + 1))
    return entries


FONT_NAMES = ["F%d" % i for i in range(21)] + ["Nope"]
FORM_NAMES = ["X%d" % i for i in range(12)] + ["Nope"]


def add_forms(pdf, font_dict):
    """Formularios anidados, recursivos, sin texto, rotos, y una imagen."""
    numbers = [len(pdf.objects) + 1 + i for i in range(12)]
    for _ in numbers:
        pdf.add(b"")
    xobjects = b"<< " + b" ".join(b"/X%d %d 0 R" % (i, n) for i, n in enumerate(numbers)) + b" /D 7 >>"
    shared = pdf.ref(b"<< /Font " + font_dict + b" /XObject " + xobjects + b" >>")

    def form(i, data, resources=shared, extra_keys=b"", flate=False, subtype=b"/Form"):
        if flate:
            data = zlib.compress(data)
            extra_keys += b" /Filter /FlateDecode"
        head = b"<< /Type /XObject /BBox [0 0 200 200]"
        if subtype:
            head += b" /Subtype " + subtype
        if resources:
            head += b" /Resources " + resources
        pdf.objects[numbers[i] - 1] = head + extra_keys + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"

    matrix = R.choice([b"", b"/Matrix [1 0 0 1 0 30]", b"/Matrix [0 1 -1 0 200 0]", b"/Matrix [1 0 0]",
                       b"/Matrix [1 0 0 1 0 (x)]", b"/Matrix 4", b"/Matrix [2 0 0 2 0 0]"])
    # Cadena de más de ocho niveles.
    form(0, b"BT /F0 8 Tf 5 5 Td (c0) Tj ET q /X1 Do Q", extra_keys=matrix)
    form(1, b"/X2 Do BT /F1 8 Tf 5 15 Td (c1) Tj ET", resources=None, extra_keys=matrix)
    form(2, content(FONT_NAMES, ["X3", "X1", "X0", "X6"], 8))
    form(3, b"BT /F0 8 Tf 5 25 Td (c3) Tj ET 1 0 0 1 3 3 cm /X3 Do")
    form(4, b"q 1 0 0 1 2 2 cm Q /X4 Do 0 0 10 10 re f")
    form(5, content(FONT_NAMES, FORM_NAMES, 10), resources=R.choice([shared, None]), flate=True)
    form(6, b"BT /F0 8 Tf 5 35 Td (c6) Tj ET", resources=b"<< >>")
    form(7, b"BT /F2 8 Tf 5 45 Td (no) Tj ET", subtype=R.choice([b"/Image", b"", b"(Form)"]))
    form(8, b"BT broken", extra_keys=b" /Filter /FlateDecode")
    form(9, b"BT /F0 8 Tf 5 55 Td (c9) Tj ET /X10 Do", resources=b"<< /Font << /F0 << /BaseFont /Courier >> >> "
         b"/XObject << /X10 %d 0 R >> >>" % numbers[10])
    form(10, b"BT /F0 8 Tf 5 65 Td (c10) Tj ET")
    pdf.objects[numbers[11] - 1] = (b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray "
                                    b"/BitsPerComponent 8 /Length 1 >>\nstream\nx\nendstream")
    return xobjects, shared


BOXES = [b"/MediaBox [0 0 200 200]", b"/MediaBox [0 0 612 792] /Rotate 90", b"/MediaBox [0 0 200 300] /Rotate 180",
         b"/MediaBox [0 0 300 200] /Rotate 270", b"/MediaBox [200 200 0 0] /UserUnit 2.5", b"/MediaBox [-50 -50 150 150]",
         b"/MediaBox [0 0 200 200] /CropBox [20 20 100 160] /Rotate -90", b"/MediaBox [0 0 0 0]",
         b"/MediaBox [0 0 200 200] /UserUnit 100000000000000000000.0", b"/MediaBox [0 0 14400 14400] /Rotate 45",
         b"/MediaBox [0 0 200 200] /UserUnit 0.000000001"]


def split_contents(pdf, data):
    k = R.randrange(10)
    if k < 6:
        return pdf.stream(data, flate=R.random() < 0.3)
    if k < 9:
        cuts = sorted(R.randrange(len(data) + 1) for _ in range(R.randrange(1, 4)))
        parts = [data[a:b] for a, b in zip([0] + cuts, cuts + [len(data)])]
        return b"[" + b" ".join(pdf.stream(x) for x in parts) + b"]"
    return R.choice([b"999 0 R", b"[" + pdf.stream(data) + b" " + pdf.ref(b"<< >>") + b"]", pdf.ref(b"5"), b"[]", None,
                     pdf.stream(b"x", b"/Filter /FlateDecode"), pdf.stream(data, b"/Filter /Nothing")])


def generated(mutate):
    pdf = Pdf()
    entries = add_fonts(pdf)
    font_dict = b"<< " + b" ".join(entries) + b" >>"
    if R.random() < 0.5:
        font_dict = pdf.ref(font_dict)
    xobjects, shared = add_forms(pdf, font_dict)
    if R.random() < 0.3:
        xobjects = pdf.ref(xobjects)
    for _ in range(6):
        resources = R.choice([b"<< /Font " + font_dict + b" /XObject " + xobjects + b" >>"] * 8 +
                             [shared, b"<< >>", b"<< /Font 7 /XObject (x) >>"])
        data = content(FONT_NAMES, FORM_NAMES, R.choice([5, 20, 60, 200]))
        if mutate:
            data = bytearray(data)
            for _ in range(R.randrange(1, 12)):
                at = R.randrange(len(data))
                how = R.randrange(5)
                if how == 0:
                    data[at] = R.randrange(256)
                elif how == 1:
                    data.insert(at, R.choice(b"()<>[]{}/%\\ #0.-"))
                elif how == 2:
                    del data[at:at + R.randrange(1, 40)]
                elif how == 3:
                    data[at:at] = data[R.randrange(len(data)):][:R.randrange(1, 40)]
                else:
                    del data[at:]
                if not data:
                    data = bytearray(b"BT")
            data = bytes(data)
        pdf.page(resources, split_contents(pdf, data), R.choice(BOXES[:7] * 3 + BOXES))
    return pdf.bytes()


generated_files = []
for i in range(400 if args.todo else 70):
    path = write(f"g{i}.pdf", generated(mutate=False))
    generated_files.append(path)
    case("generados", "D", path, 100, queries if i % 10 == 0 else few, i, 0)
for i in range(400 if args.todo else 70):
    case("mutados", "D", write(f"m{i}.pdf", generated(mutate=True)), 100, few, i, 0)
for i in range(400 if args.todo else 80):
    with open(R.choice(generated_files), "rb") as f:
        data = bytearray(f.read())
    if i % 2:
        del data[R.randrange(len(data)):]
    else:
        for _ in range(R.randrange(1, 60)):
            data[R.randrange(len(data))] = R.randrange(256)
    case("dañados", "D", write(f"d{i}.pdf", bytes(data)), 6, few, i, 0)

# ----- Los topes -----


def limit(name, page_content, forms, fonts=b"<< /F1 << /Type /Font /Subtype /Type1 /BaseFont /Courier >> >>"):
    pdf = Pdf()
    entries = {}
    for key, data, flate in forms:
        number = len(pdf.objects) + 1
        entries[key] = b"%d 0 R" % number
        pdf.add(b"")
        extra_keys = b""
        if flate:
            data = zlib.compress(data, 9)
            extra_keys = b" /Filter /FlateDecode"
        pdf.objects[number - 1] = (b"<< /Type /XObject /Subtype /Form /BBox [0 0 200 200]" + extra_keys +
                                   b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
    xobjects = b" ".join(b"/" + k + b" " + v for k, v in entries.items())
    pdf.page(b"<< /Font " + fonts + b" /XObject << " + xobjects + b" >> >>", pdf.stream(page_content, flate=True))
    case("topes", "D", write(name, pdf.bytes()), 1, few, 1, 0)


# Más de 65536 formularios.
limit("forms.pdf", b"BT /F1 12 Tf " + b"/X Do " * 70000, [(b"X", b"BT /F1 12 Tf 10 100 Td (x) Tj ET", False)])
# Más de 256 MiB de contenido: 300 veces un formulario de 1 MiB.
limit("content.pdf", b"q 1 0 0 1 0 0 cm /X Do Q " * 300 + b"BT /F1 12 Tf 10 20 Td (end) Tj ET",
      [(b"X", b"BT /F1 12 Tf 10 100 Td (x) Tj ET %" + b"." * (1 << 20) + b"\n", True)])
# Más de 4 Mi glifos.
limit("glyphs.pdf", b"/X Do " * 80 + b"BT /F1 12 Tf 10 20 Td (end) Tj ET",
      [(b"X", b"BT /F1 0.001 Tf 10 100 Td (" + b"a" * 60000 + b") Tj ET", True)])
# Miles de fuentes directas en un `/Font` indirecto, y la misma elegida muchas veces.
pdf = Pdf()
many = pdf.ref(b"<< " + b" ".join(b"/F%d << /BaseFont /Courier /FirstChar %d /Widths [%d] >>" % (i, 65, i % 900)
                                   for i in range(200)) + b" >>")
data = b"BT 10 100 Td " + b"".join(b"/F%d 1 Tf (A) Tj " % (i % 200) for i in range(2500)) + b"ET"
pdf.page(b"<< /Font " + many + b" >>", pdf.stream(data))
case("topes", "D", write("direct.pdf", pdf.bytes()), 1, few, 1, 0)

# ----- La arena -----

found = []
for folder in ("conforme", "hostil", "reales"):
    pdfs = sorted(glob.glob(os.path.join(args.arena, folder, "**", "*.pdf"), recursive=True))
    pdfs = [x for x in pdfs if os.path.basename(x) not in SKIPPED]
    if not pdfs:
        sys.exit(f"no hay PDF en {args.arena}/{folder}")
    if folder == "reales" and not args.todo:
        pdfs = R.sample(pdfs, min(160, len(pdfs)))
    found += pdfs
for i, path in enumerate(found):
    case("arena", "D", path, 1 << 30 if args.todo else 3, queries if i % 8 == 0 else few, args.semilla + i, 0)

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
            code = subprocess.call([binary, "texto", listing], stdout=out, stderr=err)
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
            why = f.read(400).decode("utf-8", "replace").strip()
        traps.append((start + max(last, 0), code, why))
        start += max(last, 0) + 1
        if len(traps) > 40:
            break
    return outputs, traps


with concurrent.futures.ThreadPoolExecutor(2) as pool:
    fb = pool.submit(run, os.path.abspath(args.blood), "blood")
    fr = pool.submit(run, os.path.abspath(args.rust), "rust")
    (blood, blood_traps), (rust, rust_traps) = fb.result(), fr.result()

differences = [k for k in range(len(cases)) if blood[k] != rust[k]]
for k in differences[:8]:
    a, b = blood[k].split(b"\n"), rust[k].split(b"\n")
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    page = [l for l in b[: i + 1] if l.startswith(b"p ")][-1:]
    x, y = a[i] if i < len(a) else b"<fin>", b[i] if i < len(b) else b"<fin>"
    print(f"caso {k} ({cases[k][:200]}) {page} línea {i}\n  blood: {x[:200]}\n  rust:  {y[:200]}")
for name, traps in (("blood", blood_traps), ("rust", rust_traps)):
    for k, code, why in traps[:5]:
        print(f"TRAMPA {name} en el caso {k} (código {code}): {cases[k][:200]}\n  {why}")

everything = b"".join(rust)
pages = len(re.findall(rb"(?m)^ T ", everything))
chars = sum(int(x) for x in re.findall(rb"(?m)^ T \d+ \d+ (\d+)$", everything))
searches = re.findall(rb"(?m)^ Q (\d+) ", everything)
errors = len(re.findall(rb"(?m)^ ?E ", everything))
if args.guarda:
    shutil.copytree(tmp, args.guarda, dirs_exist_ok=True)
shutil.rmtree(tmp)
print("casos:", ", ".join(f"{k} {v}" for k, v in counts.items()), f"(saltados: {', '.join(SKIPPED)})")
print(f"{len(cases)} casos, {pages} páginas, {chars} caracteres, {len(searches)} búsquedas "
      f"({sum(1 for s in searches if s != b'0')} con resultados), {errors} errores, {len(differences)} diferencias, "
      f"{len(blood_traps)} trampas, {len(rust_traps)} pánicos de Rust, {time.time() - t0:.0f} s")
sys.exit(1 if differences or blood_traps or rust_traps else 0)
