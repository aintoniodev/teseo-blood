//! Escenas generadas y páginas de un PDF. Es el generador de `referencia exactr` con las escenas propias del camino rápido
//! añadidas: rejillas de rectángulos, marcas y letras diminutas, mosaicos chicos y lienzos de muchas bandas.

use std::collections::BTreeSet;
use std::sync::Arc;
use crate::function::Function;
use crate::geom::{Matrix, Point, Rect};
use crate::scene::*;
use crate::shading::{MeshVertex, MeshVertices, Shading, ShadingKind};
use crate::soft_mask::{MaskParams, TRANSFER_SAMPLES};
use crate::view::View;

pub struct Case {
    pub scene: Scene,
    pub view: View,
    pub samples: u32,
    pub seed: u32,
}

pub fn page_case(path: &str, page: u32, side: u32, samples: u32, seed: u32) -> Result<Case, String> {
    let doc = crate::document::Document::open(std::path::Path::new(path)).map_err(|e| e.to_string())?;
    let tree = crate::pages::PageTree::open(&doc).map_err(|e| e.to_string())?;
    let info = tree.page(&doc, page).map_err(|e| e.to_string())?;
    let view = View::new(&info, side);
    let scene = crate::content::build_scene_for(&doc, &info, &view).map_err(|e| e.to_string())?;
    Ok(Case { scene, view, samples, seed })
}

/// Lo que se alcanza al dibujar desde la raíz.
pub fn features(scene: &Scene) -> BTreeSet<String> {
    let mut seen = BTreeSet::new();
    let mut visited = vec![false; scene.nodes.len()];
    let mut todo = vec![scene.root.index()];
    let paint = |id: PaintId, seen: &mut BTreeSet<String>, todo: &mut Vec<usize>| match scene.paints.get(id.index()) {
        Some(Paint::Tiling(t)) => {
            seen.insert("tiling".into());
            if let Some(t) = scene.tilings.get(t.index()) {
                todo.push(t.cell.index());
            }
        }
        _ => {}
    };
    while let Some(index) = todo.pop() {
        if index >= scene.nodes.len() || std::mem::replace(&mut visited[index], true) {
            continue;
        }
        let node = &scene.nodes[index];
        if let Some(g) = node.group {
            seen.insert(if g.isolated { "group-isolated" } else { "group-non-isolated" }.into());
            if g.knockout {
                seen.insert("knockout".into());
            }
        }
        for op in &node.ops {
            let (kind, state) = match *op {
                Op::Fill { rule, paint: p, state, .. } => {
                    if matches!(rule, FillRule::EvenOdd) {
                        seen.insert("even-odd".into());
                    }
                    paint(p, &mut seen, &mut todo);
                    ("fill", state)
                }
                Op::Stroke { paint: p, state, style, .. } => {
                    paint(p, &mut seen, &mut todo);
                    if let Some(s) = scene.strokes.get(style.index()) {
                        if !s.dash.is_empty() {
                            seen.insert("dash".into());
                        }
                        if s.width == 0.0 {
                            seen.insert("hairline".into());
                        }
                        seen.insert(format!("cap-{:?}", s.cap));
                        seen.insert(format!("join-{:?}", s.join));
                    }
                    ("stroke", state)
                }
                Op::Shade { shading, state, .. } => {
                    if let Some(s) = scene.shadings.get(shading.index()) {
                        seen.insert(shading_kind(s).into());
                    }
                    ("shade", state)
                }
                Op::Image { image, state, .. } => {
                    if let Some(i) = scene.images.get(image.index()) {
                        match &i.data {
                            ImageData::Masked { .. } => {
                                seen.insert("image-masked".into());
                            }
                            ImageData::Flate { .. } => {
                                seen.insert("image-flate".into());
                            }
                            _ => {
                                seen.insert("image-rgb".into());
                            }
                        }
                    }
                    ("image", state)
                }
                Op::Glyphs { run, state } => {
                    if let Some(r) = scene.runs.get(run.index()) {
                        paint(r.paint, &mut seen, &mut todo);
                    }
                    ("glyphs", state)
                }
                Op::Child { node, state, .. } => {
                    todo.push(node.index());
                    ("child", state)
                }
            };
            seen.insert(kind.into());
            if let Some(state) = scene.states.get(state.index()) {
                seen.insert(format!("blend-{:?}", state.blend));
                if state.fill_alpha < 1.0 || state.stroke_alpha < 1.0 {
                    seen.insert("alpha".into());
                }
                let mut clip = state.clip;
                let mut depth = 0;
                while let Some(c) = clip.and_then(|c| scene.clips.get(c.index())) {
                    seen.insert("clip".into());
                    clip = c.parent;
                    depth += 1;
                    if depth == 2 {
                        seen.insert("clip-chain".into());
                        break;
                    }
                }
                if let Some(m) = &state.soft_mask {
                    todo.push(m.node.index());
                    match &m.params {
                        None => {
                            seen.insert("mask-plain".into());
                        }
                        Some(p) => {
                            let text = format!("{p:?}");
                            if text.contains("alpha: true") {
                                seen.insert("mask-alpha".into());
                            }
                            if !text.contains("backdrop: [0, 0, 0]") {
                                seen.insert("mask-backdrop".into());
                            }
                            if text.contains("transfer: Some") {
                                seen.insert("mask-transfer".into());
                            }
                            seen.insert("mask-params".into());
                        }
                    }
                }
            }
        }
    }
    seen
}

