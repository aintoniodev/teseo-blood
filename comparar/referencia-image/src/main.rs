//! Raíz de `referencia-image`: el árbol de Teseo que deja `build.rs`.
#![allow(dead_code, unused_imports)]
include!(concat!(env!("OUT_DIR"), "/tree/root.rs"));

fn main() {
    image_main()
}
