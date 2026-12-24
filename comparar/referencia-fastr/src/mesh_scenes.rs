//! Páginas solo de mallas y grupos, para el búfer de visibilidad (`fast/mesh`). `mesh SEMILLA` es una página, reconocida o
//! rechazada; `under SEMILLA`, un tramo de las operaciones de la raíz dibujado sobre lo que ya hubiera, como lo pide `layers`.
//! Cada caso lleva las señas de lo que ejercita, para poder contarlas.

use super::super::mesh::{self, Under};
use super::gen_scene::Case;
use crate::geom::{Matrix, Point, Rect};
use crate::image::Image;
use crate::scene::*;
use crate::shading::{SceneCompactBuilder as CompactBuilder, MeshVertex, MeshVertices, PackedVertices, Shading, ShadingKind, VertexTables};
use crate::soft_mask::MaskParams;
use crate::view::View;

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

struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Rng {
        let mut r = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ 0x6d61_6c6c_6131);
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

    /// Una de cada `n` veces.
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
    size: f64,
    /// Las que pueden sacar la página de este camino.
    declines: bool,
    /// Solo mezcla normal en toda la página.
    normal: bool,
    /// Las señas de lo que lleva el caso.
    seen: Vec<String>,
}

impl Maker {
    fn tag(&mut self, text: &str) {
        if !self.seen.iter().any(|s| s == text) {
            self.seen.push(text.into());
        }
    }

    /// Casi siempre cubre la página; a veces gira, refleja o encoge, y pocas no tiene inversa.
    fn matrix(&mut self) -> Matrix {
        let s = self.size;
        match self.r.below(12) {
            0 => {
                self.tag("matriz-girada");
                let t = self.r.between(0.0, 6.3);
                Matrix::new(t.cos(), t.sin(), -t.sin(), t.cos(), s * 0.4, s * 0.1)
            }
            1 => {
                self.tag("matriz-reflejada");
                Matrix::new(-1.0, 0.0, 0.0, 1.0, s, 0.0)
            }
            2 => Matrix::new(self.r.between(0.2, 1.4), 0.0, 0.0, self.r.between(0.2, 1.4), self.r.between(-5.0, 9.0), 3.3),
            3 => {
                self.tag("matriz-cruzada");
                Matrix::new(0.0, 1.0, 1.0, 0.0, 0.0, 0.0)
            }
            4 if self.r.chance(4) => {
                self.tag("matriz-singular");
                Matrix::new(1.0, 2.0, 2.0, 4.0, 0.0, 0.0)
            }
            _ => Matrix::identity(),
        }
    }

    fn mesh(&mut self) -> ShadingId {
        let s = self.size;
        let (mut cols, mut rows) = (
            self.r.of(&[2, 3, 5, 8, 9, 10, 17, 31, 32, 33, 34, 40, 65, 66, 100, 130]),
            self.r.of(&[2, 3, 4, 7, 9, 33, 63, 64, 65, 66, 70, 130]),
        );
        let mut shape = self.r.below(11);
        // Más de 65536 celdas seguidas, en una página en la que no cuesten.
        let long = s <= 16.0 && self.r.chance(12);
        if long {
            self.tag("malla-larga");
            shape = 0;
            (cols, rows) = if self.r.chance(2) { (66000, 2) } else { (2, 66000) };
        }
        let phase = self.r.between(0.0, 6.3);
        let fold = self.r.between(0.1, 0.8);
        let area = if self.r.chance(3) {
            Rect::new(s * 0.2, s * 0.1, s * 0.7, s * 0.85)
        } else {
            Rect::new(-3.0, -2.0, s + 3.0, s + 5.0)
        };
        let noisy = self.r.chance(4);
        self.tag(match shape {
            0 | 1 => "lisa",
            2 | 3 => "plegada",
            4 => "ruido",
            5 => "un-punto",
            6 => "en-linea",
            7 => "menor-que-el-pixel",
            8 => "en-los-bordes",
            9 => "enorme",
            _ => "no-finita",
        });
        let mut vertices = self.vertices(cols, rows, shape, area, phase, fold, noisy);
        // Rust mira todos los píxeles de la caja de cada celda: con miles de celdas que cruzan la página tarda minutos.
        while !long && cost(&vertices, cols, rows, s) > 60.0 * s * s + 40_000.0 {
            (cols, rows) = ((cols / 2).max(2), (rows / 2).max(2));
            vertices = self.vertices(cols, rows, shape, area, phase, fold, noisy);
        }
        if (cols * rows) as f64 > 3.0 * s * s {
            self.tag("densa");
        }
        if self.declines && self.r.chance(60) {
            self.tag("vertices-de-menos");
            vertices.pop();
        }
        let vertices = self.store(vertices, cols, rows);
        let bbox = if self.r.chance(5) {
            self.tag("caja-de-sombreado");
            Some(Rect::new(s * 0.15, s * 0.2, s * 0.8, s * 0.75))
        } else {
            None
        };
        let background = if self.r.chance(8) { Some([0.9, 0.2, 0.4]) } else { None };
        self.scene.add_shading(Shading { kind: ShadingKind::LatticeMesh { columns: cols as u32, rows: rows as u32, vertices }, background, bbox })
    }

