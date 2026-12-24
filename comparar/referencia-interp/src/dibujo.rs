//! `referencia-interp CASOS dibujo`: la misma salida que `comparar dibujo CASOS`.
use std::io::Write;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;

use crate::content::{build_scene, build_scene_for};
use crate::document::Document;
use crate::error::Error;
use crate::pages::PageTree;
use crate::render::{self, Mode, Options};
use crate::view::View;

fn sum(rgb: &[u8]) -> u64 {
    rgb.iter().fold(0xcbf29ce484222325, |h, &x| (h ^ u64::from(x)).wrapping_mul(0x100000001b3))
}

fn page(tree: &PageTree, doc: &Document, number: u32, side: u32, mode: Mode, folder: &str) -> Result<String, Error> {
    let page = tree.page(doc, number)?;
    let view = View::new(&page, side);
    let scene = if mode == Mode::Fast { build_scene_for(doc, &page, &view)? } else { build_scene(doc, &page)? };
    let image = render::render(&scene, &view, &Options { mode })?;
    let mut o = format!("{} {} {}", image.width, image.height, sum(&image.rgb));
    for line in scene.warnings() {
        o += &format!(" ! {line}");
    }
    if !folder.is_empty() {
        crate::image::write_ppm(&Path::new(folder).join(format!("{number}.ppm")), &image)?;
    }
    Ok(o)
}

fn case(line: &str) {
    let f: Vec<&str> = line.split('\t').collect();
    let samples = f[2].parse().unwrap();
    let mode = if samples == 0 { Mode::Fast } else { Mode::Exact { samples, seed: f[3].parse().unwrap() } };
    let doc = match Document::open(Path::new(f[0])) {
        Ok(doc) => doc,
        Err(e) => return println!("open E {e}"),
    };
    let tree = match PageTree::open(&doc) {
        Ok(tree) => tree,
        Err(e) => return println!("tree E {e}"),
    };
    for number in f[4].split(' ').map(|n| n.parse::<u32>().unwrap()).filter(|&n| n <= tree.len()) {
        let run = catch_unwind(AssertUnwindSafe(|| page(&tree, &doc, number, f[1].parse().unwrap(), mode, f[5])));
        match run {
            Ok(Ok(text)) => println!("p {number} {text}"),
            Ok(Err(e)) => println!("p {number} E {e}"),
            Err(_) => println!("p {number} PANIC"),
        }
        std::io::stdout().flush().unwrap();
    }
}

pub fn main(text: &str) {
    for (k, line) in text.lines().filter(|l| !l.is_empty()).enumerate() {
        println!("# {k}");
        case(line);
    }
}
