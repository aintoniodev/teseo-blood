//! La misma salida que `comparar jpx`, sacada del decodificador en Rust.
use std::io::Write;

use crate::jpx::{self as decoder, ColourSpec, Header, Samples};

fn mix(h: u64, value: u64) -> u64 {
    let x = (h ^ value).wrapping_mul(1099511628211);
    x ^ (x >> 29)
}

fn field(o: &mut Vec<u8>, value: u64) {
    write!(o, " {value}").unwrap();
}

fn header(o: &mut Vec<u8>, header: &Header) {
    o.extend(b"colr");
    match header.colour {
        None => o.extend(b" -"),
        Some(ColourSpec::Enumerated(space)) => {
            o.extend(b" E");
            field(o, space.into());
        }
        Some(ColourSpec::Lab(parameters)) => {
            o.extend(b" L");
            match parameters {
                None => o.extend(b" -"),
                Some(values) => values.iter().for_each(|&v| field(o, v.into())),
            }
        }
        Some(ColourSpec::Icc(channels)) => {
            o.extend(b" I");
            field(o, channels.into());
        }
    }
    o.extend(b" pclr");
    match &header.palette {
        None => o.extend(b" -"),
        Some(p) => {
            for &(depth, signed) in &p.depths {
                field(o, depth.into());
                o.push(if signed { b's' } else { b'u' });
            }
            let h = p.values.iter().fold(14695981039346656037, |h, &v| mix(h, v as u64));
            field(o, p.values.len() as u64);
            field(o, h);
        }
    }
    o.extend(b" cmap");
    for m in &header.mapping {
        field(o, m.component as u64);
        match m.column {
            None => o.extend(b" -"),
            Some(column) => field(o, column as u64),
        }
    }
    o.extend(b" cdef");
    for d in &header.definitions {
        field(o, d.channel as u64);
        field(o, d.kind.into());
        field(o, d.association.into());
    }
    o.push(b'\n');
}

fn info(o: &mut Vec<u8>, data: &[u8]) {
    match decoder::info(data) {
        Ok((found, count)) => {
            header(o, &found);
            o.extend(b"canales");
            field(o, count as u64);
            o.push(b'\n');
        }
        Err(e) => writeln!(o, "E {e}").unwrap(),
    }
}

fn pair(o: &mut Vec<u8>, name: &str, result: Result<(u32, u32), teseo::error::Error>) {
    match result {
        Ok((width, height)) => writeln!(o, "{name} {width} {height}").unwrap(),
        Err(e) => writeln!(o, "E {e}").unwrap(),
    }
}

fn decode(o: &mut Vec<u8>, data: &[u8], want: Option<(u32, u32)>) {
    let image = match decoder::decode(data, want) {
        Ok(image) => image,
        Err(e) => return writeln!(o, "E {e}").unwrap(),
    };
    header(o, &image.header);
    o.extend(b"imagen");
    let count = image.components.len();
    for v in [image.origin.0, image.origin.1, image.width, image.height, count] {
        field(o, v as u64);
    }
    o.push(b'\n');
    for p in &image.components {
        field(o, p.depth.into());
        field(o, p.dx.into());
        field(o, p.dy.into());
        for v in [p.origin.0, p.origin.1, p.width, p.height] {
            field(o, v as u64);
        }
        let start = 14695981039346656037;
        let (kind, len, h) = match &p.data {
            Samples::Byte(v) => ("B", v.len(), v.iter().fold(start, |h, &x| mix(h, x.into()))),
            Samples::Word(v) => ("W", v.len(), v.iter().fold(start, |h, &x| mix(h, x.into()))),
        };
        write!(o, " {kind} {len} {h}").unwrap();
        o.push(b'\n');
    }
    o.extend(b"ok\n");
}

pub fn cases(path: &str) {
    std::panic::set_hook(Box::new(|_| {}));
    let file = std::fs::read(path).unwrap();
    let mut out = std::io::stdout().lock();
    let (mut at, mut n) = (0, 0);
    let word = |at: usize| u32::from_le_bytes(file[at..at + 4].try_into().unwrap());
    while at + 12 <= file.len() {
        let len = word(at) as usize;
        let (width, height) = (word(at + 4), word(at + 8));
        let want = (width != 0 || height != 0).then_some((width, height));
        let data = &file[at + 12..at + 12 + len];
        let mut o = Vec::new();
        writeln!(o, "caso {n}").unwrap();
        let run = std::panic::AssertUnwindSafe(|| {
            info(&mut o, data);
            pair(&mut o, "mide", decoder::size(data));
            pair(&mut o, "dará", decoder::output_size(data, want));
            decode(&mut o, data, want);
        });
        if std::panic::catch_unwind(run).is_err() {
            o.extend(b"PANIC\n");
        }
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        at += 12 + len;
        n += 1;
    }
}
