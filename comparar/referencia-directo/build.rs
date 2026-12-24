//! `referencia-directo` necesita llegar a lo privado de Teseo: se copia `src` tal cual a `OUT_DIR`, con `lib.rs` como raíz y
//! `src/directo.rs` colgado de `content::parallel::direct`, que es donde se ven sus módulos hermanos.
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

fn append(path: &Path, text: &str) {
    let mut source = fs::read_to_string(path).unwrap();
    source.push_str(text);
    fs::write(path, source).unwrap();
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
    root.push_str("pub fn directo_main() {\n    content::directo_main()\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();
    append(&tree.join("content.rs"), "pub(crate) fn directo_main() {\n    parallel::directo_main()\n}\n");
    append(&tree.join("content/parallel/mod.rs"), "pub(crate) fn directo_main() {\n    direct::compare::main()\n}\n");
    append(&tree.join("content/parallel/direct/mod.rs"), &format!("#[path = \"{manifest}/src/directo.rs\"]\npub(crate) mod compare;\n"));

    // El estado de la sesión solo se ve desde dentro: se apunta justo antes de entregar cada bloque.
    let deliver = tree.join("content/parallel/direct/deliver.rs");
    let source = fs::read_to_string(&deliver).unwrap();
    let mark = "        let open = OpenPath {";
    assert_eq!(source.matches(mark).count(), 1);
    fs::write(deliver, source.replace(mark, &format!("        super::compare::note_state(self.res, &self.session);\n{mark}"))).unwrap();
    let session = tree.join("content/parallel/direct/session.rs");
    let source = fs::read_to_string(&session).unwrap();
    assert_eq!(source.matches("    saved: Vec<GraphicsState>,\n    pub(super) path:").count(), 1);
    fs::write(session, source.replace("    saved: Vec<GraphicsState>,\n    pub(super) path:", "    pub(super) saved: Vec<GraphicsState>,\n    pub(super) path:")).unwrap();

    let builder = tree.join("content/builder.rs");
    let source = fs::read_to_string(&builder).unwrap();
    fs::write(builder, source.replace("    fn load_content_chunks(", "    pub(crate) fn load_content_chunks(")).unwrap();

    println!("cargo:rerun-if-changed={teseo}/src");
    println!("cargo:rerun-if-changed=src/directo.rs");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-env-changed=TESEO_RAIZ");
}
