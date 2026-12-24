//! Escenas de mosaicos dentro de mosaicos. `case(semilla)` las genera al azar, con defectos que el modelo ha de rechazar;
//! `special(n)` son las de los topes: profundidad, muchas piezas, muchas huellas, muchas texturas y presupuestos.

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

fn rect_path(scene: &mut Scene, rect: Rect) -> PathId {
    let mut b = PathBuilder::new();
    b.rect(rect);
    scene.add_path(b.finish())
}

/// El mismo rectángulo recorrido al revés.
fn reversed_path(scene: &mut Scene, r: Rect) -> PathId {
    let mut b = PathBuilder::new();
    b.move_to(Point::new(r.x0(), r.y0()));
    b.line_to(Point::new(r.x0(), r.y1()));
    b.line_to(Point::new(r.x1(), r.y1()));
    b.line_to(Point::new(r.x1(), r.y0()));
    b.close();
    scene.add_path(b.finish())
}

fn fill_op(scene: &mut Scene, path: PathId, to_node: MatrixId, rule: FillRule, paint: Paint, state: State) -> Op {
    let paint = scene.add_paint(paint);
    let state = scene.add_state(state);
    Op::Fill { path, to_node, rule, paint, state }
}

fn push_rect(scene: &mut Scene, node: NodeId, rect: Rect, paint: Paint) {
    let path = rect_path(scene, rect);
    let op = fill_op(scene, path, MatrixId(0), FillRule::NonZero, paint, State::default());
    scene.nodes[node.index()].ops.push(op);
}

/// Un mosaico de lado `side` con esos rellenos.
fn tiling_of(scene: &mut Scene, side: f64, to_node: Matrix, ops: &[(Rect, Paint)]) -> TilingId {
    let bbox = Rect::new(0.0, 0.0, side, side);
    let cell = scene.add_node(Node { bbox: Some(bbox), group: None, ops: Vec::new() });
    for (rect, paint) in ops {
        push_rect(scene, cell, *rect, paint.clone());
    }
    scene.add_tiling(Tiling { cell, to_node, bbox, x_step: side, y_step: side })
}

struct Gen {
    r: Rng,
    scene: Scene,
    /// Tiene algún defecto que el modelo no admite.
    defects: bool,
    /// Los mosaicos ya hechos, para compartirlos.
    made: Vec<TilingId>,
}

impl Gen {
    fn defect(&mut self) -> bool {
        self.defects && self.r.chance(6)
    }

    /// Una coordenada de la celda: casi siempre en la rejilla de medios.
    fn at(&mut self, lo: f64, side: f64) -> f64 {
        let x = lo + side * self.r.unit();
        if self.r.chance(3) { x } else { (x * 2.0).floor() / 2.0 }
    }

    fn part(&mut self, bbox: Rect) -> Rect {
        let (x0, y0) = (self.at(bbox.x0(), bbox.width()), self.at(bbox.y0(), bbox.height()));
        let w = self.r.between(0.05, 0.8) * bbox.width();
        let h = self.r.between(0.05, 0.8) * bbox.height();
        Rect::new(x0, y0, x0 + w, y0 + h)
    }

    /// Del patrón del hijo a la celda.
    fn child_matrix(&mut self) -> Matrix {
        let s = self.r.pick(&[0.5, 0.25, 0.2, 0.125, 0.1, 0.0625, 0.05, 1.0, 0.013, 2.0]);
        let sy = if self.r.chance(3) { s * self.r.between(0.5, 2.0) } else { s };
        let (e, f) = (self.r.between(-7.0, 7.0), self.r.between(-7.0, 7.0));
        match self.r.below(8) {
            0..=2 => Matrix::new(s, 0.0, 0.0, sy, 0.0, 0.0),
            3 => Matrix::new(s, 0.0, 0.0, -sy, e, f),
            4 => Matrix::new(0.0, s, -sy, 0.0, e, f),
            5 => Matrix::new(s, 0.0, s * self.r.between(-1.0, 1.0), sy, e, f),
            6 if self.r.chance(6) => {
                let k = self.r.pick(&[30.0, 3000.0, 1e5]);
                Matrix::new(s * k, 0.0, 0.0, s / k, e, f)
            }
            _ => {
                let (sin, cos) = self.r.between(0.0, 6.3).sin_cos();
                Matrix::new(s * cos, s * sin, -sy * sin, sy * cos, e, f)
            }
        }
    }

