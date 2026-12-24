//! `referencia-batch CASOS`: el motor por lotes, por dentro. `comparar batch CASOS` escribe lo mismo en Blood.
//!
//! El archivo son casos `[clase u8][n u32][carga]`:
//!
//! - `P`: `[opciones u8][puntos u32][nv u32][valores f64][nd u32][pares][nr u32][pares][programa]`. Salen el programa
//!   compilado entero, los reconocimientos y los colores con todas las optimizaciones y con cada una apagada.
//! - `R`: `[opciones u8][puntos u32][muestras u32][píxeles u32][nv u32][valores f64][nd u32][pares][nr u32][pares]
//!   [n u32][programa][otro programa]`. El motor entero, como lo usa el dibujo (`Function::batch`): por dónde va, los
//!   colores, las celdas de la tabla, compartirla con la del otro programa, calcularla y los colores con ella.
//!   Opciones: 1 calcula las tablas, 2 `batch_fast`.
//! - `C`: `[factor_x][factor_y][umbral][n u32]` y `n` veces `[cx][cy][zx][zy]`. Salen los certificados de ciclo.
use std::fmt::Write as _;
use std::io::Write as _;

use super::compile::{self, Compiled, IrNode, IrOp, LoopBody, Operand, Options, OuterOp, Ty};
use super::trap::Trap;
use super::trap_cycle::{find_cycle, fixed_point_cycle};
use super::{BatchFunction, eval};
use crate::function::{Function, Op};

struct Rd<'a> {
    b: &'a [u8],
    at: usize,
}

impl<'a> Rd<'a> {
    fn take(&mut self, n: usize) -> &'a [u8] {
        self.at += n;
        &self.b[self.at - n..self.at]
    }
    fn u8(&mut self) -> u8 {
        self.take(1)[0]
    }
    fn u32(&mut self) -> usize {
        u32::from_le_bytes(self.take(4).try_into().unwrap()) as usize
    }
    fn f64(&mut self) -> f64 {
        f64::from_bits(u64::from_le_bytes(self.take(8).try_into().unwrap()))
    }
    fn f64s(&mut self) -> Vec<f64> {
        let n = self.u32();
        (0..n).map(|_| self.f64()).collect()
    }
    fn pairs(&mut self) -> Vec<[f64; 2]> {
        let n = self.u32();
        (0..n).map(|_| [self.f64(), self.f64()]).collect()
    }
    fn rest(&mut self) -> &'a [u8] {
        let n = self.b.len() - self.at;
        self.take(n)
    }
}

fn operand(op: Operand) -> String {
    match op {
        Operand::Slot(i) => format!(" s{i}"),
        Operand::Node(i) => format!(" n{i}"),
    }
}

fn op_text(op: &IrOp) -> String {
    match *op {
        IrOp::ConstInt(v) => format!(" i{v}"),
        IrOp::ConstReal(v) => format!(" r{}", v.to_bits()),
        IrOp::ConstBool(v) => format!(" b{}", v as u8),
        IrOp::Unary(o, a) => format!(" u{}{}", o as u8, operand(a)),
        IrOp::Binary(o, a, b) => format!(" d{}{}{}", o as u8, operand(a), operand(b)),
        IrOp::Fused { outer, inner, inner_a, inner_b, other, inner_left } => format!(
            " f{},{},{}{}{}{}",
            outer as u8, inner as u8, inner_left as u8, operand(inner_a), operand(inner_b), operand(other)
        ),
        IrOp::Fused3 { outer, mid, inner, x, y, mid_other, outer_other } => format!(
            " g{},{},{}{}{}{}{}",
            outer as u8, mid as u8, inner as u8, operand(x), operand(y), operand(mid_other), operand(outer_other)
        ),
        IrOp::Select { cond, then_v, else_v } => format!(" ?{}{}{}", operand(cond), operand(then_v), operand(else_v)),
    }
}

