"""Compara `comparar document` (Blood) con `referencia document` (Rust) byte a byte: cada objeto, sus flujos, el trailer
y cada página.

uso: python3 -I document.py BLOOD RUST CARPETA_DE_PDF... [--seed 1] [--jobs 2] [--scale 1]

Casos: los PDF de las carpetas, cortes y mutaciones de ellos, y archivos inventados (xref clásica, en flujo, híbrida y
con actualizaciones; object streams; cifrados; xref de más de 4 MiB; la caché de object streams que rebosa; árboles de
páginas con ciclos, cuentas falsas, hondos, degenerados, con herencia y de más de 4096 páginas).
"""
import argparse, concurrent.futures as cf, glob, os, random, re, subprocess, tempfile, time, types, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OBJ = re.compile(rb"(?<![0-9])([0-9]{1,10})[\x00\t\n\x0c\r ]+([0-9]{1,5})[\x00\t\n\x0c\r ]+obj")
SIZE = re.compile(rb"/Size[\x00\t\n\x0c\r ]+([0-9]{1,10})")


# Consultas.
def queries(data, cap, r):
    """Qué objetos pedir: todos hasta el mayor que se ve en el archivo (o una muestra), otras generaciones y unos que
    no existen."""
    seen, gens = 0, []
    for k, m in enumerate(OBJ.finditer(data)):
        num, gen = int(m[1]), int(m[2])
        if num < 10_000_000 and gen <= 65535:
            seen = max(seen, num)
            if gen and len(gens) < 30:
                gens.append("%d.%d" % (num, gen))
        if k > 300_000:
            break
    for m in SIZE.finditer(data):
        if int(m[1]) < 10_000_000:
            seen = max(seen, int(m[1]))
    top = seen + 2
    sampled = top + 1 > cap
    if sampled:
        step = top // cap + 1
        out = ["0:60:1", "%d:%d:%d" % (61 + r.randrange(step), top, step), "%d:%d:1" % (max(0, top - 40), top)]
    else:
        out = ["0:%d:1" % top]
    out += gens
    out += ["1.1", "2.65535", "%d.0" % (top + 1000), "4294967295.0"]
    return " ".join(out), sampled


# Archivos inventados.
def ser(v):
    if isinstance(v, bool):
        return b"true" if v else b"false"
    if v is None:
        return b"null"
    if isinstance(v, int):
        return b"%d" % v
    if isinstance(v, float):
        return repr(v).encode()
    if isinstance(v, str):
        return b"/" + v.encode()
    if isinstance(v, bytes):
        return v
    if isinstance(v, list):
        return b"[" + b" ".join(ser(x) for x in v) + b"]"
    if isinstance(v, dict):
        return b"<<" + b" ".join(b"/" + k.encode() + b" " + ser(x) for k, x in v.items()) + b">>"
    raise TypeError(v)


class Ref:
    pass


def ref(n, g=0):
    return b"%d %d R" % (n, g)


def stream(head, raw, length=True):
    head = dict(head)
    if length:
        head.setdefault("Length", len(raw))
    return ser(head) + b"\nstream\n" + raw + b"\nendstream"