fn shading_kind(s: &Shading) -> &'static str {
    match s.kind {
        ShadingKind::FunctionBased { .. } => "shading-function",
        ShadingKind::Axial { .. } => "shading-axial",
        ShadingKind::Radial { .. } => "shading-radial",
        ShadingKind::LatticeMesh { .. } => "shading-mesh",
    }
}

/// El estado del azar y si las coordenadas pueden ser enormes.
struct Rng(u64, bool);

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
    /// Un color o un alfa: casi siempre en `[0, 1]`, a veces fuera o en un extremo.
    fn level(&mut self) -> f32 {
        match self.below(12) {
            0 => 0.0,
            1 | 2 => 1.0,
            3 => -0.5,
            4 => 1.75,
            5 if self.chance(4) => f32::NAN,
            _ => self.unit() as f32,
        }
    }
    /// Sin NaN: Rust aborta al mezclarlo (`clamp(0.0, NaN)`), y de un PDF no puede salir.
    fn alpha(&mut self) -> f32 {
        let level = if self.chance(2) { 1.0 } else { self.level() };
        if level.is_nan() { 0.5 } else { level }
    }
    /// Una coordenada del lienzo de `size` puntos; a veces entera, a veces lejos.
    fn coord(&mut self, size: f64) -> f64 {
        match self.below(40) {
            0 => -size,
            1 => 2.0 * size,
            2 if self.chance(3) && self.1 => 1e12,
            3..=12 => (self.below(size as u64 + 1)) as f64,
            13..=18 => (self.below(size as u64 + 1)) as f64 + 0.5,
            _ => self.between(-0.15 * size, 1.15 * size),
        }
    }
    fn point(&mut self, size: f64) -> Point {
        let x = self.coord(size);
        Point::new(x, self.coord(size))
    }
    fn rect(&mut self, size: f64) -> Rect {
        let a = self.point(size);
        let b = self.point(size);
        Rect::from_points(a, b)
    }
    fn matrix(&mut self, size: f64) -> Matrix {
        match self.below(16) {
            0 => Matrix::new(0.0, 0.0, 0.0, 0.0, self.coord(size), self.coord(size)),
            1 => Matrix::new(1.0, 2.0, 2.0, 4.0, 0.0, 0.0),
            2..=8 => Matrix::new(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
            9 => Matrix::new(1.0, 0.0, 0.0, 1.0, self.between(-4.0, 4.0), self.between(-4.0, 4.0)),
            10 => Matrix::new(-1.0, 0.0, 0.0, 1.0, size, 0.0),
            _ => {
                let angle = self.between(0.0, 6.3);
                let (s, c) = angle.sin_cos();
                // Escalas moderadas: encadenadas, un mosaico acabaría con millones de celdas.
                let sx = self.between(0.7, 1.4);
                let sy = if self.chance(2) { sx } else { self.between(0.7, 1.4) };
                Matrix::new(c * sx, s * sx, -s * sy, c * sy, self.between(0.0, size / 2.0), self.between(0.0, size / 2.0))
            }
        }
    }
    /// Del cuadrado unidad a un paralelogramo dentro del lienzo, para imágenes.
    fn placement(&mut self, size: f64) -> Matrix {
        let w = self.between(0.2 * size, size);
        let h = self.between(0.2 * size, size);
        match self.below(8) {
            0 => Matrix::new(0.0, 0.0, 0.0, h, 0.0, 0.0),
            1 => Matrix::new(w * 0.8, w * 0.5, -h * 0.5, h * 0.8, size / 2.0, 0.0),
            2 => Matrix::new(w, 0.0, 0.0, -h, self.coord(size), self.coord(size)),
            _ => Matrix::new(w, 0.0, 0.0, h, self.between(-4.0, size / 2.0), self.between(-4.0, size / 2.0)),
        }
    }
}

