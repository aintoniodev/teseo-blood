"""Compara el intérprete directo, bloque a bloque: `comparar directo` (Blood) contra `referencia-directo` (Rust).

uso: python3 -I directo.py BLOOD RUST [--pdf CARPETA_O_PDF...] [--grandes PDF...] [--todo] [--jobs 2] [--semilla 1]
         [--generados N] [--detalle 5] [--tmp DIR] [--solo SUBCADENA]

De cada bloque entregado se comparan todas las tablas, el trazado unido, el que queda abierto y el estado; al acabar, cómo
acabó, el final que se deja al intérprete general (bytes, estado y fuente) y cuántos bloques se repitieron. Cada contenido va
en serie y con 1, 2 y 8 intérpretes. (En serie y con hilos pueden cambiar los últimos bits de una matriz, también en Rust.)

Con hilos, cada bloque se interpreta suponiendo la matriz que dejó el último aceptado en ese momento, así que cuáles se repiten
depende de la carrera, también en Rust, y con ello la numeración de las tablas, dónde se corta tras repetir y si se llega a
dejar un final. Lo que se dibuja no. Por eso, si las tablas no salen iguales, se comparan las operaciones una tras otra, cada
una por sus valores (trazado entero, matriz, color, estilo, glifos): la huella acumulada tiene que coincidir cada 32
operaciones y en todos los cortes comunes, y al final tienen que ser las mismas, con el mismo estado y el mismo trazado abierto.
Lo único que no se mira ahí es el signo de un cero en un color, que en Rust también cambia: un
color igual a otro anterior reutiliza el suyo. Esos casos se cuentan como «otro reparto». En serie no hay carrera y todo se compara tal cual.

Casos: los contenidos de los PDF dados, pasados por este intérprete midan lo que midan, con varios tamaños de bloque;
contenidos generados con cada operador que admite, cada uno que no, operandos de más, de menos y de otra clase, números
largos, `q` y `Q` sin pareja y fuentes que faltan o van incrustadas; contenidos pequeños cortados en todas las posiciones; y
Flate dañado. Con `--grandes`, las páginas enormes tal como están en su PDF. Sin `--todo` toma una muestra
(un PDF de cada tres, dos páginas de cada uno y 4 MB de cada contenido) y tarda cerca de
un minuto; el tamaño de la muestra solo depende de las opciones, no del reloj.

Cuando el contenido no se puede acabar de inflar o de cortar, cuántos bloques llegan a entregarse antes de parar, y si se dice
`Stopped` o `Unsupported`, depende de la carrera entre hilos, también en Rust: ahí se exige que los entregados coincidan hasta
donde llegue el que menos, y se cuentan como «carreras».
"""
import argparse, concurrent.futures as cf, os, random, select, shutil, signal, struct, subprocess, sys, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust")
p.add_argument("--pdf", nargs="*", default=[]); p.add_argument("--grandes", nargs="*", default=[])
p.add_argument("--todo", action="store_true"); p.add_argument("--jobs", type=int, default=2)
p.add_argument("--semilla", type=int, default=1); p.add_argument("--generados", type=int)
p.add_argument("--detalle", type=int, default=5); p.add_argument("--tmp"); p.add_argument("--solo", default="")
a = p.parse_args()
t0 = time.time()
QUIET = 120          # segundos sin salida antes de dar un caso por colgado
MODES = ("0", "1", "2", "8")
root = tempfile.mkdtemp(prefix="directo-", dir=a.tmp)

# ---------------------------------------------------------------- PDF que da los recursos

