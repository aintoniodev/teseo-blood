//! Raíz de `referencia-restos`: el árbol de Teseo que deja `build.rs`. Los casos están en `restos.rs`.
#![allow(dead_code, unused_imports)]
include!(concat!(env!("OUT_DIR"), "/tree/root.rs"));

fn main() {
    restos_main()
}
