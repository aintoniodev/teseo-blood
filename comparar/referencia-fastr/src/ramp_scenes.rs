//! Escenas de `shading/ramp.rs` (`tabla SEMILLA`) y de `render/fast/pair.rs` (`pareja SEMILLA`).
//!
//! `tabla-cmyk` es `tabla` con todas las funciones convertidas desde CMYK.
//!
//! `tabla`: un axial o un radial que llena la página, con ejes de decenas a cientos de miles de píxeles y funciones de
//! todos los tipos: suaves, con saltos, con franjas más finas que un tramo, a trozos, muestreadas y opacas (programas y
//! conversiones de color). `pareja`: grupos knockout con el relleno y el trazo de un `B`, casi todos de los que van por
//! bandas; en algunas escenas hay uno que no lo es.

use super::gen_scene::Case;
use crate::color::Space;
use crate::function::Function;
use crate::geom::{Matrix, Point, Rect};
use crate::scene::*;
use crate::shading::{Shading, ShadingKind};
use crate::view::View;
use std::sync::Arc;

struct Rng(u64);

impl Rng {
    fn new(seed: u64, salt: u64) -> Self {
        let mut r = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ salt | 1);
        (0..8).for_each(|_| {
            r.below(2);
        });
        r
    }
    fn below(&mut self, n: u64) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 >> 11) % n
    }
    fn chance(&mut self, one_in: u64) -> bool {
        self.below(one_in) == 0
    }
    fn between(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * (self.below(1 << 40) as f64 / (1u64 << 40) as f64)
    }
    fn color(&mut self) -> [f32; 3] {
        [0; 3].map(|_| self.between(0.0, 1.0) as f32)
    }
}

/// Una función de una entrada y `outputs` salidas.
fn function(r: &mut Rng, outputs: usize, depth: u32) -> Function {
    let ends = |r: &mut Rng| (0..outputs).map(|_| r.between(-0.1, 1.1)).collect::<Vec<f64>>();
    let domain = if r.chance(6) { [0.1, 0.8] } else { [0.0, 1.0] };
    match r.below(if depth == 0 { 7 } else { 5 }) {
        0 | 1 => {
            let n = [0.5, 1.0, 1.0, 2.0, 7.0][r.below(5) as usize];
            let (a, b) = (ends(r), ends(r));
            Function::from_type2(domain, &a, &b, n, None).unwrap()
        }
        2 | 3 => {
            let (a, b) = (r.between(0.0, 1.0), r.between(0.0, 1.0));
            // De una franja muy fina a una de medio eje.
            let wide = 10f64.powf(r.between(-5.0, -0.3));
            let wave = [40.0, 700.0, 9000.0, 250_000.0][r.below(4) as usize];
            let body = match r.below(5) {
                0 => format!("dup {a} ge exch {} lt and {{ 0.1 }} {{ 0.9 }} ifelse", a + wide),
                1 => format!("{wave} mul sin 0.45 mul 0.5 add"),
                2 => format!("dup {a} lt {{ pop {b} }} {{ dup 0.5 mul exch {b} gt {{ 0.5 add }} if }} ifelse"),
                3 => "sqrt".into(),
                _ => format!("{} mul truncate 7 div", 3 + r.below(5)),
            };
            let spread = if outputs == 1 { "" } else { " dup dup 0.5 mul exch 1 exch sub" };
            let last = if outputs == 4 { " dup 0.3 mul" } else { "" };
            let program = format!("{{ {body}{spread}{last} }}");
            Function::from_type4(program.as_bytes(), &[domain], &vec![[0.0, 1.0]; outputs]).unwrap()
        }
        4 => {
            // Muestreada, de dos a más muestras que tramos tiene la tabla fina.
            let size = [2, 3, 17, 256, 1500, 5000, 9000][r.below(7) as usize];
            let smooth = r.chance(2);
            let data = (0..size * outputs).map(|i| {
                let at = (i / outputs) as f64 / size as f64;
                if smooth { (127.0 + 120.0 * (at * 9.0 + (i % outputs) as f64).sin()) as u8 } else { r.below(256) as u8 }
            });
            Function::sampled_for_compare(size, outputs, data.collect())
        }
        _ => {
            let count = 2 + r.below(5) as usize;
            let mut bounds: Vec<f64> = (1..count).map(|_| r.between(0.0, 1.0)).collect();
            // Dos cortes casi juntos.
            if r.chance(2) && bounds.len() > 1 {
                bounds[1] = bounds[0] + 10f64.powf(r.between(-6.0, -2.0));
            }
            bounds.sort_by(f64::total_cmp);
            let parts = (0..count).map(|_| function(r, outputs, depth + 1)).collect();
            Function::stitched_for_test(parts, bounds)
        }
    }
}

