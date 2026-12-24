//! `referencia-restos` necesita llegar a lo privado de Teseo: se copia `src` tal cual a `OUT_DIR`, con `lib.rs` como
//! raíz y `src/restos.rs` colgado de `render::fast`, que es donde se ven sus módulos hermanos.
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

fn main() {
    // Fuera del repositorio (una copia de `blood/`), `TESEO_RAIZ` dice dónde está.
    let teseo = std::env::var("TESEO_RAIZ").unwrap_or_else(|_| "/tmp/teseo-blood/rust-nuevo".into());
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
    root.push_str("pub fn restos_main() {\n    render::fast::compare::main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    // El módulo privado `render::fast` gana un hijo, que ve a sus hermanos.
    let fast = tree.join("render/fast.rs");
    let mut source = fs::read_to_string(&fast).unwrap();
    source.push_str(&format!("#[path = \"{manifest}/src/restos.rs\"]\npub(crate) mod compare;\n"));
    fs::write(fast, source).unwrap();

    println!("cargo:rerun-if-changed={}/src", teseo.display());
    println!("cargo:rerun-if-env-changed=TESEO_RAIZ");
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed=build.rs");
}