    fn cell(&mut self, bbox: Rect, level: usize) -> NodeId {
        let group = match () {
            _ if self.defect() => Some(Group { isolated: true, knockout: true }),
            _ if self.r.chance(12) => Some(Group { isolated: self.r.chance(2), knockout: false }),
            _ => None,
        };
        let clip = match () {
            _ if self.defect() => Some(Rect::new(bbox.x0() + 1.0, bbox.y0(), bbox.x1(), bbox.y1())),
            _ if self.r.chance(8) => None,
            _ if self.r.chance(8) => Some(Rect::new(bbox.x0() - 2.0, bbox.y0() - 1.0, bbox.x1() + 3.0, bbox.y1())),
            _ => Some(bbox),
        };
        let node = self.scene.add_node(Node { bbox: clip, group, ops: Vec::new() });
        let plain = self.r.color();
        if !self.defect() {
            push_rect(&mut self.scene, node, bbox, Paint::Rgb(plain));
        }
        // Las celdas sin color propio pintan todo con el mismo.
        let uncoloured = self.r.chance(10);
        let count = if level > 0 { 1 + self.r.below(3) } else { 0 };
        for _ in 0..count {
            let child = self.tiling(level - 1);
            let rect = self.part(bbox);
            push_rect(&mut self.scene, node, rect, Paint::Tiling(child));
        }
        let many = if self.r.chance(30) { 40 } else { self.r.below(4) };
        for _ in 0..many {
            let color = if uncoloured { plain } else { self.r.color() };
            let rect = self.part(bbox);
            self.piece(node, bbox, rect, color);
        }
        if self.defect() {
            let op = self.broken_op(bbox);
            self.scene.nodes[node.index()].ops.push(op);
        }
        node
    }

    /// Una pieza lisa de la celda, rellena o con trazo.
    fn piece(&mut self, node: NodeId, bbox: Rect, rect: Rect, color: [f32; 3]) {
        let paint = self.scene.add_paint(Paint::Rgb(color));
        let state = self.scene.add_state(State::default());
        let to_node = if self.r.chance(6) {
            // Reflejada o girada un cuarto: sigue alineada con los ejes.
            let m = if self.r.chance(2) {
                Matrix::new(-1.0, 0.0, 0.0, 1.0, bbox.x0() + bbox.x1(), 0.0)
            } else {
                Matrix::new(0.0, 1.0, -1.0, 0.0, bbox.x0() + bbox.x1(), 0.0)
            };
            self.scene.add_matrix(m)
        } else {
            MatrixId(0)
        };
        if self.r.chance(4) {
            let mut b = PathBuilder::new();
            b.rect(rect);
            let path = self.scene.add_path(b.finish());
            let style = self.scene.add_stroke(StrokeStyle {
                width: self.r.between(0.01, 0.2) * bbox.width() * if self.r.chance(8) { 6.0 } else { 1.0 },
                cap: LineCap::Butt,
                join: LineJoin::Miter,
                miter_limit: self.r.pick(&[1.5, 10.0, std::f64::consts::SQRT_2]),
                dash: Vec::new(),
                dash_phase: 0.0,
            });
            self.scene.nodes[node.index()].ops.push(Op::Stroke { path, to_node, style, paint, state });
            return;
        }
        let (path, rule) = match self.r.below(8) {
            0 => (reversed_path(&mut self.scene, rect), FillRule::NonZero),
            1 | 2 => {
                // Un marco: dos rectángulos, por paridad o por bobinado contrario.
                let inner = Rect::new(
                    rect.x0() + 0.25 * rect.width(),
                    rect.y0() + 0.25 * rect.height(),
                    rect.x1() - 0.25 * rect.width(),
                    rect.y1() - 0.25 * rect.height(),
                );
                let even = self.r.chance(2);
                let mut b = PathBuilder::new();
                b.rect(rect);
                if even {
                    b.rect(inner);
                } else {
                    b.move_to(Point::new(inner.x0(), inner.y0()));
                    b.line_to(Point::new(inner.x0(), inner.y1()));
                    b.line_to(Point::new(inner.x1(), inner.y1()));
                    b.line_to(Point::new(inner.x1(), inner.y0()));
                }
                (self.scene.add_path(b.finish()), if even { FillRule::EvenOdd } else { FillRule::NonZero })
            }
            _ => (rect_path(&mut self.scene, rect), FillRule::NonZero),
        };
        let paint_id = paint;
        self.scene.nodes[node.index()].ops.push(Op::Fill { path, to_node, rule, paint: paint_id, state });
    }

