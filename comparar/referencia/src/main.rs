//! La misma salida que `comparar`, sacada de la versión en Rust. Los reales van como bits.
use std::io::Write;
use teseo::error::Error;
use teseo::geom::{Matrix, Point, Rect};
use teseo::syntax::{Lexer, Obj, Token};

#[path = "/tmp/teseo-blood/rust-nuevo/src/digits.rs"]
mod digits;

mod brotli;
mod cli;
mod pliegoes;
mod crypt;
#[path = "flate.rs"]
mod flate_cases;
#[path = "filters.rs"]
mod filters_cases;
// `shading` sale de una copia que hace `build.rs`, para llegar a lo que no es público.
include!(concat!(env!("OUT_DIR"), "/shading_tree.rs"));
#[path = "shading.rs"]
mod shading_cases;
// El trazo necesita fuentes privadas: `build.rs` las copia con un volcado añadido.
#[allow(dead_code, unused_imports)]
mod exact_mirror {
    include!(concat!(env!("OUT_DIR"), "/exact_mirror.rs"));
}
// `scene` incluye las fuentes de la escena y del aplanado para llegar a lo que no es público.
#[path = "scene.rs"]
mod scene_cases;
// Dentro de un módulo con ruta, para que `scene.rs` encuentre sus submódulos en `scene/`.
#[path = "/tmp/teseo-blood/rust-nuevo/src"]
#[allow(dead_code, unused_imports)]
mod scene_tree {
    pub mod scene;
}
use scene_tree::scene;
#[path = "/tmp/teseo-blood/rust-nuevo/src/render/exact/geometry/path.rs"]
#[allow(dead_code)]
mod flat;
mod geom {
    pub use teseo::geom::*;
}
// La nombra `fonts/truetype.rs`, que se incluye desde su fuente en `charstrings.rs`.
#[allow(dead_code, unused_imports)]
mod font {
    include!(concat!(env!("OUT_DIR"), "/font_rs.rs"));
}
mod shading {
    pub use teseo::shading::*;
}
mod soft_mask {
    pub use teseo::soft_mask::*;
}
mod source {
    pub use teseo::source::*;
}
#[path = "/tmp/teseo-blood/rust-nuevo/src/content"]
mod content {
    pub mod deferred {
        pub use teseo::content::deferred::*;
    }
    #[allow(dead_code)]
    pub mod lexer;
    #[allow(dead_code)]
    pub mod operands;
    #[allow(dead_code)]
    pub mod inline;
    /// Solo se ve desde `content`.
    pub fn past_end(rest: &[u8]) -> usize {
        inline::past_end(rest)
    }
    pub mod interp {
        include!(concat!(env!("OUT_DIR"), "/known_operator.rs"));
    }
}
#[path = "content.rs"]
mod content_cases;
#[path = "document.rs"]
mod document_cases;
mod jbig2;
mod kernels;
mod charstrings;
#[path = "inflate.rs"]
mod inflate_cases;
mod dump;
mod exactr;
mod raster;
// El rasterizador con acumulador, la caché y el trazo rápido, desde sus fuentes: hacen falta sus campos.
#[path = "/tmp/teseo-blood/rust-nuevo/src/render"]
#[allow(dead_code, unused_imports)]
mod render {
    pub mod fast {
        pub mod accum;
        pub mod coverage;
        pub mod coverage_cache;
        pub mod flatten;
        pub mod stroke;
        // Con `include!` para que la ruta salga del manifiesto y no del árbol de Teseo.
        pub mod driver {
            include!(concat!(env!("CARGO_MANIFEST_DIR"), "/src/accum.rs"));
        }
    }
}
// `jpx` es privado en Teseo y sus pruebas lo nombran como `crate::jpx`.
#[path = "/tmp/teseo-blood/rust-nuevo/src/jpx/mod.rs"]
#[allow(dead_code, unused_imports)]
mod jpx;
#[path = "jpx.rs"]
mod jpx_cases;
mod pdffonts;
mod texto;
mod platform;
mod visor;
// `kernels` incluye `sys.rs` para llegar a `metal`, y aquel nombra `crate::pauses`.
#[path = "/tmp/teseo-blood/rust-nuevo/src/pauses.rs"]
mod pauses;

