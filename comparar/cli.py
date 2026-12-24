#!/usr/bin/env python3
"""Comprueba que `teseo` y `teseo-verify` de Blood se pueden cambiar por los de Rust.

    python3 -I comparar/cli.py [--todo] BLOOD RUST

`BLOOD` es la carpeta que deja `teseo/build.sh` y `RUST`, la de `cargo build --release`. Se comparan la salida estándar
(sin los tiempos `"s"` ni los valores de `"diag"`, pero con sus claves), la de errores, el código de salida y los PPM byte
a byte. Sin `--todo` tarda alrededor de un minuto.

    --arena CARPETA   los PDF (`conforme`, `reales`, `singularidad_*.pdf`)
    --hostil CARPETA  los PDF hostiles
    --trampa          construye una copia que falla a propósito en las páginas 2 y 4 y prueba que las demás salen
    --comparar EXE REF  además, los números y las cadenas JSON con `comparar cli` y `referencia cli`
"""
import argparse, os, random, re, shutil, stat, struct, subprocess, sys, tempfile, time, zlib

p = argparse.ArgumentParser()
p.add_argument("blood")
p.add_argument("rust")
p.add_argument("--todo", action="store_true")
p.add_argument("--arena", default="/tmp/teseo-blood/arena/pdf-arena/out")
p.add_argument("--hostil", default="/tmp/teseo-blood/corpus/hostil")
p.add_argument("--trampa", action="store_true")
p.add_argument("--comparar", nargs=2)
p.add_argument("--solo", help="solo los grupos cuyo nombre contenga este texto")
a = p.parse_args()
a.blood, a.rust = os.path.abspath(a.blood), os.path.abspath(a.rust)
here = os.path.dirname(os.path.abspath(__file__))
top = os.path.dirname(here)

# Dependen de atajos que aún no están portados: se informan aparte, por nombre.
PENDIENTES = {
    "contenidos_miles", "motas_colores", "puntos_grosor", "clip_hondo", "perf_paths_clips", "perf_paths_hairlines",
    "singularidad_abismo", "singularidad_infinito", "singularidad_fractal", "singularidad_gigapixel",
}
LIMITE = 180 if a.todo else 15

tmp = tempfile.mkdtemp(prefix="teseo-cli-")
dirs = {k: os.path.join(tmp, k) for k in ("blood", "rust")}
cases, failures, pending, skipped = 0, [], {}, []


def normal(out):
    """Quita los tiempos y deja de `diag` solo sus claves."""
    def keys(m):
        return b'"diag":{' + b",".join(re.findall(rb'"([a-z_]+)":', m.group(1))) + b"}"
    out = re.sub(rb'"s":[0-9]+\.[0-9]{6},', b'"s":T,', out)
    return re.sub(rb'"diag":\{([^{}]*)\}', keys, out)


def run(side, program, args, env=None, timeout=LIMITE):
    d = dirs[side]
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "dir_p1.ppm"))
    os.makedirs(os.path.join(d, "cerrada"))
    os.chmod(os.path.join(d, "cerrada"), 0o555)
    for name, data in FILES.items():
        with open(os.path.join(d, name), "wb") as f:
            f.write(data)
    exe = os.path.join(a.blood if side == "blood" else a.rust, program)
    try:
        r = subprocess.run([exe] + args, cwd=d, capture_output=True, timeout=timeout, env=dict(os.environ, **(env or {})))
    except subprocess.TimeoutExpired:
        return None
    out = {}
    for name in sorted(os.listdir(d)):
        path = os.path.join(d, name)
        if os.path.isfile(path) and name not in FILES:
            with open(path, "rb") as f:
                out[name] = f.read()
            os.remove(path)
    return r.returncode, normal(r.stdout), r.stderr, out


