//! Escenas de subárboles repetidos, para el camino memorizado: las de sus pruebas (`memo/tests.rs`, `layered_tests.rs` y
//! `seam_tests.rs`) con los números al azar, y muchas que fallan por poco una de las condiciones.

use super::gen_scene::Case;
use crate::function::{Function, FunctionKind};
use crate::geom::{Matrix, Point, Rect};
use crate::scene::*;
use crate::shading::{Shading, ShadingKind};
use crate::soft_mask::MaskParams;
use crate::view::View;
use std::sync::Arc;

const ISOLATED: Option<Group> = Some(Group { isolated: true, knockout: false });

const BLENDS: [Blend; 16] = [
    Blend::Normal,
    Blend::Multiply,
    Blend::Screen,
    Blend::Overlay,
    Blend::Darken,
    Blend::Lighten,
    Blend::ColorDodge,
    Blend::ColorBurn,
    Blend::HardLight,
    Blend::SoftLight,
    Blend::Difference,
    Blend::Exclusion,
    Blend::Hue,
    Blend::Saturation,
    Blend::Color,
    Blend::Luminosity,
];

fn page() -> Rect {
    Rect::new(0.0, 0.0, 1000.0, 1000.0)
}

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    fn below(&mut self, n: u64) -> u64 {
        (self.next() >> 20) % n
    }

    /// Una de cada `n` veces.
    fn one_in(&mut self, n: u64) -> bool {
        self.below(n) == 0
    }

    fn between(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * ((self.next() >> 11) as f64 / (1u64 << 53) as f64)
    }

    fn pick<T: Copy>(&mut self, values: &[T]) -> T {
        values[self.below(values.len() as u64) as usize]
    }

    fn color(&mut self) -> [f32; 3] {
        [0; 3].map(|_| self.pick(&[0.0, 0.1, 0.25, 0.5, 0.6, 0.85, 1.0]))
    }

    fn alpha(&mut self) -> f32 {
        self.pick(&[1.0, 1.0, 1.0, 0.85, 0.7, 0.5, 0.35, 0.0])
    }
}

/// Una copia centrada en `(cx, cy)`, como `fixed_placement`.
fn placed(cx: f64, cy: f64, scale: f64, degrees: f64) -> Matrix {
    let (sn, cs) = degrees.to_radians().sin_cos();
    let (a, b, c, d) = (scale * cs, scale * sn, -scale * sn, scale * cs);
    Matrix::new(a, b, c, d, cx - (a * 500.0 + c * 500.0), cy - (b * 500.0 + d * 500.0))
}

struct Gen {
    r: Rng,
    s: Scene,
    /// Cadenas que cumplen todo lo que pide la pirámide: sin recortes ni dibujos entre copias, y con máscara reconocible.
    clean: bool,
    /// Copias grandes que se amontonan: cada azulejo ve cientos de hojas y ni la poda ni los eventos por píxel dan abasto.
    crowded: bool,
}

impl Gen {
    fn placement(&mut self, copies: u64, k: u64) -> Matrix {
        let turn = std::f64::consts::TAU * (k as f64 + self.r.between(-0.2, 0.2)) / copies as f64;
        let away = self.r.between(60.0, 280.0);
        let (sn, cs) = turn.sin_cos();
        let scale = if self.crowded { self.r.between(0.62, 0.7) } else { self.r.between(0.35, 0.62) };
        let angle = if self.r.one_in(3) { 0.0 } else { self.r.between(-80.0, 80.0) };
        placed(500.0 + away * cs, 500.0 + away * sn, scale, angle)
    }

