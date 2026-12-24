//! Escenas de imágenes Flate para `stream_image`: `img SEMILLA` se dibuja, `mat SEMILLA` compara lo que da
//! `materialize_within` con topes pequeños y `big N` pasa de los topes de verdad.

use std::sync::Arc;
use super::gen_scene::Case;
use crate::filters::Predictor;
use crate::geom::{Matrix, Rect};
use crate::scene::*;
use crate::soft_mask::MaskParams;
use crate::source::Source;
use crate::syntax::{Dict, Obj};
use crate::view::View;

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        x
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n.max(1)
    }
    fn chance(&mut self, one_in: u64) -> bool {
        self.below(one_in) == 0
    }
    fn unit(&mut self) -> f64 {
        (self.next() >> 11) as f64 / (1u64 << 53) as f64
    }
    fn between(&mut self, a: f64, b: f64) -> f64 {
        a + self.unit() * (b - a)
    }
}

/// Deflate con los códigos fijos, o en bloques sin comprimir.
struct Bits {
    out: Vec<u8>,
    bits: u32,
    count: u32,
    s1: u32,
    s2: u32,
}

impl Bits {
    fn new() -> Self {
        Self { out: vec![0x78, 0x01], bits: 0, count: 0, s1: 1, s2: 0 }
    }
    fn put(&mut self, value: u32, n: u32) {
        self.bits |= value << self.count;
        self.count += n;
        while self.count >= 8 {
            self.out.push(self.bits as u8);
            self.bits >>= 8;
            self.count -= 8;
        }
    }
    fn code(&mut self, value: u32, n: u32) {
        self.put(value.reverse_bits() >> (32 - n), n);
    }
    fn sum(&mut self, byte: u8) {
        self.s1 = (self.s1 + u32::from(byte)) % 65521;
        self.s2 = (self.s2 + self.s1) % 65521;
    }
    fn literal(&mut self, byte: u8) {
        if byte < 144 {
            self.code(0x30 + u32::from(byte), 8);
        } else {
            self.code(0x190 + u32::from(byte) - 144, 9);
        }
        self.sum(byte);
    }
    fn finish(mut self) -> Vec<u8> {
        if self.count > 0 {
            self.put(0, 8 - self.count);
        }
        let adler = (self.s2 << 16) | self.s1;
        self.out.extend_from_slice(&adler.to_be_bytes());
        self.out
    }
}

/// `total` bytes que repiten `period`, comprimidos con coincidencias: así una imagen enorme pesa poco.
fn zlib_periodic(period: &[u8], total: usize) -> Vec<u8> {
    const BASES: [(u32, u32); 30] = [
        (1, 0), (2, 0), (3, 0), (4, 0), (5, 1), (7, 1), (9, 2), (13, 2), (17, 3), (25, 3), (33, 4), (49, 4), (65, 5), (97, 5),
        (129, 6), (193, 6), (257, 7), (385, 7), (513, 8), (769, 8), (1025, 9), (1537, 9), (2049, 10), (3073, 10), (4097, 11),
        (6145, 11), (8193, 12), (12289, 12), (16385, 13), (24577, 13),
    ];
    let mut z = Bits::new();
    z.put(1, 1);
    z.put(1, 2);
    let n = period.len();
    let code = BASES.iter().rposition(|&(base, _)| base as usize <= n).unwrap();
    let mut at = 0;
    while at < total.min(n) {
        z.literal(period[at]);
        at += 1;
    }
    while total - at >= 258 {
        z.code(0xC5, 8);
        z.code(code as u32, 5);
        z.put(n as u32 - BASES[code].0, BASES[code].1);
        for i in 0..258 {
            z.sum(period[(at + i) % n]);
        }
        at += 258;
    }
    while at < total {
        z.literal(period[at % n]);
        at += 1;
    }
    z.code(0, 7);
    z.finish()
}

fn zlib_stored(data: &[u8]) -> Vec<u8> {
    let mut z = Bits::new();
    let mut chunks = data.chunks(65535).peekable();
    if data.is_empty() {
        z.out.extend_from_slice(&[1, 0, 0, 255, 255]);
    }
    while let Some(chunk) = chunks.next() {
        z.out.push(u8::from(chunks.peek().is_none()));
        z.out.extend_from_slice(&(chunk.len() as u16).to_le_bytes());
        z.out.extend_from_slice(&(!(chunk.len() as u16)).to_le_bytes());
        z.out.extend_from_slice(chunk);
        for &b in chunk {
            z.sum(b);
        }
    }
    z.finish()
}