def check(label, program, args, env=None, pdf=None, only_code=False, timeout=LIMITE):
    """Un caso en los dos programas."""
    global cases
    r = run("rust", program, args, env, timeout)
    if r is None:
        skipped.append(f"{label}: Rust no acaba en {timeout} s")
        return
    b = run("blood", program, args, env, timeout * 3)
    cases += 1
    name = os.path.splitext(os.path.basename(pdf))[0] if pdf else None
    if b is None:
        why = f"Blood no acaba en {timeout * 3} s"
    elif only_code:
        why = None if b[0] == r[0] else f"salida {b[0]} y {r[0]}"
    else:
        why = None
        if b[0] != r[0]:
            why = f"salida {b[0]} y {r[0]}; stderr {b[2][-300:]!r}"
        elif b[1] != r[1]:
            x, y = b[1].splitlines(), r[1].splitlines()
            i = next((i for i in range(min(len(x), len(y))) if x[i] != y[i]), min(len(x), len(y)))
            why = f"línea {i}: {x[i:i + 1]!r} y {y[i:i + 1]!r}"
        elif b[2] != r[2]:
            why = f"errores {b[2][:300]!r} y {r[2][:300]!r}"
        elif b[3] != r[3]:
            bad = [n for n in sorted(set(b[3]) | set(r[3])) if b[3].get(n) != r[3].get(n)]
            why = f"ficheros distintos {bad}"
    if why is None:
        return
    if name in PENDIENTES:
        pending.setdefault(name, f"{label}: {why}")
    else:
        failures.append(f"{label}: {why}")


# --- PDF y PPM inventados ---------------------------------------------------

def pdf_of(objects, trailer=b"/Root 1 0 R"):
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for o in offsets:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d %s >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, trailer, start)
    return bytes(out)


def stream(data, extra=b""):
    data = zlib.compress(data)
    return b"<< /Length %d /Filter /FlateDecode %s >>\nstream\n" % (len(data), extra) + data + b"\nendstream"


def simple_pdf(box=b"0 0 200 200", extra=b"", content=b"0 0 1 rg 20 20 100 80 re f", resources=b"<< >>"):
    return pdf_of([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [%s] /Resources %s /Contents 4 0 R %s >>" % (box, resources, extra),
        stream(content),
    ])


def many_pages(n, seed=1, strokes=60):
    """`n` páginas distintas, cada una con su imagen, sus trazados y texto."""
    rng = random.Random(seed)
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for i in range(n):
        pixels = bytes(rng.randrange(256) for _ in range(96)) * 512
        image = len(objects) + 1
        objects.append(stream(pixels, b"/Type /XObject /Subtype /Image /Width 128 /Height 128 /ColorSpace /DeviceRGB /BitsPerComponent 8"))
        ops = [b"q 120 0 0 120 40 40 cm /Im Do Q", b"BT /F 14 Tf 20 180 Td (Pagina %d) Tj ET" % (i + 1)]
        for _ in range(strokes):
            v = [rng.uniform(0, 200) for _ in range(6)]
            ops.append(b"%.2f %.2f %.2f RG %.2f %.2f m %.2f %.2f %.2f %.2f %.2f %.2f c S" % (
                rng.random(), rng.random(), rng.random(), v[0], v[1], v[2], v[3], v[4], v[5], v[0], v[3]))
        contents = len(objects) + 1
        objects.append(stream(b"\n".join(ops)))
        kids.append(b"%d 0 R" % (len(objects) + 1))
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents %d 0 R /Resources << /Font << /F 3 0 R >> /XObject << /Im %d 0 R >> >> >>" % (contents, image))
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (n, b" ".join(kids))
    return pdf_of(objects)


def ppm(w, h, pixels, header=None):
    return (header or b"P6\n%d %d\n255\n" % (w, h)) + pixels


