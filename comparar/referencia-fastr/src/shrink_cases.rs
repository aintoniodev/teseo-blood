//! Casos de `shrink` (`comparar/shrink.py`): escenas generadas para cada rama del reconocedor y del dibujo, y los modos
//! de la lectura en flujo, el cortador de bloques y la ordenación de los cruces.

use super::gen_scene::Case;
use crate::geom::{Matrix, Point, Rect};
use crate::scene::*;
use crate::view::View;
use std::io::Write;

mod cut {
    include!(concat!(env!("OUT_DIR"), "/tree/shrink_cut.rs"));

    /// `0 n`: corta en `n`; `1`: faltan bytes; `2`: no se puede cortar. Y si los bytes cierran sus cadenas.
    pub fn probe(bytes: &[u8], target: usize) -> (u8, usize, bool) {
        let mut cutter = Cutter::default();
        let (code, at) = match cutter.cut(bytes, target) {
            Ok(Some(at)) => (0, at),
            Ok(None) => (1, 0),
            Err(Uncuttable) => (2, 0),
        };
        (code, at, cutter.closes(bytes))
    }
}

struct Dice(u64);

impl Dice {
    fn below(&mut self, n: u64) -> u64 {
        self.0 = self.0.wrapping_mul(6_364_136_223_846_793_005).wrapping_add(1);
        (self.0 >> 33) % n
    }
    fn unit(&mut self) -> f64 {
        self.below(1 << 20) as f64 / (1u64 << 20) as f64
    }
    fn span(&mut self, a: f64, b: f64) -> f64 {
        a + self.unit() * (b - a)
    }
    fn one_in(&mut self, n: u64) -> bool {
        self.below(n) == 0
    }
}

fn polyline(builder: &mut PathBuilder, points: &[(f64, f64)]) {
    builder.move_to(Point::new(points[0].0, points[0].1));
    for &(x, y) in &points[1..] {
        builder.line_to(Point::new(x, y));
    }
    builder.close();
}

/// Un círculo de `arcs` curvas; `wobble` mueve los controles para que roce o pase la tolerancia.
fn circle(builder: &mut PathBuilder, cx: f64, cy: f64, r: f64, arcs: u64, wobble: f64) {
    let step = std::f64::consts::TAU / arcs as f64;
    let h = r * 4.0 / 3.0 * (step / 4.0).tan() * (1.0 + wobble);
    let at = |k: u64| {
        let a = k as f64 * step;
        (a.cos(), a.sin())
    };
    builder.move_to(Point::new(cx + r, cy));
    for k in 0..arcs {
        let ((c0, s0), (c1, s1)) = (at(k), at(k + 1));
        builder.cubic_to(
            Point::new(cx + c0 * r - s0 * h, cy + s0 * r + c0 * h),
            Point::new(cx + c1 * r + s1 * h, cy + s1 * r - c1 * h),
            Point::new(cx + c1 * r, cy + s1 * r),
        );
    }
    builder.close();
}