    fn function(&mut self, outputs: usize) -> Arc<Function> {
        let f = match self.r.below(9) {
            // Costosa, y con entero: decide cómo se muestrea por lotes.
            0 if outputs == 3 => Function::from_type4(
                b"{ dup 360 mul sin 0.5 mul 0.5 add exch dup 4 mul truncate 4 div exch 1 exch sub }",
                &[[0.0, 1.0]],
                &[[0.0, 1.0]; 3],
            )
            .unwrap(),
            _ => {
                let c0: Vec<f64> = (0..outputs).map(|_| self.r.between(-0.1, 1.1)).collect();
                let c1: Vec<f64> = (0..outputs).map(|_| self.r.between(-0.1, 1.1)).collect();
                let n = self.r.pick(&[1.0, 1.3, 1.5, 2.0, 0.5]);
                Function::from_type2([0.0, 1.0], &c0, &c1, n, None).unwrap()
            }
        };
        Arc::new(f)
    }

    fn shading(&mut self) -> ShadingId {
        let outputs = if self.r.one_in(6) { 1 } else { 3 };
        let extend = [self.r.one_in(2), self.r.one_in(2)];
        let domain = if self.r.one_in(5) { [0.2, 0.8] } else { [0.0, 1.0] };
        let kind = match self.r.below(8) {
            0..=4 => {
                let shift = if self.r.one_in(3) { self.r.between(-150.0, 150.0) } else { 0.0 };
                let r0 = if self.r.one_in(4) { self.r.between(0.0, 200.0) } else { 0.0 };
                let r1 = self.r.between(250.0, 620.0);
                let function = self.function(outputs);
                ShadingKind::Radial { coords: [500.0 + shift, 500.0, r0, 500.0, 500.0, r1], domain, function, extend }
            }
            5 | 6 => {
                let coords = [self.r.between(0.0, 400.0), self.r.between(0.0, 900.0), self.r.between(500.0, 1000.0), 500.0];
                let function = self.function(outputs);
                ShadingKind::Axial { coords, domain, function, extend }
            }
            _ => {
                let function = Function::from_type4(b"{ 2 copy mul 3 1 roll }", &[[0.0, 1.0]; 2], &[[0.0, 1.0]; 3]).unwrap();
                ShadingKind::FunctionBased {
                    domain: [0.0, 1.0, 0.0, 1.0],
                    matrix: Matrix::new(800.0, 60.0, -90.0, 750.0, 120.0, 90.0),
                    function: Arc::new(function),
                }
            }
        };
        let background = if self.r.one_in(12) { Some(self.r.color()) } else { None };
        let bbox = if self.r.one_in(8) { Some(Rect::new(150.0, 200.0, 870.0, 810.0)) } else { None };
        self.s.add_shading(Shading { kind, background, bbox })
    }

    fn path(&mut self) -> PathId {
        let mut b = PathBuilder::new();
        let j = self.r.between(-60.0, 60.0);
        match self.r.below(6) {
            0 | 1 => b.rect(Rect::new(160.0 + j, 160.0, 840.0, 840.0 - j)),
            2 => b.rect(page()),
            3 => {
                b.move_to(Point::new(500.0, 80.0 + j));
                b.line_to(Point::new(930.0, 500.0));
                b.line_to(Point::new(500.0 + j, 920.0));
                b.line_to(Point::new(70.0, 500.0));
                b.close();
            }
            4 => {
                b.move_to(Point::new(500.0, 120.0));
                b.cubic_to(Point::new(760.0, 120.0 + j), Point::new(900.0, 300.0), Point::new(880.0, 520.0));
                b.cubic_to(Point::new(860.0, 800.0), Point::new(620.0 + j, 920.0), Point::new(360.0, 860.0));
                b.cubic_to(Point::new(80.0, 760.0), Point::new(120.0, 200.0), Point::new(500.0, 120.0));
                b.close();
            }
            _ => {
                // Se cruza consigo misma: cada regla rellena otra cosa.
                let turn = std::f64::consts::TAU * 0.4;
                for i in 0..5 {
                    let (sn, cs) = (turn * f64::from(i) + j).sin_cos();
                    let p = Point::new(500.0 + 430.0 * cs, 500.0 + 430.0 * sn);
                    if i == 0 { b.move_to(p) } else { b.line_to(p) }
                }
                b.close();
            }
        }
        self.s.add_path(b.finish())
    }