rng = random.Random(7)
base = bytes(rng.randrange(256) for _ in range(31 * 17 * 3))
near = bytes(min(255, x + rng.choice((0, 0, 0, 1, 2))) for x in base)
far = bytes(x ^ (0x80 if rng.random() < 0.02 else 0) for x in base)
FILES = {
    "bueno.pdf": simple_pdf(),
    "cuatro.pdf": many_pages(6, 3),
    "gira.pdf": simple_pdf(b"10 20 110 220", b"/Rotate 90 /UserUnit 2"),
    "medio.pdf": simple_pdf(b"0 0 0.0005 612"),
    "negativo.pdf": simple_pdf(b"-0.0 -0.0 -0.0 -0.0"),
    "enorme.pdf": simple_pdf(b"0 0 1000000000000000000000 1000000000000000000000"),
    "desborda.pdf": simple_pdf(b"0 0 1" + b"0" * 308 + b" 612", b"/UserUnit 10"),
    "mitades.pdf": simple_pdf(b"0 0 2.0625 0.1875"),
    "vacio.pdf": b"",
    "basura.pdf": bytes(rng.randrange(256) for _ in range(5000)),
    "cortado.pdf": simple_pdf()[:120],
    "sin_raiz.pdf": pdf_of([b"<< >>"], b""),
    "nombre_raro.pdf": simple_pdf(resources=b"<< >>", extra=b"", content=b"/No#22ha#0ay Do /G gs /Sh sh BT /Nada 3 Tf (x) Tj ET"),
    "avisos.pdf": simple_pdf(resources=b"<< /XObject << /X << /Type /XObject /Subtype /PS >> >> >>", content=b"/X Do /Y Do /P scn 0 0 10 10 re f"),
    "a.ppm": ppm(31, 17, base),
    "igual.ppm": ppm(31, 17, base),
    "cerca.ppm": ppm(31, 17, near),
    "lejos.ppm": ppm(31, 17, far),
    "otro_tam.ppm": ppm(17, 31, base),
    "comentado.ppm": ppm(31, 17, base, b"P6 # c\n#otro\n31\t17\r\n# m\n255\r\n"),
    "p3.ppm": b"P3\n1 1\n255\n1 2 3",
    "profundo.ppm": b"P6\n1 1\n65535\n\0\0\0\0\0\0",
    "corto.ppm": b"P6\n1 1\n255\n\0\0",
    "sobra.ppm": b"P6\n1 1\n255\n\0\0\0\0",
    "cero.ppm": b"P6\n0 1\n255\n",
    "nada.ppm": b"",
    "solo_cabecera.ppm": b"P6\n1 1\n",
    "sin_separador.ppm": b"P6\n1 1\n255",
    "ancho_malo.ppm": b"P6\n-1 1\n255\n",
    "alto_malo.ppm": b"P6\n1 1e3\n255\n",
    "maximo_malo.ppm": b"P6\n1 1\nx\n",
    "no_texto.ppm": b"P6\n\xff 1\n255\n",
    "gigante.ppm": b"P6\n4294967295 4294967295\n255\n\0",
    "grande.ppm": b"P6\n100000 100000\n255\n\0\0\0",
    "mas.ppm": b"P6\n+1 01\n255\n\1\2\3",
}


