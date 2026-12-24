//! La escena y la geometría exacta: `referencia scene CASOS` da la misma salida que `comparar scene CASOS`, y
//! `referencia scene-dump PDF...` escribe casos sacados de las páginas de los PDF.
use std::io::Write;
use std::path::Path;
use std::sync::Arc;

use teseo::content::compare::same_scene;
use teseo::geom::{Matrix, Point, Rect};
use teseo::render::blend::{blend, lum};
use teseo::render::exact::geometry::{BoxIndex, FillShape, MeshShape, Run, Scratch};
use teseo::scene::*;
use teseo::shading::{MeshVertex, Shading, ShadingKind};
use teseo::soft_mask::{MaskParams, TRANSFER_SAMPLES};

use crate::flat;
use crate::scene as private;

struct In<'a> {
    b: &'a [u8],
    at: usize,
}

impl<'a> In<'a> {
    fn u8(&mut self) -> u8 {
        let x = self.b[self.at];
        self.at += 1;
        x
    }
    fn le(&mut self, n: usize) -> u64 {
        let mut x = 0u64;
        for i in 0..n {
            x |= u64::from(self.b[self.at + i]) << (8 * i);
        }
        self.at += n;
        x
    }
    fn u32(&mut self) -> u32 {
        self.le(4) as u32
    }
    fn count(&mut self) -> usize {
        self.le(4) as usize
    }
    fn f64(&mut self) -> f64 {
        f64::from_bits(self.le(8))
    }
    fn f32(&mut self) -> f32 {
        f32::from_bits(self.le(4) as u32)
    }
    fn flag(&mut self) -> bool {
        self.u8() != 0
    }
    fn bytes(&mut self) -> &'a [u8] {
        let n = self.count();
        let x = &self.b[self.at..self.at + n];
        self.at += n;
        x
    }
    fn point(&mut self) -> Point {
        let x = self.f64();
        let y = self.f64();
        Point::new(x, y)
    }
    fn matrix(&mut self) -> Matrix {
        let v: [f64; 6] = std::array::from_fn(|_| self.f64());
        Matrix::new(v[0], v[1], v[2], v[3], v[4], v[5])
    }
    fn rect(&mut self) -> Rect {
        let a = self.point();
        let b = self.point();
        Rect::new(a.x, a.y, b.x, b.y)
    }
    fn color(&mut self) -> [f32; 3] {
        std::array::from_fn(|_| self.f32())
    }
    fn times<T>(&mut self, mut f: impl FnMut(&mut Self) -> T) -> Vec<T> {
        let n = self.count();
        (0..n).map(|_| f(self)).collect()
    }
}

fn word(o: &mut Vec<u8>, s: &str) {
    o.push(b' ');
    o.extend(s.as_bytes());
}
fn int(o: &mut Vec<u8>, n: u64) {
    write!(o, " {n}").unwrap();
}
fn real(o: &mut Vec<u8>, x: f64) {
    if x.is_nan() {
        o.extend(b" nan");
    } else {
        write!(o, " {}", x.to_bits()).unwrap();
    }
}
fn single(o: &mut Vec<u8>, x: f32) {
    if x.is_nan() {
        o.extend(b" nan");
    } else {
        int(o, u64::from(x.to_bits()));
    }
}
fn point_out(o: &mut Vec<u8>, p: Point) {
    real(o, p.x);
    real(o, p.y);
}
fn rect_opt(o: &mut Vec<u8>, r: Option<Rect>) {
    match r {
        Some(x) => {
            for v in [x.x0(), x.y0(), x.x1(), x.y1()] {
                real(o, v);
            }
        }
        None => word(o, "-"),
    }
}

macro_rules! commands {
    ($r:expr, $b:expr, $n:expr, $curve:ident) => {
        for _ in 0..$n {
            let op = $r.u8();
            match op {
                0 => $b.move_to($r.point()),
                1 => $b.line_to($r.point()),
                2 | 3 => {
                    let (c1, c2, p) = ($r.point(), $r.point(), $r.point());
                    if op == 2 {
                        $b.$curve(c1, c2, p)
                    } else {
                        $b.cubic_to(c1, c2, p)
                    }
                }
                4 => $b.close(),
                _ => $b.rect($r.rect()),
            }
        }
    };
}