struct Gen {
    r: Rng,
    scene: Scene,
    size: f64,
    /// Los errores raros solo se siembran en algunas escenas, para que el resto llegue a dibujarse.
    broken: bool,
}

impl Gen {
    fn bad(&mut self) -> bool {
        self.broken && self.r.chance(40)
    }

    fn path(&mut self) -> PathId {
        let size = self.size;
        let mut b = PathBuilder::new();
        match self.r.below(12) {
            0 => {}
            1 => b.move_to(self.r.point(size)),
            2 => {
                b.move_to(self.r.point(size));
                b.close();
            }
            3..=5 => {
                for _ in 0..=self.r.below(2) {
                    let rect = self.r.rect(size);
                    b.rect(rect);
                }
            }
            6 => {
                let p = self.r.point(size);
                b.move_to(p);
                b.line_to(p);
                b.cubic_to(p, p, p);
            }
            _ => {
                for _ in 0..=self.r.below(2) {
                    b.move_to(self.r.point(size));
                    for _ in 0..=self.r.below(5) {
                        if self.r.chance(2) {
                            b.line_to(self.r.point(size));
                        } else {
                            let a = self.r.point(size);
                            let c = self.r.point(size);
                            b.cubic_to(a, c, self.r.point(size));
                        }
                    }
                    if self.r.chance(2) {
                        b.close();
                    }
                }
            }
        }
        self.scene.add_path(b.finish())
    }

    fn rule(&mut self) -> FillRule {
        if self.r.chance(3) { FillRule::EvenOdd } else { FillRule::NonZero }
    }

    fn matrix_id(&mut self) -> MatrixId {
        let m = self.r.matrix(self.size);
        self.scene.add_matrix(m)
    }

    fn placement_id(&mut self) -> MatrixId {
        let m = self.r.placement(self.size);
        self.scene.add_matrix(m)
    }

    fn color(&mut self) -> [f32; 3] {
        [self.r.level(), self.r.level(), self.r.level()]
    }

    fn function(&mut self, inputs: usize, outputs: usize) -> Arc<Function> {
        let f = if inputs == 1 && self.r.chance(2) {
            let c0: Vec<f64> = (0..outputs).map(|_| self.r.between(-0.2, 1.2)).collect();
            let c1: Vec<f64> = (0..outputs).map(|_| self.r.between(-0.2, 1.2)).collect();
            let n = [0.5, 1.0, 2.0][self.r.below(3) as usize];
            Function::from_type2([0.0, 1.0], &c0, &c1, n, None).unwrap()
        } else {
            // Las entradas quedan en la pila; se reducen a una y se abre en `outputs`.
            let mut program = String::from("{");
            for _ in 1..inputs {
                program.push_str(" add");
            }
            let ops = [
                " dup mul", " 0.5 add", " 360 mul sin", " neg 1 add", " dup 0.5 gt { pop 0.2 } if", " abs sqrt",
                " 3 mul truncate 3 div",
            ];
            for _ in 0..self.r.below(3) {
                program.push_str(ops[self.r.below(ops.len() as u64) as usize]);
            }
            if outputs == 3 {
                program.push_str(" dup dup 0.5 mul exch 1 exch sub 3 1 roll");
            }
            // Un programa que falla al ejecutarse.
            if self.bad() {
                program.push_str(" pop pop pop pop");
            }
            program.push_str(" }");
            let domain = vec![[0.0, 1.0]; inputs];
            let range = vec![[0.0, 1.0]; outputs];
            // Si no pasa la comprobación al construirse, se queda en una rampa.
            Function::from_type4(program.as_bytes(), &domain, &range)
                .unwrap_or_else(|_| Function::from_type2([0.0, 1.0], &vec![0.0; outputs], &vec![1.0; outputs], 1.0, None).unwrap())
        };
        Arc::new(f)
    }

