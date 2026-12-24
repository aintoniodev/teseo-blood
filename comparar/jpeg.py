"""Compara el modo `jpeg` de `comparar` (Blood) con `referencia` (Rust).

uso: python3 -I jpeg.py BLOOD RUST [CARPETA_DE_PDF...] [--jobs 2] [--guardar DIR]

Casos: los JPEG de los PDF, los que fabrican `cjpeg`, `jpegtran` y `sips` si
están, los de un codificador propio (coeficientes, tablas y barridos al azar),
y de los pequeños, cortes y miles de mutaciones. Cada programa lee un archivo
con muchos casos y da por caso las dimensiones, un resumen de cada fila y el
texto del error.
"""
import argparse, collections, concurrent.futures as cf, hashlib, os, random, re, shutil
import struct, subprocess, sys, tempfile, time, zlib

ZZ = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20,
      13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59,
      52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63]

ERRORES = ["falta SOI", "barrido sin marco", "JPEG SOF 0x", "datos truncados", "demasiados barridos",
    "faltan barridos", "falta una tabla", "JPEG: DRI", "precisión de DQT", "DQT truncado", "identificador de DQT",
    "DHT truncado", "clase de DHT", "identificador de DHT", "segmento sin longitud", "segmento truncado",
    "SOF truncado", " bits", "dimensiones no admitidas", "número de componentes no admitido", "componente no válido",
    "SOS vacío", "SOS no válido", "componente desconocido en SOS", "barridos parciales", "códigos de Huffman de más",
    "categoría DC", "coeficiente fuera del bloque", "código de Huffman", "falta un marcador de reinicio",
    "barrido progresivo no válido", "barrido fuera de la progresión", "coeficiente fuera de la banda",
    "coeficiente de refinamiento", "progresivo demasiado grande"]


def jpegs_de(carpeta):
    """Los flujos DCT (también los envueltos en Flate) de los PDF, sin repetir."""
    vistos, salida = set(), []
    for raiz, _, nombres in sorted(os.walk(carpeta)):
        for nombre in sorted(nombres):
            if not nombre.endswith(".pdf"):
                continue
            with open(os.path.join(raiz, nombre), "rb") as f:
                b = f.read()
            if b"DCT" not in b:
                continue
            for m in re.finditer(rb"stream\r?\n", b):
                i, dato = m.end(), None
                if b[i:i + 2] == b"\xff\xd8":
                    j = b.find(b"endstream", i)
                    dato = b[i:j]
                else:
                    cabeza = b[max(0, m.start() - 600):m.start()]
                    if b"DCT" in cabeza[cabeza.rfind(b"obj"):] and b"Fl" in cabeza:
                        j = b.find(b"endstream", i)
                        try:
                            x = zlib.decompressobj().decompress(b[i:j])
                            dato = x if x[:2] == b"\xff\xd8" else None
                        except zlib.error:
                            pass
                if dato is None:
                    continue
                h = hashlib.sha1(dato).digest()
                if h not in vistos:
                    vistos.add(h)
                    salida.append(dato)
    return salida


# --- codificador propio -------------------------------------------------------

def seg(marca, cuerpo):
    return bytes([0xFF, marca]) + struct.pack(">H", len(cuerpo) + 2) + cuerpo


class Bits:
    def __init__(self):
        self.out, self.acc, self.n = bytearray(), 0, 0

    def put(self, v, n):
        self.acc = (self.acc << n) | (v & ((1 << n) - 1))
        self.n += n
        while self.n >= 8:
            self.n -= 8
            b = (self.acc >> self.n) & 255
            self.out.append(b)
            if b == 255:
                self.out.append(0)
        self.acc &= (1 << self.n) - 1

    def flush(self):
        if self.n:
            self.put((1 << (8 - self.n)) - 1, 8 - self.n)


def tabla(r, simbolos):
    """Un código canónico válido con longitudes al azar, hasta 16 bits."""
    s = list(simbolos)
    r.shuffle(s)
    base = max(1, len(s).bit_length())
    largos = [min(16, base + (r.randrange(0, 17 - base) if r.random() < .3 else 0)) for _ in s]
    if r.random() < .3 and base <= 14:
        largos = [min(16, x + 2) for x in largos]
    orden = sorted(zip(largos, s))
    cuentas = [sum(1 for l, _ in orden if l == n) for n in range(1, 17)]
    codigos, code, i = {}, 0, 0
    for n in range(1, 17):
        for _ in range(cuentas[n - 1]):
            codigos[orden[i][1]] = (code, n)
            code += 1
            i += 1
        code <<= 1
    return codigos, bytes(cuentas) + bytes(x for _, x in orden)