/// El trazado con la escena pública: sin `curve_to`, así que solo órdenes que lo evitan.
fn whole_path(r: &mut In) -> PathData {
    let mut b = PathBuilder::new();
    let n = r.count();
    commands!(r, b, n, cubic_to);
    b.finish()
}

fn safe(points: impl Iterator<Item = Point>, tolerance: f64, has_cubic: bool) -> bool {
    if !has_cubic {
        return true;
    }
    let mut big = 0.0f64;
    for p in points {
        if !(p.x.is_finite() && p.y.is_finite() && p.x.abs() <= 1e7 && p.y.abs() <= 1e7) {
            return false;
        }
        big = big.max(p.x.abs().max(p.y.abs()));
    }
    tolerance == 0.0 || (tolerance.is_finite() && tolerance > big * 1e-11 && tolerance > 1e-12)
}

fn path_case(o: &mut Vec<u8>, r: &mut In) {
    let n = r.count();
    let cut = r.count().min(n);
    let tol = r.f64();
    let mut first = private::PathBuilder::new();
    let mut second = private::PathBuilder::new();
    commands!(r, first, cut, curve_to);
    commands!(r, second, n - cut, curve_to);
    private::append_path(&mut first.verbs, &mut first.points, &second.verbs, &second.points);
    let data = first.finish();
    o.extend(b"P ");
    for v in &data.verbs {
        o.push(b'0' + v);
    }
    for p in &data.points {
        point_out(o, *p);
    }
    let segments: Vec<private::Segment> = data.segments().collect();
    int(o, segments.len() as u64);
    int(o, u64::from(data.is_empty()));
    rect_opt(o, data.bbox());
    let bbox = flat::path_bbox(&segments);
    rect_opt(o, bbox);
    let default = flat::flatten_tolerance(bbox);
    real(o, default);
    let tolerance = if tol.is_nan() { default } else { tol };
    let cubic = data.verbs.contains(&2);
    if safe(data.points.iter().copied(), tolerance, cubic) && (tolerance > 0.0 || tol.is_nan()) {
        let mut current = Point::new(0.0, 0.0);
        let mut out = Vec::new();
        for s in segments {
            match s {
                private::Segment::Move(p) | private::Segment::Line(p) => current = p,
                private::Segment::Cubic(c1, c2, p) => {
                    out.clear();
                    flat::flatten_cubic_points(current, c1, c2, p, tolerance, &mut out);
                    int(o, out.len() as u64);
                    for q in &out {
                        point_out(o, *q);
                    }
                    current = p;
                }
                private::Segment::Close => {}
            }
        }
    }
    o.push(b'\n');
}

fn segment_points(s: Segment) -> Vec<Point> {
    match s {
        Segment::Move(p) | Segment::Line(p) => vec![p],
        Segment::Cubic(a, b, c) => vec![a, b, c],
        Segment::Close => vec![],
    }
}

fn fill_case(o: &mut Vec<u8>, r: &mut In) {
    let data = whole_path(r);
    let rule = if r.flag() { FillRule::EvenOdd } else { FillRule::NonZero };
    let segments: Vec<Segment> = data.segments().collect();
    // La misma caja que usa `FillShape`: la de los segmentos.
    let all: Vec<Point> = segments.iter().flat_map(|s| segment_points(*s)).collect();
    let tolerance = match data.bbox() {
        Some(b) => 2e-6 * b.width().hypot(b.height()),
        None => 0.0,
    };
    let cubic = segments.iter().any(|s| matches!(s, Segment::Cubic(..)));
    let ok = safe(all.into_iter(), tolerance, cubic);
    let empty = PathBuilder::new().finish();
    let shape = FillShape::new(if ok { data.segments() } else { empty.segments() }).unwrap();
    let mut scratch = Scratch::default();
    let mut out = Vec::new();
    let runs = r.count();
    o.push(b'F');
    if !ok {
        word(o, "skip");
    }
    for _ in 0..runs {
        let origin = r.point();
        let dir = r.point();
        let m = r.matrix();
        let t = r.times(|r| r.f64());
        let run = Run { origin, dir, t: &t }.transform(&m);
        shape.cover(&run, rule, &mut scratch, &mut out);
        o.extend(b" |");
        for s in &out {
            write!(o, " {}-{}", s.start, s.end).unwrap();
        }
    }
    o.push(b'\n');
}