    fn shading(&mut self) -> ShadingId {
        let size = self.size;
        let outputs = if self.bad() { 2 } else if self.r.chance(4) { 1 } else { 3 };
        let extend = [self.r.chance(2), self.r.chance(2)];
        let domain = if self.r.chance(4) { [0.2, 0.7] } else { [0.0, 1.0] };
        let kind = match self.r.below(4) {
            0 => ShadingKind::FunctionBased {
                domain: [0.0, 1.0, 0.0, 1.0],
                matrix: self.r.placement(size),
                function: self.function(2, outputs),
            },
            1 => {
                let p = self.r.point(size);
                let q = if self.r.chance(12) { p } else { self.r.point(size) };
                ShadingKind::Axial { coords: [p.x, p.y, q.x, q.y], domain, function: self.function(1, outputs), extend }
            }
            2 => {
                let p = self.r.point(size);
                let q = if self.r.chance(4) { p } else { self.r.point(size) };
                let r0 = if self.r.chance(3) { 0.0 } else { self.r.between(0.0, size / 3.0) };
                let r1 = if self.r.chance(12) { r0 } else { self.r.between(0.0, size) };
                ShadingKind::Radial {
                    coords: [p.x, p.y, r0, q.x, q.y, r1],
                    domain,
                    function: self.function(1, outputs),
                    extend,
                }
            }
            _ => {
                let columns = 2 + self.r.below(3) as u32;
                let rows = 2 + self.r.below(3) as u32;
                let mut count = columns * rows;
                if self.bad() {
                    count -= 1;
                }
                let vertices: Vec<MeshVertex> = (0..count)
                    .map(|_| MeshVertex {
                        x: self.r.coord(size) as f32,
                        y: self.r.coord(size) as f32,
                        color: [self.r.next() as u8, self.r.next() as u8, self.r.next() as u8],
                    })
                    .collect();
                ShadingKind::LatticeMesh { columns, rows, vertices: MeshVertices::Decoded(vertices) }
            }
        };
        let background = if self.r.chance(3) { Some(self.color()) } else { None };
        let bbox = if self.r.chance(3) { Some(self.r.rect(size)) } else { None };
        self.scene.add_shading(Shading { kind, background, bbox })
    }

    fn image(&mut self) -> ImageId {
        let width = if self.r.chance(20) { 0 } else { 1 + self.r.below(9) as u32 };
        let height = if self.r.chance(20) { 0 } else { 1 + self.r.below(9) as u32 };
        let mut n = (width * height * 3) as usize;
        if n > 0 && self.bad() {
            n -= 1;
        }
        let rgb: Arc<[u8]> = (0..n).map(|_| self.r.next() as u8).collect::<Vec<u8>>().into();
        let data = if self.r.chance(3) {
            let aw = 1 + self.r.below(12) as u32;
            let ah = 1 + self.r.below(12) as u32;
            let alpha: Vec<u8> = (0..aw * ah)
                .map(|_| match self.r.below(5) {
                    0 => 0,
                    1 => 255,
                    _ => self.r.next() as u8,
                })
                .collect();
            ImageData::Masked {
                rgb,
                alpha: ImageAlpha {
                    width: aw,
                    height: ah,
                    interpolate: self.r.chance(3),
                    replaces_soft_mask: self.r.chance(2),
                    data: alpha.into(),
                    levels: Default::default(),
                },
            }
        } else {
            ImageData::Rgb(rgb)
        };
        let interpolate = self.r.chance(3);
        self.scene.add_image(ImageSource { width, height, interpolate, data })
    }

