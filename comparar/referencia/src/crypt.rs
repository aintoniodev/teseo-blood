//! La misma salida que `comparar crypt`, con el descifrado de Rust. Se incluyen sus fuentes: `store.rs` por dentro de
//! `mod.rs` y las primitivas sueltas. El recorrido del PDF es el de `comparar/crypt.blood`.
use std::io::Write;
use teseo::syntax::{Dict, Lexer, Obj, ObjRef, Stream, Token};

use super::{dump, hex};
use crate::error::Error;

#[path = "/tmp/teseo-blood/rust-nuevo/src/crypt/mod.rs"]
mod real;
#[path = "/tmp/teseo-blood/rust-nuevo/src/crypt/aes.rs"]
mod aes;
#[path = "/tmp/teseo-blood/rust-nuevo/src/crypt/md5.rs"]
mod md5;
#[path = "/tmp/teseo-blood/rust-nuevo/src/crypt/rc4.rs"]
mod rc4;
#[path = "/tmp/teseo-blood/rust-nuevo/src/crypt/sha2.rs"]
mod sha2;

fn primitive(o: &mut Vec<u8>, kind: u8, key: &[u8], data: &[u8]) {
    match kind {
        0 => hex(o, &md5::md5(data)),
        1 => hex(o, &sha2::sha256(data)),
        2 => hex(o, &sha2::sha384(data)),
        3 => hex(o, &sha2::sha512(data)),
        4 => {
            let mut out = data.to_vec();
            rc4::apply(key, &mut out);
            hex(o, &out);
        }
        _ => {
            let iv: [u8; 16] = data[..16].try_into().unwrap();
            let mut out = data[16..].to_vec();
            if kind == 5 {
                aes::Aes::encryptor(key).cbc_encrypt(&iv, &mut out);
            } else {
                aes::Aes::decryptor(key).cbc_decrypt(&iv, &mut out);
            }
            hex(o, &out);
        }
    }
    o.push(b'\n');
}

fn primitives(o: &mut Vec<u8>, f: &[u8]) {
    let mut at = 4;
    let take = |at: &mut usize| {
        let n = u32::from_le_bytes(f[*at..*at + 4].try_into().unwrap()) as usize;
        *at += 4 + n;
        &f[*at - n..*at]
    };
    while at < f.len() {
        let kind = f[at];
        at += 1;
        let key = take(&mut at);
        let data = take(&mut at);
        primitive(o, kind, key, data);
    }
}

struct Found {
    id: ObjRef,
    value: Obj,
    data: usize,
}

fn header(f: &[u8], at: usize) -> Option<ObjRef> {
    let digits = |end: usize| end - f[..end].iter().rev().take_while(|b| b.is_ascii_digit()).count();
    let j = digits(at);
    if j == at || at - j > 5 || j == 0 || f[j - 1] != b' ' {
        return None;
    }
    let k = j - 1;
    let h = digits(k);
    if h == k || k - h > 10 {
        return None;
    }
    let number = |r: std::ops::Range<usize>| f[r].iter().fold(0u64, |n, b| n * 10 + u64::from(b - b'0'));
    Some(ObjRef {
        r#gen: u16::try_from(number(j..at)).ok()?,
        num: u32::try_from(number(h..k)).ok()?,
    })
}

/// La última definición de cada número, para no buscar de una en una en ficheros grandes.
type Table = std::collections::HashMap<u32, (u16, Obj)>;

fn lookup(table: &Table, obj: &Obj) -> Result<Obj, Error> {
    let Obj::Ref(r) = obj else {
        return Ok(obj.clone());
    };
    match table.get(&r.num) {
        Some((generation, value)) if *generation == r.r#gen => Ok(value.clone()),
        None if r.num >= 900000 => Err(Error::Invalid(format!("sin objeto {}", r.num))),
        _ => Ok(Obj::Null),
    }
}

fn bytes_of(o: &mut Vec<u8>, data: &[u8]) {
    let h = data.iter().fold(14695981039346656037u64, |h, &b| (h ^ u64::from(b)).wrapping_mul(1099511628211));
    write!(o, "{} {h}", data.len()).unwrap();
    if data.len() <= 256 {
        o.push(b' ');
        hex(o, data);
    }
}