fn boxes_case(o: &mut Vec<u8>, r: &mut In) {
    let boxes = r.times(|r| r.rect());
    let index = BoxIndex::new(&boxes);
    let mut found = Vec::new();
    let queries = r.count();
    o.push(b'B');
    for _ in 0..queries {
        let (origin, dir, t_min, t_max) = (r.point(), r.point(), r.f64(), r.f64());
        found.clear();
        index.query(origin, dir, t_min, t_max, |i| found.push(i));
        found.sort_unstable();
        o.extend(b" |");
        for i in &found {
            int(o, *i as u64);
        }
    }
    o.push(b'\n');
}

fn vertex(r: &mut In) -> MeshVertex {
    let x = r.f32();
    let y = r.f32();
    MeshVertex { x, y, color: [r.u8(), r.u8(), r.u8()] }
}

fn mesh_case(o: &mut Vec<u8>, r: &mut In) {
    let (columns, rows) = (r.u32(), r.u32());
    let vertices = r.times(vertex);
    let runs = r.count();
    o.push(b'M');
    let mut series = Vec::new();
    for _ in 0..runs {
        let origin = r.point();
        let dir = r.point();
        series.push((origin, dir, r.times(|r| r.f64())));
    }
    match MeshShape::new(columns, rows, vertices.as_slice()) {
        Ok(shape) => {
            let mut scratch = Scratch::default();
            for (origin, dir, t) in &series {
                let mut out = vec![None; t.len()];
                shape.color(vertices.as_slice(), &Run { origin: *origin, dir: *dir, t }, &mut scratch, &mut out);
                o.extend(b" |");
                for c in out {
                    match c {
                        Some(rgb) => {
                            for v in rgb {
                                single(o, v);
                            }
                        }
                        None => word(o, "-"),
                    }
                }
            }
        }
        Err(e) => write!(o, " {e}").unwrap(),
    }
    o.push(b'\n');
}

