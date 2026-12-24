//! Mosaicos anidados cuyas celdas tienen figuras: polígonos, curvas, estrellas, huecos, trazados girados y defectos que
//! el modelo ha de rechazar. `case(semilla)` al azar; `special(n)` va a los topes.

use super::gen_scene::Case;
use crate::geom::{Matrix, Point, Rect};
use crate::scene::*;
use crate::view::View;

struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Rng {
        let mut r = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
        for _ in 0..8 {
            r.next();
        }
        r
    }
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        (self.next() >> 11) % n
    }
    fn chance(&mut self, one_in: u64) -> bool {
        self.below(one_in) == 0
    }
    fn unit(&mut self) -> f64 {
        (self.next() >> 11) as f64 / (1u64 << 53) as f64
    }
    fn between(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * self.unit()
    }
    fn pick<T: Copy>(&mut self, values: &[T]) -> T {
        values[self.below(values.len() as u64) as usize]
    }
    fn color(&mut self) -> [f32; 3] {
        if self.chance(30) {
            return [-0.0, 1.5, -0.25];
        }
        [0; 3].map(|_| self.below(256) as f32 / 255.0)
    }
}

struct Gen {
    r: Rng,
    scene: Scene,
    /// Tiene algún defecto que el modelo no admite.
    defects: bool,
    made: Vec<TilingId>,
}

fn polygon(b: &mut PathBuilder, points: &[(f64, f64)]) {
    b.move_to(Point::new(points[0].0, points[0].1));
    for p in &points[1..] {
        b.line_to(Point::new(p.0, p.1));
    }
    b.close();
}

fn disc(b: &mut PathBuilder, x: f64, y: f64, r: f64) {
    let k = 0.552_284_749_8 * r;
    let at = |dx: f64, dy: f64| Point::new(x + dx, y + dy);
    b.move_to(at(r, 0.0));
    b.cubic_to(at(r, k), at(k, r), at(0.0, r));
    b.cubic_to(at(-k, r), at(-r, k), at(-r, 0.0));
    b.cubic_to(at(-r, -k), at(-k, -r), at(0.0, -r));
    b.cubic_to(at(k, -r), at(r, -k), at(r, 0.0));
    b.close();
}

fn star(b: &mut PathBuilder, x: f64, y: f64, r: f64, n: usize, turn: f64) {
    let points: Vec<(f64, f64)> = (0..n)
        .map(|i| {
            let a = (i * 2 % n) as f64 / n as f64 * std::f64::consts::TAU + turn;
            (x + r * a.cos(), y + r * a.sin())
        })
        .collect();
    polygon(b, &points);
}

/// Triángulos finos cruzados entre sí.
fn needles(b: &mut PathBuilder, count: usize, shift: f64) {
    for i in 0..count {
        let a = (i as f64 * 7.0 + shift) % 97.0;
        polygon(b, &[(a, 1.0), (99.0 - a, 99.0), (99.5 - a, 98.0)]);
    }
}

impl Gen {
    /// Un punto de la celda o sus alrededores, a veces en la rejilla de dieciseisavos o justo en su borde.
    fn point(&mut self, bbox: Rect) -> (f64, f64) {
        let mut at = |lo: f64, side: f64| match self.r.below(8) {
            0 => lo,
            1 => lo + side,
            2 => lo + side * self.r.below(17) as f64 / 16.0,
            3 => lo + side * self.r.between(-0.3, 1.3),
            _ => lo + side * self.r.unit(),
        };
        (at(bbox.x0(), bbox.width()), at(bbox.y0(), bbox.height()))
    }

