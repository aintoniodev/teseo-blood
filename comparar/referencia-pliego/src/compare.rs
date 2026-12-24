//! La misma salida que `comparar pliego`, sacada del motor en Rust. Los reales van como bits y los bloques de bytes
//! como longitud y FNV-1a de 64 bits. El formato de los casos está en `pliego.py`.

use std::fmt::Write as _;
use std::io::Write;

use crate::alignment::Analysis;
use crate::paper::{self, Paper};
use crate::projection::{self, Geometry, Region, Scene};
use crate::registration::{Registration, register};
use crate::resample::{Backdrop, Resample, Sampler, Warp};
use crate::restoration::{Adjustments, Override};
use crate::sheet::{self, Capture, Sheet};
use crate::synthetic::{Desk, Spec, Style, generate};
use crate::tone::Ink;
use crate::types::{Bounds, Corners, Img, Point};
use crate::{Raster, Settings, analyze_page_with, restore_page_with, restore_with, stages};

struct In<'a> {
    data: &'a [u8],
    at: usize,
}

impl<'a> In<'a> {
    fn bytes(&mut self, n: usize) -> &'a [u8] {
        let s = &self.data[self.at..self.at + n];
        self.at += n;
        s
    }
    fn u8(&mut self) -> u8 {
        self.bytes(1)[0]
    }
    fn flag(&mut self) -> bool {
        self.u8() != 0
    }
    fn u32(&mut self) -> u32 {
        u32::from_le_bytes(self.bytes(4).try_into().unwrap())
    }
    fn u64(&mut self) -> u64 {
        u64::from_le_bytes(self.bytes(8).try_into().unwrap())
    }
    fn f64(&mut self) -> f64 {
        f64::from_bits(self.u64())
    }
    fn f32(&mut self) -> f32 {
        f32::from_bits(self.u32())
    }
    fn rgb(&mut self) -> [u8; 3] {
        [self.u8(), self.u8(), self.u8()]
    }
    fn bounds(&mut self) -> Bounds {
        Bounds { left: self.f64(), top: self.f64(), right: self.f64(), bottom: self.f64() }
    }
    fn corners(&mut self) -> Corners {
        let mut c = [Point { x: 0.0, y: 0.0 }; 4];
        for p in &mut c {
            p.x = self.f64();
            p.y = self.f64();
        }
        c
    }
    fn opt<T>(&mut self, read: impl FnOnce(&mut Self) -> T) -> Option<T> {
        if self.flag() { Some(read(self)) } else { None }
    }
}

struct Out(String);

impl Out {
    fn s(&mut self, s: &str) {
        self.0.push_str(s);
    }
    fn u(&mut self, v: u64) {
        write!(self.0, " {v}").unwrap();
    }
    fn f(&mut self, v: f64) {
        self.u(v.to_bits());
    }
    fn g(&mut self, v: f32) {
        self.u(u64::from(v.to_bits()));
    }
    fn b(&mut self, v: bool) {
        self.u(u64::from(v));
    }
    fn end(&mut self) {
        self.0.push('\n');
    }
    fn hash(&mut self, data: &[u8]) {
        let h = data.iter().fold(0xcbf2_9ce4_8422_2325u64, |h, &b| (h ^ u64::from(b)).wrapping_mul(0x0100_0000_01b3));
        write!(self.0, " {}:{h:016x}", data.len()).unwrap();
    }
    fn raster(&mut self, label: &str, r: &Raster) {
        self.s(label);
        self.u(u64::from(r.width));
        self.u(u64::from(r.height));
        self.hash(&r.rgb);
        self.end();
    }
    fn img(&mut self, label: &str, r: &Img) {
        self.s(label);
        self.u(r.w as u64);
        self.u(r.h as u64);
        self.hash(&r.data);
        self.end();
    }
    fn bounds(&mut self, b: &Bounds) {
        for v in [b.left, b.top, b.right, b.bottom] {
            self.f(v);
        }
    }
    fn corners(&mut self, c: &Corners) {
        for p in c {
            self.f(p.x);
            self.f(p.y);
        }
    }
    fn opt<T>(&mut self, v: Option<&T>, put: impl FnOnce(&mut Self, &T)) {
        match v {
            Some(v) => {
                self.b(true);
                put(self, v);
            }
            None => self.b(false),
        }
    }
    fn paper(&mut self, p: &Paper) {
        for v in p.color {
            self.f(v);
        }
        self.f(p.grain);
        self.bounds(&p.frame);
        self.opt(p.rim.as_ref(), |o, b| o.bounds(b));
        self.hash(&p.field);
        for fold in &p.folds {
            self.opt(fold.as_ref(), |o, f| o.hash(f));
        }
    }
    fn capture(&mut self, c: &Capture) {
        self.f(c.aspect);
        self.f(c.scale);
        self.bounds(&c.frame);
    }
    fn analysis(&mut self, a: &Analysis) {
        self.s("A");
        self.g(a.angle);
        self.g(a.shift);
        self.g(a.unrotated_shift);
        self.b(a.review);
        for v in a.paper {
            self.f(v);
        }
        self.b(a.ruled);
        self.f(a.aspect);
        self.end();
        self.s("S");
        self.opt(a.stock.as_ref(), |o, p| o.paper(p));
        self.end();
        self.s("I");
        self.opt(a.ink.as_ref(), |o, i| {
            o.f(i.black);
            o.f(i.bleed);
            o.f(i.pigment);
        });
        self.end();
        self.s("P");
        self.opt(a.print.as_ref(), |o, b| o.bounds(b));
        self.opt(a.bbox.as_ref(), |o, b| o.bounds(b));
        self.opt(a.capture.as_ref(), |o, c| o.capture(c));
        self.opt(a.corners.as_ref(), |o, c| o.corners(c));
        self.end();
    }
    fn registration(&mut self, r: &Registration) {
        self.s("R");
        self.b(r.valid);
        self.f(r.width);
        self.f(r.height);
        self.f(r.offset);
        self.b(r.photo);
        self.opt(r.size.as_ref(), |o, s| {
            o.f(s.0);
            o.f(s.1);
        });
        self.end();
    }
    fn sheet(&mut self, s: Option<&Sheet>) {
        self.s("H");
        self.opt(s, |o, s| {
            o.corners(&s.corners);
            o.bounds(&s.bounds);
            o.f(s.angle);
            o.capture(&s.capture);
        });
        self.end();
    }
}

