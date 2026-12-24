"""Compara la lectura de archivos dañados: índice reconstruido, flujos rotos, cuentas de páginas y atributos inservibles.

uso: python3 -I lectura.py BLOOD RUST [--anterior BIN] [--seed 1] [--jobs 2] [--scale 1] [--stall 20] [--keep CARPETA]

BLOOD y RUST son `comparar` y `referencia`; se usa su modo `document`, que vuelca el trailer, cada objeto con sus flujos
y cada página, y el texto de cada error. Cada familia de casos apunta a un camino de la lectura. Con `--anterior` (un
`comparar` de antes de portarlo) se cuenta en cuántos casos de cada familia ese daba otra cosa que Rust: son los que
pasan de verdad por lo nuevo.
"""
import argparse, concurrent.futures as cf, importlib.util, os, random, re, tempfile, time, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("documento", os.path.join(HERE, "document.py"))
doc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(doc)

SQUARE = b"0 0 100 100 re f"
CATALOG = b"<< /Type /Catalog /Pages 2 0 R >>"
PAGES = b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"
PAGE = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 4 0 R >>"
QUERIES = "0:14:1 1.1 4.1 4.7 5.65535 40.0 41.0 4294967295.0"


def stream(head, raw, end=b"endstream"):
    return b"<< " + head + b" >>\nstream\n" + raw + b"\n" + end


def body(raw=SQUARE, extra=b""):
    return stream(b"/Length %d %s" % (len(raw), extra), raw)


def objects(r, more=()):
    return [(1, CATALOG), (2, PAGES), (3, PAGE), (4, body())] + list(more)


def write(objs, free=65535, shift=0, first=0, xref=True, trailer=None, startxref=None, eof=True, gens=None,
          eol=b"\n"):
    """Archivo con tabla clásica. `gens`: número → generación escrita en la cabecera."""
    out = bytearray(b"%PDF-1.7\n")
    at = {}
    for num, value in objs:
        at[num] = len(out)
        out += b"%d %d obj" % (num, (gens or {}).get(num, 0)) + eol + value + eol + b"endobj" + eol
    start = len(out)
    top = max(at) + 1
    if xref:
        out += b"xref\n%d %d\n%010d %05d f \n" % (first, top, 0, free)
        for n in range(1, top):
            out += b"%010d %05d n \n" % (at[n] + shift, 0) if n in at else b"0000000000 00000 f \n"
    if trailer is not False:
        out += b"trailer\n" + (trailer or b"<< /Size %d /Root 1 0 R >>" % top) + b"\n"
    if eof:
        out += b"startxref\n%d\n%%%%EOF\n" % (start if startxref is None else startxref)
    return bytes(out)


# Índice.
def index_cases(r, add):
    attached = b"5 0 obj\n<< >>\nstream\nabc\nendstream\nendobj\n4 0 obj\n<< /Length 20 >>\nstream\n0 g 0 0 1 1 re f\nendstream\nendobj\n"
    extra = [(5, b"(texto con 4 0 obj dentro) "), (6, b"[1 0 R null 2.5 /a%20 <ab>]"), (7, body(b"9 0 obj\n<<>>\nendobj", b"/N 1")),
             (8, body(attached)), (9, b"% 4 0 obj en un comentario\n<< /K 1 >>")]
    for i in range(r[1]):
        g = r[0]
        objs = objects(g, g.sample(extra, g.randrange(len(extra) + 1)))
        if g.random() < .5:
            num = g.choice(objs)[0]
            objs.append((num, g.choice([b"<< /Nuevo true >>", dict(objs)[num], b"null", b"(otro)"])))
        kind = i % 10
        kw = {}
        if kind == 0:
            kw = dict(xref=False, trailer=False, eof=False)
        elif kind == 1:
            kw = dict(startxref=g.choice([0, 1, 9, 10 ** 7, g.randrange(400)]))
        elif kind == 2:
            kw = dict(shift=g.choice([1, -1, 3, 17, 1000, -9]))
        elif kind == 3:
            kw = dict(free=g.choice([65536, 4294967295, 99999]))
        elif kind == 4:
            kw = dict(first=g.choice([1, 2]))
        elif kind == 5:
            kw = dict(trailer=g.choice([b"<< /Size 9 >>", b"<< /Root 40 0 R >>", b"<< /Root 3 0 R >>", b"<<", b"[1]", b"<< /Root 1 0 R /Prev 5 >>"]))
        elif kind == 6:
            kw = dict(gens={g.choice([1, 4, 5]): g.choice([1, 7, 65535])}, eof=g.random() < .5)
        elif kind == 7:
            kw = dict(eof=False, eol=g.choice([b" ", b"\r", b"\r\n", b"\t"]))
        elif kind == 8:
            kw = dict(xref=False, trailer=False)
            objs = [o for o in objs if o[0] != 1] + [(1, b"<< /Type /Catalog /Pages 2 0 R /V %d >>" % i)]
        data = write(objs, **kw)
        if kind == 9:
            data = data[: g.randrange(20, len(data))]
        add("indice-%d" % kind, data)