    fn clip(&mut self) -> ClipId {
        let parent = if self.r.one_in(3) { Some(self.clip()) } else { None };
        let path = self.path();
        let to_node = if self.r.one_in(2) { Matrix::identity() } else { placed(500.0, 480.0, 0.9, 20.0) };
        let rule = self.r.pick(&[FillRule::NonZero, FillRule::EvenOdd]);
        self.s.add_clip(Clip { parent, path, to_node, rule })
    }

    /// Una luminosidad como la de los PDF de la arena, u otra parecida.
    fn mask(&mut self) -> NodeId {
        let radial = self.clean || !self.r.one_in(5);
        let shading = if radial {
            let n = self.r.pick(&[1.0, 1.5, 1.5, 2.2]);
            let (a, b) = self.r.pick(&[(1.0, 0.0), (1.0, 0.0), (1.0, 0.0), (1.0, 0.0), (0.0, 1.0), (0.9, 0.2)]);
            // Un gris de una salida, que es lo que la pirámide reconoce; a veces, el mismo gris ya en tres.
            let (a, b) = if self.clean { (1.0, 0.0) } else { (a, b) };
            let function = Arc::new(if !self.clean && self.r.one_in(8) {
                Function::from_type2([0.0, 1.0], &[a; 3], &[b; 3], n, None).unwrap()
            } else {
                let inner = Function::from_type2([0.0, 1.0], &[a], &[b], n, None).unwrap();
                Function { kind: FunctionKind::GrayToRgb { inner: Box::new(inner) } }
            });
            let extend = if self.clean { [self.r.one_in(2), true] } else { self.r.pick(&[[true, true], [true, true], [false, false]]) };
            self.s.add_shading(Shading {
                kind: ShadingKind::Radial { coords: [500.0, 500.0, 0.0, 500.0, 500.0, 520.0], domain: [0.0, 1.0], function, extend },
                background: None,
                bbox: None,
            })
        } else {
            self.shading()
        };
        let state = self.s.add_state(State::default());
        let to_node = self.s.add_matrix(Matrix::identity());
        let mut ops = vec![Op::Shade { shading, to_node, state }];
        if !self.clean && self.r.one_in(12) {
            let fill = self.fill(State::default());
            ops.push(fill);
        }
        let group = Some(Group { isolated: self.r.one_in(2), knockout: self.r.one_in(20) });
        self.s.add_node(Node { bbox: Some(page()), group, ops })
    }

    fn soft_mask(&mut self, node: NodeId) -> Option<SoftMask> {
        let to_node = if self.r.one_in(4) { placed(480.0, 520.0, 0.9, 15.0) } else { Matrix::identity() };
        let params = if !self.clean && self.r.one_in(12) { MaskParams::new(self.r.one_in(2), [0.2; 3], None) } else { None };
        Some(SoftMask { node, to_node, params })
    }

    fn fill(&mut self, state: State) -> Op {
        let path = self.path();
        let color = self.r.color();
        let paint = self.s.add_paint(Paint::Rgb(color));
        let to_node = self.s.add_matrix(Matrix::identity());
        let rule = self.r.pick(&[FillRule::NonZero, FillRule::NonZero, FillRule::EvenOdd]);
        let state = self.s.add_state(state);
        Op::Fill { path, to_node, rule, paint, state }
    }