fn style(k: u8) -> Style {
    match k % 4 {
        0 => Style::Text,
        1 => Style::Ruled,
        2 => Style::Illustration,
        _ => Style::Mixed,
    }
}

fn resample(k: u8) -> Resample {
    match k % 4 {
        0 => Resample::Bilinear,
        1 => Resample::Mitchell,
        2 => Resample::CatmullRom,
        _ => Resample::Lanczos3,
    }
}

fn spec(r: &mut In) -> Spec {
    let (w, h) = (r.u32(), r.u32());
    let skew = r.f64();
    let st = style(r.u8());
    let paper = r.rgb();
    let ink = r.u8();
    let shadow = r.f64();
    let stain = r.f64();
    let noise = r.f64();
    let bleed = r.f64();
    let desk = r.opt(|r| Desk { perspective: r.f64(), fill: r.f64() });
    let seed = r.u64();
    let mut s = Spec::new(w, h, st, seed);
    s.skew = skew;
    s.paper = paper;
    s.ink = ink;
    s.shadow = shadow;
    s.stain = stain;
    s.noise = noise;
    s.bleed = bleed;
    s.desk = desk;
    s
}

/// Una página: sintética (0) o bruta (1) con bytes, color liso, ruido o rectángulos.
fn page(r: &mut In, o: &mut Out) -> Raster {
    if r.u8() == 0 {
        let s = spec(r);
        let want_truth = r.flag();
        let p = generate(&s);
        o.s("g");
        o.f(p.angle);
        o.hash(&p.scan.rgb);
        o.hash(&p.truth.rgb);
        o.end();
        return if want_truth { p.truth } else { p.scan };
    }
    let (w, h) = (r.u32(), r.u32());
    let n = w as usize * h as usize * 3;
    let rgb = match r.u8() {
        0 => r.bytes(n).to_vec(),
        1 => {
            let c = r.rgb();
            (0..n).map(|i| c[i % 3]).collect()
        }
        2 => {
            let mut state = r.u64();
            (0..n)
                .map(|_| {
                    state = state.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
                    (state >> 56) as u8
                })
                .collect()
        }
        _ => {
            let bg = r.rgb();
            let mut rgb: Vec<u8> = (0..n).map(|i| bg[i % 3]).collect();
            for _ in 0..r.u32() {
                let (x0, y0, x1, y1) = (r.u32(), r.u32(), r.u32(), r.u32());
                let c = r.rgb();
                for y in y0..y1.min(h) {
                    for x in x0..x1.min(w) {
                        let i = (y as usize * w as usize + x as usize) * 3;
                        rgb[i..i + 3].copy_from_slice(&c);
                    }
                }
            }
            // Ruido determinista encima, para que no todo sea plano.
            let amount = u64::from(r.u8());
            let mut state = r.u64();
            if amount > 0 {
                for v in &mut rgb {
                    state = state.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
                    let d = ((state >> 40) % (2 * amount + 1)) as i64 - amount as i64;
                    *v = (i64::from(*v) + d).clamp(0, 255) as u8;
                }
            }
            rgb
        }
    };
    Raster { width: w, height: h, rgb }
}