def packed_cases(r, add):
    """Object streams en archivos sin índice que valga."""
    g = r[0]
    for i in range(r[1]):
        members = [(1, CATALOG), (2, PAGES), (3, PAGE)] + [(n, b"<< /K %d >>" % n) for n in g.sample(range(5, 14), g.randrange(5))]
        head, data = [], bytearray()
        for n, value in members:
            head.append(b"%d %d" % (n, len(data)))
            data += value + b"\n"
        table = b" ".join(head) + b"\n"
        raw = zlib.compress(table + bytes(data))
        extra = b"/Type /ObjStm /N %d /First %d /Filter /FlateDecode /Length %d" % (
            len(members) + g.choice([0, 0, 0, 3, -1]), len(table) + g.choice([0, 0, 0, 1, -1, 100]), len(raw))
        if g.random() < .2:
            raw = raw[: g.randrange(2, len(raw))]
        objs = [(4, body()), (10, stream(extra, raw))]
        if g.random() < .5:
            objs.append((g.choice([1, 2, 3, 6]), g.choice([b"<< /Viejo 1 >>", CATALOG, PAGE])))
            g.shuffle(objs)
        add("empaquetado", write(objs, xref=False, trailer=g.choice([False, b"<< /Root 1 0 R >>"]), eof=g.random() < .5))


# Flujos.
def stream_cases(r, add):
    g = r[0]
    for i in range(r[1]):
        kind = i % 6
        plain = bytes(g.choice(b"0123456789 re f\nqQ") for _ in range(g.choice([30, 300, 5000, 70000])))
        objs = objects(g)
        if kind == 0:  # sin `endstream` o con un `/Length` que no cuadra
            value = stream(b"/Length %s" % g.choice([b"0", b"5", b"100000", b"-1", b"40 0 R", b"(x)", b"11 0 R", b"%d" % len(plain)]),
                           plain, g.choice([b"", b"endstream", b"endstrea", b"xendstream", b"endstreamx", b"\rendstream"]))
            for n in range(5, 5 + g.randrange(4)):
                objs.append((n, stream(b"/Nada %d" % n, plain[: g.randrange(len(plain))], g.choice([b"", b"endstream"]))))
            objs.append((12, value))
            objs.append((11, b"%d" % g.choice([0, len(plain), 3])))
        elif kind in (1, 2, 3):  # Flate dañado
            raw = bytearray(zlib.compress(plain, g.choice([0, 1, 6])))
            damage = g.randrange(6)
            if damage == 0:
                del raw[g.randrange(1, len(raw)):]
            elif damage == 1:
                raw[g.randrange(2, len(raw))] ^= 1 << g.randrange(8)
            elif damage == 2:
                raw[-1] ^= 1
            elif damage == 3:
                at = g.randrange(2, len(raw))
                raw[at:at] = bytes(g.getrandbits(8) for _ in range(g.randrange(1, 40)))
            elif damage == 4:
                raw[g.randrange(2)] ^= 0xFF
            else:
                del raw[-g.randrange(1, 6):]
            head = b"/Filter /FlateDecode /Length %d" % len(raw)
            if kind == 2:
                head += b" /DecodeParms << /Predictor %d /Columns %d >>" % (g.choice([2, 10, 12, 15]), g.choice([1, 3, 7, 64]))
            if kind == 3:
                raw = bytearray(bytes(raw).hex().encode() + b">")
                head = b"/Filter [/ASCIIHexDecode /FlateDecode] /Length %d" % len(raw)
            objs.append((12, stream(head, bytes(raw))))
        else:  # ASCII dañado
            import base64
            if kind == 4:
                raw, name = bytearray(plain[:600].hex().encode() + b">"), b"ASCIIHexDecode"
            else:
                raw, name = bytearray(base64.a85encode(plain[:600], foldspaces=False) + b"~>"), b"ASCII85Decode"
            for _ in range(g.randrange(1, 4)):
                at = g.randrange(len(raw))
                raw[at : at + 1] = bytes([g.choice(b"!uzvxyg{}~>\x00\x80 ")])
            objs.append((12, stream(b"/Filter /%s /Length %d" % (name, len(raw)), bytes(raw))))
        add("flujo-%d" % kind, write(objs, xref=g.random() < .7, eof=g.random() < .8))


