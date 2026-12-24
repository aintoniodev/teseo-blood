//! Raíz de `referencia-trama`: el árbol de Teseo que deja `build.rs`.
#![allow(dead_code, unused_imports)]
extern crate self as teseo;
include!(concat!(env!("OUT_DIR"), "/tree/root.rs"));

fn main() {
    trama_main()
}
