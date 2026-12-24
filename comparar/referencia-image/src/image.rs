//! `referencia image CASOS`: la misma salida que `comparar image CASOS`, sacada de la versión en Rust. `image.py`
//! escribe los casos, uno por línea:
//!
//! - `colors RUTA`: cada espacio de color del PDF, evaluado sobre una rejilla, y qué objetos son retículas.
//! - `images MAXPIX TOPE RUTA`: cada XObject de imagen por cada conversor. Las de más de `MAXPIX` píxeles y las que
//!   pasen de `TOPE` píxeles por fichero se saltan (`skip`).
//! - `soft RUTA`: cada `/SMask` de estado gráfico, con las tablas compartidas en el fichero.
//! - `optional RUTA`: el contenido opcional.
//! - `state SEMILLA`: las funciones del estado gráfico.
use std::hash::{Hash, Hasher};
use std::io::Write;

use crate::color::Space;
use crate::content::image_budget::Shrink;
use crate::content::optional::{MarkedContent, OptionalContent, is_declared};
use crate::content::resources::{
    ImageInput, SoftMaskAction, as_integer, get_optional, image_size, parse_image_source,
    parse_interpolate,
};
use crate::content::soft_mask::{TransferTables, parse_soft_mask};
use crate::content::state::*;
use crate::content::{image_mask, jpx_image, meshes, pixels, stencil};
use crate::document::Document;
use crate::error::Error;
use crate::geom::Matrix;
use crate::scene::*;
use crate::syntax::{Dict, Obj, ObjRef};

/// Objetos que se miran de un fichero como mucho.
const MOST_OBJECTS: usize = 20000;
/// Espacios de color por fichero como mucho.
const MOST_SPACES: usize = 120;

const VALUES: [f64; 20] = [
    0.0, 1.0, 0.5, 0.25, 0.75, -0.0, -1.0, 2.0, 100.0, 255.0, -128.0, 127.5, 0.001, 0.999,
    f64::NAN, f64::INFINITY, f64::NEG_INFINITY, 1e300, -1e300, 37.5,
];

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
    fn value(&mut self) -> f64 {
        // La mitad de las veces, un valor de la lista; si no, uno cualquiera de [0, 1].
        if self.next() & 1 == 0 {
            VALUES[self.below(VALUES.len() as u64) as usize]
        } else {
            self.below(1001) as f64 / 1000.0
        }
    }
}

fn fnv(data: &[u8]) -> u64 {
    data.iter().fold(0xcbf2_9ce4_8422_2325, |h, &b| (h ^ u64::from(b)).wrapping_mul(0x100_0000_01b3))
}

type Out = Vec<u8>;

fn failed(o: &mut Out, e: Error) {
    write!(o, " E {e}").unwrap();
}

fn bytes(o: &mut Out, data: &[u8]) {
    write!(o, " {} {}", data.len(), fnv(data)).unwrap();
}

fn rgb(o: &mut Out, found: Result<Option<[f32; 3]>, Error>) {
    match found {
        Ok(Some(v)) => write!(o, " {:x},{:x},{:x}", v[0].to_bits(), v[1].to_bits(), v[2].to_bits()).unwrap(),
        Ok(None) => o.extend_from_slice(b" n"),
        Err(e) => failed(o, e),
    }
}

fn color_value(o: &mut Out, v: ColorValue) {
    match v.key() {
        ColorValueKey::Rgb(c) => write!(o, " R{},{},{}", c[0], c[1], c[2]).unwrap(),
        ColorValueKey::Pattern { .. } => o.extend_from_slice(b" P"),
        ColorValueKey::UnsetPattern => o.extend_from_slice(b" U"),
        ColorValueKey::Invisible => o.extend_from_slice(b" I"),
    }
}

