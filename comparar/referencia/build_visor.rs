//! El visor no es una biblioteca: sus fuentes sin ventana se copian a un árbol de módulos y se les añaden las puertas
//! que necesita el guion de `src/visor.rs` para ver su estado. El código es el de la fuente.
use std::{env, fs, path::Path};

/// Lo que se añade dentro de cada módulo, con acceso a sus campos.
const TILES: &str = r#"
impl Workers {
    pub fn probe_idle(&self) -> bool {
        let q = self.shared.queue.lock().unwrap();
        q.wanted.is_empty() && q.in_flight.is_empty() && q.inbox.is_empty()
    }
}
impl TileCache {
    pub fn probe_keys(&self) -> Vec<TileKey> {
        self.map.keys().copied().collect()
    }
}
"#;

const SEARCH: &str = r#"
impl Search {
    pub fn probe(&self, o: &mut String, pages: u32) {
        use std::fmt::Write;
        let _ = write!(o, " open={} busy={}", self.open as u8, self.searching() as u8);
        let _ = write!(o, " q=[{}]", self.query);
        let _ = write!(o, " total={}", self.results.total());
        if let Some((page, index)) = self.results.current() {
            let _ = write!(o, " cur={page}.{index}");
        }
        if let Some(n) = self.results.position() {
            let _ = write!(o, " pos={n}");
        }
        let _ = write!(o, " st=[{}]", self.status_text());
        let mut r = crate::visor::FNV_START;
        let f = crate::visor::fnv;
        if self.results.total() > 0 {
            for p in 1..=pages {
                for (i, found) in self.results.on_page(p).iter().enumerate() {
                    r = f(f(r, p as u64), i as u64);
                    for b in &found.rects {
                        r = f(f(f(f(r, b.x0().to_bits()), b.y0().to_bits()), b.x1().to_bits()), b.y1().to_bits());
                    }
                }
            }
        }
        let _ = write!(o, " rects={r}");
    }
}
"#;

const VIEWER: &str = r#"
impl Viewer {
    pub fn probe_settle(&mut self, pixels: &mut [u32]) -> Frame {
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(120);
        let pause = std::time::Duration::from_micros(200);
        loop {
            while self.search.searching() {
                self.search.poll();
                std::thread::sleep(pause);
                assert!(std::time::Instant::now() < deadline);
            }
            let frame = self.compose(pixels);
            let idle = self.workers.as_ref().is_none_or(|w| w.probe_idle());
            if frame.missing == 0 && !self.search.searching() && idle {
                return frame;
            }
            std::thread::sleep(pause);
            assert!(std::time::Instant::now() < deadline);
        }
    }

    pub fn probe(&self, o: &mut String) {
        use std::fmt::Write;
        let f = crate::visor::fnv;
        let status = match self.status {
            Status::Empty => 0,
            Status::Loading => 1,
            Status::Failed(_) => 2,
            Status::Ready => 3,
        };
        let _ = write!(o, " status={status} w={} h={}", self.win.0, self.win.1);
        let _ = write!(o, " sf={} zoom={} fit={}", self.sf.to_bits(), self.zoom.to_bits(), self.fitting as u8);
        let _ = write!(o, " ox={} oy={}", self.ox.to_bits(), self.oy.to_bits());
        let _ = write!(o, " cx={} cy={}", self.cursor.0.to_bits(), self.cursor.1.to_bits());
        let _ = write!(o, " goto={}:{}", self.goto.is_some() as u8, self.goto.as_deref().unwrap_or(""));
        let count = self.layout.count();
        let _ = write!(o, " pages={count} lw={} lh={}", self.layout.width().to_bits(), self.layout.height().to_bits());
        let mut h = crate::visor::FNV_START;
        for p in 1..=count.min(3000) {
            let s = self.layout.size(p);
            h = f(f(f(h, self.layout.top(p).to_bits()), s.0.to_bits()), s.1.to_bits());
        }
        if count > 0 {
            h = f(h, self.layout.top(count).to_bits());
        }
        let _ = write!(o, " lay={h} page={}", self.current_page());
        let mut keys = self.cache.probe_keys();
        keys.sort_by_key(|k| (k.page, k.scale, k.tx, k.ty));
        let mut k = crate::visor::FNV_START;
        for key in &keys {
            k = f(f(f(f(k, key.page as u64), key.scale as u64), key.tx as u64), key.ty as u64);
        }
        let _ = write!(o, " bytes={} keys={} khash={k}", self.cache.bytes(), keys.len());
        self.search.probe(o, count);
    }
}
"#;

pub fn main(src: &str) {
    let dir = format!("{src}/../visor/src");
    let mut tree = String::new();
    for (name, extra) in [("layout", ""), ("hud", ""), ("tiles", TILES), ("search", SEARCH), ("loader", ""), ("viewer", VIEWER)] {
        println!("cargo::rerun-if-changed={dir}/{name}.rs");
        let text = fs::read_to_string(format!("{dir}/{name}.rs")).unwrap();
        // Sin las pruebas ni los comentarios de módulo, que `include!` no admite.
        let text = text.split("#[cfg(test)]\nmod tests").next().unwrap();
        tree.push_str(&format!("pub mod {name} {{\n"));
        for line in text.lines().filter(|l| !l.starts_with("//!")) {
            tree.push_str(&line.replace("crate::", "crate::visor::tree::"));
            tree.push('\n');
        }
        tree.push_str(extra);
        tree.push_str("}\n");
    }
    fs::write(Path::new(&env::var("OUT_DIR").unwrap()).join("visor_tree.rs"), tree).unwrap();
}