fn guard_text(guard: Option<Operand>) -> String {
    guard.map_or(" -".into(), operand)
}

fn node_text(n: &IrNode) -> String {
    format!("\n t{}{}{} {}", n.ty as u8, op_text(&n.op), guard_text(n.guard), n.can_error as u8)
}

fn types_text(types: &[Ty]) -> String {
    types.iter().map(|&t| char::from(b'0' + t as u8)).collect()
}

fn list<T: std::fmt::Display>(xs: &[T]) -> String {
    xs.iter().map(|x| format!(" {x}")).collect()
}

fn body_text(b: &LoopBody) -> String {
    let mut out = format!(" x{} {}\n o", b.count, types_text(&b.input_types));
    for &o in &b.outputs {
        out.push_str(&operand(o));
    }
    out.push_str("\n fijo");
    out.push_str(&guard_text(b.fixed_cond));
    for &o in &b.continue_outputs {
        out.push_str(&operand(o));
    }
    write!(out, "\n hace{}", list(&b.exec_nodes)).unwrap();
    if let Some(c) = &b.cycle {
        write!(out, "\n ciclo{}", list(&c.q_slots)).unwrap();
        for c in &c.counters {
            write!(out, " {}+{}", c.slot, c.delta).unwrap();
        }
    }
    write!(out, "\n m{}", b.mandelbrot as u8).unwrap();
    if let Some(t) = &b.trap {
        write!(out, "\n trampa{}", t.text()).unwrap();
    }
    for n in &b.nodes {
        out.push_str(&node_text(n));
    }
    if let Some(k) = &b.kernel {
        write!(out, "\n nucleo{}", k.text()).unwrap();
    }
    out
}

fn compiled_text(c: &Compiled) -> String {
    let mut out = format!("C {} {} {} v{}", c.inputs, c.outputs, eval::chunk_len(c), types_text(&c.vars));
    for op in &c.ops {
        match op {
            OuterOp::Node { dest, op, guard } => write!(out, "\nN{dest}{}{}", op_text(op), guard_text(*guard)).unwrap(),
            OuterOp::Loop { dest, input_vars, body } => {
                write!(out, "\nL{dest}{}{}", list(input_vars), body_text(body)).unwrap()
            }
            OuterOp::Trapped { dest, input_vars, plan } => {
                write!(out, "\nT{dest}{}{}", list(input_vars), plan.text()).unwrap()
            }
        }
    }
    write!(out, "\nS{}\n", list(&c.output_vars)).unwrap();
    write!(out, "escape {} caro {}", c.is_escape_iteration() as u8, c.is_costly() as u8).unwrap();
    if let Some(m) = &c.mandelbrot {
        write!(out, " plan {} {}", m.threshold, m.scale.to_bits()).unwrap();
        for v in m.offsets {
            write!(out, " {}", v.to_bits()).unwrap();
        }
        for (lo, hi) in m.domain.iter().chain(&m.range) {
            write!(out, " {},{}", lo.to_bits(), hi.to_bits()).unwrap();
        }
    }
    out.push('\n');
    out
}

fn fnv(text: &[u8]) -> u64 {
    text.iter().fold(0xcbf2_9ce4_8422_2325, |h, &b| (h ^ u64::from(b)).wrapping_mul(0x100_0000_01b3))
}

/// El texto, o su longitud y su hash si es muy largo.
fn put(out: &mut String, text: &str) {
    if text.len() <= 40_000 {
        out.push_str(text);
    } else {
        // Las dos últimas líneas llevan los reconocimientos.
        let tail = text.trim_end().rfind('\n').unwrap() + 1;
        writeln!(out, "largo {} {}", text.len(), fnv(text.as_bytes())).unwrap();
        out.push_str(&text[tail..]);
    }
}

