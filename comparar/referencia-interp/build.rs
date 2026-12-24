//! `referencia-interp` necesita llegar a lo privado de Teseo: se copia `src` tal cual a `OUT_DIR`, con `lib.rs` como
//! raíz y `src/interp.rs` colgado de `content`.
use std::fs;
use std::path::Path;

/// La raíz del repositorio; `TESEO_RAIZ` la cambia cuando `blood/` está copiado fuera de él.
fn root() -> String {
    std::env::var("TESEO_RAIZ").unwrap_or_else(|_| "/tmp/teseo-blood/rust-nuevo".into())
}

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
    let teseo = root();
    let out = std::env::var("OUT_DIR").unwrap();
    let out = Path::new(&out);
    let manifest = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    let tree = out.join("tree");
    let _ = fs::remove_dir_all(&tree);
    copy(&Path::new(&teseo).join("src"), &tree);
    copy(&Path::new(&teseo).join("assets"), &out.join("assets"));

    let library = fs::read_to_string(tree.join("lib.rs")).unwrap();
    let mut root: String = library
        .lines()
        .filter(|line| !line.starts_with("//!") && !line.starts_with("#!"))
        .map(|line| format!("{line}\n"))
        .collect();
    root.push_str("pub fn interp_main() {\n    content::interp_compare::main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    let content = tree.join("content.rs");
    let mut source = fs::read_to_string(&content).unwrap();
    source.push_str(&format!(
        "#[path = \"{manifest}/src/interp.rs\"]\npub(crate) mod interp_compare;\n\
         #[path = \"{manifest}/src/dibujo.rs\"]\nmod dibujo_compare;\n"
    ));
    fs::write(content, source).unwrap();

    // El predictor de una imagen Flate se compara por lo que hace con una fila.
    let predictor = tree.join("filters/predictor.rs");
    let source = fs::read_to_string(&predictor).unwrap();
    fs::write(predictor, source.replace("pub(super) fn", "pub(crate) fn")).unwrap();

    println!("cargo:rerun-if-changed={teseo}/src");
    println!("cargo:rerun-if-changed=src/interp.rs");
    println!("cargo:rerun-if-changed=src/dibujo.rs");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-env-changed=TESEO_RAIZ");
}
