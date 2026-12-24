"""Compara `shrink` de Blood con el de Rust: escenas generadas, la página del corpus, la lectura en flujo de PDF
generados, el cortador de bloques y la ordenación de los cruces.

    python3 -I comparar/shrink.py BLOOD REFERENCIA [--todo] [--solo escenas|flujo|corte|orden]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-fastr`. Todo con 1, 2 y todos los hilos.
Los temporales se borran al acabar.
"""
import collections
import importlib.util
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import zlib

AQUI = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("fastr_py", os.path.join(AQUI, "fastr.py"))
fastr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fastr)

HILOS = ("1", "2", None)


# ---------------------------------------------------------------- escenas

def escenas(blood, rust, tmp, todo, fallos):
    casos = [("shrink %d" % s, "shrink\t%d" % s) for s in range(1, 6001 if todo else 121)]
    # Las dos páginas del corpus que Rust dibuja por aquí.
    for rel in ("hostil/clip_hondo.pdf", "reales/pdfjs/test/pdfs/perf_paths_clips.pdf"):
        path = os.path.join(fastr.CORPUS, rel)
        if os.path.exists(path):
            casos += [("%s %d" % (rel, lado), "pdf\t%s\t1\t%d" % (path, lado)) for lado in (200, 992)]
        else:
            fallos.append(("falta " + path, None, "sin el corpus"))
    rutas = collections.Counter()
    comparados = 0
    for i in range(0, len(casos), fastr.LOTE):
        lote = casos[i : i + fastr.LOTE]
        esperado = fastr.rust_lado(rust, tmp, lote)
        for ruta, *_ in esperado:
            rutas[ruta.split(" ")[0]] += 1
        for (nombre, _), e in zip(lote, esperado):
            if os.environ.get("VERBOSO") and not nombre.startswith("shrink "):
                print("  %s: Rust va por %s" % (nombre, e[0].split(" ")[0]), file=sys.stderr)
        for hilos in HILOS:
            dadas = fastr.blood_lado(blood, tmp, lote, esperado, hilos, fallos)
            for (nombre, linea), e, d in zip(lote, esperado, dadas):
                ruta = e[0].split(" ")[0]
                # Las aceleraciones de otras piezas no se pueden comparar todavía.
                if ruta not in fastr.PORTADAS + ("shrink",):
                    continue
                comparados += 1
                if e[2] != d[0]:
                    fallos.append(((nombre, linea), hilos, "%s: %s" % (ruta, fastr.distinto(e[2], d[0]))))
    print("escenas: %d casos, %d comparaciones; rutas de Rust: %s" % (len(casos), comparados, dict(rutas)))
    if rutas["shrink"] < len(casos) // 3:
        fallos.append(("escenas", None, "Rust casi no coge la ruta shrink: %s" % dict(rutas)))
    return comparados


# ---------------------------------------------------------------- flujo

def num(x):
    return "%.3f" % x


def rect(rng, cx, cy, r):
    return "%s %s %s %s re" % (num(cx - r), num(cy - r), num(2 * r), num(2 * r * rng.uniform(0.6, 1.1)))


def poligono(rng, cx, cy, r):
    n = rng.randrange(3, 9)
    giro = rng.uniform(0, 6.3)
    pts = []
    for i in range(2 * n):
        a = giro + i * math.pi / n
        rr = r * 1.3 if i % 2 == 0 else r * rng.uniform(0.4, 0.9)
        pts.append("%s %s" % (num(cx + rr * math.cos(a)), num(cy + rr * math.sin(a))))
    return pts[0] + " m " + " ".join(p + " l" for p in pts[1:]) + " h"


def circulo(rng, cx, cy, r):
    k = r * 0.5522847498
    f = lambda *v: " ".join(num(x) for x in v)
    return " ".join([
        f(cx + r, cy) + " m",
        f(cx + r, cy + k, cx + k, cy + r, cx, cy + r) + " c",
        f(cx - k, cy + r, cx - r, cy + k, cx - r, cy) + " c",
        f(cx - r, cy - k, cx - k, cy - r, cx, cy - r) + " c",
        f(cx + k, cy - r, cx + r, cy - k, cx + r, cy) + " c h",
    ])