fn color_text(c: &Option<[f32; 3]>) -> String {
    match c {
        None => " -".into(),
        Some(v) => v.iter().map(|x| format!(" {}", x.to_bits())).collect(),
    }
}

fn put_colors(out: &mut String, colors: &[Option<[f32; 3]>]) {
    for (i, part) in colors.chunks(64).enumerate() {
        let text: String = part.iter().map(color_text).collect();
        if i < 2 {
            writeln!(out, "={text}").unwrap();
        } else {
            writeln!(out, "={}", fnv(text.as_bytes())).unwrap();
        }
    }
    let none = colors.iter().filter(|c| c.is_none()).count();
    writeln!(out, "sin color {none} de {}", colors.len()).unwrap();
}

/// Coordenadas de los puntos: recorren `values` a pasos distintos por entrada.
fn coordinates(values: &[f64], points: usize, inputs: usize) -> Vec<f64> {
    let len = values.len();
    let mut flat = Vec::with_capacity(points * inputs);
    for p in 0..points {
        for i in 0..inputs {
            flat.push(values[(p * (i + 1) + i * 7 + p / len) % len]);
        }
    }
    flat
}

fn options(which: usize) -> Options {
    let mut o = Options::default();
    match which {
        1 => o.symbolic = false,
        2 => o.rolling = false,
        3 => o.fixed_point = false,
        4 => o.cycles = false,
        5 => o.fuse = false,
        _ => {}
    }
    o
}

fn program(out: &mut String, r: &mut Rd) {
    let flags = r.u8();
    let points = r.u32();
    let values = r.f64s();
    let domain = r.pairs();
    let range = r.pairs();
    let f = match Function::from_type4(r.rest(), &domain, &range) {
        Ok(f) => f,
        Err(e) => {
            writeln!(out, "E {e}").unwrap();
            return;
        }
    };
    let inputs = domain.len();
    let n = if flags & 1 != 0 { 0 } else { points };
    let flat = coordinates(&values, points, inputs);
    // Con la opción 4, solo la configuración corriente: para medir.
    let only = flags & 4 != 0;
    for which in 0..if only { 1 } else { 6 } {
        let compiled = compile::compile(&f, options(which)).ok();
        writeln!(out, "opciones {which}").unwrap();
        match &compiled {
            None => out.push_str("no\n"),
            Some(c) => put(out, &compiled_text(c)),
        }
        let count = if which == 0 { n } else { n.min(200) };
        for fast_trig in [false, true] {
            if count == 0 || (fast_trig && (which != 0 || only)) {
                continue;
            }
            let b = BatchFunction { function: f.clone(), compiled: compiled.clone(), rounds: None, straight: None, fast_trig };
            let mut colors = vec![None; count];
            // `trig_fast` aborta si el ángulo es un entero.
            match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| b.eval_flat(&flat, &mut colors))) {
                Ok(()) => put_colors(out, &colors),
                Err(_) => out.push_str("PANIC\n"),
            }
        }
    }
}

fn path_text(b: &BatchFunction) -> String {
    match (&b.rounds, &b.straight, &b.compiled) {
        (Some(_), ..) => "rondas".into(),
        (_, Some(s), _) => {
            let [registers, code, exit, tail] = s.probe_shape();
            format!("recto {registers} {code} {exit} {tail}")
        }
        (.., Some(_)) => "compilado".into(),
        _ => "escalar".into(),
    }
}

fn has_table(b: &BatchFunction) -> u8 {
    u8::from(b.rounds.as_ref().is_some_and(|r| r.probe_table()) || b.straight.as_ref().is_some_and(|s| s.probe_table()))
}

