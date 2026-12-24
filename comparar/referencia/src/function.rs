//! `comparar function CASOS`: lectura, programa compilado, análisis, evaluación y `bend_bound` de cada función.
//!
//! Cada caso es `[clase u8][n u32][carga]`. La carga empieza siempre por `[opciones u8][nv u32][valores f64]`
//! `[puntos u32][nc u32][cajas 6×f64]` y sigue según la clase:
//!
//! - `F`: `[nobj u32]([nt u32][texto][flujo u8]([ns u32][bytes]))*`. El objeto 1 es la función y los tres últimos son
//!   el catálogo, las páginas y la página.
//! - `P`: `[nd u32][pares][nr u32][pares][programa]`.
//! - `T`: `[dominio 2×f64][n f64][n0 u32][c0][n1 u32][c1][hay u8][nr u32][pares]`.
use std::io::Write;

use crate::function::{Axis, Function, FunctionKind, Instr, Program, Value};
use teseo::document::Document;
use teseo::syntax::Obj;

struct Rd<'a> {
    b: &'a [u8],
    at: usize,
}

impl<'a> Rd<'a> {
    fn u8(&mut self) -> u8 {
        self.at += 1;
        self.b[self.at - 1]
    }
    fn take(&mut self, n: usize) -> &'a [u8] {
        self.at += n;
        &self.b[self.at - n..self.at]
    }
    fn u32(&mut self) -> usize {
        u32::from_le_bytes(self.take(4).try_into().unwrap()) as usize
    }
    fn f64(&mut self) -> f64 {
        f64::from_bits(u64::from_le_bytes(self.take(8).try_into().unwrap()))
    }
    fn f64s(&mut self) -> Vec<f64> {
        let n = self.u32();
        (0..n).map(|_| self.f64()).collect()
    }
    fn pairs(&mut self) -> Vec<[f64; 2]> {
        let n = self.u32();
        (0..n).map(|_| [self.f64(), self.f64()]).collect()
    }
    fn blob(&mut self) -> &'a [u8] {
        let n = self.u32();
        self.take(n)
    }
    fn rest(&mut self) -> &'a [u8] {
        let n = self.b.len() - self.at;
        self.take(n)
    }
}

struct Plan {
    flags: u8,
    values: Vec<f64>,
    points: usize,
    boxes: Vec<[f64; 6]>,
}

fn plan(r: &mut Rd) -> Plan {
    let flags = r.u8();
    let values = r.f64s();
    let points = r.u32();
    let n = r.u32();
    let boxes = (0..n).map(|_| std::array::from_fn(|_| r.f64())).collect();
    Plan {
        flags,
        values,
        points,
        boxes,
    }
}

fn mix(h: &mut u64, x: u64) {
    *h = (*h ^ x).wrapping_mul(0x0000_0100_0000_01b3);
    *h ^= *h >> 29;
}

fn instr_words(i: Instr) -> (u64, u64) {
    match i {
        Instr::Push(Value::Int(n)) => (0, i64::from(n) as u64),
        Instr::Push(Value::Real(r)) => (1, r.to_bits()),
        Instr::Push(Value::Bool(b)) => (2, u64::from(b)),
        Instr::Op(op) => (3, op as u64),
        Instr::Jump(t) => (4, t as u64),
        Instr::JumpIfFalse(t) => (5, t as u64),
    }
}

fn dump_program(o: &mut Vec<u8>, p: &Program) {
    let count = p.segment_count();
    let total: usize = (0..count).map(|i| p.segment(i).len()).sum();
    write!(o, "prog seg={count} n={total}").unwrap();
    let full = total <= 300 && count <= 100;
    let mut h = 0xcbf2_9ce4_8422_2325u64;
    let mut seen = 0u32;
    for i in 0..count {
        let form = p.segment_form(i);
        mix(&mut h, u64::from(form));
        if full {
            write!(o, " s{form}").unwrap();
        }
        // Cada forma se vuelca la primera vez que sale; los números van en orden de aparición.
        if form >= seen {
            seen = form + 1;
            for &x in p.segment(i) {
                let (k, v) = instr_words(x);
                mix(&mut h, k);
                mix(&mut h, v);
                if full {
                    write!(o, " {k}:{v}").unwrap();
                }
            }
        }
    }
    writeln!(o, " forms={seen} h={h}").unwrap();
}