    /// Una figura al azar; los defectos, solo si la escena los lleva.
    fn figure(&mut self, bbox: Rect) -> (PathId, FillRule) {
        let mut b = PathBuilder::new();
        let mut rule = if self.r.chance(3) { FillRule::EvenOdd } else { FillRule::NonZero };
        let side = bbox.width().min(bbox.height());
        let (x, y) = self.point(bbox);
        match self.r.below(16) {
            0 => {
                let p = [(x, y), self.point(bbox), self.point(bbox)];
                polygon(&mut b, &p);
            }
            1 => {
                let n = 3 + self.r.below(10) as usize;
                let p: Vec<_> = (0..n).map(|_| self.point(bbox)).collect();
                polygon(&mut b, &p);
            }
            2 | 3 => disc(&mut b, x, y, side * self.r.between(0.02, 0.5)),
            4 => {
                let n = self.r.pick(&[5, 7, 9, 11]);
                let turn = self.r.between(0.0, 6.0);
                star(&mut b, x, y, side * self.r.between(0.05, 0.45), n, turn);
            }
            5 => {
                // Rectángulo girado.
                let (sin, cos) = self.r.between(0.0, 6.3).sin_cos();
                let (w, h) = (side * self.r.between(0.02, 0.6), side * self.r.between(0.01, 0.3));
                let at = |u: f64, v: f64| (x + u * cos - v * sin, y + u * sin + v * cos);
                polygon(&mut b, &[at(0.0, 0.0), at(w, 0.0), at(w, h), at(0.0, h)]);
            }
            6 => {
                // Curvas sueltas, abiertas o no.
                b.move_to(Point::new(x, y));
                for _ in 0..1 + self.r.below(3) {
                    let p = [self.point(bbox), self.point(bbox), self.point(bbox)].map(|p| Point::new(p.0, p.1));
                    b.cubic_to(p[0], p[1], p[2]);
                }
                if self.r.chance(2) {
                    b.close();
                }
            }
            7 => {
                // Letra: contorno de curvas con su agujero.
                disc(&mut b, x, y, side * 0.3);
                disc(&mut b, x + side * 0.02, y, side * 0.15);
                rule = FillRule::EvenOdd;
            }
            8 => {
                // Tras cerrar se sigue desde el comienzo; y subtrazados que no llegan a figura.
                let p: Vec<_> = (0..3).map(|_| self.point(bbox)).collect();
                polygon(&mut b, &p);
                let q = self.point(bbox);
                b.line_to(Point::new(q.0, q.1));
                let q = self.point(bbox);
                b.line_to(Point::new(q.0, q.1));
                let q = self.point(bbox);
                b.move_to(Point::new(q.0, q.1));
                b.line_to(Point::new(q.0 + 1.0, q.1));
                b.move_to(Point::new(q.0, q.1));
            }
            9 => {
                // Peine de lados rectos: con muchos dientes la cuadrícula deja de seguirlos.
                let teeth = self.r.pick(&[4, 30, 70, 140]);
                let pitch = bbox.width() / teeth as f64;
                for i in 0..teeth {
                    let left = bbox.x0() + i as f64 * pitch;
                    b.rect(Rect::new(left + 0.1 * pitch, y, left + 0.55 * pitch, y + side * 0.3));
                }
                polygon(&mut b, &[(x, y), self.point(bbox), self.point(bbox)]);
            }
            10 => {
                let count = self.r.pick(&[3, 20, 60]);
                let shift = self.r.unit();
                needles(&mut b, count, shift);
            }
            11 => {
                // Dos triángulos que comparten un lado, y uno repetido.
                let (p, q, s, t) = ((x, y), self.point(bbox), self.point(bbox), self.point(bbox));
                polygon(&mut b, &[p, q, s]);
                polygon(&mut b, &[q, p, t]);
                polygon(&mut b, &[p, q, s]);
            }
            12 => {
                // Casi horizontales y casi verticales.
                let e = self.r.pick(&[1e-12, 1e-9, 1e-6, 1e-3]);
                let (w, h) = (side * 0.4, side * 0.4);
                polygon(&mut b, &[(x, y), (x + w, y + e), (x + w + e, y + h), (x - e, y + h - e)]);
            }
            13 if self.defects && self.r.chance(3) => {
                let bad = self.r.pick(&[f64::NAN, f64::INFINITY, 1e300, 1e9, 3e5]);
                if self.r.chance(2) {
                    polygon(&mut b, &[(x, y), (bad, y + 1.0), (x, y + 2.0)]);
                } else {
                    b.move_to(Point::new(x, y));
                    b.cubic_to(Point::new(bad, y), Point::new(x, bad), Point::new(x + 1.0, y + 1.0));
                    b.close();
                }
            }
            14 if self.r.chance(4) => {
                // Muchos vértices: cerca del tope de bordes o por encima.
                let n = self.r.pick(&[600, 1900, 4090, 4100, 9000]);
                let p: Vec<_> = (0..n)
                    .map(|i| {
                        let a = i as f64 / n as f64 * std::f64::consts::TAU;
                        (x + side * 0.4 * a.cos(), y + side * 0.4 * a.sin())
                    })
                    .collect();
                polygon(&mut b, &p);
            }
            _ => {
                let w = side * self.r.between(0.05, 0.7);
                b.rect(Rect::new(x, y, x + w, y + w * 0.5));
                polygon(&mut b, &[(x, y), self.point(bbox), self.point(bbox)]);
            }
        }
        (self.scene.add_path(b.finish()), rule)
    }

