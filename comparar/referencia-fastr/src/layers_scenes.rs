//! Páginas para `layers`: un núcleo que alguna ruta rápida reconoce (o casi), entre 0 y 5 piezas debajo y encima.
//! `capas SEMILLA`. La semilla decide el núcleo; el resto, las piezas, la vista y las rarezas que llevan a cada rechazo.
//! Cada caso lleva las señas de lo que ejercita, y `build.rs` marca en la copia de `layers.rs` la rama que se toma.

use super::gen_scene::Case;
use crate::function::Function;
use crate::geom::{Matrix, Point, Rect};
use crate::scene::*;
use crate::shading::{MeshVertex, Shading, ShadingKind};
use crate::view::View;
use std::sync::Arc;

const ORACLE_STEP: &str = "2 copy dup mul exch dup mul add 4 lt {2 copy mul 2 mul 3 1 roll dup mul exch dup mul exch sub 4 index add exch 3 index add 3 -1 roll 1 add 3 1 roll} if";

struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Rng {
        let mut r = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ 0x6361_7061_73);
        for _ in 0..8 {
            r.next();
        }
        r
    }

    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }

    fn chance(&mut self, n: usize) -> bool {
        self.below(n) == 0
    }

    fn between(&mut self, lo: f64, hi: f64) -> f64 {
        lo + (hi - lo) * ((self.next() >> 11) as f64 / (1u64 << 53) as f64)
    }

    fn of<T: Copy>(&mut self, xs: &[T]) -> T {
        xs[self.below(xs.len())]
    }
}

struct Maker {
    r: Rng,
    scene: Scene,
    /// La ventana llevada a las coordenadas de la escena.
    page: Rect,
    /// El color que comparten las piezas de un mismo tono.
    tone: [f32; 3],
    seen: Vec<String>,
}

fn identity() -> MatrixId {
    MatrixId(0)
}

impl Maker {
    fn tag(&mut self, text: &str) {
        if !self.seen.iter().any(|s| s == text) {
            self.seen.push(text.into());
        }
    }

    /// Un punto de la página, en partes de su ancho y su alto.
    fn at(&self, u: f64, v: f64) -> Point {
        Point::new(self.page.x0() + u * self.page.width(), self.page.y0() + v * self.page.height())
    }

    fn color(&mut self) -> [f32; 3] {
        match self.r.below(20) {
            0 => [-0.5, 1.75, 0.3],
            1 => [1.0, 1.0, 1.0],
            2 => [0.0, 0.0, 0.0],
            _ => [self.r.between(0.0, 1.0) as f32, self.r.between(0.0, 1.0) as f32, self.r.between(0.0, 1.0) as f32],
        }
    }

    fn state(&mut self, state: State) -> StateId {
        self.scene.add_state(state)
    }

    fn plain(&mut self) -> StateId {
        self.state(State::default())
    }

    fn polygon(&mut self, points: &[Point], close: bool) -> PathId {
        let mut b = PathBuilder::new();
        for (i, &p) in points.iter().enumerate() {
            if i == 0 {
                b.move_to(p);
            } else {
                b.line_to(p);
            }
        }
        if close {
            b.close();
        }
        self.scene.add_path(b.finish())
    }

    /// Un rectángulo dado en partes de la página, escrito de alguna de las formas que valen.
    fn rect_path(&mut self, u0: f64, v0: f64, u1: f64, v1: f64) -> PathId {
        let (a, b, c, d) = (self.at(u0, v0), self.at(u1, v0), self.at(u1, v1), self.at(u0, v1));
        match self.r.below(5) {
            0 => self.polygon(&[a, b, c, d], false),
            1 => self.polygon(&[a, b, c, d, a], false),
            2 => self.polygon(&[a, d, c, b], true),
            _ => self.polygon(&[a, b, c, d], true),
        }
    }

