"""Compara la escena de cada página, bit a bit: `comparar interp` (Blood) contra `referencia-interp` (Rust).

uso: python3 -I interp.py BLOOD RUST [CARPETA_DE_PDF...] [--todo] [--jobs 2] [--semilla 1] [--reales 60] [--detalle 5]
         [--generados 24] [--guardar DIR] [--resumen] [--sin-pdf] [--lentos] [--trozos [--paginas 1500]]

Cada caso es un PDF, una vista y sus páginas; de cada página salen el número de entradas y la huella de cada tabla de la
`Scene`, con sus avisos, o el texto del error. Los dos se ejecutan dos veces, como siempre y con `TESEO_THREADS=1`, y se
comparan una a una: con más de un hilo un contenido grande va a trozos y sus tablas llevan otros números, los mismos con
cualquier número de hilos. Las páginas en que las dos de Rust difieren se nombran aparte. Solo donde Rust descomprime
mientras interpreta (8 MB o más de contenido comprimido), que aquí no está, se compara el dibujo (modo `e`).

`--danado N` hace solo N páginas con `ExtGState`, máscaras, recursos, arrays e imágenes dañadas, y dice cuántas tienen
cada daño.

`--trozos` hace solo la otra prueba: contenidos generados que se cortan en trozos de unos pocos bytes, con 1, 2 y 8 hilos
en los dos lados. Compara todas las tablas y además cuántos trozos valieron a la primera y cuántos se rehicieron.

Los casos de la prueba normal: los PDF dados, contenidos generados que tocan cada operador,
cada error y cada tope, sus mutaciones, y PDF de verdad con el contenido mutado. Sin `--todo` se toma una muestra de las
páginas de `reales` y tarda cerca de un minuto. `diccionario_ancho.pdf` solo entra con `--lentos`: a Rust le cuesta
minutos.
"""
import argparse, collections, concurrent.futures as cf, os, random, re, select, shutil, subprocess, sys, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="*")
p.add_argument("--todo", action="store_true"); p.add_argument("--jobs", type=int, default=2)
p.add_argument("--semilla", type=int, default=1); p.add_argument("--reales", type=int, default=60)
p.add_argument("--detalle", type=int, default=5); p.add_argument("--generados", type=int, default=24)
p.add_argument("--guardar"); p.add_argument("--resumen", action="store_true"); p.add_argument("--sin-pdf", action="store_true")
p.add_argument("--lentos", action="store_true"); p.add_argument("--trozos", action="store_true"); p.add_argument("--paginas", type=int, default=1500)
p.add_argument("--danado", type=int, default=0, help="solo páginas con estados, máscaras e imágenes dañadas: cuántas")
a = p.parse_args()
t0 = time.time()
SLOW = {"diccionario_ancho.pdf"}
QUIET = 90 if not a.todo else 240      # segundos sin salida antes de dar una página por colgada
END = 1 << 30

# ---------------------------------------------------------------- PDF generados

class Pdf:
    """Objetos 1 (catálogo) y 2 (páginas) fijos; los demás se van añadiendo."""
    def __init__(self):
        self.objects = [None, None]
        self.pages, self.catalog = [], b""
    def add(self, body):
        self.objects.append(body if isinstance(body, bytes) else body.encode("latin-1"))
        return "%d 0 R" % len(self.objects)
    def reserve(self):
        self.add(b"null")
        return len(self.objects)
    def put(self, num, body):
        self.objects[num - 1] = body if isinstance(body, bytes) else body.encode("latin-1")
    def body(self, dictionary, data, pack=False):
        data = data if isinstance(data, bytes) else data.encode("latin-1")
        if pack:
            data = zlib.compress(data); dictionary += " /Filter /FlateDecode"
        return ("<< %s /Length %d >>\nstream\n" % (dictionary, len(data))).encode("latin-1") + data + b"\nendstream"
    def stream(self, dictionary, data, pack=False):
        return self.add(self.body(dictionary, data, pack))
    def page(self, content, resources, extra="", box="[0 0 200 200]"):
        parts = content if isinstance(content, list) else [content]
        refs = " ".join(self.stream("", part) for part in parts)
        self.pages.append(self.add("<< /Type /Page /Parent 2 0 R /MediaBox %s /Resources %s /Contents [%s] %s >>" % (box, resources, refs, extra)))
    def build(self):
        self.objects[0] = b"<< /Type /Catalog /Pages 2 0 R " + self.catalog + b" >>"
        self.objects[1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(self.pages), len(self.pages))).encode()
        out = bytearray(b"%PDF-1.7\n")
        offsets = []
        for i, body in enumerate(self.objects):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
        for at in offsets:
            out += b"%010d 00000 n \n" % at
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets) + 1, xref)
        return bytes(out)

FN2 = "<< /FunctionType 2 /Domain [0 1] /C0 [1 0 0] /C1 [0 0.5 1] /N 1 >>"
FN1 = "<< /FunctionType 2 /Domain [0 1] /C0 [1] /C1 [0] /N 2 >>"

