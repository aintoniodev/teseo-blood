"""Compara `comparar image` (Blood) con `referencia image` (Rust) byte a byte: resultados y textos de error.

uso: python3 -I image.py BLOOD RUST CARPETA_DE_PDF... [--reales 40] [--jobs 2] [--semilla 1] [--guardar DIR]

Casos: los PDF dados (de cada carpeta que se llame `reales` solo una muestra), ficheros generados con espacios de
color, imágenes, máscaras, contenido opcional y estados, sus mutaciones y truncados, y semillas de estado gráfico.
Cada caso va en su propio proceso. Los temporales van a la carpeta temporal del sistema.
"""
import argparse, collections, concurrent.futures as cf, os, random, re, shutil, subprocess, sys, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="+")
p.add_argument("--reales", type=int, default=40); p.add_argument("--jobs", type=int, default=2)
p.add_argument("--semilla", type=int, default=1); p.add_argument("--guardar"); p.add_argument("--resumen", action="store_true")
a = p.parse_args()
t0 = time.time()

# Flujos JPEG 2000 de las pruebas de Rust: 2x2 con un nivel y 64x64.
JPX = {
    "rgb": "ff4fff51002f000000000002000000020000000000000000000000400000004000000000000000000003070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000230001ff93c07da040044fc01f3820096fc07da04006cf808080ffd9",
    "gray77": "ff4fff510029000000000002000000020000000000000000000000400000004000000000000000000001070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000150001ff93c03ea020087b80ffd9",
    "cmyk": "ff4fff510032000000000002000000020000000000000000000000400000004000000000000000000004070101070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000260001ff93c0fc004007c07da02000c07da02000c0fc00400780808080ffd9",
    "rgba": "ff4fff510032000000000002000000020000000000000000000000400000004000000000000000000004070101070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a00000000001f0001ff9380c01f3820096fc0fc0040078080808080ffd9",
    "small": "ff4fff51002f000000000002000000020000000000000000000000400000004000000000000000000003070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000230001ff93c07da040098fc07da04009afc07da040099f808080ffd9",
    "gray64": "ff4fff510029000000000002000000020000000000000000000000400000004000000000000000000001070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000140001ff93c07da0200780ffd9",
    "one": "ff4fff510029000000000002000000020000000000000000000000400000004000000000000000000001070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000140001ff93c07da0200980ffd9",
    "ycc": "ff4fff51002f000000000002000000020000000000000000000000400000004000000000000000000003070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a00000000001e0001ff93c01f3820096f80c07da040044f808080ffd9",
    "lab_white": "ff4fff51002f000000000002000000020000000000000000000000400000004000000000000000000003070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a00000000001c0001ff93c07da0200080c03ea01007808080ffd9",
    "lab_black": "ff4fff51002f000000000002000000020000000000000000000000400000004000000000000000000003070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a00000000001c0001ff93c0fc00400780c03ea01007808080ffd9",
    "levelled": "ff4fff510029000000000040000000400000000000000000000000400000004000000000000000000001070101ff52000c00000001000304040001ff5c000d4068686868686868686868ff90000a0000000000270001ff93c03ea120115054a3655db0000309097802d000061211808080ffd9",
    "shrunk_rgba": "ff4fff510032000000000040000000400000000000000000000000400000004000000000000000000004070101070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000710001ff93c07da3c014005cafff6f8f7fa4e000000000018484bff52ca000000000309097ff7fc01f3940115054afff7fecda473000000000018484bfff7fc07da400115054afff6f8f7fa4e000000000018484bffd49f40000000000018484bfff7f8080808080ffd9",
    "stripes_index": "ff4fff510029000000000040000000400000000000000000000000400000004000000000000000000001070101ff52000c00000001000304040001ff5c000d4068686868686868686868ff90000a0000000000430001ff93c01f38c0115054af823d4800018484bf8080c0fc07c014005cadf45ffde7494a000000000000c2425ffa94080000000018484bff7fffd9",
    "stripes_key": "ff4fff510029000000000040000000400000000000000000000000400000004000000000000000000001070101ff52000c00000001000304040001ff5c000d4068686868686868686868ff90000a0000000000310001ff93c00f9028115054a36f8080c0fc050014005cadf459dabfc3980000000000c2425fff7fffd9",
}

# ---------------------------------------------------------------- PDF

class Pdf:
    """Objetos 1 (catálogo) y 2 (páginas) fijos; los demás se van añadiendo."""
    def __init__(self):
        self.objects = [None, b"<< /Type /Pages /Kids [] /Count 0 >>"]
        self.catalog = b""
    def add(self, body):
        self.objects.append(body if isinstance(body, bytes) else body.encode("latin-1"))
        return "%d 0 R" % len(self.objects)
    def reserve(self):
        self.add(b"null")
        return len(self.objects)
    def put(self, num, body):
        self.objects[num - 1] = body if isinstance(body, bytes) else body.encode("latin-1")
    def stream(self, dictionary, data, length=None):
        head = ("<< %s /Length %d >>\nstream\n" % (dictionary, len(data) if length is None else length)).encode("latin-1")
        return self.add(head + data + b"\nendstream")
    def build(self):
        out = bytearray(b"%PDF-1.7\n")
        offsets = []
        for i, body in enumerate(self.objects):
            if i == 0:
                body = b"<< /Type /Catalog /Pages 2 0 R " + self.catalog + b" >>"
            offsets.append(len(out))
            out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
        for at in offsets:
            out += b"%010d 00000 n \n" % at
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets) + 1, xref)
        return bytes(out)

