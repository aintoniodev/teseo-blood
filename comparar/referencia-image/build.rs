//! `referencia-image` necesita llegar a lo privado de Teseo: se copia `src` tal cual a `OUT_DIR`, con `lib.rs` como
//! raíz y `src/image.rs` colgado de `content`, que es donde se ven sus módulos hermanos.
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
    root.push_str("pub fn image_main() {\n    content::image_compare::main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    let content = tree.join("content.rs");
    let mut source = fs::read_to_string(&content).unwrap();
    source.push_str(&format!(
        "#[path = \"{manifest}/src/image.rs\"]\npub(crate) mod image_compare;\n"
    ));
    fs::write(content, source).unwrap();

    println!("cargo:rerun-if-changed={TESEO}/src");
    println!("cargo:rerun-if-changed=src/image.rs");
    println!("cargo:rerun-if-changed=build.rs");
}