const MODES: [Blend; 16] = [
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

fn blend_case(o: &mut Vec<u8>, r: &mut In) {
    let n = r.count();
    for _ in 0..n {
        let backdrop = r.color();
        let source = r.color();
        o.push(b'X');
        for m in MODES {
            for v in blend(m, backdrop, source) {
                single(o, v);
            }
        }
        single(o, lum(backdrop));
        o.push(b'\n');
    }
}

fn mask_params(r: &mut In) -> Option<Arc<MaskParams>> {
    let alpha = r.flag();
    let backdrop = r.color();
    let transfer: Option<Arc<[u32]>> = if r.flag() {
        let seed = r.u32();
        Some(
            (0..TRANSFER_SAMPLES)
                .map(|i| {
                    let k = (i as u64 * u64::from(seed)) % TRANSFER_SAMPLES as u64;
                    if seed % 5 == 0 && i % 97 == 3 {
                        f32::NAN.to_bits()
                    } else {
                        (k as f32 / 4096.0).to_bits()
                    }
                })
                .collect(),
        )
    } else {
        None
    };
    MaskParams::new(alpha, backdrop, transfer)
}

fn mask_case(o: &mut Vec<u8>, r: &mut In) {
    let params = mask_params(r);
    let n = r.count();
    o.push(b'K');
    if params.is_none() {
        word(o, "none");
    }
    for _ in 0..n {
        let color = r.color();
        let alpha = r.f32();
        let isolated = r.flag();
        if let Some(p) = &params {
            single(o, p.value(color, alpha));
            single(o, p.outside());
            match p.seed(isolated) {
                Some(s) => {
                    for v in s {
                        single(o, v);
                    }
                }
                None => word(o, "-"),
            }
        }
    }
    o.push(b'\n');
}

fn warnings_out(o: &mut Vec<u8>, scene: &Scene) {
    let lost = &scene.lost_text;
    int(o, lost.chars);
    for f in &lost.fonts {
        o.extend(b" f");
        crate::hex(o, f.as_bytes());
    }
    for w in scene.warnings() {
        o.extend(b" w");
        crate::hex(o, w.as_bytes());
    }
}

fn lost_case(o: &mut Vec<u8>, r: &mut In) {
    let mut scene = Scene::new();
    let n = r.count();
    for _ in 0..n {
        if r.u8() == 0 {
            scene.lost_text.add(r.bytes());
        } else {
            let mut other = LostText::default();
            let k = r.count();
            for _ in 0..k {
                other.add(r.bytes());
            }
            scene.lost_text.merge(&mut other);
            int(o, other.chars);
        }
    }
    o.push(b'L');
    warnings_out(o, &scene);
    o.push(b'\n');
}

struct Image {
    width: u32,
    height: u32,
    interpolate: bool,
    rgb: Vec<u8>,
    alpha: Option<(u32, u32, bool, bool, Vec<u8>)>,
}

fn image(r: &mut In) -> Image {
    let (width, height) = (r.u32(), r.u32());
    let interpolate = r.flag();
    let masked = r.flag();
    let rgb = r.bytes().to_vec();
    let alpha = masked.then(|| (r.u32(), r.u32(), r.flag(), r.flag(), r.bytes().to_vec()));
    Image { width, height, interpolate, rgb, alpha }
}

macro_rules! build_image {
    ($m:ident, $x:expr) => {{
        let x = $x;
        let data = match x.alpha {
            Some((width, height, interpolate, replaces_soft_mask, data)) => $m::ImageData::Masked {
                rgb: x.rgb.into(),
                alpha: $m::ImageAlpha { width, height, interpolate, replaces_soft_mask, data: data.into(), levels: Default::default() },
            },
            None => $m::ImageData::Rgb(x.rgb.into()),
        };
        $m::ImageSource { width: x.width, height: x.height, interpolate: x.interpolate, data }
    }};
}

fn image_case(o: &mut Vec<u8>, r: &mut In) {
    let source = build_image!(private, image(r));
    o.push(b'I');
    let mut alpha = None;
    match source.decoded() {
        Ok((rgb, a)) => {
            int(o, rgb.len() as u64);
            alpha = a;
        }
        Err(e) => write!(o, " {e}").unwrap(),
    }
    for p in r.times(|r| r.point()) {
        if let Some(a) = alpha {
            single(o, a.at(p.x, p.y));
        }
    }
    o.push(b'\n');
}

fn read_scene(r: &mut In) -> Scene {
    use teseo::scene as public;
    let mut s = Scene::new();
    s.root = NodeId(r.u32());
    s.nodes = r.times(|r| {
        let mut node = Node::default();
        if r.flag() {
            node.bbox = Some(r.rect());
        }
        if r.flag() {
            node.group = Some(Group { isolated: r.flag(), knockout: r.flag() });
        }
        node.ops = r.times(|r| match r.u8() {
            0 => Op::Fill {
                path: PathId(r.u32()),
                to_node: MatrixId(r.u32()),
                rule: if r.flag() { FillRule::EvenOdd } else { FillRule::NonZero },
                paint: PaintId(r.u32()),
                state: StateId(r.u32()),
            },
            1 => Op::Stroke {
                path: PathId(r.u32()),
                to_node: MatrixId(r.u32()),
                style: StrokeId(r.u32()),
                paint: PaintId(r.u32()),
                state: StateId(r.u32()),
            },
            2 => Op::Shade { shading: ShadingId(r.u32()), to_node: MatrixId(r.u32()), state: StateId(r.u32()) },
            3 => Op::Image { image: ImageId(r.u32()), to_node: MatrixId(r.u32()), state: StateId(r.u32()) },
            4 => Op::Glyphs { run: RunId(r.u32()), state: StateId(r.u32()) },
            _ => Op::Child { node: NodeId(r.u32()), to_node: MatrixId(r.u32()), state: StateId(r.u32()) },
        });
        node
    });
    for _ in 0..r.count() {
        let path = whole_path(r);
        s.paths.add(path);
    }
    s.states = r.times(|r| {
        let mut state = State::default();
        if r.flag() {
            state.clip = Some(ClipId(r.u32()));
        }
        state.blend = MODES[usize::from(r.u8())];
        state.fill_alpha = r.f32();
        state.stroke_alpha = r.f32();
        if r.flag() {
            let node = NodeId(r.u32());
            let to_node = r.matrix();
            let params = if r.flag() { mask_params(r) } else { None };
            state.soft_mask = Some(SoftMask { node, to_node, params });
        }
        state
    });
    s.clips = r.times(|r| Clip {
        parent: r.flag().then(|| ClipId(r.u32())),
        path: PathId(r.u32()),
        to_node: r.matrix(),
        rule: if r.flag() { FillRule::EvenOdd } else { FillRule::NonZero },
    });
    s.strokes = r.times(|r| StrokeStyle {
        width: r.f64(),
        cap: [LineCap::Butt, LineCap::Round, LineCap::Square][usize::from(r.u8())],
        join: [LineJoin::Miter, LineJoin::Round, LineJoin::Bevel][usize::from(r.u8())],
        miter_limit: r.f64(),
        dash: r.times(|r| r.f64()),
        dash_phase: r.f64(),
    });
    s.matrices = r.times(|r| r.matrix());
    s.paints = r.times(|r| match r.u8() {
        0 => Paint::Rgb(r.color()),
        1 => Paint::Tiling(TilingId(r.u32())),
        _ => Paint::Mark,
    });
    s.tilings = r.times(|r| Tiling {
        cell: NodeId(r.u32()),
        to_node: r.matrix(),
        bbox: r.rect(),
        x_step: r.f64(),
        y_step: r.f64(),
    });
    s.runs = r.times(|r| {
        let to_node = r.matrix();
        let paint = PaintId(r.u32());
        let first = r.u32();
        GlyphRun { to_node, paint, glyphs: first..r.u32() }
    });
    s.glyphs = r.times(|r| RunGlyph { glyph: GlyphId(r.u32()), x: r.f32() });
    s.shadings = r.times(|r| {
        let (columns, rows) = (r.u32(), r.u32());
        let vertices = r.times(vertex);
        let background = r.flag().then(|| r.color());
        let bbox = r.flag().then(|| r.rect());
        let vertices = teseo::shading::MeshVertices::Decoded(vertices.into());
        Shading { kind: ShadingKind::LatticeMesh { columns, rows, vertices }, background, bbox }
    });
    s.images = r.times(|r| build_image!(public, image(r)));
    s.lost_text.chars = r.le(8);
    // `add` cuenta además un carácter por nombre, aquí y en Blood.
    for _ in 0..r.count() {
        s.lost_text.add(r.bytes());
    }
    s.alpha_is_shape = r.flag();
    s.skipped = r.u32();
    s
}

fn verdict(o: &mut Vec<u8>, s: &Scene) -> bool {
    match s.validate() {
        Ok(()) => {
            word(o, "ok");
            true
        }
        Err(e) => {
            write!(o, " {e}").unwrap();
            false
        }
    }
}

fn scene_case(o: &mut Vec<u8>, r: &mut In) {
    let x = read_scene(r);
    let y = read_scene(r);
    o.push(b'S');
    let vx = verdict(o, &x);
    let vy = verdict(o, &y);
    if vx && vy {
        for same in [same_scene(&x, &y), same_scene(&y, &x), same_scene(&x, &x)] {
            int(o, u64::from(same));
        }
    }
    warnings_out(o, &x);
    o.push(b'\n');
}

pub fn run(o: &mut Vec<u8>, file: &[u8]) {
    let mut r = In { b: file, at: 0 };
    while r.at < r.b.len() {
        match r.u8() {
            b'P' => path_case(o, &mut r),
            b'F' => fill_case(o, &mut r),
            b'B' => boxes_case(o, &mut r),
            b'M' => mesh_case(o, &mut r),
            b'X' => blend_case(o, &mut r),
            b'K' => mask_case(o, &mut r),
            b'L' => lost_case(o, &mut r),
            b'I' => image_case(o, &mut r),
            b'S' => scene_case(o, &mut r),
            _ => {
                o.extend(b"registro desconocido\n");
                return;
            }
        }
    }
}

// ---------------------------------------------------------------- casos sacados de PDF

fn put32(o: &mut Vec<u8>, x: u32) {
    o.extend(x.to_le_bytes());
}
fn put64(o: &mut Vec<u8>, x: f64) {
    o.extend(x.to_bits().to_le_bytes());
}
fn putf(o: &mut Vec<u8>, x: f32) {
    o.extend(x.to_bits().to_le_bytes());
}
fn put_point(o: &mut Vec<u8>, p: Point) {
    put64(o, p.x);
    put64(o, p.y);
}
fn put_matrix(o: &mut Vec<u8>, m: &Matrix) {
    for v in [m.a, m.b, m.c, m.d, m.e, m.f] {
        put64(o, v);
    }
}
fn put_rect(o: &mut Vec<u8>, r: Rect) {
    for v in [r.x0(), r.y0(), r.x1(), r.y1()] {
        put64(o, v);
    }
}
fn put_bytes(o: &mut Vec<u8>, b: &[u8]) {
    put32(o, b.len() as u32);
    o.extend(b);
}

fn put_commands(o: &mut Vec<u8>, segments: &[Segment]) {
    for s in segments {
        o.push(match s {
            Segment::Move(_) => 0,
            Segment::Line(_) => 1,
            Segment::Cubic(..) => 3,
            Segment::Close => 4,
        });
        for p in segment_points(*s) {
            put_point(o, p);
        }
    }
}

fn dump_path(o: &mut Vec<u8>, path: PathRef, m: &Matrix) {
    let segments: Vec<Segment> = path.segments().collect();
    if segments.len() > 4000 {
        return;
    }
    // Como venía del contenido: las curvas pasan otra vez por `curve_to`.
    o.push(b'P');
    put32(o, segments.len() as u32);
    put32(o, segments.len() as u32 / 2);
    put64(o, f64::NAN);
    let start = o.len();
    put_commands(o, &segments);
    let mut at = start;
    for s in &segments {
        if matches!(s, Segment::Cubic(..)) {
            o[at] = 2;
        }
        at += 1 + 16 * segment_points(*s).len();
    }
    let Some(b) = path.bbox() else { return };
    if ![b.x0(), b.y0(), b.x1(), b.y1()].iter().all(|v| v.is_finite()) {
        return;
    }
    o.push(b'F');
    put32(o, segments.len() as u32);
    put_commands(o, &segments);
    o.push(u8::from(segments.len() % 2 == 1));
    put32(o, 8);
    let (w, h) = (b.width(), b.height());
    for k in 0..8 {
        let f = (f64::from(k) + 0.37) / 8.0;
        // Barridos por dentro de la caja: horizontales, verticales, oblicuos y uno visto por la matriz de la operación.
        let (origin, dir) = match k % 4 {
            0 => (Point::new(b.x0() - 0.05 * w, b.y0() + f * h), Point::new(w / 40.0, 0.0)),
            1 => (Point::new(b.x0() + f * w, b.y0() - 0.05 * h), Point::new(0.0, h / 40.0)),
            2 => (Point::new(b.x0(), b.y0() + f * h), Point::new(w / 40.0, h / 57.0)),
            _ => (Point::new(b.x0() + f * w, b.y1()), Point::new(w / 61.0, -h / 40.0)),
        };
        put_point(o, origin);
        put_point(o, dir);
        put_matrix(o, if k == 7 { m } else { &IDENTITY });
        put32(o, 45);
        for i in 0..45 {
            put64(o, f64::from(i));
        }
    }
}

const IDENTITY: Matrix = Matrix { a: 1.0, b: 0.0, c: 0.0, d: 1.0, e: 0.0, f: 0.0 };

fn blend_index(b: Blend) -> u8 {
    MODES.iter().position(|m| *m == b).unwrap() as u8
}

fn put_op(o: &mut Vec<u8>, op: &Op) {
    let ids = |o: &mut Vec<u8>, v: &[u32]| v.iter().for_each(|x| put32(o, *x));
    match *op {
        Op::Fill { path, to_node, rule, paint, state } => {
            o.push(0);
            ids(o, &[path.0, to_node.0]);
            o.push(u8::from(rule == FillRule::EvenOdd));
            ids(o, &[paint.0, state.0]);
        }
        Op::Stroke { path, to_node, style, paint, state } => {
            o.push(1);
            ids(o, &[path.0, to_node.0, style.0, paint.0, state.0]);
        }
        Op::Shade { shading, to_node, state } => {
            o.push(2);
            ids(o, &[shading.0, to_node.0, state.0]);
        }
        Op::Image { image, to_node, state } => {
            o.push(3);
            ids(o, &[image.0, to_node.0, state.0]);
        }
        Op::Glyphs { run, state } => {
            o.push(4);
            ids(o, &[run.0, state.0]);
        }
        Op::Child { node, to_node, state } => {
            o.push(5);
            ids(o, &[node.0, to_node.0, state.0]);
        }
    }
}

/// La escena entera en el formato de `read_scene`. Las mallas, las imágenes y las máscaras con parámetros van
/// abreviadas: sus datos son de otras piezas.
fn put_scene(o: &mut Vec<u8>, s: &Scene) {
    put32(o, s.root.0);
    put32(o, s.nodes.len() as u32);
    for n in &s.nodes {
        o.push(u8::from(n.bbox.is_some()));
        if let Some(b) = n.bbox {
            put_rect(o, b);
        }
        o.push(u8::from(n.group.is_some()));
        if let Some(g) = n.group {
            o.push(u8::from(g.isolated));
            o.push(u8::from(g.knockout));
        }
        put32(o, n.ops.len() as u32);
        n.ops.iter().for_each(|op| put_op(o, op));
    }
    put32(o, s.paths.len() as u32);
    for i in 0..s.paths.len() {
        let segments: Vec<Segment> = s.paths.get(PathId(i as u32)).unwrap().segments().collect();
        put32(o, segments.len() as u32);
        put_commands(o, &segments);
    }
    put32(o, s.states.len() as u32);
    for x in &s.states {
        o.push(u8::from(x.clip.is_some()));
        if let Some(c) = x.clip {
            put32(o, c.0);
        }
        o.push(blend_index(x.blend));
        putf(o, x.fill_alpha);
        putf(o, x.stroke_alpha);
        o.push(u8::from(x.soft_mask.is_some()));
        if let Some(m) = &x.soft_mask {
            put32(o, m.node.0);
            put_matrix(o, &m.to_node);
            o.push(0);
        }
    }
    put32(o, s.clips.len() as u32);
    for c in &s.clips {
        o.push(u8::from(c.parent.is_some()));
        if let Some(p) = c.parent {
            put32(o, p.0);
        }
        put32(o, c.path.0);
        put_matrix(o, &c.to_node);
        o.push(u8::from(c.rule == FillRule::EvenOdd));
    }
    put32(o, s.strokes.len() as u32);
    for x in &s.strokes {
        put64(o, x.width);
        o.push(match x.cap {
            LineCap::Butt => 0,
            LineCap::Round => 1,
            LineCap::Square => 2,
        });
        o.push(match x.join {
            LineJoin::Miter => 0,
            LineJoin::Round => 1,
            LineJoin::Bevel => 2,
        });
        put64(o, x.miter_limit);
        put32(o, x.dash.len() as u32);
        x.dash.iter().for_each(|v| put64(o, *v));
        put64(o, x.dash_phase);
    }
    put32(o, s.matrices.len() as u32);
    s.matrices.iter().for_each(|m| put_matrix(o, m));
    put32(o, s.paints.len() as u32);
    for p in &s.paints {
        match p {
            Paint::Rgb(c) => {
                o.push(0);
                c.iter().for_each(|v| putf(o, *v));
            }
            Paint::Tiling(t) => {
                o.push(1);
                put32(o, t.0);
            }
            Paint::Mark => o.push(2),
        }
    }
    put32(o, s.tilings.len() as u32);
    for t in &s.tilings {
        put32(o, t.cell.0);
        put_matrix(o, &t.to_node);
        put_rect(o, t.bbox);
        put64(o, t.x_step);
        put64(o, t.y_step);
    }
    put32(o, s.runs.len() as u32);
    for r in &s.runs {
        put_matrix(o, &r.to_node);
        put32(o, r.paint.0);
        put32(o, r.glyphs.start);
        put32(o, r.glyphs.end);
    }
    put32(o, s.glyphs.len() as u32);
    for g in &s.glyphs {
        put32(o, g.glyph.0);
        putf(o, g.x);
    }
    put32(o, s.shadings.len() as u32);
    for x in &s.shadings {
        put32(o, 2);
        put32(o, 2);
        put32(o, 4);
        o.extend([0u8; 44]);
        o.push(u8::from(x.background.is_some()));
        if let Some(c) = x.background {
            c.iter().for_each(|v| putf(o, *v));
        }
        o.push(u8::from(x.bbox.is_some()));
        if let Some(b) = x.bbox {
            put_rect(o, b);
        }
    }
    put32(o, s.images.len() as u32);
    for x in &s.images {
        put32(o, x.width);
        put32(o, x.height);
        o.push(u8::from(x.interpolate));
        let head = |b: &[u8]| b[..b.len().min(48)].to_vec();
        match &x.data {
            ImageData::Masked { rgb, alpha } => {
                o.push(1);
                put_bytes(o, &head(rgb));
                put32(o, alpha.width);
                put32(o, alpha.height);
                o.push(u8::from(alpha.interpolate));
                o.push(u8::from(alpha.replaces_soft_mask));
                put_bytes(o, &head(&alpha.data));
            }
            ImageData::Rgb(rgb) => {
                o.push(0);
                put_bytes(o, &head(rgb));
            }
            _ => {
                o.push(0);
                put_bytes(o, b"");
            }
        }
    }
    o.extend(s.lost_text.chars.to_le_bytes());
    put32(o, s.lost_text.fonts.len() as u32);
    for f in &s.lost_text.fonts {
        put_bytes(o, f.as_bytes());
    }
    o.push(u8::from(s.alpha_is_shape));
    put32(o, s.skipped);
}

/// Casos de las dos primeras páginas de cada PDF. Los PDF son datos ajenos: solo se leen.
pub fn dump(o: &mut Vec<u8>, pdfs: &[String]) {
    let mut previous: Option<Vec<u8>> = None;
    for pdf in pdfs {
        let before = o.len();
        let kept = previous.clone();
        let done = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let doc = teseo::document::Document::open(Path::new(pdf)).ok()?;
            let tree = teseo::pages::PageTree::open(&doc).ok()?;
            for number in 1..=tree.len().min(2) {
                let Ok(page) = tree.page(&doc, number) else { continue };
                let Ok(scene) = teseo::content::build_scene(&doc, &page) else { continue };
                let step = (scene.paths.len() / 30).max(1);
                for i in (0..scene.paths.len()).step_by(step).take(30) {
                    let m = &scene.matrices[i % scene.matrices.len()];
                    dump_path(o, scene.paths.get(PathId(i as u32)).unwrap(), m);
                }
                let ops: usize = scene.nodes.iter().map(|n| n.ops.len()).sum();
                if ops <= 1500 && scene.paths.len() <= 1500 && scene.glyphs.len() <= 20000 {
                    let mut text = Vec::new();
                    put_scene(&mut text, &scene);
                    o.push(b'S');
                    o.extend(&text);
                    o.extend(&text);
                    if let Some(p) = &previous {
                        o.push(b'S');
                        o.extend(p);
                        o.extend(&text);
                    }
                    previous = Some(text);
                }
            }
            Some(())
        }));
        if done.is_err() {
            o.truncate(before);
            previous = kept;
        }
    }
}