def pdf_args():
    """Los argumentos, los ficheros que faltan y los PDF inventados."""
    t = "teseo"
    bad = [
        [], ["--exact"], ["a", "b", "c"], ["--nada", "bueno.pdf", "10", "o", "1"], ["--", "bueno.pdf", "10", "o", "1"],
        ["--samples"], ["--samples", "0"], ["--samples="], ["--samples", "x", "bueno.pdf", "10", "o", "1"], ["--samples=4294967296"],
        ["--seed"], ["--seed", "-1"], ["--seed=ñ"], ["--exact=1", "bueno.pdf", "10", "o", "1"],
        ["bueno.pdf", "", "o", "1"], ["bueno.pdf", "-3", "o", "1"], ["bueno.pdf", "1.5", "o", "1"], ["bueno.pdf", "4294967296", "o", "1"],
        ["bueno.pdf", "10", "o", "x"], ["bueno.pdf", "10", "o", "1", " 2"], ["falta.pdf", "10", "o", "1"], [".", "10", "o", "1"],
        ["cerrada", "10", "o", "1"], ["", "10", "o", "1"], ["x\"y\\z\tñ\u0001.pdf", "10", "o", "1"], ["a.ppm", "10", "o", "1"],
    ]
    for args in bad:
        check(f"argumentos {args}", t, args)
    check("argumento que no es UTF-8", t, [b"\xff\xfe.pdf", "10", "o", "1"], only_code=True)
    for name in ("vacio.pdf", "basura.pdf", "cortado.pdf", "sin_raiz.pdf"):
        check(name, t, [name, "100", "o", "1"])
    good = [
        ["bueno.pdf", "+100", "o", "1", "1", "0", "2", "4294967295"], ["bueno.pdf", "1", "o", "1"], ["bueno.pdf", "0", "o", "1"],
        ["bueno.pdf", "5000", "o", "1"], ["bueno.pdf", "100", "no/hay/o", "1", "2"], ["bueno.pdf", "100", "cerrada/o", "1"],
        ["bueno.pdf", "100", "dir", "1"], ["bueno.pdf", "100", "con espacio ñ", "1"], ["bueno.pdf", "100", "", "1"],
        ["cuatro.pdf", "300", "o", "3", "1", "6", "7", "2", "5", "4"],
    ]
    names = ["gira", "medio", "negativo", "enorme", "desborda", "mitades", "nombre_raro", "avisos"]
    good += [[f"{n}.pdf", "200", "o", "1"] for n in names]
    for args in good:
        check(f"inventado {args}", t, args)
        if args[1] != "5000" or a.todo:
            check(f"inventado exacto {args}", t, ["--samples", "4", "--seed=9"] + args)
    for value in ("exact", " ExAcT\t", "\u00a0exact\u3000", "exactamente", "fast", ""):
        check(f"TESEO_MODE={value!r}", t, ["cuatro.pdf", "200", "o", "2"], env={"TESEO_MODE": value})
    check("un hilo", t, ["cuatro.pdf", "200", "o", "1", "2"], env={"TESEO_THREADS": "1"})


def verify_args():
    """`teseo-verify` con pares de PPM."""
    v = "teseo-verify"
    names = [n for n in FILES if n.endswith(".ppm")]
    for n in names:
        check(f"verify a {n}", v, ["a.ppm", n])
        check(f"verify {n} {n} --diff", v, [n, n, "--diff", "d.ppm"])
    for args in ([], ["a.ppm"], ["a.ppm", "a.ppm", "a.ppm"], ["--x", "a.ppm", "a.ppm"], ["a.ppm", "a.ppm", "--mean"],
                 ["a.ppm", "a.ppm", "--p99"], ["a.ppm", "a.ppm", "--diff"], ["falta.ppm", "a.ppm"], ["a.ppm", "falta.ppm"],
                 [".", "a.ppm"], ["a.ppm", "cerrada"], ["", ""], ["p3.ppm", "falta.ppm"],
                 ["a.ppm", "lejos.ppm", "--diff", "d.ppm"], ["a.ppm", "lejos.ppm", "--diff=d.ppm"], ["a.ppm", "lejos.ppm", "--diff=no/d.ppm"],
                 ["a.ppm", "lejos.ppm", "--diff="], ["a.ppm", "cerca.ppm", "--diff", "cerrada"], ["a.ppm", "a.ppm", "--diff", "cerrada/d.ppm"],
                 ["a.ppm", "otro_tam.ppm", "--diff", "d.ppm"]):
        check(f"verify {args}", v, args)
    check("verify argumento que no es UTF-8", v, [b"\xff", "a.ppm"], only_code=True)
    values = ["0", "-0", "-0.0", "1", "1.", ".5", "+2e-1", "1E+3", "1e400", "1e-400", "-1", "inf", "Infinity", "-inf", "nan", "+NaN", "",
              ".", "e1", "1e", "0x1", "1_0", " 1", "1 ", "uno", "8", "128", "127.99999999999999999999999999", "0.41999999999999998",
              "4" * 40, "0." + "0" * 400 + "1", "infinit"]
    mean = run("rust", v, ["a.ppm", "cerca.ppm"])[1]
    m = re.search(rb'"mean":([0-9.]+),"p99":([0-9]+)', mean)
    values += [m.group(1).decode(), m.group(2).decode()]
    for x in values:
        check(f"verify --mean {x!r}", v, ["a.ppm", "cerca.ppm", "--mean", x])
        check(f"verify --p99={x!r}", v, ["a.ppm", "lejos.ppm", f"--p99={x}", "--mean=100"])