    #[allow(clippy::too_many_arguments)]
    fn vertices(&mut self, cols: usize, rows: usize, shape: usize, area: Rect, phase: f64, fold: f64, noisy: bool) -> Vec<MeshVertex> {
        let s = self.size;
        let mut vertices = Vec::with_capacity(cols * rows);
        for j in 0..rows {
            let v = j as f64 / (rows - 1) as f64;
            for i in 0..cols {
                let u = i as f64 / (cols - 1) as f64;
                let (mut x, mut y) = (area.x0() + u * area.width(), area.y0() + v * area.height());
                match shape {
                    2 | 3 => {
                        x += fold * 0.4 * s * ((v * 6.3 + u * 4.1 + phase).sin() + 0.6 * (u * 11.0 + phase).sin());
                        y += fold * 0.4 * s * ((u * 5.7 - v * 3.9 + phase).cos() + 0.6 * (v * 10.0 + phase).sin());
                    }
                    4 => (x, y) = (self.r.between(-4.0, s + 4.0), self.r.between(-4.0, s + 4.0)),
                    5 => (x, y) = (s / 3.0, s / 2.0),
                    6 => y = x * 0.5 + 3.0,
                    7 => (x, y) = (s / 2.0 + 0.3 * u, s / 2.0 + 0.4 * v),
                    8 => (x, y) = (x.round(), (y * 8.0).round() / 8.0),
                    9 => (x, y) = ((u - 0.5) * 3e6 + phase, (v - 0.5) * 2e6),
                    10 if self.r.chance(23) => x = self.r.of(&[f64::NAN, f64::INFINITY, f64::NEG_INFINITY, 1e39]),
                    10 if self.r.chance(23) => y = self.r.of(&[f64::NAN, f64::INFINITY, f64::NEG_INFINITY, 1e39]),
                    _ => {}
                }
                let q = |t: f64| (t.clamp(0.0, 1.0) * 255.0).round() as u8;
                let color = if noisy {
                    let c = self.r.next();
                    [c as u8, (c >> 8) as u8, (c >> 16) as u8]
                } else {
                    [
                        q(0.5 + 0.5 * (u * 9.0 + v * 5.0 + phase).sin()),
                        q(0.5 + 0.5 * (u * 4.0 - v * 8.0 + phase).cos()),
                        q(0.5 + 0.5 * (u * 7.0 * v + phase).sin()),
                    ]
                };
                vertices.push(MeshVertex { x: x as f32, y: y as f32, color });
            }
        }
        vertices
    }