    fn stroke(&mut self) -> StrokeId {
        let width = match self.r.below(8) {
            0 => 0.0,
            1 => 0.05,
            2 => self.r.between(4.0, self.size / 2.0),
            _ => self.r.between(0.3, 4.0),
        };
        let dash: Vec<f64> = if self.r.chance(3) {
            let mut dash: Vec<f64> =
                (0..=self.r.below(3)).map(|_| if self.r.chance(5) { 0.0 } else { self.r.between(0.5, 8.0) }).collect();
            if dash.iter().all(|&d| d == 0.0) && !self.bad() {
                dash.push(3.0);
            }
            dash
        } else {
            Vec::new()
        };
        let style = StrokeStyle {
            width,
            cap: [LineCap::Butt, LineCap::Round, LineCap::Square][self.r.below(3) as usize],
            join: [LineJoin::Miter, LineJoin::Round, LineJoin::Bevel][self.r.below(3) as usize],
            miter_limit: self.r.between(1.0, 10.0),
            dash,
            dash_phase: if self.r.chance(2) { 0.0 } else { self.r.between(-10.0, 30.0) },
        };
        self.scene.add_stroke(style)
    }

    fn clip(&mut self, depth: u64) -> ClipId {
        let parent = if depth > 0 && self.r.chance(2) { Some(self.clip(depth - 1)) } else { None };
        let path = if self.r.chance(2) {
            let mut b = PathBuilder::new();
            let rect = self.r.rect(self.size);
            b.rect(rect);
            self.scene.add_path(b.finish())
        } else {
            self.path()
        };
        let to_node = self.r.matrix(self.size);
        let rule = self.rule();
        self.scene.add_clip(Clip { parent, path, to_node, rule })
    }

    /// Un estado; `below` son los nodos que ya existen, a los que puede apuntar una máscara.
    fn state(&mut self, below: &[NodeId], in_cell: bool) -> StateId {
        let clip = if self.r.chance(4) { Some(self.clip(2)) } else { None };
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
        let blend = if self.r.chance(3) && (!in_cell || self.bad()) {
            BLENDS[self.r.below(16) as usize]
        } else {
            Blend::Normal
        };
        let soft_mask = if !below.is_empty() && self.r.chance(8) && (!in_cell || self.r.chance(4)) {
            let node = below[self.r.below(below.len() as u64) as usize];
            let to_node = self.r.matrix(self.size);
            let params = if self.r.chance(2) {
                let alpha = self.r.chance(2);
                let backdrop = if self.r.chance(2) { [0.0; 3] } else { self.color() };
                let transfer: Option<Arc<[u32]>> = if self.r.chance(3) {
                    let power = self.r.between(0.3, 3.0) as f32;
                    let invert = self.r.chance(2);
                    let table: Vec<u32> = (0..TRANSFER_SAMPLES)
                        .map(|i| {
                            let x = (i as f32 / (TRANSFER_SAMPLES - 1) as f32).powf(power);
                            if invert { (1.0 - x).to_bits() } else { x.to_bits() }
                        })
                        .collect();
                    Some(table.into())
                } else {
                    None
                };
                MaskParams::new(alpha, backdrop, transfer)
            } else {
                None
            };
            Some(SoftMask { node, to_node, params })
        } else {
            None
        };
        let fill_alpha = self.r.alpha();
        let stroke_alpha = self.r.alpha();
        self.scene.add_state(State { clip, blend, fill_alpha, stroke_alpha, soft_mask })
    }

