"""Compara el renderizador exacto de Blood con el de Rust: bytes de la imagen o texto del error.

    python3 -I comparar/exactr.py BLOOD REFERENCIA [--amplio]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia`. Rust prepara cada escena, la vuelca y la
dibuja; Blood dibuja el volcado, con 1 y con 8 hilos. Las entradas son páginas del corpus de la arena (solo se leen),
copias truncadas y alteradas de algunas, los PDF mínimos de las pruebas de knockout y escenas generadas, muchas no
válidas. `--amplio` recorre todo el corpus y muchas más escenas. `TESEO_CORPUS` cambia la carpeta del corpus. Los
temporales se borran al acabar.
"""
import collections
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time

CORPUS = os.environ.get("TESEO_CORPUS", "/tmp/teseo-blood/arena/pdf-arena/out")

# Páginas elegidas para que entre ellas lleguen a todo lo que dibuja el renderizador: (archivo, página, lado).
ELEGIDAS = [
    ('conforme/anotacion_ap.pdf', 1, 96),
    ('conforme/base_devicergb.pdf', 1, 96),
    ('conforme/bx_ex.pdf', 1, 96),
    ('conforme/capa_oculta.pdf', 1, 96),
    ('conforme/cifrado_aes.pdf', 1, 96),
    ('conforme/cifrado_rc4.pdf', 1, 96),
    ('conforme/color_devicen.pdf', 1, 96),
    ('conforme/color_indexed.pdf', 1, 96),
    ('conforme/color_lab.pdf', 1, 96),
    ('conforme/cropbox.pdf', 1, 96),
    ('conforme/filtro_ascii85.pdf', 1, 96),
    ('conforme/filtro_asciihex.pdf', 1, 96),
    ('conforme/filtro_dct.pdf', 1, 96),
    ('conforme/filtro_flate_pred.pdf', 1, 96),
    ('conforme/filtro_lzw.pdf', 1, 96),
    ('conforme/filtro_rle.pdf', 1, 96),
    ('conforme/fondo_patron.pdf', 1, 96),
    ('conforme/form_xobject.pdf', 1, 96),
    ('conforme/fuente_cff.pdf', 1, 96),
    ('conforme/fuente_truetype.pdf', 1, 96),
    ('conforme/fuente_type0.pdf', 1, 96),
    ('conforme/fuente_type1.pdf', 1, 96),
    ('conforme/fuente_type3.pdf', 1, 96),
    ('conforme/grupo_knockout.pdf', 1, 96),
    ('conforme/grupo_no_aislado.pdf', 1, 96),
    ('conforme/identity_v.pdf', 1, 96),
    ('conforme/imagen_inline.pdf', 1, 96),
    ('conforme/imagen_mask_color.pdf', 1, 96),
    ('conforme/imagen_smask.pdf', 1, 96),
    ('conforme/indexed_rango.pdf', 1, 96),
    ('conforme/inglete_largo.pdf', 1, 96),
    ('conforme/jpeg_cmyk.pdf', 1, 96),
    ('conforme/jpeg_color.pdf', 1, 96),
    ('conforme/jpeg_progresivo.pdf', 1, 96),
    ('conforme/ocmd.pdf', 1, 96),
    ('conforme/patron_sombreado.pdf', 1, 96),
    ('conforme/patron_teselado.pdf', 1, 96),
    ('conforme/punto_remate.pdf', 1, 96),
    ('conforme/recorte_solapado.pdf', 1, 96),
    ('conforme/smask_bc.pdf', 1, 96),
    ('conforme/smask_tr.pdf', 1, 96),
    ('conforme/sombra_axial.pdf', 1, 96),
    ('conforme/sombra_radial.pdf', 1, 96),
    ('conforme/sombra_type1.pdf', 1, 96),
    ('conforme/sombra_type4.pdf', 1, 96),
    ('conforme/sombra_type5.pdf', 1, 96),
    ('conforme/sombra_type6.pdf', 1, 96),
    ('conforme/sombra_type7.pdf', 1, 96),
    ('conforme/texto_patron.pdf', 1, 96),
    ('conforme/texto_recorte.pdf', 1, 96),
    ('conforme/trans_alpha.pdf', 1, 96),
    ('conforme/trans_grupo.pdf', 1, 96),
    ('conforme/trans_multiply.pdf', 1, 96),
    ('conforme/trans_softmask.pdf', 1, 96),
    ('conforme/type0_cmap.pdf', 1, 96),
    ('conforme/union_inglete.pdf', 1, 96),
    ('hostil/arbol_hondo.pdf', 1, 96),
    ('hostil/contenidos_pegados.pdf', 1, 96),
    ('hostil/fase_guion.pdf', 1, 96),
    ('hostil/fuzz/fuzz_basico_0008.pdf', 1, 96),
    ('hostil/fuzz/fuzz_basico_0009.pdf', 1, 96),
    ('hostil/fuzz/fuzz_basico_0024.pdf', 1, 96),
    ('hostil/fuzz/fuzz_funcion_0086.pdf', 1, 96),
    ('hostil/fuzz/fuzz_imagen_0033.pdf', 1, 96),
    ('hostil/fuzz/fuzz_imagen_0045.pdf', 1, 96),
    ('hostil/guion_lejano.pdf', 1, 96),
    ('hostil/nombre_hex.pdf', 1, 96),
    ('hostil/nombre_largo.pdf', 1, 96),
    ('hostil/objeto_circular.pdf', 1, 96),
    ('hostil/ps4_negada.pdf', 1, 96),
    ('hostil/ps4_vacia.pdf', 1, 96),
    ('hostil/punto_guion.pdf', 1, 96),
    ('hostil/smask_recursiva.pdf', 1, 96),
    ('hostil/type3_anidado.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/annotation-border-styles.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/basicapi.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/basicapi.pdf', 2, 96),
    ('reales/pdfjs/test/pdfs/blendmode.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/bug1844576.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/bug1851498.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/bug1898053_minimal.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/bug900822.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/crypt_filters.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/dates.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/doc_actions.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/extgstate.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/extractPages_null_in_array.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/freetexts.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/image-rotated-black-white-ratio.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue10572.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue11279.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue11578_reduced.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue11656.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue11931.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue13561_reduced.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue14802.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue14953.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue1512r.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue15716.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue16038.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue17064_readonly.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue17679.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue18529.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue18894.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue19424.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue19633.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue19695.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue20232.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue20294_reduced.pdf', 1, 64),
    ('reales/pdfjs/test/pdfs/issue22489.pdf', 1, 64),
    ('reales/pdfjs/test/pdfs/issue269_2.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue3025.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue5010.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue6019.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue6296.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue6769.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/issue6961.pdf', 1, 64),
    ('reales/pdfjs/test/pdfs/issue6961.pdf', 2, 64),
    ('reales/pdfjs/test/pdfs/jpx_smaskindata.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/knockout_blend_multiply.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/knockout_groups_test.pdf', 2, 96),
    ('reales/pdfjs/test/pdfs/knockout_nested.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/nonisolated_blend_group_alpha.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/perf_transparency_group_stacks.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/rc_annotation.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/scorecard_reduced.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/shading_extend.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/smask_alpha_bc.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/smask_alpha_oob.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/smask_luminosity_oob_transfer.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/text_rise_eol_bug.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/tiling_shading_ctm.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/two_paragraphs.pdf', 1, 96),
    ('reales/pdfjs/test/pdfs/type3_space_gap.pdf', 1, 96),
    ('singularidad_guiones.pdf', 1, 96),
]