def cebolla(rng, clips, formas=(rect,), anidado=False, extra=None):
    """Operadores de una cadena de `clips` recortes con la página pintada tras cada uno."""
    out = []
    abiertos = 0
    for i in range(clips):
        t = i / clips
        forma = rng.choice(formas)
        cx, cy, r = 100 + rng.uniform(-8, 8), 100 + rng.uniform(-8, 8), 120 - 80 * t
        if anidado and rng.random() < 0.3:
            out.append("q")
            abiertos += 1
        estrella = " W* n" if rng.random() < 0.3 else " W n"
        out.append(forma(rng, cx, cy, r) + estrella)
        out.append("%s %s %s rg" % (num(rng.random()), num(rng.random()), num(rng.random())))
        out.append("0 0 200 200 re f")
        if anidado and abiertos and rng.random() < 0.3:
            out.append("Q")
            abiertos -= 1
        if extra:
            extra(rng, i, out)
    out += ["Q"] * abiertos
    return out


def relleno(rng, bytes_):
    """Comentarios con trampas dentro, hasta `bytes_` bytes: abultan sin costar dibujo."""
    trampas = ["0 0 9 9 re f W n", "( <48 f BI ID rg", "Q Q Q (", "<< /a (f) >> S", "%% W* n \\) f"]
    out = []
    total = 0
    while total < bytes_:
        linea = "%% %s %s" % (rng.choice(trampas), "%x" % rng.getrandbits(600))
        out.append(linea)
        total += len(linea) + 1
    return out


def intercala(rng, ops, ruido):
    """Reparte las líneas de `ruido` entre las de `ops`, detrás de las que acaban un objeto pintado."""
    sitios = [i for i, op in enumerate(ops) if op.endswith((" f", " n", " rg"))] or [len(ops) - 1]
    por_sitio = collections.defaultdict(list)
    for linea in ruido:
        por_sitio[rng.choice(sitios)].append(linea)
    out = []
    for i, op in enumerate(ops):
        out.append(op)
        out += por_sitio.get(i, ())
    return out


class Pdf:
    def __init__(self):
        self.streams = []
        self.pagina = "/MediaBox [0 0 200 200]"
        self.raiz = ""
        self.recursos = ""
        self.objetos = {}

    def bytes(self):
        objs = {}
        objs[1] = "<< /Type /Catalog /Pages 2 0 R %s >>" % self.raiz
        objs[2] = "<< /Type /Pages /Kids [3 0 R] /Count 1 >>"
        ids = [10 + i for i in range(len(self.streams))]
        contents = " ".join("%d 0 R" % i for i in ids)
        objs[3] = "<< /Type /Page /Parent 2 0 R %s /Resources << %s >> /Contents [%s] >>" % (self.pagina, self.recursos, contents)
        objs.update(self.objetos)
        cuerpo = bytearray(b"%PDF-1.7\n")
        offsets = {}
        for n, texto in objs.items():
            offsets[n] = len(cuerpo)
            cuerpo += b"%d 0 obj\n%s\nendobj\n" % (n, texto.encode() if isinstance(texto, str) else texto)
        for n, (dic, data) in zip(ids, self.streams):
            offsets[n] = len(cuerpo)
            cuerpo += b"%d 0 obj\n<< %s /Length %d >>\nstream\n" % (n, dic.encode(), len(data))
            cuerpo += data
            cuerpo += b"\nendstream\nendobj\n"
        xref = len(cuerpo)
        top = max(offsets) + 1
        cuerpo += b"xref\n0 %d\n0000000000 65535 f \n" % top
        for n in range(1, top):
            cuerpo += b"%010d %05d %s \n" % (offsets.get(n, 0), 0, b"n" if n in offsets else b"f")
        cuerpo += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (top, xref)
        return bytes(cuerpo)

    def flujo(self, ops, nivel=0, dic="/Filter /FlateDecode", cola="\n"):
        data = ("\n".join(ops) + cola).encode()
        self.streams.append((dic, zlib.compress(data, nivel)))
        return self


class Crudo:
    def __init__(self, data):
        self.data = data

    def bytes(self):
        return self.data


MEGA = 1 << 20