    fn box_path(&mut self) -> PathId {
        let (u0, v0) = (self.r.between(-0.1, 0.7), self.r.between(-0.1, 0.7));
        let (u1, v1) = (u0 + self.r.between(0.05, 0.6), v0 + self.r.between(0.05, 0.6));
        if self.r.chance(3) {
            // Bordes enteros de píxel.
            let q = |t: f64| (t * 16.0).round() / 16.0;
            self.rect_path(q(u0), q(v0), q(u1), q(v1))
        } else {
            self.rect_path(u0, v0, u1, v1)
        }
    }

    fn page_path(&mut self) -> PathId {
        if self.r.chance(4) {
            self.rect_path(-0.1, -0.2, 1.1, 1.3)
        } else {
            self.rect_path(0.0, 0.0, 1.0, 1.0)
        }
    }

    fn fill_with(&mut self, path: PathId, color: [f32; 3], state: State, rule: FillRule) -> Op {
        let paint = self.scene.add_paint(Paint::Rgb(color));
        let state = self.state(state);
        Op::Fill { path, to_node: identity(), rule, paint, state }
    }

    fn fill(&mut self, path: PathId, color: [f32; 3]) -> Op {
        self.fill_with(path, color, State::default(), FillRule::NonZero)
    }

    fn stroke(&mut self, path: PathId, width: f64, dash: Vec<f64>, color: [f32; 3], state: State, to_node: MatrixId) -> Op {
        let style = self.scene.add_stroke(StrokeStyle {
            width,
            cap: LineCap::Butt,
            join: LineJoin::Miter,
            miter_limit: 10.0,
            dash,
            dash_phase: 0.0,
        });
        let paint = self.scene.add_paint(Paint::Rgb(color));
        let state = self.state(state);
        Op::Stroke { path, to_node, style, paint, state }
    }

    fn clip(&mut self, parent: Option<ClipId>, path: PathId, to_node: Matrix, rule: FillRule) -> ClipId {
        self.scene.add_clip(Clip { parent, path, to_node, rule })
    }

    fn rect_clip(&mut self, u0: f64, v0: f64, u1: f64, v1: f64) -> ClipId {
        let path = self.rect_path(u0, v0, u1, v1);
        self.clip(None, path, Matrix::identity(), FillRule::NonZero)
    }

    fn odd_shape(&mut self) -> PathId {
        match self.r.below(3) {
            0 => {
                let pts = [self.at(0.5, -0.1), self.at(1.1, 0.5), self.at(0.5, 1.1), self.at(-0.1, 0.5)];
                self.polygon(&pts, true)
            }
            // Un lazo: las cuatro esquinas de una caja que no es un rectángulo.
            1 => {
                let pts = [self.at(0.1, 0.1), self.at(0.9, 0.1), self.at(0.1, 0.9), self.at(0.9, 0.9)];
                self.polygon(&pts, true)
            }
            _ => {
                let pts = [self.at(0.1, 0.1), self.at(0.9, 0.15), self.at(0.9, 0.9), self.at(0.1, 0.9)];
                self.polygon(&pts, true)
            }
        }
    }

    /// Una cadena de recortes larga: rectángulos que se estrechan, con rombos sueltos o con dos que no se tocan.
    fn deep_clip(&mut self) -> ClipId {
        let length = self.r.of(&[31, 32, 33, 34, 40, 70]);
        let kind = self.r.below(4);
        self.tag(match kind {
            0 => "cadena-rectangulos",
            1 => "cadena-con-rombo",
            2 => "cadena-vacia",
            _ => "cadena-movida",
        });
        let diamond = {
            let pts = [self.at(0.5, -0.3), self.at(1.3, 0.5), self.at(0.5, 1.3), self.at(-0.3, 0.5)];
            self.polygon(&pts, true)
        };
        let wide = self.rect_path(0.05, 0.05, 0.95, 0.9);
        let left = self.rect_path(0.0, 0.0, 0.3, 1.0);
        let right = self.rect_path(0.6, 0.0, 0.9, 1.0);
        let diamond_at = self.r.below(length);
        let shift = self.page.width() / 64.0;
        let mut parent = None;
        for i in 0..length {
            let path = match kind {
                1 if i == diamond_at => diamond,
                2 if i == 0 => left,
                2 => right,
                _ => wide,
            };
            let to = if kind == 3 { Matrix::translate(if i % 2 == 0 { shift } else { -shift }, 0.0) } else { Matrix::identity() };
            parent = Some(self.clip(parent, path, to, FillRule::NonZero));
        }
        parent.unwrap()
    }

