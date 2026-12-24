"""Compara las máscaras propias de una imagen y su muestreo: Blood contra Rust, byte a byte, errores incluidos.

uso: python3 -I mascaras.py BLOOD CARPETA_RELEASE_DE_REFERENCIAS [--semilla 1] [--muestras 9000] [--ficheros 40] [--jobs 2] [--guardar DIR] [--unido]

Tres partes: `muestras` (cada píxel de imágenes al azar, los bits de color y cobertura; Rust cuenta cada camino y se exige
un mínimo), `images` (cada imagen de los PDF generados: `/Matte`, `/Mask` sin `/ImageMask`, pesos, reducciones) y `dibujo`
(las mismas páginas dibujadas, con plantillas que piden niveles y dos ficheros que pasan del presupuesto). Uno de cada
cuatro PDF va mutado o cortado. Los temporales se borran al acabar.

`--unido` es para cuando estén portados `content/damaged.rs` y el `DENSE_RECTS` de `content/stencil.rs`. Sin él no se
ponen plantillas sueltas enormes (Blood aún las pinta con trazos y tarda minutos) y la página en la que Rust se salta una
pieza dañada y Blood da el error se cuenta como pendiente, igual que la que falla en las dos con el error de otra imagen
(lo elige `Failures.first`; el texto de cada imagen lo compara `images`). Los
ficheros se alteran solo dentro de los flujos sin comprimir: sin `xref` o con un Flate roto los lee otra pieza. Todo lo demás se exige igual.
"""
import argparse, collections, concurrent.futures as cf, os, random, re, shutil, subprocess, sys, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("refs"); p.add_argument("--semilla", type=int, default=1)
p.add_argument("--muestras", type=int, default=9000); p.add_argument("--ficheros", type=int, default=40)
p.add_argument("--jobs", type=int, default=2); p.add_argument("--guardar"); p.add_argument("--unido", action="store_true")
a = p.parse_args()
t0 = time.time()
MOST = 120                       # segundos por proceso: con el equipo cargado, 30 parecen un cuelgue
seen = collections.Counter()

class Pdf:
    def __init__(self): self.objects, self.pages = [None, None], []
    def add(self, body):
        self.objects.append(body if isinstance(body, bytes) else body.encode("latin-1"))
        return "%d 0 R" % len(self.objects)
    def stream(self, head, data, pack=False):
        if pack: data = zlib.compress(data, 1); head += " /Filter /FlateDecode"
        return self.add(("<< %s /Length %d >>\nstream\n" % (head, len(data))).encode("latin-1") + data + b"\nendstream")
    def page(self, text, images):
        body = self.stream("", text.encode())
        names = " ".join("/%s %s" % kv for kv in images.items())
        self.pages.append(self.add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents %s /Resources << /XObject << %s >> /ExtGState << /H << /ca 0.5 >> >> >> >>" % (body, names)))
    def build(self):
        self.objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        self.objects[1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(self.pages), len(self.pages))).encode()
        out, at = bytearray(b"%PDF-1.7\n"), []
        for i, body in enumerate(self.objects):
            at.append(len(out)); out += b"%d 0 obj\n" % (i + 1) + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(at) + 1) + b"".join(b"%010d 00000 n \n" % x for x in at)
        return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(at) + 1, xref))

HEAD = "/Type /XObject /Subtype /Image /Width %d /Height %d"
JPX = {1: "ff4fff510029000000000002000000020000000000000000000000400000004000000000000000000001070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000150001ff93c03ea020087b80ffd9",
       3: "ff4fff51002f000000000002000000020000000000000000000000400000004000000000000000000003070101070101070101ff52000c00000001000104040001ff5c00074068686868ff90000a0000000000230001ff93c07da040044fc01f3820096fc07da04006cf808080ffd9"}