/// Lo que se pinta con ella, en RGB.
fn rgb(r: &mut Rng, cmyk: bool) -> Function {
    if cmyk {
        return function(r, 4, 0).converted(&Space::Cmyk);
    }
    match r.below(6) {
        0 | 1 => function(r, 1, 0).gray_to_rgb().unwrap(),
        2 => function(r, 1, 0).converted(&Space::Gray),
        3 => function(r, 3, 0).converted(&Space::Rgb),
        _ => function(r, 3, 0),
    }
}

pub fn table(seed: u64, cmyk: bool) -> Case {
    let mut r = Rng::new(seed, 0x7AB1A);
    let mut scene = Scene::new();
    let (width, height) = (40 + r.below(90) as u32, 40 + r.below(60) as u32);
    let (w, h) = (f64::from(width), f64::from(height));
    // Con más de 512 sombreados no hay tablas.
    let crowd = r.chance(25);
    let count = if crowd { 513 } else { 1 + r.below(2) };
    let mut ops = Vec::new();
    for index in 0..count {
        let extend = [!r.chance(4), !r.chance(4)];
        let domain = [[0.0, 1.0], [0.0, 1.0], [1.0, 0.0], [0.2, 0.7], [0.5, 0.5]][r.below(5) as usize];
        // El eje, de menos de una página a miles de ellas.
        let long = w * 10f64.powf(r.between(-0.5, 3.5));
        let function = Arc::new(rgb(&mut r, cmyk));
        let kind = if r.chance(2) {
            let (angle, at) = (r.between(0.0, 6.3), r.between(0.0, 1.0));
            let (dx, dy) = (long * angle.cos(), long * angle.sin());
            let (cx, cy) = (r.between(0.0, w), r.between(0.0, h));
            let coords = [cx - dx * at, cy - dy * at, cx + dx * (1.0 - at), cy + dy * (1.0 - at)];
            ShadingKind::Axial { coords, domain, function, extend }
        } else {
            let (cx, cy) = (r.between(0.0, w), r.between(0.0, h));
            let r0 = if r.chance(2) { 0.0 } else { r.between(0.0, w / 2.0) };
            let shift = if r.chance(3) { 0.0 } else { r.between(-w, w) };
            ShadingKind::Radial { coords: [cx, cy, r0, cx + shift, cy, long], domain, function, extend }
        };
        let bbox = r.chance(4).then(|| Rect::new(w * 0.21, h * 0.13, w * 0.83, h * 0.77));
        let shading = scene.add_shading(Shading { kind, background: None, bbox });
        if index > 1 {
            continue;
        }
        let mut state = State::default();
        if r.chance(3) {
            state.fill_alpha = r.between(0.0, 1.0) as f32;
        }
        if r.chance(4) {
            state.blend = Blend::Multiply;
        }
        if r.chance(3) {
            let mut b = PathBuilder::new();
            b.move_to(Point::new(w * 0.5, -3.0));
            b.line_to(Point::new(w * 1.1, h * 0.7));
            b.line_to(Point::new(-4.0, h * 0.9));
            b.close();
            let path = scene.add_path(b.finish());
            state.clip = Some(scene.add_clip(Clip { parent: None, path, to_node: Matrix::identity(), rule: FillRule::NonZero }));
        }
        let state = scene.add_state(state);
        let to_node = if r.chance(3) { Matrix::new(0.8, 0.3, -0.4, 1.1, 5.0, -2.0) } else { Matrix::identity() };
        let to_node = scene.add_matrix(to_node);
        ops.push(Op::Shade { shading, to_node, state });
    }
    let root = scene.root.index();
    scene.nodes[root].ops = ops;
    let flip = Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, h);
    let page_to_pixel = if r.chance(2) { flip } else { Matrix::identity() };
    Case { scene, view: View { width, height, page_to_pixel }, samples: 1, seed: 0 }
}

fn shape(r: &mut Rng, w: f64, h: f64) -> PathData {
    let mut b = PathBuilder::new();
    let point = |r: &mut Rng| Point::new(r.between(-0.1, 1.1) * w, r.between(-0.1, 1.1) * h);
    if r.chance(2) {
        let (p, q) = (point(r), point(r));
        b.rect(Rect::from_points(p, q));
    } else {
        b.move_to(point(r));
        for _ in 0..2 + r.below(3) {
            let (p, q, s) = (point(r), point(r), point(r));
            if r.chance(2) { b.line_to(p) } else { b.cubic_to(p, q, s) }
        }
        if r.chance(2) {
            b.close();
        }
    }
    b.finish()
}