fn space_case(o: &mut Out, doc: &Document, raw: &Obj) {
    o.extend_from_slice(b"s");
    let space = match Space::parse(doc, raw) {
        Ok(space) => space,
        Err(e) => {
            failed(o, e);
            o.push(b'\n');
            return;
        }
    };
    let kind = match space {
        Space::Gray => 0,
        Space::Rgb => 1,
        Space::Cmyk => 2,
        Space::Lab(_) => 3,
        Space::Indexed(_) => 4,
        Space::Tint(_) => 5,
        Space::Calibrated(_) => 6,
    };
    let n = space.components();
    write!(o, " k{kind} n{n} b").unwrap();
    for i in 0..n.min(32) {
        let (a, b) = space.bounds(i);
        write!(o, " {}:{}", a.to_bits(), b.to_bits()).unwrap();
        for bits in [1u32, 8, 12, 16] {
            let (a, b) = space.default_decode(i, bits);
            write!(o, " {}:{}", a.to_bits(), b.to_bits()).unwrap();
        }
    }
    let initial = space.initial();
    write!(o, " i{}", initial.len()).unwrap();
    for v in &initial {
        write!(o, " {}", v.to_bits()).unwrap();
    }
    let mut rng = Rng(0x9e37_79b9_7f4a_7c15);
    o.extend_from_slice(b" g");
    for g in 0..48usize {
        // La última pasa un componente de más.
        let extra = usize::from(g == 47);
        let values: Vec<f64> = (0..n + extra).map(|_| rng.value()).collect();
        rgb(o, space.to_rgb(&values));
    }
    o.extend_from_slice(b" c");
    let shared = ColorSpace::Special(SharedSpace(std::sync::Arc::new(space)));
    match shared.initial_color() {
        Ok(v) => color_value(o, v),
        Err(e) => failed(o, e),
    }
    o.push(b'\n');
}

/// Hijos directos de un objeto, sin seguir referencias.
fn entries(obj: &Obj) -> Option<&Dict> {
    match obj {
        Obj::Dict(d) => Some(d),
        Obj::Stream(s) => Some(&s.dict),
        _ => None,
    }
}

fn is_space_name(obj: Option<&Obj>) -> bool {
    matches!(
        obj.and_then(Obj::as_name),
        Some(b"ICCBased" | b"CalGray" | b"CalRGB" | b"Lab" | b"Indexed" | b"Separation" | b"DeviceN" | b"Pattern")
    )
}

fn colour_walk(o: &mut Out, doc: &Document, obj: &Obj, depth: u32, found: &mut usize) {
    if depth > 6 || *found >= MOST_SPACES {
        return;
    }
    if let Some(dict) = entries(obj) {
        for (key, value) in dict.iter() {
            if key == b"ColorSpace" || key == b"CS" {
                match doc.deref(value) {
                    Ok(Obj::Dict(named)) => {
                        for (_, one) in named.iter() {
                            *found += 1;
                            space_case(o, doc, one);
                        }
                    }
                    _ => {
                        *found += 1;
                        space_case(o, doc, value);
                    }
                }
            }
            colour_walk(o, doc, value, depth + 1, found);
        }
    } else if let Obj::Array(items) = obj {
        if is_space_name(items.first()) {
            *found += 1;
            space_case(o, doc, obj);
        }
        for item in items.iter() {
            colour_walk(o, doc, item, depth + 1, found);
        }
    }
}

