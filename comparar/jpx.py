"""Compara el modo `jpx` de `comparar` (Blood) con `referencia` (Rust).

uso: python3 -I jpx.py BLOOD RUST CARPETA_DE_PDF... --trabajo DIR [--jobs 2]

Casos: los flujos que construye el codificador de las pruebas de Teseo, todos los
JPXDecode de los PDF (en crudo y, descifrados, con `pdfimages` si está), los que
fabrican `opj_compress` y `sips` si están, cajas JP2 escritas a mano, ficheros
que piden demasiado y, de los pequeños, cortes y miles de mutaciones. Cada
programa lee archivos con muchos casos y da por caso la cabecera, los tamaños,
las medidas y un resumen de cada plano, o el texto del error. Lo que se fabrica
se guarda en DIR y se reutiliza.
"""
import argparse, collections, concurrent.futures as cf, hashlib, os, random, re, shutil
import struct, subprocess, sys, time, zlib

AQUI = os.path.dirname(os.path.abspath(__file__))
SRC = "/tmp/teseo-blood/rust-nuevo/src"

ERRORES = ["JP2 sin flujo", "no empieza por SOC", "cabecera cortada", "estilo de codificación",
           "recinto no válido", "cuantización no válida", "número de componentes", "componente no válido",
           "tamaño de imagen", "teselas no válidas", "falta COD", "falta QCD", "tesela demasiado grande",
           "demasiados recintos y bloques", "demasiados recintos", "demasiados bloques",
           "sin datos de imagen", "imagen vacía", "imagen demasiado grande"]


def ejecuta(args, **kw):
    return subprocess.run(args, capture_output=True, **kw)


# --- fuentes de casos ----------------------------------------------------------

def de_las_pruebas(trabajo, objetivo):
    """Compila el codificador de `jpx/tests.rs` en un paquete mínimo y lo vuelca."""
    destino = os.path.join(trabajo, "pruebas.bin")
    if not os.path.exists(destino):
        paquete = os.path.join(trabajo, "pruebas_rust")
        os.makedirs(os.path.join(paquete, "src"), exist_ok=True)
        teseo = os.path.dirname(SRC)
        with open(os.path.join(paquete, "Cargo.toml"), "w") as f:
            f.write('[package]\nname = "pruebas"\nversion = "0.0.0"\nedition = "2024"\n\n'
                    f'[dependencies]\nteseo = {{ path = "{teseo}" }}\n\n[workspace]\n')
        with open(os.path.join(AQUI, "jpx_fixtures.rs.in")) as f:
            texto = f.read().replace("@SRC@", SRC)
        with open(os.path.join(paquete, "src", "lib.rs"), "w") as f:
            f.write(texto)
        cargo = shutil.which("cargo") or os.path.expanduser("~/.cargo/bin/cargo")
        entorno = dict(os.environ, JPX_FIXTURES=destino, CARGO_TARGET_DIR=objetivo)
        r = ejecuta([cargo, "test", "--release", "-j2", "--manifest-path", os.path.join(paquete, "Cargo.toml"),
                     "dump_fixtures"], env=entorno)
        if r.returncode or not os.path.exists(destino):
            sys.exit("no se han podido volcar las pruebas de Rust:\n" + r.stderr.decode()[-2000:])
    casos, b, at = [], open(destino, "rb").read(), 0
    while at < len(b):
        n = struct.unpack_from("<I", b, at)[0]
        casos.append(b[at + 4:at + 4 + n])
        at += 4 + n
    return casos


def de_los_pdf(carpetas, trabajo):
    vistos, salida = set(), []

    def pon(dato):
        h = hashlib.sha1(dato).digest()
        if h not in vistos:
            vistos.add(h)
            salida.append(dato)

    pdfimages = shutil.which("pdfimages")
    for carpeta in carpetas:
        for raiz, _, nombres in sorted(os.walk(carpeta)):
            for nombre in sorted(nombres):
                if not nombre.endswith(".pdf"):
                    continue
                ruta = os.path.join(raiz, nombre)
                with open(ruta, "rb") as f:
                    b = f.read()
                if b"JPX" not in b:
                    continue
                for m in re.finditer(rb"stream\r?\n", b):
                    cabeza = b[max(0, m.start() - 800):m.start()]
                    cabeza = cabeza[cabeza.rfind(b"obj"):]
                    if b"JPXDecode" not in cabeza:
                        continue
                    dato = b[m.end():b.find(b"endstream", m.end())]
                    if b"FlateDecode" in cabeza:
                        try:
                            dato = zlib.decompressobj().decompress(dato)
                        except zlib.error:
                            pass
                    pon(dato)
                if pdfimages:
                    destino = os.path.join(trabajo, "pdf", hashlib.sha1(ruta.encode()).hexdigest()[:12])
                    if not os.path.isdir(destino):
                        os.makedirs(destino)
                        try:
                            ejecuta([pdfimages, "-jp2", ruta, os.path.join(destino, "i")], timeout=60)
                        except subprocess.TimeoutExpired:
                            pass
                    for extraido in sorted(os.listdir(destino)):
                        if extraido.endswith(".jp2"):
                            with open(os.path.join(destino, extraido), "rb") as f:
                                pon(f.read())
    return salida


