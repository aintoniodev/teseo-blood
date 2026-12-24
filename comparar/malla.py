"""Compara el búfer de visibilidad de las mallas de Blood con el de Rust: bytes de la imagen o texto del error.

    python3 -I comparar/malla.py BLOOD REFERENCIA [--casos N] [--desde N] [--solo TEXTO] [--parte K/N] [--reales]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-fastr`. Los casos son páginas generadas solo
de mallas y grupos (`mesh`), mallas sobre un dibujo (`under`) y las parejas plegadas de las pruebas de Rust (`fold`), con 1, 2 y
todos los hilos, y otra vez con teselas de 17 esquinas en Blood, que no deben cambiar nada. Con `--reales` son en su lugar las
páginas con mallas de los PDF del corpus, a dos tamaños. Las páginas que Rust deja a otra aceleración se comparan igual.

Sin más, 500 casos en alrededor de un minuto. Las señas del final dicen a cuántos casos llega cada rama.
"""
import collections
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("fastr", os.path.join(AQUI, "fastr.py"))
fastr = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(fastr)

LOTE = 60
# Hilos y lado de tesela.
PASADAS = (("1", None), ("2", None), (None, None), (None, "17"))


def reales(rust, tmp):
    """Las páginas de los PDF del corpus con algún sombreado de los tipos 4 a 7 a la vista en sus bytes o en el nombre."""
    out = []
    archivos = []
    for rel in fastr.corpus():
        with open(os.path.join(fastr.CORPUS, rel), "rb") as f:
            data = f.read()
        if re.search(rb"/ShadingType\s*[4-7]|/VerticesPerRow|/BitsPerFlag", data) or any(t in rel for t in ("mesh", "coons", "tensor")):
            archivos.append(rel)
    for rel, n in zip(archivos, fastr.paginas(rust, tmp, archivos)):
        for page in range(1, min(n, 6) + 1):
            for lado in (150, 500):
                out.append(("%s p%d %d" % (rel, page, lado), "pdf\t%s\t%d\t%d" % (os.path.join(fastr.CORPUS, rel), page, lado)))
    return out


def main():
    args, opciones = [], {"--casos": "500", "--desde": "1", "--solo": "", "--parte": "1/1"}
    resto = sys.argv[1:]
    con_reales = "--reales" in resto
    resto = [a for a in resto if a != "--reales"]
    while resto:
        a = resto.pop(0)
        if a in opciones:
            opciones[a] = resto.pop(0)
        else:
            args.append(a)
    if len(args) != 2:
        sys.exit(__doc__)
    blood, rust = (os.path.abspath(a) for a in args)
    started = time.time()
    tmp = tempfile.mkdtemp(prefix="malla.")
    rutas, senas, errores, saltos = (collections.Counter() for _ in range(4))
    fallos = []
    iguales = 0
    try:
        if con_reales:
            todos = reales(rust, tmp)
        else:
            desde = int(opciones["--desde"])
            todos = [("fold %d" % n, "fold\t%d" % n) for n in range(31)]
            for n in range(desde, desde + int(opciones["--casos"])):
                kind = "under" if n % 4 == 0 else "mesh"
                todos.append(("%s %d" % (kind, n), "%s\t%d" % (kind, n)))
        k, n = map(int, opciones["--parte"].split("/"))
        todos = [c for c in todos if opciones["--solo"] in c[0]][k - 1 :: n]
        for at in range(0, len(todos), LOTE):
            lote = todos[at : at + LOTE]
            esperado = fastr.rust_lado(rust, tmp, lote)
            for ruta, seen, full, _, _ in esperado:
                if ruta.startswith("skip"):
                    saltos[ruta[5:][:70]] += 1
                    continue
                rutas[ruta] += 1
                if full[:1] == b"E":
                    errores[full[2:].decode(errors="replace")[:80]] += 1
                if ruta in ("mesh", "under"):
                    senas.update(s for s in seen if "general-" not in s)
                else:
                    senas.update("rechazada:" + s for s in seen if s.startswith(("recorte-", "mascara-con", "torre", "con-un", "hijo-sin")))
            for hilos, tesela in PASADAS:
                if tesela:
                    os.environ["TESEO_TILE"] = tesela
                dado = fastr.blood_lado(blood, tmp, lote, esperado, hilos, fallos)
                os.environ.pop("TESEO_TILE", None)
                for caso, (ruta, _, full, general, _), (bf, bg) in zip(lote, esperado, dado):
                    if ruta.startswith("skip") or ruta == "batch" or bf == b"trampa":
                        continue
                    pares = [("general", general, bg), ("render", full, bf)]
                    malos = [(cual, r, b) for cual, r, b in pares if r != b]
                    for cual, r, b in malos:
                        donde = "%s hilos%s" % (hilos or "todos", ", tesela " + tesela if tesela else "")
                        fallos.append((caso, donde, "%s: %s" % (cual, fastr.distinto(r, b))))
                    iguales += not malos
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("casos %d (saltados %d), con 1/2/todos hilos y teselas de 17: comparaciones iguales %d; diferencias y trampas %d; %.0f s"
          % (len(todos), sum(saltos.values()), iguales, len(fallos), time.time() - started))
    print("ruta de Rust:", ", ".join("%s %d" % kv for kv in rutas.most_common()))
    print("llegan a cada rama (casos):", ", ".join("%s %d" % kv for kv in sorted(senas.items())))
    print("errores iguales:", "; ".join("%d × %s" % (n, t) for t, n in errores.most_common()))
    print("saltados:", "; ".join("%d × %s" % (n, t) for t, n in saltos.most_common(12)))
    for (nombre, _), donde, what in fallos[:40]:
        print("DISTINTO %s (%s): %s" % (nombre, donde, what))
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
