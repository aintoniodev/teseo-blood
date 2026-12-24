"""Compara el visor en Blood con el de Rust: mismo estado, mismos píxeles, mismos textos.

uso: python3 -I visor.py COMPARAR REFERENCIA VISOR_BLOOD VISOR_RUST [--todo] [--jobs 2] [--corpus DIR] [--semilla N]

COMPARAR y REFERENCIA son los de `comparar/` (orden `visor`, guiones de sucesos); VISOR_* son los programas enteros
(`--shot`, `--bench`, `--bench-search` y los argumentos). Sin `--todo` tarda alrededor de un minuto.
"""
import argparse, concurrent.futures as cf, os, random, re, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("comparar"); p.add_argument("referencia"); p.add_argument("blood"); p.add_argument("rust")
p.add_argument("--todo", action="store_true")
p.add_argument("--jobs", type=int, default=2)
p.add_argument("--corpus", default="/tmp/teseo-blood/arena/pdf-arena/out")
p.add_argument("--semilla", type=int, default=1)
a = p.parse_args()
for k in ("comparar", "referencia", "blood", "rust"):
    setattr(a, k, os.path.abspath(getattr(a, k)))
t0 = time.time()
R = random.Random(a.semilla)

CONSULTAS = ["a", "e", "de", "the", "1", "Te", "ó", "co", "A", "zzzz", "  ", "n d", "."]


# PDF de prueba.