    fn glyphs(&mut self, state: State) -> Op {
        let color = self.color();
        let paint = self.scene.add_paint(Paint::Rgb(color));
        let first = self.scene.glyphs.len() as u32;
        for i in 0..2 + self.r.below(12) {
            let glyph = crate::font::glyph_for_code(33 + self.r.below(90) as u8);
            self.scene.glyphs.push(RunGlyph { glyph, x: i as f32 * 556.0 });
        }
        let end = self.scene.glyphs.len() as u32;
        let em = self.page.width() * self.r.of(&[0.002, 0.02, 0.1, 0.25]) / 1000.0;
        let (u, v) = (self.r.between(0.0, 0.5), self.r.between(0.1, 0.9));
        let origin = self.at(u, v);
        let to_node = Matrix::new(em, 0.0, 0.0, em, origin.x, origin.y);
        let run = self.scene.add_run(GlyphRun { to_node, paint, glyphs: first..end });
        let state = self.state(state);
        Op::Glyphs { run, state }
    }

    fn soft_mask(&mut self) -> SoftMask {
        let path = self.rect_path(0.0, 0.0, 0.7, 0.7);
        let op = self.fill(path, [0.5, 0.5, 0.5]);
        let node = self.scene.add_node(Node { bbox: None, group: None, ops: vec![op] });
        SoftMask { node, to_node: Matrix::identity(), params: None }
    }

    fn tiled(&mut self) -> Op {
        let w = self.page.width() / 8.0;
        let at = self.at(0.0, 0.0);
        let mut b = PathBuilder::new();
        b.rect(Rect::new(at.x, at.y, at.x + w / 2.0, at.y + w / 2.0));
        let path = self.scene.add_path(b.finish());
        let dot = self.fill(path, [0.8, 0.2, 0.2]);
        let cell = self.scene.add_node(Node { bbox: None, group: None, ops: vec![dot] });
        let bbox = Rect::new(at.x, at.y, at.x + w, at.y + w);
        let t = self.scene.add_tiling(Tiling { cell, to_node: Matrix::identity(), bbox, x_step: w, y_step: w });
        let paint = self.scene.add_paint(Paint::Tiling(t));
        let area = self.box_path();
        let state = self.plain();
        Op::Fill { path: area, to_node: identity(), rule: FillRule::NonZero, paint, state }
    }