    /// Algo que el modelo no compila.
    fn broken_op(&mut self, bbox: Rect) -> Op {
        let rect = self.part(bbox);
        let gray = Paint::Rgb([0.5; 3]);
        match self.r.below(11) {
            0 => {
                let mut b = PathBuilder::new();
                b.move_to(Point::new(rect.x0(), rect.y0()));
                b.cubic_to(Point::new(rect.x1(), rect.y0()), Point::new(rect.x1(), rect.y1()), Point::new(rect.x0(), rect.y1()));
                b.close();
                let path = self.scene.add_path(b.finish());
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, gray, State::default())
            }
            1 => {
                let mut b = PathBuilder::new();
                b.move_to(Point::new(rect.x0(), rect.y0()));
                b.line_to(Point::new(rect.x1(), rect.y0()));
                b.line_to(Point::new(rect.x0(), rect.y1()));
                b.close();
                let path = self.scene.add_path(b.finish());
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, gray, State::default())
            }
            2 => {
                let turned = self.scene.add_matrix(Matrix::new(0.8, 0.6, -0.6, 0.8, 0.0, 0.0));
                let path = rect_path(&mut self.scene, rect);
                fill_op(&mut self.scene, path, turned, FillRule::NonZero, gray, State::default())
            }
            3 => {
                let path = rect_path(&mut self.scene, rect);
                let state = State { fill_alpha: 0.5, ..State::default() };
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, gray, state)
            }
            4 => {
                let path = rect_path(&mut self.scene, rect);
                let state = State { blend: Blend::Multiply, ..State::default() };
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, gray, state)
            }
            5 => {
                let path = rect_path(&mut self.scene, rect);
                let clip = self.scene.add_clip(Clip { parent: None, path, to_node: Matrix::identity(), rule: FillRule::NonZero });
                let state = State { clip: Some(clip), ..State::default() };
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, gray, state)
            }
            6 => {
                let path = rect_path(&mut self.scene, rect);
                let style = self.scene.add_stroke(StrokeStyle {
                    width: 1.0,
                    cap: LineCap::Butt,
                    join: self.r.pick(&[LineJoin::Round, LineJoin::Bevel, LineJoin::Miter]),
                    miter_limit: 1.0,
                    dash: if self.r.chance(2) { vec![1.0, 1.0] } else { Vec::new() },
                    dash_phase: 0.0,
                });
                let paint = self.scene.add_paint(gray);
                let state = self.scene.add_state(State::default());
                Op::Stroke { path, to_node: MatrixId(0), style, paint, state }
            }
            7 => {
                let child = self.scene.add_node(Node { bbox: None, group: None, ops: Vec::new() });
                let state = self.scene.add_state(State::default());
                Op::Child { node: child, to_node: MatrixId(0), state }
            }
            8 => {
                // Un hijo cuyo paso no es su caja.
                let side = 4.0;
                let cell = self.scene.add_node(Node { bbox: None, group: None, ops: Vec::new() });
                push_rect(&mut self.scene, cell, Rect::new(0.0, 0.0, side, side), gray.clone());
                let t = self.scene.add_tiling(Tiling {
                    cell,
                    to_node: Matrix::identity(),
                    bbox: Rect::new(0.0, 0.0, side, side),
                    x_step: side * 1.5,
                    y_step: -side,
                });
                let path = rect_path(&mut self.scene, rect);
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, Paint::Tiling(t), State::default())
            }
            9 => {
                // Un mosaico sin colocar: su matriz no tiene inversa.
                let side = 4.0;
                let flat = Matrix::new(1.0, 2.0, 2.0, 4.0, 0.0, 0.0);
                let t = tiling_of(&mut self.scene, side, flat, &[(Rect::new(0.0, 0.0, side, side), gray.clone())]);
                let path = rect_path(&mut self.scene, rect);
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, Paint::Tiling(t), State::default())
            }
            _ => {
                // Un color que no es un número.
                let path = rect_path(&mut self.scene, rect);
                fill_op(&mut self.scene, path, MatrixId(0), FillRule::NonZero, Paint::Rgb([f32::NAN, 0.0, 0.0]), State::default())
            }
        }
    }

    /// Un mosaico con `level` niveles de hijos como mucho.
    fn tiling(&mut self, level: usize) -> TilingId {
        if !self.made.is_empty() && self.r.chance(4) {
            return self.r.pick(&self.made.clone());
        }
        let side = self.r.pick(&[64.0, 10.0, 100.0, 7.3, 16.0]);
        let (ox, oy) = if self.r.chance(3) { (self.r.between(-20.0, 20.0).floor(), self.r.between(-20.0, 20.0)) } else { (0.0, 0.0) };
        let bbox = Rect::new(ox, oy, ox + side, oy + side * if self.r.chance(4) { 0.5 } else { 1.0 });
        let cell = self.cell(bbox, level);
        let to_node = self.child_matrix();
        let sign = |r: &mut Rng| if r.chance(8) { -1.0 } else { 1.0 };
        let (x_step, y_step) = (bbox.width() * sign(&mut self.r), bbox.height() * sign(&mut self.r));
        let t = self.scene.add_tiling(Tiling { cell, to_node, bbox, x_step, y_step });
        self.made.push(t);
        t
    }

    /// El mosaico `t` colocado con otra matriz.
    fn placed(&mut self, t: TilingId, to_node: Matrix) -> TilingId {
        let tiling = self.scene.tilings[t.index()].clone();
        self.scene.add_tiling(Tiling { to_node, ..tiling })
    }

    /// La matriz de un mosaico raíz en una página de `size` píxeles.
    fn root_matrix(&mut self, t: TilingId, size: f64) -> Matrix {
        let width = self.scene.tilings[t.index()].bbox.width();
        let (e, f) = (self.r.between(-20.0, 20.0), self.r.between(-20.0, 20.0));
        // Celdas de menos de un píxel, de unos pocos o mucho mayores que la página.
        let cell = match self.r.below(8) {
            0 => self.r.between(0.05, 1.0),
            1 => self.r.between(1.0, 8.0),
            2..=4 => self.r.between(8.0, size),
            5 => self.r.between(size, 20.0 * size),
            6 => self.r.between(1e3, 1e7),
            _ => self.r.between(20.0, 90.0),
        };
        let s = cell / width;
        match self.r.below(8) {
            // Periodo entero en píxeles.
            0 | 1 => {
                let s = self.r.pick(&[1.0, 3.0, 17.0, 48.0, 64.0, 100.0, 1024.0, 1025.0]) / width;
                let sy = if self.r.chance(3) { -s } else { s };
                if self.r.chance(2) { Matrix::new(s, 0.0, 0.0, sy, e.floor(), f.floor()) } else { Matrix::new(-s, 0.0, 0.0, sy, e, f) }
            }
            2 | 3 => {
                let (sin, cos) = self.r.between(0.0, 6.3).sin_cos();
                Matrix::new(s * cos, s * sin, -s * sin, s * cos, e, f)
            }
            4 => Matrix::new(s, s * self.r.between(-1.0, 1.0), 0.0, s * self.r.between(0.2, 2.0), e, f),
            // Muy sesgada: la huella de un píxel cruza muchas celdas.
            5 if self.r.chance(3) => Matrix::new(s * 400.0, 0.0, 0.0, s / 400.0, e, f),
            _ => Matrix::new(s, 0.0, 0.0, s * if self.r.chance(3) { -1.0 } else { 1.0 }, e, f),
        }
    }

    fn page_path(&mut self, size: f64) -> (PathId, FillRule) {
        let full = Rect::new(0.0, 0.0, size, size);
        match self.r.below(8) {
            0 => {
                let mut b = PathBuilder::new();
                let c = size / 2.0;
                let k = 0.5522847498 * c;
                b.move_to(Point::new(size, c));
                b.cubic_to(Point::new(size, c + k), Point::new(c + k, size), Point::new(c, size));
                b.cubic_to(Point::new(c - k, size), Point::new(0.0, c + k), Point::new(0.0, c));
                b.cubic_to(Point::new(0.0, c - k), Point::new(c - k, 0.0), Point::new(c, 0.0));
                b.cubic_to(Point::new(c + k, 0.0), Point::new(size, c - k), Point::new(size, c));
                b.close();
                (self.scene.add_path(b.finish()), FillRule::NonZero)
            }
            1 => {
                let mut b = PathBuilder::new();
                for i in 0..5 {
                    let angle = std::f64::consts::FRAC_PI_2 + i as f64 * 4.0 * std::f64::consts::PI / 5.0;
                    let p = Point::new(size * (0.5 + 0.5 * angle.cos()), size * (0.5 + 0.5 * angle.sin()));
                    if i == 0 {
                        b.move_to(p);
                    } else {
                        b.line_to(p);
                    }
                }
                b.close();
                (self.scene.add_path(b.finish()), if self.r.chance(2) { FillRule::EvenOdd } else { FillRule::NonZero })
            }
            2 => {
                let r = Rect::new(size * 0.13 + 0.4, size * 0.21, size * 0.87, size * 0.83 + 0.6);
                (rect_path(&mut self.scene, r), FillRule::NonZero)
            }
            _ => (rect_path(&mut self.scene, full), FillRule::NonZero),
        }
    }

    /// El estado con que la página pinta el mosaico.
    fn page_state(&mut self, size: f64) -> State {
        let clip = if self.r.chance(3) {
            let mut clip = None;
            for _ in 0..1 + self.r.below(2) {
                let (path, rule) = self.page_path(size);
                let to_node = if self.r.chance(2) {
                    Matrix::identity()
                } else {
                    Matrix::new(0.9, 0.2, -0.2, 0.9, size * 0.1, self.r.between(-3.0, 3.0))
                };
                clip = Some(self.scene.add_clip(Clip { parent: clip, path, to_node, rule }));
            }
            clip
        } else {
            None
        };
        let blend = if self.r.chance(6) { self.r.pick(&[Blend::Multiply, Blend::Screen, Blend::Difference, Blend::Hue]) } else { Blend::Normal };
        let fill_alpha = if self.r.chance(5) { self.r.pick(&[0.0, 0.5, 0.25, 0.999, 1.5]) } else { 1.0 };
        let soft_mask = if self.r.chance(8) {
            let node = self.scene.add_node(Node {
                bbox: None,
                group: Some(Group { isolated: true, knockout: false }),
                ops: Vec::new(),
            });
            let gray = self.r.color();
            push_rect(&mut self.scene, node, Rect::new(size * 0.2, 0.0, size * 0.8, size * 0.9), Paint::Rgb(gray));
            let to_node = if self.r.chance(6) { Matrix::new(0.0, 0.0, 0.0, 0.0, 0.0, 0.0) } else { Matrix::identity() };
            Some(SoftMask { node, to_node, params: None })
        } else {
            None
        };
        State { clip, blend, fill_alpha, stroke_alpha: fill_alpha, soft_mask }
    }
}

