//! `referencia charstrings CASOS`: las fuentes CFF y Type 1, las tablas y la elección de fuentes sin incrustar y los
//! CMap `ToUnicode`. Cada caso es `[clase u8][n u32][cuerpo]`; el recorrido es el de `comparar/charstrings.blood`.
use std::io::Write;
use teseo::geom::Matrix;
use teseo::syntax::{Dict, Obj};

use crate::scene::PathData;

#[path = "/tmp/teseo-blood/rust-nuevo/src/text/tounicode.rs"]
#[allow(dead_code)]
mod tounicode;

#[path = "/tmp/teseo-blood/rust-nuevo/src/fonts"]
#[allow(dead_code, unused_imports)]
mod fonts {
    pub mod bytes;
    pub mod cff;
    pub mod dingbats;
    pub mod encoding;
    pub mod included;
    pub mod metrics;
    pub mod pen;
    pub mod synthetic;
    pub mod truetype;
    pub mod type1;
    pub mod type1_cs;
    pub mod type2;

    // Lo que `standard.rs` usa de las piezas que faltan.
    pub mod fallback {
        use crate::scene::PathData;
        pub const SQUEEZE: (f64, f64) = (0.3, 1.2);
        pub fn fit(_glyph: (PathData, f64), _width: Option<f64>, _bold: bool, _italic: bool) -> PathData {
            PathData::default()
        }
        pub fn character(_unicode: u32, _width: Option<f64>, _bold: bool, _italic: bool) -> PathData {
            PathData::default()
        }
    }
    pub mod system {
        #[derive(Clone, Copy, PartialEq, Eq, Debug)]
        pub enum Pictures {
            Wingdings,
            Wingdings2,
            Wingdings3,
            Webdings,
        }
        pub fn picture(_font: Pictures, _code: u8) -> Option<(crate::scene::PathData, f64)> {
            None
        }
    }
    pub mod load {
        use super::encoding::BaseEncoding;
        use super::stubs::Document;
        use crate::error::Error;
        use crate::syntax::Dict;
        use std::sync::Arc;
        include!(concat!(env!("OUT_DIR"), "/load_encoding.rs"));

        pub fn load_encoding(doc: &Document, _dict: &Dict) -> Result<Encoding, Error> {
            Ok(Encoding {
                present: doc.present,
                base: doc.base,
                differences: doc.differences.clone(),
            })
        }
    }
    pub mod stubs {
        use super::encoding::BaseEncoding;
        use crate::error::Error;
        use crate::syntax::{Dict, Obj};
        use std::sync::Arc;
        use std::sync::atomic::AtomicUsize;

        /// Lo que `standard::load` pide al documento: sin referencias, y la codificación ya leída.
        pub struct Document {
            pub substitutes: Arc<AtomicUsize>,
            pub present: bool,
            pub base: Option<BaseEncoding>,
            pub differences: Vec<(u8, Arc<[u8]>)>,
        }

        impl Document {
            pub fn deref(&self, obj: &Obj) -> Result<Obj, Error> {
                Ok(obj.clone())
            }
        }

        pub fn get_optional(_doc: &Document, dict: &Dict, key: &[u8]) -> Result<Option<Obj>, Error> {
            Ok(dict.get(key).filter(|o| !matches!(o, Obj::Null)).cloned())
        }

        pub fn as_number(value: &Obj, what: &str) -> Result<f64, Error> {
            match value {
                Obj::Int(i) => Ok(*i as f64),
                Obj::Real(r) => Ok(*r),
                _ => Err(Error::Invalid(format!("{what} no es un número"))),
            }
        }

        pub fn as_integer(value: &Obj, what: &str) -> Result<i64, Error> {
            value.as_i64().ok_or_else(|| Error::Invalid(format!("{what} no es un entero")))
        }
    }
    pub struct OutlineFont {
        pub program: Program,
        pub mapping: Mapping,
    }
    pub enum Program {
        Substitute(standard::Substitute),
    }
    pub enum Mapping {
        Simple(Box<[(Option<u32>, f64); 256]>),
    }
    pub enum Kind {
        Outline(Box<OutlineFont>),
    }
    pub struct PdfFont {
        pub kind: Kind,
    }
    impl PdfFont {
        pub fn new(kind: Kind) -> Self {
            Self { kind }
        }
        pub fn named(self, _dict: &crate::syntax::Dict) -> Self {
            self
        }
    }
    // `index`, `advance` y `outline` de `dingbats` solo se ven desde `fonts`.
    pub fn dingbat_index(name: Option<&str>, code: u8) -> Option<usize> {
        dingbats::index(name, code)
    }
    pub fn dingbat_advance(row: usize) -> f64 {
        dingbats::advance(row)
    }
    pub fn dingbat_outline(row: usize) -> crate::scene::PathData {
        dingbats::outline(row)
    }
    pub mod standard {
        include!(concat!(env!("OUT_DIR"), "/standard_rs.rs"));
    }
}