def pdf(paginas, extra=b""):
    """paginas: (mediabox, contenido, claves de la página)."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    hijos = []
    for caja, contenido, claves in paginas:
        n = len(objs) + 1
        hijos.append(b"%d 0 R" % n)
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [%s] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R %s >>" % (caja, n + 1, claves))
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(contenido), contenido))
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(hijos), len(hijos))
    out = bytearray(b"%PDF-1.6\n")
    donde = []
    for i, o in enumerate(objs):
        donde.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i + 1, o)
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for d in donde:
        out += b"%010d 00000 n \n" % d
    out += b"trailer\n<< /Size %d /Root 1 0 R %s>>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, extra, x)
    return bytes(out)


def texto(x, y, s, cuerpo=24):
    return b"BT /F1 %d Tf %d %d Td (%s) Tj ET " % (cuerpo, x, y, s)


def sinteticos(carpeta):
    hoja = b"0 0 612 792"
    linea = b"".join(texto(50, 740 - 30 * i, b"uno dos tres de la casa the %d" % i) for i in range(20))
    casos = {
        "anchas": [(hoja, linea, b""), (b"0 0 2400 300", texto(2000, 100, b"de a the", 80), b""), (b"0 0 100 2000", texto(5, 1000, b"de", 20), b""),
                   (hoja, linea, b"/Rotate 90"), (hoja, linea, b"/UserUnit 2.5")],
        "nada": [(b"0 0 0 0", b"", b""), (hoja, texto(50, 700, b"a"), b"")],
        "enorme": [(b"0 0 100000 100000", b"1 0 0 rg 0 0 50000 50000 re f " + texto(100, 90000, b"de", 2000), b"")],
        "muchas": [(hoja if i % 7 else b"0 0 400 400", texto(50, 300, b"pagina %d de 1100" % (i + 1)), b"") for i in range(1100)],
        "roto": [(hoja, linea, b""), (hoja, b"q Q Q (", b""), (hoja, b"/NoHay Do BT /F9 3 Tf (x) Tj ET", b"")],
        "varias": [(hoja, linea + texto(50, 100, b"aaaa dedede 1111"), b"") for _ in range(6)],
    }
    rutas = []
    for nombre, paginas in casos.items():
        ruta = os.path.join(carpeta, nombre + ".pdf")
        open(ruta, "wb").write(pdf(paginas))
        rutas.append(ruta)
    sin = os.path.join(carpeta, "sinpaginas.pdf")
    open(sin, "wb").write(pdf([]))
    rutas.append(sin)
    return rutas


def danados(carpeta, origen, cuantos):
    rutas = []
    for i in range(cuantos):
        datos = bytearray(open(R.choice(origen), "rb").read())
        que = i % 3
        if que == 0:
            del datos[int(len(datos) * R.uniform(0.2, 0.95)):]
        elif que == 1:
            for _ in range(R.randint(1, 1 + len(datos) // 500)):
                datos[R.randrange(len(datos))] = R.getrandbits(8)
        else:
            at = R.randrange(len(datos))
            del datos[at:at + R.randint(1, 400)]
        ruta = os.path.join(carpeta, "d%d.pdf" % i)
        open(ruta, "wb").write(datos)
        rutas.append(ruta)
    for nombre, datos in (("vacio", b""), ("letras", b"no es un PDF\n" * 30), ("cabecera", b"%PDF-1.7\n%%EOF\n")):
        ruta = os.path.join(carpeta, nombre + ".pdf")
        open(ruta, "wb").write(datos)
        rutas.append(ruta)
    return rutas


# Guiones.

def abre(ruta):
    # Sin `layout` los tamaños se aprenden según llegan los azulejos y dónde queda la vista depende de qué hilo acaba
    # antes, también en Rust: solo vale con páginas iguales.
    return ["open %s" % ruta] + ([] if ruta.endswith("varias.pdf") else ["layout"])


def orden(rutas):
    k = R.random()
    if k < .16: return ["scroll %s %s" % (R.choice([0, 0, 30, -200, 5000]), R.choice([-60, -400, -3000, 200, -1e9, 0.5]))]
    if k < .22: return ["screens %s" % R.choice([1, -1, 0.5, 3, 40])]
    if k < .26: return [R.choice(["home", "end"])]
    if k < .34: return ["page %d" % R.choice([1, 2, 3, 5, 100, 600, 100000, 0])]
    if k < .46: return ["cursor %d %d" % (R.randint(0, 900), R.randint(0, 700)), "zoom %s" % R.choice([1.25, 0.8, 2, 0.5, 1.03, 3.7, 0.01])]
    if k < .49: return ["fit"]
    if k < .56: return ["resize %d %d %s" % (R.choice([320, 800, 1100, 61]), R.choice([240, 600, 900, 47]), R.choice([1, 1.5, 2, 0.75]))]
    if k < .63: return ["goto", "gpush %d" % R.choice([2, 7, 45, 1234567890]), R.choice(["gcommit", "gcancel", "gpop"]), "gcommit"]
    if k < .88:
        ops = ["sopen", "type %s" % R.choice(CONSULTAS)]
        for _ in range(R.randint(0, 3)):
            ops.append(R.choice(["snext", "snext", "sprev", "spop", "type a", "zoom 2", "page 2", "scroll 0 -300", "shot", "resize 400 300 2"]))
        if R.random() < .6: ops.append("sclose")
        return ops
    if k < .93: return abre(R.choice(rutas))
    return ["shot"]


def guion(ruta, rutas):
    w, h, sf = R.choice([(800, 600, 1), (640, 480, 2), (1000, 800, 2), (320, 900, 1.5), (900, 500, 1), (200, 150, 3)])
    lineas = ["new %d %d %s" % (w, h, sf)]
    if R.random() < .1: lineas += ["goto", "gpush 3", "sopen", "type de", "shot"]
    lineas += abre(ruta)
    for _ in range(R.randint(4, 9)):
        lineas += orden(rutas)
    lineas += ["shot"]
    return "\n".join(lineas) + "\n"


# Ejecución.

def corre(args, env, cwd=None, limite=150):
    e = dict(os.environ, **env)
    t = time.time()
    try:
        r = subprocess.run(args, capture_output=True, env=e, cwd=cwd, timeout=limite)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as x:
        return "sin acabar", x.stdout or b"", x.stderr or b""
    finally:
        if os.environ.get("VISOR_LENTOS") and time.time() - t > 4:
            print("lento %.1f s" % (time.time() - t), env, args, open(args[2]).read().replace("\n", " | ") if args[1] == "visor" else "", flush=True)


def primera_linea_distinta(x, y):
    xs, ys = x.split(b"\n"), y.split(b"\n")
    for i, (m, n) in enumerate(zip(xs, ys)):
        if m != n:
            previa = next((s for s in reversed(xs[:i]) if not s.startswith(b"S")), b"")
            return "línea %d (tras %r)\n    blood %r\n    rust  %r" % (i + 1, previa[:120], m[:600], n[:600])
    return "%d líneas contra %d; %r / %r" % (len(xs), len(ys), xs[-3:], ys[-3:])


def juzga(b, r):
    (cb, ob, eb), (cr, orr, er) = b, r
    if cr == "sin acabar" or cb == "sin acabar":
        return None if cb == cr else "sin acabar: blood %s, rust %s" % (cb, cr)
    if cr == 101 or (isinstance(cr, int) and cr < 0):
        # Rust aborta: Blood también, con la misma salida hasta ahí.
        if cb == 0: return "rust aborta (%r) y blood no" % er[-300:]
        # Lo que Blood tuviera sin escribir al abortar se pierde.
        if not orr.startswith(ob): return "salida estándar antes de abortar: " + primera_linea_distinta(ob, orr)
        return None
    if cb != cr:
        return "salida %s (blood) %s (rust); %r / %r" % (cb, cr, eb[-300:], er[-300:])
    if ob != orr: return "salida estándar: " + primera_linea_distinta(ob, orr)
    # Los fallos de dibujo salen en el orden en que acaban los hilos.
    if sorted(eb.split(b"\n")) != sorted(er.split(b"\n")): return "errores: blood %r rust %r" % (eb[-400:], er[-400:])
    return None


def hilos():
    env = {}
    n = R.choice(["", "", "1", "2"])
    if n: env["TESEO_THREADS"] = n
    n = R.choice(["", "", "1", "2", "6"])
    if n: env["TESEO_VISOR_THREADS"] = n
    return env


def caso_guion(t, i, texto_guion, env):
    ruta = os.path.join(t, "g%d.txt" % i)
    open(ruta, "w").write(texto_guion)
    b = corre([a.comparar, "visor", ruta], env)
    r = corre([a.referencia, "visor", ruta], env)
    fallo = juzga(b, r)
    if fallo: return "guion %d %s\n    %s\n    %s" % (i, env, texto_guion.replace("\n", " | "), fallo)
    return None


def normal_banco(x):
    # La línea de la primera coincidencia dice cómo iba el recorrido en ese instante.
    x = re.sub(rb"\(p\xc3\xa1gina (Some\(\d+\)|None)\); [^\n]*", b"(p)", x)
    return re.sub(rb"\d+\.\d+", b"N", re.sub(rb"cach\xc3\xa9: \d+", b"cache: N", x))


def sin_ventana(args):
    """Nada que pueda abrir una ventana: la pantalla es de quien está trabajando."""
    return any(x in args for x in ("-h", "--help", "--bench", "--bench-search")) or ("--shot" in args[:-1])


def caso_programa(t, i, args, env):
    assert sin_ventana(args), args
    # Por si acaso: si algo abriera una ventana, que no coja el foco.
    env = dict(env, TESEO_VISOR_SIN_FOCO="1")
    salidas, fotos = [], []
    for lado, exe in (("b", a.blood), ("r", a.rust)):
        d = os.path.join(t, "%s%d" % (lado, i))
        os.mkdir(d)
        c, o, e = corre([exe] + args, env, cwd=d)
        if "--bench" in args or "--bench-search" in args:
            o = normal_banco(o)
        salidas.append((c, o, e))
        foto = os.path.join(d, "s.ppm")
        fotos.append(open(foto, "rb").read() if os.path.exists(foto) else None)
        if os.path.exists(foto): os.remove(foto)
    fallo = juzga(*salidas)
    if not fallo and fotos[0] != fotos[1]:
        if fotos[0] is None or fotos[1] is None:
            fallo = "solo un lado escribió la captura"
        else:
            n = sum(x != y for x, y in zip(fotos[0], fotos[1]))
            fallo = "capturas: %d bytes distintos de %d (%d)" % (n, len(fotos[1]), len(fotos[0]))
    if fallo: return "programa %d %s %s\n    %s" % (i, env, " ".join(repr(x) if " " in x else x for x in args), fallo)
    return None


def captura(ruta):
    args = ["--shot", "s.ppm", ruta]
    tamanos = ["640x480", "300x900", "1x1", "1200x800", "800x600"]
    # Con una ventana diminuta algunos documentos no llegan a dibujar nada y los dos esperan sus 120 s.
    if a.todo: tamanos += ["70x50", "37x23"]
    if R.random() < .7: args += ["--size", R.choice(tamanos)]
    else: args += ["--size", "1600x1000"]
    if R.random() < .6: args += ["--sf", R.choice(["1", "1.5", "2", "3", "0.5"])]
    if R.random() < .6: args += ["--page", R.choice(["1", "2", "3", "7", "900", "0", "2.9"])]
    if R.random() < .5: args += ["--zoom", R.choice(["0.2", "2.5", "8", "0.05", "1.7", "100", "0.9"])]
    if R.random() < .35: args += ["--find", R.choice(CONSULTAS)]
    return args


def main():
    reales, conforme = [], []
    for d, _, fs in os.walk(os.path.join(a.corpus, "reales")):
        reales += [os.path.join(d, f) for f in fs if f.endswith(".pdf")]
    d = os.path.join(a.corpus, "conforme")
    conforme = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".pdf")]
    reales.sort(); conforme.sort()
    limite = 30e6 if a.todo else 1.5e6
    reales = [f for f in reales if os.path.getsize(f) <= limite]
    with tempfile.TemporaryDirectory(prefix="visor") as t:
        propios = sinteticos(t)
        muestra = conforme + reales if a.todo else R.sample(conforme, 14) + R.sample(reales, 10)
        rotos = danados(t, conforme, 60 if a.todo else 9)
        trabajos = []
        # Guiones.
        fuentes = propios * (8 if a.todo else 2) + muestra[: None if a.todo else 14] + rotos[: None if a.todo else 3]
        for i, f in enumerate(fuentes):
            trabajos.append(("guion", caso_guion, (t, i, guion(f, propios + muestra[:12]), hilos())))
        # Capturas.
        n = 0
        def programa(clase, args, env):
            nonlocal n
            trabajos.append((clase, caso_programa, (t, n, args, env)))
            n += 1
        for f in propios * (6 if a.todo else 2) + muestra:
            programa("captura", captura(f), hilos())
        for f in rotos:
            programa("dañado", captura(f), hilos())
        uno = os.path.join(t, "varias.pdf")
        for args in (["-h"], ["x.pdf", "--help"], ["--bench"], ["--bench-search", uno], ["--shot", "s.ppm"],
                     ["--bench", uno, "--size", "10"], ["--bench", uno, "--size", "ax2"], ["--bench", uno, "--size", "2x-1"],
                     ["--shot", "s.ppm", uno, "--sf", "x"], ["--shot", "s.ppm", uno, "--page", ""], ["--shot", "s.ppm", uno, "--zoom", "1,5"],
                     ["--shot", "s.ppm", uno, "--from", "-"], ["--shot", "s.ppm", os.path.join(t, "no-existe.pdf")], ["--shot", "s.ppm", t],
                     ["--shot", "no/hay/s.ppm", uno, "--size", "50x50"], ["--shot", "s.ppm", uno, "--size", "0x100"], ["--shot", "s.ppm", uno, "--sf", "0"], ["--shot", "s.ppm", uno, "--sf", "nan"],
                     ["--shot", "s.ppm", uno, "--zoom", "inf"],
                     ["--sf", "1", "--shot", "s.ppm", "--size", "99x99", "--basura", uno, "otro.pdf"]):
            programa("argumentos", args, {})
        if a.todo:
            # Una ventana sin píxeles: los dos esperan 120 s a que aparezca algo.
            programa("argumentos", ["--shot", "s.ppm", uno, "--size", "0x0"], {})
            programa("argumentos", ["--shot", "s.ppm", uno, "--sf", "-2"], {})
        programa("banco", ["--bench", uno, "--size", "640x480", "--sf", "1"], {})
        programa("banco", ["--bench-search", uno, "--find", "de", "--from", "3", "--size", "640x480"], {})
        if a.todo:
            programa("banco", ["--bench", os.path.join(t, "muchas.pdf"), "--size", "300x300"], {})
        distintos, cuenta = [], {}
        with cf.ThreadPoolExecutor(a.jobs) as ex:
            pendientes = {ex.submit(f, *args): clase for clase, f, args in trabajos}
            for hecho in cf.as_completed(pendientes):
                cuenta[pendientes[hecho]] = cuenta.get(pendientes[hecho], 0) + 1
                fallo = hecho.result()
                if fallo:
                    distintos.append(fallo)
                    print(fallo, flush=True)
                    if os.environ.get("VISOR_GUARDA"):
                        subprocess.run(["cp", "-R", t + "/.", os.environ["VISOR_GUARDA"]])
    print("visor: %d casos %s, %d distintos, %.0f s" % (len(trabajos), cuenta, len(distintos), time.time() - t0))
    raise SystemExit(bool(distintos))


main()