    fn matrix(&mut self, bbox: Rect) -> MatrixId {
        if !self.r.chance(5) {
            return MatrixId(0);
        }
        let (sin, cos) = self.r.between(-3.2, 3.2).sin_cos();
        let (cx, cy) = (bbox.x0() + 0.5 * bbox.width(), bbox.y0() + 0.5 * bbox.height());
        let s = self.r.between(0.5, 1.2);
        let turned = match self.r.below(4) {
            0 => Matrix::new(s, 0.0, s * 0.5, s, -cy * s * 0.5 + cx * (1.0 - s), cy * (1.0 - s)),
            1 if self.defects => Matrix::new(1.0, 1.0, 1.0, 1.0, 0.0, 0.0),
            _ => Matrix::new(
                s * cos,
                s * sin,
                -s * sin,
                s * cos,
                cx - s * (cos * cx - sin * cy),
                cy - s * (sin * cx + cos * cy),
            ),
        };
        self.scene.add_matrix(turned)
    }

    fn push(&mut self, node: NodeId, path: PathId, to_node: MatrixId, rule: FillRule, paint: Paint) {
        let paint = self.scene.add_paint(paint);
        let state = self.scene.add_state(State::default());
        self.scene.nodes[node.index()].ops.push(Op::Fill { path, to_node, rule, paint, state });
    }

    fn rect(&mut self, node: NodeId, rect: Rect, paint: Paint) {
        let mut b = PathBuilder::new();
        b.rect(rect);
        let path = self.scene.add_path(b.finish());
        self.push(node, path, MatrixId(0), FillRule::NonZero, paint);
    }

    fn child_matrix(&mut self) -> Matrix {
        let s = self.r.pick(&[0.6, 0.5, 0.25, 0.1, 0.1, 0.1, 0.05, 1.0, 0.013]);
        let (e, f) = (self.r.between(-7.0, 7.0), self.r.between(-7.0, 7.0));
        match self.r.below(4) {
            0 => Matrix::new(s, 0.0, 0.0, s, 0.0, 0.0),
            1 => Matrix::new(s, 0.0, 0.0, -s, e, f),
            _ => {
                let (sin, cos) = self.r.between(-0.6, 0.6).sin_cos();
                Matrix::new(s * cos, s * sin, -s * sin, s * cos, e, f)
            }
        }
    }

    fn tiling(&mut self, level: usize) -> TilingId {
        if !self.made.is_empty() && self.r.chance(3) {
            let i = self.r.below(self.made.len() as u64) as usize;
            return self.made[i];
        }
        // Casillas como las de `babel`, con la caja descentrada, u otras.
        let bbox = match self.r.below(4) {
            0 => Rect::new(-12.0, -70.0, 88.0, 30.0),
            1 => Rect::new(0.0, 0.0, 10.0, 10.0),
            2 => Rect::new(3.0, -5.0, 3.0 + 64.0, -5.0 + 48.0),
            _ => Rect::new(0.0, 0.0, 100.0, 100.0),
        };
        let cell = self.cell(bbox, level);
        let to_node = self.child_matrix();
        let id = self.scene.add_tiling(Tiling { cell, to_node, bbox, x_step: bbox.width(), y_step: bbox.height() });
        self.made.push(id);
        id
    }