    fn drawing(&mut self, state: State) -> Op {
        match self.r.below(8) {
            0..=2 => self.fill(state),
            3..=5 => {
                let shading = self.shading();
                let matrix = if self.r.one_in(3) { placed(500.0, 500.0, 0.8, 30.0) } else { Matrix::identity() };
                let to_node = self.s.add_matrix(matrix);
                let state = self.s.add_state(state);
                Op::Shade { shading, to_node, state }
            }
            6 => {
                let mut b = PathBuilder::new();
                b.move_to(Point::new(120.0, 180.0));
                for i in 1..=self.r.below(9) {
                    b.line_to(Point::new(120.0 + i as f64 * 95.0, if i % 2 == 0 { 180.0 } else { 820.0 }));
                }
                let path = self.s.add_path(b.finish());
                let style = self.s.add_stroke(StrokeStyle {
                    width: self.r.pick(&[0.0, 6.0, 28.0, 90.0]),
                    cap: self.r.pick(&[LineCap::Butt, LineCap::Round, LineCap::Square]),
                    join: self.r.pick(&[LineJoin::Miter, LineJoin::Round, LineJoin::Bevel]),
                    miter_limit: 10.0,
                    dash: if self.r.one_in(4) { vec![120.0, 60.0] } else { Vec::new() },
                    dash_phase: 0.0,
                });
                let color = self.r.color();
                let paint = self.s.add_paint(Paint::Rgb(color));
                let to_node = self.s.add_matrix(Matrix::identity());
                let state = self.s.add_state(state);
                Op::Stroke { path, to_node, style, paint, state }
            }
            _ => {
                let first = self.s.glyphs.len() as u32;
                for i in 0..1 + self.r.below(4) {
                    let glyph = crate::font::glyph_for_code(33 + self.r.below(94) as u8);
                    self.s.glyphs.push(RunGlyph { glyph, x: i as f32 * 600.0 });
                }
                let end = self.s.glyphs.len() as u32;
                let k = self.r.between(0.2, 0.6);
                let color = self.r.color();
                let paint = self.s.add_paint(Paint::Rgb(color));
                let run = self.s.add_run(GlyphRun { to_node: Matrix::new(k, 0.0, 0.0, k, 150.0, 350.0), paint, glyphs: first..end });
                let state = self.s.add_state(state);
                Op::Glyphs { run, state }
            }
        }
    }

    fn child(&mut self, node: NodeId, matrix: Matrix, state: State) -> Op {
        let to_node = self.s.add_matrix(matrix);
        let state = self.s.add_state(state);
        Op::Child { node, to_node, state }
    }

    fn form(&mut self, group: Option<Group>, ops: Vec<Op>) -> NodeId {
        self.s.add_node(Node { bbox: Some(page()), group, ops })
    }

    fn leaf(&mut self, busy: u64, grouped: bool) -> NodeId {
        let clip = if self.r.one_in(6) { Some(self.clip()) } else { None };
        let blended = self.r.one_in(5);
        let ops = (0..1 + self.r.below(busy))
            .map(|_| {
                let alpha = self.r.alpha();
                let blend = if blended { self.r.pick(&BLENDS) } else { Blend::Normal };
                self.drawing(State { clip, blend, fill_alpha: alpha, stroke_alpha: alpha, soft_mask: None })
            })
            .collect();
        self.form(if grouped { ISOLATED } else { None }, ops)
    }

    /// Cadena de niveles iguales sobre un nodo base, como `pyramid_scene`.
    fn chain(&mut self, levels: u64) -> NodeId {
        let leaf = self.leaf(3, false);
        let bottom = 1 + self.r.below(4);
        let ops = (0..bottom)
            .map(|k| {
                let matrix = self.placement(bottom, k);
                self.child(leaf, matrix, State::default())
            })
            .collect();
        let mut below = self.form(ISOLATED, ops);
        let copies = if self.crowded { 4 } else { 2 + self.r.below(if self.clean { 2 } else { 3 }) };
        let plain = self.r.one_in(3);
        let mask = if !plain && self.r.one_in(2) { Some(self.mask()) } else { None };
        let same = self.r.one_in(2);
        let common = self.r.pick(&BLENDS);
        let mut template = Vec::new();
        for k in 0..copies {
            let matrix = self.placement(copies, k);
            let alpha = if plain { 1.0 } else { self.r.alpha() };
            let blend = if plain { Blend::Normal } else if same { common } else { self.r.pick(&BLENDS) };
            let soft_mask = match mask {
                Some(node) if same || self.r.one_in(2) => self.soft_mask(node),
                _ => None,
            };
            let clip = if !self.clean && self.r.one_in(12) { Some(self.clip()) } else { None };
            template.push(self.child(below, matrix, State { clip, blend, fill_alpha: alpha, stroke_alpha: alpha, soft_mask }));
        }
        // Dibujos propios de cada nivel entre las copias.
        if !self.clean && self.r.one_in(5) {
            let alpha = self.r.alpha();
            let own = self.drawing(State { fill_alpha: alpha, stroke_alpha: alpha, ..State::default() });
            let at = self.r.below(template.len() as u64 + 1) as usize;
            template.insert(at, own);
        }
        for _ in 0..levels {
            let ops = template
                .iter()
                .map(|op| match *op {
                    Op::Child { to_node, state, .. } => Op::Child { node: below, to_node, state },
                    other => other,
                })
                .collect();
            below = self.form(ISOLATED, ops);
        }
        below
    }