def magnitud(v):
    n = abs(v).bit_length()
    return n, v if v >= 0 else v - 1 + (1 << n)


class Imagen:
    """Coeficientes al azar (en zigzag) y cómo escribirlos."""

    def __init__(self, r, progresivo=False, ancho=None, alto=None, comps=None):
        self.r = r
        self.ancho = ancho or r.choice([1, 7, 8, 9, 16, 17, 31, 33, 50, 64, r.randint(1, 90)])
        self.alto = alto or r.choice([1, 8, 9, 15, 16, 17, 33, r.randint(1, 70)])
        if comps is None:
            n = r.choice([1, 3, 3, 3, 4])
            ids = r.choice([[1, 2, 3, 4], [82, 71, 66, 65], [0, 1, 2, 3], [1, 1, 3, 4]])
            if r.random() < .5:
                pares = [r.choice([(2, 2), (2, 1), (1, 2), (4, 1), (1, 1)])] + [(1, 1)] * 3
            else:
                pares = [(r.randint(1, 4), r.randint(1, 4)) for _ in range(4)]
            comps = [(ids[i], *pares[i]) for i in range(n)]
        self.comps = comps
        hs = [1 if len(comps) == 1 else c[1] for c in comps]
        vs = [1 if len(comps) == 1 else c[2] for c in comps]
        self.hs, self.vs, self.hm, self.vm = hs, vs, max(hs), max(vs)
        self.mw = (self.ancho + 8 * self.hm - 1) // (8 * self.hm)
        self.mh = (self.alto + 8 * self.vm - 1) // (8 * self.vm)
        self.cub = [(((self.ancho * h + self.hm - 1) // self.hm + 7) // 8,
                     ((self.alto * v + self.vm - 1) // self.vm + 7) // 8) for h, v in zip(hs, vs)]
        self.restart = r.choice([0, 0, 1, 2, 3, 7, 100])
        self.progresivo = progresivo
        estilo = r.choice(["suave", "suave", "denso", "enorme"])
        self.coef = []
        for h, v in zip(hs, vs):
            bloques = []
            for _ in range(self.mw * h * self.mh * v):
                b = [0] * 64
                b[0] = r.randint(-1023, 1023)
                k = r.random()
                if estilo == "denso":
                    b[1:] = [r.randint(-60, 60) if r.random() < .6 else 0 for _ in range(63)]
                elif estilo == "enorme":
                    b[0] = r.choice([-1, 1]) * r.randint(0, 16000)
                    for _ in range(r.randint(0, 6)):
                        b[r.randrange(1, 64)] = r.choice([-1, 1]) * r.randint(1, 16383)
                elif k < .6:
                    for _ in range(r.randint(1, 8)):
                        b[r.choice([1, 2, 3, r.randrange(1, 64)])] = r.randint(-200, 200)
                bloques.append(b)
            self.coef.append(bloques)

    def cabecera(self, sof, dht):
        r = self.r
        out = bytearray(b"\xff\xd8")
        if r.random() < .25:
            out += seg(0xEE, b"Adobe\0\x64\0\0\0\0" + bytes([r.randrange(3)]))
        ancha = r.random() < .15
        for q in range(2):
            vals = [r.choice([1, 1, 2, 3, 16, 255]) for _ in range(64)]
            if ancha:
                vals = [r.choice([1, 300, 65535]) if r.random() < .1 else v for v in vals]
                out += seg(0xDB, bytes([0x10 | q]) + b"".join(struct.pack(">H", v) for v in vals))
            else:
                out += seg(0xDB, bytes([q]) + bytes(vals))
        out += dht
        if self.restart:
            out += seg(0xDD, struct.pack(">H", self.restart))
        out += seg(sof, struct.pack(">BHHB", 8, self.alto, self.ancho, len(self.comps)) + b"".join(
            bytes([i, h << 4 | v, min(n, 1)]) for n, (i, h, v) in enumerate(self.comps)))
        return out

    def tablas(self, progresivo):
        r = self.r
        dc = list(range(16))
        ac = list(range(256))
        self.dc = [tabla(r, dc), tabla(r, dc)]
        self.ac = [tabla(r, ac), tabla(r, ac)]
        return b"".join(seg(0xC4, bytes([i]) + self.dc[i][1]) + seg(0xC4, bytes([0x10 | i]) + self.ac[i][1])
                        for i in range(2))

    def sos(self, partes, ss, se, ah, al, tabla_de):
        ids = [c[0] for c in self.comps]
        cuerpo = bytes([len(partes)])
        for p in partes:
            cuerpo += bytes([ids[p], tabla_de[p] << 4 | tabla_de[p]])
        return seg(0xDA, cuerpo + bytes([ss, se, ah << 4 | al]))

    def recorrido(self, partes):
        """(número de MCU, [(componente, índice de bloque)])."""
        solo = len(partes) == 1
        ancho, alto = self.cub[partes[0]] if solo else (self.mw, self.mh)
        for m in range(ancho * alto):
            col, fila = m % ancho, m // ancho
            bloques = []
            for p in partes:
                h, v = (1, 1) if solo else (self.hs[p], self.vs[p])
                for b in range(h * v):
                    x, y = col * h + b % h, fila * v + b // h
                    bloques.append((p, y * self.mw * self.hs[p] + x))
            yield m, bloques

    def barrido(self, partes, ss, se, ah, al, tabla_de):
        bits, pred = Bits(), [0] * 4
        eob, correccion, rst = 0, [], 0
        ac = self.ac[tabla_de[partes[0]]][0]

        def vaciar():
            nonlocal eob, correccion
            if eob:
                n = eob.bit_length() - 1
                bits.put(*ac[n << 4])
                bits.put(eob, n)
                eob = 0
            for c in correccion:
                bits.put(c, 1)
            correccion = []

        for m, bloques in self.recorrido(partes):
            if self.restart and m and m % self.restart == 0:
                vaciar()
                bits.flush()
                bits.out += bytes([0xFF, 0xD0 + rst % 8])
                rst += 1
                pred = [0] * 4
            for p, i in bloques:
                b = self.coef[p][i]
                if not self.progresivo or ss == 0:
                    if ah == 0:
                        v = b[0] >> al
                        n, extra = magnitud(v - pred[p])
                        pred[p] = v
                        bits.put(*self.dc[tabla_de[p]][0][n])
                        bits.put(extra, n)
                    else:
                        bits.put(b[0] >> al & 1, 1)
                if not self.progresivo:
                    cero = 0
                    for k in range(1, 64):
                        if not b[k]:
                            cero += 1
                            continue
                        while cero > 15:
                            bits.put(*self.ac[tabla_de[p]][0][0xF0])
                            cero -= 16
                        n, extra = magnitud(b[k])
                        bits.put(*self.ac[tabla_de[p]][0][cero << 4 | n])
                        bits.put(extra, n)
                        cero = 0
                    if cero:
                        bits.put(*self.ac[tabla_de[p]][0][0])
                    continue
                if ss == 0:
                    continue
                mags = [abs(b[k]) >> al for k in range(ss, se + 1)]
                if ah == 0:
                    cero = 0
                    for k, mag in zip(range(ss, se + 1), mags):
                        if not mag:
                            cero += 1
                            continue
                        vaciar()
                        while cero > 15:
                            bits.put(*ac[0xF0])
                            cero -= 16
                        v = mag if b[k] > 0 else -mag
                        n, extra = magnitud(v)
                        bits.put(*ac[cero << 4 | n])
                        bits.put(extra, n)
                        cero = 0
                    if cero:
                        eob += 1
                        if eob == 0x7FFF or self.r.random() < .05:
                            vaciar()
                else:
                    ultimo = max([j for j, mag in enumerate(mags) if mag == 1], default=-1)
                    cero, pend = 0, []
                    for j, mag in enumerate(mags):
                        if not mag:
                            cero += 1
                            continue
                        while cero > 15 and j <= ultimo:
                            vaciar()
                            bits.put(*ac[0xF0])
                            cero -= 16
                            for c in pend:
                                bits.put(c, 1)
                            pend = []
                        if mag > 1:
                            pend.append(mag & 1)
                            continue
                        vaciar()
                        bits.put(*ac[cero << 4 | 1])
                        bits.put(int(b[ss + j] > 0), 1)
                        for c in pend:
                            bits.put(c, 1)
                        cero, pend = 0, []
                    if cero or pend:
                        eob += 1
                        correccion += pend
                        if eob == 0x7FFF or self.r.random() < .05:
                            vaciar()
        vaciar()
        bits.flush()
        return bytes(bits.out)

    def secuencial(self):
        r = self.r
        dht = self.tablas(False)
        out = self.cabecera(r.choice([0xC0, 0xC1]), dht)
        tabla_de = [0, 1, 1, 0]
        todos = list(range(len(self.comps)))
        grupos = [todos] if r.random() < .7 else [[p] for p in todos]
        if r.random() < .05:
            grupos = grupos * r.choice([2, 17])
        for g in grupos:
            out += self.sos(g, 0, 63, 0, 0, tabla_de) + self.barrido(g, 0, 63, 0, 0, tabla_de)
        return bytes(out + b"\xff\xd9")

    def progresiva(self):
        r = self.r
        dht = self.tablas(True)
        out = self.cabecera(0xC2, dht)
        tabla_de = [0, 1, 1, 0]
        todos = list(range(len(self.comps)))
        alto = r.choice([0, 1, 2, 3, 13])
        barridos = []
        juntos = [todos] if r.random() < .8 else [[p] for p in todos]
        for g in juntos:
            barridos.append((g, 0, 0, 0, alto))
        for p in todos:
            cortes = sorted({1, 64} | {r.randrange(2, 64) for _ in range(r.randrange(3))})
            al = r.choice([0, 1, 2, 3, 13])
            for a, b in zip(cortes, cortes[1:]):
                barridos.append(([p], a, b - 1, 0, al))
                bajo = al
                while bajo and r.random() < .9:
                    barridos.append(([p], a, b - 1, bajo, bajo - 1))
                    bajo -= 1
        bajo = alto
        while bajo and r.random() < .9:
            for g in juntos:
                barridos.append((g, 0, 0, bajo, bajo - 1))
            bajo -= 1
        if r.random() < .1:
            del barridos[r.randrange(len(barridos))]
        for g, ss, se, ah, al in barridos:
            out += self.sos(g, ss, se, ah, al, tabla_de) + self.barrido(g, ss, se, ah, al, tabla_de)
        return bytes(out) + (b"\xff\xd9" if r.random() < .8 else b"")


def propios(r, n):
    salida = []
    for i in range(n):
        progresivo = i % 2 == 1
        im = Imagen(r, progresivo)
        salida.append(im.progresiva() if progresivo else im.secuencial())
    return salida


# --- herramientas del sistema -------------------------------------------------

def muestra(r, ancho, alto, canales):
    """Un PPM o PGM con degradados, bloques y ruido."""
    cab = b"P%d\n%d %d\n255\n" % (6 if canales == 3 else 5, ancho, alto)
    px = bytearray()
    paso = r.randint(1, 9)
    for y in range(alto):
        for x in range(ancho):
            for c in range(canales):
                v = (x * paso + y * (c + 1) * 3 + c * 70) & 255
                if (x // 8 + y // 8) % 3 == 0:
                    v = r.getrandbits(8)
                px.append(v)
    return cab + bytes(px)


def corre(*args):
    return subprocess.run(args, capture_output=True)


def herramientas(r, t):
    salida, faltan = [], []
    cjpeg, jpegtran, sips = (shutil.which(x) for x in ("cjpeg", "jpegtran", "sips"))
    if not cjpeg:
        return salida, ["cjpeg"]
    guion_p = os.path.join(t, "p.txt")
    with open(guion_p, "w") as f:
        f.write("0: 0-0, 0, 2; 0: 1-5, 0, 2; 0: 6-63, 0, 2; 0: 1-63, 2, 1; 0: 0-0, 2, 1; 0: 0-0, 1, 0; 0: 1-63, 1, 0;")
    guion_s = os.path.join(t, "s.txt")
    with open(guion_s, "w") as f:
        f.write("0; 1; 2;")
    muestras = ["1x1", "2x1,1x1,1x1", "2x2,1x1,1x1", "1x2,1x1,1x1", "4x1,1x1,1x1", "1x4,1x1,1x1", "4x4,1x1,1x1",
                "3x2,1x1,1x1", "2x2,2x1,1x2", "3x1,1x1,2x1"]
    bases = []
    for i, m in enumerate(muestras):
        ancho, alto = r.randint(1, 120), r.randint(1, 90)
        f = os.path.join(t, "m%d.ppm" % i)
        with open(f, "wb") as h:
            h.write(muestra(r, ancho, alto, 3))
        for extra in ([], ["-progressive"], ["-restart", "1"], ["-progressive", "-restart", "3B"],
                      ["-optimize", "-quality", "97"], ["-rgb"], ["-quality", "5"]):
            x = corre(cjpeg, *extra, "-sample", m, f)
            if x.returncode == 0:
                salida.append(x.stdout)
                bases.append(x.stdout)
        x = corre(cjpeg, "-scans", guion_s, "-sample", m, f)
        if x.returncode == 0:
            salida.append(x.stdout)
    for i, (ancho, alto) in enumerate([(1, 1), (8, 8), (9, 17), (64, 48), (123, 77), (200, 200)]):
        f = os.path.join(t, "g%d.pgm" % i)
        with open(f, "wb") as h:
            h.write(muestra(r, ancho, alto, 1))
        for extra in ([], ["-progressive"], ["-restart", "2"], ["-scans", guion_p], ["-arithmetic"],
                      ["-precision", "12"], ["-lossless", "1,0"]):
            x = corre(cjpeg, "-grayscale", *extra, f)
            if x.returncode == 0:
                salida.append(x.stdout)
    perfil = "/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc"
    hay_cmyk = False
    if sips and os.path.exists(perfil):
        for i, b in enumerate(bases[0:40:7]):
            a, c = os.path.join(t, "c%d.jpg" % i), os.path.join(t, "k%d.jpg" % i)
            with open(a, "wb") as h:
                h.write(b)
            if corre(sips, "-m", perfil, a, "--out", c).returncode == 0 and os.path.exists(c):
                with open(c, "rb") as h:
                    k = h.read()
                salida.append(k)
                hay_cmyk = True
                if jpegtran:
                    for extra in (["-progressive"], ["-restart", "1"]):
                        x = corre(jpegtran, *extra, c)
                        if x.returncode == 0:
                            salida.append(x.stdout)
    if not hay_cmyk:
        faltan.append("CMYK de sips")
    if not jpegtran:
        faltan.append("jpegtran")
    return salida, faltan


def grandes(r, t):
    """Progresivos que obligan a ir por bandas y el que ya no cabe."""
    salida = []
    cjpeg = shutil.which("cjpeg")
    if cjpeg:
        ancho, alto = 4200, 4200
        filas = [bytes(r.getrandbits(8) if (x // 24) % 5 == 0 else (x // 3 + k * 9) & 255
                       for x in range(ancho * 3)) for k in range(31)]
        f = os.path.join(t, "banda.ppm")
        with open(f, "wb") as h:
            h.write(b"P6\n%d %d\n255\n" % (ancho, alto))
            for y in range(alto):
                h.write(filas[y % 31])
        x = corre(cjpeg, "-progressive", "-quality", "40", "-sample", "1x1", f)
        assert x.returncode == 0
        salida.append(x.stdout)
    # Color 4:4:4 de 12000 x 12000: más bloques de los admitidos.
    relleno = seg(0xFE, bytes(65000)) * 14
    salida.append(b"\xff\xd8" + relleno + seg(0xC2, struct.pack(">BHHB", 8, 12000, 12000, 3) + b"\1\x11\0\2\x11\0\3\x11\0")
                  + seg(0xDA, b"\x01\x01\x00\x00\x00\x00"))
    return salida


# --- casos dirigidos, cortes y mutaciones -------------------------------------

def dirigidos():
    """Un caso por cada camino de error que las mutaciones tocan poco."""
    soi, eoi = b"\xff\xd8", b"\xff\xd9"
    dqt = seg(0xDB, b"\0" + b"\1" * 64)
    dc = seg(0xC4, b"\0" + bytes([1] + [0] * 15) + b"\0")
    ac = seg(0xC4, b"\x10" + bytes([1] + [0] * 15) + b"\0")

    def sof(marca=0xC0, alto=8, ancho=8, comps=b"\1\x11\0", n=None, precision=8):
        return seg(marca, struct.pack(">BHHB", precision, alto, ancho, len(comps) // 3 if n is None else n) + comps)

    def sos(cuerpo=b"\1\1\0\0\x3f\0"):
        return seg(0xDA, cuerpo)

    base = soi + dqt + dc + ac
    una = base + sof()
    casos = [
        b"", b"\xff", soi, b"xx", soi + sos(), soi + eoi,
        soi + seg(0xC3, b""), soi + seg(0xC9, b""), soi + seg(0xCF, b""), soi + seg(0xCD, b""), soi + seg(0xC5, b""),
        soi + seg(0xDD, b"\0"), soi + seg(0xDD, b"\0\0\0"),
        soi + seg(0xDB, b"\x20" + bytes(64)), soi + seg(0xDB, b"\0" + bytes(63)), soi + seg(0xDB, b"\4" + bytes(64)),
        soi + seg(0xDB, b"\x14" + bytes(64)),
        soi + seg(0xC4, b"\0" + bytes(15)), soi + seg(0xC4, b"\0" + bytes([2] + [0] * 15) + b"\0"),
        soi + seg(0xC4, b"\x20" + bytes(16)), soi + seg(0xC4, b"\4" + bytes(16)),
        soi + seg(0xC4, b"\4" + bytes([3] + [0] * 15) + b"\0\0\0"), soi + seg(0xC4, b"\x24" + bytes([3] + [0] * 15) + b"\0\0\0"),
        soi + b"\xff\xdb\0\1", soi + b"\xff\xdb", soi + b"\xff\xdb\0\x40",
        soi + seg(0xC0, b"\x08\0\x08\0\x08"), soi + sof(precision=12), soi + sof(alto=0), soi + sof(ancho=0),
        soi + sof(alto=65535, ancho=65535), soi + sof(comps=b"\1\x11\0\2\x11\0"), soi + sof(n=3),
        soi + sof(comps=b"\1\x51\0"), soi + sof(comps=b"\1\x10\0"), soi + sof(comps=b"\1\x11\4"),
        soi + sof(alto=16384, ancho=16384) + sos() + eoi,
        una + sos(b""), una + sos(b"\0\0\0\0"), una + sos(b"\2\1\0\1\0\0\x3f\0"), una + sos(b"\1\1\0\0\x3f"),
        una + sos(b"\1\7\0\0\x3f\0"), una + sos(b"\1\1\x40\0\x3f\0"), una + sos(b"\1\1\4\0\x3f\0"),
        base + sof(comps=b"\1\x11\0\2\x11\0\3\x11\0") + sos(b"\2\1\0\2\0\0\x3f\0"),
        base + sof(comps=b"\1\x11\0\2\x11\0\3\x11\0") + sos(b"\3\1\0\1\0\3\0\0\x3f\0"),
        una + sos(b"\1\1\x11\0\x3f\0") + b"\0" + eoi,
        una + sos() + b"\0" + eoi, una + sos() + eoi, una + sos() + b"\x80" + eoi,
        base + sof(comps=b"\1\x11\0\2\x11\0\3\x11\0") + sos() + b"\0" + eoi,
        base + sof(comps=b"\1\x11\0\2\x11\0\3\x11\0") + (sos() + b"\0") * 17 + eoi,
        soi + dqt + seg(0xC4, b"\0" + bytes([1] + [0] * 15) + b"\x10") + ac + sof() + sos() + bytes(4) + eoi,
        # Cuatro carreras de 16 ceros con tamaño: se sale del bloque.
        soi + dqt + dc + seg(0xC4, b"\x10" + bytes([1] + [0] * 15) + b"\xf1") + sof() + sos() + bytes(4) + eoi,
        soi + dqt + seg(0xDD, b"\0\1") + dc + ac + sof(ancho=16) + sos() + b"\0\0" + eoi,
    ]
    # Progresivos: progresión, banda, refinamiento y topes.
    p = base + sof(0xC2)
    primero = sos(b"\1\1\0\0\0\0") + b"\x7f"
    casos += [
        p + sos(b"\1\1\0\1\x3f\0") + b"\0", p + sos(b"\1\1\0\0\x01\0"), p + sos(b"\1\1\0\x05\x02\0"),
        p + sos(b"\1\1\0\0\0\x0e"), p + sos(b"\1\1\0\0\0\x31"), p + primero + eoi, p + primero,
        p + primero + primero + eoi, p + sos(b"\1\1\0\0\0\1") + b"\x7f" + eoi, p + sos(b"\1\1\0\0\0\1") + b"\x7f",
        p + eoi, p + primero * 300, p + primero + sos(b"\1\1\0\x01\x3f\x10") + b"\0" * 8 + eoi,
        soi + dqt + dc + seg(0xC4, b"\x10" + bytes([1] + [0] * 15) + b"\x02") + sof(0xC2) + primero
        + sos(b"\1\1\0\x01\x3f\x01") + bytes(8) + sos(b"\1\1\0\x01\x3f\x10") + bytes(8) + eoi,
        soi + dqt + dc + seg(0xC4, b"\x10" + bytes([1] + [0] * 15) + b"\xf1") + sof(0xC2) + primero
        + sos(b"\1\1\0\x01\x05\0") + bytes(8) + eoi,
        soi + dc + ac + sof(0xC2) + primero + eoi, soi + dqt + ac + sof(0xC2) + primero + eoi,
    ]
    # Un coeficiente por barrido y cuatro refinamientos: pasan de 256.
    largo = p + primero
    for k in range(1, 64):
        largo += sos(bytes([1, 1, 0, k, k, 4])) + b"\x7f"
        for bajo in (4, 3, 2, 1):
            largo += sos(bytes([1, 1, 0, k, k, bajo << 4 | (bajo - 1)])) + b"\x7f"
    casos += [largo + eoi, largo]
    return casos


def corta(r, bases, cuantos):
    salida = []
    for i, b in enumerate(bases):
        if i < 6 and len(b) < 1500:
            salida += [b[:k] for k in range(len(b))]
        else:
            salida += [b[:r.randrange(len(b))] for _ in range(cuantos)] + [b[:-2], b[:-1]]
    return salida


def muta(r, b):
    b = bytearray(b)
    k = r.random()
    marcas = [m.start() for m in re.finditer(rb"\xff[\xc0-\xfe]", bytes(b))]
    if k < .35:
        for _ in range(r.choice([1, 1, 2, 5, 20])):
            i = r.randrange(len(b))
            b[i] = r.choice([r.getrandbits(8), 0, 0xFF, b[i] ^ 1 << r.randrange(8)])
    elif k < .65 and marcas:
        for _ in range(r.choice([1, 1, 2, 3])):
            i = min(len(b) - 1, r.choice(marcas) + r.randrange(1, 14))
            b[i] = r.choice([r.getrandbits(8), 0, 1, 2, 3, 4, 0x0F, 0x11, 0x22, 0x44, 0x3F, 0x40, 0xFF, b[i] ^ 1 << r.randrange(8)])
    elif k < .8 and len(marcas) > 1:
        i = r.randrange(len(marcas) - 1)
        a, z = marcas[i], marcas[i + 1]
        j = r.choice(marcas)
        modo = r.randrange(3)
        if modo == 0:
            del b[a:z]
        elif modo == 1:
            b[j:j] = b[a:z]
        else:
            trozo = bytes(b[a:z])
            del b[a:z]
            j = min(j, len(b))
            b[j:j] = trozo
    elif k < .9:
        i = r.randrange(len(b))
        if r.random() < .5:
            del b[i:i + r.randint(1, 9)]
        else:
            b[i:i] = bytes([r.choice([0xFF, 0xD0, 0xD9, 0, r.getrandbits(8)]) for _ in range(r.randint(1, 4))])
    else:
        m = re.search(rb"\xff[\xc0-\xc2]..\x08", bytes(b), re.S)
        if m:
            i = m.end()
            b[i:i + 4] = struct.pack(">HH", r.choice([1, 2, 8, 9, 16, 255, 600]), r.choice([1, 2, 8, 9, 17, 300, 800]))
        else:
            b[r.randrange(len(b))] ^= 255
    return bytes(b)


# --- la comparación -----------------------------------------------------------

def escribe(ruta, casos):
    with open(ruta, "wb") as f:
        for modo, dato in casos:
            f.write(struct.pack("<IB", len(dato), modo) + dato)


def trozos(salida):
    return re.split(rb"(?m)^caso \d+\n", salida)[1:]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="+")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--guardar", help="deja aquí los casos que fallan")
    p.add_argument("--mutantes", type=int, default=14000)
    a = p.parse_args()
    t0 = time.time()
    carpetas = a.pdf
    r = random.Random(1)
    with tempfile.TemporaryDirectory(prefix="jpeg") as t:
        pdfs = [x for c in carpetas for x in jpegs_de(c)]
        hechos, faltan = herramientas(r, t)
        mios = propios(r, 700)
        gigantes = grandes(r, t)
        pequenos = [x for x in hechos + mios + pdfs if len(x) < 3000]
        cortes = corta(r, r.sample(pequenos, min(120, len(pequenos))), 12)
        mutantes = [muta(r, r.choice(pequenos)) for _ in range(a.mutantes)]
        grupos = {
            "pdf": [(0, x) for x in pdfs] + [(r.choice([1, 2]), x) for x in pdfs[::9]],
            "herramientas": [(m, x) for x in hechos for m in (0, 1)],
            "propios": [(r.choice([0, 0, 1, 2]), x) for x in mios],
            "grandes": [(0, x) for x in gigantes],
            "cortes": [(0, x) for x in dirigidos() + cortes],
            "mutantes": [(r.choice([0, 0, 0, 1, 2]), x) for x in mutantes],
        }
        generado = time.time() - t0

        def compara(nombre):
            casos = grupos[nombre]
            ruta = os.path.join(t, nombre + ".bin")
            escribe(ruta, casos)
            x = corre(a.blood, "jpeg", ruta)
            y = corre(a.rust, "jpeg", ruta)
            bl, ru = trozos(x.stdout), trozos(y.stdout)
            assert y.returncode == 0 and len(ru) == len(casos), (nombre, "referencia", y.returncode, y.stderr[-300:])
            malos = [i for i in range(len(casos)) if i >= len(bl) or bl[i] != ru[i]]
            if x.returncode:
                print("ABORTA", nombre, "código", x.returncode, "en el caso", len(bl) - 1, x.stderr.decode(errors="replace")[-300:])
                malos = malos or [max(0, len(bl) - 1)]
            for i in malos[:3]:
                print("DISTINTO", nombre, i, "modo", casos[i][0], len(casos[i][1]), "bytes")
                print("  blood:", bl[i][-200:] if i < len(bl) else None)
                print("  rust: ", ru[i][-200:])
                if a.guardar:
                    os.makedirs(a.guardar, exist_ok=True)
                    escribe(os.path.join(a.guardar, "%s%d.bin" % (nombre, i)), [casos[i]])
            return nombre, len(casos), len(malos), x.returncode, ru

        total = distintos = bien = mal = filas = panicos = 0
        textos = collections.Counter()
        por_grupo = {}
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            for nombre, n, malos, codigo, ru in ex.map(compara, grupos):
                total += n
                distintos += malos + (codigo != 0 and not malos)
                por_grupo[nombre] = "%s %d (%d bien)" % (nombre, n, sum(c.endswith(b"ok\n") for c in ru))
                for c in ru:
                    lineas = c.splitlines()
                    bien += bool(lineas) and lineas[-1] == b"ok"
                    panicos += b"PANIC" in lineas
                    filas += sum(1 for l in lineas if l[:1].isdigit() and len(l.split()) == 3 and len(l.split()[2]) > 9)
                    if lineas and lineas[-1].startswith(b"E "):
                        mal += 1
                        textos[lineas[-1].decode()] += 1
        # La IDCT y el color, a solas.
        for modo, n in (("jpeg-idct", "300000"), ("jpeg-color", "0")):
            x, y = corre(a.blood, modo, n), corre(a.rust, modo, n)
            total += 1
            if x.returncode or y.returncode or x.stdout != y.stdout or not y.stdout:
                distintos += 1
                print("DISTINTO", modo, x.returncode, y.returncode)
    vistos = [e for e in ERRORES if any(e in k for k in textos)]
    print("grupos:", ", ".join(por_grupo.values()),
          "| JPEG de PDF: %d" % len(pdfs), "| sin: %s" % (", ".join(faltan) or "nada"))
    print("textos de error vistos: %d de %d" % (len(vistos), len(ERRORES)),
          "| sin ver:", [e for e in ERRORES if e not in vistos])
    print("%d casos, %d bien, %d con error, %d filas, %d pánicos en Rust, %d distintos, %.0f s (%.0f s generando)" %
          (total, bien, mal, filas, panicos, distintos, time.time() - t0, generado))
    raise SystemExit(distintos != 0)


main()
