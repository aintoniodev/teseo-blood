"""Compara el camino rápido de Blood con el de Rust: bytes de la imagen o texto del error.

    python3 -I comparar/fastr.py BLOOD REFERENCIA [--todo] [--capas] [--nido] [--solo TEXTO] [--parte K/N]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-fastr`. Rust prepara cada escena, la vuelca
y la dibuja de dos formas: con `fast::render` y solo por el camino general. Blood dibuja el volcado de las dos, con 1, 2 y
todos los hilos. Cuando Rust coge una aceleración que aún no está portada, la primera respuesta queda pendiente, contada
con el nombre de la aceleración, y se compara igualmente la segunda.

Las entradas son páginas del corpus de la arena a dos tamaños (solo se leen), copias truncadas y alteradas de algunas y
escenas generadas, muchas no válidas. `tabla` son axiales y radiales con tabla de color y `pareja`, rellenos y trazos
translúcidos en grupo knockout; sus señas cuentan cada camino (`--solo tabla`, `--solo pareja`). `img`, `mat`, `exa` (en modo exacto) y `big` son las imágenes Flate: páginas enteras, `materialize` con
topes pequeños y los topes de verdad; con un hilo se comparan con Rust también con un hilo, que infla en serie y da
otros textos de error. Sin más es una muestra de alrededor de un minuto en un equipo libre. `--todo` recorre todas las páginas
del corpus y muchas más escenas; `--parte K/N` hace una de cada `N`, para repartirlo. `--solo` deja los casos cuyo nombre
contiene el texto. `--nido` deja solo los mosaicos anidados: `babel` (el de hoy y otras semillas si está el generador de
la arena en `TESEO_ARENA`), copias cortadas y alteradas, las escenas `nest`/`nestx` y las de celdas con figuras
(`figs SEMILLA`, `figx N`, `figt N`); sus señas cuentan los casos que llegan a cada rama. `--capas` deja solo las páginas de `layers` (`capas SEMILLA`), y muchas más que la muestra: un minuto
largo en un equipo libre; sus señas cuentan los casos de cada rama. `TESEO_CORPUS` cambia la carpeta. Los temporales se borran al acabar.
"""
import collections
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import zlib

CORPUS = os.environ.get("TESEO_CORPUS", "/tmp/teseo-blood/arena/pdf-arena/out")
CARPETAS = ("conforme", "hostil", "reales")
# Rust tarda minutos.
LENTOS = ("hostil/diccionario_ancho.pdf",)
LADOS, LADOS_TODO = (110, 420), (200, 992)
HILOS = ("1", "2", None)
LOTE = 40
# Los caminos de Rust que Blood ya tiene: ahí `render` tiene que salir igual. Se añade cada aceleración al conectarla.
PORTADAS = ("general", "knockout", "density", "mandelbrot", "hatch", "stream_image", "nest", "mesh", "subpixel_simple", "subpixel", "shrink", "memo", "layers")
# Mínimo de casos por cada forma de rescatar una imagen cortada (las marca `build.rs` en la copia de `stream_image.rs`).
CORTADAS = {"cortada-reducida": 10, "cortada-reducida-gris": 3, "cortada-memoria": 10, "cortada-memoria-gris": 3, "cortada-sin-sitio": 5,
            "exacto-cortada-memoria": 10, "exacto-cortada-memoria-gris": 3}
# Páginas del corpus que Rust dibuja con `stream_image`.
FLATE_REALES = ("issue11931.pdf", "perf_structure_shared_resources.pdf", "perf_structure_transfer_functions.pdf")
# Semillas de `nest` que Rust tarda de 3 a más de 20 s en dibujar (celdas anidadas sin modelo, que se pintan una a una, o
# knockout exacto): no cubren nada que no cubran las demás.
NEST_LENTAS = (6, 11, 26, 84, 88, 104, 125, 198)
# Lo mismo con las semillas de `figs` hasta 200: de 2 s de procesador a varios minutos en el camino general de Rust.
FIGS_LENTAS = (1, 3, 9, 16, 18, 24, 28, 32, 34, 36, 42, 43, 46, 52, 56, 58, 60, 61, 63, 76, 82, 85, 92, 95, 99, 101,
               113, 120, 121, 131, 137, 144, 150, 162, 173, 175, 186, 193)