fn options(r: &mut In) -> (Adjustments, Override, Settings) {
    let a = Adjustments {
        straighten: r.flag(),
        center: r.flag(),
        match_margins: r.flag(),
        clean: r.flag(),
        strength: r.f32(),
        show_through: r.flag(),
        sharpen: r.f32(),
        contrast: r.f32(),
        deyellow: r.f32(),
    };
    let m = Override { angle: r.opt(|r| r.f32()), shift: r.opt(|r| r.f32()) };
    let s = Settings { resample: resample(r.u8()), parabolic: r.flag(), measure_edge: r.u32(), threads: r.u32() as usize };
    (a, m, s)
}

/// Bytes reproducibles para los mapas de un análisis fabricado.
fn filled(n: usize, seed: u64, base: u8, spread: u8) -> Vec<u8> {
    let mut state = seed;
    (0..n)
        .map(|_| {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            base.wrapping_add(((state >> 56) as u8) % spread.max(1))
        })
        .collect()
}

fn analysis(r: &mut In) -> Analysis {
    let angle = r.f32();
    let shift = r.f32();
    let unrotated_shift = r.f32();
    let review = r.flag();
    let paper = [r.f64(), r.f64(), r.f64()];
    let stock = r.opt(|r| {
        let color = [r.f64(), r.f64(), r.f64()];
        let grain = r.f64();
        let frame = r.bounds();
        let rim = r.opt(|r| r.bounds());
        let field = filled(36 * 48 * 3, r.u64(), r.u8(), r.u8());
        let folds = [
            r.opt(|r| filled(192 * 72, r.u64(), r.u8(), r.u8())),
            r.opt(|r| filled(192 * 72, r.u64(), r.u8(), r.u8())),
        ];
        Paper { color, grain, frame, rim, field, folds }
    });
    let ink = r.opt(|r| Ink { black: r.f64(), bleed: r.f64(), pigment: r.f64() });
    let print = r.opt(|r| r.bounds());
    let bbox = r.opt(|r| r.bounds());
    let ruled = r.flag();
    let capture = r.opt(|r| Capture { aspect: r.f64(), scale: r.f64(), frame: r.bounds() });
    let corners = r.opt(|r| r.corners());
    let aspect = r.f64();
    Analysis { angle, shift, unrotated_shift, review, paper, stock, ink, print, bbox, ruled, capture, corners, aspect }
}

fn geometry_of(r: &mut In) -> Geometry {
    Geometry {
        width: r.u32() as usize,
        height: r.u32() as usize,
        sx: r.f64(),
        sy: r.f64(),
        dx: r.f64(),
        dy: r.f64(),
        angle: r.f64(),
    }
}

/// Las etapas sueltas de la medida sobre la copia reducida.
fn probe(o: &mut Out, page: &Raster, settings: &Settings) {
    let img = crate::reduce::reduce(
        &page.rgb,
        page.width as usize,
        page.height as usize,
        settings.measure_edge.max(1),
        crate::par::default_threads(),
    );
    o.img("reduced", &img);
    let s = paper::sample(&img, None);
    o.s("sample");
    for v in s.color {
        o.f(v);
    }
    o.f(s.grain);
    o.b(s.digital);
    o.hash(&s.luma);
    o.end();
    let white = crate::js::light(s.color[0], s.color[1], s.color[2]);
    o.s("describe");
    if img.w >= 150 && img.h >= 150 {
        let d = paper::describe(&img, &s.luma, s.color, s.grain);
        o.opt(d.as_ref(), |o, p| o.paper(p));
    }
    o.end();
    for digital in [true, false] {
        let found = sheet::find_sheet(&img, &s.luma, white, digital);
        o.sheet(found.as_ref());
        if let Some(sheet) = found {
            let corrected = projection::project(
                &img,
                Scene {
                    bounds: &sheet.bounds,
                    angle_deg: sheet.angle,
                    corners: &sheet.corners,
                    paper: s.color,
                    grain: Some(s.grain),
                    capture: digital,
                },
                Geometry {
                    width: img.w,
                    height: img.h,
                    sx: 1.0,
                    sy: 1.0,
                    dx: 0.0,
                    dy: 0.0,
                    angle: sheet.angle * crate::alignment::RADIANS,
                },
                None,
            );
            o.img("projected", &corrected);
            let photo = paper::photographed_paper(&corrected, &sheet.bounds);
            o.s("photo");
            o.opt(photo.as_ref(), |o, p| o.paper(p));
            o.end();
        }
    }
    if img.w.min(img.h) >= 340 {
        o.s("edges");
        let e = crate::distant::distant_edges(&img, &s.luma);
        o.opt(e.as_ref(), |o, e| {
            for side in [&e.left, &e.right, &e.top, &e.bottom] {
                o.f(side.m);
                o.f(side.b);
                o.f(side.start);
                o.f(side.end);
            }
        });
        o.end();
    }
}