/// El motor entero, como lo usa el dibujo.
fn whole(out: &mut String, r: &mut Rd) {
    let flags = r.u8();
    let points = r.u32();
    let samples = r.u32();
    let pixels = r.u32();
    let values = r.f64s();
    let domain = r.pairs();
    let range = r.pairs();
    let n = r.u32();
    let first = r.take(n);
    let second = r.rest();
    let load = |text: &[u8]| Function::from_type4(text, &domain, &range);
    let f = match load(first) {
        Ok(f) => f,
        Err(e) => {
            writeln!(out, "E {e}").unwrap();
            return;
        }
    };
    let prepare = |f: &Function| if flags & 2 != 0 { f.batch_fast() } else { f.batch() };
    let mut b = prepare(&f);
    writeln!(out, "camino {}", path_text(&b)).unwrap();
    writeln!(out, "cifra {} cara {}", u8::from(b.is_cell_cipher()), u8::from(b.is_costly())).unwrap();
    let flat = coordinates(&values, points, domain.len());
    let mut colors = vec![None; points];
    b.eval_flat(&flat, &mut colors);
    put_colors(out, &colors);
    for (s, p) in [(0, 0), (samples, pixels), (pixels, samples), (1 << 22, 1 << 22), (usize::MAX, pixels)] {
        match b.table_cells(s, p) {
            Some(cells) => writeln!(out, "celdas {cells}").unwrap(),
            None => out.push_str("celdas -\n"),
        }
    }
    let wanted = |b: &BatchFunction| flags & 1 != 0 && b.table_cells(samples, pixels).is_some();
    if let Ok(g) = load(second) {
        let other = prepare(&g);
        writeln!(out, "otro {}", path_text(&other)).unwrap();
        if wanted(&other) {
            other.fill_table(pixels, 2);
        }
        writeln!(out, "compartir {}", u8::from(b.share_table(&other))).unwrap();
        writeln!(out, "tabla {} {}", has_table(&b), has_table(&other)).unwrap();
    }
    if wanted(&b) {
        b.fill_table(pixels, 2);
    }
    writeln!(out, "tabla {}", has_table(&b)).unwrap();
    colors.fill(None);
    b.eval_flat(&flat, &mut colors);
    put_colors(out, &colors);
}

/// Certificados del punto fijo y del ciclo de más periodo de cada `(cx, cy, zx, zy)`, y si se llega al disco en unos pasos.
fn cycles(out: &mut String, r: &mut Rd) {
    let trap = Trap::of(r.f64(), r.f64(), r.f64(), 100.0, 0.0);
    let n = r.u32();
    for _ in 0..n {
        let (cx, cy, z) = (r.f64(), r.f64(), (r.f64(), r.f64()));
        for (i, c) in [fixed_point_cycle(&trap, cx, cy), find_cycle(&trap, cx, cy, z)].into_iter().enumerate() {
            let Some(c) = c else {
                out.push_str("-\n");
                continue;
            };
            out.push_str(&c.text());
            if i == 0 {
                for (k, steps) in [0, 1, 7, 40, 300, 10_000, u32::MAX].into_iter().enumerate() {
                    let near = c.reaches_disk(0.5f64.powi(3 * k as i32), steps);
                    out.push_str(if near { " si" } else { " no" });
                }
            }
            out.push('\n');
        }
    }
}

pub(crate) fn main() {
    let path = std::env::args().nth(1).unwrap();
    let file = std::fs::read(path).unwrap();
    let mut stdout = std::io::stdout().lock();
    let mut at = 0;
    let mut index = 0;
    while at < file.len() {
        let class = file[at];
        let size = u32::from_le_bytes(file[at + 1..at + 5].try_into().unwrap()) as usize;
        let mut r = Rd { b: &file[at + 5..at + 5 + size], at: 0 };
        at += 5 + size;
        writeln!(stdout, "caso {index}").unwrap();
        index += 1;
        let mut out = String::new();
        match class {
            b'P' => program(&mut out, &mut r),
            b'C' => cycles(&mut out, &mut r),
            b'R' => whole(&mut out, &mut r),
            _ => panic!("clase desconocida"),
        }
        stdout.write_all(out.as_bytes()).unwrap();
    }
}