fn zlib_literals(data: &[u8]) -> Vec<u8> {
    let mut z = Bits::new();
    z.put(1, 1);
    z.put(1, 2);
    for &b in data {
        z.literal(b);
    }
    z.code(0, 7);
    z.finish()
}

/// Bytes parecidos a una foto o puro ruido, según `smooth`.
fn content(rng: &mut Rng, len: usize, width: usize) -> Vec<u8> {
    let smooth = !rng.chance(3);
    let (a, b) = (rng.below(7) as usize + 1, rng.below(5) as usize + 1);
    (0..len)
        .map(|i| {
            if smooth {
                let (x, y) = (i / 3 % width.max(1), i / 3 / width.max(1));
                ((x * a + y * b + (i % 3) * 71) % 256) as u8
            } else {
                (rng.next() >> 24) as u8
            }
        })
        .collect()
}

fn predictor(png: bool, colors: i64, bits: i64, columns: i64) -> Option<Predictor> {
    let mut parms = Dict::new();
    parms.insert(&b"Predictor"[..], Obj::Int(if png { 15 } else { 2 }));
    parms.insert(&b"Colors"[..], Obj::Int(colors));
    parms.insert(&b"BitsPerComponent"[..], Obj::Int(bits));
    parms.insert(&b"Columns"[..], Obj::Int(columns));
    Predictor::parse(&parms).ok().flatten()
}

/// Una imagen Flate, quizá con predictor y quizá estropeada.
fn flate(rng: &mut Rng, width: u32, height: u32, plain: bool, damaged: bool) -> ImageSource {
    let expected = width as usize * height as usize * 3;
    let mut chosen = None;
    let mut decoded = content(rng, expected, width as usize);
    if !plain && rng.chance(3) && expected > 0 {
        let png = !rng.chance(3);
        let (colors, bits) = match rng.below(5) {
            0 => (1, 8),
            1 => (3, 16),
            2 => (4, 4),
            3 => (3, 1),
            _ => (3, 8),
        };
        let columns = if rng.chance(3) { 1 + rng.below(40) as i64 } else { i64::from(width) };
        chosen = predictor(png, colors, bits, columns);
        if png && chosen.is_some() {
            // Cada fila lleva delante su filtro; alguna vez, uno que no existe.
            let row = (columns as usize * colors as usize * bits as usize).div_ceil(8);
            let mut tagged = Vec::new();
            for (y, chunk) in decoded.chunks(row).enumerate() {
                let tag = if damaged && rng.chance(20) { 5 } else { ((y as u64 + rng.below(2)) % 5) as u8 };
                tagged.push(tag);
                tagged.extend_from_slice(chunk);
            }
            decoded = tagged;
        }
    }
    if rng.chance(8) {
        // Más datos de los que pide la imagen.
        let more = 1 + rng.below(700) as usize;
        decoded.extend(content(rng, more, 7));
    }
    if damaged && rng.chance(3) && !decoded.is_empty() {
        let keep = if rng.chance(3) { decoded.len() - 1 } else { rng.below(decoded.len() as u64) as usize };
        decoded.truncate(keep);
    }
    let mut z = match rng.below(4) {
        0 => zlib_stored(&decoded),
        1 => zlib_literals(&decoded),
        _ if decoded.len() > 600 => {
            let period = 100 + rng.below(500) as usize;
            let total = decoded.len();
            let repeated: Vec<u8> = (0..total).map(|i| decoded[i % period]).collect();
            if chosen.is_some() { zlib_stored(&decoded) } else { zlib_periodic(&repeated[..period], total) }
        }
        _ => zlib_stored(&decoded),
    };
    let mut range = 0..z.len();
    if damaged && !rng.chance(3) {
        match rng.below(5) {
            0 => range.end = rng.below(z.len() as u64) as usize,
            1 => {
                let at = rng.below(z.len() as u64) as usize;
                z[at] ^= 1 << rng.below(8);
            }
            2 => z[0] = 0x79,
            3 => range.end = z.len() - 1 - rng.below(4) as usize,
            _ => range.end = z.len() + 5,
        }
    }
    ImageSource {
        width,
        height,
        interpolate: rng.chance(3),
        data: ImageData::Flate { source: Source::from(z), range, predictor: chosen, cut: Default::default() },
    }
}