STATES = ("/Half << /ca 0.5 /CA 0.5 >> /None << /ca 0 >> /Full << /ca 1 >> "
          "/Mul << /BM /Multiply >> /Scr << /BM /Screen /ca 0.6 >>")


def pdf(page_extra, content, forms):
    """El mismo PDF que las pruebas de `render/exact/knockout/tests.rs`."""
    names = "".join("/F%d %d 0 R " % (i, 5 + i) for i in range(len(forms)))
    resources = "<< /ExtGState << %s >> /XObject << %s>> >>" % (STATES, names)

    def stream(head, body):
        return "<< %s /Length %d >>\nstream\n%s\nendstream" % (head, len(body), body)

    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 20 20] /Resources %s /Contents 4 0 R %s >>" % (resources, page_extra),
        stream("", content),
    ]
    for group, body in forms:
        own = "" if "/Resources" in group else "/Resources " + resources
        objects.append(stream("/Type /XObject /Subtype /Form /BBox [0 0 20 20] %s %s" % (own, group), body))
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for i, body in enumerate(objects):
        offsets.append(len(out))
        out += ("%d 0 obj\n%s\nendobj\n" % (i + 1, body)).encode()
    xref = len(out)
    size = len(objects) + 1
    out += ("xref\n0 %d\n0000000000 65535 f \n" % size).encode()
    for offset in offsets:
        out += ("%010d 00000 n \n" % offset).encode()
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)).encode()
    return bytes(out)