    fn cell(&mut self, bbox: Rect, level: usize) -> NodeId {
        let node = self.scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
        let plain = self.r.color();
        if !(self.defects && self.r.chance(6)) {
            self.rect(node, bbox, Paint::Rgb(plain));
        }
        let count = if level > 0 { 1 + self.r.below(3) } else { 0 };
        for _ in 0..count {
            let child = self.tiling(level - 1);
            if self.r.chance(5) {
                // El hijo pinta una figura.
                let (path, rule) = self.figure(bbox);
                let to_node = self.matrix(bbox);
                self.push(node, path, to_node, rule, Paint::Tiling(child));
            } else {
                let (x, y) = self.point(bbox);
                let (w, h) = (bbox.width() * self.r.between(0.1, 0.9), bbox.height() * self.r.between(0.1, 0.9));
                self.rect(node, Rect::new(x, y, x + w, y + h), Paint::Tiling(child));
            }
        }
        // Una madre solo de rectángulos sobre hijos con figuras.
        if level > 0 && self.r.chance(5) {
            return node;
        }
        let many = if self.r.chance(60) { 260 } else { 1 + self.r.below(5) };
        for _ in 0..many {
            let color = Paint::Rgb(self.r.color());
            if self.r.chance(10) {
                let (x, y) = self.point(bbox);
                let mut b = PathBuilder::new();
                b.rect(Rect::new(x, y, x + bbox.width() * 0.3, y + bbox.height() * 0.2));
                let path = self.scene.add_path(b.finish());
                let style = self.scene.add_stroke(StrokeStyle {
                    width: self.r.between(0.01, 0.1) * bbox.width(),
                    cap: LineCap::Butt,
                    join: LineJoin::Miter,
                    miter_limit: 10.0,
                    dash: Vec::new(),
                    dash_phase: 0.0,
                });
                let paint = self.scene.add_paint(color);
                let state = self.scene.add_state(State::default());
                self.scene.nodes[node.index()].ops.push(Op::Stroke { path, to_node: MatrixId(0), style, paint, state });
                continue;
            }
            let (path, rule) = if many > 100 {
                let mut b = PathBuilder::new();
                let p = [self.point(bbox), self.point(bbox), self.point(bbox)];
                polygon(&mut b, &p);
                (self.scene.add_path(b.finish()), FillRule::NonZero)
            } else {
                self.figure(bbox)
            };
            let to_node = self.matrix(bbox);
            self.push(node, path, to_node, rule, color);
        }
        node
    }
}

fn done(scene: Scene, side: u32, page_to_pixel: Matrix) -> Case {
    Case { scene, view: View { width: side, height: side, page_to_pixel }, samples: 1, seed: 0 }
}

/// Pinta `tiling` en la franja `rect` de la página, con su patrón puesto por `m`.
fn place(g: &mut Gen, tiling: TilingId, m: Matrix, rect: Rect) -> TilingId {
    let t = g.scene.tilings[tiling.index()].clone();
    let placed = g.scene.add_tiling(Tiling { to_node: m, ..t });
    g.rect(NodeId(0), rect, Paint::Tiling(placed));
    placed
}

pub fn case(seed: u64) -> Case {
    let mut r = Rng::new(seed ^ 0x5eed_f165);
    let size = r.pick(&[48.0, 96.0, 160.0]);
    let defects = r.chance(5);
    let mut g = Gen { r, scene: Scene::new(), defects, made: Vec::new() };
    let levels = 1 + g.r.below(3) as usize;
    let root = g.tiling(levels);
    let copies = 1 + g.r.below(3);
    let height = size / copies as f64;
    for i in 0..copies {
        // De 3 a 600 píxeles por celda de 100.
        let s = g.r.pick(&[0.03, 0.3, 0.7, 1.0, 1.6, 6.0]) * g.r.between(0.8, 1.2);
        let m = match g.r.below(5) {
            0 => Matrix::new(s, 0.0, 0.0, -s, 0.3, size + 0.7),
            1 => Matrix::new(0.0, s, -s, 0.0, size, 0.0),
            2 => {
                let (sin, cos) = g.r.between(-3.2, 3.2).sin_cos();
                Matrix::new(s * cos, s * sin, -s * sin, s * cos, 3.0, 5.0)
            }
            // Periodo entero en píxeles.
            3 => {
                let t = &g.scene.tilings[root.index()];
                let k = (10.0 + g.r.below(70) as f64) / t.bbox.width();
                Matrix::new(k, 0.0, 0.0, k, 0.0, 0.0)
            }
            _ => Matrix::new(s, 0.0, 0.0, s, 0.37, -0.21),
        };
        let top = i as f64 * height;
        place(&mut g, root, m, Rect::new(0.0, top, size, top + height));
    }
    let page_to_pixel = match g.r.below(5) {
        0 => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, size),
        1 => Matrix::new(0.7, 0.3, -0.3, 0.7, size / 4.0, 0.0),
        2 => Matrix::new(2.0, 0.0, 0.0, 2.0, -size / 2.0, -size / 3.0),
        _ => Matrix::identity(),
    };
    done(g.scene, size as u32, page_to_pixel)
}