use fonts::encoding::{self, BaseEncoding};
use fonts::{cff, dingbats, metrics, standard, type1, type1_cs, type2};

pub struct Digest(pub u64);

impl Digest {
    pub fn new() -> Self {
        Self(0xcbf2_9ce4_8422_2325)
    }
    pub fn add(&mut self, v: u64) {
        self.0 = (self.0 ^ v).wrapping_mul(0x0000_0100_0000_01b3);
        self.0 ^= self.0 >> 29;
    }
    pub fn bytes(&mut self, data: &[u8]) {
        data.iter().for_each(|&b| self.add(b.into()));
        self.add(data.len() as u64);
    }
}

pub fn hex_bytes(o: &mut Vec<u8>, data: &[u8]) {
    for b in data {
        write!(o, "{b:02x}").unwrap();
    }
}

pub fn path(o: &mut Vec<u8>, p: &PathData) {
    let mut h = Digest::new();
    h.bytes(&p.verbs);
    for q in &p.points {
        h.add(q.x.to_bits());
        h.add(q.y.to_bits());
    }
    write!(o, " P{:016x} {} {}", h.0, p.verbs.len(), p.points.len()).unwrap();
}

fn digest(o: &mut Vec<u8>, data: &[u8]) {
    let mut h = Digest::new();
    h.bytes(data);
    write!(o, "{} {:016x}", data.len(), h.0).unwrap();
}

fn matrix(o: &mut Vec<u8>, m: &Matrix) {
    for x in [m.a, m.b, m.c, m.d, m.e, m.f] {
        write!(o, " {:x}", x.to_bits()).unwrap();
    }
}

pub fn opt(o: &mut Vec<u8>, v: Option<u64>) {
    match v {
        Some(v) => write!(o, " {v}").unwrap(),
        None => o.extend(b" -"),
    }
}

struct Reader<'a>(&'a [u8]);

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> &'a [u8] {
        let (a, b) = self.0.split_at(n);
        self.0 = b;
        a
    }
    fn u8(&mut self) -> u8 {
        self.take(1)[0]
    }
    fn u16(&mut self) -> u16 {
        u16::from_le_bytes(self.take(2).try_into().unwrap())
    }
    fn u32(&mut self) -> u32 {
        u32::from_le_bytes(self.take(4).try_into().unwrap())
    }
    fn u64(&mut self) -> u64 {
        u64::from_le_bytes(self.take(8).try_into().unwrap())
    }
    fn short(&mut self) -> &'a [u8] {
        let n = self.u16() as usize;
        self.take(n)
    }
}

/// Lo que se le pregunta a una fuente: cuántos glifos, qué nombres y el programa.
fn program(o: &mut Vec<u8>, body: &[u8]) {
    let mut r = Reader(body);
    let limit = r.u32() as usize;
    let names: Vec<&[u8]> = (0..r.u32()).map(|_| r.short()).collect();
    let data = r.0.to_vec();
    match data.get(..4) {
        Some(b"OTTO" | b"ttcf" | b"true" | [0, 1, 0, 0]) => {
            let found = teseo::fonts::truetype::Sfnt::parse(&data).map(|s| s.table(b"CFF ").map(<[u8]>::to_vec));
            match found {
                Err(e) => writeln!(o, "E {e}").unwrap(),
                Ok(None) => o.extend(b"TT\n"),
                Ok(Some(cff)) => compact(o, cff, &names, limit),
            }
        }
        Some([1, 0, ..]) => compact(o, data, &names, limit),
        _ => adobe(o, data, &names, limit),
    }
}