/// Lo que la página pinta con `root`: un relleno, un trazo, letras, dentro de un grupo o de la celda de otro mosaico.
fn paint_page(g: &mut Gen, root: TilingId, size: f64) {
    let top = NodeId(0);
    let state = g.page_state(size);
    match g.r.below(10) {
        0 => {
            let mut b = PathBuilder::new();
            b.rect(Rect::new(size * 0.2, size * 0.2, size * 0.8, size * 0.8));
            let path = g.scene.add_path(b.finish());
            let style = g.scene.add_stroke(StrokeStyle {
                width: g.r.between(0.0, size * 0.3),
                cap: LineCap::Round,
                join: LineJoin::Round,
                miter_limit: 10.0,
                dash: if g.r.chance(3) { vec![size * 0.1, size * 0.07] } else { Vec::new() },
                dash_phase: 0.0,
            });
            let paint = g.scene.add_paint(Paint::Tiling(root));
            let state = g.scene.add_state(state);
            g.scene.nodes[0].ops.push(Op::Stroke { path, to_node: MatrixId(0), style, paint, state });
        }
        1 => {
            let first = g.scene.glyphs.len() as u32;
            for i in 0..3 {
                let glyph = crate::font::glyph_for_code(b'B' + i);
                g.scene.glyphs.push(RunGlyph { glyph, x: f32::from(i) * 0.7 });
            }
            let k = size * 0.45;
            let paint = g.scene.add_paint(Paint::Tiling(root));
            let to_node = Matrix::new(k, 0.0, 0.0, -k, size * 0.05, size * 0.7);
            let run = g.scene.add_run(GlyphRun { to_node, paint, glyphs: first..first + 3 });
            let state = g.scene.add_state(state);
            g.scene.nodes[0].ops.push(Op::Glyphs { run, state });
        }
        2 => {
            // Dentro de un grupo.
            let child = g.scene.add_node(Node {
                bbox: Some(Rect::new(0.0, size * 0.1, size * 0.9, size)),
                group: Some(Group { isolated: g.r.chance(2), knockout: false }),
                ops: Vec::new(),
            });
            let (path, rule) = g.page_path(size);
            let op = fill_op(&mut g.scene, path, MatrixId(0), rule, Paint::Tiling(root), State::default());
            g.scene.nodes[child.index()].ops.push(op);
            let state = g.scene.add_state(state);
            g.scene.nodes[0].ops.push(Op::Child { node: child, to_node: MatrixId(0), state });
        }
        3 => {
            // Dentro de la celda de un mosaico que el modelo no compila: su trazado es una curva.
            let side = size * g.r.between(0.3, 0.7);
            let bbox = Rect::new(0.0, 0.0, side, side);
            let group = if g.r.chance(3) { Some(Group { isolated: true, knockout: false }) } else { None };
            let cell = g.scene.add_node(Node { bbox: None, group, ops: Vec::new() });
            let mut b = PathBuilder::new();
            b.move_to(Point::new(0.0, 0.0));
            b.cubic_to(Point::new(side, 0.0), Point::new(side, side), Point::new(0.0, side));
            b.close();
            let path = g.scene.add_path(b.finish());
            let op = fill_op(&mut g.scene, path, MatrixId(0), FillRule::NonZero, Paint::Tiling(root), State::default());
            g.scene.nodes[cell.index()].ops.push(op);
            let step = side * g.r.between(0.9, 1.3);
            let outer = g.scene.add_tiling(Tiling { cell, to_node: Matrix::identity(), bbox, x_step: step, y_step: step });
            let (path, rule) = g.page_path(size);
            let op = fill_op(&mut g.scene, path, MatrixId(0), rule, Paint::Tiling(outer), state);
            g.scene.nodes[top.index()].ops.push(op);
        }
        _ => {
            let (path, rule) = g.page_path(size);
            let to_node = if g.r.chance(5) {
                g.scene.add_matrix(Matrix::new(0.9, 0.3, -0.3, 0.9, size * 0.15, -size * 0.1))
            } else {
                MatrixId(0)
            };
            let op = fill_op(&mut g.scene, path, to_node, rule, Paint::Tiling(root), state);
            g.scene.nodes[top.index()].ops.push(op);
        }
    }
}