# Escenas de `figt` que gastan cada presupuesto: el de formas, el de cortes, el de trapecios, el del píxel y su tramo,
# y el de la textura.
FIGT_TOPES = (0, 1, 60034, 306100020, 7070025)


def corrompido(data, rng):
    """Cambia bytes dentro de los flujos, para que el archivo se siga abriendo; si no los hay, en cualquier sitio."""
    data = bytearray(data)
    flujos = []
    at = data.find(b"stream")
    while at >= 0:
        end = data.find(b"endstream", at + 6)
        if end < 0:
            break
        if end - at > 12:
            flujos.append((at + 8, end - 1))
        at = data.find(b"stream", end + 9)
    for _ in range(rng.choice((1, 2, 8, 40))):
        a, b = rng.choice(flujos) if flujos else (0, len(data))
        i = rng.randrange(a, b)
        data[i] = rng.choice((0, 32, 48, 57, data[i] ^ 1 << rng.randrange(8)))
    return bytes(data)



def corpus():
    out = []
    for carpeta in CARPETAS:
        for d, _, names in os.walk(os.path.join(CORPUS, carpeta)):
            out += [os.path.relpath(os.path.join(d, n), CORPUS) for n in names if n.lower().endswith(".pdf")]
    return sorted(p for p in out if p not in LENTOS)


def paginas(rust, tmp, archivos):
    """Las páginas de cada archivo, según Rust; al menos una, para que los que no abren cuenten como saltados."""
    lista = os.path.join(tmp, "archivos.txt")
    with open(lista, "w") as f:
        f.write("".join(os.path.join(CORPUS, rel) + "\n" for rel in archivos))
    dadas = subprocess.run([rust, "pages", lista], stdout=subprocess.PIPE, check=True).stdout.split()
    return [max(1, int(n)) for n in dadas]


def casos_capas(n):
    return [("capas %d" % seed, "capas\t%d" % seed) for seed in range(1, n + 1)]