def plane(r, w, h, n, bits):
    row = (w * n * bits + 7) // 8
    k = r.random()
    if k < .4: return r.randbytes(row * h)
    if k < .7: return bytes(255 if (i // 3) % 2 else 0 for i in range(row * h))
    return bytes((i * 7 + i // row * 13) & 255 for i in range(row * h))

def soft(r, pdf, w, h, n):
    """Una `/SMask`, casi siempre con `/Matte` y del tamaño de la imagen."""
    if r.random() < .15: w, h = max(w // 2, 1), h + 1
    bits = r.choice([8, 8, 8, 1, 2, 4, 16])
    head = HEAD % (w, h) + " /BitsPerComponent %d /ColorSpace %s" % (bits, r.choice(["/DeviceGray"] * 15 + ["/DeviceRGB"]))
    if r.random() < .85:
        seen["con /Matte"] += 1
        head += " /Matte " + r.choice(["[%s]" % " ".join(r.choice(["0", "1", "0.5", "1", "0.25", "-1", "2"]) for _ in range(n))] * 9
                                      + ["[]", "7", "[0 (a)]", "[0 0]", "[1 1 1 1 1]"])
    if r.random() < .15: head += " /Decode [1 0]"
    if r.random() < .1: head += " /Interpolate true"
    data = plane(r, w, h, 1, bits)
    if r.random() < .05: data = data[:len(data) // 2]
    return pdf.stream(head, data, r.random() < .5)

def bare_mask(r, pdf, w, h):
    """Una `/Mask` sin `/ImageMask`: su valor es el alfa."""
    seen["/Mask sin /ImageMask"] += 1
    if r.random() < .5: w, h = r.randint(1, 40), r.randint(1, 40)
    bits = r.choice([1, 1, 2, 4, 8, 8, 16])
    space, n = r.choice([("/DeviceGray", 1)] * 6 + [("[/Indexed /DeviceRGB 1 <000000ffffff>]", 1), ("/DeviceRGB", 3), ("[/Indexed /DeviceGray 3 <004080ff>]", 1), (None, 1), ("7", 1)])
    head = HEAD % (w, h) + (" /ColorSpace " + space if space else "")
    if r.random() < .95: head += " /BitsPerComponent %d" % bits
    if r.random() < .2: head += " /ImageMask false"
    if r.random() < .2: head += " /Decode [1 0]"
    if r.random() < .08: return pdf.stream(HEAD % (2, 2) + " /Filter /JPXDecode", bytes.fromhex(JPX[r.choice([1, 1, 3])]))
    return pdf.stream(head, plane(r, w, h, n, bits), r.random() < .5)

def picture(r, pdf):
    w, h = (r.randint(1, 9), r.randint(1, 9)) if r.random() < .3 else (r.randint(1, 90), r.randint(1, 90))
    if r.random() < .12:
        n = r.choice([1, 3])
        own = soft(r, pdf, 2, 2, n) if r.random() < .8 else bare_mask(r, pdf, 2, 2)
        seen["JPX"] += 1
        return pdf.stream(HEAD % (2, 2) + " /Filter /JPXDecode" + r.choice(["", "", " /ColorSpace /DeviceRGB" if n == 3 else " /ColorSpace /DeviceGray"]) + " /SMask " + own, bytes.fromhex(JPX[n]))
    space, n, bits = r.choice([("/DeviceRGB", 3, 8)] * 4 + [("/DeviceGray", 1, 8)] * 2 + [("/DeviceGray", 1, 4), ("/DeviceGray", 1, 1), ("/DeviceRGB", 3, 16), ("[/Indexed /DeviceRGB 3 <ff000000ff000000ff808080>]", 1, 2)])
    head = HEAD % (w, h) + " /BitsPerComponent %d /ColorSpace %s" % (bits, space)
    if r.random() < .1: head += " /Decode [%s]" % " ".join(["1 0"] * n)
    if r.random() < .62: head += " /SMask " + soft(r, pdf, w, h, 3 if "Indexed" in space else n)
    else: head += " /Mask " + bare_mask(r, pdf, w, h)
    return pdf.stream(head, plane(r, w, h, n, bits), r.random() < .5)

def placed(r, name):
    s = r.choice([5, 9.5, 20, 37, 64, 90])
    k = r.random()
    if k < .55: m = (r.choice([s, -s]), 0, 0, r.choice([s, -s, s * .6]))
    elif k < .7: m = (0, s, -s, 0)
    else: m = (s * .8, s * .3, -s * .35, s * .9)
    x, y = r.choice([(50, 50), (20.5, 30.25), (r.uniform(0, 90), r.uniform(0, 90))])
    return "%s q %g %g %g %g %g %g cm /%s Do Q\n" % (r.choice(["", "/H gs", "0.2 0.4 0.9 rg", "1 0 0 rg"]), *m, x, y, name)

def noisy_stencil(r, pdf, w, h):
    """Más rectángulos de los que caben: se pinta como máscara de un color y, encogida, pide niveles."""
    seen["plantilla enorme"] += 1
    row = (w + 7) // 8
    style = r.random()
    if style < .5: data = b"".join(bytes([0x55 if y % 2 else 0xaa]) * row for y in range(h))
    else: data = r.randbytes(row * h)
    return pdf.stream(HEAD % (w, h) + " /ImageMask true" + r.choice(["", " /Decode [1 0]"]), data, True)

def document(r, stencils):
    pdf = Pdf()
    images = {"I%d" % k: picture(r, pdf) for k in range(8)}
    if stencils:
        huge = noisy_stencil(r, pdf, r.choice([2100, 2400]), r.choice([2050, 2300]))
        images["S"] = huge if a.unido else pdf.stream(HEAD % (1, 1) + " /BitsPerComponent 8 /ColorSpace /DeviceRGB /Mask " + huge, bytes([90, 20, 160]))
        shared = noisy_stencil(r, pdf, 700, 500)
        # Un píxel de color con una máscara enorme: también es de un solo color.
        images["T"] = pdf.stream(HEAD % (1, 1) + " /BitsPerComponent 8 /ColorSpace /DeviceRGB /Mask " + shared, bytes([10, 200, 90]))
    names = list(images)
    for k in range(4):
        text = "".join(placed(r, x) for x in r.sample(names, 4))
        if stencils: text += placed(r, "S") + placed(r, "T")
        pdf.page(text, images)
    return pdf.build()

def over_budget(kind):
    """Dos imágenes que juntas no caben: se reducen, con `/Matte` después y con `/Mask` gris mientras se leen."""
    pdf, side = Pdf(), 4800
    bits = lambda x: b"".join(bytes([x if y // 40 % 2 else 255 - x]) * (side // 8) for y in range(side))
    if kind == 0: own = " /SMask " + pdf.stream(HEAD % (side, side) + " /BitsPerComponent 1 /ColorSpace /DeviceGray /Matte [1]", bits(0x0f), True)
    else: own = " /Mask " + pdf.stream(HEAD % (side, side) + " /BitsPerComponent 1 /ColorSpace /DeviceGray", bits(0x3c), True)
    images = {k: pdf.stream(HEAD % (side, side) + " /BitsPerComponent 1 /ColorSpace /DeviceGray" + own, bits(x), True) for k, x in (("A", 0x33), ("B", 0x55))}
    pdf.page("0 0 1 rg 0 0 100 100 re f q 90 0 0 90 5 5 cm /A Do Q q 40 0 0 40 9 9 cm /B Do Q", images)
    seen["pasa del presupuesto"] += 1
    return pdf.build()

def spoiled(r, data):
    if not a.unido:
        # Solo dentro de los flujos: sin `xref` hay que recuperar el fichero, y eso es de `document`.
        data, spots = bytearray(data), [m.span(1) for m in re.finditer(rb"stream\n(.*?)\nendstream", data, re.S)
            if m.end(1) > m.start(1) and b"/FlateDecode" not in data[max(m.start() - 400, 0):m.start()].rsplit(b" obj", 1)[-1]]
        for lo, hi in r.sample(spots, len(spots) // 2):
            if r.random() < .3: k = r.randrange(lo, hi); data[k:hi] = bytes(hi - k)
            else:
                for _ in range(r.randint(1, 6)): data[r.randrange(lo, hi)] = r.getrandbits(8)
        return bytes(data)
    if r.random() < .5: return data[:r.randrange(len(data) // 3, len(data))]
    data = bytearray(data)
    for _ in range(r.randint(1, 12)): data[r.randrange(9, len(data))] = r.getrandbits(8)
    return bytes(data)

def run(cmd, env=None):
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=MOST, env=dict(os.environ, **(env or {})))
        return done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as e: return "plazo", e.stdout or b"", b""

ref = lambda name: os.path.join(a.refs, "referencia-" + name)
bad = []
with tempfile.TemporaryDirectory(prefix="comparar-mascaras") as tmp:
    r = random.Random(a.semilla)
    jobs = []
    # En tramos: cada uno es un proceso y van a la vez.
    step = max(a.muestras // 6, 1)
    for at in range(0, a.muestras, step):
        line = ["muestras", str(a.semilla * 1000000 + at), str(min(step, a.muestras - at))]
        jobs.append(("muestras", " ".join(line), [ref("fastr")] + line, [a.blood] + line, None))
    for k in range(a.ficheros):
        data = document(r, k % 5 == 0)
        if k % 4 == 3: data = spoiled(r, data); seen["mutados o cortados"] += 1
        path = os.path.join(tmp, "m%02d.pdf" % k)
        with open(path, "wb") as f: f.write(data)
    for k in range(2):
        with open(os.path.join(tmp, "m9%d.pdf" % k), "wb") as f: f.write(over_budget(k))
    for name in sorted(os.listdir(tmp)):
        path = os.path.join(tmp, name)
        case = path + ".images"; heavy = name.startswith("m9") and len(name) == 7
        if not heavy:
            with open(case, "w") as f: f.write("images 2000000 8000000 %s\n" % path)
            jobs.append(("images", path, [ref("image"), case], [a.blood, "image", case], None))
        case = path + ".dibujo"
        with open(case, "w") as f:
            for side in (100, 330): f.write("%s\t%d\t0\t0\t1 2 3 4\t\n" % (path, side))
        jobs.append(("dibujo", path, [ref("interp"), case, "dibujo"], [a.blood, "dibujo", case], {"TESEO_THREADS": r.choice(["1", "4"])}))
    taken, counts = collections.Counter(), collections.Counter()
    def one(job): return job, run(job[2], job[4]), run(job[3], job[4])
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for (kind, what, _, _, _), x, y in ex.map(one, jobs):
            counts[kind] += 1
            if kind == "muestras":
                for name, n in re.findall(r"([^:,]+): (\d+)", x[2].decode()): taken[name.strip()] += int(n)
            counts["píxeles" if kind == "muestras" else "imágenes" if kind == "images" else "páginas"] += \
                sum(int(l.split()[1]) for l in x[1].splitlines()) if kind == "muestras" else len(re.findall(rb"^img |^p ", x[1], re.M))
            counts["errores"] += x[1].count(b" E ")
            seen["/Matte deshecho"] += x[1].count(b" matte=true")
            if x[0] == 101 or b"PANIC" in x[1]: counts["pánicos de Rust"] += 1
            if kind == "dibujo" and not a.unido and x[0] == y[0] == 0:
                us, vs = x[1].split(b"\n"), y[1].split(b"\n")
                for i in range(min(len(us), len(vs))):
                    if b" ! contenido da" in us[i] and re.match(rb"p \d+ E ", vs[i]) and us[i].split()[1] == vs[i].split()[1]:
                        us[i] = vs[i]; counts["páginas pendientes de `damaged`"] += 1
                    elif us[i] != vs[i] and re.match(rb"p \d+ E ", us[i]) and re.match(rb"p \d+ E ", vs[i]):
                        us[i] = vs[i]; counts["páginas con el error de otra imagen"] += 1
                x, y = (0, b"\n".join(us), x[2]), (0, b"\n".join(vs), y[2])
            if x[:2] == y[:2] and x[0] in (0, 101): continue
            bad.append(what)
            if len(bad) <= 8:
                n = next((i for i, (u, v) in enumerate(zip(x[1], y[1])) if u != v), min(len(x[1]), len(y[1])))
                start = max(x[1].rfind(b"\n", 0, n) + 1, n - 150)
                print("DISTINTO", kind, what, "rust=%s blood=%s byte %d" % (x[0], y[0], n))
                print("  rust :", x[1][start:n + 130]); print("  blood:", y[1][start:n + 130], y[2][-200:].decode("utf-8", "replace"))
            if a.guardar and os.path.isfile(what): os.makedirs(a.guardar, exist_ok=True); shutil.copy(what, a.guardar)
few = [n for n in ("derecha", "derecha recortada", "máscara derecha", "máscara derecha recortada", "niveles", "puntos") if taken[n] < (60 if n == "puntos" else 1000)]
few += [n for n in ("/Matte deshecho", "/Mask sin /ImageMask", "plantilla enorme") if seen[n] < 8]
print("caminos:", ", ".join("%s %d" % kv for kv in list(taken.items()) + sorted(seen.items())))
if few: print("POCOS casos de:", ", ".join(few))
print(", ".join("%s %d" % kv for kv in counts.items()) + "; %d distintos, %.0f s" % (len(bad), time.time() - t0))
sys.exit(1 if bad or few else 0)
