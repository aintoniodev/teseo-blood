"""Compara con Rust las páginas de contenido enorme: la escena que se construye mientras se infla el contenido y el dibujo en
flujo, por tamaños, por ajustes y con los hilos entorpecidos a propósito.

    python3 -I comparar/flujo.py BLOOD REFERENCIA REFERENCIA-INTERP [--todo] [--solo escenas|medidas|tablas|ajustes|paginas|arena|hostil|caidas]
                                 [--lado N] [--semilla N] [--parte I/N] [--caso NOMBRE]

BLOOD es `comparar` compilado; las referencias, `comparar/referencia-fastr` y `comparar/referencia-interp`. Se comparan los bytes
de la imagen, el texto del error y si la página se coge o no en flujo. Con 1, 2 y todos los hilos, y varias veces cada caso con
retrasos en el que infla y en un intérprete y con pausas al azar donde los hilos se cruzan. Un vigilante mata al proceso que no
dice nada en CALLADO segundos y lo cuenta como cuelgue. `--parte I/N` corre solo uno de cada N PDF, para repartir la prueba; `--caso` deja solo los de
`ajustes` y `paginas` cuyo nombre lleva eso.

Se compara también por dónde fue cada página: el camino que la dibujó y, en el flujo, si la respuesta es del lector directo, si pintó
encima un final y cuántos bloques repitió. En serie y con hilos no se repiten los mismos bloques, tampoco en Rust: uno se compara con
uno, y varios con varios, sin mirar cuántos, que cambia de una vez a otra. Cada PDF pequeño va por el lector general, por el directo con los bloques de siempre y por el directo con
bloques pequeños y permiso para dejar un final desde el primer byte.
"""
import collections
import concurrent.futures
import hashlib
import os
import random
import re
import select
import shutil
import subprocess
import sys
import tempfile
import zlib

AQUI = os.path.dirname(os.path.abspath(__file__))
ARENA = "/tmp/teseo-blood/arena/pdf-arena/out"
HOSTIL = "/tmp/teseo-blood/corpus/hostil"
TANDA = 3
CALLADO = 90 if "--todo" not in sys.argv else 400
MEGA = 1 << 20
HILOS = ("1", "2", None)
RAIZ = os.environ.get("TESEO_RAIZ", os.path.normpath(os.path.join(AQUI, "../..")))
LETRAS = os.path.join(RAIZ, "assets/liberation-sans/LiberationSans-Regular.ttf")


class Pdf:
    """Una página con varios flujos de contenido ya comprimidos: (diccionario, bytes)."""

    def __init__(self, flujos, pagina="/MediaBox [0 0 200 200]", recursos="", raiz="", objetos=()):
        self.flujos, self.pagina, self.recursos, self.raiz, self.objetos = flujos, pagina, recursos, raiz, dict(objetos)

    def escribe(self, path):
        with open(path, "wb") as f:
            offsets = {}

            def pon(n, texto, datos=None):
                offsets[n] = f.tell()
                f.write(b"%d 0 obj\n%s\n" % (n, texto.encode()))
                if datos is not None:
                    f.write(b"stream\n")
                    f.write(datos)
                    f.write(b"\nendstream\n")
                f.write(b"endobj\n")

            f.write(b"%PDF-1.7\n")
            pon(1, "<< /Type /Catalog /Pages 2 0 R %s >>" % self.raiz)
            pon(2, "<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
            ids = " ".join("%d 0 R" % (20 + i) for i in range(len(self.flujos)))
            pon(3, "<< /Type /Page /Parent 2 0 R %s /Resources << %s >> /Contents [%s] >>" % (self.pagina, self.recursos, ids))
            for n, texto in self.objetos.items():
                if isinstance(texto, tuple):
                    pon(n, "<< %s /Length %d >>" % (texto[0], len(texto[1])), texto[1])
                else:
                    pon(n, texto)
            for i, (dic, datos) in enumerate(self.flujos):
                pon(20 + i, "<< %s /Length %d >>" % (dic, len(datos)), datos)
            xref, top = f.tell(), max(offsets) + 1
            f.write(b"xref\n0 %d\n0000000000 65535 f \n" % top)
            for n in range(1, top):
                f.write(b"%010d 00000 %s \n" % (offsets.get(n, 0), b"n" if n in offsets else b"f"))
            f.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (top, xref))


FLATE = "/Filter /FlateDecode"
FUENTES = "/Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> /F2 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >> >>"


# T1 y T2 llevan el mismo programa con otras anchuras; T0 es de códigos de dos bytes, y Ti no va incrustada: esas dos no las lee el directo.
INCRUSTADAS = ("/Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> /F2 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >> "
               "/T1 << /Type /Font /Subtype /TrueType /BaseFont /Una /Encoding /WinAnsiEncoding /FontDescriptor 16 0 R >> "
               "/T2 << /Type /Font /Subtype /TrueType /BaseFont /Otra /Encoding /MacRomanEncoding /FirstChar 65 /LastChar 70 /Widths [500 300.5 0 900 -20 700] /FontDescriptor 16 0 R >> "
               "/T0 << /Type /Font /Subtype /Type0 /BaseFont /Una /Encoding /Identity-H /DescendantFonts [<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Una /CIDToGIDMap /Identity /DW 600 /FontDescriptor 16 0 R >>] >> "
               "/Ti << /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >> >>")


def con_letras():
    with open(LETRAS, "rb") as f:
        return {16: "<< /Type /FontDescriptor /FontName /Una /Flags 32 /FontFile2 17 0 R >>", 17: ("", f.read())}


def comprime(texto, nivel=0):
    return FLATE, zlib.compress(texto if isinstance(texto, bytes) else texto.encode(), nivel)


def n(x):
    return ("%.3f" % x).rstrip("0").rstrip(".") or "0"


# ---------------------------------------------------------------- operaciones

def color(r, op="rg"):
    return "%s %s %s %s" % (n(r.random()), n(r.random()), n(r.random()), op)


def op_rect(r):
    return "%s %s %s %s re f" % (n(r.uniform(-5, 200)), n(r.uniform(-5, 200)), n(r.uniform(.05, 6)), n(r.uniform(.05, 6)))


def op_poligono(r):
    x, y = r.uniform(0, 200), r.uniform(0, 200)
    out = ["%s %s m" % (n(x), n(y))]
    out += ["%s %s l" % (n(x + r.uniform(-8, 8)), n(y + r.uniform(-8, 8))) for _ in range(r.randint(2, 6))]
    return " ".join(out) + r.choice([" f", " h f*", " f*", " h f"])


def op_curva(r):
    x, y = r.uniform(0, 200), r.uniform(0, 200)
    p = [n(v + r.uniform(-12, 12)) for v in (x, y) * 3]
    # Trazar una curva cuesta milisegundos, también en Rust: van pocas.
    return "%s %s m %s c %s" % (n(x), n(y), " ".join(p), r.choice(["f", "h f*"] * 9 + ["S", "s"]))


def op_trazo(r):
    x, y = r.uniform(0, 200), r.uniform(0, 200)
    out = "%s %s m %s %s l" % (n(x), n(y), n(x + r.uniform(-20, 20)), n(y + r.uniform(-20, 20)))
    if r.random() < .3:
        out = "%s w %d j %d J %s" % (n(r.choice([0, .1, .5, 1, 3])), r.randrange(3), r.randrange(3), out)
    if r.random() < .15:
        # Y se quitan: con guiones en todo lo que viene detrás, dibujar cuesta decenas de veces más, también en Rust.
        return r.choice(["[3 2] 0 d ", "[] 0 d ", "[1] 0.5 d "]) + out + " S [] 0 d"
    return out + " S"


def op_marco(r):
    return "%s w %s %s %s %s re S" % (n(r.choice([.2, .7, 1.5])), n(r.uniform(0, 190)), n(r.uniform(0, 190)), n(r.uniform(.5, 15)), n(r.uniform(.5, 15)))


def op_letras(r):
    palabra = "".join(r.choice("abcdefgABCDEFG xyz.,019") for _ in range(r.randint(1, 9)))
    return "BT /%s %s Tf %s %s Td (%s) Tj ET" % (r.choice(["F1", "F2"]), n(r.choice([.6, 1, 3, 8, 14])), n(r.uniform(0, 180)), n(r.uniform(0, 190)), palabra)


def op_q(r):
    return "q %s 0 0 %s %s %s cm %s %s Q" % (n(r.uniform(.3, 2)), n(r.uniform(.3, 2)), n(r.uniform(-9, 9)), n(r.uniform(-9, 9)), color(r), op_rect(r))


SUELTAS = (op_rect, op_rect, op_poligono, op_curva, op_trazo, op_marco, op_letras, op_q)


# Sin `cm`: si un corte cae dentro de un `q … cm … Q`, el lector general deja la página, y el caso solo compararía negativas.
SIN_MATRIZ = tuple(f for f in SUELTAS if f is not op_q)


def mezcla(r, cuantas, cuales=SUELTAS):
    out = []
    for _ in range(cuantas):
        if r.random() < .2:
            out.append(color(r, r.choice(["rg", "RG"])))
        out.append(r.choice(cuales)(r))
    return out