    /// Una pieza de debajo o de encima. Las de `kind` alto no son piezas o llevan recortes.
    fn piece(&mut self, below: bool) -> Op {
        let kind = match self.r.below(40) {
            0..=5 if below => 0,
            0..=5 => 2,
            6..=9 if below => 1,
            6..=9 => 2,
            10..=14 => 2,
            15..=16 => 3,
            17..=18 => 4,
            19..=21 => 5,
            22..=23 => 6,
            24 if self.r.chance(2) => 7,
            25 if self.r.chance(2) => 8,
            26 if self.r.chance(2) => 9,
            27..=28 => 10,
            29..=31 => 11,
            32..=34 => 14,
            35 => 15,
            36 => 16,
            37 => 17,
            38 => 0,
            _ => 18,
        };
        match kind {
            0 => {
                self.tag("pieza-pagina-blanca");
                let p = self.page_path();
                self.fill(p, [1.0, 1.0, 1.0])
            }
            1 => {
                self.tag("pieza-pagina-color");
                let p = self.page_path();
                let color = self.color();
                self.fill(p, color)
            }
            2 => {
                self.tag("pieza-rectangulo");
                let p = self.box_path();
                let color = self.color();
                self.fill(p, color)
            }
            3 => {
                self.tag("pieza-triangulo");
                let pts = [self.at(0.1, 0.1), self.at(0.8, 0.3), self.at(0.3, 0.9)];
                let p = self.polygon(&pts, true);
                let color = self.color();
                self.fill(p, color)
            }
            4 => {
                self.tag("pieza-trazo");
                let (u0, v0) = (self.r.between(-0.1, 0.5), self.r.between(0.0, 1.0));
                let (u1, v1) = (self.r.between(0.4, 1.1), self.r.between(0.0, 1.0));
                let pts = [self.at(u0, v0), self.at(u1, v1)];
                let p = self.polygon(&pts, false);
                let width = self.page.width() * self.r.of(&[0.001, 0.03, 0.2, 2.0]);
                let color = self.color();
                let to_node = if self.r.chance(3) {
                    let m = Matrix::new(1.0, 0.0, 0.0, 0.7, 1.5, -2.0);
                    self.scene.add_matrix(m)
                } else {
                    identity()
                };
                let state = State { stroke_alpha: if self.r.chance(3) { 0.4 } else { 1.0 }, ..State::default() };
                self.stroke(p, width, Vec::new(), color, state, to_node)
            }
            5 => {
                self.tag("pieza-texto");
                let state = if self.r.chance(4) { State { fill_alpha: 0.6, ..State::default() } } else { State::default() };
                self.glyphs(state)
            }
            6 => {
                self.tag("pieza-translucida");
                let p = if self.r.chance(3) { self.page_path() } else { self.box_path() };
                let color = self.color();
                let fill_alpha = self.r.of(&[0.0, 0.5, 0.99]);
                self.fill_with(p, color, State { fill_alpha, ..State::default() }, FillRule::NonZero)
            }
            7 => {
                self.tag("pieza-mezcla");
                let p = self.box_path();
                let color = self.color();
                let blend = self.r.of(&[Blend::Multiply, Blend::Screen, Blend::Difference, Blend::Hue]);
                self.fill_with(p, color, State { blend, ..State::default() }, FillRule::NonZero)
            }
            8 => {
                self.tag("pieza-mascara");
                let soft_mask = Some(self.soft_mask());
                let p = self.box_path();
                let color = self.color();
                self.fill_with(p, color, State { soft_mask, ..State::default() }, FillRule::NonZero)
            }
            9 => {
                self.tag("pieza-mosaico");
                self.tiled()
            }
            10 => {
                self.tag("pieza-recorte");
                let clip = if self.r.chance(2) {
                    self.rect_clip(0.1, 0.2, 0.8, 0.7)
                } else {
                    let shape = self.odd_shape();
                    let parent = if self.r.chance(2) { Some(self.rect_clip(0.0, 0.0, 0.7, 1.0)) } else { None };
                    let rule = if self.r.chance(2) { FillRule::EvenOdd } else { FillRule::NonZero };
                    self.clip(parent, shape, Matrix::identity(), rule)
                };
                let p = self.box_path();
                let color = self.color();
                self.fill_with(p, color, State { clip: Some(clip), ..State::default() }, FillRule::NonZero)
            }
            11 => {
                self.tag("pieza-cadena");
                let clip = self.deep_clip();
                let pts = [self.at(0.0, 0.5), self.at(1.0, 0.5)];
                let p = self.polygon(&pts, false);
                let color = self.color();
                let width = self.page.height() * 0.9;
                self.stroke(p, width, Vec::new(), color, State { clip: Some(clip), ..State::default() }, identity())
            }
            14 => {
                self.tag("pieza-tono");
                let p = self.box_path();
                let tone = self.tone;
                self.fill(p, tone)
            }
            15 => {
                self.tag("pieza-tono-claro");
                let p = self.box_path();
                self.fill(p, [0.9, 0.85, 0.95])
            }
            16 => {
                self.tag("pieza-fuera");
                let p = self.rect_path(1.5, 1.5, 1.8, 1.9);
                let pts = [self.at(-0.8, -0.5), self.at(-0.5, -0.5)];
                if self.r.chance(2) {
                    let color = self.color();
                    self.fill(p, color)
                } else {
                    let q = self.polygon(&pts, false);
                    let width = self.page.width() * 0.01;
                    self.stroke(q, width, Vec::new(), [0.2, 0.3, 0.4], State::default(), identity())
                }
            }
            17 => {
                self.tag("pieza-curvas");
                let (a, b, c, d) = (self.at(0.1, 0.5), self.at(0.3, -0.2), self.at(0.9, 1.3), self.at(0.8, 0.4));
                let mut builder = PathBuilder::new();
                builder.move_to(a);
                builder.cubic_to(b, c, d);
                builder.cubic_to(c, b, a);
                builder.close();
                let p = self.scene.add_path(builder.finish());
                let color = self.color();
                self.fill_with(p, color, State::default(), FillRule::EvenOdd)
            }
            _ => {
                self.tag("pieza-trazo-recortado");
                let clip = self.rect_clip(0.2, 0.1, 0.9, 0.8);
                let pts = [self.at(0.0, 0.0), self.at(1.0, 1.0)];
                let p = self.polygon(&pts, false);
                let width = self.page.width() * 0.3;
                let color = self.color();
                self.stroke(p, width, Vec::new(), color, State { clip: Some(clip), ..State::default() }, identity())
            }
        }
    }

