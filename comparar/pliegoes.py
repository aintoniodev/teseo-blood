"""Compara `pliego` de Blood con el de Rust, programa entero contra programa entero.

    python3 -I comparar/pliegoes.py BLOOD RELEASE_DE_RUST [--todo] [--trabajo DIR] [--teseo RUTA]
                                    [--modos COMPARAR REFERENCIA]

BLOOD es el binario que deja `pliego/build.sh`; RELEASE_DE_RUST, la carpeta con `pliego` y `examples/sintetico`
(`cargo build --release -p pliego --example ...` en `pliego/`). Cada caso se ejecuta en dos carpetas nuevas con las
mismas rutas relativas y se comparan el código de salida, la salida estándar, la de errores y todos los archivos
creados, byte a byte. Solo se normaliza la línea de tiempos («medir N ms, restaurar y escribir N ms»). Con un
argumento que no es UTF-8 los dos entran en pánico: ahí solo se comparan el código y los archivos.

Con `--modos`, además, el codificador JPEG con 1, 2, 8 y todos los hilos, el PDF, el informe y los lectores sobre datos
mutados, en el mismo proceso.
"""

import argparse
import base64
import concurrent.futures
import glob
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

REALES = "/tmp/teseo-blood/arena/pdf-arena/out/reales"


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("--todo", action="store_true")
    p.add_argument("--trabajo")
    p.add_argument("--teseo", default="/tmp/teseo-blood/rust-prog/release/teseo")
    p.add_argument("--modos", nargs=2)
    p.add_argument("--solo", help="solo los casos cuyo nombre contiene esto")
    return p.parse_args()


# ---------------------------------------------------------------------------
# Entradas

def ppm(w, h, pixels, head=None):
    return (head if head is not None else b"P6\n%d %d\n255\n" % (w, h)) + pixels