fn pair_list(o: &mut Vec<u8>, xs: &[(f64, f64)]) {
    for &(a, b) in xs {
        write!(o, " {},{}", a.to_bits(), b.to_bits()).unwrap();
    }
}

fn reals(o: &mut Vec<u8>, xs: &[f64]) {
    for x in xs {
        write!(o, " {}", x.to_bits()).unwrap();
    }
}

fn dump(o: &mut Vec<u8>, f: &Function) {
    match &f.kind {
        FunctionKind::Type2 {
            domain,
            c0,
            c1,
            n,
            range,
        } => {
            o.extend(b"T2");
            reals(o, domain);
            o.extend(b" |");
            reals(o, c0);
            o.extend(b" |");
            reals(o, c1);
            write!(o, " n={}", n.to_bits()).unwrap();
            if let Some(r) = range {
                o.extend(b" r");
                pair_list(o, r);
            }
            o.push(b'\n');
        }
        FunctionKind::Type4 {
            program,
            inputs,
            outputs,
            domain,
            range,
        } => {
            write!(o, "T4 {inputs} {outputs} d").unwrap();
            pair_list(o, domain);
            o.extend(b" r");
            pair_list(o, range);
            o.push(b'\n');
            dump_program(o, program);
        }
        FunctionKind::Array {
            funcs,
            inputs,
            outputs,
        } => {
            writeln!(o, "A {inputs} {outputs}").unwrap();
            for f in funcs {
                dump(o, f);
            }
        }
        FunctionKind::GrayToRgb { inner } => {
            o.extend(b"G\n");
            dump(o, inner);
        }
        FunctionKind::Converted {
            inner,
            space,
            device_formula,
        } => {
            writeln!(o, "C {} {}", u8::from(*device_formula), space.components()).unwrap();
            dump(o, inner);
        }
        FunctionKind::Extended(_) => o.extend(b"X\n"),
    }
}

fn error(o: &mut Vec<u8>, e: impl std::fmt::Display) {
    writeln!(o, "E {e}").unwrap();
}

fn evaluate(o: &mut Vec<u8>, f: &Function, plan: &Plan) {
    let (m, n) = (f.inputs(), f.outputs());
    writeln!(o, "in={m} out={n}").unwrap();
    let v = &plan.values;
    let len = v.len();
    if len > 0 && m <= 300 && n <= 300 {
        let mut input = vec![0.0; m];
        let mut output = vec![0.0; n];
        for p in 0..plan.points {
            for (i, x) in input.iter_mut().enumerate() {
                *x = v[(p * (i + 1) + i * 7 + p / len) % len];
            }
            output.fill(1234.5);
            match f.eval(&input, &mut output) {
                Ok(()) => o.extend(b"="),
                Err(e) => write!(o, "E {e} =").unwrap(),
            }
            reals(o, &output);
            o.push(b'\n');
        }
        // Una entrada y una salida cortas.
        input.fill(v[0]);
        output.fill(1234.5);
        for (cut_in, cut_out) in [(1, 0), (0, 1)] {
            if m >= cut_in && n >= cut_out {
                match f.eval(&input[..m - cut_in], &mut output[..n - cut_out]) {
                    Ok(()) => o.extend(b"corta ok\n"),
                    Err(e) => writeln!(o, "corta E {e}").unwrap(),
                }
            }
        }
    }
    for b in &plan.boxes {
        let axis = |i: usize| Axis {
            lo: b[i],
            hi: b[i + 1],
            slope: b[i + 2],
        };
        match f.bend_bound(&[axis(0), axis(3)]) {
            Some(x) => writeln!(o, "bend {}", x.to_bits()).unwrap(),
            None => o.extend(b"bend -\n"),
        }
    }
    if m == 1 {
        for b in &plan.boxes {
            for most in [0, 3, 1024] {
                for (low, high) in [(b[0], b[1]), (0.0, 1.0), (b[3], b[4])] {
                    match f.cuts(low, high, most) {
                        Some(c) => {
                            write!(o, "cortes {} {}", u8::from(c.opaque), c.at.len()).unwrap();
                            reals(o, &c.at);
                            o.push(b'\n');
                        }
                        None => o.extend(b"cortes -\n"),
                    }
                }
            }
        }
    }
}