def glyf_font():
    """Una TrueType mínima con tres glifos: vacío, un cuadrado y un triángulo."""
    def simple(points):
        xs, ys = [q[0] for q in points], [q[1] for q in points]
        out = struct.pack(">hhhhh", 1, min(xs), min(ys), max(xs), max(ys)) + struct.pack(">HH", len(points) - 1, 0) + b"\x01" * len(points)
        px = py = 0
        for x in xs: out += struct.pack(">h", x - px); px = x
        for y in ys: out += struct.pack(">h", y - py); py = y
        return out + b"\0" * (-len(out) % 4)
    glyphs = [b"", simple([(0, 0), (0, 700), (600, 700), (600, 0)]), simple([(50, 0), (300, 800), (550, 0)])]
    loca, glyf = [0], b""
    for g in glyphs: glyf += g; loca.append(len(glyf))
    ends, starts, deltas = [66, 0xffff], [65, 0xffff], [(1 - 65) & 0xffff, 1]
    seg = struct.pack(">HHHH", 4, 4, 1, 0) + struct.pack(">2H", *ends) + b"\0\0" + struct.pack(">2H", *starts) + struct.pack(">2H", *deltas) + b"\0" * 4
    sub = struct.pack(">HHH", 4, len(seg) + 6, 0) + seg
    tables = {
        b"cmap": struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub, b"glyf": glyf, b"loca": struct.pack(">4I", *loca),
        b"head": struct.pack(">IIIIHHQQhhhhHHhhh", 0x10000, 0x10000, 0, 0x5F0F3CF5, 0, 1000, 0, 0, 0, 0, 600, 800, 0, 8, 2, 1, 0),
        b"hhea": struct.pack(">IhhhHhhhhhhhhhhhH", 0x10000, 800, -200, 0, 700, 0, 0, 700, 1, 0, 0, 0, 0, 0, 0, 0, 3),
        b"hmtx": struct.pack(">HhHhHh", 500, 0, 650, 0, 600, 50), b"maxp": struct.pack(">IH", 0x10000, 3) + b"\0" * 26}
    out, body, at = struct.pack(">IHHHH", 0x10000, len(tables), 64, 2, 48), b"", 12 + 16 * len(tables)
    for tag in sorted(tables):
        data = tables[tag]
        out += tag + struct.pack(">III", 0, at + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return out + body

MANY_FONTS = 6000
EMBEDDED = range(1000, 1020)
def kit(many=0):
    objects = []
    def add(body):
        objects.append(body if isinstance(body, bytes) else body.encode("latin-1"))
        return "%d 0 R" % (len(objects) + 2)
    def stream(head, data): return add(b"<< " + head.encode() + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
    ttf = glyf_font()
    descriptor = add("<< /Type /FontDescriptor /FontName /AAAAAA+Dos /Flags 32 /FontBBox [0 0 600 800] /ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 /FontFile2 %s >>" % stream("/Length1 %d" % len(ttf), ttf))
    broken = add("<< /Type /FontDescriptor /FontName /AAAAAA+Rota /Flags 32 /FontBBox [0 0 600 800] /ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 /FontFile2 %s >>" % stream("/Length1 9", b"no es una"))
    base = "<< /Type /Font /Subtype /%s /BaseFont /%s %s >>"
    fonts = {"F1": add(base % ("Type1", "Helvetica", "")), "F2": add(base % ("Type1", "Times-Roman", "/Encoding /WinAnsiEncoding /FirstChar 65 /LastChar 70 /Widths [500 0 1000 -20 333.3 722]")),
             "F3": add(base % ("TrueType", "AAAAAA+Dos", "/Encoding /WinAnsiEncoding /FirstChar 65 /LastChar 67 /Widths [650 600 300.5] /FontDescriptor " + descriptor)),
             "F4": add(base % ("TrueType", "AAAAAA+Dos", "/Encoding /MacRomanEncoding /FontDescriptor " + descriptor)),
             "F5": add(base % ("TrueType", "AAAAAA+Rota", "/FontDescriptor " + broken)), "F6": add(base % ("Type1", "Symbol", "")),
             "F7": add("<< /Type /Font /Subtype /Type3 /FontBBox [0 0 1 1] /FontMatrix [1 0 0 1 0 0] /CharProcs << >> /Encoding << >> /FirstChar 0 /LastChar 0 /Widths [1] >>"),
             "Mal": "7", "Lejos": "999 0 R", "F#201": add(base % ("Type1", "Courier", "")), "": add(base % ("Type1", "Helvetica-Bold", ""))}
    spaces = {"Gris": "/DeviceGray", "Rojo": "/DeviceRGB", "Cuatro": "[/DeviceCMYK]", "Lista": "[/DeviceRGB]", "Cal": "[/CalGray << /WhitePoint [0.95 1 1.09] >>]",
              "Icc": "[/ICCBased %s]" % stream("/N 3 /Alternate /DeviceRGB", b"no es un perfil"), "Dibujo": "/Pattern", "Malo": "[/Nada 3]"}
    # Muchos nombres para pocas fuentes: varios caen en el mismo cubo del índice.
    # Unas pocas van incrustadas, que solo se admiten entre las 32 primeras que pide la página: tomar una por otra se nota.
    for i in range(many): fonts["N%d" % i] = fonts["F4" if i in EMBEDDED else "F1"]
    pairs = lambda d: " ".join("/%s %s" % kv for kv in d.items())
    content = stream("", b"n")
    page = add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << %s >> /ColorSpace << %s >> >> /Contents %s >>" % (pairs(fonts), pairs(spaces), content))
    objects[:0] = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [%s] /Count 1 >>" % page.encode()]
    out, offsets = bytearray(b"%PDF-1.7\n"), []
    for i, body in enumerate(objects):
        offsets.append(len(out)); out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1) + b"".join(b"%010d 00000 n \n" % at for at in offsets)
    return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(offsets) + 1, xref))

