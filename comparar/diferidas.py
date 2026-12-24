"""Compara la escena de las páginas con imágenes que se leen al final: `comparar interp` (Blood) contra `referencia-interp`.

uso: python3 -I diferidas.py BLOOD RUST [CARPETA_DE_PDF...] [--semilla 1] [--jobs 2] [--guardar DIR] [--sin-danados]

Las páginas son generadas para que cada una entre por un camino: plantillas densas, dispersas, repetidas, con patrón, en
línea o que no caben en los rectángulos de la página; escaneados de 1 bit; páginas que no caben en memoria con muchas
imágenes que comparten máscaras; JPEG (sacados de las carpetas) cuyo tamaño no es el del diccionario; y datos cortados o
cambiados. Se comparan la cuenta y la huella de cada tabla de la `Scene`, con sus avisos, o el texto del error, con `TESEO_THREADS` 1 y 8. Al final dice por
cuántas páginas pasó cada camino, contado en la salida de Rust; si alguno queda a cero, falla.

`--sin-danados` aparta, y cuenta, las páginas en que Rust omite una imagen rota (`content/deferred/damaged.rs`).
"""
import argparse, collections, concurrent.futures as cf, os, random, re, shutil, subprocess, sys, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("pdf", nargs="*")
p.add_argument("--semilla", type=int, default=1); p.add_argument("--jobs", type=int, default=2)
p.add_argument("--guardar"); p.add_argument("--sin-danados", action="store_true")
a = p.parse_args()
t0 = time.time()

class Pdf:
    def __init__(self): self.objects, self.pages = [None, None], []
    def add(self, body):
        self.objects.append(body if isinstance(body, bytes) else body.encode("latin-1"))
        return "%d 0 R" % len(self.objects)
    def stream(self, entry, data):
        return self.add(("<< %s /Length %d >>\nstream\n" % (entry, len(data))).encode("latin-1") + data + b"\nendstream")
    def page(self, content, resources="", extra=""):
        body = content if isinstance(content, bytes) else content.encode("latin-1")
        self.pages.append(self.add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << %s >> /Contents %s %s >>" % (resources, self.stream("", body), extra)))
    def build(self):
        self.objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        self.objects[1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(self.pages), len(self.pages))).encode()
        out, at = bytearray(b"%PDF-1.7\n"), []
        for i, body in enumerate(self.objects):
            at.append(len(out)); out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(at) + 1) + b"".join(b"%010d 00000 n \n" % x for x in at)
        return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(at) + 1, xref))

r = random.Random(a.semilla)
cases = []          # (nombre, pdf, lado)
def case(name, pdf, side): cases.append((name, pdf.build(), side))

def bits(w, h, kind):
    """Filas de un bit: cuántos rectángulos salen depende de `kind`."""
    row = (w + 7) // 8
    if kind == "tablero": two = [b"\x55" * row, b"\xaa" * row]
    elif kind == "barras": two = [bytes([r.choice([0x0f, 0xf0, 0x3c])]) * row]
    elif kind == "franjas": two = [b"\0" * row] * 5 + [b"\xff" * row] * 3
    elif kind == "lisa": two = [bytes([r.choice([0, 255])]) * row]
    elif kind == "puntos": two = [bytes(0x10 if (i * 7 + k) % 13 == 0 else 0 for i in range(row)) for k in range(17)]
    else: two = [r.randbytes(row) for _ in range(41)]
    return b"".join(two[y % len(two)] for y in range(h))

