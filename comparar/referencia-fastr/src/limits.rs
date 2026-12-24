//! Escenas en los topes del reparto, que las generadas casi nunca tocan: demasiadas celdas, demasiadas operaciones,
//! demasiado anidamiento, índices de celda enormes y errores que salen al dibujar en bandas distintas.

use super::gen_scene::Case;
use crate::geom::{Matrix, Rect};
use crate::scene::*;
use crate::shading::{MeshVertex, Shading, ShadingKind};
use crate::view::View;

pub const COUNT: u32 = 60;

struct Maker {
    scene: Scene,
    plain: StateId,
    paint: PaintId,
}

impl Maker {
    fn fill(&mut self, r: Rect, paint: PaintId, state: StateId) -> Op {
        let mut b = PathBuilder::new();
        b.rect(r);
        let path = self.scene.add_path(b.finish());
        Op::Fill { path, to_node: MatrixId(0), rule: FillRule::NonZero, paint, state }
    }

    fn node(&mut self, group: Option<Group>, ops: Vec<Op>) -> NodeId {
        self.scene.add_node(Node { bbox: None, group, ops })
    }

    fn child(&self, node: NodeId) -> Op {
        Op::Child { node, to_node: MatrixId(0), state: self.plain }
    }

    /// Un relleno de `r` con las celdas `cell`, de caja `bbox` y paso `step`.
    fn tiled(&mut self, r: Rect, cell: NodeId, bbox: Rect, step: f64) -> Op {
        let t = self.scene.add_tiling(Tiling { cell, to_node: Matrix::identity(), bbox, x_step: step, y_step: step });
        let paint = self.scene.add_paint(Paint::Tiling(t));
        self.fill(r, paint, self.plain)
    }

    /// Una celda lisa de lado `side` con `count` rellenos.
    fn cell(&mut self, side: f64, count: usize) -> NodeId {
        let op = self.fill(Rect::new(0.0, 0.0, side, side), self.paint, self.plain);
        self.node(None, vec![op; count])
    }
}