# ---------------------------------------------------------------- piezas

def number(r):
    k = r.random()
    if k < .55: return r.choice(["0", "1", "-1", "0.5", "2", "0.25", "100", "-100", "127.5", "255", "-0.0", "3.5", "-128", "128"])
    if k < .8: return "%.*f" % (r.randint(1, 6), r.uniform(-3, 3))
    if k < .9: return str(r.randint(-70000, 70000))
    return r.choice(["1000000000000", "-1000000000000", "0.000001", "9223372036854775807", "340282350000000000000000000000000000000000", "1" + "0" * 310 + "."])

def numbers(r, n, junk=.04):
    if r.random() < junk:
        n = r.choice([0, 1, n + 1, max(n - 1, 0), n + 2])
    out = [number(r) if r.random() > .01 else r.choice(["/A", "null", "(x)", "true"]) for _ in range(n)]
    return "[" + " ".join(out) + "]"

def pairs(r, n):
    if r.random() < .6:
        return "[" + " ".join(r.choice(["0 1", "0 1", "-1 1", "0 100", "-100 100", "1 0"]) for _ in range(n)) + "]"
    return numbers(r, 2 * n)

def function(r, pdf, inputs, outputs, depth=0):
    """Una función de `inputs` entradas y `outputs` salidas, a veces mal hecha."""
    if r.random() < .03:
        return r.choice(["null", "/Identity", "<< /FunctionType 9 /Domain [0 1] >>", "[]", "7", "999 0 R"])
    if r.random() < .05:
        outputs = r.choice([1, 3, 4, outputs + 1])
    kind = r.choice([0, 2, 2, 4, 4, 3] if depth < 2 else [0, 2, 4])
    domain = "[" + " ".join(["0 1"] * inputs) + "]" if r.random() < .9 else pairs(r, inputs)
    rng = " /Range " + pairs(r, outputs) if r.random() < .7 else ""
    if kind == 2:
        return pdf.add("<< /FunctionType 2 /Domain %s%s /C0 %s /C1 %s /N %s >>" % (
            domain, rng, numbers(r, outputs), numbers(r, outputs), r.choice(["1", "2", "0.5", "-1", "0", "2.2"])))
    if kind == 3:
        k = r.randint(1, 3)
        subs = " ".join(function(r, pdf, 1, outputs, depth + 1) for _ in range(k))
        bounds = sorted(round(r.random(), 3) for _ in range(k - 1))
        return pdf.add("<< /FunctionType 3 /Domain %s%s /Functions [%s] /Bounds [%s] /Encode %s >>" % (
            domain, rng, subs, " ".join(map(str, bounds)), pairs(r, k)))
    if kind == 0:
        bits = r.choice([8, 8, 1, 4, 12, 16, 3, 32])
        sizes = [r.choice([2, 2, 3, 5, 1]) for _ in range(min(inputs, 6))] + [2] * max(inputs - 6, 0)
        total = 1
        for s in sizes:
            total *= s
        need = min((total * outputs * bits + 7) // 8, 4000)
        data = bytes(r.getrandbits(8) for _ in range(need if r.random() < .93 else need // 2))
        return pdf.stream("/FunctionType 0 /Domain %s /Range %s /Size [%s] /BitsPerSample %d" % (
            domain, pairs(r, outputs), " ".join(map(str, sizes)), bits), data)
    ops = ["dup", "exch", "pop", "add", "mul", "sub", "neg", "abs", "sqrt", "sin", "cvi", "truncate", "ln", "exp", "atan", "div"]
    body = []
    if outputs > inputs:
        body += ["dup"] * (outputs - inputs)
    else:
        body += ["add"] * (inputs - outputs)
    for _ in range(r.randint(0, 5)):
        body.append(r.choice(ops + [number(r) + " add", number(r) + " mul", "dup 0.5 gt { pop 1 } { pop 0 } ifelse"]))
        if r.random() < .03:
            body.append(r.choice(["junk", "{", "}", "roll", "2 copy", "idiv", "mod"]))
    return pdf.stream("/FunctionType 4 /Domain %s /Range %s" % (domain, pairs(r, outputs)),
                      ("{ " + " ".join(body) + " }").encode())

def components_of(space):
    return space[1]

def colour_space(r, pdf, depth=0):
    """(texto, componentes)"""
    kind = r.choice(["name", "name", "cal", "lab", "icc", "icc", "indexed", "indexed", "sep", "devn", "pattern", "odd"]
                    if depth < 3 else ["name", "name", "cal", "lab"])
    if kind == "name":
        name, n = r.choice([("/DeviceGray", 1), ("/DeviceRGB", 3), ("/DeviceCMYK", 4), ("/G", 1), ("/RGB", 3), ("/CMYK", 4),
                            ("[/DeviceRGB]", 3), ("[/DeviceGray]", 1), ("/CalGray", 1), ("/CalRGB", 3)])
        return name, n
    if kind == "cal":
        name, n = r.choice([("CalGray", 1), ("CalRGB", 3)])
        return "[/%s << /WhitePoint [0.9505 1 1.089] /Gamma %s >>]" % (name, "2.2" if n == 1 else "[2.2 2.2 2.2]"), n
    if kind == "lab":
        white = "[0.9505 1 1.089]" if r.random() < .7 else numbers(r, 3)
        ranged = " /Range " + pairs(r, 2) if r.random() < .6 else ""
        entry = "" if r.random() < .05 else "/WhitePoint " + white
        return "[/Lab << %s%s >>]" % (entry, ranged), 3
    if kind == "icc":
        n = r.choice([1, 3, 4, 1, 3, 4, 2, 0, 5])
        extra = "/N %d" % n if r.random() > .05 else ""
        if r.random() < .3:
            extra += " /Alternate " + colour_space(r, pdf, depth + 1)[0]
        if r.random() < .3:
            extra += " /Range " + pairs(r, max(n, 1))
        ref = pdf.stream(extra, b"x" * 8) if r.random() > .05 else r.choice(["null", "<< /N 3 >>", "5"])
        return "[/ICCBased %s]" % ref, n if n in (1, 3, 4) else 3
    if kind == "indexed":
        base, bn = colour_space(r, pdf, depth + 1)
        hival = r.choice([0, 1, 3, 15, 255, 255, 7, 256, -1, 300])
        length = max(min(hival, 255) + 1, 1) * bn
        if r.random() < .2:
            length = r.choice([0, 1, length // 2, length + 5])
        table = bytes(r.getrandbits(8) for _ in range(length))
        t = "<%s>" % table.hex() if r.random() < .6 else pdf.stream("", table)
        return "[/Indexed %s %s %s]" % (base, hival if r.random() > .03 else "1.5", t), 1
    if kind == "sep":
        alt, an = colour_space(r, pdf, depth + 1)
        name = r.choice(["/Spot", "/All", "/None", "/Cyan", "/Spot"])
        return "[/Separation %s %s %s]" % (name, alt, function(r, pdf, 1, an)), 1
    if kind == "devn":
        alt, an = colour_space(r, pdf, depth + 1)
        n = r.choice([1, 2, 2, 3, 4, 6, 8, 32, 33, 0])
        names = [r.choice(["/A", "/B", "/None", "/None", "/Cyan", "/All"]) for _ in range(n)]
        if n and r.random() < .15:
            names = ["/None"] * n
        attrs = " << /Subtype /NChannel >>" if r.random() < .1 else ""
        return "[/DeviceN [%s] %s %s%s]" % (" ".join(names), alt, function(r, pdf, max(n, 1), an), attrs), max(min(n, 32), 1)
    if kind == "pattern":
        base = colour_space(r, pdf, depth + 1)[0] if r.random() < .5 else ""
        return "[/Pattern %s]" % base if r.random() < .8 else "/Pattern", 1
    if kind == "odd":
        if r.random() < .5:
            num = pdf.reserve()
            pdf.put(num, r.choice(["[/Indexed %d 0 R 1 <00ff>]" % num, "%d 0 R" % num, "[/Separation /S %d 0 R null]" % num]))
            return "%d 0 R" % num, 1
        return r.choice(["null", "[]", "5", "(DeviceRGB)", "[5]", "/Foo", "[/Foo 1]", "[/Indexed /DeviceRGB]", "[/Lab]", "[/ICCBased]",
                         "[/Separation /a /DeviceGray]", "<< /A 1 >>", "999 0 R", "[/Indexed /Pattern 1 <00>]"]), 3
    return "/DeviceGray", 1

def colour_file(r):
    pdf = Pdf()
    entries = []
    for i in range(r.randint(6, 14)):
        space = colour_space(r, pdf)[0]
        if r.random() < .4:
            space = pdf.add(space)
        entries.append("/C%d %s" % (i, space))
    pdf.add("<< /ColorSpace << %s >> >>" % " ".join(entries))
    pdf.add("<< /ShadingType %s /ColorSpace /DeviceRGB /VerticesPerRow %s >>" % (r.choice("4567"), r.randint(0, 9)))
    pdf.add("<< /ShadingType 5.0 /ColorSpace /DeviceGray >>")
    return pdf

# ---------------------------------------------------------------- imágenes

def jpegs(files):
    """JPEG pequeños sacados de los PDF."""
    out = []
    for path in files:
        if len(out) >= 12:
            break
        if os.path.getsize(path) > 3_000_000:
            continue
        data = open(path, "rb").read()
        at = data.find(b"\xff\xd8\xff")
        if at < 0:
            continue
        end = data.find(b"endstream", at)
        if 0 < end - at < 60_000:
            out.append(data[at:end].rstrip(b"\r\n"))
    return out

def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xff:
            i += 1
            continue
        m = data[i + 1]
        if m in (0xc0, 0xc1, 0xc2):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big"), data[i + 9]
        if m in (0xd8, 0x01) or 0xd0 <= m <= 0xd7:
            i += 2
            continue
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return 8, 8, 3

def predicted(r, raw, row, colors, bits, columns):
    """Aplica filtros PNG (o el predictor TIFF tal cual) para que haya algo que deshacer."""
    if r.random() < .25:
        return raw, "/Predictor 2 /Colors %d /BitsPerComponent %d /Columns %d" % (colors, bits, columns)
    out = bytearray()
    for i in range(0, len(raw), max(row, 1)):
        out.append(r.choice([0, 1, 2, 3, 4, 2, 7 if r.random() < .05 else 1]))
        out += raw[i:i + row]
    return bytes(out), "/Predictor %d /Colors %d /BitsPerComponent %d /Columns %d" % (r.choice([10, 12, 15]), colors, bits, columns)

def samples(r, n, smooth):
    if smooth:
        step = r.choice([1, 3, 7, 16])
        return bytes((i // step + (i % 5 == 0) * r.getrandbits(2)) & 255 for i in range(n))
    return r.randbytes(n)

def encoded(r, raw, row, colors, bits, columns):
    """(entradas del diccionario, bytes)"""
    k = r.random()
    if k < .35:
        return "", raw
    if k < .6:
        data = zlib.compress(raw, 1)
        entry = "/Filter /FlateDecode"
    elif k < .75:
        data, parms = predicted(r, raw, row, colors, bits, columns)
        data = zlib.compress(data, 1)
        entry = "/Filter /FlateDecode /DecodeParms << %s >>" % parms
    elif k < .83:
        data, entry = raw.hex().encode() + b">", "/Filter /ASCIIHexDecode"
    elif k < .9:
        chunks = [raw[i:i + 128] for i in range(0, len(raw), 128)]
        data, entry = b"".join(bytes([len(c) - 1]) + c for c in chunks) + b"\x80", "/Filter /RunLengthDecode"
    else:
        data = zlib.compress(raw, 1)
        data, entry = data.hex().encode() + b">", "/Filter [/ASCIIHexDecode /FlateDecode]"
    if r.random() < .06 and data:
        data = data[:r.randrange(len(data))]
    if r.random() < .04 and data:
        b = bytearray(data)
        b[r.randrange(len(b))] ^= 1 << r.randrange(8)
        data = bytes(b)
    return entry, data

def side(r, big):
    if big:
        return r.choice([200, 320, 513, 600, 1000])
    return r.choice([1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 31, 33, 64, 100])

def raw_image(r, width, height, components, bits, smooth=False):
    row = (width * components * bits + 7) // 8
    return samples(r, row * height, smooth), row

def decode_array(r, n):
    if r.random() < .3:
        return " /Decode [" + " ".join(["1 0"] * n) + "]"
    return " /Decode " + pairs(r, n)

def soft_mask_image(r, pdf, width, height, jpx=False):
    if r.random() < .5:
        width, height = r.choice([(width, height), (max(width // 2, 1), max(height // 3, 1)), (width * 2, height), (3, 5)])
    if width * height > 700_000:
        width, height = 320, 200
    bits = r.choice([8, 8, 8, 1, 2, 4, 16, 12])
    head = "/Subtype /Image /Width %d /Height %d /BitsPerComponent %d /ColorSpace %s" % (
        width, height, bits, r.choice(["/DeviceGray"] * 12 + ["/DeviceRGB", "/G", "[/CalGray <<>>]"]))
    if r.random() < .2:
        head += decode_array(r, 1)
    if r.random() < .25:
        head += " /Matte " + numbers(r, 3)
    if r.random() < .1:
        head += " /Interpolate true"
    if r.random() < .05:
        head += " /ImageMask true"
    if jpx or r.random() < .08:
        data = bytes.fromhex(JPX[r.choice(["gray77", "gray64", "one", "levelled", "rgb"])])
        side_ = 64 if data.startswith(bytes.fromhex(JPX["levelled"][:40])) else 2
        head = "/Subtype /Image /Width %d /Height %d /Filter /JPXDecode" % (side_, side_)
        if r.random() < .5:
            head += " /ColorSpace /DeviceGray"
        return pdf.stream(head, data)
    raw, row = raw_image(r, width, height, 1, bits, smooth=r.random() < .7)
    if r.random() < .3:
        zeros = bytearray(raw)
        for i in range(0, len(zeros), 7):
            zeros[i:i + 3] = b"\0\0\0"[:len(zeros[i:i + 3])]
        raw = bytes(zeros)
    entry, data = encoded(r, raw, row, 1, bits, width)
    return pdf.stream(head + " " + entry, data)

def stencil_image(r, pdf, width, height):
    if r.random() < .4:
        width, height = r.choice([(max(width // 2, 1), height), (width * 3, height * 2), (5, 3), (64, 64), (130, 70)])
    if width * height > 700_000:
        width, height = 301, 199
    row = (width + 7) // 8
    k = r.random()
    if k < .3:
        raw = r.randbytes(row * height)
    elif k < .5:
        raw = bytes([0xff if (i // row) % 8 < 4 else 0 for i in range(row * height)])
    elif k < .7:
        raw = bytes(r.choice([0, 0, 0, 0xff, 0x0f]) for _ in range(row * height))
    else:
        raw = (bytes([0xaa]) if k < .85 else b"\x00") * (row * height)
    head = "/Subtype /Image /Width %d /Height %d /ImageMask %s" % (width, height, r.choice(["true"] * 20 + ["false", "1"]))
    if r.random() < .25:
        head += r.choice([" /Decode [1 0]", " /Decode [0 1]", " /Decode [0.5 0.5]", " /Decode [1]", " /Decode /A"])
    if r.random() < .2:
        head += " /BitsPerComponent %d" % r.choice([1, 1, 8, 2])
    entry, data = encoded(r, raw, row, 1, 1, width)
    return pdf.stream(head + " " + entry, data)

def image(r, pdf, jpeg_list, big=False):
    width, height = side(r, big), side(r, big)
    if width * height > 700_000:
        height = 300
    if r.random() < .03:
        width = r.choice([0, -1, 4294967296, "/A", 1.5, "null", pdf.add("7")])
        height = 4
    kind = r.random()
    if kind < .13:
        stencil_image(r, pdf, width if isinstance(width, int) and width > 0 else 4, height)
        return
    head = "/Type /XObject /Subtype /Image /Width %s /Height %s" % (width, height)
    w = width if isinstance(width, int) and 0 < width < 5000 else 4
    cs, n = colour_space(r, pdf)
    if r.random() < .5:
        cs, n = r.choice([("/DeviceGray", 1), ("/DeviceRGB", 3), ("/DeviceCMYK", 4)])
    jpeg = kind > .87 and jpeg_list
    if jpeg:
        data = r.choice(jpeg_list)
        jw, jh, jn = jpeg_size(data)
        if r.random() < .85:
            head = "/Type /XObject /Subtype /Image /Width %d /Height %d" % (jw, jh)
            w, width, height = jw, jw, jh
        cs, n = r.choice([{1: ("/DeviceGray", 1), 3: ("/DeviceRGB", 3), 4: ("/DeviceCMYK", 4)}.get(jn, ("/DeviceRGB", 3))] * 6 + [(cs, n)])
    bits = 8 if jpeg else r.choice([8, 8, 8, 8, 1, 2, 4, 12, 16])
    if not jpeg and r.random() < .03:
        bits = r.choice([0, 3, 32, -8])
        head += " /BitsPerComponent %d" % bits
        bits = 8
    elif r.random() > .02:
        head += " /BitsPerComponent %s" % (bits if r.random() > .01 else r.choice(["/Eight", "null", "(8)"]))
    if r.random() > .02:
        head += " /ColorSpace %s" % cs
    if r.random() < .25:
        head += decode_array(r, n)
    if r.random() < .15:
        head += " /Interpolate %s" % r.choice(["true", "false", "1"])
    extra = r.random()
    if extra < .25:
        head += " /SMask %s" % soft_mask_image(r, pdf, w, height if isinstance(height, int) else 4)
    elif extra < .33:
        head += " /Mask %s" % stencil_image(r, pdf, w, height if isinstance(height, int) and height > 0 else 4)
    elif extra < .45:
        top = (1 << bits) - 1 if bits < 17 else 255
        ranges = []
        for _ in range(n):
            lo = r.randint(0, top)
            ranges.append("%d %d" % (lo, min(lo + r.randint(0, max(top // 2, 1)), top)) if r.random() > .05 else "%s %s" % (number(r), number(r)))
        head += " /Mask [%s]" % " ".join(ranges)
    elif extra < .47:
        head += " /Mask %s /SMask %s" % (r.choice(["/A", "[1]", "null", "[]", "999 0 R"]), r.choice(["/None", "5", "null", "999 0 R"]))
    if r.random() < .02:
        head += " /ImageMask false"
    if jpeg:
        head += " /Filter /DCTDecode"
        if r.random() < .2:
            head += " /DecodeParms << /ColorTransform %s >>" % r.choice("01")
        if r.random() < .1:
            data = data[:r.randrange(20, len(data))]
        if r.random() < .15:
            data = zlib.compress(data)
            head = head.replace("/Filter /DCTDecode", "/Filter [/FlateDecode /DCTDecode]")
        pdf.stream(head, data)
        return
    hh = height if isinstance(height, int) and 0 < height < 5000 else 4
    raw, row = raw_image(r, w, hh, n, bits, smooth=r.random() < .4)
    if r.random() < .08:
        raw = raw[:len(raw) // r.choice([2, 3, 100])]
    elif r.random() < .05:
        raw += b"\x55" * r.randint(1, 40)
    entry, data = encoded(r, raw, row, n, bits, w)
    pdf.stream(head + " " + entry, data)

def jpx_image(r, pdf):
    name = r.choice(list(JPX))
    data = bytes.fromhex(JPX[name])
    size = 64 if name in ("levelled", "shrunk_rgba", "stripes_index", "stripes_key") else 2
    head = "/Subtype /Image /Width %s /Height %s /Filter /JPXDecode" % (
        size if r.random() > .08 else r.choice([1, 3, 32, 128]), size if r.random() > .08 else r.choice([1, 5, 33]))
    components = {"gray77": 1, "gray64": 1, "one": 1, "levelled": 1, "stripes_index": 1, "stripes_key": 1, "cmyk": 4, "rgba": 4, "shrunk_rgba": 4}.get(name, 3)
    if r.random() < .6:
        k = r.random()
        if name.startswith("lab") or k < .12:
            head += " /ColorSpace [/Lab << /WhitePoint [0.9505 1 1.089]%s >>]" % (" /Range " + pairs(r, 2) if r.random() < .5 else "")
        elif name.startswith("stripes") or k < .3:
            hival = r.choice([1, 3, 255, 0])
            head += " /ColorSpace [/Indexed %s %d <%s>]" % (r.choice(["/DeviceRGB", "/DeviceGray"]), hival, r.randbytes((hival + 1) * 3).hex())
        elif k < .75:
            head += " /ColorSpace " + {1: "/DeviceGray", 3: "/DeviceRGB", 4: r.choice(["/DeviceCMYK", "/DeviceRGB"])}[components]
        else:
            head += " /ColorSpace " + colour_space(r, pdf)[0]
    if r.random() < .3:
        head += " /SMaskInData %s" % r.choice(["0", "1", "2", "1", "3", "/A"])
    if r.random() < .25:
        head += decode_array(r, components)
    if r.random() < .15:
        head += " /BitsPerComponent %d" % r.choice([8, 1, 16])
    if r.random() < .15:
        head += " /SMask " + soft_mask_image(r, pdf, size, size, jpx=r.random() < .4)
    elif r.random() < .1:
        head += " /Mask [%s]" % " ".join("%d %d" % (x, x + r.randint(0, 90)) for x in (r.randint(0, 200) for _ in range(components)))
    elif r.random() < .08:
        head += " /Mask " + stencil_image(r, pdf, size, size)
    if r.random() < .1:
        head += " /Interpolate true"
    if r.random() < .07:
        data = data[:r.randrange(len(data))]
    elif r.random() < .07:
        b = bytearray(data)
        for _ in range(r.randint(1, 4)):
            b[r.randrange(len(b))] = r.getrandbits(8)
        data = bytes(b)
    pdf.stream(head, data)

def image_file(r, jpeg_list, big=False):
    pdf = Pdf()
    for _ in range(3 if big else 12):
        if r.random() < .2 and not big:
            jpx_image(r, pdf)
        else:
            image(r, pdf, jpeg_list, big)
    return pdf

# ---------------------------------------------------------------- estado gráfico y contenido opcional

def soft_file(r):
    pdf = Pdf()
    forms = []
    for _ in range(3):
        group = r.choice(["<< /S /Transparency /CS /DeviceRGB >>", "<< /S /Transparency /CS /DeviceGray /I true >>",
                          "<< /S /Transparency /CS %s >>" % colour_space(r, pdf)[0], "<< /S /Transparency >>", "null", "5"])
        forms.append(pdf.stream("/Type /XObject /Subtype /Form /BBox [0 0 1 1] /Group %s" % group, b""))
    tables = [function(r, pdf, 1, 1) for _ in range(3)] + ["/Identity", "/Default", "null", "[1 0 R]", "5",
              "<< /FunctionType 2 /Domain [0 1] /C0 [1] /C1 [0] /N 1 >>", function(r, pdf, 2, 1), function(r, pdf, 1, 3)]
    states = []
    for i in range(r.randint(8, 20)):
        entries = []
        if r.random() > .05:
            entries.append("/S " + r.choice(["/Alpha", "/Luminosity", "/Luminosity", "/Other", "5"]))
        if r.random() > .05:
            entries.append("/G " + r.choice(forms * 6 + ["null", "1 0 R", "999 0 R", "5", "<< >>"]))
        if r.random() < .5:
            entries.append("/BC " + numbers(r, r.choice([1, 3, 3, 4]), junk=.15))
        if r.random() < .6:
            entries.append("/TR " + r.choice(tables))
        mask = "<< %s >>" % " ".join(entries)
        k = r.random()
        if k < .2:
            mask = pdf.add(mask)
        elif k < .27:
            mask = r.choice(["/None", "/Other", "null", "5", "[]"])
        states.append("/G%d << /Type /ExtGState /SMask %s >>" % (i, mask))
    pdf.add("<< /ExtGState << %s >> >>" % " ".join(states))
    return pdf

def optional_file(r):
    pdf = Pdf()
    groups = [pdf.add("<< /Type /OCG /Name (g%d) %s >>" % (i, r.choice(["", "", "/Intent /Design", "/Intent /View",
              "/Intent [/View /Design]", "/Usage << /View << /ViewState /OFF >> >>", "/Usage << /View << /ViewState /ON >> >>"])))
              for i in range(r.randint(1, 6))]
    def group():
        return r.choice(groups * 6 + ["null", "999 0 R", "5", "<< /Type /OCG >>"])
    def expression(depth):
        if depth > 3 or r.random() < .4:
            return group()
        op = r.choice(["/And", "/Or", "/Not", "/And", "/Or", "/Xor", ""])
        n = 1 if op == "/Not" and r.random() < .9 else r.randint(0, 3)
        return "[%s %s]" % (op, " ".join(expression(depth + 1) for _ in range(n)))
    members = []
    for _ in range(r.randint(2, 8)):
        entries = ["/Type /OCMD"]
        if r.random() < .75:
            entries.append("/OCGs " + r.choice([group(), "[%s]" % " ".join(group() for _ in range(r.randint(0, 3)))]))
        if r.random() < .6:
            entries.append("/P " + r.choice(["/AllOn", "/AnyOn", "/AllOff", "/AnyOff", "/Other", "5"]))
        if r.random() < .35:
            entries.append("/VE " + expression(0))
        members.append(pdf.add("<< %s >>" % " ".join(entries)))
    loop = pdf.reserve()
    pdf.put(loop, "<< /Type /OCMD /VE [/And %d 0 R [/Not [/Or %s]]] /OCGs %d 0 R >>" % (loop, group(), loop))
    members.append("%d 0 R" % loop)
    everything = groups + members
    pdf.add("<< /Properties << %s >> >>" % " ".join("/P%d %s" % (i, r.choice(everything)) for i in range(6)))
    for _ in range(5):
        pdf.add("<< /OC %s >>" % r.choice(everything + ["null", "7", "<< /Type /OCG >>"]))
    default = []
    if r.random() < .6:
        default.append("/BaseState " + r.choice(["/ON", "/OFF", "/Unchanged", "5"]))
    for key in ("ON", "OFF"):
        if r.random() < .7:
            default.append("/%s [%s]" % (key, " ".join(group() for _ in range(r.randint(0, 4)))))
    if r.random() < .2:
        default.append("/AS [<< /Event /View /Category [/View] /OCGs [%s] >>]" % group())
    if r.random() > .08:
        d = "/D << %s >>" % " ".join(default) if r.random() > .05 else ""
        ocgs = "/OCGs [%s]" % " ".join(groups) if r.random() > .05 else ""
        pdf.catalog = ("/OCProperties << %s %s >>" % (ocgs, d)).encode()
    return pdf

def mutated(r, pdf):
    """Cambia los diccionarios sin romper la tabla xref: el fallo lo encuentra quien lee el objeto."""
    pieces = [b"<<", b">>", b"[", b"]", b" 0 R", b"/", b"-1", b"999999999999", b"null", b"true", b"(a)", b" 1 0 R ", b"0.5", b" ", b"/DeviceRGB"]
    for i in range(2, len(pdf.objects)):
        if r.random() > .5:
            continue
        body = bytearray(pdf.objects[i])
        limit = body.find(b"\nstream\n")
        limit = len(body) if limit < 0 else limit
        for _ in range(r.randint(1, 3)):
            if limit < 6:
                break
            at, k = r.randrange(limit), r.random()
            if k < .35:
                piece = bytes([r.choice(b"0123456789 /[]<>-.RAx")])
                body[at:at + 1] = piece
            elif k < .7:
                body[at:at] = r.choice(pieces)
                limit += 1
            else:
                cut = r.randint(1, 12)
                del body[at:at + cut]
                limit -= cut
        pdf.objects[i] = bytes(body)
    return pdf

# ---------------------------------------------------------------- ejecución

MODES = ("colors", "images", "soft", "optional")

def pdfs_in(folder):
    return sorted(os.path.join(d, f) for d, _, fs in os.walk(folder) for f in fs if f.lower().endswith(".pdf"))

def run(job):
    index, line = job
    name = os.path.join(tmp, "caso%d" % index)
    with open(name, "w") as f:
        f.write(line + "\n")
    results = []
    for binary in (a.rust, a.blood):
        try:
            done = subprocess.run([binary, "image", name], capture_output=True, timeout=90)
            results.append((done.returncode, done.stdout, done.stderr[-300:]))
        except subprocess.TimeoutExpired as e:
            results.append(("plazo", e.stdout or b"", b""))
    os.unlink(name)
    return job, results

def first_difference(x, y):
    n = next((i for i, (p_, q) in enumerate(zip(x, y)) if p_ != q), min(len(x), len(y)))
    start = max(x.rfind(b"\n", 0, n) + 1, n - 120)
    return n, x[start:n + 120], y[start:n + 120]

with tempfile.TemporaryDirectory(prefix="comparar-image") as tmp:
    r = random.Random(a.semilla)
    real, sampled_of, left_out = [], 0, 0
    for folder in a.pdf:
        files = pdfs_in(folder)
        if os.path.basename(os.path.normpath(folder)) == "reales" and len(files) > a.reales:
            sampled_of += len(files)
            # La mitad de la muestra, de los que llevan lo menos corriente.
            rare = []
            for f in files:
                if len(rare) >= 4 * a.reales:
                    break
                data = open(f, "rb").read(3_000_000)
                if any(k in data for k in (b"JPXDecode", b"/SMask", b"/Mask", b"/Indexed", b"/OCProperties", b"/DeviceN", b"/Separation", b"/Lab")):
                    rare.append(f)
            chosen = set(r.sample(rare, min(len(rare), a.reales // 2)))
            others = [f for f in files if f not in chosen]
            chosen |= set(r.sample(others, a.reales - len(chosen)))
            left_out += len(files) - len(chosen)
            files = sorted(chosen)
        real += files
    jpeg_list = jpegs(real)
    lines = []
    for f in real:
        lines += ["colors " + f, "images 1500000 3000000 " + f, "soft " + f, "optional " + f]
    count = 0

    def file(data, modes):
        global count
        path = os.path.join(tmp, "g%d.pdf" % count)
        count += 1
        with open(path, "wb") as out:
            out.write(data)
        for mode in modes:
            lines.append(("images 2000000 8000000 " if mode == "images" else mode + " ") + path)

    # Límites -0.0 en el `/Range` de un Lab: el color inicial es +0.0 aunque un límite sea -0.0.
    pdf = Pdf()
    pdf.add("<< /ColorSpace << %s >> >>" % " ".join(
        "/L%d [/Lab << /WhitePoint [0.9505 1 1.089] /Range [%s] >>]" % (i, text) for i, text in enumerate(
            ["-1.22 -0.0 0.79 128", "-0.0 0.0 -0.0 -0.0", "0 1 -5 -0.0", "-0.0 1 -0.0 1"])))
    file(pdf.build(), ["colors"])
    for i in range(100):
        pdf = colour_file(r)
        file((mutated(r, pdf) if i % 4 == 3 else pdf).build(), ["colors"])
    for i in range(96):
        pdf = image_file(r, jpeg_list)
        file((mutated(r, pdf) if i % 4 == 3 else pdf).build(), ["images"])
    for i in range(8):
        file(image_file(r, jpeg_list, big=True).build(), ["images"])
    for i in range(40):
        pdf = soft_file(r)
        file((mutated(r, pdf) if i % 4 == 3 else pdf).build(), ["soft"])
    for i in range(48):
        pdf = optional_file(r)
        file((mutated(r, pdf) if i % 4 == 3 else pdf).build(), ["optional"])
    # Truncados y con bytes cambiados: la tabla xref deja de valer.
    for i in range(32):
        data = r.choice([colour_file, lambda r_: image_file(r_, jpeg_list), soft_file, optional_file])(r).build()
        if i % 2:
            data = data[:r.randrange(9, len(data))]
        else:
            b = bytearray(data)
            for _ in range(len(b) // 500 + 1):
                b[r.randrange(len(b))] = r.getrandbits(8)
            data = bytes(b)
        file(data, MODES)
    small = [f for f in real if 2000 < os.path.getsize(f) < 150_000]
    for f in r.sample(small, min(40, len(small))):
        b = bytearray(open(f, "rb").read())
        for _ in range(len(b) // 3000 + 1):
            b[r.randrange(len(b))] = r.getrandbits(8)
        file(bytes(b), ["images", "colors"])
    lines += ["state %d" % r.getrandbits(48) for _ in range(12)]
    lines += ["colors " + os.path.join(tmp, "no-existe"), "images 10 10 " + os.path.join(tmp, "no-existe")]
    empty = os.path.join(tmp, "vacio.pdf")
    open(empty, "wb").close()
    lines += [m + " " + empty for m in MODES if m != "images"]

    bad, total_bytes = [], 0
    seen = collections.Counter()
    tally = {"img": 0, "skip": 0, "spaces": 0, "masks": 0, "errors": 0, "panics": 0, "slow": 0}
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for (index, line), ((cr, out_r, err_r), (cb, out_b, err_b)) in ex.map(run, enumerate(lines)):
            total_bytes += len(out_r)
            if a.resumen:
                for found in re.findall(rb" E ((?:(?! E | \|| mask| image| stored| own| path| bit| plane| join| c ).)*)", out_r):
                    seen["E " + re.sub(rb"[0-9]+", b"N", found)[:70].decode("utf-8", "replace")] += 1
                for label, pattern in (("RGB de imagen", rb" R \d+ \d+"), ("RGB con alfa", rb" M \d+ \d+"), ("alfa", rb" A \d+x\d+"),
                                       ("pesos", rb" w \d+ \d+"), ("plano", rb" plane \d+"), ("JPX", rb" image \d+x\d+"), ("plantilla", rb" few \d+"),
                                       ("colores evaluados", rb" [0-9a-f]+,[0-9a-f]+,[0-9a-f]+"), ("oculto", rb"(?:oc|p) true|\n[hd] \d")):
                    seen[label] += len(re.findall(pattern, out_r))
            for row in out_r.split(b"\n"):
                if row.startswith(b"img "):
                    tally["img"] += 1
                    tally["skip"] += row.endswith(b" skip")
                elif row.startswith(b"s ") or row.startswith(b"s k"):
                    tally["spaces"] += 1
                elif row.startswith(b"m "):
                    tally["masks"] += 1
                tally["errors"] += row.count(b" E ")
            tally["panics"] += cr == 101
            tally["slow"] += cr == "plazo"
            if out_r != out_b or cr != cb or cr not in (0, 101, "plazo"):
                bad.append(line)
                at, x, y = first_difference(out_r, out_b)
                if len(bad) <= 8:
                    print("DISTINTO" if cr == cb else "FALLO", "rust=%s blood=%s" % (cr, cb), line[:160], "byte", at)
                    print("  rust :", x[:260]); print("  blood:", y[:260])
                    if cb != 0:
                        print("  ", err_b.decode("utf-8", "replace")[-260:])
                if a.guardar:
                    os.makedirs(a.guardar, exist_ok=True)
                    path = line.rsplit(" ", 1)[-1]
                    if os.path.isfile(path):
                        shutil.copy(path, a.guardar)
                    with open(os.path.join(a.guardar, "casos.txt"), "a") as f:
                        f.write(line + "\n")
    for label, n in seen.most_common(45):
        print("%7d  %s" % (n, label))
    print("%d casos (%d PDF, %d generados o mutados; de reales se dejan %d de %d), %d imagenes (%d saltadas por grandes), "
          "%d espacios, %d mascaras de estado, %d errores, %d panicos de Rust, %d sin acabar, %.0f MB, %d distintos, %.0f s" % (
              len(lines), len(real), count, left_out, sampled_of, tally["img"], tally["skip"], tally["spaces"], tally["masks"],
              tally["errors"], tally["panics"], tally["slow"], total_bytes / 1e6, len(bad), time.time() - t0))
sys.exit(bool(bad))