/// Un anidado de `levels` niveles cuyas celdas son `ops` más un hijo en cada mitad.
fn chain(g: &mut Gen, levels: usize, figures: impl Fn(&mut Gen, NodeId, usize)) -> TilingId {
    let bbox = Rect::new(0.0, 0.0, 100.0, 100.0);
    let mut below: Option<TilingId> = None;
    for level in 0..levels {
        let node = g.scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
        g.rect(node, bbox, Paint::Rgb([0.9, 0.8, 0.3]));
        if let Some(child) = below {
            g.rect(node, Rect::new(0.0, 0.0, 50.0, 100.0), Paint::Tiling(child));
            g.rect(node, Rect::new(50.0, 0.0, 100.0, 100.0), Paint::Tiling(child));
        }
        figures(g, node, level);
        let (sin, cos) = (0.3 + 0.2 * level as f64).sin_cos();
        let to_node = Matrix::new(0.1 * cos, 0.1 * sin, -0.1 * sin, 0.1 * cos, 1.7, -2.3);
        below = Some(g.scene.add_tiling(Tiling { cell: node, to_node, bbox, x_step: 100.0, y_step: 100.0 }));
    }
    below.expect("un nivel")
}

pub const SPECIAL: u32 = 24;

pub fn special(n: u32) -> Case {
    let mut g = Gen { r: Rng::new(u64::from(n) + 77), scene: Scene::new(), defects: false, made: Vec::new() };
    let (kind, v) = (n % 6, (n / 6) as usize);
    let size = 120.0;
    let whole = Rect::new(0.0, 0.0, size, size);
    let identity = Matrix::identity();
    let color = Paint::Rgb([0.1, 0.3, 0.6]);
    match kind {
        // Muchas celdas pesadas y distintas: se gasta el presupuesto de operaciones de las formas.
        0 => {
            let cells = [8, 30, 90, 200][v];
            let mut ops = Vec::new();
            let bbox = Rect::new(0.0, 0.0, 100.0, 100.0);
            for i in 0..cells {
                let node = g.scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
                g.rect(node, bbox, Paint::Rgb([1.0; 3]));
                let mut b = PathBuilder::new();
                needles(&mut b, 60, i as f64 * 0.013);
                let path = g.scene.add_path(b.finish());
                g.push(node, path, MatrixId(0), FillRule::EvenOdd, color.clone());
                let mut b = PathBuilder::new();
                b.rect(bbox);
                let path_all = g.scene.add_path(b.finish());
                for _ in 0..40 {
                    g.push(node, path_all, MatrixId(0), FillRule::NonZero, Paint::Rgb([0.5; 3]));
                }
                g.push(node, path, MatrixId(0), FillRule::EvenOdd, color.clone());
                ops.push(g.scene.add_tiling(Tiling { cell: node, to_node: identity, bbox, x_step: 100.0, y_step: 100.0 }));
            }
            let mother = g.scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
            g.rect(mother, bbox, Paint::Rgb([0.7; 3]));
            for (i, child) in ops.iter().enumerate() {
                let y = i as f64 * 100.0 / ops.len() as f64;
                g.rect(mother, Rect::new(0.0, y, 100.0, y + 100.0 / ops.len() as f64), Paint::Tiling(*child));
            }
            let root = g.scene.add_tiling(Tiling { cell: mother, to_node: identity, bbox, x_step: 100.0, y_step: 100.0 });
            g.rect(NodeId(0), whole, Paint::Tiling(root));
        }
        // Celdas de muchos trapecios, todas distintas: se llenan los bytes del modelo.
        1 => {
            let cells = [2, 40, 90, 130][v];
            let bbox = Rect::new(0.0, 0.0, 100.0, 100.0);
            let mut ids = Vec::new();
            for i in 0..cells {
                let node = g.scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
                g.rect(node, bbox, Paint::Rgb([1.0; 3]));
                let mut b = PathBuilder::new();
                for k in 0..400 {
                    let x = 2.0 + (k % 20) as f64 * 4.8 + i as f64 * 0.001;
                    let y = 2.0 + (k / 20) as f64 * 4.8;
                    polygon(&mut b, &[(x, y), (x + 3.0, y + 0.7), (x + 1.1, y + 3.9)]);
                }
                let path = g.scene.add_path(b.finish());
                g.push(node, path, MatrixId(0), FillRule::NonZero, color.clone());
                ids.push(g.scene.add_tiling(Tiling { cell: node, to_node: identity, bbox, x_step: 100.0, y_step: 100.0 }));
            }
            let mother = g.scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
            g.rect(mother, bbox, Paint::Rgb([0.7; 3]));
            for (i, child) in ids.iter().enumerate() {
                let y = i as f64 * 100.0 / ids.len() as f64;
                g.rect(mother, Rect::new(0.0, y, 100.0, y + 100.0 / ids.len() as f64), Paint::Tiling(*child));
            }
            let root = g.scene.add_tiling(Tiling { cell: mother, to_node: identity, bbox, x_step: 100.0, y_step: 100.0 });
            g.rect(NodeId(0), whole, Paint::Tiling(root));
        }
        // Muchas figuras superpuestas en cadena: se gasta el trabajo del píxel y el de los tramos.
        2 => {
            let levels = [3, 5, 7, 9][v];
            let root = chain(&mut g, levels, |g, node, level| {
                for k in 0..30 {
                    let mut b = PathBuilder::new();
                    let x = 5.0 + (k * 37 % 90) as f64;
                    let y = 5.0 + (k * 53 % 90) as f64 + level as f64 * 0.1;
                    disc(&mut b, x, y, 9.0);
                    let path = g.scene.add_path(b.finish());
                    g.push(node, path, MatrixId(0), FillRule::NonZero, Paint::Rgb([(k % 3) as f32 / 2.0; 3]));
                }
            });
            let s = [0.9, 3.0, 0.11, 0.55][v];
            place(&mut g, root, Matrix::new(s, 0.0, 0.0, s, 0.37, -0.2), whole);
        }
        // Página grande: a cada tramo le toca poco.
        3 => {
            let root = chain(&mut g, [2, 2, 6, 8][v], |g, node, _| {
                let mut b = PathBuilder::new();
                needles(&mut b, 40, 0.5);
                let path = g.scene.add_path(b.finish());
                g.push(node, path, MatrixId(0), FillRule::EvenOdd, Paint::Rgb([0.2, 0.1, 0.4]));
            });
            let side = [600.0, 330.0, 440.0, 380.0][v];
            let k = side / 120.0;
            place(&mut g, root, Matrix::new(0.21 * k, 0.04 * k, -0.04 * k, 0.21 * k, 0.37, -0.2), Rect::new(0.0, 0.0, side, side));
            return done(g.scene, side as u32, identity);
        }
        // El mismo mosaico a dos escalas muy distintas, desde un nodo hijo y una máscara: las curvas se aplanan para la mayor.
        4 => {
            let root = chain(&mut g, 2, |g, node, _| {
                let mut b = PathBuilder::new();
                disc(&mut b, 50.0, 50.0, 41.0);
                let path = g.scene.add_path(b.finish());
                g.push(node, path, MatrixId(0), FillRule::NonZero, Paint::Rgb([0.2, 0.7, 0.4]));
            });
            let big = [0.2, 1.3, 7.0, 40.0][v];
            place(&mut g, root, Matrix::new(0.2, 0.0, 0.0, 0.2, 0.0, 0.0), Rect::new(0.0, 0.0, size, 60.0));
            let t = g.scene.tilings[root.index()].clone();
            let placed = g.scene.add_tiling(Tiling { to_node: identity, ..t });
            let inner = g.scene.add_node(Node { bbox: None, group: None, ops: Vec::new() });
            g.rect(inner, Rect::new(0.0, 0.0, 100.0, 100.0), Paint::Tiling(placed));
            let to_node = g.scene.add_matrix(Matrix::new(big, 0.0, 0.0, big * 0.5, 3.0, 60.0));
            let state = g.scene.add_state(State::default());
            g.scene.nodes[0].ops.push(Op::Child { node: inner, to_node, state });
        }
        // Las mismas figuras en otro orden de subtrazados comparten forma, con otros colores.
        _ => {
            let order = [1usize, 3, 7, 11][v];
            let root = chain(&mut g, 4, |g, node, level| {
                let mut b = PathBuilder::new();
                for k in 0..12 {
                    let k = (k * order + level) % 12;
                    let x = 4.0 + (k * 8) as f64;
                    polygon(&mut b, &[(x, 10.0 + k as f64), (x + 9.0, 40.0), (x + 2.0, 88.0)]);
                }
                let path = g.scene.add_path(b.finish());
                g.push(node, path, MatrixId(0), FillRule::NonZero, Paint::Rgb([level as f32 / 4.0, 0.2, 0.6]));
            });
            place(&mut g, root, Matrix::new(0.8, 0.0, 0.0, 0.8, 0.37, -0.2), whole);
        }
    }
    done(g.scene, size as u32, identity)
}

