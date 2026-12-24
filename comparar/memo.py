"""Compara el camino memorizado de Blood con el de Rust: bytes de la imagen o texto del error.

    python3 -I comparar/memo.py BLOOD REFERENCIA [--casos N] [--desde N] [--familia K] [--solo TEXTO]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-fastr`. Rust genera cada escena, la vuelca, la
dibuja y dice qué camino coge; Blood dibuja el volcado con 1, 2 y todos los hilos. Las escenas (`referencia-fastr/src/memo.rs`)
son las de las pruebas de Rust con los números al azar: cadenas de grupos repetidos, mosaicos, páginas por tramos y muchas
que fallan por poco una condición. Cuentan todas: las que Rust deja a otro camino ya portado también tienen que salir
iguales. A ellas se suman las páginas `singularidad_*` del corpus, enteras, y la pequeña también truncada y alterada. Los temporales se borran
al acabar.

Sin opciones son 120 escenas y las páginas, alrededor de un minuto en una máquina libre. `--desde` empieza en otra semilla y
`--familia` deja solo las de resto K entre 8, que son de una misma clase (5, puntos; 7, tramos). Dice cuántas imágenes de cada
parte del camino son de un solo color: ésas casi no prueban nada.
"""
import collections
import importlib.util
import os
import random
import re
import shutil
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("fastr", os.path.join(AQUI, "fastr.py"))
fastr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fastr)

CLASES = ("memo-nodos", "memo-piramide", "memo-puntos", "memo-tramos")
PAGINAS = ("singularidad_fractal.pdf", "singularidad_infinito.pdf")
LADOS = (64, 131, 420)


def opcion(name, value):
    if name not in sys.argv:
        return value
    at = sys.argv.index(name)
    value = sys.argv[at + 1]
    del sys.argv[at : at + 2]
    return value


def cambiado(data, rng):
    """Otra cifra en una a tres matrices, cajas, alfas o coordenadas de los diccionarios: el archivo se sigue abriendo."""
    fuera = re.sub(rb"stream\r?\n.*?endstream", lambda m: b" " * len(m[0]), data, flags=re.S)
    sitios = [
        m.start(1) + d.start()
        for m in re.finditer(rb"/(?:Matrix|BBox|Coords|Domain|Extend|CA|ca|N|C0|C1)\s*(\[[^\]%]*\]|[\d.]+)", fuera)
        for d in re.finditer(rb"\d", m[1])
    ]
    data = bytearray(data)
    for at in rng.sample(sitios, rng.choice((1, 1, 2, 3))):
        data[at] = rng.choice(b"0123456789")
    return bytes(data)


def lisa(respuesta):
    """La imagen es de un solo color: que salga igual no prueba casi nada."""
    if respuesta[:1] != b"I":
        return True
    rgb = respuesta[respuesta.index(b"\n") + 1 :]
    return rgb == rgb[:3] * (len(rgb) // 3)


def casos(tmp, desde, cuantos):
    out = []
    rng = random.Random(desde)
    for name in PAGINAS:
        path = os.path.join(fastr.CORPUS, name)
        if not os.path.exists(path):
            continue
        for lado in LADOS:
            out.append(("%s %d" % (name, lado), "memo-pdf\t%s\t1\t%d" % (path, lado)))
        if os.path.getsize(path) > 1 << 20:
            continue  # la grande pasa de 300 MB: cada copia alterada costaría más que todo lo demás
        with open(path, "rb") as f:
            data = f.read()
        for k in range(30):
            if k < 3:
                malo = data[: int(len(data) * rng.choice((0.3, 0.6, 0.9, 0.99)))]
            elif k < 6:
                malo = fastr.corrompido(data, rng)
            else:
                malo = cambiado(data, rng)
            otra = os.path.join(tmp, "mut%d.%s" % (k, name))
            with open(otra, "wb") as f:
                f.write(malo)
            out.append(("alterado %d de %s" % (k, name), "memo-pdf\t%s\t1\t%d" % (otra, 48)))
    for seed in range(desde, desde + cuantos):
        out.append(("memo %d" % seed, "memo\t%d" % seed))
    return out


def main():
    cuantos, desde, solo = int(opcion("--casos", 120)), int(opcion("--desde", 1)), opcion("--solo", "")
    familia = opcion("--familia", "")
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    blood, rust = (os.path.abspath(a) for a in sys.argv[1:])
    started = time.time()
    tmp = tempfile.mkdtemp(prefix="memo.")
    rutas, clases, lisas, saltos, pendientes = (collections.Counter() for _ in range(5))
    comparados = 0
    fallos = []
    try:
        todos = [c for c in casos(tmp, desde, cuantos) if solo in c[0] and (not familia or c[1].startswith("memo\t") and int(c[0].split()[1]) % 8 == int(familia))]
        for at in range(0, len(todos), fastr.LOTE):
            lote = todos[at : at + fastr.LOTE]
            esperado = fastr.rust_lado(rust, tmp, lote)
            for (nombre, _), (ruta, rasgos, full, _, _) in zip(lote, esperado):
                if ruta.startswith("skip"):
                    saltos[ruta[5:][:70]] += 1
                    continue
                rutas[ruta] += 1
                propias = [r for r in rasgos if r in CLASES]
                clases.update(propias)
                if lisa(full):
                    lisas.update(propias)
                if ruta != "memo" and ruta not in fastr.PORTADAS:
                    pendientes[ruta] += 1
            for hilos in fastr.HILOS:
                dado = fastr.blood_lado(blood, tmp, lote, esperado, hilos, fallos, "memo")
                for caso, (ruta, rasgos, full, _, _), (bf, _) in zip(lote, esperado, dado):
                    if ruta.startswith("skip") or bf == b"trampa" or (ruta != "memo" and ruta not in fastr.PORTADAS):
                        continue
                    comparados += hilos == fastr.HILOS[0]
                    if bf != full:
                        clase = " ".join(r for r in rasgos if r in CLASES) or ruta
                        fallos.append((caso, hilos, "%s: %s" % (clase, fastr.distinto(full, bf))))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    nombres = "/".join(h or "todos" for h in fastr.HILOS)
    print("casos %d (saltados %d): comparados %d con %s hilos; diferencias y trampas %d; %.0f s"
          % (len(todos), sum(saltos.values()), comparados, nombres, len(fallos), time.time() - started))
    print("ruta de Rust:", ", ".join("%s %d" % kv for kv in rutas.most_common()))
    print("dentro del camino memorizado:", ", ".join("%s %d (%d de un solo color)" % (c, clases[c], lisas[c]) for c in CLASES))
    if pendientes:
        print("rutas de Rust sin portar, no comparadas:", ", ".join("%s %d" % kv for kv in pendientes.items()))
    print("saltados:", "; ".join("%d × %s" % (n, t) for t, n in saltos.most_common(12)))
    for (nombre, _), hilos, what in fallos[:40]:
        print("DISTINTO %s (%s hilos): %s" % (nombre, hilos or "todos", what))
    if any(clases[c] == lisas[c] for c in CLASES) and not solo:
        print("AVISO: alguna parte del camino memorizado no ha salido con dibujo en la muestra")
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