def casos(rust, tmp, todo):
    """(nombre, línea de caso) de cada entrada."""
    rng = random.Random(1)
    out = []
    archivos = corpus()
    if todo:
        for rel, n in zip(archivos, paginas(rust, tmp, archivos)):
            path = os.path.join(CORPUS, rel)
            for page in range(1, n + 1):
                for lado in LADOS_TODO:
                    out.append(("%s p%d %d" % (rel, page, lado), "pdf\t%s\t%d\t%d" % (path, page, lado)))
    else:
        reales = [a for a in archivos if a.startswith("reales")]
        otros = [a for a in archivos if not a.startswith("reales")]
        for i, rel in enumerate(otros[::11] + reales[::37]):
            for lado in LADOS:
                out.append(("%s p1 %d" % (rel, lado), "pdf\t%s\t1\t%d" % (os.path.join(CORPUS, rel), lado)))
    chicas = [a for a in archivos if os.path.getsize(os.path.join(CORPUS, a)) < 100000]
    for k in range(400 if todo else 20):
        rel = chicas[k * 37 % len(chicas)]
        with open(os.path.join(CORPUS, rel), "rb") as f:
            data = f.read()
        data = data[: int(len(data) * rng.choice((0.3, 0.6, 0.9, 0.99)))] if k % 4 == 0 else corrompido(data, rng)
        path = os.path.join(tmp, "mut%d.pdf" % k)
        with open(path, "wb") as f:
            f.write(data)
        out.append(("alterado %d de %s" % (k, rel), "pdf\t%s\t1\t%d" % (path, LADOS[0])))
    for seed in range(1, 6001 if todo else 151):
        out.append(("gen %d" % seed, "gen\t%d" % seed))
    for seed in range(1, 2001 if todo else 51):
        out.append(("wide %d" % seed, "wide\t%d" % seed))
    for n in range(0, 31, 1 if todo else 5):
        out.append(("fold %d" % n, "fold\t%d" % n))
    for n in range(60):
        out.append(("limit %d" % n, "limit\t%d" % n))
    # La página de tramas: ninguna de las carpetas tiene otra que tome la ruta `hatch`.
    guiones = os.path.join(CORPUS, "singularidad_guiones.pdf")
    if os.path.exists(guiones):
        for lado in LADOS + LADOS_TODO:
            out.append(("singularidad_guiones a %d" % lado, "pdf\t%s\t1\t%d" % (guiones, lado)))
    # Imágenes Flate (`stream_image`): páginas, `materialize` con topes pequeños y los topes de verdad.
    for seed in range(1, 6001 if todo else 201):
        out.append(("img %d" % seed, "img\t%d" % seed))
    for seed in range(1, 6001 if todo else 201):
        out.append(("mat %d" % seed, "mat\t%d" % seed))
    for seed in range(1, 6001 if todo else 201):
        out.append(("exa %d" % seed, "exa\t%d" % seed))
    # Cada una tarda decenas de segundos: sin `--todo`, la que va a su recuadro y la cortada.
    for n in range(7) if todo else (2, 6):
        out.append(("big %d" % n, "big\t%d" % n))
    for name in FLATE_REALES:
        path = os.path.join(CORPUS, "reales/pdfjs/test/pdfs", name)
        if os.path.exists(path):
            out.append(("flate real %s" % name, "pdf\t%s\t1\t%d" % (path, LADOS[1])))
    # Mosaicos anidados: la página de la arena que los usa y escenas propias.
    babel = os.path.join(CORPUS, "singularidad_babel.pdf")
    if os.path.exists(babel):
        for page, lado in ((p, l) for p in (1, 2) for l in ((200, 500, 992, 1600) if todo else (110, 420))):
            out.append(("babel p%d %d" % (page, lado), "pdf\t%s\t%d\t%d" % (babel, page, lado)))
    for n in range(60):
        out.append(("nestx %d" % n, "nestx\t%d" % n))
    for seed in range(1, 6001 if todo else 201):
        if todo or seed not in NEST_LENTAS:
            out.append(("nest %d" % seed, "nest\t%d" % seed))
    # La tabla de color de axiales y radiales, y los `B` translúcidos por bandas.
    for seed in range(1, 6001 if todo else 301):
        out.append(("tabla %d" % seed, "tabla\t%d" % seed))
    for seed in range(1, 3001 if todo else 101):
        out.append(("tabla-cmyk %d" % seed, "tabla-cmyk\t%d" % seed))
    for seed in range(1, 6001 if todo else 301):
        out.append(("pareja %d" % seed, "pareja\t%d" % seed))
    # El camino de subpíxeles: los 16 temas de `sub.rs`, unas 20.000 operaciones cada uno.
    # De entrada, dos rondas de temas, los 16 rechazos y los cinco lados del umbral.
    subs = list(range(640)) if todo else sorted(set(range(32)) | {10 + 16 * k for k in range(16)} | {14 + 16 * k for k in range(5)})
    for n in subs:
        out.append(("sub %d" % n, "sub\t%d" % n))
    for name in ("motas_colores", "contenidos_miles", "puntos_grosor"):
        for lado in (500, 992):
            path = os.path.join(CORPUS, "hostil", name + ".pdf")
            if os.path.exists(path):
                out.append(("hostil/%s.pdf p1 %d" % (name, lado), "pdf\t%s\t1\t%d" % (path, lado)))
    return out + casos_capas(6000 if todo else 200)


ARENA = os.environ.get("TESEO_ARENA", "/tmp/teseo-blood/arena/pdf-arena")
SEMILLAS_BABEL = (5, 101, 31337)


