//! Las parejas de mallas plegadas de `fast/mesh/tests.rs`, con las mismas cuentas: `fold 0..29` son sus treinta casos y
//! `fold 30` la malla que no cubre la página. `fold` dice además si el camino general cumple con el modo exacto la
//! tolerancia de esas pruebas, que Rust solo comprueba con su aceleración.

use super::gen_scene::Case;
use crate::geom::{Matrix, Rect};
use crate::image::Image;
use crate::render::{self, Mode, Options};
use crate::scene::*;
use crate::shading::{MeshVertex, Shading, ShadingKind};
use crate::view::View;

struct Rng(u64);

impl Rng {
    fn unit(&mut self) -> f64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        (x >> 11) as f64 / (1u64 << 53) as f64
    }

    fn range(&mut self, lo: f64, hi: f64) -> f64 {
        lo + (hi - lo) * self.unit()
    }
}

fn folded(rng: &mut Rng, cols: u32, rows: u32, area: Rect, phase: f64, fold: f64) -> Vec<MeshVertex> {
    let mut out = Vec::new();
    let jitter = rng.range(0.01, 0.08);
    for j in 0..rows {
        let v = f64::from(j) / f64::from(rows - 1);
        for i in 0..cols {
            let u = f64::from(i) / f64::from(cols - 1);
            let dx = 0.35 * (v * 6.3 + u * 4.1 + phase).sin() + 0.22 * (u * 11.0 + phase).sin() * (v * 7.0).cos();
            let dy = 0.35 * (u * 5.7 - v * 3.9 + phase).cos() + 0.22 * (v * 10.0 + phase).sin() * (u * 8.0).cos();
            let px = u + fold * dx + rng.range(-jitter, jitter);
            let py = v + fold * dy + rng.range(-jitter, jitter);
            let q = |t: f64| (t.clamp(0.0, 1.0) * 255.0).round() as u8;
            out.push(MeshVertex {
                x: (area.x0() + px * area.width()) as f32,
                y: (area.y0() + py * area.height()) as f32,
                color: [
                    q(0.5 + 0.5 * (u * 9.0 + v * 5.0 + phase).sin()),
                    q(0.5 + 0.5 * (u * 4.0 - v * 8.0 + 2.0 * phase).cos()),
                    q(0.5 + 0.5 * (u * 7.0 * v + phase * 3.0).sin()),
                ],
            });
        }
    }
    out
}

pub fn case(wanted: u32) -> Case {
    let (cols, rows, first, second, blend, fill_alpha, masked, seed);
    if wanted == 30 {
        let mut rng = Rng(42);
        let area = Rect::new(2.0, 3.0, 11.0, 14.0);
        (cols, rows, blend, fill_alpha, masked, seed) = (3, 3, Blend::Hue, 0.8, true, 55);
        first = folded(&mut rng, 3, 3, area, 0.4, 0.15);
        second = folded(&mut rng, 3, 3, area, 1.7, 0.15);
    } else {
        let mut rng = Rng(0x5eed_1234);
        let area = Rect::new(-2.0, -2.0, 26.0, 26.0);
        let mut pair = |n: u32| {
            let (cols, rows) = (5 + n % 4, 4 + (n / 3) % 4);
            let first = folded(&mut rng, cols, rows, area, 0.3 + n as f64 * 0.7, 0.55);
            (cols, rows, first, folded(&mut rng, cols, rows, area, 1.9 + n as f64 * 0.4, 0.55))
        };
        for n in 0..wanted {
            pair(n);
        }
        (cols, rows, first, second) = pair(wanted);
        blend = if wanted & 1 != 0 { Blend::Hue } else { Blend::Normal };
        fill_alpha = if wanted & 2 != 0 { 0.68 } else { 1.0 };
        (masked, seed) = (wanted & 4 != 0, 7000 + wanted);
    }
    let mut scene = Scene::new();
    let mut mesh = |vertices: Vec<MeshVertex>| {
        scene.add_shading(Shading {
            kind: ShadingKind::LatticeMesh { columns: cols, rows, vertices: vertices.into() },
            background: None,
            bbox: None,
        })
    };
    let (below, above) = (mesh(first), mesh(second));
    let base = scene.add_state(State::default());
    let shade = |shading, state| Op::Shade { shading, to_node: MatrixId(0), state };
    let soft_mask = masked.then(|| SoftMask {
        params: None,
        node: scene.add_node(Node { bbox: None, group: None, ops: vec![shade(below, base)] }),
        to_node: Matrix::identity(),
    });
    let over = scene.add_state(State { blend, fill_alpha, soft_mask, ..State::default() });
    let root = scene.root.index();
    scene.nodes[root].ops = vec![shade(below, base), shade(above, over)];
    Case { scene, view: View { width: 24, height: 24, page_to_pixel: Matrix::identity() }, samples: 64, seed }
}

/// Media de un nivel y percentil 99 de ocho, como piden las pruebas.
pub fn close(case: &Case, general: &Image) -> bool {
    let mode = Mode::Exact { samples: case.samples, seed: case.seed };
    let exact = render::render(&case.scene, &case.view, &Options { mode }).unwrap();
    let mut gaps: Vec<u32> = general.rgb.iter().zip(&exact.rgb).map(|(a, b)| u32::from(a.abs_diff(*b))).collect();
    gaps.sort_unstable();
    f64::from(gaps.iter().sum::<u32>()) / gaps.len() as f64 <= 1.0 && gaps[gaps.len() * 99 / 100] <= 8
}