fn view(size: u32, page_to_pixel: Matrix) -> View {
    View { width: size, height: size, page_to_pixel }
}

fn done(scene: Scene, view: View) -> Case {
    Case { scene, view, samples: 1, seed: 0 }
}

pub fn case(seed: u64) -> Case {
    let mut r = Rng::new(seed);
    let size = r.pick(&[24.0, 64.0, 150.0, 300.0]);
    let defects = r.chance(5);
    let mut g = Gen { r, scene: Scene::new(), defects, made: Vec::new() };
    let below = g.r.color();
    if g.r.chance(2) {
        push_rect(&mut g.scene, NodeId(0), Rect::new(0.0, 0.0, size, size * 0.7), Paint::Rgb(below));
    }
    let levels = 1 + g.r.below(4) as usize;
    let mut root = g.tiling(levels);
    for _ in 0..1 + g.r.below(3) {
        let m = g.root_matrix(root, size);
        let placed = g.placed(root, m);
        paint_page(&mut g, placed, size);
        if g.r.chance(2) {
            g.made.clear();
            root = g.tiling(levels);
        }
    }
    if g.r.chance(3) {
        let above = g.r.color();
        let state = g.page_state(size);
        let path = rect_path(&mut g.scene, Rect::new(size * 0.3, size * 0.3, size * 0.55, size * 0.6));
        let op = fill_op(&mut g.scene, path, MatrixId(0), FillRule::NonZero, Paint::Rgb(above), state);
        g.scene.nodes[0].ops.push(op);
    }
    let side = size as u32;
    let page_to_pixel = match g.r.below(6) {
        0 => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, size),
        1 => Matrix::new(0.7, 0.3, -0.3, 0.7, size / 4.0, 0.0),
        2 => Matrix::new(2.0, 0.0, 0.0, 2.0, -size / 2.0, -size / 3.0),
        _ => Matrix::identity(),
    };
    done(g.scene, view(side, page_to_pixel))
}