fn oriented(rng: &mut Rng, x0: f64, y0: f64, width: f64, height: f64) -> Matrix {
    let swap = rng.chance(3);
    let sx = if rng.chance(3) { -1.0 } else { 1.0 };
    let sy = if rng.chance(3) { -1.0 } else { 1.0 };
    let ex = if sx > 0.0 { x0 } else { x0 + width };
    let ey = if sy > 0.0 { y0 } else { y0 + height };
    if swap {
        Matrix::new(0.0, sy * height, sx * width, 0.0, ex, ey)
    } else {
        Matrix::new(sx * width, 0.0, 0.0, sy * height, ex, ey)
    }
}

/// Dónde cae una imagen: casi siempre alineada con los ejes, a veces fuera, girada o aplastada.
fn placement(rng: &mut Rng, vw: f64, vh: f64) -> Matrix {
    let w = rng.between(0.5, vw * 1.2 + 4.0);
    let h = rng.between(0.5, vh * 1.2 + 4.0);
    let x0 = rng.between(-w * 0.5, vw - w * 0.5);
    let y0 = rng.between(-h * 0.5, vh - h * 0.5);
    match rng.below(16) {
        0 => {
            let angle = rng.between(0.0, 6.3);
            let (s, c) = angle.sin_cos();
            Matrix::new(c * w, s * w, -s * h, c * h, x0 + w * 0.5, y0 + h * 0.5)
        }
        1 => Matrix::new(w, 0.0, 0.0, 0.0, x0, y0),
        2 => oriented(rng, vw * 3.0, y0, w, h),
        3 => oriented(rng, 0.0, 0.0, vw, vh),
        4 => Matrix::new(1e-300, 0.0, 0.0, 1e-300, x0, y0),
        _ => oriented(rng, x0, y0, w, h),
    }
}

fn side(rng: &mut Rng) -> u32 {
    match rng.below(20) {
        0 => 1,
        1 => 0,
        2 => 3,
        3 | 4 => 200 + rng.below(500) as u32,
        _ => 1 + rng.below(90) as u32,
    }
}

fn state(rng: &mut Rng, scene: &mut Scene, vw: f64, vh: f64) -> StateId {
    let mut state = State::default();
    match rng.below(30) {
        0 => {
            let mut builder = PathBuilder::new();
            builder.rect(Rect::new(vw * 0.2, vh * 0.2, vw * 0.9, vh * 0.7));
            let path = scene.add_path(builder.finish());
            state.clip = Some(scene.add_clip(Clip { parent: None, path, to_node: Matrix::identity(), rule: FillRule::NonZero }));
        }
        1 => state.fill_alpha = 0.5,
        2 => state.blend = Blend::Multiply,
        3 => {
            let node = scene.add_node(Node::default());
            state.soft_mask =
                Some(crate::scene::SoftMask { node, to_node: Matrix::identity(), params: MaskParams::new(false, [0.0; 3], None) });
        }
        _ => {}
    }
    scene.add_state(state)
}

fn rect_op(rng: &mut Rng, scene: &mut Scene, vw: f64, vh: f64) -> Op {
    let mut builder = PathBuilder::new();
    let x = rng.between(0.0, vw);
    let y = rng.between(0.0, vh);
    builder.rect(Rect::new(x, y, x + rng.between(1.0, vw), y + rng.between(1.0, vh)));
    let path = scene.add_path(builder.finish());
    let state = scene.add_state(State { fill_alpha: rng.between(0.3, 1.0) as f32, ..State::default() });
    let paint = scene.add_paint(Paint::Rgb([rng.unit() as f32, rng.unit() as f32, rng.unit() as f32]));
    Op::Fill { path, to_node: MatrixId(0), rule: FillRule::NonZero, paint, state }
}