    /// `cells` son las celdas de mosaico posibles.
    fn paint(&mut self, cells: &[NodeId]) -> PaintId {
        let paint = if !cells.is_empty() && self.r.chance(5) {
            let cell = cells[self.r.below(cells.len() as u64) as usize];
            let size = self.size;
            let w = self.r.between(size / 4.0, size / 2.0);
            let h = self.r.between(size / 4.0, size / 2.0);
            let x = self.r.between(-size / 4.0, size / 2.0);
            let y = self.r.between(-size / 4.0, size / 2.0);
            let bbox = Rect::new(x, y, x + w, y + h);
            let step = |g: &mut Gen, side: f64| {
                if g.bad() {
                    0.0
                } else {
                    let k = g.r.between(0.6, 1.8);
                    if g.r.chance(5) { -side * k } else { side * k }
                }
            };
            let x_step = step(self, w);
            let y_step = step(self, h);
            let to_node = self.r.matrix(size);
            let t = self.scene.add_tiling(Tiling { cell, to_node, bbox, x_step, y_step });
            Paint::Tiling(t)
        } else {
            Paint::Rgb(self.color())
        };
        self.scene.add_paint(paint)
    }

    fn glyphs(&mut self, cells: &[NodeId]) -> RunId {
        let first = self.scene.glyphs.len() as u32;
        for i in 0..self.r.below(5) {
            let glyph = if self.bad() { GlyphId(100_000) } else { crate::font::glyph_for_code(32 + self.r.below(95) as u8) };
            self.scene.glyphs.push(RunGlyph { glyph, x: i as f32 * 600.0 });
        }
        let end = self.scene.glyphs.len() as u32;
        // Del cuadrado em de 1000 unidades al lienzo.
        let k = self.r.between(self.size / 4000.0, self.size / 800.0);
        let shear = if self.r.chance(3) { self.r.between(-0.5, 0.5) * k } else { 0.0 };
        let x = self.r.between(0.0, self.size / 2.0);
        let y = self.r.between(0.0, self.size / 2.0);
        let to_node = Matrix::new(k, shear, 0.0, if self.r.chance(3) { -k } else { k }, x, y);
        let paint = self.paint(cells);
        self.scene.add_run(GlyphRun { to_node, paint, glyphs: first..end })
    }

    fn op(&mut self, below: &[NodeId], cells: &[NodeId], in_cell: bool, children: &mut u32) -> Op {
        let state = self.state(below, in_cell);
        match self.r.below(8) {
            0 | 1 => {
                let (path, to_node, rule) = (self.path(), self.matrix_id(), self.rule());
                Op::Fill { path, to_node, rule, paint: self.paint(cells), state }
            }
            2 => {
                // Sin coordenadas enormes: el discontinuo recorre el trazo entero, raya a raya.
                self.r.1 = false;
                let path = self.path();
                self.r.1 = true;
                let (to_node, style) = (self.matrix_id(), self.stroke());
                Op::Stroke { path, to_node, style, paint: self.paint(cells), state }
            }
            3 => {
                let (shading, to_node) = (self.shading(), self.matrix_id());
                Op::Shade { shading, to_node, state }
            }
            4 => {
                let (image, to_node) = (self.image(), self.placement_id());
                Op::Image { image, to_node, state }
            }
            5 => Op::Glyphs { run: self.glyphs(cells), state },
            _ => {
                if !below.is_empty() && *children < 2 {
                    *children += 1;
                    let node = below[self.r.below(below.len() as u64) as usize];
                    // Un hijo sin grupo solo admite un estado sin mezcla, alfa ni máscara.
                    let state = if self.scene.nodes[node.index()].group.is_none() && !self.bad() {
                        let clip = self.scene.states[state.index()].clip;
                        self.scene.add_state(State { clip, ..State::default() })
                    } else {
                        state
                    };
                    Op::Child { node, to_node: self.matrix_id(), state }
                } else {
                    let (path, to_node, rule) = (self.path(), self.matrix_id(), self.rule());
                    Op::Fill { path, to_node, rule, paint: self.paint(cells), state }
                }
            }
        }
    }

    fn node(&mut self, below: &[NodeId], cells: &[NodeId], in_cell: bool) -> NodeId {
        let many = self.r.chance(10);
        let count = if in_cell { self.r.below(4) } else if many { 16 + self.r.below(12) } else { self.r.below(6) };
        let mut children = 0;
        let ops = (0..count).map(|_| self.op(below, cells, in_cell, &mut children)).collect();
        let group = if self.r.chance(2) && (!in_cell || self.bad()) {
            Some(Group { isolated: self.r.chance(2), knockout: self.r.chance(3) })
        } else {
            None
        };
        let bbox = if self.r.chance(3) { Some(self.r.rect(self.size)) } else { None };
        self.scene.add_node(Node { bbox, group, ops })
    }
}