# Páginas.
def page_cases(r, add):
    g = r[0]
    boxes = [b"[0 0 0 0]", b"[0 0 100 100]", b"[100 100 0 0]", b"[0 0 100]", b"(x)", b"null", b"40 0 R", b"7", b"[0 0 /a 1]",
             b"[0 0 1e9 1]", b"[5 5 5 50]"]
    counts = [None, None, None, b"-1", b"(2)", b"2.5", b"4294967296", b"99", b"0", b"40 0 R", b"null", b"14 0 R"]
    for i in range(r[1]):
        kind = i % 3
        nodes = {}
        next_num = [5]

        def leaf(parent):
            extra = b""
            for key in (b"MediaBox", b"CropBox"):
                if g.random() < .4:
                    extra += b" /%s %s" % (key, g.choice(boxes))
            if g.random() < .3:
                extra += b" /Rotate %s" % g.choice([b"90", b"45", b"(x)", b"null", b"-270", b"40 0 R", b"7 0 R", b"1.5"])
            if g.random() < .3:
                extra += b" /Resources %s" % g.choice([b"7", b"[1]", b"null", b"<<>>", b"40 0 R", b"(r)"])
            return b"<< /Type /Page /Parent %d 0 R%s /Contents 4 0 R >>" % (parent, extra)

        def node(num, depth):
            kids = []
            for _ in range(g.randrange(1, 4)):
                roll = g.random()
                if roll < .1 and nodes:
                    kids.append(b"%d 0 R" % g.choice(list(nodes) + [num]))
                elif roll < .18:
                    kids.append(leaf(num))
                elif roll < .22:
                    kids.append(g.choice([b"null", b"7", b"[]", b"40 0 R", b"[%s %s]" % (leaf(num), leaf(num))]))
                else:
                    n = next_num[0]
                    next_num[0] += 1
                    kids.append(b"%d 0 R" % n)
                    if depth < 3 and roll < .6:
                        node(n, depth + 1)
                    else:
                        nodes[n] = leaf(num)
            listed = b"[%s]" % b" ".join(kids)
            if g.random() < .1:
                n = next_num[0]
                next_num[0] += 1
                nodes[n] = listed
                listed = b"%d 0 R" % n
            count = g.choice(counts) if kind else None
            attrs = b" /MediaBox %s" % g.choice(boxes) if g.random() < .5 else b""
            nodes[num] = b"<< /Type /Pages /Kids %s%s%s >>" % (listed, b"" if count is None else b" /Count " + count, attrs)

        node(2, 0)
        objs = [(1, CATALOG), (3, b"null"), (4, body())] + sorted(nodes.items())
        add("paginas-%d" % kind, write(objs, xref=kind != 2, eof=kind != 2))


