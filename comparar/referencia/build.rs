//! Saca de las fuentes de Teseo lo que no se alcanza desde fuera: `font.rs`, cuyo analizador es privado, para
//! compilarlo junto al volcado, e `is_known_operator`, que vive en `interp.rs`.
use std::{env, fs, path::Path};

const SRC: &str = "/tmp/teseo-blood/rust-nuevo/src";

mod build_platform;
mod build_shading;
mod build_stroke;
mod build_visor;

fn main() {
    build_platform::main(SRC);
    build_shading::main(SRC);
    build_stroke::main(SRC);
    build_visor::main(SRC);
    let out = env::var("OUT_DIR").unwrap();
    let read = |name: &str| {
        println!("cargo::rerun-if-changed={SRC}/{name}");
        fs::read_to_string(format!("{SRC}/{name}")).unwrap()
    };
    // Sin los comentarios de módulo, que `include!` no admite, y con la ruta del recurso entera.
    let font: String = read("font.rs")
        .lines()
        .filter(|l| !l.starts_with("//!"))
        .map(|l| format!("{}\n", l.replace("\"../assets/", &format!("\"{SRC}/../assets/"))))
        .collect();
    fs::write(Path::new(&out).join("font_rs.rs"), font).unwrap();
    let interp = read("content/interp.rs");
    let start = interp.find("pub(crate) fn is_known_operator").unwrap();
    let length = interp[start..].find("\n}\n").unwrap() + 3;
    fs::write(Path::new(&out).join("known_operator.rs"), &interp[start..start + length]).unwrap();

    // `standard.rs` entero, con sus dependencias cambiadas por las de `charstrings.rs` y su volcado al final.
    let standard: String = read("fonts/standard.rs")
        .lines()
        .filter(|l| !l.starts_with("//!"))
        .map(|l| {
            let l = l
                .replace("use crate::content::resources::{as_integer, as_number, get_optional};", "use super::stubs::{as_integer, as_number, get_optional};")
                .replace("use crate::document::Document;", "use super::stubs::Document;")
                .replace("\"../../assets/", &format!("\"{SRC}/../assets/"));
            format!("{l}\n")
        })
        .collect();
    println!("cargo::rerun-if-changed=src/standard_dump.rs.in");
    let dump = fs::read_to_string("src/standard_dump.rs.in").unwrap();
    fs::write(Path::new(&out).join("standard_rs.rs"), standard + &dump).unwrap();
    // `load::Encoding`, tal cual.
    let load = read("fonts/load.rs");
    let start = load.find("/// Un código de `/Differences`").unwrap();
    let end = load.find("/// Un nombre que no existe (`/NULL`)").unwrap();
    fs::write(Path::new(&out).join("load_encoding.rs"), &load[start..end]).unwrap();
}