// `function` incluye el árbol entero para llegar al analizador y a `bend_bound`, que no son públicos.
#[path = "/tmp/teseo-blood/rust-nuevo/src"]
#[allow(dead_code, unused_imports)]
mod src_tree {
    pub mod color;
    pub mod function;
}
// `function` y los sombreados nombran `crate::color`, con su `cmyk`, que no es público.
use src_tree::{color, function};
#[path = "function.rs"]
mod function_cases;
mod document {
    pub use teseo::document::*;
}
#[path = "/tmp/teseo-blood/rust-nuevo/src/sys.rs"]
#[allow(dead_code, unused_imports)]
mod sys;
mod jpeg;

// `crypt` incluye fuentes de Teseo que nombran `crate::error`, `crate::syntax` y `crate::filters`.
mod error {
    pub use teseo::error::*;
}
// Sus `for_each_row` y `decode_mmr` no son públicos: se incluyen las fuentes en un módulo que se llama como allí.
#[path = "/tmp/teseo-blood/rust-nuevo/src/filters"]
#[allow(dead_code, unused_imports)]
mod filters {
    pub use teseo::filters::*;

    pub mod ccitt;
    pub mod predictor;
    pub mod rows;

    fn integer(parms: &teseo::syntax::Dict, key: &[u8], default: i64) -> Result<i64, teseo::error::Error> {
        match parms.get(key) {
            None | Some(teseo::syntax::Obj::Null) => Ok(default),
            Some(value) => value
                .as_i64()
                .ok_or_else(|| teseo::error::Error::Invalid("parámetro de filtro no entero".into())),
        }
    }
}
mod syntax {
    pub use teseo::syntax::*;
}
// `filters` incluye `predictor.rs`, que arrastra el predictor paralelo: lo llama `inflate-image`.
mod flate {
    pub use teseo::flate::*;
}
// La nombran `jpx` y el predictor.
mod pool {
    pub use teseo::pool::*;
    // No es público en Teseo. La referencia va en un hilo: da la misma salida.
    pub fn for_each_job<T: Send>(jobs: Vec<T>, f: impl Fn(T) + Sync) {
        jobs.into_iter().for_each(f)
    }
    pub fn thread_count() -> usize {
        std::env::var("TESEO_THREADS").ok().and_then(|t| t.trim().parse().ok()).unwrap_or(1)
    }
}

fn hex(o: &mut Vec<u8>, xs: &[u8]) {
    for x in xs {
        write!(o, "{x:02x}").unwrap();
    }
}

fn dump(o: &mut Vec<u8>, x: &Obj) {
    match x {
        Obj::Null => o.push(b'n'),
        Obj::Bool(b) => o.push(if *b { b't' } else { b'f' }),
        Obj::Int(i) => write!(o, "i{i}").unwrap(),
        Obj::Real(r) => write!(o, "r{}", r.to_bits()).unwrap(),
        Obj::Str(s) => {
            o.push(b's');
            hex(o, s);
        }
        Obj::Name(s) => {
            o.push(b'/');
            hex(o, s);
        }
        Obj::Array(xs) => {
            o.push(b'[');
            for e in xs.iter() {
                dump(o, e);
                o.push(b' ');
            }
            o.push(b']');
        }
        Obj::Dict(d) => {
            o.push(b'<');
            for (k, v) in d.iter() {
                hex(o, k);
                o.push(b'=');
                dump(o, v);
                o.push(b' ');
            }
            o.push(b'>');
        }
        Obj::Ref(r) => write!(o, "R{}.{}", r.num, r.r#gen).unwrap(),
        Obj::Stream(_) => {}
    }
}

fn token(o: &mut Vec<u8>, t: &Token) {
    match t {
        Token::Null => o.push(b'n'),
        Token::Bool(b) => o.push(if *b { b't' } else { b'f' }),
        Token::Int(i) => write!(o, "i{i}").unwrap(),
        Token::Real(r) => write!(o, "r{}", r.to_bits()).unwrap(),
        Token::Str(s) => {
            o.push(b's');
            hex(o, s);
        }
        Token::Name(s) => {
            o.push(b'/');
            hex(o, s);
        }
        Token::ArrayStart => o.push(b'['),
        Token::ArrayEnd => o.push(b']'),
        Token::DictStart => o.push(b'<'),
        Token::DictEnd => o.push(b'>'),
        Token::Keyword(s) => {
            o.push(b'k');
            hex(o, s);
        }
        Token::Eof => o.push(b'.'),
    }
}

fn end(o: &mut Vec<u8>, e: Option<Error>, pos: usize) {
    if let Some(e) = e {
        write!(o, "E {e}").unwrap();
    }
    writeln!(o, " @{pos}").unwrap();
}

/// En un diccionario ancho, lo que da cada clave buscada y una que no está.
fn lookups(o: &mut Vec<u8>, d: &teseo::syntax::Dict) {
    if d.iter().count() <= 32 {
        return;
    }
    o.extend(b" g");
    for (k, _) in d.iter() {
        match d.get(k) {
            Some(v) => dump(o, v),
            None => o.push(b'?'),
        }
    }
    if d.get(b"no esta").is_none() {
        o.push(b'.');
    }
}

fn objects(o: &mut Vec<u8>, f: &[u8]) {
    for i in 0..f.len().saturating_sub(4) {
        if &f[i..i + 4] == b" obj" {
            let mut lx = Lexer::new(f, i + 4);
            let r = lx.parse_object();
            if let Ok(x) = &r {
                dump(o, x);
                if let Obj::Dict(d) = x {
                    lookups(o, d);
                }
            }
            end(o, r.err(), lx.pos());
        }
    }
}

/// Todas las piezas del archivo; tras un error se sigue en el byte siguiente a su comienzo.
fn tokens(o: &mut Vec<u8>, f: &[u8]) {
    let mut at = 0;
    loop {
        let mut lx = Lexer::new(f, at);
        let r = lx.next();
        let eof = matches!(r, Ok(Token::Eof));
        if let Ok(t) = &r {
            token(o, t);
        }
        at = lx.pos().max(at + 1);
        end(o, r.err(), lx.pos());
        if eof {
            break;
        }
    }
}

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }

    /// Mezcla valores corrientes, extremos y bits al azar.
    fn real(&mut self) -> f64 {
        let k = self.next();
        let small = ((k >> 8) % 2_000_001) as f64 / 1000.0 - 1000.0;
        match k % 16 {
            0 => 0.0,
            1 => -0.0,
            2 => f64::NAN,
            3 => f64::INFINITY,
            4 => f64::NEG_INFINITY,
            5 => f64::from_bits(self.next()),
            6 => 1e-300 * small,
            7 => 1e300 * small,
            8 => 1.0,
            _ => small,
        }
    }

    fn finite(&mut self) -> f64 {
        ((self.next() >> 8) % 2_000_001) as f64 / 1000.0 - 1000.0
    }
}