class Azar:
    """Un contenido al azar con lo que admite el directo: el generador de `src/render/fast/stream/direct_tests.rs`."""

    def __init__(self, r, estado, raro, sintaxis, letras=("F1", "F2")):
        self.r, self.estado, self.raro, self.sintaxis, self.letras = r, estado, raro, sintaxis, letras
        self.out, self.cortes, self.largo = ["/F1 10 Tf "], [], 10
        self.niveles, self.en_texto, self.en_trazado, self.solo_re = [False], False, False, True
        self.suelto = r.random() < .25
        for _ in range(100 + r.randrange(900)):
            self.pieza()

    def num(self, a, b):
        v = self.r.uniform(a, b)
        return self.r.choice([str(round(v)), "%.1f" % v, "%.3f" % v, ("%.2f" % v).replace("0.", ".") if abs(v) < 1 else "%.2f" % v, "+%.2f" % v if v >= 0 else "%.2f" % v, "%.2f" % v])

    def op(self, texto):
        if not set("(<[") & set(texto):
            self.cortes += [self.largo + i + 1 for i, c in enumerate(texto) if c == " "]
        self.pon(texto + (" " if self.r.random() < .8 else "\n"))

    def pon(self, texto):
        self.out.append(texto)
        self.largo += len(texto)
        self.cortes.append(self.largo)

    def punto(self):
        return self.num(-20, 220) + " " + self.num(-20, 170)

    def trazado(self):
        r, p = self.r, self.punto
        if not self.en_trazado or r.random() < .2:
            self.solo_re = self.solo_re or not self.en_trazado
            if r.random() < .6:
                texto = "%s %s %s re" % (p(), self.num(2, 80), self.num(2, 60))
            else:
                self.solo_re, texto = False, "%s m %s l" % (p(), p())
            self.en_trazado = True
            return self.op(texto)
        self.solo_re = False
        k = r.randrange(40)
        if k < 2:
            self.op("%s %s %s c" % (p(), p(), p()))
        elif k == 2:
            self.op("%s %s v" % (p(), p()))
        elif k < 5:
            self.op("%s %s y" % (p(), p()))
        elif k < 7:
            self.op("h")
        elif k < 15:
            self.op(p() + " l" + "".join(r.choice([" ", "\n", "\r\n", "  ", " %l\n", "\t"]) + p() + " l" for _ in range(1 + r.randrange(6))))
        else:
            self.op(p() + " l")

    def pinta(self):
        todo = (self.solo_re and not any(self.niveles)) or (self.suelto and self.r.random() < .03)
        self.op(self.r.choice("f F f* S s B B* b b* n".split() if todo else "f F f* n".split()))
        self.en_trazado = False

    def color(self):
        a, b, c, d = (self.num(0, 1) for _ in range(4))
        k = self.r.randrange(40)
        lista = [(4, "%s %s %s RG" % (a, b, c)), (6, a + " g"), (8, a + " G"), (10, "%s %s %s %s k" % (a, b, c, d)), (12, "%s %s %s %s K" % (a, b, c, d)), (14, "/DeviceRGB cs %s %s %s sc" % (a, b, c)),
                 (16, "/DeviceGray CS %s SC" % a), (18, "/DeviceCMYK cs %s %s %s %s scn" % (a, b, c, d)), (19, "/DeviceRGB CS")] + ([(20, "%s %s %s scn" % (a, b, c)), (21, a + " SCN")] if self.suelto else [])
        self.op(next((t for tope, t in lista if k < tope), "%s %s %s rg" % (a, b, c)))

    def estilo(self):
        r = self.r
        k = r.randrange(7)
        if k == 3 and r.random() < .3:
            self.niveles[-1] = True
            return self.op("[%s %s] %s d" % (self.num(1, 9), self.num(1, 9), self.num(0, 4)))
        self.op(["%d J" % r.randrange(3), "%d j" % r.randrange(3), self.num(1, 12) + " M", "[] 0 d", "[] 0 d", self.num(0, 2) + " i /Perceptual ri", self.num(.3, 6) + " w"][k])

    def guarda(self):
        if len(self.niveles) > 1 and self.r.random() < .5:
            self.niveles.pop()
            self.op("Q")
        elif len(self.niveles) < 7:
            self.niveles.append(self.niveles[-1])
            self.op("q")

    def matriz(self):
        k, e = self.r.randrange(3), self.num(.5, 1.5)
        if k == 2 and self.r.random() < .3:
            self.niveles[-1] = True
            return self.op(".9 .3 -.3 .9 %s 0 cm" % self.num(-10, 10))
        self.op(["1 0 0 1 %s %s cm" % (self.num(-30, 30), self.num(-30, 30)), "%s 0 0 %s 0 0 cm" % (e, e), "1 0 0 -1 0 %s cm" % self.num(100, 150)][k])

    def cadena(self):
        k = self.r.randrange(9 if self.sintaxis else 5)
        return ["(a\\(b\\)c\\101 x)", "<48 656C6c6F2>", "(line\nbreak)", "(Teseo %d)" % self.r.randrange(1000), "(ABC %d)" % self.r.randrange(1000), "(0 0 200 150 re f\n0 g S % f )",
                "(a (b (0 0 m f) c) re f \\) n \\( h % (x) S )", "(% 1 0 0 rg\r\n0 0 9 9 re f)", "( l f S n re h \\\n f g G w )"][k]

    def texto(self):
        r = self.r
        if not self.en_texto:
            self.en_texto = True
            self.op("BT")
        k = r.randrange(10)
        if k == 9:
            self.en_texto = False
            return self.op("ET")
        if k < 4:
            return self.op(r.choice([self.num(-1, 3) + " Tc", self.num(-1, 5) + " Tw", self.num(50, 150) + " Tz", self.num(5, 20) + " TL", self.num(-3, 3) + " Ts", "%d Tr" % (0 if r.random() < .8 else 3),
                                     "/%s %s Tf" % (r.choice(self.letras), self.num(4, 24)), "/%s %s Tf" % (self.letras[0], self.num(6, 14))]))
        t = self.cadena()
        self.op(r.choice(["%s Td %s Tj" % (self.punto(), t), "%s %s TD" % (self.num(-5, 30), self.num(-20, 5)), "1 0 0 1 %s Tm" % self.punto(), "T*", "[%s -%d (x) 200 %s] TJ" % (t, r.randrange(400), t), t + " '",
                          "%s %s %s \"" % (self.num(0, 2), self.num(0, 1), t), t + " Tj", t + " Tj"]))

    def pieza(self):
        r = self.r
        k = r.randrange(100)
        if self.raro and k < 1:
            self.op(r.choice(["W n", "W* n", "/A gs", "2 Tr", "/Missing Do", "1 0 0 1 0 0 d1"]))
        elif k < 35:
            self.trazado()
        elif k < 50:
            self.pinta()
        elif k < 60:
            self.color()
        elif k < 65:
            self.guarda()
        elif k < 68:
            self.matriz()
        elif k < 74:
            self.estilo()
        elif k < 96:
            self.texto()
        else:
            self.op(r.choice(["/Tag BMC", "EMC", "/Tag /Props BDC", "/Tag MP", "/Tag /Props DP"]))
        if self.sintaxis and r.random() < .04:
            self.pon(r.choice(["% 1 0 0 rg 0 0 200 150 re f ", "% ( sin cerrar 0 g 10 10 90 90 re f ", "%q 3 w 0 0 m 200 150 l S Q ) ", "% <AB 0 0 200 150 re f "]) + r.choice("\r\n"))
        if self.estado and r.random() < .25:
            r.choice([self.guarda, self.matriz, self.estilo, self.color, self.texto])()

    def flujos(self, estropea):
        """El contenido, partido entre piezas; con `estropea`, tocado: entonces la página puede no valer."""
        r, t = self.r, "".join(self.out).encode()
        en = sorted({r.choice(self.cortes) for _ in range(r.randrange(4))} - {0, len(t)}) if self.cortes else []
        como = r.randrange(5) if estropea else -1
        at = r.randrange(len(t))
        if como == 0:
            t = t[:at]
        elif como == 1:
            t = t[:at] + r.choice([b"] ", b"(open ", b"<4G> ", b"/ ", b"1 2 re ", b"{ ", b"Q Q Q "]) + t[at:]
        elif como == 3:
            t += b" 1 2 3"
        elif como == 4:
            t = t[:at] + r.choice([b"(", b")", b"[", b"]", b"<", b">", b"%", b"/"]) + t[at + 1:]
        if como in (0, 1, 3, 4):
            en = []
        partes = [comprime(t[a:b]) for a, b in zip([0] + en, en + [len(t)])]
        if como == 2:
            dic, d = partes[-1]
            i = 2 + r.randrange(len(d) - 2)
            partes[-1] = (dic, d[:i] + bytes([d[i] ^ 0x5A]) + d[i + 1:])
        return partes, como == 2


