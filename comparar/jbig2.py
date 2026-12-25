"""Compara el modo `jbig2` de `comparar` (Blood) con `referencia` (Rust).

uso: python3 -I jbig2.py BLOOD RUST [CARPETA_DE_PDF...] [--jobs 2] [--guardar DIR] [--src SRC_RUST]

Casos: los de `src/jbig2/fixtures`, los JBIG2Decode de los PDF (con sus globales), segmentos generados con un
codificador propio (MQ, enteros, IAID, Huffman y MMR) que llegan a todas las clases de región, casos hechos para cada
texto de error, y cortes y mutaciones de todos. Cada programa lee archivos con muchos casos y da por caso la longitud
y un resumen de la salida, o el texto del error.
"""
import argparse, base64, collections, concurrent.futures as cf, hashlib, os, random, re, struct, subprocess
import sys, tempfile, time, zlib

AP = argparse.ArgumentParser()
AP.add_argument("blood")
AP.add_argument("rust")
AP.add_argument("pdf", nargs="*")
AP.add_argument("--jobs", type=int, default=2)
AP.add_argument("--guardar")
AP.add_argument("--src", default=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src"))
AP.add_argument("--semilla", type=int, default=20260101)
ARG = AP.parse_args()

SRC_STANDARD = open(os.path.join(ARG.src, "jbig2/standard.rs"), encoding="utf-8").read()
SRC_CCITT = open(os.path.join(ARG.src, "filters/ccitt/tables.rs"), encoding="utf-8").read()


# --- tablas sacadas del fuente en Rust ----------------------------------------

def tupla(src, desde):
    nivel = 0
    for i in range(desde, len(src)):
        if src[i] == "(":
            nivel += 1
        elif src[i] == ")":
            nivel -= 1
            if nivel == 0:
                return src[desde:i + 1]
    raise ValueError


def lineas_de(tup):
    cuerpo = tup[1:-1]
    a = cuerpo.index("&[") + 2
    b = cuerpo.index("]", a)
    rangos = [(int(p), int(w), int(l)) for p, w, l in re.findall(r"\((-?\d+), (-?\d+), (-?\d+)\)", cuerpo[a:b])]
    partes = re.findall(r"(None|Some\(\((-?\d+), (-?\d+)\)\)|Some\((\d+)\))", cuerpo[b + 1:])
    lineas = [(p, w, l, "R") for p, w, l in rangos]
    if partes[0][0] != "None":
        lineas.append((int(partes[0][1]), 32, int(partes[0][2]), "L"))
    if partes[1][0] != "None":
        lineas.append((int(partes[1][1]), 32, int(partes[1][2]), "R"))
    if partes[2][0] != "None":
        lineas.append((int(partes[2][3]), 0, 0, "O"))
    return lineas


def tablas_estandar():
    t = {}
    for n in (6, 15):
        i = SRC_STANDARD.index("const B%d: Standard = " % n)
        t[n] = lineas_de(tupla(SRC_STANDARD, SRC_STANDARD.index("(", SRC_STANDARD.index("=", i))))
    for m in re.finditer(r"\n        (\d+) => \(", SRC_STANDARD):
        t[int(m.group(1))] = lineas_de(tupla(SRC_STANDARD, m.end() - 1))
    assert sorted(t) == list(range(1, 16))
    return t


def codigos_ccitt(nombre):
    i = SRC_CCITT.index("const %s:" % nombre)
    i = SRC_CCITT.index("= [", i)
    return re.findall(r'"([01]+)"', SRC_CCITT[i:SRC_CCITT.index("];", i)])


BLANCOS, NEGROS, EXTENDIDOS = codigos_ccitt("WHITE_CODES"), codigos_ccitt("BLACK_CODES"), codigos_ccitt("EXTENDED_CODES")


# --- escritores ---------------------------------------------------------------

class Bits:
    def __init__(self):
        self.out, self.acc, self.n = bytearray(), 0, 0

    def put(self, v, n):
        for i in range(n - 1, -1, -1):
            self.acc = (self.acc << 1) | ((v >> i) & 1)
            self.n += 1
            if self.n == 8:
                self.out.append(self.acc)
                self.acc, self.n = 0, 0

    def code(self, texto):
        for c in texto:
            self.put(1 if c == "1" else 0, 1)

    def align(self):
        if self.n:
            self.put(0, 8 - self.n)

    def bytes(self, datos):
        self.align()
        self.out += datos

    def done(self):
        self.align()
        return bytes(self.out)


class Huff:
    def __init__(self, lineas):
        orden = sorted((l for l in lineas if l[0] > 0), key=lambda l: l[0])
        self.lineas = []
        code, largo = 0, 0
        for l in orden:
            code <<= l[0] - largo
            largo = l[0]
            self.lineas.append((l, code))
            code += 1

    def put(self, bits, v):
        for (p, w, low, kind), code in self.lineas:
            if v is None:
                if kind == "O":
                    bits.put(code, p)
                    return True
            elif kind == "R" and low <= v < low + (1 << w):
                bits.put(code, p)
                bits.put(v - low, w)
                return True
            elif kind == "L" and low - (1 << 32) < v <= low:
                bits.put(code, p)
                bits.put(low - v, 32)
                return True
        return False


ESTANDAR = {n: Huff(l) for n, l in tablas_estandar().items()}


# La tabla E.1: (Qe, NMPS, NLPS, cambio).
E1 = [(0x5601,1,1,1),(0x3401,2,6,0),(0x1801,3,9,0),(0x0ac1,4,12,0),(0x0521,5,29,0),(0x0221,38,33,0),(0x5601,7,6,1),
      (0x5401,8,14,0),(0x4801,9,14,0),(0x3801,10,14,0),(0x3001,11,17,0),(0x2401,12,18,0),(0x1c01,13,20,0),
      (0x1601,29,21,0),(0x5601,15,14,1),(0x5401,16,14,0),(0x5101,17,15,0),(0x4801,18,16,0),(0x3801,19,17,0),
      (0x3401,20,18,0),(0x3001,21,19,0),(0x2801,22,19,0),(0x2401,23,20,0),(0x2201,24,21,0),(0x1c01,25,22,0),
      (0x1801,26,23,0),(0x1601,27,24,0),(0x1401,28,25,0),(0x1201,29,26,0),(0x1101,30,27,0),(0x0ac1,31,28,0),
      (0x09c1,32,29,0),(0x08a1,33,30,0),(0x0521,34,31,0),(0x0441,35,32,0),(0x02a1,36,33,0),(0x0221,37,34,0),
      (0x0141,38,35,0),(0x0111,39,36,0),(0x0085,40,37,0),(0x0049,41,38,0),(0x0025,42,39,0),(0x0015,43,40,0),
      (0x0009,44,41,0),(0x0005,45,42,0),(0x0001,45,43,0),(0x5601,46,46,0)]


class MQ:
    """El codificador de E.2."""
    def __init__(self):
        self.out, self.a, self.c, self.ct = bytearray([0]), 0x8000, 0, 12

    def bit(self, cx, i, d):
        v = cx.get(i, 0)
        state, mps = v >> 1, v & 1
        qe, nm, nl, sw = E1[state]
        self.a -= qe
        if d == mps:
            if self.a & 0x8000:
                self.c += qe
                return
            if self.a < qe:
                self.a = qe
            else:
                self.c += qe
            cx[i] = (nm << 1) | mps
        else:
            if self.a < qe:
                self.c += qe
            else:
                self.a = qe
            cx[i] = (nl << 1) | (mps ^ sw)
        while not self.a & 0x8000:
            self.a <<= 1
            self.c <<= 1
            self.ct -= 1
            if not self.ct:
                self.byte_out()

    def byte_out(self):
        if self.out[-1] != 0xff and self.c >= 0x8000000:
            self.out[-1] += 1
            if self.out[-1] == 0xff:
                self.c &= 0x7ffffff
        shift, ct = (20, 7) if self.out[-1] == 0xff else (19, 8)
        self.out.append((self.c >> shift) & 0xff)
        self.c &= (1 << shift) - 1
        self.ct = ct

    def finish(self):
        top = self.c + self.a
        self.c |= 0xffff
        if self.c >= top:
            self.c -= 0x8000
        for _ in range(2):
            self.c <<= self.ct
            self.byte_out()
        self.out += b"\xff\xac"
        return bytes(self.out[1:])


def entero(mq, cx, v):
    """A.2: signo, prefijo y magnitud; None es fuera de banda."""
    previo = [1]

    def bit(d):
        mq.bit(cx, previo[0], d)
        sig = (previo[0] << 1) | d
        previo[0] = sig if previo[0] < 256 else (sig & 511) | 256

    if v is None:
        signo, mag = 1, 0
    else:
        signo, mag = (1, -v) if v < 0 else (0, v)
    bit(signo)
    for unos, (ancho, base) in enumerate([(2, 0), (4, 4), (6, 20), (8, 84), (12, 340), (32, 4436)]):
        if mag < base + (1 << ancho):
            for _ in range(unos):
                bit(1)
            if unos < 5:
                bit(0)
            for i in range(ancho - 1, -1, -1):
                bit(((mag - base) >> i) & 1)
            return
    raise ValueError


def iaid(mq, cx, largo, valor):
    previo = 1
    for i in range(largo - 1, -1, -1):
        d = (valor >> i) & 1
        mq.bit(cx, previo, d)
        previo = (previo << 1) | d


class Mapa:
    def __init__(self, w, h, data=None):
        self.w, self.h = w, h
        self.d = bytearray(data) if data is not None else bytearray(w * h)

    def get(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.d[y * self.w + x]
        return 0


def al_azar(r, w, h):
    """Un mapa con filas repetidas y manchas, para que haya predicción típica."""
    m = Mapa(w, h)
    p = r.choice([0.05, 0.2, 0.5])
    for y in range(h):
        if y and r.random() < 0.3:
            m.d[y * w:(y + 1) * w] = m.d[(y - 1) * w:y * w]
        else:
            for x in range(w):
                m.d[y * w + x] = 1 if r.random() < p else 0
    return m


NOMINAL = {0: [(3, -1), (-3, -1), (2, -2), (-2, -2)], 1: [(3, -1)], 2: [(2, -1)], 3: [(2, -1)]}
FORMA = {0: ((-1, 1, 12), (-2, 2, 5), 4, [4, 10, 11, 15], 0x9b25), 1: ((-1, 2, 9), (-2, 2, 4), 3, [3], 0x0795),
         2: ((-1, 1, 7), (-2, 1, 3), 2, [2], 0x00e5), 3: (None, (-3, 1, 5), 4, [4], 0x0195)}


def gen_bits(mq, cx, m, template, adaptive, typical, skip=None):
    two, one, cur, slots, pseudo = FORMA[template]
    ltp = 0
    for y in range(m.h):
        if typical:
            anterior = m.d[(y - 1) * m.w:y * m.w] if y else bytearray(m.w)
            igual = 1 if m.d[y * m.w:(y + 1) * m.w] == anterior else 0
            mq.bit(cx, pseudo, igual ^ ltp)
            ltp = igual
            if igual:
                continue
        for x in range(m.w):
            if skip is not None and skip.get(x, y):
                m.d[y * m.w + x] = 0
                continue
            c = 0
            for dy, tramo in ((-2, two), (-1, one), (0, (-cur, -1, 0))):
                if tramo:
                    b = 0
                    for dx in range(tramo[0], tramo[1] + 1):
                        b = (b << 1) | m.get(x + dx, y + dy)
                    c |= b << tramo[2]
            for slot, (dx, dy) in zip(slots, adaptive):
                c |= m.get(x + dx, y + dy) << slot
            mq.bit(cx, c, m.d[y * m.w + x])


def ref_bits(mq, cx, m, ref, template, adaptive, typical, dx, dy):
    pseudo = 1 << 4 if template == 0 else 1 << 3
    ltp = 0

    def junta(mapa, x, y, puntos):
        b = 0
        for px, py in puntos:
            b = (b << 1) | mapa.get(x + px, y + py)
        return b

    for y in range(m.h):
        if typical:
            quiero = 1
            mq.bit(cx, pseudo, quiero ^ ltp)
            ltp = quiero
        for x in range(m.w):
            rx, ry = x - dx, y - dy
            if ltp:
                vecinos = {ref.get(rx + i, ry + j) for i in (-1, 0, 1) for j in (-1, 0, 1)}
                if len(vecinos) == 1:
                    m.d[y * m.w + x] = vecinos.pop()
                    continue
            if template == 0:
                a, b = adaptive
                nuevo = junta(m, x, y, [a, (0, -1), (1, -1), (-1, 0)])
                viejo = junta(ref, rx, ry, [b, (0, -1), (1, -1), (-1, 0), (0, 0), (1, 0)])
                bajo = junta(ref, rx, ry, [(-1, 1), (0, 1), (1, 1)])
                c = (nuevo << 9) | (viejo << 3) | bajo
            else:
                nuevo = junta(m, x, y, [(-1, -1), (0, -1), (1, -1), (-1, 0)])
                viejo = junta(ref, rx, ry, [(0, -1), (-1, 0), (0, 0), (1, 0)])
                bajo = junta(ref, rx, ry, [(0, 1), (1, 1)])
                c = (nuevo << 6) | (viejo << 2) | bajo
            mq.bit(cx, c, m.d[y * m.w + x])


def mmr(m, eofb=True):
    """T.6 con sus tres modos."""
    out = Bits()

    def carrera(n, negro):
        tabla = NEGROS if negro else BLANCOS
        while n >= 2560:
            out.code(EXTENDIDOS[12])
            n -= 2560
        if n >= 1792:
            k = (n - 1792) // 64
            out.code(EXTENDIDOS[k])
            n -= 1792 + 64 * k
        if n >= 64:
            out.code(tabla[63 + n // 64])
            n %= 64
        out.code(tabla[n])

    def cambios(fila):
        previo, c = 0, []
        for x, v in enumerate(fila):
            if v != previo:
                c.append(x)
                previo = v
        return c

    ref = []
    for y in range(m.h):
        cur = cambios(m.d[y * m.w:(y + 1) * m.w])
        a0, color = -1, 0
        while a0 < m.w:
            resto = [(i, x) for i, x in enumerate(cur) if x > a0]
            a1 = resto[0][1] if resto else m.w
            a2 = resto[1][1] if len(resto) > 1 else m.w
            j = next((i for i, x in enumerate(ref) if x > a0 and (i % 2) == color), len(ref))
            b1 = ref[j] if j < len(ref) else m.w
            b2 = ref[j + 1] if j + 1 < len(ref) else m.w
            if b2 < a1:
                out.code("0001")
                a0 = b2
            elif abs(a1 - b1) <= 3:
                out.code({0: "1", 1: "011", -1: "010", 2: "000011", -2: "000010", 3: "0000011", -3: "0000010"}[a1 - b1])
                a0 = a1
                color ^= 1
            else:
                out.code("001")
                carrera(a1 - max(a0, 0), color)
                carrera(a2 - a1, color ^ 1)
                a0 = a2
        ref = cur
    if eofb:
        out.put(0x001001, 24)
    return out.done()


# --- segmentos ----------------------------------------------------------------

def seg(numero, tipo, referidos, data, largo=None, pagina_larga=False):
    s = struct.pack(">IB", numero, tipo | (0x40 if pagina_larga else 0))
    n = len(referidos)
    if n <= 4:
        s += bytes([n << 5])
    else:
        s += struct.pack(">I", 0xe0000000 | n) + bytes((n + 8) // 8)
    ancho = ">B" if numero <= 256 else ">H" if numero <= 65536 else ">I"
    for x in referidos:
        s += struct.pack(ancho, x & (0xff if numero <= 256 else 0xffff if numero <= 65536 else 0xffffffff))
    s += struct.pack(">I", 1) if pagina_larga else b"\x01"
    return s + struct.pack(">I", len(data) if largo is None else largo) + data


def pagina(w, h, flags=0, numero=0):
    return seg(numero, 48, [], struct.pack(">IIIIBH", w & 0xffffffff, h & 0xffffffff, 0, 0, flags, 0))


def info(w, h, x=0, y=0, op=0):
    return struct.pack(">IIIIB", w, h, x, y, op)


def punto(x, y):
    return struct.pack(">bb", x, y)


def adaptativos(r, template, raro=0.3):
    n = 4 if template == 0 else 1
    if r.random() > raro:
        return NOMINAL[template][:n]
    a = []
    for _ in range(n):
        if r.random() < 0.02:
            a.append((r.randint(0, 5), 0))
        elif r.random() < 0.5:
            a.append((r.randint(-8, 8), r.randint(-4, -1)))
        elif r.random() < 0.5:
            a.append((r.randint(-12, -1), 0))
        else:
            a.append((r.randint(-128, 127), r.randint(-128, -1)))
    return a


def region_generica(r, m, x, y, op, tipo=None, template=None):
    """Devuelve (tipo, datos) de una región genérica que codifica `m`."""
    tipo = tipo or r.choice([38, 39])
    cabeza = info(m.w, m.h, x, y, op)
    if r.random() < 0.25:
        return tipo, cabeza + bytes([1]) + mmr(m, r.random() < 0.7)
    template = r.randrange(4) if template is None else template
    typical = r.random() < 0.4
    a = adaptativos(r, template)
    mq = MQ()
    gen_bits(mq, {}, m, template, a, typical)
    flags = (template << 1) | (8 if typical else 0)
    return tipo, cabeza + bytes([flags]) + b"".join(punto(*p) for p in a) + mq.finish()


def caso_generica(r):
    w, h = r.choice([1, 2, 7, 8, 9, 31, 32, 33, r.randint(1, 90)]), r.randint(1, 30)
    out = pagina(r.randint(1, 100), r.randint(1, 40), r.choice([0, 4]))
    for k in range(r.randint(1, 3)):
        m = al_azar(r, w, h)
        t, d = region_generica(r, m, r.randint(0, 20), r.randint(0, 20), r.randrange(8))
        out += seg(2 + k, t, [], d)
    return out, b""


def caso_generica_cruda(r):
    """Datos aritméticos al azar, plantillas y adaptativos de todas clases."""
    template = r.randrange(4)
    a = adaptativos(r, template, 0.7)
    flags = (template << 1) | r.choice([0, 8]) | (0x10 if r.random() < 0.03 else 0)
    d = info(r.randint(0, 80), r.randint(0, 40), r.randint(0, 9), r.randint(0, 9), r.randrange(5))
    d += bytes([flags]) + b"".join(punto(*p) for p in a) + r.randbytes(r.randint(0, 60))
    return pagina(64, 32) + seg(2, r.choice([36, 38, 39]), [], d), b""


def caso_mmr_cruda(r):
    d = info(r.randint(0, 200), r.randint(0, 20)) + b"\x01"
    cuerpo = r.randbytes(r.randint(0, 80))
    if r.random() < 0.5:
        cuerpo = bytes(x | r.choice([0, 0xc0, 0xf0]) for x in cuerpo)
    return pagina(r.randint(1, 200), 20) + seg(2, 39, [], d + cuerpo), b""


def caso_refinamiento(r):
    w, h = r.randint(1, 40), r.randint(1, 24)
    template = r.randrange(2)
    typical = r.random() < 0.5
    a = [(-1, -1), (-1, -1)]
    if template == 0 and r.random() < 0.4:
        a = [(r.randint(-6, 6), r.randint(-3, -1)), (r.randint(-6, 6), r.randint(-6, 6))]
    base = al_azar(r, w, h)
    out = pagina(48, 32, r.choice([0, 4]))
    referidos = []
    directo = r.random() < 0.35
    if not directo:
        t, d = region_generica(r, base, 0, 0, 0, tipo=36)
        out += seg(2, t, [], d)
        referidos = [2]
        ref = base
    else:
        t, d = region_generica(r, base, 0, 0, 0, tipo=39)
        out += seg(2, t, [], d)
        ref = base
    nuevo = al_azar(r, w if directo or r.random() < 0.6 else r.randint(1, 40), h if directo or r.random() < 0.6 else r.randint(1, 24))
    if r.random() < 0.7:
        for y in range(nuevo.h):
            for x in range(nuevo.w):
                if r.random() > 0.1:
                    nuevo.d[y * nuevo.w + x] = ref.get(x, y)
    mq = MQ()
    ref_bits(mq, {}, nuevo, ref, template, a, typical, 0, 0)
    d = info(nuevo.w, nuevo.h, 0, 0, r.randrange(5)) + bytes([template | (2 if typical else 0)])
    if template == 0:
        d += punto(*a[0]) + punto(*a[1])
    d += mq.finish() if r.random() < 0.9 else r.randbytes(r.randint(0, 40))
    tipo = r.choice([40, 42, 43])
    out += seg(3, tipo, referidos, d)
    if tipo == 40 and r.random() < 0.7:
        mq = MQ()
        otro = al_azar(r, nuevo.w, nuevo.h)
        ref_bits(mq, {}, otro, nuevo, 1, [], False, 0, 0)
        out += seg(4, 42, [3], info(otro.w, otro.h, 3, 2, 0) + b"\x01" + mq.finish())
    return out, b""


# --- diccionarios y texto -----------------------------------------------------

def propia(r, valores, fuera):
    """Una tabla propia (segmento 53) capaz de escribir `valores`: (datos, Huff)."""
    low = min(valores) - r.randint(0, 3)
    high = max(valores) + r.randint(1, 5)
    pb, wb = r.randint(3, 6), r.randint(3, 5)
    anchos = []
    at = low
    while at < high:
        w = r.randint(1 if high - at > 40 else 0, min((1 << wb) - 1, 4))
        anchos.append(w)
        at += 1 << w
    n = len(anchos) + 2 + (1 if fuera else 0)
    largo = max(1, (n - 1).bit_length())
    if largo >= (1 << pb):
        return None
    lineas, at = [], low
    bits = Bits()
    for w in anchos:
        lineas.append((largo, w, at, "R"))
        bits.put(largo, pb)
        bits.put(w, wb)
        at += 1 << w
    bits.put(largo, pb)
    lineas.append((largo, 32, low - 1, "L"))
    bits.put(largo, pb)
    lineas.append((largo, 32, high, "R"))
    if fuera:
        bits.put(largo, pb)
        lineas.append((largo, 0, 0, "O"))
    flags = (1 if fuera else 0) | ((pb - 1) << 1) | ((wb - 1) << 4)
    return struct.pack(">Bii", flags, low, high) + bits.done(), Huff(lineas)


class Elige:
    """Elige una tabla por campo, estándar o propia, y acumula los segmentos 53."""
    def __init__(self, r):
        self.r, self.propias = r, []

    def __call__(self, opciones, valores, fuera=False, p_propia=0.15):
        """`opciones`: números estándar por selector; los selectores que sobran piden una propia."""
        r = self.r
        buenas = []
        for i, n in enumerate(opciones):
            t = ESTANDAR[n]
            if all(t.put(Bits(), v) for v in valores) and (not fuera or t.put(Bits(), None)):
                buenas.append((i, t))
        if not buenas or r.random() < p_propia:
            x = propia(r, valores or [0], fuera)
            if x:
                datos, t = x
                self.propias.append(datos)
                sel = 1 if len(opciones) == 1 else (1 << (len(opciones).bit_length())) - 1
                sel = {1: 1, 2: 3 if len(opciones) == 2 else 1, 3: 3, 4: 3}[len(opciones)]
                return sel, t
        return r.choice(buenas) if buenas else (0, ESTANDAR[opciones[0]])


class Flujo:
    """Segmentos numerados; los primeros pueden ir a los globales."""
    def __init__(self, r):
        self.r, self.n, self.partes = r, 1, []

    def add(self, tipo, referidos, data):
        numero = self.n
        self.n += 1
        self.partes.append(seg(numero, tipo, referidos, data))
        return numero

    def split(self, pag, hasta):
        if self.r.random() < 0.5:
            return pag + b"".join(self.partes[hasta:]), b"".join(self.partes[:hasta])
        return pag + b"".join(self.partes), b""


def diccionario(r, f, heredados, ids_heredados, previo=None, huffman=None, refagg=None):
    """Un diccionario de símbolos válido. Devuelve (número, símbolos exportados, estado)."""
    huffman = r.random() < 0.45 if huffman is None else huffman
    refagg = r.random() < 0.4 if refagg is None else refagg
    template = r.randrange(4)
    rt = r.randrange(2)
    ad = adaptativos(r, template, 0.2)
    rad = [(-1, -1), (-1, -1)]
    if rt == 0 and r.random() < 0.3:
        rad = [(r.randint(-4, 4), r.randint(-3, -1)), (r.randint(-4, 4), r.randint(-4, 4))]
    clases, alto = [], 0
    for _ in range(r.randint(1, 3)):
        alto2 = max(0, alto + r.randint(-3 if clases else 1, 12))
        clases.append((alto2 - alto, []))
        alto, ancho = alto2, 0
        for _ in range(r.randint(1, 3)):
            ancho = max(0, ancho + r.randint(-4 if ancho else 1, 14))
            clases[-1][1].append((ancho, alto))
    total = len(heredados) + sum(len(c) for _, c in clases)
    largo = (total - 1).bit_length() if total > 1 else 0
    if huffman:
        largo = max(largo, 1)

    reusa = previo is not None and r.random() < 0.6
    retiene = r.random() < 0.5
    if reusa and previo["cx"] is not None:
        cx = {k: dict(v) for k, v in previo["cx"].items()}
    else:
        cx = {"gb": {}, "gr": {}}
    enteros = collections.defaultdict(dict)
    mq = MQ()
    bits = Bits()
    eleg = Elige(r)
    cuerpo = []                      # órdenes para el escritor Huffman
    todos = list(heredados)

    def aritm(nombre, v):
        entero(mq, enteros[nombre], v)

    def refinado(w, h):
        """Un símbolo hecho de otros: uno refinado o varios como en una región de texto."""
        varios = len(todos) > 0 and r.random() < 0.45
        if not todos:
            return None
        if not varios:
            i = r.randrange(len(todos))
            dx, dy = r.randint(-3, 3), r.randint(-3, 3)
            m = al_azar(r, w, h)
            return ("uno", i, dx, dy, m)
        return ("varios", r.choice([0, 2, 3]))

    def refina(destino, ref, dx, dy, estado):
        """Codifica el refinamiento de `ref` en `destino`; en Huffman, con su propio MQ."""
        q = MQ() if estado is None else estado
        ref_bits(q, cx["gr"], destino, ref, rt, rad, False, dx, dy)
        return q

    def agregado(w, h, veces):
        """La región de texto de una agregación: coloca símbolos en tiras de una fila."""
        m = Mapa(w, h)
        inst = []
        for k in range(veces):
            i = r.randrange(len(todos))
            s = todos[i]
            refina_esta = r.random() < 0.3
            d = None
            if refina_esta:
                dw, dh = r.randint(-min(2, s.w), 2), r.randint(-min(2, s.h), 2)
                rdx, rdy = r.randint(-1, 1), r.randint(-1, 1)
                nuevo = al_azar(r, s.w + dw, s.h + dh)
                d = (dw, dh, rdx, rdy, nuevo)
            inst.append((i, d))
        return m, inst

    for delta_h, anchos in clases:
        if not huffman:
            aritm("dh", delta_h)
        else:
            cuerpo.append(("dh", delta_h))
        ancho = 0
        clase = []
        for w, h in anchos:
            if not huffman:
                aritm("dw", w - ancho)
            else:
                cuerpo.append(("dw", w - ancho))
            ancho = w
            m = al_azar(r, w, h)
            if refagg:
                forma = refinado(w, h)
                if forma is None:
                    veces = 0
                    forma = ("varios", 0)
                if forma[0] == "uno":
                    _, i, dx, dy, m = forma
                    if not huffman:
                        aritm("ai", 1)
                        iaid(mq, enteros["id"], largo, i)
                        aritm("rdx", dx)
                        aritm("rdy", dy)
                        refina(m, todos[i], dx, dy, mq)
                    else:
                        q = refina(m, todos[i], dx, dy, None)
                        cuerpo.append(("uno", i, dx, dy, q.finish()))
                else:
                    veces = forma[1] if todos else 0
                    if veces == 1:
                        veces = 2
                    _, inst = agregado(w, h, veces)
                    lienzo = Mapa(w, h)
                    if not huffman:
                        aritm("ai", veces)
                        aritm("dt", 0)
                    else:
                        cuerpo.append(("ai", veces))
                        cuerpo.append(("dt1", 0))
                    # En Huffman, B.11 no tiene el 0: STRIPT vale 1 y cada DT, al menos 1.
                    s_primero, t_tira = 0, -1 if huffman else 0
                    hechas = 0
                    while hechas < veces:
                        dt = r.randint(0, 3) if hechas else 0
                        t_tira += max(dt, 1) if huffman else dt
                        dfs = r.randint(-2, 6)
                        s_primero += dfs
                        if not huffman:
                            aritm("dt", dt)
                            aritm("fs", dfs)
                        else:
                            cuerpo.append(("dt1", dt))
                            cuerpo.append(("fs", dfs))
                        en_tira = r.randint(1, veces - hechas)
                        s = s_primero
                        for k in range(en_tira):
                            i, d = inst[hechas]
                            if not huffman:
                                iaid(mq, enteros["id"], largo, i)
                                aritm("ri", 1 if d else 0)
                                if d:
                                    dw, dh, rdx, rdy, nuevo = d
                                    for n_, v in (("rdw", dw), ("rdh", dh), ("rdx", rdx), ("rdy", rdy)):
                                        aritm(n_, v)
                                    refina(nuevo, todos[i], (dw >> 1) + rdx, (dh >> 1) + rdy, mq)
                            else:
                                cuerpo.append(("id", i))
                                if d:
                                    dw, dh, rdx, rdy, nuevo = d
                                    q = refina(nuevo, todos[i], (dw >> 1) + rdx, (dh >> 1) + rdy, None)
                                    cuerpo.append(("ri", dw, dh, rdx, rdy, q.finish()))
                                else:
                                    cuerpo.append(("noref",))
                            # Lo que pintará el decodificador, para refinar luego sobre ello.
                            pieza = d[4] if d else todos[i]
                            for py in range(pieza.h):
                                for px in range(pieza.w):
                                    if pieza.d[py * pieza.w + px] and 0 <= s + px < w and 0 <= t_tira + py < h:
                                        lienzo.d[(t_tira + py) * w + s + px] = 1
                            s += pieza.w - 1
                            hechas += 1
                            ds = None if k == en_tira - 1 else r.randint(-3, 5)
                            s += ds or 0
                            if not huffman:
                                aritm("ds", ds)
                            else:
                                cuerpo.append(("ds", ds))
                    m = lienzo
            elif not huffman:
                gen_bits(mq, cx["gb"], m, template, ad, False)
            todos.append(m)
            clase.append(m)
        if not huffman:
            aritm("dw", None)
        else:
            cuerpo.append(("dw", None))
            if not refagg:
                cuerpo.append(("colectivo", clase))

    # Las marcas de exportación.
    exportados = []
    marcas = [r.random() < 0.8 for _ in todos]
    tramos, on, i = [], False, 0
    while i < len(todos):
        n = 0
        while i + n < len(todos) and marcas[i + n] == on:
            n += 1
        tramos.append(n)
        if on:
            exportados += todos[i:i + n]
        i += n
        on = not on
    for n in tramos:
        if not huffman:
            aritm("ex", n)
        else:
            cuerpo.append(("ex", n))

    flags = (1 if huffman else 0) | (2 if refagg else 0) | (0x100 if reusa else 0) | (0x200 if retiene else 0)
    flags |= (template << 10) | (rt << 12)
    cabeza = b""
    if not huffman:
        cabeza += b"".join(punto(*p) for p in ad)
    if refagg and rt == 0:
        cabeza += punto(*rad[0]) + punto(*rad[1])
    referidos = list(ids_heredados)
    if reusa:
        if previo["id"] in referidos:
            referidos.remove(previo["id"])
        referidos.append(previo["id"])
    if huffman:
        v = lambda k: [c[1] for c in cuerpo if c[0] == k and c[1] is not None]
        sh, th = eleg([4, 5], v("dh"))
        sw, tw = eleg([2, 3], v("dw"), True)
        tam = [0] + [1] * 0
        colectivos = []
        for c in cuerpo:
            if c[0] == "colectivo":
                clase = c[1]
                ancho = sum(m.w for m in clase)
                alto_c = clase[0].h if clase else 0
                tira = Mapa(ancho, alto_c)
                x = 0
                for m in clase:
                    for y in range(alto_c):
                        tira.d[y * ancho + x:y * ancho + x + m.w] = m.d[y * m.w:(y + 1) * m.w]
                    x += m.w
                if r.random() < 0.5 or not ancho or not alto_c:
                    stride = (ancho + 7) // 8
                    b = Bits()
                    for y in range(alto_c):
                        for k in range(ancho):
                            b.put(tira.d[y * ancho + k], 1)
                        b.align()
                    colectivos.append((0, b.done()))
                else:
                    d = mmr(tira, r.random() < 0.7)
                    colectivos.append((len(d), d))
        tams = [c[0] for c in colectivos] + [len(c[4]) for c in cuerpo if c[0] == "uno"]
        sz, tz = eleg([1], tams or [0])
        sa, ta = eleg([1], v("ai") + ([1] if any(c[0] == "uno" for c in cuerpo) else []) or [1])
        ex = ESTANDAR[1]
        k = 0
        for c in cuerpo:
            if c[0] == "dh":
                th.put(bits, c[1])
            elif c[0] == "dw":
                tw.put(bits, c[1])
            elif c[0] == "colectivo":
                n, d = colectivos[k]
                k += 1
                tz.put(bits, n)
                bits.bytes(d)
            elif c[0] == "uno":
                _, i, dx, dy, d = c
                ta.put(bits, 1)
                bits.put(i, largo)
                ESTANDAR[15].put(bits, dx)
                ESTANDAR[15].put(bits, dy)
                tz.put(bits, len(d))
                bits.bytes(d)
            elif c[0] == "ai":
                ta.put(bits, c[1])
            elif c[0] == "dt1":
                ESTANDAR[11].put(bits, c[1]) if c[1] > 0 else ESTANDAR[11].put(bits, 1)
            elif c[0] == "fs":
                ESTANDAR[6].put(bits, c[1])
            elif c[0] == "ds":
                ESTANDAR[8].put(bits, c[1])
            elif c[0] == "id":
                bits.put(c[1], largo)
            elif c[0] == "noref":
                bits.put(0, 1)
            elif c[0] == "ri":
                _, dw, dh, rdx, rdy, d = c
                bits.put(1, 1)
                for val in (dw, dh, rdx, rdy):
                    ESTANDAR[15].put(bits, val)
                ESTANDAR[1].put(bits, len(d))
                bits.bytes(d)
            elif c[0] == "ex":
                ex.put(bits, c[1])
        flags |= (sh << 2) | (sw << 4) | (sz << 6) | (sa << 7)
        data = bits.done()
        propias = [f.add(53, [], p) for p in eleg.propias]
        referidos = propias + referidos
    else:
        data = mq.finish()
    exp, nuevos = len(exportados), len(todos) - len(heredados)
    numero = f.add(0, referidos, struct.pack(">H", flags) + cabeza + struct.pack(">II", exp, nuevos) + data)
    estado = {"id": numero, "cx": cx if retiene else None}
    return numero, exportados, estado


def texto(r, f, ids, simbolos, huffman=None, tipo=None):
    huffman = r.random() < 0.45 if huffman is None else huffman
    w, h = r.randint(1, 90), r.randint(1, 60)
    log = r.randrange(4)
    tiras = 1 << log
    corner, transp = r.randrange(4), r.random() < 0.35
    refina = r.random() < 0.3
    rt = r.randrange(2)
    rad = [(-1, -1), (-1, -1)]
    if rt == 0 and r.random() < 0.3:
        rad = [(r.randint(-4, 4), r.randint(-3, -1)), (r.randint(-4, 4), r.randint(-4, 4))]
    dso = r.randint(-16, 15) if r.random() < 0.3 else 0
    total = r.randint(0, 9) if simbolos else 0
    largo = max(0, (len(simbolos) - 1).bit_length())
    inst, hechas = [], 0
    primera = r.randint(0, 3)
    while hechas < total:
        dt, dfs = r.randint(0, 5), r.randint(-5, 30)
        en = []
        for k in range(r.randint(1, total - hechas)):
            i = r.randrange(len(simbolos))
            d = None
            if refina and r.random() < 0.5:
                s = simbolos[i]
                dw, dh = r.randint(-min(3, s.w), 3), r.randint(-min(3, s.h), 3)
                rdx, rdy = r.randint(-2, 2), r.randint(-2, 2)
                nuevo = al_azar(r, s.w + dw, s.h + dh)
                d = (dw, dh, rdx, rdy, nuevo)
            en.append((i, r.randrange(tiras), d, r.randint(-3, 12)))
            hechas += 1
        inst.append((dt, dfs, en))
    cx_r = {}
    op = r.randrange(4)
    defecto = r.randrange(2)
    flags = (1 if huffman else 0) | (2 if refina else 0) | (log << 2) | (corner << 4) | (0x40 if transp else 0)
    flags |= (op << 7) | (defecto << 9) | ((dso & 31) << 10) | (rt << 15)
    d = info(w, h, r.randint(0, 20), r.randint(0, 20), r.randrange(5)) + struct.pack(">H", flags)
    puntos = punto(*rad[0]) + punto(*rad[1]) if refina and rt == 0 else b""
    eleg = Elige(r)
    if not huffman:
        mq = MQ()
        cx = collections.defaultdict(dict)
        entero(mq, cx["dt"], primera)
        for dt, dfs, en in inst:
            entero(mq, cx["dt"], dt)
            entero(mq, cx["fs"], dfs)
            for k, (i, it, ref, ds) in enumerate(en):
                if log:
                    entero(mq, cx["it"], it)
                iaid(mq, cx["id"], largo, i)
                if refina:
                    entero(mq, cx["ri"], 1 if ref else 0)
                    if ref:
                        dw, dh, rdx, rdy, nuevo = ref
                        for n_, v in (("rdw", dw), ("rdh", dh), ("rdx", rdx), ("rdy", rdy)):
                            entero(mq, cx[n_], v)
                        ref_bits(mq, cx_r, nuevo, simbolos[i], rt, rad, False, (dw >> 1) + rdx, (dh >> 1) + rdy)
                entero(mq, cx["ds"], None if k == len(en) - 1 else ds)
        d += puntos + struct.pack(">I", total) + mq.finish()
    else:
        primera = max(primera, 1)
        refinados = []
        for dt, dfs, en in inst:
            for i, it, ref, ds in en:
                if ref:
                    dw, dh, rdx, rdy, nuevo = ref
                    q = MQ()
                    ref_bits(q, cx_r, nuevo, simbolos[i], rt, rad, False, (dw >> 1) + rdx, (dh >> 1) + rdy)
                    refinados.append((dw, dh, rdx, rdy, q.finish()))
        dss = [ds for _, _, en in inst for _, _, _, ds in en[:-1]]
        dts = [primera] + [max(x[0], 1) for x in inst]
        sfs, tfs = eleg([6, 7], [x[1] for x in inst] or [0])
        sds, tds = eleg([8, 9, 10], dss or [0], True)
        sdt, tdt = eleg([11, 12, 13], dts)
        rtab = []
        for k, nombre in enumerate(("rdw", "rdh", "rdx", "rdy")):
            rtab.append(eleg([14, 15], [x[k] for x in refinados] or [0]))
        ssz, tsz = eleg([1], [len(x[4]) for x in refinados] or [0])
        hflags = sfs | (sds << 2) | (sdt << 4) | (rtab[0][0] << 6) | (rtab[1][0] << 8) | (rtab[2][0] << 10) | (rtab[3][0] << 12) | (ssz << 14)
        if not refina:
            # Los selectores de refinamiento consumen tablas propias aunque no se usen.
            pass
        d += struct.pack(">H", hflags) + puntos + struct.pack(">I", total)
        bits = Bits()
        # Todos los códigos de símbolo con la misma longitud; la tabla de carreras, 6 bits por código.
        largo_c = max(1, largo)
        for _ in range(35):
            bits.put(6, 4)
        k = 0
        while k < len(simbolos):
            q = len(simbolos) - k
            if k and q >= 3 and r.random() < 0.5:
                n = r.randint(3, min(6, q))
                bits.put(32, 6)
                bits.put(n - 3, 2)
            else:
                n = 1
                bits.put(largo_c, 6)
            k += n
        bits.align()
        tdt.put(bits, primera)
        k = 0
        for dt, dfs, en in inst:
            tdt.put(bits, max(dt, 1))
            tfs.put(bits, dfs)
            for j, (i, it, ref, ds) in enumerate(en):
                if log:
                    bits.put(it, log)
                bits.put(i, largo_c)
                if refina:
                    bits.put(1 if ref else 0, 1)
                    if ref:
                        dw, dh, rdx, rdy, datos = refinados[k]
                        k += 1
                        for (_, t), v in zip(rtab, (dw, dh, rdx, rdy)):
                            t.put(bits, v)
                        tsz.put(bits, len(datos))
                        bits.bytes(datos)
                tds.put(bits, None if j == len(en) - 1 else ds)
        d += bits.done()
    propias = [f.add(53, [], p) for p in eleg.propias]
    tipo = tipo or r.choice([6, 6, 7, 4])
    return f.add(tipo, propias + list(ids), d), tipo, w, h


def caso_simbolos(r, huffman=None, refagg=None):
    f = Flujo(r)
    a, exp_a, est = diccionario(r, f, [], [], huffman=huffman, refagg=refagg if refagg is not None else False)
    hasta = len(f.partes)
    ids, simbolos = [a], exp_a
    if r.random() < 0.6 or refagg:
        heredar = r.random() < 0.85 or refagg
        b, exp_b, est = diccionario(r, f, exp_a if heredar else [], [a] if heredar else [], previo=est, huffman=huffman, refagg=refagg)
        if heredar:
            ids, simbolos = [b], exp_b
            if est["id"] == b and a in ids:
                pass
        else:
            ids, simbolos = [a, b], exp_a + exp_b
        hasta = len(f.partes)
    n, tipo, w, h = texto(r, f, ids, simbolos, huffman=huffman)
    if tipo == 4:
        rt = 1
        q = MQ()
        nuevo = al_azar(r, w, h)
        ref_bits(q, {}, nuevo, al_azar(r, w, h), rt, [], False, 0, 0)
        f.add(42, [n], info(w, h, 0, 0, 0) + b"\x01" + q.finish())
    return f.split(pagina(96, 80, r.choice([0, 4])), hasta)


# --- semitonos, tiras y organización ------------------------------------------

def patrones(r, pw, ph, n):
    tira = al_azar(r, pw * n, ph)
    if r.random() < 0.35:
        return struct.pack(">BBBI", 1, pw, ph, n - 1) + mmr(tira, r.random() < 0.7)
    t = r.randrange(4)
    mq = MQ()
    a = [(-pw, 0)] + NOMINAL[t][1:4]
    gen_bits(mq, {}, tira, t, a, False)
    return struct.pack(">BBBI", t << 1, pw, ph, n - 1) + mq.finish()


def caso_semitonos(r):
    f = Flujo(r)
    ids, total = [], 0
    for _ in range(r.choice([1, 1, 2])):
        pw, ph, n = r.randint(1, 12), r.randint(1, 12), r.randint(1, 17)
        ids.append(f.add(16, [], patrones(r, pw, ph, n)))
        total += n
    hasta = len(f.partes)
    gw, gh = r.randint(0 if r.random() < 0.05 else 1, 14), r.randint(0 if r.random() < 0.05 else 1, 12)
    w, h = r.randint(1, 80), r.randint(1, 60)
    usa_mmr, t = r.random() < 0.3, r.randrange(4)
    skip = r.random() < 0.3 and not usa_mmr
    op, defecto = r.randrange(5), r.randrange(2)
    gx, gy = r.randint(-20 * 256, 20 * 256), r.randint(-20 * 256, 20 * 256)
    rx, ry = r.choice([r.randint(0, 12 * 256), 8 * 256]), r.choice([0, 0, r.randint(0, 12 * 256)])
    flags = (1 if usa_mmr else 0) | (t << 1) | (8 if skip else 0) | (op << 4) | (defecto << 7)
    d = info(w, h, r.randint(0, 9), r.randint(0, 9), r.randrange(5))
    d += struct.pack(">BIIiiHH", flags, gw, gh, gx, gy, rx, ry)
    planos = max(1, (total - 1).bit_length())
    if usa_mmr:
        for _ in range(planos):
            d += mmr(al_azar(r, gw, gh), True)
    elif r.random() < 0.5:
        d += r.randbytes(r.randint(0, 80))
    else:
        mq, cx = MQ(), {}
        a = [(3 if t <= 1 else 2, -1)] + NOMINAL[t][1:4]
        mapa_skip = None
        if skip:
            pw = 1
            mapa_skip = None
        for _ in range(planos):
            gen_bits(mq, cx, al_azar(r, gw, gh), t, a, False, mapa_skip)
        d += mq.finish()
    tipo = r.choice([22, 23, 20])
    n = f.add(tipo, ids, d)
    if tipo == 20:
        q = MQ()
        ref_bits(q, {}, al_azar(r, w, h), al_azar(r, w, h), 1, [], False, 0, 0)
        f.add(42, [n], info(w, h, 0, 0, 0) + b"\x01" + q.finish())
    return f.split(pagina(96, 80, r.choice([0, 4])), hasta)


def caso_tiras(r):
    ancho = r.randint(1, 60)
    out = pagina(ancho, 0xffffffff, r.choice([0, 4]))
    y, n = 0, 2
    for _ in range(r.randint(1, 4)):
        alto = r.randint(1, 12)
        for _ in range(r.randint(0, 2)):
            m = al_azar(r, r.randint(1, 60), r.randint(1, alto))
            t, d = region_generica(r, m, r.randint(0, 8), y + r.randint(0, 3), r.randrange(5))
            out += seg(n, t, [], d)
            n += 1
        y += alto
        out += seg(n, 50, [], struct.pack(">I", y - 1 if r.random() < 0.9 else r.randint(0, 100)))
        n += 1
    if r.random() < 0.5:
        out += seg(n, 49, [], b"")
        out += seg(n + 1, 39, [], info(8, 8) + b"\x00" + r.randbytes(20))
    return out, b""


def caso_operadores(r):
    """Una página con un fondo y una región por cada operador, saliéndose por los lados."""
    out = pagina(40, 30, r.choice([0, 4]))
    n = 2
    for op in r.sample(range(8), r.randint(2, 6)):
        m = al_azar(r, r.randint(1, 30), r.randint(1, 20))
        t, d = region_generica(r, m, r.choice([0, 5, 30, 39, 40, 2**31, 2**32 - 1]) if r.random() < 0.3 else r.randint(0, 39), r.randint(0, 29), op)
        out += seg(n, t, [], d)
        n += 1
    return out, b""


FILE_ID = b"\x97JB2\r\n\x1a\n"


def caso_organizacion(r):
    """Cabecera de fichero, acceso aleatorio, referencias largas, números grandes y longitud desconocida."""
    m = al_azar(r, r.randint(1, 30), r.randint(1, 20))
    clase = r.randrange(4)
    if clase == 0:
        data, glob = r.choice([caso_generica, caso_simbolos])(r)
        flags = r.choice([1, 3])
        cab = FILE_ID + bytes([flags]) + (b"" if flags & 2 else struct.pack(">I", 1))
        return cab + data, glob
    if clase == 1:
        datos = [struct.pack(">IIIIBH", 40, 30, 0, 0, 0, 0)]
        t, d = region_generica(r, m, 1, 2, 0)
        datos.append(d)
        datos.append(b"")
        cabs = b""
        for k, (tipo, d) in enumerate(zip([48, t, 51], datos)):
            cabs += seg(k, tipo, [], b"", largo=len(d))
        flags = r.choice([0, 2])
        cab = FILE_ID + bytes([flags]) + (b"" if flags & 2 else struct.pack(">I", 1))
        return cab + cabs + b"".join(datos), b""
    if clase == 2:
        usa_mmr = r.random() < 0.4
        if usa_mmr:
            cuerpo = info(m.w, m.h) + b"\x01" + mmr(m, False) + b"\x00\x00"
        else:
            mq = MQ()
            gen_bits(mq, {}, m, 0, NOMINAL[0], False)
            cuerpo = info(m.w, m.h) + b"\x00" + b"".join(punto(*p) for p in NOMINAL[0]) + mq.finish()
        cuerpo += struct.pack(">I", r.choice([m.h, max(0, m.h - 3), m.h + 5]))
        return pagina(40, 30) + seg(2, 39, [], cuerpo, largo=0xffffffff) + seg(3, 49, [], b""), b""
    # Números de segmento grandes y muchas referencias.
    base = r.choice([250, 300, 65530, 65540, 2**31])
    out = pagina(40, 30)
    refs = []
    for k in range(r.randint(1, 8)):
        t, d = region_generica(r, al_azar(r, 8, 8), 0, 0, 0, tipo=36)
        out += seg(base + k, t, [], d, pagina_larga=r.random() < 0.3)
        refs.append(base + k)
    q = MQ()
    ref_bits(q, {}, al_azar(r, 8, 8), al_azar(r, 8, 8), 1, [], False, 0, 0)
    r.shuffle(refs)
    out += seg(base + 20, 42, refs, info(8, 8, 3, 3, 0) + b"\x01" + q.finish())
    return out, b""


# --- un caso por texto de error -----------------------------------------------

def casos_de_error():
    r = random.Random(7)
    p = pagina(64, 64)
    u = lambda t, refs, d, n=2: seg(n, t, refs, d)
    cod = lambda tabla, v: (tabla.put(b := Bits(), v), b)[1]

    def huff(*pasos):
        b = Bits()
        for x in pasos:
            if x[0] == "raw":
                b.put(x[1], x[2])
            elif x[0] == "bytes":
                b.bytes(x[1])
            else:
                ESTANDAR[x[0]].put(b, x[1])
        return b.done()

    def sd(flags, exp, new, cuerpo, pts=b""):
        return struct.pack(">H", flags) + pts + struct.pack(">II", exp, new) + cuerpo

    def aritm(*pasos):
        mq = MQ()
        cx = collections.defaultdict(dict)
        for nombre, v in pasos:
            if nombre == "id":
                iaid(mq, cx["id"], v[0], v[1])
            else:
                entero(mq, cx[nombre], v)
        return mq.finish()

    pts0 = b"".join(punto(*x) for x in NOMINAL[0])
    dic = lambda: u(0, [], sd(1, 1, 1, huff((4, 2), (2, 8), (2, None), (1, 0), ("bytes", b"\xff\x00"), (1, 0), (1, 1))), 1)
    out = []
    out.append(p + u(39, [], info(1 << 30, 1, 0, 0, 0) + b"\x01"))
    out.append(pagina(1 << 29, 1) + u(39, [], info(8, 8) + b"\x01"))
    grande = info(16384, 16384) + b"\x01"
    out.append(pagina(8, 2) + b"".join(u(36, [], grande, n) for n in range(2, 8)))
    out.append(p + u(36, [], info(8, 8) + b"\x00" + b"\x00\x00" + pts0[2:]))
    out.append(p + u(16, [], struct.pack(">BBBI", 0, 0, 4, 1)))
    out.append(p + u(16, [], struct.pack(">BBBI", 0, 4, 4, 1 << 17)))
    pats = u(16, [], patrones(r, 4, 4, 2), 2)
    out.append(p + pats + seg(3, 22, [2], info(8, 8) + struct.pack(">BIIiiHH", 0, 1 << 27, 1, 0, 0, 1024, 0)))
    out.append(p + u(22, [], info(8, 8) + struct.pack(">BIIiiHH", 0, 2, 2, 0, 0, 1024, 0)))
    out.append(p + u(0, [], sd(1, 1, 1, b""), 1))
    out.append(p + u(53, [], struct.pack(">Bii", 0x0a, 0, 1) + b"\xff" * 12, 3))
    lineas_largas = Bits()
    for _ in range(3):
        lineas_largas.put(40, 6)
        lineas_largas.put(0, 1)
    out.append(p + u(53, [], struct.pack(">Bii", 5 << 1, 0, 1) + lineas_largas.done() + bytes(4), 3))
    out.append(p + u(53, [], b"\x00\x00\x00", 3))
    out.append(p + u(53, [], struct.pack(">Bii", 0x70, 0, 100) + b"\xff" * 8, 3))
    out.append(p + u(53, [], struct.pack(">Bii", 0, 0, 1 << 20) + bytes(40000), 3))
    # Una tabla propia con un solo código de longitud 2: los demás son desconocidos.
    b = Bits()
    for x in (2, 0, 0, 0):
        b.put(x, 2 if x == 2 else 1) if False else None
    b = Bits()
    b.put(2, 2)
    b.put(0, 1)
    b.put(0, 2)
    b.put(0, 2)
    rara = u(53, [], struct.pack(">Bii", 0x02, 0, 1) + b.done(), 1)
    out.append(p + rara + u(0, [1], sd(1 | (3 << 2), 1, 1, b"\xff\xff")))
    out.append(p + u(0, [], sd(1, 1, 1, huff((4, 2), (2, None), (4, -1000 if False else 1))), 1))
    out.append(p + u(0, [], sd(1 | (3 << 2), 1, 1, b"\x00"), 1))
    out.append(p + u(0, [], sd(0, 0, 1 << 20, b"", pts0), 1))
    out.append(p + u(0, [], sd(0, 1, 1, aritm(("dh", -5)), pts0), 1))
    out.append(p + u(0, [], sd(0, 1, 1, aritm(("dh", 5), ("dw", -5)), pts0), 1))
    out.append(p + u(0, [], sd(0, 1, 1, aritm(("dh", 1000000), ("dw", 1000000)), pts0), 1))
    out.append(p + u(0, [], sd(2 | 0x1000, 1, 1, aritm(("dh", 5), ("dw", 5), ("ai", -3)), pts0), 1))
    out.append(p + u(0, [], sd(2 | 0x1000, 1, 1, aritm(("dh", 5), ("dw", 5), ("ai", 1), ("id", (0, 0)), ("rdx", 0), ("rdy", 0)), pts0), 1))
    out.append(p + u(0, [], sd(2 | 0x1000, 1, 1, aritm(("dh", 5), ("dw", 5), ("ai", None)), pts0), 1))
    # Huffman con agregación: un tamaño negativo de la tabla propia.
    neg = struct.pack(">Bii", 0x02 | 0x20, -4, 4)
    b = Bits()
    for x in (2, 3, 2, 3):
        pass
    b.put(2, 2)
    b.put(3, 3)
    b.put(2, 2)
    b.put(2, 2)
    tneg = u(53, [], neg + b.done(), 3)
    base = dic()
    cuerpo = Bits()
    ESTANDAR[4].put(cuerpo, 2)
    ESTANDAR[2].put(cuerpo, 8)
    ESTANDAR[2].put(cuerpo, None)
    cuerpo.put(0, 2)
    cuerpo.put(0, 3)
    out.append(p + tneg + u(0, [3], sd(1 | (1 << 6), 1, 1, cuerpo.done()), 4))
    out.append(p + u(0, [], sd(0, 1, 1, aritm(("dh", 1), ("dw", 1)) + b"", pts0), 1))
    out.append(p + u(0, [], sd(1, 1, 1, huff((4, 2), (2, 8), (2, None), (1, 0), ("bytes", b"\xff\x00"), (1, 5), (1, 0))), 1))
    out.append(p + u(0, [], sd(1, 0, 1, huff((4, 2), (2, 8), (2, None), (1, 0), ("bytes", b"\xff\x00"), (1, 0), (1, 1))), 1))
    out.append(p + dic() + u(6, [1], info(16, 16) + struct.pack(">HHI", 0x11, 0, 1) + huff(*[("raw", 1 if k == 32 else 0, 4) for k in range(35)], ("raw", 0, 8))))
    st = b"\x00" * 0
    out.append(p + dic() + u(6, [1], info(16, 16) + struct.pack(">HI", 0x10, 1) + aritm(("dt", 0), ("dt", 0), ("fs", 0), ("id", (0, 0)), ("ds", None))))
    out.append(p + u(6, [], info(16, 16) + struct.pack(">HI", 0x10, 1) + aritm(("dt", 0), ("dt", 0), ("fs", 0), ("ds", None))))
    out.append(p + u(6, [], info(16, 16) + struct.pack(">HI", 0x10, 1) + aritm(("dt", None))))
    out.append(p + dic() + u(6, [1], info(16, 16) + struct.pack(">HI", 0x12 | 0x8000, 1) + aritm(("dt", 0), ("dt", 0), ("fs", 0), ("id", (0, 0)), ("ri", 1), ("rdw", -100), ("rdh", 0), ("rdx", 0), ("rdy", 0))))
    out.append(p + dic() + u(6, [1], info(16, 16) + struct.pack(">HI", 0x12 | 0x8000, 1) + aritm(("dt", 0), ("dt", 0), ("fs", 0), ("id", (0, 0)), ("ri", 1), ("rdw", 1 << 31), ("rdh", 0), ("rdx", 0), ("rdy", 0))))
    out.append(p + u(6, [9], info(8, 8) + bytes(6)))
    out.append(p + u(38, [], info(8, 8) + b"\x10"))
    out.append(pagina(1 << 14, 0xffffffff) + seg(2, 50, [], struct.pack(">I", 1 << 20)))
    out.append(pagina(1 << 20, 0xffffffff) + seg(2, 39, [], info(8, 8, 0, 1000) + b"\x01"))
    out.append(seg(1, 39, [], info(8, 8) + b"\x01"))
    out.append(seg(1, 42, [], info(8, 8) + b"\x01"))
    out.append(b"")
    muchos = u(16, [], struct.pack(">BBBI", 1, 1, 1, 65535), 1)
    out.append(p + muchos + u(22, [1, 1], info(8, 8) + bytes(21)))
    out.append(pagina(8, 8) + u(39, [], info(1 << 21, 1) + b"\x01"))
    out.append(p + u(48, [], b"\x00\x00"))
    out.append(pagina(8, 0xffffffff) + seg(2, 50, [], b"\x00"))
    # La cuenta de referencias fuera de tope y la tira sin anterior.
    out.append(p + struct.pack(">IB", 2, 39) + struct.pack(">I", 0xe0000000 | 70000) + bytes(9000))
    tab = struct.pack(">Bii", 0, 0, 2)
    b = Bits()
    for x in (1, 1, 1, 1):
        b.put(x, 1)
        b.put(0, 1) if False else None
    out.append(p + u(53, [], tab + b"\x50\x00\x00", 1) + u(0, [1], sd(1 | (3 << 2), 1, 1, b"\x00\x00\x00"), 2))
    return out


# --- PDF reales ----------------------------------------------------------------

ESPACIO = b"\x00\t\n\x0c\r "
DELIM = b"()<>[]{}/%"


def objeto(b, i, nivel=0):
    """Un analizador mínimo de objetos PDF: (valor, posición)."""
    n = len(b)
    while i < n and (b[i] in ESPACIO or b[i] == 37):
        if b[i] == 37:
            while i < n and b[i] not in b"\r\n":
                i += 1
        else:
            i += 1
    if i >= n or nivel > 40:
        raise ValueError
    c = b[i]
    if b.startswith(b"<<", i):
        d, i = {}, i + 2
        while True:
            while i < n and b[i] in ESPACIO:
                i += 1
            if b.startswith(b">>", i):
                return d, i + 2
            k, i = objeto(b, i, nivel + 1)
            v, i = objeto(b, i, nivel + 1)
            if not isinstance(k, str):
                raise ValueError
            d[k] = v
    if c == 91:
        a, i = [], i + 1
        while True:
            while i < n and b[i] in ESPACIO:
                i += 1
            if i < n and b[i] == 93:
                return a, i + 1
            v, i = objeto(b, i, nivel + 1)
            a.append(v)
    if c == 47:
        j = i + 1
        while j < n and b[j] not in ESPACIO and b[j] not in DELIM:
            j += 1
        return b[i + 1:j].decode("latin-1"), j
    if c == 60:
        j = b.index(b">", i)
        return None, j + 1
    if c == 40:
        hondo, j = 0, i
        while j < n:
            if b[j] == 92:
                j += 2
                continue
            hondo += 1 if b[j] == 40 else -1 if b[j] == 41 else 0
            j += 1
            if not hondo:
                return None, j
        raise ValueError
    m = re.compile(rb"(\d{1,10})\s+(\d{1,5})\s+R(?![A-Za-z])").match(b, i)
    if m:
        return ("R", int(m.group(1))), m.end()
    j = i
    while j < n and b[j] not in ESPACIO and b[j] not in DELIM:
        j += 1
    if j == i:
        raise ValueError
    t = b[i:j]
    try:
        return int(t), j
    except ValueError:
        return None if t == b"null" else t == b"true" if t in (b"true", b"false") else 0.0, j


def jbig2_de_pdf(b):
    """(datos, globales, ancho, alto) de cada flujo JBIG2Decode, o None si el PDF está cifrado."""
    objs = {}
    for m in re.finditer(rb"(?<![\d])(\d{1,10})\s+(\d{1,5})\s+obj\b", b):
        try:
            v, i = objeto(b, m.end())
        except (ValueError, IndexError, RecursionError):
            continue
        s = re.compile(rb"\s*stream(\r\n|\n|\r)").match(b, i)
        objs[int(m.group(1))] = (v, s.end() if s else None)

    def vale(v):
        k = 0
        while isinstance(v, tuple) and k < 8:
            v = objs.get(v[1], (None, None))[0]
            k += 1
        return v

    def crudo(num):
        d, ini = objs[num]
        largo = vale(d.get("Length"))
        fin = ini + largo if isinstance(largo, int) else -1
        if fin < 0 or b"endstream" not in b[fin:fin + 20]:
            fin = b.find(b"endstream", ini)
            while fin > ini and b[fin - 1] in b"\r\n":
                fin -= 1
        return b[ini:fin]

    def filtros(d):
        f, p = vale(d.get("Filter")), vale(d.get("DecodeParms"))
        f = [] if f is None else [vale(x) for x in f] if isinstance(f, list) else [f]
        p = [vale(x) for x in p] if isinstance(p, list) else [p]
        return f, p + [None] * len(f)

    def aplica(nombre, dato):
        if nombre in ("FlateDecode", "Fl"):
            return zlib.decompressobj().decompress(dato, 1 << 26)
        if nombre in ("ASCIIHexDecode", "AHx"):
            return bytes.fromhex(re.sub(rb"\s|>.*", b"", dato, flags=re.S).decode())
        if nombre in ("ASCII85Decode", "A85"):
            dato = dato.strip()
            return base64.a85decode(dato[:dato.find(b"~>")] if b"~>" in dato else dato)
        raise ValueError(nombre)

    for num, (d, ini) in list(objs.items()):
        if ini is not None and isinstance(d, dict) and d.get("Type") == "ObjStm":
            try:
                datos = crudo(num)
                for f in filtros(d)[0]:
                    datos = aplica(f, datos)
                primero, cuantos = vale(d["First"]), vale(d["N"])
                cab = [int(x) for x in datos[:primero].split()]
                for k in range(cuantos):
                    n_, off = cab[2 * k], cab[2 * k + 1]
                    if n_ not in objs:
                        objs[n_] = (objeto(datos, primero + off)[0], None)
            except (ValueError, KeyError, IndexError, zlib.error, TypeError):
                pass
    cifrado = b"/Encrypt" in b
    out = []
    for num, (d, ini) in objs.items():
        if ini is None or not isinstance(d, dict):
            continue
        try:
            f, p = filtros(d)
            if "JBIG2Decode" not in f:
                continue
            datos = crudo(num)
            k = f.index("JBIG2Decode")
            for x in f[:k]:
                datos = aplica(x, datos)
            glob = b""
            parms = p[k]
            if isinstance(parms, dict) and isinstance(parms.get("JBIG2Globals"), tuple):
                g = parms["JBIG2Globals"][1]
                gd, gini = objs[g]
                if gini is not None:
                    glob = crudo(g)
                    for x in filtros(gd)[0]:
                        glob = aplica(x, glob)
            w, h = vale(d.get("Width")), vale(d.get("Height"))
            out.append((datos, glob, w if isinstance(w, int) else 0, h if isinstance(h, int) else 0, cifrado))
        except (ValueError, KeyError, IndexError, zlib.error, TypeError):
            continue
    return out


def reales(carpetas):
    vistos, out, pdfs, cifrados = set(), [], 0, 0
    for c in carpetas:
        for raiz, _, ficheros in sorted(os.walk(c)):
            for nombre in sorted(ficheros):
                if not nombre.lower().endswith(".pdf"):
                    continue
                with open(os.path.join(raiz, nombre), "rb") as h:
                    b = h.read()
                if b"JBIG2Decode" not in b:
                    continue
                pdfs += 1
                for datos, glob, w, alto, cifrado in jbig2_de_pdf(b):
                    clave = hashlib.sha1(datos + b"|" + glob).digest()
                    if clave in vistos:
                        continue
                    vistos.add(clave)
                    cifrados += cifrado
                    # Sin /Width o /Height, un tope cualquiera.
                    out.append((datos, glob, max(0, (w + 7) // 8 * alto) or 1 << 24))
    return out, pdfs, cifrados


# --- cortes y mutaciones -------------------------------------------------------

def muta(r, data, glob):
    d, g = bytearray(data), bytearray(glob)
    blanco = g if g and r.random() < 0.4 else d
    if not blanco:
        return bytes(d), bytes(g)
    clase = r.randrange(8)
    if clase == 0:
        del blanco[r.randrange(len(blanco)):]
    elif clase == 1:
        for _ in range(r.randint(1, 4)):
            blanco[r.randrange(len(blanco))] ^= 1 << r.randrange(8)
    elif clase == 2:
        for _ in range(r.randint(1, 4)):
            blanco[r.randrange(len(blanco))] = r.choice([0, 0xff, 1, 0x7f, 0x80, r.randrange(256)])
    elif clase == 3:
        at = r.randrange(len(blanco))
        blanco[at:at] = r.randbytes(r.randint(1, 6))
    elif clase == 4:
        at = r.randrange(len(blanco))
        del blanco[at:at + r.randint(1, 8)]
    else:
        # En los últimos tres cuartos: los datos más que las cabeceras.
        for _ in range(r.randint(1, 3)):
            at = r.randrange(len(blanco) // 4, len(blanco))
            blanco[at] = r.randrange(256)
    return bytes(d), bytes(g)


# --- ejecución -----------------------------------------------------------------

ERRORES = ["segmento cortado", "mapa demasiado grande", "demasiado trabajo", "píxel adaptativo sin decodificar aún",
           "diccionario de patrones no válido", "rejilla de semitonos demasiado grande", "semitonos sin patrones",
           "datos Huffman cortados", "código Huffman demasiado largo", "código Huffman desconocido",
           "fuera de banda inesperado", "tabla Huffman cortada", "tabla Huffman no válida",
           "tabla Huffman estándar desconocida", "demasiadas referencias", "demasiados símbolos",
           "falta una tabla Huffman propia", "altura de símbolo no válida", "anchura de símbolo no válida",
           "símbolos demasiado grandes", "agregación negativa", "símbolo inexistente", "tamaño negativo",
           "marcas de exportación no válidas", "el diccionario no exporta lo que declara", "repetición sin anterior",
           "refinamiento de tamaño negativo", "falta un segmento referido", "plantilla de 12 píxeles adaptativos",
           "demasiados mapas guardados", "página demasiado grande", "región sin página", "sin información de página",
           "demasiados patrones", "anchura MMR no válida"]


def hostiles():
    """Los de `vector_tests.rs`: se mide además el tiempo y la memoria."""
    def patr(n, lado, cuantos):
        return seg(n, 16, [], struct.pack(">BBBI", 1, lado, lado, cuantos - 1))

    def semi(refs, lado, rejilla):
        d = info(lado, lado) + b"\x00" + struct.pack(">IIII", rejilla, rejilla, 0, 0)
        d += bytes((((i * 2654435761) & 0xffffffff) >> 13) & 0xff for i in range(4096))
        return seg(9, 22, refs, d)

    def tabla(n):
        return seg(n, 53, [], b"\x00" + struct.pack(">II", 0, 1 << 16) + b"\xaa" * ((1 << 14) + 1))

    p = pagina(255, 255)
    return {
        "referencias": p + patr(1, 1, 1 << 16) + semi([1] * 4000, 255, 1),
        "patrones": p + b"".join(patr(n, 1, 1 << 16) for n in range(1, 600)),
        "tablas": p + b"".join(tabla(n) for n in range(1, 600)),
        "celdas": p + patr(1, 1, 1) + patr(2, 255, 1) + semi([1, 2], 255, 2048),
    }


def empaqueta(casos):
    return b"".join(struct.pack("<IIQ", len(d), len(g), l) + d + g for d, g, l, _ in casos)


def corre(binario, modo, ruta, limite=900):
    p = subprocess.run([binario, modo, ruta], capture_output=True, timeout=limite)
    partes = p.stdout.split(b"caso ")[1:]
    return [x.split(b"\n", 1)[1] if b"\n" in x else b"" for x in partes], p.returncode, p.stderr[-600:]


def medida(binario, ruta):
    """Instrucciones, segundos y pico de memoria según `/usr/bin/time -l`."""
    t = time.time()
    p = subprocess.run(["/usr/bin/time" if sys.platform == "darwin" else "/tmp/teseo-blood/bin/mide", "-l", binario, "jbig2", ruta], capture_output=True, timeout=120)
    e = p.stderr.decode()
    mem = int(re.search(r"(\d+)\s+maximum resident set size", e).group(1))
    return time.time() - t, mem >> 20, p.stdout, p.returncode


def tablas_al_azar(r):
    casos = []
    for n in range(0, 18):
        for _ in range(4):
            s = r.randbytes(r.randint(0, 900))
            casos.append((0, n, b"", s))
    for _ in range(500):
        x = propia(r, [r.randint(-200, 200) for _ in range(r.randint(1, 4))], r.random() < 0.5)
        if x is None:
            continue
        t = bytearray(x[0])
        if r.random() < 0.6:
            for _ in range(r.randint(1, 3)):
                k = r.randrange(len(t))
                t[k] = r.randrange(256)
        if r.random() < 0.2:
            del t[r.randrange(len(t)):]
        if len(t) >= 9:
            # Un intervalo enorme solo llena la tabla hasta su tope; basta probarlo pocas veces.
            low, high = struct.unpack(">ii", t[1:9])
            if high - low > 100000 and r.random() < 0.95:
                t[5:9] = struct.pack(">i", min(2**31 - 1, low + r.randint(0, 500)))
        casos.append((1, len(t), bytes(t), r.randbytes(r.randint(0, 200))))
    return casos


def main():
    r = random.Random(ARG.semilla)
    casos = []                      # (datos, globales, tope, clase)
    bases = []

    def pon(data, glob, limite, clase, base=True):
        casos.append((data, glob, limite, clase))
        if base:
            bases.append((data, glob, limite, clase))

    fix = os.path.join(ARG.src, "jbig2/fixtures")
    nfix = 0
    for nombre in sorted(os.listdir(fix)):
        with open(os.path.join(fix, nombre), "rb") as h:
            b = h.read()
        nfix += 1
        pon(b, b"", 1 << 20, "fixtures")
        for lim in (0, 49, 1000, 20000, 1 << 62, 2**64 - 1):
            pon(b, b"", lim, "fixtures-tope", False)

    hechos = [("genérica", caso_generica, 450), ("genérica-cruda", caso_generica_cruda, 500), ("mmr-cruda", caso_mmr_cruda, 300),
              ("refinamiento", caso_refinamiento, 450),
              ("símbolos-aritm", lambda r: caso_simbolos(r, False, False), 260),
              ("símbolos-aritm-refagg", lambda r: caso_simbolos(r, False, True), 260),
              ("símbolos-huffman", lambda r: caso_simbolos(r, True, False), 260),
              ("símbolos-huffman-refagg", lambda r: caso_simbolos(r, True, True), 260),
              ("símbolos-mezcla", caso_simbolos, 200),
              ("semitonos", caso_semitonos, 450), ("tiras", caso_tiras, 250), ("operadores", caso_operadores, 200),
              ("organización", caso_organizacion, 250)]
    for clase, fn, n in hechos:
        for _ in range(n):
            data, glob = fn(r)
            limite = r.choice([1 << 20] * 8 + [0, 1, 7, 40, 200])
            pon(data, glob, limite, clase)

    for d in casos_de_error():
        pon(d, b"", r.choice([1 << 20]), "errores")
        pon(d, b"", 1 << 40, "errores", False)

    reals, npdf, ncif = reales(ARG.pdf)
    for datos, glob, justo in reals:
        casos.append((datos, glob, justo, "reales"))
    pequenos = sorted(reals, key=lambda x: len(x[0]) + len(x[1]))
    for datos, glob, justo in pequenos[:40]:
        for lim in (0, justo // 3, justo * 2 + 9):
            casos.append((datos, glob, lim, "reales-tope"))
        for _ in range(6):
            d, g = muta(r, datos, glob)
            casos.append((d, g, justo, "reales-mutados"))
        casos.append((datos[:len(datos) // 2], glob, justo, "reales-cortados"))
        if glob:
            casos.append((datos, b"", justo, "reales-sin-globales"))
            casos.append((datos, glob[:len(glob) // 2], justo, "reales-cortados"))

    n0 = len(casos)
    for data, glob, limite, clase in bases:
        n = 40 if clase == "fixtures" else 3 if clase == "errores" else 2
        for _ in range(n):
            d, g = muta(r, data, glob)
            casos.append((d, g, limite, "mutados"))
        if data:
            k = 12 if clase == "fixtures" else 1
            for _ in range(k):
                casos.append((data[:r.randrange(len(data))], glob, limite, "cortados"))
    # Cortes byte a byte de unos pocos.
    for data, glob, limite, clase in [bases[i] for i in r.sample(range(len(bases)), 25)]:
        for k in range(min(len(data), 120)):
            casos.append((data[:k], glob, limite, "cortados"))

    tmp = ARG.guardar or tempfile.mkdtemp(prefix="jbig2-")
    os.makedirs(tmp, exist_ok=True)
    trozos = 24
    lotes = [casos[i::trozos] for i in range(trozos)]
    rutas = []
    for i, l in enumerate(lotes):
        rutas.append(os.path.join(tmp, "lote%02d.bin" % i))
        with open(rutas[-1], "wb") as h:
            h.write(empaqueta(l))

    def un_lote(i):
        a, ra, ea = corre(ARG.blood, "jbig2", rutas[i])
        b, rb, eb = corre(ARG.rust, "jbig2", rutas[i])
        return i, a, ra, ea, b, rb, eb

    difs, trampas, panicos = [], [], 0
    vistos, exito = collections.Counter(), collections.Counter()
    with cf.ThreadPoolExecutor(ARG.jobs) as ex:
        for i, a, ra, ea, b, rb, eb in ex.map(un_lote, range(trozos)):
            if rb != 0 or len(b) != len(lotes[i]):
                print("la referencia falla en", rutas[i], rb, len(b), eb)
                return 2
            for k, x in enumerate(b):
                clase = lotes[i][k][3]
                if x.startswith(b"ok "):
                    exito[clase] += 1
                elif x.startswith(b"PANIC"):
                    panicos += 1
                else:
                    texto_e = x.decode("utf-8", "replace")
                    for e in sorted(ERRORES, key=len, reverse=True):
                        if e in texto_e:
                            vistos[e] += 1
                            break
                    else:
                        vistos["? " + texto_e.strip()] += 1
                y = a[k] if k < len(a) else None
                if y != x and not (x.startswith(b"PANIC") and y in (None, b"")):
                    difs.append((rutas[i], k, clase, x[:120], None if y is None else y[:120]))
            if ra != 0:
                trampas.append((rutas[i], len(a) - 1, ra, ea))

    # Tablas Huffman.
    tablas = tablas_al_azar(r)
    ruta = os.path.join(tmp, "tablas.bin")
    with open(ruta, "wb") as h:
        for clase, n, t, s in tablas:
            h.write(struct.pack("<BII", clase, n, len(s)) + t + s)
    a, ra, ea = corre(ARG.blood, "jbig2-tablas", ruta)
    b, rb, eb = corre(ARG.rust, "jbig2-tablas", ruta)
    if rb != 0 or len(b) != len(tablas):
        print("la referencia falla en las tablas", rb, eb)
        return 2
    for k, x in enumerate(b):
        y = a[k] if k < len(a) else None
        for e in ERRORES:
            if e.encode() in x:
                vistos[e] += 1
        if y != x and not x.startswith(b"PANIC"):
            difs.append((ruta, k, "tablas", x[:120], None if y is None else y[:120]))
    if ra != 0:
        trampas.append((ruta, len(a) - 1, ra, ea))

    # Hostiles: tiempo y memoria.
    medidas = []
    for nombre, d in hostiles().items():
        ruta = os.path.join(tmp, "hostil-%s.bin" % nombre)
        with open(ruta, "wb") as h:
            h.write(empaqueta([(d, b"", 1 << 20, nombre)]))
        ta, ma, oa, ca = medida(ARG.blood, ruta)
        tb, mb, ob, cb = medida(ARG.rust, ruta)
        if oa != ob or ca or cb:
            difs.append((ruta, 0, nombre, ob[:120], oa[:120]))
        medidas.append("%s: Blood %.2fs %dMB, Rust %.2fs %dMB" % (nombre, ta, ma, tb, mb))

    por_clase = collections.Counter(c[3] for c in casos)
    print("casos por clase (con salida correcta):",
          ", ".join("%s %d (%d)" % (c, n, exito[c]) for c, n in por_clase.items()))
    print("PDF con JBIG2: %d, flujos distintos: %d (%d de PDF cifrados); fixtures: %d; tablas: %d"
          % (npdf, len(reals), ncif, nfix, len(tablas)))
    print("errores vistos:", ", ".join("%s (%d)" % (e, n) for e, n in sorted(vistos.items(), key=lambda x: -x[1])))
    print("errores nunca vistos:", ", ".join(e for e in ERRORES if not vistos[e]) or "ninguno")
    print("hostiles:", "; ".join(medidas))
    print("pánicos en Rust: %d" % panicos)
    for d in difs[:8]:
        print("DIFIERE %s caso %d (%s)\n  rust  %r\n  blood %r" % d)
    for t in trampas[:5]:
        print("ABORTA %s en el caso %d, código %d: %s" % (t[0], t[1], t[2], t[3].decode("utf-8", "replace")))
    print("jbig2: %d casos, %d diferencias, %d abortos" % (len(casos) + len(tablas) + 4, len(difs), len(trampas)))
    if not ARG.guardar and not difs and not trampas:
        for f in os.listdir(tmp):
            os.remove(os.path.join(tmp, f))
        os.rmdir(tmp)
    elif difs or trampas:
        print("los casos quedan en", tmp)
    return 1 if difs or trampas else 0


if __name__ == "__main__":
    sys.exit(main())