/// Los cuatro cuadrantes de una celda de lado `side`.
fn quadrants(side: f64) -> [(usize, usize, Rect); 4] {
    let half = side / 2.0;
    [(0, 0), (1, 0), (0, 1), (1, 1)].map(|(i, j)| {
        let (x, y) = (i as f64 * half, j as f64 * half);
        (i, j, Rect::new(x, y, x + half, y + half))
    })
}

fn board(scene: &mut Scene) -> TilingId {
    let ops = quadrants(10.0).map(|(i, j, r)| (r, Paint::Rgb([((i + j) % 2) as f32; 3])));
    tiling_of(scene, 10.0, Matrix::identity(), &ops)
}

/// Una página con `tiling` colocado en cada matriz, a franjas.
fn stripes(scene: &mut Scene, tiling: TilingId, size: f64, matrices: &[Matrix]) {
    let height = size / matrices.len() as f64;
    for (i, m) in matrices.iter().enumerate() {
        let t = scene.tilings[tiling.index()].clone();
        let placed = scene.add_tiling(Tiling { to_node: *m, ..t });
        let rect = Rect::new(0.0, i as f64 * height, size, (i + 1) as f64 * height);
        push_rect(scene, NodeId(0), rect, Paint::Tiling(placed));
    }
}

pub const SPECIAL: u32 = 60;

