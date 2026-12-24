"""Compara las aceleraciones `mandel`, `density` y `dots` de Blood con las de Rust: si cada una se aplica y los bytes.

    python3 -I comparar/acel1.py BLOOD REFERENCIA [--solo mandel,density,dots,paginas]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-acel1`. Rust prepara cada caso, lo deja en un
archivo que Blood vuelve a leer y los dos escriben una línea por caso. Blood corre con 1 hilo, con 2 y con todos. Las
entradas son las páginas del corpus de la arena (solo se leen), los `singularidad_*.pdf` a varios tamaños, y escenas y
contenidos generados alrededor de cada umbral. La referencia cuenta además cuántas veces toma Rust cada camino nuevo, y
con `density,dots` ninguno puede quedar a cero. `TESEO_CORPUS` cambia la carpeta del corpus y `TESEO_HOY` la de los
ficheros del generador de hoy. Los temporales se borran al
acabar; con `--guardar DIR` se dejan allí los casos y las salidas.
"""
import collections
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

CORPUS = os.environ.get("TESEO_CORPUS", "/tmp/teseo-blood/arena/pdf-arena/out")

# Los ficheros del generador de la arena de hoy, si están.
HOY = os.environ.get("TESEO_HOY", "/tmp/teseo-blood/arena/pdf-arena/out")

IDENTIDAD = "1,0,0,1,0,0"


def numeros(xs):
    return ",".join(repr(float(x)) for x in xs)


# ---------------------------------------------------------------------------------------------------------------------
# Mandelbrot: programas del oráculo y casi aciertos.

PASO = ("2 copy dup mul exch dup mul add 4 lt {2 copy mul 2 mul 3 1 roll dup mul exch dup mul exch sub 4 index add exch "
        "3 index add 3 -1 roll 1 add 3 1 roll} if ")


