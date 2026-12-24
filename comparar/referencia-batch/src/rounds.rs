//! `referencia-batch rounds CASOS`: las rondas enteras, por dentro. `comparar rounds CASOS` escribe lo mismo en Blood.
//!
//! El archivo son casos `['R'][n u32][carga]`, con la carga
//! `[marcas u8][píxeles u32][hilos u32][nd u32][pares][nr u32][pares][modo u8][nv u32][valores f64][programa]`.
//! Con modo 0 los valores son las coordenadas de los puntos; con modo 1 son `(fx, fy)` y los puntos, todas las celdas
//! del dominio desplazadas eso. Marcas: 1, sin comparar con el intérprete.
use std::fmt::Write as _;
use std::io::Write as _;

use super::stages::Stage;
use super::{Exit, Rounds, table};
use crate::function::{Function, Instr, Value};
use crate::sys::metal::GpuKernel;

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

fn fnv(text: &[u8]) -> u64 {
    text.iter().fold(0xcbf2_9ce4_8422_2325, |h, &b| (h ^ u64::from(b)).wrapping_mul(0x100_0000_01b3))
}

/// El texto, o su longitud y su hash si es muy largo.
fn put(out: &mut String, text: &str) {
    if text.len() <= 4_000 {
        out.push_str(text);
        out.push('\n');
    } else {
        writeln!(out, "largo {} {}", text.len(), fnv(text.as_bytes())).unwrap();
    }
}

type Color = Option<[f32; 3]>;

fn put_colors(out: &mut String, colors: &[Color]) {
    for (i, part) in colors.chunks(64).enumerate() {
        let text: String = part
            .iter()
            .map(|c| match c {
                None => " -".into(),
                Some(v) => v.iter().map(|x| format!(" {}", x.to_bits())).collect::<String>(),
            })
            .collect();
        if i < 2 {
            writeln!(out, "={text}").unwrap();
        } else if i < 8 || i % 16 == 0 {
            writeln!(out, "={}", fnv(text.as_bytes())).unwrap();
        }
    }
    let none = colors.iter().filter(|c| c.is_none()).count();
    let mut h = Vec::new();
    for c in colors {
        match c {
            None => h.push(0),
            Some(v) => {
                h.push(1);
                for x in v {
                    h.extend(x.to_bits().to_le_bytes());
                }
            }
        }
    }
    writeln!(out, "todos {} sin color {none} de {}", fnv(&h), colors.len()).unwrap();
}

fn interpreter(out: &mut String, f: &Function, flat: &[f64], colors: &[Color]) {
    let mut wrong = 0;
    for (point, got) in flat.chunks(2).zip(colors) {
        let mut value = [0.0; 3];
        let expected = f.eval(point, &mut value).ok().map(|()| value.map(|v| v as f32));
        if expected.map(|c| c.map(f32::to_bits)) != got.map(|c| c.map(f32::to_bits)) {
            wrong += 1;
        }
    }
    writeln!(out, "interprete {wrong} distintos").unwrap();
}

fn describe(out: &mut String, r: &Rounds) {
    writeln!(out, "rondas {} entradas {} {}", r.count, r.start[0], r.start[1]).unwrap();
    out.push_str("salida");
    for e in &r.exit {
        match e {
            Exit::First => out.push_str(" a"),
            Exit::Second => out.push_str(" b"),
            Exit::Constant(c) => write!(out, " {c}").unwrap(),
        }
    }
    out.push('\n');
    let mut tail = String::new();
    for i in r.tail.iter() {
        match *i {
            Instr::Push(Value::Int(v)) => write!(tail, " i{v}").unwrap(),
            Instr::Push(Value::Real(v)) => write!(tail, " r{}", v.to_bits()).unwrap(),
            Instr::Push(Value::Bool(v)) => write!(tail, " b{}", v as u8).unwrap(),
            Instr::Op(op) => write!(tail, " o{}", op as u8).unwrap(),
            _ => tail.push_str(" salto"),
        }
    }
    put(out, &tail);
    for stage in &r.stages {
        let mut text = String::new();
        match stage {
            Stage::Modular { table, inverses, exact, shift } => {
                writeln!(out, "tramo M {} {} {} {}", table.len(), *exact as u8, shift[0], shift[1]).unwrap();
                for (e, inv) in table.iter().zip(inverses) {
                    write!(text, " {},{},{},{},{inv}", e[0], e[1], e[2], e[3]).unwrap();
                }
            }
            Stage::Mask(table) => {
                writeln!(out, "tramo B {}", table.len()).unwrap();
                for e in table {
                    for v in e {
                        write!(text, " {v}").unwrap();
                    }
                }
            }
            Stage::General(table) => {
                writeln!(out, "tramo G {}", table.len()).unwrap();
                for e in table {
                    for v in e {
                        write!(text, " {v}").unwrap();
                    }
                }
            }
        }
        put(out, &text);
    }
    match table::gpu_stages(&r.stages) {
        None => out.push_str("gpu no\n"),
        Some(stages) => {
            for s in stages {
                let kernel = match s.kernel {
                    GpuKernel::Modular { fixed, squares } => u8::from(fixed) + 2 * u8::from(squares),
                    GpuKernel::Mask => 4,
                    GpuKernel::General => 5,
                    GpuKernel::Settle => 6,
                };
                let bytes: Vec<u8> = s.table.iter().flatten().flat_map(|w| w.to_le_bytes()).collect();
                writeln!(out, "gpu {kernel} {} {} {}", s.rounds, s.table.len(), fnv(&bytes)).unwrap();
            }
        }
    }
}

