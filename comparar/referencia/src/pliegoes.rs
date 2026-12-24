//! `referencia pliegoes CASOS`: lo mismo que `comparar pliegoes`, con `pliego-es`.
use pliego_es::{Input, JpegOptions, PdfWriter, ReportWriter, Result, Subsampling, encode};
use std::io::Write;
use teseo::image::Image;

fn hash(data: &[u8]) -> String {
    let mut h = 0xcbf29ce484222325u64;
    for &b in data {
        h = (h ^ u64::from(b)).wrapping_mul(0x100000001b3);
    }
    format!("{}:{h}", data.len())
}

fn unhex(text: &str) -> Vec<u8> {
    let digit = |c: u8| if c >= b'a' { c - b'a' + 10 } else { c - b'0' };
    text.as_bytes()
        .chunks_exact(2)
        .map(|p| (digit(p[0]) << 4) | digit(p[1]))
        .collect()
}

fn pixels(w: u32, h: u32, seed: u64, kind: u64) -> Image {
    let total = w as u64 * h as u64 * 3;
    let mut rgb = Vec::with_capacity(total as usize);
    let mut s = seed | 1;
    for i in 0..total {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        rgb.push(match kind {
            0 => (s >> 24) as u8,
            1 => ((i / 3) % u64::from(w) + (i % 3) * 37 + (s & 3)) as u8,
            _ if s & 1 == 0 => 0,
            _ => 255,
        });
    }
    Image { width: w, height: h, rgb }
}

fn small(w: u32, h: u32) -> Result<Vec<u8>> {
    let options = JpegOptions {
        quality: 85,
        subsampling: Subsampling::Chroma420,
        threads: 1,
    };
    encode(&pixels(w, h, 9, 0), &options)
}

fn case(line: &str) -> Result<String> {
    let mut words = line.split(' ');
    let kind = words.next().unwrap_or("");
    Ok(match kind {
        "j" => {
            let v: Vec<u64> = words.map(|w| w.parse().unwrap()).collect();
            let subsampling = if v[3] == 0 {
                Subsampling::Chroma420
            } else {
                Subsampling::Full444
            };
            let options = JpegOptions {
                quality: v[2] as u8,
                subsampling,
                threads: v[4] as usize,
            };
            hash(&encode(&pixels(v[0] as u32, v[1] as u32, v[5], v[6]), &options)?)
        }
        "p" => {
            let v: Vec<f64> = words.map(|w| f64::from_bits(w.parse().unwrap())).collect();
            let jpeg = small(3, 2)?;
            let mut writer = PdfWriter::new(Vec::new())?;
            writer.add_jpeg_page(&jpeg, v[0], v[1])?;
            hash(&writer.finish()?)
        }
        "r" => {
            let title = String::from_utf8_lossy(&unhex(words.next().unwrap_or(""))).into_owned();
            let (before, after) = (small(24, 18)?, small(20, 30)?);
            let mut report = ReportWriter::new(Vec::new())?;
            report.add(&title, &before, &after)?;
            hash(&report.finish()?)
        }
        _ => input(unhex(words.next().unwrap_or(""))),
    })
}

fn input(data: Vec<u8>) -> String {
    let mut o = match pliego_es::jpeg_out::probe(&data) {
        Ok((w, h, c)) => format!("{w} {h} {c}"),
        Err(e) => format!("E {e}"),
    };
    match Input::from_bytes(data) {
        Err(e) => o += &format!(" | E {e}"),
        Ok(input) => {
            o += &format!(" | {} | ", input.len());
            o += &match input.size_pt(0) {
                Ok((w, h)) => format!("{} {}", w.to_bits(), h.to_bits()),
                Err(e) => format!("E {e}"),
            };
            o += " | ";
            o += &match input.page(0) {
                Ok(p) => format!(
                    "{}x{} {} {} {}",
                    p.image.width,
                    p.image.height,
                    p.width_pt.to_bits(),
                    p.height_pt.to_bits(),
                    hash(&p.image.rgb)
                ),
                Err(e) => format!("E {e}"),
            };
        }
    }
    o
}

pub fn cases(path: &str) {
    let file = std::fs::read_to_string(path).expect("casos");
    let out = std::io::stdout();
    for line in file.lines() {
        let answer = case(line).unwrap_or_else(|e| format!("E {e}"));
        let mut out = out.lock();
        writeln!(out, "{answer}").expect("salida");
        out.flush().expect("salida");
    }
}