fn one_stream(o: &mut Vec<u8>, d: &real::Decryption, table: &Table, f: &[u8], x: &Found, dict: &Dict) -> Result<(), Error> {
    let clear = d.dict(x.id, dict)?;
    dump(o, &Obj::Dict(clear.clone().into()));
    let length = match clear.get(b"Length") {
        Some(raw) => lookup(table, raw)?,
        None => Obj::Null,
    };
    let Obj::Int(n) = length else {
        o.extend(b" sin longitud");
        return Ok(());
    };
    if n < 0 || n as u64 > (f.len() - x.data) as u64 {
        o.extend(b" sin longitud");
        return Ok(());
    }
    let raw = &f[x.data..x.data + n as usize];
    let stream = Stream {
        id: x.id,
        dict: clear,
        range: x.data as u64..(x.data + n as usize) as u64,
    };
    for _ in 0..2 {
        o.push(b' ');
        match d.stream(&stream, raw, &mut |obj| lookup(table, obj)) {
            Ok(data) => bytes_of(o, data),
            Err(e) => write!(o, "E {e}").unwrap(),
        }
    }
    Ok(())
}

fn document(o: &mut Vec<u8>, f: &[u8]) {
    let mut found = Vec::new();
    let mut table = Table::new();
    let mut trailers = Vec::new();
    for i in 0..f.len() {
        if f[i..].starts_with(b" obj") {
            let Some(id) = header(f, i) else {
                continue;
            };
            let mut lx = Lexer::new(f, i + 4);
            let Ok(value) = lx.parse_object() else {
                continue;
            };
            let mut data = 0;
            let word = lx.next().unwrap_or(Token::Eof);
            if matches!(&word, Token::Keyword(w) if w.as_ref() == b"stream") && matches!(value, Obj::Dict(_)) {
                let mut p = lx.pos();
                if f.get(p) == Some(&b'\r') {
                    p += 1;
                }
                if f.get(p) == Some(&b'\n') {
                    p += 1;
                }
                data = p;
            }
            if let Obj::Dict(dict) = &value
                && dict.get(b"Type").and_then(Obj::as_name) == Some(b"XRef")
            {
                trailers.push(value.clone());
            }
            table.insert(id.num, (id.r#gen, value.clone()));
            found.push(Found { id, value, data });
        } else if f[i..].starts_with(b"trailer") {
            let mut lx = Lexer::new(f, i + 7);
            if let Ok(value) = lx.parse_object()
                && matches!(value, Obj::Dict(_))
            {
                trailers.push(value);
            }
        }
    }
    let mut chosen = Obj::Dict(Dict::new().into());
    let mut encrypted = false;
    for t in trailers {
        let has = matches!(&t, Obj::Dict(d) if d.get(b"Encrypt").is_some());
        if has || !encrypted {
            chosen = t;
            encrypted = has;
        }
    }
    let Obj::Dict(trailer) = chosen else {
        return;
    };
    let d = match real::Decryption::open(&trailer, f.len(), &mut |obj| lookup(&table, obj)) {
        Ok(Some(d)) => d,
        Ok(None) => {
            o.extend(b"sin cifrar\n");
            return;
        }
        Err(e) => {
            writeln!(o, "E {e}").unwrap();
            return;
        }
    };
    o.extend(b"cifrado\n");
    for x in &found {
        write!(o, "{}.{} ", x.id.num, x.id.r#gen).unwrap();
        let result = match &x.value {
            Obj::Dict(dict) if x.data != 0 => one_stream(o, &d, &table, f, x, dict),
            value => d.object(x.id, value.clone()).map(|clear| dump(o, &clear)),
        };
        if let Err(e) = result {
            write!(o, "E {e}").unwrap();
        }
        o.push(b'\n');
    }
}

pub fn run(o: &mut Vec<u8>, f: &[u8]) {
    if f.starts_with(b"PRIM") {
        primitives(o, f);
    } else {
        document(o, f);
    }
}