fn states(out: &mut String, r: &Rounds, threads: usize) {
    let Some(s) = r.states.get() else {
        out.push_str("tabla no\n");
        return;
    };
    let width = r.domain[r.start[0]].1 as usize - r.domain[r.start[0]].0 as usize + 1;
    let height = r.domain[r.start[1]].1 as usize - r.domain[r.start[1]].0 as usize + 1;
    let low = [r.domain[r.start[0]].0 as i32, r.domain[r.start[1]].0 as i32];
    let mut reduced = Vec::with_capacity(8 * width * height);
    let mut raw = Vec::new();
    for row in 0..height {
        for column in 0..width {
            let (a, b) = s.get(low[0] + column as i32, low[1] + row as i32);
            let (x, y) = r.residues(a, b);
            reduced.extend(x.to_le_bytes());
            reduced.extend(y.to_le_bytes());
            raw.extend(a.to_le_bytes());
            raw.extend(b.to_le_bytes());
        }
    }
    writeln!(out, "tabla si {width} {height} {} {} {}", low[0], low[1], fnv(&reduced)).unwrap();
    // Con GPU los valores sin reducir dependen de quién calculó cada celda.
    if threads < 2 || std::env::var_os("TESEO_GPU").is_some_and(|v| v == "0") {
        writeln!(out, "sin reducir {}", fnv(&raw)).unwrap();
    }
}

fn case(out: &mut String, r: &mut Rd) {
    let flags = r.u8();
    let pixels = r.u32();
    let threads = r.u32();
    let domain = r.pairs();
    let range = r.pairs();
    let mode = r.u8();
    let values = r.f64s();
    let f = match Function::from_type4(r.rest(), &domain, &range) {
        Ok(f) => f,
        Err(e) => {
            writeln!(out, "E {e}").unwrap();
            return;
        }
    };
    let batch = f.batch();
    writeln!(out, "cifra {} caro {}", batch.is_cell_cipher() as u8, batch.is_costly() as u8).unwrap();
    let Some(rounds) = Rounds::recognize(&f) else {
        out.push_str("no\n");
        return;
    };
    describe(out, &rounds);
    let flat = if mode == 0 {
        values
    } else {
        let mut flat = Vec::new();
        for row in domain[1][0] as i64..=domain[1][1] as i64 {
            for column in domain[0][0] as i64..=domain[0][1] as i64 {
                flat.push(column as f64 + values[0]);
                flat.push(row as f64 + values[1]);
            }
        }
        flat
    };
    let points = flat.len() / 2;
    let flat = &flat[..2 * points];
    // Una malla entera se evalúa con la tabla, si la hay: sin ella son minutos.
    let direct = pixels == 0 || mode == 0;
    let mut colors = vec![None; points];
    if direct {
        rounds.eval_flat(flat, &mut colors);
        put_colors(out, &colors);
        let mut again = vec![None; points];
        batch.eval_flat(flat, &mut again);
        writeln!(out, "costura {}", u8::from(again != colors)).unwrap();
        if flags & 1 == 0 {
            interpreter(out, &f, flat, &colors);
        }
    }
    if pixels > 0 {
        rounds.precompute(pixels, threads);
        states(out, &rounds, threads);
        let mut table = vec![None; points];
        if direct || rounds.states.get().is_some() {
            rounds.eval_flat(flat, &mut table);
            put_colors(out, &table);
            if !direct && flags & 1 == 0 {
                // Una de cada `step` celdas contra el intérprete.
                let step = (points / 97).max(1);
                let some: Vec<f64> = flat.chunks(2).step_by(step).flatten().copied().collect();
                let picked: Vec<Color> = table.iter().step_by(step).copied().collect();
                interpreter(out, &f, &some, &picked);
            }
        }
    }
}

pub(crate) fn main(path: &str) {
    let file = std::fs::read(path).unwrap();
    let mut stdout = std::io::stdout().lock();
    let mut at = 0;
    let mut index = 0;
    while at < file.len() {
        let size = u32::from_le_bytes(file[at + 1..at + 5].try_into().unwrap()) as usize;
        let mut r = Rd { b: &file[at + 5..at + 5 + size], at: 0 };
        at += 5 + size;
        writeln!(stdout, "caso {index}").unwrap();
        index += 1;
        let mut out = String::new();
        case(&mut out, &mut r);
        stdout.write_all(out.as_bytes()).unwrap();
        stdout.flush().unwrap();
    }
}