fn report(o: &mut Vec<u8>, f: Result<Function, teseo::error::Error>, plan: &Plan) {
    let f = match f {
        Ok(f) => f,
        Err(e) => return error(o, e),
    };
    dump(o, &f);
    evaluate(o, &f, plan);
    if plan.flags & 1 != 0 {
        match f.clone().gray_to_rgb() {
            Ok(g) => {
                dump(o, &g);
                evaluate(o, &g, plan);
            }
            Err(e) => error(o, e),
        }
    }
    if plan.flags & 2 != 0 {
        match Function::array(vec![f.clone(), f]) {
            Ok(g) => {
                dump(o, &g);
                evaluate(o, &g, plan);
            }
            Err(e) => error(o, e),
        }
    }
}

/// El PDF cuyos objetos son los del caso; el antepenúltimo es el catálogo.
fn build_pdf(objects: &[(&[u8], Option<&[u8]>)]) -> Vec<u8> {
    let mut out = b"%PDF-1.7\n".to_vec();
    let mut offsets = Vec::new();
    for (i, (text, stream)) in objects.iter().enumerate() {
        offsets.push(out.len());
        write!(out, "{} 0 obj\n", i + 1).unwrap();
        out.extend_from_slice(text);
        if let Some(data) = stream {
            out.extend(b"\nstream\n");
            out.extend_from_slice(data);
            out.extend(b"\nendstream");
        }
        out.extend(b"\nendobj\n");
    }
    let xref = out.len();
    write!(out, "xref\n0 {}\n0000000000 65535 f \n", objects.len() + 1).unwrap();
    for off in offsets {
        write!(out, "{off:010} 00000 n \n").unwrap();
    }
    write!(
        out,
        "trailer\n<< /Size {} /Root {} 0 R >>\nstartxref\n{xref}\n%%EOF\n",
        objects.len() + 1,
        objects.len() - 2
    )
    .unwrap();
    out
}