KIT = os.path.join(root, "kit.pdf")
open(KIT, "wb").write(kit())
# Aparte, porque abrirlo cuesta: solo lo usan los casos de `planes`.
MANY = os.path.join(root, "fuentes.pdf")
open(MANY, "wb").write(kit(MANY_FONTS))

# ---------------------------------------------------------------- contenidos generados

FONTS = ["F1", "F2", "F3", "F4", "F1", "F3"]
RARE_FONTS = ["F5", "F6", "F7", "Mal", "Lejos", "NoHay", "F#201", "F#20#31", "F#31", "", "F#zz"]
SPACES = ["Gris", "Rojo", "Cuatro", "Lista", "DeviceRGB", "DeviceGray", "DeviceCMYK", "G", "Roj#6f"]
RARE_SPACES = ["Cal", "Icc", "Dibujo", "Malo", "NoHay", "Pattern"]
REFUSED = ["/X1 Do", "/S1 sh", "W n", "W* n", "/GS gs", "BI /W 1 /H 1 /BPC 8 /CS /G ID a EI", "BX", "EX", "0 0 d0", "500 0 0 0 9 9 d1", "/P1 scn", "/OC << /A 1 >> BDC",
           "4 Tr", "1 Tr", "7 J", "-1 j", "0.5 J", "zz", "] 1", "{ }", "1 >", ")", "/A <</B 2>> DP", "[1 [2]] 0 d", "[/A] TJ", "[(a)] 0 d", "<4 1", "<4z> Tj", "(sin cerrar", "[1 2", "Tj", "f**", "1e5 w", "--5 w"]

def number(r):
    k = r.random()
    if k < .35: return str(r.randint(0, 999))
    if k < .7: return "%.*f" % (r.randint(1, 6), r.uniform(-300, 300))
    if k < .8: return r.choice(["0", "-0", "0.0", "-0.0", ".5", "-.5", "+3", "7.", "-7.", "+.25", "00012", "0.000001"])
    if k < .95:
        whole = "".join(r.choice("0123456789") for _ in range(r.randint(0, 20)))
        tail = "".join(r.choice("0123456789") for _ in range(r.randint(0 if whole else 1, 20)))
        return r.choice(["", "-", "+"]) + whole + (("." + tail) if r.random() < .8 or not whole else "")
    return "%d" % r.randint(-10**9, 10**9)

def small(r): return "%.*f" % (r.randint(0, 3), r.uniform(-3, 3))

def string(r):
    k = r.random()
    if k < .5: return "(" + "".join(r.choice("AB CABC xyz,.") for _ in range(r.randint(0, 12))) + ")"
    if k < .7: return "(" + "".join(r.choice(["A", "B", "\\)", "\\(", "\\101", "\\\\", "\\n", "(B)", "\r\n", "\\\n", "\x80", "%"]) for _ in range(r.randint(0, 9))) + ")"
    return "<" + "".join(r.choice("0123456789abcdefAB  \n4142") for _ in range(r.randint(0, 15))) + ">"

def operands(r, n): return " ".join(number(r) for _ in range(n))

def segment(r):
    k = r.random()
    if k < .55: return operands(r, 2) + " l"
    if k < .67: return operands(r, 6) + " c"
    if k < .74: return operands(r, 4) + " v"
    if k < .81: return operands(r, 4) + " y"
    if k < .86:                                       # una curva que recorre su cuerda
        x, y, d = r.randint(0, 9), r.randint(0, 9), r.randint(1, 5)
        return "%d %d l %d %d %d %d %d %d c" % (x, y, x + d, y + d, x + 2 * d, y + 2 * d, x + 3 * d, y + 3 * d)
    if k < .93: return operands(r, 2) + " m"
    return "h"