def spoil(data, how):
    if how == "corta": return data[:len(data) * r.randint(1, 9) // 10]
    if how == "rota":
        b = bytearray(data)
        for _ in range(3): b[r.randrange(len(b))] ^= 1 << r.randrange(8)
        return bytes(b)
    return data

def flate(pdf, w, h, entry, raw, how=""):
    return pdf.stream("/Subtype /Image /Width %d /Height %d /Filter /FlateDecode %s" % (w, h, entry), spoil(zlib.compress(raw, 1), how))

def stencil(pdf, w, h, kind, entry="", how=""): return flate(pdf, w, h, "/ImageMask true " + entry, bits(w, h, kind), how)
def do(name, w, h, x, y): return "q %g 0 0 %g %g %g cm /%s Do Q\n" % (w, h, x, y, name)
def turned(name, k, x, y): return "q %g %g %g %g %g %g cm /%s Do Q\n" % (.8 * k, .6 * k, -.6 * k, .8 * k, x, y, name)
def objects(names): return "/XObject << %s >>" % " ".join("/%s %s" % x for x in names.items())
def more(pdf):
    cell = pdf.stream("/PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 5 5] /XStep 5 /YStep 5 /Resources << >>", b"0 g 0 0 2 2 re f")
    return " /Pattern << /P %s >> /ExtGState << /H << /ca 0.5 >> >>" % cell

KINDS = ["tablero", "barras", "franjas", "lisa", "puntos", "ruido"]

# Plantillas de toda clase, colocadas de toda manera.
for i in range(56):
    pdf = Pdf()
    names, content = {}, ""
    for k in range(r.randint(1, 5)):
        w, h = r.choice([8, 33, 100, 256, 640, 1024, 1601]), r.choice([1, 9, 64, 256, 700, 1024])
        names["I%d" % k] = stencil(pdf, w, h, r.choice(KINDS), r.choice(["", "", "", "/Decode [1 0]", "/Interpolate true", "/BitsPerComponent 1"]), r.choice([""] * 9 + ["corta"]))
    names["F"] = pdf.stream("/Subtype /Form /BBox [0 0 1 1] /Resources << %s >>" % objects({"A": names["I0"]}), b"/A Do")
    for _ in range(r.randint(1, 7)):
        name, k = r.choice(list(names)), r.random()
        content += r.choice(["", "", "", "1 0 0 rg ", "0.3 g ", "/H gs ", "/Pattern cs /P scn "])
        size = r.choice([.5, 2, 9.7, 25, 40, 80, 100])
        content += turned(name, size, 30, 5) if k < .15 else do(name, size, size * r.choice([1, -1, .3]), r.uniform(-5, 80), r.uniform(-5, 80)) if k < .85 else do(name, size, size, r.choice([100, 300, -200]), 0)
    pdf.page(content, objects(names) + more(pdf))
    case("plantillas", pdf, r.choice([0, 90, 300, 1000, 1000, 2500]))
# Las que no caben juntas: 1048576 rectángulos por página y 131072 de las densas.
for i in range(6):
    pdf = Pdf()
    names = {"I%d" % k: stencil(pdf, 1024, 1024, ["tablero", "ruido", "puntos"][(i + k) % 3]) for k in range(5)}
    pdf.page("".join(do(n, 100 - 7 * k, 100, k, 0) for k, n in enumerate(names)), objects(names))
    case("tope", pdf, [1500, 3000, 4000, 0, 2000, 1000][i])
# En línea, repetidas y con error.
for i in range(16):
    pdf, content = Pdf(), b""
    for _ in range(r.randint(1, 5)):
        w, h = r.choice([8, 16, 64, 200]), r.choice([8, 24, 200])
        raw = bits(w, h, r.choice(KINDS))
        if r.random() < .15: raw = raw[:len(raw) // 2]
        one = b"BI /W %d /H %d /IM true%s ID " % (w, h, r.choice([b"", b" /D [1 0]"])) + raw + b"\nEI"
        for _ in range(r.randint(1, 3)): content += b"q %d 0 0 %d %d 3 cm " % (r.choice([1, 5, 40, 90]), r.choice([1, 5, 40, 90]), r.randint(0, 50)) + one + b" Q\n"
    pdf.page(content)
    case("en linea", pdf, r.choice([0, 100, 1000]))
# Escaneados de un bit.
gray = "/BitsPerComponent 1 /ColorSpace /DeviceGray "
for i in range(26):
    pdf = Pdf()
    w, h = r.choice([(2100, 2000), (4000, 4001), (2500, 3300), (3001, 2003), (1900, 1900), (6000, 800)])
    raw = bits(w, h, r.choice(["ruido", "tablero", "puntos", "franjas"]))
    entry = r.choice([gray] * 5 + [gray + "/Decode [1 0]", gray + "/Decode [0.2 0.9]", gray + "/Interpolate true", "/BitsPerComponent 1 /ColorSpace [/Indexed /DeviceRGB 1 <ff0000001122>]", "/BitsPerComponent 1 /ColorSpace /DeviceRGB",
                      gray + "/Mask [0 0]", gray + "/SMask " + flate(pdf, 300, 200, "/BitsPerComponent 8 /ColorSpace /DeviceGray", bytes(range(250)) * 240), gray + "/Mask " + stencil(pdf, 500, 400, "barras")])
    how = r.choice([""] * 8 + ["corta", "rota"])
    if r.random() < .3:
        row = (w + 7) // 8
        raw = b"".join(bytes([2 * (y % 2)]) + raw[y * row:y * row + row] for y in range(h)); entry += " /DecodeParms << /Predictor 15 /BitsPerComponent 1 /Columns %d >>" % w
    if "DeviceRGB" in entry and "Indexed" not in entry: raw = raw * 3
    names = {"A": flate(pdf, w, h, entry, raw, how)}
    pdf.page("".join(do("A", s, s, x, 0) for s, x in r.sample([(100, 0), (30, 10), (2, 5), (70, 30)], r.randint(1, 2))), objects(names))
    case("escaneados", pdf, r.choice([100, 300, 1000, 1000, 2000]))
# Más de lo que cabe en la página, con máscaras compartidas.
for i in range(5):
    pdf, names, content = Pdf(), {}, ""
    masks = [flate(pdf, s, s, "/BitsPerComponent 8 /ColorSpace /DeviceGray", bytes(range(200)) * (s * s // 200), h) for s, h in [(1000, ""), (600, ""), (1400, ""), (200, "corta" if i == 1 else ""), (400, "rota" if i == 2 else "")]]
    masks += [stencil(pdf, 900, 900, "barras")]
    for k in range(3):
        side = 5600
        names["G%d" % k] = flate(pdf, side, side, gray + r.choice(["", "", "/SMask " + masks[0], "/Mask " + masks[5]]), bits(side, side, "tablero"))
        content += do("G%d" % k, 100 if k == 0 else r.choice([20, 60, 100]), 100, k, 0)
    for k in range(30):
        w, h = r.choice([(50, 70), (300, 200), (900, 700), (256, 256)])
        m = r.choice(masks)
        entry = r.choice(["/BitsPerComponent 8 /ColorSpace /DeviceRGB", "/BitsPerComponent 8 /ColorSpace /DeviceGray", gray]) + r.choice([" /SMask " + m] * 3 + [" /Mask " + masks[5], " /Mask [0 9 0 9 0 9]" , ""]) if m != masks[5] else gray + "/Mask " + m
        n = (w * (3 if "RGB" in entry else 1) + 7) // 8 * h if entry.startswith(gray) else w * h * (3 if "RGB" in entry else 1)
        names["S%d" % k] = flate(pdf, w, h, entry, (r.randbytes(997) * (n // 997 + 1))[:n], "corta" if i == 3 and k == 7 else "")
        content += do("S%d" % k, r.choice([5, 20, 50]), r.choice([5, 20]), 3 * k, k)
    names["T"] = stencil(pdf, 1601, 1024, "tablero"); content += do("T", 50, 50, 40, 40)
    pdf.page(content, objects(names))
    case("sin sitio", pdf, 1000 if i != 4 else 400)

# JPEG con otro tamaño que el declarado.
def jpegs():
    out = []
    for folder in a.pdf:
        for d, _, names in sorted(os.walk(folder)):
            for f in sorted(names):
                if len(out) >= 10: return out
                path = os.path.join(d, f)
                if not f.endswith(".pdf") or os.path.getsize(path) > 3_000_000: continue
                data = open(path, "rb").read(); at = data.find(b"\xff\xd8\xff"); end = data.find(b"endstream", at)
                if at >= 0 and 0 < end - at < 90_000: out.append(data[at:end].rstrip(b"\r\n"))
    return out

def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        m = data[i + 1]
        if m in (0xc0, 0xc1, 0xc2): return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big"), data[i + 9]
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return 8, 8, 3

photos = jpegs()
for i in range(40 if photos else 0):
    pdf, data = Pdf(), photos[i % len(photos)]
    w, h, n = jpeg_size(data)
    f = r.choice([(1, 1), (.5, .5), (2, 2), (1, .7), (1.5, 1), (.1, 3)]) if i % 4 else (1, 1)
    space = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[n]
    entry = "/Subtype /Image /Width %d /Height %d /BitsPerComponent 8 /ColorSpace %s" % (max(1, w * f[0]), max(1, h * f[1]), space)
    if n != 4: entry += r.choice(["", "", "/SMask " + flate(pdf, 90, 70, "/BitsPerComponent 8 /ColorSpace /DeviceGray", bytes(range(210)) * 30), "/Mask " + stencil(pdf, 64, 64, "barras")])
    data = spoil(data, r.choice([""] * 7 + ["corta"]))
    if r.random() < .5: data, entry = zlib.compress(data), entry + " /Filter [/FlateDecode /DCTDecode]"
    else: entry += " /Filter /DCTDecode"
    names = {"J": pdf.stream(entry, data)}
    pdf.page(do("J", 90, 60, 5, 5), objects(names))
    case("JPEG", pdf, r.choice([0, 100, 1000]))

def shown(block):
    """Las filas de la tabla de imágenes, sus números."""
    found = re.search(rb"\n= imagenes(.*?)\n= ", block, re.S)
    return [[int(x) for x in row.split()] for row in found.group(1).split(b"\n")[1:]] if found else []

def paths_of(block):
    """Por dónde pasó la página, según lo que da Rust."""
    out = set()
    if b" E " in block.split(b"\n")[0]: return {"error"}
    if int(re.search(rb" trazados=(\d+)", block).group(1)): out.add("en rectángulos")
    if not shown(block) and int(re.search(rb" imagenes=(\d+)", block).group(1)): out.add("con máscara")
    for row in shown(block):
        if len(row) > 4: out.add({1: "imagen lisa", 2: "Flate sin abrir", 3: "sin leer", 4: "con máscara"}[row[3]])
        if row[:2] == [1, 1]: out.add("tapada o fuera")
    return out

def run(job):
    binary, threads, listed, tmp, mode = job
    name = os.path.join(tmp, "casos-%s-%s-%s" % (os.path.basename(binary), threads, mode))
    with open(name, "w") as f: f.write("".join("%s\t%d\t%s\t1\n" % (os.path.join(tmp, "%d.pdf" % i), cases[i][2], mode) for i in listed))
    done = subprocess.run([binary] + (["interp"] if binary == a.blood else []) + [name], capture_output=True, timeout=600, env=dict(os.environ, TESEO_THREADS=str(threads)))
    blocks = re.split(rb"(?m)^# (\d+)\n", done.stdout)[1:]
    return done.returncode, done.stderr[-300:], {listed[int(k)]: v for k, v in zip(blocks[::2], blocks[1::2])}

bad, aside = [], 0
taken = collections.Counter()
with tempfile.TemporaryDirectory(prefix="comparar-diferidas") as tmp:
    for i, (_, data, _) in enumerate(cases): open(os.path.join(tmp, "%d.pdf" % i), "wb").write(data)
    everything = list(range(len(cases)))
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        jobs = [(binary, threads, everything, tmp, "h") for threads in (1, 8) for binary in (a.rust, a.blood)]
        # El volcado entero solo hace falta para contar caminos; el de las plantillas son cientos de megas.
        jobs.append((a.rust, 8, [i for i in everything if cases[i][0] in ("escaneados", "sin sitio", "JPEG")], tmp, "v"))
        results = list(ex.map(run, jobs))
    for (code, err, _), job in zip(results, jobs):
        if code: bad.append("%s con %d hilos acabó con %s: %s" % (job[0], job[1], code, err))
    full = results[4][2]
    for at, threads in ((0, 1), (2, 8)):
        rust, blood = results[at][2], results[at + 1][2]
        for i, (kind, data, side) in enumerate(cases):
            x, y = rust.get(i), blood.get(i)
            if at == 0 and x is not None:
                for name in paths_of(full.get(i, x)): taken["%s: %s" % (kind, name)] += 1
                original = {(int(w), int(h)) for w, h in re.findall(rb"/Width (\d+) /Height (\d+)", data)}
                if any((row[0], row[1]) not in original and row[:2] != [1, 1] for row in shown(full.get(i, x))): taken[kind + ": reducida o de otro tamaño"] += 1
            if x is not None and x == y: continue
            lost = x is not None and "! contenido dañado".encode() in x
            if a.sin_danados and lost: aside += 1; continue
            n = next((k for k, (p_, q) in enumerate(zip(x or b"", y or b"")) if p_ != q), 0)
            table = (x or b"")[:n].rfind(b"\n= ")
            bad.append("%s, caso %d a %d px con %d hilos%s: %r\n    rust : %r\n    blood: %r" % (kind, i, side, threads, " (Rust omite una rota)" if lost else "", (x or b"")[table:table + 20], (x or b"")[max(n - 60, 0):n + 100], (y or b"")[max(n - 60, 0):n + 100]))
            if a.guardar: os.makedirs(a.guardar, exist_ok=True); shutil.copy(os.path.join(tmp, "%d.pdf" % i), a.guardar)
for line in bad[:12]: print("DISTINTO", line)
for name, n in sorted(taken.items()): print("%5d  %s" % (n, name))
WANTED = ["plantillas: en rectángulos", "plantillas: con máscara", "tope: con máscara", "tope: en rectángulos", "en linea: en rectángulos", "escaneados: reducida o de otro tamaño", "sin sitio: reducida o de otro tamaño"] + (["JPEG: reducida o de otro tamaño"] if photos else [])
missing = [x for x in WANTED if not taken[x]]
if missing: print("SIN PROBAR:", missing)
print("%d casos con 1 y 8 hilos, %d distintos, %d apartados por imagen rota, %.0f s" % (len(cases), len(bad), aside, time.time() - t0))
sys.exit(bool(bad or missing))