    fn pieces(&mut self, below: bool) -> Vec<Op> {
        let count = self.r.of(&[0, 1, 1, 1, 1, 1, 2, 2, 2, 3, 4, 5]);
        self.tag(&format!("{}-{count}", if below { "bajo" } else { "sobre" }));
        (0..count).map(|_| self.piece(below)).collect()
    }

    /// El recorte común del núcleo: casi siempre ninguno.
    fn core_clip(&mut self) -> Option<ClipId> {
        match self.r.below(12) {
            0 | 1 => {
                self.tag("nucleo-recorte-rect");
                Some(self.rect_clip(0.13, 0.11, 0.86, 0.9))
            }
            2 => {
                self.tag("nucleo-recorte-pagina");
                Some(self.rect_clip(-0.1, -0.1, 1.1, 1.1))
            }
            3 if self.r.chance(2) => {
                self.tag("nucleo-recorte-con-padre");
                let parent = Some(self.rect_clip(0.0, 0.0, 0.9, 0.9));
                let path = self.rect_path(0.1, 0.1, 1.0, 1.0);
                Some(self.clip(parent, path, Matrix::identity(), FillRule::NonZero))
            }
            3 => {
                self.tag("nucleo-recorte-raro");
                let shape = self.odd_shape();
                Some(self.clip(None, shape, Matrix::identity(), FillRule::NonZero))
            }
            _ => None,
        }
    }

