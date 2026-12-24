"""Compara `comparar image` (Blood) con `referencia-image` (Rust) en imágenes JPXDecode de más de una banda de 64 filas.

uso: python3 -I jpximagen.py BLOOD RUST [--jobs 2] [--semilla 1] [--guardar DIR]

`image.py` solo lleva JPX de 2x2 y 64x64, que caben en una banda. Aquí las fabrica `opj_compress` (hace falta) y pasan
por cada espacio de color, `/Decode`, clave de color, opacidad del fichero, premultiplicada y con `/Matte`, reducidas y
como `/SMask`, y por los errores que salen dentro de una banda. Blood se ejecuta con los hilos por omisión, 1, 2 y 3.
Cuenta las imágenes de más de una banda de cada clase y falla si alguna clase se queda sin ninguna.
"""
import argparse, collections, concurrent.futures as cf, os, random, re, shutil, struct, subprocess, sys, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust"); p.add_argument("--jobs", type=int, default=2)
p.add_argument("--semilla", type=int, default=1); p.add_argument("--guardar")
a = p.parse_args()
t0 = time.time()
opj = shutil.which("opj_compress") or sys.exit("falta opj_compress")
r = random.Random(a.semilla)


def caja(tipo, cuerpo): return struct.pack(">I", len(cuerpo) + 8) + tipo + cuerpo


def flujo(tmp, ancho, alto, comps, bits, extra):
    crudo, salida = os.path.join(tmp, "in.raw"), os.path.join(tmp, "out.j2k")
    tope = (1 << bits) - 1
    datos = bytearray()
    for c in range(comps):
        fx, fy = r.randint(1, 5), r.randint(1, 5)
        for y in range(alto):
            for x in range(ancho):
                v = (x * fx + y * fy + c * 40 + r.getrandbits(2)) & tope
                datos += bytes([v]) if bits <= 8 else struct.pack(">H", v)
    with open(crudo, "wb") as f: f.write(datos)
    niveles = 1
    while niveles < 4 and (1 << niveles) <= min(ancho, alto): niveles += 1
    if os.path.exists(salida): os.unlink(salida)
    hecho = subprocess.run([opj, "-i", crudo, "-F", f"{ancho},{alto},{comps},{bits},u@" + ":".join(["1x1"] * comps), "-o", salida, "-n", str(niveles),
                            *(["-mct", "0"] if comps >= 3 and r.random() < .5 else []), *extra], capture_output=True)
    if not os.path.exists(salida): sys.exit("opj_compress: " + hecho.stdout.decode()[-400:] + hecho.stderr.decode()[-400:])
    return open(salida, "rb").read()


def jp2(codigo, colr=None, paleta=None, cdef=b""):
    hijas = b""
    if colr: hijas += caja(b"colr", colr)
    if paleta: hijas += caja(b"pclr", paleta) + caja(b"cmap", b"\0\0\1\0\0\0\1\1\0\0\1\2")
    if cdef: hijas += caja(b"cdef", cdef)
    return caja(b"jP  ", b"\r\n\x87\n") + caja(b"ftyp", b"jp2 \0\0\0\0jp2 ") + caja(b"jp2h", hijas) + caja(b"jp2c", codigo)


def enumerado(n): return struct.pack(">BBBI", 1, 0, 0, n)


def alfa(n, tipo): return struct.pack(">H", n + 1) + b"".join(struct.pack(">HHH", c, 0, c + 1) for c in range(n)) + struct.pack(">HHH", n, tipo, 0)