def knockout_pdfs():
    ko = "/Group << /S /Transparency /I true /K true >>"
    ko_over = "/Group << /S /Transparency /I false /K true >>"
    plain = "/Group << /S /Transparency /I true >>"
    over = "/Group << /S /Transparency /I false >>"
    page = ".8 .6 .4 rg 0 0 20 20 re f /F0 Do"
    yield pdf("", page, [(ko, "/Half gs 1 0 0 rg 2 2 12 12 re f 0 1 0 rg 6 6 12 12 re f")])
    yield pdf("", page, [(ko, "1 0 0 rg 2 2 16 16 re f /None gs 10 2 8 16 re f")])
    yield pdf("", page, [(ko_over, "/Mul gs .5 1 1 rg 2 2 12 12 re f 1 .5 1 rg 6 6 12 12 re f")])
    for inner in (plain, over):
        yield pdf("", page, [(ko, "1 0 0 rg 2 2 16 16 re f /Half gs /F1 Do"), (inner, "0 1 0 rg 10 2 8 16 re f")])
    yield pdf("", page, [(ko, "1 0 0 rg 2 2 16 16 re f /Half gs /F1 Do"), (plain, "/F2 Do"), (over, "0 1 0 rg 10 2 8 16 re f")])
    yield pdf("", page, [(over, "/F1 Do"), (ko_over, "/Half gs 1 0 0 rg 2 2 12 12 re f 0 1 0 rg 6 6 12 12 re f")])
    yield pdf("/Group " + ko[7:], "1 0 0 rg 2 2 16 16 re f /Half gs 0 0 1 rg 10 2 8 16 re f", [])
    curves = ("/Half gs 1 0 0 rg 2.5 2.5 m 2 19 12 19 17.3 11 c f /Scr gs 0 0 1 rg 6.4 3.3 11.2 13.8 re f "
              "/Full gs 3 w 0 1 0 RG 1 1 m 19 17 l S")
    for group in (ko, ko_over):
        yield pdf("", page, [(group, curves)])
    yield pdf("", page, [(over, "/Half gs .2 .9 .7 rg 2 2 12 12 re f /Mul gs /F1 Do"), (over, "/Scr gs .9 .1 .3 rg 4.5 4.5 13 13 re f")])
    cell = "/PatternType 1 /PaintType 1 /TilingType 1 /XStep 4 /YStep 4"
    user = ko + " /Resources << /Pattern << /P0 6 0 R >> >>"
    yield pdf("", page, [(user, "/Pattern cs /P0 scn 0 0 20 20 re f"), (cell, "1 0 0 rg 0 0 2 2 re f")])
    # Mosaicos como un solo elemento: a medias, con mezcla, con máscara de celdas que se pisan y con celdas translúcidas.
    user = " /Resources << /ExtGState << %s >> /Pattern << /P0 6 0 R >> >>" % STATES
    own = " /Resources << /ExtGState << %s >> >>" % STATES
    for group in (ko, ko_over):
        for box, step, body in (("0 0 4 4", 4, "1 0 0 rg 0 0 2 2 re f"), ("0 0 6 6", 4, "/Half gs 1 0 0 rg 0 0 5 5 re f 0 0 1 rg 3 3 3 3 re f"),
                                ("0 0 5.3 3.7", 3.1, "/Scr gs 0 .4 1 rg 1 1 m 5 0 l 3 4 l f 1 0 0 RG .7 w 0 2 m 5 2.5 l S"),
                                ("0 0 4 4", 5, "/None gs 0 0 4 4 re f")):
            tiled = "/PatternType 1 /PaintType 1 /TilingType 1 /BBox [%s] /XStep %s /YStep %s%s" % (box, step, step, own)
            for paint in ("/Half gs /Pattern cs /P0 scn 0 0 20 20 re f", "0 1 0 rg 0 0 9 20 re f /Mul gs /Pattern cs /P0 scn 3 3 m 19 5 l 9 18 l f",
                          "0 0 1 rg 0 0 20 9 re f /Pattern CS /P0 SCN 5 w /Scr gs 3 3 m 17 16 l S .2 g 8 8 4 4 re f"):
                yield pdf("", page, [(group + user, paint), (tiled, body)])
    for group in (ko, plain):
        yield pdf("", "q 5 0 0 5 0 0 cm /F0 Do Q", [(group, "0 w 0 2 m 4 2 l 2 0 m 2.5 4 l S")])

    def shaded(extra):
        return ("%s /Resources << /ExtGState << %s >> /Pattern << /P0 << /PatternType 2 /Shading << /ShadingType 2 "
                "/ColorSpace /DeviceRGB /Coords [0 0 20 0] /Extend [true true] %s /Function << /FunctionType 2 "
                "/Domain [0 1] /C0 [1 0 0] /C1 [1 0 0] /N 1 >> >> >> >> >>" % (ko, STATES, extra))

    for state in ("/Full gs", "/Half gs"):
        yield pdf("", page, [(shaded(""), "0 g 0 0 20 20 re f %s /Pattern CS /P0 SCN 4 w 4 4 m 16 16 l S" % state)])
    yield pdf("", page, [(shaded("/Background [0 1 0]"), "/Half gs /Pattern cs /P0 scn 0 0 20 20 re f")])
    yield pdf("", page, [(shaded("/Background [0 1 0]"), "/Pattern cs /P0 scn 0 0 20 20 re f")])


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