fn objects(o: &mut Out, doc: &Document) -> Vec<(u32, Obj)> {
    let mut out = Vec::new();
    for num in 1..doc.object_count().min(MOST_OBJECTS) as u32 {
        match doc.resolve(ObjRef { num, r#gen: 0 }) {
            Ok(obj) => out.push((num, obj)),
            Err(e) => {
                write!(o, "R {num}").unwrap();
                failed(o, e);
                o.push(b'\n');
            }
        }
    }
    out
}

fn colors(o: &mut Out, doc: &Document) {
    let mut found = 0;
    for (num, obj) in objects(o, doc) {
        colour_walk(o, doc, &obj, 0, &mut found);
        if meshes::is_lattice(doc, &obj) {
            writeln!(o, "L {num}").unwrap();
        }
    }
}

// Imágenes.

fn alpha(o: &mut Out, a: &ImageAlpha) {
    write!(
        o,
        " A {}x{} {} {}",
        a.width,
        a.height,
        u8::from(a.interpolate),
        u8::from(a.replaces_soft_mask)
    )
    .unwrap();
    bytes(o, &a.data);
}

fn data(o: &mut Out, d: &ImageData) {
    match d {
        ImageData::Rgb(v) => {
            o.extend_from_slice(b" R");
            bytes(o, v);
        }
        ImageData::Masked { rgb, alpha: a } => {
            o.extend_from_slice(b" M");
            bytes(o, rgb);
            alpha(o, a);
        }
        _ => o.extend_from_slice(b" ?"),
    }
}

fn source(o: &mut Out, found: Result<ImageSource, Error>) {
    match found {
        Ok(s) => {
            write!(o, " {}x{} {}", s.width, s.height, u8::from(s.interpolate)).unwrap();
            data(o, &s.data);
        }
        Err(e) => failed(o, e),
    }
}

/// Las reducciones que se prueban con una imagen de `size`.
fn shrinks(size: (u32, u32), huge: bool) -> Vec<Option<Shrink>> {
    let (w, h) = (f64::from(size.0), f64::from(size.1));
    let shared = Shrink {
        shared: Some((w / 4.0, h / 4.0)),
        ..Shrink::new((w / 3.0, h / 5.0), 1.0)
    };
    let small = Some(Shrink::new((w / 8.0 + 1.0, h / 8.0 + 1.0), 1.0));
    if huge {
        return vec![None, small];
    }
    vec![None, small, Some(Shrink::new((1.5, 2.5), 1.0)), Some(shared)]
}

fn coarse_shrinks(size: (u32, u32)) -> Vec<Option<Shrink>> {
    let (w, h) = (f64::from(size.0), f64::from(size.1));
    let drawn = (w / 10.0, h / 10.0);
    let coarse = Shrink { coarse: true, ..Shrink::new(drawn, 1.0) };
    let fitting = Shrink { coarse: true, ..Shrink::unbudgeted(drawn) };
    let harder = Shrink { coarse: true, ..Shrink::new(drawn, 0.3) };
    vec![None, Some(coarse), Some(fitting), Some(harder)]
}

fn step<T: std::fmt::Display>(o: &mut Out, label: &str, found: Result<T, Error>) {
    write!(o, " {label}").unwrap();
    match found {
        Ok(v) => write!(o, "={v}").unwrap(),
        Err(e) => failed(o, e),
    }
}

fn pair(v: (u32, u32)) -> String {
    format!("{}x{}", v.0, v.1)
}

fn jpx_case(o: &mut Out, doc: &Document, dict: &Dict, input: &ImageInput<'_>, size: (u32, u32), huge: bool) {
    step(o, "smid", jpx_image::mask_in_data(doc, dict));
    step(o, "own", jpx_image::own_opacity(doc, dict, input));
    let interpolate = parse_interpolate(doc, dict).unwrap_or(false);
    for (i, shrink) in coarse_shrinks(size).into_iter().enumerate() {
        if huge && i == 2 {
            break;
        }
        step(o, "stored", jpx_image::stored_size(doc, dict, input, shrink).map(pair));
        o.extend_from_slice(b" image");
        source(o, jpx_image::image(doc, dict, input, interpolate, shrink, &Default::default()));
    }
    for target in [None, Some((size.0 / 3 + 1, size.1 / 3 + 1))] {
        o.extend_from_slice(b" mask");
        match jpx_image::mask(doc, dict, input, target) {
            Ok((found, plane)) => {
                write!(o, " {}x{}", found.0, found.1).unwrap();
                bytes(o, &plane);
            }
            Err(e) => failed(o, e),
        }
    }
}

fn stencil_case(o: &mut Out, doc: &Document, dict: &Dict, stream: &crate::syntax::Stream) {
    step(o, "stencil", stencil::size(doc, dict).map(|s| format!("{}x{}", s.0, s.1)));
    step(o, "bit", stencil::painted_bit(doc, dict));
    o.extend_from_slice(b" path");
    match stencil::stream_samples(doc, stream) {
        Ok(samples) => {
            bytes(o, &samples);
            match stencil::path(doc, dict, &samples) {
                Ok(builder) => builder_case(o, &builder),
                Err(e) => failed(o, e),
            }
            if let Ok((w, h)) = stencil::size(doc, dict) {
                let painted = stencil::painted_bit(doc, dict).unwrap_or(false);
                if w * h <= 1 << 22 {
                    match stencil::rectangles(&samples, (w, h), painted, 5) {
                        Some((builder, n)) => {
                            write!(o, " few {n}").unwrap();
                            builder_case(o, &builder);
                        }
                        None => o.extend_from_slice(b" many"),
                    }
                }
            }
        }
        Err(e) => failed(o, e),
    }
}

fn builder_case(o: &mut Out, builder: &PathBuilder) {
    bytes(o, &builder.verbs);
    let points: Vec<u8> = builder
        .points
        .iter()
        .flat_map(|p| [p.x.to_bits().to_le_bytes(), p.y.to_bits().to_le_bytes()].concat())
        .collect();
    bytes(o, &points);
}

fn weights(o: &mut Out, w: &image_mask::Weights, size: (u32, u32)) {
    let (across, down) = (size.0 as usize, size.1 as usize);
    let mut out = Vec::new();
    for y in (0..down).step_by(down / 64 + 1) {
        let row = w.row(y, (across, down));
        out.extend((0..across).step_by(across / 512 + 1).map(|x| row.at(x)));
    }
    bytes(o, &out);
}

fn whole_case(o: &mut Out, doc: &Document, dict: &Dict, stream: &crate::syntax::Stream, shrinks: Vec<Option<Shrink>>) {
    if !matches!(get_optional(doc, dict, b"SMask"), Ok(Some(Obj::Stream(_)))) {
        return;
    }
    let matte = image_size(doc, dict).and_then(|size| image_mask::matte::applies(doc, dict, size));
    step(o, "matte", matte);
    for shrink in shrinks {
        o.extend_from_slice(b" whole");
        source(o, parse_image_source(doc, dict, ImageInput::Stream(stream), shrink));
    }
}

fn plain_case(o: &mut Out, doc: &Document, dict: &Dict, stream: &crate::syntax::Stream, size: (u32, u32), huge: bool) {
    let input = &ImageInput::Stream(stream);
    let bits = match get_optional(doc, dict, b"BitsPerComponent") {
        Ok(Some(v)) => match as_integer(&v, "BitsPerComponent") {
            Ok(v) => v,
            Err(e) => {
                failed(o, e);
                8
            }
        },
        Ok(None) => 8,
        Err(e) => {
            failed(o, e);
            8
        }
    };
    step(o, "dct", pixels::is_dct(doc, dict));
    for shrink in shrinks(size, huge) {
        o.extend_from_slice(b" |");
        let target = shrink.and_then(|s| s.target(size));
        if let Some(t) = target {
            write!(o, " to {}", pair(t)).unwrap();
        }
        let mask = image_mask::parse(doc, dict, input, (size, bits), shrink);
        let mut kept = None;
        match mask {
            Ok(Some(a)) => {
                alpha(o, &a);
                kept = Some(a);
            }
            Ok(None) => o.extend_from_slice(b" none"),
            Err(e) => {
                failed(o, e);
                continue;
            }
        }
        let mut found = None;
        if target.is_some() && kept.is_some() {
            match image_mask::weights(doc, dict, input, (size, bits), &Default::default()) {
                Ok(Some(w)) => {
                    o.extend_from_slice(b" w");
                    weights(o, &w, size);
                    found = Some(w);
                }
                Ok(None) => o.extend_from_slice(b" now"),
                Err(e) => {
                    failed(o, e);
                    continue;
                }
            }
        }
        match pixels::decode_image(doc, dict, input, (size, bits, target), found) {
            Ok(d) => data(o, &d),
            Err(e) => failed(o, e),
        }
    }
    // Con `/SMask`, la lectura entera: ahí se deshace el `/Matte` y se reduce después.
    whole_case(o, doc, dict, stream, shrinks(size, huge));
    o.extend_from_slice(b" jpeg");
    match pixels::jpeg_size(doc, dict, input) {
        Ok(Some((w, h))) => write!(o, "={w}x{h}").unwrap(),
        Ok(None) => o.extend_from_slice(b"=no"),
        Err(e) => failed(o, e),
    }
    o.extend_from_slice(b" plane");
    match pixels::decode_plane(doc, dict, input, (size, bits, None), 1) {
        Ok(plane) => bytes(o, &plane),
        Err(e) => failed(o, e),
    }
}

fn images(o: &mut Out, doc: &Document, most: u64, mut room: u64, flush: &mut dyn FnMut(&mut Out)) {
    for (num, obj) in objects(o, doc) {
        let Obj::Stream(stream) = &obj else { continue };
        let dict = &stream.dict;
        let kind = dict.get(b"Subtype").and_then(|v| doc.deref(v).ok());
        if kind.as_ref().and_then(Obj::as_name) != Some(b"Image") {
            continue;
        }
        write!(o, "img {num}").unwrap();
        let input = ImageInput::Stream(stream);
        let size = match image_size(doc, dict) {
            Ok(size) => size,
            Err(e) => {
                failed(o, e);
                o.push(b'\n');
                continue;
            }
        };
        let total = u64::from(size.0) * u64::from(size.1);
        write!(o, " {}", pair(size)).unwrap();
        step(o, "interpolate", parse_interpolate(doc, dict));
        let stencil = stencil::is_mask(doc, dict);
        // Una plantilla se mira entera aunque sea grande: lo que se compara es su trazado.
        if total > most || total > room {
            o.extend_from_slice(b" skip\n");
            continue;
        }
        room -= total;
        flush(o);
        let huge = total > 1 << 18;
        match jpx_image::is_jpx(doc, dict) {
            Ok(true) => {
                jpx_case(o, doc, dict, &input, size, huge);
                whole_case(o, doc, dict, stream, coarse_shrinks(size));
            }
            Ok(false) => match stencil {
                Ok(true) => stencil_case(o, doc, dict, stream),
                Ok(false) => plain_case(o, doc, dict, stream, size, huge),
                Err(e) => failed(o, e),
            },
            Err(e) => failed(o, e),
        }
        o.push(b'\n');
        flush(o);
    }
}

// Máscaras del estado gráfico.

fn soft_case(o: &mut Out, doc: &Document, obj: &Obj, tables: &mut TransferTables) {
    o.extend_from_slice(b"m");
    match parse_soft_mask(doc, obj, tables) {
        Ok(SoftMaskAction::None) => o.extend_from_slice(b" none"),
        Ok(SoftMaskAction::Broken) => o.extend_from_slice(b" broken"),
        Ok(SoftMaskAction::Mask { form, params }) => {
            write!(o, " form {}.{}", form.num, form.r#gen).unwrap();
            match params {
                None => o.extend_from_slice(b" plain"),
                Some(p) => {
                    write!(o, " out {}", p.outside().to_bits()).unwrap();
                    rgb(o, Ok(p.seed(true)));
                    rgb(o, Ok(p.seed(false)));
                    let mut values = Vec::new();
                    for i in 0..4096u32 {
                        let v = i as f32 / 4095.0;
                        values.extend_from_slice(&p.value([v, v, v], v).to_bits().to_le_bytes());
                        values.extend_from_slice(&p.value([v, 1.0 - v, 0.3], 1.0 - v).to_bits().to_le_bytes());
                    }
                    bytes(o, &values);
                }
            }
        }
        Err(e) => failed(o, e),
    }
    o.push(b'\n');
}

fn soft_walk(o: &mut Out, doc: &Document, obj: &Obj, depth: u32, tables: &mut TransferTables) {
    if depth > 6 {
        return;
    }
    if let Some(dict) = entries(obj) {
        if dict.get(b"S").is_some() && dict.get(b"G").is_some() {
            soft_case(o, doc, obj, tables);
        }
        for (key, value) in dict.iter() {
            if key == b"SMask" && !matches!(doc.deref(value), Ok(Obj::Stream(_)) | Ok(Obj::Dict(_))) {
                soft_case(o, doc, value, tables);
            }
            soft_walk(o, doc, value, depth + 1, tables);
        }
    } else if let Obj::Array(items) = obj {
        for item in items.iter() {
            soft_walk(o, doc, item, depth + 1, tables);
        }
    }
}

fn soft(o: &mut Out, doc: &Document) {
    let mut tables = TransferTables::default();
    for (_, obj) in objects(o, doc) {
        soft_walk(o, doc, &obj, 0, &mut tables);
    }
}

// Contenido opcional.

fn optional_walk(o: &mut Out, doc: &Document, content: &OptionalContent, obj: &Obj, depth: u32) {
    if depth > 6 {
        return;
    }
    if let Some(dict) = entries(obj) {
        for (key, value) in dict.iter() {
            if key == b"OC" {
                writeln!(o, "oc {}", content.is_hidden(doc, value)).unwrap();
            }
            if key == b"Properties"
                && let Ok(Obj::Dict(named)) = doc.deref(value)
            {
                for (_, one) in named.iter() {
                    writeln!(o, "p {}", content.is_hidden(doc, one)).unwrap();
                }
            }
            optional_walk(o, doc, content, value, depth + 1);
        }
    } else if let Obj::Array(items) = obj {
        for item in items.iter() {
            optional_walk(o, doc, content, item, depth + 1);
        }
    }
}

fn optional(o: &mut Out, doc: &Document) {
    writeln!(o, "declared {}", is_declared(doc)).unwrap();
    let content = OptionalContent::load(doc);
    for (num, obj) in objects(o, doc) {
        if content.is_hidden(doc, &Obj::Ref(ObjRef { num, r#gen: 0 })) {
            writeln!(o, "h {num}").unwrap();
        }
        if content.is_hidden(doc, &obj) {
            writeln!(o, "d {num}").unwrap();
        }
        optional_walk(o, doc, &content, &obj, 0);
    }
}

// Estado gráfico.

fn single(rng: &mut Rng) -> f32 {
    rng.value() as f32
}

fn state(o: &mut Out, seed: u64) {
    let mut rng = Rng(seed | 1);
    let spaces = [DeviceSpace::Gray, DeviceSpace::Rgb, DeviceSpace::Cmyk];
    for space in spaces {
        write!(o, "dev {}", space.components()).unwrap();
        rgb(o, Ok(Some(space.initial_rgb())));
        for _ in 0..40 {
            let v = [single(&mut rng), single(&mut rng), single(&mut rng), single(&mut rng)];
            rgb(o, Ok(Some(space.to_rgb(&v))));
        }
        o.push(b'\n');
    }
    for _ in 0..200 {
        let v = rng.value();
        let m = Matrix { a: rng.value(), b: rng.value(), c: rng.value(), d: v, e: rng.value(), f: rng.value() };
        write!(o, "u {} m", clamp_unit(v).to_bits()).unwrap();
        for bits in matrix_bits(m) {
            write!(o, " {bits}").unwrap();
        }
        o.push(b'\n');
    }
    let names: [&[u8]; 20] = [
        b"Normal", b"Compatible", b"Multiply", b"Screen", b"Overlay", b"Darken", b"Lighten", b"ColorDodge",
        b"ColorBurn", b"HardLight", b"SoftLight", b"Difference", b"Exclusion", b"Hue", b"Saturation", b"Color",
        b"Luminosity", b"normal", b"", b"Multiplyx",
    ];
    for name in names {
        match parse_blend_name(name) {
            Some(blend) => writeln!(o, "b {}", blend_code(blend)).unwrap(),
            None => o.extend_from_slice(b"b -\n"),
        }
    }
    for n in [-9223372036854775808i64, -3, -1, 0, 1, 2, 3, 4, 256, 9223372036854775807] {
        match parse_line_cap(n) {
            Ok(cap) => write!(o, "cap {}", line_cap_code(cap)).unwrap(),
            Err(e) => failed(o, e),
        }
        match parse_line_join(n) {
            Ok(join) => write!(o, " join {}", line_join_code(join)).unwrap(),
            Err(e) => failed(o, e),
        }
        o.push(b'\n');
    }
    let default = GraphicsState::default();
    let s = default.scene_state();
    let t = default.stroke_style();
    writeln!(
        o,
        "default {} {} {} {} {} {} {} {} {}",
        blend_code(s.blend),
        s.fill_alpha.to_bits(),
        s.stroke_alpha.to_bits(),
        t.width.to_bits(),
        line_cap_code(t.cap),
        line_join_code(t.join),
        t.miter_limit.to_bits(),
        t.dash.len(),
        t.dash_phase.to_bits()
    )
    .unwrap();
    for device in spaces {
        o.extend_from_slice(b"init");
        for space in [ColorSpace::Device(device), ColorSpace::Pattern(Some(device)), ColorSpace::Pattern(None)] {
            match space.initial_color() {
                Ok(v) => color_value(o, v),
                Err(e) => failed(o, e),
            }
        }
        o.push(b'\n');
    }
    // Claves de color: igualdad de valores y de claves por parejas.
    let mut values = Vec::new();
    for i in 0..24u64 {
        let pick = |rng: &mut Rng| [0.0f32, -0.0, 1.0, f32::NAN][rng.below(4) as usize];
        let rgb_value = [pick(&mut rng), pick(&mut rng), 1.0];
        let color = (rng.below(2) == 0).then(|| PatternColor { rgb: rgb_value, space: spaces[rng.below(3) as usize] });
        values.push(match i % 4 {
            0 => ColorValue::from_tint(Some(rgb_value)),
            1 => ColorValue::Pattern { def: PatternDefId(rng.below(2) as u32), color },
            2 => ColorValue::from_tint(None),
            _ => ColorValue::UnsetPattern,
        });
    }
    for a in &values {
        o.extend_from_slice(b"eq ");
        for b in &values {
            let same = u8::from(a == b) + 2 * u8::from(a.key() == b.key());
            write!(o, "{same}").unwrap();
        }
        color_value(o, *a);
        o.push(b'\n');
    }
    // Claves de trazo: el hash con `WordHasher` y la igualdad.
    let mut keys = Vec::new();
    for i in 0..300u64 {
        let length = if i < 20 { i / 2 } else { rng.below(12) };
        let dash: Vec<f64> = (0..length).map(|_| [0.0, 1.0, -0.0, 2.5, f64::NAN][rng.below(5) as usize]).collect();
        let style = StrokeStyle {
            width: [1.0, 2.0, rng.value()][rng.below(3) as usize],
            cap: [LineCap::Butt, LineCap::Round, LineCap::Square][rng.below(3) as usize],
            join: [LineJoin::Miter, LineJoin::Round, LineJoin::Bevel][rng.below(3) as usize],
            miter_limit: [10.0, 4.0][rng.below(2) as usize],
            dash,
            dash_phase: [0.0, 3.0][rng.below(2) as usize],
        };
        let key = stroke_key(&style);
        let mut hasher = WordHasher::default();
        key.hash(&mut hasher);
        let repeats = keys.iter().filter(|k| **k == key).count();
        writeln!(o, "k {} {repeats}", hasher.finish()).unwrap();
        keys.push(key);
    }
    let mut hasher = WordHasher::default();
    let text: Vec<u8> = (0..37).collect();
    for n in [0, 1, 7, 8, 9, 16, 37] {
        hasher.write(&text[..n]);
        hasher.write_u8(n as u8);
        writeln!(o, "w {}", hasher.finish()).unwrap();
    }
    // Secuencias marcadas.
    for _ in 0..20 {
        let mut marks = MarkedContent::default();
        o.extend_from_slice(b"mc ");
        for _ in 0..40 {
            match rng.below(3) {
                0 => marks.begin(false),
                1 => marks.begin(rng.below(3) == 0),
                _ => marks.end(),
            }
            write!(o, "{}", u8::from(marks.hidden())).unwrap();
        }
        o.push(b'\n');
    }
}

fn case(o: &mut Out, line: &str, flush: &mut dyn FnMut(&mut Out)) {
    let (mode, rest) = line.split_once(' ').unwrap_or((line, ""));
    if mode == "state" {
        state(o, rest.parse().unwrap_or(1));
        return;
    }
    let mut rest = rest;
    let mut limits = [0u64; 2];
    if mode == "images" {
        for slot in &mut limits {
            let (number, tail) = rest.split_once(' ').unwrap_or((rest, ""));
            *slot = number.parse().unwrap_or(0);
            rest = tail;
        }
    }
    let doc = match std::fs::read(rest).map_err(|_| Error::Invalid("sin fichero".into())).and_then(Document::from_bytes) {
        Ok(doc) => doc,
        Err(e) => {
            failed(o, e);
            o.push(b'\n');
            return;
        }
    };
    match mode {
        "colors" => colors(o, &doc),
        "images" => images(o, &doc, limits[0], limits[1], flush),
        "soft" => soft(o, &doc),
        "optional" => optional(o, &doc),
        _ => {}
    }
}

pub fn main() {
    let path = std::env::args().nth(1).expect("falta el fichero de casos");
    let cases = std::fs::read_to_string(path).unwrap();
    let mut flush = |o: &mut Out| {
        std::io::stdout().write_all(o).unwrap();
        std::io::stdout().flush().unwrap();
        o.clear();
    };
    let mut o = Vec::new();
    for line in cases.lines() {
        writeln!(o, "== {line}").unwrap();
        flush(&mut o);
        case(&mut o, line, &mut flush);
        flush(&mut o);
    }
}