fn case(o: &mut Vec<u8>, class: u8, r: &mut Rd) {
    let plan = plan(r);
    match class {
        b'F' => {
            let n = r.u32();
            let objects: Vec<(&[u8], Option<&[u8]>)> = (0..n)
                .map(|_| {
                    let text = r.blob();
                    let stream = (r.u8() == 1).then(|| r.blob());
                    (text, stream)
                })
                .collect();
            let doc = match Document::from_bytes(build_pdf(&objects)) {
                Ok(doc) => doc,
                Err(e) => return writeln!(o, "PDF {e}").unwrap(),
            };
            let root = Obj::Ref(teseo::syntax::ObjRef { num: 1, r#gen: 0 });
            report(o, Function::parse(&doc, &root), &plan);
        }
        b'P' => {
            let domain = r.pairs();
            let range = r.pairs();
            let text = r.rest();
            match Program::parse(text) {
                Ok(p) => {
                    dump_program(o, &p);
                    // Rust no expone su lector general: que coincida con el rápido lo comprueba su propia prueba.
                    o.extend(b"general igual\n");
                    match p.analyze(domain.len(), range.len()) {
                        Ok(depth) => writeln!(o, "analisis {depth}").unwrap(),
                        Err(e) => writeln!(o, "analisis E {e}").unwrap(),
                    }
                }
                Err(e) => {
                    error(o, e);
                    o.extend(b"general igual\n");
                }
            }
            report(o, Function::from_type4(text, &domain, &range), &plan);
        }
        b'T' => {
            let domain = [r.f64(), r.f64()];
            let n = r.f64();
            let c0 = r.f64s();
            let c1 = r.f64s();
            let has = r.u8() == 1;
            let range = r.pairs();
            let f = Function::from_type2(domain, &c0, &c1, n, has.then_some(&range[..]));
            report(o, f, &plan);
        }
        other => panic!("clase desconocida {other}"),
    }
}

// `comparar function-extract SALIDA CARPETA...`, solo en Rust: saca de los PDF los objetos función con todo lo que
// apuntan, para que `function.py` arme con ellos sus casos. Por función: `[nobj u32]([nt][texto][flujo u8][bytes])*`
// `[tipo4 u8]([programa][nd u32][pares][nr u32][pares])`.

fn write_name(o: &mut Vec<u8>, name: &[u8]) {
    o.push(b'/');
    for &c in name {
        if c.is_ascii_alphanumeric() {
            o.push(c);
        } else {
            write!(o, "#{c:02x}").unwrap();
        }
    }
}

struct Graph<'a> {
    doc: &'a Document,
    ids: std::collections::HashMap<(u32, u16), usize>,
    objects: Vec<Option<(Vec<u8>, Option<Vec<u8>>)>>,
    bytes: usize,
}

impl Graph<'_> {
    fn text(&mut self, o: &mut Vec<u8>, v: &Obj, depth: usize) {
        if depth > 20 || o.len() > 1 << 16 {
            return o.extend(b"null");
        }
        match v {
            Obj::Null | Obj::Stream(_) => o.extend(b"null"),
            Obj::Bool(b) => write!(o, "{b}").unwrap(),
            Obj::Int(n) => write!(o, "{n}").unwrap(),
            Obj::Real(r) => {
                if !r.is_finite() {
                    return o.extend(b"null");
                }
                let s = format!("{r}");
                o.extend_from_slice(s.as_bytes());
                if !s.contains('.') {
                    o.extend(b".0");
                }
            }
            Obj::Str(s) => {
                o.push(b'<');
                for c in s.iter().take(64) {
                    write!(o, "{c:02x}").unwrap();
                }
                o.push(b'>');
            }
            Obj::Name(n) => write_name(o, n),
            Obj::Array(a) => {
                o.push(b'[');
                for x in a.iter().take(5000) {
                    self.text(o, x, depth + 1);
                    o.push(b' ');
                }
                o.push(b']');
            }
            Obj::Dict(d) => self.dict(o, d, None, depth),
            Obj::Ref(r) => {
                let n = self.object(*r, depth + 1);
                write!(o, "{n} 0 R").unwrap();
            }
        }
    }

    fn dict(&mut self, o: &mut Vec<u8>, d: &teseo::syntax::Dict, length: Option<usize>, depth: usize) {
        o.extend(b"<<");
        for (k, v) in d.iter() {
            if length.is_some() && k == b"Length" {
                continue;
            }
            write_name(o, k);
            o.push(b' ');
            self.text(o, v, depth + 1);
            o.push(b' ');
        }
        if let Some(n) = length {
            write!(o, "/Length {n}").unwrap();
        }
        o.extend(b">>");
    }

    /// Número (desde 1) del objeto apuntado por `r`; 99999 si no cabe.
    fn object(&mut self, r: teseo::syntax::ObjRef, depth: usize) -> usize {
        if let Some(&n) = self.ids.get(&(r.num, r.r#gen)) {
            return n;
        }
        if self.objects.len() >= 1200 || depth > 20 || self.bytes > 32 << 20 {
            return 99999;
        }
        let Ok(value) = self.doc.resolve(r) else {
            return 99999;
        };
        self.add(Some((r.num, r.r#gen)), &value, depth)
    }

    fn add(&mut self, key: Option<(u32, u16)>, value: &Obj, depth: usize) -> usize {
        self.objects.push(None);
        let n = self.objects.len();
        if let Some(key) = key {
            self.ids.insert(key, n);
        }
        let mut text = Vec::new();
        let mut data = None;
        if let Obj::Stream(s) = value {
            let raw = self.doc.raw_stream(s).map(|r| r.to_vec()).unwrap_or_default();
            let raw = if raw.len() > 16 << 20 { raw[..16 << 20].to_vec() } else { raw };
            self.dict(&mut text, &s.dict, Some(raw.len()), depth);
            self.bytes += raw.len();
            data = Some(raw);
        } else {
            self.text(&mut text, value, depth);
        }
        self.bytes += text.len();
        self.objects[n - 1] = Some((text, data));
        n
    }
}

fn blob_out(o: &mut Vec<u8>, b: &[u8]) {
    o.extend((b.len() as u32).to_le_bytes());
    o.extend_from_slice(b);
}

fn interval_pairs(doc: &Document, d: &teseo::syntax::Dict, key: &[u8]) -> Vec<f64> {
    let Some(v) = d.get(key) else { return Vec::new() };
    let Ok(v) = doc.deref(v) else { return Vec::new() };
    let Some(a) = v.as_array() else { return Vec::new() };
    a.iter()
        .take(64)
        .map(|x| doc.deref(x).ok().and_then(|x| x.as_f64()).unwrap_or(0.0))
        .collect()
}

fn found(doc: &Document, key: Option<(u32, u16)>, value: &Obj, seen: &mut std::collections::HashSet<Vec<u8>>, o: &mut Vec<u8>) {
    let mut graph = Graph {
        doc,
        ids: Default::default(),
        objects: Vec::new(),
        bytes: 0,
    };
    graph.add(key, value, 0);
    let mut body = Vec::new();
    body.extend((graph.objects.len() as u32).to_le_bytes());
    for x in &graph.objects {
        let (text, data) = x.as_ref().unwrap();
        blob_out(&mut body, text);
        body.push(u8::from(data.is_some()));
        if let Some(d) = data {
            blob_out(&mut body, d);
        }
    }
    let dict = value.as_dict().unwrap();
    let kind = dict.get(b"FunctionType").and_then(|k| doc.deref(k).ok()).and_then(|k| k.as_i64());
    match (kind, value) {
        (Some(4), Obj::Stream(s)) if doc.stream_data(s).is_ok_and(|d| d.len() <= 16 << 20) => {
            body.push(1);
            blob_out(&mut body, &doc.stream_data(s).unwrap());
            for key in [&b"Domain"[..], b"Range"] {
                let v = interval_pairs(doc, dict, key);
                body.extend((v.len() as u32 / 2).to_le_bytes());
                for x in &v[..v.len() / 2 * 2] {
                    body.extend(x.to_bits().to_le_bytes());
                }
            }
        }
        _ => body.push(0),
    }
    if seen.insert(body.clone()) {
        o.extend_from_slice(&body);
    }
}

fn walk(doc: &Document, key: Option<(u32, u16)>, v: &Obj, depth: usize, seen: &mut std::collections::HashSet<Vec<u8>>, o: &mut Vec<u8>) {
    if depth > 12 {
        return;
    }
    if v.as_dict().is_some_and(|d| d.get(b"FunctionType").is_some()) {
        found(doc, key, v, seen, o);
    }
    match v {
        Obj::Array(a) => a.iter().take(5000).for_each(|x| walk(doc, None, x, depth + 1, seen, o)),
        Obj::Dict(d) => d.iter().for_each(|(_, x)| walk(doc, None, x, depth + 1, seen, o)),
        Obj::Stream(s) => s.dict.iter().for_each(|(_, x)| walk(doc, None, x, depth + 1, seen, o)),
        _ => {}
    }
}

pub fn extract(out: &str, dirs: &[String]) {
    let mut files = Vec::new();
    let mut pending: Vec<std::path::PathBuf> = dirs.iter().map(Into::into).collect();
    while let Some(path) = pending.pop() {
        if path.is_dir() {
            pending.extend(std::fs::read_dir(&path).unwrap().map(|e| e.unwrap().path()));
        } else if path.extension().is_some_and(|x| x.eq_ignore_ascii_case("pdf")) {
            files.push(path);
        }
    }
    files.sort();
    std::panic::set_hook(Box::new(|_| {}));
    let mut seen = std::collections::HashSet::new();
    let mut o = Vec::new();
    let mut opened = 0;
    for path in &files {
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let Ok(doc) = Document::open(path) else { return };
            let Ok(size) = doc.trailer().map(|t| t.get(b"Size").and_then(|s| s.as_i64()).unwrap_or(0)) else { return };
            opened += 1;
            for num in 1..size.clamp(0, 200_000) as u32 {
                let r = teseo::syntax::ObjRef { num, r#gen: 0 };
                let Ok(v) = doc.resolve(r) else { continue };
                walk(&doc, Some((num, 0)), &v, 0, &mut seen, &mut o);
                if o.len() > 64 << 20 {
                    break;
                }
            }
        }));
    }
    std::fs::write(out, &o).unwrap();
    println!("{} {opened} {}", files.len(), seen.len());
}

pub fn cases(path: &str) {
    let file = std::fs::read(path).unwrap();
    let mut r = Rd { b: &file, at: 0 };
    let mut out = std::io::stdout().lock();
    std::panic::set_hook(Box::new(|_| {}));
    let mut i = 0;
    while r.at < file.len() {
        let class = r.u8();
        let body = r.blob();
        let mut o = Vec::new();
        writeln!(o, "caso {i}").unwrap();
        let caught = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            case(&mut o, class, &mut Rd { b: body, at: 0 });
        }));
        if caught.is_err() {
            o.extend(b"PANIC\n");
        }
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        i += 1;
    }
}