    /// Los vértices tal cual, o cuantizados a siete bytes en uno de los dos almacenes.
    fn store(&mut self, mut vertices: Vec<MeshVertex>, cols: usize, rows: usize) -> MeshVertices {
        let finite = vertices.iter().all(|v| v.x.is_finite() && v.y.is_finite());
        let way = self.r.below(3);
        if way == 0 || !finite || vertices.len() != cols * rows {
            self.tag("convertidos");
            return vertices.into();
        }
        let range = |f: fn(&MeshVertex) -> f32| {
            let (lo, hi) = vertices.iter().map(f).fold((f32::MAX, f32::MIN), |(a, b), x| (a.min(x), b.max(x)));
            (f64::from(lo), f64::from(if hi > lo { hi } else { lo + 1.0 }))
        };
        let (mut x, mut y) = (range(|v| v.x), range(|v| v.y));
        if way == 2 && !self.r.chance(5) {
            // El almacén compacto pide celdas de pocas unidades crudas y colores casi rectos dentro de cada tramo de ocho; los
            // que saltan van en bruto.
            let wide = self.r.between(4.0, 30.0);
            let grown = |(lo, hi): (f64, f64)| (lo - (hi - lo) * wide, hi + (hi - lo) * wide);
            (x, y) = (grown(x), grown(y));
            for (at, v) in vertices.iter_mut().enumerate() {
                let (row, col) = (at / cols, at % cols);
                let up = |n: usize| (n % 510).abs_diff(255) as u8;
                v.color = [up(col + row * 5), up(col + row * 9 + 100), up(row + 200)];
                if self.r.chance(300) {
                    v.color[1] ^= 0x55;
                }
            }
        }
        if self.r.chance(6) {
            self.tag("tabla-al-reves");
            x = (x.1, x.0);
        }
        let tone = if self.r.chance(4) { (0.1, 0.8) } else { (0.0, 1.0) };
        let mut bytes = Vec::with_capacity(vertices.len() * 7);
        for v in &vertices {
            let raw = |t: f32, r: (f64, f64)| ((f64::from(t) - r.0) / (r.1 - r.0) * 65535.0).round().clamp(0.0, 65535.0) as u16;
            bytes.extend_from_slice(&raw(v.x, x).to_be_bytes());
            bytes.extend_from_slice(&raw(v.y, y).to_be_bytes());
            bytes.extend_from_slice(&v.color);
        }
        let tables = || VertexTables::new(&[x, y, tone, tone, (0.0, 1.0)]);
        if way == 2 {
            let builder = CompactBuilder::new(cols);
            let half = self.r.below(bytes.len());
            builder.push_chunk(half as u64, &bytes[half..]);
            builder.push_chunk(0, &bytes[..half]);
            if let Some(c) = builder.finish(bytes.len(), rows, tables()).unwrap() {
                self.tag("compactos");
                return MeshVertices::Compact(c);
            }
            self.tag("no-se-compactan");
        }
        self.tag("empaquetados");
        MeshVertices::Packed(PackedVertices::new(bytes, tables()))
    }

    fn clip(&mut self, depth: usize) -> ClipId {
        let parent = if depth > 0 && self.r.chance(2) {
            self.tag("cadena-de-recortes");
            Some(self.clip(depth - 1))
        } else {
            None
        };
        let s = self.size;
        let (x, y) = (self.r.between(-2.0, s * 0.4), self.r.between(-2.0, s * 0.4));
        let (w, h) = (self.r.between(s * 0.3, s), self.r.between(s * 0.3, s));
        let corner = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)].map(|(x, y)| Point::new(x, y));
        let first = self.r.below(4);
        let mut points: Vec<Point> = (0..4).map(|i| corner[(first + i) % 4]).collect();
        if self.r.chance(2) {
            points.reverse();
        }
        let mut close = !self.r.chance(4);
        if self.declines {
            match self.r.below(24) {
                0 => {
                    self.tag("recorte-pajarita");
                    points.swap(1, 2);
                }
                1 => {
                    self.tag("recorte-torcido");
                    points[2].x += 0.7;
                }
                2 => {
                    self.tag("recorte-de-cinco");
                    points.push(points[0]);
                }
                3 => {
                    self.tag("recorte-corto");
                    points.pop();
                }
                4 => {
                    self.tag("recorte-no-finito");
                    points[1].y = f64::NAN;
                }
                5 => {
                    self.tag("recorte-vacio-sin-trazado");
                    points.clear();
                    close = false;
                }
                _ => {}
            }
        }
        if self.r.chance(30) {
            self.tag("recorte-sin-area");
            points = vec![points.first().copied().unwrap_or(Point::new(1.0, 1.0)); 4];
        }
        let mut b = PathBuilder::new();
        for (i, p) in points.iter().enumerate() {
            if i == 0 { b.move_to(*p) } else { b.line_to(*p) }
        }
        if close {
            b.close();
        }
        self.tag("recorte");
        let path = self.scene.add_path(b.finish());
        let to_node = self.matrix();
        let rule = if self.r.chance(2) { FillRule::EvenOdd } else { FillRule::NonZero };
        self.scene.add_clip(Clip { parent, path, to_node, rule })
    }

    fn state(&mut self, depth: usize) -> State {
        let clip = if self.r.chance(4) { Some(self.clip(2)) } else { None };
        let blend = if self.normal || self.r.chance(2) { Blend::Normal } else { self.r.of(&BLENDS) };
        self.tag(&format!("mezcla-{blend:?}"));
        let fill_alpha = self.r.of(&[1.0, 1.0, 1.0, 0.68, 0.31, 0.999, 1.7, 0.0]);
        let soft_mask = if depth > 0 && self.r.chance(4) {
            self.tag("mascara");
            let node = self.node(depth - 1, true);
            let to_node = self.matrix();
            let params = if self.declines && self.r.chance(6) {
                self.tag("mascara-con-parametros");
                MaskParams::new(true, [0.0; 3], None)
            } else {
                None
            };
            Some(SoftMask { params, node, to_node })
        } else {
            None
        };
        State { clip, blend, fill_alpha, soft_mask, ..State::default() }
    }

    fn node(&mut self, depth: usize, plain: bool) -> NodeId {
        let count = if plain && self.r.chance(2) { 1 } else { self.r.of(&[1, 1, 2, 2, 3, 0]) };
        let mut ops = Vec::new();
        for _ in 0..count {
            if depth > 0 && self.r.chance(3) {
                let node = self.node(depth - 1, false);
                let grouped = self.scene.nodes[node.index()].group.is_some();
                let mut state = if grouped || self.declines && self.r.chance(8) { self.state(depth) } else { State::default() };
                if !grouped {
                    if state != State::default() {
                        self.tag("hijo-sin-grupo-con-estado");
                    }
                    if self.r.chance(3) {
                        state.clip = Some(self.clip(1));
                    }
                }
                let state = self.scene.add_state(state);
                let to_node = self.matrix();
                let to_node = self.scene.add_matrix(to_node);
                ops.push(Op::Child { node, to_node, state });
                continue;
            }
            let shading = if !self.scene.shadings.is_empty() && self.r.chance(2) {
                self.tag("malla-repetida");
                ShadingId(self.r.below(self.scene.shadings.len()) as u32)
            } else {
                self.mesh()
            };
            let state = self.state(depth);
            let state = self.scene.add_state(state);
            let to_node = self.matrix();
            let to_node = self.scene.add_matrix(to_node);
            ops.push(Op::Shade { shading, to_node, state });
        }
        let group = if self.r.chance(2) {
            let isolated = self.r.chance(2);
            self.tag(if isolated { "grupo-aislado" } else { "grupo-no-aislado" });
            let knockout = self.declines && self.r.chance(25);
            Some(Group { isolated, knockout })
        } else {
            None
        };
        let bbox = if self.r.chance(4) {
            self.tag("caja-de-nodo");
            let s = self.size;
            Some(Rect::new(s * 0.1, s * 0.05, s * 0.9, s * 0.8))
        } else {
            None
        };
        self.scene.add_node(Node { bbox, group, ops })
    }
}