    /// Grupos repetidos con cada nivel distinto, como `make_scene`.
    fn mixed(&mut self, levels: u64) -> NodeId {
        let grouped = self.r.one_in(2);
        let mut below = self.leaf(4, grouped);
        let mask = self.mask();
        for level in 0..levels {
            let copies = 2 + self.r.below(3);
            let ops = (0..copies)
                .map(|k| {
                    let matrix = self.placement(copies, k);
                    let state = if level == 0 && !grouped {
                        State::default()
                    } else {
                        let alpha = self.r.alpha();
                        let soft_mask = if self.r.one_in(4) { self.soft_mask(mask) } else { None };
                        let clip = if self.r.one_in(4) { Some(self.clip()) } else { None };
                        State { clip, blend: self.r.pick(&BLENDS), fill_alpha: alpha, stroke_alpha: alpha, soft_mask }
                    };
                    self.child(below, matrix, state)
                })
                .collect();
            below = self.form(ISOLATED, ops);
        }
        below
    }

    /// Copias pegadas de un cuadro, como `mosaic`.
    fn mosaic(&mut self, levels: u64) -> NodeId {
        let n = self.r.pick(&[2u32, 2, 3]);
        let turned = self.r.one_in(2);
        let blend = if self.r.one_in(2) { Blend::Normal } else { self.r.pick(&BLENDS) };
        // Una rendija o un solape chicos entre las copias.
        let gap = self.r.pick(&[1.0, 1.0, 1.0, 0.999, 1.001, 1.0 + 1e-9]);
        let mut below = if self.r.one_in(2) {
            let mut b = PathBuilder::new();
            b.rect(page());
            let path = self.s.add_path(b.finish());
            let color = self.r.color();
            let paint = self.s.add_paint(Paint::Rgb(color));
            let to_node = self.s.add_matrix(Matrix::identity());
            let state = self.s.add_state(State::default());
            self.form(None, vec![Op::Fill { path, to_node, rule: FillRule::NonZero, paint, state }])
        } else {
            self.leaf(2, false)
        };
        let side = 1000.0 / f64::from(n);
        for level in 0..levels {
            let state = State { blend: if level == 0 { Blend::Normal } else { blend }, ..State::default() };
            let ops = (0..n * n)
                .map(|k| {
                    let (i, j) = (k % n, k / n);
                    let turn = if turned { 90.0 * f64::from((i + 2 * j) % 4) } else { 0.0 };
                    let m = placed((f64::from(i) + 0.5) * side, (f64::from(j) + 0.5) * side, gap / f64::from(n), turn);
                    self.child(below, m, state.clone())
                })
                .collect();
            below = self.form(ISOLATED, ops);
        }
        below
    }

    /// Un punto de la página dentro de una hoja de `node`, bajando por copias al azar: de cerca, casi todo lo demás es papel.
    fn inked(&mut self, node: NodeId, to_page: Matrix) -> Point {
        let (mut at, mut m) = (node, to_page);
        for _ in 0..64 {
            let below: Vec<(NodeId, Matrix)> = self.s.nodes[at.index()]
                .ops
                .iter()
                .filter_map(|op| match *op {
                    Op::Child { node, to_node, .. } => Some((node, self.s.matrices[to_node.index()])),
                    _ => None,
                })
                .collect();
            if below.is_empty() {
                break;
            }
            let (child, placed) = self.r.pick(&below);
            m = placed.then(m);
            at = child;
        }
        let p = Point::new(self.r.between(250.0, 750.0), self.r.between(250.0, 750.0));
        m.apply(p)
    }