fn plain(g: &mut Gen, bbox: Rect) -> NodeId {
    let node = g.scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
    g.rect(node, bbox, Paint::Rgb([0.9, 0.8, 0.3]));
    node
}

fn tile(g: &mut Gen, cell: NodeId, bbox: Rect, to_node: Matrix) -> TilingId {
    g.scene.add_tiling(Tiling { cell, to_node, bbox, x_step: bbox.width(), y_step: bbox.height() })
}

/// Escenas hechas para gastar cada presupuesto del modelo y del pintor.
pub fn limit(n: u32) -> Case {
    let mut g = Gen { r: Rng::new(u64::from(n) + 991), scene: Scene::new(), defects: false, made: Vec::new() };
    let bbox = Rect::new(0.0, 0.0, 100.0, 100.0);
    let identity = Matrix::identity();
    let color = Paint::Rgb([0.1, 0.3, 0.6]);
    let size = 64.0;
    let whole = Rect::new(0.0, 0.0, size, size);
    match n {
        // Lados paralelos: cada celda cuesta millones de parejas y la tercera ya no tiene trabajo.
        // Cada hija va en su madre: la primera que falla deja sin compilar las demás de la suya.
        0 => {
            for i in 0..4 {
                let node = plain(&mut g, bbox);
                let mut b = PathBuilder::new();
                for k in 0..1360 {
                    let x = k as f64 * 0.073 + i as f64 * 0.001;
                    polygon(&mut b, &[(x, 1.0), (x + 0.03, 1.3), (x + 0.015, 99.0)]);
                }
                let path = g.scene.add_path(b.finish());
                g.push(node, path, MatrixId(0), FillRule::NonZero, color.clone());
                let child = tile(&mut g, node, bbox, identity);
                let mother = plain(&mut g, bbox);
                g.rect(mother, Rect::new(0.0, 0.0, 100.0, 100.0), Paint::Tiling(child));
                let root = tile(&mut g, mother, bbox, identity);
                let y = f64::from(i) * 16.0;
                place(&mut g, root, Matrix::new(0.3, 0.0, 0.0, 0.3, 0.37, -0.2), Rect::new(0.0, y, size, y + 16.0));
            }
        }
        // Lados que se cruzan todos con todos: demasiados cortes.
        1 => {
            let node = plain(&mut g, bbox);
            let mut b = PathBuilder::new();
            for k in 0..320 {
                let a = k as f64 * 0.3071 % 97.0;
                polygon(&mut b, &[(a, 1.0), (99.0 - a * 0.93, 99.0), (99.5 - a * 0.93, 98.0)]);
            }
            let path = g.scene.add_path(b.finish());
            g.push(node, path, MatrixId(0), FillRule::EvenOdd, color.clone());
            let child = tile(&mut g, node, bbox, identity);
            let mother = plain(&mut g, bbox);
            g.rect(mother, Rect::new(0.0, 0.0, 50.0, 100.0), Paint::Tiling(child));
            let root = tile(&mut g, mother, bbox, identity);
            place(&mut g, root, Matrix::new(0.3, 0.0, 0.0, 0.3, 0.37, -0.2), whole);
        }
        // Cuadrícula fina con todas las casillas mixtas: más trapecios que el tope.
        // `figt` de 1000 a 999999: `cortes * 1000 + inclinadas`.
        2..=999_999 => {
            let (cuts, slants) = if n >= 1000 { ((n / 1000) as usize, (n % 1000) as usize) } else { (60, 100 + 10 * n as usize) };
            let node = plain(&mut g, bbox);
            let pitch = 100.0 / cuts as f64;
            let mut b = PathBuilder::new();
            for k in 0..cuts {
                let at = k as f64 * pitch;
                b.rect(Rect::new(at, at, at + 0.5 * pitch, at + 0.5 * pitch));
            }
            let rects = g.scene.add_path(b.finish());
            g.push(node, rects, MatrixId(0), FillRule::NonZero, Paint::Rgb([0.5; 3]));
            let mut b = PathBuilder::new();
            for k in 0..slants {
                let x = k as f64 * 200.0 / slants as f64 - 100.0;
                let w = 100.0 / slants as f64;
                polygon(&mut b, &[(x, 0.0), (x + w, 0.0), (x + 100.0 + w, 100.0), (x + 100.0, 100.0)]);
            }
            let path = g.scene.add_path(b.finish());
            g.push(node, path, MatrixId(0), FillRule::NonZero, color.clone());
            let child = tile(&mut g, node, bbox, identity);
            let mother = plain(&mut g, bbox);
            g.rect(mother, Rect::new(0.0, 0.0, 50.0, 100.0), Paint::Tiling(child));
            let root = tile(&mut g, mother, bbox, identity);
            place(&mut g, root, Matrix::new(0.3, 0.0, 0.0, 0.3, 0.37, -0.2), whole);
        }
        // Damero de dos hijos a un cuarto, en cadena: cada píxel los parte en miles de trozos.
        _ => {
            // `modo * 100000000 + niveles * 1000000 + escala del hijo en centésimas * 1000 + escala de la
            // raíz en milésimas`. El modo aplasta en vertical la raíz (1), los hijos (2) o ambos (3): una
            // huella muy fina no la resuelve la textura.
            let (mode, levels) = (n / 100_000_000, n / 1_000_000 % 100);
            let (q, s) = (f64::from(n / 1000 % 1000) / 100.0, f64::from(n % 1000) / 1000.0);
            let squash = if mode & 2 != 0 { 0.02 } else { 1.0 };
            let wide = if mode & 1 != 0 { 1.0 } else { s };
            let mut below: Option<[TilingId; 2]> = None;
            for level in 0..levels {
                let node = plain(&mut g, bbox);
                if let Some(children) = below {
                    for (half, child) in children.into_iter().enumerate() {
                        let mut b = PathBuilder::new();
                        for k in 0..1600usize {
                            let (ix, iy) = (k % 40, k / 40);
                            if (ix + iy) % 2 == half {
                                let (x, y) = (ix as f64 * 2.5, iy as f64 * 2.5);
                                b.rect(Rect::new(x, y, x + 2.5, y + 2.5));
                            }
                        }
                        let path = g.scene.add_path(b.finish());
                        g.push(node, path, MatrixId(0), FillRule::NonZero, Paint::Tiling(child));
                    }
                }
                let mut b = PathBuilder::new();
                let shift = level as f64 * 3.0;
                polygon(&mut b, &[(5.0 + shift, 3.0), (93.0, 41.0 + shift), (31.0, 97.0)]);
                if level > 0 {
                    polygon(&mut b, &[(12.0 + shift, 9.0), (81.0, 44.0 + shift), (35.0, 86.0)]);
                }
                let path = g.scene.add_path(b.finish());
                g.push(node, path, MatrixId(0), FillRule::EvenOdd, Paint::Rgb([0.1, level as f32 / 5.0, 0.6]));
                below = Some([
                    tile(&mut g, node, bbox, Matrix::new(q, 0.0, 0.0, q * squash, 0.3, 0.7)),
                    tile(&mut g, node, bbox, Matrix::new(0.84 * q, 0.12 * q * squash, -0.12 * q, 0.84 * q * squash, 1.9, -1.1)),
                ]);
            }
            let root = below.expect("un nivel")[0];
            let t = g.scene.tilings[root.index()].clone();
            let placed = g.scene.add_tiling(Tiling { to_node: Matrix::new(wide, 0.0, 0.0, s, 0.37, -0.2), ..t });
            g.rect(NodeId(0), whole, Paint::Tiling(placed));
        }
    }
    done(g.scene, size as u32, identity)
}
