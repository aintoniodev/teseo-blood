//! `referencia-trama` necesita llegar a lo privado de la trama: se copia `src` tal cual a `OUT_DIR`, con `lib.rs`
//! como raíz y `src/trama.rs` colgado de `render::fast::hatch`. Nada más se toca.
use std::fs;
use std::path::Path;

fn copy(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            if entry.file_name() != "bin" {
                copy(&entry.path(), &target);
            }
        } else {
            fs::copy(entry.path(), target).unwrap();
        }
    }
}

fn append(file: &Path, more: &str) {
    let mut source = fs::read_to_string(file).unwrap();
    source.push_str(more);
    fs::write(file, source).unwrap();
}

fn main() {
    let teseo = std::env::var("TESEO_RAIZ").unwrap_or_else(|_| "/tmp/teseo-blood/rust-nuevo".to_string());
    let teseo = Path::new(&teseo);
    let out = std::env::var("OUT_DIR").unwrap();
    let out = Path::new(&out);
    let manifest = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let tree = out.join("tree");
    let _ = fs::remove_dir_all(&tree);
    copy(&teseo.join("src"), &tree);
    copy(&teseo.join("assets"), &out.join("assets"));

    let library = fs::read_to_string(tree.join("lib.rs")).unwrap();
    let mut root: String = library
        .lines()
        .filter(|line| !line.starts_with("//!") && !line.starts_with("#!"))
        .map(|line| format!("{line}\n"))
        .collect();
    root.push_str("pub fn trama_main() {\n    render::trama_main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    let top = if tree.join("render/mod.rs").exists() { tree.join("render/mod.rs") } else { tree.join("render.rs") };
    append(&top, "pub(crate) fn trama_main() {\n    fast::hatch::trama_compare::main()\n}\n");
    let hatch = tree.join("render/fast/hatch");
    let dump = format!("{manifest}/../referencia/src/dump.rs");
    append(
        &hatch.join("mod.rs"),
        &format!("#[path = \"{manifest}/src/trama.rs\"]\npub(crate) mod trama_compare;\n#[path = \"{dump}\"]\npub(crate) mod trama_dump;\n"),
    );
    // El dibujo por franjas es privado de `fast`.
    append(&hatch.join("fast.rs"), "pub(super) fn trama_fallback(hatch: &Hatch) -> Image {\n    fallback::render_fast(hatch)\n}\n");

    println!("cargo:rerun-if-changed={}/src", teseo.display());
    println!("cargo:rerun-if-env-changed=TESEO_RAIZ");
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed={dump}");
    println!("cargo:rerun-if-changed=build.rs");
}
