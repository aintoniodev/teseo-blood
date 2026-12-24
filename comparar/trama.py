"""Compara la trama de líneas (`hatch`) de Blood con la de Rust: qué reconoce, con qué números, y los bytes que dibuja.

    python3 -I comparar/trama.py BLOOD REFERENCIA [--n 300] [--semilla 1] [--guardar DIR]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-trama`. Rust prepara cada caso, lo deja en un
archivo que Blood vuelve a leer y los dos escriben una línea por caso; en cada uno se fuerzan además los caminos que la
trama no tomaría sola (coberturas, franjas, subfilas y dibujo sobre otra imagen). Blood corre con 1 hilo, con 2 y con todos.
Las entradas son `singularidad_guiones.pdf` a varios tamaños, tramas al azar y casos que incumplen por poco cada condición.
`TESEO_CORPUS` cambia la carpeta del corpus (solo se lee). Los temporales se borran al acabar; `--guardar DIR` los deja allí.
"""
import argparse
import collections
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

CORPUS = os.environ.get("TESEO_CORPUS", "/tmp/teseo-blood/arena/pdf-arena/out")
HILOS = ("1", "2", None)
IDENTIDAD = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def nums(xs):
    return ",".join(repr(float(x)) for x in xs)


def por(m, n):
    """Primero `m`, después `n`."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F)


def inversa(m):
    a, b, c, d, e, f = m
    k = a * d - b * c
    return (d / k, -b / k, -c / k, a / k, (c * f - d * e) / k, (b * e - a * f) / k)


def aplica(m, p):
    return (m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5])


class Caso:
    def __init__(self, ancho, alto, pagina=IDENTIDAD, objeto=IDENTIDAD):
        self.ancho, self.alto, self.pagina, self.objeto = ancho, alto, pagina, objeto
        self.a_objeto = inversa(por(objeto, pagina))
        self.escala = math.sqrt(abs(self.a_objeto[0] * self.a_objeto[3] - self.a_objeto[1] * self.a_objeto[2]))
        self.matrices, self.estilos, self.tintas = [objeto], [], []
        self.recortes, self.estados, self.raiz, self.ops = [], ["normal"], "", []

    def pon(self, lista, x):
        if x not in lista:
            lista.append(x)
        return lista.index(x)

    def linea(self, p, q, ancho, guiones, fase=0.0, remate="b", tinta=(0.1, 0.2, 0.3), estado=0, clase="l", mas=()):
        """Una línea de `p` a `q`, todo en píxeles."""
        k = self.escala
        estilo = self.pon(self.estilos, "%r:%s:%r:%s" % (ancho * k, remate, fase * k, nums(g * k for g in guiones)))
        t = self.pon(self.tintas, tinta if isinstance(tinta, str) else nums(tinta))
        puntos = [c for r in (p, q) + tuple(mas) for c in aplica(self.a_objeto, r)]
        self.ops.append("%s,0,%d,%d,%d,%s" % (clase, estilo, t, estado, nums(puntos)))

    def rango(self, normal):
        w = [normal[0] * x + normal[1] * y for x in (0, self.ancho) for y in (0, self.alto)]
        return min(w), max(w)

    def familia(self, angulo, ancho, paso, periodo, tinta, tono=lambda i: 0.5, fase=lambda i: 0.0, remate="b", desde=0.7, orden=None,
                guiones=None, largo=1.0):
        """Líneas paralelas cada `paso` píxeles que cubren la vista. `periodo` a `None`: trazo continuo."""
        d = (math.cos(angulo), math.sin(angulo))
        n = (-d[1], d[0])
        bajo, alto = self.rango(n)
        lejos = (math.hypot(self.ancho, self.alto) * 1.2 + 5) * largo
        inicio = bajo - desde * paso
        indices = list(range(int((alto - inicio) / paso) + 2))
        if orden is not None:
            orden.shuffle(indices)
        for i in indices:
            w = inicio + (i + 0.5) * paso
            centro = (n[0] * w, n[1] * w)
            # El origen de la fase va con la normal que pasa por el origen, como en un patrón de verdad.
            p = (centro[0] - d[0] * lejos, centro[1] - d[1] * lejos)
            q = (centro[0] + d[0] * lejos, centro[1] + d[1] * lejos)
            if guiones is not None:
                g = guiones(i)
            else:
                g = () if periodo is None else (periodo * tono(i), periodo * (1 - tono(i)))
            self.linea(p, q, ancho, g, fase(i), remate, tinta(i) if callable(tinta) else tinta)

    def texto(self):
        campos = ["lineas", str(self.ancho), str(self.alto), nums(self.pagina)]
        campos += [";".join(nums(m) for m in self.matrices), ";".join(self.estilos), ";".join(self.tintas)]
        campos += [";".join(self.recortes), ";".join(self.estados), self.raiz, ";".join(self.ops)]
        return "\t".join(campos)


def vista(rng):
    ancho, alto = rng.choice([(12, 12), (40, 40), (64, 33), (17, 90), (96, 96), (31, 8), (30, 9), (33, 16), (50, 17), (1, 1), (1, 40), (130, 70)])
    pagina, objeto = IDENTIDAD, IDENTIDAD
    if rng.random() < 0.4:
        k = rng.choice([1.0, 0.31, 2.7])
        pagina = (k, 0.0, 0.0, -k, 0.0, float(alto))
    if rng.random() < 0.3:
        t = rng.uniform(0, 6.28)
        k = rng.choice([1.0, 100.0, 0.01])
        objeto = (k * math.cos(t), k * math.sin(t), -k * math.sin(t), k * math.cos(t), rng.uniform(-9, 9), 3.0)
    return ancho, alto, pagina, objeto


def color(rng):
    return tuple(round(rng.random(), 3) for _ in range(3))


def al_azar(rng):
    """Tramas de 1 a 3 familias con todo al azar: llegan al modelo del centro y a las subfilas."""
    c = Caso(*vista(rng))
    n = rng.choice([1, 2, 2, 3, 3])
    especiales = [0.0, math.pi / 2, math.pi / 3, 2 * math.pi / 3, math.pi / 4, 0.3]
    angulos = rng.sample(especiales, n) if rng.random() < 0.5 else [rng.uniform(0, math.pi) for _ in range(n)]
    ancho = rng.choice([0.3, 0.8, 0.9999, 1.0, 1.4, 2.5, 4.0, 7.3])
    for k, a in enumerate(angulos):
        ancho_k = ancho if rng.random() < 0.7 else rng.uniform(0.4, 6)
        paso = ancho_k + rng.choice([0, 0, 0, 0.0015, 0.5, 1.0, 1.7])
        periodo = None if rng.random() < 0.15 else 10 ** rng.uniform(-6, -2.72)
        f0 = rng.random() * 0.002
        tonos = [rng.uniform(0.03, 0.97) for _ in range(500)]
        fases = [rng.random() * 0.002 for _ in range(500)] if rng.random() < 0.5 else [f0] * 500
        guiones = None
        if periodo and rng.random() < 0.3:
            partes = [rng.uniform(0.1, 1) for _ in range(rng.choice([1, 3, 4, 6]))]
            total = sum(partes) * (1 + len(partes) % 2)
            guiones = lambda i, partes=partes, total=total, periodo=periodo: [periodo * x / total for x in partes]
        fijo, varios = color(rng), [color(rng) for _ in range(4)]
        c.familia(a, ancho_k, paso, periodo, fijo if rng.random() < 0.6 else (lambda i, v=varios: v[i % 4]),
                  (lambda i, t=tonos: t[i % 500]), (lambda i, f=fases: f[i % 500]), rng.choice("bbbrs"),
                  rng.random(), rng if rng.random() < 0.3 else None, guiones)
    return c.texto()


def coberturas(rng, relacion=None, fases="juntas", salto=0.1, periodo=0.001):
    """Tres familias, una horizontal, con franjas anchas y tonos suaves: el camino de coberturas.

    `relacion` ajusta los periodos para que las tres frecuencias sumen casi cero; sin ella, una familia es continua."""
    c = Caso(*vista(rng))
    orden = [0, 1, 2]
    rng.shuffle(orden)
    # Con el ángulo fuera del horizonte por muy poco, la familia deja de ser horizontal.
    if relacion is None:
        a = [0.0, rng.uniform(0.2, 1.4), rng.uniform(1.7, 2.9)]
        p = [periodo, periodo * rng.uniform(0.5, 1.5), None]
        quita = rng.randrange(3)
        p[quita], p[2] = p[2], p[quita]
    else:
        a1, a2 = rng.uniform(0.4, 1.3), rng.uniform(1.8, 2.7)
        # g0 = g1·s1 + g2·s2 con g0 horizontal.
        g1 = 1 / periodo
        g2 = g1 * math.sin(a1) / math.sin(a2)
        g0 = g1 * math.cos(a1) - g2 * math.cos(a2)
        if abs(g0) < 520:
            g0 = math.copysign(520, g0)
        a = [0.0, a1, a2]
        p = [abs(1 / g0) * (1 + relacion), 1 / g1, 1 / g2]
    for k in orden:
        base = rng.uniform(0.3, 0.6)
        ancho = rng.choice([1.05, 1.42, 1.5, 2.5, 3.3, 9.0])
        ancho = max(ancho, abs(math.cos(a[k])) + abs(math.sin(a[k])) + 0.001)
        f0 = rng.random() * 0.001
        lista = {"juntas": [f0] * 500, "sueltas": [rng.random() * 0.002 for _ in range(500)],
                 "casi": [f0 + (p[k] or 0) * rng.choice([0, 0.00009, 0.00011]) for _ in range(500)]}[fases]
        g = p[k]
        s = salto * rng.random()
        c.familia(a[k], ancho, ancho, g, color(rng), lambda i, b=base, s=s: b + s * (i % 2), lambda i, l=lista: l[i % 500], "b", rng.random())
    return c.texto()


def forzadas(rng):
    """Una familia horizontal y dos inclinadas que no cumplen lo que pide el camino de coberturas: franjas estrechas, huecos."""
    c = Caso(rng.choice([12, 30, 61]), rng.choice([12, 25, 40]))
    juntas = rng.random() < 0.5
    k = rng.randrange(3)
    for i in range(3):
        a = 0.0 if i == k else rng.choice([rng.uniform(0.05, 1.5), math.pi / 2, rng.uniform(1.7, 3.1), math.pi / 3, 2 * math.pi / 3])
        ancho = rng.choice([0.2, 0.45, 0.7, 1.0, 1.3, 2.5])
        if i == k and rng.random() < 0.6:
            ancho += 1
        p = rng.choice([0.001, 0.001, 0.0013, 0.0007])
        tonos, fases = [rng.uniform(0.1, 0.9) for _ in range(300)], [rng.random() * 0.001 for _ in range(300)]
        c.familia(a, ancho, ancho + rng.choice([0, 0, 0.3, 1.2]), p, color(rng), lambda j, t=tonos: t[j % 300],
                  lambda j, f=fases: 0.0 if juntas else f[j % 300], "b", rng.random())
    return c.texto()


def con_relacion(rng):
    """Frecuencias relacionadas con un residuo notable: subfilas con fases correlacionadas y tramos promediados."""
    c = Caso(rng.choice([12, 30, 61]), rng.choice([12, 25]))
    while True:
        t0, t1 = rng.uniform(0.15, 2.95), rng.uniform(0.15, 2.95)
        p0, p1 = rng.uniform(0.0005, 0.0015), rng.uniform(0.0005, 0.0015)
        s1, s2 = rng.choice([-1, 1]), rng.choice([-1, 1])
        r, u = rng.choice([0, 0.001, 0.05, 0.9, 20, 63, 65]), rng.uniform(0, 6.28)
        gx = -(math.cos(t0) / p0 + s1 * math.cos(t1) / p1 + r * math.cos(u)) / s2
        gy = -(math.sin(t0) / p0 + s1 * math.sin(t1) / p1 + r * math.sin(u)) / s2
        if 560 < math.hypot(gx, gy) < 20000:
            break
    ancho = rng.choice([0.7, 1.4, 2.8])
    for a, p in ((t0, p0), (t1, p1), (math.atan2(gy, gx), 1 / math.hypot(gx, gy))):
        partes = None
        if rng.random() < 0.4:
            partes = lambda i, p=p: [p * 0.2, p * 0.25, p * 0.3, p * 0.25]
        c.familia(a, ancho, ancho + rng.choice([0, 0.4]), p, color(rng), lambda i: rng.uniform(0.2, 0.8), lambda i: rng.random() * 0.001,
                  rng.choice("bbs"), rng.random(), None, partes)
    return c.texto()


def arena(lado, lineas, periodo, cambia=None):
    """La página de la arena en pequeño, con el origen abajo a la izquierda."""
    c = Caso(lado, lado, (1.0, 0.0, 0.0, -1.0, 0.0, float(lado)))
    largo = lado * 1.5
    ancho = largo / lineas
    tintas = [(0.0, 0.55, 0.8), (0.85, 0.1, 0.45), (0.95, 0.75, 0.0)]
    c.matrices, c.a_objeto, c.escala = [], IDENTIDAD, 1.0
    for f, grados in enumerate((0, 60, 120)):
        t = math.radians(grados)
        c.matrices.append((math.cos(t), math.sin(t), -math.sin(t), math.cos(t), lado / 2, lado / 2))
        for i in range(lineas):
            y = -largo / 2 + (i + 0.5) * ancho
            tono = 0.5 + 0.45 * math.sin(2 * math.pi * i / lineas * (3 + 2 * f))
            c.linea((-largo / 2, y), (largo / 2, y), ancho, (periodo * tono, periodo - periodo * tono), 0.0, "b", tintas[f])
            op = c.ops[-1].split(",")
            op[1] = str(f)
            c.ops[-1] = ",".join(op)
    if cambia:
        cambia(c)
    return c.texto()


def rectangulo(x0, y0, x1, y1):
    return nums((x0, y0, x1, y0, x1, y1, x0, y1))


def al_borde(rng):
    """Casos que cumplen o incumplen por muy poco cada condición."""
    out = []
    G = (0.0005, 0.0005)

    def una(nombre, hace, ancho=32, alto=32):
        c = Caso(ancho, alto)
        hace(c)
        out.append((nombre, c.texto()))

    def base(c, y=10.0, w=2.0, g=G, **k):
        c.linea((-50.0, y), (50.0, y), w, g, **k)

    for w in (2.0, 1.0, 1.0 - 1e-12, 0.99, 0.3, 0.0, -1.0, float("inf"), float("nan"), 1e-300, 500.0):
        una("ancho %r" % w, lambda c: base(c, w=w))
    for g in ((), (0.0008,), (0.001, 0.0), (0.0, 0.001), (-0.001, 0.001), (0.0, 0.0), (0.0004, 0.0003, 0.0002, 0.0001), (0.0002, 0.0003, 0.0002, 0.0003),
              (0.0001, 0.0002, 0.0003), (0.0002, 0.0002, 0.0002), (0.0001, 0.0002, 0.0, 0.0002), (float("inf"), 1.0), (1e-7, 1e-7), (1e-300, 1e-300),
              (0.0002,) * 8, (0.0001, 0.0002, 0.0001, 0.0002, 0.0001, 0.00021)):
        una("guiones %r" % (g,), lambda c: base(c, g=g))
    for p in (0.002, 0.002 * (1 - 1e-9), 0.002 * (1 + 1e-9), 0.0019, 0.0021):
        una("periodo %r" % p, lambda c: base(c, g=(p / 2, p / 2)))
    for f in (0.0003, -0.0003, 1e6, 1e-20, float("inf"), float("nan")):
        una("fase %r" % f, lambda c: base(c, fase=f))
    for r in "brs":
        for w in (0.0001, 0.0005, 2.0):
            una("remate %s %r" % (r, w), lambda c: base(c, w=w, remate=r))
    for x0, x1 in ((-50, 32), (-50, 32.000001), (0, 50), (-0.000001, 50), (50, -50), (10, 10), (-50, 5)):
        una("extremos %r %r" % (x0, x1), lambda c: c.linea((x0, 10.0), (x1, 10.0), 2.0, G))
    for clase, mas in (("z", ()), ("r", ()), ("c", ()), ("l", ((60.0, 10.0),))):
        una("clase %s %d" % (clase, len(mas)), lambda c: base(c, clase=clase, mas=mas))
        una("mezclada %s %d" % (clase, len(mas)), lambda c: [base(c, y=6.0), base(c, y=9.0), base(c, y=14.0, clase=clase, mas=mas), base(c, y=20.0)])
        una("al final %s %d" % (clase, len(mas)), lambda c: [base(c, y=6.0), base(c, y=9.0), base(c, y=14.0), base(c, y=20.0, clase=clase, mas=mas)])
    # Vecinas que se pisan, se tocan o dejan hueco.
    for s in (0.0019, 0.002, 0.0021, 0.5, 0.999, 1.0, 1.001, 1e-9, 2e-9, 0.0):
        for signo in (1, -1):
            una("hueco %r" % (s * signo), lambda c: [base(c, y=10.0), base(c, y=12.0 + s * signo)])
    una("franjas de milésimas", lambda c: [base(c, y=10 + 0.0011 * i, w=0.0013) for i in range(40)])
    una("franjas repetidas", lambda c: [base(c), base(c)])
    una("desordenadas", lambda c: [base(c, y=y) for y in (20.0, 4.0, 12.0, 8.0, 16.0)])
    # Ángulos y frecuencias casi iguales.
    for d in (0, 1e-10, 9e-10, 1.1e-9, 1e-6):
        una("giro %r" % d, lambda c: [base(c), c.linea((-50.0, 14.0), (50.0, 14.0 + 100 * d), 2.0, G)])
        una("horizontal girada %r" % d, lambda c: [c.familia(d * 1e-3, 2.0, 2.0, None, (0.1, 0.5, 0.9)), c.familia(1.0, 2.0, 2.0, 0.001, (0.9, 0.5, 0.1)),
                                                   c.familia(2.0, 2.0, 2.0, 0.0013, (0.3, 0.8, 0.1))])
    for d in (1e-13, 9e-13, 1.1e-12, 1e-6):
        for w in (2.0, 0.998, 0.9979, 0.7):
            una("frecuencia %r %r" % (d, w), lambda c: [base(c, w=w), base(c, y=14.0, w=w, g=(0.0005 * (1 + d), 0.0005 * (1 + d)))])
    una("sentidos opuestos", lambda c: [base(c, fase=0.0001), c.linea((50.0, 14.0), (-50.0, 14.0), 2.0, (0.0003, 0.0007), 0.0002),
                                       c.linea((50.0, 18.0), (-50.0, 18.0), 2.0, (0.0002, 0.0003, 0.0004, 0.0001), 0.0002)])
    una("cuatro familias", lambda c: [c.familia(a, 2.0, 3.5, 0.001, (0.5, 0.5, 0.5)) for a in (0.0, 0.4, 0.9, 1.4)])
    una("familia que vuelve", lambda c: [base(c), c.linea((10.0, -50.0), (10.0, 50.0), 2.0, G), base(c, y=14.0)])
    for r in (63.9, 64.1):
        una("dos relacionadas %r" % r, lambda c: [c.familia(0.0, 2.0, 2.0, 0.001, (0.2, 0.5, 0.5)), c.familia(r / 1000, 2.0, 2.0, 0.001, (0.5, 0.2, 0.5))])
        una("dos múltiplos %r" % r, lambda c: [c.familia(0.0, 2.0, 2.0, 0.001, (0.2, 0.5, 0.5)), c.familia(1e-5, 2.0, 2.0, 1 / (2000 + r), (0.5, 0.2, 0.5))])
    una("relación con doses", lambda c: [c.familia(0.0, 2.0, 2.0, 0.001, (0.2, 0.5, 0.5)), c.familia(math.pi / 2, 2.0, 2.0, 0.001, (0.5, 0.2, 0.5)),
                                         c.familia(math.atan2(1, 2), 2.0, 2.0, 1 / math.hypot(2000, 1000), (0.5, 0.5, 0.2))])
    # Recortes.
    def recorta(c, recortes, estado="clip=0", n=1):
        c.recortes = recortes
        c.estados.append(estado)
        for i in range(n):
            base(c, y=8.0 + 4 * i, estado=1)

    cubre, corto = rectangulo(-2, -2, 34, 34), rectangulo(0, 0, 10, 10)
    justo, falta = rectangulo(0, 0, 32, 32), rectangulo(0, 0, 32, 31.99)
    for nombre, lista, estado in (
        ("cubre", ["-1:0:1:" + cubre], "clip=0"), ("corto", ["-1:0:1:" + corto], "clip=0"), ("justo", ["-1:0:0:" + justo], "clip=0"),
        ("falta", ["-1:0:1:" + falta], "clip=0"), ("triángulo", ["-1:0:1:" + nums((-2, -2, 340, -2, 0, 340))], "clip=0"),
        ("cadena", ["-1:0:1:" + cubre, "0:0:1:" + justo], "clip=1"), ("cadena corta", ["-1:0:1:" + corto, "0:0:1:" + justo], "clip=1"),
        ("torcido", ["-1:0:1:" + nums((-2, -2, 34, -2.001, 34, 34, -2, 34))], "clip=0"), ("vacío", ["-1:0:1:" + rectangulo(3, 3, 3, 9)], "clip=0"),
        ("cinco puntos", ["-1:0:1:" + cubre + "," + nums((-2, -2))], "clip=0"), ("esquina doble", ["-1:0:1:" + nums((-2, -2, 34, -2, 34, 34, 34, -2))], "clip=0"),
    ):
        una("recorte " + nombre, lambda c: recorta(c, lista, estado, 3))
    for estado in ("trazo=0.999", "trazo=1", "relleno=0.5", "mezcla", "mascara", "trazo=0"):
        una("estado " + estado, lambda c: recorta(c, [], estado))
    for raiz in ("caja", "grupo"):
        una("raíz " + raiz, lambda c: [setattr(c, "raiz", raiz), base(c)])
    una("tinta de mosaico", lambda c: base(c, tinta="mosaico"))
    una("tinta no finita", lambda c: base(c, tinta=(float("nan"), 0.5, 0.5)))
    una("tinta fuera", lambda c: base(c, tinta=(1.5, -0.5, 0.5)))
    una("matriz sin inversa", lambda c: [c.matrices.__setitem__(0, (1.0, 0.0, 1.0, 0.0, 0.0, 0.0)), base(c)])
    una("matriz que estira", lambda c: [c.matrices.__setitem__(0, (3.0, 0.4, 0.1, 0.5, -20.0, -5.0)), [base(c, y=y, w=2.0) for y in range(-40, 60, 2)]])
    una("sin nada", lambda c: None)
    for ancho, alto in ((0, 8), (8, 0), (1, 1), (32, 8), (32, 9), (3, 32)):
        una("vista %dx%d" % (ancho, alto), base, ancho, alto)
    una("verticales", lambda c: c.familia(math.pi / 2, 1.5, 1.5, 0.001, (0.2, 0.3, 0.4)))
    una("verticales continuas", lambda c: c.familia(math.pi / 2, 1.5, 2.1, None, (0.2, 0.3, 0.4)))
    # El camino de coberturas y lo que lo descarta: tono, anchura, color, hueco.
    def tres(c, salto=0.1, ancho=2.0, paso=0.0, otra=None, continua=1, giro=0.0, corre=0.7):
        for k, a in enumerate((giro, 1.0, 2.1)):
            tinta = (0.2 * k, 0.5, 0.9 - 0.3 * k)
            c.familia(a, ancho, ancho + paso, None if k == continua else 0.001 + 0.0002 * k, (lambda i: otra if otra and i == 3 else tinta),
                      lambda i: 0.4 + salto * (i % 2), desde=corre)

    for s in (0.1, 0.1199999, 0.12, 0.1200001, 0.3):
        una("salto de tono %r" % s, lambda c: tres(c, s))
    for w in (1.0, 1.05, 1.381773, 1.3818, 1.4142, 1.4143, 5.0):
        una("coberturas de %r" % w, lambda c: tres(c, ancho=w))
    for h in (1e-7, 1.9e-3, 2.1e-3, 0.4):
        una("coberturas con hueco %r" % h, lambda c: tres(c, paso=h))
    una("coberturas con otro color", lambda c: tres(c, otra=(0.4, 0.5, 0.6)))
    una("coberturas con casi otro color", lambda c: tres(c, otra=(0.2, 0.5, 0.6)))
    for k in (0, 1, 2):
        una("coberturas, continua la %d" % k, lambda c: tres(c, continua=k, ancho=3.3))
    una("coberturas sin horizontal", lambda c: tres(c, giro=0.2))
    for x in (0.0, -0.2, 1e-9):
        una("coberturas que empiezan en %r" % x, lambda c: tres(c, corre=x))
    # La página de la arena y lo que le cambian.
    for lado, lineas in ((96, 24), (120, 60), (120, 119), (120, 121), (121, 180), (160, 239), (160, 241)):
        out.append(("arena %d %d" % (lado, lineas), arena(lado, lineas, 1e-4)))
    out.append(("arena de guion largo", arena(120, 60, 0.0021)))

    def mete(clase, donde, **k):
        def cambia(c):
            c.matrices.append(IDENTIDAD)
            c.linea((10.0, 10.0), (60.0, 40.0), 3.0, k.get("g", ()), 0.0, "b", (0.4, 0.4, 0.4), 0, clase, ((30.0, 70.0),) if clase == "r" else ())
            op = c.ops.pop().split(",")
            op[1] = "3"
            c.ops.insert(int(donde * len(c.ops)), ",".join(op))
        return cambia

    for clase in "rl":
        for donde in (0, 0.34, 0.5, 1):
            out.append(("arena con %s en %r" % (clase, donde), arena(90, 30, 1e-4, mete(clase, donde))))
    out.append(("arena barajada", arena(90, 30, 1e-4, lambda c: rng.shuffle(c.ops))))
    out.append(("arena sin una línea", arena(90, 30, 1e-4, lambda c: c.ops.pop(44))))
    return out


def casos(n, rng):
    out = al_borde(rng)
    for k in range(n):
        q = k % 15
        if q < 5:
            out.append(("azar", al_azar(rng)))
        elif q < 7:
            out.append(("coberturas", coberturas(rng, None, rng.choice(["juntas", "casi"]))))
        elif q == 7:
            out.append(("franjas", coberturas(rng, None, "sueltas")))
        elif q < 10:
            out.append(("coberturas con relación", coberturas(rng, rng.choice([0, 1e-7, -3e-7, 1e-6, 4e-6]), rng.choice(["juntas", "casi"]))))
        elif q == 10:
            out.append(("franjas con relación", coberturas(rng, rng.choice([0, 1e-7, 1e-6, 1e-5]), "sueltas")))
        elif q < 13:
            out.append(("relación", con_relacion(rng)))
        else:
            out.append(("forzada", forzadas(rng)))
    guiones = os.path.join(CORPUS, "singularidad_guiones.pdf")
    if os.path.exists(guiones):
        out += [("guiones a %d" % lado, "page\t%s\t1\t%d" % (guiones, lado)) for lado in (1, 7, 64, 120, 333, 600, 992, 1500)]
    return out


def corre(blood, registros, hilos):
    entorno = {k: v for k, v in os.environ.items() if k != "TESEO_THREADS"}
    if hilos:
        entorno["TESEO_THREADS"] = hilos
    r = subprocess.run([blood, "trama", registros], env=entorno, capture_output=True)
    return r.returncode, r.stdout.decode("utf-8", "replace").splitlines(), r.stderr.decode("utf-8", "replace")[-600:]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("referencia")
    p.add_argument("--n", type=int, default=300)
    p.add_argument("--semilla", type=int, default=1)
    p.add_argument("--guardar")
    o = p.parse_args()
    empieza = time.time()
    lista = casos(o.n, random.Random(o.semilla))
    carpeta = o.guardar or tempfile.mkdtemp(prefix="trama-")
    os.makedirs(carpeta, exist_ok=True)
    try:
        entrada, registros = os.path.join(carpeta, "casos.txt"), os.path.join(carpeta, "casos.bin")
        with open(entrada, "w") as f:
            f.write("\n".join(t for _, t in lista) + "\n")
        r = subprocess.run([o.referencia, entrada, registros], capture_output=True)
        rust = r.stdout.decode().splitlines()
        if r.returncode or len(rust) != len(lista):
            sys.exit("la referencia acabó con %d tras %d casos: %s" % (r.returncode, len(rust), r.stderr.decode()[-500:]))
        # Todos los casos se escribieron para que Rust los prepare: uno saltado no comprueba nada.
        fallos = [("Rust con todos", i, x) for i, x in enumerate(rust) if x.split(" ", 1)[1].startswith("skip")]
        with ThreadPoolExecutor(2) as grupo:
            vueltas = list(grupo.map(lambda h: corre(o.blood, registros, h), HILOS))
        for hilos, (codigo, blood, error) in zip(HILOS, vueltas):
            if codigo:
                fallos.append((hilos, len(blood), "acabó con %d: %s" % (codigo, error)))
            for i, linea in enumerate(blood):
                if linea != rust[i] and not rust[i].split(" ", 1)[1].startswith("skip"):
                    partes = [(a, b) for a, b in zip(rust[i].split(" "), linea.split(" ")) if a != b] or [(rust[i], linea)]
                    fallos.append((hilos, i, "; ".join("Rust %s, Blood %s" % x for x in partes)[:700]))
        if o.guardar:
            for nombre, lineas in [("rust.txt", rust)] + [("blood%s.txt" % (h or "todos"), v[1]) for h, v in zip(HILOS, vueltas)]:
                with open(os.path.join(carpeta, nombre), "w") as f:
                    f.write("\n".join(lineas) + "\n")
    finally:
        if not o.guardar:
            shutil.rmtree(carpeta, ignore_errors=True)
    modelos = collections.Counter()
    for linea in rust:
        m = re.search(r" r=(\S+)", linea)
        if m is None:
            modelos["saltados"] += 1
        elif m.group(1) == "-":
            modelos["no son trama"] += 1
        else:
            t = m.group(1)
            modelos["centro" if t[0] == "c" else "subfilas" if t[1] == "." else "coberturas" if t[2] == "s" else "franjas"] += 1
            modelos["forzadas: %s%s" % ("coberturas" if t[2] == "s" else "franjas", ", con relación" if t[3] == "r" else "")] += t[1] == "f"
            modelos["subfilas con relación"] += t[3] == "r"
    modelos["forzadas sin cumplirlo: franjas"] = sum(" x=" in x and " s=" not in x for x in rust)
    modelos["forzadas sin cumplirlo: coberturas"] = sum(" y=" in x and " f=" not in x for x in rust)
    for hilos, i, que in fallos[:25]:
        print("DISTINTO con %s hilos, caso %d (%s): %s" % (hilos or "todos los", i, lista[min(i, len(lista) - 1)][0], que))
    print("según Rust:", ", ".join("%s %d" % x for x in sorted(modelos.items())))
    print("casos %d, con %s hilos: diferencias y trampas %d; %.0f s"
          % (len(lista), "/".join(h or "todos" for h in HILOS), len(fallos), time.time() - empieza))
    sys.exit(1 if fallos else 0)


main()