def gradient(w, h, seed=0):
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes(((x * 255 // max(w, 1) + seed) & 255, y * 255 // max(h, 1), 128))
    return bytes(out)


def noise(w, h, seed):
    r = random.Random(seed)
    return r.randbytes(w * h * 3)


def page_like(w, h, seed):
    """Papel con sombra y renglones oscuros: algo que el motor sepa medir."""
    r = random.Random(seed)
    out = bytearray()
    for y in range(h):
        row = bytearray()
        line = (y // 18) % 2 == 0 and 40 < y < h - 40 and y % 18 < 7
        for x in range(w):
            v = 225 - 40 * x // max(w, 1) + r.randrange(-3, 4)
            if line and w // 8 < x < w - w // 8 and (x // 9) % 4:
                v = 40
            row += bytes((v, v, max(v - 12, 0)))
        out += row
    return bytes(out)


def jpeg_of_pdf(data):
    """Los JPEG incrustados en un PDF escrito por Pliego."""
    out = []
    for m in re.finditer(rb"/DCTDecode /Length (\d+) >>\nstream\n", data):
        n = int(m.group(1))
        out.append(data[m.end():m.end() + n])
    return out


def app(marker, body):
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def with_segment(jpeg, seg):
    return jpeg[:2] + seg + jpeg[2:]


def jfif(units, dpi):
    return app(0xE0, b"JFIF\0\x01\x01" + bytes((units,)) + struct.pack(">HH", dpi, dpi) + b"\0\0")


def exif(orientation, little=False, ifd=8, count=1, tag=0x0112):
    e = "<" if little else ">"
    tiff = (b"II" if little else b"MM") + struct.pack(e + "HI", 42, ifd)
    tiff += struct.pack(e + "HHHIHHI", count, tag, 3, 1, orientation, 0, 0)
    return app(0xE1, b"Exif\0\0" + tiff)


def without_jfif(jpeg):
    """Sin el APP0 que pone Pliego."""
    n = struct.unpack(">H", jpeg[4:6])[0]
    return jpeg[:2] + jpeg[4 + n:] if jpeg[2:4] == b"\xff\xe0" else jpeg


class Pdf:
    """Un PDF mínimo: objetos numerados desde 1, el 1 es el catálogo y el 2 el árbol."""

    def __init__(self):
        self.objects = {}
        self.next = 3
        self.pages = []

    def add(self, body):
        n = self.next
        self.next += 1
        self.objects[n] = body
        return n

    def stream(self, entries, data, flate=False):
        if flate:
            data = zlib.compress(data, 6)
            entries += " /Filter /FlateDecode"
        return self.add(b"<< %s /Length %d >>\nstream\n" % (entries.encode(), len(data)) + data + b"\nendstream")

    def image(self, w, h, rgb, extra="", space="/DeviceRGB", bits=8, flate=True):
        return self.stream("/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent %d %s"
                           % (w, h, space, bits, extra), rgb, flate)

    def dct(self, w, h, jpeg, space="/DeviceRGB", extra=""):
        return self.stream("/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 "
                           "/Filter /DCTDecode %s" % (w, h, space, extra), jpeg)

    def page(self, media, content, xobjects=(), extra="", resources=""):
        c = self.stream("", content.encode())
        x = " ".join("/%s %d 0 R" % (k, v) for k, v in xobjects)
        n = self.add(b"<< /Type /Page /Parent 2 0 R /MediaBox [%s] /Contents %d 0 R /Resources << /XObject << %s >> %s >> "
                     b"%s >>" % (" ".join(str(v) for v in media).encode(), c, x.encode(), resources.encode(),
                                 extra.encode()))
        self.pages.append(n)
        return n

    def bytes(self):
        self.objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        kids = " ".join("%d 0 R" % p for p in self.pages)
        self.objects[2] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(self.pages), kids.encode())
        out = bytearray(b"%PDF-1.7\n")
        offsets = {}
        for n in sorted(self.objects):
            offsets[n] = len(out)
            out += b"%d 0 obj\n" % n + self.objects[n] + b"\nendobj\n"
        xref = len(out)
        size = max(self.objects) + 1
        out += b"xref\n0 %d\n0000000000 65535 f \n" % size
        for n in range(1, size):
            out += b"%010d 00000 n \n" % offsets.get(n, 0)
        out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
        return bytes(out)


def scan_pdf(media, content, w=300, h=420, rgb=None, extra="", resources="", image_extra="", jpeg=None):
    p = Pdf()
    if rgb is None:
        rgb = page_like(w, h, 5)
    im = p.dct(w, h, jpeg, extra=image_extra) if jpeg else p.image(w, h, rgb, image_extra)
    p.page(media, content, [("I", im)], extra, resources)
    return p.bytes()


def built_pdfs(jpegs):
    """(nombre, bytes) de PDF hechos para cada condición de `input`."""
    w, h = 300, 420
    mw, mh = 144, 201.6  # 150 ppp
    full = "q %s 0 0 %s 0 0 cm /I Do Q" % (mw, mh)
    box = (0, 0, mw, mh)
    out = []

    def add(name, data):
        out.append((name, data))

    add("nativa", scan_pdf(box, full))
    add("nativa_dct", scan_pdf(box, full, jpeg=jpegs["page"]))
    add("casi_medio_pixel", scan_pdf(box, "q %s 0 0 %s 0.23 -0.23 cm /I Do Q" % (mw, mh)))
    add("mas_de_medio_pixel", scan_pdf(box, "q %s 0 0 %s 0.25 0 cm /I Do Q" % (mw, mh)))
    add("margen_90", scan_pdf((0, 0, 200, 300), "q 190 0 0 285 5 7 cm /I Do Q"))
    add("margen_89", scan_pdf((0, 0, 200, 300), "q 178 0 0 300 0 0 cm /I Do Q"))
    add("margen_81", scan_pdf((0, 0, 200, 300), "q 180 0 0 270 5 7 cm /I Do Q"))
    for r in (90, 180, 270):
        add("giro_%d" % r, scan_pdf(box, full, extra="/Rotate %d" % r))
    add("unidad_2", scan_pdf(box, full, extra="/UserUnit 2"))
    add("recortada", scan_pdf(box, full, extra="/CropBox [10 10 130 190]"))
    add("media_desplazada", scan_pdf((20, 30, 20 + mw, 30 + mh), "q %s 0 0 %s 20 30 cm /I Do Q" % (mw, mh)))
    add("espejo", scan_pdf(box, "q %s 0 0 %s %s 0 cm /I Do Q" % (-mw, mh, mw)))
    add("boca_abajo", scan_pdf(box, "q %s 0 0 %s 0 %s cm /I Do Q" % (mw, -mh, mh)))
    add("inclinada", scan_pdf(box, "q %s 3 -3 %s 0 0 cm /I Do Q" % (mw, mh)))
    add("alfa", scan_pdf(box, "/G gs " + full, resources="/ExtGState << /G << /ca 0.5 >> >>"))
    add("mezcla", scan_pdf(box, "/G gs " + full, resources="/ExtGState << /G << /BM /Multiply >> >>"))
    add("recorte", scan_pdf(box, "q 10 10 100 150 re W n " + full + " Q"))
    add("fondo_y_texto_oculto", scan_pdf(
        box, "1 g 0 0 %s %s re f " % (mw, mh) + full + " BT 3 Tr /F 12 Tf 10 10 Td (ocr) Tj ET",
        resources="/Font << /F << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"))
    add("texto_encima", scan_pdf(
        box, full + " BT /F 24 Tf 10 100 Td (Hola mundo) Tj ET",
        resources="/Font << /F << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"))
    add("rectangulo_encima", scan_pdf(box, full + " 0 g 0 0 50 50 re f"))
    add("dos_veces", scan_pdf(box, full + " q 40 0 0 40 0 0 cm /I Do Q"))
    add("imagen_pequena", scan_pdf(box, full, w=99, h=420, rgb=noise(99, 420, 1)))
    add("imagen_justa", scan_pdf(box, full, w=100, h=140, rgb=noise(100, 140, 2)))
    add("apaisada", scan_pdf((0, 0, mh, mw), "q %s 0 0 %s 0 0 cm /I Do Q" % (mh, mw), w=420, h=300))
    add("pixeles_no_cuadrados", scan_pdf((0, 0, 200, 300), "q 200 0 0 300 0 0 cm /I Do Q", w=300, h=420))
    add("pagina_enorme", scan_pdf((0, 0, 1000000, 1400000), "q 1000000 0 0 1400000 0 0 cm /I Do Q"))
    add("pagina_infinita", scan_pdf((0, 0, 100, 100), "q 100 0 0 100 0 0 cm /I Do Q", extra="/UserUnit 1e400"))
    add("pagina_diminuta", scan_pdf((0, 0, 0.001, 0.0014), "q 0.001 0 0 0.0014 0 0 cm /I Do Q"))
    add("unidad_minima", scan_pdf(box, full, extra="/UserUnit 1e-300"))
    add("pagina_sin_area", scan_pdf((0, 0, 0, 100), full))
    add("sin_contenido", scan_pdf((0, 0, 72, 72), ""))
    add("enorme_sin_imagen", scan_pdf((0, 0, 14400, 14400), "0 g 0 0 10 10 re f"))

    p = Pdf()
    im = p.image(w, h, page_like(w, h, 8))
    form = p.stream("/Subtype /Form /BBox [0 0 1 1] /Resources << /XObject << /I %d 0 R >> >>" % im, b"/I Do")
    p.page(box, "q %s 0 0 %s 0 0 cm /F Do Q" % (mw, mh), [("F", form)])
    add("dentro_de_un_formulario", p.bytes())

    p = Pdf()
    im = p.image(w, h, page_like(w, h, 9))
    red = p.image(1, 1, b"\xff\x00\x00")
    ap = p.stream("/Subtype /Form /BBox [0 0 1 1] /Resources << /XObject << /S %d 0 R >> >>" % red, b"/S Do")
    note = p.add(b"<< /Subtype /Stamp /Rect [0 0 36 36] /AP << /N %d 0 R >> >>" % ap)
    p.page(box, full, [("I", im)], "/Annots [%d 0 R]" % note)
    add("con_sello", p.bytes())

    p = Pdf()
    im = p.image(w, h, page_like(w, h, 10))
    link = p.add(b"<< /Subtype /Link /Rect [0 0 36 36] >>")
    p.page(box, full, [("I", im)], "/Annots [%d 0 R]" % link)
    add("con_enlace", p.bytes())

    p = Pdf()
    mask = p.stream("/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8"
                    % (w, h), bytes((x % 256 for x in range(w * h))), True)
    im = p.image(w, h, page_like(w, h, 11), "/SMask %d 0 R" % mask)
    p.page(box, full, [("I", im)])
    add("con_mascara", p.bytes())

    p = Pdf()
    im = p.image(w, h, page_like(w, h, 12)[: w * h], space="/DeviceGray")
    p.page(box, full, [("I", im)])
    add("gris", p.bytes())

    p = Pdf()
    im = p.stream("/Type /XObject /Subtype /Image /Width 320 /Height 448 /ImageMask true /BitsPerComponent 1",
                  noise(320, 448, 3)[: 40 * 448], True)
    p.page(box, "0 g " + full, [("I", im)])
    add("plantilla", p.bytes())

    p = Pdf()
    im = p.image(w, h, page_like(w, h, 13)[: w * h * 3 // 2])
    p.page(box, full, [("I", im)])
    add("imagen_corta", p.bytes())

    p = Pdf()
    for k in range(4):
        a = p.image(w, h, page_like(w, h, 20 + k))
        p.page(box, full, [("I", a)])
    p.page((0, 0, 100, 140), "0.2 0.4 0.8 rg 10 10 m 90 130 l 90 10 l f")
    add("libro", p.bytes())

    p = Pdf()
    im = p.image(w, h, page_like(w, h, 30))
    p.page(box, full, [("I", im)])
    bad = p.image(w, h, page_like(w, h, 31), flate=False, extra="/Filter /FlateDecode")
    p.page(box, full, [("I", bad)])
    add("segunda_rota", p.bytes())

    p = Pdf()
    add("sin_paginas", p.bytes())
    return out


def corpus_jpegs(limit):
    """JPEG sueltos sacados de los PDF reales: grises, CMYK, progresivos."""
    found = {}
    files = sorted(glob.glob(REALES + "/**/*.pdf", recursive=True))
    for path in files:
        if os.path.getsize(path) > 600_000:
            continue
        data = open(path, "rb").read()
        for m in re.finditer(rb"DCTDecode[^>]{0,200}>>\s*stream\r?\n(?=\xff\xd8\xff)", data):
            end = data.find(b"endstream", m.end())
            jpeg = data[m.end():end].rstrip(b"\r\n")
            comps, progressive = frame(jpeg)
            key = (comps, progressive, b"Adobe" in jpeg[:2000], b"Exif" in jpeg[:2000])
            have = found.setdefault(key, [])
            if len(have) < limit and 200 < len(jpeg) < 200_000:
                have.append(jpeg)
    return [j for k in sorted(found) for j in found[k]]


def frame(jpeg):
    pos = 2
    while pos + 4 <= len(jpeg) and jpeg[pos] == 0xFF:
        m = jpeg[pos + 1]
        n = struct.unpack(">H", jpeg[pos + 2:pos + 4])[0]
        if m in (0xC0, 0xC1, 0xC2) and pos + 9 < len(jpeg):
            return jpeg[pos + 9], m == 0xC2
        pos += 2 + n
    return 0, False


def pages_of(teseo, d, path):
    """Cuántas páginas ve el `teseo` de Rust; 0 si no lo abre."""
    try:
        p = subprocess.run([teseo, path, "1", os.path.join(d, "_n")], capture_output=True, timeout=30)
        if p.returncode == 2:
            p = subprocess.run([teseo, path, "1", os.path.join(d, "_n"), "1"], capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        return 10_000
    finally:
        for f in glob.glob(os.path.join(d, "_n_p*.ppm")):
            os.remove(f)
    m = re.search(rb'"paginas":(\d+)', p.stdout)
    return int(m.group(1)) if m else 0


def make_inputs(args, d):
    """Escribe las entradas en `d` y devuelve los nombres por grupos."""
    groups = {}

    def put(group, name, data):
        with open(os.path.join(d, name), "wb") as f:
            f.write(data)
        groups.setdefault(group, []).append(name)

    sint = os.path.join(args.rust, "examples", "sintetico")
    specs = [(900, 1200, "texto", 2.3, 1, False), (700, 1000, "reglada", -3.1, 2, False),
             (640, 900, "grabado", 0.0, 3, False), (800, 1100, "mixta", 4.4, 4, False),
             (1000, 1300, "texto", -4.0, 5, True), (1500, 2100, "mixta", 1.1, 6, False),
             (301, 397, "texto", 0.7, 7, False), (1100, 800, "reglada", -1.0, 8, True)]
    if args.todo:
        for k in range(40):
            specs.append((400 + 97 * (k % 11), 500 + 131 * (k % 9), ["texto", "reglada", "grabado", "mixta"][k % 4],
                          (k % 13) - 6.0, 100 + k, k % 5 == 0))
    for i, (w, h, style, skew, seed, desk) in enumerate(specs):
        tmp = os.path.join(d, "_s")
        cmd = [sint, tmp, "--uno", str(w), str(h), style, str(skew), str(seed)] + (["mesa"] if desk else [])
        subprocess.run(cmd, check=True, capture_output=True)
        made = [f for f in os.listdir(tmp) if f.endswith(".ppm") and "verdad" not in f]
        os.replace(os.path.join(tmp, made[0]), os.path.join(d, "s%d.ppm" % i))
        groups.setdefault("sint", []).append("s%d.ppm" % i)
        shutil.rmtree(tmp)

    # JPEG de partida: los que escribe el propio Pliego de Rust.
    base = os.path.join(d, "_base.pdf")
    put("aux", "page.ppm", ppm(300, 420, page_like(300, 420, 5)))
    put("aux", "color.ppm", ppm(64, 40, gradient(64, 40)))
    jpegs = {}
    for name in ("page", "color"):
        subprocess.run([os.path.join(args.rust, "pliego"), os.path.join(d, name + ".ppm"), "-o", base,
                        "--sin-limpiar", "--sin-enderezar", "--sin-centrar"], check=True, capture_output=True)
        jpegs[name] = jpeg_of_pdf(open(base, "rb").read())[0]
    os.remove(base)

    color = without_jfif(jpegs["color"])
    put("jpeg", "simple.jpg", jpegs["page"])
    put("jpeg", "sin_jfif.jpg", color)
    for units, dpi in ((1, 99), (1, 100), (1, 150), (1, 2400), (1, 2401), (2, 150), (0, 300), (1, 0), (1, 65535)):
        put("jpeg", "jfif_%d_%d.jpg" % (units, dpi), with_segment(color, jfif(units, dpi)))
    for o in range(0, 10):
        put("jpeg", "giro_%d.jpg" % o, with_segment(jpegs["color"], exif(o, little=o % 2 == 0)))
    put("jpeg", "exif_ifd_fuera.jpg", with_segment(color, exif(6, ifd=0xFFFFFFF0)))
    put("jpeg", "exif_muchas.jpg", with_segment(color, exif(6, count=0xFFFF, tag=0x1234)))
    put("jpeg", "exif_sin_orden.jpg", with_segment(color, app(0xE1, b"Exif\0\0XX")))
    put("jpeg", "adobe.jpg", with_segment(color, app(0xEE, b"Adobe\0\x64\0\0\0\0\x01")))
    put("jpeg", "relleno.jpg", with_segment(color, b"\xff\xff\xff" + app(0xFE, b"nota")))
    put("jpeg", "enorme.jpg", color.replace(struct.pack(">HH", 40, 64), struct.pack(">HH", 60000, 60000)))
    put("jpeg", "sin_ancho.jpg", color.replace(struct.pack(">HH", 40, 64), struct.pack(">HH", 40, 0)))
    put("jpeg", "otra_medida.jpg", color.replace(struct.pack(">HH", 40, 64), struct.pack(">HH", 41, 64)))
    r = random.Random(7)
    for cut in (3, 4, 20, 100, 170, 600, len(color) // 2, len(color) - 2, len(color) - 1):
        put("roto", "corto_%d.jpg" % cut, color[:cut])
    for k in range(120 if args.todo else 24):
        m = bytearray(jpegs["color" if k % 2 else "page"])
        for _ in range(1 + k % 3):
            at = r.randrange(2, len(m) if k % 4 else min(len(m), 700))
            m[at] = r.randrange(256)
        put("roto", "mutado_%d.jpg" % k, bytes(m))
    for i, j in enumerate(corpus_jpegs(12 if args.todo else 3)):
        put("corpus_jpeg", "c%d.jpg" % i, j)

    px = gradient(30, 20)
    for i, (head, body) in enumerate([
        (b"P6\n# nota\n30 20\n255\n", px), (b"P6 30 20 255 ", px), (b"P6\r\n30\t20\r\n255\r\n", px),
        (b"P6#c\n30#d\n20 255\x0c", px), (b"P6\n30 20\n255\n", px + b"sobra"), (b"P630 20 255\n", px),
    ]):
        put("ppm", "v%d.ppm" % i, head + body)
    put("ppm", "punto.ppm", ppm(1, 1, b"\x10\x80\xf0"))
    put("ppm", "tira.ppm", ppm(1, 300, noise(1, 300, 4)))
    put("ppm", "raya.ppm", ppm(300, 1, noise(300, 1, 5)))
    put("ppm", "ruido.ppm", ppm(257, 193, noise(257, 193, 6)))
    put("ppm", "blanco.ppm", ppm(200, 260, b"\xff" * (200 * 260 * 3)))
    put("ppm", "negro.ppm", ppm(200, 260, b"\0" * (200 * 260 * 3)))
    for i, data in enumerate([b"P6", b"P6\n10", b"P6\n10 10\n255", b"P6\n10 10\n255\nabc", b"P6\n10 10\n65535\n",
                              b"P6\n99999999999 99999999999\n255\n", b"P6\n30000 30000\n255\n", b"P6\n0 5\n255\n",
                              b"P6\n#", b"P6\n-1 2\n255\n", b"P6\n20000 20000\n255\n", b"P6\n4294967295 4294967295\n255\n",
                              b"P6\n4294967296 1\n255\n", b"P6 1 1 254 \0\0\0", b"P6\x0b1 1 255 \0\0\0"]):
        put("roto", "m%d.ppm" % i, data)
    put("ppm", "ancha.ppm", ppm(65536, 2, b"\x80" * (65536 * 6)))

    put("roto", "vacio", b"")
    put("roto", "gif", b"GIF89a....")
    put("roto", "cabecera.pdf", b"%PDF-1.4\nbasura")
    put("roto", "solo_marca.pdf", b"%PDF-")
    put("roto", "ff", b"\xff\xd8\xff")
    put("roto", "marca_lejos.pdf", b" " * 1019 + b"%PDF-1.4")
    put("roto", "marca_muy_lejos.pdf", b" " * 1020 + b"%PDF-1.4")

    for name, data in built_pdfs(jpegs):
        put("pdf", name + ".pdf", data)
    good = open(os.path.join(d, "libro.pdf"), "rb").read()
    for cut in (9, 100, len(good) // 3, len(good) // 2, len(good) - 40, len(good) - 7):
        put("roto", "corto_%d.pdf" % cut, good[:cut])
    for k in range(60 if args.todo else 14):
        m = bytearray(good)
        for _ in range(1 + k % 5):
            at = r.randrange(len(m))
            m[at] = r.randrange(256)
        put("roto", "mutado_%d.pdf" % k, bytes(m))

    reales = sorted(glob.glob(REALES + "/**/*.pdf", recursive=True))
    scans = []
    for path in reales:
        if os.path.getsize(path) > (2_000_000 if args.todo else 120_000):
            continue
        data = open(path, "rb").read()
        if re.search(rb"/(DCTDecode|CCITTFaxDecode|JBIG2Decode|JPXDecode)", data):
            scans.append(path)
    random.Random(11).shuffle(scans)
    # Un libro de cientos de páginas llenaría el disco de PPM: se dejan los cortos.
    short = []
    for path in scans:
        if pages_of(args.teseo, d, path) <= (6 if args.todo else 3):
            short.append(path)
            if len(short) >= (400 if args.todo else 36):
                break
    groups["reales"] = short
    return groups


# ---------------------------------------------------------------------------
# Casos

def cases(groups, todo):
    """(nombre, argumentos, opciones). Las rutas de entrada van bajo `in/`."""
    out = []

    def case(name, argv, **kw):
        out.append((name, argv, kw))

    def i(name):
        return "in/" + name

    both = ["-o", "s.pdf", "--informe", "i.html", "--ppm", "p"]
    flags = [[], ["--calidad", "1"], ["--calidad", "100"], ["--contraste", "60", "--amarillo", "80"],
             ["--nitidez", "100", "--fuerza", "35"], ["--angulo", "-7.5"], ["--desplazar", "12"],
             ["--sin-enderezar", "--sin-centrar"], ["--sin-igualar", "--sin-limpiar", "--sin-transparencia"],
             ["--fuerza", "0", "--nitidez", "0"], ["--angulo", "1e30", "--desplazar", "-1e30"], ["--calidad", "+75"]]
    for k, name in enumerate(groups["sint"]):
        case("sint " + name, [i(name)] + both + flags[k % len(flags)])
    for k, f in enumerate(flags):
        case("opciones %s" % " ".join(f), [i(groups["sint"][k % 4])] + both + f)
    case("libro de imágenes", [i(n) for n in groups["sint"][:5]] + both)
    case("libro mezclado", [i(groups["sint"][0]), i("libro.pdf"), i("simple.jpg"), i("giro_6.jpg")] + both)
    case("libro sin igualar", [i(n) for n in groups["sint"][:4]] + both + ["--sin-igualar"])
    case("libro con error en medio", [i(groups["sint"][0]), i("segunda_rota.pdf")] + both)
    case("libro con entrada rota", [i(groups["sint"][0]), i("m3.ppm")] + both)
    for t in ("1", "2", "8"):
        case("hilos %s" % t, [i("libro.pdf"), i(groups["sint"][5])] + both, env={"TESEO_THREADS": t, "PLIEGO_THREADS": t})
    for name in groups["jpeg"] + groups["corpus_jpeg"]:
        case("jpeg " + name, [i(name)] + both)
    for name in groups["ppm"]:
        if name == "ancha.ppm":
            case("ancha al JPEG", [i(name), "-o", "s.pdf"])
            case("ancha al informe", [i(name), "--informe", "i.html"])
            case("ancha al PPM", [i(name), "--ppm", "p", "--sin-limpiar"])
        else:
            case("ppm " + name, [i(name)] + both)
    for name in groups["pdf"]:
        case("pdf " + name, [i(name)] + both)
        if name in ("nativa.pdf", "libro.pdf", "con_sello.pdf", "texto_encima.pdf", "pagina_enorme.pdf", "giro_90.pdf"):
            case("lado 200 " + name, [i(name), "--lado", "200"] + both)
            case("lado 0 " + name, [i(name), "--lado", "0"] + both)
    case("lado enorme", [i("nativa.pdf"), "--lado", "4294967295"] + both)
    case("lado 70000", [i("libro.pdf"), "--lado", "70000", "-o", "s.pdf"])
    for name in groups["roto"]:
        case("roto " + name, [i(name)] + both)
    for path in groups["reales"]:
        case("real " + os.path.relpath(path, REALES), ["real.pdf"] + both + ["--lado", "900"] if len(path) % 3 == 0
             else ["real.pdf"] + both, link=path, slow=True)

    ok = i("color.ppm")
    bad = [[], ["-h"], ["--help"], ["--ayuda"], [ok, "-h"], ["--nada", "-h"], ["-h", "--nada"], [ok], ["-o", "s.pdf"],
           [ok, "-o"], [ok, "--salida"], [ok, "--informe"], [ok, "--ppm"], [ok, "--lado"], [ok, "--calidad"],
           [ok, "--lado", "x"], [ok, "--lado", "-1"], [ok, "--lado", ""], [ok, "--lado", "4294967296"],
           [ok, "--lado", "+"], [ok, "--calidad", "0"], [ok, "--calidad", "101"], [ok, "--calidad", "255"],
           [ok, "--calidad", "256"], [ok, "--calidad", "9.5"], [ok, "--calidad", " 9"], [ok, "--contraste", "101"],
           [ok, "--contraste", "-0.001"], [ok, "--contraste", "nan"], [ok, "--contraste", "x"], [ok, "--contraste", ""],
           [ok, "--amarillo", "inf"], [ok, "--nitidez", "1_0"], [ok, "--fuerza", "0x10"], [ok, "--angulo", "inf"],
           [ok, "--angulo", "-infinity"], [ok, "--angulo", "NaN"], [ok, "--angulo", "1e39"], [ok, "--angulo", "."],
           [ok, "--angulo", "1,5"], [ok, "--desplazar", "nan"], [ok, "--desplazar", "1e"], [ok, "-x"], [ok, "--"],
           ["--calidad", "0", "--nada"], [ok, "--sin-nada", "-o", "s.pdf"]]
    for k, argv in enumerate(bad):
        case("argumentos %d %s" % (k, " ".join(argv)), argv)
    for k, argv in enumerate([
        ["-", "-o", "s.pdf"], [ok, "-o", "s.pdf", "-o", "t.pdf"], [ok, "--contraste", "-0", "-o", "s.pdf"],
        [ok, "--angulo", "-0", "--desplazar", "+.5e1", "-o", "s.pdf"], [ok, "--fuerza", "100.0000000001", "-o", "s.pdf"],
        [ok, "--fuerza", "100.000001", "-o", "s.pdf"], [ok, "--nitidez", "1.", "-o", "s.pdf"],
        [ok, "--angulo", "1e999999999999999999999", "-o", "s.pdf"], [ok, "--angulo", "3.4028235677973366e38", "-o", "s.pdf"],
        [ok, "--angulo", "1.00000005960464477539062500001", "-o", "s.pdf"], ["-o", "-h", ok], [ok, "-o", ""],
        ["", "-o", "s.pdf"], ["in/no-existe", "-o", "s.pdf"], ["in", "-o", "s.pdf"], ["/dev/null", "-o", "s.pdf"],
        ["in/color.ppm/x", "-o", "s.pdf"], ["x" * 300, "-o", "s.pdf"], [ok, "in/no-existe", "-o", "s.pdf"],
    ]):
        case("rutas %d" % k, argv)

    case("salida sin carpeta", [ok, "-o", "no/hay.pdf"])
    case("informe sin carpeta", [ok, "-o", "s.pdf", "--informe", "no/hay.html"])
    case("ppm sin carpeta", [ok, "-o", "s.pdf", "--ppm", "no/hay"])
    case("salida es carpeta", [ok, "-o", "d"], mkdir="d")
    case("salida es carpeta con informe", [ok, "-o", "d", "--informe", "i.html"], mkdir="d")
    case("informe es carpeta", [ok, "-o", "s.pdf", "--informe", "d"], mkdir="d")
    case("ppm es carpeta", [ok, "-o", "s.pdf", "--ppm", "p"], mkdir="p-0001.ppm")
    case("carpeta de solo lectura", [ok, "-o", "d/s.pdf"], mkdir="d", readonly="d")
    case("salida e informe iguales", [ok, "-o", "s.x", "--informe", "s.x"])
    case("salida e informe iguales, libro", [i("libro.pdf"), "-o", "s.x", "--informe", "s.x"])
    case("salida sobre la entrada", ["real.pdf", "-o", "real.pdf"], copy="libro.pdf")
    case("salida sobre una imagen", ["real.pdf", "-o", "real.pdf"], copy="simple.jpg")
    case("salida muy larga", [ok, "-o", "s" * 250])
    case("nombre raro", [ok, "-o", "ñ <&\"'>.pdf", "--informe", "í.html", "--ppm", "é "])
    for blocks in (0, 1, 8, 40):
        case("disco lleno %d" % blocks, [i(groups["sint"][0]), "-o", "s.pdf", "--informe", "i.html"], fsize=blocks)
        case("disco lleno ppm %d" % blocks, [i(groups["sint"][0]), "-o", "s.pdf", "--ppm", "p"], fsize=blocks)
        case("disco lleno solo pdf %d" % blocks, [i("color.ppm"), "-o", "s.pdf"], fsize=blocks)
    case("salida cerrada con ayuda", ["-h"], shell=">&-")
    case("errores cerrados", [ok, "-o", "s.pdf"], shell="2>&-")
    case("errores cerrados y fallo", ["-o", "s.pdf"], shell="2>&-")
    case("tubería de ayuda rota", ["-h"], broken=1, only_code=True)
    case("tubería de errores rota", [ok, "-o", "s.pdf"], broken=2)
    case("tubería de errores rota y fallo", ["-o", "s.pdf"], broken=2)
    case("argumento no UTF-8", [ok, "-o", b"s\xff.pdf"], only_code=True)
    case("argumento no UTF-8 tras otro error", ["--calidad", "0", b"\xff"])
    case("argumento no UTF-8 tras la ayuda", ["-h", b"\xff"])
    case("entrada por tubería", ["/dev/stdin", "-o", "s.pdf"], stdin="color.ppm")
    case("ppm grande por tubería", ["/dev/stdin", "-o", "s.pdf"], stdin=groups["sint"][0])
    return out


TIMES = re.compile(rb"medir \d+ ms, restaurar y escribir \d+ ms")


def snapshot(d):
    out = {}
    for root, dirs, files in os.walk(d):
        for name in files:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, d)
            rel = re.sub(r"\.pliego-\d+$", ".pliego-PID", rel)
            with open(path, "rb") as f:
                out[rel] = f.read()
    return out


def run_one(binary, work, inputs, argv, kw):
    d = tempfile.mkdtemp(dir=work)
    try:
        os.symlink(inputs, os.path.join(d, "in"))
        if "mkdir" in kw:
            os.mkdir(os.path.join(d, kw["mkdir"]))
        if "readonly" in kw:
            os.chmod(os.path.join(d, kw["readonly"]), 0o555)
        if "link" in kw:
            os.symlink(kw["link"], os.path.join(d, "real.pdf"))
        if "copy" in kw:
            shutil.copyfile(os.path.join(inputs, kw["copy"]), os.path.join(d, "real.pdf"))
        env = dict(os.environ)
        env.pop("TESEO_THREADS", None)
        env.pop("PLIEGO_THREADS", None)
        env.update(kw.get("env", {}))
        cmd = [binary] + argv
        if "fsize" in kw:
            # Sin la señal, pasar del tope da «File too large», como un disco lleno.
            cmd = ["/bin/sh", "-c", "trap '' XFSZ; ulimit -f %d; exec \"$@\"" % kw["fsize"], "sh"] + cmd
        if "shell" in kw:
            cmd = ["/bin/sh", "-c", "exec \"$@\" " + kw["shell"], "sh"] + cmd
        stdin = subprocess.DEVNULL
        feed = None
        if "stdin" in kw:
            stdin = None
            with open(os.path.join(inputs, kw["stdin"]), "rb") as f:
                feed = f.read()
        timeout = 90 if kw.get("slow") else 180
        try:
            if "broken" in kw:
                r, w = os.pipe()
                os.close(r)
                which = {"stdout": w} if kw["broken"] == 1 else {"stderr": w}
                other = {"stderr": subprocess.PIPE} if kw["broken"] == 1 else {"stdout": subprocess.PIPE}
                p = subprocess.run(cmd, cwd=d, env=env, stdin=stdin, timeout=timeout, **which, **other)
                os.close(w)
            else:
                p = subprocess.run(cmd, cwd=d, env=env, stdin=stdin, input=feed, capture_output=True, timeout=timeout) \
                    if feed is None else subprocess.run(cmd, cwd=d, env=env, input=feed, capture_output=True,
                                                        timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        if "readonly" in kw:
            os.chmod(os.path.join(d, kw["readonly"]), 0o755)
        os.remove(os.path.join(d, "in"))
        if "link" in kw:
            os.remove(os.path.join(d, "real.pdf"))
        err = TIMES.sub(b"medir N ms, restaurar y escribir N ms", p.stderr or b"")
        return p.returncode, p.stdout or b"", err, snapshot(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def describe(a, b):
    (ca, oa, ea, fa), (cb, ob, eb, fb) = a, b
    out = []
    if ca != cb:
        out.append("código %s / %s" % (ca, cb))
    if oa != ob:
        out.append("salida %r / %r" % (oa[:120], ob[:120]))
    if ea != eb:
        out.append("errores %r / %r" % (ea[:200], eb[:200]))
    if set(fa) != set(fb):
        out.append("archivos %s / %s" % (sorted(fa), sorted(fb)))
    for name in sorted(set(fa) & set(fb)):
        x, y = fa[name], fb[name]
        if x != y:
            at = next((k for k, (p, q) in enumerate(zip(x, y)) if p != q), min(len(x), len(y)))
            out.append("%s distinto en el byte %d (%d / %d bytes)" % (name, at, len(x), len(y)))
    return "; ".join(out)


def draws(teseo, work, pdf):
    """El `teseo` de Rust abre el PDF y dibuja todas sus páginas."""
    d = tempfile.mkdtemp(dir=work)
    try:
        path = os.path.join(d, "s.pdf")
        with open(path, "wb") as f:
            f.write(pdf)
        n = len(re.findall(rb"/Type /Page /Parent", pdf))
        p = subprocess.run([teseo, path, "200", os.path.join(d, "p")] + [str(k + 1) for k in range(n)],
                           capture_output=True, timeout=120)
        made = len(glob.glob(os.path.join(d, "p_p*.ppm")))
        return p.returncode == 0 and b'"error"' not in p.stdout and made == n and n > 0
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# Modos en el mismo proceso

def mode_cases(inputs, groups, todo):
    r = random.Random(3)
    lines = []
    sizes = [(1, 1), (7, 5), (8, 8), (9, 17), (64, 64), (333, 517), (16, 4000), (4000, 16), (1024, 1025),
             (2048, 512), (1448, 1449), (3000, 2200), (8, 65535)]
    for w, h in sizes:
        for threads in (0, 1, 2, 8):
            for sub in (0, 1):
                q = r.choice([1, 10, 50, 85, 90, 100])
                kind = r.randrange(3)
                if w * h > 1_500_000 and not (todo or threads in (0, 8) or sub == 1):
                    continue
                lines.append("j %d %d %d %d %d %d %d" % (w, h, q, sub, threads, r.randrange(1 << 30), kind))
    for q in (0, 101, 255):
        lines.append("j 8 8 %d 1 1 1 0" % q)
    lines.append("j 0 0 90 1 1 1 0")
    lines.append("j 65536 1 90 1 1 1 0")
    for q in range(1, 101):
        lines.append("j 24 16 %d %d 1 %d 2" % (q, q % 2, q))
    special = [0.0, -0.0, 1.0, 0.5, 12.0004, 841.8898, 595.0, 14400.0, 14400.000000000002, 14401.0, 1e-7, 1e-300,
               5e-324, 0.0005, 0.0015, 0.0025, 1.0005, 2.5e-4, 1e16, 1e21, 1e300, 1.7976931348623157e308, -1.5,
               -1e-9, 123456789012345.67, float("inf"), float("-inf"), float("nan"), 100.0, 1000000.0]
    values = special + [r.uniform(-20000, 20000) for _ in range(150)] \
        + [r.randrange(1, 14_400_000) / 1000 + r.choice([0.0005, -0.0005, 0.0]) for _ in range(200)] \
        + [struct.unpack("<d", r.randbytes(8))[0] for _ in range(200)]
    for k, v in enumerate(values):
        other = values[(k * 7 + 3) % len(values)] if k % 3 else 100.0
        lines.append("p %d %d" % (struct.unpack("<Q", struct.pack("<d", v))[0],
                                  struct.unpack("<Q", struct.pack("<d", other))[0]))
    for title in ["", "Página 1", "<&\"'> ñ", "a" * 9000, "\\ $x ${y}"]:
        lines.append("r " + title.encode().hex())
    names = groups["jpeg"] + groups["roto"] + groups["ppm"][:6] + groups["pdf"][:12]
    for name in names:
        data = open(os.path.join(inputs, name), "rb").read()
        if len(data) > 120_000:
            continue
        lines.append("d " + data.hex())
        for _ in range(12 if todo else 3):
            m = bytearray(data[: r.randrange(len(data) + 1)] if r.random() < 0.3 else data)
            for _ in range(r.randrange(1, 4)):
                if m:
                    at = r.randrange(min(len(m), 200))
                    m[at] = r.choice([0, 1, 0xFF, 0xD8, 0xDA, 0xC0, 0xE1, 32, 48, 57, r.randrange(256)])
            lines.append("d " + bytes(m).hex())
    return lines


def run_modes(args, work, inputs, groups):
    lines = mode_cases(inputs, groups, args.todo)
    path = os.path.join(work, "casos.txt")
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    out = []
    for binary in args.modos:
        p = subprocess.run([binary, "pliegoes", path], capture_output=True, timeout=600)
        out.append((p.returncode, p.stdout.split(b"\n")[:-1]))
    (cb, b), (cr, ref) = out
    bad = 0
    done = {}
    for line, y in zip(lines, ref):
        ok = done.setdefault(line[0], [0, 0])
        ok[0] += 1
        ok[1] += 0 if y.startswith(b"E ") or (line[0] == "d" and y.count(b" | E ") > 0) else 1
    print("  modos con respuesta sin error: %s"
          % ", ".join("%s %d de %d" % (k, v[1], v[0]) for k, v in sorted(done.items())))
    if cr != 0 or len(ref) != len(lines):
        print("  la referencia falla: código %d, %d líneas de %d" % (cr, len(ref), len(lines)))
        bad += 1
    for k, line in enumerate(lines):
        x = b[k] if k < len(b) else b"(sin salida)"
        y = ref[k] if k < len(ref) else b"(sin salida)"
        if x != y:
            bad += 1
            if bad <= 8:
                print("  caso %d %s: %r / %r" % (k, line[:80], x[:200], y[:200]))
    if cb != 0:
        print("  el modo de Blood sale con %d tras %d líneas" % (cb, len(b)))
        bad += 1
    return len(lines), bad


def main():
    args = parse_args()
    args.blood = os.path.abspath(args.blood)
    args.rust = os.path.abspath(args.rust)
    work = os.path.abspath(args.trabajo or tempfile.mkdtemp(prefix="pliegoes-"))
    inputs = os.path.join(work, "entradas")
    os.makedirs(inputs, exist_ok=True)
    try:
        groups = make_inputs(args, inputs)
        all_cases = cases(groups, args.todo)
        if args.solo:
            all_cases = [c for c in all_cases if args.solo in c[0]]
        rust = os.path.join(args.rust, "pliego")
        bad = 0
        skipped = []
        codes = {}
        written = {}

        def both(c):
            name, argv, kw = c
            a = run_one(rust, work, inputs, argv, kw)
            if a is None:
                return name, None, None
            return name, a, run_one(args.blood, work, inputs, argv, kw), kw

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            for item in pool.map(both, all_cases):
                name = item[0]
                if item[1] is None:
                    skipped.append(name)
                    continue
                a, b, kw = item[1], item[2], item[3]
                codes[a[0]] = codes.get(a[0], 0) + 1
                if b is None:
                    bad += 1
                    print("  %s: Blood pasa del tiempo" % name)
                    continue
                if kw.get("only_code"):
                    a = (a[0], a[1], b"", a[3])
                    b = (b[0], b[1], b"", b[3])
                diff = describe(a, b)
                if diff:
                    bad += 1
                    print("  %s: %s" % (name, diff[:600]))
                elif a[0] == 0 and "s.pdf" in b[3] and len(written) < (60 if args.todo else 12) \
                        and not name.startswith(("argumentos", "rutas")) and "lleno" not in name:
                    written[name] = b[3]["s.pdf"]
        unopened = [n for n, pdf in written.items() if not draws(args.teseo, work, pdf)]
        for n in unopened:
            print("  %s: el teseo de Rust no dibuja el PDF" % n)
        for n in skipped:
            print("  saltado porque Rust pasa de 90 s: %s" % n)
        print("programa: %d casos, %d diferencias, %d saltados; códigos de Rust %s; PDF abiertos con teseo: %d, sin dibujar: %d"
              % (len(all_cases), bad, len(skipped), dict(sorted(codes.items())), len(written), len(unopened)))
        total_bad = bad + len(unopened)
        if args.modos:
            n, m = run_modes(args, work, inputs, groups)
            print("modos: %d casos, %d diferencias" % (n, m))
            total_bad += m
        return 1 if total_bad else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