def path(r):
    out = [operands(r, 2) + " m"] if r.random() < .75 else [operands(r, 4) + " re"] if r.random() < .8 else []
    out += [segment(r) for _ in range(r.randint(0, 8))]
    return out

PAINTS = ["f", "F", "f*", "S", "s", "B", "B*", "b", "b*", "n", "f", "S"]

def style(r):
    return r.choice([lambda: number(r) + " w", lambda: "%d J" % r.randint(0, 2), lambda: "%d j" % r.randint(0, 2), lambda: number(r) + " M",
                     lambda: "[%s] %s d" % (" ".join(number(r) for _ in range(r.randint(0, 4))), number(r)), lambda: number(r) + " i", lambda: "/Abs ri"])()

def full_style(r): return ["%s w" % r.choice(["1", "2", number(r)]), "%d J" % r.randint(0, 2), "%d j" % r.randint(0, 2), "10 M", r.choice(["[] 0 d", "[3 2] 0 d", "[3 2] 1 d", "[-0 2] 0 d"])]

def color(r):
    k = r.random()
    if k < .5: n, op = r.choice([(1, "g"), (1, "G"), (3, "rg"), (3, "RG"), (4, "k"), (4, "K")]); return " ".join(small(r) for _ in range(n)) + " " + op
    if k < .75: return "/%s %s" % (r.choice(SPACES), r.choice(["cs", "CS"]))
    return " ".join(small(r) for _ in range(r.choice([1, 3, 3, 4]))) + " " + r.choice(["sc", "scn", "SC", "SCN"])

def text(r, rare):
    out = ["BT"] if r.random() < .8 else []
    if r.random() < .8: out.append("/%s %s Tf" % (r.choice(RARE_FONTS if r.random() < rare else FONTS), number(r)))
    for _ in range(r.randint(1, 7)):
        out.append(r.choice([
            lambda: operands(r, 2) + " Td", lambda: operands(r, 2) + " TD", lambda: operands(r, 6) + " Tm", lambda: "T*", lambda: string(r) + " Tj", lambda: string(r) + " Tj",
            lambda: "[%s] TJ" % " ".join(r.choice([number(r), string(r)]) for _ in range(r.randint(0, 6))), lambda: string(r) + " '", lambda: "%s %s %s \"" % (number(r), number(r), string(r)),
            lambda: number(r) + " Tc", lambda: number(r) + " Tw", lambda: number(r) + " Tz", lambda: number(r) + " TL", lambda: number(r) + " Ts", lambda: r.choice(["0", "3", "0"]) + " Tr",
            lambda: "/F1 9 Tf", lambda: "0 Tz"])())
    if r.random() < .85: out.append("ET")
    return out

def spoil(r, op):
    """Operandos de más, de menos o de otra clase."""
    words = op.split(" ")
    k = r.random()
    if k < .3 and len(words) > 1: del words[r.randrange(len(words) - 1)]
    elif k < .6: words.insert(r.randrange(len(words)), r.choice([number(r), "/N", "(s)", "[1]", "true", "null", "false"]))
    else: words[r.randrange(len(words))] = r.choice([number(r), "/N", "(s)", "<41>", "[1 2]", "true", "1.2.3", "5x", "%c\n"])
    return " ".join(words)

def content(r, size, rare):
    out = []
    while len(out) < size:
        k = r.random()
        if k < .3: out += path(r) + ([r.choice(PAINTS)] if r.random() < .93 else [])
        elif k < .42: out.append(color(r))
        elif k < .5: out.append(style(r))
        elif k < .55: out += full_style(r)
        elif k < .7: out += text(r, rare)
        elif k < .8: out += ["q"] + ([operands(r, 6) + " cm"] if r.random() < .5 else []) + path(r) + [r.choice(PAINTS), "Q"]
        elif k < .84: out.append(" ".join(small(r) for _ in range(6)) + " cm")
        elif k < .88: out.append(r.choice(["/A BMC", "/A /B BDC", "EMC", "/A MP", "/A /B DP"]))
        elif k < .9: out.append(r.choice(["% nota\n", "%\r"]))
        elif k < .9 + rare: out.append(r.choice(["q", "Q", "q", "true", "/x"]) if r.random() < .6 else r.choice(REFUSED))
        elif k < .92 + rare and out: out[-1] = spoil(r, out[-1])
        else: out.append("q 1 0 0 1 %s %s cm" % (r.randint(0, 9), r.randint(0, 9))); out += path(r); out += [r.choice(PAINTS), "Q"]
    return "".join(x + r.choice([" ", "\n", "\n", "\r\n", "  "]) for x in out).encode("latin-1")

