//! El visor manejado con un guion de sucesos, como `comparar/visor.blood`.
use std::io::Write as _;
use std::sync::Arc;

#[allow(dead_code, unused_imports, clippy::all)]
pub mod tree {
    include!(concat!(env!("OUT_DIR"), "/visor_tree.rs"));
}
use tree::loader;
use tree::viewer::{Status, Viewer};

pub const FNV_START: u64 = 0xcbf29ce484222325;

pub fn fnv(h: u64, v: u64) -> u64 {
    (h ^ v).wrapping_mul(0x100000001b3)
}

fn hash(pixels: &[u32]) -> u64 {
    pixels.iter().fold(FNV_START, |h, &p| fnv(h, p as u64))
}

fn new_viewer(win: (u32, u32), sf: f64) -> Viewer {
    Viewer::new(Arc::new(|| {}), win, sf)
}

pub fn cases(from: &str) {
    let text = std::fs::read_to_string(from).unwrap();
    let mut viewer = new_viewer((800, 600), 1.0);
    let mut pixels = vec![0u32; 800 * 600];
    let mut first = (1.0, 1.0);
    let out = std::io::stdout();
    for line in text.split_terminator('\n') {
        let mut out = out.lock();
        let mut words = line.split(' ').filter(|w| !w.is_empty());
        let op = words.next().unwrap_or("");
        let args: Vec<&str> = words.collect();
        let f = |i: usize| args.get(i).and_then(|v| v.parse::<f64>().ok()).unwrap_or(0.0);
        let u = |i: usize| args.get(i).and_then(|v| v.parse::<u32>().ok()).unwrap_or(0);
        writeln!(out, "{line}").unwrap();
        match op {
            "new" => {
                let (w, h) = (u(0), u(1));
                viewer = new_viewer((w, h), f(2));
                pixels = vec![0u32; w as usize * h as usize];
            }
            "open" => match loader::open(std::path::Path::new(args[0])) {
                Ok(loaded) => {
                    first = loaded.first_size;
                    if let Some(tile) = &loaded.preview {
                        writeln!(out, "preview w={} h={} px={}", tile.width, tile.height, hash(&tile.pixels)).unwrap();
                    }
                    viewer.open(loaded.doc, loaded.first_size, loaded.preview);
                }
                Err(message) => {
                    writeln!(out, "E {message}").unwrap();
                    viewer.set_status(Status::Failed(String::new()));
                }
            },
            "layout" => {
                if let Some(doc) = viewer.document() {
                    if let Some(layout) = loader::exact_layout(&doc, first) {
                        viewer.set_layout(layout);
                    }
                }
            }
            "resize" => {
                let (w, h) = (u(0), u(1));
                viewer.resize((w, h), f(2));
                pixels = vec![0u32; w as usize * h as usize];
            }
            "scroll" => viewer.scroll(f(0), f(1)),
            "screens" => viewer.scroll_screens(f(0)),
            "home" => viewer.scroll_to_start(),
            "end" => viewer.scroll_to_end(),
            "page" => viewer.goto_page(u(0)),
            "zoom" => viewer.zoom_by(f(0)),
            "fit" => viewer.zoom_fit(),
            "cursor" => viewer.set_cursor(f(0), f(1)),
            "goto" => viewer.goto_start(),
            "gpush" => args.first().unwrap_or(&"").chars().for_each(|c| viewer.goto_push(c)),
            "gpop" => viewer.goto_pop(),
            "gcancel" => viewer.goto_cancel(),
            "gcommit" => viewer.goto_commit(),
            "sopen" => viewer.search_open(),
            "sclose" => viewer.search_close(),
            "type" => viewer.search_push(line.split_once(' ').map_or("", |(_, rest)| rest)),
            "spop" => viewer.search_pop(),
            "snext" => viewer.search_step(true),
            "sprev" => viewer.search_step(false),
            _ => {}
        }
        let frame = viewer.probe_settle(&mut pixels);
        let mut state = String::from("S");
        viewer.probe(&mut state);
        write!(out, "{state} drawn={}", frame.drawn).unwrap();
        writeln!(out, " cached={} fb={}", viewer.cache_bytes(), hash(&pixels)).unwrap();
        if op == "shot" {
            writeln!(out, "F {}", pixels.len() * 4).unwrap();
            for p in &pixels {
                out.write_all(&p.to_le_bytes()).unwrap();
            }
            writeln!(out).unwrap();
        }
        out.flush().unwrap();
    }
}