fn pages_case(r: &mut In, o: &mut Out) {
    let count = r.u8() as usize;
    let pages: Vec<Raster> = (0..count).map(|_| page(r, o)).collect();
    let (adj, manual, settings) = options(r);
    let flags = r.u32();
    let strength = r.f64();
    let edge = r.u32();
    let mut analyses = Vec::new();
    for p in &pages {
        if flags & 1 != 0 && p.check().is_ok() {
            o.raster("reduce", &stages::reduce_page(p, edge).unwrap());
            probe(o, p, &settings);
        }
        match analyze_page_with(p, &settings) {
            Ok(a) => {
                o.analysis(&a);
                analyses.push(a);
            }
            Err(e) => {
                o.s("E ");
                o.s(&e.to_string());
                o.end();
            }
        }
        std::io::stdout().write_all(std::mem::take(&mut o.0).as_bytes()).unwrap();
    }
    if analyses.len() != pages.len() {
        return;
    }
    let sizes: Vec<(u32, u32)> = pages.iter().map(|p| (p.width, p.height)).collect();
    let layouts = register(&analyses, &sizes);
    for l in &layouts {
        o.registration(l);
    }
    for (i, p) in pages.iter().enumerate() {
        let a = &analyses[i];
        if flags & 2 != 0 {
            let clean = stages::clean_page(p, a, strength).unwrap();
            o.raster("clean", &clean);
            o.raster("tone", &stages::tone_page(&clean, a, &adj).unwrap());
            o.raster("whole", &stages::finish_scan_whole(p, a, &adj).unwrap());
        }
        if flags & 4 != 0 {
            let p2 = restore_with(p, a, &adj, &manual, layouts.get(i), &settings).unwrap();
            o.raster("restore", &p2);
        }
        if flags & 8 != 0 {
            o.raster("page", &restore_page_with(p, &adj, &manual, &settings).unwrap());
        }
        std::io::stdout().write_all(std::mem::take(&mut o.0).as_bytes()).unwrap();
    }
}

/// Proyección, muestreo y limpieza con parámetros arbitrarios sobre una página cualquiera.
fn geometry_case(r: &mut In, o: &mut Out) {
    let p = page(r, o);
    let img = Img::from_rgb(p.width as usize, p.height as usize, &p.rgb);
    let bounds = r.bounds();
    let angle_deg = r.f64();
    let corners = r.corners();
    let color = [r.f64(), r.f64(), r.f64()];
    let grain = r.opt(|r| r.f64());
    let capture = r.flag();
    let geometry = geometry_of(r);
    let region = r.opt(|r| Region { x: r.f64(), y: r.f64(), page_width: r.f64(), page_height: r.f64() });
    let scene = Scene { bounds: &bounds, angle_deg, corners: &corners, paper: color, grain, capture };
    let out = projection::project(&img, scene, geometry, region);
    o.img("project", &out);
    let kind = resample(r.u8());
    let warp = Warp { width: geometry.width, height: geometry.height, sx: geometry.sx, sy: geometry.sy, dx: geometry.dx, dy: geometry.dy, angle: geometry.angle };
    let backdrop = Backdrop::new(color, grain);
    let sampler = Sampler::new(&img, warp, kind, &backdrop);
    let mut canvas = Img::new(geometry.width, geometry.height);
    for y in 0..geometry.height {
        let stride = geometry.width * 4;
        sampler.row(y, &mut canvas.data[y * stride..(y + 1) * stride]);
    }
    o.img("warp", &canvas);
    let a = analysis(r);
    let strength = r.f64();
    let photo = crate::clean::clean_photo_params(&geometry);
    for region in [None, region, Some(photo)] {
        let mut c = img.clone();
        crate::clean::clean_scan(&mut c, &a, region, strength);
        o.img("cleaned", &c);
    }
    let (adj, manual, _) = options(r);
    let pos = crate::restoration::position(&a, &adj, &manual);
    o.s("position");
    o.f(pos.angle);
    o.f(pos.shift);
    o.f(pos.fit);
    o.end();
    for resample in [Resample::Bilinear, kind] {
        let layout = r.opt(|r| Registration {
            valid: r.flag(),
            width: r.f64(),
            height: r.f64(),
            offset: r.f64(),
            size: r.opt(|r| (r.f64(), r.f64())),
            photo: r.flag(),
        });
        let composed = crate::restoration::compose(
            &img,
            &a,
            &adj,
            &manual,
            layout.as_ref(),
            &crate::restoration::RenderOptions { resample, threads: crate::par::default_threads() },
        );
        o.img("compose", &composed);
    }
    let ink = crate::tone::ink_profile(&img, color, &bounds);
    o.s("ink");
    o.f(ink.black);
    o.f(ink.bleed);
    o.f(ink.pigment);
    o.end();
}