def raws_of(parts, level=6): return b"".join(struct.pack("<I", len(z)) + z for z in (zlib.compress(x, level) for x in parts))

# ---------------------------------------------------------------- casos

class Case:
    __slots__ = ("name", "pdf", "page", "raws", "block", "after", "stop", "trim", "racy", "modes")
    def __init__(self, name, raws, block, after=0, pdf=KIT, page=1, stop=0, trim="-", racy=False, modes=MODES):
        self.name, self.raws, self.block, self.after, self.pdf, self.page, self.stop, self.trim, self.racy, self.modes = name, raws, block, after, pdf, page, stop, trim, racy, modes
    def lines(self, raws):
        # Lo que se quita del trazado abierto depende de los cortes: con hilos no se quita, para poder comparar trazados enteros.
        return ["\t".join(map(str, (self.pdf, self.page, raws, self.block, self.after, m, "h", self.stop, self.trim if m == "0" else "-"))) for m in self.modes]

def generated():
    r = random.Random(a.semilla)
    many = a.generados if a.generados is not None else (4000 if a.todo else 500)
    for i in range(many):
        rare = r.choice([0, 0, 0, .004, .02])
        data = content(r, r.choice([5, 20, 60, 200, 600]), rare)
        cut = r.randrange(len(data) + 1) if r.random() < .2 else None
        parts = [data] if cut is None else [data[:cut], data[cut:]]
        raws, racy = raws_of(parts, r.choice([0, 1, 6, 9])), False
        if r.random() < .06:                          # Flate dañado
            racy, broken = True, bytearray(raws)
            if r.random() < .5: broken[r.randrange(4, len(broken))] ^= 1 << r.randrange(8)
            else:
                keep = r.randrange(5, len(broken)) if cut is None else len(broken)
                broken = broken[:keep]
                if cut is None: broken[:4] = struct.pack("<I", keep - 4)
            raws = bytes(broken)
        yield Case("generado %d" % i, raws, r.choice([1, 40, 200, 1000, 5000, 65536, 1 << 20]), r.choice([0, 0, 300, 5000, 8 << 20]),
                   stop=r.choice([0] * 9 + [1, 3]), trim=r.choice("-r"), racy=racy)

SMALL = [
    b"1 0 0 rg 10 10 m 20 20 l 30 10 30 30 40 40 c h f q 2 0 0 2 0 0 cm 0 0 5 5 re S Q 9 9 l 8 8 l S",
    b"BT /F1 12 Tf 10 20 Td (Ho\\(la) Tj [(A) -50 (B)] TJ T* <4142> ' ET 3 w 5 5 m 6 6 7 7 v 8 8 l s",
    b"/F3 9 Tf q BT 1 0 0 1 5 5 Tm (AB A) Tj ET Q 0 0 m 1 1 l h 2 2 l 0 0 1 rg B 5 5 m",
    b"q 1 g 1 1 2 2 re f Q q 0 0 m 5 5 l S /X Do 1 1 m Q",
    b"1 2 m 3 4 l h h 5 6 l b* .5 sc [1 2] 0 d 1 1 m 2 2 l S n h f 4 4 9 9 re",
    b"BT (x) Tj ET 0 0 1 1 k 1 0 0 RG % nada\n(a%b) pop"]

def every_cut():
    """Contenidos pequeños cortados en todas las posiciones: dos flujos, y bloques de todos los tamaños."""
    for i, data in enumerate(SMALL):
        for size in range(1, len(data) + 2): yield Case("bloque %d/%d" % (i, size), raws_of([data]), size, trim="-r"[size % 2])
        for at in range(0, len(data) + 1, 1 if a.todo else 3): yield Case("flujos %d/%d" % (i, at), raws_of([data[:at], data[at:]]), 1 << 16)