def casos_flujo(todo):
    """(nombre, constructor del PDF, lado)."""
    out = []

    def caso(nombre, lado=200):
        def pone(f):
            out.append((nombre, f, lado))
            return f
        return pone

    def base(rng, ops, tam=9 * MEGA):
        usado = sum(len(o) + 1 for o in ops)
        return intercala(rng, ops, relleno(rng, max(0, tam - usado)))

    @caso("rectángulos")
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 3000)))

    @caso("figuras", 420)
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 1500, (rect, poligono, circulo))))

    @caso("denso sin comentarios")
    def f(rng):
        p = Pdf()
        ops = cebolla(rng, 130000, (rect,))
        return p.flujo(ops)

    @caso("q y Q anidados")
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 2000, (rect, poligono), anidado=True)))

    @caso("q y Q en cada vuelta")
    def f(rng):
        def extra(rng, i, ops):
            ops.append("q " + circulo(rng, 100, 100, 60) + " W n %s 0.3 0.6 rg 0 0 200 200 re f Q" % num(rng.random()))
        return Pdf().flujo(base(rng, cebolla(rng, 1500, (rect, poligono), extra=extra)))

    @caso("alfa en los rellenos")
    def f(rng):
        def extra(rng, i, ops):
            ops.append("q /A gs %s 0.3 0.6 rg 0 0 200 200 re f Q" % num(rng.random()))
        p = Pdf()
        p.recursos = "/ExtGState << /A << /ca 0.3 >> /B << /ca 0.8 >> >>"
        return p.flujo(["/B gs"] + base(rng, cebolla(rng, 1500, extra=extra)))

    @caso("cm dentro de q")
    def f(rng):
        def extra(rng, i, ops):
            if i % 97 == 5:
                ops.append("q 0.9 0.1 -0.1 0.9 10 5 cm 20 20 150 150 re W n 0.2 0.4 0.6 rg 0 0 200 200 re f Q")
        return Pdf().flujo(base(rng, cebolla(rng, 1500, extra=extra)))

    @caso("cm suelta")
    def f(rng):
        ops = cebolla(rng, 1500)
        ops.insert(len(ops) // 2, "1 0 0 1 3 4 cm")
        return Pdf().flujo(base(rng, ops))

    @caso("cm al principio", 320)
    def f(rng):
        return Pdf().flujo(base(rng, ["2 0 0 2 -100 -100 cm"] + cebolla(rng, 1500)))

    @caso("color heredado")
    def f(rng):
        ops = []
        for i in range(2000):
            ops.append(rect(rng, 100 + rng.uniform(-5, 5), 100, 110 - i * 0.04) + " W n")
            if i % 700 == 0:
                ops.append("%s 0.5 0.2 rg" % num(rng.random()))
            ops.append("0 0 200 200 re f")
        return Pdf().flujo(base(rng, ops))

    # Lo que señala a la arena de una tanda obliga a conservarla: guiones y un espacio con nombre, desde el principio,
    # a media página y guardados por un `q` que cruza bloques.
    for nombre, antes, medio, despues in (("guiones desde el principio", ["[4 2] 0 d"], [], []),
                                          ("guiones a media página", [], ["[4 2] 0 d"], []),
                                          ("guiones guardados por q", ["q [4] 0 d q [] 0 d"], [], ["Q Q"]),
                                          # El trazo lee los guiones heredados de una tanda ya aceptada.
                                          ("guiones y un trazo al final", ["[4 2] 0 d"], [], ["0 0 m 100 100 l S"])):
        def f(rng, antes=antes, medio=medio, despues=despues):
            ops = cebolla(rng, 3000)
            corte = len(ops) // 2 // 3 * 3
            return Pdf().flujo(base(rng, antes + ops[:corte] + medio + ops[corte:] + despues))
        out.append((nombre, f, 200))

    for nombre, desde in (("Separation desde el principio", 0.0), ("Separation a media página", 0.5)):
        def f(rng, desde=desde):
            ops = cebolla(rng, 3000)
            corte = int(len(ops) * desde)
            resto = ["%s scn" % num(rng.random()) if op.endswith(" rg") else op for op in ops[corte:]]
            p = Pdf()
            p.recursos = ("/ColorSpace << /Sp [/Separation /Tinta /DeviceRGB << /FunctionType 2 /Domain [0 1] "
                          "/C0 [1 1 1] /C1 [0.2 0.4 0.8] /N 1 >>] >>")
            return p.flujo(base(rng, ops[:corte] + ["/Sp cs"] + resto))
        out.append((nombre, f, 200))

    for nombre, gs in (("alfa", "/ca 0.5"), ("mezcla", "/BM /Multiply"), ("alfa uno", "/ca 1 /BM /Normal")):
        def f(rng, gs=gs):
            def extra(rng, i, ops):
                if i % 500 == 250:
                    ops.append("q /A gs 0 0 200 200 re f Q")
            p = Pdf()
            p.recursos = "/ExtGState << /A << %s >> >>" % gs
            return p.flujo(base(rng, cebolla(rng, 1500, extra=extra)))
        out.append((nombre, f, 200))

    @caso("tres flujos")
    def f(rng):
        ops = base(rng, cebolla(rng, 3000), 10 * MEGA)
        a, b = len(ops) // 3, 2 * len(ops) // 3
        return Pdf().flujo(ops[:a]).flujo(ops[a:b], cola=" % sin salto").flujo(ops[b:], cola="")

    @caso("cadena abierta al final de un flujo")
    def f(rng):
        ops = base(rng, cebolla(rng, 1500), 10 * MEGA)
        a = len(ops) // 2
        return Pdf().flujo(ops[:a], cola="\n(abierta").flujo(ops[a:])

    @caso("flujo grande en paralelo")
    def f(rng):
        ops = base(rng, cebolla(rng, 3000), 20 * MEGA)
        return Pdf().flujo(ops)

    @caso("trazado que cruza bloques")
    def f(rng):
        ops = cebolla(rng, 700)
        largo = ["%s %s m" % (num(100), num(100))]
        for i in range(60000):
            a = i * 2 * math.pi / 60000
            largo.append("%s %s l" % (num(100 + 90 * math.cos(a)), num(100 + 90 * math.sin(a))))
        ops = ops + largo + ["h W n", "0.3 0.3 0.9 rg 0 0 200 200 re f"] + cebolla(rng, 100)
        return Pdf().flujo(base(rng, ops))

    for clips in (0, 100, 255, 256, 257):
        def f(rng, clips=clips):
            return Pdf().flujo(base(rng, cebolla(rng, clips) + ["0 0 200 200 re f"]))
        out.append(("%d recortes" % clips, f, 200))

    @caso("relleno parcial sin recorte")
    def f(rng):
        return Pdf().flujo(base(rng, ["1 0 0 rg 10 10 50 50 re f"] + cebolla(rng, 1500)))

    @caso("fondo entero sin recorte")
    def f(rng):
        return Pdf().flujo(base(rng, ["1 0 0 rg 0 0 200 200 re f"] + cebolla(rng, 1500)))

    @caso("sin W al principio")
    def f(rng):
        return Pdf().flujo(["% " + "x" * 200] * 400 + base(rng, cebolla(rng, 1500)))

    for nombre, op in (("un trazo", "0 0 m 100 100 l S"), ("imagen en línea", "q 10 0 0 10 0 0 cm BI /W 1 /H 1 /CS /G /BPC 8 ID x EI Q"),
                       ("texto", "BT /F 12 Tf 10 10 Td (hola f) Tj ET"), ("marcas", "/T << /K (f W n) >> BDC EMC"),
                       ("operador desconocido", "xyz"), ("Q de más", "Q Q"), ("q sin cerrar", "q q q"), ("ruta sin pintar", "10 10 m 20 20 l"),
                       ("gris y cmyk", "0.5 g 0 0 200 200 re f 0.1 0.2 0.3 0.1 k 0 0 200 200 re f")):
        def f(rng, op=op):
            ops = cebolla(rng, 1500)
            ops.insert(3 * (len(ops) // 6), op)
            return Pdf().flujo(base(rng, ops))
        out.append((nombre, f, 200))

    @caso("capas declaradas")
    def f(rng):
        p = Pdf()
        p.raiz = "/OCProperties << /OCGs [5 0 R] /D << >> >>"
        p.objetos[5] = "<< /Type /OCG /Name (x) >>"
        return p.flujo(base(rng, cebolla(rng, 1000)))

    @caso("con DecodeParms")
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 1000)), dic="/Filter /FlateDecode /DecodeParms << /Predictor 1 >>")

    @caso("DecodeParms nulo y filtro en lista")
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 1000)), dic="/Filter [/FlateDecode] /DecodeParms null")

    @caso("poco comprimido")
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 1000)), nivel=9)

    @caso("apenas 8 MB")
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 1000), 8 * MEGA + 4096))

    @caso("apenas menos de 8 MB")
    def f(rng):
        return Pdf().flujo(base(rng, cebolla(rng, 1000), 8 * MEGA - 65536))

    @caso("anotación que pinta")
    def f(rng):
        p = Pdf()
        p.pagina += " /Annots [5 0 R]"
        p.objetos[5] = "<< /Type /Annot /Subtype /Square /Rect [10 10 90 90] /AP << /N 6 0 R >> >>"
        p.objetos[6] = b"<< /Type /XObject /Subtype /Form /BBox [0 0 80 80] /Length 20 >>\nstream\n1 0 0 rg 0 0 40 40 re f\nendstream"
        return p.flujo(base(rng, cebolla(rng, 1000)))

    @caso("girada y desplazada", 300)
    def f(rng):
        p = Pdf()
        p.pagina = "/MediaBox [-10 -20 210 180] /Rotate 90"
        return p.flujo(base(rng, cebolla(rng, 1500, (rect, circulo))))

    @caso("flujo cortado")
    def f(rng):
        p = Pdf().flujo(base(rng, cebolla(rng, 1500), 10 * MEGA))
        dic, data = p.streams[0]
        p.streams[0] = (dic, data[: len(data) - 100000])
        return p

    @caso("flujo alterado")
    def f(rng):
        p = Pdf().flujo(base(rng, cebolla(rng, 1500), 10 * MEGA))
        dic, data = p.streams[0]
        data = bytearray(data)
        data[2] = 0xff
        data[len(data) // 2] ^= 0x55
        p.streams[0] = (dic, bytes(data))
        return p

    out.append(("no es un PDF", lambda rng: Crudo(b"nada que ver " * 100), 200))
    out.append(("sin páginas", lambda rng: Crudo(b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"), 200))

    if todo:
        for semilla in range(30):
            def f(rng, semilla=semilla):
                r = random.Random(semilla)
                ops = cebolla(r, r.randrange(256, 4000), r.sample((rect, poligono, circulo), r.randrange(1, 4)), anidado=r.random() < 0.5)
                return Pdf().flujo(base(r, ops, r.randrange(9, 14) * MEGA), nivel=r.choice((0, 0, 0, 1)) if semilla % 5 else 0)
            out.append(("azar %d" % semilla, f, 200))
    return out


def flujo(blood, rust, tmp, todo, fallos):
    env = dict(os.environ)
    env.pop("TESEO_THREADS", None)
    respuestas = collections.Counter()
    hechas = 0
    casos = casos_flujo(todo)
    for k, (nombre, hace, lado) in enumerate(casos):
        path = os.path.join(tmp, "flujo%d.pdf" % k)
        with open(path, "wb") as f:
            f.write(hace(random.Random(k)).bytes())
        esperado = subprocess.run([rust, "shrink-stream", path, "1", str(lado)], capture_output=True, env=env)
        r = esperado.stdout if esperado.returncode == 0 else b"trampa rust %d" % esperado.returncode
        respuestas[r[:1].decode(errors="replace")] += 1
        for hilos in HILOS:
            e = dict(env)
            if hilos:
                e["TESEO_THREADS"] = hilos
            dada = subprocess.run([blood, "shrink-stream", path, "1", str(lado)], capture_output=True, env=e, timeout=120)
            b = dada.stdout if dada.returncode == 0 else b"trampa %d %r" % (dada.returncode, dada.stderr[-300:])
            hechas += 1
            if r != b:
                fallos.append((("flujo " + nombre, "lado %d" % lado), hilos, fastr.distinto(r, b)))
        if os.environ.get("VERBOSO"):
            print("  %s: %r" % (nombre, r[:20]), file=sys.stderr)
        os.remove(path)
    print("flujo: %d PDF, %d comparaciones; Rust: %d dibujados, %d no cogidos, %d errores"
          % (len(casos), hechas, respuestas["I"], respuestas["N"], respuestas["E"]))
    if respuestas["I"] < len(casos) // 3:
        fallos.append(("flujo", None, "Rust casi no dibuja en flujo: %s" % dict(respuestas)))
    return hechas


# ---------------------------------------------------------------- cortador y ordenación

def corte(blood, rust, tmp, todo, fallos):
    rng = random.Random(2)
    piezas = [b"(", b")", b"\\", b"<", b">", b"<<", b">>", b"%", b"\n", b"\r", b" ", b"/", b"[", b"]", b"{", b"}", b"\0", b"\t", b"\x0c",
              b"BI", b"ID", b"I", b"B", b"ET", b"re", b"rg", b"RG", b"f", b"m", b"l", b"c", b"q", b"Q", b"W", b"Tj", b"1", b"2.5", b"a", b"\xff"]
    casos = []
    for _ in range(100000 if todo else 8000):
        n = rng.randrange(0, rng.choice((8, 30, 120)))
        texto = b"".join(rng.choice(piezas) + (b" " if rng.random() < 0.4 else b"") for _ in range(n))
        casos.append((rng.randrange(0, len(texto) + 3), texto))
    path = os.path.join(tmp, "corte.bin")
    with open(path, "wb") as f:
        for objetivo, texto in casos:
            f.write(len(texto).to_bytes(8, "little") + objetivo.to_bytes(8, "little") + texto)
    r = subprocess.run([rust, "shrink-cut", path], capture_output=True).stdout.split(b"\n")
    b = subprocess.run([blood, "shrink-cut", path], capture_output=True).stdout.split(b"\n")
    if len(r) != len(casos) + 1 or len(b) != len(r):
        fallos.append(("corte", None, "salen %d y %d líneas de %d casos" % (len(r), len(b), len(casos))))
    for (objetivo, texto), x, y in zip(casos, r, b):
        if x != y:
            fallos.append((("corte", "objetivo %d %r" % (objetivo, texto)), None, "rust %r blood %r" % (x, y)))
    codigos = collections.Counter(x[:1] for x in r)
    print("corte: %d casos (cortan %d, faltan bytes %d, imagen en línea %d)" % (len(casos), codigos[b"0"], codigos[b"1"], codigos[b"2"]))
    return len(casos)


def orden(blood, rust, tmp, todo, fallos):
    rng = random.Random(3)
    especiales = (0x00000000, 0x80000000, 0x3F800000, 0xBF800000, 0x7F800000, 0xFF800000, 0x7FC00000, 0xFFC00000, 1, 0x80000001)
    casos = []
    for k in range(40000 if todo else 4000):
        n = rng.randrange(0, rng.choice((4, 22, 40, 70, 300, 3000 if k % 40 == 0 else 100)))
        forma = rng.randrange(6)
        distintos = rng.choice((1, 2, 4, 8, 64))
        xs = []
        for i in range(n):
            if forma == 0:
                xs.append(rng.choice(especiales))
            elif forma == 1:
                xs.append(0x3F800000 + rng.randrange(distintos))
            elif forma == 2:
                xs.append(0x3F800000 + i // distintos)
            elif forma == 3:
                xs.append(0x3F800000 + (n - i) // distintos)
            elif forma == 4:
                xs.append(0x3F800000 + min(i, n - i) // distintos)
            else:
                xs.append(rng.getrandbits(32))
        casos.append([(x, rng.choice((1, -1))) for x in xs])
    path = os.path.join(tmp, "orden.bin")
    with open(path, "wb") as f:
        for caso in casos:
            f.write(len(caso).to_bytes(4, "little"))
            for x, d in caso:
                f.write(x.to_bytes(4, "little") + (d & 0xFFFFFFFF).to_bytes(4, "little"))
    r = subprocess.run([rust, "shrink-sort", path], capture_output=True).stdout.split(b"\n")
    b = subprocess.run([blood, "shrink-sort", path], capture_output=True).stdout.split(b"\n")
    if len(r) != len(casos) + 1 or len(b) != len(r):
        fallos.append(("orden", None, "salen %d y %d líneas de %d casos" % (len(r), len(b), len(casos))))
    for caso, x, y in zip(casos, r, b):
        if x != y:
            fallos.append((("orden", "%d cruces" % len(caso)), None, "rust %r blood %r" % (x[:80], y[:80])))
    print("orden: %d casos, hasta %d cruces" % (len(casos), max(len(c) for c in casos)))
    return len(casos)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    todo = "--todo" in sys.argv
    solo = sys.argv[sys.argv.index("--solo") + 1] if "--solo" in sys.argv else None
    blood, rust = (os.path.abspath(p) for p in args[:2])
    tmp = tempfile.mkdtemp(prefix="shrink-")
    fallos = []
    total = 0
    try:
        for nombre, parte in (("orden", orden), ("corte", corte), ("escenas", escenas), ("flujo", flujo)):
            if solo in (None, nombre):
                antes = len(fallos)
                total += parte(blood, rust, tmp, todo, fallos)
                for donde, hilos, que in fallos[antes : antes + 8]:
                    print("FALLO %r hilos=%s: %s" % (donde, hilos, que))
                if len(fallos) > antes:
                    print("%s: %d diferencias" % (nombre, len(fallos) - antes))
                sys.stdout.flush()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("shrink: %d comparaciones, %d diferencias" % (total, len(fallos)))
    sys.exit(1 if fallos else 0)


main()