/// Los bits, con un solo NaN: el signo y la carga de un NaN no llegan a la salida de Teseo.
fn real(o: &mut Vec<u8>, x: f64) {
    if x.is_nan() {
        o.extend(b" nan");
    } else {
        write!(o, " {}", x.to_bits()).unwrap();
    }
}

fn rect(o: &mut Vec<u8>, r: &Rect) {
    for x in [r.x0(), r.y0(), r.x1(), r.y1(), r.width(), r.height()] {
        real(o, x);
    }
}

fn matrix(o: &mut Vec<u8>, m: &Matrix) {
    for x in [m.a, m.b, m.c, m.d, m.e, m.f] {
        real(o, x);
    }
}

fn geom(o: &mut Vec<u8>, n: u64) {
    let mut g = Rng(88172645463325252);
    for i in 0..n {
        let v: Vec<f64> = (0..18).map(|_| if i % 2 == 0 { g.real() } else { g.finite() }).collect();
        let m = Matrix::new(v[0], v[1], v[2], v[3], v[4], v[5]);
        let k = Matrix::new(v[6], v[7], v[8], v[9], v[10], v[11]);
        let a = Rect::new(v[12], v[13], v[14], v[15]);
        let b = Rect::from_points(Point::new(v[16], v[17]), Point::new(v[2], v[5]));
        let p = Point::new(v[16], v[17]);
        matrix(o, &m.then(k));
        match m.invert() {
            Some(x) => matrix(o, &x),
            None => o.extend(b" -"),
        }
        real(o, m.determinant());
        rect(o, &a);
        rect(o, &a.transform_bbox(&m));
        rect(o, &a.union(&b));
        match a.intersect(&b) {
            Some(x) => rect(o, &x),
            None => o.extend(b" -"),
        }
        write!(o, " {}", a.contains(p) as u8).unwrap();
        for q in [m.apply(p), m.apply_vector(p), p + m.apply(p), p - m.apply(p), p * v[0]] {
            real(o, q.x);
            real(o, q.y);
        }
        o.push(b'\n');
    }
}