pub fn case(n: u32) -> Case {
    let (kind, v) = (n % 10, (n / 10) as usize);
    let mut scene = Scene::new();
    let plain = scene.add_state(State::default());
    let paint = scene.add_paint(Paint::Rgb([0.2, 0.5, 0.7]));
    let mut m = Maker { scene, plain, paint };
    let page = Rect::new(0.0, 0.0, 100.0, 300.0);
    let square = Rect::new(0.0, 0.0, 100.0, 100.0);
    let ops = match kind {
        // El tope de 100 000 celdas está entre 316 y 317 por lado.
        0 => {
            let step = 100.0 / [300.5, 315.5, 316.5, 317.5, 1000.0, 1e6][v];
            let cell = m.cell(step * 0.5, 1);
            vec![m.tiled(square, cell, Rect::new(0.0, 0.0, step * 0.5, step * 0.5), step)]
        }
        // Cada nivel dobla las operaciones; de 26 en adelante pasan de 50 millones, y con 70 desbordan.
        1 => {
            let mut node = m.cell(50.0, 1);
            for _ in 0..[3, 10, 26, 27, 40, 70][v] {
                let ops = vec![m.child(node); 2];
                node = m.node(Some(Group { isolated: true, knockout: false }), ops);
            }
            vec![m.child(node)]
        }
        // 300 niveles es el tope.
        2 => {
            let mut node = m.cell(50.0, 1);
            for i in 0..[296, 297, 298, 299, 300, 305][v] {
                let ops = vec![m.child(node)];
                node = m.node((i % 7 == 0).then_some(Group { isolated: i % 2 == 0, knockout: false }), ops);
            }
            vec![m.child(node)]
        }
        // Índices de celda cerca y lejos de 2^53.
        3 => {
            let (at, step) = [(1e10, 1e-7), (9e15, 1.0), (9.1e15, 1.0), (-9.1e15, 1.0), (1e6, 1.0), (-4e15, 0.5)][v];
            let cell = m.cell(1.0, 1);
            vec![m.tiled(square, cell, Rect::new(at, at, at + step, at + step), step)]
        }
        4 => {
            let (at, step) = [(1e300, 1e-300), (0.0, 1e-320), (0.0, 1e-300), (1e308, 1.0), (0.0, -1e-310), (0.0, 1e300)][v];
            let cell = m.cell(1.0, 1);
            vec![m.tiled(square, cell, Rect::new(at, at, at + 1.0, at + 1.0), step)]
        }
        // Operaciones de más por las celdas: 40 000 × 1251 pasa por poco de 50 millones.
        5 => {
            let (step, count) = [(20.0, 3000), (0.5, 2000), (2.0, 1200), (0.5, 1251), (0.4, 900), (25.0, 10)][v];
            let cell = m.cell(step, count);
            vec![m.tiled(square, cell, Rect::new(0.0, 0.0, step, step), step)]
        }
        // El tope de celdas suma todos los mosaicos de la página.
        6 => {
            let step = 100.0 / [200.5, 220.5, 224.5, 230.5, 150.5, 100.5][v];
            let cell = m.cell(step * 0.5, 1);
            let bbox = Rect::new(0.0, 0.0, step * 0.5, step * 0.5);
            vec![m.tiled(square, cell, bbox, step), m.tiled(square, cell, bbox, step)]
        }
        // Un mosaico dentro de una celda: el tope solo se ve al dibujar.
        7 => {
            let step = [1.0, 0.2, 0.05, 0.01, 0.001, 1e-20][v];
            let inner = m.cell(step * 0.5, 1);
            let op = m.tiled(Rect::new(0.0, 0.0, 40.0, 40.0), inner, Rect::new(0.0, 0.0, step * 0.5, step * 0.5), step);
            let cell = m.node(None, vec![op]);
            vec![m.tiled(page, cell, Rect::new(0.0, 0.0, 40.0, 40.0), 45.0)]
        }
        // Dos errores distintos, arriba y abajo: sale el de la banda más alta, con los hilos que haya.
        8 => {
            let blended = m.scene.add_state(State { blend: Blend::Multiply, ..State::default() });
            let op = m.fill(Rect::new(0.0, 0.0, 9.0, 9.0), m.paint, blended);
            let mixed = m.node(None, vec![op]);
            let tiny = m.cell(1e-4, 1);
            let op = m.tiled(Rect::new(0.0, 0.0, 9.0, 9.0), tiny, Rect::new(0.0, 0.0, 1e-4, 1e-4), 1e-4);
            let small = m.node(None, vec![op]);
            let bbox = Rect::new(0.0, 0.0, 9.0, 9.0);
            let (low, high) = [(200.0, 0.0), (0.0, 200.0), (100.0, 104.0), (104.0, 100.0), (290.0, 160.0), (15.0, 17.0)][v];
            let row = |y: f64| Rect::new(0.0, y, 100.0, y + 9.0);
            vec![m.tiled(row(low), mixed, bbox, 10.0), m.tiled(row(high), small, bbox, 10.0)]
        }
        // Mallas sin las filas, las columnas o los vértices que dicen.
        _ => {
            let (columns, rows, count) = [(1, 2, 2), (2, 1, 2), (2, 2, 3), (3, 2, 7), (2, 2, 4), (0, 0, 0)][v];
            let corner = |i: usize| MeshVertex { x: (i % 2) as f32 * 90.0, y: (i / 2) as f32 * 80.0, color: [i as u8 * 60, 90, 200] };
            let kind = ShadingKind::LatticeMesh { columns, rows, vertices: (0..count).map(corner).collect::<Vec<_>>().into() };
            let shading = m.scene.add_shading(Shading { kind, background: None, bbox: None });
            // Detrás de un relleno, para que la aceleración de mallas no la coja.
            vec![m.fill(square, m.paint, m.plain), Op::Shade { shading, to_node: MatrixId(0), state: m.plain }]
        }
    };
    let root = m.scene.root.index();
    m.scene.nodes[root].ops = ops;
    Case { scene: m.scene, view: View { width: 100, height: 300, page_to_pixel: Matrix::identity() }, samples: 1, seed: 0 }
}