def cifras_cambiadas(data, rng):
    """Cambia cifras dentro de los flujos Flate sin mover nada del archivo: el flujo nuevo cabe en el sitio del viejo."""
    out = bytearray(data)
    flujos = []
    at = data.find(b"stream\n")
    while at >= 0:
        end = data.find(b"endstream", at)
        if end < 0:
            break
        try:
            d = zlib.decompressobj()
            plain = d.decompress(data[at + 7 : end])
            if d.eof:
                flujos.append((at + 7, end - at - 7 - len(d.unused_data), plain))
        except zlib.error:
            pass
        at = data.find(b"stream\n", end + 9)
    for start, room, plain in rng.sample(flujos, min(len(flujos), rng.choice((1, 3, 12)))):
        for _ in range(20):
            text = bytearray(plain)
            digits = [i for i, c in enumerate(text) if 48 <= c <= 57]
            if not digits:
                break
            for i in rng.sample(digits, min(len(digits), rng.choice((1, 2, 6)))):
                text[i] = rng.choice(b"0123456789")
            packed = zlib.compress(bytes(text), 9)
            if len(packed) <= room:
                out[start : start + room] = packed.ljust(room, b"\0")
                break
    return bytes(out)


def casos_nido(tmp, todo):
    """Los casos de `--nido`."""
    rng = random.Random(7)
    out = []
    babeles = []
    for path in (os.path.join(ARENA, "out", "singularidad_babel.pdf"), os.path.join(CORPUS, "singularidad_babel.pdf")):
        if os.path.exists(path):
            babeles.append(path)
    generador = os.path.join(ARENA, "generar.py")
    python = os.path.join(ARENA, "..", "venv", "bin", "python")
    if os.path.exists(generador) and os.path.exists(python):
        for semilla in SEMILLAS_BABEL:
            carpeta = os.path.join(tmp, "s%d" % semilla)
            subprocess.run([python, "-I", "generar.py", "babel", "--semilla", str(semilla), "--out", carpeta],
                           cwd=ARENA, stdout=subprocess.DEVNULL, check=True)
            babeles.append(os.path.join(carpeta, "singularidad_babel.pdf"))
    for k, path in enumerate(babeles):
        for page in (1, 2):
            for lado in ((200, 500, 992, 1008, 1600) if todo or k == 0 else (110, 420)):
                out.append(("babel %d p%d %d" % (k, page, lado), "pdf\t%s\t%d\t%d" % (path, page, lado)))
    for k in range(60 if todo else 24):
        with open(babeles[k % len(babeles)], "rb") as f:
            data = f.read()
        if k % 4 == 0:
            data = data[: int(len(data) * rng.choice((0.5, 0.9, 0.99, 0.999)))]
        elif k % 4 == 1:
            data = corrompido(data, rng)
        else:
            data = cifras_cambiadas(data, rng)
        path = os.path.join(tmp, "babel_mut%d.pdf" % k)
        with open(path, "wb") as f:
            f.write(data)
        out.append(("babel alterado %d" % k, "pdf\t%s\t%d\t%d" % (path, 1 + k % 2, 420)))
    for n in range(24):
        out.append(("figx %d" % n, "figx\t%d" % n))
    for n in FIGT_TOPES:
        out.append(("figt %d" % n, "figt\t%d" % n))
    for seed in range(1, 1501 if todo else 201):
        if todo or seed not in FIGS_LENTAS:
            out.append(("figs %d" % seed, "figs\t%d" % seed))
    for n in range(60):
        out.append(("nestx %d" % n, "nestx\t%d" % n))
    for seed in range(1, 6001 if todo else 101):
        if todo or seed not in NEST_LENTAS:
            out.append(("nest %d" % seed, "nest\t%d" % seed))
    return out


def registros(path):
    with open(path, "rb") as f:
        data = f.read()
    out = []
    at = 0
    while at + 8 <= len(data):
        n = int.from_bytes(data[at : at + 8], "little")
        if at + 8 + n > len(data):
            break
        out.append(data[at + 8 : at + 8 + n])
        at += 8 + n
    return out