fn compact(o: &mut Vec<u8>, data: Vec<u8>, names: &[&[u8]], limit: usize) {
    let font = match cff::CffFont::parse(data) {
        Ok(font) => font,
        Err(e) => return writeln!(o, "E {e}").unwrap(),
    };
    let n = font.glyph_count();
    writeln!(o, "CFF {n} {} {}", u8::from(font.is_cid()), font.global_subrs.len()).unwrap();
    for i in (0..4).chain(font.global_subrs.len().saturating_sub(1)..font.global_subrs.len() + 1) {
        match font.subr(&font.global_subrs, i) {
            Ok(s) => {
                write!(o, "s {i} ").unwrap();
                digest(o, s);
                o.push(b'\n');
            }
            Err(e) => writeln!(o, "s {i} E {e}").unwrap(),
        }
    }
    for gid in (0..n.min(limit)).chain([n, n + 5, 70000]) {
        write!(o, "g {gid} ").unwrap();
        match font.charstring(gid) {
            Ok(code) => digest(o, code),
            Err(e) => write!(o, "E {e}").unwrap(),
        }
        opt(o, font.local_subrs(gid).map(|s| s.len() as u64));
        let m = font.font_matrix(gid);
        matrix(o, &m);
        write!(o, " {:x} {:x}", font.width(gid, None).to_bits(), font.width(gid, Some(7.25)).to_bits()).unwrap();
        match type2::run(&font, gid, m) {
            Ok(g) => {
                opt(o, g.width.map(f64::to_bits));
                write!(o, " {:x}", (font.width(gid, g.width) * m.a).to_bits()).unwrap();
                path(o, &g.path);
            }
            Err(e) => write!(o, " E {e}").unwrap(),
        }
        o.push(b'\n');
    }
    for code in 0..=255u8 {
        write!(o, "e {code}").unwrap();
        opt(o, font.gid_for_code(code).map(|g| g as u64));
        opt(o, font.gid_for_standard_code(f64::from(code)).map(|g| g as u64));
        o.push(b'\n');
    }
    o.push(b'x');
    for code in [-1.0, -0.0, 0.5, 65.5, 255.9, 256.0, f64::NAN, f64::INFINITY] {
        opt(o, font.gid_for_standard_code(code).map(|g| g as u64));
    }
    o.push(b'\n');
    for (i, name) in names.iter().enumerate() {
        write!(o, "n {i}").unwrap();
        opt(o, font.gid_for_name(name).map(|g| g as u64));
        o.push(b'\n');
    }
    o.push(b'c');
    for cid in (0..600u32).chain([1000, 4095, 20000, 65534, 65535, 65536, 65537, u32::MAX]) {
        opt(o, font.gid_for_cid(cid).map(|g| g as u64));
    }
    o.push(b'\n');
}

fn adobe(o: &mut Vec<u8>, data: Vec<u8>, names: &[&[u8]], limit: usize) {
    let font = match type1::Type1Font::parse(data) {
        Ok(font) => font,
        Err(e) => return writeln!(o, "E {e}").unwrap(),
    };
    let mut n = 0;
    while font.charstring(n).is_ok() {
        n += 1;
    }
    write!(o, "T1 {n} {}", font.subrs.len()).unwrap();
    matrix(o, &font.matrix);
    o.push(b'\n');
    let mut all = Digest::new();
    font.subrs.iter().for_each(|s| all.bytes(s));
    writeln!(o, "s {:016x}", all.0).unwrap();
    for code in 0..=255u8 {
        write!(o, "e {code} ").unwrap();
        match font.name_for_code(code) {
            Some(name) => hex_bytes(o, name),
            None => o.push(b'-'),
        }
        o.push(b'\n');
    }
    for gid in (0..n.min(limit)).chain([n]) {
        write!(o, "g {gid} ").unwrap();
        match font.charstring(gid) {
            Ok(code) => digest(o, code),
            Err(e) => write!(o, "E {e}").unwrap(),
        }
        match type1_cs::run(&font, gid, font.matrix) {
            Ok(g) => {
                write!(o, " {:x}", g.width.to_bits()).unwrap();
                path(o, &g.path);
            }
            Err(e) => write!(o, " E {e}").unwrap(),
        }
        o.push(b'\n');
    }
    for (i, name) in names.iter().enumerate() {
        write!(o, "n {i}").unwrap();
        opt(o, font.gid_for_name(name).map(|g| g as u64));
        o.push(b'\n');
    }
}

fn text(o: &mut Vec<u8>, name: Option<&str>) {
    match name {
        Some(name) => write!(o, " {name}").unwrap(),
        None => o.extend(b" -"),
    }
}