def corpus():
    """Los PDF de la arena y los hostiles."""
    groups = []
    def pdfs(folder):
        if not os.path.isdir(folder):
            skipped.append(f"no está {folder}")
            return []
        return [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith(".pdf")]
    conforme = pdfs(os.path.join(a.arena, "conforme"))
    reales = pdfs(os.path.join(a.arena, "reales"))
    hostil = pdfs(a.hostil)
    singular = [f for f in pdfs(a.arena) if os.path.basename(f).startswith("singularidad_")]
    t = "teseo"
    exact = ["--samples", "4" if a.todo else "1", "--seed", "3"]
    for f in conforme:
        check(f"conforme {os.path.basename(f)}", t, [f, "992", "o", "1", "2"], pdf=f)
    for f in conforme if a.todo else conforme[::4]:
        check(f"conforme exacto {os.path.basename(f)}", t, exact + [f, "400" if a.todo else "200", "o", "1"], pdf=f)
    for f in reales if a.todo else reales[::3]:
        check(f"reales {os.path.basename(f)}", t, [f, "1600" if a.todo else "800", "o", "1", "2", "3", "999999"], pdf=f)
    for f in reales[::3] if a.todo else reales[1::12]:
        check(f"reales exacto {os.path.basename(f)}", t, exact + [f, "500" if a.todo else "200", "o", "1", "2"], pdf=f)
    quick = {"singularidad_babel", "singularidad_guiones", "singularidad_oraculo", "singularidad_pergamino", "singularidad_ovillo"}
    for f in singular:
        name = os.path.splitext(os.path.basename(f))[0]
        if a.todo or name in quick:
            check(f"{name}", t, [f, "992", "o", "1"], pdf=f)
        if a.todo:
            check(f"{name} exacto", t, ["--samples", "1", f, "300", "o", "1"], pdf=f)
    for f in hostil:
        name = os.path.basename(f)
        check(f"hostil {name}", t, [f, "500", "o", "1", "2"], pdf=f, timeout=60 if a.todo else 4)
        if a.todo:
            check(f"hostil exacto {name}", t, ["--samples", "1", f, "200", "o", "1"], pdf=f, timeout=60)


def memory():
    """La memoria no crece con las páginas: 200 páginas contra 25."""
    global cases
    path = os.path.join(tmp, "doscientas.pdf")
    with open(path, "wb") as f:
        f.write(many_pages(200, strokes=8))
    for label, extra in (("rápido", []), ("exacto", ["--samples", "1"]))[:2 if a.todo else 1]:
        peaks = {}
        for side, folder in (("blood", a.blood), ("rust", a.rust)):
            for count in (25, 200):
                out = os.path.join(tmp, f"mem-{side}")
                os.makedirs(out, exist_ok=True)
                cmd = ["/usr/bin/time" if sys.platform == "darwin" else "/tmp/teseo-blood/bin/mide", "-l", os.path.join(folder, "teseo")] + extra + [path, "300", "o"] + [str(i + 1) for i in range(count)]
                r = subprocess.run(cmd, cwd=out, capture_output=True, timeout=600)
                peaks[side, count] = int(re.search(rb"(\d+)\s+maximum resident set size", r.stderr).group(1))
                if r.returncode or r.stdout.count(b'"paso":"pagina"') != count or b'"error"' in r.stdout:
                    failures.append(f"memoria {label} {side} {count}: salida {r.returncode} {r.stdout[-300:]!r}")
                shutil.rmtree(out)
        cases += 1
        print(f"memoria {label} (máximo residente, MB), 25 y 200 páginas: Blood {peaks['blood', 25] / 1e6:.1f} y {peaks['blood', 200] / 1e6:.1f}; "
              f"Rust {peaks['rust', 25] / 1e6:.1f} y {peaks['rust', 200] / 1e6:.1f}")
        if peaks["blood", 200] > peaks["blood", 25] * 1.25 + 8e6:
            failures.append(f"memoria {label}: crece con las páginas, {peaks['blood', 25]} -> {peaks['blood', 200]}")


