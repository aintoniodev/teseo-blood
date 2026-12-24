//! Raíz de `referencia-pliego`: el motor de Pliego que deja `build.rs`.
#![allow(dead_code, unused_imports)]
include!(concat!(env!("OUT_DIR"), "/tree/root.rs"));

fn main() {
    compare::main()
}