/// Todas las tablas, para cada código y cada nombre.
fn tables(o: &mut Vec<u8>) {
    for sid in 0..400 {
        write!(o, "sid {sid}").unwrap();
        text(o, encoding::standard_string(sid));
        o.push(b'\n');
    }
    for code in 0..=255u8 {
        write!(o, "enc {code}").unwrap();
        text(o, encoding::standard_encoding(code));
        for base in [BaseEncoding::Standard, BaseEncoding::WinAnsi, BaseEncoding::MacRoman] {
            let name = base.glyph_name(code);
            text(o, name);
            if let Some(name) = name {
                opt(o, encoding::name_to_unicode(name).map(u64::from));
                opt(o, encoding::mac_roman_code(name).map(u64::from));
            }
        }
        opt(o, dingbats::unicode(code).map(u64::from));
        write!(o, " {}", dingbats::WIDTHS[usize::from(code)]).unwrap();
        o.push(b'\n');
    }
    let odd = [
        "", ".notdef", "Euro", "nbspace", "uni", "uni0041", "uni00411", "uni004", "uniFFFF", "uni+041", "uni-041", "u", "u0041",
        "u1F600", "u10FFFF", "uFFFFFF", "u+123", "u+", "u123", "u1234567", "uni  41", "uzzzz", "uñññ", "A.sc", "a_b",
        "StandardEncoding", "WinAnsiEncoding", "MacRomanEncoding", "MacExpertEncoding", "germandbls", "zcaron",
    ];
    let names = odd.iter().copied().chain(metrics::NAMES).chain(metrics::SYMBOL.iter().map(|r| r.1));
    for name in names.chain(metrics::DINGBATS.iter().map(|r| r.1)) {
        write!(o, "name {name}").unwrap();
        opt(o, encoding::name_to_unicode(name).map(u64::from));
        opt(o, encoding::mac_roman_code(name).map(u64::from));
        opt(o, BaseEncoding::from_name(name.as_bytes()).map(|e| e as u64));
        opt(o, fonts::dingbat_index(Some(name), 0).map(|r| r as u64));
        opt(o, metrics::NAMES.binary_search(&name).ok().map(|r| r as u64));
        o.push(b'\n');
    }
    for (i, name) in metrics::NAMES.iter().enumerate() {
        writeln!(
            o,
            "afm {i} {name} {} {} {} {} {}",
            metrics::TIMES_ROMAN[i],
            metrics::TIMES_BOLD[i],
            metrics::TIMES_ITALIC[i],
            metrics::TIMES_BOLD_ITALIC[i],
            metrics::HELVETICA_BOLD[i]
        )
        .unwrap();
    }
    for (code, name, width) in metrics::SYMBOL {
        writeln!(o, "sym {code} {name} {width}").unwrap();
    }
    for code in 0..=255u8 {
        write!(o, "ding {code}").unwrap();
        opt(o, fonts::dingbat_index(None, code).map(|r| r as u64));
        o.push(b'\n');
    }
    for (row, (code, name, width)) in metrics::DINGBATS.iter().enumerate() {
        write!(o, "row {row} {code} {name} {width} {:x}", fonts::dingbat_advance(row).to_bits()).unwrap();
        path(o, &fonts::dingbat_outline(row));
        o.push(b'\n');
    }
    standard::dump_tables(o);
}

fn unicode_map(o: &mut Vec<u8>, body: &[u8]) {
    let mut r = Reader(body);
    let codes: Vec<u32> = (0..r.u32()).map(|_| r.u32()).collect();
    let map = tounicode::ToUnicode::parse(r.0);
    for code in codes {
        if let Some(text) = map.get(code) {
            write!(o, "u {code} ").unwrap();
            hex_bytes(o, text.as_bytes());
            o.push(b'\n');
        }
    }
}

fn substitute(o: &mut Vec<u8>, body: &[u8]) {
    let mut r = Reader(body);
    let base = r.short();
    let mut descriptor = Dict::new();
    let mut dict = Dict::new();
    if r.u8() != 0 {
        dict.insert(&b"BaseFont"[..], Obj::Name(base.into()));
    }
    for key in [&b"Flags"[..], b"FontWeight", b"ItalicAngle", b"MissingWidth"] {
        if r.u8() != 0 {
            descriptor.insert(key, Obj::Real(f64::from_bits(r.u64())));
        }
    }
    match r.u8() {
        1 => {
            descriptor.insert(&b"FontStretch"[..], Obj::Name(r.short().into()));
        }
        2 => {
            descriptor.insert(&b"FontStretch"[..], Obj::Int(1));
        }
        _ => {}
    }
    dict.insert(&b"FontDescriptor"[..], Obj::Dict(std::sync::Arc::new(descriptor)));
    let present = r.u8() != 0;
    let encoding = match r.u8() {
        1 => Some(BaseEncoding::Standard),
        2 => Some(BaseEncoding::WinAnsi),
        3 => Some(BaseEncoding::MacRoman),
        _ => None,
    };
    let differences = (0..r.u16()).map(|_| (r.u8(), r.short().into())).collect();
    if r.u8() != 0 {
        dict.insert(&b"FirstChar"[..], Obj::Int(r.u64() as i64));
        let n = r.u16();
        let widths: Vec<Obj> = (0..n).map(|_| Obj::Real(f64::from_bits(r.u64()))).collect();
        dict.insert(&b"Widths"[..], Obj::Array(widths.into()));
    }
    let doc = fonts::stubs::Document {
        substitutes: Default::default(),
        present,
        base: encoding,
        differences,
    };
    standard::dump(o, &doc, &dict);
}

