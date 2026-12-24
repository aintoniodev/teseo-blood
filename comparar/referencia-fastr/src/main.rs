//! Raíz de `referencia-fastr`: el árbol de Teseo que deja `build.rs`. Los casos están en `cases.rs`.
#![allow(dead_code, unused_imports)]
include!(concat!(env!("OUT_DIR"), "/tree/root.rs"));

fn main() {
    fastr_main()
}