    fn oracle(&mut self) -> Vec<Op> {
        let steps = self.r.of(&[5, 20]);
        let mut text = String::from("{ 0 0 0\n");
        for _ in 0..steps {
            text.push_str(ORACLE_STEP);
            text.push('\n');
        }
        text.push_str(&format!(
            "pop pop 3 1 roll pop pop dup {steps} ge {{pop 0 0 0}} {{sqrt 40 mul dup sin 1 add 2 div exch dup 50 add sin 1 add 2 div exch 110 add sin 1 add 2 div}} ifelse }}"
        ));
        let function = Function::from_type4(text.as_bytes(), &[[-2.1, 0.7], [-1.4, 1.4]], &[[0.0, 1.0]; 3]).unwrap();
        let (sx, sy) = (self.page.width() / 2.8, self.page.height() / 2.8);
        let matrix = Matrix::new(sx, 0.0, 0.0, -sy, self.page.x0() + 2.1 * sx, self.page.y0() + 1.4 * sy);
        let shading = self.scene.add_shading(Shading {
            kind: ShadingKind::FunctionBased { domain: [-2.1, 0.7, -1.4, 1.4], matrix, function: Arc::new(function) },
            background: None,
            bbox: None,
        });
        let clip = if self.r.chance(8) { Some(self.rect_clip(-0.1, -0.1, 1.1, 1.1)) } else { None };
        let fill_alpha = if self.r.chance(12) { 0.5 } else { 1.0 };
        let state = self.state(State { clip, fill_alpha, ..State::default() });
        let op = Op::Shade { shading, to_node: identity(), state };
        if self.r.chance(5) {
            // Dentro de un Form.
            self.tag("oraculo-en-form");
            let node = self.scene.add_node(Node { bbox: None, group: None, ops: vec![op] });
            let state = self.plain();
            return vec![Op::Child { node, to_node: identity(), state }];
        }
        vec![op]
    }

    fn needles(&mut self) -> Vec<Op> {
        let mut b = PathBuilder::new();
        let count = self.r.of(&[4096, 5000, 5000, 4095]);
        let center = self.at(0.5, 0.5);
        let reach = self.page.width() * self.r.of(&[0.6, 0.9]);
        // Cortas: el camino general paga cada cruce entre agujas.
        let long = self.page.width() * self.r.of(&[0.04, 0.06, 0.1]);
        for i in 0..count {
            let (sin, cos) = (i as f64 * 2.399_963).sin_cos();
            let cx = center.x + reach * ((i as f64 * 0.7548).fract() - 0.5);
            let cy = center.y + reach * ((i as f64 * 0.5698).fract() - 0.5);
            let (nx, ny) = (-sin * 0.02, cos * 0.02);
            let (ax, ay) = (cx - cos * long, cy - sin * long);
            b.move_to(Point::new(ax + nx, ay + ny));
            b.line_to(Point::new(cx + cos * long, cy + sin * long));
            b.line_to(Point::new(ax - nx, ay - ny));
            b.close();
        }
        let path = self.scene.add_path(b.finish());
        let clip = self.core_clip();
        let color = self.color();
        vec![self.fill_with(path, color, State { clip, ..State::default() }, FillRule::NonZero)]
    }

    /// Una trama de `lines` líneas repartidas en una a tres familias.
    fn hatch_lines(&mut self, lines: usize, clip: Option<ClipId>) -> Vec<Op> {
        let families = self.r.of(&[1, 1, 1, 2, 2, 3]);
        let angles = [0.0f64, 90.0, 45.0, -45.0, 30.0];
        let first = self.r.below(angles.len());
        let color = self.color();
        let varied = self.r.chance(4);
        // El periodo, dos guiones, ha de quedar bajo 1/500 de píxel; alguno no llega.
        let period = self.r.of(&[0.0005, 0.0005, 0.0002, 0.0004, 0.002]);
        let mut ops = Vec::new();
        for i in 0..lines {
            let family = i % families;
            let angle = angles[(first + family * 2) % angles.len()].to_radians();
            let (sin, cos) = angle.sin_cos();
            let step = self.page.width() * 1.3 / lines.div_ceil(families) as f64;
            let offset = ((i / families) as f64 + 0.5) * step - self.page.width() * 0.65;
            let center = self.at(0.5, 0.5);
            let (mx, my) = (center.x - sin * offset, center.y + cos * offset);
            let far = self.page.width() * 3.0;
            let pts = [Point::new(mx - cos * far, my - sin * far), Point::new(mx + cos * far, my + sin * far)];
            let path = self.polygon(&pts, false);
            let tint = if varied { self.color() } else { color };
            let width = (step * [0.3, 0.6, 0.45][family]).min(self.page.width() * 0.2);
            ops.push(self.stroke(path, width, vec![period, period], tint, State { clip, ..State::default() }, identity()));
        }
        ops
    }

