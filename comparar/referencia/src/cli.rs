//! La referencia de `comparar cli`: los formatos y las lecturas de la biblioteca estándar que usan `teseo` y
//! `teseo-verify`, y `json_str`, copiada de `src/bin/teseo.rs` porque un binario no se puede incluir.

use std::io::Write;

fn json_str(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn one(line: &str) -> String {
    if line.len() < 2 {
        return String::new();
    }
    let (kind, rest) = (&line[..1], &line[2..]);
    match kind {
        "f" => {
            let x = f64::from_bits(u64::from_str_radix(rest, 16).unwrap());
            format!("{x:.3} {x:.6}")
        }
        "p" => match rest.parse::<f64>() {
            Ok(x) if x.is_nan() => "nan".into(),
            Ok(x) => x.to_bits().to_string(),
            Err(_) => "no".into(),
        },
        "u" => rest
            .parse::<u32>()
            .map_or_else(|_| "no".into(), |n| n.to_string()),
        _ => {
            let bytes: Vec<u8> = (0..rest.len() / 2)
                .map(|i| u8::from_str_radix(&rest[i * 2..i * 2 + 2], 16).unwrap())
                .collect();
            json_str(&String::from_utf8_lossy(&bytes))
        }
    }
}

pub fn cases(path: &str) {
    let file = std::fs::read_to_string(path).unwrap();
    let mut out = std::io::stdout().lock();
    for line in file.split_terminator('\n') {
        writeln!(out, "{}", one(line)).unwrap();
    }
}
