"""Compara `comparar pageindex` (Blood) con `referencia pageindex` (Rust) byte a byte: la estrategia del árbol de páginas,
el interior de `PageIndex` y de `ChainIndex`, las cuentas de `chain_profile`, las páginas y los textos de error.

uso: python3 -I pageindex.py BLOOD RUST PDF_O_CARPETA... [--seed 1] [--jobs 2] [--scale 1] [--keep CARPETA]

Casos: los PDF dados, árboles inventados por encima y por debajo de las 4096 páginas y los 128 object streams (hechos como
en `document.py`), cadenas degeneradas con rarezas, cifrados, flujos estropeados y cortes y mutaciones. Cada tanda corre
con 1, 2 o todos los hilos, y los árboles que se indexan en paralelo se repiten con los tres.
"""
import argparse, concurrent.futures as cf, glob, hashlib, os, random, re, struct, subprocess, tempfile, time, types, zlib

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    """Los generadores de otro comparador, sin su `main`."""
    module = types.ModuleType(name)
    module.__file__ = os.path.join(HERE, name + ".py")
    with open(module.__file__, encoding="utf-8") as f:
        exec(compile(f.read().split("\ndef main():")[0], name + ".py", "exec"), module.__dict__)
    return module


DOC = load("document")
CRYPT = load("crypt")
ref, stream, ser, Pdf = DOC.ref, DOC.stream, DOC.ser, DOC.Pdf


# Cadenas degeneradas: cada nodo tiene una página y el siguiente nodo.
ODDITIES = [
    "comment", "escaped-kids", "escaped-count", "escaped-type", "escaped-attr", "wrong-type", "no-type", "string-kids",
    "nested-count", "duplicate", "count-off", "count-odd", "kid-huge", "gen-huge", "kid-spelling", "kids-odd", "kid-gen",
    "attr-odd", "cycle", "next-leaf", "shared-leaf", "leaf-is-node", "leaf-kids", "next-gen", "root-gen",
]


def value_attr(r):
    return r.choice([
        (b"MediaBox", b"[0 0 612 792]"), (b"MediaBox", b"[10 20 300.5 400]"), (b"MediaBox", b"[ -.5 +3 10. 7.25 ]"),
        (b"MediaBox", b"[0 0 100000000000000000 1]"), (b"CropBox", b"[5 5 50 50]"), (b"CropBox", b"[900 900 1000 1000]"),
        (b"Rotate", b"90"), (b"Rotate", b"-90"), (b"Rotate", b"450"), (b"Rotate", b"0"), (b"Rotate", b"180"),
        (b"Resources", b"<<>>"), (b"Resources", b"<</ProcSet[/PDF]>>"), (b"Resources", b"904 0 R"),
        (b"Resources", b"<</Font<</F1 904 0 R>>/X(y)>>"), (b"Resources", b"null"), (b"MediaBox", b"null"),
        (b"Rotate", b"null"), (b"CropBox", b"null"),
    ])


def odd_attr(r):
    return r.choice([
        (b"Rotate", b"45"), (b"Rotate", b"90.0"), (b"Rotate", b"(x)"), (b"Rotate", b"903 0 R"), (b"Rotate", b"9223372036854775807"),
        (b"Rotate", b"99999999999999999999"), (b"MediaBox", b"[0 0 1]"), (b"MediaBox", b"[0 0 1 1 1]"), (b"MediaBox", b"900 0 R"),
        (b"MediaBox", b"[0 0 902 0 R 10]"), (b"MediaBox", b"[0 0 1e3 10]"), (b"MediaBox", b"3"), (b"CropBox", b"(a)"),
        (b"Resources", b"7"), (b"Resources", b"905 0 R"), (b"Resources", b"999999 0 R"), (b"Resources", b"902 0 R"),
        (b"Resources", b"<</Self<<>>"), (b"Resources", b"[]"), (b"Resources", b"/N"), (b"Resources", b"904 0 X"),
    ])


