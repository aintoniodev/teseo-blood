"""Compara con Rust lo que se dibuja con la matriz completa y los trazos de filas densas: rejillas y letra diminuta giradas,
sesgadas o reflejadas, curvas con guiones y figuras que siguen más allá del borde derecho.

    python3 -I comparar/girado.py BLOOD REFERENCIA-FASTR [--semilla N] [--casos N] [--guardar DIR]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-fastr`, que cuenta cuántas veces se toma cada
camino nuevo (ver su `build.rs`). Usa los órdenes `flujo` y `fastr` de los dos: no tiene código de Blood propio. Se comparan
los bytes de la imagen, el texto del error y por dónde fue la página. Falla también si un camino no se toma nunca.
"""
import collections
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fastr


def sin_main(name):
    """El otro comparador como módulo: `flujo.py` acaba llamando a su `main()` sin preguntar."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    with open(path) as f:
        source = f.read().rstrip()
    assert source.endswith("\nmain()"), path
    module = types.ModuleType(name)
    module.__file__ = path
    exec(compile(source[: -len("main()")], path, "exec"), module.__dict__)
    return module


flujo = sin_main("flujo")

ARENA = os.environ.get("TESEO_ARENA", "/tmp/teseo-blood/arena/pdf-arena/out")
CUENTAS = ("rejilla girada", "rejilla en 8 bytes", "anillo finísimo", "anillo a inglete", "esquina recortada", "mota",
           "anillo dentro de la banda", "lado de anillo recortado a la banda", "rótulos girados", "letra girada", "sublíneas (filas)",
           "sublíneas abiertas a la derecha", "fila densa abierta a la derecha", "unión redonda de un tramo")
MATRICES = ("1 0.0052 -0.0052 1 3 2", ".97 .2425 -.2425 .97 120 -40", ".7071 .7071 -.7071 .7071 500 -200", "0 1 1 0 10 10",
            "1 0.1 0.4 0.8 -20 30", "-.98 .17 .17 .98 990 10", ".737 .185 -.185 .737 60 90", "1.4 .35 .1 .6 -50 80")
FUENTE = "/Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"
PAGINA = "/MediaBox [0 0 1000 1000]"


def n(x):
    return ("%.4f" % x).rstrip("0").rstrip(".") or "0"


def color(r):
    return "%s %s %s RG %s %s %s rg" % tuple(n(r.random()) for _ in range(6))


def rejilla(r):
    """Muchos `re` bajo una matriz girada, con un grosor de cada clase."""
    # Con sus lados a un lado y a otro de cada umbral: 1/4 de subcelda (trazo como eje) y 0,08 px de radio (esquina).
    ancho = r.choice((.002, .02, .045, .052, .057, .062, .068, .15, .165, .5, 1, 2.5, 6, 14))
    union = r.choice((0, 0, 1, 2))
    paso = r.choice((3, 7, 23, 61))
    lado = paso * r.choice((.4, .7, .95))
    x0, y0 = r.uniform(-60, 500), r.uniform(-60, 500)
    ops = [color(r), "q %s cm %s w %d j" % (r.choice(MATRICES), n(ancho), union)]
    # Un rectángulo degenerado saca la rejilla entera al trazador general: solo en algunas.
    raras = r.random() < .2
    # La rejilla se lee como tal: todos los de una fila, a la misma altura, y las filas sin solaparse.
    alto = [lado * r.choice((1, .5, 1.05)) for _ in range(18)]
    for i in range(r.randrange(20, 300)):
        w, h = lado * r.choice((1, 1, .6)), alto[i // 17]
        if raras and r.random() < .06:
            w, h = r.choice(((.1, .1), (0, 9), (-12, 8), (.05, 30), (900, .3)))
        ops.append("%s %s %s %s re" % (n(x0 + i % 17 * paso), n(y0 + i // 17 * paso), n(w), n(h)))
    if raras and r.random() < .25:
        ops.append("-100000000000000000 20 200000000000000000 40 re")
    return " ".join(ops) + " S Q"


def motas(r):
    """Anillos menores que una subcelda."""
    ops = [color(r), "q %s cm .04 w" % r.choice(MATRICES)]
    for _ in range(60):
        ops.append("%s %s .03 .05 re" % (n(r.uniform(0, 700)), n(r.uniform(0, 700))))
    return " ".join(ops) + " S Q"


def letras(r):
    """Texto de menos de 1,2 px de em con matriz girada: rótulos (menos de 0,15) y letra con rejilla."""
    tam = r.choice((.05, .1, .14, .16, .22, .3, .5, .8, 1.1, 1.19))
    ops = [color(r), "q %s cm BT /F1 %s Tf" % (r.choice(MATRICES), n(tam))]
    for _ in range(r.randrange(3, 25)):
        texto = "".join(r.choice("abcdefgHIJKLMW .,;0123456789") for _ in range(r.randrange(1, 90)))
        x, y = r.uniform(-20, 900), r.uniform(-20, 900)
        estira = r.choice(("1 0 0 1", "1 0 0 1", "1.3 0 0 .5", "1 0 .3 1", "0 1 -1 0"))
        ops.append("%s %s %s Tm (%s) Tj" % (estira, n(x), n(y), texto))
    return " ".join(ops) + " ET Q"


def curvas(r):
    """Trazos cortos con curvas y guiones, muchos encima unos de otros y hasta más allá del borde derecho."""
    ops = [color(r)]
    for _ in range(r.randrange(2, 9)):
        ox, oy = r.choice((r.uniform(0, 700), r.uniform(880, 990))), r.uniform(0, 900)
        ops.append("q %s w %d J %d j" % (n(r.choice((.8, 3, 9, 25, 57.6))), r.randrange(3), r.randrange(3)))
        if r.random() < .7:
            ops.append("[%s %s] %s d" % (n(r.uniform(.5, 12)), n(r.uniform(.3, 5)), n(r.uniform(0, 8))))
        p = lambda: "%s %s" % (n(ox + r.uniform(0, 280)), n(oy + r.uniform(0, 200)))
        ops.append("%s m" % p())
        for _ in range(r.randrange(1, 7)):
            ops.append(r.choice(("%s %s %s c" % (p(), p(), p()), "%s l" % p())))
        ops.append(r.choice(("S", "h S", "S")))
        ops.append("Q")
    return " ".join(ops)


def repaso(r):
    """Muchas aristas por fila: rectas casi horizontales que se repasan, con guiones."""
    y = r.uniform(20, 900)
    ops = [color(r), "q 3 w 1 J 1 j [1 1] 0 d %s %s m" % ("700", n(y))]
    for i in range(14):
        ops.append("%s %s l" % ("1010" if i % 2 == 0 else "700", n(y + i * r.choice((.05, .4)))))
    return " ".join(ops) + " S Q"


def abiertas(r):
    """Rellenos con muchas aristas que siguen más allá del borde derecho."""
    ops = [color(r)]
    y = r.uniform(0, 900)
    for i in range(r.choice((3, 40, 200))):
        ops.append("%s %s %s 6.3 re" % (n(940 + i % 17 * .9), n(y + i % 7 * .31), n(300)))
    return " ".join(ops) + r.choice((" f", " f*"))


HACE = (rejilla, rejilla, rejilla, motas, letras, letras, curvas, curvas, repaso, abiertas)


def contenido(r):
    ops = ["1 1 1 rg 0 0 1000 1000 re f"]
    for _ in range(r.randrange(3, 14)):
        ops.append(r.choice(HACE)(r))
    return "\n".join(ops) + "\n"


def estropea(r, texto):
    datos = bytearray(texto.encode())
    if r.random() < .5:
        return bytes(datos[: r.randrange(len(datos) // 4, len(datos))])
    for _ in range(r.choice((1, 3, 12))):
        i = r.randrange(len(datos))
        datos[i] = r.choice(b" 0123456789.-qQmlcSfre()[]wdjJTmjBE/")
    return bytes(datos)


def enorme(r):
    """Un solo trazado girado de tantos rectángulos que lo leído se guarda a 8 bytes por rectángulo."""
    # Más de 512 KiB, un bloque del lector general: el trazado se parte y lo ya leído se guarda aparte.
    filas = ["%d %s 4 4 re" % (i % 150 * 6, n(i // 150 * 4.5)) for i in range(40000)]
    return "1 1 1 rg 0 0 1000 1000 re f q %s cm .6 w 0 0 0 RG\n%s\nS Q\n" % (r.choice(MATRICES), "\n".join(filas))


def muchas(r):
    """Más de 20.000 operaciones: la página va por las bandas de subpíxeles sin pasar por el flujo."""
    ops = ["1 1 1 rg 0 0 1000 1000 re f"]
    for _ in range(12):
        ops.append(rejilla(r))
        ops.append(letras(r))
    matriz = r.choice(MATRICES)
    for i in range(21000):
        ops.append("q %s cm %s %s 2 2 re f Q" % (matriz, n(i % 140 * 5), n(i // 140 * 5)))
    return "\n".join(ops) + "\n"


def main():
    args = sys.argv[1:]
    opciones = {"--semilla": "1", "--casos": "36", "--guardar": ""}
    for name in opciones:
        if name in args:
            at = args.index(name)
            opciones[name] = args[at + 1]
            del args[at : at + 2]
    if len(args) != 2:
        sys.exit(__doc__)
    blood, rust = (os.path.abspath(a) for a in args)
    started = time.time()
    semilla = int(opciones["--semilla"])
    r = random.Random(semilla)
    tmp = opciones["--guardar"] or tempfile.mkdtemp(prefix="girado.")
    os.makedirs(tmp, exist_ok=True)
    lineas, nombres = [], []

    def pdf(nombre, texto):
        path = os.path.join(tmp, nombre + ".pdf")
        flujo.Pdf([flujo.comprime(texto, 1)], PAGINA, FUENTE).escribe(path)
        return path

    def caso(nombre, path, lado, modo, hilos, bloque=524288):
        lineas.append("\t".join(map(str, (path, 1, lado, modo, hilos, 0, 0, 0, 0, 0, bloque, 8 * flujo.MEGA))))
        nombres.append("%s lado %d modo %s hilos %d bloque %d" % (nombre, lado, modo, hilos, bloque))

    for k in range(int(opciones["--casos"])):
        texto = contenido(r)
        path = pdf("g%d" % k, texto)
        lado = (1008, 992, 420)[k % 3]
        caso("generado %d" % k, path, lado, "g", 1)
        caso("generado %d" % k, path, lado, "d", (2, 8)[k % 2], (900, 5000, 524288)[k % 3])
        if k % 3 == 0:
            path = pdf("m%d" % k, "")
            flujo.Pdf([flujo.comprime(estropea(r, texto), 1)], PAGINA, FUENTE).escribe(path)
            caso("alterado %d" % k, path, lado, "g", 1)
            caso("alterado %d" % k, path, lado, "d", 1, 2000)
    path = pdf("enorme", enorme(r))
    caso("enorme", path, 1008, "g", 1)
    # El lector directo sí parte en bloques pequeños: aquí lo leído se guarda a 8 bytes por rectángulo.
    for hilos in (1, 8):
        caso("enorme", path, 1008, "d", hilos, 40000)
    abismo = os.path.join(ARENA, "singularidad_abismo.pdf")
    if os.path.exists(abismo):
        caso("abismo", abismo, 500, "p", 0)

    fallos, rutas = [], collections.Counter()
    try:
        lista = os.path.join(tmp, "casos.txt")
        with open(lista, "w") as f:
            f.write("".join(x + "\n" for x in lineas))
        hecho = subprocess.run([rust, "flujo", lista], capture_output=True, env=flujo.entorno(), timeout=600)
        esperado = flujo.parte(hecho.stdout)
        cuentas = [0] * len(CUENTAS)
        for linea in hecho.stderr.decode(errors="replace").split("\n"):
            if linea.startswith("CUENTAS "):
                cuentas = [int(x) for x in linea.split()[1:]]
        dado = flujo.corre(blood, lineas, tmp, flujo.entorno())
        if len(esperado) != len(lineas):
            fallos.append("la referencia da %d respuestas de %d: %r" % (len(esperado), len(lineas), hecho.stderr[-200:]))
        for nombre, a, b in zip(nombres, esperado, dado):
            rutas[a.split(b" ", 1)[0].decode()] += 1
            # Con varios hilos, cuántos bloques repite el directo depende de cómo se reparten (`stream.rs`, que no es
            # de aquí): se compara la imagen.
            if int(lineas[rutas.total() - 1].split("\t")[4]) > 1:
                a, b = (re.sub(rb" repetidos=\d+", b"", x, count=1) for x in (a, b))
            if a != b:
                fallos.append("%s: %s" % (nombre, flujo.distinto(a, b)))

        # El dibujo sin flujo, por la orden `fastr`.
        lote = []
        for k in range(2):
            lote.append(("muchas %d" % k, "pdf\t%s\t1\t%d" % (pdf("muchas%d" % k, muchas(r)), (1008, 420)[k])))
        respuestas = fastr.rust_lado(rust, tmp, lote)
        with open(os.path.join(tmp, "rust.out.err"), "rb") as f:
            for linea in f.read().decode(errors="replace").split("\n"):
                if linea.startswith("CUENTAS "):
                    cuentas = [x + int(y) for x, y in zip(cuentas, linea.split()[1:])]
        vias = [x[0] for x in respuestas]
        for hilos in ("1", None):
            muertes = []
            for (nombre, _), (ruta, _, full, general, _), (bf, bg) in zip(lote, respuestas, fastr.blood_lado(blood, tmp, lote, respuestas, hilos, muertes)):
                if bf != full or bg != general:
                    fallos.append("%s (%s hilos): render %s; general %s" % (nombre, hilos or "todos", "igual" if bf == full else fastr.distinto(full, bf), "igual" if bg == general else fastr.distinto(general, bg)))
            fallos += ["muerte: %r" % (m,) for m in muertes]

        print("girado: %d casos en flujo (%s) y %d sin flujo (%s); diferencias %d; %.0f s"
              % (len(lineas), ", ".join("%s %d" % x for x in sorted(rutas.items())), len(lote), ", ".join(vias), len(fallos), time.time() - started))
        print("veces que Rust toma cada camino:", ", ".join("%s %d" % x for x in zip(CUENTAS, cuentas)))
        for nombre, veces in zip(CUENTAS, cuentas):
            if not veces:
                fallos.append("los casos no toman el camino «%s»" % nombre)
        for texto in fallos[:25]:
            print("FALLO " + texto[:400])
    finally:
        if not opciones["--guardar"]:
            shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