    fn hatch(&mut self) -> Vec<Op> {
        let lines = self.r.of(&[1, 1, 2, 6, 9, 12, 24]);
        let clip = self.core_clip();
        self.hatch_lines(lines, clip)
    }

    fn mesh(&mut self) -> Vec<Op> {
        let shades = self.r.of(&[1, 1, 1, 2]);
        let mut ops = Vec::new();
        let clip = self.core_clip();
        let blend = self.r.of(&[Blend::Normal, Blend::Normal, Blend::Normal, Blend::Hue, Blend::Difference, Blend::Screen, Blend::Multiply]);
        self.tag(if blend == Blend::Normal { "malla-normal" } else { "malla-mezcla" });
        for k in 0..shades {
            let mut vertices = Vec::new();
            let (lo, hi) = if self.r.chance(4) { (-0.05, 1.05) } else { (0.12, 0.88) };
            for j in 0..3 {
                for i in 0..3 {
                    let (u, v) = (f64::from(i) / 2.0, f64::from(j) / 2.0);
                    let color = [(255.0 * u) as u8, (255.0 * v) as u8, (255.0 * (1.0 - u * v)) as u8 ^ (k * 90) as u8];
                    let p = self.at(lo + (hi - lo) * u + 0.05 * (v * 5.0).sin(), lo + (hi - lo) * v + 0.05 * (u * 4.0).cos());
                    vertices.push(MeshVertex { x: p.x as f32, y: p.y as f32, color });
                }
            }
            let shading = self.scene.add_shading(Shading {
                kind: ShadingKind::LatticeMesh { columns: 3, rows: 3, vertices: vertices.into() },
                background: None,
                bbox: None,
            });
            let fill_alpha = self.r.of(&[1.0, 1.0, 0.6]);
            let state = self.state(State { clip, blend, fill_alpha, ..State::default() });
            ops.push(Op::Shade { shading, to_node: identity(), state });
        }
        ops
    }

    /// El núcleo de recortes de las pruebas: más de 256 recortes que se estrechan, con un relleno de página en cada uno.
    fn shrink(&mut self) -> Vec<Op> {
        let page = self.page_path();
        let count = self.r.of(&[255, 300]);
        let mut parent = None;
        let mut ops = Vec::new();
        for i in 0..count {
            let inset = 0.1 + (i * 20 / count) as f64 / 64.0;
            let path = self.rect_path(inset, inset, 1.0 - inset, 1.0 - inset);
            parent = Some(self.clip(parent, path, Matrix::identity(), FillRule::NonZero));
            let v = (i % 40) as f32 / 40.0;
            ops.push(self.fill_with(page, [v, 1.0 - v, 0.5], State { clip: parent, ..State::default() }, FillRule::NonZero));
        }
        ops
    }

    fn core(&mut self, kind: usize) -> Vec<Op> {
        match kind {
            0 => self.oracle(),
            1 => self.needles(),
            2 | 3 => self.hatch(),
            4 => self.shrink(),
            _ => self.mesh(),
        }
    }