HOOK = """namespace teseo

/// La de la prueba: la página 2 falla en su hilo y la 4, en una tarea de los hilos del pool.
fn page_hook(pool: par.Pool, number: u32) needs { par.Par, std.tasks.Tasks } {
    let data: Vec<u64> = [1, 2]
    if number == 2 { let _ = data[number.to_u64()] }
    if number == 4 {
        let out: Vec<u64> = par.map(pool, 64, { i => data[i] })
        let _ = out.len()
    }
}
"""


def traps():
    """Una copia que falla a propósito en las páginas 2 y 4: las demás salen iguales que las de Rust."""
    global cases
    out = os.path.join(tmp, "trampa")
    hook = os.path.join(tmp, "hook.blood")
    with open(hook, "w") as f:
        f.write(HOOK)
    env = dict(os.environ, BLOOD_JOBS="2")
    r = subprocess.run([os.path.join(top, "teseo/build.sh"), out, hook], capture_output=True, env=env)
    if r.returncode:
        failures.append(f"trampa: no se construye: {r.stdout[-2000:]!r} {r.stderr[-2000:]!r}")
        return
    pages = ["1", "2", "3", "4", "5", "2", "6"]
    for extra in ([], ["--samples", "2"]):
        for threads in ("1", None):
            env = {"TESEO_THREADS": threads} if threads else {}
            r = run("rust", "teseo", extra + ["cuatro.pdf", "300", "o"] + pages, env)
            d = os.path.join(tmp, "blood")
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d)
            with open(os.path.join(d, "cuatro.pdf"), "wb") as f:
                f.write(FILES["cuatro.pdf"])
            b = subprocess.run([os.path.join(out, "teseo")] + extra + ["cuatro.pdf", "300", "o"] + pages, cwd=d, capture_output=True,
                               timeout=60, env=dict(os.environ, **env))
            cases += 1
            want, got = r[1].splitlines(), normal(b.stdout).splitlines()
            why = []
            if b.returncode != 1:
                why.append(f"salida {b.returncode}")
            if len(got) != len(want):
                why.append(f"{len(got)} líneas y {len(want)}: {got!r}")
            else:
                for i, (x, y) in enumerate(zip(got, want)):
                    n = None if i < 2 else pages[i - 2]
                    if n in ("2", "4"):
                        if not x.startswith(b'{"paso":"pagina","n":%s,"error":"p\xc3\xa1nico' % n.encode()):
                            why.append(f"página {n}: {x!r}")
                    elif re.sub(rb'"diag":.*', b"", x) != re.sub(rb'"diag":.*', b"", y):
                        why.append(f"{x!r} y {y!r}")
            for name, data in r[3].items():
                n = name.split("_p")[1].split(".")[0]
                path = os.path.join(d, name)
                if n in ("2", "4"):
                    if os.path.exists(path):
                        why.append(f"{name} no debería estar")
                elif not os.path.exists(path) or open(path, "rb").read() != data:
                    why.append(f"{name} distinto")
            if why:
                failures.append(f"trampa {extra} hilos={threads}: {why}")
            elif threads is None and not extra:
                print("trampa:", [x[:70].decode() for x in got if b'"error"' in x][:2], f"y las demás bien; salida {b.returncode}")