TINTA = "<< /FunctionType 2 /Domain [0 1] /C0 [%s] /C1 [%s] /N %s >>"
# clase: (componentes, bits, entradas del diccionario, envoltorio JP2, con `/Mask` o `/SMaskInData`)
CLASES = {
    "gris": (1, 8, "/ColorSpace /DeviceGray", None),
    "gris 4 bits": (1, 4, "/ColorSpace /DeviceGray", None),
    "gris 12 bits": (1, 12, "", None),
    "gris /Decode": (1, 8, "/ColorSpace /DeviceGray /Decode [1 0.2]", None),
    "rgb": (3, 8, "/ColorSpace /DeviceRGB", None),
    "rgb sin espacio": (3, 8, "", None),
    "rgb 12 bits": (3, 12, "/ColorSpace /DeviceRGB", None),
    "rgb /Decode": (3, 8, "/ColorSpace /DeviceRGB /Decode [1 0 0 1 0.25 0.75]", None),
    "indexado": (1, 8, "/ColorSpace [/Indexed /DeviceRGB 255 <%s>]" % bytes((i * 7 + i // 3) & 255 for i in range(768)).hex(), None),
    "separacion": (1, 8, "/ColorSpace [/Separation /Tinta /DeviceRGB " + TINTA % ("1 1 1", "0.2 0 0.7", "1.7") + "]", None),
    "devicen": (3, 8, "/ColorSpace [/DeviceN [/A /B /C] /DeviceRGB 5 0 R]", None),
    "lab": (3, 8, "/ColorSpace [/Lab << /WhitePoint [0.9505 1 1.089] /Range [-100 100 -80 80] >>]", None),
    "lab del fichero": (3, 8, "", lambda c: jp2(c, enumerado(14))),
    "sycc": (3, 8, "", lambda c: jp2(c, enumerado(18))),
    "paleta": (1, 8, "", lambda c: jp2(c, enumerado(16), struct.pack(">HB", 256, 3) + b"\7\7\7" + bytes((i * 5 + i // 7) & 255 for i in range(768)))),
    "clave gris": (1, 8, "/ColorSpace /DeviceGray /Mask [20 90]", None),
    "clave rgb": (3, 8, "/ColorSpace /DeviceRGB /Mask [0 200 10 255 0 180]", None),
    "clave sycc": (3, 8, "/Mask [0 200 10 255 0 180]", lambda c: jp2(c, enumerado(18))),
    "opacidad gris": (2, 8, "/ColorSpace /DeviceGray /SMaskInData 1", None),
    "opacidad rgb": (4, 8, "/ColorSpace /DeviceRGB /SMaskInData 1", None),
    "opacidad y clave": (4, 8, "/ColorSpace /DeviceRGB /SMaskInData 1 /Mask [0 9 0 9]", None),
    "opacidad 12 bits": (4, 12, "/ColorSpace /DeviceRGB /SMaskInData 1", None),
    "premultiplicada": (4, 8, "/ColorSpace /DeviceRGB /SMaskInData 2 /Matte [0.2 1 0.5]", None),
    "premultiplicada cdef": (4, 8, "/ColorSpace /DeviceRGB /SMaskInData 1", lambda c: jp2(c, enumerado(16), cdef=alfa(3, 2))),
    "opacidad sin usar": (4, 8, "/ColorSpace /DeviceRGB", None),
    "sin tinta": (1, 8, "/ColorSpace [/Separation /None /DeviceRGB " + TINTA % ("1 1 1", "0 0 0", "1") + "]", None),
    "clave antes que Decode": (3, 8, "/ColorSpace /DeviceRGB /Mask [0 1] /Decode [0]", None),
    "Decode mala": (3, 8, "/ColorSpace /DeviceRGB /Decode [0 1]", None),
}
ALTOS = [(37, 65), (61, 128), (16, 129), (1, 200), (90, 331)]


def pdf(diccionario, datos):
    def flujo_(d, x): return ("<< %s /Length %d >>\nstream\n" % (d, len(x))).encode() + x + b"\nendstream"
    objetos = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << /XObject << /I 4 0 R /J 6 0 R >> >> >>",
               flujo_(diccionario, datos), flujo_("/FunctionType 4 /Domain [0 1 0 1 0 1] /Range [0 1 0 1 0 1]", b"{ exch 0.5 mul 3 1 roll }"),
               flujo_("/Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 8 /SMask 4 0 R", b"\x10\x40\x80\xff")]
    out, sitios = bytearray(b"%PDF-1.7\n"), []
    for i, cuerpo in enumerate(objetos):
        sitios.append(len(out)); out += b"%d 0 obj\n" % (i + 1) + cuerpo + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(sitios) + 1) + b"".join(b"%010d 00000 n \n" % s for s in sitios)
    return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(sitios) + 1, xref))


def corre(caso):
    clase, ancho, alto, hilos, lista = caso
    salidas = []
    for orden, entorno in (([a.rust, lista], os.environ), ([a.blood, "image", lista], dict(os.environ, **({"TESEO_THREADS": str(hilos)} if hilos else {})))):
        try:
            h = subprocess.run(orden, capture_output=True, timeout=120, env=entorno)
            salidas.append((h.returncode, h.stdout, h.stderr[-300:]))
        except subprocess.TimeoutExpired:
            salidas.append(("plazo", b"", b""))
    return caso, salidas


with tempfile.TemporaryDirectory(prefix="comparar-jpximagen") as tmp:
    casos, n = [], 0
    for clase, (comps, bits, entradas, envoltorio) in CLASES.items():
        for k, (ancho, alto) in enumerate(ALTOS):
            datos = flujo(tmp, ancho, alto, comps, bits, ["-I"] if (k + n) % 2 else [])
            if envoltorio: datos = envoltorio(datos)
            # Uno de cada clase, además, cortado: las filas que faltan salen en gris medio.
            for corte in ([1.0, .6] if k == 3 or k == 1 else [1.0]):
                ruta, lista = os.path.join(tmp, "%d.pdf" % n), os.path.join(tmp, "%d.txt" % n)
                cabeza = "/Type /XObject /Subtype /Image /Width %d /Height %d /Filter /JPXDecode %s" % (ancho, alto, entradas)
                with open(ruta, "wb") as f: f.write(pdf(cabeza, datos[:int(len(datos) * corte)]))
                with open(lista, "w") as f: f.write("images 2000000 8000000 " + ruta + "\n")
                casos.append((clase, ancho, alto, (0, 1, 2, 3)[n % 4], lista)); n += 1
    malos, vistos, errores, planos = [], collections.Counter(), collections.Counter(), collections.Counter()
    with cf.ThreadPoolExecutor(a.jobs) as hilos:
        for (clase, ancho, alto, cuantos, lista), ((cr, sr, er), (cb, sb, eb)) in hilos.map(corre, casos):
            # Una imagen entera y leída, no solo un error.
            if (b" image %dx%d" % (ancho, alto)) in sr: vistos[clase] += 1
            for e in re.findall(rb" E ([^|\n]*?)(?= stored| image| mask| own|\n|$)", sr): errores[e.decode()[:60]] += 1
            for que in (b" M ", b" A "): planos[que] += sr.count(que)
            if (cr, sr) != (cb, sb) or cr != 0:
                malos.append(clase)
                i = next((i for i, (x, y) in enumerate(zip(sr, sb)) if x != y), min(len(sr), len(sb)))
                print(f"DISTINTO {clase} {ancho}x{alto} hilos={cuantos or 'todos'} rust={cr} blood={cb}")
                print("  rust :", sr[max(0, i - 100):i + 120]); print("  blood:", sb[max(0, i - 100):i + 120], eb[-200:])
                if a.guardar:
                    os.makedirs(a.guardar, exist_ok=True); shutil.copy(lista[:-3] + "pdf", os.path.join(a.guardar, os.path.basename(lista)[:-3] + "pdf"))
    for e, k in errores.most_common(12): print("%5d  E %s" % (k, e))
    sin = [c for c in CLASES if not vistos[c] and c not in ("sin tinta", "clave antes que Decode", "Decode mala")]
    print(f"{len(casos)} PDF de {len(CLASES)} clases, {sum(vistos.values())} con la imagen entera en más de una banda, {planos[b' M ']} con alfa, "
          f"{sum(errores.values())} errores, {len(malos)} distintos {dict(collections.Counter(malos))}, clases sin probar: {sin}, {time.time() - t0:.0f} s")
sys.exit(bool(malos or sin))