def muestras(r, ancho, alto, bits, con_signo, clase):
    """Un plano en crudo como lo lee `opj_compress` (.raw: big-endian si hay más de 8 bits)."""
    tope = (1 << bits) - 1
    out = []
    a, b = r.randint(1, 9), r.randint(1, 9)
    for y in range(alto):
        for x in range(ancho):
            if clase == 0:
                v = r.getrandbits(bits)
            elif clase == 1:
                v = (x * a + y * b + r.getrandbits(2)) & tope
            else:
                v = tope if (x // a + y // b) & 1 else 0
            if con_signo:
                v -= 1 << (bits - 1)
            out.append(v)
    if bits <= 8:
        return bytes(v & 255 for v in out)
    return b"".join(struct.pack(">H", v & 65535) for v in out)


def de_opj(trabajo):
    """Flujos de `opj_compress` (y `sips`) con todas sus opciones al azar, con semilla fija."""
    opj = shutil.which("opj_compress")
    if not opj:
        return []
    destino = os.path.join(trabajo, "opj")
    if not os.path.isdir(destino):
        os.makedirs(destino + ".tmp", exist_ok=True)
        r = random.Random(8)
        for n in range(260):
            grande = n % 40 == 39
            ancho = r.randint(150, 420) if grande else r.choice([1, 2, 3, 5, 16, 17, 31, 33, 64, 65, r.randint(4, 90)])
            alto = r.randint(150, 300) if grande else r.choice([1, 2, 4, 5, 16, 31, 33, 64, r.randint(4, 70)])
            comps = r.choice([1, 1, 2, 3, 3, 3, 4])
            bits = 8 if r.random() < .6 else r.choice([1, 2, 4, 7, 10, 12, 15, 16])
            con_signo = r.random() < .15
            sub = [(1, 1)] * comps
            if comps > 1 and r.random() < .25:
                sub = [(1, 1)] + [r.choice([(2, 2), (2, 1), (1, 2), (3, 2), (4, 4)])] * (comps - 1)
            crudo = os.path.join(destino + ".tmp", "in.raw")
            clase = r.choice([0, 1, 1, 2])
            with open(crudo, "wb") as f:
                for dx, dy in sub:
                    f.write(muestras(r, -(-ancho // dx), -(-alto // dy), bits, con_signo, clase))
            formato = f"{ancho},{alto},{comps},{bits},{'s' if con_signo else 'u'}@" + ":".join(f"{x}x{y}" for x, y in sub)
            niveles = r.randint(1, 7)
            while niveles > 1 and (1 << (niveles - 1)) > max(1, min(ancho, alto)):
                niveles -= 1
            args = ["-n", str(niveles)]
            if r.random() < .5:
                args.append("-I")
            if r.random() < .45:
                capas = r.choice([[20, 1], [40, 20, 10], [10], [80, 30, 8, 1], [4, 2]])
                args += ["-r", ",".join(map(str, capas))]
            if r.random() < .4:
                lado = r.choice([8, 13, 16, 32, 37, 128])
                args += ["-t", f"{max(lado, ancho // 6)},{max(r.choice([lado, lado, 24]), alto // 6)}"]
            if r.random() < .35:
                recintos = ",".join(r.choice(["[128,128]", "[64,64]", "[32,32]", "[256,128]", "[16,16]"])
                                    for _ in range(r.randint(1, 3)))
                args += ["-c", recintos]
            if r.random() < .4:
                args += ["-b", r.choice(["4,4", "8,8", "16,64", "32,32", "64,64", "4,1024", "1024,4"])]
            args += ["-p", r.choice(["LRCP", "RLCP", "RPCL", "PCRL", "CPRL"])]
            if r.random() < .4:
                args += ["-M", str(r.choice([1, 2, 4, 8, 16, 32, 63, 5, 9, r.randrange(64)]))]
            if r.random() < .25:
                args.append("-SOP")
            if r.random() < .25:
                args.append("-EPH")
            if r.random() < .15:
                args += ["-ROI", f"c={r.randrange(comps)},U={r.choice([1, 4, 9, 14])}"]
            if r.random() < .2:
                x0, y0 = r.randint(1, 40), r.randint(1, 40)
                args += ["-d", f"{x0},{y0}"]
                if "-t" in args:
                    lx, ly = map(int, args[args.index("-t") + 1].split(","))
                    args += ["-T", f"{max(0, x0 - r.randrange(min(lx, x0 + 1)))},{max(0, y0 - r.randrange(min(ly, y0 + 1)))}"]
            if "-t" in args and r.random() < .25:
                args += ["-TP", r.choice(["R", "L", "C"])]
            if r.random() < .1 and niveles > 1:
                args += ["-POC", f"T1=0,0,1,1,{comps},RLCP/T1=1,0,1,{niveles},{comps},CPRL"]
            if comps >= 3 and r.random() < .2:
                args += ["-mct", "0"]
            if r.random() < .1:
                args.append("-PLT")
            salida = os.path.join(destino + ".tmp", f"o{n:03}." + r.choice(["j2k", "j2k", "jp2"]))
            try:
                ejecuta([opj, "-i", crudo, "-F", formato, "-o", salida, *args], timeout=20)
            except subprocess.TimeoutExpired:
                pass
        for n, extra in enumerate((["-n", "6"], ["-n", "5", "-I"])):
            ancho, alto = 2500, 2300
            crudo = os.path.join(destino + ".tmp", "in.raw")
            fila = bytes((x * 3 + x // 97) & 255 for x in range(ancho + 3 * alto))
            with open(crudo, "wb") as f:
                for c in range(3):
                    for y in range(alto):
                        f.write(fila[y * (c + 1):y * (c + 1) + ancho])
            ejecuta([opj, "-i", crudo, "-F", f"{ancho},{alto},3,8,u@1x1:1x1:1x1",
                     "-o", os.path.join(destino + ".tmp", f"g{n}.j2k"), *extra], timeout=60)
        for n, (mosaico, resto) in enumerate((("64,64", []), ("17,23", ["-I"]), ("200,200", ["-I", "-mct", "0"]))):
            crudo = os.path.join(destino + ".tmp", "in.raw")
            with open(crudo, "wb") as f:
                for c in range(3):
                    f.write(muestras(r, 75, 51, 8, False, 1))
            ejecuta([opj, "-i", crudo, "-F", "75,51,3,8,u@1x1:1x1:1x1", "-n", "1", "-t", mosaico,
                     "-o", os.path.join(destino + ".tmp", f"n{n}.j2k"), *resto], timeout=20)
        sips = shutil.which("sips")
        if sips:
            for n, (ancho, alto, canales) in enumerate([(31, 17, 3), (200, 133, 3), (64, 64, 4), (90, 3, 3)]):
                png = os.path.join(destino + ".tmp", f"s{n}.png")
                filas = b"".join(b"\0" + bytes((x * 7 + y * 3 + c * 50) % 256 for x in range(ancho) for c in range(canales))
                                 for y in range(alto))
                def trozo(nombre, d):
                    return struct.pack(">I", len(d)) + nombre + d + struct.pack(">I", zlib.crc32(nombre + d))
                with open(png, "wb") as f:
                    f.write(b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 6 if canales == 4 else 2, 0, 0, 0))
                            + trozo(b"IDAT", zlib.compress(filas)) + trozo(b"IEND", b""))
                ejecuta([sips, "-s", "format", "jp2", png, "--out", os.path.join(destino + ".tmp", f"s{n}.jp2")], timeout=30)
        os.rename(destino + ".tmp", destino)
    salida = []
    for nombre in sorted(os.listdir(destino)):
        if nombre.endswith((".j2k", ".jp2")):
            with open(os.path.join(destino, nombre), "rb") as f:
                salida.append(f.read())
    return salida


def de_bandas(trabajo):
    """Imágenes de más de 64 filas, para que la ondícula se parta en bandas: última banda corta, origen impar y las dos ondículas."""
    opj = shutil.which("opj_compress")
    if not opj:
        return []
    destino = os.path.join(trabajo, "bandas")
    if not os.path.isdir(destino):
        os.makedirs(destino + ".tmp", exist_ok=True)
        r = random.Random(15)
        n = 0
        for alto in (65, 66, 67, 68, 127, 128, 129, 131, 193, 257, 333, 517):
            for ancho, x0, y0 in ((1, 0, 0), (2, 1, 1), (15, 0, 1), (17, 1, 0), (35, 3, 5), (50, 0, 0)):
                comps = 3 if n % 5 == 0 else 1
                bits = 12 if n % 7 == 3 else 8
                crudo = os.path.join(destino + ".tmp", "in.raw")
                with open(crudo, "wb") as f:
                    for _ in range(comps):
                        f.write(muestras(r, ancho, alto, bits, False, n % 3))
                niveles = min(1 + n % 4, 1 + min(ancho, alto).bit_length() - 1) or 1
                args = ["-n", str(max(niveles, 2 if ancho > 1 else 1)), "-d", f"{x0},{y0}"] + (["-I"] if n % 2 else [])
                ejecuta([opj, "-i", crudo, "-F", f"{ancho},{alto},{comps},{bits},u@" + ":".join(["1x1"] * comps),
                         "-o", os.path.join(destino + ".tmp", f"b{n:03}.j2k"), *args], timeout=20)
                n += 1
        os.unlink(crudo)
        os.rename(destino + ".tmp", destino)
    return [open(os.path.join(destino, x), "rb").read() for x in sorted(os.listdir(destino))]


def alto_y_niveles(dato):
    """Las filas que declara `SIZ` y los niveles de `COD`."""
    i, c = dato.find(b"\xff\x4f\xff\x51"), dato.find(b"\xff\x52")
    if i < 0 or c < 0 or len(dato) < max(i + 24, c + 10):
        return 0, 0
    _, y1, _, y0 = struct.unpack_from(">IIII", dato, i + 8)
    return y1 - y0, dato[c + 9]


# --- casos a mano --------------------------------------------------------------

def caja(tipo, cuerpo, forma=0):
    if forma == 1:
        return struct.pack(">I", 1) + tipo + struct.pack(">Q", len(cuerpo) + 16) + cuerpo
    if forma == 2:
        return struct.pack(">I", 0) + tipo + cuerpo
    return struct.pack(">I", len(cuerpo) + 8) + tipo + cuerpo


def cajas(r, flujo):
    """Un JP2 con `colr`, `pclr`, `cmap` y `cdef` al azar, a veces mal formados."""
    hijas = b""
    for _ in range(r.randint(0, 6)):
        clase = r.choice([b"colr", b"colr", b"pclr", b"cmap", b"cdef", b"ihdr", b"res "])
        if clase == b"colr":
            metodo = r.choice([1, 1, 2, 3])
            if metodo == 1:
                espacio = r.choice([12, 14, 14, 16, 17, 18, r.getrandbits(32)])
                cuerpo = struct.pack(">BBBI", 1, 0, 0, espacio)
                if espacio == 14:
                    cuerpo += b"".join(struct.pack(">I", r.getrandbits(32)) for _ in range(r.choice([0, 3, 7, 7, 8])))
            else:
                perfil = bytearray(r.getrandbits(8) for _ in range(r.choice([0, 15, 19, 20, 40])))
                if len(perfil) >= 20:
                    perfil[16:20] = r.choice([b"GRAY", b"CMYK", b"RGB ", b"Lab "])
                cuerpo = bytes([metodo, 0, 0]) + bytes(perfil)
        elif clase == b"pclr":
            entradas = r.choice([0, 1, 4, 256, 1024, 1025])
            columnas = r.choice([0, 1, 3, 4, 64, 65])
            fondos = [r.choice([0, 7, 9, 11, 15, 31, 37, 38, 127]) | r.choice([0, 0, 128]) for _ in range(columnas)]
            cuerpo = struct.pack(">HB", entradas, columnas) + bytes(fondos)
            if entradas <= 256 and columnas <= 4:
                for _ in range(entradas):
                    for f in fondos:
                        cuerpo += bytes(r.getrandbits(8) for _ in range(((f & 127) + 8) // 8))
        elif clase == b"cmap":
            cuerpo = b"".join(struct.pack(">HBB", r.randrange(5), r.randrange(2), r.randrange(5))
                              for _ in range(r.choice([0, 1, 4, 70])))
        elif clase == b"cdef":
            n = r.choice([0, 1, 4, 70])
            cuerpo = struct.pack(">H", n) + b"".join(struct.pack(">HHH", r.randrange(5), r.randrange(3), r.randrange(5))
                                                     for _ in range(n))
        else:
            cuerpo = bytes(r.getrandbits(8) for _ in range(14))
        if r.random() < .15:
            cuerpo = cuerpo[:r.randrange(len(cuerpo) + 1)]
        hijas += caja(clase, cuerpo, r.choice([0, 0, 0, 0, 1]))
    partes = [caja(b"jP  ", b"\r\n\x87\n"), caja(b"ftyp", b"jp2 \0\0\0\0jp2 ")]
    partes.append(caja(b"jp2h", hijas))
    if r.random() < .1:
        partes.append(caja(b"jp2h", caja(b"colr", struct.pack(">BBBI", 1, 0, 0, 17))))
    if r.random() > .05:
        partes.append(caja(b"jp2c", flujo, r.choice([0, 0, 0, 1, 2])))
    b = bytearray(b"".join(partes))
    if r.random() < .15:
        b[r.randrange(len(b))] = r.getrandbits(8)
    if r.random() < .15:
        del b[r.randrange(len(b)):]
    return bytes(b)


def segmento(codigo, cuerpo):
    return struct.pack(">HH", codigo, len(cuerpo) + 2) + cuerpo


def cabecera(ancho, alto, tesela, comps):
    siz = struct.pack(">HIIIIIIIIH", 0, ancho, alto, 0, 0, tesela[0], tesela[1], 0, 0, len(comps))
    return b"\xff\x4f" + segmento(0xFF51, siz + b"".join(bytes([7, p, p]) for p in comps))


def codificacion(niveles, transformada, estilo=0, cuantos=None):
    cod = bytes([0, 0, 0, 1, transformada, niveles, 4, 4, estilo, 1])
    return segmento(0xFF52, cod) + segmento(0xFF5C, b"\x40" + bytes([13 << 3]) * (cuantos or 1 + 3 * niveles))


def parte(indice, cabeza, datos):
    sot = struct.pack(">HIBB", indice, len(cabeza) + len(datos) + 14, 0, 1)
    return segmento(0xFF90, sot) + cabeza + b"\xff\x93" + datos


def hostiles():
    """Los de `jpx/tests/hostile.rs` y unos cuantos más que tocan cada tope."""
    lado = 2_000_000
    casos = [cabecera(lado, lado, (lado, lado), [255]) + codificacion(5, 0) + parte(0, b"", bytes(8))]
    casos.append(cabecera(12000, 12000, (12000, 12000), [1, 1, 1]) + codificacion(5, 0) + parte(0, codificacion(0, 1), bytes(4)))
    casos.append(cabecera(512 * 128, 512, (512, 512), [1]) + segmento(0xFF52, bytes([1, 0, 0, 1, 0, 0, 4, 4, 0, 1, 0]))
                 + segmento(0xFF5C, b"\x40\x68") + b"".join(parte(i, b"", b"\0") for i in range(128)))
    casos.append(cabecera(8200, 8200, (8200, 8200), [1]) + codificacion(1, 0) + parte(0, b"", bytes(2)))
    # Demasiados recintos y demasiados bloques en una sola tesela.
    casos.append(cabecera(1024, 1024, (1024, 1024), [1]) + segmento(0xFF52, bytes([1, 0, 0, 1, 0, 0, 4, 4, 0, 1, 0]))
                 + segmento(0xFF5C, b"\x40\x68") + parte(0, b"", b"\0"))
    casos.append(cabecera(4400, 4400, (4400, 4400), [1]) + segmento(0xFF52, bytes([0, 0, 0, 1, 0, 0, 0, 0, 0, 1]))
                 + segmento(0xFF5C, b"\x40\x68") + parte(0, b"", b"\0"))
    # Muchas capas y muchos cambios de progresión: el tope de paquetes.
    cambios = segmento(0xFF5F, (b"\0\0\xff\xff\x21\x01\x00") * 256)
    casos.append(cabecera(2048, 512, (2048, 512), [1]) + segmento(0xFF52, bytes([1, 0, 0xFF, 0xFF, 0, 0, 4, 4, 0, 1, 0x22]))
                 + segmento(0xFF5C, b"\x40\x68") + cambios + parte(0, b"", bytes(64)))
    casos = [(d, None) for d in casos]
    # Un recinto de exponente cero por encima de la resolución 0.
    casos.append((cabecera(64, 64, (64, 64), [1]) + segmento(0xFF52, bytes([1, 0, 0, 1, 0, 1, 4, 4, 0, 1, 0x22, 0x20]))
                  + segmento(0xFF5C, b"\x40" + bytes([104] * 4)) + parte(0, b"", b"\0"), None))
    # Cada tesela monta un componente y falla en el segundo, hasta agotar lo de toda la imagen.
    casos.append((cabecera(512 * 20, 512, (512, 512), [1, 1]) + segmento(0xFF52, bytes([1, 0, 0, 1, 0, 0, 4, 4, 0, 1, 0]))
                  + segmento(0xFF5C, b"\x40\x68") + b"".join(parte(i, b"", b"\0") for i in range(20)), None))
    # Un píxel de ancho con origen impar: reducido no queda nada.
    siz = struct.pack(">HIIIIIIIIH", 0, 2, 8, 1, 0, 8, 8, 0, 0, 1) + b"\x07\x01\x01"
    casos.append((b"\xff\x4f" + segmento(0xFF51, siz) + codificacion(1, 0) + parte(0, b"", b"\0\0"), (0, 1)))
    casos += [(d, None) for d in (b"", b"\xff", b"\xff\x4f", b"\xff\x4f\xff\x51", b"no es un JPEG 2000", caja(b"jP  ", b"\r\n\x87\n"),
              b"\0\0\0\1jp2c\0\0", b"\0\0\0\0jp2c", b"\0\0\0\3jp2c")]
    return casos


def menos_niveles(dato, principal):
    """La cabecera principal promete `principal` niveles y cada tesela se queda en los suyos (cero)."""
    cod = dato.find(b"\xff\x52")
    sot = dato.find(b"\xff\x90")
    if cod < 0 or sot < 0 or dato[cod + 9] != 0:
        return None
    largo = struct.unpack_from(">H", dato, cod + 2)[0]
    propio = dato[cod:cod + 2 + largo]
    out = bytearray(dato[:sot])
    out[cod + 9] = principal
    at = sot
    while dato[at:at + 2] == b"\xff\x90":
        total = struct.unpack_from(">I", dato, at + 6)[0]
        out += dato[at:at + 6] + struct.pack(">I", total + len(propio)) + dato[at + 10:at + 12] + propio + dato[at + 12:at + total]
        at += total
    return bytes(out + dato[at:])


# --- cortes y mutaciones -------------------------------------------------------

def area(dato):
    """Los píxeles que declara `SIZ`, para no llenar las mutaciones de imágenes enormes."""
    i = dato.find(b"\xff\x4f\xff\x51")
    if i < 0 or len(dato) < i + 24:
        return 0
    x1, y1, x0, y0 = struct.unpack_from(">IIII", dato, i + 8)
    return max(0, x1 - x0) * max(0, y1 - y0) if x1 <= 1 << 24 and y1 <= 1 << 24 else 0


def muta(r, dato, otros):
    b = bytearray(dato)
    inicio = dato.find(b"\xff\x93")
    inicio = len(dato) if inicio < 0 else inicio
    for _ in range(r.choice([1, 1, 1, 2, 3, 6])):
        if not b:
            break
        clase = r.random()
        if r.random() < .55 and inicio:
            at = r.randrange(min(inicio + 2, len(b)))
        else:
            at = r.randrange(len(b))
        if clase < .35:
            b[at] ^= 1 << r.randrange(8)
        elif clase < .65:
            b[at] = r.choice([0, 1, 2, 3, 4, 5, 8, 15, 16, 32, 33, 63, 64, 127, 128, 254, 255, r.randrange(256)])
        elif clase < .72:
            del b[at:at + r.randint(1, 16)]
        elif clase < .78:
            b[at:at] = bytes(r.getrandbits(8) for _ in range(r.randint(1, 8)))
        elif clase < .84:
            b[at:at + 2] = bytes([0xFF, r.choice([0x4F, 0x51, 0x52, 0x53, 0x5C, 0x5D, 0x5E, 0x5F, 0x60, 0x61, 0x90, 0x91, 0x92, 0x93, 0xD9, 0xFF])])
        elif clase < .92:
            # Un marcador entero de cuerpo al azar, antes de la primera tesela o en su cabecera.
            sot = bytes(b).find(b"\xff\x90")
            at = sot if sot >= 0 and r.random() < .7 else min(at, len(b))
            codigo = r.choice([0xFF52, 0xFF53, 0xFF5C, 0xFF5D, 0xFF5E, 0xFF5F, 0xFF60, 0xFF61])
            if codigo == 0xFF53:
                cuerpo = bytes([r.randrange(4), r.randrange(2), r.randrange(6), r.randrange(5), r.randrange(5), r.randrange(64), r.randrange(2)]
                               + [r.choice([0x11, 0x33, 0x55, 0x77, 0xFF, r.randrange(256)]) for _ in range(6)])
            elif codigo == 0xFF5F:
                cuerpo = b"".join(bytes([r.randrange(4), r.randrange(4), 0, r.randrange(1, 4), r.randrange(8), r.randrange(5), r.randrange(6)])
                                  for _ in range(r.randint(1, 4)))
            elif codigo in (0xFF5C, 0xFF5D):
                cuerpo = bytes([r.randrange(3) | r.randrange(8) << 5] + [r.getrandbits(8) for _ in range(r.randint(1, 20))])
                if codigo == 0xFF5D:
                    cuerpo = bytes([r.randrange(4)]) + cuerpo
            else:
                cuerpo = bytes(r.choice([0, 1, 2, 3, r.randrange(256)]) for _ in range(r.randint(0, 12)))
            b[at:at] = segmento(codigo, cuerpo)
        elif otros:
            otro = r.choice(otros)
            corte = r.randrange(len(otro) + 1)
            b[at:] = otro[corte:]
    if r.random() < .15:
        del b[r.randrange(len(b) + 1):]
    return bytes(b)


def arma(grupos, semilla, mutaciones):
    """[(grupo, datos, (ancho, alto))]."""
    r = random.Random(semilla)
    casos = []

    def pon(grupo, dato, quiere=None):
        casos.append((grupo, dato, quiere or (0, 0)))

    def pedido(dato):
        a = area(dato)
        lado = max(1, int(a ** .5))
        return r.choice([(1, 1), (lado // 2, lado // 2), (lado // 4 + 1, 1), (lado, lado),
                         (r.randint(1, 80), r.randint(1, 80)), (1 << 31, 1)])

    for grupo, lista in grupos.items():
        for dato in lista:
            pon(grupo, dato)
            # Lo grande tarda: en los PDF, entero solo los pequeños y siempre reducido.
            for _ in range(1 if len(dato) > 40000 else 3):
                pon(grupo, dato, pedido(dato))
    todos = [d for lista in grupos.values() for d in lista]
    pequenos = [d for d in todos if 40 < len(d) <= 2500 and area(d) <= 20000]
    medianos = [d for d in todos if 2500 < len(d) <= 30000 and area(d) <= 70000]
    for dato in todos:
        cortes = range(len(dato)) if len(dato) <= 130 else sorted({r.randrange(len(dato)) for _ in range(14 if len(dato) < 3000 else 3 if len(dato) < 60000 else 1)})
        for c in cortes:
            pon("corte", dato[:c], pedido(dato) if r.random() < .2 else None)
    for dato in pequenos[:8]:
        for c in range(0, len(dato), 1 if len(dato) < 700 else max(1, len(dato) // 500)):
            pon("corte", dato[:c])
    base = pequenos * 6 + medianos
    for _ in range(mutaciones):
        dato = muta(r, r.choice(base), pequenos)
        if area(dato) > 300000 and r.random() > .02:
            continue
        pon("mutado", dato, pedido(dato) if r.random() < .2 else None)
    for _ in range(mutaciones // 8):
        pon("cajas", cajas(r, r.choice(pequenos)))
    for dato, quiere in hostiles():
        pon("hostil", dato, quiere)
    for dato in grupos["opj"]:
        for principal in (1, 3, 5):
            hecho = menos_niveles(dato, principal)
            if hecho:
                for quiere in (None, (1, 1), pedido(dato)):
                    pon("niveles", hecho, quiere)
    return casos


# --- comparación ---------------------------------------------------------------

def corre(programa, casos, indices, ruta, hilos=0):
    """Ejecuta `programa` sobre los casos; si aborta, apunta el caso y sigue con el resto."""
    salida = {}
    pendientes = list(indices)
    while pendientes:
        with open(ruta, "wb") as f:
            for i in pendientes:
                _, dato, (w, h) = casos[i]
                f.write(struct.pack("<III", len(dato), w, h) + dato)
        try:
            r = ejecuta([programa, "jpx", ruta], timeout=600, env=dict(os.environ, TESEO_THREADS=str(hilos)) if hilos else None)
        except subprocess.TimeoutExpired as e:
            r = subprocess.CompletedProcess([], -9, e.stdout or b"", b"sin terminar")
        trozos = re.split(rb"(?m)^caso \d+\n", r.stdout)[1:]
        for i, t in zip(pendientes, trozos):
            salida[i] = t
        if r.returncode == 0 and len(trozos) == len(pendientes):
            break
        roto = pendientes[min(len(trozos), len(pendientes) - 1)]
        salida[roto] = b"ABORTA %d %s\n" % (r.returncode, r.stderr[-300:])
        pendientes = pendientes[len(trozos) + 1:]
    return salida


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="*")
    p.add_argument("--trabajo", required=True, help="dónde guardar lo fabricado y los fallos")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--semilla", type=int, default=1)
    p.add_argument("--mutaciones", type=int, default=8000)
    a = p.parse_args()
    a.blood, a.rust = os.path.abspath(a.blood), os.path.abspath(a.rust)
    a.trabajo = os.path.abspath(a.trabajo)
    os.makedirs(a.trabajo, exist_ok=True)
    inicio = time.time()
    # El mismo directorio que `referencia` (`DIR/release/referencia`): Teseo ya está compilado ahí.
    grupos = {"pruebas": de_las_pruebas(a.trabajo, os.path.dirname(os.path.dirname(a.rust))), "pdf": de_los_pdf(a.pdf, a.trabajo), "opj": de_opj(a.trabajo), "bandas": de_bandas(a.trabajo)}
    print(" ".join(f"{g}: {len(v)} flujos" for g, v in grupos.items()), f"({time.time() - inicio:.0f} s)")
    casos = arma(grupos, a.semilla, a.mutaciones)
    print(len(casos), "casos,", sum(len(d) for _, d, _ in casos) >> 20, "MiB")
    # Un archivo por cada tanda, repartidos para que lo pesado no caiga junto.
    tandas = [list(range(k, len(casos), a.jobs * 3)) for k in range(a.jobs * 3)]
    resultados, tiempos = {}, collections.Counter()
    for nombre, programa in (("rust", a.rust), ("blood", a.blood)):
        t = time.time()
        with cf.ThreadPoolExecutor(a.jobs) as hilos:
            partes = hilos.map(lambda k: corre(programa, casos, tandas[k],
                                               os.path.join(a.trabajo, f"casos-{nombre}-{k}.bin"),
                                               # La salida no depende de los hilos: Blood prueba con todos, 1, 2 y 3.
                                               (0, 1, 2, 3, 0, 0)[k % 6] if nombre == "blood" else 0), range(len(tandas)))
            resultados[nombre] = {i: s for parte_ in partes for i, s in parte_.items()}
        tiempos[nombre] = time.time() - t
    distintos, abortos, panicos = [], [], []
    en_bandas = 0
    errores = collections.Counter()
    decodificados = collections.Counter()
    for i, (grupo, dato, quiere) in enumerate(casos):
        r, b = resultados["rust"].get(i), resultados["blood"].get(i)
        if r is None or b is None or r != b:
            distintos.append(i)
        if b is None or b.startswith(b"ABORTA"):
            abortos.append(i)
        if r is None:
            continue
        if b"PANIC" in r:
            panicos.append(i)
        if r.endswith(b"ok\n"):
            decodificados[grupo] += 1
            alto, niveles = alto_y_niveles(dato)
            en_bandas += alto > 64 and niveles > 0 and quiere == (0, 0)
        texto = r.decode("utf-8", "replace")
        for e in ERRORES:
            if e in texto:
                errores[e] += 1
                break
    total = collections.Counter(g for g, _, _ in casos)
    for g in total:
        print(f"  {g}: {total[g]} casos, {decodificados[g]} decodificados")
    print("errores vistos:", len(errores), "de", len(ERRORES), "; sin ver:", [e for e in ERRORES if e not in errores])
    print(f"{en_bandas} imágenes enteras de más de 64 filas y con ondícula")
    print(f"Rust {tiempos['rust']:.1f} s, Blood {tiempos['blood']:.1f} s, total {time.time() - inicio:.0f} s")
    print(f"{len(casos)} casos, {len(distintos)} diferencias, {len(abortos)} abortos en Blood, {len(panicos)} pánicos en Rust")
    for i in distintos[:8]:
        grupo, dato, quiere = casos[i]
        ruta = os.path.join(a.trabajo, f"fallo-{i}.j2k")
        with open(ruta, "wb") as f:
            f.write(dato)
        print(f"--- caso {i} ({grupo}, pedido {quiere}): {ruta}")
        r, b = (resultados[n].get(i, b"(nada)").decode("utf-8", "replace").splitlines() for n in ("rust", "blood"))
        for k in range(max(len(r), len(b))):
            x, y = (s[k] if k < len(s) else "" for s in (r, b))
            if x != y:
                print("  rust :", x[:300])
                print("  blood:", y[:300])
                break
    sys.exit(1 if distintos or abortos or en_bandas < 50 else 0)


if __name__ == "__main__":
    main()