def corre(cmd, out, env, paciencia):
    """Ejecuta con la salida en `out`; mata el proceso si pasa `paciencia` segundos sin escribir nada."""
    with open(out, "wb") as o, open(out + ".err", "wb") as e:
        p = subprocess.Popen(cmd, stdout=o, stderr=e, env=env)
        last, size = time.time(), -1
        while p.poll() is None:
            time.sleep(0.01)
            now = os.path.getsize(out)
            if now != size:
                size, last = now, time.time()
            elif time.time() - last > paciencia:
                p.kill()
                p.wait()
                return "colgado"
    return p.returncode


def rust_lado(rust, tmp, lote, hilos=None):
    """(ruta, rasgos, completa, general, volcado) de cada caso. El que cuelgue o tumbe a Rust sale como saltado."""
    out = []
    while len(out) < len(lote):
        lista, tsd, resp = (os.path.join(tmp, n) for n in ("lista.txt", "rust.tsd", "rust.resp"))
        with open(lista, "w") as f:
            f.write("".join(line + "\n" for _, line in lote[len(out) :]))
        env = dict(os.environ, TESEO_THREADS=hilos) if hilos else dict(os.environ)
        code = corre([rust, lista, tsd, resp], os.path.join(tmp, "rust.out"), env, 60)
        with open(os.path.join(tmp, "rust.out"), "rb") as f:
            lineas = f.read().decode(errors="replace").split("\n")[:-1]
        volcados, respuestas = registros(tsd), registros(resp)
        n = min(len(lineas), len(volcados), len(respuestas) // 2)
        for i in range(n):
            words = lineas[i].split(" ")
            ruta = " ".join(words[1:2] + (words[3:] if words[1] == "skip" else []))
            out.append((ruta, [w for w in words[3:] if w], respuestas[2 * i], respuestas[2 * i + 1], volcados[i]))
        if len(out) < len(lote):
            out.append(("skip " + ("más de 60 s" if code == "colgado" else "proceso caído (%s)" % code), [], b"", b"", b""))
    return out


def blood_lado(blood, tmp, lote, esperado, hilos, fallos, modo="fastr"):
    """Las dos respuestas de cada caso. Una trampa o un cuelgue quedan como respuesta y como fallo."""
    respuestas = []
    env = dict(os.environ)
    env.pop("TESEO_THREADS", None)
    if hilos:
        env["TESEO_THREADS"] = hilos
    while len(respuestas) < len(esperado):
        tsd, out = os.path.join(tmp, "blood%s.tsd" % hilos), os.path.join(tmp, "blood%s.out" % hilos)
        with open(tsd, "wb") as f:
            for e in esperado[len(respuestas) :]:
                f.write(len(e[4]).to_bytes(8, "little") + e[4])
        code = corre([blood, modo, tsd], out, env, 180)
        dadas = registros(out)
        respuestas += list(zip(dadas[::2], dadas[1::2]))
        if len(respuestas) < len(esperado):
            with open(out + ".err", "rb") as f:
                err = f.read()[-400:]
            fallos.append((lote[len(respuestas)], hilos, "colgado" if code == "colgado" else "salida %s: %r" % (code, err)))
            respuestas.append((b"trampa", b"trampa"))
        os.remove(tsd)
    return respuestas


def distinto(r, b):
    """Qué cambia entre dos respuestas."""
    if r[:1] != b"I" or b[:1] != b"I" or len(r) != len(b):
        return "rust %r blood %r" % (r[:90], b[:90])
    cab = r.index(b"\n") + 1
    ancho = int(r.split(b" ")[1])
    malos = [i for i in range(cab, len(r)) if r[i] != b[i]]
    peor = max(abs(r[i] - b[i]) for i in malos)
    y, x = divmod((malos[0] - cab) // 3, ancho)
    return "%d bytes, hasta %d, el primero en x=%d y=%d: rust %d blood %d" % (len(malos), peor, x, y, r[malos[0]], b[malos[0]])


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    todo = "--todo" in sys.argv
    capas = "--capas" in sys.argv
    nido = "--nido" in sys.argv
    opciones = {}
    for name in ("--solo", "--parte"):
        if name in sys.argv:
            opciones[name] = sys.argv[sys.argv.index(name) + 1]
            args.remove(opciones[name])
    if len(args) != 2:
        sys.exit(__doc__)
    blood, rust = (os.path.abspath(a) for a in args)
    started = time.time()
    tmp = tempfile.mkdtemp(prefix="fastr.")
    rutas, rasgos, saltos, motivos = (collections.Counter() for _ in range(4))
    iguales = collections.Counter()
    fallos = []
    try:
        if nido:
            elegidos = casos_nido(tmp, todo)
        else:
            elegidos = casos_capas(20000 if todo else 600) if capas else casos(rust, tmp, todo)
        todos = [c for c in elegidos if opciones.get("--solo", "") in c[0]]
        if "--parte" in opciones:
            k, n = map(int, opciones["--parte"].split("/"))
            todos = todos[k - 1 :: n]
        for at in range(0, len(todos), LOTE):
            lote = todos[at : at + LOTE]
            esperado = rust_lado(rust, tmp, lote)
            for (ruta, seen, _, _, _) in esperado:
                if ruta.startswith("skip"):
                    saltos[ruta[5:][:70]] += 1
                else:
                    rutas[ruta] += 1
                    rasgos.update(seen)
            # Con un hilo Rust infla en serie y sus textos de error son otros: las imágenes se le piden también así.
            imagenes = [i for i, (_, line) in enumerate(lote) if line.split("\t")[0] in ("img", "mat", "big", "exa")]
            serie = list(esperado)
            if imagenes:
                for i, dado in zip(imagenes, rust_lado(rust, tmp, [lote[i] for i in imagenes], "1")):
                    serie[i] = dado
            for hilos in HILOS:
                dado = blood_lado(blood, tmp, lote, esperado, hilos, fallos)
                for caso, (ruta, _, full, general, _), (bf, bg) in zip(lote, serie if hilos == "1" else esperado, dado):
                    if ruta.startswith("skip") or ruta == "batch" or bf == b"trampa":
                        continue
                    pares = [("general", general, bg)]
                    if ruta in PORTADAS:
                        pares.append(("render", full, bf))
                    for cual, r, b in pares:
                        if r != b:
                            fallos.append((caso, hilos, "%s: %s" % (cual, distinto(r, b))))
                        elif hilos == HILOS[0]:
                            iguales[cual] += 1
                            if r[:1] == b"E" and cual == "general":
                                motivos[r[2:].decode(errors="replace")[:80]] += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    nombres = "/".join(h or "todos" for h in HILOS)
    print("casos %d (saltados %d): camino general igual en %d, `render` igual en %d, con %s hilos; diferencias y trampas %d; %.0f s"
          % (len(todos), sum(saltos.values()), iguales["general"], iguales["render"], nombres, len(fallos), time.time() - started))
    pendientes = {k: v for k, v in rutas.items() if k not in PORTADAS}
    print("ruta de Rust:", ", ".join("%s %d" % kv for kv in rutas.most_common()))
    print("`render` pendiente en %d casos: %s" % (sum(pendientes.values()), ", ".join("%s %d" % kv for kv in sorted(pendientes.items()))))
    print("llegan a cada rasgo (casos):", ", ".join("%s %d" % kv for kv in sorted(rasgos.items())))
    print("errores iguales:", "; ".join("%d × %s" % (n, t) for t, n in motivos.most_common()))
    print("saltados:", "; ".join("%d × %s" % (n, t) for t, n in saltos.most_common(12)))
    # Las imágenes cortadas: sin un mínimo por camino, la comparación no diría nada de ellos.
    pocos = [k for k, n in CORTADAS.items() if rasgos[k] < n] if not capas and not opciones else []
    if pocos:
        print("POCOS CASOS de", ", ".join("%s (%d)" % (k, rasgos[k]) for k in pocos))
    for (nombre, line), hilos, what in fallos[:40]:
        print("DISTINTO %s (%s hilos): %s" % (nombre, hilos or "todos", what))
    sys.exit(1 if fallos or pocos else 0)


if __name__ == "__main__":
    main()
