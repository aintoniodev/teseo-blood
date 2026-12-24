//! `referencia pageindex` necesita ver dentro de los índices: se copia `src` tal cual a `OUT_DIR`, con `lib.rs` como
//! raíz, y a la copia se le añaden los volcados. Las fuentes no se tocan; en la copia solo se apunta qué estrategia
//! sigue `Lookup::build`. Si ese código cambia, la compilación falla.
use std::fs;
use std::path::Path;

/// La raíz del repositorio, desde esta carpeta.
const TESEO: &str = "/tmp/teseo-blood/rust-nuevo";

fn copy(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            if entry.file_name() != "bin" {
                copy(&entry.path(), &target);
            }
        } else {
            fs::copy(entry.path(), target).unwrap();
        }
    }
}

fn replace(text: &mut String, from: &str, to: &str) {
    assert_eq!(text.matches(from).count(), 1, "ha cambiado la fuente: {from}");
    *text = text.replacen(from, to, 1);
}

fn main() {
    let out = std::env::var("OUT_DIR").unwrap();
    let out = Path::new(&out);
    let manifest = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let tree = out.join("tree");
    let _ = fs::remove_dir_all(&tree);
    copy(&Path::new(TESEO).join("src"), &tree);
    copy(&Path::new(TESEO).join("assets"), &out.join("assets"));

    let library = fs::read_to_string(tree.join("lib.rs")).unwrap();
    let mut root: String = library
        .lines()
        .filter(|line| !line.starts_with("//!") && !line.starts_with("#!"))
        .map(|line| format!("{line}\n"))
        .collect();
    root.push_str(&format!(
        "#[path = \"{manifest}/../referencia/src/pageindex.rs\"]\nmod pageindex_compare;\npub fn pageindex_main() {{\n    pageindex_compare::main()\n}}\n"
    ));
    fs::write(tree.join("root.rs"), root).unwrap();

    let pages = tree.join("pages.rs");
    let mut source = fs::read_to_string(&pages).unwrap();
    replace(
        &mut source,
        "            return Self::Table(table);\n",
        "            STRATEGY.store(0, std::sync::atomic::Ordering::Relaxed);\n            return Self::Table(table);\n",
    );
    replace(
        &mut source,
        "            return Self::Chain(Box::new(chain));\n",
        "            STRATEGY.store(1, std::sync::atomic::Ordering::Relaxed);\n            return Self::Chain(Box::new(chain));\n",
    );
    replace(
        &mut source,
        "        let index = PageIndex::build(doc);\n",
        "        let index = PageIndex::build(doc);\n        STRATEGY.store(if index.is_some() { 2 } else { 3 }, std::sync::atomic::Ordering::Relaxed);\n",
    );
    source.push_str(
        r#"
static STRATEGY: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(9);

impl PageTree {
    pub(crate) fn dump_strategy(&self) -> &'static str {
        ["serial", "chain", "indexed", "unindexed"][STRATEGY.load(std::sync::atomic::Ordering::Relaxed)]
    }
    pub(crate) fn dump_walk(&self, doc: &Document, number: u32) -> Result<PageInfo, Error> {
        self.page_plain(doc, number)
    }
    pub(crate) fn dump_chain(&self, doc: &Document, verbose: bool, o: &mut Vec<u8>) {
        index::dump_chain(doc, self.root, self.count, verbose, o)
    }
}

pub(crate) fn dump_index(doc: &Document, verbose: bool, o: &mut Vec<u8>) {
    index::dump_index(doc, verbose, o)
}
"#,
    );
    fs::write(&pages, source).unwrap();

    let index = tree.join("pages/index.rs");
    let mut source = fs::read_to_string(&index).unwrap();
    source.push_str(
        r#"
struct Sink {
    hash: u64,
    verbose: bool,
}

impl Sink {
    fn take(&mut self, line: &mut Vec<u8>, o: &mut Vec<u8>) {
        for &b in line.iter() {
            self.hash = (self.hash ^ u64::from(b)).wrapping_mul(0x0000_0100_0000_01b3);
        }
        if self.verbose {
            o.extend_from_slice(line);
            o.push(b'\n');
        }
        line.clear();
    }
}

fn put_hex(o: &mut Vec<u8>, xs: &[u8]) {
    use std::io::Write;
    for x in xs {
        write!(o, "{x:02x}").unwrap();
    }
}

fn put_obj(o: &mut Vec<u8>, x: &Obj) {
    use std::io::Write;
    match x {
        Obj::Null => o.push(b'n'),
        Obj::Bool(b) => o.push(if *b { b't' } else { b'f' }),
        Obj::Int(i) => write!(o, "i{i}").unwrap(),
        Obj::Real(r) => write!(o, "r{}", r.to_bits()).unwrap(),
        Obj::Str(s) => {
            o.push(b's');
            put_hex(o, s);
        }
        Obj::Name(s) => {
            o.push(b'/');
            put_hex(o, s);
        }
        Obj::Array(xs) => {
            o.push(b'[');
            for e in xs.iter() {
                put_obj(o, e);
                o.push(b' ');
            }
            o.push(b']');
        }
        Obj::Dict(d) => put_dict(o, d),
        Obj::Ref(r) => put_ref(o, *r),
        Obj::Stream(_) => o.push(b'S'),
    }
}

fn put_dict(o: &mut Vec<u8>, d: &Dict) {
    o.push(b'<');
    for (k, v) in d.iter() {
        put_hex(o, k);
        o.push(b'=');
        put_obj(o, v);
        o.push(b' ');
    }
    o.push(b'>');
}

fn put_ref(o: &mut Vec<u8>, r: ObjRef) {
    use std::io::Write;
    write!(o, "R{}.{}", r.num, r.r#gen).unwrap();
}

fn put_number(o: &mut Vec<u8>, n: u64) {
    use std::io::Write;
    write!(o, " {n}").unwrap();
}

fn put_rect(o: &mut Vec<u8>, r: &Rect) {
    for x in [r.x0(), r.y0(), r.x1(), r.y1()] {
        put_number(o, x.to_bits());
    }
}

const SEED: u64 = 0xcbf2_9ce4_8422_2325;

pub(super) fn dump_index(doc: &Document, verbose: bool, o: &mut Vec<u8>) {
    let Some(index) = PageIndex::build(doc) else {
        o.extend_from_slice(b"index none\n");
        return;
    };
    let mut sink = Sink { hash: SEED, verbose };
    let mut line = Vec::new();
    let (mut records, mut kids, mut attrs) = (0u64, 0u64, 0u64);
    for num in 0..u64::from(doc.max_object_number()) + 1 {
        let Some(found) = index.lookup(num as u32) else {
            continue;
        };
        records += 1;
        match found {
            Indexed::Leaf => {
                line.push(b'L');
                put_number(&mut line, num);
            }
            Indexed::Node(node) => {
                line.push(b'N');
                put_number(&mut line, num);
                put_number(&mut line, u64::from(node.count));
                line.extend_from_slice(b" k");
                for k in node.kids {
                    put_ref(&mut line, *k);
                    kids += 1;
                }
                if let Some(x) = node.attrs {
                    attrs += 1;
                    if let Some(r) = x.media {
                        line.extend_from_slice(b" m");
                        put_rect(&mut line, &r);
                    }
                    if let Some(r) = x.crop {
                        line.extend_from_slice(b" c");
                        put_rect(&mut line, &r);
                    }
                    if let Some(r) = x.rotate {
                        line.extend_from_slice(b" r");
                        put_number(&mut line, u64::from(r.degrees()));
                    }
                    if let Some(r) = &x.resources {
                        line.extend_from_slice(b" R ");
                        put_dict(&mut line, r);
                    }
                }
            }
        }
        sink.take(&mut line, o);
    }
    o.extend_from_slice(b"index");
    for n in [records, kids, attrs, sink.hash] {
        put_number(o, n);
    }
    o.push(b'\n');
}

pub(super) fn dump_chain(doc: &Document, root: ObjRef, count: u32, verbose: bool, o: &mut Vec<u8>) {
    let Some(chain) = ChainIndex::build(doc, root, count) else {
        o.extend_from_slice(b"chain none\n");
        return;
    };
    let mut sink = Sink { hash: SEED, verbose };
    let mut line = Vec::new();
    let total = chain.chain.total as usize;
    for depth in 0..total {
        put_ref(&mut line, chain.chain.page(depth).unwrap());
        sink.take(&mut line, o);
    }
    for (name, defs) in [(b'm', &chain.media), (b'c', &chain.crops)] {
        for (depth, rect) in defs {
            line.push(name);
            put_number(&mut line, u64::from(*depth));
            put_rect(&mut line, rect);
            sink.take(&mut line, o);
        }
    }
    for (depth, rotate) in &chain.rotates {
        line.push(b'r');
        put_number(&mut line, u64::from(*depth));
        put_number(&mut line, u64::from(rotate.degrees()));
        sink.take(&mut line, o);
    }
    for (depth, value) in &chain.resources {
        line.push(b'R');
        put_number(&mut line, u64::from(*depth));
        line.push(b' ');
        put_obj(&mut line, value);
        sink.take(&mut line, o);
    }
    o.extend_from_slice(b"chain");
    for n in [
        total,
        chain.media.len(),
        chain.crops.len(),
        chain.rotates.len(),
        chain.resources.len(),
    ] {
        put_number(o, n as u64);
    }
    put_number(o, sink.hash);
    o.push(b'\n');
}
"#,
    );
    fs::write(&index, source).unwrap();

    println!("cargo:rerun-if-changed={TESEO}/src");
    println!("cargo:rerun-if-changed=../referencia/src/pageindex.rs");
    println!("cargo:rerun-if-changed=build.rs");
}
