//! `referencia content CASOS`: el léxico de contenidos, los operandos, la imagen en línea y los contornos de las
//! fuentes. Cada caso es `[clase u8][n u32][cuerpo]`; el recorrido es el de `comparar/content.blood`.
use std::io::Write;
use teseo::error::Error;
use teseo::fonts::truetype::{Sfnt, TrueTypeFont};
use teseo::syntax::{Dict, Obj};

use crate::content::inline;
use crate::content::lexer::{Lexer, StringKind, Token, TokenKind, decode_name, decode_string};
use crate::content::operands::{ArrayItem, Operand, OperandStack, parse_array, skip_dict};
use crate::scene::PathData;

#[path = "/tmp/teseo-blood/rust-nuevo/src/fonts/synthetic.rs"]
mod synthetic;

/// `font.rs` entero, más un volcado que alcanza sus tipos privados.
mod builtin {
    include!(concat!(env!("OUT_DIR"), "/font_rs.rs"));

    pub fn dump(o: &mut Vec<u8>, data: &[u8]) {
        use super::{Digest, hex_u64};
        let font = match Font::parse(data) {
            Ok(font) => font,
            Err(e) => {
                o.extend(format!("B E {e}\n").bytes());
                return;
            }
        };
        let mut h = Digest::new();
        font.code_to_glyph.iter().for_each(|&g| h.add(g.into()));
        let mut w = Digest::new();
        font.advances.iter().for_each(|&a| w.add(a.to_bits()));
        o.extend(format!("B {} {} {}", font.num_glyphs, hex_u64(h.0), hex_u64(w.0)).bytes());
        o.push(b'\n');
        let mut seen = std::collections::BTreeSet::new();
        seen.extend(font.code_to_glyph.iter().copied());
        seen.extend(0..40u32);
        seen.insert(font.num_glyphs as u32);
        for gid in seen {
            o.extend(format!("b {gid} ").bytes());
            match font.outline_glyph(gid) {
                Ok(path) => super::path(o, &path),
                Err(e) => super::error(o, &e),
            }
            o.push(b'\n');
        }
    }
}

struct Digest(u64);

impl Digest {
    fn new() -> Self {
        Self(0xcbf2_9ce4_8422_2325)
    }
    fn add(&mut self, v: u64) {
        self.0 = (self.0 ^ v).wrapping_mul(0x0000_0100_0000_01b3);
        self.0 ^= self.0 >> 29;
    }
    fn bytes(&mut self, data: &[u8]) {
        data.iter().for_each(|&b| self.add(b.into()));
        self.add(data.len() as u64);
    }
}

fn hex_u64(v: u64) -> String {
    format!("{v:016x}")
}

fn hex(o: &mut Vec<u8>, xs: &[u8]) {
    for x in xs {
        o.push(b"0123456789abcdef"[usize::from(x >> 4)]);
        o.push(b"0123456789abcdef"[usize::from(x & 15)]);
    }
}