/// Una de las fuentes incluidas: cada carácter, cada glifo pedido y cada nombre.
fn faces(o: &mut Vec<u8>, body: &[u8]) {
    use fonts::included::{Faces, Gid};
    fn gid_text(o: &mut Vec<u8>, gid: Gid) {
        match gid {
            Gid::Main(g) => write!(o, " G{g}").unwrap(),
            Gid::Spare(g) => write!(o, " S{g}").unwrap(),
        }
    }
    fn glyph(o: &mut Vec<u8>, faces: &Faces, gid: Gid) {
        gid_text(o, gid);
        write!(o, " {:x}", faces.advance(gid).to_bits()).unwrap();
        match faces.outline(gid) {
            Ok((p, bold, italic)) => {
                write!(o, " {} {}", u8::from(bold), u8::from(italic)).unwrap();
                path(o, &p);
            }
            Err(e) => write!(o, " E {e}").unwrap(),
        }
    }
    let mut r = Reader(body);
    let which = r.u8();
    let faces = match which {
        0 => Faces::plain(),
        1..5 => Faces::serif((which - 1) & 2 != 0, (which - 1) & 1 != 0),
        5 => Faces::sans_bold(),
        _ => Faces::condensed(which == 7),
    };
    let faces = match faces {
        Ok(faces) => faces,
        Err(e) => return writeln!(o, "E {e}").unwrap(),
    };
    for _ in 0..r.u32() {
        let unicode = r.u32();
        let Some(gid) = faces.by_unicode(unicode) else {
            continue;
        };
        write!(o, "g {unicode}").unwrap();
        glyph(o, &faces, gid);
        o.push(b'\n');
    }
    for _ in 0..r.u16() {
        let gid = r.u16();
        o.extend(b"i");
        glyph(o, &faces, Gid::Main(gid));
        o.push(b'\n');
        o.extend(b"s");
        glyph(o, &faces, Gid::Spare(gid));
        o.push(b'\n');
    }
    for i in 0..r.u16() {
        let name = r.short();
        write!(o, "n {i}").unwrap();
        match faces.by_name(name) {
            Some(gid) => gid_text(o, gid),
            None => o.extend(b" -"),
        }
        o.push(b'\n');
    }
}

/// Para medir: lee el programa una vez y saca todos sus contornos `reps` veces.
fn bench(o: &mut Vec<u8>, body: &[u8]) {
    let mut r = Reader(body);
    let reps = r.u32();
    let data = r.0.to_vec();
    let (mut points, mut failed) = (0usize, 0usize);
    if data.starts_with(&[1, 0]) {
        let font = cff::CffFont::parse(data).unwrap();
        for _ in 0..reps {
            for gid in 0..font.glyph_count() {
                match type2::run(&font, gid, font.font_matrix(gid)) {
                    Ok(g) => points += g.path.points.len(),
                    Err(_) => failed += 1,
                }
            }
        }
    } else {
        let font = type1::Type1Font::parse(data).unwrap();
        for _ in 0..reps {
            for gid in 0..usize::MAX {
                if font.charstring(gid).is_err() {
                    break;
                }
                match type1_cs::run(&font, gid, font.matrix) {
                    Ok(g) => points += g.path.points.len(),
                    Err(_) => failed += 1,
                }
            }
        }
    }
    writeln!(o, "B {points} {failed}").unwrap();
}

pub fn cases(file: &str) {
    let data = std::fs::read(file).unwrap();
    let mut r = Reader(&data);
    let mut out = std::io::stdout();
    let mut index = 0;
    while !r.0.is_empty() {
        let kind = r.u8();
        let n = r.u32() as usize;
        let body = r.take(n);
        let mut o = Vec::new();
        writeln!(o, "#{index} {}", kind as char).unwrap();
        match kind {
            b'F' => program(&mut o, body),
            b'T' => tables(&mut o),
            b'U' => unicode_map(&mut o, body),
            b'S' => substitute(&mut o, body),
            b'G' => faces(&mut o, body),
            b'B' => bench(&mut o, body),
            _ => panic!("clase desconocida"),
        }
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        index += 1;
    }
}