def rejilla(r, lado, paso, hueco=.25, w=".1", vertices=False):
    """Un solo trazado con lado×lado rectángulos en filas, que cruza muchos bloques."""
    out = [w + " w 0.2 0.4 0.6 RG"]
    for j in range(lado):
        y = n(1 + j * paso)
        for i in range(lado):
            x = 1 + i * paso
            if vertices:
                a, b, c, d = x, 1 + j * paso, x + paso - hueco, 1 + j * paso + paso - hueco
                out.append("%s %s m %s %s l %s %s l %s %s l %s %s l h" % (n(a), n(b), n((a + c) / 2), n(b), n(c), n(b), n(c), n(d), n(a), n(d)))
            else:
                out.append("%s %s %s %s re" % (n(x), y, n(paso - hueco), n(paso - hueco)))
    return out + ["S"]


def serpiente(cuantos):
    """Vértices que van y vienen por filas: un relleno enorme que casi no se cruza, porque cruzarlo cuesta segundos."""
    return ["%s %s l" % (n((k % 128 if k // 128 % 2 else 127 - k % 128) * 1.5 + k % 7 * .1), n(k // 128 * 1.5 + k % 5 * .2)) for k in range(cuantos)]


def hasta(texto, bytes_):
    """Rellena con comentarios hasta que el texto ocupe `bytes_`, sin que se note en el dibujo."""
    falta = bytes_ - len(texto) - 1
    if falta <= 0:
        return texto
    linea = b"%" + bytes(random.Random(7).choices(range(33, 126), k=997)) + b"\n"
    return texto + b"\n" + (linea * (falta // len(linea) + 1))[: max(falta - 1, 0)] + b"\n"


def junta(ops):
    return ("\n".join(ops) + "\n").encode()


def rala(ops):
    """`ops` con un comentario detrás de cada una: tantos bloques como si fueran cuatro veces más, y poco que dibujar."""
    r = random.Random(9)
    return "\n".join(o + " %" + "relleno-" * r.randrange(8, 24) for o in ops).encode() + b"\n"


def rompe(par, donde, como):
    """Un flujo estropeado hacia `donde` (de 0 a 1)."""
    dic, d = par
    at = int(len(d) * donde)
    if como == "cortado":
        return dic, d[:at]
    if como == "basura":
        return dic, d[:at] + bytes((b ^ 0x5A) for b in d[at:at + 64]) + d[at + 64:]
    return dic, d[:-4] + b"\0\0\0\0"


# ---------------------------------------------------------------- casos

def casos_ajustes(todo, semilla):
    """(nombre, Pdf, lado, operaciones mínimas, mínimas pronto, bloque pequeño, si su Flate está estropeado): contenidos pequeños que van por el flujo con los ajustes bajos."""
    r = random.Random(semilla)
    out = []

    def pon(nombre, flujos, lado=200, minimo=0, pronto=0, chico=0, roto=False, **kw):
        kw.setdefault("recursos", FUENTES + " /ExtGState << /A << /ca 0.5 >> /B << /ca 1 >> >> /ColorSpace << /C /DeviceRGB >> /XObject << /X 15 0 R >>")
        out.append((nombre, Pdf(flujos, **kw), lado, minimo, pronto, chico or (700, 3000, 20000, 65536)[len(out) % 4], roto))

    base = lambda k, cuales=SUELTAS: mezcla(r, k, cuales)
    veces = 6 if todo else 1
    for v in range(veces):
        pon("mezcla %d" % v, [comprime(junta(base(30000)), 1)], r.choice([90, 200, 517]))
        for nombre, cual in (("rectángulos", op_rect), ("polígonos", op_poligono), ("curvas", op_curva), ("trazos", op_trazo), ("marcos", op_marco), ("letras", op_letras), ("q y Q", op_q)):
            pon("solo %s %d" % (nombre, v), [comprime(rala(base(7000, (cual,))), 1)], r.choice([90, 200, 517]))
        partes = rala(base(7000, SIN_MATRIZ))
        cortes = sorted(r.randrange(len(partes)) for _ in range(4))
        # Los flujos se parten por donde caiga: una pieza no cruza la frontera.
        pon("varios flujos partidos por donde caiga %d" % v, [comprime(partes[a:b], 1) for a, b in zip([0] + cortes, cortes + [len(partes)])])
        trozos = [rala(base(1500, SIN_MATRIZ)) for _ in range(5)]
        pon("varios flujos enteros %d" % v, [comprime(t, 1) for t in trozos])
    # Un trazado abierto que cruza bloques.
    pon("rejilla de un trazado", [comprime(junta(base(500, (op_rect,)) + rejilla(r, 330, .6)), 1)], 400)
    pon("rejilla con vértices de más", [comprime(junta(rejilla(r, 230, .85, vertices=True) + base(200, (op_rect,))), 1)], 300)
    pon("rejilla rellena", [comprime(junta(rejilla(r, 330, .6)[:-1] + ["f"]), 1)])
    pon("rejilla con guiones", [comprime(junta(["[1 1] 0 d"] + rejilla(r, 330, .6)), 1)])
    pon("rejilla girada", [comprime(junta(["0.9 0.1 -0.1 0.9 0 0 cm"] + rejilla(r, 330, .6)), 1)])
    pon("rejilla que cambia de matriz", [comprime(junta(rejilla(r, 330, .3)[:-1] + ["2 0 0 2 0 0 cm"] + rejilla(r, 330, .3)[1:]), 1)])
    pon("rejilla y otra cosa en su trazado", [comprime(junta(rejilla(r, 330, .6)[:-1] + ["5 5 m 9 9 l 3 8 l h S"]), 1)])
    pon("rejilla sin pintar", [comprime(junta(base(3000) + rejilla(r, 330, .6)[:-1] + ["n"] + base(3000)), 1)])
    pon("rejilla abierta hasta el final", [comprime(junta(base(3000) + rejilla(r, 330, .6)[:-1]), 1)])
    pon("rejilla B", [comprime(junta(rejilla(r, 330, .6)[:-1] + ["B"]), 1)])
    pon("dos rejillas", [comprime(junta(rejilla(r, 300, .6) + [color(r, "RG")] + rejilla(r, 300, .62, w=".3")), 1)], 400)
    pon("polilínea enorme", [comprime(junta(base(2000, (op_rect,)) + ["0 0 m"] + ["%s %s l" % (n(r.uniform(0, 200)), n(r.uniform(0, 200))) for _ in range(90000)] + ["S"]), 1)])
    pon("relleno de 16384 puntos", [comprime(junta(["0 0 m"] + serpiente(16383) + ["f"]), 1)])
    pon("relleno de 16385 puntos", [comprime(junta(["0 0 m"] + serpiente(16384) + ["f"]), 1)])
    # Lo que se hereda de un bloque a otro.
    for nombre, antes in (("guiones", "[4 2 1] 1 d 1.5 w"), ("matriz", "0.7 0.1 -0.2 1.1 12 7 cm"), ("color", ".9 .1 .3 rg .2 .8 .4 RG"), ("uniones", "3 w 1 j 2 J 3 M"),
                          ("cmyk", "0.1 0.5 0.2 0.1 k 0.7 0 0 0.2 K"), ("espacio", "/C cs /C CS 0.2 0.4 0.9 scn 0.9 0.1 0.1 SCN"), ("letra", "BT /F1 11 Tf 2 Tc 80 Tz 3 Ts ET"),
                          ("q sin cerrar", "q q .5 0 0 .5 9 9 cm .1 .2 .9 rg")):
        solo = [op_rect(r) if k % 3 else op_trazo(r).split(" S")[0].split("w ")[-1] + " S" for k in range(8000)]
        pon("heredado: " + nombre, [comprime(rala([antes] + solo), 1)])
        pon("heredado a media página: " + nombre, [comprime(rala(solo[:4000] + [antes] + solo[4000:]), 1)])
    pon("letra heredada", [comprime(junta(["/F1 6 Tf"] + ["BT %s %s Td (hola) Tj ET" % (n(r.uniform(0, 190)), n(r.uniform(0, 190))) for _ in range(12000)]), 1)])
    pon("BT abierto en los cortes", [comprime(junta(["BT /F1 5 Tf"] + ["1 0 0 1 %s %s Tm (abc \\) \\( d) Tj" % (n(r.uniform(0, 190)), n(r.uniform(0, 190))) for _ in range(12000)] + ["ET"]), 1)])
    # Lo que obliga a volver al camino general, tras un buen principio.
    bueno = base(7000, SIN_MATRIZ)
    for nombre, malo in (("recorte", "0 0 50 50 re W n"), ("recorte a medias", "q 5 5 60 60 re W n 0 0 90 90 re f Q"), ("alfa", "/A gs"), ("alfa 1", "/B gs"), ("imagen", "/X Do"),
                         ("imagen en línea", "q 20 0 0 20 5 5 cm BI /W 2 /H 2 /CS /G /BPC 8 ID abcd EI Q"), ("Q de más", "Q"), ("desconocido", "1 2 zz"), ("BX", "BX 1 2 zz EX"),
                         ("cadena abierta", "(sin cerrar"), ("comentario", "% hasta el final"), ("matriz sin inversa", "0 0 0 0 5 5 cm"), ("matriz enorme", "1e30 0 0 1e30 0 0 cm"),
                         ("faltan operandos", "3 re"), ("letra que no hay", "BT /F9 5 Tf (a) Tj ET"), ("diccionario roto", "<< /a "), ("invisible", "BT /F1 9 Tf 3 Tr (abc) Tj ET"),
                         ("recorte de texto", "BT /F1 9 Tf 7 Tr 20 20 Td (abc) Tj ET"), ("texto trazado", "BT /F1 19 Tf 1 Tr 20 20 Td (abc) Tj ET"), ("nada", "")):
        pon("tras un buen principio: " + nombre, [comprime(rala(bueno) + junta([malo]) + rala(bueno[:4000]), 1)])
        pon("al final: " + nombre, [comprime(rala(bueno) + junta([malo]), 1)])
        if todo:
            pon("al principio: " + nombre, [comprime(junta([malo]) + rala(bueno), 1)])
    # El directo lo deja y lo dibuja el general, desde el principio: `BX` está al empezar, a la mitad o al final, con lo pintado ya en las bandas.
    for nombre, cual in (("rectángulos", op_rect), ("polígonos", op_poligono), ("marcos", op_marco), ("letras", op_letras)):
        for donde in (0, 2000, 4000):
            solo = base(4000, (cual,))
            pon("vuelve al general: %s, en %d" % (nombre, donde), [comprime(rala(solo[:donde] + ["BX 1 2 zz EX"] + solo[donde:]), 1)], (200, 90, 517)[donde // 2000])
    entero = comprime(rala(bueno), 1)
    for como in ("cortado", "basura", "suma mala"):
        pon("flate " + como, [rompe(entero, .6, como)], roto=True)
        pon("flate %s y otro detrás" % como, [rompe(entero, .6, como), comprime(junta(base(3000)), 1)], roto=True)
        pon("flate %s el segundo" % como, [comprime(junta(base(9000)), 1), rompe(entero, .3, como)], roto=True)
    pon("flujo vacío", [comprime(b"")])
    pon("flujo vacío entre dos", [entero, comprime(b""), comprime(junta(base(3000, SIN_MATRIZ)), 1)])
    pon("sin flujos", [])
    pon("pocas operaciones, con mínimo", [comprime(junta(base(4000)), 1)], minimo=20000)
    pon("justo las operaciones", [comprime(junta(base(20000, (op_rect,))), 1)], minimo=20000)
    pon("una menos", [comprime(junta(base(19999, (op_rect,))), 1)], minimo=20000)
    # Con comentarios no valdría: dentro de uno no se corta.
    sin_pintar = b"1 w\n" * (6 * MEGA // 4)
    pon("pocas en los primeros bloques", [comprime(junta(base(400, (op_rect,))) + sin_pintar + junta(base(8000, (op_rect,))), 1)], pronto=1000)
    pon("mil en los primeros bloques", [comprime(junta(base(1000, (op_rect,))) + sin_pintar + junta(base(8000, (op_rect,))), 1)], pronto=1000)
    for nombre, pagina in (("grupo", "/MediaBox [0 0 200 200] /Group << /S /Transparency /I true >>"), ("girada", "/MediaBox [0 0 200 90] /Rotate 90"), ("desplazada", "/MediaBox [-50 20 150 260]"),
                           ("estrecha", "/MediaBox [0 0 200 3]"), ("alta", "/MediaBox [0 0 3 200]"), ("sin área", "/MediaBox [0 0 0 0]"), ("recortada", "/MediaBox [0 0 200 200] /CropBox [30 40 90 170]")):
        pon("página " + nombre, [entero], pagina=pagina)
    pon("con capas", [entero], raiz="/OCProperties << /OCGs [] /D << >> >>")
    for lado in (1, 15, 16, 17, 33, 992) + ((2000,) if todo else ()):
        pon("lado %d" % lado, [entero], lado)
    # Letras incrustadas: las dibuja el directo, con sus contornos.
    con = dict(recursos=INCRUSTADAS + " /ExtGState << /A << /ca 0.5 >> /M << /BM /Difference >> >> /XObject << /X 15 0 R >> /Properties << /capa 18 0 R >>",
               objetos={**con_letras(), 15: ("/Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 8", b"\x20\xf0\x90\x40"), 18: "<< /Type /OCG /Name (capa) >>"})

    def letra(r, cuales=("T1", "T2", "F1", "T1")):
        t = "".join(r.choice(list("ABCDEFabc xyz.") + ["\\341", "\\361"]) for _ in range(r.randint(1, 9)))
        return "BT /%s %s Tf %s %s Td (%s) Tj ET" % (r.choice(cuales), n(r.choice([.1, .6, 1, 3, 8, 14, 40])), n(r.uniform(0, 180)), n(r.uniform(0, 190)), t)

    letras = lambda k: [x for o in base(k, SIN_MATRIZ) for x in (o, letra(r))]
    dibujo = rala(letras(3000))
    corto = rala(letras(600))
    pon("letras incrustadas", [comprime(dibujo, 1)], **con)
    pon("letras incrustadas a 992", [comprime(dibujo, 1)], 992, **con)
    pon("letras diminutas muy separadas", [comprime(junta(["BT /%s 0.1 Tf 20 100 Td [(A) -1000000 (B)] TJ ET" % f for f in ("T1", "F1") * 1500]), 1)], **con)
    pon("letra que no va incrustada", [comprime(corto + junta(["BT /Ti 9 Tf (abc) Tj ET"]), 1)], **con)
    # Un final que el directo no sabe leer: lo pinta el general encima.
    dos_bytes = "BT /T0 40 Tf 45 70 Td <002400250026> Tj 0 -30 Td <004400450046> Tj ET"
    for nombre, final in (("letras de dos bytes y recorte", "q 1 1 1 rg 40 30 100 100 re f q 50 40 60.5 50.5 re W n 0.6 0 0.2 rg %s Q 0 0 0 rg BT /T0 1 Tf 28 28 -28 28 100 100 Tm <0024> Tj ET Q" % dos_bytes),
                          ("transparencia", "q /A gs 0 .6 0 rg 20 20 150 90 re f Q"), ("imagen", "q 90 0 0 90 20 20 cm /X Do Q"), ("imagen en línea", "q 90 0 0 70 5 5 cm BI /W 2 /H 2 /CS /G /BPC 8 ID abcd EI Q"),
                          ("mezcla", "q /M gs 0 1 1 rg 60 60 120 120 re f Q"), ("texto que recorta", "q BT /T1 90 Tf 7 Tr 20 20 Td (ABC) Tj ET 1 0 0 rg 0 0 200 60 re f Q"), ("texto trazado", "BT /T2 60 Tf 1 Tr 20 90 Td (ABC) Tj ET"),
                          ("dentro de contenido marcado", "/Span BMC q 40 30 100 100 re W n %s EMC Q EMC /P BMC" % dos_bytes), ("error dentro", "q 0 0 9 9 re W n 3 re Q"), ("Q de más dentro", "q 0 0 99 99 re W n 0 0 90 90 re f Q Q 5 5 9 9 re f"),
                          ("cadena abierta", "q 0 0 99 99 re W n Q (abc"), ("trazo con guiones", "q 0 0 150 150 re W n 5 w [9 4] 2 d 10 10 m 190 150 l S Q")):
        for sitio, detras in (("al final", []), ("a mitad", base(500))):
            pon("final %s: %s" % (sitio, nombre), [comprime(corto + junta([final] + detras), 1)], **con)
    # El final hereda el estado de lo de antes, que no se pinta en él: matriz, colores, trazo, texto y fuente.
    for nombre, antes in (("matriz", "0.7 0.1 -0.2 1.1 12 7 cm"), ("colores", ".9 .1 .3 rg .2 .8 .4 RG"), ("espacios", "/DeviceCMYK cs /DeviceRGB CS"), ("trazo", "3 w 1 j 2 J 3 M [7 3] 1 d"), ("letra", "/T2 30 Tf 2 Tc 80 Tz 3 Ts 5 Tw 12 TL"),
                          ("letra incluida", "/F1 30 Tf"), ("q cerrado", "q 2 0 0 2 0 0 cm /T1 9 Tf Q")):
        pon("final heredado: " + nombre, [comprime(corto + junta([antes, "q 5 5 185 185 re W n 10 10 90 90 re B 0.1 0.2 0.3 0.1 k BT 20 40 Td (ABC) Tj T* (CD) Tj ET 20 150 m 150 20 l S Q"]), 1)], **con)
    pon("final a mitad de un BT", [comprime(corto + junta(["BT /T1 20 Tf 20 60 Td (AB) Tj 2 Tr (CD) Tj ET"]), 1)], **con)
    # El final cabe hasta 1 MiB.
    for nombre, largo in (("justo", MEGA - 60), ("de más", MEGA + 600)):
        pon("final largo, " + nombre, [comprime(corto + b"q 0 0 150 150 re W n 0 0 90 90 re f Q\n" + b"1 w\n" * (largo // 4), 1)], **con)
    capas = "/OCProperties << /OCGs [18 0 R] /D << /OFF [18 0 R] >> >>"
    pon("capa apagada", [comprime(corto + junta(["/OC /capa BDC BT /T1 60 Tf 10 70 Td (CAB) Tj ET EMC"]), 1)], raiz=capas, **con)
    pon("capa apagada y final", [comprime(corto + junta(["/OC /capa BDC q %s Q EMC" % dos_bytes]), 1)], raiz=capas, **con)
    # El corte rápido no ve tan atrás: solo el fin del bloque delata que cayó dentro.
    relleno = "0 0 200 150 re f " * 4000
    pon("comentario larguísimo", [comprime(junta(["1 0 0 rg 9 9 20 20 re f % " + relleno, "60 60 20 20 re f"]), 1)])
    pon("cadena larguísima", [comprime(junta(["BT /F1 10 Tf 20 50 Td (%s) Tj ET 9 9 9 9 re f" % relleno]), 1)])
    for nombre, estado, raro, sintaxis, estropea in (("corriente", 0, 0, 0, 0), ("con estado", 1, 0, 0, 0), ("con lo que no se sabe", 1, 1, 0, 0), ("con cadenas y comentarios", 1, 0, 1, 0), ("estropeado", 1, 0, 0, 1)):
        for v in range(80 if todo else 12):
            suyo = random.Random("%d %s %d" % (semilla, nombre, v))
            partes, roto = Azar(suyo, estado, raro, sintaxis, ("F1", "F2", "T1", "T2")).flujos(estropea)
            pon("azar %s %d" % (nombre, v), partes, 96, chico=16 + suyo.randrange(1500), roto=roto, pagina="/MediaBox [0 0 200 150]", **con)
    return out


def casos_paginas(todo, semilla):
    """(nombre, función que da el Pdf, lado): a los dos lados de cada umbral de tamaño, por el camino de verdad."""
    r = random.Random(semilla + 1)
    out = []

    def pon(nombre, hace, lado=200):
        out.append((nombre, hace, lado))

    # Sin `q … cm … Q`: si la muestra del principio acaba dentro de uno, el lector general renuncia. Sin curvas ni trazos sueltos,
    # que a 992 px son segundos: van en los ajustes.
    texto = junta(mezcla(r, 26000, (op_rect, op_rect, op_poligono, op_marco, op_letras)))
    rectas = junta(mezcla(r, 26000, (op_rect, op_marco)))

    def de(bytes_, contenido=None, partes=1, **kw):
        # Sin comprimir de verdad, el comprimido ocupa lo que el texto más unos pocos bytes por bloque de 64 KB.
        def hace():
            t = hasta(contenido or texto, bytes_)
            paso = len(t) // partes + 1
            trozos, at = [], 0
            while at < len(t):
                fin = len(t) if at + paso >= len(t) else t.index(b"\n", at + paso) + 1
                trozos.append(comprime(t[at:fin]))
                at = fin
            return Pdf(trozos, **{"recursos": FUENTES, **kw})
        return hace

    pon("2 MB", de(2 * MEGA))
    pon("8 MB por debajo", de(8 * MEGA - 9000))
    pon("8 MB por encima", de(8 * MEGA + 9000))
    pon("32 MB por debajo", de(32 * MEGA - 9000))
    pon("32 MB por encima", de(32 * MEGA + 9000))
    pon("33 MB en tres flujos", de(33 * MEGA, partes=3))
    pon("33 MB con dos flujos de más de 16", de(33 * MEGA + 9000, rectas, partes=2))
    pon("33 MB con grupo", de(33 * MEGA, pagina="/MediaBox [0 0 200 200] /Group << /S /Transparency >>"))
    pon("33 MB con anotación", de(33 * MEGA, pagina="/MediaBox [0 0 200 200] /Annots [<< /Type /Annot /Subtype /Square /Rect [10 10 90 90] /AP << /N 15 0 R >> >>]",
                                  objetos={15: "<< /Type /XObject /Subtype /Form /BBox [0 0 80 80] /Length 0 >>\nstream\n\nendstream"}))
    pon("33 MB con recorte al final", de(33 * MEGA, texto + b"0 0 9 9 re W n 0 0 90 90 re f\n"))
    # Con comentarios de relleno el directo no sabe dónde cortar y lee el general; estas llevan órdenes que no pintan.
    nada = lambda largo: (b"1 w" + b" " * 60 + b"\n") * (largo // 64)
    letras = junta(["/T1 9 Tf"] + ["BT /%s %s Tf %s %s Td (ABCdef) Tj ET" % (r.choice(["T1", "T2", "F1"]), n(r.uniform(.2, 30)), n(r.uniform(0, 180)), n(r.uniform(0, 190))) for _ in range(9000)])
    final = b"q 20 20 120 120 re W n .8 .2 .1 rg 0 0 90 90 re f BT 9 100 Td (ABC) Tj ET Q\n"
    suyas = dict(recursos=INCRUSTADAS, objetos=con_letras())

    def acaba(cola, detras=b""):
        t = letras + texto
        return de(33 * MEGA, t + nada(33 * MEGA + 9000 - len(t) - len(cola) - len(detras)) + cola + detras, **suyas)

    pon("33 MB con letras incrustadas", acaba(b""))
    pon("33 MB con final", acaba(final))
    pon("33 MB con final a 992", acaba(final), 992)
    pon("33 MB con final de más de 1 MB", acaba(final, nada(MEGA + 90000)))
    pon("33 MB con final antes de 8 MB", de(33 * MEGA, letras + texto + final + nada(32 * MEGA), **suyas))
    pon("33 MB con letra que no va incrustada", acaba(b"BT /Ti 9 Tf 20 20 Td (abc) Tj ET\n"))
    pon("33 MB con capas", de(33 * MEGA, raiz="/OCProperties << /OCGs [] /D << >> >>"))
    pon("33 MB por el directo", de(33 * MEGA, texto + nada(33 * MEGA)))
    pon("33 MB por el directo en tres flujos", de(33 * MEGA, texto + nada(33 * MEGA), partes=3))
    pon("33 MB por el directo, a 992", de(33 * MEGA, texto + nada(33 * MEGA)), 992)

    def roto(como):
        def hace():
            p = de(33 * MEGA)()
            p.flujos[0] = rompe(p.flujos[0], .7, como)
            return p
        return hace

    pon("33 MB cortado", roto("cortado"))
    pon("33 MB con basura", roto("basura"))
    if todo:
        pon("16 MB por debajo", de(16 * MEGA - 9000))
        pon("16 MB por encima", de(16 * MEGA + 9000))
        pon("33 MB en veinte flujos", de(33 * MEGA, partes=20))
        pon("40 MB de texto de verdad", lambda: Pdf([comprime(junta(mezcla(random.Random(3), 1300000, (op_rect, op_rect, op_marco))))], recursos=FUENTES), 992)
        pon("rejilla de 33 MB", lambda: Pdf([comprime(junta(rejilla(random.Random(4), 1300, .15, .06, ".02") * 1))], recursos=FUENTES), 992)
        pon("33 MB suma mala", roto("suma mala"))
        pon("33 MB lado 992", de(33 * MEGA), 992)
    return out


# ---------------------------------------------------------------- ejecución

def lee(proc, avisa):
    """Los bloques `# k` de la salida, y qué pasó si no llegó al final: `colgado` o el código de salida."""
    datos = bytearray()
    while True:
        listo, _, _ = select.select([proc.stdout], [], [], CALLADO)
        if not listo:
            proc.kill()
            proc.wait()
            return datos, "colgado"
        trozo = os.read(proc.stdout.fileno(), 1 << 20)
        if not trozo:
            code = proc.wait()
            return datos, None if code == 0 else "código %d" % code
        datos += trozo


def parte(datos):
    out, at = [], 0
    while at < len(datos):
        fin = datos.index(b"\n", at)
        at = fin + 1
        if at >= len(datos) or b"\n" not in datos[at:at + 4096]:
            break
        fin = datos.index(b"\n", at)
        cabeza = bytes(datos[at:fin])
        at = fin + 1
        if cabeza.startswith(b"I "):
            largo = int(cabeza.split()[3])
            if at + largo + 1 > len(datos):
                break
            cabeza += b"\n" + bytes(datos[at:at + largo])
            at += largo + 1
        out.append(cabeza)
    return out


def corre(binario, lineas, tmp, entorno):
    """La respuesta de cada línea; si el proceso muere o se cuelga, se apunta en la que tenía entre manos y se sigue."""
    out = []
    while len(out) < len(lineas):
        with tempfile.NamedTemporaryFile("w", dir=tmp, delete=False) as f:
            f.write("".join(l + "\n" for l in lineas[len(out):]))
        path = f.name
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen([binario, "flujo", path], stdout=subprocess.PIPE, stderr=err, env=entorno)
            datos, mal = lee(proc, None)
            err.seek(0)
            queja = err.read()[:200]
        os.remove(path)
        out += parte(datos)
        if mal is None:
            break
        out.append(("MUERTE %s %r" % (mal, queja)).encode())
    return out + [b"FALTA"] * (len(lineas) - len(out))


def a_la_vez(tareas):
    """Los resultados de unas llamadas a `corre`, de tres en tres: cada proceso ya usa varios hilos."""
    with concurrent.futures.ThreadPoolExecutor(TANDA) as ex:
        return [f.result() for f in [ex.submit(corre, *t) for t in tareas]]


def entorno(hilos=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("TESEO_")}
    if hilos:
        e["TESEO_THREADS"] = hilos
    return e


def resumen(x):
    if not x.startswith(b"I "):
        return x[:200].decode("utf-8", "replace")
    cabeza, datos = x.split(b"\n", 1)
    return "%s %s" % (cabeza.decode(), hashlib.sha256(datos).hexdigest()[:12])


def distinto(rust, blood):
    if rust.startswith(b"I ") and blood.startswith(b"I ") and len(rust) == len(blood):
        a, b = rust.split(b"\n", 1)[1], blood.split(b"\n", 1)[1]
        malos = [i for i in range(len(a)) if a[i] != b[i]]
        if not malos:
            return "la misma imagen por otra ruta: Rust %s | Blood %s" % (resumen(rust), resumen(blood))
        return "%d bytes distintos, el primero en %d; máximo %d; Rust %s | Blood %s" % (len(malos), malos[0], max(abs(a[i] - b[i]) for i in malos), resumen(rust), resumen(blood))
    return "Rust %s | Blood %s" % (resumen(rust), resumen(blood))


def sin_repetidos(x):
    """La respuesta sin el número de bloques repetidos, que va al final de la cabecera."""
    cabeza, salto, datos = x.partition(b"\n")
    return re.sub(rb" repetidos=\d+$", b"", cabeza) + salto + datos


class Cuenta:
    def __init__(self):
        self.hechas, self.fallos, self.carreras, self.repartos = 0, [], 0, 0

    def compara(self, nombre, rust, blood, roto=False, hilos=1):
        """`roto`: contenido que no se acaba de inflar, leído con varios hilos. Ahí cuántos bloques se miran antes de parar, y si se dice
        que no se sabe leer o que se paró, depende de qué hilo llegue antes, también de una vez a otra en Rust. Que ninguno dibuje, no."""
        self.hechas += 1
        if roto and rust != blood and rust.startswith(b"N ") and blood.startswith(b"N "):
            self.carreras += 1
            return
        # La matriz que se supone en un bloque es la que dejó el último aceptado en ese momento: con hilos, cuántos se repiten depende de
        # la carrera, también en Rust de una vez a otra. Todo lo demás (imagen, camino y final) tiene que ser igual.
        if hilos > 1 and rust != blood and sin_repetidos(rust) == sin_repetidos(blood):
            self.repartos += 1
            return
        # Si muere la referencia, la muerte de los dos no es una coincidencia.
        if rust != blood or rust.startswith((b"MUERTE", b"FALTA")):
            self.falla("%s: %s" % (nombre, distinto(rust, blood)))

    def falla(self, texto):
        """Se dicen según salen, hasta un tope."""
        self.fallos.append(texto)
        if len(self.fallos) <= 40:
            print("FALLO " + texto, flush=True)


def vueltas(todo, semilla, k):
    """(hilos, retraso del que infla, retraso de un intérprete, semilla de pausas) de cada repetición del caso `k`.

    Sin `--todo`, cada caso pasa por un hilo, por ocho con pausas y por una de las otras cuatro, por turno."""
    fijas = [(1, 0, 0, 0), (2, 0, 0, 0), (8, 0, 0, 0), (8, 0, 0, semilla + 1), (4, 3000, 0, 0), (8, 0, 4000, 0)]
    if todo:
        fijas += [(h, p, i, s) for h in (3, 5, 14) for p, i, s in ((0, 0, semilla + h), (2000, 0, semilla + 2 * h), (0, 6000, 0), (0, 0, semilla + 3 * h))]
        return fijas
    return [fijas[0], fijas[3], (fijas[1], fijas[2], fijas[4], fijas[5])[k % 4]]


def planes(caso):
    """(modo, bloque, cola, divisor de los retrasos): cada PDF por el general, por el directo como siempre y con bloques pequeños."""
    return (("g", 524288, 8 * MEGA, 1), ("d", 524288, 8 * MEGA, 1), ("d", caso[5], 0, 20))


def ajustes(b, cuenta, todo, semilla, tmp, _lado):
    casos = [(k, *x) for k, x in enumerate(casos_ajustes(todo, semilla)) if k % b.partes == b.parte and b.caso in x[0]]
    rutas = collections.Counter()
    for base in range(0, len(casos), 16):
        lote = casos[base:base + 16]
        paths = []
        for k, (_, _, pdf, *_) in enumerate(lote):
            paths.append(os.path.join(tmp, "a%d.pdf" % k))
            pdf.escribe(paths[-1])

        def linea(k, plan, v):
            modo, bloque, cola, entre = plan
            return "\t".join(map(str, (paths[k], 1, lote[k][3], modo, v[0], lote[k][4], lote[k][5], v[1] // entre, v[2] // entre, v[3], bloque, cola)))

        pares = [(k, p) for k in range(len(lote)) for p in planes(lote[k][1:])]
        pasos = [(i, v) for i, (k, p) in enumerate(pares) for v in vueltas(todo, semilla, lote[k][0])[1 if p[0] == "g" and not todo else 0:]]
        medio = len(pasos) // 2
        uno, varios, blood, mas = a_la_vez([(b.fastr, [linea(k, p, (h, 0, 0, 0)) for k, p in pares], tmp, entorno()) for h in (1, 8)]
                                           + [(b.blood, [linea(*pares[i], v) for i, v in trozo], tmp, entorno()) for trozo in (pasos[:medio], pasos[medio:])])
        for i, (k, p) in enumerate(pares):
            for x in (uno[i], varios[i]):
                cabeza = x.split(b"\n", 1)[0].decode("utf-8", "replace").split(" ")
                rutas[" ".join([p[0], cabeza[0]] + [c if not c.startswith("repetidos=") else "repetidos" for c in cabeza[4 if cabeza[0] == "I" else 1:] if c != "repetidos=0"])] += 1
            if p[0] == "g" and uno[i] != varios[i]:
                cuenta.falla("%s: Rust no da lo mismo con 1 y con 8 hilos" % lote[k][1])
        for (i, v), x in zip(pasos, blood + mas):
            k, p = pares[i]
            cuenta.compara("ajustes «%s» modo=%s bloque=%d cola=%d hilos=%d retrasos=%d/%d pausas=%d" % (lote[k][1], *p[:3], *v), (uno if v[0] == 1 else varios)[i], x, lote[k][7] and v[0] > 1, v[0])
        for p in paths:
            os.remove(p)
    print("ajustes: %d PDF; rutas de Rust con 1 y con 8 hilos: %s" % (len(casos), "; ".join("%s: %d" % x for x in sorted(rutas.items()))))
    if b.partes == 1 and not b.caso:
        for ruta, al_menos in (("g I general", 100), ("g N general", 20), ("d I general", 40), ("d N general", 20), ("d I directo final=0", 100), ("d I directo final=0 repetidos", 100), ("d I directo final=1 repetidos", 40), ("d N directo final=0", 4)):
            if rutas[ruta] < al_menos:
                cuenta.falla("ajustes: los casos ya no prueban «%s»: %d" % (ruta, rutas[ruta]))


def de_pagina(b, cuenta, nombre, path, lado, tmp, rutas, pagina=1):
    linea = "\t".join(map(str, (path, pagina, lado, "p", 0, 0, 0, 0, 0, 0, 0, 0)))
    todas = a_la_vez([(binario, [linea], tmp, entorno(hilos)) for hilos in HILOS for binario in (b.fastr, b.blood)])
    for k, hilos in enumerate(HILOS):
        rust, blood = todas[2 * k][0], todas[2 * k + 1][0]
        cuenta.compara("%s lado %d hilos=%s" % (nombre, lado, hilos), rust, blood)
    cabeza = rust.split(b"\n", 1)[0].decode("utf-8", "replace").split(" ")
    rutas[" ".join(cabeza[4:]) if cabeza[0] == "I" else cabeza[0]] += 1


def paginas(b, cuenta, todo, semilla, tmp, _lado):
    rutas = collections.Counter()
    casos = [x for x in casos_paginas(todo, semilla)[b.parte::b.partes] if b.caso in x[0]]
    for nombre, hace, lado in casos:
        path = os.path.join(tmp, "p.pdf")
        hace().escribe(path)
        de_pagina(b, cuenta, "página «%s»" % nombre, path, lado, tmp, rutas)
        os.remove(path)
    print("páginas: %d PDF; rutas de Rust: %s" % (len(casos), "; ".join("%s: %d" % x for x in sorted(rutas.items()))))
    if b.partes == 1 and not b.caso and (rutas["directo"] < 3 or rutas["directo final"] < 2 or rutas["general"] < 2 or rutas["N"] < 3):
        cuenta.falla("páginas: los casos ya no prueban todas las rutas: %s" % dict(rutas))


def arena(b, cuenta, todo, _semilla, tmp, lado):
    """Los monstruos de la arena. Sin `--todo`, los de contenido grande menos los dos más pesados."""
    nombres = ["abismo", "ovillo", "pergamino", "oraculo", "fractal", "babel", "guiones"] + (["infinito", "malla", "gigapixel"] if todo else [])
    nombres = nombres[b.parte::b.partes]
    rutas = collections.Counter()
    for nombre in nombres:
        path = os.path.join(ARENA, "singularidad_%s.pdf" % nombre)
        if not os.path.exists(path):
            cuenta.falla("falta " + path)
            continue
        de_pagina(b, cuenta, "arena " + nombre, path, lado, tmp, rutas)
    print("arena: %d PDF; rutas de Rust: %s" % (len(nombres), "; ".join("%s: %d" % x for x in sorted(rutas.items()))))


def hostil(b, cuenta, _todo, _semilla, tmp, _lado):
    paths = sorted(os.path.join(d, f) for d, _, fs in os.walk(HOSTIL) for f in fs if f.endswith(".pdf"))[b.parte::b.partes]
    if not paths:
        cuenta.falla("falta el corpus " + HOSTIL)
    lineas = ["\t".join(map(str, (p, 1, 200, modo, 0, 0, 0, 0, 0, 0, bloque, 0))) for modo, bloque in (("p", 0), ("g", 0), ("d", 524288), ("d", 500)) for p in paths]
    pone = lambda hilos: [x if "\tp\t" in x else "\t".join(x.split("\t")[:4] + [hilos or "14"] + x.split("\t")[5:]) for x in lineas]
    respuestas = a_la_vez([(binario, pone(hilos), tmp, entorno(hilos)) for hilos in HILOS for binario in (b.fastr, b.blood)])
    for h, hilos in enumerate(HILOS):
        rust = respuestas[2 * h]
        for linea, x, y in zip(lineas, rust, respuestas[2 * h + 1]):
            campos = linea.split("\t")
            cuenta.compara("hostil %s modo %s bloque %s hilos=%s" % (os.path.basename(campos[0]), campos[3], campos[10], hilos), x, y)
    print("hostil: %d PDF; Rust dibuja en flujo %d de %d, %d por el directo" % (len(paths), sum(x.startswith(b"I ") for x in rust), len(rust), sum(x.startswith(b"I ") and b" directo" in x[:80] for x in rust)))


def escenas(b, cuenta, todo, semilla, tmp, _lado):
    """La escena construida mientras se infla, tabla a tabla, con la de Rust (`interp`, modo `h`)."""
    r = random.Random(semilla + 2)
    capas = "/ExtGState << /A << /ca 0.5 >> /D << /D [[2 1] 0] /LW 2 >> >>"
    mezclas = SUELTAS + (lambda r: "q %s %s 40 40 re W n %s Q" % (n(r.uniform(0, 150)), n(r.uniform(0, 150)), op_rect(r)), lambda r: "/A gs", lambda r: "/D gs")
    texto = junta(mezcla(r, 30000, mezclas))
    casos = [("mezcla", [hasta(texto, 9 * MEGA)]), ("en tres flujos", [hasta(texto, 3 * MEGA + 9000)] * 3), ("trazado que cruza", [hasta(junta(rejilla(r, 300, .6)) + texto, 9 * MEGA)]),
             ("guiones que cruzan", [hasta(junta(["[4 2] 0 d"]) + texto.replace(b"[] 0 d", b""), 9 * MEGA)]), ("Q de más", [hasta(texto + b"Q\n" + texto, 9 * MEGA)]),
             ("error al final", [hasta(texto + b"3 re\n", 9 * MEGA)]), ("corto de 8 MB", [hasta(texto, 8 * MEGA - 9000)])]
    casos = [(nombre, [comprime(t) for t in ts]) for nombre, ts in casos]
    casos.append(("flate cortado", [rompe(casos[0][1][0], .8, "cortado")]))
    casos.append(("un flujo de 17 MB", [comprime(hasta(texto, 17 * MEGA))]))
    if todo:
        casos.append(("texto de verdad de 20 MB", [comprime(junta(mezcla(r, 600000, mezclas)))]))
        casos.append(("con basura", [rompe(casos[0][1][0], .5, "basura")]))
    paths = []
    for k, (_, flujos) in enumerate(casos):
        paths.append(os.path.join(tmp, "e%d.pdf" % k))
        Pdf(flujos, recursos=FUENTES + capas).escribe(paths[-1])
    nombres = [c[0] for c in casos]
    if todo:
        for m in ("abismo", "pergamino", "ovillo"):
            paths.append(os.path.join(ARENA, "singularidad_%s.pdf" % m))
            nombres.append("arena " + m)

    def una(binario, orden, path, hilos):
        lista = os.path.join(tmp, "escena")
        with open(lista, "w") as f:
            f.write("%s\t0\th\t1-1\n" % path)
        p = subprocess.run([binario] + orden + [lista], capture_output=True, env=entorno(hilos), timeout=600)
        return p.stdout if p.returncode == 0 else b"MUERTE %d %r" % (p.returncode, p.stderr[:200])

    for nombre, path in list(zip(nombres, paths))[b.parte::b.partes]:
        # Con un hilo no hay trozos y las tablas se numeran de otra manera, también en Rust: uno con uno y varios con varios.
        rust = {"1": una(b.interp, [], path, "1"), "8": una(b.interp, [], path, "8")}
        for hilos in ("1", "2", "3", None) + (("8", None) if todo else ()):
            cuenta.compara("escena «%s» hilos=%s" % (nombre, hilos), rust["1" if hilos == "1" else "8"], una(b.blood, ["interp"], path, hilos))
        if path.startswith(tmp):
            os.remove(path)
    print("escenas: %d PDF" % len(paths))


def caidas(b, cuenta, todo, semilla, tmp, _lado):
    """Un hilo acaba en un trap: la página renuncia, nadie se cuelga y la siguiente sale. Compila `trapflujo`, así que solo va con
    `--todo` o `--solo caidas`."""
    path, lib, exe = (os.path.join(tmp, x) for x in ("t.pdf", "libtrapflujo.dylib", "trapflujo"))
    Pdf([comprime(junta(mezcla(random.Random(semilla), 3000, SUELTAS[:-1])), 1)], recursos=FUENTES).escribe(path)
    raiz = os.path.dirname(AQUI)
    ordenes = (["blood", "build", "trapflujo", "--emit", "cdylib", "-o", lib], ["clang", "-O2", os.path.join(raiz, "trapflujo/host.c"), lib, "-Wl,-rpath," + tmp, "-o", exe], [exe, path, "20" if todo else "5"])
    # En macOS la biblioteca se nombra a sí misma con `@rpath`.
    for orden in ordenes:
        p = subprocess.run(orden, cwd=raiz, capture_output=True, text=True, timeout=900)
        if p.returncode:
            cuenta.falla("caídas: %s: %s" % (orden[0], (p.stdout + p.stderr)[-300:]))
            return
    cuenta.hechas += int(p.stdout.split()[1])
    print("caídas: " + p.stdout.strip())


def corta(texto):
    return comprime(texto, 1)


def casos_medidas(todo, semilla):
    """(nombre, Pdf, lado, operación que hace de trazado abierto): contenidos medidos como un solo bloque."""
    r = random.Random(semilla + 5)
    out = []
    formas = (op_rect, op_poligono, op_curva, op_trazo, op_marco, op_letras, op_q)
    for v in range(60 if todo else 24):
        for cuales in (formas, (op_rect, op_letras), (op_trazo, op_marco), (op_rect, op_trazo)):
            texto = junta(mezcla(r, r.choice([1, 5, 60, 900]), cuales))
            out.append(("mezcla %d" % v, Pdf([corta(texto)], recursos=FUENTES), r.choice([9, 90, 200, 992, 4000]), r.choice([0, 1, 2, 7])))
    caja = "0 0 200 200 re f\n"
    ancho = "3 w 0 0 m 200 200 l S\n"
    grande = lambda texto, prior=0: out.append(("alta", Pdf([corta(texto)], recursos=FUENTES), 4000, prior))
    # 250 bandas: 8388 cajas enteras llenan el tope y una más lo pasa.
    for cajas, trazos, prior in ((8388, 0, 0), (8389, 0, 0), (8389, 0, 1), (8388, 1, 0), (8387, 1, 0), (6000, 3000, 0), (100, 9000, 0)):
        grande(caja * cajas + ancho * trazos, prior)
        grande(ancho * trazos + caja * cajas, prior)
    puntos = lambda k: "0 0 m " + "".join("%d %d l " % (i % 200, i * 7 % 200) for i in range(k - 1)) + "f\n"
    for nombre, texto in (("recorte", "0 0 50 50 re W n " + caja), ("translúcido", "/A gs " + caja), ("sin inversa", "q 1 0 0 0 0 0 cm 0 0 9 9 re f Q " + caja),
                          ("trazo sin inversa", "q 1 0 0 0 0 0 cm 0 0 9 9 re S Q " + caja), ("nada", "n"), ("relleno enorme", puntos(16384)), ("relleno que no cabe", puntos(16385)),
                          ("trazo enorme", puntos(16385).replace("f", "S")), ("fuera", "900 900 9 9 re f -90 -90 9 9 re f " + caja), ("sin alto", "0 0 m 9 0 l f " + caja), ("roto", "0 0 9 re f")):
        for prior in (0, 1):
            out.append((nombre, Pdf([corta(texto)], recursos=FUENTES + " /ExtGState << /A << /ca 0.5 >> >>"), 200, prior))
    return out


def medidas(b, cuenta, todo, semilla, tmp, _lado):
    """Lo que se mide al interpretar y cómo lo completa la entrega: cajas y reparto, uno a uno."""
    veces = collections.Counter()
    casos = casos_medidas(todo, semilla)[b.parte::b.partes]
    lineas = []
    for k, (_, pdf, lado, prior) in enumerate(casos):
        path = os.path.join(tmp, "m%d.pdf" % k)
        pdf.escribe(path)
        lineas.append("\t".join(map(str, (path, 1, lado, "m", 1, prior, 0, 0, 0, 0, 0, 0))))
    rust, blood = a_la_vez([(x, lineas, tmp, entorno()) for x in (b.fastr, b.blood)])
    for (nombre, _, lado, prior), x, y in zip(casos, rust, blood):
        cuenta.compara("medida «%s» lado=%d abierto=%d" % (nombre, lado, prior), x, y)
        texto = x.decode("utf-8", "replace")
        if not texto.startswith("N medida"):
            veces["error"] += 1
            continue
        medida, entrega, entera = [dict(c.split("=") for c in t.split() if "=" in c) for t in texto.split(" / ")]
        if medida.get("medida") == "no":
            veces["la prepara la entrega" if "cajas" in entera else "no va en flujo"] += 1
        elif medida["tarde"] == "0":
            veces["medida entera"] += 1
        elif "cajas" not in entrega:
            veces["falla al completar"] += 1
        else:
            veces["reparto entero" if int(entrega["entradas"]) > 1 << 21 else "inserta"] += 1
        # Rust consigo mismo: completar tiene que dar lo de prepararlo entero.
        if entrega != entera:
            cuenta.falla("medida «%s»: en Rust completar no da lo mismo" % nombre)
    print("medidas: %d contenidos; en Rust: %s" % (len(casos), "; ".join("%s: %d" % x for x in sorted(veces.items()))))
    if b.partes == 1:
        for camino, al_menos in (("inserta", 40), ("reparto entero", 4), ("medida entera", 10), ("la prepara la entrega", 1), ("no va en flujo", 3), ("falla al completar", 1), ("error", 1)):
            if veces[camino] < al_menos:
                cuenta.falla("medidas: los casos ya no prueban «%s»: %d" % (camino, veces[camino]))


def casos_tablas(todo, semilla):
    """(nombre, Pdf, lado): sombreados de tipo 1 con funciones que cifran celdas enteras, y otras que no."""
    r = random.Random(semilla + 6)
    out = []

    def cifra(clave):
        return "{ cvi exch cvi %s add %d add 4095 and 4095 div dup dup }" % ("dup pop " * 1200, clave)

    def suave(clave):
        return "{ 101 div exch 101 div %d 9 div }" % (clave % 9)

    # Las tablas que caben en la página: 2048 x 2048 celdas la llenan, y dos de 1501 x 1501 no caben juntas.
    for celdas, claves in ((2047, (1, 2)), (2047, (1, 1)), (1500, (1, 2, 1, 3)), (1500, (1, 1, 2)), (1400, (1, 2, 3)), (2048, (1,)), (1023, (1, 2, 3, 4, 5, 1))):
        dominio, cabe = "[0 %d 0 %d]" % (celdas, celdas), 200 / celdas
        objetos = {}
        for k, clave in enumerate(claves):
            objetos[30 + 2 * k] = ("/FunctionType 4 /Domain %s /Range [0 1 0 1 0 1]" % dominio, cifra(clave).encode())
            objetos[31 + 2 * k] = "<< /ShadingType 1 /ColorSpace /DeviceRGB /Domain %s /Matrix [%s 0 0 %s 0 0] /Function %d 0 R >>" % (dominio, n(cabe * 1.01), n(cabe * 1.01), 30 + 2 * k)
        out.append(("tope %d %s" % (celdas, claves), Pdf([corta("\n".join("q %d 0 200 200 re W n /S%d sh Q" % (30 * k, k) for k in range(len(claves))))],
                                                       recursos="/Shading << %s >>" % " ".join("/S%d %d 0 R" % (k, 31 + 2 * k) for k in range(len(claves))), objetos=objetos), 517))

    for v in range(40 if todo else 14):
        lado = r.choice([101, 200, 517, 992])
        celdas = r.choice([20, 101, 101, 300, 1500, 2047])
        objetos, nombres, texto = {}, [], []
        for k in range(r.randrange(1, 6)):
            clave = r.choice([1, 2, 3])
            dominio = "[0 %d 0 %d]" % (celdas, celdas)
            cuerpo = (cifra if r.random() < .8 else suave)(clave).encode()
            objetos[4 + 2 * k] = ("/FunctionType 4 /Domain %s /Range [0 1 0 1 0 1]" % dominio, cuerpo)
            escala = r.choice([200 / celdas, 200 / celdas, 40 / celdas, 3 / celdas, 1])
            giro = r.choice([0, 0, .2, -escala * .5])
            matriz = "[%s %s %s %s %s %s]" % tuple(n(x) for x in (escala, giro, -giro, escala, r.uniform(-20, 60), r.uniform(-20, 60)))
            objetos[5 + 2 * k] = "<< /ShadingType 1 /ColorSpace /DeviceRGB /Domain %s /Matrix %s /Function %d 0 R %s >>" % (dominio, matriz, 4 + 2 * k, r.choice(["", "", "/BBox [10 10 90 90]"]))
            nombres.append("/S%d %d 0 R" % (k, 5 + 2 * k))
            texto += [r.choice(["/S%d sh" % k, "q 10 10 60 50 re W n /S%d sh Q" % k, "q .5 0 0 .5 9 9 cm /S%d sh Q /S%d sh" % (k, k), ""])]
        out.append(("tablas %d" % v, Pdf([corta("\n".join(texto) or "n")], recursos="/Shading << %s >>" % " ".join(nombres), objetos=objetos), lado))
    return out


def tablas(b, cuenta, todo, semilla, tmp, _lado):
    """Qué sombreados calculan sus celdas de antemano, y el dibujo que sale."""
    veces = collections.Counter()
    casos = casos_tablas(todo, semilla)[b.parte::b.partes]
    lineas = []
    for k, (_, pdf, lado) in enumerate(casos):
        path = os.path.join(tmp, "t%d.pdf" % k)
        pdf.escribe(path)
        lineas.append("\t".join(map(str, (path, 1, lado, "t", 0, 0, 0, 0, 0, 0, 0, 0))))
    rust, blood = a_la_vez([(x, lineas, tmp, entorno()) for x in (b.fastr, b.blood)])
    for (nombre, _, lado), x, y in zip(casos, rust, blood):
        cuenta.compara("%s lado=%d" % (nombre, lado), x, y)
        for campo in x.decode("utf-8", "replace").split()[3:]:
            veces["con tabla" if campo.endswith(":si") else "sin pintar" if campo.startswith("0:") else "sin tabla"] += 1
    print("tablas: %d PDF; sombreados en Rust: %s" % (len(casos), "; ".join("%s: %d" % x for x in sorted(veces.items()))))
    if b.partes == 1 and (veces["con tabla"] < 5 or veces["sin tabla"] < 5):
        cuenta.falla("tablas: los casos ya no prueban las dos cosas: %s" % dict(veces))


PARTES = (("escenas", escenas), ("medidas", medidas), ("tablas", tablas), ("ajustes", ajustes), ("hostil", hostil), ("paginas", paginas), ("arena", arena), ("caidas", caidas))


def main():
    crudos, opciones = sys.argv[1:], {}
    args = []
    while crudos:
        x = crudos.pop(0)
        if x == "--todo":
            opciones["todo"] = True
        elif x.startswith("--"):
            opciones[x[2:]] = crudos.pop(0)
        else:
            args.append(os.path.abspath(x))
    b = collections.namedtuple("Binarios", "blood fastr interp parte partes caso")(*args, *map(int, opciones.get("parte", "0/1").split("/")), opciones.get("caso", ""))
    todo, semilla = opciones.get("todo", False), int(opciones.get("semilla", 1))
    tmp = tempfile.mkdtemp(prefix="flujo-", dir=opciones.get("tmp"))
    # Un binario viejo no conoce el modo y daría una muerte por caso. Las escenas van por `interp`.
    for binario in () if opciones.get("solo") == "escenas" else (b.blood, b.fastr):
        if corre(binario, ["/no/hay\t1\t9\tp\t0\t0\t0\t0\t0\t0\t0\t0"], tmp, entorno())[0][:2] != b"E ":
            sys.exit("%s no conoce el modo flujo: hay que recompilarlo" % binario)
    cuenta = Cuenta()
    try:
        for nombre, hace in PARTES:
            if opciones.get("solo") in (None, nombre) and (todo or nombre != "caidas" or opciones.get("solo")):
                antes = len(cuenta.fallos)
                hace(b, cuenta, todo, semilla, tmp, int(opciones.get("lado", 992)))
                if len(cuenta.fallos) > antes:
                    print("%s: %d diferencias" % (nombre, len(cuenta.fallos) - antes))
                sys.stdout.flush()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("flujo: %d comparaciones, %d diferencias, %d carreras con el Flate estropeado, %d con otro reparto" % (cuenta.hechas, len(cuenta.fallos), cuenta.carreras, cuenta.repartos))
    sys.exit(1 if cuenta.fallos else 0)


main()
