//! Modo `brotli`: la misma salida que `comparar/brotli.blood`.
use std::io::Write;

pub fn cases(path: &str) {
    let f = std::fs::read(path).unwrap();
    let mut out = std::io::stdout().lock();
    let mut at = 0;
    while at + 12 <= f.len() {
        let limit = u64::from_le_bytes(f[at..at + 8].try_into().unwrap()) as usize;
        let len = u32::from_le_bytes(f[at + 8..at + 12].try_into().unwrap()) as usize;
        at += 12;
        let mut o = Vec::new();
        match teseo::brotli::decode(&f[at..at + len], limit) {
            Ok(x) => {
                writeln!(o, "O {}", x.len()).unwrap();
                o.extend(x);
            }
            Err(e) => write!(o, "E {e}").unwrap(),
        }
        o.push(b'\n');
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        at += len;
    }
}
