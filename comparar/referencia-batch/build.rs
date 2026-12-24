//! `referencia-batch` necesita llegar a lo privado del motor por lotes: se copia `src` tal cual a `OUT_DIR`, con
//! `lib.rs` como raíz y `src/batch.rs` colgado de `function::batch`. A los módulos con campos privados se les añade al
//! final el volcado de sus tipos (`src/*.in`); lo demás no se toca.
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
    root.push_str("pub fn batch_main() {\n    function::batch_main()\n}\n");
    root.push_str("pub fn rounds_main(path: &str) {\n    function::rounds_main(path)\n}\n");
    fs::write(tree.join("root.rs"), root).unwrap();

    append(&tree.join("function.rs"), "pub(crate) fn batch_main() {\n    batch::batch_compare::main()\n}\n");
    append(&tree.join("function.rs"), "pub(crate) fn rounds_main(path: &str) {\n    rounds::rounds_compare::main(path)\n}\n");
    append(&tree.join("function/rounds.rs"), &format!("#[path = \"{manifest}/src/rounds.rs\"]\npub(crate) mod rounds_compare;\n"));
    let batch = tree.join("function/batch");
    append(&batch.join("mod.rs"), &format!("#[path = \"{manifest}/src/batch.rs\"]\npub(crate) mod batch_compare;\n"));
    for name in ["trap", "trap_cycle", "iterate"] {
        let more = fs::read_to_string(format!("{manifest}/src/{name}.rs.in")).unwrap();
        append(&batch.join(format!("{name}.rs")), &more);
    }

    // Lo privado que mira `batch_compare`.
    append(
        &tree.join("function/straight.rs"),
        "impl Straight {\n    pub(crate) fn probe_shape(&self) -> [usize; 4] {\n        [self.registers, self.code.len(), self.exit.len(), self.tail.len()]\n    }\n    pub(crate) fn probe_table(&self) -> bool {\n        self.table.get().is_some()\n    }\n}\n",
    );
    append(
        &tree.join("function/rounds.rs"),
        "impl Rounds {\n    pub(crate) fn probe_table(&self) -> bool {\n        self.states.get().is_some()\n    }\n}\n",
    );

    println!("cargo:rerun-if-changed={TESEO}/src");
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed=build.rs");
}
