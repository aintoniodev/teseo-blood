//! Escenas del camino de subpíxeles (`sub N`): una raíz con unas 20.000 operaciones, a un lado y a otro del umbral.
//! `N % 16` elige el tema: cada clase de marca, los motivos para rechazar la página, números hostiles, errores al dibujar
//! y vistas de más de 65.535 píxeles, que Rust dibuja con el plan hecho.

use super::gen_scene::Case;
use crate::geom::{Matrix, Point, Rect};
use crate::scene::*;
use crate::shading::{Shading, ShadingKind};
use crate::view::View;

pub const THEMES: u32 = 16;

struct Rng(u64);

impl Rng {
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
    fn pick<T: Copy>(&mut self, items: &[T]) -> T {
        items[self.below(items.len() as u64) as usize]
    }
}

struct Maker {
    r: Rng,
    scene: Scene,
    w: f64,
    h: f64,
    plain: StateId,
    ops: Vec<Op>,
    hostile: bool,
    /// Además, matrices sin inversa.
    spoils: bool,
}

impl Maker {
    fn coord(&mut self, size: f64) -> f64 {
        if self.hostile && self.r.chance(60) {
            return self.r.pick(&[
                f64::NAN,
                f64::INFINITY,
                -f64::INFINITY,
                1e12,
                -1e12,
                1e39,
                -1e39,
                1e300,
                -0.0,
                2147483646.0,
                -2147483649.0,
                4294967296.0,
            ]);
        }
        match self.r.below(20) {
            0 => -self.r.between(0.0, 4.0),
            1 => size + self.r.between(-1.0, 4.0),
            2..=4 => self.r.below(size as u64 + 1) as f64,
            5 => self.r.below(size as u64 + 1) as f64 + 0.25 * self.r.below(4) as f64,
            _ => self.r.between(0.0, size),
        }
    }

    fn point(&mut self) -> Point {
        let x = self.coord(self.w);
        Point::new(x, self.coord(self.h))
    }

    fn near(&mut self, p: Point, size: f64) -> Point {
        if self.hostile && self.r.chance(80) {
            return self.point();
        }
        Point::new(p.x + self.r.between(-size, size), p.y + self.r.between(-size, size))
    }

    fn level(&mut self) -> f32 {
        match self.r.below(14) {
            0 => 0.0,
            1 | 2 => 1.0,
            3 => -0.5,
            4 => 1.75,
            5 if self.hostile => f32::NAN,
            6 => -0.0,
            _ => self.r.unit() as f32,
        }
    }

    /// Casi siempre uno de pocos colores, para que los lotes junten marcas.
    fn paint(&mut self, shared: &[PaintId]) -> PaintId {
        if self.r.chance(3) {
            let c = [self.level(), self.level(), self.level()];
            self.scene.add_paint(Paint::Rgb(c))
        } else {
            self.r.pick(shared)
        }
    }