def planes():
    """Un plano dentro de `q … cm`: la matriz que se supone es la del último bloque aceptado, y solo así se aceptan los demás."""
    r = random.Random(a.semilla + 3)
    # Trazar con solo parte del estilo puesta obliga a repetir el bloque: en los grandes se pone siempre entero.
    style_now = lambda: "%s w %d J 1 j 10 M [] 0 d " % (r.choice(["-2", "-0.5", "3", "-0"]), r.randint(0, 2))
    small_ones, big_ones = (200, 40) if a.todo else (30, 8)
    for i in range(small_ones + big_ones):
        # Un `q` abierto se retiene hasta 64 KB: solo por encima llegan a aceptarse bloques de dentro del plano.
        out, big = [], i >= small_ones
        for _ in range(1 if big else r.randint(1, 3)):
            out.append("q %s 0 0 %s %s %s cm" % (r.choice(["2", "0.5", ".24", "-1"]), r.choice(["2", "0.24", "-1"]), r.randint(0, 99), r.randint(0, 99)))
            for _ in range(60000 if big else r.randint(200, 900)):
                out.append(r.choice([lambda: "%s re f" % operands(r, 4), lambda: (style_now() if big else "") + "%s m %s l S" % (operands(r, 2), operands(r, 2)), lambda: "%s rg" % " ".join(small(r) for _ in range(3)),
                                     lambda: style_now() if big else "%s w" % r.choice(["-2", "-0.5", "3", "-0"]), lambda: "BT /N%d 7 Tf %s Td (AB) Tj ET" % (r.randrange(1020, MANY_FONTS), operands(r, 2)),
                                     lambda: "q 1 0 0 1 3 4 cm 0 0 5 5 re %s Q" % ("f" if big else "S")])())
            out.append("Q")
        yield Case("plano %s%d" % ("grande " if big else "", i), raws_of(["\n".join(out).encode()], 1), r.choice([70_000, 100_000]) if big else r.choice([64, 200, 1000, 4000]), pdf=MANY)
    text = "BT " + " ".join("/N%d 9 Tf (A) Tj" % n for n in [*EMBEDDED, *r.sample(range(MANY_FONTS), MANY_FONTS), *EMBEDDED]) + " ET"
    for size in (300, 5000): yield Case("fuentes, bloque %d" % size, raws_of([text.encode()]), size, pdf=MANY)