/// Una figura de la familia `kind`, centrada cerca de `(cx, cy)` y de radio `r`, en una página de 200 × 200.
fn shape(dice: &mut Dice, kind: u64, cx: f64, cy: f64, r: f64) -> PathData {
    let mut b = PathBuilder::new();
    match kind {
        0 => {
            b.rect(Rect::new(cx - r, cy - r, cx + r, cy + r * dice.span(0.5, 1.2)));
        }
        1 => circle(&mut b, cx, cy, r, 4, 0.0),
        2 => {
            let arcs = [4, 8, 16, 17, 3, 2][dice.below(6) as usize];
            let wobble = [0.0, 0.0001, 0.0005, 0.001, 0.003, 0.02, -0.002][dice.below(7) as usize];
            circle(&mut b, cx, cy, r, arcs, wobble);
        }
        3 => {
            let points = 3 + dice.below(9);
            let turn = dice.span(0.0, 6.3);
            let list: Vec<(f64, f64)> = (0..2 * points)
                .map(|i| {
                    let a = turn + i as f64 * std::f64::consts::PI / points as f64;
                    let rr = if i % 2 == 0 { r * 1.3 } else { r * dice.span(0.3, 0.9) };
                    (cx + rr * a.cos(), cy + rr * a.sin())
                })
                .collect();
            polyline(&mut b, &list);
        }
        4 => {
            // Peine de púas verticales: varios tramos por fila.
            let teeth = 2 + dice.below(12);
            let pitch = 2.0 * r / teeth as f64;
            let mut list = vec![(cx - r, cy + r)];
            for i in 0..teeth {
                let x = cx - r + i as f64 * pitch;
                list.extend([(x, cy - r), (x + pitch * 0.6, cy - r), (x + pitch * 0.6, cy + r * 0.8), (x + pitch, cy + r * 0.8)]);
            }
            list.push((cx + r, cy + r));
            polyline(&mut b, &list);
        }
        5 => {
            // Lados que se cruzan, curvas sueltas y varios subtrazados.
            for _ in 0..1 + dice.below(3) {
                let at = |dice: &mut Dice| Point::new(cx + dice.span(-1.4, 1.4) * r, cy + dice.span(-1.4, 1.4) * r);
                b.move_to(at(dice));
                for _ in 0..1 + dice.below(5) {
                    if dice.one_in(2) {
                        let (c1, c2, p) = (at(dice), at(dice), at(dice));
                        b.cubic_to(c1, c2, p);
                    } else {
                        let p = at(dice);
                        b.line_to(p);
                    }
                }
                if dice.one_in(2) {
                    b.close();
                }
            }
        }
        6 => {
            // Rectángulo casi alineado: falla por poco.
            let tilt = [0.0, 1e-12, 1e-4, 0.3][dice.below(4) as usize];
            polyline(&mut b, &[(cx - r, cy - r), (cx + r, cy - r + tilt), (cx + r, cy + r), (cx - r, cy + r)]);
        }
        7 => {
            // Rectilíneo en orden cualquiera.
            let corners = 3 + dice.below(5) as usize;
            let xs: Vec<f64> = (0..corners).map(|_| (cx + dice.span(-r, r)).round()).collect();
            let ys: Vec<f64> = (0..corners).map(|_| (cy + dice.span(-r, r)).round()).collect();
            let list: Vec<(f64, f64)> = (0..corners).flat_map(|i| [(xs[i], ys[i]), (xs[(i + 1) % corners], ys[i])]).collect();
            polyline(&mut b, &list);
        }
        8 => {
            // Degenerados: vacío, un punto, una línea, coordenadas enormes.
            match dice.below(4) {
                0 => {}
                1 => b.move_to(Point::new(cx, cy)),
                2 => polyline(&mut b, &[(cx - r, cy), (cx + r, cy)]),
                _ => polyline(&mut b, &[(-1e9, -1e9), (1e9, cy), (cx, 1e9)]),
            }
        }
        _ => {
            // Miles de lados.
            let n = 200 + dice.below(2000);
            let list: Vec<(f64, f64)> = (0..n)
                .map(|i| {
                    let a = i as f64 * std::f64::consts::TAU / n as f64;
                    let rr = if i % 2 == 0 { r } else { r * 0.95 };
                    (cx + rr * a.cos(), cy + rr * a.sin())
                })
                .collect();
            polyline(&mut b, &list);
        }
    }
    b.finish()
}

fn color(dice: &mut Dice) -> [f32; 3] {
    [dice.unit() as f32, dice.unit() as f32, dice.unit() as f32]
}

fn push_fill(scene: &mut Scene, path: PathId, rule: FillRule, clip: Option<ClipId>, paint: Paint, alpha: f32, matrix: MatrixId) {
    let paint = scene.add_paint(paint);
    let state = scene.add_state(State { clip, fill_alpha: alpha, ..State::default() });
    let root = scene.root.index();
    scene.nodes[root].ops.push(Op::Fill { path, to_node: matrix, rule, paint, state });
}