def chain_objects(r, total, odd):
    """`número → cuerpo` de una cadena de `total` páginas y los números de sus nodos (los que van a object streams).
    `odd` rarezas en profundidades al azar."""
    objects = DOC.helpers()
    base = 1000
    node = [2] + [base + 2 * d for d in range(1, total)]
    leaf = [base + 2 * d + 1 for d in range(total)]
    density = r.choice([0.0, 0.002, 0.05, 0.5])
    sep = r.choice([b" ", b"", b"\n", b"\r\n", b"\t", b"  ", b"\x00", b"\x0c"])
    parents = r.random() < 0.5
    shuffled = r.random() < 0.3
    typed = r.random() < 0.9
    oddities = {}
    for _ in range(odd):
        d = r.choice([r.randrange(total), 0, total - 1, total // 2])
        oddities.setdefault(d, []).append(r.choice(ODDITIES))
    root_gen = 0
    plain = set()
    for d in range(total):
        kinds = oddities.get(d, [])
        kid = b"%d 0 R" % leaf[d]
        following = b"%d 0 R" % node[d + 1] if d + 1 < total else None
        count = b"%d" % (total - d)
        keys = {"type": b"/Type" + (sep or b"") + b"/Pages", "kids": None, "count": None}
        attrs = []
        if d == 0:
            attrs.append((b"MediaBox", b"[0 0 612 792]"))
        if r.random() < density:
            for _ in range(r.choice([1, 1, 2])):
                k, v = value_attr(r)
                if not any(k == a for a, _ in attrs):
                    attrs.append((k, v))
        page = {b"Type": b"/Page"}
        if r.random() < 0.02:
            k, v = value_attr(r)
            page[k] = v
        extra = []
        for kind in kinds:
            if kind == "comment":
                extra.append(r.choice([b"%\n", b"% /Count 3\n", b"% /Kids [1 0 R]\n", b"%x\r"]))
            elif kind == "wrong-type":
                keys["type"] = r.choice([b"/Type/Page", b"/Type/Foo", b"/Type 3", b"/Type(Pages)"])
            elif kind == "no-type":
                keys["type"] = None
            elif kind == "string-kids":
                extra.append(r.choice([b"/S (/Kids [1 0 R])", b"/S (/Count 9)", b"/S <2f4b696473>", b"/Kidsx 3", b"/S (\\() /T (/Rotate 45)"]))
            elif kind == "nested-count":
                extra.append(r.choice([b"/X<</Count 1>>", b"/X<</Kids[]>>", b"/X[<</Rotate 90>>]", b"/X<</Type/Page>>"]))
            elif kind == "duplicate":
                extra.append(r.choice([b"/Count 1", b"/Kids[]", b"/Rotate 90/Rotate 90", b"/MediaBox[0 0 1 1]/MediaBox[0 0 1 1]"]))
            elif kind == "count-off":
                count = b"%d" % max(0, total - d + r.choice([-1, 1, -d - 1]))
            elif kind == "count-odd":
                count = r.choice([b"0", b"4294967295", b"4294967296", b"-1", b"2.0", b"null", b"902 0 R", b"(x)", b"18446744073709551617",
                                  b"+" + count, b"000" + count, count + b"x", b""])
            elif kind == "kid-huge":
                kid = b"%d 0 R" % (r.choice([2**32, 2**64, 2**65]) + leaf[d])
            elif kind == "gen-huge":
                kid = b"%d %d R" % (leaf[d], r.choice([65536, 2**32, 2**64]))
            elif kind == "kid-spelling":
                kid = r.choice([b"000%d 0 R" % leaf[d], b"+%d 0 R" % leaf[d], b"%d 00000 R" % leaf[d], b"%d\n0\nR" % leaf[d],
                                b"%d %%c\n 0 R" % leaf[d], b"%d 0 Rx" % leaf[d], b"%d.0 0 R" % leaf[d]])
            elif kind == "kids-odd":
                kid = r.choice([b"%d 0 R %d 0 R" % (leaf[d], leaf[d]), b"<</Type/Page>>", b"", b"null", b"%d 0 R null" % leaf[d]])
            elif kind == "kid-gen":
                gen = r.choice([1, 2, 65535])
                kid = b"%d %d R" % (leaf[d], gen)
                plain.add((leaf[d], gen))
            elif kind == "attr-odd":
                k, v = odd_attr(r)
                attrs = [a for a in attrs if a[0] != k] + [(k, v)]
            elif kind == "cycle" and following:
                following = b"%d 0 R" % node[r.randrange(d + 1)]
            elif kind == "next-leaf" and following:
                following = b"%d 0 R" % leaf[r.randrange(total)]
            elif kind == "shared-leaf":
                kid = b"%d 0 R" % leaf[r.randrange(total)]
            elif kind == "leaf-is-node":
                kid = b"%d 0 R" % node[r.randrange(total)]
            elif kind == "leaf-kids":
                page[b"Kids"] = r.choice([b"null", b"[]", b"3", b"999999 0 R", b"901 0 R"])
            elif kind == "next-gen" and following:
                following = following.replace(b" 0 R", b" 1 R")
            elif kind == "root-gen":
                root_gen = 1
        inner = (kid + b" " + following) if following else kid
        keys["kids"] = b"/Kids" + r.choice([sep, b""]) + b"[" + inner + b"]"
        keys["count"] = b"/Count" + (sep or b" ") + count
        parts = [p for p in keys.values() if p is not None]
        parts += [b"/" + k + (sep or b" ") + v for k, v in attrs]
        if parents and d:
            parts.append(b"/Parent %d 0 R" % node[d - 1])
        parts += extra
        if shuffled:
            r.shuffle(parts)
        body = b"<<" + sep.join(parts) + b">>"
        if not typed and r.random() < 0.3:
            body = body.replace(b"/Type/Pages", b"")
        for kind in kinds:
            if kind == "escaped-kids":
                body = body.replace(b"/Kids", b"/Ki#64s", 1)
            elif kind == "escaped-count":
                body = body.replace(b"/Count", b"/C#6Funt", 1)
            elif kind == "escaped-type":
                body = body.replace(b"/Pages", b"/P#61ges", 1)
            elif kind == "escaped-attr":
                body = body.replace(b"/Rotate", b"/Rot#61te").replace(b"/MediaBox", b"/MediaB#6Fx").replace(b"/Resources", b"/Resourc#65s")
        objects[node[d]] = body
        objects[leaf[d]] = ser_page(page)
    if r.random() < 0.3:
        objects[leaf[r.randrange(total)]] = ({}, b"q Q")
    objects[1] = b"<</Type/Catalog/Pages 2 %d R>>" % root_gen
    return objects, node, leaf, plain


def ser_page(page):
    return b"<<" + b"".join(b"/" + k + b" " + v for k, v in page.items()) + b">>"


def damage_stream(r, num, members, p):
    """Un object stream estropeado: la cabecera, el filtro o los datos."""
    head, body = [], bytearray()
    for n, b in members:
        head.append(b"%d %d" % (n, len(body)))
        body += b + b"\n"
        p.size = max(p.size, n + 1)
    table = b" ".join(head) + b"\n"
    d = {"Type": "ObjStm", "N": len(members), "First": len(table), "Filter": "FlateDecode"}
    raw = table + bytes(body)
    roll = r.randrange(14)
    if roll == 0:
        d["N"] = r.choice([0, 1, len(members) - 1, len(members) + 1, -1, 10**9, b"null"])
    elif roll == 1:
        d["First"] = r.choice([0, 1, len(table) - 1, len(table) + 1, len(raw), len(raw) + 1, -1, b"(x)"])
    elif roll == 2:
        d["DecodeParms"] = r.choice([{"Predictor": 1}, {"Predictor": 12, "Columns": 4}, b"null", {}])
    elif roll == 3:
        d["Filter"] = r.choice([["FlateDecode"], ["FlateDecode", "FlateDecode"], "Fl", "Nada", b"null", b"[]"])
        if d["Filter"] == b"null" or d["Filter"] == b"[]":
            return p.put(num, stream(d, raw))
    elif roll == 4:
        del d["Filter"]
        return p.put(num, stream(d, raw))
    elif roll == 5:
        d["Filter"] = "ASCIIHexDecode"
        return p.put(num, stream(d, raw.hex().encode() + b">"))
    elif roll == 6:
        table = table.replace(b" ", r.choice([b"\n", b" %c\n ", b"  ", b"\x00", b" +", b" 0"]), r.randint(1, 3))
        d["First"] = len(table)
        raw = table + bytes(body)
    elif roll == 7:
        table = table.replace(b" ", r.choice([b" x ", b" -1 ", b" 4294967296 ", b" 18446744073709551616 "]), 1)
        d["First"] = len(table)
        raw = table + bytes(body)
    elif roll == 8:
        del d[r.choice(["N", "First", "Type"])]
    packed = bytearray(zlib.compress(raw, r.choice([0, 6, 9])))
    if roll == 9:
        packed = packed[: r.randrange(len(packed))]
    elif roll == 10:
        at = r.randrange(len(packed))
        packed[at] ^= 1 << r.randrange(8)
    elif roll == 11:
        at = len(packed) // 2
        packed[at:at + 40] = r.randbytes(40)
    elif roll == 12:
        packed = b""
    elif roll == 13:
        packed += r.randbytes(20)
    return p.put(num, stream(d, bytes(packed)))


def pack(r, objects, in_streams, per, broken=0, sparse=False, update=0, plain_gens=()):
    """Un archivo con los objetos de `in_streams` en object streams de `per` y los demás sueltos."""
    p = Pdf(r)
    table = {0: (0, 0, 65535)}
    gens = dict(plain_gens)
    members = [n for n in in_streams if n in objects and not isinstance(objects[n], tuple) and n not in gens]
    if r.random() < 0.3:
        r.shuffle(members)
    inside = set(members)
    for n in sorted(objects):
        if n not in inside:
            v = objects[n]
            gen = gens.get(n, 0)
            table[n] = (1, p.put(n, stream(*v) if isinstance(v, tuple) else v, gen), gen)
    num = max(objects) + 1
    if sparse:
        num = r.choice([40000, 9000000])
    groups = []
    at = 0
    while at < len(members):
        size = per if isinstance(per, int) else r.randint(*per)
        groups.append(members[at:at + size])
        at += size
    bad = {len(groups) // 2} if broken else set()
    bad |= {r.randrange(len(groups)) for _ in range(max(0, broken - 1))}
    numbers = []
    for i, group in enumerate(groups):
        items = [(n, objects[n]) for n in group]
        if i in bad:
            table[num] = (1, damage_stream(r, num, items, p), 0)
        else:
            table[num] = (1, p.objstm(num, items, level=r.choice([0, 6])), 0)
        for k, n in enumerate(group):
            table[n] = (2, num, k)
        numbers.append(num)
        num += 1
    p.xref_stream(num, table, {"Root": ref(1)})
    num += 1
    # Actualizaciones: nodos redefinidos sueltos, en otro object stream, borrados o movidos.
    for _ in range(update):
        fresh = {}
        chosen = r.sample(members, min(len(members), r.choice([1, 2, 5])))
        moved = []
        for n in chosen:
            roll = r.random()
            body = objects[n] if r.random() < 0.6 else r.choice([b"null", b"<</Type/Page>>", objects[n].replace(b"/Count ", b"/Count 1")])
            if roll < 0.35:
                fresh[n] = (1, p.put(n, body), 0)
            elif roll < 0.45:
                fresh[n] = (0, 0, 1)
            else:
                moved.append((n, body))
        if moved:
            fresh[num] = (1, p.objstm(num, moved), 0)
            for k, (n, _) in enumerate(moved):
                fresh[n] = (2, num, k)
            num += 1
        p.xref_stream(num, fresh, {"Root": ref(1)})
        num += 1
    return p.bytes()


def chain_file(r, total, per, odd, broken=0, sparse=False, update=0, leaves=None):
    objects, node, leaf, plain = chain_objects(r, total, odd)
    in_streams = list(node)
    if leaves if leaves is not None else r.random() < 0.3:
        in_streams += leaf
    return pack(r, objects, in_streams, per, broken, sparse, update, plain)


# Cifrado estándar de 128 bits (V 2, R 3) con la contraseña de usuario vacía.
def encrypt(r, data):
    ident = r.randbytes(16)
    owner = r.randbytes(32)
    md5 = lambda b: hashlib.md5(b).digest()
    key = md5(CRYPT.PAD + owner + struct.pack("<I", 0xFFFFFFFC) + ident)
    for _ in range(50):
        key = md5(key)
    user = CRYPT.rc4(key, md5(CRYPT.PAD + ident))
    for i in range(1, 20):
        user = CRYPT.rc4(bytes(b ^ i for b in key), user)
    user += bytes(16)

    # Se cifra cada flujo en su sitio (RC4 no cambia la longitud), menos las xref.
    out = bytearray(data)
    pattern = re.compile(rb"(\d+) (\d+) obj\n(<<(?:(?!endobj).)*?>>)\nstream\n", re.S)
    for m in pattern.finditer(data):
        head = m[3]
        length = re.search(rb"/Length (\d+)", head)
        if b"/Type /XRef" in head or not length:
            continue
        object_key = md5(key + int(m[1]).to_bytes(3, "little") + int(m[2]).to_bytes(2, "little"))
        at, n = m.end(), int(length[1])
        out[at:at + n] = CRYPT.rc4(object_key, data[at:at + n])
    enc = b"<</Filter/Standard/V 2/R 3/Length 128/P -4/O<%s>/U<%s>>>" % (owner.hex().encode(), user.hex().encode())
    extra = b"/Encrypt %s /ID[<%s><%s>] /Type /XRef" % (enc, ident.hex().encode(), ident.hex().encode())
    return bytes(out).replace(b"/Type /XRef", extra)


def generate(r, scale, add):
    """`add(etiqueta, datos)` por cada archivo inventado."""
    forms = ["objstm", "incremental-objstm", "hybrid", "stream", "classic", "incremental"]
    # Árboles corrientes y con defectos, chicos.
    for i in range(int(160 * scale)):
        pages = r.choice([0, 1, 2, 3, 7, 20, 60, 200])
        fan = r.choice([1, 2, 3, 8, 50])
        form = forms[i % len(forms)]
        objects = DOC.tree(r, pages, fan, r.choice([0.05, 0.3, 0.8]), r.choice([0, 0, 1, 1, 2, 5]))
        add("arbol-%d-%s" % (i, form), DOC.write(objects, {"Root": ref(1)}, r, form))
    # Menos de 4096 páginas en más de 128 object streams: el recorrido en serie se rinde a mitad.
    for i in range(int(24 * scale)):
        pages = r.choice([100, 127, 128, 129, 130, 300, 700])
        objects = DOC.tree(r, pages, r.choice([1, 4, 30, 1000]), r.choice([0.02, 0.3]), r.choice([0, 0, 1, 3]))
        streamed = [n for n, v in objects.items() if not isinstance(v, tuple) and (n >= 1000 or n == 2)]
        add("muchos-%d" % i, pack(r, objects, streamed, r.choice([1, 1, 1, 2, (1, 3)]), broken=(i % 4 == 3) * r.choice([1, 2]),
                                  update=r.choice([0, 0, 1])))
    # El umbral de 128 object streams, justo por debajo y por encima.
    for streams in (126, 127, 128, 129, 130):
        objects = DOC.tree(r, streams - 1, 1000000, 0.1, 0)
        streamed = [n for n, v in objects.items() if not isinstance(v, tuple) and (n >= 1000 or n == 2)]
        add("umbral-stm-%d" % streams, pack(r, objects, streamed, 1))
    # Más de 4096 páginas, sin forma de cadena: índice de páginas, o ninguno.
    for i in range(int(14 * scale)):
        pages = [4095, 4096, 4097, 4500, 6000][i % 5]
        fan = r.choice([2, 10, 50, 5000])
        objects = DOC.tree(r, pages, fan, r.choice([0.02, 0.2]), [0, 0, 1, 2, 4, 0, 1][i % 7])
        if i % 5 == 4:
            add("grande-%d-classic" % i, DOC.write(objects, {"Root": ref(1)}, r, "classic"))
            continue
        streamed = [n for n, v in objects.items() if not isinstance(v, tuple) and (n >= 1000 or n == 2)]
        add("grande-%d" % i, pack(r, objects, streamed, r.choice([1, 7, 100, (1, 300)]), broken=(i % 6 == 5) * 1,
                                  sparse=i % 7 == 6, update=r.choice([0, 0, 1])))
    # Cadenas limpias y con rarezas, a los dos lados del umbral de páginas.
    for i in range(int(36 * scale)):
        total = r.choice([4097, 4097, 4200, 5000, 8000 if i % 3 == 0 else 4300])
        odd = [0, 0, 1, 1, 1, 2, 3][i % 7]
        per = r.choice([3, 50, 200, (1, 400), 5000, 1 if i % 9 == 0 else 100])
        add("cadena-%d-%d-%d" % (i, total, odd), chain_file(r, total, per, odd, broken=(i % 8 == 7) * 1,
                                                             update=(i % 11 == 10) * 1, sparse=i % 13 == 12))
    # Cadenas cortas en muchos object streams (o en pocos: recorrido en serie).
    for i in range(int(260 * scale)):
        total = r.choice([1, 2, 3, 20, 129, 130, 150, 200, 300])
        odd = [0, 1, 1, 1, 1, 2, 3][i % 7] if total > 1 else r.choice([0, 1])
        per = 1 if total >= 129 and i % 3 else r.choice([1, 2, 50])
        add("corta-%d-%d-%d" % (i, total, odd), chain_file(r, total, per, odd, broken=(i % 10 == 9) * 1,
                                                            update=(i % 12 == 11) * r.choice([1, 2])))
    # El desborde de `Reader::read_digits` en Rust: la cadena lee `2^64 + N` como `N` y el recorrido da error.
    for part in (0, 1):
        objects, node, leaf, _ = chain_objects(r, 130, 0)
        old = b"%d 0 R" % leaf[129]
        assert objects[node[129]].count(old) == 1
        new = b"%d 0 R" % (2**64 + leaf[129]) if part == 0 else b"%d %d R" % (leaf[129], 2**64)
        objects[node[129]] = objects[node[129]].replace(old, new)
        add("desborde-%d" % part, pack(r, objects, node, 1))
    # Cadenas más largas que un trozo de validación (2^16 profundidades).
    for i, odd in enumerate([0, 1]):
        add("cadena-larga-%d" % i, chain_file(r, 70000, 200, odd, leaves=False))
    # Cifrados.
    for i in range(int(24 * scale)):
        if i % 3 == 0:
            objects = DOC.tree(r, r.choice([20, 200]), r.choice([2, 8]), 0.3, r.choice([0, 1]))
            data = DOC.write(objects, {"Root": ref(1)}, r, "objstm")
        else:
            total = r.choice([20, 150, 4200])
            data = chain_file(r, total, 1 if total == 150 else r.choice([3, 100]), r.choice([0, 0, 1]))
        add("cifrado-%d" % i, encrypt(r, data))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="+")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--keep", help="carpeta donde dejar los archivos que difieren")
    p.add_argument("--verbose", action="store_true")
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    with tempfile.TemporaryDirectory(prefix="pageindex-") as tmp:
        cases = []  # (etiqueta, ruta, borde, azar, semilla)

        def case(label, path, edge=4, rand=6):
            cases.append((label, path, edge, rand, r.randrange(1, 2**62)))

        def add(label, data):
            path = os.path.join(tmp, "%05d.pdf" % len(cases))
            with open(path, "wb") as f:
                f.write(data)
            case(label, path)

        real = []
        for item in a.pdf:
            real += sorted(glob.glob(os.path.join(item, "**", "*.pdf"), recursive=True)) if os.path.isdir(item) else [item]
        real = [f for f in real if "\t" not in f and "\n" not in f]
        for f in real:
            case(os.path.basename(f), f, 8, 8)
        case("no-existe", os.path.join(tmp, "no-existe.pdf"))
        add("vacio", b"")
        add("solo-cabecera", b"%PDF-1.7\n")
        first = len(cases)
        generate(r, a.scale, add)
        generated = [c[1] for c in cases[first:] if os.path.getsize(c[1]) < 400_000]
        for i, f in enumerate(r.sample(generated, min(len(generated), int(90 * a.scale)))):
            with open(f, "rb") as h:
                data = h.read()
            add("corte-%d-%s" % (i, os.path.basename(f)), DOC.cut(r, data))
            add("mutado-%d-%s" % (i, os.path.basename(f)), DOC.mutate(r, data))

        def line(i):
            label, path, edge, rand, seed = cases[i]
            return "%s\t%d\t%d\t%d\t-\n" % (path, edge, rand, seed)

        def run(binary, batch, threads):
            """La salida de cada caso; si el proceso muere, se anota el caso y se sigue con el siguiente."""
            env = dict(os.environ)
            env.pop("TESEO_THREADS", None)
            if threads:
                env["TESEO_THREADS"] = threads
            out, dead, at = {}, {}, 0
            while at < len(batch):
                listing = tempfile.NamedTemporaryFile("w", dir=tmp, delete=False, suffix=".casos")
                listing.write("".join(line(i) for i in batch[at:]))
                listing.close()
                try:
                    done = subprocess.run([binary, "pageindex", listing.name], capture_output=True, timeout=600, env=env)
                    code, text, err = done.returncode, done.stdout, done.stderr
                except subprocess.TimeoutExpired as e:
                    code, text, err = "colgado", e.stdout or b"", b""
                parts = re.split(rb"(?m)^# (\d+)\n", text)
                got = [(int(parts[j]), parts[j + 1]) for j in range(1, len(parts), 2)]
                for k, body in got:
                    out[batch[at + k]] = body
                if code == 0:
                    break
                last = got[-1][0] if got else 0
                dead[batch[at + last]] = (code, err[-600:])
                at += last + 1
            return out, dead

        order = list(range(len(cases)))
        r.shuffle(order)
        count = 48
        batches = [(order[i::count], ["1", "2", None][i % 3]) for i in range(count)]

        def compare(job):
            batch, threads = job
            t = time.time()
            right = run(a.rust, batch, None)
            t1 = time.time()
            left = run(a.blood, batch, threads)
            if a.verbose:
                print("tanda (hilos %s): rust %.1f s, blood %.1f s" % (threads or "todos", t1 - t, time.time() - t1), flush=True)
            return job, left, right

        differences, traps, stats = [], 0, {}
        rust_dead, mismatched, expected = {}, [], {}

        def tally(key, n=1):
            stats[key] = stats.get(key, 0) + n

        def judge(i, threads, left, ldead, right, rdead):
            nonlocal traps
            l, rr = left.get(i), right.get(i)
            if i in ldead and i not in rdead:
                traps += 1
                differences.append((i, "trampa (hilos %s) %s %s" % (threads, ldead[i][0], ldead[i][1].decode("utf-8", "replace"))))
            elif i in ldead:
                pass
            elif l != rr or l is None:
                x, y = (l or b"").split(b"\n"), (rr or b"").split(b"\n")
                k = next((k for k in range(min(len(x), len(y))) if x[k] != y[k]), min(len(x), len(y)))
                differences.append((i, "hilos %s, línea %d\n  blood %r\n  rust  %r" % (
                    threads, k, x[k][:300] if k < len(x) else None, y[k][:300] if k < len(y) else None)))

        with cf.ThreadPoolExecutor(a.jobs) as pool:
            for (batch, threads), (left, ldead), (right, rdead) in pool.map(compare, batches):
                rust_dead.update(rdead)
                for i in batch:
                    judge(i, threads, left, ldead, right, rdead)
                    body = right.get(i, b"")
                    expected[i] = body
                    walked, plain = {}, {}
                    for text in body.split(b"\n"):
                        if text.startswith(b"P "):
                            word = text.split()[-1].decode("utf-8", "replace") if not text.startswith(b"P E") else "error"
                            tally("P " + word)
                        elif text.startswith(b"open E"):
                            tally("open E")
                        elif text.startswith(b"index "):
                            tally("índices" if text != b"index none" else "sin índice")
                        elif text.startswith(b"chain ") and text != b"chain none":
                            tally("cadenas")
                        elif text.startswith(b"profile ") and text != b"profile none":
                            tally("perfiles")
                        elif text.startswith((b"p ", b"w ")):
                            number, _, rest = text[2:].partition(b" ")
                            (plain if text[:1] == b"p" else walked)[number] = rest
                            tally("páginas")
                            if rest.startswith(b"E "):
                                tally("errores de página")
                    odd = [n for n in walked if n in plain and walked[n] != plain[n]]
                    if odd:
                        n = min(odd, key=int)
                        mismatched.append((i, int(n), plain[n][:160], walked[n][:160]))

            # Los árboles que se indexan en paralelo, otra vez con 1, 2 y todos los hilos (dos veces).
            parallel = [i for i, body in expected.items() if re.search(rb"(?m)^P \d+ (chain|indexed)$", body)]
            parallel = [i for i in parallel if not os.path.isfile(cases[i][1]) or os.path.getsize(cases[i][1]) < 3_000_000]
            r.shuffle(parallel)
            parallel = parallel[: int(80 * a.scale)]
            again = [(parallel[k::4], threads) for threads in ("1", "2", None, None) for k in range(4)]

            def repeat(job):
                return job, run(a.blood, job[0], job[1])

            repeated = 0
            for (batch, threads), (left, ldead) in pool.map(repeat, again):
                for i in batch:
                    repeated += 1
                    judge(i, threads, left, ldead, expected, rust_dead)

        def saved(i):
            path = cases[i][1]
            if a.keep and os.path.isfile(path):
                os.makedirs(a.keep, exist_ok=True)
                target = os.path.join(a.keep, "%d.pdf" % i)
                with open(path, "rb") as f, open(target, "wb") as g:
                    g.write(f.read())
                return target
            return path

        for i, what in differences[:12]:
            print("DIFIERE", cases[i][0], saved(i), what)
        for i, (code, err) in list(rust_dead.items())[:6]:
            print("PÁNICO de Rust", cases[i][0], saved(i), code, err.decode("utf-8", "replace")[-300:])
        for i, n, one, other in mismatched[:6]:
            print("En Rust índice y recorrido difieren:", cases[i][0], saved(i), "página", n, "\n  índice   ", one, "\n  recorrido", other)
        print(", ".join("%s %d" % item for item in sorted(stats.items())))
        print("pageindex: %d casos (%d PDF dados), %d repeticiones con 1, 2 y todos los hilos, %d pánicos de Rust, "
              "%d con índice y recorrido distintos en Rust, %d trampas, %d diferencias, %.0f s" % (
                  len(cases), len(real), repeated, len(rust_dead), len(mismatched), traps, len(differences), time.time() - t0))
        raise SystemExit(1 if differences else 0)


main()