/// Píxeles que cubren las cajas de todas las celdas, dentro de una página de lado `side`.
fn cost(vertices: &[MeshVertex], cols: usize, rows: usize, side: f64) -> f64 {
    let mut out = 0.0;
    for j in 0..rows - 1 {
        for i in 0..cols - 1 {
            let at = j * cols + i;
            let corner = [at, at + 1, at + cols, at + cols + 1].map(|k| vertices[k]);
            let span = |f: fn(&MeshVertex) -> f32| {
                let (lo, hi) = corner.iter().map(f).fold((f32::MAX, f32::MIN), |(a, b), x| (a.min(x), b.max(x)));
                (f64::from(hi).min(side).ceil() - f64::from(lo).max(0.0).floor()).max(0.0)
            };
            out += span(|v| v.x) * span(|v| v.y);
        }
    }
    out
}

/// Un nodo que se usa `times` veces en cada uno de `levels` niveles.
fn tower(m: &mut Maker, levels: usize, times: usize) {
    // La más barata que hay: se dibuja miles de veces.
    let vertices = [(0.5, 0.5), (6.0, 1.0), (1.0, 6.5), (5.5, 5.5)].map(|(x, y)| MeshVertex { x, y, color: [200, 30, x as u8 * 40] });
    let kind = ShadingKind::LatticeMesh { columns: 2, rows: 2, vertices: vertices.to_vec().into() };
    let shading = m.scene.add_shading(Shading { kind, background: None, bbox: None });
    let plain = m.scene.add_state(State::default());
    let one = m.scene.add_matrix(Matrix::identity());
    let mut node = m.scene.add_node(Node { bbox: None, group: None, ops: vec![Op::Shade { shading, to_node: one, state: plain }] });
    for _ in 0..levels {
        node = m.scene.add_node(Node { bbox: None, group: None, ops: vec![Op::Child { node, to_node: one, state: plain }; times] });
    }
    m.scene.root = node;
}