def programa(pasos=200, umbral=None, escala="40", des1="50", des2="110", paso=PASO, otro=None, negro="0 0 0",
             compara="ge", inicio="0 0 0", cola=""):
    if umbral is None:
        umbral = pasos
    cuerpo = [paso] * pasos
    if otro is not None and pasos > 1:
        cuerpo[pasos // 2] = otro
    color = (f"pop pop 3 1 roll pop pop dup {umbral} {compara} {{pop {negro}}} {{sqrt {escala} mul dup sin 1 add 2 div "
             f"exch dup {des1} add sin 1 add 2 div exch {des2} add sin 1 add 2 div}} ifelse")
    return "{ " + inicio + " " + "".join(cuerpo) + color + cola + " }"


DOMINIO = (-2.1, 0.7, -1.4, 1.4)
RANGO = (0, 1, 0, 1, 0, 1)


def mandel(ancho=64, alto=64, pagina=None, matriz=None, nodo=IDENTIDAD, dominio=DOMINIO, rango=RANGO, envoltura="",
           prog=None):
    if prog is None:
        prog = programa(40)
    if pagina is None:
        pagina = IDENTIDAD
    if matriz is None:
        s = min(ancho, alto) / 2.8 if min(ancho, alto) else 1
        matriz = (s, 0, 0, s, 2.1 * s, 1.4 * s)
    m = matriz if isinstance(matriz, str) else numeros(matriz)
    return "\t".join(["mandel", str(ancho), str(alto), pagina, m, nodo, numeros(dominio), numeros(rango), envoltura, prog])


def mandel_generados(azar):
    c = []
    # Los que se reconocen, con muchos umbrales, tamaños y dominios.
    for pasos in (1, 2, 3, 4, 5, 8, 9, 13, 31, 40, 63, 64, 65, 200):
        c.append(mandel(prog=programa(pasos)))
    for pasos in (500, 1000, 2047, 2048, 2049, 3000):
        c.append(mandel(48, 48, prog=programa(pasos)))
    for ancho, alto in ((0, 0), (1, 1), (1, 50), (50, 1), (2, 2), (3, 3), (8, 8), (9, 9), (10, 10), (16, 17), (63, 65),
                        (128, 3), (3, 128), (257, 129), (320, 320)):
        c.append(mandel(ancho, alto, prog=programa(60)))
    # Ventanas sobre el borde, el interior y el exterior.
    for dom in ((0.45, 0.7, 0.8, 1.05), (-0.3, 0.1, -0.2, 0.2), (-0.80, -0.70, 0.05, 0.15), (-0.16, -0.10, 1.00, 1.06),
                (-2.3, 0.9, -1.5, 1.5), (-1.26, -1.24, -0.01, 0.01), (-0.7436, -0.7434, 0.1317, 0.1319),
                (-1.7600, -1.7590, -0.0005, 0.0005), (0.2500, 0.2502, -0.0001, 0.0001), (-2.0001, -1.9999, -1e-4, 1e-4)):
        ancho, alto = azar.choice(((97, 83), (120, 120), (61, 47)))
        sx = ancho / (dom[1] - dom[0])
        sy = alto / (dom[3] - dom[2])
        m = (sx, 0, 0, sy, -dom[0] * sx, -dom[2] * sy)
        # El dominio de la función sigue siendo el del oráculo: la matriz acerca la ventana.
        for pasos in (300, 3000):
            c.append(mandel(ancho, alto, matriz=m, prog=programa(pasos)))
    for _ in range(40):
        re_, im = azar.uniform(-2.0, 0.5), azar.uniform(-1.2, 1.2)
        lado = 10 ** azar.uniform(-5, 0)
        s = 72 / lado
        c.append(mandel(72, 72, matriz=(s, 0, 0, s, -(re_ - lado / 2) * s, -(im - lado / 2) * s),
                        prog=programa(azar.choice((50, 200, 1500)))))
    # Matrices: giradas, sesgadas, reflejadas, enormes, diminutas y sin inversa.
    for m in ((10, 5, -5, 10, 32, 32), (20, 0, 10, 20, 20, 10), (-22, 0, 0, -22, 40, 30), (1e12, 0, 0, 1e12, 0, 0),
              (1e-12, 0, 0, 1e-12, 0, 0), (0, 0, 0, 0, 0, 0), (1, 1, 1, 1, 0, 0), (1e308, 0, 0, 1e308, 0, 0),
              (1e-308, 0, 0, 1e-308, 0, 0), (float("inf"), 0, 0, 1, 0, 0), (float("nan"), 0, 0, 1, 0, 0)):
        c.append(mandel(matriz=m))
    c.append(mandel(nodo="0,1,-1,0,64,0"))
    c.append(mandel(nodo="0,0,0,0,0,0"))
    c.append(mandel(pagina="1,0,0,-1,0,64"))
    c.append(mandel(pagina="0.5,0,0,0.5,3,7"))
    c.append(mandel(pagina="0,0,0,0,0,0"))
    # Dominios del sombreado, también vacíos o del revés para la función.
    for dom in ((-1, 0, -1, 0), (0, 0, 0, 0), (-2.1, 0.7, 0, 0), (-0.5, -0.5, -1.4, 1.4)):
        c.append(mandel(dominio=dom))
    # Intervalos de salida.
    for rango in ((0.2, 0.8, 0.1, 0.9, 0.3, 0.7), (1, 1, 0, 0, 0.5, 0.5), (-3, 5, -1e30, 1e30, 0, 1),
                  (0, 0.000001, 0.999999, 1, 0, 2), (2, 3, -3, -2, 0, 1)):
        c.append(mandel(rango=rango))
    # Paleta: escalas y desfases, también no finitos.
    for escala in ("0", "1", "-40", "1000", "1e30", "1e200", "1e308 10 mul", "0.001", "39.999999999", "1e300 1e300 mul", "1e308 1e308 add", "-0"):
        c.append(mandel(prog=programa(40, escala=escala)))
    for d1, d2 in (("0", "0"), ("-50", "-110"), ("1000000", "1e22"), ("1e300 1e300 mul", "50"), ("50.5", "110.25"), ("360", "720")):
        c.append(mandel(prog=programa(40, des1=d1, des2=d2)))
    # Casi aciertos del bucle y de las salidas.
    cambios = [
        PASO.replace("4 lt", "5 lt"), PASO.replace("4 lt", "4 le"), PASO.replace("2 mul", "3 mul"),
        PASO.replace("sub 4 index", "add 4 index"), PASO.replace("1 add 3 1 roll", "2 add 3 1 roll"),
        PASO.replace("4 index add", "3 index add"), PASO.replace("dup mul add 4", "dup mul sub 4"),
        PASO.replace("add 4 lt", "add 4.0 lt"), PASO.replace("2 mul", "2.0 mul"), "", PASO + PASO,
    ]
    for cambio in cambios:
        for pasos in (2, 40):
            c.append(mandel(prog=programa(pasos, paso=cambio)))
        c.append(mandel(prog=programa(40, otro=cambio)))
    for extra in (dict(umbral=41), dict(umbral=39), dict(umbral=40.5), dict(compara="gt"), dict(compara="le"),
                  dict(compara="eq"), dict(negro="0 0 0.5"), dict(negro="1 1 1"), dict(negro="0.0 0.0 0.0"),
                  dict(inicio="0 0 1"), dict(inicio="1 0 0"), dict(inicio="0.0 0.0 0"), dict(cola=" exch"),
                  dict(cola=" 3 1 roll"), dict(cola=" dup mul"), dict(cola=" pop 0.5")):
        c.append(mandel(prog=programa(40, **extra)))
    c.append(mandel(prog="{ pop pop 1 0 0 }"))
    c.append(mandel(prog="{ add dup dup }"))
    # Envolturas: Forms, recortes y estados.
    base = programa(30)
    envolturas = [
        "form", "form;form", ";".join(["form"] * 6), ";".join(["form"] * 7), ";".join(["form"] * 8),
        ";".join(["form"] * 9), "form;fops:2", "form;fops:0", "form;fgroup", "form;falpha:0.5", "form;falpha:1",
        "form;fblend", "alpha:0.999", "alpha:1.0", "alpha:0", "stroke_alpha:0.5", "blend", "mask", "bg",
        "form;mask", "sbbox:0,0,64,64", "sbbox:-100,-100,200,200", "rootbbox:0,0,64,64", "rootgroup", "extra",
        "clip:0,0,64,64", "clip:-5,-5,69,69", "clip:0,0,63,64", "clip:0.0009,0,64,64", "clip:0.0011,0,64,64",
        "clip:64,64,0,0", "clip:0,0,64,64;clip:-1,-1,65,65", "clip:0,0,64,64;clip:1,0,64,64",
        "clip:1,0,64,64;clip:0,0,64,64", "tri:0,0,64,64", "rot:0,0,70,70", "lines:0,0,64,0,64,64,0,64",
        "lines:0,0,64,0,64,64,0,64,0,0", "lines:0,0,0,64,64,64,64,0", "lines:0,0,64,0,64,64,0,64,0,1",
        "lines:0,0,64,0,64,64", "lines:0,0,64,0,64,64,0,64,0,0,9,9", "lines:0,0,64,64,64,0,0,64",
        "form;clip:0,0,64,64", "form;fclip:0,0,64,64", "form;clip:0,0,64,64;fclip:0,0,64,64", "fclip:0,0,32,32;form",
        "form;fbbox:0,0,64,64", "form;fbbox:0,0,63,64", "form;fbbox:0.0009,0,64,64", "form;fbbox:0.0011,0,64,64",
        "form;fbbox:-10,-10,100,100", "form;fmatrix:2,0,0,2,0,0;fbbox:0,0,32,32", "form;fmatrix:1,0,0,1,5,5",
        "form;fmatrix:0,0,0,0,0,0", "form;fmatrix:0,0,0,0,0,0;fbbox:0,0,64,64", "form;form;fbbox:0,0,20,20",
    ]
    for envoltura in envolturas:
        c.append(mandel(envoltura=envoltura, prog=base))
    return c


# ---------------------------------------------------------------------------------------------------------------------
# Densidad: rellenos de agujas y casi aciertos.

def aguja(cx, cy, angulo, largo=100.0, medio=0.025):
    """Triángulo de base `2 · medio` y punta a `largo` del centro `(cx, cy)`, como en las pruebas de Rust."""
    c, s = math.cos(angulo), math.sin(angulo)
    ax, ay = cx - c * largo, cy - s * largo
    nx, ny = -s * medio, c * medio
    return [(ax + nx, ay + ny), (cx + c * largo, cy + s * largo), (ax - nx, ay - ny)]


def bola(n, giro=lambda i: i * 2.399963, largo=100.0, medio=0.025, centro=(200.0, 200.0), ancho=90.0):
    return [aguja(centro[0] + ancho * ((i * 0.7548) % 1.0) - ancho / 2, centro[1] + ancho * ((i * 0.5698) % 1.0) - ancho / 2,
                  giro(i), largo, medio) for i in range(n)]


def orden(lazo, cierra=True):
    out = ["m %r %r" % lazo[0]] + ["l %r %r" % p for p in lazo[1:]]
    if cierra:
        out.append("h")
    return out


def trazado(lazos, cierra=True):
    return [linea for lazo in lazos for linea in orden(lazo, cierra)]


def cuadro(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def densidad_generados(azar, tmp):
    casos = []

    def caso(lineas, ancho=400, alto=400, pagina=IDENTIDAD, nodo=IDENTIDAD, color="0.1,0.1,0.35", regla="nonzero",
             envoltura=""):
        fichero = os.path.join(tmp, f"trazado{len(casos)}.txt")
        with open(fichero, "w") as f:
            f.write("".join(l + "\n" for l in lineas))
        casos.append("\t".join(["needles", str(ancho), str(alto), pagina, nodo, color, regla, envoltura, fichero]))

    base = trazado(bola(5000))
    caso(base)
    # Umbrales de cuenta: 4096 agujas y 3·4096 puntos.
    for n in (1, 100, 4095, 4096, 4097, 8200, 20000):
        caso(trazado(bola(n)))
    caso(trazado(bola(4096), cierra=False))
    caso(trazado(bola(4095) + [[(1.0, 1.0), (1.01, 1.0), (1.0, 1.01)]]))
    # Tamaños de página, hasta el tope de 2^22 píxeles.
    for ancho, alto in ((511, 300), (1, 400), (400, 1), (17, 33), (0, 10), (64, 64), (65, 65), (1000, 37), (2048, 2048),
                        (2049, 2048)):
        caso(base, ancho, alto)
    grandes = trazado(bola(6000, largo=900.0, medio=0.2, centro=(1024.0, 1024.0), ancho=1200.0))
    caso(grandes, 2048, 2048)
    # Matrices.
    for nodo in ("0.5,0,0,0.5,0,0", "3,0,0,3,-400,-400", "1,0,0,-1,0,400", "0.866,0.5,-0.5,0.866,150,-60",
                 "1,0.3,0.2,1,-80,-90", "0,0,0,0,0,0", "1,0,0,1,1e7,0", "1,0,0,1,1e300,0", "1e150,0,0,1e150,0,0",
                 "1e-9,0,0,1e-9,0,0", "1,0,0,1,-200,-200", "10,0,0,10,0,0"):
        caso(base, nodo=nodo)
        caso(base, pagina=nodo)
    for malo in ("inf", "nan", "1e308"):
        caso(base + ["m %s 0" % malo, "l 10 10", "l 0 10", "h"])
    # Base y finura de las agujas, y lados mínimos.
    for medio in (0.2, 0.2499, 0.25, 0.2501, 0.3):
        caso(trazado(bola(5000, medio=medio)))
    for largo in (0.4, 0.999, 1.0, 1.001, 3.0):
        caso(trazado(bola(5000, largo=largo, medio=0.1)))
    menudos = [[(x, x), (x + d, x), (x, x + d)] for x in (10.0, 30.0) for d in (0.02, 0.049, 0.05, 0.051, 0.2)]
    caso(base + trazado(menudos))
    caso(base + trazado([[(5.0, 5.0), (15.0, 15.0), (25.0, 25.0)]]))
    # Una parte de las agujas con la misma dirección y el resto repartida.
    for parte in (0.30, 0.39, 0.399, 0.401, 0.41, 0.8):
        corte = int(5000 * parte)
        caso(trazado(bola(5000, giro=lambda i: 0.2 + (i % 17) * 0.02 if i < corte else 0.9 + i * 2.399963)))
    # Sentido de giro.
    vueltas = bola(5000)
    caso(trazado([t[::-1] for t in vueltas]))
    caso(trazado(vueltas[:-1] + [vueltas[-1][::-1]]))
    caso(trazado(vueltas) + trazado([cuadro(10, 10, 30, 30)[::-1]]))
    # Lazos que no son agujas: se calculan.
    for figura in (cuadro(10.3, 20.7, 100, 60), cuadro(-50, -50, 600, 600), cuadro(100, 100, 0.2, 200),
                   [(10.0, 10.0), (60.0, 15.0), (80.0, 50.0), (40.0, 90.0), (5.0, 45.0)],
                   [(200.0 + 80 * math.cos(i * 0.7853981), 200.0 + 80 * math.sin(i * 0.7853981)) for i in range(8)],
                   [(200.0 + 80 * math.cos(i * 0.6981317), 200.0 + 80 * math.sin(i * 0.6981317)) for i in range(9)],
                   [(200.0 + 80 * math.cos(i * 2.5132741), 200.0 + 80 * math.sin(i * 2.5132741)) for i in range(5)],
                   [(10.0, 10.0), (90.0, 10.0), (50.0, 30.0), (50.0, 90.0)],
                   [(10.0, 10.0), (90.0, 10.0), (10.0, 10.0)]):
        caso(base + trazado([figura]))
        caso(base + trazado([figura], cierra=False))
    caso(trazado([cuadro(10 + i % 60 * 6, 10 + i // 60 * 6, 3, 3) for i in range(3000)]))
    caso(base + trazado([cuadro(10 + i % 60 * 6, 10 + i // 60 * 6, 3, 3) for i in range(3000)]))
    # Demasiadas entradas en baldosas.
    for n in (900, 1100):
        caso(base + trazado([cuadro(0, 0, 1024, 1024)] * n), 1024, 1024)
    # Puentes de ida y vuelta, curvas rectas y curvas de verdad.
    puentes = []
    for i, t in enumerate(bola(5000)):
        a, b, c = t
        q = ((i % 37) * 11.0, (i % 41) * 9.0)
        puentes += ["m %r %r" % q, "l %r %r" % a, "l %r %r" % b, "l %r %r" % c, "l %r %r" % a, "l %r %r" % q, "h"]
    caso(puentes)
    rectas = []
    for a, b, c in bola(5000):
        rectas += ["m %r %r" % a, "c %r %r %r %r %r %r" % (a + b + b), "c %r %r %r %r %r %r" % (b + b + c),
                   "c %r %r %r %r %r %r" % (c + a + a), "h"]
    caso(rectas)
    for mala in ("c 1 1 %r %r %r %r" % (50.0, 50.0, 50.0, 50.0), "c 10 10 20 20 30 30"):
        caso(base + ["m 10 10", mala, "h"])
    caso(base + ["m 10 10", "l 20 10", "l 10 10", "h"])
    caso(base + ["m 10 10", "l 20 10", "h", "h", "m 5 5"])
    caso(base + ["m 10 10", "l 20 10", "l 30 30", "h"] * 1)
    caso(base + ["m 10 10", "l 90 10", "l 90 90", "l 40 40", "l 90 90", "l 10 90", "h"])
    caso(["l 1 1"] + base)
    caso(["m 10 10", "l 90 10", "l 10 10", "h"] * 5000)
    # Agujas que caen unas sobre otras: peines, repetidas, abanicos y filas.
    caso(trazado([aguja(200.0, 20.0 + i * 0.07, 0.0, 180.0, 0.02) for i in range(5000)]))
    caso(trazado([aguja(200.0, 200.0, 0.3, 150.0, 0.05)] * 5000))
    peine = [aguja(200.0, 20.0 + (i // 2) * 0.14, 0.0, 180.0, 0.03) if i % 2 == 0 else
             aguja(20.0 + (i // 2) * 0.14, 200.0, 1.5707963267948966, 180.0, 0.03) for i in range(5200)]
    caso(trazado(peine))
    for n in (2000, 5000, 12000):
        caso(trazado([aguja(200.0 + 90 * math.cos(i * 6.283185307 / n), 200.0 + 90 * math.sin(i * 6.283185307 / n),
                            i * 6.283185307 / n, 90.0, 0.05) for i in range(n)]))
    for lado in (100.0, 200.0, 300.0):
        caso(base + trazado([aguja(20.0 + lado / 2, 20.0 + i * 0.5, 0.0, lado / 2, 0.02) for i in range(int(lado * 2))]))
    caso(trazado(bola(6000, giro=lambda i: (i % 6) * 0.5235987755982988 + 0.1)))
    caso(trazado(bola(30000, largo=60.0, medio=0.05, ancho=200.0)))
    # Colores, reglas y estados.
    for color in ("0,0,0", "1,1,1", "2,-1,0.5", "-0,0.5,1", "nan,0,0", "inf,0,0"):
        caso(base, color=color)
    caso(base, regla="evenodd")
    for envoltura in ("alpha:0.999", "alpha:1", "alpha:0", "stroke_alpha:0.5", "blend", "mask", "clip:0,0,400,400",
                      "rootbbox:0,0,400,400", "rootgroup", "extra"):
        caso(base, envoltura=envoltura)
    # La unión: agujas repetidas y casi repetidas, a 45 grados, menudas sin área y pinchos de ida y vuelta.
    una = aguja(200.0, 200.0, 0.7853981633974483, 150.0, 0.05)
    caso(trazado([una] * 4200))
    caso(trazado([aguja(200.0, 200.0 + i * 1e-7, 0.3, 150.0, 0.05) for i in range(4200)]))
    for giro in (0.7853981633974483, 0.7755, 0.7953, 2.356194490192345):
        caso(trazado([aguja(200.0, 20.0 + i * 0.08, giro, 150.0, 0.06) for i in range(4500)]))
    menuda = [[(x * 6.0 + 2, y * 6.0 + 2), (x * 6.0 + 2.01, y * 6.0 + 2), (x * 6.0 + 2, y * 6.0 + 2.01)]
              for y in range(66) for x in range(66)]
    for n in (1, 90, 400, len(menuda)):
        caso(trazado(bola(4500)) + trazado(menuda[:n]))
    caso(trazado(bola(4500)) + trazado([[(x, y), (x + 0.034, y), (x, y + 0.034)] for (x, y), _, _ in menuda]))
    for lado in (0.3, 0.7, 1.0, 1.5):
        caso(trazado(bola(4500)) + trazado([[(5.0 + i, 5.0), (5.0 + i + lado, 5.0), (5.0 + i, 5.0 + lado)] for i in range(300)]))
    caso(trazado(bola(4500)) + ["m 10 10", "l 90 10", "l 40 10", "h"])
    caso(trazado(bola(4500)) + ["m 10 10", "l 90 10", "l 40 10", "l 40 60", "h"])
    caso(trazado(bola(4500)) + ["m 10 10", "l 90 90", "l 40 40", "h"])
    for lejos in ("999999", "1000001", "2e6", "1e39"):
        caso(trazado(bola(4500)) + ["m %s 10" % lejos, "l 90 10", "l 40 40", "h"])
    # Topes de las baldosas, con cuadros del mismo sentido que las agujas: caben, sobran agujas, sobran lazos.
    largas = bola(4200, largo=400.0, medio=0.1, ancho=900.0, centro=(500.0, 500.0))
    for n in (990, 1015, 1030):
        caso(trazado(largas) + trazado([cuadro(0, 0, 1024, 1024)[::-1]] * n), 1024, 1024)
    # Mezclas al azar.
    for _ in range(40):
        ancho, alto = azar.choice(((400, 400), (300, 500), (640, 200), (129, 1025), (900, 900)))
        largo = azar.uniform(5, 250)
        medio = azar.uniform(0.001, 0.12)
        disp = azar.uniform(0.2, 1.2)
        lazos = [aguja(azar.gauss(ancho / 2, ancho * disp / 3), azar.gauss(alto / 2, alto * disp / 3), azar.uniform(0, 6.2831853),
                       largo * azar.uniform(0.2, 1.5), medio) for _ in range(azar.choice((4200, 6000, 9000)))]
        for _ in range(azar.choice((0, 0, 3, 40))):
            x, y = azar.uniform(-20, ancho), azar.uniform(-20, alto)
            if azar.random() < 0.5:
                lazos.append(cuadro(x, y, azar.uniform(0.01, 60), azar.uniform(0.01, 60)))
            else:
                r = azar.uniform(0.5, 90)
                angulos = sorted(azar.uniform(0, 6.2831853) for _ in range(azar.randint(3, 8)))
                lazos.append([(x + r * math.cos(a), y + r * math.sin(a)) for a in angulos])
        azar.shuffle(lazos)
        caso(trazado(lazos, cierra=azar.random() < 0.8), ancho, alto,
             color=numeros([azar.random() for _ in range(3)]))
    return casos


# ---------------------------------------------------------------------------------------------------------------------
# Trazos sueltos.

def trazo(x0, y0, x1=None, y1=None):
    return b"%s %s m %s %s l S\n" % (cifra(x0), cifra(y0), cifra(x0 if x1 is None else x1), cifra(y0 if y1 is None else y1))


def cifra(x):
    return x if isinstance(x, bytes) else b"%d" % x if isinstance(x, int) else b"%.3f" % x


def nube(azar, n, ancho, alto, largo=0.0):
    partes = []
    for _ in range(n):
        x, y = azar.uniform(-4, ancho + 4), azar.uniform(-4, alto + 4)
        if largo:
            partes.append(trazo(x, y, x + azar.uniform(-largo, largo), y + azar.uniform(-largo, largo)))
        else:
            partes.append(trazo(x, y))
    return b"".join(partes)


def figuras_al_azar(semilla):
    """Lo mismo que `content` de `dots/random_tests.rs`: figuras de todas las clases con matrices, cizallas y recortes."""
    estado = semilla

    def entre(lo, hi):
        nonlocal estado
        estado = (estado ^ estado << 13) & (2**64 - 1)
        estado ^= estado >> 7
        estado = (estado ^ estado << 17) & (2**64 - 1)
        return lo + (hi - lo) * (estado >> 11) / 2**53

    def elige(n):
        return int(entre(0.0, n))

    def figura(x, y):
        lado = entre(3.0, 7.0)
        clase = elige(5)
        if clase == 0:
            j, w = elige(3), entre(1.0, 4.0)
            x1, y1 = x + entre(-lado, lado), y + entre(-lado, lado)
            return f"{j} J {w:.2f} w {x:.2f} {y:.2f} m {x1:.2f} {y1:.2f} l S\n"
        if clase == 1:
            w = lado * (1.0, -1.0)[elige(2)]
            h = entre(2.0, 7.0) * (1.0, -1.0)[elige(2)]
            return f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re f\n"
        if clase == 2:
            y1, x2 = y + entre(0.0, 2.0), x + entre(0.0, lado / 2.0)
            return f"{x:.2f} {y:.2f} m {x + lado:.2f} {y1:.2f} l {x2:.2f} {y + lado:.2f} l h f\n"
        if clase == 3:
            return (f"{x:.2f} {y:.2f} m {x + lado:.2f} {y:.2f} l {x + lado:.2f} {y + lado:.2f} l "
                    f"{x:.2f} {y + lado:.2f} l f\n")
        estrella = ""
        for k in range(5):
            giro = k * 4.0 * math.pi / 5.0
            estrella += f"{x + lado * math.cos(giro):.2f} {y + lado * math.sin(giro):.2f} {'m' if k == 0 else 'l'} "
        return estrella + ("f\n", "f*\n")[elige(2)]

    texto = ""
    for celda in range(36):
        x, y = (celda % 6) * 33.0, (celda // 6) * 33.0
        color = f"{entre(0.0, 1.0):.2f} {entre(0.0, 1.0):.2f} {entre(0.0, 1.0):.2f}"
        giro = entre(0.0, 6.3)
        seno, coseno = math.sin(giro), math.cos(giro)
        cx, cy = x + 16.0, y + 16.0
        texto += "q "
        if celda % 3 == 0:
            texto += f"{cx:.2f} {cy - 4.0:.2f} 14 9 re W n "
        texto += f"{color} RG {color} rg "
        cizalla = celda % 4 == 1
        k = 0.4 if cizalla else 0.0
        texto += f"{coseno:.5f} {seno:.5f} {-seno + k:.5f} {coseno:.5f} {cx:.2f} {cy:.2f} cm\n"
        for _ in range(3):
            fx, fy = entre(-8.0, 4.0), entre(-8.0, 4.0)
            una = figura(fx, fy)
            while cizalla and una.endswith("S\n"):
                una = figura(fx, fy)
            texto += una
        texto += "Q\n"
    return texto


def puntos_generados(azar, tmp):
    casos = []

    def caso(contenido, ancho=200, alto=150, matriz=(1, 0, 0, 1, 0, 0), crudo=False):
        flujos = contenido if isinstance(contenido, list) else [contenido]
        if not crudo:
            flujos = [zlib.compress(f, 6) for f in flujos]
        fichero = os.path.join(tmp, f"puntos{len(casos)}.bin")
        with open(fichero, "wb") as f:
            f.write(struct.pack("<II6dI", ancho, alto, *matriz, len(flujos)))
            for flujo in flujos:
                f.write(struct.pack("<Q", len(flujo)) + flujo)
        casos.append(f"dots\t{fichero}")

    cabeza = b"1 J 2 w 0 0 0 RG\n"
    base = nube(azar, 600, 200, 150)
    caso(cabeza + base)
    # El principio: 200 trazos sueltos como mínimo en los primeros 64 KiB.
    for n in (0, 1, 199, 200, 201, 202):
        caso(cabeza + nube(azar, n, 200, 150))
    caso(b"q " * 40000 + cabeza + base + b"Q " * 40000)
    # Tamaños: vacíos, finos, en el borde de tesela y por encima del lado máximo.
    for ancho, alto in ((0, 5), (5, 0), (1, 1), (64, 64), (65, 129), (1, 500), (16384, 2), (16385, 2), (2, 16385), (1000, 700)):
        caso(cabeza + nube(azar, 800, min(ancho, 2000), min(alto, 2000)), ancho, alto)
    # Grosores, extremos y largos.
    for w in (b"0", b"-1", b"0.001", b"0.1", b"0.17", b"0.1775", b"0.18", b"0.5", b"1", b"3.7", b"15.99", b"16", b"16.01",
              b"100000000000000"):
        caso(b"1 J " + w + b" w\n" + base)
        caso(b"1 J " + w + b" w\n" + nube(azar, 400, 200, 150, 8))
    for j in (b"0", b"1", b"2", b"1.0", b"3", b"0.5", b"-0"):
        caso(j + b" J 2 w\n" + base)
        caso(j + b" J 2 w\n" + nube(azar, 300, 200, 150, 5))
    for largo in (31, 32, 33):
        caso(cabeza + base + trazo(10, 10, 10 + largo, 10))
    # Matrices de página y de contenido: semejanzas, giros, cizallas y degeneradas.
    for m in ((1, 0, 0, -1, 0, 150), (2.5, 0, 0, -2.5, -100, 400), (0, 1, -1, 0, 150, 0), (0.6, 0.8, -0.8, 0.6, 50, -10),
              (1, 0.5, 0, 1, 0, 0), (2, 0, 0, 1, 0, 0), (0, 0, 0, 0, 0, 0), (1e-9, 0, 0, 1e-9, 0, 0), (1e200, 0, 0, 1e200, 0, 0),
              (float("inf"), 0, 0, 1, 0, 0), (float("nan"), 0, 0, 1, 0, 0), (1, 0, 0, 1, 1e18, 0), (1, 0, 0, 1, 1e300, 1e300),
              (1, 0, 0, 1.0000000001, 0, 0), (1, 0, 0, 1.000001, 0, 0)):
        caso(cabeza + base, matriz=m)
        caso(b"q " + numeros(m).replace(",", " ").encode() + b" cm " + cabeza + base + b" Q\n")
    caso(cabeza + b"q .5 0 0 .5 10 10 cm " + base + b"q 3 0 0 3 -20 -20 cm " + nube(azar, 200, 60, 40) + b"Q Q\n" + base)
    # Colores y espacios.
    colores = (b"1 0 0 RG", b"0.5 G", b"0 0.3 0.9 0.1 K", b"/DeviceRGB CS 0 1 0 SC", b"/DeviceCMYK CS", b"/DeviceCMYK CS 1 0 0 0 SCN",
               b"/DeviceGray CS", b"2 -1 0.5 RG")
    caso(cabeza + b"".join(c + b"\n" + nube(azar, 150, 200, 150) for c in colores))
    for malo in (b"/Pattern CS", b"/CS0 cs", b"0 1 SC", b"/DeviceRGB CS 0.5 SC", b"0 0 RG", b"RG", b"1 2 3 4 5 SC",
                 b"/P1 SCN", b"/DeviceRGB /DeviceRGB CS", b"/" + b"a" * 127 + b" CS", b"/" + b"a" * 128 + b" BMC"):
        caso(cabeza + base + malo + b"\n" + base)
    for n in (63, 64, 65, 200):
        caso(b"1 J 3 w\n" + b"".join(b"%.4f G " % (i / 997) + nube(azar, 12, 200, 150) for i in range(n)))
    caso(b"1 J 3 w\n" + b"".join(b"%d G " % (i % 2) + nube(azar, 3, 200, 150) for i in range(40)))
    # Estados y operadores que no cambian nada, y operadores que sobran.
    for bueno in (b"0.2 g", b"1 0 0 rg", b"0 0 0 1 k", b"/DeviceRGB cs 1 1 1 sc", b"1 scn", b"1 j 4 M 1 i", b"[] 0 d", b"/Perceptual ri",
                  b"/Tag BMC EMC", b"q Q", b"n", b"S", b"h S" if False else b"5 5 m h S", b"5 5 m S", b"5 5 m 6 6 l h S"):
        caso(cabeza + base + bueno + b"\n" + base)
    for malo in (b"f", b"B", b"1 0 0 1 1 re f", b"/GS0 gs", b"BT ET", b"(a) Tj", b"% c\n", b"<< >> BDC", b"[3 1] 0 d", b"[] d", b"Q",
                 b"l", b"h", b"1 2 l S", b"1 2 3 m", b"5 5 m 6 6 l 7 7 l S", b"5 5 m 9 9 l h S", b"1e3 2 m 1 2 l S",
                 b"1234567890123456 1 m 1 1 l S", b"1.2.3 1 m 1 1 l S", b"- 1 m 1 1 l S", b". 1 m 1 1 l S", b"1 2 m 1 2 l S4",
                 b"5 5 m 1 1 1 1 c S", b"/X Do", b"sh", b"\xff"):
        caso(cabeza + base + malo + b"\n" + base)
    for n in (255, 256, 257):
        caso(cabeza + base + b"q " * n + base + b"Q " * n)
    for n in (4095, 4096, 4097):
        caso(cabeza + base + b"".join(b"%d %d m\n" % (i % 200, i % 150) for i in range(n)) + b"S\n" + base)
        caso(cabeza + base + b"5 5 m " + b"6 6 l " * n + b"n\n" + base)
    # Recortes.
    for recorte in (b"20 30 100 60 re W n", b"20.5 30.25 100.1 60.9 re W* n", b"120 90 -100 -60 re W n",
                    b"10 10 m 150 10 l 150 100 l 10 100 l h W n", b"10 10 m 150 10 l 150 100 l 10 100 l 10 10 l h W n",
                    b"10 10 m 10 100 l 150 100 l 150 10 l W n", b"10 10 m 150 10 l 140 100 l 10 100 l W n",
                    b"10 10 m 150 10 l 150 100 l W n", b"0 0 0 0 re W n", b"300 300 10 10 re W n", b"1 1 2 2 re 3 3 4 4 re W n",
                    b"-100000000000000 -100000000000000 100000000000000 100000000000000 re W n", b"W n",
                    b"20 30 100 60 re W S", b"20 30 100 60 re W"):
        caso(cabeza + base + b"q " + recorte + b"\n" + nube(azar, 500, 200, 150) + b"Q\n" + base)
    caso(cabeza + base + b"q 20 30 100 60 re W n q 60 10 100 60 re W n " + base + b"Q " + base + b"Q\n")
    caso(cabeza + base + b"q .7 .7 -.7 .7 100 0 cm 20 30 100 60 re W n " + base + b"Q\n")
    # Escrituras de los números que la vía corta lee o deja al lector general.
    formas = (b"0", b"7", b"-7", b"+7", b"5.", b"5.0", b"5.5", b"5.000", b"5.05", b".5", b"-.5", b"0.", b"-0", b"102096",
              b"102096.", b"102096.0", b"1234567", b"12345678", b"1234567.1234567", b"1.12345678", b"55", b"50")
    texto = b"".join(a + b" " + b + b" m" + sep + b + b" " + a + b" l\nS\n" for a in formas for b in formas for sep in (b" ", b"\n", b"  "))
    caso(cabeza + texto, 200, 150, (1, 0, 0, 1, 0, 0))
    caso(cabeza + base + b"  5\r\n5\tm\x0c5 5\x00l   S")
    caso(cabeza + base + b"5 5 m 5 5 l S")
    caso(cabeza + base + b"5 5 m 5 5 l")
    caso(cabeza + base + b"5 5")
    # Puntos finísimos: polvo.
    fino = b"1 J 0.05 w\n" + nube(azar, 3000, 200, 150)
    caso(fino)
    caso(fino + b"2 w " + nube(azar, 100, 200, 150) + b"1 0 0 RG 0.01 w " + nube(azar, 2000, 200, 150))
    # Varios flujos, con la frase partida entre ellos y sin trazos en alguno.
    entero = cabeza + nube(azar, 900, 200, 150)
    for corte in (len(entero) // 2, len(entero) // 2 + 3, len(entero) // 2 + 9):
        caso([entero[:corte], entero[corte:]])
    caso([entero, b"", entero])
    caso([entero, b"q", b"2 0 0 2 0 0 cm", entero, b"Q"])
    caso([b""] * 3 + [entero])
    # Flujos rotos.
    bueno = zlib.compress(entero)
    for roto in (bueno[:-1], bueno[:-4], bueno[: len(bueno) // 2], b"\x00" + bueno[1:], bueno[:-1] + bytes([bueno[-1] ^ 1]),
                 b"", b"x", bueno + b"basura", entero):
        caso([roto], crudo=True)
        caso([bueno, roto], crudo=True)
    # Grandes: inflado en paralelo, frases largas sin `S` y demasiados elementos por trozo.
    grande = cabeza + b"".join(b"%.3f G " % azar.random() * (i % 3000 == 0) + nube(azar, 1, 900, 700) for i in range(120000))
    caso(grande, 900, 700)
    caso([grande, grande[: grande.rfind(b"\n", 0, len(grande) // 3) + 1]], 900, 700)
    comprimido = zlib.compress(grande, 6)
    medio = len(comprimido) // 2
    caso([comprimido[:medio] + bytes([comprimido[medio] ^ 0x55]) + comprimido[medio + 1:]], 900, 700, crudo=True)
    caso([comprimido[:-1]], 900, 700, crudo=True)
    caso(grande + b"1 2 m 1 2 l\n" + grande[: grande.rfind(b"\n", 0, len(grande) // 4) + 1], 900, 700)
    caso(cabeza + base + b"q Q " * 40000 + base)
    caso(cabeza + base + b"q Q " * 700000 + nube(azar, 50000, 200, 150))
    caso(cabeza + base + b" " * (3 << 20) + base)
    caso(cabeza + base + b"5 5 m 5 5 l" + b" " * (2 << 20) + b"S\n" + base)
    caso(cabeza + base + b"q " + b"0 " * (1 << 20) + b"S\n" + base)
    caso(cabeza + base + b"1 0 0 RG\n" * 300000 + base)
    caso(cabeza + base + b" " * (17 << 20) + base)
    # Presupuesto de teselas: más de 8192 entre todas las capas.
    for capas in (2, 3):
        rejilla = b"".join(trazo(x * 64 + 3, y * 64 + 3) for y in range(64) for x in range(64))
        caso(cabeza + b"".join(b"%.2f G " % (i / 10) + rejilla for i in range(capas)), 4096, 4096)
    def relleno(x, y, w, h, op=b"f"):
        return b"%s %s %s %s re %s\n" % (cifra(x), cifra(y), cifra(w), cifra(h), op)

    def figura(puntos, op=b"f", cierra=True):
        partes = [b"%s %s m" % (cifra(puntos[0][0]), cifra(puntos[0][1]))]
        partes += [b"%s %s l" % (cifra(x), cifra(y)) for x, y in puntos[1:]]
        return b" ".join(partes + ([b"h"] if cierra else []) + [op]) + b"\n"

    def motas(n, lado, ancho=200, alto=150):
        return b"".join(relleno(azar.uniform(-1, ancho + 1), azar.uniform(-1, alto + 1), lado * azar.uniform(0.5, 1.5),
                                lado * azar.uniform(0.5, 1.5)) for _ in range(n))

    def rejilla(n):
        return b"".join(relleno(azar.randint(-3, 198), azar.randint(-3, 148), azar.randint(1, 5), azar.randint(-4, 4) or 1,
                                azar.choice((b"f", b"F", b"f*"))) for _ in range(n))

    def poligonos(n, radio, vertices=(3, 4, 5, 8), op=b"f"):
        partes = []
        for _ in range(n):
            x, y = azar.uniform(0, 200), azar.uniform(0, 150)
            angulos = sorted(azar.uniform(0, 6.2831853) for _ in range(azar.choice(vertices)))
            partes.append(figura([(x + radio * math.cos(a), y + radio * math.sin(a)) for a in angulos], op,
                                 azar.random() < 0.7))
        return b"".join(partes)

    suelo = rejilla(400)
    caso(suelo)
    for n in (199, 200, 201):
        caso(rejilla(n))
    caso(b"0 0 0 rg " + suelo + b"1 0 0 rg " + rejilla(100) + b"0.5 g " + rejilla(100) + b"0 0 0 1 k " + rejilla(50))
    caso(b"/DeviceRGB cs 0 1 0 sc " + suelo + b"/DeviceGray cs " + rejilla(30) + b"/DeviceCMYK cs " + rejilla(30))
    caso(b"".join(b"%d g " % (i % 2) + rejilla(5) for i in range(100)))
    caso(b"".join(b"%.3f %.3f 0 rg " % (i / 90, i / 70) + rejilla(5) for i in range(70)))
    for lado in (0.005, 0.05, 0.12, 0.2, 0.3):
        caso(motas(900, lado))
        caso(suelo + motas(300, lado))
    for radio in (0.01, 0.12, 0.2, 0.4):
        caso(poligonos(500, radio))
        caso(suelo + poligonos(200, radio, op=b"f*"))
    caso(suelo + poligonos(6, 9.0) + rejilla(20))
    caso(suelo + poligonos(3, 30.0, (3,)))
    caso(suelo + poligonos(400, 3.0))
    caso(suelo + poligonos(1, 0.2, (9,)) + rejilla(20))
    caso(suelo + figura([(10, 10), (50, 40), (10, 40), (50, 10)]) + figura([(60, 10), (90, 90), (70, 95)], b"f*"))
    caso(suelo + figura([(10, 10), (190, 10), (100, 10.05)]) + rejilla(10))
    caso(suelo + figura([(10.0, 10.0), (190.0, 140.0), (190.02, 140.0)]) + rejilla(10))
    caso(suelo + figura([(10, 10), (10, 20), (30, 20), (30, 10)]) + figura([(40, 10), (60, 10), (60, 20), (40, 20)], b"F"))
    for mal in (b"1 1 m 2 2 l h f", b"1 1 m 2 2 l 3 1 l h h f", b"1 1 m 5 5 l 9 1 l h 20 20 m 25 25 l 29 21 l h f",
                b"1 1 2 2 re 3 3 1 1 re f", b"1 1 2 2 re n", b"1 1 2 2 re f f", b"f", b"f*", b"5 5 m 9 9 l 8 1 l S f",
                b"5 5 m 9 5 l f", b"1e300 0 1 1 re f", b"0 0 1e300 1e300 re f", b"0 0 100000 100000 re f",
                b"-100000000000000 0 1 100000000000000 re f", b"1 2 3 re f", b"1 2 3 4 re fx"):
        caso(suelo + mal + b"\n" + rejilla(20))
    # Figuras por operadores, o partidas entre dos flujos.
    caso(suelo + b"3 3 m 9 3 l 9 9 l f 20 20 m 30 20 l 30 30 l 20 30 l h f " * 20)
    entero = rejilla(300) + poligonos(200, 0.2)
    for corte in range(len(entero) // 2, len(entero) // 2 + 40, 3):
        caso([entero[:corte], entero[corte:]])
    caso([suelo + b"3 3 m 9 3 l", b"9 9 l h f " + suelo])
    caso([suelo + b"3 3 m 9 3 l", b"5 5 2 2 re f " + suelo])
    caso([suelo + b"3 3 m", b"9 3 2 2 re f"])
    # Matrices: a escala, vueltas, giros y cizallas, que hacen polígonos de las cajas.
    mota_fina = motas(600, 0.12, 100, 75)
    for m in ((1, 0, 0, -1, 0, 150), (2, 0, 0, -2, 0, 300), (0, 1, -1, 0, 200, 0), (0.6, 0.8, -0.8, 0.6, 90, -10),
              (1, 0.3, 0, 1, 0, 0), (1e200, 0, 0, 1e200, 0, 0), (float("nan"), 0, 0, 1, 0, 0), (0, 0, 0, 0, 0, 0)):
        caso(mota_fina, matriz=m)
        caso(suelo, matriz=m)
        caso(b"q " + numeros(m).replace(",", " ").encode() + b" cm " + mota_fina + b"Q " + rejilla(20))
    # Presupuesto de área: fondos enteros sobre un lienzo de 40×40.
    pocas = b"".join(relleno(azar.randint(0, 38), azar.randint(0, 38), 1, 1) for _ in range(220))
    for n in (60, 64, 65, 70):
        caso(b"".join(relleno(0, 0, 40, 40) for i in range(n)) + pocas, 40, 40)
        caso(b"".join(figura([(0, 0), (40, 0), (40, 40), (20, 41), (0, 40)]) for _ in range(n)) + pocas, 40, 40)
    # Presupuesto de lados fuera de la rejilla: 150 píxeles en 200×150.
    for n in (1, 30, 36, 37, 38, 39, 60):
        caso(suelo + b"".join(relleno(5 + i % 20 * 9 + 0.3, 5 + i // 20 * 9 + 0.3, 1.0, 1.0) for i in range(n)))
    for n in (1, 3, 8):
        caso(suelo + b"".join(figura([(5.3, 9.3 + 9 * i), (105.3, 10.3 + 9 * i), (55, 14.3 + 9 * i)]) for i in range(n)))
        caso(suelo + b"".join(relleno(0.3, 3.3 + 9 * i, 500, 3) for i in range(n)))
    caso(suelo + relleno(-50, -50, 400, 400) + relleno(300.3, 10.3, 90, 90) + relleno(10.001, 10.001, 100, 100))
    # Recortes: sus lados solo cuentan donde algo queda a medio pintar.
    for recorte in (b"20 30 100 60 re W n", b"20.3 30.3 100.4 60.4 re W n", b"20.05 30.05 150 100 re W* n",
                    b"10.3 10.3 m 150.3 10.3 l 150.3 100.3 l 10.3 100.3 l h W n"):
        caso(suelo + b"q " + recorte + b" " + rejilla(300) + motas(300, 0.12) + b"Q " + suelo)
        caso(suelo + b"q " + recorte + b" " + relleno(0, 0, 200, 150) + b"Q " + rejilla(20))
        caso(b"q " + recorte + b" " + motas(900, 0.3) + b"Q ")
    caso(suelo + b"".join(b"q %.3f 3.3 9 9 re W n Q " % (i * 0.37) for i in range(1100)) + rejilla(30))
    caso(suelo + b"20 30 100 60 re W " + relleno(1, 1, 2, 2))
    # Extremos planos y cuadrados.
    for j in (b"0", b"2"):
        for w in (b"0.05", b"0.2", b"0.5", b"1", b"3"):
            caso(j + b" J " + w + b" w\n" + nube(azar, 400, 200, 150, 0.3))
            caso(j + b" J " + w + b" w\n" + nube(azar, 250, 200, 150, 6) + suelo)
        for largo in (0.0, 0.0001, 0.1, 0.24, 0.26, 2.0):
            caso(j + b" J 2 w\n" + b"".join(trazo(x % 20 * 9 + 4.5, x // 20 * 9 + 4.5, x % 20 * 9 + 4.5 + largo, x // 20 * 9 + 4.5)
                                            for x in range(220)))
        caso(j + b" J 2 w\n" + b"".join(trazo(x % 20 * 9 + 4, x // 20 * 9 + 4, x % 20 * 9 + 7, x // 20 * 9 + 7)
                                        for x in range(220)))
    caso(b"2 J 4 w\n" + nube(azar, 400, 200, 150, 3), matriz=(1, 0.4, 0, 1, 0, 0))
    # Trazos, rellenos y cambios de estado mezclados al azar.
    sueltas = (lambda: rejilla(azar.randint(1, 8)), lambda: motas(azar.randint(1, 20), azar.choice((0.05, 0.12, 0.3))),
               lambda: poligonos(azar.randint(1, 8), azar.choice((0.1, 0.2, 2.0))), lambda: nube(azar, 3, 200, 150, 0.4),
               lambda: azar.choice((b"q ", b"Q ", b"0 J ", b"1 J ", b"2 J ", b"0.3 w ", b"2 w ", b"1 0 0 rg ", b"0.5 g ",
                                    b"0 0 1 RG ", b"1 0 0 1 3.5 4 cm ", b"20 20 90 70 re W n ", b"5 5 m ", b"9 9 l ", b"h ",
                                    b"f ", b"S ", b"n ")))
    for _ in range(80):
        caso(rejilla(220) + b"".join(azar.choice(sueltas)() for _ in range(azar.randint(1, 30))))
    for _ in range(30):
        texto = rejilla(230) + poligonos(60, 0.2) + motas(60, 0.1)
        at = azar.randrange(len(texto) // 4, len(texto))
        caso(texto[:at] + azar.choice((b"", b" ", b"x", b"9", b"\n")) + texto[at + azar.choice((0, 1, 7)):])
    caso(cabeza + b"".join(rejilla(1) + trazo(i % 200, i % 150) for i in range(60000)))
    # Las figuras al azar de `dots/random_tests.rs`, a su tamaño y a otro.
    for semilla in range(1, 9):
        texto = b"900 900 1 1 re f\n" * 4096 + figuras_al_azar(semilla).encode()
        caso(texto, 600, 600, (3, 0, 0, -3, 0, 600))
        caso(texto, 800, 800, (4, 0, 0, -4, 0, 800))
    # Mezclas al azar.
    piezas = (b"q", b"Q", b"1 J", b"0 J", b"2 w", b"0.2 w", b"9 w", b"1 0 0 RG", b"0.5 G", b"20 20 80 60 re W n", b"1 0 0 1 3 4 cm",
              b"0 1 -1 0 150 0 cm", b"5 5 m", b"9 9 l", b"h", b"S", b"n")
    for _ in range(60):
        texto = cabeza + nube(azar, 220, 200, 150)
        for _ in range(azar.randint(1, 25)):
            texto += azar.choice(piezas) + b"\n" + nube(azar, azar.choice((0, 1, 4)), 200, 150, azar.choice((0, 0, 6)))
        caso(texto, matriz=azar.choice(((1, 0, 0, 1, 0, 0), (1, 0, 0, -1, 0, 150), (1.7, 0, 0, -1.7, -20, 260))))
    return casos


# ---------------------------------------------------------------------------------------------------------------------
# El corpus.

def paginas(solo):
    casos = []
    for carpeta in ("conforme", "hostil", "reales"):
        base = os.path.join(CORPUS, carpeta)
        try:
            nombres = sorted(os.listdir(base))
        except OSError:
            continue
        for nombre in nombres:
            if not nombre.endswith(".pdf") or nombre == "diccionario_ancho.pdf":
                continue
            ruta = os.path.join(base, nombre)
            if "paginas" in solo:
                casos.append(f"page\t{ruta}\t1\t300")
            if "dots" in solo:
                casos.append(f"raws\t{ruta}\t1\t300")
    return casos


def singularidades(solo):
    casos = []
    for nombre, lados in (("oraculo", (992, 257, 64)), ("ovillo", (511, 1700)), ("fractal", (300,)),
                          ("babel", (300,)), ("guiones", (300,))):
        ruta = os.path.join(CORPUS, f"singularidad_{nombre}.pdf")
        if os.path.exists(ruta) and "paginas" in solo:
            casos += [f"page\t{ruta}\t1\t{lado}" for lado in lados]
    # Los dos de hoy que van por aquí: el del corpus a un lado y el del generador de hoy al otro.
    for carpeta, lado in ((CORPUS, 992), (HOY, 1008)):
        for nombre, modo, orden in (("ovillo", "page", "paginas"), ("helipuerto", "raws", "dots")):
            ruta = os.path.join(carpeta, f"singularidad_{nombre}.pdf")
            if os.path.exists(ruta) and orden in solo:
                casos.append(f"{modo}\t{ruta}\t1\t{lado}")
    return casos


# ---------------------------------------------------------------------------------------------------------------------

def correr(orden, entorno=None):
    env = dict(os.environ)
    env.pop("TESEO_THREADS", None)
    env.update(entorno or {})
    return subprocess.run(orden, capture_output=True, env=env)


def registros(datos):
    at = 0
    out = []
    while at + 8 <= len(datos):
        n = struct.unpack_from("<Q", datos, at)[0]
        out.append(datos[at:at + 8 + n])
        at += 8 + n
    return out


def blood(binario, archivo, hilos, tmp):
    """Las líneas de Blood. Si aborta, lo apunta en el caso que tocaba y sigue con los siguientes."""
    entorno = {} if hilos is None else {"TESEO_THREADS": str(hilos)}
    pendientes = None
    lineas = []
    fichero = archivo
    while True:
        r = correr([binario, "acel1", fichero], entorno)
        hechas = r.stdout.decode("utf-8", "replace").splitlines()
        hechas = [h.split(" ", 1)[1] if " " in h else "" for h in hechas]
        lineas += hechas
        if r.returncode == 0:
            return lineas
        if pendientes is None:
            pendientes = registros(open(archivo, "rb").read())
        lineas.append(f"TRAP {r.returncode} {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
        fichero = os.path.join(tmp, "resto.bin")
        with open(fichero, "wb") as f:
            f.write(b"".join(pendientes[len(lineas):]))


def main():
    args = sys.argv[1:]
    solo = {"mandel", "density", "dots", "paginas"}
    guardar = None
    if "--solo" in args:
        i = args.index("--solo")
        solo = set(args[i + 1].split(","))
        del args[i:i + 2]
    if "--guardar" in args:
        i = args.index("--guardar")
        guardar = args[i + 1]
        del args[i:i + 2]
    binario, referencia = (os.path.abspath(a) for a in args[:2])
    inicio = time.time()
    azar = random.Random(20261223)
    tmp = guardar or tempfile.mkdtemp(prefix="acel1-")
    os.makedirs(tmp, exist_ok=True)
    try:
        casos = []
        if "mandel" in solo:
            casos += mandel_generados(azar)
        if "density" in solo:
            casos += densidad_generados(azar, tmp)
        if "dots" in solo:
            casos += puntos_generados(azar, tmp)
        casos += singularidades(solo)
        casos += paginas(solo)
        spec = os.path.join(tmp, "casos.txt")
        with open(spec, "w") as f:
            f.write("".join(c + "\n" for c in casos))
        archivo = os.path.join(tmp, "casos.bin")
        r = correr([referencia, spec, archivo])
        if r.returncode != 0:
            sys.exit(f"la referencia ha fallado: {r.stderr.decode('utf-8', 'replace')[-2000:]}")
        esperado = [h.split(" ", 1)[1] for h in r.stdout.decode().splitlines()]
        rutas = dict(x.split("=") for x in r.stderr.decode().rsplit("RUTAS ", 1)[-1].split())
        assert len(esperado) == len(casos)
        t_rust = time.time() - inicio
        diferencias = 0
        cuenta = collections.Counter()
        for linea in esperado:
            if linea.startswith("skip"):
                cuenta["sin preparar"] += 1
            for trozo in linea.split(" "):
                if "=" in trozo:
                    modo, valor = trozo.split("=", 1)
                    if modo != "ops":
                        cuenta[modo + (" no" if valor == "-" else " sí")] += 1
        for hilos in (1, 2, None):
            obtenido = blood(binario, archivo, hilos, tmp)
            for n, caso in enumerate(casos):
                a = esperado[n]
                b = obtenido[n] if n < len(obtenido) else "(falta)"
                if a.startswith("skip"):
                    a = "skip"
                if a != b:
                    diferencias += 1
                    if diferencias <= 15:
                        print(f"DIFERENCIA hilos={hilos} caso {n}: {caso[:200]}\n  rust  {a[:300]}\n  blood {b[:300]}")
        print(f"{len(casos)} casos, {diferencias} diferencias, con 1, 2 y todos los hilos "
              f"({', '.join(f'{k}: {v}' for k, v in sorted(cuenta.items()))}; {time.time() - inicio:.0f} s, Rust {t_rust:.0f} s)")
        print("caminos nuevos en Rust: " + " ".join(f"{k}={v}" for k, v in rutas.items()))
        sin = [k for k, v in rutas.items() if v == "0"]
        if {"density", "dots"} <= solo and sin:
            sys.exit("caminos que ningún caso toma: " + " ".join(sin))
        sys.exit(1 if diferencias else 0)
    finally:
        if guardar is None:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