class Pdf:
    """Un archivo con sus secciones: cada `section` añade objetos y su xref, enlazada con `/Prev`."""

    def __init__(self, r):
        self.r = r
        self.out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        self.prev = None
        self.size = 1

    def put(self, num, body, gen=0):
        at = len(self.out)
        self.out += b"%d %d obj\n" % (num, gen) + body + b"\nendobj\n"
        self.size = max(self.size, num + 1)
        return at

    def objstm(self, num, members, extra=None, level=6):
        """`members`: lista de (número, cuerpo). Devuelve el sitio del flujo."""
        head, body = [], bytearray()
        for n, b in members:
            head.append(b"%d %d" % (n, len(body)))
            body += b + b"\n"
            self.size = max(self.size, n + 1)
        table = b" ".join(head) + b"\n"
        d = {"Type": "ObjStm", "N": len(members), "First": len(table), "Filter": "FlateDecode"}
        d.update(extra or {})
        return self.put(num, stream(d, zlib.compress(table + bytes(body), level)))

    def classic(self, entries, trailer, split=False, tail=True, xref_stm=None):
        """`entries`: número → (sitio, generación) o `None` si está libre."""
        start = len(self.out)
        self.out += b"xref\n"
        nums = sorted(set(entries) | ({0} if self.prev is None else set()))
        groups = []
        for n in nums:
            if groups and groups[-1][-1] == n - 1 and not (split and self.r.random() < 0.1):
                groups[-1].append(n)
            else:
                groups.append([n])
        for g in groups:
            self.out += b"%d %d\n" % (g[0], len(g))
            for n in g:
                e = entries.get(n)
                if e is None:
                    self.out += b"0000000000 65535 f \n"
                else:
                    self.out += b"%010d %05d n \n" % e
        t = dict(trailer)
        t.setdefault("Size", self.size)
        if self.prev is not None:
            t["Prev"] = self.prev
        if xref_stm is not None:
            t["XRefStm"] = xref_stm
        self.out += b"trailer\n" + ser(t) + b"\n"
        if tail:
            self.out += b"startxref\n%d\n%%%%EOF\n" % start
            self.prev = start
        return start

    def xref_stream(self, num, entries, trailer, widths=(1, 4, 2), index=None, filtered=True, predictor=False,
                    level=6, tail=True):
        """`entries`: número → (tipo, campo, campo)."""
        start = len(self.out)
        entries = dict(entries)
        self.size = max(self.size, num + 1)
        entries[num] = (1, start, 0)
        nums = sorted(entries)
        if index is None:
            index = []
            for n in nums:
                if index and index[-1][0] + index[-1][1] == n:
                    index[-1][1] += 1
                else:
                    index.append([n, 1])
        rows = []
        for first, count in index:
            for n in range(first, first + count):
                e = entries.get(n, (0, 0, 0))
                rows.append(b"".join((v & ((1 << (8 * w)) - 1)).to_bytes(w, "big") for v, w in zip(e, widths)))
        data = b"".join(rows)
        d = {"Type": "XRef", "W": list(widths), "Size": self.size}
        d.update(trailer)
        flat = [x for pair in index for x in pair]
        if flat != [0, self.size]:
            d["Index"] = flat
        if predictor and rows and len(rows[0]) > 0:
            n = len(rows[0])
            prev = bytes(n)
            out = bytearray()
            for row in rows:
                out += b"\x02" + bytes((a - b) & 255 for a, b in zip(row, prev))
                prev = row
            data = bytes(out)
            d["DecodeParms"] = {"Predictor": 12, "Columns": n}
            filtered = True
        if filtered:
            data = zlib.compress(data, level)
            d["Filter"] = "FlateDecode"
        if self.prev is not None:
            d["Prev"] = self.prev
        self.out += b"%d 0 obj\n" % num + stream(d, data) + b"\nendobj\n"
        if tail:
            self.out += b"startxref\n%d\n%%%%EOF\n" % start
            self.prev = start
        return start

    def raw_tail(self, start):
        self.out += b"startxref\n%d\n%%%%EOF\n" % start

    def bytes(self):
        return bytes(self.out)