pub fn generated(seed: u64) -> Case {
    let mut r = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1, true);
    for _ in 0..8 {
        r.next();
    }
    let size = [8.0, 16.0, 32.0, 48.0][r.below(4) as usize];
    let broken = r.chance(4);
    let mut scene = Scene::new();
    scene.nodes.clear();
    scene.matrices.clear();
    // La tabla empieza por la identidad; si no, la escena no vale.
    scene.matrices.push(if broken && r.chance(20) { r.matrix(size) } else { Matrix::new(1.0, 0.0, 0.0, 1.0, 0.0, 0.0) });
    let mut g = Gen { r, scene, size, broken };
    let mut cells = Vec::new();
    let mut nodes = Vec::new();
    for _ in 0..g.r.below(3) {
        let cell = g.node(&[], &[], true);
        cells.push(cell);
    }
    let depth = 1 + g.r.below(4);
    for _ in 0..depth {
        // Un nodo solo apunta a los anteriores: no hay ciclos.
        let id = g.node(&nodes, &cells, false);
        nodes.push(id);
    }
    let root = *nodes.last().unwrap();
    g.scene.root = root;
    if g.broken && g.r.chance(12) {
        g.scene.root = NodeId(1000);
    }
    let width = size as u32 + g.r.below(5) as u32;
    let height = size as u32 - g.r.below(5) as u32;
    let mut page_to_pixel = match g.r.below(6) {
        0 => Matrix::new(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        1 => Matrix::new(0.7, 0.3, -0.3, 0.7, size / 4.0, 0.0),
        _ => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, f64::from(height)),
    };
    if g.broken && g.r.chance(12) {
        page_to_pixel = Matrix::new(0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
    }
    let (mut width, mut height) = (width, height);
    if g.broken && g.r.chance(12) {
        width = 0;
    }
    if g.broken && g.r.chance(20) {
        height = 0;
    }
    let mut samples = 1 + g.r.below(4) as u32;
    if g.broken && g.r.chance(10) {
        samples = [0, 17, 65][g.r.below(3) as usize];
    }
    let seed = g.r.next() as u32;
    Case { scene: g.scene, view: View { width, height, page_to_pixel }, samples, seed }
}

