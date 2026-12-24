//! Raíz de `referencia-batch`: el árbol de Teseo que deja `build.rs`.
#![allow(dead_code, unused_imports)]
include!(concat!(env!("OUT_DIR"), "/tree/root.rs"));

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [mode, path] if mode == "rounds" => rounds_main(path),
        _ => batch_main(),
    }
}