/// Una escena de recortes encadenados. La semilla elige la forma del árbol, las figuras y, a veces, un defecto que hace
/// que Rust no la coja por aquí.
pub fn scene(seed: u64) -> Case {
    let mut dice = Dice(seed.wrapping_mul(0x9e37_79b9_7f4a_7c15).wrapping_add(seed));
    for _ in 0..4 {
        dice.below(2);
    }
    let mut scene = Scene::new();
    // Más allá de 600 son los casos de topes.
    let family = dice.below(10);
    let count: u64 = match dice.below(10) {
        0 => 255,
        1 => 256,
        2 => 257,
        3 => 40 + dice.below(200),
        _ => 256 + dice.below(if family == 9 { 20 } else { 250 }),
    };
    let width = 40 + dice.below(360) as u32;
    let height = 40 + dice.below(360) as u32;
    let (sx, sy) = (f64::from(width) / 200.0, f64::from(height) / 200.0);
    let page_to_pixel = match dice.below(8) {
        0 => Matrix::new(sx, 0.0, 0.0, -sy, 0.0, f64::from(height)),
        1 => Matrix::new(sx, 0.01, -0.02, sy, 1.5, -2.25),
        2 => Matrix::new(0.0, sy, sx, 0.0, 0.0, 0.0),
        _ => Matrix::new(sx, 0.0, 0.0, sy, 0.0, 0.0),
    };
    let view = View { width, height, page_to_pixel };
    // El relleno de página, a veces con la holgura justa.
    let slack = if dice.one_in(6) { [0.0004, 0.0009, 0.002, -0.0009, 0.01][dice.below(5) as usize] / sx } else { -1.0 };
    let page = {
        let mut b = PathBuilder::new();
        b.rect(Rect::new(slack, slack, 200.0 - slack, 200.0 - slack));
        scene.add_path(b.finish())
    };
    let identity = MatrixId(0);
    let odd = scene.add_matrix(Matrix::new(0.9, 0.1, -0.15, 1.1, 7.0, -3.0));
    let flat = scene.add_matrix(Matrix::new(1.0, 1.0, 1.0, 1.0, 0.0, 0.0));
    let one_color = color(&mut dice);
    let alpha_mode = dice.below(4);
    let mut clips: Vec<ClipId> = Vec::new();
    let mut parent: Option<ClipId> = None;
    let mut cache: Vec<PathData> = Vec::new();
    for i in 0..count {
        if !clips.is_empty() && dice.one_in(7) {
            parent = if dice.one_in(5) { None } else { Some(clips[dice.below(clips.len() as u64) as usize]) };
        }
        let t = i as f64 / count as f64;
        let cx = 100.0 + dice.span(-12.0, 12.0);
        let cy = 100.0 + dice.span(-12.0, 12.0);
        let r = if dice.one_in(30) { dice.span(1.0, 30.0) } else { dice.span(70.0, 120.0) * (1.0 - 0.7 * t) };
        let kind = if family < 8 && !dice.one_in(9) { family } else { dice.below(9) };
        let kind = if family == 9 && i % 60 == 0 { 9 } else { kind };
        let data = if !cache.is_empty() && dice.one_in(8) {
            cache[dice.below(cache.len() as u64) as usize].clone()
        } else {
            shape(&mut dice, kind, cx, cy, r)
        };
        if cache.len() < 6 {
            cache.push(data.clone());
        }
        let path = scene.add_path(data);
        let rule = if dice.one_in(3) { FillRule::EvenOdd } else { FillRule::NonZero };
        let to_node = match dice.below(40) {
            0 => Matrix::new(0.9, 0.1, -0.15, 1.1, 7.0, -3.0),
            1 if dice.one_in(6) => Matrix::new(1.0, 1.0, 1.0, 1.0, 0.0, 0.0),
            _ => Matrix::identity(),
        };
        let id = scene.add_clip(Clip { parent, path, to_node, rule });
        clips.push(id);
        parent = Some(id);
        let alpha = match alpha_mode {
            0 => 1.0,
            1 => {
                if dice.one_in(4) {
                    dice.unit() as f32
                } else {
                    1.0
                }
            }
            2 => [0.0, 0.5, 1.0, 1.5, -0.25, 0.999, 0.004][dice.below(7) as usize],
            _ => 1.0,
        };
        let rgb = if alpha_mode == 3 { one_color } else { color(&mut dice) };
        for _ in 0..if dice.one_in(10) { dice.below(3) } else { 1 } {
            let (path, rule) = if dice.one_in(6) {
                let data = shape(&mut dice, kind.min(7), cx, cy, r * 0.7);
                (scene.add_path(data), if dice.one_in(2) { FillRule::EvenOdd } else { FillRule::NonZero })
            } else {
                (page, FillRule::NonZero)
            };
            let matrix = match dice.below(50) {
                0 => odd,
                1 if dice.one_in(4) => flat,
                _ => identity,
            };
            push_fill(&mut scene, path, rule, Some(id), Paint::Rgb(rgb), alpha, matrix);
        }
    }
    // Sin recorte: un fondo entero vale, uno parcial la rechaza.
    if dice.one_in(3) {
        let rgb = color(&mut dice);
        push_fill(&mut scene, page, FillRule::NonZero, None, Paint::Rgb(rgb), 0.7, identity);
    }
    if dice.one_in(12) {
        let data = shape(&mut dice, 0, 100.0, 100.0, 60.0);
        let path = scene.add_path(data);
        push_fill(&mut scene, path, FillRule::NonZero, None, Paint::Rgb([0.2, 0.4, 0.6]), 1.0, identity);
    }
    // Defectos que no se cogen por aquí.
    let root = scene.root.index();
    let at = dice.below(scene.nodes[root].ops.len().max(1) as u64) as usize;
    let defect = dice.below(40);
    if at < scene.nodes[root].ops.len() {
        let Op::Fill { path, to_node, rule, paint, state } = scene.nodes[root].ops[at] else { unreachable!() };
        match defect {
            0 => scene.states[state.index()].blend = Blend::Multiply,
            1 => {
                let node = scene.add_node(Node::default());
                scene.states[state.index()].soft_mask = Some(SoftMask { node, to_node: Matrix::identity(), params: None });
            }
            2 => scene.nodes[root].bbox = Some(Rect::new(0.0, 0.0, 150.0, 150.0)),
            3 => scene.nodes[root].group = Some(Group { isolated: true, knockout: false }),
            4 => {
                let cell = scene.add_node(Node::default());
                let tiling = scene.add_tiling(Tiling { cell, to_node: Matrix::identity(), bbox: Rect::new(0.0, 0.0, 4.0, 4.0), x_step: 4.0, y_step: 4.0 });
                scene.paints[paint.index()] = Paint::Tiling(tiling);
            }
            5 => {
                let style = scene.add_stroke(StrokeStyle { width: 2.0, cap: LineCap::Butt, join: LineJoin::Miter, miter_limit: 10.0, dash: Vec::new(), dash_phase: 0.0 });
                scene.nodes[root].ops[at] = Op::Stroke { path, to_node, style, paint, state };
            }
            6 => {
                let node = scene.add_node(Node::default());
                scene.nodes[root].ops[at] = Op::Child { node, to_node, state };
            }
            _ => {
                let _ = rule;
            }
        }
    }
    Case { scene, view, samples: 1, seed: 0 }
}