/// Escenas del camino rápido, de unos cientos de píxeles: muchas marcas menores que el píxel, rejillas de rectángulos,
/// renglones diminutos, mosaicos y figuras de varias bandas.
pub fn wide(seed: u64) -> Case {
    let mut r = Rng(seed.wrapping_mul(0xD1B5_4A32_D192_ED03) | 1, true);
    for _ in 0..8 {
        r.next();
    }
    let size = [70.0, 150.0, 330.0][r.below(3) as usize];
    let mut scene = Scene::new();
    scene.nodes.clear();
    let mut g = Gen { r, scene, size, broken: false };
    let cell = g.node(&[], &[], true);
    let below = g.node(&[], &[], false);
    let mut ops = Vec::new();
    let plain = g.scene.add_state(State::default());
    for _ in 0..1 + g.r.below(5) {
        let state = if g.r.chance(2) { plain } else { g.state(&[below], false) };
        let color = g.color();
        let paint = g.scene.add_paint(Paint::Rgb(color));
        let one = g.scene.add_matrix(Matrix::new(1.0, 0.0, 0.0, 1.0, 0.0, 0.0));
        match g.r.below(9) {
            // Rejilla de rectángulos con trazo.
            0 | 1 => {
                let step = g.r.between(1.5, size / 6.0);
                let side = step * g.r.between(0.2, 0.8);
                let count = 1 + g.r.below(12);
                let mut b = PathBuilder::new();
                for row in 0..count {
                    for col in 0..count {
                        let (x, y) = (3.0 + col as f64 * step, 4.0 + row as f64 * step);
                        b.rect(Rect::new(x, y, x + side, y + side));
                    }
                }
                let path = g.scene.add_path(b.finish());
                let style = g.scene.add_stroke(StrokeStyle {
                    width: g.r.between(0.05, step * 0.9),
                    cap: LineCap::Butt,
                    join: [LineJoin::Miter, LineJoin::Round, LineJoin::Bevel][g.r.below(3) as usize],
                    miter_limit: g.r.between(1.0, 5.0),
                    dash: Vec::new(),
                    dash_phase: 0.0,
                });
                ops.push(Op::Stroke { path, to_node: one, style, paint, state });
            }
            // Muchas marcas, de menos de un píxel a unos cuantos.
            2..=4 => {
                let big = g.r.chance(2);
                let hues = g.r.chance(2);
                for _ in 0..30 + g.r.below(200) {
                    let x = g.r.between(-2.0, size + 2.0);
                    let y = g.r.between(-2.0, size + 2.0);
                    let w = g.r.between(0.02, if big { 9.0 } else { 1.3 });
                    let h = g.r.between(0.02, if big { 9.0 } else { 1.3 });
                    let mut b = PathBuilder::new();
                    match g.r.below(4) {
                        0 => {
                            b.move_to(Point::new(x, y));
                            b.line_to(Point::new(x + w, y));
                            b.line_to(Point::new(x, y + h));
                            b.close();
                        }
                        1 => {
                            b.move_to(Point::new(x, y));
                            b.cubic_to(Point::new(x + w, y), Point::new(x + w, y + h), Point::new(x, y + h));
                            b.close();
                        }
                        _ => b.rect(Rect::new(x, y, x + w, y + h)),
                    }
                    let path = g.scene.add_path(b.finish());
                    let paint = if hues {
                        let color = g.color();
                        g.scene.add_paint(Paint::Rgb(color))
                    } else {
                        paint
                    };
                    let rule = g.rule();
                    ops.push(Op::Fill { path, to_node: one, rule, paint, state });
                }
            }
            // Renglones de letra, desde fracciones de píxel.
            5 | 6 => {
                for row in 0..1 + g.r.below(20) {
                    let first = g.scene.glyphs.len() as u32;
                    for i in 0..5 + g.r.below(60) {
                        let glyph = crate::font::glyph_for_code(32 + g.r.below(95) as u8);
                        g.scene.glyphs.push(RunGlyph { glyph, x: i as f32 * 556.0 });
                    }
                    let end = g.scene.glyphs.len() as u32;
                    let em = [0.15, 0.6, 1.1, 1.4, 4.0, 11.0, 60.0][g.r.below(7) as usize] / 1000.0;
                    let y = 5.0 + row as f64 * 7.3;
                    let shear = if g.r.chance(5) { em * 0.3 } else { 0.0 };
                    let to_node = Matrix::new(em, shear, 0.0, em, g.r.between(0.0, size / 3.0), y);
                    let run = g.scene.add_run(GlyphRun { to_node, paint, glyphs: first..end });
                    ops.push(Op::Glyphs { run, state });
                }
            }
            // Un mosaico de celdas chicas.
            7 => {
                let w = g.r.between(2.0, 30.0);
                let bbox = Rect::new(0.0, 0.0, w, w);
                let to_node = g.r.matrix(size);
                let t = g.scene.add_tiling(Tiling { cell, to_node, bbox, x_step: w * 1.1, y_step: w });
                let paint = g.scene.add_paint(Paint::Tiling(t));
                let (path, rule) = (g.path(), g.rule());
                ops.push(Op::Fill { path, to_node: one, rule, paint, state });
            }
            _ => {
                let op = g.op(&[below], &[cell], false, &mut 0);
                ops.push(op);
            }
        }
    }
    g.scene.root = g.scene.add_node(Node { bbox: None, group: None, ops });
    let side = size as u32;
    let page_to_pixel = if g.r.chance(2) { Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, size) } else { Matrix::new(1.0, 0.0, 0.0, 1.0, 0.0, 0.0) };
    Case { scene: g.scene, view: View { width: side, height: side + 3, page_to_pixel }, samples: 1, seed: 0 }
}