    fn matrix(&mut self) -> MatrixId {
        let m = match self.r.below(40) {
            0 => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, self.h),
            1 => Matrix::new(0.0, 1.0, 1.0, 0.0, 0.0, 0.0),
            2 => Matrix::new(0.9, 0.2, -0.3, 1.1, self.r.between(0.0, 5.0), self.r.between(0.0, 5.0)),
            3 => Matrix::new(2.0, 0.0, 0.0, 2.0, -self.w / 3.0, -self.h / 3.0),
            _ => return MatrixId(0),
        };
        self.scene.add_matrix(m)
    }

    fn path(&mut self, build: impl FnOnce(&mut Self, &mut PathBuilder)) -> PathId {
        let mut b = PathBuilder::new();
        build(self, &mut b);
        self.scene.add_path(b.finish())
    }

    /// Un polígono de `count` vértices alrededor de un punto.
    fn polygon(&mut self, size: f64, count: u64, close: bool) -> PathId {
        self.path(|m, b| {
            let c = m.point();
            b.move_to(m.near(c, size));
            for _ in 1..count {
                b.line_to(m.near(c, size));
            }
            if close {
                b.close();
            }
        })
    }

    /// Un rectángulo en cualquiera de los dos sentidos.
    fn mark(&mut self, size: f64) -> PathId {
        self.path(|m, b| {
            let p = m.point();
            let (w, h) = (m.r.between(0.0, size), m.r.between(0.0, size));
            let q = [p, Point::new(p.x + w, p.y), Point::new(p.x + w, p.y + h), Point::new(p.x, p.y + h)];
            let back = m.r.chance(2);
            b.move_to(q[0]);
            for i in 1..4 {
                b.line_to(q[if back { 4 - i } else { i }]);
            }
            if !m.r.chance(4) {
                b.close();
            }
        })
    }

    fn fill(&mut self, path: PathId, paint: PaintId) {
        let to_node = self.matrix();
        let rule = if self.r.chance(5) { FillRule::EvenOdd } else { FillRule::NonZero };
        self.ops.push(Op::Fill { path, to_node, rule, paint, state: self.plain });
    }

    fn stroke(&mut self, path: PathId, style: StrokeId, paint: PaintId) {
        let to_node = self.matrix();
        self.ops.push(Op::Stroke { path, to_node, style, paint, state: self.plain });
    }

    fn pen(&mut self, width: f64, dash: Vec<f64>) -> StrokeId {
        let style = StrokeStyle {
            width,
            cap: self.r.pick(&[LineCap::Butt, LineCap::Round, LineCap::Square]),
            join: self.r.pick(&[LineJoin::Miter, LineJoin::Round, LineJoin::Bevel]),
            miter_limit: self.r.pick(&[1.0, 1.5, 4.0, 10.0]),
            dash,
            dash_phase: self.r.pick(&[0.0, 0.5, 3.0, -2.0]),
        };
        self.scene.add_stroke(style)
    }

    /// Una rejilla de rectángulos disjuntos en filas ordenadas, la de los trazos rápidos.
    fn grid(&mut self) -> PathId {
        self.path(|m, b| {
            let (cw, ch) = (m.r.pick(&[1.0, 2.5, 4.0, 9.0, 31.0]), m.r.pick(&[1.0, 3.0, 7.0, 23.0]));
            let (x, y) = (m.coord(m.w).floor() - 3.0, m.coord(m.h) - 3.0);
            let (cols, rows) = (1 + m.r.below(5), 1 + m.r.below(4));
            let fill = m.r.pick(&[0.2, 0.5, 0.9]);
            for row in 0..rows {
                for col in 0..cols {
                    let x0 = x + col as f64 * (cw + 1.0);
                    let y0 = y + row as f64 * (ch + 1.0);
                    b.rect(Rect::new(x0, y0, x0 + cw * fill, y0 + ch * fill));
                }
            }
        })
    }

    fn curve(&mut self, size: f64) -> PathId {
        self.path(|m, b| {
            let c = m.point();
            b.move_to(m.near(c, size));
            for _ in 0..=m.r.below(3) {
                if m.r.chance(3) {
                    b.line_to(m.near(c, size));
                } else {
                    let (p, q) = (m.near(c, size), m.near(c, size));
                    b.cubic_to(p, q, m.near(c, size));
                }
            }
            if m.r.chance(2) {
                b.close();
            }
        })
    }

    /// Una tanda de glifos: rótulos diminutos, letras diminutas, normales o giradas.
    fn text(&mut self, paint: PaintId) {
        let size = self.r.pick(&[0.01, 0.05, 0.14, 0.15, 0.19, 0.3, 0.46, 0.8, 1.19, 1.2, 2.0, 7.0, 40.0]);
        let first = self.scene.glyphs.len() as u32;
        let mut x = 0.0f32;
        for _ in 0..1 + self.r.below(8) {
            let glyph = crate::font::glyph_for_code(32 + self.r.below(95) as u8);
            x += self.r.pick(&[0.0f32, 0.3, 0.6, 1.0, 9.0]);
            let at = if self.hostile && self.r.chance(60) { self.r.pick(&[f32::NAN, f32::INFINITY, 1e30]) } else { x };
            self.scene.glyphs.push(RunGlyph { glyph, x: at });
        }
        let end = self.scene.glyphs.len() as u32;
        let p = self.point();
        let mut to_node = match self.r.below(10) {
            0 => {
                let (s, c) = self.r.between(0.0, 6.3).sin_cos();
                Matrix::new(c * size, s * size, -s * size, c * size, p.x, p.y)
            }
            1 => Matrix::new(-size, 0.0, 0.0, -size, p.x, p.y),
            2 => Matrix::new(size, 0.0, 0.0, size * 5.0, p.x, p.y),
            _ => Matrix::new(size, 0.0, 0.0, -size, p.x, p.y),
        };
        // Enormes pero con inversa; las que no la tienen hacen rechazar la página.
        if self.hostile && self.r.chance(30) {
            to_node.a = self.r.pick(&[1e200, 3e9, 1e-200, -4e18]);
        }
        if self.hostile && self.spoils && self.r.chance(300) {
            to_node.a = self.r.pick(&[f64::NAN, f64::INFINITY]);
        }
        let run = self.scene.add_run(GlyphRun { to_node, paint, glyphs: first..end });
        self.ops.push(Op::Glyphs { run, state: self.plain });
    }

    /// Una marca de la clase `kind`, de 0 a 7.
    fn one(&mut self, kind: u64, shared: &[PaintId], pens: &[StrokeId], reuse: &[PathId]) {
        let paint = self.paint(shared);
        match kind {
            // Rejilla pequeña: hasta 4×4 subceldas, con hasta 18 vértices y orientaciones mezcladas.
            0 => {
                let path = match self.r.below(8) {
                    0 => self.polygon(0.45, 3, true),
                    1 => {
                        let count = self.r.pick(&[1, 2, 3, 5, 8, 15, 16, 17, 18]);
                        let close = self.r.chance(2);
                        self.polygon(0.4, count, close)
                    }
                    _ => self.mark(0.9),
                };
                self.fill(path, paint);
            }
            // Rejilla de subpíxeles de hasta 8×8, y lo que ya no cabe.
            1 => {
                let size = self.r.pick(&[0.5, 0.9, 1.0, 1.4]);
                let count = self.r.pick(&[3, 4, 5, 9]);
                let path = self.polygon(size, count, true);
                self.fill(path, paint);
            }
            // Curvas y rellenos grandes: aplanado y rasterizador.
            2 => {
                let path = match self.r.below(30) {
                    0 => {
                        let size = self.r.between(5.0, 40.0);
                        self.curve(size)
                    }
                    1 => self.mark(30.0),
                    2 => {
                        let size = self.r.between(3.0, 20.0);
                        self.polygon(size, 6, true)
                    }
                    _ => self.curve(1.5),
                };
                self.fill(path, paint);
            }
            // Rejillas de rectángulos trazados.
            3 => {
                if self.r.chance(3) {
                    let path = self.grid();
                    let style = self.r.pick(&pens[..6]);
                    self.stroke(path, style, paint);
                } else {
                    let path = self.path(|m, b| {
                        let p = m.point();
                        let s = m.r.pick(&[0.1, 0.5, 1.0, 1.7, 2.5, 6.0, 40.0]);
                        b.rect(Rect::new(p.x, p.y, p.x + s, p.y + s * m.r.pick(&[1.0, 0.5, 3.0])));
                    });
                    let style = self.r.pick(&pens[..6]);
                    self.stroke(path, style, paint);
                }
            }
            // Trazador general: guiones, remates, uniones, hairlines, curvas y abiertos.
            4 => {
                let path = match self.r.below(4) {
                    0 => self.curve(3.0),
                    1 => self.mark(2.0),
                    _ => {
                        let count = self.r.pick(&[1, 2, 3, 5]);
                        let close = self.r.chance(3);
                        self.polygon(2.5, count, close)
                    }
                };
                let style = self.r.pick(&pens[6..]);
                self.stroke(path, style, paint);
            }
            // Letras.
            5 => self.text(paint),
            // Trazados repetidos en el mismo sitio, con un solo color seguido.
            6 => {
                let path = self.r.pick(reuse);
                self.fill(path, shared[0]);
            }
            // Trazados vacíos o de un solo punto: un relleno vacío hace que se rechace la página.
            _ => {
                let path = self.path(|m, b| {
                    let p = m.point();
                    b.move_to(p);
                    if m.r.chance(2) {
                        b.close();
                    }
                });
                if self.r.chance(2) {
                    self.fill(path, paint);
                } else {
                    let style = self.r.pick(&pens[..]);
                    self.stroke(path, style, paint);
                }
            }
        }
    }
}