/// `referencia-fastr shrink-stream PDF PAGINA LADO`: lo que dibuja Rust en flujo. `I ancho alto` y los bytes, `N` si no
/// lo coge, o `E error`.
pub fn stream(path: &str, page: u32, side: u32) -> Vec<u8> {
    let run = || -> Result<Option<crate::image::Image>, crate::error::Error> {
        let doc = crate::document::Document::open(std::path::Path::new(path))?;
        let tree = crate::pages::PageTree::open(&doc)?;
        let info = tree.page(&doc, page)?;
        let view = View::new(&info, side);
        crate::content::render_page_streaming(&doc, &info, &view)
    };
    match run() {
        Ok(Some(image)) => {
            let mut out = format!("I {} {}\n", image.width, image.height).into_bytes();
            out.extend_from_slice(&image.rgb);
            out
        }
        Ok(None) => b"N".to_vec(),
        Err(e) => format!("E {e}").into_bytes(),
    }
}

/// `referencia-fastr shrink-cut FICHERO`: registros `u64 largo, u64 objetivo, bytes`.
pub fn cuts(path: &str) {
    let data = std::fs::read(path).unwrap();
    let mut at = 0;
    let mut out = std::io::stdout().lock();
    while at + 16 <= data.len() {
        let n = u64::from_le_bytes(data[at..at + 8].try_into().unwrap()) as usize;
        let target = u64::from_le_bytes(data[at + 8..at + 16].try_into().unwrap()) as usize;
        let (code, cut, closes) = cut::probe(&data[at + 16..at + 16 + n], target);
        writeln!(out, "{code} {cut} {}", u8::from(closes)).unwrap();
        at += 16 + n;
    }
}

/// `referencia-fastr shrink-sort FICHERO`: registros `u32 n` y `n` pares `(f32, i32)`; la ordenación de los cruces.
pub fn sorts(path: &str) {
    let data = std::fs::read(path).unwrap();
    let word = |at: usize| u32::from_le_bytes(data[at..at + 4].try_into().unwrap());
    let mut at = 0;
    let mut out = std::io::stdout().lock();
    while at + 4 <= data.len() {
        let n = word(at) as usize;
        at += 4;
        let mut cross: Vec<(f32, i32)> = (0..n).map(|i| (f32::from_bits(word(at + 8 * i)), word(at + 8 * i + 4) as i32)).collect();
        at += 8 * n;
        cross.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
        for (x, dir) in cross {
            write!(out, "{:08x}:{dir} ", x.to_bits()).unwrap();
        }
        writeln!(out).unwrap();
    }
}