pub fn pair(seed: u64) -> Case {
    let mut r = Rng::new(seed, 0xBA2EA);
    let mut scene = Scene::new();
    let (width, height) = (24 + r.below(50) as u32, 24 + r.below(50) as u32);
    let (w, h) = (f64::from(width), f64::from(height));
    let root = scene.root.index();
    let plain = scene.add_state(State::default());
    let odd_one = r.chance(4);
    let count = 1 + r.below(4);
    let mut ops = Vec::new();
    if !r.chance(4) {
        let paint = scene.add_paint(Paint::Rgb(r.color()));
        let mut b = PathBuilder::new();
        b.rect(Rect::new(0.0, 0.0, w * 0.8, h));
        let path = scene.add_path(b.finish());
        ops.push(Op::Fill { path, to_node: MatrixId(0), rule: FillRule::NonZero, paint, state: plain });
    }
    for index in 0..count {
        let path = scene.add_path(shape(&mut r, w, h));
        let alphas = if r.chance(3) { [0.5, 0.5] } else { [0; 2].map(|_| r.between(0.02, 1.0) as f32) };
        let mut inner = State { fill_alpha: alphas[0], stroke_alpha: alphas[1], ..State::default() };
        let mut outer = State::default();
        let mut group = Group { isolated: false, knockout: true };
        if odd_one && index == 0 {
            // Uno que no se puede pintar por bandas, por dentro o por fuera.
            match r.below(6) {
                0 => inner.blend = Blend::Multiply,
                1 => outer.fill_alpha = 0.6,
                2 => outer.blend = Blend::Screen,
                3 => group.isolated = true,
                4 => inner.stroke_alpha = 0.0,
                _ => {
                    let paint = scene.add_paint(Paint::Rgb([0.6; 3]));
                    let op = Op::Fill { path, to_node: MatrixId(0), rule: FillRule::NonZero, paint, state: plain };
                    let node = scene.add_node(Node { bbox: None, group: None, ops: vec![op] });
                    outer.soft_mask = Some(SoftMask { node, to_node: Matrix::identity(), params: None });
                }
            }
        }
        if r.chance(3) {
            let clip = scene.add_path(shape(&mut r, w, h));
            outer.clip = Some(scene.add_clip(Clip { parent: None, path: clip, to_node: Matrix::identity(), rule: FillRule::EvenOdd }));
        }
        let inner = scene.add_state(inner);
        let state = scene.add_state(outer);
        let [fill, stroke] = [0; 2].map(|_| r.color()).map(|c| scene.add_paint(Paint::Rgb(c)));
        let style = scene.add_stroke(StrokeStyle {
            width: [0.0, 0.3, 1.5, 4.0, 9.0][r.below(5) as usize],
            cap: [LineCap::Butt, LineCap::Round, LineCap::Square][r.below(3) as usize],
            join: [LineJoin::Miter, LineJoin::Round, LineJoin::Bevel][r.below(3) as usize],
            miter_limit: 10.0,
            dash: if r.chance(4) { vec![5.0, 3.0] } else { Vec::new() },
            dash_phase: 0.0,
        });
        // Cada operación con su matriz; a veces una sin inversa, que no pinta.
        let tilt = scene.add_matrix(match r.below(5) {
            0 => Matrix::new(0.9, 0.2, -0.3, 1.1, 3.0, 1.0),
            1 if r.chance(3) => Matrix::new(0.0, 0.0, 0.0, 0.0, 1.0, 1.0),
            _ => Matrix::identity(),
        });
        let rule = if r.chance(3) { FillRule::EvenOdd } else { FillRule::NonZero };
        let pair = vec![
            Op::Fill { path, to_node: tilt, rule, paint: fill, state: inner },
            Op::Stroke { path, to_node: tilt, style, paint: stroke, state: inner },
        ];
        let bbox = r.chance(2).then(|| Rect::new(w * 0.05, h * 0.1, w * 0.9, h * 0.97));
        let node = scene.add_node(Node { bbox, group: Some(group), ops: pair });
        let child = Op::Child { node, to_node: MatrixId(0), state };
        // Dentro de otro grupo, el alfa propio de su capa también cuenta.
        if r.chance(3) {
            let group = Some(Group { isolated: r.chance(2), knockout: false });
            let node = scene.add_node(Node { bbox: None, group, ops: vec![child] });
            let state = scene.add_state(State { fill_alpha: r.between(0.1, 1.0) as f32, ..State::default() });
            ops.push(Op::Child { node, to_node: MatrixId(0), state });
        } else {
            ops.push(child);
        }
    }
    scene.nodes[root].ops = ops;
    Case { scene, view: View { width, height, page_to_pixel: Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, h) }, samples: 1, seed: 0 }
}