/// Lo que hace que la página no sirva para este camino; 0 es la que sí.
fn spoil(m: &mut Maker, why: u64, at: usize) {
    let (path, paint) = match m.ops.iter().find_map(|op| match *op {
        Op::Fill { path, paint, .. } => Some((path, paint)),
        _ => None,
    }) {
        Some(found) => found,
        None => return,
    };
    let fill = |to_node, state, paint| Op::Fill { path, to_node, rule: FillRule::NonZero, paint, state };
    let identity = MatrixId(0);
    match why {
        0 => {
            let state = m.scene.add_state(State { fill_alpha: 0.5, ..State::default() });
            m.ops[at] = fill(identity, state, paint);
        }
        1 => {
            // Basta un estado sin usar.
            m.scene.add_state(State { stroke_alpha: f32::NAN, ..State::default() });
        }
        2 => {
            let state = m.scene.add_state(State { blend: Blend::Multiply, ..State::default() });
            m.ops[at] = fill(identity, state, paint);
        }
        3 => {
            let clip = m.path(|_, b| b.rect(Rect::new(3.0, 3.0, 40.0, 40.0)));
            let id = m.scene.add_clip(Clip { parent: None, path: clip, to_node: Matrix::identity(), rule: FillRule::NonZero });
            let state = m.scene.add_state(State { clip: Some(id), ..State::default() });
            m.ops[at] = fill(identity, state, paint);
        }
        4 => m.scene.nodes[0].group = Some(Group { isolated: true, knockout: false }),
        5 => m.scene.nodes[0].bbox = Some(Rect::new(1.0, 1.0, 50.0, 40.0)),
        6 => {
            let node = m.scene.add_node(Node { bbox: None, group: None, ops: vec![fill(identity, m.plain, paint)] });
            m.ops[at] = Op::Child { node, to_node: identity, state: m.plain };
        }
        7 => {
            let cell = m.scene.add_node(Node { bbox: None, group: None, ops: vec![fill(identity, m.plain, paint)] });
            let t = m.scene.add_tiling(Tiling {
                cell,
                to_node: Matrix::identity(),
                bbox: Rect::new(0.0, 0.0, 8.0, 8.0),
                x_step: 9.0,
                y_step: 9.0,
            });
            let tiled = m.scene.add_paint(Paint::Tiling(t));
            m.ops[at] = fill(identity, m.plain, tiled);
        }
        8 => {
            let function = std::sync::Arc::new(
                crate::function::Function::from_type2([0.0, 1.0], &[0.0, 0.0, 0.0], &[1.0, 1.0, 1.0], 1.0, None).unwrap(),
            );
            let kind = ShadingKind::Axial { coords: [0.0, 0.0, 30.0, 30.0], domain: [0.0, 1.0], function, extend: [true, true] };
            let shading = m.scene.add_shading(Shading { kind, background: None, bbox: Some(Rect::new(2.0, 2.0, 20.0, 20.0)) });
            m.ops[at] = Op::Shade { shading, to_node: identity, state: m.plain };
        }
        // Matriz sin inversa: relleno, trazo y letras.
        9 => {
            let flat = m.scene.add_matrix(Matrix::new(1.0, 2.0, 2.0, 4.0, 0.0, 0.0));
            m.ops[at] = fill(flat, m.plain, paint);
        }
        10 => {
            let flat = m.scene.add_matrix(Matrix::new(f64::NAN, 0.0, 0.0, 1.0, 0.0, 0.0));
            let style = m.pen(1.0, Vec::new());
            m.ops[at] = Op::Stroke { path, to_node: flat, style, paint, state: m.plain };
        }
        11 => {
            let first = m.scene.glyphs.len() as u32;
            m.scene.glyphs.push(RunGlyph { glyph: crate::font::glyph_for_code(65), x: 0.0 });
            let run = m.scene.add_run(GlyphRun { to_node: Matrix::new(0.0, 0.0, 0.0, 0.0, 9.0, 9.0), paint, glyphs: first..first + 1 });
            m.ops[at] = Op::Glyphs { run, state: m.plain };
        }
        // Un trazo que no es rejilla y es demasiado largo para el trazador general, justo en el tope y por encima.
        12 | 13 => {
            let points = if why == 12 { 1 << 14 } else { (1 << 14) + 1 };
            let long = m.path(|m, b| {
                b.move_to(Point::new(1.0, 1.0));
                for i in 1..points {
                    b.line_to(Point::new(1.0 + (i % 97) as f64 * 0.6, 1.0 + (i % 89) as f64 * 0.7 + m.r.unit()));
                }
            });
            let style = m.pen(0.2, Vec::new());
            m.ops[at] = Op::Stroke { path: long, to_node: identity, style, paint, state: m.plain };
        }
        // Un relleno de un trazado sin tramos.
        14 => {
            let empty = m.path(|_, _| {});
            m.ops[at] = Op::Fill { path: empty, to_node: identity, rule: FillRule::NonZero, paint, state: m.plain };
        }
        // Un trazo de un trazado sin tramos.
        _ => {
            let empty = m.path(|_, _| {});
            let style = m.pen(1.0, Vec::new());
            m.ops[at] = Op::Stroke { path: empty, to_node: identity, style, paint, state: m.plain };
        }
    }
}