/// Una página con una o varias imágenes Flate.
fn page(seed: u64, plain: bool) -> Case {
    let mut rng = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
    let rng = &mut rng;
    let large = rng.chance(12);
    let (width, height) = if large {
        (300 + rng.below(500) as u32, 300 + rng.below(500) as u32)
    } else if rng.chance(30) {
        (rng.below(2) as u32, 1 + rng.below(40) as u32)
    } else {
        (1 + rng.below(120) as u32, 1 + rng.below(120) as u32)
    };
    let (vw, vh) = (f64::from(width), f64::from(height));
    let page_to_pixel = match rng.below(8) {
        0 => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, vh),
        1 => Matrix::new(rng.between(0.4, 2.5), 0.0, 0.0, -rng.between(0.4, 2.5), 3.0, vh),
        2 => Matrix::new(0.0, 1.0, 1.0, 0.0, 0.0, 0.0),
        _ => Matrix::identity(),
    };
    let mut scene = Scene::new();
    let root = scene.root;
    let damaged = rng.chance(4);
    let count = if rng.chance(3) { 2 + rng.below(3) } else { 1 };
    // Una imagen de más de un megabyte comprimido pasa por el inflado repartido.
    let huge = rng.chance(25);
    let mut images = Vec::new();
    for _ in 0..count {
        let (w, h) = if huge { (600 + rng.below(200) as u32, 600 + rng.below(100) as u32) } else { (side(rng), side(rng)) };
        let image = if rng.chance(12) {
            let data = content(rng, w as usize * h as usize * 3, w as usize);
            ImageSource { width: w, height: h, interpolate: rng.chance(2), data: ImageData::Rgb(Arc::from(data)) }
        } else {
            flate(rng, w, h, plain, damaged)
        };
        images.push(scene.add_image(image));
    }
    let mut ops = Vec::new();
    let on_top = rng.chance(3);
    if rng.chance(4) {
        ops.push(rect_op(rng, &mut scene, vw, vh));
    }
    for (i, &image) in images.iter().enumerate() {
        let matrix = scene.add_matrix(placement(rng, vw, vh));
        let id = state(rng, &mut scene, vw, vh);
        ops.push(Op::Image { image, to_node: matrix, state: id });
        if rng.chance(10) {
            // La misma imagen en otro sitio.
            let matrix = scene.add_matrix(placement(rng, vw, vh));
            ops.push(Op::Image { image, to_node: matrix, state: id });
        }
        if i == 0 && rng.chance(12) {
            // Otra opaca justo encima, que la tapa.
            let other = flate(rng, 9, 7, plain, false);
            let other = scene.add_image(other);
            ops.push(Op::Image { image: other, to_node: matrix, state: id });
        }
    }
    if rng.chance(10) {
        // Una imagen dentro de un formulario.
        let (w, h) = (side(rng), side(rng));
        let image = flate(rng, w, h, plain, false);
        let image = scene.add_image(image);
        let matrix = scene.add_matrix(placement(rng, vw, vh));
        let id = scene.add_state(State::default());
        let child = scene.add_node(Node::default());
        scene.nodes[child.index()].ops.push(Op::Image { image, to_node: matrix, state: id });
        ops.push(Op::Child { node: child, to_node: MatrixId(0), state: id });
    }
    if on_top {
        ops.push(rect_op(rng, &mut scene, vw, vh));
    }
    if rng.chance(25) {
        scene.nodes[root.index()].group = Some(Group { isolated: rng.chance(2), knockout: false });
    }
    if rng.chance(25) {
        scene.nodes[root.index()].bbox = Some(Rect::new(1.0, 1.0, vw, vh));
    }
    scene.nodes[root.index()].ops.extend(ops);
    Case { scene, view: View { width, height, page_to_pixel }, samples: 1, seed: 0 }
}

pub fn generated(seed: u64) -> Case {
    page(seed, false)
}

/// Los topes de `materialize_within` para la escena `seed`: el de una imagen y el de todas juntas.
pub fn small_limits(seed: u64) -> (Case, u32, u32) {
    let mut rng = Rng(seed.wrapping_mul(0x2545_F491_4F6C_DD1D) | 1);
    let case = page(seed + 100_000, rng.chance(2));
    let limit = match rng.below(5) {
        0 => 2,
        1 => 2 + rng.below(2000),
        2 => 2 + rng.below(30_000),
        3 => 2 + rng.below(400_000),
        _ => 512 << 20,
    };
    let total = if rng.chance(2) { rng.below(20_000) } else { 256 << 20 };
    (case, limit as u32, total as u32)
}