pub fn special(n: u32) -> Case {
    let mut scene = Scene::new();
    let identity = Matrix::identity();
    let (kind, v) = (n % 10, (n / 10) as usize);
    let size = 120.0;
    let whole = Rect::new(0.0, 0.0, size, size);
    let mut page_to_pixel = identity;
    let mut side = size as u32;
    match kind {
        // Cadena de niveles: 128 es el tope.
        0 => {
            let levels = [16, 127, 128, 129, 130, 140][v];
            let mut next = board(&mut scene);
            for _ in 1..levels {
                let ops = quadrants(10.0).map(|(_, _, r)| (r, Paint::Tiling(next)));
                next = tiling_of(&mut scene, 10.0, identity, &ops);
            }
            let scale = [3.0, 9.0, 33.0];
            let matrices = scale.map(|s| Matrix::new(s, 0.0, 0.0, s, 1.25, 0.5));
            stripes(&mut scene, next, size, &matrices);
        }
        // El recorte se parte en cuatro a cada nivel y gasta todo el trabajo de un píxel.
        1 => {
            let levels = [4, 8, 12, 16, 20, 24][v];
            let cell = 0.5;
            let mut next = [board(&mut scene); 4];
            for level in (1..levels).rev() {
                let width = cell / f64::from(1u32 << level);
                next = quadrants(10.0).map(|(i, j, _)| {
                    let shift = |k: usize| (k as f64 - 0.5) * 0.5 * width;
                    let to_node = Matrix::new(1.0, 0.0, 0.0, 1.0, shift(i), shift(j));
                    let ops = quadrants(10.0).map(|(x, y, r)| (r, Paint::Tiling(next[2 * y + x])));
                    tiling_of(&mut scene, 10.0, to_node, &ops)
                });
            }
            let ops = quadrants(10.0).map(|(x, y, r)| (r, Paint::Tiling(next[2 * y + x])));
            let root = tiling_of(&mut scene, 10.0, identity, &ops);
            push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(root));
            page_to_pixel = Matrix::new(2.0, 0.0, 0.0, 2.0, -95.0, -95.0);
        }
        // Celdas con muchas piezas: más de 256 se recorren por casillas; más de 256 cortes no se compilan.
        2 => {
            let count = [12, 17, 30, 120, 127, 140][v];
            let cell = 512.0;
            let child = board(&mut scene);
            let mut ops = vec![(Rect::new(0.0, 0.0, cell, cell), Paint::Rgb([0.5; 3]))];
            let pitch = cell / f64::from(count);
            for i in 0..count {
                let x = f64::from(i) * pitch;
                if count <= 30 {
                    for j in 0..count {
                        let y = f64::from(j) * pitch;
                        let gray = f64::from((i * 7 + j * 13) % 11) as f32 / 10.0;
                        ops.push((Rect::new(x, y, x + pitch * 0.6, y + pitch * 0.6), Paint::Rgb([gray; 3])));
                    }
                } else {
                    ops.push((Rect::new(x, x, x + pitch * 0.6, x + pitch * 0.6), Paint::Rgb([0.1; 3])));
                }
            }
            ops.push((Rect::new(10.0, 10.0, 90.0, 90.0), Paint::Tiling(child)));
            let root = tiling_of(&mut scene, cell, identity, &ops);
            let matrices = [0.04, 0.23, 1.7].map(|s| Matrix::new(s, 0.0, 0.0, s, 0.3, 0.1));
            stripes(&mut scene, root, size, &matrices);
        }
        // Más huellas distintas que tablas compartidas, y que las que un bloque tiene a mano.
        3 => {
            let count = [20, 100, 250, 260, 300, 600][v];
            let child = board(&mut scene);
            let ops = [
                (Rect::new(0.0, 0.0, 64.0, 64.0), Paint::Rgb([0.9, 0.7, 0.2])),
                (Rect::new(0.0, 0.0, 32.0, 32.0), Paint::Tiling(child)),
                (Rect::new(40.0, 40.0, 50.0, 60.0), Paint::Rgb([0.1, 0.2, 0.8])),
            ];
            let root = tiling_of(&mut scene, 64.0, identity, &ops);
            let matrices: Vec<Matrix> = (0..count)
                .map(|i| {
                    let s = 0.11 + 0.0007 * i as f64;
                    Matrix::new(s, 0.0, 0.0, s, 0.37 * i as f64, 0.0)
                })
                .collect();
            let columns = 20;
            for (i, m) in matrices.iter().enumerate() {
                let t = scene.tilings[root.index()].clone();
                let placed = scene.add_tiling(Tiling { to_node: *m, ..t });
                let (x, y) = ((i % columns) as f64 * 6.0, (i / columns) as f64 * 4.0);
                push_rect(&mut scene, NodeId(0), Rect::new(x, y, x + 6.0, y + 4.0), Paint::Tiling(placed));
            }
        }
        // Más celdas que las que tienen textura.
        4 => {
            let count = [40, 150, 191, 192, 193, 260][v];
            let mut ops = vec![(Rect::new(0.0, 0.0, 256.0, 256.0), Paint::Rgb([0.6; 3]))];
            for i in 0..count {
                let leaf = tiling_of(
                    &mut scene,
                    10.0,
                    Matrix::new(0.5, 0.0, 0.0, 0.5, 0.0, 0.0),
                    &[(Rect::new(0.0, 0.0, 10.0, 10.0), Paint::Rgb([(i % 7) as f32 / 7.0; 3])), (Rect::new(0.0, 0.0, 5.0, 3.0), Paint::Rgb([0.0; 3]))],
                );
                let (x, y) = ((i % 16) as f64 * 16.0, (i / 16) as f64 * 14.0);
                ops.push((Rect::new(x, y, x + 12.0, y + 11.0), Paint::Tiling(leaf)));
            }
            let root = tiling_of(&mut scene, 256.0, identity, &ops);
            let matrices = [0.3, 0.55, 1.1].map(|s| Matrix::new(s, 0.0, 0.0, s, 0.7, 0.2));
            stripes(&mut scene, root, size, &matrices);
        }
        // Hijos muy anisótropos: huellas larguísimas.
        5 => {
            let k = [30.0, 3000.0, 1e4, 1e5, 1e8, 1.0 / 3000.0][v];
            let child = tiling_of(
                &mut scene,
                0.5,
                Matrix::new(k, 0.0, 0.0, 1.0 / k, 0.0, 0.0),
                &[(Rect::new(0.0, 0.0, 0.5, 0.5), Paint::Rgb([1.0; 3])), (Rect::new(0.0, 0.0, 0.25, 0.5), Paint::Rgb([0.0; 3]))],
            );
            let ops = [
                (Rect::new(0.0, 0.0, 20.3, 20.3), Paint::Rgb([0.5; 3])),
                (Rect::new(5.0, 5.0, 15.0, 15.0), Paint::Tiling(child)),
            ];
            let root = tiling_of(&mut scene, 20.3, identity, &ops);
            push_rect(&mut scene, NodeId(0), Rect::new(0.0, 0.0, 100.0, 100.0), Paint::Tiling(root));
            page_to_pixel = Matrix::new(7.0, 0.0, 0.0, -7.0, 0.0, 700.0);
            side = 700;
        }
        // Presupuestos y errores con un mosaico anidado en la página.
        6 => {
            let child = board(&mut scene);
            let ops = [(Rect::new(0.0, 0.0, 10.0, 10.0), Paint::Rgb([0.3; 3])), (Rect::new(0.0, 0.0, 5.0, 5.0), Paint::Tiling(child))];
            let root = tiling_of(&mut scene, 10.0, identity, &ops);
            push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(root));
            match v {
                // Otro mosaico, sin anidar, con demasiadas celdas.
                0 => {
                    let plain = tiling_of(&mut scene, 0.1, identity, &[(Rect::new(0.0, 0.0, 0.1, 0.1), Paint::Rgb([0.0; 3]))]);
                    push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(plain));
                }
                // Demasiadas operaciones expandidas.
                1 => {
                    let mut node = scene.add_node(Node { bbox: None, group: None, ops: Vec::new() });
                    push_rect(&mut scene, node, whole, Paint::Rgb([0.0; 3]));
                    for _ in 0..27 {
                        let state = scene.add_state(State::default());
                        let op = Op::Child { node, to_node: MatrixId(0), state };
                        node = scene.add_node(Node { bbox: None, group: None, ops: vec![op; 2] });
                    }
                    let state = scene.add_state(State::default());
                    scene.nodes[0].ops.push(Op::Child { node, to_node: MatrixId(0), state });
                }
                // Un ciclo de nodos.
                2 => {
                    let node = scene.add_node(Node { bbox: None, group: None, ops: Vec::new() });
                    let state = scene.add_state(State::default());
                    scene.nodes[node.index()].ops.push(Op::Child { node: NodeId(0), to_node: MatrixId(0), state });
                    scene.nodes[0].ops.push(Op::Child { node, to_node: MatrixId(0), state });
                }
                // Un mosaico que se contiene a sí mismo, junto al anidado.
                3 => {
                    let cell = scene.add_node(Node { bbox: None, group: None, ops: Vec::new() });
                    let bbox = Rect::new(0.0, 0.0, 30.0, 30.0);
                    let t = scene.add_tiling(Tiling { cell, to_node: identity, bbox, x_step: 30.0, y_step: 30.0 });
                    push_rect(&mut scene, cell, bbox, Paint::Tiling(t));
                    push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(t));
                }
                // Knockout en la raíz: toda la página va por el evaluador exacto.
                4 => {
                    scene.nodes[0].group = Some(Group { isolated: true, knockout: true });
                }
                // Paso cero en un mosaico sin anidar.
                _ => {
                    let cell = scene.add_node(Node { bbox: None, group: None, ops: Vec::new() });
                    push_rect(&mut scene, cell, whole, Paint::Rgb([0.0; 3]));
                    let t = scene.add_tiling(Tiling { cell, to_node: identity, bbox: whole, x_step: 0.0, y_step: 4.0 });
                    push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(t));
                }
            }
        }
        // Huellas finas en diagonal y bordes de baldosa.
        7 => {
            let black = tiling_of(&mut scene, 10.0, identity, &[(Rect::new(0.0, 0.0, 10.0, 10.0), Paint::Rgb([0.0; 3]))]);
            let ops = quadrants(10.0).map(|(i, j, r)| (r, if i == j { Paint::Tiling(black) } else { Paint::Rgb([1.0; 3]) }));
            let root = tiling_of(&mut scene, 10.0, identity, &ops);
            let (a, b, c, d) = [
                (0.4, 0.4, -0.002, 0.002),
                (0.4, -0.4, 0.002, 0.002),
                (0.47, 0.0, 0.0, 0.47),
                (0.7, 0.0, 0.0, 0.0007),
                (0.0625, 0.0, 0.0, 9.0),
                (30.0, 29.99, 0.01, 0.02),
            ][v];
            let to_device = Matrix::new(a, b, c, d, 5.0 - 10.5 * (a + c), 5.0 - 10.5 * (b + d));
            let to_pixel = to_device.invert().expect("invertible");
            let t = scene.tilings[root.index()].clone();
            let placed = scene.add_tiling(Tiling { to_node: to_pixel, ..t });
            push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(placed));
        }
        // Mucho aumento: la bajada común salta muchos niveles de una vez.
        8 => {
            let mut next = board(&mut scene);
            for _ in 0..12 {
                let ops = [
                    (Rect::new(0.0, 0.0, 10.0, 10.0), Paint::Rgb([0.8, 0.3, 0.1])),
                    (Rect::new(1.0, 1.0, 9.0, 9.0), Paint::Tiling(next)),
                ];
                next = tiling_of(&mut scene, 10.0, Matrix::new(0.3, 0.0, 0.0, 0.3, 0.1, 0.2), &ops);
            }
            let s = [1.0, 30.0, 1e3, 1e5, 1e7, 1e9][v];
            let t = scene.tilings[next.index()].clone();
            let root = scene.add_tiling(Tiling { to_node: Matrix::new(s, 0.0, 0.0, s, -s * 0.9, -s * 1.1), ..t });
            push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(root));
        }
        // Página sin nada que dibujar, matriz de la vista sin inversa y raíz sin inversa.
        _ => {
            let child = board(&mut scene);
            let flat = Matrix::new(1.0, 2.0, 2.0, 4.0, 0.0, 0.0);
            let to_node = if v == 0 { flat } else { identity };
            let ops = [(Rect::new(0.0, 0.0, 10.0, 10.0), Paint::Rgb([0.3; 3])), (Rect::new(0.0, 0.0, 5.0, 5.0), Paint::Tiling(child))];
            let root = tiling_of(&mut scene, 10.0, to_node, &ops);
            push_rect(&mut scene, NodeId(0), whole, Paint::Tiling(root));
            match v {
                1 => page_to_pixel = Matrix::new(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
                2 => side = 0,
                3 => page_to_pixel = Matrix::new(1e-200, 0.0, 0.0, 1e-200, 0.0, 0.0),
                4 => page_to_pixel = Matrix::new(1e15, 0.0, 0.0, 1e15, -1e16, -1e16),
                _ => page_to_pixel = Matrix::new(1e150, 0.0, 0.0, 1e150, 0.0, 0.0),
            }
        }
    }
    done(scene, view(side, page_to_pixel))
}