/// Palabras de 8 bytes con cifras al principio y cualquier cosa después.
fn cifras(o: &mut Vec<u8>, n: u64) {
    let mut g = Rng(88172645463325252);
    for _ in 0..n {
        let (d, junk, len) = (g.next(), g.next(), g.next() % 9);
        let mut w = junk.to_le_bytes();
        for (i, x) in w.iter_mut().enumerate().take(len as usize) {
            *x = b'0' + (d.to_le_bytes()[i] % 10);
        }
        match digits::swar_digits(&w) {
            Some((v, l)) => writeln!(o, "{v} {l}").unwrap(),
            None => o.extend(b"-\n"),
        }
    }
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let mut o = Vec::new();
    match a[0].as_str() {
        "sintaxis" => {
            let f = std::fs::read(&a[1]).unwrap();
            objects(&mut o, &f);
            tokens(&mut o, &f);
        }
        "geom" => geom(&mut o, a[1].parse().unwrap()),
        "cifras" => cifras(&mut o, a[1].parse().unwrap()),
        "brotli" => return brotli::cases(&a[1]),
        "cli" => return cli::cases(&a[1]),
        "pliegoes" => return pliegoes::cases(&a[1]),
        "visor" => return visor::cases(&a[1]),
        "kernels" => return kernels::cases(&a[1]),
        "document" => return document_cases::cases(&a[1]),
        "function" => return function_cases::cases(&a[1]),
        "function-extract" => return function_cases::extract(&a[1], &a[2..]),
        "content" => return content_cases::cases(&a[1]),
        "stroke" => return exact_mirror::driver::run(&std::fs::read(&a[1]).unwrap()),
        "stroke-dump" => exact_mirror::driver::dump(&mut o, &a[1..]),
        "shading" => return shading_cases::cases(&a[1]),
        "shading-list" => return shading_cases::list(&a[1..]),
        "pageindex" => {
            let other = std::env::current_exe().unwrap().with_file_name("referencia-pages");
            let status = std::process::Command::new(other).arg(&a[1]).status().unwrap();
            std::process::exit(status.code().unwrap_or(101))
        }
        "raster" => return raster::cases(&a[1]),
        "raster-bench" => return raster::bench(&a[1], a[2].parse().unwrap()),
        "raster-paths" => raster::paths(&mut o, a[1].parse().unwrap(), &a[2..]),
        "raster-killer" => raster::killer(&mut o, a[1] == "1", a[2].parse().unwrap()),
        "image" => {
            let other = std::env::current_exe().unwrap().with_file_name("referencia-image");
            let status = std::process::Command::new(other).arg(&a[1]).status().unwrap();
            std::process::exit(status.code().unwrap_or(101))
        }
        "acel1" => {
            let other = std::env::current_exe().unwrap().with_file_name("referencia-acel1");
            let status = std::process::Command::new(other).args(&a[1..]).status().unwrap();
            std::process::exit(status.code().unwrap_or(101))
        }
        "pliego" => {
            let other = std::env::current_exe().unwrap().with_file_name("referencia-pliego");
            let status = std::process::Command::new(other).arg(&a[1]).status().unwrap();
            std::process::exit(status.code().unwrap_or(101))
        }
        "charstrings" => return charstrings::cases(&a[1]),
        "inflate" => return inflate_cases::cases(&a[1]),
        "inflate-image" => return inflate_cases::images(&a[1]),
        "inflate-bench" => return inflate_cases::bench(&a[1..]),
        "pdffonts" => return pdffonts::cases(&a[1]),
        "texto" => texto::cases(&a[1]),
        "accum" => return render::fast::driver::cases(&a[1]),
        "accum-bench" => return render::fast::driver::bench(&a[1], a[2].parse().unwrap()),
        "accum-paths" => render::fast::driver::paths(&mut o, a[1].parse().unwrap(), &a[2..]),
        "exactr" => return exactr::cases(&a[1], &a[2]),
        "jbig2" => return jbig2::cases(&a[1]),
        "jbig2-tablas" => return jbig2::tables(&a[1]),
        "jpx" => return jpx_cases::cases(&a[1]),
        "platform" => return platform::cases(&a[1]),
        "filters" => return filters_cases::run(&a[1]),
        "jpeg" => return jpeg::cases(&a[1]),
        "jpeg-idct" => jpeg::idct_blocks(&mut o, a[1].parse().unwrap()),
        "jpeg-color" => jpeg::color(&mut o),
        "scene" => scene_cases::run(&mut o, &std::fs::read(&a[1]).unwrap()),
        "scene-dump" => scene_cases::dump(&mut o, &a[1..]),
        "flate" => flate_cases::run(&mut o, &std::fs::read(&a[1]).unwrap()),
        "crypt" => crypt::run(&mut o, &std::fs::read(&a[1]).unwrap()),
        other => panic!("modo desconocido: {other}"),
    }
    std::io::stdout().write_all(&o).unwrap();
}