/// Imágenes que pasan de los topes de verdad: 16000x11200 son 537 MB ya descomprimidas.
pub fn big(n: u64) -> Case {
    let mut rng = Rng(n * 77 + 5);
    let rng = &mut rng;
    let period: Vec<u8> = (0..7919).map(|_| (rng.next() >> 24) as u8).collect();
    let image = |w: u32, h: u32, cut: usize| {
        let z = zlib_periodic(&period, w as usize * h as usize * 3 - cut);
        let range = 0..z.len();
        ImageSource { width: w, height: h, interpolate: false, data: ImageData::Flate { source: Source::from(z), range, predictor: None, cut: Default::default() } }
    };
    let view = View { width: 400, height: 300, page_to_pixel: Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, 300.0) };
    let upright = Matrix::new(350.5, 0.0, 0.0, 260.25, 20.3, 10.7);
    let rotated = Matrix::new(300.0, 90.0, -70.0, 240.0, 80.0, 10.0);
    let turned = Matrix::new(0.0, -260.0, 350.0, 0.0, 10.0, 280.0);
    let mut scene = Scene::new();
    let put = |scene: &mut Scene, source: ImageSource, matrix: Matrix| {
        let image = scene.add_image(source);
        let to_node = scene.add_matrix(matrix);
        let state = scene.add_state(State::default());
        let root = scene.root;
        scene.nodes[root.index()].ops.push(Op::Image { image, to_node, state });
    };
    let fill = |scene: &mut Scene| {
        let mut rng = Rng(11);
        let op = rect_op(&mut rng, scene, 200.0, 200.0);
        let root = scene.root;
        scene.nodes[root.index()].ops.push(op);
    };
    match n {
        // La primera operación: se reduce al inflar, sola.
        0 => put(&mut scene, image(9000, 7000, 0), upright),
        // Igual, girada y con algo encima.
        1 => {
            put(&mut scene, image(9000, 7000, 0), turned);
            fill(&mut scene);
        }
        // Detrás de un relleno y más grande que el tope: va a su recuadro.
        2 => {
            fill(&mut scene);
            put(&mut scene, image(16000, 11200, 0), turned);
        }
        // Sin alinear: reducción de emergencia.
        3 => put(&mut scene, image(16000, 11200, 0), rotated),
        // Dos que juntas no caben.
        4 => {
            fill(&mut scene);
            put(&mut scene, image(8000, 6000, 0), upright);
            put(&mut scene, image(8000, 6100, 0), rotated);
        }
        // Dos que juntas no caben, una cortada.
        5 => {
            fill(&mut scene);
            put(&mut scene, image(8000, 6000, 0), upright);
            put(&mut scene, image(8000, 6000, 5), rotated);
        }
        // Cortada, reducida al inflar.
        _ => put(&mut scene, image(9000, 7000, 1), upright),
    }
    Case { scene, view, samples: 1, seed: 0 }
}

pub const BIG: u64 = 7;

/// Lo que queda tras `materialize_within`: imágenes, matrices y las de las operaciones de la raíz.
pub fn serialize(scene: &Scene) -> Vec<u8> {
    let mut out = b"M ".to_vec();
    let put = |out: &mut Vec<u8>, v: u64| out.extend_from_slice(&v.to_le_bytes());
    put(&mut out, scene.images.len() as u64);
    for image in &scene.images {
        put(&mut out, u64::from(image.width));
        put(&mut out, u64::from(image.height));
        put(&mut out, u64::from(image.interpolate));
        match &image.data {
            ImageData::Rgb(rgb) => {
                put(&mut out, 0);
                put(&mut out, rgb.len() as u64);
                out.extend_from_slice(rgb);
            }
            ImageData::Masked { rgb, alpha } => {
                put(&mut out, 1);
                put(&mut out, rgb.len() as u64);
                out.extend_from_slice(rgb);
                put(&mut out, u64::from(alpha.width));
                put(&mut out, u64::from(alpha.height));
                put(&mut out, u64::from(alpha.interpolate));
                put(&mut out, u64::from(alpha.replaces_soft_mask));
                put(&mut out, alpha.data.len() as u64);
                out.extend_from_slice(&alpha.data);
            }
            _ => put(&mut out, 2),
        }
    }
    put(&mut out, scene.matrices.len() as u64);
    for m in &scene.matrices {
        for v in [m.a, m.b, m.c, m.d, m.e, m.f] {
            put(&mut out, v.to_bits());
        }
    }
    for op in &scene.nodes[scene.root.index()].ops {
        if let Op::Image { to_node, .. } = op {
            put(&mut out, u64::from(to_node.0));
        }
    }
    out
}