pub fn case(n: u32) -> Case {
    let theme = n % THEMES;
    let round = u64::from(n / THEMES);
    let mut r = Rng(0x9E37_79B9_7F4A_7C15 ^ (u64::from(n) + 1).wrapping_mul(0xD134_2543_DE82_EF95));
    for _ in 0..8 {
        r.next();
    }
    let (mut width, mut height) = (r.pick(&[33, 64, 97, 160, 250]), r.pick(&[16, 47, 64, 129, 200]));
    // Vistas de más de 65.535 píxeles de lado: Rust las dibuja con el plan hecho.
    if theme == 11 || (theme == 13 && round % 2 == 0) {
        (width, height) = (66_000, r.pick(&[17, 40, 58]));
    } else if theme == 12 {
        (width, height) = (r.pick(&[1, 17, 40, 58]), 66_000);
    } else if theme == 15 && round % 3 == 0 {
        (width, height) = r.pick(&[(1, 1), (65_535, 3), (3, 65_535), (1, 300), (300, 1)]);
    }
    let mut scene = Scene::new();
    let plain = scene.add_state(State::default());
    let hostile = theme == 8 || theme == 9;
    // Lo dibujado se concentra cerca del origen en las vistas enormes, y una parte a lo largo de todo el lado.
    let (w, h) = (f64::from(width.min(300)), f64::from(height.min(300)));
    let mut m = Maker { r, scene, w, h, plain, ops: Vec::new(), hostile, spoils: theme == 9 };
    let mut shared = Vec::new();
    for c in [[0.0, 0.0, 0.0], [0.8, 0.1, 0.1], [0.1, 0.5, 0.9], [1.0, 1.0, 1.0]] {
        shared.push(m.scene.add_paint(Paint::Rgb(c)));
    }
    for _ in 0..4 {
        let c = [m.level(), m.level(), m.level()];
        shared.push(m.scene.add_paint(Paint::Rgb(c)));
    }
    let mut pens = Vec::new();
    // Para las rejillas: finos, con esquina cortada y anchos.
    for width in [0.02, 0.15, 0.6, 1.0, 2.4, 7.0] {
        let pen = m.pen(width, Vec::new());
        pens.push(pen);
    }
    for width in [0.0, 0.05, 0.5, 1.0, 2.0] {
        let pen = m.pen(width, Vec::new());
        pens.push(pen);
    }
    for dash in [vec![0.5, 0.5], vec![1.0, 2.0, 3.0], vec![0.02, 0.02], vec![2.0], vec![0.0, 1.0]] {
        let width = m.r.pick(&[0.0, 0.3, 1.0]);
        let pen = m.pen(width, dash);
        pens.push(pen);
    }
    let reuse: Vec<PathId> = (0..6).map(|_| m.mark(1.5)).collect();
    let count: usize = match theme {
        14 => [19_998, 19_999, 20_000, 20_001, 20_002][(round % 5) as usize],
        11 | 12 => 20_100,
        _ => m.r.pick(&[20_000, 20_001, 20_500, 23_000]),
    };
    let mut kind = 0;
    for i in 0..count {
        // Tramos seguidos de la misma clase, para que los lotes crezcan.
        if i % 37 == 0 {
            kind = match theme {
                0..=5 => u64::from(theme),
                6 => {
                    if m.r.chance(3) {
                        6
                    } else {
                        3
                    }
                }
                11 | 12 => m.r.pick(&[0, 1, 2, 3, 3, 4, 5, 6]),
                _ => m.r.pick(&[0, 0, 1, 2, 3, 4, 5, 6]),
            };
            if theme == 2 || theme == 3 || theme == 4 {
                // Que no sea solo lo caro.
                if m.r.chance(2) {
                    kind = 0;
                }
            }
        }
        // Las vacías hacen rechazar la página: solo en algunas escenas.
        let kind = if theme == 15 && m.r.chance(4000) { 7 } else { kind };
        m.one(kind, &shared, &pens, &reuse);
        // En las vistas enormes, algunas marcas lejos del origen.
        if (theme == 11 || theme == 12) && m.r.chance(200) {
            let shift = if theme == 11 {
                Matrix::new(1.0, 0.0, 0.0, 1.0, m.r.between(0.0, 66_000.0), 0.0)
            } else {
                Matrix::new(1.0, 0.0, 0.0, 1.0, 0.0, m.r.between(0.0, 66_000.0))
            };
            let id = m.scene.add_matrix(shift);
            if let Some(Op::Fill { to_node, .. } | Op::Stroke { to_node, .. }) = m.ops.last_mut() {
                *to_node = id;
            }
        }
    }
    if theme == 10 || theme == 13 {
        let why = if theme == 10 { round % 16 } else { (round * 5 + 3) % 16 };
        let at = m.r.below(m.ops.len() as u64) as usize;
        if theme == 10 || round % 3 != 0 {
            spoil(&mut m, why, at);
        }
    }
    // Errores que salen al dibujar: un guionado que el trazador no admite, en una o en dos bandas.
    if theme == 7 && round % 2 == 1 {
        for dash in [vec![-1.0, 2.0], vec![0.0, 0.0]] {
            let pen = m.pen(1.0, dash);
            let path = m.polygon(3.0, 3, false);
            let paint = shared[0];
            let at = m.r.below(m.ops.len() as u64) as usize;
            m.ops[at] = Op::Stroke { path, to_node: MatrixId(0), style: pen, paint, state: m.plain };
        }
    }
    let page_to_pixel = match round % 4 {
        0 => Matrix::identity(),
        1 => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, f64::from(height.min(300))),
        2 => Matrix::new(0.7, 0.0, 0.0, 0.7, 1.25, 2.5),
        _ => {
            if m.r.chance(2) {
                Matrix::new(1.3, 0.0, 0.0, 1.3, -7.0, -3.0)
            } else {
                Matrix::new(0.96, 0.28, -0.28, 0.96, 5.0, 0.0)
            }
        }
    };
    m.scene.nodes[0].ops = std::mem::take(&mut m.ops);
    Case { scene: m.scene, view: View { width, height, page_to_pixel }, samples: 1, seed: 0 }
}