def write(objects, trailer, r, form):
    """`objects`: número → cuerpo (`bytes`) o (diccionario, datos) si es un flujo. `form` elige cómo se guarda."""
    p = Pdf(r)
    nums = sorted(objects)
    plain = [n for n in nums if not isinstance(objects[n], tuple)]
    packed = []
    if form in ("objstm", "incremental-objstm", "hybrid"):
        r.shuffle(plain)
        packed = plain[: max(1, len(plain) * 3 // 4)]
    offsets, inside = {}, {}
    for n in nums:
        if n in packed:
            continue
        v = objects[n]
        offsets[n] = p.put(n, stream(*v) if isinstance(v, tuple) else v)
    next_num = max(nums, default=0) + 1
    per = r.choice([1, 2, 5, 50, 200])
    for at in range(0, len(packed), per):
        group = packed[at:at + per]
        offsets[next_num] = p.objstm(next_num, [(n, objects[n]) for n in group], level=r.choice([0, 6]))
        for i, n in enumerate(group):
            inside[n] = (next_num, i)
        next_num += 1
    table = {n: (1, offsets[n], 0) for n in offsets}
    table.update({n: (2, s, i) for n, (s, i) in inside.items()})
    if form == "classic":
        p.classic({n: (offsets[n], 0) for n in offsets}, trailer, split=r.random() < 0.3)
    elif form == "hybrid":
        stm = p.xref_stream(next_num, {n: table[n] for n in inside}, {}, tail=False)
        p.classic({n: (offsets[n], 0) for n in offsets}, trailer, xref_stm=stm)
    elif form in ("stream", "objstm"):
        table[0] = (0, 0, 65535)
        widths = r.choice([(1, 4, 2), (1, 2, 1) if len(p.out) < 60000 else (1, 4, 2), (1, 8, 2), (1, 6, 6), (2, 4, 4), (0, 4, 1) if not inside else (1, 4, 2)])
        p.xref_stream(next_num, table, trailer, widths=widths, predictor=r.random() < 0.3, filtered=r.random() < 0.8)
    else:
        # Incremental: una sección con todo y otras que redefinen, borran y añaden.
        if form == "incremental":
            p.classic({n: (offsets[n], 0) for n in offsets}, trailer)
        else:
            table[0] = (0, 0, 65535)
            p.xref_stream(next_num, table, trailer)
            next_num += 1
        for _ in range(r.randint(1, 4)):
            classic, fresh = {}, {}
            for n in r.sample(nums, min(len(nums), r.randint(1, 4))):
                roll = r.random()
                if roll < 0.15:
                    classic[n] = None
                    fresh[n] = (0, 0, 1)
                else:
                    gen = r.choice([0, 0, 0, 1])
                    v = objects[n] if roll < 0.6 else (b"<</Changed %d>>" % r.randrange(9) if r.random() < 0.5 else objects[n])
                    at = p.put(n, stream(*v) if isinstance(v, tuple) else v, gen)
                    classic[n] = (at, gen)
                    fresh[n] = (1, at, gen)
            if form == "incremental" and r.random() < 0.8:
                p.classic(classic, trailer)
            else:
                p.xref_stream(next_num, fresh, trailer)
                next_num += 1
    return p.bytes()


# Árboles de páginas.
def rect(r):
    return r.choice([
        [0, 0, 612, 792], [0, 0, 612, 792], [10, 20, 300, 400], [300, 400, 10, 20], [0, 0, 0, 0], [0.5, -3, 100.25, 7], [-10, -10, 10, 10],
        b"[0 0 1]", b"null", b"(x)", b"[0 0 (a) 4]", b"[0 0 99999999999999999999 10]", [0, 0, 10, 10, 10], ref(900), ref(901), b"[0 0 902 0 R 10]",
        [1000, 1000, 2000, 2000],
    ])


def attributes(r, rich):
    d = {}
    if r.random() < rich:
        d["MediaBox"] = rect(r)
    if r.random() < rich / 2:
        d["CropBox"] = rect(r)
    if r.random() < rich / 2:
        d["Rotate"] = r.choice([0, 90, 180, 270, 450, -90, -450, 45, 3600000, b"null", b"(x)", 90.0, ref(903), 9223372036854775807])
    if r.random() < rich / 2:
        d["Resources"] = r.choice([{}, {"ProcSet": ["PDF"]}, {"Font": {"F1": ref(904)}}, b"null", b"7", ref(904), ref(905), ref(999999)])
    return d


def leaf(r, rich):
    d = {"Type": "Page"}
    d.update(attributes(r, rich))
    if r.random() < 0.3:
        d["UserUnit"] = r.choice([1, 2.5, 0, -1, b"null", b"(x)", ref(903), 1e300 if False else 72])
    if r.random() < 0.6:
        d["Contents"] = r.choice([ref(906), [ref(906), ref(907)], ref(908), [ref(906), ref(908)], [ref(900)], b"null", b"[]", b"5", [b"5"], ref(999999), ref(909),
                                  [ref(907), b"null"]])
    if r.random() < 0.3:
        d["Group"] = r.choice([{"S": "Transparency"}, {"S": "Transparency", "I": True, "K": True}, {"S": "Transparency", "I": False, "K": b"null"},
                               {"S": "Other"}, {}, b"null", b"3", ref(910), {"S": "Transparency", "I": 1}, {"S": ref(911), "K": ref(912)}])
    if r.random() < 0.2:
        d["Annots"] = r.choice([[], [ref(906)], ref(908), b"null", b"3"])
    return d


def helpers():
    """Los objetos a los que apuntan los atributos."""
    return {
        900: b"[0 0 500 600]", 901: b"null", 902: b"7", 903: b"180", 904: b"<</ProcSet[/PDF/Text]>>", 905: b"905 0 R",
        906: ({}, b"0 0 m 10 10 l S"), 907: ({"Filter": "FlateDecode"}, zlib.compress(b"q Q " * 50)), 908: b"[906 0 R 907 0 R]",
        909: b"[906 0 R 908 0 R]", 910: b"<</S/Transparency/I true>>", 911: b"/Transparency", 912: b"true",
    }


def tree(r, pages, fan, rich, defect, leaf_rich=None):
    """Un árbol de `pages` hojas. `defect` estropea la forma."""
    objects = helpers()
    next_num = [1000]

    def new():
        next_num[0] += 1
        return next_num[0]

    nodes = []
    # De abajo arriba: hojas y luego los nodos que las agrupan.
    level = []
    for _ in range(pages):
        n = new()
        d = leaf(r, rich if leaf_rich is None else leaf_rich)
        level.append((n, d, 1))
    if fan == 1:
        # Degenerado: cada nodo tiene una hoja y el siguiente nodo.
        below = None
        for n, d, _ in reversed(level):
            m = new()
            kids = [(n, d, 1)] + ([below] if below else [])
            node = {"Type": "Pages", "Kids": [ref(k[0]) for k in kids], "Count": sum(k[2] for k in kids)}
            node.update(attributes(r, rich / 10))
            for k in kids:
                k[1]["Parent"] = ref(m)
            nodes.extend(kids)
            below = (m, node, node["Count"])
        level = [below] if below else []
    else:
        while len(level) > fan:
            above = []
            at = 0
            while at < len(level):
                size = fan if r.random() < 0.7 else r.randint(1, fan * 2)
                group = level[at:at + size]
                at += size
                m = new()
                node = {"Type": "Pages", "Kids": [ref(k[0]) for k in group], "Count": sum(k[2] for k in group)}
                node.update(attributes(r, rich))
                for k in group:
                    k[1]["Parent"] = ref(m)
                nodes.extend(group)
                above.append((m, node, node["Count"]))
            level = above
    root = {"Type": "Pages", "Kids": [ref(k[0]) for k in level], "Count": sum(k[2] for k in level)}
    root.update(attributes(r, max(rich, 0.7)))
    nodes.extend(level)
    everything = nodes + [(2, root, root["Count"])]
    inner = [x for x in everything if "Kids" in x[1]]
    for _ in range(defect):
        n, d, count = r.choice(inner if r.random() < 0.7 else everything)
        roll = r.randrange(12)
        if "Kids" in d and not isinstance(d["Kids"], list) and roll in (0, 1, 4, 5):
            roll = 2
        if roll == 0 and "Kids" in d:
            d["Kids"] = d["Kids"] + [ref(2)]
        elif roll == 1 and "Kids" in d:
            d["Kids"] = d["Kids"] + [ref(n)]
        elif roll == 2:
            d["Count"] = r.choice([0, 1, count - 1, count + 1, count * 2, 4294967295, 4294967296, -1, b"null", b"(x)", 2.5, ref(902), ref(999999)])
        elif roll == 3:
            d.pop("Count", None)
        elif roll == 4 and "Kids" in d:
            d["Kids"] = r.choice([b"null", b"[]", b"3", [b"3"], [b"null"], d["Kids"] + [b"<</Type/Page>>"], ref(908), ref(999999), [ref(999999)] + d["Kids"]])
        elif roll == 5 and "Kids" in d and d["Kids"] and isinstance(d["Kids"], list):
            k = list(d["Kids"])
            k.insert(r.randrange(len(k) + 1), r.choice(k))
            d["Kids"] = k
        elif roll == 6 and "Kids" in d and isinstance(d["Kids"], list):
            d["Kids"] = d["Kids"][: r.randrange(len(d["Kids"]) + 1)]
        elif roll == 7:
            d.pop("MediaBox", None)
        elif roll == 8 and n != 2:
            objects[n] = r.choice([b"null", b"3", b"[]", b"(x)"])
        elif roll == 9 and n != 2:
            objects[n] = b"<</Type/Pages/Kids[2 0 R]/Count 1>>"
        elif roll == 10 and "Kids" in d:
            d["Kids"] = [ref(r.choice(everything)[0])] + (d["Kids"] if isinstance(d["Kids"], list) else [])
        else:
            d["Rotate"] = 90
    for n, d, _ in everything:
        objects.setdefault(n, ser(d))
    catalog = {"Type": "Catalog", "Pages": ref(2)}
    objects[1] = ser(catalog)
    roll = r.random()
    if defect and roll < 0.04:
        objects[1] = r.choice([b"<</Type/Catalog>>", b"3", b"<</Pages 3>>", b"<</Pages 902 0 R>>", b"<</Pages 1 0 R>>", b"<</Pages 999999 0 R>>"])
    return objects


def page_files(r, n, add):
    forms = ["classic", "objstm", "stream", "incremental", "hybrid", "incremental-objstm"]
    for i in range(n):
        pages = r.choice([0, 1, 2, 3, 7, 20, 60, 200])
        fan = r.choice([1, 2, 2, 3, 8, 50])
        form = r.choice(forms)
        objects = tree(r, pages, fan, r.choice([0.05, 0.3, 0.8]), r.choice([0, 0, 1, 1, 2, 5]))
        add("arbol-%d-%s" % (i, form), write(objects, {"Root": ref(1)}, r, form))


def big_trees(r, scale, add):
    """Más de 4096 páginas y muchos object streams: es donde Rust usa el índice y la tabla por tramos."""
    for i in range(int(5 * scale)):
        pages = r.choice([4097, 4500, 6000])
        fan = r.choice([2, 10, 50, 5000]) if i != 1 else 1
        form = "objstm" if i % 3 else r.choice(["classic", "stream"])
        objects = tree(r, pages, fan, r.choice([0.02, 0.2]), [0, 0, 1, 2, 4][i % 5])
        add("grande-%d-%s-%d-%d" % (i, form, pages, fan), write(objects, {"Root": ref(1)}, r, form))
    # Menos de 4096 páginas en más de 128 object streams de un objeto.
    for i in range(int(3 * scale)):
        objects = tree(r, 600, r.choice([4, 30]), 0.2, i % 3)
        p = Pdf(r)
        table = {0: (0, 0, 65535)}
        num = 100000
        for n, v in objects.items():
            if isinstance(v, tuple):
                table[n] = (1, p.put(n, stream(*v)), 0)
            else:
                table[num] = (1, p.objstm(num, [(n, v)]), 0)
                table[n] = (2, num, 0)
                num += 1
        p.xref_stream(num, table, {"Root": ref(1)})
        add("muchos-stm-%d" % i, p.bytes())


def xref_files(r, n, add):
    forms = ["classic", "objstm", "stream", "incremental", "hybrid", "incremental-objstm"]
    values = [
        b"<</A 1/B[2.5 (s) <4142> /N#20 true false null]>>", b"3", b"-7.25", b"(cadena)", b"[1 0 R 2 0 R 99 0 R]", b"null", b"<</Self 3 0 R>>",
        b"5 0 R", b"6 0 R", b"<<>>", b"[[[[[[1]]]]]]", b"1" * 40, b"<</K<</K<</K 1>>>>>>",
    ]
    for i in range(n):
        objects = {1: b"<</Type/Catalog/Pages 2 0 R>>", 2: b"<</Type/Pages/Kids[3 0 R]/Count 1/MediaBox[0 0 10 10]>>", 3: b"<</Type/Page/Contents 4 0 R>>"}
        data = r.randbytes(r.choice([0, 1, 10, 100, 3000])) if r.random() < 0.5 else b"q 1 0 0 1 0 0 cm Q\n" * r.randrange(200)
        objects[4] = ({"Filter": "FlateDecode"}, zlib.compress(data)) if r.random() < 0.6 else ({}, data)
        for n in range(5, r.randint(6, 40)):
            roll = r.random()
            if roll < 0.55:
                objects[n] = r.choice(values)
            elif roll < 0.65:
                objects[n] = b"%d 0 R" % r.randrange(1, 45)
            elif roll < 0.75:
                raw = r.randbytes(r.randrange(50))
                objects[n] = stream({"Length": r.choice([len(raw), ref(r.randrange(1, 45)), len(raw) + 3, -1, b"(x)", b"null", 0])}, raw)
            else:
                head = r.choice([
                    {"Filter": "ASCIIHexDecode"}, {"Filter": ["ASCII85Decode", "FlateDecode"]}, {"Filter": "Nada"}, {"Filter": b"3"}, {"Filter": ref(r.randrange(1, 45))},
                    {"Filter": "FlateDecode", "DecodeParms": {"Predictor": 12, "Columns": 4}}, {"Filter": "FlateDecode", "DecodeParms": ref(r.randrange(1, 45))},
                    {"Filter": "LZWDecode"}, {"Filter": "RunLengthDecode"}, {"Filter": [ref(r.randrange(1, 45)), "FlateDecode"]}, {"Filter": "DCTDecode"},
                    {"Filter": "JBIG2Decode"}, {"Filter": "JBIG2Decode", "DecodeParms": {"JBIG2Globals": ref(r.randrange(1, 45))}},
                    {"Filter": ["FlateDecode", "JBIG2Decode"], "DecodeParms": [None, {"JBIG2Globals": ref(r.randrange(1, 45))}]},
                    {"Filter": "Crypt"}, {"Filter": "JPXDecode"}, {"Filter": "CCITTFaxDecode", "DecodeParms": {"Columns": 8}},
                ])
                body = r.choice([zlib.compress(r.randbytes(r.randrange(80))), b"414243>", b"<~9jqo^~>", r.randbytes(r.randrange(60))])
                objects[n] = (head, body)
        form = forms[i % len(forms)]
        trailer = {"Root": ref(1)}
        if r.random() < 0.3:
            trailer["Info"] = ref(5)
        add("xref-%d-%s" % (i, form), write(objects, trailer, r, form))


def crafted(r, scale, add):
    """Casos a mano: cadenas de `/Length`, object streams rotos, xref en flujo enorme y la caché que rebosa."""
    base = {1: b"<</Type/Catalog/Pages 2 0 R>>", 2: b"<</Type/Pages/Kids[3 0 R]/Count 1/MediaBox[0 0 10 10]>>", 3: b"<</Type/Page>>"}
    for depth in (1, 2, 30, 99, 100, 101, 127, 128, 129, 130, 200, 500):
        o = dict(base)
        for i in range(depth):
            o[10 + i] = stream({"Length": ref(11 + i)}, b"1", length=False)
        o[10 + depth] = b"1"
        add("cadena-longitud-%d" % depth, write(o, {"Root": ref(1)}, r, "classic"))
        o = dict(base)
        for i in range(depth):
            o[10 + i] = b"%d 0 R" % (11 + i)
        o[10 + depth] = b"(fin)"
        add("cadena-ref-%d" % depth, write(o, {"Root": ref(1)}, r, r.choice(["classic", "stream"])))
    # Listas de `/Contents` largas, que se miran aparte: enteras, rotas y con una referencia en bucle en medio.
    for i, extra in enumerate([None, b"7", ref(30), ref(31), b"40 0 R", ref(999999)]):
        o = dict(base)
        items = [ref(10 + r.randrange(3)) for _ in range(r.choice([511, 512, 513, 3000]))]
        if extra is not None:
            items.insert(r.randrange(len(items)), extra)
        o[3] = b"<</Type/Page/Contents " + (ref(5) if i % 2 else ser(items)) + b">>"
        o[5] = ser(items)
        for k in range(3):
            o[10 + k] = ({}, b"q Q")
        o[30] = b"30 0 R"
        o[31] = b"<<"
        add("contenidos-%d" % i, write(o, {"Root": ref(1)}, r, "classic"))
    # Object streams con la cabecera rota y entradas que apuntan mal.
    for i in range(int(150 * scale)):
        p = Pdf(r)
        table = {0: (0, 0, 65535)}
        for n, v in base.items():
            table[n] = (1, p.put(n, v), 0)
        members = [(10 + k, r.choice([b"<</A %d>>" % k, b"%d" % k, b"(x)", b"10 0 R", b"<<", b")", b"", b"<</A 1>>\nstream\nx\nendstream"])) for k in range(r.randrange(0, 6))]
        head, body = [], bytearray()
        for n, v in members:
            off = len(body) + (r.choice([1, -1, 1000, -1000]) if r.random() < 0.2 else 0)
            head.append(b"%d %d" % (n if r.random() < 0.85 else r.choice([0, 3, 99, -1, 4294967296]), off))
            body += v + b"\n"
        text = b" ".join(head) + b"\n"
        d = {"Type": "ObjStm", "N": len(members), "First": len(text), "Filter": "FlateDecode"}
        for key in ("Type", "N", "First", "Filter"):
            if r.random() < 0.12:
                d[key] = r.choice([0, -1, 1, 100, 100000000, 1000000000000, b"null", b"(x)", "Otro", ref(3), ref(20), None])
        packed = zlib.compress(text + bytes(body))
        if r.random() < 0.1:
            packed = packed[: r.randrange(len(packed))]
        table[20] = (1, p.put(20, stream(d, packed)), 0)
        for k, (n, _) in enumerate(members):
            table[n] = (2, 20 if r.random() < 0.9 else r.choice([3, 10, 99, n, 0]), k if r.random() < 0.85 else r.choice([0, 1, 5, 100, 65535, 4294967295]))
        p.xref_stream(21, table, {"Root": ref(1)}, widths=(1, 4, 4))
        add("objstm-%d" % i, p.bytes())
    # Object streams que se necesitan unos a otros.
    for i in range(int(20 * scale)):
        p = Pdf(r)
        table = {0: (0, 0, 65535)}
        for n, v in base.items():
            table[n] = (1, p.put(n, v), 0)
        for k in range(3):
            num = 20 + k
            table[num] = (1, p.objstm(num, [(30 + k, b"%d" % k), (40 + k, b"<<>>")], extra={r.choice(["Length", "N", "First", "Extra"]): ref(30 + (k + 1) % 3)}), 0)
            table[30 + k] = (2, num, 0)
            table[40 + k] = (2, r.choice([num, 20 + (k + 1) % 3]), 1)
        p.xref_stream(50, table, {"Root": ref(1)})
        add("objstm-ciclo-%d" % i, p.bytes())
    # Xref en flujo de más de 4 MiB comprimida: se infla por trozos.
    for i in range(max(4, int(4 * scale))):
        p = Pdf(r)
        table = {0: (0, 0, 65535)}
        for n, v in base.items():
            table[n] = (1, p.put(n, v), 0)
        table[4] = (1, p.objstm(4, [(5, b"(dentro)"), (6, b"6")]), 0)
        table[5] = (2, 4, 0)
        table[6] = (2, 4, 1)
        widths = [(1, 6, 4), (1, 4, 6), (2, 6, 3)][i % 3]
        count = 400000
        filler = [table[3], (0, 0, 0), (1, 999999999, 0), (2, 4, 0), (2, 7, 3), (3, 1, 1), (1, 0, 65535), (2, 70000, 0)]
        for n in range(7, count):
            table[n] = filler[r.randrange(len(filler))] if r.random() < 0.3 else (2, r.randrange(1, 90000), r.randrange(0, 200))
        start = p.xref_stream(count, table, {"Root": ref(1)}, widths=widths, level=0, tail=False)
        data = bytearray(p.bytes())
        # El flujo acaba justo antes de su cola; los cuatro bytes de antes son el Adler-32.
        adler = len(data) - len(b"\nendstream\nendobj\n") - 4
        if i % 4 == 1:
            # Rota a la mitad: el mismo error en los dos.
            at = start + r.randrange(200, len(data) - start - 200)
            data[at:at + 4] = r.randbytes(4)
        elif i % 4 == 2:
            data[adler + r.randrange(4)] ^= 1
        elif i % 4 == 3:
            # Entradas rotas en el último trozo y el Adler-32 además: ¿cuál se cuenta primero?
            # Doses seguidos: una entrada comprimida con un campo de más de 32 bits, caiga donde caiga.
            at = adler - r.randrange(50, 300)
            data[at:at + 40] = b"\x02" * 40
            data[adler] ^= 1
        data += b"startxref\n%d\n%%%%EOF\n" % start
        add("xref-enorme-%d" % i, bytes(data))
    # Más de 256 MiB de object streams descodificados: la caché tiene que soltar.
    for i in range(1):
        p = Pdf(r)
        table = {0: (0, 0, 65535)}
        for n, v in base.items():
            table[n] = (1, p.put(n, v), 0)
        streams = 40
        for k in range(streams):
            num = 100 + k
            big = b" " * (8 * 1024 * 1024)
            table[num] = (1, p.objstm(num, [(200 + 2 * k, b"<</K %d>>" % k + big), (201 + 2 * k, b"(%d)" % k)]), 0)
            table[200 + 2 * k] = (2, num, 0)
            table[201 + 2 * k] = (2, num, 1)
        p.xref_stream(400, table, {"Root": ref(1)})
        add("cache-%d" % i, p.bytes(), "200:279:1 201:279:2 200:279:2 1:3:1")


def encrypted_files(r, n, add):
    # `crypt.py` corre al cargarse: se toma solo lo que va antes de su `main`.
    gen = types.ModuleType("cifrados")
    with open(os.path.join(HERE, "crypt.py"), encoding="utf-8") as f:
        exec(compile(f.read().split("\ndef main():")[0], "crypt.py", "exec"), gen.__dict__)
    for i in range(n):
        data = gen.encrypted_doc(r, broken=i % 4 == 3)
        # El generador no escribe la tabla xref: se le pone la suya.
        at = data.rfind(b"trailer\n")
        head, trailer = data[:at], data[at + 8:].rsplit(b"\n%%EOF", 1)[0]
        offsets = {}
        for m in re.finditer(rb"(?m)^(\d+) (\d+) obj$", head):
            offsets[int(m[1])] = (m.start(), int(m[2]))
        out = bytearray(head)
        start = len(out)
        out += b"xref\n0 1\n0000000000 65535 f \n"
        for num in sorted(offsets):
            out += b"%d 1\n%010d %05d n \n" % ((num,) + offsets[num])
        out += b"trailer\n" + trailer + b"\nstartxref\n%d\n%%%%EOF\n" % start
        add("cifrado-%d" % i, bytes(out))


def mutate(r, data):
    b = bytearray(data)
    if not b:
        return data
    keys = [m.start() for m in re.finditer(rb"xref|obj|trailer|/Length|/Kids|/Count|/Prev|/Size|/W|/Index|/First|/N |/Filter|/Root|/Pages|endstream", data[:2_000_000])]
    for _ in range(r.choice([1, 1, 2, 4, 12])):
        if keys and r.random() < 0.7:
            i = max(0, min(len(b) - 1, r.choice(keys) + r.randrange(-30, 60)))
        else:
            i = r.randrange(len(b))
        roll = r.random()
        if roll < 0.4:
            b[i:i + 1] = bytes([r.choice(b"0123456789/<>[]() R")])
        elif roll < 0.6:
            b[i:i + 1] = bytes([r.getrandbits(8)])
        elif roll < 0.75:
            del b[i:i + r.randint(1, 8)]
        elif roll < 0.95:
            b[i:i] = r.choice([b" 0 ", b" null ", b"<>", b" 1 0 R ", b" 999999999 ", b"-1", b"4294967296", b"9", b" /Prev 9 ", b"1 0 obj "])
        else:
            j = r.randrange(len(b))
            b[i:i] = b[j:j + r.randint(1, 200)]
    return bytes(b)


def cut(r, data):
    if r.random() < 0.5 or len(data) < 40:
        return data[: r.randrange(len(data) + 1)]
    # Cortado, pero con la cola de vuelta: la xref sigue y los objetos faltan.
    at = r.randrange(len(data) - 30)
    return data[:at] + data[at + r.randint(1, max(1, len(data) - at - 30)):]


def watched(command, scratch, stall):
    """Ejecuta y corta si la salida no crece en `stall` segundos: cada caso escribe al acabar, así que es un colgado."""
    with open(scratch + ".out", "wb") as out, open(scratch + ".err", "wb") as err:
        child = subprocess.Popen(command, stdout=out, stderr=err)
        size, since = -1, time.time()
        while True:
            try:
                code = child.wait(timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                now = os.path.getsize(out.name)
                if now != size:
                    size, since = now, time.time()
                elif time.time() - since > stall:
                    child.kill()
                    child.wait()
                    code = "colgado"
                    break
    with open(scratch + ".out", "rb") as out, open(scratch + ".err", "rb") as err:
        return code, out.read(), err.read()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("blood")
    p.add_argument("rust")
    p.add_argument("pdf", nargs="+")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scale", type=float, default=1.0)
    p.add_argument("--all", action="store_true", help="todos los PDF de `reales`, sin muestrear")
    p.add_argument("--stall", type=float, default=20, help="segundos sin avanzar para dar un caso por colgado")
    p.add_argument("--only-real", action="store_true", help="solo los PDF de las carpetas, sin cortes ni inventados")
    p.add_argument("--keep", help="carpeta donde dejar los archivos que difieren")
    p.add_argument("--verbose", action="store_true")
    a = p.parse_args()
    t0 = time.time()
    r = random.Random(a.seed)
    with tempfile.TemporaryDirectory(prefix="documento-") as tmp:
        lines, labels = [], []
        sampled = [0]
        cap = int(1500 * a.scale)
        pages = int(150 * a.scale)
        limit = int(2_000_000 * a.scale)

        def case(label, path, q=None):
            if q is None:
                with open(path, "rb") as f:
                    q, s = queries(f.read(), cap, r)
                sampled[0] += s
            lines.append("%s\t%d\t%d\t%s" % (path, pages, limit, q))
            labels.append(label)

        def add(label, data, q=None):
            path = os.path.join(tmp, "%05d.pdf" % len(lines))
            with open(path, "wb") as f:
                f.write(data)
            case(label, path, q)

        real = []
        for folder in a.pdf:
            real += sorted(glob.glob(os.path.join(folder, "**", "*.pdf"), recursive=True))
        real = [f for f in real if "\t" not in f and "\n" not in f and os.path.isfile(f)]
        # Todos los pequeños de `conforme` y `hostil`; de los demás, una muestra que crece con `--scale`.
        always = [f for f in real if "/reales/" not in f]
        rest = [f for f in real if "/reales/" in f]
        chosen = always + (rest if a.all else r.sample(rest, min(len(rest), int(120 * a.scale))))
        for f in chosen:
            case(os.path.basename(f), f)
        missing = os.path.join(tmp, "no-existe.pdf")
        case("no-existe", missing, "0:3:1")
        case("carpeta", tmp, "0:3:1")
        add("vacio", b"")
        add("solo-cabecera", b"%PDF-1.7\n")

        def invented():
            xref_files(r, int(240 * a.scale), add)
            page_files(r, int(400 * a.scale), add)
            crafted(r, a.scale, add)
            big_trees(r, a.scale, add)
            encrypted_files(r, int(120 * a.scale), add)
            generated = [l.split("\t")[0] for l in lines[first:]]
            generated = [g for g in generated if os.path.getsize(g) < 200_000]

            small = [f for f in real if os.path.getsize(f) < 300_000]
            sources = r.sample(small, min(len(small), int(60 * a.scale))) + r.sample(generated, min(len(generated), int(250 * a.scale)))
            for i, f in enumerate(sources):
                with open(f, "rb") as h:
                    data = h.read()
                for k in range(3):
                    add("corte-%d-%d-%s" % (i, k, os.path.basename(f)), cut(r, data))
                    add("mutado-%d-%d-%s" % (i, k, os.path.basename(f)), mutate(r, data))

        first = len(lines)
        if not a.only_real:
            invented()

        # Los archivos grandes se reparten: cada tanda lleva de todo.
        order = list(range(len(lines)))
        r.shuffle(order)
        batches = [order[i::24] for i in range(24)]

        def run(binary, batch):
            """La salida de cada caso; si el proceso muere, se anota el caso y se sigue con el siguiente."""
            out, dead, at = {}, {}, 0
            while at < len(batch):
                listing = tempfile.NamedTemporaryFile("w", dir=tmp, delete=False, suffix=".casos")
                listing.write("".join(lines[i] + "\n" for i in batch[at:]))
                listing.close()
                code, text, err = watched([binary, "document", listing.name], listing.name, a.stall)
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

        def compare(batch):
            t = time.time()
            # Primero Rust: lo que en él no acaba no se puede comparar, y Blood solo tiene que acabarlo.
            right = run(a.rust, batch)
            t1 = time.time()
            left = run(a.blood, batch)
            if a.verbose:
                print("tanda: rust %.0f s, blood %.0f s: %s" % (t1 - t, time.time() - t1, max((os.path.getsize(lines[i].split("\t")[0]), labels[i]) for i in batch if os.path.isfile(lines[i].split("\t")[0]))), flush=True)
            return batch, left, right

        hung = []
        differences, traps, rust_panics, objects, errors, page_count, stream_count = [], 0, 0, 0, 0, 0, 0
        with cf.ThreadPoolExecutor(a.jobs) as pool:
            for batch, (left, ldead), (right, rdead) in pool.map(compare, batches):
                for i in batch:
                    l, rr = left.get(i), right.get(i)
                    if i in rdead and rdead[i][0] == "colgado":
                        hung.append(i)
                        if i in ldead:
                            differences.append((i, "en Rust no acaba y Blood muere: %s" % (ldead[i][0],)))
                        continue
                    if i in rdead:
                        rust_panics += 1
                    if i in ldead and i not in rdead:
                        traps += 1
                        differences.append((i, "trampa %s %s" % (ldead[i][0], ldead[i][1].decode("utf-8", "replace"))))
                        continue
                    if i in ldead and i in rdead:
                        continue
                    if l != rr or l is None:
                        x, y = (l or b"").split(b"\n"), (rr or b"").split(b"\n")
                        k = next((k for k in range(min(len(x), len(y))) if x[k] != y[k]), min(len(x), len(y)))
                        differences.append((i, "línea %d\n  blood %r\n  rust  %r" % (k, x[k][:400] if k < len(x) else None, y[k][:400] if k < len(y) else None)))
                        continue
                    stream_count += l.count(b" raw ")
                    for line in l.split(b"\n"):
                        if line.startswith(b"p "):
                            page_count += 1
                        elif line[:1].isdigit():
                            objects += 1
                        if b" E " in line or line.startswith(b"open E"):
                            errors += 1
        for i, what in differences[:12]:
            path = lines[i].split("\t")[0]
            if a.keep and os.path.isfile(path):
                os.makedirs(a.keep, exist_ok=True)
                saved = os.path.join(a.keep, "%d.pdf" % i)
                with open(path, "rb") as f, open(saved, "wb") as g:
                    g.write(f.read())
                path = saved
            print("DIFIERE", labels[i], path, what)
        if hung:
            print("sin acabar en Rust (en Blood sí): %d, p. ej. %s" % (len(hung), ", ".join(labels[i] for i in hung[:4])))
        print("document: %d casos, %d objetos, %d flujos, %d páginas, %d errores iguales, %d muestreados, %d pánicos de Rust, "
              "%d trampas, %d diferencias, %.0f s" % (len(lines), objects, stream_count, page_count, errors, sampled[0], rust_panics,
                                                     traps, len(differences), time.time() - t0))
        raise SystemExit(1 if differences else 0)


if __name__ == "__main__":
    main()