def mutated(r, add, bases):
    g = r[0]
    for i in range(r[1]):
        kind, data = g.choice(bases)
        add("mutado", doc.mutate(g, data) if i % 2 else doc.cut(g, data))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("--anterior", help="`comparar` de antes del cambio, para contar los casos que pasan por lo nuevo")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--stall", type=float, default=20)
    p.add_argument("--keep", help="carpeta donde dejar los archivos que difieren")
    a = p.parse_args()
    t0 = time.time()
    g = random.Random(a.seed)
    with tempfile.TemporaryDirectory(prefix="lectura-") as tmp:
        cases = []

        def add(family, data):
            path = os.path.join(tmp, "%05d.pdf" % len(cases))
            with open(path, "wb") as f:
                f.write(data)
            cases.append((family, path, data))

        scale = lambda n: int(n * a.scale)
        index_cases((g, scale(600)), add)
        packed_cases((g, scale(250)), add)
        stream_cases((g, scale(600)), add)
        page_cases((g, scale(600)), add)
        mutated((g, scale(600)), add, [(f, d) for f, _, d in cases])
        lines = ["%s\t150\t2000000\t%s\n" % (path, QUERIES) for _, path, _ in cases]
        order = list(range(len(cases)))
        g.shuffle(order)
        batches = [order[i::16] for i in range(16)]

        def run(binary, batch):
            out, dead, at = {}, {}, 0
            while at < len(batch):
                with tempfile.NamedTemporaryFile("w", dir=tmp, delete=False, suffix=".casos") as listing:
                    listing.write("".join(lines[i] for i in batch[at:]))
                code, text, err = doc.watched([binary, "document", listing.name], listing.name, a.stall)
                parts = re.split(rb"(?m)^# (\d+)\n", text)
                got = [(int(parts[j]), parts[j + 1]) for j in range(1, len(parts), 2)]
                for k, value in got:
                    out[batch[at + k]] = value
                if code == 0:
                    break
                last = got[-1][0] if got else 0
                dead[batch[at + last]] = (code, err[-300:])
                out.pop(batch[at + last], None)
                at += last + 1
            return out, dead

        def compare(batch):
            rust = run(a.rust, batch)
            old = run(a.anterior, batch) if a.anterior else ({}, {})
            return batch, run(a.blood, batch), rust, old

        total, exercised, hung, bad = {}, {}, [], []
        errors = {}
        with cf.ThreadPoolExecutor(a.jobs) as pool:
            for batch, (left, ldead), (right, rdead), (old, odead) in pool.map(compare, batches):
                for i in batch:
                    family = cases[i][0]
                    total[family] = total.get(family, 0) + 1
                    if i in rdead:
                        # Rust no acaba: no hay con qué comparar, pero Blood tiene que acabar.
                        hung.append(i)
                        if i in ldead:
                            bad.append((i, "en Rust no acaba y Blood muere: %s %s" % ldead[i]))
                        continue
                    if i in ldead:
                        bad.append((i, "Blood muere: %s %s" % ldead[i]))
                        continue
                    want = right.get(i)
                    if a.anterior and old.get(i) != want:
                        exercised[family] = exercised.get(family, 0) + 1
                    for text in re.findall(rb"E ([^\n]*)", want or b""):
                        key = re.sub(rb"\d+", b"N", text)[:60]
                        errors[key] = errors.get(key, 0) + 1
                    if left.get(i) != want or want is None:
                        x, y = (left.get(i) or b"").split(b"\n"), (want or b"").split(b"\n")
                        k = next((k for k in range(min(len(x), len(y))) if x[k] != y[k]), min(len(x), len(y)))
                        bad.append((i, "línea %d\n  blood %r\n  rust  %r" % (k, x[k][:300] if k < len(x) else None, y[k][:300] if k < len(y) else None)))
        for i, what in sorted(bad)[:10]:
            family, path, data = cases[i]
            if a.keep:
                os.makedirs(a.keep, exist_ok=True)
                path = os.path.join(a.keep, "%d.pdf" % i)
                with open(path, "wb") as f:
                    f.write(data)
            print("DIFIERE", family, path, what)
        if bad:
            per = {}
            for i, _ in bad:
                per[cases[i][0]] = per.get(cases[i][0], 0) + 1
            print("diferencias por familia: " + ", ".join("%s %d/%d" % (f, n, total[f]) for f, n in sorted(per.items())))
        if a.anterior:
            print("casos en los que el anterior daba otra cosa: " +
                  ", ".join("%s %d/%d" % (f, exercised.get(f, 0), total[f]) for f in sorted(total)))
        print("lectura: %d casos (%s), %d textos de error distintos, %d sin acabar en Rust (Blood acaba), %d diferencias, %.0f s"
              % (len(cases), ", ".join("%d %s" % (n, f) for f, n in sorted(total.items())), len(errors), len(hung), len(bad),
                 time.time() - t0))
        raise SystemExit(1 if bad else 0)


main()