fn obj(o: &mut Vec<u8>, x: &Obj) {
    match x {
        Obj::Null => o.push(b'n'),
        Obj::Bool(b) => o.push(if *b { b't' } else { b'f' }),
        Obj::Int(i) => write!(o, "i{i}").unwrap(),
        Obj::Real(r) => write!(o, "r{}", r.to_bits()).unwrap(),
        Obj::Str(s) => {
            o.push(b's');
            hex(o, s);
        }
        Obj::Name(s) => {
            o.push(b'/');
            hex(o, s);
        }
        Obj::Array(xs) => {
            o.push(b'[');
            for e in xs.iter() {
                obj(o, e);
                o.push(b' ');
            }
            o.push(b']');
        }
        Obj::Dict(d) => {
            o.push(b'<');
            dict(o, d);
            o.push(b'>');
        }
        Obj::Ref(r) => write!(o, "R{}.{}", r.num, r.r#gen).unwrap(),
        Obj::Stream(_) => {}
    }
}

fn dict(o: &mut Vec<u8>, d: &Dict) {
    for (k, v) in d.iter() {
        hex(o, k);
        o.push(b'=');
        obj(o, v);
        o.push(b' ');
    }
}

fn error(o: &mut Vec<u8>, e: &Error) {
    write!(o, "E {e}").unwrap();
}

fn string(o: &mut Vec<u8>, raw: &[u8], kind: StringKind, scratch: &mut Vec<u8>) {
    o.push(if kind == StringKind::Literal { b's' } else { b'x' });
    hex(o, raw);
    o.push(b'>');
    decode_string(raw, kind, scratch);
    hex(o, scratch);
}

fn name(o: &mut Vec<u8>, raw: &[u8]) {
    o.push(b'/');
    hex(o, raw);
    o.push(b'>');
    match decode_name(raw) {
        Ok(decoded) => hex(o, &decoded),
        Err(e) => error(o, &e),
    }
}

fn token(o: &mut Vec<u8>, t: &Token, scratch: &mut Vec<u8>) {
    write!(o, "{} ", t.offset).unwrap();
    match t.kind {
        TokenKind::Number(v) => write!(o, "r{}", v.to_bits()).unwrap(),
        TokenKind::Name(n) => name(o, n),
        TokenKind::Literal(s) => string(o, s, StringKind::Literal, scratch),
        TokenKind::Hex(s) => string(o, s, StringKind::Hex, scratch),
        TokenKind::ArrayStart => o.push(b'['),
        TokenKind::ArrayEnd => o.push(b']'),
        TokenKind::DictStart => o.push(b'<'),
        TokenKind::DictEnd => o.push(b'>'),
        TokenKind::Keyword(k) => {
            o.push(b'k');
            hex(o, k);
        }
    }
    o.push(b'\n');
}

/// Todas las piezas con `next` o con `next_common`.
fn pieces<const B: bool>(o: &mut Vec<u8>, mut lex: Lexer<'_, B>, common: bool) {
    let mut scratch = Vec::new();
    loop {
        let t = if common { lex.next_common() } else { lex.next() };
        match t {
            Ok(Some(t)) => token(o, &t, &mut scratch),
            Ok(None) => break,
            Err(e) => {
                error(o, &e);
                o.push(b'\n');
                break;
            }
        }
    }
    writeln!(o, "@{} {}", lex.offset(), lex.boundary_bad() as u8).unwrap();
}

fn operands(o: &mut Vec<u8>, stack: &OperandStack<'_>) {
    write!(o, "n{}", stack.len()).unwrap();
    if let Err(e) = stack.require(3, "cm") {
        error(o, &e);
    }
    let mut scratch = Vec::new();
    for back in 0..stack.len().min(5) + 1 {
        o.push(b'|');
        match stack.back(back) {
            Ok(Operand::Number(v)) => write!(o, "r{}", v.to_bits()).unwrap(),
            Ok(Operand::Name(n)) => name(o, n),
            Ok(Operand::Str(s, k)) => string(o, s, k, &mut scratch),
            Ok(Operand::Bool) => o.push(b'b'),
            Ok(Operand::Null) => o.push(b'z'),
            Ok(Operand::Dict) => o.push(b'D'),
            Ok(Operand::Array { start, len }) => write!(o, "A{start}+{len}").unwrap(),
            Err(e) => error(o, &e),
        }
        match stack.number(back, "w") {
            Ok(v) => write!(o, " {}", v.to_bits()).unwrap(),
            Err(e) => error(o, &e),
        }
        match stack.integer(back, "Tr") {
            Ok(v) => write!(o, " {v}").unwrap(),
            Err(e) => error(o, &e),
        }
        match stack.name(back, "Do") {
            Ok(v) => hex(o, v),
            Err(e) => error(o, &e),
        }
        match stack.string(back, "Tj") {
            Ok((v, _)) => hex(o, v),
            Err(e) => error(o, &e),
        }
        match stack.array(back, "TJ") {
            Ok((a, b)) => write!(o, " {a}+{b}").unwrap(),
            Err(e) => error(o, &e),
        }
    }
    o.push(b'\n');
}

fn resolve(d: &mut Dict) -> Result<Option<usize>, Error> {
    let Some(value) = d.get(b"ColorSpace") else {
        return Ok(None);
    };
    if let Some(n) = value.as_name() {
        if n == b"Bad" {
            return Err(Error::Invalid("espacio".into()));
        }
        if n.starts_with(b"C") {
            d.insert(b"ColorSpace".to_vec(), Obj::Name(b"DeviceRGB".to_vec().into()));
        }
    }
    Ok(match d.get(b"ColorSpace") {
        Some(Obj::Name(n)) => match n.as_ref() {
            b"DeviceGray" => Some(1),
            b"DeviceRGB" => Some(3),
            b"DeviceCMYK" => Some(4),
            _ => None,
        },
        Some(Obj::Array(_)) => Some(1),
        _ => None,
    })
}

fn image<const B: bool>(o: &mut Vec<u8>, lex: &mut Lexer<'_, B>) -> bool {
    let rest = lex.rest();
    writeln!(o, "P {} {}", crate::content::past_end(rest), rest.len()).unwrap();
    match inline::read(rest, resolve) {
        Ok(found) => {
            o.extend(b"I <");
            dict(o, &found.dict);
            let mut h = Digest::new();
            h.bytes(&rest[found.data.clone()]);
            writeln!(
                o,
                "> {} {} {} {}",
                found.data.start,
                found.data.end,
                found.end,
                hex_u64(h.0)
            )
            .unwrap();
            lex.advance(found.end);
            true
        }
        Err(e) => {
            o.extend(b"I ");
            error(o, &e);
            o.push(b'\n');
            false
        }
    }
}

/// Como el intérprete: apila operandos y en cada operador mira la pila.
fn machine<const B: bool>(o: &mut Vec<u8>, mut lex: Lexer<'_, B>) {
    let mut stack = OperandStack::new();
    let mut arena = Vec::new();
    let mut scratch = Vec::new();
    let failure = loop {
        let t = match lex.next_common() {
            Ok(Some(t)) => t,
            Ok(None) => break None,
            Err(e) => break Some(e),
        };
        match t.kind {
            TokenKind::Number(v) => stack.push(Operand::Number(v)),
            TokenKind::Name(n) => stack.push(Operand::Name(n)),
            TokenKind::Literal(s) => stack.push(Operand::Str(s, StringKind::Literal)),
            TokenKind::Hex(s) => stack.push(Operand::Str(s, StringKind::Hex)),
            TokenKind::ArrayStart => match parse_array(&mut lex, &mut arena, t.offset) {
                Ok((start, len, flawed)) => {
                    write!(o, "a{start}+{len}").unwrap();
                    if flawed {
                        o.push(b'!');
                    }
                    for item in &arena[start..start + len] {
                        o.push(b' ');
                        match *item {
                            ArrayItem::Number(v) => write!(o, "r{}", v.to_bits()).unwrap(),
                            ArrayItem::Name(n) => name(o, n),
                            ArrayItem::Str(s, k) => string(o, s, k, &mut scratch),
                            ArrayItem::Bool => o.push(b'b'),
                            ArrayItem::Null => o.push(b'z'),
                            ArrayItem::Other => o.push(b'?'),
                        }
                    }
                    o.push(b'\n');
                    stack.push(Operand::Array {
                        start: start as u32,
                        len: len as u32,
                    });
                }
                Err(e) => break Some(e),
            },
            TokenKind::ArrayEnd => o.extend(b"]\n"),
            TokenKind::DictStart => match skip_dict(&mut lex) {
                Ok(()) => stack.push(Operand::Dict),
                Err(e) => break Some(e),
            },
            TokenKind::DictEnd => o.extend(b">\n"),
            TokenKind::Keyword(k) => match k {
                b"true" | b"false" => stack.push(Operand::Bool),
                b"null" => stack.push(Operand::Null),
                _ => {
                    write!(o, "{} k", t.offset).unwrap();
                    hex(o, k);
                    o.push(b' ');
                    operands(o, &stack);
                    stack.reset();
                    if k == b"BI" && !image(o, &mut lex) {
                        break None;
                    }
                }
            },
        }
    };
    if let Some(e) = failure {
        error(o, &e);
        o.push(b'\n');
    }
    writeln!(o, "@{} {}", lex.offset(), lex.boundary_bad() as u8).unwrap();
}

fn u32_at(f: &[u8], at: usize) -> usize {
    u32::from_le_bytes(f[at..at + 4].try_into().unwrap()) as usize
}

fn lexing(o: &mut Vec<u8>, body: &[u8]) {
    let mut at = 0;
    let count = u32_at(body, at);
    at += 4;
    let mut chunks = Vec::new();
    for _ in 0..count {
        let len = u32_at(body, at);
        chunks.push(body[at + 4..at + 4 + len].to_vec());
        at += 4 + len;
    }
    writeln!(o, "may {}", inline::may_contain(&chunks) as u8).unwrap();
    pieces(o, Lexer::new(&chunks), false);
    pieces(o, Lexer::new(&chunks), true);
    machine(o, Lexer::new(&chunks));
    let ranges = u32_at(body, at);
    at += 4;
    for _ in 0..ranges {
        let (start, end) = (u32_at(body, at) as u64, u32_at(body, at + 4) as u64);
        at += 8;
        writeln!(o, "R {start} {end}").unwrap();
        pieces(o, Lexer::new_range(&chunks, start, end), false);
        machine(o, Lexer::new_range(&chunks, start, end));
    }
}

fn path(o: &mut Vec<u8>, p: &PathData) {
    let mut h = Digest::new();
    h.bytes(&p.verbs);
    for q in &p.points {
        h.add(q.x.to_bits());
        h.add(q.y.to_bits());
    }
    write!(o, "{} {} {}", p.verbs.len(), p.points.len(), hex_u64(h.0)).unwrap();
}

/// El mismo trazado como el de la escena incluida aquí, que es el que entiende `synthetic`.
fn local(p: &teseo::scene::PathData) -> PathData {
    use teseo::scene::Segment;
    let mut out = PathData {
        verbs: Vec::new(),
        points: Vec::new(),
    };
    for segment in p.segments() {
        match segment {
            Segment::Move(a) => {
                out.verbs.push(crate::scene::VERB_MOVE);
                out.points.push(a);
            }
            Segment::Line(a) => {
                out.verbs.push(crate::scene::VERB_LINE);
                out.points.push(a);
            }
            Segment::Cubic(a, b, c) => {
                out.verbs.push(crate::scene::VERB_CUBIC);
                out.points.extend([a, b, c]);
            }
            Segment::Close => out.verbs.push(crate::scene::VERB_CLOSE),
        }
    }
    out
}

/// Los glifos que se miran: todos si son pocos; si no, los primeros y uno de cada tantos.
fn chosen(count: usize, limit: usize) -> Vec<usize> {
    let mut all: Vec<usize> = (0..count.min(limit)).collect();
    if count > limit {
        let step = (count - limit) / limit + 1;
        all.extend((limit..count).step_by(step));
    }
    all.push(count);
    all.push(count + 1);
    all
}

fn truetype(o: &mut Vec<u8>, data: &[u8], limit: usize) {
    match Sfnt::parse(data) {
        Err(e) => {
            o.extend(b"S ");
            error(o, &e);
        }
        Ok(sfnt) => {
            o.push(b'S');
            for tag in [b"head", b"maxp", b"loca", b"glyf", b"hhea", b"hmtx", b"cmap", b"post", b"CFF ", b"name", b"OS/2"] {
                match sfnt.table(tag) {
                    Some(t) => {
                        let mut h = Digest::new();
                        h.bytes(t);
                        write!(o, " {}:{}", t.len(), hex_u64(h.0)).unwrap();
                    }
                    None => o.extend(b" -"),
                }
            }
        }
    }
    o.push(b'\n');
    let font = match TrueTypeFont::parse(data.to_vec()) {
        Ok(font) => font,
        Err(e) => {
            o.extend(b"T ");
            error(o, &e);
            o.push(b'\n');
            return;
        }
    };
    write!(o, "T {}", font.num_glyphs).unwrap();
    for map in [&font.cmaps.unicode, &font.cmaps.symbol, &font.cmaps.mac] {
        match map {
            None => o.extend(b" -"),
            Some(map) => {
                let mut pairs: Vec<(u32, u16)> = map.iter().map(|(&c, &g)| (c, g)).collect();
                pairs.sort_unstable();
                let mut h = Digest::new();
                for &(c, g) in &pairs {
                    h.add(c.into());
                    h.add(g.into());
                }
                write!(o, " {}:{}", pairs.len(), hex_u64(h.0)).unwrap();
                for code in [0u32, 32, 65, 97, 0xf041, 0x4e00, 0x1f600] {
                    match map.get(&code) {
                        Some(g) => write!(o, ",{g}").unwrap(),
                        None => o.push(b','),
                    }
                }
            }
        }
    }
    let mut names: Vec<(&Vec<u8>, &u16)> = font.post_names.iter().collect();
    names.sort();
    let mut h = Digest::new();
    for &(n, &g) in &names {
        h.bytes(n);
        h.add(g.into());
    }
    write!(o, " p{}:{}", names.len(), hex_u64(h.0)).unwrap();
    for n in [&b"A"[..], b"space", b"asciitilde", b"quotesingle", b"nada", b".notdef"] {
        match font.post_names.get(n) {
            Some(g) => write!(o, ",{g}").unwrap(),
            None => o.push(b','),
        }
    }
    o.push(b'\n');
    for gid in chosen(font.num_glyphs, limit) {
        write!(o, "g {gid} {} ", font.advance(gid).to_bits()).unwrap();
        match font.outline(gid) {
            Ok(p) => {
                let mut p = local(&p);
                path(o, &p);
                if gid % 4 == 1 {
                    synthetic::embolden(&mut p);
                    synthetic::place(&mut p, 0.9, 0.013, gid % 8 == 1);
                    o.push(b' ');
                    path(o, &p);
                }
            }
            Err(e) => error(o, &e),
        }
        o.push(b'\n');
    }
}

/// Solo para medir: el recorrido del intérprete sin volcar nada.
fn bench_lexing(o: &mut Vec<u8>, body: &[u8]) {
    let reps = u32_at(body, 0);
    let count = u32_at(body, 4);
    let mut at = 8;
    let mut chunks = Vec::new();
    for _ in 0..count {
        let len = u32_at(body, at);
        chunks.push(body[at + 4..at + 4 + len].to_vec());
        at += 4 + len;
    }
    let mut sum = Digest::new();
    for _ in 0..reps {
        let mut lex = Lexer::new(&chunks);
        let mut stack = OperandStack::new();
        let mut arena = Vec::new();
        loop {
            let t = match lex.next_common() {
                Ok(Some(t)) => t,
                Ok(None) => break,
                Err(e) => {
                    error(o, &e);
                    break;
                }
            };
            match t.kind {
                TokenKind::Number(v) => stack.push(Operand::Number(v)),
                TokenKind::Name(n) => stack.push(Operand::Name(n)),
                TokenKind::Literal(s) => stack.push(Operand::Str(s, StringKind::Literal)),
                TokenKind::Hex(s) => stack.push(Operand::Str(s, StringKind::Hex)),
                TokenKind::ArrayStart => match parse_array(&mut lex, &mut arena, t.offset) {
                    Ok((start, len, _)) => stack.push(Operand::Array { start: start as u32, len: len as u32 }),
                    Err(e) => {
                        error(o, &e);
                        break;
                    }
                },
                TokenKind::DictStart => match skip_dict(&mut lex) {
                    Ok(()) => stack.push(Operand::Dict),
                    Err(e) => {
                        error(o, &e);
                        break;
                    }
                },
                TokenKind::Keyword(k) => {
                    sum.add(k.len() as u64 + t.offset);
                    std::hint::black_box(&stack);
                    stack.reset();
                    arena.clear();
                }
                _ => {}
            }
        }
        sum.add(lex.offset() as u64);
    }
    o.extend(hex_u64(sum.0).bytes());
    o.push(b'\n');
}

/// Solo para medir: todos los contornos de una fuente.
fn bench_outlines(o: &mut Vec<u8>, body: &[u8]) {
    let reps = u32_at(body, 0);
    match TrueTypeFont::parse(body[4..].to_vec()) {
        Ok(font) => {
            let (mut drawn, mut failed) = (0u64, 0u64);
            for _ in 0..reps {
                for gid in 0..font.num_glyphs {
                    match font.outline(gid) {
                        Ok(p) => drawn += u64::from(!std::hint::black_box(p).is_empty()),
                        Err(_) => failed += 1,
                    }
                }
            }
            write!(o, "{drawn} {failed}").unwrap();
        }
        Err(e) => error(o, &e),
    }
    o.push(b'\n');
}

pub fn cases(file: &str) {
    let f = std::fs::read(file).unwrap();
    let mut out = std::io::stdout().lock();
    let mut at = 0;
    let mut index = 0;
    while at < f.len() {
        let kind = f[at];
        let len = u32_at(&f, at + 1);
        let body = &f[at + 5..at + 5 + len];
        at += 5 + len;
        let mut o = Vec::new();
        writeln!(o, "== {index}").unwrap();
        index += 1;
        match kind {
            b'L' => lexing(&mut o, body),
            b'P' => bench_lexing(&mut o, body),
            b'O' => bench_outlines(&mut o, body),
            _ => {
                let limit = u32_at(body, 0);
                truetype(&mut o, &body[4..], limit);
                builtin::dump(&mut o, &body[4..]);
            }
        }
        out.write_all(&o).unwrap();
        out.flush().unwrap();
    }
}