class Kit:
    """Los recursos que comparten las páginas de un PDF generado. `names` da, por clase, los nombres buenos y los raros."""
    def __init__(self, r):
        self.r, pdf = r, Pdf()
        self.pdf = pdf
        hidden = pdf.add("<< /Type /OCG /Name (oculta) >>")
        shown = pdf.add("<< /Type /OCG /Name (vista) >>")
        member = pdf.add("<< /Type /OCMD /OCGs [%s %s] /P /AllOn >>" % (hidden, shown))
        pdf.catalog = ("/OCProperties << /OCGs [%s %s] /D << /OFF [%s] >> >>" % (hidden, shown, hidden)).encode()
        self.hidden = hidden
        # Colores
        icc = pdf.stream("/N 3 /Alternate /DeviceRGB", b"no es un perfil")
        spaces = {"Sep": "[/Separation /Tinta /DeviceCMYK << /FunctionType 2 /Domain [0 1] /C0 [0 0 0 0] /C1 [0 1 0.3 0.1] /N 1 >>]",
                  "SepNone": "[/Separation /None /DeviceRGB %s]" % FN2, "SepAll": "[/Separation /All /DeviceGray %s]" % FN1,
                  "DevN": "[/DeviceN [/A /B] /DeviceRGB %s]" % pdf.stream("/FunctionType 4 /Domain [0 1 0 1] /Range [0 1 0 1 0 1]", "{ dup }"),
                  "Icc": "[/ICCBased %s]" % icc, "Cal": "[/CalRGB << /WhitePoint [0.95 1 1.09] /Gamma [2.2 2.2 2.2] >>]",
                  "CalG": "[/CalGray << /WhitePoint [0.95 1 1.09] >>]", "Lab": "[/Lab << /WhitePoint [0.95 1 1.09] /Range [-50 50 -60 60] >>]",
                  "Idx": "[/Indexed /DeviceRGB 3 <ff000000ff000000ff808080>]", "Pat": "/Pattern", "PatA": "[/Pattern]",
                  "PatRGB": "[/Pattern /DeviceRGB]", "PatSep": "[/Pattern [/Separation /T /DeviceRGB %s]]" % FN2, "PatG": "[/Pattern /DeviceGray]",
                  "Gray": "/DeviceGray", "SpaceBad": "[/Nada 3]", "SpaceNum": "7", "SpaceEmpty": "[]", "SpaceLost": "999 0 R"}
        icc4 = pdf.stream("/N 4", b"no es un perfil")
        cmyk_table = "".join("%02x" % v for v in r.randbytes(16))
        devk = pdf.stream("/FunctionType 4 /Domain [0 1 0 1] /Range [0 1 0 1 0 1 0 1]", "{ 2 copy }")
        spaces.update({"CMYK": "/DeviceCMYK", "Icc4": "[/ICCBased %s]" % icc4, "IdxC": "[/Indexed /DeviceCMYK 3 <%s>]" % cmyk_table,
                       "CalM": "[/CalRGB << /WhitePoint [0.95 1 1.09] /Gamma [1.8 2 %s] /Matrix [0.41 0.21 0.02 0.36 0.72 0.12 0.18 0.07 0.95] >>]" % r.choice(["1", "2.4", "-1"]),
                       "CalG2": "[/CalGray << /WhitePoint %s /Gamma %s >>]" % (r.choice(["[0.95 1 1.09]", "[1 1 1]", "[0 1 1]"]), r.choice(["1.8", "1", "0"])),
                       "DevK": "[/DeviceN [/C /M] /DeviceCMYK %s]" % devk, "PatK": "[/Pattern /DeviceCMYK]",
                       "IccAlt": "[/ICCBased %s]" % pdf.stream("/N 4 /Alternate /DeviceRGB", b"x")})
        if r.random() < .3: spaces["DefaultRGB"] = "[/ICCBased %s]" % icc
        # Fuentes
        square = "%d 0 obj"
        proc = lambda s: pdf.stream("", s)
        glyphs = "/a %s /b %s /c %s /d %s /e %s /g 7 /h %s" % (
            proc("600 0 0 0 500 700 d1 0 0 500 700 re f"), proc("700 0 d0 1 0 0 rg 0 0 300 300 re f 0 0 1 RG 20 w 10 10 200 200 re S"),
            proc("500 0 0 0 500 500 d1 q 500 0 0 500 0 0 cm BI /W 8 /H 8 /IM true /BPC 1 ID \xaa\x55\xaa\x55\xaa\x55\xaa\x55 EI Q"),
            proc("400 0 0 0 1 1 d1"), proc("300 0 0 0 9 9 d1 BT /T1 200 Tf (A) Tj ET"), proc("1 0 0 rg f"))
        t3 = "<< /Type /Font /Subtype /Type3 /FontBBox [0 0 1000 1000] /FontMatrix [0.001 0 0 0.001 0 0] /CharProcs << %s >> /Encoding << /Differences [97 /a /b /c /d /e /falta /g /h] >> /FirstChar 97 /LastChar 104 /Widths [600 700 500 400 300 200 100 90] /Resources << /Font << /T1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>" % glyphs
        base = "<< /Type /Font /Subtype /Type1 /BaseFont /%s %s >>"
        fonts = {"T1": pdf.add(base % ("Helvetica", "")), "T2": pdf.add(base % ("Times-Roman", "/Encoding /WinAnsiEncoding /FirstChar 65 /LastChar 70 /Widths [500 0 1000 -20 333.3 722]")),
                 "T3": pdf.add(base % ("Symbol", "")), "T4": pdf.add(base % ("ZapfDingbats", "")), "T5": pdf.add(t3), "T6": base % ("Courier-Bold", ""),
                 "T7": pdf.add(base % ("Arial,Bold", "/Encoding << /BaseEncoding /MacRomanEncoding /Differences [65 /Aacute /eacute 70 /nada /space] >>")),
                 "T8": pdf.add("<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Desconocida /FirstChar 32 /LastChar 34 /Widths [250 (x) 300] >>"),
                 "T9": pdf.add("<< /Type /Font /Subtype /Type0 /BaseFont /Rara /Encoding /Identity-H /DescendantFonts [<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Rara /DW 500 /W [1 [300 400] 5 9 700] /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>] >>"),
                 "TA": pdf.add(t3.replace("0.001 0 0 0.001 0 0", "0.002 0 0.0005 -0.001 0.1 0.2")), "FontBad": "7", "FontLost": "999 0 R",
                 "FontNoSub": "<< /BaseFont /Helvetica >>", "FontSub": "<< /Subtype (x) /BaseFont /Helvetica >>", "FontBase": "<< /Subtype /Type1 /BaseFont 3 >>",
                 "FontW": "<< /Subtype /Type1 /BaseFont /Helvetica /FirstChar 65 /Widths 9 >>"}
        # Sombreados
        mesh = b"".join(bytes([x * 60, y * 60]) + r.randbytes(3) for y in range(4) for x in range(4))
        shadings = {"S1": "<< /ShadingType 1 /ColorSpace /DeviceRGB /Domain [0 1 0 1] /Matrix [100 0 0 100 20 20] /Function %s >>" % pdf.stream("/FunctionType 4 /Domain [0 1 0 1] /Range [0 1 0 1 0 1]", "{ 2 copy mul }"),
                    "S2": pdf.add("<< /ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 200 50] /Function %s /Extend [true false] /Background [0.2 0.4 0.6] >>" % FN2),
                    "S3": pdf.add("<< /ShadingType 3 /ColorSpace /DeviceGray /Coords [50 50 0 60 70 80] /Function %s /Extend [true true] /BBox [10 10 90 120] >>" % FN1),
                    "S5": pdf.stream("/ShadingType 5 /ColorSpace /DeviceRGB /BitsPerCoordinate 8 /BitsPerComponent 8 /VerticesPerRow 4 /Decode [0 200 0 200 0 1 0 1 0 1]", mesh),
                    "ShadeBad": "<< /ShadingType 9 /ColorSpace /DeviceRGB >>", "ShadeNum": "5", "ShadeLost": "999 0 R"}
        fn = lambda c0, c1: "<< /FunctionType 2 /Domain [0 1] /C0 [%s] /C1 [%s] /N 1 >>" % (c0, c1)
        quad = lambda n: " ".join(self.r.choice(["0", "1", "0.5", "%.3f" % self.r.random()]) for _ in range(n))
        mesh_head = "/BitsPerCoordinate 8 /BitsPerComponent 8 "
        points = [(10, 10), (190, 20), (30, 180), (170, 190)]
        cmesh = b"".join(bytes(xy) + r.randbytes(4) for xy in points)
        fmesh = b"".join(bytes([0]) + bytes(xy) + r.randbytes(1) for xy in points[:3]) + bytes([2]) + bytes(points[3]) + r.randbytes(1)
        smesh = b"".join(bytes(xy) + r.randbytes(1) for xy in points)
        shadings.update({
            "K2": pdf.add("<< /ShadingType 2 /ColorSpace /DeviceCMYK /Coords [0 0 200 50] /Function %s /Extend [true true] /Background [%s] >>" % (fn(quad(4), quad(4)), quad(4))),
            "K1": "<< /ShadingType 1 /ColorSpace /DeviceCMYK /Domain [0 1 0 1] /Matrix [100 0 0 100 20 20] /Function %s >>" % pdf.stream("/FunctionType 4 /Domain [0 1 0 1] /Range [0 1 0 1 0 1 0 1]", "{ 2 copy }"),
            "K3": "<< /ShadingType 3 /ColorSpace %s /Coords [50 50 0 60 70 80] /Function %s >>" % (spaces["Lab"], fn("0 -40 50", "100 40 -50")),
            "Cal2": "<< /ShadingType 2 /ColorSpace %s /Coords [0 0 200 0] /Function %s >>" % (spaces["CalM"], fn(quad(3), quad(3))),
            "Sep2": "<< /ShadingType 2 /ColorSpace %s /Coords [0 0 0 200] /Function %s /Extend [true true] >>" % (spaces["Sep"], fn("0", "1")),
            "K5": pdf.stream("/ShadingType 5 /ColorSpace /DeviceCMYK /VerticesPerRow 2 /Decode [0 200 0 200 0 1 0 1 0 1 0 1] " + mesh_head, cmesh),
            "K4": pdf.stream("/ShadingType 4 /ColorSpace /DeviceCMYK /BitsPerFlag 8 /Decode [0 200 0 200 0 1 0 1 0 1 0 1] " + mesh_head,
                             b"".join(bytes([0]) + bytes(xy) + r.randbytes(4) for xy in points[:3])),
            "I4m": pdf.stream("/ShadingType 4 /ColorSpace %s /BitsPerFlag 8 /Decode [0 200 0 200 0 255] " % spaces["Idx"] + mesh_head, fmesh),
            "Sep5": pdf.stream("/ShadingType 5 /ColorSpace %s /VerticesPerRow 2 /Decode [0 200 0 200 0 1] " % spaces["Sep"] + mesh_head, smesh),
            "ShadeBad5": pdf.stream("/ShadingType 5 /ColorSpace [/DeviceN [/a /b /c /d /e] /DeviceGray %s] /VerticesPerRow 2 /Decode [0 200 0 200 0 1 0 1 0 1 0 1 0 1] " % pdf.stream("/FunctionType 4 /Domain [0 1 0 1 0 1 0 1 0 1] /Range [0 1]", "{ pop pop pop pop }") + mesh_head, cmesh)})
        # Formularios, primero reservados: se nombran unos a otros.
        numbers = {k: pdf.reserve() for k in ("X1", "X2", "X3", "X4", "X5", "X6", "Loop", "Loop2", "Soft1", "Soft2", "SoftK", "FormFlat", "Own")}
        ref = {k: "%d 0 R" % v for k, v in numbers.items()}
        forms = dict(ref)
        # Imágenes
        head = "/Type /XObject /Subtype /Image /Width %d /Height %d /BitsPerComponent %d"
        alpha = pdf.stream(head % (6, 5, 8) + " /ColorSpace /DeviceGray", r.randbytes(30))
        big = bytes((x * y) & 255 for y in range(300) for x in range(400))
        images = {"I1": pdf.stream(head % (3, 2, 8) + " /ColorSpace /DeviceRGB", r.randbytes(18)), "I2": pdf.stream(head % (5, 4, 8) + " /ColorSpace /DeviceRGB", r.randbytes(60), True),
                  "I3": pdf.stream(head % (9, 5, 1) + " /ColorSpace /DeviceGray /Decode [1 0]", r.randbytes(10)), "I4": pdf.stream(head % (6, 5, 8) + " /ColorSpace /DeviceGray /Interpolate true /SMask " + alpha, r.randbytes(30)),
                  "I5": pdf.stream(head % (4, 4, 8) + " /ColorSpace /DeviceRGB /Mask [0 128 0 200 0 255]", r.randbytes(48)), "I6": pdf.stream(head % (400, 300, 8) + " /ColorSpace /DeviceGray", big, True),
                  "I7": pdf.stream(head % (4, 4, 8) + " /ColorSpace [/Indexed /DeviceRGB 2 <112233445566778899>]", bytes(i % 4 for i in range(16))),
                  "M1": pdf.stream(head % (16, 9, 1) + " /ImageMask true", r.randbytes(18)), "M2": pdf.stream(head % (400, 300, 1) + " /ImageMask true /Decode [1 0]", r.randbytes(15000), True),
                  "ImgOff": pdf.stream(head % (1, 1, 8) + " /ColorSpace /DeviceGray /OC " + hidden, b"a"),
                  "ImgCut": pdf.stream(head % (50, 50, 8) + " /ColorSpace /DeviceRGB", b"corta"), "ImgBits": pdf.stream(head % (2, 2, 5) + " /ColorSpace /DeviceGray", b"abcdef"),
                  "ImgNoSize": pdf.stream("/Subtype /Image /Width 0 /Height 3 /BitsPerComponent 8 /ColorSpace /DeviceGray", b"abc"), "ImgSpace": pdf.stream(head % (2, 2, 8) + " /ColorSpace /NoHay", b"abcd"),
                  "MaskBad": pdf.stream(head % (2, 2, 1) + " /ImageMask true /Decode [3 4]", b"ab"), "MaskCut": pdf.stream(head % (99, 99, 1) + " /ImageMask true", b"ab"),
                  "ImgBadDecode": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /Decode 7", b"abcd"), "ImgBadDecode2": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /Decode [(a) 1]", b"abcd"),
                  "ImgBadMask": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /Mask 7", b"abcd"), "ImgBadMask2": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /Mask %s" % pdf.stream(head % (2, 2, 8), b"abcd"), b"abcd"),
                  "ImgBadMask3": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /Mask [1 (a)]", b"abcd"), "ImgBadSoft": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /SMask << /A 1 >>", b"abcd"),
                  "ImgBadMatte": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /SMask %s" % pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /Matte [0]", b"abcd"), b"abcd"),
                  "ImgBadInterp": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceGray /Interpolate 7", b"abcd"), "ImgBadNoBpc": pdf.stream("/Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray", b"abcd"), "ImgBadIsMask": pdf.stream(head % (2, 2, 8) + " /ImageMask 7", b"abcd"),
                  "ImgBadHuge": pdf.stream(head % (70000, 70000, 8) + " /ColorSpace /DeviceRGB", b"abcd"), "MaskBadHuge": pdf.stream(head % (70000, 70000, 1) + " /ImageMask true", b"abcd"), "ImgBadNone": pdf.stream(head % (2, 2, 8) + " /ColorSpace " + spaces["SepNone"], b"abcd"),
                  "MaskBadBusy": pdf.stream(head % (4000, 4000, 1) + " /ImageMask true", b"\xaa" * 2_000_000, True), "ImgBadJpx": pdf.stream("/Subtype /Image /Width 2 /Height 2 /Filter /JPXDecode", b"no"), "ImgBadJpeg": pdf.stream(head % (2, 2, 8) + " /ColorSpace /DeviceRGB /Filter /DCTDecode", b"no"),
                  "IK": pdf.stream(head % (5, 4, 8) + " /ColorSpace /DeviceCMYK", r.randbytes(80)),
                  "IKm": pdf.stream(head % (6, 5, 8) + " /ColorSpace /DeviceCMYK /SMask " + alpha + " /Decode [1 0 1 0 1 0 1 0]", r.randbytes(120), True),
                  "IK4": pdf.stream(head % (5, 4, 4) + " /ColorSpace /DeviceCMYK", r.randbytes(40)), "IKi": pdf.stream(head % (4, 4, 8) + " /ColorSpace " + spaces["IdxC"], bytes(i % 4 for i in range(16))),
                  "PS": pdf.stream("/Subtype /PS", b"x"), "XNo": pdf.stream("", b"x"), "XNum": pdf.stream("/Subtype 7", b"x"), "XDict": pdf.add("<< /Subtype /Form >>"),
                  "XLost": "999 0 R", "XInt": "4", "FormOff": pdf.stream("/Subtype /Form /BBox [0 0 9 9] /OC " + hidden, "f junk")}
        # Estados
        soft = lambda kind, name, more="": "/SMask << /Type /Mask /S /%s /G %s %s >>" % (kind, ref[name], more)
        states = {"G1": "/LW 3 /LC 1 /LJ 2 /ML 4 /D [[3 2] 1]", "G2": "/ca 0.5 /CA 0.25 /BM /Multiply", "G3": "/BM [/Raro /Screen] /AIS false /SA true /OP true /op false /OPM 1",
                  "G4": soft("Luminosity", "Soft1", "/BC [0.3 0.3 0.3] /TR " + FN1), "G5": soft("Alpha", "Soft2"), "G6": "/SMask /None /ca 1 /CA 1 /BM /Normal", "G7": "/Font [%s 14]" % fonts["T1"],
                  "G8": soft("Luminosity", "Soft2", "/TR /Identity"), "G9": "/BM /Compatible /TR /Identity /HT /Default /FL 1 /RI /Perceptual", "GA": soft("Alpha", "Soft1", "/TR " + FN1) + " /ca 0.7",
                  "GBad1": "/AIS 3", "GBad2": "/BM 4", "GBad3": "/BM []", "GBad4": "/D [1]", "GBad5": "/D 5", "GBad6": "/D [2 0]", "GBad7": "/Font 3", "GBad8": "/Font [<< >> 4]", "GBad9": "/LW (x)",
                  "GBadA": "/SMask 3", "GBadB": "/SMask << /S /Luminosity >>", "GBadC": "/SMask << /S 3 /G %s >>" % ref["Soft1"], "GBadD": "/SMask << /S /Alpha /G 4 >>", "GBadE": "/AIS true /ca 0.5",
                  "GBadF": soft("Luminosity", "Soft1", "/BC 4"), "GBadG": soft("Luminosity", "Soft1", "/BC [%s]" % ("0 " * 40)), "GBadH": "/BM /Desconocido", "GBadI": "/LC 9", "GBadJ": "/ca (a)", "GBadK": soft("Rara", "Soft1"),
                  "GBadP": "/SMask << /S /Luminosity /G %s >>" % pdf.add("<< /A 1 >>"), "GBadQ": "/SMask << /S /Luminosity /G %s /BC [0] >>" % pdf.stream("/Subtype /Form /BBox [0 0 9 9]", "f"),
                  "GBadR": "/SMask << /S /Luminosity /G %s /BC [1] >>" % pdf.stream("/Subtype /Form /BBox [0 0 9 9] /Group << /S /Transparency /CS [/Separation /None /DeviceRGB %s] >>" % FN2, "f"), "GBadS": soft("Luminosity", "Soft1", "/TR 7"), "GBadT": soft("Alpha", "Loop"), "GBadU": soft("Alpha", "Own"),
                  "GBadL": "/LJ 1.5", "GBadM": "/ML /A", "GBadN": "/D [[1 (a)] 0]", "GBadO": "/ca -2 /CA 7"}
        states.update({"GK": soft("Luminosity", "SoftK"), "GK2": soft("Luminosity", "SoftK", "/BC [0 0 0 %s]" % r.choice("01")), "GK3": soft("Alpha", "SoftK"),
                       "GK4": soft("Luminosity", "Soft1", "/TR " + pdf.add("<< /FunctionType 2 /Domain [0 1] /C0 [0 1] /C1 [1 0] /N 1 >>"))})
        states = {k: "<< %s >>" % v for k, v in states.items()}
        states.update({"GLost": "999 0 R", "GNum": "5"})
        # Patrones
        cell = "/PatternType 1 /PaintType %d /TilingType 1 /BBox [0 0 %s] /XStep %s /YStep %s"
        patterns = {"P1": pdf.stream(cell % (1, "10 10", "10", "10") + " /Resources << >>", "1 0 0 rg 2 2 5 5 re f"), "P2": pdf.stream(cell % (2, "8 8", "9", "-7") + " /Matrix [2 0 0.5 1 3 4] /Resources << >>", "1 1 4 4 re f 0 0 m 8 8 l S"),
                    "P3": "<< /PatternType 2 /Shading %s >>" % shadings["S2"], "P4": pdf.add("<< /PatternType 2 /Matrix [0.5 0 0 0.5 10 20] /Shading %s /ExtGState << /ca 0.5 /BM /Darken >> >>" % shadings["S3"]),
                    "P5": "<< /PatternType 2 /Shading %s /ExtGState << %s >> >>" % (shadings["S5"], soft("Alpha", "Soft2")), "P6": pdf.stream(cell % (1, "20 20", "20", "20") + " /Resources << /Pattern << /P1 << /PatternType 2 /Shading %s >> >> >>" % shadings["S2"], "/Pattern cs /P1 scn 0 0 15 15 re f"),
                    "PatBad1": pdf.stream(cell % (3, "9 9", "9", "9"), "f"), "PatBad2": pdf.stream(cell % (1, "9 9", "0", "9"), "f"), "PatBad3": "<< /PatternType 1 >>", "PatBad4": "<< /PatternType 7 >>", "PatBad5": "<< /PatternType 2 >>",
                    "PatBad6": "9", "PatLost": "999 0 R", "PatBad7": pdf.stream(cell % (1, "9 (x)", "9", "9"), "f"), "PatBad8": pdf.stream(cell % (1, "9 9", "9", "9"), "junk"), "PatBad9": "<< /PatternType 2 /Shading %s /ExtGState << /AIS true >> >>" % shadings["S2"],
                    "PatBadA": pdf.add("<< /PatternType 1 /PaintType 1 /BBox [0 0 9 9] /XStep 9 /YStep 9 >>"), "PatBadB": "<< /PatternType 1 /PaintType 1 >>",
                    "PatBadC": "<< /PatternType 2 /Shading %s /Matrix [1 2 3] >>" % shadings["S2"], "PatBadD": pdf.add("<< /PatternType 2 /Shading %s /Matrix [1 2 3 4 5 1%s.] >>" % (shadings["S2"], "0" * 400)), "PatNoRes": pdf.stream(cell % (1, "10 10", "10", "10"), "0 1 0 rg 1 1 3 3 re f"), "PatNoStep": pdf.stream("/PatternType 1 /PaintType 1 /BBox [0 0 5 5]", "f")}
        patterns.update({"PK": "<< /PatternType 2 /Shading %s >>" % shadings["K2"], "PK5": "<< /PatternType 2 /Matrix [0.5 0 0 0.5 3 4] /Shading %s >>" % shadings["K5"],
                         "PKs": pdf.add("<< /PatternType 2 /Shading %s /ExtGState << /ca 0.5 /CA 0.7 /BM /Screen >> >>" % shadings["K2"]),
                         "PKc": pdf.stream(cell % (2, "10 10", "10", "10") + " /Resources << >>", "2 2 6 6 re f"),
                         "PKm": "<< /PatternType 2 /Shading %s /ExtGState << %s >> >>" % (shadings["K2"], soft("Luminosity", "SoftK"))})
        self.names = {"ColorSpace": list(spaces), "Font": list(fonts), "Shading": list(shadings), "ExtGState": list(states), "Pattern": list(patterns), "XObject": list(forms) + list(images), "Properties": ["Off", "On", "Mix", "PropLost"]}
        listed = {"ColorSpace": spaces, "Font": fonts, "Shading": shadings, "ExtGState": states, "Pattern": patterns, "XObject": {**forms, **images}, "Properties": {"Off": hidden, "On": shown, "Mix": member, "PropLost": "999 0 R"}}
        self.resources = pdf.add("<< %s >>" % " ".join("/%s << %s >>" % (k, " ".join("/%s %s" % kv for kv in v.items())) for k, v in listed.items()))
        own = pdf.add("<< /ExtGState << /G1 << /LW 9 >> /G2 << /ca 0.1 >> >> /Font << /T1 %s >> /ColorSpace << /Sep [/Separation /Z /DeviceGray %s] >> /XObject << /X1 %s >> /Pattern << /P1 %s >> >>" % (fonts["T2"], FN1, ref["X2"], patterns["P2"]))
        def form(name, more, content):
            pdf.put(numbers[name], pdf.body("/Type /XObject /Subtype /Form " + more, content))
        whole = " /Resources " + self.resources
        form("X1", "/BBox [0 0 100 100] /Matrix [0.5 0 0 0.5 10 10]" + whole, self.content(6, deep=1))
        form("X2", "/BBox [0 0 80 80] /Group << /S /Transparency /I true /K false >>" + whole, "0 0 50 50 re f " + self.content(4, deep=1))
        form("X3", "/BBox [10 10 80 60] /Group << /S /Transparency /K true /CS /DeviceRGB >>", "/X2 Do 5 5 20 20 re S")
        form("X4", "/BBox [0 0 50 50] /Matrix [1 0 0 0 0 0]", "0 0 5 5 re f")
        form("X5", "/BBox [90 70 10 10] /Resources " + own, "/G1 gs /X1 Do /Sep cs 0.5 scn 1 1 30 30 re B BT /T1 9 Tf (ABC) Tj ET /Pattern cs /P1 scn 5 5 9 9 re f")
        form("X6", "", self.content(5, deep=1))
        form("Loop", "/BBox [0 0 9 9]" + whole, "/Loop2 Do"); form("Loop2", "/BBox [0 0 9 9]" + whole, "0 0 1 1 re f /Loop Do")
        form("Soft1", "/BBox [0 0 200 200] /Group << /S /Transparency /CS /DeviceRGB >>" + whole, "0.5 g 0 0 100 100 re f")
        form("Soft2", "/BBox [0 0 150 150] /Matrix [1 0 0.2 1 5 0] /Group << /S /Transparency /CS /DeviceGray /I true >>" + whole, "0.8 g 20 20 60 60 re f " + self.content(2, deep=2))
        form("SoftK", "/BBox [0 0 200 200] /Group << /S /Transparency /CS /DeviceCMYK >>" + whole,
             "0 0 0 1 k 0 0 50 50 re f q 40 0 0 40 50 50 cm /IK Do /IKm Do Q /K2 sh /S2 sh /CMYK cs 0.2 0.4 0.6 0.8 scn 60 0 20 20 re f /Pattern cs /PK scn 90 0 20 20 re f /IdxC cs 2 scn 120 0 20 20 re f /Sep cs 0.7 scn 150 0 20 20 re f BI /W 2 /H 1 /BPC 8 /CS /CMYK /F /AHx ID 000000ff00ff0000> EI")
        form("FormFlat", "/BBox [0 0 0 0]", "0 0 5 5 re f"); form("Own", "/BBox [0 0 99 99] /Resources 7", "f")
        self.annots = self.appearances()
    def appearances(self):
        r, pdf, out = self.r, self.pdf, []
        for i in range(8):
            matrix = r.choice(["", "/Matrix [0 1 -1 0 30 0]", "/Matrix [2 0 0 2 1 1]", "/Matrix [0 0 0 0 0 0]", "/Matrix [1 2]"])
            look = pdf.stream("/Type /XObject /Subtype /Form /BBox %s %s /Resources %s %s" % (r.choice(["[0 0 40 20]"] * 5 + ["[0 0 0 0]", "[1 2]"]), matrix, self.resources, r.choice(["", "", "/Group << /S /Transparency >>", "/OC " + self.hidden])), self.content(r.randint(1, 5), deep=2))
            normal = r.choice([look] * 4 + ["<< /On %s /Off %s >>" % (look, look), "null", "7"])
            out.append(pdf.add("<< /Type /Annot /Subtype %s /Rect %s /AP << /N %s >> %s >>" % (
                r.choice(["/Square", "/Widget", "/Text", "/Popup", "/Link", "/FreeText", "/Rara", "3"]), r.choice(["[10 10 60 50]", "[90 80 20 10]", "[5 5 5 5]", "[1 2 3]", "[0 0 100.5 33.3]"]), normal,
                " ".join(r.sample(["/AS /On", "/AS /Nada", "/F 4", "/F 2", "/F 16", "/F 33", "/F 1", "/BM /Multiply", "/BM /Raro", "/OC " + self.hidden, "/CA 0.5", "/ca 0.3"], r.randint(0, 2))))))
        return out
    # Contenidos
    def num(self, big=True):
        r = self.r; k = r.random()
        if k < .5: return str(r.randint(0, 120))
        if k < .85: return "%.*f" % (r.randint(1, 5), r.uniform(-50, 150))
        if k < .97 or not big: return r.choice(["0", "1", "-1", ".5", "-.25", "+3", "1.", "0.0001", "-0", "--5", "4-2"])
        return r.choice(["1e5", "99999999999", "-32769", "2147483648", "1" + "0" * 40, "0." + "0" * 30 + "1", "340282350000000000000000000000000000000000"])
    def nums(self, n, big=True): return " ".join(self.num(big) for _ in range(n))
    def unit(self): return self.r.choice(["0", "1", "0.5", "0.25", ".333", "1.5", "-1", "%.4f" % self.r.random()])
    def name(self, kind, good=.93):
        r = self.r; bad = re.compile("Bad|Lost|Num|Loop|Cut|Bits|NoS|Space[ELNB]|FontS|FontB|FontW|XNo|XDict|XInt|Own")
        pool = [n for n in self.names[kind] if not bad.search(n)]
        if r.random() > good: return "/" + r.choice(self.names[kind] + ["NoHay", "G#31", "G#3", "T#zz", ""])
        n = r.choice(pool)
        return "/" + (n if r.random() < .97 else "#%02x%s" % (ord(n[0]), n[1:]))
    def string(self):
        r = self.r; k = r.random()
        if k < .6: return "(" + "".join(r.choice("abcdefAB C ") for _ in range(r.randint(0, 9))) + ")"
        if k < .8: return "<" + "".join(r.choice("0123456789abcdefABCDEF ") for _ in range(r.randint(0, 12))) + ">"
        return "(" + r.choice(["a\\(b\\)", "\\101\\7", "a(b)c", "\\\n x", "\\r\\n", "\x80\xe9\xff", "ab" * 40]) + ")"
    def inline(self):
        r = self.r
        w, h = r.randint(1, 9), r.randint(1, 9)
        k = r.random()
        if k < .45: return "BI /W %d /H %d /IM true %s ID %s EI" % (w, h, r.choice(["", "/D [1 0]", "/BPC 1", "/D [0 1]", "/I true"]), r.randbytes((w + 7) // 8 * h).decode("latin-1"))
        if k < .85:
            cs, n = r.choice([("/G", 1), ("/RGB", 3), ("/CMYK", 4), ("/DeviceRGB", 3), ("/Sep", 1), ("/DevN", 2), ("/Icc", 3), ("[/I /RGB 1 <000000ffffff>]", 1), ("/Idx", 1), ("/Lab", 3)])
            data = r.randbytes(w * h * n)
            f = r.random()
            if f < .3: return "BI /W %d /H %d /BPC 8 /CS %s /F /Fl ID %s EI" % (w, h, cs, zlib.compress(data).decode("latin-1"))
            if f < .5: return "BI /W %d /H %d /BPC 8 /CS %s /F /AHx ID %s> EI" % (w, h, cs, data.hex())
            return "BI /W %d /H %d /BPC 8 /CS %s ID %s\nEI" % (w, h, cs, data.decode("latin-1"))
        return r.choice(["BI ID EI", "BI /W 2 /H 2 ID ab EI", "BI /W 2 /H 2 /BPC 8 /CS /G ID a", "BI /W 2 EI", "BI 3 4 ID x EI", "BI /W 1 /H 1 /BPC 8 /CS /NoHay ID a EI", "BI /W 0 /H 1 /IM true ID EI",
                         "BI /W 2 /H 2 /BPC 8 /CS /G /F /Nada ID abcd EI", "BI /W 2 /H 2 /BPC 8 /CS /G /L 4 ID abcd EI", "BI /W 9 /H 9 /IM true ID a EI", "BI /W 1 /H 1 /BPC 8 /CS /G /F [/AHx /Fl] ID zz> EI"])
    def path(self):
        r = self.r; out = []
        for _ in range(r.randint(1, 3)):
            if r.random() < .5: out.append("%s re" % self.nums(4))
            else:
                out.append("%s m" % self.nums(2))
                for _ in range(r.randint(0, 4)):
                    op, n = r.choice([("l", 2), ("c", 6), ("v", 4), ("y", 4), ("h", 0)]); out.append("%s %s" % (self.nums(n), op))
        if r.random() < .2: out.append(r.choice(["W", "W*"]))
        return " ".join(out) + " " + r.choice(["f", "F", "f*", "B", "B*", "b", "b*", "S", "s", "n", "f", "S"])
    def color(self):
        r = self.r; k = r.random()
        if k < .3: return "%s g" % self.unit() if r.random() < .5 else "%s G" % self.unit()
        if k < .55: return " ".join(self.unit() for _ in range(3)) + r.choice([" rg", " RG"])
        if k < .65: return " ".join(self.unit() for _ in range(4)) + r.choice([" k", " K"])
        cs, op = r.choice([("cs", r.choice(["sc", "scn"])), ("CS", r.choice(["SC", "SCN"]))])
        n, name = r.choice([(1, "/Sep"), (2, "/DevN"), (3, "/Icc"), (3, "/Lab"), (1, "/Idx"), (3, "/Cal"), (1, "/SepNone"), (3, "/DeviceRGB"), (4, "/DeviceCMYK"), (1, "/DeviceGray"), (1, "/CalG"), (0, "/Pattern"), (0, "/PatA"), (3, "/PatRGB"), (1, "/PatSep"), (0, "/Pattern"), (0, "/Pattern"), (4, "/CMYK"), (4, "/Icc4"), (1, "/IdxC"), (3, "/CalM"), (1, "/CalG2"), (2, "/DevK"), (4, "/PatK")])
        if r.random() < .05: n += r.choice([1, -1, 3])
        if name.startswith("/Pat"):
            pattern = r.choice(["/P2"]) if n > 0 and r.random() < .7 else self.name("Pattern")
            return "%s %s %s %s %s" % (name, cs, " ".join(self.unit() for _ in range(max(n, 0))), pattern, op[:2].replace("sc", "scn").replace("SC", "SCN"))
        return "%s %s %s" % (name if r.random() < .97 else self.name("ColorSpace"), cs, (" ".join(self.unit() for _ in range(max(n, 0))) + " " + op) if r.random() < .8 else "")
    def text(self):
        r = self.r; out = ["BT"] if r.random() < .98 else []
        if r.random() < .93: out.append("%s %s Tf" % (self.name("Font"), r.choice(["12", "9.5", "-4", "0", "40", "1"])))
        for _ in range(r.randint(1, 6)):
            out.append(r.choice([
                lambda: "%s Tj" % self.string(), lambda: "%s Tj" % self.string(), lambda: "[%s] TJ" % " ".join(r.choice([self.string(), self.num()]) for _ in range(r.randint(0, 6))),
                lambda: "%s Td" % self.nums(2), lambda: "%s TD" % self.nums(2), lambda: "%s Tm" % r.choice(["1 0 0 1 20 30", self.nums(6)]), lambda: "T*", lambda: "%s '" % self.string(),
                lambda: "%s %s \"" % (self.nums(2), self.string()), lambda: "%s Tc" % self.num(), lambda: "%s Tw" % self.num(), lambda: "%s Tz" % r.choice(["100", "50", "0", "-80", self.num()]),
                lambda: "%s TL" % self.num(), lambda: "%s Ts" % self.num(), lambda: "%s Tr" % r.choice("0011223344556677"), lambda: self.color(), lambda: "%s Tf 10 TL" % (self.name("Font") + " 7")])())
        out.append("ET" if r.random() < .98 else "")
        return " ".join(out)
    def step(self, deep):
        r = self.r; k = r.random()
        if k < .27: return self.path()
        if k < .42: return self.color()
        if k < .58: return self.text()
        if k < .64: return self.name("ExtGState") + " gs"
        if k < .70: return self.name("XObject", .97) + " Do" if deep < 1 else self.r.choice(["/I1", "/M1", "/I3"]) + " Do"
        if k < .74: return self.name("Shading") + " sh"
        if k < .78: return self.inline()
        if k < .84: return r.choice(["%s cm" % self.nums(6), "%s 0 0 %s %s cm" % (self.num(), self.num(), self.nums(2)), "1 0 0 1 5 5 cm"])
        if k < .92: return r.choice(["%s w" % self.num(), "%s J" % r.choice("0123"), "%s j" % r.choice("0123"), "%s M" % self.num(), "[%s] %s d" % (r.choice(["", "3", "3 2", "0 0", "-1 2", "1 2 3.5"]), self.num()), "50 i", "/Perceptual ri"])
        return r.choice(["/OC %s BDC %s EMC" % (self.name("Properties"), self.path()), "/Span << /A [1 << /B (x) >>] >> BDC %s EMC" % self.text(), "/A BMC EMC", "/A MP", "/A << /C 1 >> DP", "BX %s junk EX" % self.num(), "EMC", "% nota\n", "/OC /Off BDC /I1 Do /X1 Do %s EMC" % self.inline()])
    def content(self, n, deep=0):
        out, depth = [], 0
        for _ in range(n):
            if self.r.random() < .2: out.append("q"); depth += 1
            out.append(self.step(deep))
            if depth and self.r.random() < .3: out.append("Q"); depth -= 1
        return self.r.choice(["\n", " ", "\r\n"]).join(out + ["Q"] * depth)
    def broken(self, text):
        """Cambia, quita, repite o corta piezas de un contenido."""
        r = self.r; words = text.split(" ")
        for _ in range(r.randint(1, 3)):
            at, k = r.randrange(len(words)), r.random()
            if k < .25: del words[at]
            elif k < .5: words[at:at] = [r.choice(["q", "Q", "BT", "ET", "junk", "[", "]", "<<", ">>", "(", "<", "/", "true", "null", "f", "W", "n", "Tj", "'", "BI", "EI", "%", "{", ")", "0.0.1", "1 2 3 4 5 6 7", "re", "Do", "scn", "gs"])]
            elif k < .7: words[at] = "".join(chr(r.getrandbits(8)) for _ in range(3))
            elif k < .85: words = words[:at + 1]
            else: words[at:at] = words[max(at - 3, 0):at]
            if not words: words = ["f"]
        return " ".join(words)

OPERANDS = ["", "1", "/A", "(a)", "[1]", "<< /A 1 >>", "true", "null", "1 2", "1 2 3", "1 2 3 4", "1 2 3 4 5 6", "1 2 3 4 5 6 7", "/T1 5", "5 /T1", "[(a) /B] ", "[[1]] 0", "[1 (a)] 0", "/OC /Off", "/OC 3", "1 2 (a)", "1.5", "-1", "99", "/Pattern", "/P1", "1 /P2", "(a) (b)", "1 2 /X", "/Sep"]
OPERATORS = "b B b* B* BDC BI BMC BT BX c cm CS cs d d0 d1 Do DP EI EMC ET EX f F f* G g gs h i ID j J K k l m M MP n q Q re RG rg ri s S SC sc SCN scn sh T* Tc Td TD Tf Tj TJ TL Tm Tr Ts Tw Tz v w W W* y ' \"".split()

def directed(kit):
    """Cada operador con cada forma de operandos, con y sin punto actual, y cada recurso raro de cada clase."""
    pages = ["", " ", "%"]
    for op in OPERATORS:
        for operands in OPERANDS:
            pages.append("%s %s" % (operands, op))
        pages += ["5 5 m 1 2 3 4 5 6 %s 0 0 9 9 re f" % op, "q %s Q" % op, "BX zz %s EX 1 2 m" % op, "/OC /Off BDC 1 2 3 4 5 6 %s EMC" % op]
    for kind, use in (("Font", "BT %s 9 Tf (h) Tj (abcABC f) Tj [(ab) -200 (e)] TJ (g) Tj (h) Tj ET"), ("XObject", "0.5 0 0 rg %s Do %s Do"), ("ExtGState", "%s gs 0 0 9 9 re B BT /T1 9 Tf (A) Tj ET"),
                      ("Pattern", "/Pattern cs %s scn 0 0 50 50 re f"), ("Pattern", "/Pattern CS %s SCN 0 0 50 50 re S"), ("Pattern", "/PatRGB cs 1 0 0.5 %s scn 0 0 50 50 re f 0 1 0 %s scn 0 0 50 50 re B"),
                      ("Pattern", "/Pattern cs %s scn BT /T1 9 Tf (A) Tj /T5 9 Tf (abc) Tj ET"), ("Pattern", "/Pattern CS %s SCN 4 w BT /T1 20 Tf 1 Tr 9 9 Td (Ab) Tj 2 Tr (c) Tj ET 9 9 m 80 9 l 0 w S"),
                      ("ExtGState", "%s gs 0 0 0 1 k 0 0 99 99 re f /K2 sh /IK Do q 30 0 0 30 0 0 cm /IKm Do Q /Pattern cs /PK scn 0 0 40 40 re f /S2 sh BT /T1 9 Tf (A) Tj ET"), ("Pattern", "/Pattern cs %s scn 50 0 0 50 0 0 cm /M1 Do BI /W 8 /H 1 /IM true ID \xa5 EI"),
                      ("Shading", "%s sh q 2 0 0 2 0 0 cm %s sh Q"), ("ColorSpace", "%s cs 0 0 9 9 re f 1 scn f 1 0 0 scn f %s CS 0 0 1 1 re S"), ("Properties", "/OC %s BDC 0 0 1 1 re f EMC 0 0 2 2 re f")):
        for name in kit.names[kind] + ["NoHay"]:
            pages.append(use.replace("%s", "/" + name))
    for mode in range(-1, 9):
        for font in ("T1", "T5", "T2", "T9"):
            pages.append("BT /%s 20 Tf %d Tr 10 10 Td (abAB) Tj ET 0 0 90 90 re f q BT /%s 5 Tf 7 Tr (a) Tj ET Q" % (font, mode, font))
    pages += ["/Pattern cs /P3 scn /M1 Do", "/Pattern cs /P1 scn /MaskBadBusy Do", "/Pattern cs /P1 scn /MaskBadHuge Do", "/Pattern cs /P1 scn /MaskCut Do", "BT /T5 9 Tf (g) Tj ET", "BT /T5 9 Tf (h) Tj ET", "/G4 gs /I4 Do /I5 Do 0 0 9 9 re B", "/G2 gs 0 0 9 9 re B*"]
    pages += ["q " * 400 + "0 0 1 1 re f " + "Q " * 500, "[" + "1 " * 5000 + "] 0 d 0 0 5 5 re S " + "q 0 0 5 5 re S " * 50, "0 0 m " + "1 1 l 2 3 l " * 3000 + "f",
              "[" * 200 + "]" * 200 + " 0 d", "<<" * 100 + ">>" * 100 + " f", "1 " * 70 + "f", "1 " * 64 + "re", "1 " * 65 + "re", "BX " * 50 + "a b c " + "EX " * 60 + "zz",
              "BT /T1 1 Tf " + "(abcdefghij) Tj " * 2000 + "ET", "BT /T5 1 Tf 7 Tr " + "(abc) Tj " * 300 + "ET 0 0 9 9 re f", "0 0 1 1 re W n " * 400 + "0 0 5 5 re f",
              "/M1 Do " * 40 + "1 0 0 rg " + "/M1 Do " * 40, "/I6 Do " * 3 + "0.01 0 0 0.01 0 0 cm /I6 Do /M2 Do", "300 0 0 300 -900 -900 cm /I6 Do /M2 Do /I2 Do", "80 0 0 80 0 0 cm /I6 Do /M2 Do /I4 Do /I5 Do"]
    return pages

def chain(n, group="", leaf="0 0 5 5 re f"):
    """Una página con `n` formularios, uno dentro de otro."""
    pdf = Pdf()
    base = len(pdf.objects)
    for i in range(n):
        below = "/Resources << /XObject << /F %d 0 R >> >>" % (base + i + 2) if i + 1 < n else ""
        pdf.stream("/Subtype /Form /BBox [0 0 100 100] /Matrix [1 0 0 1 0.5 0] %s %s" % (group, below), "/F Do" if i + 1 < n else leaf)
    pdf.page("/F Do", "<< /XObject << /F %d 0 R >> >>" % (base + 1))
    return pdf.build()

def special():
    """Páginas mal formadas: `/Contents`, `/Resources`, grupos y cajas."""
    pdf = Pdf()
    good = pdf.stream("", "0 0 9 9 re f")
    for contents in (good, "[%s %s]" % (good, good), "[]", "7", "[7]", "999 0 R", "[%s 999 0 R]" % good, pdf.add("<< >>"), pdf.add("[%s]" % good)):
        for resources in ("<< >>", "7", "999 0 R", "null"):
            pdf.pages.append(pdf.add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources %s /Contents %s >>" % (resources, contents)))
    for extra in ("/Group << /S /Transparency /I true /K true >>", "/Group << /S /Transparency /CS /DeviceCMYK >>", "/Group 5", "/Rotate 90", "/CropBox [10 10 50 60]", "/UserUnit 2", "/Annots 7", "/Annots [7 null << >>]"):
        pdf.page(["0 0 90 90 r", "e f q 1 0", "0 rg Q 5 5 5 5 re f"], "<< >>", extra)
        pdf.page("", "<< >>", extra)
    return pdf.build()

# Un trozo dañado, con lo que hace falta detrás de `q` y delante de `Q`. Por nombre, para contar cuántas páginas pasan por cada uno.
DAMAGE = {
    "cierre suelto": ["] ", ">> ", "1 0 0 ] rg "], "léxico": [") ", "<zz> Tj ", "<0", "{ ", "/A#z gs ", "1 2 (sin cerrar"], "array": ["[ (a) n ", "[ 1 (a) x ] TJ ", "[ 1 << /A ] 0 d ", "5 [ 1 ) ] "], "diccionario": ["<< /A ", "/OC << /A 1 BDC "],
    "operandos": ["re ", "1 2 w ", "(a) w ", "20 20 x 10 re ", "1 l ", "9 9 9 c ", "1 2 3 v ", "4 J ", "[(a)] 0 d ", "1 rg ", "/X k "],
    "imagen": ["q 50 0 0 90 0 0 cm /Img Do Q ", "/Img Do ", "/ImgDirect Do "], "XObject que falta": ["/Nada Do ", "/XNum Do ", "/XNoSub Do ", "5 Do ", "Do "],
    "formulario roto": ["/FormFlate Do ", "/FormFlate Do /FormFlate Do ", "0.5 0 0 0.5 9 9 cm /FormFlate Do "], "formulario sin caja": ["/FormNoBox Do ", "0 0 50 90 re W n /FormNoBox Do ", "/FormNoDef Do "],
    "formulario con daño": ["/Torn Do ", "/Torn Do 1 0 0 1 9 9 cm /Torn Do ", "/Nest Do "], "ciclo": ["/Loop Do ", "/Loop Do /Loop Do "],
    "sh": ["/Nada sh ", "0 0 50 90 re W n /Nada sh ", "/ShBad sh ", "/ShBad sh /ShBad sh ", "sh "], "BI": ["BI /W 1 /H 1 /CS /G /BPC 3 ID x EI ", "40 0 0 60 5 5 cm BI /W 1 /H 1 /CS /Nada /BPC 8 ID x EI "],
    "patrón de relleno": ["/Pattern cs /Nada scn 0 0 50 90 re f ", "/Pattern cs /PatBad scn 0 0 50 90 re f* ", "/Pattern cs /PatBad scn BT /F 30 Tf (Ab) Tj ET ", "/Pattern cs /PatLoop scn 5 5 60 60 re f ", "/Pattern cs /PatFlate scn 5 5 60 60 re f 9 9 9 9 re f "],
    "patrón de trazo": ["/Pattern CS /Nada SCN 8 w 5 5 40 60 re S ", "/Pattern CS /PatBad SCN 5 5 m 90 9 l s "], "patrón sin elegir": ["/Pattern cs 0 0 50 90 re f ", "/Pattern CS 9 w 0 0 50 90 re S "],
    "un lado de B": ["/Pattern CS /Nada SCN 0 0 50 90 re B ", "/Pattern cs /Nada scn 9 w 0 0 1 RG 5 5 50 50 re b* ", "/Pattern cs /Pattern CS 0 0 50 90 re B "],
    "B en grupo": ["/Half gs 9 w 5 5 50 50 re B ", "/Half gs /Pattern cs /Nada scn 5 5 50 50 re B ", "/Half gs 0 1 0 rg 5 5 50 50 re b* ", "/Half gs BT /F 40 Tf 2 Tr 5 5 Td (AB) Tj ET ", "/Mult gs 3 w 5 5 50 50 re B "],
    "recorte": ["/Pattern cs 0 0 50 50 re W f ", "0 0 50 50 re 1 x 3 re W n ", "0 0 50 50 re ] W* n ", "W 0 0 50 50 re n ", "0 0 50 50 re ) W n "],
    "texto": ["BT /F 40 Tf 7 Tr 10 40 Td <zz> Tj ET ", "BT /Nada 40 Tf (A) Tj ET ", "BT /F 40 Tf (A) Tj /Nada 9 Tf (B) Tj ET ", "BT /F 40 Tf [(A) /x (B)] TJ (C) Tj ET ", "BT /F 40 Tf 4 Tr 5 Tj ET ", "BT /FBad 9 Tf (A) Tj /FBad 9 Tf (A) Tj ET ", "BT /F 20 Tf 7 Tr (A) Tj q /Nada Do Q ET "],
    "Type 3": ["BT /T3 30 Tf (ab) Tj (b) Tj ET ", "BT /T3 30 Tf 9 9 Td (ba) Tj ET "], "capa": ["/OC /Nada BDC 0 0 50 90 re f EMC ", "/OC 3 BDC 0 0 50 90 re f EMC ", "BDC 0 0 50 90 re f EMC ", "BMC 0 0 9 9 re f EMC ", "/OC /Off BDC /Nada sh /Img Do /Nada Do EMC "],
    "gs": ["/Nada gs ", "/GNum gs "], "máscara": ["/MaskNoG gs 0 0 90 90 re f ", "/MaskTorn gs 0 0 90 90 re f ", "/MaskTorn gs /MaskTorn gs 0 0 90 90 re B ", "/MaskLoop gs 0 0 90 90 re f ", "/MaskFlate gs /MaskFlate gs 0 0 90 90 re f ", "/MaskTorn gs /MaskNone gs 0 0 90 90 re f "],
    "sombreado con máscara rota": ["/Pattern cs /PatMask scn 0 0 50 50 re f "], "celda": ["/Pattern cs /Cell scn 0 0 90 50 re f ", "/Pattern cs /CellForm scn 0 0 90 90 re f "],
}

def damaged(r, count):
    """Piezas dañadas solas, sobre algo pintado, sobre un fondo, tapadas después, repetidas y dentro de formularios. Con cada página,
    el nombre de su daño."""
    pdf, names = Pdf(), []
    form = "/Type /XObject /Subtype /Form /BBox [0 0 100 100] "
    group = form + "/Group << /S /Transparency /CS /DeviceGray >> "
    bad_flate = b"no es flate"
    own = pdf.reserve(); res = " /Resources %d 0 R " % own
    loop, cell_loop = pdf.reserve(), pdf.reserve()
    pdf.put(loop, pdf.body(form + res, "0 0 9 9 re f /Loop Do"))
    tile = "/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 20 20] /XStep 20 /YStep 20 " + res
    pdf.put(cell_loop, pdf.body(tile, "/Pattern cs /PatLoop scn 0 0 9 9 re f"))
    image = "/Type /XObject /Subtype /Image /ColorSpace /DeviceGray /BitsPerComponent 8 "
    torn = pdf.stream(group + res, "0.7 g 0 0 60 60 re f /Nada Do 5 5 20 20 re f")
    xobjects = {"Img": pdf.stream(image + "/Height 4", b"abcd"), "ImgDirect": "7", "XNum": pdf.stream("/Subtype 7", b"x"), "XNoSub": pdf.stream("", b"x"),
                "FormFlate": pdf.stream("/Subtype /Form /BBox [0 0 50 90] /Matrix [1 0 0 1 3 3] /Filter /FlateDecode", bad_flate), "FormNoBox": pdf.stream("/Subtype /Form /Filter /FlateDecode", bad_flate),
                "FormNoDef": pdf.stream("/Subtype /Form /BBox [0 0 (a) 9]", "f"), "Torn": torn, "Nest": pdf.stream(form + res, "0 0 1 rg /Torn Do /FormFlate Do 30 30 9 9 re f"), "Loop": "%d 0 R" % loop}
    mask = "<< /SMask << /S /Luminosity /G %s >> >>"
    fn = "<< /FunctionType 2 /Domain [0 1] /C0 [1 0 0] /C1 [0 0 1] /N 1 >>"
    shade = "<< /ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 100 0] /Function %s >>" % fn
    loop_mask = pdf.reserve(); pdf.put(loop_mask, pdf.body(group + res, "1 g /MaskLoop gs 0 0 90 90 re f"))
    proc = lambda text: pdf.stream("", text)
    t3 = pdf.add("<< /Type /Font /Subtype /Type3 /FontBBox [0 0 1 1] /FontMatrix [1 0 0 1 0 0] /CharProcs << /a %s /b %s >> /Encoding << /Differences [97 /a /b] >> /FirstChar 97 /LastChar 98 /Widths [1 1] %s >>" % (
        proc("1 0 0 0 1 1 d1 /Nada Do 0 0 0.5 0.9 re f"), pdf.stream("/Filter /FlateDecode", bad_flate), res))
    off = pdf.add("<< /Type /OCG /Name (x) >>")
    pdf.catalog = ("/OCProperties << /OCGs [%s] /D << /OFF [%s] >> >>" % (off, off)).encode()
    listed = {"XObject": xobjects, "Shading": {"ShBad": pdf.add("<< /ShadingType 2 /ColorSpace /DeviceRGB >>")}, "Properties": {"Off": off},
              "Font": {"F": "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", "FBad": "7", "T3": t3},
              "ExtGState": {"Half": "<< /ca 0.5 /CA 0.5 >>", "Mult": "<< /BM /Multiply >>", "GNum": "5", "MaskNone": "<< /SMask /None >>", "MaskNoG": "<< /SMask << /S /Luminosity >> >>", "MaskTorn": mask % torn,
                            "MaskLoop": mask % ("%d 0 R" % loop_mask), "MaskFlate": mask % xobjects["FormFlate"]},
              "Pattern": {"PatBad": pdf.stream("/PatternType 1 /BBox [0 0 9 9]", "f"), "PatLoop": "%d 0 R" % cell_loop, "PatFlate": pdf.stream(tile + "/Filter /FlateDecode", bad_flate),
                          "PatMask": "<< /PatternType 2 /Shading %s /ExtGState %s >>" % (shade, mask % torn), "Cell": pdf.stream(tile, "0 0 1 rg 2 2 9 9 re f 0 0 9 9 re W n /Nada sh"), "CellForm": pdf.stream(tile, "/Torn Do")}}
    pdf.put(own, "<< %s >>" % " ".join("/%s << %s >>" % (k, " ".join("/%s %s" % kv for kv in v.items())) for k, v in listed.items()))
    inner = {}
    def add(kind, text):
        names.append(kind); pdf.page(text, "%d 0 R" % own, r.choice(["", "", "", "/CropBox [10 10 90 90]", "/Group << /S /Transparency /K true >>"]), "[0 0 100 100]")
    ways = ["%s", "1 0 0 rg 0 0 100 50 re f q %s Q", "1 g 0 0 100 100 re f q %s Q 0 g 90 90 5 5 re f", "q %s Q 0 0 60 60 re f", "0 0 1 rg 20 20 9 9 re f q %s Q q %s Q 0 1 0 rg 1 1 4 4 re f"]
    for kind, pieces in DAMAGE.items():
        for piece in pieces:
            for way in ways: add(kind, way.replace("%s", piece))
    # Varias a la vez, con el dibujo normal entre medias.
    every = [(k, p) for k, v in DAMAGE.items() for p in v]
    calm = ["0 0 1 rg", "0.5 g", "5 5 30 30 re f", "60 60 30 30 re S", "q", "Q", "1 0 0 1 4 4 cm", "BT /F 12 Tf 5 5 Td (hola) Tj ET", "10 10 70 70 re W n", "/Half gs", "/MaskNone gs", "3 w", "/OC /Off BDC", "EMC"]
    for _ in range(count):
        out = []
        for _ in range(r.randint(2, 12)): out.append(r.choice(every)[1] if r.random() < .45 else r.choice(calm))
        add("mezcla", " ".join(out))
    # Los topes: marcas, operaciones que mirar y fallos.
    add("tope de marcas", "q 0 0 5 5 re W n /Nada sh Q " * 512 + "50 50 9 9 re f"); add("tope de marcas", "q 0 0 5 5 re W n /Nada sh Q " * 513 + "50 50 9 9 re f")
    add("tope de vistas", "q 0 0 5 5 re W n /Nada sh Q BT /F 1 Tf 50 50 Td " + ("(%s) Tj " % ("x" * 1000)) * 2100 + "ET")
    add("tope de fallos", "0 0 9 9 re f " + "] " * 99_999); add("tope de fallos", "0 0 9 9 re f " + "] " * 100_001)
    return pdf.build(), names

def budget(big, chosen):
    """Imágenes y plantillas que juntas no caben: su tamaño sale de lo que miden dibujadas, de lo tapado y de lo que cae fuera."""
    pdf = Pdf()
    L, S, m = (8000, 6000, 2000) if big else (4400, 3600, 1200)
    entry = "/Subtype /Image /Width %d /Height %d "
    gray = lambda side, i=0: pdf.stream(entry % (side, side) + "/BitsPerComponent 1 /ColorSpace /DeviceGray", bytes([0x55 + i]) * ((side + 7) // 8 * side), True)
    checker = lambda phase: pdf.stream(entry % (1600, 1600) + "/ImageMask true", b"".join((b"\x55" if (y + phase) % 2 == 0 else b"\xaa") * 200 for y in range(1600)), True)
    draw = lambda name, side, x: "q %d 0 0 %d %d 0 cm /%s Do Q\n" % (side, side, x, name)
    soft = pdf.stream(entry % (m, m) + "/BitsPerComponent 8 /ColorSpace /DeviceGray", bytes(range(250)) * (m * m // 250), True)
    names = {"A": gray(L), "B": gray(L, 1), "C": gray(L, 2), "D": gray(S), "E": gray(S, 3), "S": checker(0), "T": checker(1), "U": checker(0)}
    names["K"] = pdf.stream(entry % (S, S) + "/BitsPerComponent 1 /ColorSpace [/Indexed /DeviceRGB 1 <ff00ff00ff00>] /Mask [0 0]", b"\x55" * (S // 8 * S), True)
    names["M"] = pdf.stream(entry % (S, S) + "/BitsPerComponent 1 /ColorSpace /DeviceGray /SMask %s" % soft, b"\x33" * (S // 8 * S), True)
    names["N"] = pdf.stream(entry % (S, S) + "/BitsPerComponent 1 /ColorSpace /DeviceGray /Mask %s" % names["S"], b"\x33" * (S // 8 * S), True)
    names["O"] = pdf.stream(entry % (300, 200) + "/BitsPerComponent 8 /ColorSpace /DeviceRGB /SMask %s" % soft, bytes(range(256)) * 703 + b"a" * 32, True)
    names["F"] = pdf.stream("/Subtype /Form /BBox [0 0 100 100] /Resources << /XObject << /A %s >> >>" % names["A"], "q 100 0 0 100 0 0 cm /A Do Q")
    names["G"] = pdf.stream("/Subtype /Form /BBox [0 0 1 1] /Resources << /XObject << /T %s >> >>" % names["T"], "/T Do")
    cell = pdf.stream("/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 1 1] /XStep 1 /YStep 1 /Matrix [80 0 0 80 0 0] /Resources << /XObject << /A %s >> >>" % names["A"], "/A Do")
    resources = pdf.add("<< /XObject << %s >> /Pattern << /P %s >> /ExtGState << /H << /ca 0.5 >> >> >>" % (" ".join("/%s %s" % kv for kv in names.items()), cell))
    pages = [draw("A", 100, 0), draw("D", 30, 0) + draw("E", 30, 30) + draw("D", 30, 60), draw("A", 100, 0) + draw("B", 20, 0) + draw("A", 20, 30) + draw("C", 50, 9),
             draw("D", 100, 0) + draw("E", 100, 0) + draw("A", 100, 0), draw("A", 100, 0) + draw("B", 100, 200) + "/F Do q 1 0 0 1 -500 0 cm /F Do Q", draw("K", 100, 0) + draw("A", 100, 1) + draw("B", 100, 2),
             draw("M", 100, 0) + draw("O", 10, 5) + draw("A", 90, 9) + draw("B", 90, 7), draw("N", 100, 0) + draw("A", 50, 9) + draw("C", 60, 3), "/H gs " + draw("A", 100, 0) + draw("B", 100, 0) + draw("C", 100, 0),
             "/Pattern cs /P scn 0 0 80 80 re f " + draw("B", 100, 0) + draw("C", 100, 3), draw("S", 40, 0) + draw("S", 40, 40) + draw("S", 40, 20), draw("S", 80, 0) + draw("T", 80, 10) + draw("U", 80, 20),
             "q 10 0 0 10 0 90 cm /S Do Q q 10 0 0 10 20 90 cm /G Do Q q 80 0 0 80 0 0 cm /G Do Q", "1 0 0 rg " + draw("S", 80, 0) + "0 1 0 rg " + draw("S", 30, 0) + "/H gs " + draw("T", 90, 0) + draw("A", 10, 0)]
    for text in pages if chosen is None else [x for i, x in enumerate(pages) if i % 3 == chosen]: pdf.page(text, resources, box="[0 0 100 100]")
    return pdf.build()

# ---------------------------------------------------------------- PDF de verdad con el contenido cambiado

def remade(data, r, tries=6):
    """Añade al final versiones cambiadas de los flujos de contenido, en una sección xref nueva."""
    start = data.rfind(b"startxref")
    if start < 0: return None
    try: previous = int(data[start + 9:start + 40].split()[0])
    except (ValueError, IndexError): return None
    root = re.findall(rb"/Root\s+(\d+\s+\d+\s+R)", data)
    if not root or b"/Encrypt" in data: return None
    found = []
    for m in re.finditer(rb"(\d+) 0 obj\s{0,4}(<<[^>]{0,600}(?:>>)?[^>]{0,600}>>)\s{0,4}stream\r?\n", data):
        end = data.find(b"endstream", m.end())
        head = m.group(2)
        if end < 0 or end - m.end() > 400_000 or b"DecodeParms" in head or b"/Subtype" in head and b"/Form" not in head: continue
        body = data[m.end():end]
        if b"FlateDecode" in head:
            try: body = zlib.decompressobj().decompress(body, 300_000)
            except zlib.error: continue
        elif b"/Filter" in head: continue
        if re.search(rb"\b(re|Tj|TJ|cm|Do|rg|scn)\b", body[:3000]) and b"beginbf" not in body: found.append((int(m.group(1)), head, body))
    if not found: return None
    out, rows = bytearray(data), []
    for number, head, body in r.sample(found, min(len(found), tries)):
        body = bytearray(body)
        for _ in range(r.randint(1, 3)):
            at, k = r.randrange(len(body) + 1), r.random()
            if k < .3: body[at:at + 1] = bytes([r.choice(b"0123456789 /[]<>()-.QqTjfWn")])
            elif k < .6: body[at:at] = b" " + r.choice([b"Q", b"q", b"BT", b"ET", b"f", b"W n", b"3 Tr", b"7 Tr", b"1 Tr", b"0.5 g", b"/Pattern cs", b"2 0 0 2 0 0 cm", b"S", b"BX", b"-3 Tc", b"junk"]) + b" "
            elif k < .8: del body[at:at + r.randint(1, 30)]
            else: body = body[:at] + body[max(at - 200, 0):]
        head = re.sub(rb"/Filter\s*(\[[^\]]*\]|/\w+)", b"", re.sub(rb"/Length\s+\d+(\s+\d+\s+R)?", b"", head))
        out += b"\n"
        rows.append((number, len(out)))
        out += b"%d 0 obj\n" % number + head[:-2] + b" /Length %d >>\nstream\n" % len(body) + body + b"\nendstream\nendobj\n"
    at = len(out)
    out += b"xref\n" + b"".join(b"%d 1\n%010d 00000 n \n" % row for row in sorted(rows))
    size = max([int(x) for x in re.findall(rb"/Size\s+(\d+)", data)] + [1])
    return bytes(out) + b"trailer\n<< /Size %d /Root %s /Prev %d >>\nstartxref\n%d\n%%%%EOF\n" % (size, root[-1], previous, at)

# ---------------------------------------------------------------- piezas dañadas

BAD_KEYS = {"LW": ["/x", "(a)", "-7", "[1]"], "LC": ["7", "/x", "1.5"], "LJ": ["-1", "null", "(a)"], "ML": ["/x", "-3"], "D": ["5", "[[1 2]]", "[3 0]", "[[/a] 0]", "[[1] /x]"],
            "ca": ["/x", "7", "[0]"], "CA": ["(a)", "-1"], "BM": ["7", "[]", "[3 4]", "/Raro"], "Font": ["[/F1 9]", "7", "[%(font)s]", "[%(font)s /x]", "[%(lost)s 9]", "[3 0 R 9]"], "AIS": ["7", "/x", "false"],
            "SMask": ["7", "/Raro", "<< /S /Luminosity >>", "<< /S 3 /G %(group)s >>", "<< /S /Luminosity /G 4 >>", "<< /S /Alpha /G %(lost)s >>", "<< /S /Luminosity /G %(group)s /TR 4 >>",
                      "<< /S /Luminosity /G %(group)s /TR << /FunctionType 2 /Domain [0 1] /C0 [0 0] /C1 [1 1] /N 1 >> >>", "<< /S /Luminosity /G %(group)s /BC [/x] >>", "<< /S /Luminosity /G %(group)s /BC 3 >>"]}
GOOD_KEYS = {"LW": ["3", "0"], "LC": ["1", "2"], "LJ": ["1", "2"], "ML": ["4"], "D": ["[[5 2] 1]", "[[] 0]"], "ca": ["0.4", "1"], "CA": ["0.6"], "BM": ["/Multiply", "[/Raro /Screen]"],
             "Font": ["[%(font)s 14]"], "AIS": ["false"], "SMask": ["/None", "<< /S /Luminosity /G %(group)s >>", "<< /S /Alpha /G %(group)s >>"]}
injuries = collections.Counter()

def torn_pages(r, count):
    """Páginas en las que casi siempre queda algo que dibujar aparte de lo dañado."""
    pdf = Pdf()
    font = pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    names = {"font": font, "lost": "999 0 R", "group": pdf.stream("/Subtype /Form /BBox [0 0 200 200] /Group << /S /Transparency /CS /DeviceGray >>", "0.7 g 0 0 150 150 re f")}

    def state():
        out = []
        for key in r.sample(sorted(BAD_KEYS), r.randint(1, 5)):
            bad = r.random() < .5
            if bad: injuries["clave %s" % key] += 1
            out.append("/%s %s" % (key, r.choice((BAD_KEYS if bad else GOOD_KEYS)[key]) % names))
        return "<< %s >>" % " ".join(out)

    def image(kind=None):
        """Una imagen sana o rota: sin datos, con el Flate cortado o que no lo es, o con filas de tipo desconocido."""
        w, h = r.choice([(2, 3), (5, 4), (16, 9), (40, 40)])
        color, n, bits = r.choice([("/DeviceRGB", 3, 8)] * 4 + [("/DeviceGray", 1, 8), ("/DeviceGray", 1, 1), ("mask", 1, 1), ("mask", 1, 1)])
        row = (w * n * bits + 7) // 8
        head = "/Subtype /Image /Width %d /Height %d /BitsPerComponent %d " % (w, h, bits) + ("/ImageMask true" if color == "mask" else "/ColorSpace " + color)
        rows = [r.randbytes(row) for _ in range(h)]
        kind = kind or r.choice(["sana", "corta", "no es Flate", "Flate cortado", "cabecera rota", "fila rota", "suma rota", "hex corto"])
        injuries["imagen " + kind] += 1
        if kind == "hex corto": return head + " /Filter /ASCIIHexDecode", b"".join(rows)[:-1].hex().encode() + b">"
        if kind == "corta": rows.pop()
        if r.random() < .5 or kind == "fila rota":
            head += " /DecodeParms << /Predictor 15 /Colors %d /BitsPerComponent %d /Columns %d >>" % (n, bits, w)
            tags = [r.randrange(5) for _ in rows]
            if kind == "fila rota": tags[r.randrange(len(tags))] = 9
            rows = [bytes([t]) + x for t, x in zip(tags, rows)]
        data = zlib.compress(b"".join(rows), r.choice([0, 1, 9]))
        if kind == "no es Flate": data = b"no es Flate"
        if kind == "Flate cortado": data = data[:r.randrange(3, len(data) - 4)]
        if kind == "cabecera rota": data = data[:2] + b"\x07" + data[3:]
        if kind == "suma rota": data = data[:-1] + bytes([data[-1] ^ 1])
        return head + " /Filter /FlateDecode", data

    draw = lambda name: "q %d 0 0 %d %d %d cm /%s Do Q" % (r.choice([9, 50, 100]), r.choice([9, 60]), r.randrange(120), r.randrange(120), name)
    for _ in range(count):
        images = ["Im%d" % i for i in range(3)]
        xobjects = {name: pdf.stream(*image()) for name in images}
        listed = lambda: "/XObject << %s >>" % " ".join("/%s %s" % kv for kv in xobjects.items())
        own = r.choice([" /Resources << %s >>" % listed(), " /Resources << %s >>" % listed(), "", " /Resources 7", " /Resources /x"])
        xobjects["Fm"] = pdf.stream("/Subtype /Form /BBox [0 0 200 200]" + own, "0 0 1 rg 0 0 9 9 re f " + draw(r.choice(images)))
        cell = pdf.stream("/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 90 90] /XStep 90 /YStep 90 /Resources << %s >>" % listed(), "1 0 0 rg 3 3 9 9 re f " + draw(r.choice(images)))
        shade = "<< /PatternType 2 /Shading << /ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 200 0] /Function << /FunctionType 2 /Domain [0 1] /C0 [1 0 0] /C1 [0 0 1] /N 1 >> >> /ExtGState %s >>" % state()
        use = lambda: r.choice([draw(r.choice(images)), draw(r.choice(images)), "/Fm Do", "/Pattern cs /Pc scn 0 0 90 90 re f"])
        soft = pdf.stream("/Subtype /Form /BBox [0 0 200 200] /Group << /S /Transparency /CS /DeviceGray >> /Resources << %s /Pattern << /Pc %s >> >>" % (listed(), cell), "1 g 0 0 200 200 re f " + use())
        states = {"G0": state(), "G1": pdf.add(state()), "Gm": "<< /SMask << /S /%s /G %s >> >>" % (r.choice(["Luminosity", "Alpha"]), soft), "Gn": "<< /SMask /None /ca 1 /CA 1 >>"}
        resources = "<< %s /Font << /F1 %s >> /Pattern << /Pc %s /Ps %s >> /ExtGState << %s >> >>" % (listed(), font, cell, shade, " ".join("/%s %s" % kv for kv in states.items()))
        steps = ["0.2 0.4 0.6 rg 5 5 150 90 re f"] if r.random() < .9 else []
        for _ in range(r.randint(1, 6)):
            steps.append(r.choice([
                use, use, use, lambda: "/G0 gs", lambda: "/G1 gs", lambda: "/Gm gs", lambda: "/Gn gs", lambda: "/Gm gs 0 1 0 rg 20 20 90 90 re f /Gn gs",
                lambda: "10 10 m 90 90 l S", lambda: "1 0 1 rg 30 30 60 60 re f", lambda: "BT /F1 12 Tf 9 99 Td (Hola) Tj ET", lambda: "BT /F1 12 Tf /G0 gs 9 99 Td (Hola) Tj ET",
                lambda: "/Pattern cs /Ps scn 0 0 99 99 re f", lambda: "[ 3 2 0 d 5 5 m 99 5 l S", lambda: "[ 3 zz 2 ] 0 d 5 9 m 99 9 l S", lambda: "BT /F1 12 Tf 9 9 Td [ (a) >> -200 (b) ] TJ ET",
                lambda: "q 30 0 0 30 9 9 cm BI /W 2 /H 2 /CS /G /BPC 8 ID abcd EI Q"])())
        if r.random() < .08: steps.append("q 30 0 0 30 9 9 cm BI /W 2 /H 2 /CS /X /BPC 8 ID abcdEI")
        extra = ""
        if r.random() < .3:
            looks = [pdf.stream("/Subtype /Form /BBox [0 0 100 100] /Resources " + resources, r.choice([use(), "/G0 gs", "/G0 gs 0 0 50 50 re f", "/G1 gs 1 0 0 rg 0 0 50 50 re f"])) for _ in range(2)]
            extra = "/Annots [%s]" % " ".join("<< /Subtype /Stamp /Rect [%d 10 190 150] /AP << /N %s >> >>" % (r.randrange(90), r.choice(looks)) for _ in range(3))
        pdf.page(" ".join(steps), resources, extra)
    return pdf.build()

# ---------------------------------------------------------------- ejecución

def read_blocks(text):
    """{(caso, página): bloque}; la página 0 es el fallo al abrir."""
    out, case, key = {}, None, None
    for line in text.split(b"\n"):
        if line.startswith(b"# "): case, key = int(line[2:]), None
        elif case is not None and (line.startswith(b"p ") or line.startswith((b"open E", b"tree E"))):
            key = (case, int(line.split(b" ")[1]) if line.startswith(b"p ") else 0)
            out[key] = [line]
        elif key is not None and line: out[key].append(line)
    return {k: b"\n".join(lines) for k, lines in out.items()}, case

def spans(pages):
    out = []
    for n in pages:
        if out and out[-1][1] + 1 == n: out[-1][1] = n
        else: out.append([n, n])
    return " ".join("%d-%d" % tuple(x) for x in out)

def watch(command, env):
    """La salida entera, el código y si hubo que matarlo por callado."""
    err = tempfile.TemporaryFile()
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=err, env=env)
    chunks, late = [], False
    while True:
        ready, _, _ = select.select([proc.stdout], [], [], QUIET)
        if not ready:
            proc.kill(); late = True; break
        data = os.read(proc.stdout.fileno(), 1 << 20)
        if not data: break
        chunks.append(data)
    code = proc.wait()
    err.seek(0)
    return b"".join(chunks), code, late, err.read()[-400:].decode("utf-8", "replace").strip()

def run(binary, cases, env, tag, mode="h", chunk=0):
    """Las páginas de `cases`, a trozos de `chunk` bytes si no es 0; si el proceso muere, se apunta la página que tenía entre manos y se sigue tras ella."""
    done, left = {}, [(k, path, side, list(ranges)) for k, (path, side, ranges) in cases]
    while left:
        name = os.path.join(tmp, "casos-%s" % tag)
        with open(name, "w") as f:
            f.write("".join("%s\t%d\t%s\t%s%s\n" % (path, side, mode, " ".join("%d-%d" % tuple(x) for x in ranges), "\t%d" % chunk if chunk else "") for _, path, side, ranges in left))
        text, code, late, err = watch([binary, "interp", name] if binary == a.blood else [binary, name], env)
        cut = text if text.endswith(b"\n") else text[:text.rfind(b"\n") + 1]
        blocks, last = read_blocks(cut)
        for (i, page), block in blocks.items(): done[(left[i][0], page)] = block
        if code == 0 and not late: break
        if last is None: last = 0
        k, path, side, ranges = left[last]
        seen = max([page for i, page in blocks if i == last], default=0)
        here = next((max(first, seen + 1) for first, end in ranges if end > seen), None)
        if here is None: left = left[last + 1:]; continue
        crashes.append((tag.split("-")[0], path, here, "colgada" if late else "código %s" % code, err))
        done[(k, here)] = b"p %d MUERTE" % here
        rest = [[max(first, here + 1), end] for first, end in ranges if end > here]
        # Si murió antes de abrir no hay más páginas; si no, siguen las otras.
        left = ([(k, path, side, rest)] if rest and seen + 1 != 1 or rest and end < END else []) + left[last + 1:]
    return done

def pdfs_in(folder):
    return sorted(os.path.join(d, f) for d, _, fs in os.walk(folder) for f in fs if f.lower().endswith(".pdf"))

def label(block):
    return re.sub(rb"[0-9]+", b"N", block.split(b" E ", 1)[1].split(b"\n")[0])[:90].decode("utf-8", "replace")

# ---------------------------------------------------------------- contenidos para cortar

class Cuts:
    """Contenidos cuyos trozos casi siempre se pueden interpretar sueltos, y que se cortan por donde más duele: a mitad de un
    trazado, dentro de `q`, de `BT`, con un recorte pendiente, junto a cadenas, arrays, comentarios e imágenes en línea."""
    def __init__(self, r):
        self.r, self.pdf = r, Pdf()
        pdf = self.pdf
        fonts = {"A": pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"),
                 "B": pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 65 /LastChar 70 /Widths [500 0 1000 -20 333.3 722] >>"),
                 "T": pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >>")}
        shade = pdf.add("<< /ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 200 50] /Function %s /Extend [true false] %%s >>" % FN2 % "/Background [0.2 0.4 0.6]")
        plain = pdf.add("<< /ShadingType 2 /ColorSpace /DeviceRGB /Coords [0 0 200 50] /Function %s >>" % FN2)
        mask = pdf.stream("/Type /XObject /Subtype /Form /BBox [0 0 90 90] /Group << /S /Transparency /CS /DeviceRGB >>", "0.5 g 0 0 50 50 re f")
        form = pdf.stream("/Type /XObject /Subtype /Form /BBox [0 0 90 90]", "0 0 5 5 re f 9 w 1 1 5 5 re S")
        cell = "/PatternType 1 /PaintType %d /TilingType 1 /BBox [0 0 9 9] /XStep 9 /YStep 9 /Resources << >>"
        image = pdf.stream("/Type /XObject /Subtype /Image /Width 3 /Height 2 /BitsPerComponent 8 /ColorSpace /DeviceRGB", bytes(range(18)))
        self.resources = pdf.add("<< /Font << %s >> /ColorSpace << /Sep [/Separation /T /DeviceRGB %s] /No [/Separation /None /DeviceRGB %s] /PR [/Pattern /DeviceRGB] >> "
            "/ExtGState << /G1 << /LW 3 /ca 0.5 >> /G2 << /BM /Multiply /CA 0.3 >> /G3 << /SMask << /S /Luminosity /G %s >> >> /G4 << /SMask /None /ca 1 /CA 1 /BM /Normal >> >> "
            "/Pattern << /P1 %s /P2 %s /P3 %s /P4 %s /Rota %s /S1 << /PatternType 2 /Shading %s /Matrix [0.5 0 0 0.5 3 4] >> /S2 << /PatternType 2 /Shading %s >> >> /Shading << /H %s >> /XObject << /F %s /I %s >> >>" % (
            " ".join("/%s %s" % kv for kv in fonts.items()), FN2, FN2, mask, pdf.stream(cell % 1, "1 0 0 rg 1 1 5 5 re f"), pdf.stream(cell % 2, "1 1 5 5 re f"),
            # Celdas con recursos propios, que solo están en el trozo que elige el patrón, y una sin tamaño, que no se puede leer.
            pdf.stream((cell % 1).replace("/Resources << >>", "/Resources << /XObject << /Mia %s >> /ExtGState << /Z << /ca 0.5 >> >> >>" % form), "/Z gs /Mia Do 0 1 0 rg 2 2 3 3 re B"),
            pdf.stream((cell % 2).replace("/Resources << >>", "/Resources << /Font << /Suya %s >> >>" % fonts["T"]), "BT /Suya 5 Tf (ab) Tj ET"),
            pdf.stream("/PatternType 1 /PaintType 1 /TilingType 1 /XStep 9 /YStep 9 /Resources << >>", "0 0 1 1 re f"), plain, shade, plain, form, image))
        self.shades = ["/S1"]
    def n(self): return self.r.choice([str(self.r.randint(0, 99)), "%.*f" % (self.r.randint(1, 4), self.r.uniform(-9, 99)), ".5", "-3", "0"])
    def ns(self, k): return " ".join(self.n() for _ in range(k))
    def text(self): return self.r.choice(["(a b)", "(c\\)d)", "(hola \\(mundo\\) 1 2 re)", "(x (y) z)", "<41 42>", "(% no)", "()", "(A\nB)", "(Q f re)"])
    def step(self, wild):
        r = self.r; k = r.random()
        if k < .34: return r.choice(["%s re" % self.ns(4), "%s m" % self.ns(2), "%s l" % self.ns(2), "%s l" % self.ns(2), "%s c" % self.ns(6), "%s v" % self.ns(4), "%s v" % self.ns(4), "%s y" % self.ns(4), "h", "0 0 m 9 0 l", "5 5 m 5 5 5 5 9 9 c"])
        if k < .52: return r.choice(["f", "F", "f*", "S", "s", "B", "B*", "b", "b*", "n", "W n", "W* n", "W f", "W", "W*", "S", "f"])
        if k < .64: return r.choice(["0.2 0.3 0.4 rg", "1 0 0 RG", "0.5 g", "0.7 G", "0 1 0 0 k", "0 0 1 0 K", "0.1 0.2 0.3 sc", "0.6 sc", "0.4 SCN", "/Sep cs 0.5 scn", "/DeviceRGB cs", "/DeviceRGB CS 1 1 0 SC", "/DeviceGray cs"])
        if k < .74: return r.choice(["%s w" % self.n(), "1 J", "2 j", "4 M", "[3 2] 1 d", "[] 0 d", "50 i"])
        if k < .80: return r.choice(["q", "q", "Q", "Q", "1 0 0 1 2 3 cm", "q 2 0 0 2 0 0 cm", "q 1 0 0 1 9 9 cm %s re f Q" % self.ns(4)])
        if k < .93: return r.choice(["BT", "ET", "BT", "ET", "/A 9 Tf", "/B 12 Tf", "/A 9 Tf %s Tj" % self.text(), "%s Tj" % self.text(), "[%s -20 %s] TJ" % (self.text(), self.text()), "[(x) (y z)]", "%s '" % self.text(), "1 2 %s \"" % self.text(),
                                     "3 4 Td", "3 -4 TD", "T*", "1 0 0 1 5 6 Tm", "2 Tc", "1 Tw", "80 Tz", "11 TL", "3 Ts", "3 Tr", "0 Tr", "BT /A 7 Tf 5 5 Td %s Tj ET" % self.text()])
        if k < .97: return r.choice(["% comentario con re Q f\n", "/Tag << /K [(x)] /V 1 >> BDC", "EMC", "/A BMC", "/A MP", "BX", "EX", "BX nada EX", "BX %s re f EX" % self.ns(4), "/Perceptual ri"])
        if not wild: return "f"
        return r.choice(["/G1 gs", "/G2 gs", "/G3 gs", "/G4 gs", "/F Do", "/I Do", "/H sh", "/Pattern cs /P1 scn", "/PR cs 1 0 0 /P2 scn", "/Pattern cs /P3 scn", "/PR cs 0 0 1 /P4 scn", "/Pattern CS /P3 SCN", "/Pattern CS /P1 SCN", "/Pattern cs %s scn" % r.choice(self.shades), "/Pattern CS %s SCN" % r.choice(self.shades),
                         "/No cs", "1 Tr", "7 Tr", "/T 8 Tf (AB) Tj", "junk", "/A 5 Tf 2 Tr (a) Tj", "] f", "(", "1 2 f 0.0.1 w", ">>", "d1", "l"])
    def damaged(self):
        """Lo que se salta: piezas rotas, nombres que faltan, operandos de menos y cierres sueltos, también a mitad de un trazado."""
        r = self.r
        return r.choice(["]", ">>", ")", "[1 2 ) ] 0 d", "[(a) >> (b)] TJ", "/No gs", "/No Do", "/No sh", "/No cs", "/Pattern cs /No scn", "/Pattern cs /Rota scn", "/Pattern CS /Rota SCN", "/NoHay 9 Tf",
                         "1 2 re", "3 l", "(a) 4 l", "1 m", "zz", "1 w (a) w", "<4z> Tj", "1.2.3 w", "1 2 3 cm", "/G9 gs", "q 0 0 5 5 re 7 l W n", "3 J 9 9 re W n", "<< /A 1 >> BDC", "{ }"])
    def balanced(self):
        """Como el contenido de verdad: cada figura en su `q … Q` y los trazados completos."""
        r = self.r
        return r.choice(["q %s rg %s re f Q" % ("0.1 0.5 0.9", self.ns(4)), "%s m %s l %s c S" % (self.ns(2), self.ns(2), self.ns(6)), "BT /A 8 Tf %s Td %s Tj ET" % (self.ns(2), self.text()), "q %s re W n %s re B Q" % (self.ns(4), self.ns(4)), "0.3 w %s re S" % self.ns(4)])
    def valid(self, count, wild):
        """Pasos sueltos, pero solo los que caben donde van: un error acaba la página y deja las tablas sin comparar."""
        r = self.r; out = []; point = font = False; fonts = []
        while len(out) < count:
            x = self.step(wild)
            words = x.split()
            if x in ("junk", "] f", "(", "1 2 f 0.0.1 w", ">>") or "nada" in x: continue
            last = words[-1]
            if last in ("l", "c", "v", "y", "h") and words[-1] != "m" and not (point or "m" in words): continue
            shows = last in ("Tj", "TJ", "'", '"')
            if shows and not (font or "Tf" in words): continue
            if last == "Q" and "q" not in words:
                if not fonts: continue
                font = fonts.pop()
            if "q" in words and "Q" not in words: fonts.append(font)
            if "Tf" in words: font = True
            if last in ("m", "l", "c", "v", "y", "re"): point = True
            elif last in ("f", "F", "f*", "S", "s", "B", "B*", "b", "b*", "n"): point = False
            out.append(x)
        return out
    def content(self):
        r = self.r; kind = r.random(); count = r.randint(1, 45)
        if kind < .2: steps = [self.balanced() for _ in range(count)]
        elif kind < .3: steps = [self.step(True) for _ in range(count)]
        elif kind < .5:
            steps = self.valid(count, True)
            for _ in range(r.randint(1, 4)): steps.insert(r.randrange(len(steps) + 1), self.damaged())
        else: steps = self.valid(count, kind > .6)
        # Un patrón de sombreado que pasa de un trozo a otro rehecho hace entrar en pánico a Rust, y entonces se compara con su
        # camino en serie. `d1` a trozos solo quita el color hasta el corte, en los dos: ahí la serie no serviría.
        if any("/S1 " in x or "/S2 " in x for x in steps): steps = [x for x in steps if x != "d1"]
        if kind > .93: steps.insert(r.randrange(len(steps) + 1), "BI /W 8 /H 8 /IM true ID \xaaQ f(\x55\xaa\x55 EI")
        text = r.choice([" ", "\n", "\r\n"]).join(steps)
        if r.random() < .5: text = "/A 6 Tf " + text
        if r.random() < .2:
            at = sorted(r.randrange(len(text) + 1) for _ in range(r.randint(1, 3)))
            return [text[i:j] for i, j in zip([0] + at, at + [len(text)])]
        return text

def cut_check():
    """Los casos de `Cuts` con 1, 2 y 8 hilos en los dos lados. Devuelve cuántas diferencias hay."""
    r = random.Random(a.semilla)
    cases = []
    per = 50
    for i in range(max(a.paginas // per, 1)):
        kit = Cuts(random.Random("trozos/%d/%d" % (a.semilla, i)))
        # Uno de cada diez lleva también el sombreado con fondo.
        if i % 10 == 9: kit.shades = ["/S1", "/S2", "/S2"]
        for _ in range(per): kit.pdf.page(kit.content(), kit.resources, kit.r.choice([""] * 5 + ["/Group << /S /Transparency /I true >>"]))
        path = os.path.join(tmp, "t%d.pdf" % i)
        with open(path, "wb") as out: out.write(kit.pdf.build())
        for chunk in r.sample([1, 5, 13, 30, 65, 150, 400, 1 << 20], 3): cases.append((path, chunk, [[1, END]]))
    # Con más de 16 MB los cortes salen de otro sitio (`sync_point`).
    for i in range(2):
        kit = Cuts(random.Random("grande/%d/%d" % (a.semilla, i)))
        steps = [kit.balanced() if i or kit.r.random() < .97 else kit.step(False) for _ in range(3000)]
        text = "\n".join(steps) + "\n"
        if i: text = "q 0.5 0 0 0.5 0 0 cm\n" + text * (17_500_000 // len(text)) + "Q"
        else: text = text * (17_500_000 // len(text))
        third = len(text) // 3
        kit.pdf.page([text[:third], text[third:]], kit.resources)
        path = os.path.join(tmp, "grande%d.pdf" % i)
        with open(path, "wb") as out: out.write(kit.pdf.build())
        cases.append((path, 1_000_000 if i else 0, [[1, 1]]))
    # Cada tamaño de trozo es una tanda, porque va en la línea del caso.
    jobs = []
    for chunk in sorted({c for _, c, _ in cases}):
        lot = [(k, (path, 0, ranges)) for k, (path, c, ranges) in enumerate(cases) if c == chunk]
        for threads in (1, 2, 8):
            for side in (0, 1): jobs.append((side, threads, chunk, lot))
    results = collections.defaultdict(dict)
    def job(what):
        side, threads, chunk, lot = what
        env = dict(os.environ, TESEO_THREADS=str(threads))
        return side, threads, run((a.rust, a.blood)[side], lot, env, "%s-%d-%d" % (("rust", "blood")[side], threads, chunk), chunk=chunk)
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for side, threads, found in ex.map(job, jobs): results[side, threads].update(found)
    different, panics, moved = [], [], []
    split = collections.Counter()
    for threads in (1, 2, 8):
        rust, blood = results[0, threads], results[1, threads]
        for k in sorted(set(rust) | set(blood)):
            x, y = rust.get(k, b"(nada)"), blood.get(k, b"(nada)")
            if x.endswith(b"PANIC"): panics.append((k, threads, y))
            elif x != y: different.append((k, threads, x, y))
            if threads != 2 and results[0, 2].get(k) != x and cases[k[0]][1]: moved.append(k)
            found = re.search(rb"trozos=(\d+)/(\d+)/(\d+)", x)
            if found and threads == 2: split.update(trozos=int(found[1]), aceptados=int(found[2]), rehechos=int(found[3]))
    # Donde Rust entra en pánico no hay con qué comparar: el dibujo tiene que ser el de su camino en serie.
    wrong = 0
    for k in sorted({k for k, _, _ in panics}):
        path, chunk, _ = cases[k[0]]
        one = [(0, (path, 0, [[k[1], k[1]]]))]
        serial = run(a.rust, one, dict(os.environ, TESEO_THREADS="1"), "panico", "e").get((0, k[1]), b"(nada)")
        ours = run(a.blood, one, dict(os.environ, TESEO_THREADS="2"), "panico", "e", chunk).get((0, k[1]), b"(nada)")
        if re.sub(rb" trozos=\S+", b"", ours) != serial:
            wrong += 1
            print("Rust en pánico, y el dibujo no es el de serie:", path, "p%d trozo %d" % (k[1], chunk), serial[:300], ours[:300])
    for (k, page), threads, x, y in different[:a.detalle]:
        path, chunk, _ = cases[k]
        print("\nDIFERENTE %s p%d, trozos de %d, %d hilos\n  rust : %s\n  blood: %s" % (path, page, chunk, threads, x[:700].decode("utf-8", "replace"), y[:700].decode("utf-8", "replace")))
        if a.guardar: os.makedirs(a.guardar, exist_ok=True); shutil.copy(path, a.guardar)
    for side, path, page, how, err in crashes[:20]: print("muere", side, path, "p%d" % page, how, err[-200:])
    pages = sum(len(v) for v in results.values()) // 6
    errors = sum(b" E " in v.split(b"\n")[0] for v in results[0, 2].values())
    print("trozos: %d páginas con 1, 2 y 8 hilos (%d con error), %d trozos (%d aceptados, %d rehechos), %d páginas en que Rust cambia con los hilos, %d en que entra en pánico (%d con otro dibujo), %d muertes, %d diferencias, %.0f s" % (
        pages, errors, split["trozos"], split["aceptados"], split["rehechos"], len(set(moved)), len({k for k, _, _ in panics}), wrong, len(crashes), len(different), time.time() - t0))
    return len(different) + wrong + len(crashes)

SIDES = (1024, 0)
crashes = []
with tempfile.TemporaryDirectory(prefix="comparar-interp") as tmp:
    if a.trozos: sys.exit(1 if cut_check() else 0)
    r = random.Random(a.semilla)
    cases, notes, left_out = [], {}, []

    def file(name, data, sides=SIDES):
        path = os.path.join(tmp, name + ".pdf")
        with open(path, "wb") as out: out.write(data)
        for side in sides: cases.append((path, side, [[1, END]]))

    for i in range(a.danado // 100):
        file("danado%d" % i, torn_pages(random.Random("danado/%d/%d" % (a.semilla, i)), 100))
    if a.danado: a.generados, a.sin_pdf = 0, True
    for i in range(a.generados):
        kit = Kit(random.Random("%d/%d" % (a.semilla, i)))
        pages = directed(kit) if i == 0 else [kit.content(kit.r.randint(1, 14)) for _ in range(70)] + [kit.broken(kit.content(kit.r.randint(1, 8))) for _ in range(40)]
        for text in pages:
            extra = kit.r.choice(["", "", "", "/Group << /S /Transparency /I true >>", "/Rotate 90 "]) + " " + ("/Annots [%s]" % " ".join(kit.r.sample(kit.annots, 3)) if kit.r.random() < .25 else "") if i else ""
            parts = text
            if i and kit.r.random() < .15:
                at = kit.r.randrange(len(text) + 1); parts = [text[:at], text[at:]]
            kit.pdf.page(parts, kit.resources, extra)
        file("g%d" % i, kit.pdf.build(), SIDES if i % 3 == 0 else (SIDES[i % 2],))
    if not a.danado:
        data, kinds = damaged(random.Random("daño/%d" % a.semilla), 2500 if a.todo else 400)
        file("dañados", data); hurt = {len(cases) - 2, len(cases) - 1}
        file("pagina", special())
        file("presupuesto", budget(a.todo, None if a.todo else a.semilla % 3), (1000, 4000) if a.todo else (1000,))
        for n in (1, 299, 300, 301, 302): file("cadena%d" % n, chain(n), (1024,))
        file("cadena-grupos", chain(300, "/Group << /S /Transparency >>", "q 1 0 0 rg 0 0 5 5 re B Q"), (0,))
        pdf = Pdf()   # más anotaciones de las que se miran
        look = pdf.stream("/Subtype /Form /BBox [0 0 9 9]", "0 0 9 9 re f")
        one = pdf.add("<< /Subtype /Square /Rect [1 1 20 20] /AP << /N %s >> >>" % look)
        pdf.page("0 0 1 1 re f", "<< >>", "/Annots [%s]" % ((one + " ") * 66000))
        pdf.page("0 0 1 1 re f", "<< >>", "/Annots [%s %s]" % ("null " * 65535, (one + " ") * 3))
        file("anotaciones", pdf.build(), (1024,))
        pdf = Pdf()   # el tope de contenido abierto y el de texto trazado
        large = pdf.stream("/Subtype /Form /BBox [0 0 9 9]", b" " * 40_000_000 + b"f", True)
        pdf.page("/F Do /F Do", "<< /XObject << /F %s >> >>" % large)
        font = pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        pdf.page("BT /F 1 Tf 1 Tr " + "(%s) Tj " % ("@&8" * 9000) * 12 + "ET", "<< /Font << /F %s >> >>" % font)
        file("topes", pdf.build(), (1024,))

    folders = [] if a.sin_pdf else a.pdf
    real = []
    for folder in folders:
        files = pdfs_in(folder) if os.path.isdir(folder) else [folder]
        kept = [f for f in files if a.lentos or os.path.basename(f) not in SLOW]
        left_out += [f for f in files if f not in kept]
        if not a.todo and os.path.basename(os.path.normpath(folder)) == "reales":
            chosen = r.sample(kept, min(a.reales, len(kept)))
            notes["reales sin mirar"] = len(kept) - len(chosen)
            for f in chosen: cases.append((f, 1024, [[1, 2], [r.randint(3, 40)] * 2]))
            real += chosen
        else:
            for f in kept: cases.append((f, 1024, [[1, END] if a.todo else [1, 3]]))
            if a.todo:
                for f in kept: cases.append((f, 0, [[1, 4]]))
            real += kept
    small = [f for f in real if 1000 < os.path.getsize(f) < 1_500_000 and "hostil" not in f]
    made = 0
    for f in r.sample(small, len(small)):
        if made >= (400 if a.todo else 40): break
        with open(f, "rb") as source: data = remade(source.read(), r)
        if data is None: continue
        path = os.path.join(tmp, "m%d-%s" % (made, os.path.basename(f)))
        with open(path, "wb") as out: out.write(data)
        cases.append((path, 1024, [[1, 40 if a.todo else 5]])); made += 1
    cases += [(os.path.join(tmp, "no-existe"), 1024, [[1, 1]])]

    everything = list(enumerate(cases))
    lots = [everything[i::max(a.jobs * 6, 1)] for i in range(max(a.jobs * 6, 1))]
    serial = dict(os.environ, TESEO_THREADS="1")
    results = [{}, {}, {}, {}]
    def job(what):
        side, i = what
        binary, env = ((a.rust, None), (a.rust, serial), (a.blood, None), (a.blood, serial))[side]
        return side, run(binary, lots[i], env, "%s-%d" % (("rust", "rust en serie", "blood", "blood en serie")[side], i))
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for side, found in ex.map(job, [(side, i) for i in range(len(lots)) for side in range(4)]): results[side].update(found)

    rust, alone, many, blood = results
    where = lambda key: "%s p%d lado %d" % (cases[key[0]][0], key[1], cases[key[0]][1])
    keys = sorted(set(rust) | set(blood) | set(alone))
    split = [k for k in keys if rust.get(k) != alone.get(k)]
    parallel = set()
    different = [k for k in keys if alone.get(k) != blood.get(k)]
    # Con hilos, las mismas tablas que Rust con hilos, salvo donde Rust va en flujo: ahí, el mismo dibujo.
    streamed = 0
    for k in [k for k in keys if rust.get(k) != many.get(k) and k not in different]:
        path, side, _ = cases[k[0]]
        one = [(0, (path, side, [[k[1], k[1]]]))]
        x, y = [run(b, one, None, "flujo", "e").get((0, k[1]), b"") for b in (a.rust, a.blood)]
        if b" flujo" in x and x.replace(b" flujo", b"") == y: streamed += 1; print("Rust va en flujo y da otras tablas con el MISMO dibujo:", where(k))
        else: different.append(k); parallel.add(k)
    if a.guardar and different:
        os.makedirs(a.guardar, exist_ok=True)
        for k in different:
            if cases[k[0]][0].startswith(tmp) and os.path.exists(cases[k[0]][0]): shutil.copy(cases[k[0]][0], a.guardar)
    for k in different[:a.detalle]:
        print("\nDIFERENTE", where(k))
        x, y = (rust if k in parallel else alone).get(k, b"(nada)"), (many if k in parallel else blood).get(k, b"(nada)")
        if k in parallel: print("  con hilos")
        print("  rust :", x[:600].decode("utf-8", "replace")); print("  blood:", y[:600].decode("utf-8", "replace"))
        if b"MUERTE" in x + y or b" E " in x + y or k[1] == 0: continue
        path, side, _ = cases[k[0]]
        one = [(0, (path, side, [[k[1], k[1]]]))]
        x, y = [run(b, one, env, "detalle", "v").get((0, k[1]), b"").split(b"\n") for b, env in ((a.rust, None if k in parallel else serial), (a.blood, None if k in parallel else serial))]
        table = b""
        for i in range(max(len(x), len(y))):
            u, v = (x[i] if i < len(x) else b"(fin)"), (y[i] if i < len(y) else b"(fin)")
            if u.startswith(b"= "): table = u
            if u != v and i:
                print("  %s línea %d\n    rust : %s\n    blood: %s" % (table.decode(), i, u[:300].decode("utf-8", "replace"), v[:300].decode("utf-8", "replace"))); break
    for side, path, page, how, err in crashes[:20]: print("muere", side, path, "p%d" % page, how, err[-200:])
    # El orden de las tablas puede cambiar sin que cambie el dibujo: se compara con los identificadores deshechos.
    changed = 0
    for k in split:
        path, side, _ = cases[k[0]]
        one = [(0, (path, side, [[k[1], k[1]]]))]
        x, y = [run(a.rust, one, env, "dibujo", "e").get((0, k[1])) for env in (None, serial)]
        changed += x != y
        print("Rust en paralelo y en serie dan otras tablas y %s dibujo: %s" % ("el MISMO" if x == y else "OTRO", where(k)))
        if x != y: print("   paralelo:", rust.get(k, b"(nada)")[:300], "\n   serie   :", alone.get(k, b"(nada)")[:300])
    for f in left_out: print("sin mirar por lento:", f)
    errors = collections.Counter(label(v) for v in alone.values() if b" E " in v.split(b"\n")[0])
    warned = sum(b"\n! " in v for v in alone.values())
    # Lo que hacen de verdad las páginas dañadas: si un daño dejara de perdonarse o de marcarse en Rust, aquí se vería a cero.
    seen = collections.defaultdict(collections.Counter)
    for (k, page), v in alone.items():
        if k in hurt and page: seen[kinds[page - 1]].update(páginas=1, avisos=b"contenido da" in v, grises=b"\n~ marcas=" in v, errores=b" E " in v.split(b"\n")[0])
    total = sum(seen.values(), collections.Counter())
    if a.resumen:
        for kind in dict.fromkeys(kinds): print("  daño %-28s %s" % (kind, " ".join("%s=%d" % kv for kv in seen[kind].items())))
    print("dañadas: %d páginas de %d clases, %d con piezas omitidas, %d con marcas grises, %d con error; en todo lo comparado, %d con omitidas y %d con marcas" % (
        total["páginas"], len(seen), total["avisos"], total["grises"], total["errores"], sum(b"contenido da" in v for v in alone.values()), sum(b"\n~ marcas=" in v for v in alone.values())))
    idle = [kind for kind in dict.fromkeys(kinds) if not seen[kind]["avisos"] and not seen[kind]["errores"] and kind != "tope de vistas"]
    if idle: print("SIN DAÑO de verdad:", ", ".join(idle)); different.append(None)
    if a.resumen:
        for text, n in sorted(errors.items()): print("%6d  %s" % (n, text))
    if a.danado: print("daños: " + ", ".join("%s %d" % kv for kv in sorted(injuries.items())))
    if notes: print("; ".join("%s: %d" % kv for kv in notes.items()))
    pending = [k for k, v in blood.items() if b"sin portar" in v]
    for k in pending[:20]: print("sin portar:", where(k), blood[k][:200])
    print("%d ficheros y vistas, %d páginas (%d con error, %d textos distintos; %d con avisos), %d sin portar, %d en que las tablas de Rust en paralelo son otras (%d con otro dibujo, %d en flujo), %d muertes, %d diferencias, %.0f s" % (
        len(cases), len(keys), sum(errors.values()), len(errors), warned, len(pending), len(split), changed, streamed, len(crashes), len(different), time.time() - t0))
    sys.exit(1 if different else 0)