pub fn case(seed: u64) -> (Case, Vec<String>) {
    let mut r = Rng::new(seed);
    let mut size = r.of(&[7.0, 16.0, 24.0, 62.0, 63.0, 64.0, 90.0, 130.0]);
    if matches!(seed % 97, 1 | 2) {
        size = 7.0;
    }
    let (declines, normal) = (r.chance(4), r.chance(3));
    let mut scene = Scene::new();
    scene.nodes.clear();
    let mut m = Maker { r, scene, size, declines, normal, seen: Vec::new() };
    match seed % 97 {
        // Los dos lados del tope de anidamiento, que valida la escena, y del de nodos.
        1 => {
            m.tag("torre-honda");
            let levels = m.r.of(&[150, 290, 298, 299, 300, 301]);
            tower(&mut m, levels, 1);
        }
        2 => {
            m.tag("torre-ancha");
            let levels = m.r.of(&[12, 13, 14]);
            tower(&mut m, levels, 2);
        }
        _ => {
            let depth = m.r.below(4);
            m.scene.root = m.node(depth, false);
        }
    }
    if m.declines && m.r.chance(8) {
        m.tag("con-un-relleno");
        let mut b = PathBuilder::new();
        b.rect(Rect::new(1.0, 1.0, 5.0, 5.0));
        let path = m.scene.add_path(b.finish());
        let paint = m.scene.add_paint(Paint::Rgb([0.3, 0.4, 0.5]));
        let state = m.scene.add_state(State::default());
        let to_node = m.scene.add_matrix(Matrix::identity());
        let root = m.scene.root.index();
        let at = m.r.below(m.scene.nodes[root].ops.len() + 1);
        m.scene.nodes[root].ops.insert(at, Op::Fill { path, to_node, rule: FillRule::NonZero, paint, state });
    }
    let (width, height) = (size as u32, size as u32 + m.r.below(4) as u32);
    let page_to_pixel = match m.r.below(5) {
        0 => Matrix::new(1.0, 0.0, 0.0, -1.0, 0.0, f64::from(height)),
        1 => Matrix::new(0.8, 0.3, -0.3, 0.8, size / 5.0, 0.0),
        2 => Matrix::new(0.37, 0.0, 0.0, 0.41, 1.3, 2.1),
        _ => Matrix::identity(),
    };
    (Case { scene: m.scene, view: View { width, height, page_to_pixel }, samples: 1, seed: 0 }, m.seen)
}

/// Lo de debajo de `under SEMILLA`, igual que en `comparar/fastr.blood`: la clase, el tono y los bytes.
///
/// Clase 0, nada; 1, un color liso; 2, un tono que cubre cada píxel entero o nada; 3, un tono con coberturas intermedias;
/// 4, un dibujo cualquiera.
fn beneath(seed: u32, len: usize) -> (u32, [f32; 3], Vec<u8>) {
    let kind = seed % 5;
    let tone = [0u32, 8, 16].map(|shift| ((seed.wrapping_mul(0x9E37_79B1) >> shift) & 255) as f32 / 255.0);
    let bytes = (0..len).map(|i| {
        let h = (i as u32 / if kind == 4 { 1 } else { 3 }).wrapping_mul(0x85EB_CA6B).wrapping_add(seed) >> 13;
        let full = 255.0 - tone[i % 3] * 255.0;
        match kind {
            2 => (255.0 - full * (h & 1) as f32).round() as u8,
            3 => (255.0 - full * (h & 7) as f32 / 7.0).round() as u8,
            _ => h as u8,
        }
    });
    (kind, tone, bytes.collect())
}

/// Lo que da `Mesh::render` sobre `beneath(case.seed)` con las operaciones de la raíz desde `case.samples - 1000`.
pub fn over(case: &Case) -> Result<Option<Image>, crate::error::Error> {
    case.scene.validate()?;
    let ops = &case.scene.nodes[case.scene.root.index()].ops;
    let from = (case.samples as usize - 1000).min(ops.len());
    let Some(mut mesh) = mesh::recognize_ops(&case.scene, &ops[from..], &case.view)? else { return Ok(None) };
    let (width, height) = (case.view.width, case.view.height);
    let (kind, tone, rgb) = beneath(case.seed, width as usize * height as usize * 3);
    let image = Image::new(width, height, rgb)?;
    let under = match kind {
        0 => Under::Clear,
        1 => Under::Solid(tone),
        2 | 3 => Under::Tone(tone, &image),
        _ => Under::Over(&image),
    };
    mesh.render(&case.scene, &case.view, under)
}

pub fn under_case(seed: u64) -> (Case, Vec<String>) {
    let (mut case, mut seen) = case(seed);
    case.seed = seed as u32;
    case.samples = 1000 + (seed / 5 % 2) as u32;
    seen.push(format!("debajo-{}", ["nada", "liso", "tono-entero", "tono-a-medias", "dibujo"][seed as usize % 5]));
    (case, seen)
}
