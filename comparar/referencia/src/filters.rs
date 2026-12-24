//! La misma salida que `comparar filters`, con los filtros de Rust. `parse`, `decode`, `Cap` y `Filter` son los
//! públicos de `teseo::filters`; `for_each_row` y `decode_mmr` no lo son y se incluyen sus fuentes.
use std::io::Write;
use std::panic::{AssertUnwindSafe, catch_unwind};
use teseo::syntax::{Dict, Lexer, Obj};

use crate::error::Error;

fn digest(data: &[u8]) -> u64 {
    let mut h = 0xcbf2_9ce4_8422_2325u64;
    let (words, rest) = data.as_chunks::<8>();
    for w in words {
        h = (h ^ u64::from_le_bytes(*w)).wrapping_mul(0x0000_0100_0000_01b3);
        h ^= h >> 29;
    }
    for &b in rest {
        h = (h ^ u64::from(b)).wrapping_mul(0x0000_0100_0000_01b3);
    }
    h
}

fn put_hex(o: &mut Vec<u8>, xs: &[u8]) {
    super::hex(o, xs);
}

fn put_obj(o: &mut Vec<u8>, x: &Obj) {
    match x {
        Obj::Dict(d) => {
            o.push(b'<');
            put_dict(o, d);
            o.push(b'>');
        }
        other => super::dump(o, other),
    }
}

fn put_dict(o: &mut Vec<u8>, d: &Dict) {
    for (k, v) in d.iter() {
        put_hex(o, k);
        o.push(b'=');
        put_obj(o, v);
        o.push(b' ');
    }
}

fn put_bytes(o: &mut Vec<u8>, data: &[u8]) {
    write!(o, " {} {}", data.len(), digest(data)).unwrap();
    if data.len() <= 64 {
        o.push(b' ');
        put_hex(o, data);
    }
}

fn u32_at(f: &[u8], at: usize) -> usize {
    u32::from_le_bytes(f[at..at + 4].try_into().unwrap()) as usize
}

fn u64_at(f: &[u8], at: usize) -> u64 {
    u64::from_le_bytes(f[at..at + 8].try_into().unwrap())
}

fn resolve(items: &[Obj], o: &Obj) -> Result<Obj, Error> {
    let Obj::Ref(r) = o else {
        return Ok(o.clone());
    };
    let num = r.num as usize;
    if r.r#gen == 0 && num >= 1 && num < items.len() {
        return Ok(items[num].clone());
    }
    if num >= 900000 {
        return Err(Error::Invalid(format!("sin objeto {num}")));
    }
    Ok(Obj::Null)
}

fn rows_of(o: &mut Vec<u8>, chain: &[teseo::filters::Filter], data: &[u8], row_bytes: usize, height: usize, fail_at: u64) {
    let (mut count, mut hash) = (0u64, 0u64);
    let done = crate::filters::rows::for_each_row(chain, data, (row_bytes, height), &mut |row| {
        count += 1;
        if count == fail_at {
            return Err(Error::Invalid("basta".into()));
        }
        hash = (hash ^ digest(row)).wrapping_mul(0x0000_0100_0000_01b3);
        Ok(())
    });
    write!(o, "R {count} {hash}").unwrap();
    match done {
        Ok(true) => o.extend(b" si"),
        Ok(false) => o.extend(b" no"),
        Err(e) => write!(o, " E {e}").unwrap(),
    }
    o.push(b'\n');
}

fn chain_case(o: &mut Vec<u8>, text: &[u8], data: &[u8], options: &[u8]) {
    let mut run = || -> Result<(), Error> {
        let Obj::Array(items) = Lexer::new(text, 0).parse_object()? else {
            return Err(Error::Invalid("caso sin array".into()));
        };
        let Some(first) = items.first() else {
            return Err(Error::Invalid("caso sin array".into()));
        };
        let Obj::Dict(dict) = first else {
            return Err(Error::Invalid("caso sin diccionario".into()));
        };
        let chain = teseo::filters::parse(dict, |x| resolve(&items, x))?;
        o.push(b'F');
        for f in &chain {
            o.push(b' ');
            put_hex(o, &f.name);
            o.push(b'<');
            put_dict(o, &f.parms);
            o.push(b'>');
        }
        o.push(b'\n');
        let count = u32_at(options, 0);
        for i in 0..count {
            let at = 4 + 9 * i;
            o.push(b'C');
            let cap = teseo::filters::Cap {
                bytes: u64_at(options, at) as usize,
                truncate: options[at + 8] != 0,
            };
            match teseo::filters::decode(&chain, data, cap) {
                Ok(out) => put_bytes(o, &out),
                Err(e) => write!(o, " E {e}").unwrap(),
            }
            o.push(b'\n');
        }
        let at = 4 + 9 * count;
        let height = u64_at(options, at + 8) as usize;
        if height != 0 {
            rows_of(o, &chain, data, u64_at(options, at) as usize, height, u64_at(options, at + 16));
        }
        Ok(())
    };
    if let Err(e) = run() {
        writeln!(o, " E {e}").unwrap();
    }
}

fn mmr_case(o: &mut Vec<u8>, data: &[u8], options: &[u8]) {
    o.push(b'M');
    match crate::filters::ccitt::decode_mmr(data, u64_at(options, 0) as usize, u64_at(options, 8) as usize) {
        Ok((pixels, used)) => {
            put_bytes(o, &pixels);
            write!(o, " {used}").unwrap();
        }
        Err(e) => write!(o, " E {e}").unwrap(),
    }
    o.push(b'\n');
}

pub fn run(path: &str) {
    let f = std::fs::read(path).unwrap();
    let mut out = std::io::stdout().lock();
    let mut o = Vec::new();
    let (mut at, mut i) = (0, 0);
    while at < f.len() {
        let kind = f[at];
        let n = u32_at(&f, at + 1);
        let text = &f[at + 5..at + 5 + n];
        at += 5 + n;
        let m = u32_at(&f, at);
        let data = &f[at + 4..at + 4 + m];
        at += 4 + m;
        let k = u32_at(&f, at);
        let options = &f[at + 4..at + 4 + k];
        at += 4 + k;
        writeln!(o, "caso {i}").unwrap();
        out.write_all(&o).unwrap();
        out.flush().unwrap();
        o.clear();
        let panicked = catch_unwind(AssertUnwindSafe(|| {
            if kind == b'M' {
                mmr_case(&mut o, data, options);
            } else {
                chain_case(&mut o, text, data, options);
            }
        }))
        .is_err();
        if panicked {
            o.extend(b"PANIC\n");
        }
        i += 1;
    }
    out.write_all(&o).unwrap();
}