    /// El Form de la trama: la página solo pinta un nodo con muchos trazos.
    fn form(&mut self) -> Vec<Op> {
        let lines = self.r.of(&[8, 9, 10, 14, 24]);
        let inner_clip = if self.r.chance(8) { Some(self.rect_clip(0.1, 0.1, 0.9, 0.9)) } else { None };
        let mut ops = if self.r.chance(2) { self.pieces(true) } else { Vec::new() };
        ops.extend(self.hatch_lines(lines, inner_clip));
        if self.r.chance(2) {
            ops.extend(self.pieces(false));
        }
        let bbox = match self.r.below(8) {
            0 => Some(Rect::from_points(self.at(-1.0, -1.0), self.at(2.0, 2.0))),
            1 => Some(Rect::from_points(self.at(0.2, 0.2), self.at(0.8, 0.8))),
            _ => None,
        };
        let group = if self.r.chance(15) { Some(Group { isolated: self.r.chance(2), knockout: false }) } else { None };
        let node = self.scene.add_node(Node { bbox, group, ops });
        let to_node = match self.r.below(4) {
            0 => self.scene.add_matrix(Matrix::translate(0.6, -0.4)),
            1 => self.scene.add_matrix(Matrix::new(0.9, 0.0, 0.0, 1.1, 1.0, 1.0)),
            _ => identity(),
        };
        let state = match self.r.below(12) {
            0 => State { fill_alpha: 0.5, ..State::default() },
            1 => State { stroke_alpha: 0.5, ..State::default() },
            2 => State { clip: Some(self.rect_clip(-0.5, -0.5, 1.5, 1.5)), ..State::default() },
            3 => State { clip: Some(self.rect_clip(0.1, 0.1, 0.9, 0.9)), ..State::default() },
            4 => State { blend: Blend::Multiply, ..State::default() },
            _ => State::default(),
        };
        let state = self.state(state);
        vec![Op::Child { node, to_node, state }]
    }
}

pub fn case(seed: u64) -> (Case, Vec<String>) {
    let mut r = Rng::new(seed);
    // El núcleo: oráculo, agujas, trama, recortes o malla; el último, una trama dentro de un Form.
    let kind = [0, 1, 2, 3, 5, 5, 2, 9, 5, 0, 5, 9, 2, 5, 9, 0, 5, 3, 2, 4][(seed % 20) as usize];
    let size = if kind == 1 { 48 } else { r.of(&[48u32, 64, 64, 80, 96]) };
    let (width, height) = (size, size + 4 * r.below(3) as u32);
    let (w, h) = (f64::from(width), f64::from(height));
    let page_to_pixel = match r.below(6) {
        0 => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, h),
        1 => Matrix::new(0.9, 0.0, 0.0, 0.9, 2.3, 1.7),
        2 => Matrix::new(0.0, 1.0, 1.0, 0.0, 0.0, 0.0),
        3 => Matrix::new(1.25, 0.0, 0.0, 1.25, -3.0, 0.0),
        _ => Matrix::identity(),
    };
    let inverse = page_to_pixel.invert().unwrap();
    let page = Rect::from_points(inverse.apply(Point::new(0.0, 0.0)), inverse.apply(Point::new(w, h)));
    let tone = if r.chance(5) { [0.8, 0.95, 0.9] } else { [0.15, 0.55, 0.35] };
    let mut m = Maker { r, scene: Scene::new(), page, tone, seen: Vec::new() };
    m.tag(match kind {
        0 => "gen-oraculo",
        1 => "gen-agujas",
        2 | 3 => "gen-trama",
        4 => "gen-recortes",
        9 => "gen-form",
        _ => "gen-malla",
    });
    let ops = if kind == 9 {
        m.form()
    } else {
        let mut ops = m.pieces(true);
        ops.extend(m.core(kind));
        if m.r.chance(25) {
            // Dos núcleos.
            m.tag("dos-nucleos");
            let other = m.r.of(&[2, 5, 0]);
            ops.extend(m.core(other));
        }
        ops.extend(m.pieces(false));
        ops
    };
    let root = m.scene.root.index();
    m.scene.nodes[root].ops = ops;
    if m.r.chance(20) {
        m.tag("raiz-grupo");
        m.scene.nodes[root].group = Some(Group { isolated: m.r.chance(3), knockout: false });
    }
    if m.r.chance(30) {
        m.tag("raiz-caja");
        m.scene.nodes[root].bbox = Some(Rect::from_points(m.at(-0.1, -0.1), m.at(1.1, 1.1)));
    }
    (Case { scene: m.scene, view: View { width, height, page_to_pixel }, samples: 1, seed: 0 }, m.seen)
}