    /// Lo que la raíz pinta además de la cadena.
    fn extra(&mut self) -> Op {
        let alpha = self.r.alpha();
        let blend = if self.r.one_in(6) { self.r.pick(&BLENDS) } else { Blend::Normal };
        let clip = if self.r.one_in(6) { Some(self.clip()) } else { None };
        let soft_mask = if self.r.one_in(8) {
            let mask = self.mask();
            self.soft_mask(mask)
        } else {
            None
        };
        let state = State { clip, blend, fill_alpha: alpha, stroke_alpha: alpha, soft_mask };
        if self.r.one_in(2) {
            return self.drawing(state);
        }
        let op = self.drawing(state);
        let node = self.form(None, vec![op]);
        let matrix = placed(self.r.between(100.0, 900.0), self.r.between(100.0, 900.0), self.r.between(0.1, 0.6), 30.0);
        self.child(node, matrix, State::default())
    }

    /// Rompe una condición, o la deja al borde.
    fn spoil(&mut self) {
        let count = self.s.nodes.len() as u64;
        let at = self.r.below(count) as usize;
        let ops = self.s.nodes[at].ops.len() as u64;
        match self.r.below(12) {
            0 => {
                if let Some(g) = &mut self.s.nodes[at].group {
                    g.isolated = !g.isolated;
                }
            }
            1 => {
                if let Some(g) = &mut self.s.nodes[at].group {
                    g.knockout = true;
                }
            }
            2 => self.s.nodes[at].bbox = None,
            3 => self.s.nodes[at].bbox = Some(Rect::new(120.0, 90.0, 900.0, 880.0)),
            4 => {
                let op = self.drawing(State::default());
                let place = self.r.below(ops + 1) as usize;
                self.s.nodes[at].ops.insert(place, op);
            }
            5 => self.s.nodes[at].ops.clear(),
            6 | 7 => {
                // Otro estado en una sola operación.
                let blend = self.r.pick(&BLENDS);
                let alpha = self.r.alpha();
                let new = self.s.add_state(State { blend, fill_alpha: alpha, stroke_alpha: alpha, ..State::default() });
                if ops > 0 {
                    let which = self.r.below(ops) as usize;
                    match &mut self.s.nodes[at].ops[which] {
                        Op::Fill { state, .. }
                        | Op::Stroke { state, .. }
                        | Op::Shade { state, .. }
                        | Op::Glyphs { state, .. }
                        | Op::Child { state, .. } => *state = new,
                        Op::Image { .. } => {}
                    }
                }
            }
            8 | 9 => {
                // Una colocación movida, plana o nula.
                let m = match self.r.below(4) {
                    0 => Matrix::scale(0.0, 0.0),
                    1 => Matrix::new(0.5, 0.0, 0.3, 1e-9, 100.0, 100.0),
                    2 => Matrix::new(0.4, 0.05, 0.2, -0.5, 300.0, 600.0),
                    _ => placed(510.0, 505.0, 0.5, 3.0),
                };
                let new = self.s.add_matrix(m);
                if ops > 0 {
                    let which = self.r.below(ops) as usize;
                    if let Op::Child { to_node, .. } = &mut self.s.nodes[at].ops[which] {
                        *to_node = new;
                    }
                }
            }
            10 => {
                let state = self.s.add_state(State::default());
                let to_node = self.s.add_matrix(Matrix::new(400.0, 0.0, 0.0, 400.0, 200.0, 200.0));
                let rgb: Arc<[u8]> = vec![10u8, 200, 60, 250, 30, 90].into();
                let image = self.s.add_image(ImageSource { width: 2, height: 1, interpolate: false, data: ImageData::Rgb(rgb) });
                self.s.nodes[at].ops.push(Op::Image { image, to_node, state });
            }
            _ => {
                if self.s.nodes[at].group.is_none() {
                    self.s.nodes[at].group = ISOLATED;
                }
            }
        }
    }
}

