//! `referencia-acel1` necesita llegar a lo privado de las aceleraciones: se copia `src` tal cual a `OUT_DIR`, con `lib.rs`
//! como raíz y `src/acel1.rs` colgado de `render::fast`. Nada más se toca.
use std::fs;
use std::path::Path;

const TESEO: &str = "/tmp/teseo-blood/rust-nuevo";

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
    let out = std::env::var("OUT_DIR").unwrap();
    let out = Path::new(&out);
    let manifest = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let tree = out.join("tree");
    let _ = fs::remove_dir_all(&tree);
    copy(&Path::new(TESEO).join("src"), &tree);
    copy(&Path::new(TESEO).join("assets"), &out.join("assets"));

    let library = fs::read_to_string(tree.join("lib.rs")).unwrap();
    let mut root: String = library
        .lines()
        .filter(|line| !line.starts_with("//!") && !line.starts_with("#!"))
        .map(|line| format!("{line}\n"))
        .collect();
    root.push_str("pub fn acel1_main() {\n    render::acel1_main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    let top = if tree.join("render/mod.rs").exists() { tree.join("render/mod.rs") } else { tree.join("render.rs") };
    append(&top, "pub(crate) fn acel1_main() {\n    fast::acel1_compare::main()\n}\n");
    // `Builder` lo importa `content.rs` sin publicarlo.
    let content = tree.join("content.rs");
    let source = fs::read_to_string(&content).unwrap().replace("\nuse builder::Builder;", "\npub(crate) use builder::Builder;");
    fs::write(&content, source).unwrap();

    let fast = tree.join("render/fast.rs");
    let dump = format!("{manifest}/../referencia/src/dump.rs");
    append(
        &fast,
        &format!("#[path = \"{manifest}/src/acel1.rs\"]\npub(crate) mod acel1_compare;\n#[path = \"{dump}\"]\npub(crate) mod acel1_dump;\n"),
    );

    println!("cargo:rerun-if-changed={TESEO}/src");
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed={dump}");
    println!("cargo:rerun-if-changed=build.rs");
}