fn register_case(r: &mut In, o: &mut Out) {
    let n = r.u32() as usize;
    let pages: Vec<Analysis> = (0..n).map(|_| analysis(r)).collect();
    let m = r.u32() as usize;
    let sizes: Vec<(u32, u32)> = (0..m).map(|_| (r.u32(), r.u32())).collect();
    for l in register(&pages, &sizes) {
        o.registration(&l);
    }
}

fn numbers_case(r: &mut In, o: &mut Out) {
    let n = r.u32();
    for _ in 0..n {
        let x = r.f64();
        o.s("n");
        o.f(crate::js::fixed2(x));
        o.f(crate::js::round(x));
        o.u(u64::from(crate::js::clamped(x)));
        o.u(u64::from(crate::js::wrap8(x)));
        o.f(crate::js::clamp(x));
        o.f(crate::js::jmin(x, 1.0));
        o.f(crate::js::jmax(x, -0.0));
        o.end();
    }
}

pub fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args[1] == "bench" {
        return bench(&args[2..]);
    }
    let data = std::fs::read(&args[1]).unwrap();
    let mut all = In { data: &data, at: 0 };
    let count = all.u32();
    let stdout = std::io::stdout();
    let mut o = Out(String::new());
    for case in 0..count {
        let len = all.u32() as usize;
        let mut r = In { data: all.bytes(len), at: 0 };
        writeln!(o.0, "case {case}").unwrap();
        match r.u8() {
            1 => numbers_case(&mut r, &mut o),
            2 => pages_case(&mut r, &mut o),
            3 => register_case(&mut r, &mut o),
            _ => geometry_case(&mut r, &mut o),
        }
        stdout.lock().write_all(std::mem::take(&mut o.0).as_bytes()).unwrap();
        stdout.lock().flush().unwrap();
    }
}

/// `bench ETAPA ANCHO ALTO VUELTAS`: mide y restaura una página sintética, para contar instrucciones.
fn bench(args: &[String]) {
    let stage = args[0].as_str();
    let w: u32 = args[1].parse().unwrap();
    let h: u32 = args[2].parse().unwrap();
    let rounds: usize = args[3].parse().unwrap();
    let mut spec = Spec::new(w, h, Style::Mixed, 21);
    spec.skew = 2.7;
    spec.shadow = 0.5;
    spec.stain = 0.5;
    spec.noise = 3.0;
    spec.bleed = 0.1;
    if stage.starts_with("desk") {
        spec.desk = Some(Desk { perspective: 0.2, fill: 0.84 });
    }
    let page = generate(&spec).scan;
    let settings = Settings::default();
    let options = Adjustments { contrast: 20.0, deyellow: 30.0, ..Adjustments::default() };
    let mut sum = 0u64;
    let analysis = analyze_page_with(&page, &settings).unwrap();
    for _ in 0..rounds {
        match stage {
            "generate" => sum = sum.wrapping_add(u64::from(generate(&spec).scan.rgb[0])),
            "analyze" | "desk-analyze" => {
                let a = analyze_page_with(&page, &settings).unwrap();
                sum = sum.wrapping_add(u64::from(a.angle.to_bits()));
            }
            _ => {
                let out = restore_with(&page, &analysis, &options, &Override::default(), None, &settings).unwrap();
                sum = sum.wrapping_add(u64::from(out.rgb[out.rgb.len() / 2]));
            }
        }
    }
    println!("{sum}");
}