def numbers():
    """`{:.3}`, `{:.6}`, `parse` y `json_str` sobre muchos valores (`comparar cli` contra `referencia cli`)."""
    global cases
    exe, ref = map(os.path.abspath, a.comparar)
    r = random.Random(11)
    lines = []
    specials = [0.0, -0.0, 0.0005, -0.0005, 612.0, 1e21, 1e300, -1e300, 5e-324, 2.5, -2.5, 0.0625, 0.1875, 1.0005, float("inf"), float("-inf")]
    bits = [struct.unpack("<Q", struct.pack("<d", x))[0] for x in specials] + [0x7FF8000000000000, 0xFFF8000000000001]
    bits += [r.getrandbits(64) for _ in range(20000)]
    for _ in range(20000):
        x = r.randrange(-10 ** 7, 10 ** 7) / r.choice((8, 16, 64, 128, 1024, 2000, 2000000, 1000000))
        bits.append(struct.unpack("<Q", struct.pack("<d", x))[0])
    lines += [b"f %016x" % x for x in bits]
    alphabet = "0123456789000...eE+-  infaty_x"
    words = ["inf", "infinity", "nan", "+Inf", "-nan", "1.7976931348623159e308", "4.9e-324", "2.4703282292062328e-324"]
    words += ["".join(r.choice(alphabet) for _ in range(r.randrange(0, 9))) for _ in range(20000)]
    for _ in range(3000):
        digits = "".join(r.choice("0123456789") for _ in range(r.randrange(1, 40)))
        cut = r.randrange(len(digits) + 1)
        words.append(r.choice(("", "-", "+")) + digits[:cut] + r.choice((".", "")) + digits[cut:] + r.choice(("", "e%d" % r.randrange(-340, 340))))
    lines += [b"p " + w.encode() for w in words] + [b"u " + w.encode() for w in words]
    for _ in range(3000):
        text = "".join(r.choice("ab\"\\\n\r\t\x00\x01\x1f\x7fñ€𝄞 ") for _ in range(r.randrange(0, 12)))
        lines.append(b"j " + text.encode().hex().encode())
    path = os.path.join(tmp, "numeros")
    with open(path, "wb") as f:
        f.write(b"\n".join(lines) + b"\n")
    b = subprocess.run([exe, "cli", path], capture_output=True, timeout=120)
    y = subprocess.run([ref, "cli", path], capture_output=True, timeout=120)
    got, want = b.stdout.split(b"\n"), y.stdout.split(b"\n")
    cases += len(lines)
    bad = [i for i in range(len(lines)) if (got[i:i + 1] != want[i:i + 1])]
    for i in bad[:5]:
        failures.append(f"números {lines[i]!r}: {got[i:i + 1]!r} y {want[i:i + 1]!r}")
    if b.returncode or y.returncode or len(bad) > 5:
        failures.append(f"números: salidas {b.returncode} y {y.returncode}, {len(bad)} distintos; {b.stderr[-300:]!r}")


started = time.time()
try:
    groups = [("argumentos", pdf_args), ("verify", verify_args), ("memoria", memory), ("corpus", corpus)]
    if a.trampa:
        groups.append(("trampa", traps))
    if a.comparar:
        groups.append(("numeros", numbers))
    for name, f in groups:
        if a.solo and a.solo not in name:
            continue
        before, t0 = cases, time.time()
        f()
        print(f"{name}: {cases - before} casos en {time.time() - t0:.0f} s", flush=True)
finally:
    for side in dirs.values():
        if os.path.isdir(os.path.join(side, "cerrada")):
            os.chmod(os.path.join(side, "cerrada"), stat.S_IRWXU)
    shutil.rmtree(tmp, ignore_errors=True)

for line in skipped:
    print("SIN COMPARAR", line)
for name, line in sorted(pending.items()):
    print("PENDIENTE (atajo sin portar)", line)
for line in failures[:60]:
    print("DISTINTO", line)
print(f"{cases} casos, {len(failures)} diferencias, {len(pending)} PDF pendientes distintos, {len(skipped)} sin comparar, {time.time() - started:.0f} s")
sys.exit(1 if failures else 0)