def heavy():
    """Más allá de los topes: final de más de 1 MiB, resto retenido de más de 64 KiB, y más bloques que huecos."""
    r = random.Random(a.semilla + 7)
    body = b"".join(b"%d %d m %d %d l S\n" % tuple(r.randrange(500) for _ in range(4)) for _ in range(20000))
    for tail in (1000, 700_000, 1_400_000):
        rest = body * (tail // len(body) + 1)
        yield Case("final de %d" % tail, raws_of([body * 3 + b"q /X Do " + rest[:rest.rfind(b"\n", 0, tail) + 1] + b" Q"]), 1 << 17, r.choice([0, 100_000]))
    for hold in (30_000, 60_000, 70_000, 200_000):
        inside = body[:body.rfind(b"\n", 0, hold) + 1]
        yield Case("retenido %d" % hold, raws_of([(b"q " + inside + b" Q\n") * 6 + b"q " + inside + b" /X Do Q"]), 1 << 16)
    yield Case("trazado largo", raws_of([b"0 0 m\n" + b"".join(b"%d %d l\n" % (r.randrange(999), r.randrange(999)) for _ in range(150_000)) + b"S"]), 1 << 16, trim="-")
    yield Case("trazado largo, quitado", raws_of([b"".join(b"%d %d m %d %d l\n" % tuple(r.randrange(999) for _ in range(4)) for _ in range(80_000)) + b"S"]), 1 << 16, trim="r")

def packed(at, r):
    """Los contenidos sacados de los PDF, cada uno comprimido otra vez."""
    for i, page, pdf in at:
        file = os.path.join(root, "%d_%d" % (i, page))
        data = open(file, "rb").read()
        os.unlink(file)
        if not data: continue
        if not a.todo: data = data[:4 << 20]
        name = "%s pág. %d" % (os.path.basename(pdf), page)
        sizes = [1 << 19, r.choice([300, 2000, 20000])] if len(data) < 3 << 20 else [1 << 19]
        for size in sizes:
            if len(data) // size > 3000: size = len(data) // 3000
            yield Case("%s, bloque %d" % (name, size), raws_of([data], 1), size, r.choice([0, 0, 8 << 20]), pdf=pdf, page=page, trim=r.choice("-r"))

def from_pdfs():
    r = random.Random(a.semilla + 1)
    files = []
    for f in a.pdf: files += sorted(os.path.join(d, x) for d, _, xs in os.walk(f, followlinks=True) for x in xs if x.lower().endswith(".pdf")) if os.path.isdir(f) else [f]
    most = 40 if a.todo else 2
    if not a.todo and len(files) > 400: files = files[a.semilla % 3::3]
    for start in range(0, len(files), 12):            # por tandas: no se guarda todo a la vez
        group = files[start:start + 12]
        listing = os.path.join(root, "lista")
        open(listing, "w").write("\n".join(group) + "\n")
        subprocess.run([a.rust, "extraer", listing, root, str(most)], stderr=subprocess.DEVNULL, timeout=600)
        found = [(i, n, f) for i, f in enumerate(group) for n in range(1, most + 1) if os.path.exists(os.path.join(root, "%d_%d" % (i, n)))]
        yield from packed(found, r)

def big():
    for f in a.grandes: yield Case(os.path.basename(f), None, 1 << 19, 8 << 20, pdf=f, trim="r", modes=MODES if a.todo else ("0", "8"))

# ---------------------------------------------------------------- ejecución

def run(program, lines, env=None):
    """Las salidas de cada línea, por casos; al que aborta o se cuelga se le apunta, y se sigue por el siguiente."""
    out, at = [], 0
    while at < len(lines):
        listing = tempfile.NamedTemporaryFile("w", dir=root, delete=False)
        listing.write("\n".join(lines[at:]) + "\n"); listing.close()
        command = [a.blood, "directo", listing.name] if program == "blood" else [a.rust, listing.name]
        child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        got, last, hung = [], time.time(), False
        while True:
            if select.select([child.stdout], [], [], 5)[0]:
                piece = os.read(child.stdout.fileno(), 1 << 20)
                if not piece: break
                got.append(piece); last = time.time()
            elif time.time() - last > QUIET:
                hung = True; child.send_signal(signal.SIGKILL); break
        code = child.wait()
        os.unlink(listing.name)
        parts = b"".join(got).decode("latin-1").split("# ")[1:]
        parts = [x.split("\n", 1)[1] if "\n" in x else "" for x in parts]
        if hung or code != 0:
            if not parts: parts = [""]
            parts[-1] += "COLGADO\n" if hung else "ABORTA %d\n" % code
        elif len(parts) != len(lines) - at: raise SystemExit("faltan casos en la salida de " + program)
        out += parts; at += len(parts)
    return out

def explain(x, y):
    p, q = x.split("\n"), y.split("\n")
    for i in range(max(len(p), len(q))):
        u, v = p[i] if i < len(p) else "(nada)", q[i] if i < len(q) else "(nada)"
        if u != v: return "línea %d: Blood «%s» y Rust «%s»" % (i, u[:140], v[:140])
    return "?"

def ending(text): return "fin " + text.rsplit("fin ", 1)[1].split(" ")[0]

def steps(text): return dict(tuple(x.split("/")) for line in text.split("\n") if line.startswith(" pasos=") for x in line[7:].split(",") if x)
def after(text): return [([""] + [x for x in text.split("\n") if x.startswith(mark)])[-1] for mark in (" abierto=", " estado=")]
def whole(text): return ending(text) == "fin Completed" and " final=0:" in text

def same_drawing(case, x, y, partial):
    """Si dos salidas con hilos y otro reparto dibujan lo mismo: la explicación de lo que cambia, o nada. `partial`: ese
    contenido no se acaba, y dónde se para depende de la carrera."""
    p, q = steps(x), steps(y)
    common = p.keys() & q.keys()
    wrong = [int(n) for n in common if p[n] != q[n]]
    seen["puntos"] = seen.get("puntos", 0) + len(common)
    if wrong: return "otra operación antes de la %d" % min(wrong)
    if partial: return None
    if not whole(x) or not whole(y): return "acaba distinto: Blood %s y Rust %s" % (ending(x), ending(y))
    if max(map(int, p), default=0) != max(map(int, q), default=0): return "otro número de operaciones"
    if after(x) != after(y): return "otro estado al acabar"

def judge(case, blood, rust):
    """Las diferencias de un caso, que trae una salida por modo, y cuántas salidas distintas se dan por carrera."""
    bad, raced = [], 0
    # Un fallo al inflar o al cortar puede llegar antes que los bloques que lo preceden. Solo cuenta si en serie tampoco acaba.
    fails = case.racy or "fin Completed" not in rust[0]
    for m, x, y in zip(case.modes, blood, rust):
        if "ABORTA" in x or "COLGADO" in x or "PANIC" in y or "COLGADO" in y or "ABORTA" in y or "fin " not in x or "fin " not in y:
            bad.append("%s hilos: Blood %s, Rust %s" % (m, x[-60:].strip(), y[-60:].strip()))
        elif x == y: continue
        elif m != "0":
            why = same_drawing(case, x, y, fails or not whole(rust[0]))
            if why: bad.append("%s hilos: %s; %s" % (m, why, explain(x, y)))
            else: raced += 1
        else: bad.append("%s hilos: %s" % (m, explain(x, y)))
    return bad, raced

def work(batch):
    lines, names = [], []
    for c in batch:
        if c.raws is None: name = "-"
        else:
            f = tempfile.NamedTemporaryFile(dir=root, delete=False)
            f.write(c.raws); f.close(); name = f.name; names.append(name)
        lines += c.lines(name)
    try: blood, rust = run("blood", lines), run("rust", lines)
    finally:
        for n in names: os.unlink(n)
    out, at = [], 0
    for c in batch:
        n = len(c.modes)
        out.append((c, blood[at:at + n], rust[at:at + n], judge(c, blood[at:at + n], rust[at:at + n])))
        at += n
    return out

def batches():
    """Tandas de casos, sin acumular más de 16 MB de contenidos."""
    batch, size = [], 0
    for source in (generated, every_cut, planes, heavy, from_pdfs, big):
        for c in source():
            if a.solo not in c.name: continue
            batch.append(c); size += len(c.raws or b"") + (1 << 25 if c.raws is None else 0)
            if len(batch) >= 120 or size > 1 << 24: yield batch; batch, size = [], 0
    if batch: yield batch

total = failed = 0
seen = {}
def account(done):
    global total, failed
    for c, blood, rust, (bad, raced) in done:
        seen["otro reparto"] = seen.get("otro reparto", 0) + raced
        if c.name.startswith("plano grande"):
            for side, texts in (("Blood", blood), ("Rust", rust)):
                for text in texts[1:]:
                    key = "plano: repetidos en " + side
                    seen[key] = seen.get(key, 0) + int((text.rsplit("repetidos=", 1) + ["0"])[1].split("\n")[0])
            seen["plano: bloques"] = seen.get("plano: bloques", 0) + sum(("\n" + t).count("\nc ") for t in rust[1:])
        for text in rust:
            end = text.split("fin ")[1].split("\n")[0].split(" ")[0] if "fin " in text else "nada"
            tail = "final=0:" not in text and end == "Completed"
            redone = "repetidos=0" not in text
            for key in (end, "con final" if tail else None, "con bloques repetidos" if redone else None): seen[key] = seen.get(key, 0) + 1
            seen["bloques"] = seen.get("bloques", 0) + ("\n" + text).count("\nc ")
        total += len(c.modes)
        failed += len(bad)
        if bad and failed <= a.detalle + len(bad): print("DIFERENCIA en %s (bloque %d): %s" % (c.name, c.block, "; ".join(bad)), flush=True)

try:
    with cf.ThreadPoolExecutor(a.jobs) as pool:
        waiting = set()
        for batch in batches():
            waiting.add(pool.submit(work, batch))
            while len(waiting) >= a.jobs + 1:
                done, waiting = cf.wait(waiting, return_when=cf.FIRST_COMPLETED)
                for d in done: account(d.result())
        for d in cf.as_completed(waiting): account(d.result())
finally: shutil.rmtree(root, ignore_errors=True)
seen.pop(None, None)
print("casos: %d, diferencias: %d (%s) en %.0f s" % (total, failed, ", ".join("%s %d" % kv for kv in sorted(seen.items())), time.time() - t0))
# Los bloques de un plano se aceptan suponiendo la matriz del anterior: cuántos depende de la carrera, pero tantos como en Rust.
mine, theirs, blocks = (seen.get(k, 0) for k in ("plano: repetidos en Blood", "plano: repetidos en Rust", "plano: bloques"))
if mine > (theirs + blocks) // 2:
    print("Blood repite %d de los %d bloques de los planos, y Rust %d" % (mine, blocks, theirs)); failed += 1
sys.exit(1 if failed or not total else 0)
