//! Copia las fuentes de los sombreados a `OUT_DIR` para volcar lo que no es público (el almacén compacto, el diezmado).
//! Las fuentes no se tocan: solo cambian las rutas `crate::` que en `teseo` son otras y se añaden sondas al final.
use std::path::PathBuf;

pub fn main(src: &str) {
    let src = PathBuf::from(src);
    let out = PathBuf::from(std::env::var("OUT_DIR").unwrap());
    let dir = out.join("shading");
    std::fs::create_dir_all(&dir).unwrap();
    let files = [
        ("shading.rs", "mod.rs", "probe_shading.rs"),
        ("shading/axial.rs", "axial.rs", ""),
        ("shading/color.rs", "color.rs", ""),
        ("shading/ramp.rs", "ramp.rs", ""),
        ("shading/compact.rs", "compact.rs", "probe_compact.rs"),
        ("shading/freeform.rs", "freeform.rs", ""),
        ("shading/span_code.rs", "span_code.rs", ""),
        ("shading/tessellate.rs", "tessellate.rs", ""),
        ("shading/thin.rs", "thin.rs", ""),
        ("shading/vertices.rs", "vertices.rs", ""),
    ];
    println!("cargo:rerun-if-changed=build.rs");
    for (from, to, probe) in files {
        let path = src.join(from);
        println!("cargo:rerun-if-changed={}", path.display());
        let mut text = std::fs::read_to_string(&path)
            .unwrap()
            .replace("crate::flate::clear_pools();", "")
            .replace("crate::flate::", "teseo::flate::")
            .replace("crate::filters::", "teseo::filters::")
            .replace("crate::sys::", "teseo::sys::");
        if !probe.is_empty() {
            println!("cargo:rerun-if-changed=src/{probe}");
            text.push_str(&std::fs::read_to_string(PathBuf::from("src").join(probe)).unwrap());
        }
        std::fs::write(dir.join(to), text).unwrap();
    }
    let module = format!("#[path = {:?}]\n#[allow(dead_code, unused_imports)]\npub mod shading_tree;\n", dir.join("mod.rs"));
    std::fs::write(out.join("shading_tree.rs"), module).unwrap();
}