def casos(tmp, amplio):
    """Las líneas de caso de `referencia exactr`, con su nombre."""
    rng = random.Random(1)
    out = []

    def pagina(nombre, path, page, side, samples=None):
        i = len(out)
        samples = samples or (1, 2, 1, 4)[i % 4]
        out.append((nombre, "pdf\t%s\t%d\t%d\t%d\t%d" % (path, page, side, samples, i * 2654435761 % 2**32)))

    def archivo(nombre, data):
        path = os.path.join(tmp, nombre)
        with open(path, "wb") as f:
            f.write(data)
        return path

    for i, data in enumerate(knockout_pdfs()):
        for samples in (1, 16):
            pagina("knockout %d x%d" % (i, samples), archivo("ko%d.pdf" % i, data), 1, 20, samples)
    elegidas = []
    for rel, page, side in ELEGIDAS:
        path = os.path.join(CORPUS, rel)
        if os.path.exists(path):
            pagina("%s p%d" % (rel, page), path, page, side)
            elegidas.append((path, page, side))
        else:
            print("falta", path)
    # Copias truncadas y alteradas de las páginas pequeñas.
    chicas = [e for e in elegidas if os.path.getsize(e[0]) < 200000]
    for k in range(400 if amplio else 60):
        if not chicas:
            break
        path, page, side = chicas[k % len(chicas)]
        with open(path, "rb") as f:
            data = f.read()
        if k % 4 == 0:
            data = data[: int(len(data) * rng.choice((0.3, 0.6, 0.9, 0.99)))]
        else:
            data = corrompido(data, rng)
        pagina("alterado %d de %s" % (k, os.path.basename(path)), archivo("mut%d.pdf" % k, data), page, side)
    if amplio:
        todos = []
        for d, _, names in os.walk(CORPUS):
            todos += [os.path.join(d, n) for n in names if n.lower().endswith(".pdf")]
        for path in sorted(todos):
            for page in (1, 2, 3):
                pagina("%s p%d" % (os.path.relpath(path, CORPUS), page), path, page, 96)
    for seed in range(1, (6001 if amplio else 301)):
        out.append(("generada %d" % seed, "gen\t%d" % seed))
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
        last, size = time.time(), 0
        while p.poll() is None:
            time.sleep(0.02)
            now = os.path.getsize(out) + os.path.getsize(out + ".err")
            if now != size:
                size, last = now, time.time()
            elif time.time() - last > paciencia:
                p.kill()
                p.wait()
                return "colgado"
    return p.returncode


def lineas(path):
    with open(path, "rb") as f:
        return f.read().split(b"\n")[:-1]