pub fn case(seed: u64) -> Case {
    let mut r = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
    for _ in 0..8 {
        r.next();
    }
    let mut g = Gen { r, s: Scene::new(), clean: false, crowded: false };
    let kind = seed % 8;
    // 5 y 6: tan de cerca que las texturas no caben, y en 5 con la cadena siempre válida. 7: varias cadenas en la raíz.
    g.clean = kind == 5;
    g.crowded = g.clean && g.r.one_in(2);
    let below = match kind {
        0 => {
            let levels = 1 + g.r.below(6);
            g.mixed(levels)
        }
        1 => {
            let levels = 2 + g.r.below(4);
            g.mosaic(levels)
        }
        5..=7 => {
            // Tan honda como haga falta para la pirámide: si se va por el camino general, su coste es exponencial.
            let levels = if g.crowded { 5 + g.r.below(5) } else if g.clean { 8 + g.r.below(2) } else { 5 + g.r.below(6) };
            g.chain(levels)
        }
        _ => {
            let levels = if g.r.one_in(4) { 1 + g.r.below(4) } else { 5 + g.r.below(6) };
            g.chain(levels)
        }
    };
    let top = match g.r.below(4) {
        0 => Matrix::scale(0.9, 0.9),
        1 => placed(520.0, 480.0, 1.1, 33.0),
        _ => Matrix::identity(),
    };
    let chain = g.child(below, top, State::default());
    let mut ops = vec![chain];
    if kind == 7 || g.r.one_in(2) {
        for _ in 0..1 + g.r.below(3) {
            let op = g.extra();
            let place = g.r.below(ops.len() as u64 + 1) as usize;
            ops.insert(place, op);
        }
        // La misma cadena, u otra, en otro sitio.
        if kind == 7 || g.r.one_in(3) {
            let node = if g.r.one_in(2) {
                below
            } else {
                let levels = 5 + g.r.below(4);
                g.chain(levels)
            };
            let state = if g.r.one_in(4) { State { fill_alpha: 0.5, ..State::default() } } else { State::default() };
            let op = g.child(node, placed(650.0, 640.0, 0.5, 40.0), state);
            ops.push(op);
        }
    }
    let root = g.s.root.index();
    g.s.nodes[root].ops.extend(ops);
    if g.r.one_in(if kind < 5 { 3 } else { 8 }) {
        g.spoil();
    }
    let width = 24 + g.r.below(if g.crowded { 24 } else { 90 }) as u32;
    let height = if g.r.one_in(3) { 1 + g.r.below(110) as u32 } else { width };
    let k = f64::from(width) / 1000.0;
    let page_to_pixel = match if kind == 5 || kind == 6 { 2 } else { g.r.below(10) } {
        0 => Matrix::new(k, 0.0, 0.0, k, 0.0, 0.0),
        1 => Matrix::new(0.8 * k, 0.6 * k, -0.6 * k, 0.8 * k, f64::from(width) * 0.3, -3.0),
        // De cerca: las texturas no caben y se estima por puntos.
        2..=4 => {
            let zoom = if g.crowded {
                g.r.between(5.5, 14.0)
            } else {
                k * if kind == 5 || kind == 6 { g.r.pick(&[60.0, 120.0, 400.0]) } else { g.r.pick(&[4.0, 30.0, 60.0, 120.0, 400.0]) }
            };
            let Point { x, y } = if kind == 5 || !g.r.one_in(4) {
                g.inked(below, top)
            } else {
                Point::new(g.r.between(300.0, 700.0), g.r.between(300.0, 700.0))
            };
            Matrix::new(zoom, 0.0, 0.0, -zoom, f64::from(width) * 0.5 - x * zoom, f64::from(height) * 0.5 + y * zoom)
        }
        _ => Matrix::new(k, 0.0, 0.0, -k, 0.0, f64::from(width)),
    };
    Case { scene: g.s, view: View { width, height, page_to_pixel }, samples: 1, seed: 0 }
}
