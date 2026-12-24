"""Compara con Rust, función a función, lo que `fastr` ganó con las piezas que solo cambian la velocidad.

    python3 -I comparar/restos.py BLOOD REFERENCIA [--todo] [--solo CLASE]

BLOOD es `comparar` compilado y REFERENCIA el binario de `comparar/referencia-restos`. Clases: `spill` (rejillas de
rectángulos leídas por partes), `box` (cajas sueltas de una operación), `adaptive` (un hilo o varios), `fonts` (el almacén
de glifos de las fuentes del PDF, sobre PDF del corpus y copias alteradas), `winansi` (`warm_up`) y `timed`
(`render_timed`). Cada una va en su proceso, que `adaptive` guarda estado, y en Blood con 1, 2 y todos los hilos.
Las respuestas han de ser iguales byte a byte; una trampa o un cuelgue de Blood es un fallo. Los temporales se borran.
"""
import collections
import importlib.util
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location("fastr_comun", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fastr.py"))
comun = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(comun)

CORPUS = comun.CORPUS
HILOS = ("1", "2", None)


def casos_fuentes(tmp, todo):
    rng = random.Random(2)
    archivos = comun.corpus()
    chicas = [a for a in archivos if os.path.getsize(os.path.join(CORPUS, a)) < 300000]
    reales = [a for a in chicas if a.startswith("reales")]
    otros = [a for a in chicas if not a.startswith("reales")]
    elegidos = reales[:: max(1, len(reales) // (200 if todo else 40))] + otros[:: max(1, len(otros) // (60 if todo else 10))]
    out = ["fonts\t" + os.path.join(CORPUS, rel) for rel in elegidos]
    for k in range(120 if todo else 30):
        rel = reales[(k * 37 + 5) % len(reales)]
        with open(os.path.join(CORPUS, rel), "rb") as f:
            data = f.read()
        data = data[: int(len(data) * rng.choice((0.6, 0.9, 0.99)))] if k % 5 == 0 else comun.corrompido(data, rng)
        path = os.path.join(tmp, "mut%d.pdf" % k)
        with open(path, "wb") as f:
            f.write(data)
        out.append("fonts\t" + path)
    return out


def casos_timed(todo):
    archivos = comun.corpus()
    out = ["timed\tpdf\t%s\t1\t%d" % (os.path.join(CORPUS, rel), lado)
           for rel in archivos[:: max(1, len(archivos) // (150 if todo else 25))] for lado in (110, 420)]
    out += ["timed\tgen\t%d" % s for s in range(1, 1201 if todo else 121)]
    out += ["timed\twide\t%d" % s for s in range(1, 401 if todo else 41)]
    out += ["timed\tfold\t%d" % n for n in range(0, 31, 1 if todo else 5)]
    out += ["timed\tlimit\t%d" % n for n in range(60)]
    return out


def grupos(tmp, todo):
    """(clase, tamaño de lote, casos)."""
    return [
        ("spill", 100, ["spill\t%d" % s for s in range(1, 4001 if todo else 601)]),
        ("box", 100, ["box\t%d" % s for s in range(1, 2001 if todo else 301)]),
        ("adaptive", 50, ["adaptive\t%d" % s for s in range(1, 31 if todo else 9)]),
        ("fonts", 10, casos_fuentes(tmp, todo)),
        ("winansi", 1, ["winansi"]),
        ("timed", 40, casos_timed(todo)),
    ]


def con_hilos(hilos):
    env = dict(os.environ)
    env.pop("TESEO_THREADS", None)
    if hilos:
        env["TESEO_THREADS"] = hilos
    return env


def rust_lado(rust, tmp, lote, hilos=None):
    """(motivo de salto o "", entrada, respuesta) de cada caso."""
    out = []
    while len(out) < len(lote):
        lista, ent, resp, dicho = (os.path.join(tmp, n) for n in ("lista.txt", "entradas", "respuestas", "rust.out"))
        with open(lista, "w") as f:
            f.write("".join(line + "\n" for line in lote[len(out) :]))
        for p in (ent, resp):
            if os.path.exists(p):
                os.remove(p)
        code = comun.corre([rust, lista, ent, resp], dicho, con_hilos(hilos), 90)
        with open(dicho, "rb") as f:
            lineas = f.read().decode(errors="replace").split("\n")[:-1]
        entradas, respuestas = comun.registros(ent), comun.registros(resp)
        n = min(len(lineas), len(entradas), len(respuestas))
        for i in range(n):
            words = lineas[i].split(" ", 2)
            out.append(("" if words[1] == "ok" else words[2], entradas[i], respuestas[i]))
        if len(out) < len(lote):
            out.append(("más de 90 s" if code == "colgado" else "proceso caído (%s)" % code, b"", b""))
    return out


def blood_lado(blood, tmp, esperado, hilos):
    """(respuesta, fallo) de cada caso."""
    out = []
    env = con_hilos(hilos)
    while len(out) < len(esperado):
        ent, dicho = os.path.join(tmp, "blood.in"), os.path.join(tmp, "blood.out")
        with open(ent, "wb") as f:
            for e in esperado[len(out) :]:
                f.write(len(e[1]).to_bytes(8, "little") + e[1])
        code = comun.corre([blood, "restos", ent], dicho, env, 180)
        out += [(r, "") for r in comun.registros(dicho)]
        if len(out) < len(esperado):
            with open(dicho + ".err", "rb") as f:
                err = f.read()[-400:]
            out.append((b"", "colgado" if code == "colgado" else "salida %s: %r" % (code, err)))
    return out


def distinto(r, b):
    n = next((i for i in range(min(len(r), len(b))) if r[i] != b[i]), min(len(r), len(b)))
    return "miden %d y %d; difieren en el byte %d: rust %r blood %r" % (len(r), len(b), n, r[max(0, n - 40) : n + 60], b[max(0, n - 40) : n + 60])


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    todo = "--todo" in sys.argv
    solo = ""
    if "--solo" in sys.argv:
        solo = sys.argv[sys.argv.index("--solo") + 1]
        args.remove(solo)
    if len(args) != 2:
        sys.exit(__doc__)
    blood, rust = (os.path.abspath(a) for a in args)
    started = time.time()
    tmp = tempfile.mkdtemp(prefix="restos.")
    hechos, saltos, iguales, distintos, rasgos = (collections.Counter() for _ in range(5))
    fallos = []
    try:
        for clase, tanda, casos in grupos(tmp, todo):
            if solo and solo != clase:
                continue
            for at in range(0, len(casos), tanda):
                lote = casos[at : at + tanda]
                esperado = rust_lado(rust, tmp, lote)
                for salto, _, resp in esperado:
                    if salto:
                        saltos["%s: %s" % (clase, salto[:60])] += 1
                        continue
                    hechos[clase] += 1
                    if clase == "spill":
                        lineas = resp.split(b"\n")
                        rasgos["rejilla compacta" if lineas[1].startswith(b"S") else "lectura cortada" if lineas[1] == b"F" else "sin rejilla por partes"] += 1
                        rasgos["rejilla de más de 32768"] += any(int(w.split(b":")[0]) > 2000 for w in lineas[0].split(b" ")[3:])
                    elif clase == "fonts":
                        rasgos["glifos pedidos"] += resp.count(b"\ng ")
                        rasgos["fuentes registradas"] += sum(l.startswith(b"R ") and not l.endswith(b" -") for l in resp.split(b"\n"))
                    elif clase == "timed":
                        rasgos["render_timed con error"] += resp.startswith(b"E ")
                for hilos in HILOS:
                    # Con un hilo Rust decide otra cosa: sus respuestas se sacan con los mismos.
                    if clase == "adaptive":
                        esperado = rust_lado(rust, tmp, lote, hilos)
                    for caso, (salto, _, r), (b, fallo) in zip(lote, esperado, blood_lado(blood, tmp, esperado, hilos)):
                        if fallo or (not salto and r != b):
                            fallos.append((caso, hilos, fallo or distinto(r, b)))
                            distintos[clase] += 1
                        elif not salto and hilos == HILOS[0]:
                            iguales[clase] += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    nombres = "/".join(h or "todos" for h in HILOS)
    print("casos %d (saltados %d) con %s hilos; diferencias y trampas %d; %.0f s"
          % (sum(hechos.values()), sum(saltos.values()), nombres, len(fallos), time.time() - started))
    print("iguales/casos:", ", ".join("%s %d/%d" % (c, iguales[c], n) for c, n in hechos.items()))
    print("rasgos:", ", ".join("%s %d" % kv for kv in sorted(rasgos.items())))
    if distintos:
        print("fallos por clase:", ", ".join("%s %d" % kv for kv in distintos.items()))
    print("saltados:", "; ".join("%d × %s" % (n, t) for t, n in saltos.most_common(10)))
    for caso, hilos, what in fallos[:30]:
        print("DISTINTO %s (%s hilos): %s" % (caso, hilos or "todos", what))
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