def rust_lado(rust, tmp, lote, rasgos, saltos):
    """Las respuestas de Rust y los volcados de `lote`; el caso que lo cuelgue o lo tumbe sale como saltado."""
    respuestas, volcados = [], []
    env = dict(os.environ, EXACTR_COVER="1")
    pendientes = list(lote)
    while pendientes:
        lista = os.path.join(tmp, "lista.txt")
        with open(lista, "w") as f:
            f.write("".join(line + "\n" for _, line in pendientes))
        tsd = os.path.join(tmp, "rust.tsd")
        out = os.path.join(tmp, "rust.out")
        code = corre([rust, "exactr", lista, tsd], out, env, 20)
        dadas = lineas(out)
        hechas = registros(tsd)[: len(dadas)]
        with open(out + ".err", "rb") as f:
            for line in f.read().split(b"\n"):
                words = line.split()
                if len(words) > 4 and words[0] == b"F":
                    for w in words[4:]:
                        rasgos[w.decode()] += 1
        respuestas += [line.split(b" ", 1)[1] for line in dadas[: len(hechas)]]
        volcados += hechas
        pendientes = pendientes[len(hechas) :]
        if code != 0 and pendientes:
            saltos["Rust: " + ("más de 20 s" if code == "colgado" else "proceso caído (%s)" % code)] += 1
            respuestas.append(b"skip")
            volcados.append(b"")
            pendientes = pendientes[1:]
        os.remove(tsd)
    return respuestas, volcados


def blood_lado(blood, tmp, lote, volcados, hilos, fallos):
    """Las respuestas de Blood. Una trampa o un cuelgue quedan como respuesta y como fallo."""
    respuestas = []
    env = dict(os.environ, TESEO_THREADS=str(hilos))
    while len(respuestas) < len(volcados):
        first = len(respuestas)
        tsd = os.path.join(tmp, "blood.tsd")
        with open(tsd, "wb") as f:
            for rec in volcados[first:]:
                f.write(len(rec).to_bytes(8, "little") + rec)
        out = os.path.join(tmp, "blood.out")
        code = corre([blood, "exactr", tsd], out, env, 120)
        respuestas += [line.split(b" ", 1)[1] for line in lineas(out)]
        os.remove(tsd)
        if len(respuestas) < len(volcados):
            with open(out + ".err", "rb") as f:
                err = f.read()[:300]
            what = "colgado" if code == "colgado" else "salida %s: %r" % (code, err)
            fallos.append((lote[len(respuestas)][0], hilos, what.split("\\nbacktrace")[0]))
            respuestas.append(b"trampa")
    return respuestas


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    amplio = "--amplio" in sys.argv
    if len(args) != 2:
        sys.exit(__doc__)
    blood, rust = (os.path.abspath(a) for a in args)
    started = time.time()
    tmp = tempfile.mkdtemp(prefix="exactr.")
    rasgos, saltos, motivos = collections.Counter(), collections.Counter(), collections.Counter()
    iguales = {"imagen": 0, "error": 0}
    fallos = []
    try:
        todos = casos(tmp, amplio)
        for at in range(0, len(todos), 100):
            lote = todos[at : at + 100]
            esperado, volcados = rust_lado(rust, tmp, lote, rasgos, saltos)
            for hilos in (1, 8):
                dado = blood_lado(blood, tmp, lote, volcados, hilos, fallos)
                for (nombre, line), r, b in zip(lote, esperado, dado):
                    if r.startswith(b"skip"):
                        if hilos == 1:
                            why = r[5:].decode(errors="replace")
                            if why:
                                propios = ("panic", "vista demasiado grande", "volcado de más", "imagen")
                                saltos["Rust: " + (why if why.startswith(propios) else "no abre o no construye la escena")] += 1
                        continue
                    if b == b"trampa":
                        continue
                    if r != b:
                        i = next((i for i, (x, y) in enumerate(zip(r, b)) if x != y), min(len(r), len(b)))
                        fallos.append((nombre, hilos, "byte %d: rust %r blood %r [%s]" % (i, r[max(0, i - 20) : i + 30], b[max(0, i - 20) : i + 30], line)))
                    elif hilos == 1:
                        if r.startswith(b"I "):
                            iguales["imagen"] += 1
                        else:
                            iguales["error"] += 1
                            motivos[r[2:].decode(errors="replace")[:80]] += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("casos %d: %d imágenes y %d errores iguales con 1 y 8 hilos; saltados %d; diferencias y trampas %d; %.0f s"
          % (len(todos), iguales["imagen"], iguales["error"], sum(saltos.values()), len(fallos), time.time() - started))
    print("llegan a cada rasgo (casos):", ", ".join("%s %d" % kv for kv in sorted(rasgos.items())))
    print("errores iguales:", "; ".join("%d × %s" % (n, t) for t, n in motivos.most_common()))
    print("saltados:", "; ".join("%d × %s" % (n, t) for t, n in saltos.most_common()))
    for nombre, hilos, what in fallos[:40]:
        print("DISTINTO %s (%d hilos): %s" % (nombre, hilos, what))
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
