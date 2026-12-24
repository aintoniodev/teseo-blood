//! Raíz de `referencia-directo`: el árbol de Teseo que deja `build.rs`.
#![allow(dead_code, unused_imports)]
include!(concat!(env!("OUT_DIR"), "/tree/root.rs"));

fn main() {
    directo_main()
}
