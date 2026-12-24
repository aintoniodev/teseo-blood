//! Volcado binario de una `Scene` con su `View`, para dibujar en Blood escenas hechas por Rust. Lo lee
//! `comparar/scenedump.blood`. Sirve a los dos renderizadores.
//!
//! Todo va en little-endian; un real, por sus bits. Una lista es `u32 n` seguido de `n` elementos.
//!
//! ```text
//! volcado   = "TSD1" u32:ancho u32:alto matriz:pagina_a_pixel u32:muestras u32:semilla escena
//! escena    = u32:raiz nodos trazados estados recortes sombreados imagenes trazos matrices pinturas mosaicos
//!             tandas letras u64:caracteres_perdidos [bytes]:fuentes u8:alfa_es_forma u32:omitidas
//! nodo      = opt(caja) opt(u8:aislado u8:knockout) [elemento]
//! elemento  = 0 trazado matriz_id u8:regla pintura estado      relleno
//!           | 1 trazado matriz_id trazo pintura estado         trazo
//!           | 2 sombreado matriz_id estado
//!           | 3 imagen matriz_id estado
//!           | 4 tanda estado
//!           | 5 nodo matriz_id estado
//! trazado   = [u8:verbo] [punto]
//! estado    = u32:recorte (MAX si no hay) u8:mezcla f32:ca f32:CA opt(u32:nodo matriz opt(mascara))
//! mascara   = u8:alfa u32×3:fondo_en_bits opt([u32]:transferencia)
//! recorte   = u32:padre (MAX si no hay) u32:trazado matriz u8:regla
//! sombreado = opt(f32×3:fondo) opt(caja) u8:clase
//!             0 f64×4:dominio matriz funcion | 1 f64×4 f64×2 funcion u8×2 | 2 f64×6 f64×2 funcion u8×2
//!           | 3 u32:columnas u32:filas [f32:x f32:y u8×3]
//!           | 4 u32:columnas u32:filas tablas bytes          empaquetada, siete bytes por vértice
//!           | 5 u32:columnas u32:filas tablas bytes          lo mismo, para el almacén compacto
//! tablas    = 0 f64×4:decode_de_x_e_y u8×768:colores | 1 f32×65536:x f32×65536:y u8×768:colores
//! funcion   = [nodo_f]    (hijos antes que padres; la raíz es el último)
//! nodo_f    = 0 f64×2 [f64]:c0 [f64]:c1 f64:n opt([par])                        tipo 2
//!           | 1 [[instruccion]]:formas [u32]:segmentos u64 u64 [par] [par]      tipo 4
//!           | 2 [u32:hijo] u64 u64                                              lista
//!           | 3 u32:hijo                                                        gris a RGB
//!           | 4 [par] [par] [u64] u32:bits [par] [par] bytes                    muestras
//!           | 5 f64×2 opt([par]) [u32:hijo] [f64] [par]                         unión
//!           | 6 u32:hijo u8:formula_de_dispositivo espacio                      convertida a RGB
//! espacio   = 0 gris | 1 RGB | 2 CMYK | 3 f64×3:blanco f64×4:rango (Lab) | 4 u8:0 f64:gamma (CalGray)
//!           | 4 u8:1 f64×3:gamma f64×9:matriz (CalRGB) | 5 espacio u8:hival bytes (Indexed)
//!           | 6 u64:tintas u8:0|1 (ninguna, todas) | 6 u64:tintas u8:2 espacio funcion
//! instruccion = 0 i32 | 1 f64 | 2 u8 | 3 u8:operador | 4 u64:destino | 5 u64:destino
//! imagen    = u32:ancho u32:alto u8:interpolate
//!             0 bytes | 1 bytes u32 u32 u8:interpolate u8:sustituye bytes | 2 (pendiente, sin datos)
//! trazo     = f64:ancho u8:remate u8:union f64:limite [f64]:guiones f64:fase
//! pintura   = 0 f32×3 | 1 u32:mosaico | 2 (marca sin resolver)
//! mosaico   = u32:celda matriz caja f64:paso_x f64:paso_y
//! tanda     = matriz u32:pintura u32:primera u32:fin
//! letra     = u32:glifo f32:x
//! bytes     = u64:n n×u8
//! ```
//!
//! Las imágenes Flate que se dibujan salen ya descomprimidas, como las deja `materialize_exact`; las que no se dibujan,
//! vacías. Los campos privados de una función y de una máscara se leen de su `Debug`, que no pierde nada.

use std::sync::Arc;
use crate::filters::{Cap, Filter};
use crate::geom::{Matrix, Rect};
use crate::scene::*;
use crate::shading::{CompactVertices, MeshVertices, ShadingKind, VertexSource, VertexTables};
use crate::syntax::{Dict, Obj};
use crate::view::View;

/// Copia de `scene` con las imágenes Flate que se dibujan ya descomprimidas.
pub fn materialized(scene: &Scene) -> Result<Scene, String> {
    let mut used = vec![false; scene.images.len()];
    for node in &scene.nodes {
        for op in &node.ops {
            if let Op::Image { image, .. } = op
                && let Some(slot) = used.get_mut(image.index())
            {
                *slot = true;
            }
        }
    }
    let mut out = scene.clone();
    for (index, image) in out.images.iter_mut().enumerate() {
        let ImageData::Flate { source, range, predictor, .. } = &image.data else { continue };
        if !used[index] || image.width == 0 || image.height == 0 {
            image.data = ImageData::Rgb(Arc::from(Vec::new()));
            continue;
        }
        let expected = u64::from(image.width)
            .checked_mul(u64::from(image.height))
            .and_then(|n| n.checked_mul(3))
            .filter(|&n| n <= 1 << 28)
            .ok_or("imagen demasiado grande para volcarla")? as usize;
        let raw = source.get(range.clone()).ok_or("rango de imagen no válido")?;
        let mut bytes = match predictor {
            None => crate::flate::inflate_limited(raw, Some(expected), expected).map_err(|e| e.to_string())?,
            Some(predictor) => {
                let text = format!("{predictor:?}");
                let value = Value::parse(&text);
                let mut parms = Dict::new();
                let png = value.field("png").name() == "true";
                parms.insert(&b"Predictor"[..], Obj::Int(if png { 15 } else { 2 }));
                parms.insert(&b"Colors"[..], Obj::Int(value.field("colors").int()));
                parms.insert(&b"BitsPerComponent"[..], Obj::Int(value.field("bits").int()));
                parms.insert(&b"Columns"[..], Obj::Int(value.field("columns").int()));
                let filter = Filter { name: b"FlateDecode".to_vec(), parms };
                crate::filters::decode(&[filter], raw, Cap::truncated(expected)).map_err(|e| e.to_string())?
            }
        };
        if bytes.len() < expected {
            return Err("imagen truncada".into());
        }
        bytes.truncate(expected);
        image.data = ImageData::Rgb(Arc::from(bytes));
    }
    Ok(out)
}

/// El árbol de un texto `Debug`.
#[derive(Debug)]
enum Value {
    /// Un número o un nombre suelto.
    Atom(String),
    List(Vec<Value>),
    Tuple(String, Vec<Value>),
    Struct(String, Vec<(String, Value)>),
}

impl Value {
    fn parse(text: &str) -> Value {
        let mut at = 0;
        Value::read(text.as_bytes(), &mut at)
    }

    fn read(s: &[u8], at: &mut usize) -> Value {
        while s[*at] == b' ' {
            *at += 1;
        }
        if s[*at] == b'[' {
            *at += 1;
            return Value::List(Value::items(s, at, b']'));
        }
        let start = *at;
        while *at < s.len() && !matches!(s[*at], b' ' | b',' | b'(' | b')' | b'[' | b']' | b'{' | b'}' | b':') {
            *at += 1;
        }
        let name = String::from_utf8(s[start..*at].to_vec()).unwrap();
        if *at < s.len() && s[*at] == b'(' {
            *at += 1;
            return Value::Tuple(name, Value::items(s, at, b')'));
        }
        if *at + 1 < s.len() && s[*at] == b' ' && s[*at + 1] == b'{' {
            *at += 2;
            let mut fields = Vec::new();
            loop {
                while s[*at] == b' ' || s[*at] == b',' {
                    *at += 1;
                }
                if s[*at] == b'}' {
                    *at += 1;
                    return Value::Struct(name, fields);
                }
                let from = *at;
                while s[*at] != b':' {
                    *at += 1;
                }
                let key = String::from_utf8(s[from..*at].to_vec()).unwrap();
                *at += 1;
                fields.push((key, Value::read(s, at)));
            }
        }
        Value::Atom(name)
    }

    fn items(s: &[u8], at: &mut usize, close: u8) -> Vec<Value> {
        let mut out = Vec::new();
        loop {
            while s[*at] == b' ' || s[*at] == b',' {
                *at += 1;
            }
            if s[*at] == close {
                *at += 1;
                return out;
            }
            out.push(Value::read(s, at));
        }
    }

    fn field(&self, key: &str) -> &Value {
        match self {
            Value::Struct(_, fields) => &fields.iter().find(|f| f.0 == key).unwrap_or_else(|| panic!("sin campo {key}")).1,
            other => panic!("no es un struct: {other:?}"),
        }
    }

    fn name(&self) -> &str {
        match self {
            Value::Atom(n) | Value::Tuple(n, _) | Value::Struct(n, _) => n,
            Value::List(_) => "[]",
        }
    }

    fn list(&self) -> &[Value] {
        match self {
            Value::List(items) | Value::Tuple(_, items) => items,
            other => panic!("no es una lista: {other:?}"),
        }
    }

    fn first(&self) -> &Value {
        &self.list()[0]
    }

    fn some(&self) -> Option<&Value> {
        match self {
            Value::Atom(n) if n == "None" => None,
            other => Some(other.first()),
        }
    }

    fn real(&self) -> f64 {
        self.name().parse().unwrap()
    }

    fn int(&self) -> i64 {
        self.name().parse().unwrap()
    }
}

pub struct Out(pub Vec<u8>);

impl Out {
    fn u8(&mut self, x: u8) {
        self.0.push(x);
    }
    fn u32(&mut self, x: u32) {
        self.0.extend_from_slice(&x.to_le_bytes());
    }
    fn u64(&mut self, x: u64) {
        self.0.extend_from_slice(&x.to_le_bytes());
    }
    fn count(&mut self, n: usize) {
        self.u32(u32::try_from(n).expect("lista demasiado larga"));
    }
    fn f32(&mut self, x: f32) {
        self.u32(x.to_bits());
    }
    fn f64(&mut self, x: f64) {
        self.u64(x.to_bits());
    }
    fn reals(&mut self, xs: &[f64]) {
        for &x in xs {
            self.f64(x);
        }
    }
    fn bytes(&mut self, b: &[u8]) {
        self.u64(b.len() as u64);
        self.0.extend_from_slice(b);
    }
    fn matrix(&mut self, m: &Matrix) {
        self.reals(&[m.a, m.b, m.c, m.d, m.e, m.f]);
    }
    fn rect(&mut self, r: Rect) {
        self.reals(&[r.x0(), r.y0(), r.x1(), r.y1()]);
    }
    fn opt<T>(&mut self, x: Option<T>, f: impl FnOnce(&mut Self, T)) {
        match x {
            None => self.u8(0),
            Some(v) => {
                self.u8(1);
                f(self, v);
            }
        }
    }

    fn pairs(&mut self, v: &Value) {
        self.count(v.list().len());
        for pair in v.list() {
            self.f64(pair.list()[0].real());
            self.f64(pair.list()[1].real());
        }
    }

    fn numbers(&mut self, v: &Value) {
        self.count(v.list().len());
        for x in v.list() {
            self.f64(x.real());
        }
    }

    /// El árbol en orden, hijos antes que padres, que se refieren a ellos por su posición; la raíz es la última.
    fn function(&mut self, f: &Value) {
        let mut nodes = Vec::new();
        Out::node(f, &mut nodes);
        self.count(nodes.len());
        for node in nodes {
            self.0.extend_from_slice(&node);
        }
    }

    fn node(f: &Value, nodes: &mut Vec<Vec<u8>>) -> usize {
        let mut o = Out(Vec::new());
        let kind = f.field("kind");
        match kind.name() {
            "Type2" => {
                o.u8(0);
                let domain = kind.field("domain").list();
                o.f64(domain[0].real());
                o.f64(domain[1].real());
                o.numbers(kind.field("c0"));
                o.numbers(kind.field("c1"));
                o.f64(kind.field("n").real());
                o.opt(kind.field("range").some(), |o, r| o.pairs(r));
            }
            "Type4" => {
                o.u8(1);
                let program = kind.field("program");
                let forms = program.field("forms").list();
                o.count(forms.len());
                for form in forms {
                    o.count(form.list().len());
                    for instr in form.list() {
                        o.instruction(instr);
                    }
                }
                let segments = program.field("segments").list();
                o.count(segments.len());
                for s in segments {
                    o.u32(s.int() as u32);
                }
                o.u64(kind.field("inputs").int() as u64);
                o.u64(kind.field("outputs").int() as u64);
                o.pairs(kind.field("domain"));
                o.pairs(kind.field("range"));
            }
            "Array" => {
                o.u8(2);
                let funcs = kind.field("funcs").list();
                let children: Vec<usize> = funcs.iter().map(|g| Out::node(g, nodes)).collect();
                o.count(children.len());
                for c in children {
                    o.count(c);
                }
                o.u64(kind.field("inputs").int() as u64);
                o.u64(kind.field("outputs").int() as u64);
            }
            "GrayToRgb" => {
                o.u8(3);
                let child = Out::node(kind.field("inner"), nodes);
                o.count(child);
            }
            "Converted" => {
                o.u8(6);
                let child = Out::node(kind.field("inner"), nodes);
                o.count(child);
                o.u8(u8::from(kind.field("device_formula").name() == "true"));
                o.space(kind.field("space"));
            }
            "Extended" => {
                let outer = kind.first();
                let inner = outer.first();
                match outer.name() {
                    "Sampled" => {
                        o.u8(4);
                        o.pairs(inner.field("domain"));
                        o.pairs(inner.field("range"));
                        let size = inner.field("size").list();
                        o.count(size.len());
                        for s in size {
                            o.u64(s.int() as u64);
                        }
                        o.u32(inner.field("bits").int() as u32);
                        o.pairs(inner.field("encode"));
                        o.pairs(inner.field("decode"));
                        let data: Vec<u8> = inner.field("data").list().iter().map(|b| b.int() as u8).collect();
                        o.bytes(&data);
                    }
                    "Stitched" => {
                        o.u8(5);
                        let domain = inner.field("domain").list();
                        o.f64(domain[0].real());
                        o.f64(domain[1].real());
                        o.opt(inner.field("range").some(), |o, r| o.pairs(r));
                        let parts = inner.field("parts").list();
                        let children: Vec<usize> = parts.iter().map(|g| Out::node(g, nodes)).collect();
                        o.count(children.len());
                        for c in children {
                            o.count(c);
                        }
                        o.numbers(inner.field("bounds"));
                        o.pairs(inner.field("encode"));
                    }
                    other => panic!("función extendida desconocida: {other}"),
                }
            }
            other => panic!("función desconocida: {other}"),
        }
        nodes.push(o.0);
        nodes.len() - 1
    }

    /// Un `color::Space`, que no es público entero: también de su `Debug`.
    fn space(&mut self, v: &Value) {
        match v.name() {
            "Gray" => self.u8(0),
            "Rgb" => self.u8(1),
            "Cmyk" => self.u8(2),
            "Lab" => {
                self.u8(3);
                let lab = v.first();
                for x in lab.field("white").list().iter().chain(lab.field("range").list()) {
                    self.f64(x.real());
                }
            }
            "Calibrated" => {
                self.u8(4);
                let inner = v.first();
                if inner.name() == "Gray" {
                    self.u8(0);
                    self.f64(inner.field("gamma").real());
                } else {
                    self.u8(1);
                    for x in inner.field("gamma").list() {
                        self.f64(x.real());
                    }
                    for row in inner.field("matrix").list() {
                        for x in row.list() {
                            self.f64(x.real());
                        }
                    }
                }
            }
            "Indexed" => {
                self.u8(5);
                let indexed = v.first();
                self.space(indexed.field("base"));
                self.u8(indexed.field("hival").int() as u8);
                let table: Vec<u8> = indexed.field("table").list().iter().map(|b| b.int() as u8).collect();
                self.bytes(&table);
            }
            "Tint" => {
                self.u8(6);
                let tint = v.first();
                self.u64(tint.field("components").int() as u64);
                let kind = tint.field("kind");
                match kind.name() {
                    "Nothing" => self.u8(0),
                    "All" => self.u8(1),
                    _ => {
                        self.u8(2);
                        self.space(kind.field("space"));
                        self.function(kind.field("transform"));
                    }
                }
            }
            other => panic!("espacio desconocido: {other}"),
        }
    }

    fn instruction(&mut self, v: &Value) {
        const OPS: [&str; 41] = [
            "Add", "Sub", "Mul", "Div", "Idiv", "Mod", "Neg", "Abs", "Ceiling", "Floor", "Round", "Truncate", "Sqrt",
            "Sin", "Cos", "Atan", "Exp", "Ln", "Log", "Cvi", "Cvr", "Eq", "Ne", "Gt", "Ge", "Lt", "Le", "And", "Or",
            "Xor", "Not", "Bitshift", "Pop", "Exch", "Dup", "Copy", "Index", "Roll", "", "", "",
        ];
        match v.name() {
            "Push" => {
                let value = v.first();
                match value.name() {
                    "Int" => {
                        self.u8(0);
                        self.u32(value.first().int() as i32 as u32);
                    }
                    "Real" => {
                        self.u8(1);
                        self.f64(value.first().real());
                    }
                    "Bool" => {
                        self.u8(2);
                        self.u8(u8::from(value.first().name() == "true"));
                    }
                    other => panic!("valor desconocido: {other}"),
                }
            }
            "Op" => {
                self.u8(3);
                let name = v.first().name();
                self.u8(OPS.iter().position(|&o| o == name).unwrap_or_else(|| panic!("operador {name}")) as u8);
            }
            "Jump" => {
                self.u8(4);
                self.u64(v.first().int() as u64);
            }
            "JumpIfFalse" => {
                self.u8(5);
                self.u64(v.first().int() as u64);
            }
            other => panic!("instrucción desconocida: {other}"),
        }
    }

    fn mask(&mut self, text: &str) {
        let v = Value::parse(text);
        self.u8(u8::from(v.field("alpha").name() == "true"));
        for b in v.field("backdrop").list() {
            self.u32(b.int() as u32);
        }
        self.opt(v.field("transfer").some(), |o, table| {
            o.count(table.list().len());
            for x in table.list() {
                o.u32(x.int() as u32);
            }
        });
    }
}

/// Añade a `o` el volcado de `scene`, que ya debe venir de `materialized`.
pub fn scene(o: &mut Out, scene: &Scene, view: &View, samples: u32, seed: u32) {
    o.0.extend_from_slice(b"TSD1");
    o.u32(view.width);
    o.u32(view.height);
    o.matrix(&view.page_to_pixel);
    o.u32(samples);
    o.u32(seed);
    o.u32(scene.root.0);
    o.count(scene.nodes.len());
    for node in &scene.nodes {
        o.opt(node.bbox, |o, r| o.rect(r));
        o.opt(node.group, |o, g| {
            o.u8(u8::from(g.isolated));
            o.u8(u8::from(g.knockout));
        });
        o.count(node.ops.len());
        for op in &node.ops {
            match *op {
                Op::Fill { path, to_node, rule, paint, state } => {
                    o.u8(0);
                    o.u32(path.0);
                    o.u32(to_node.0);
                    o.u8(u8::from(matches!(rule, FillRule::EvenOdd)));
                    o.u32(paint.0);
                    o.u32(state.0);
                }
                Op::Stroke { path, to_node, style, paint, state } => {
                    o.u8(1);
                    for x in [path.0, to_node.0, style.0, paint.0, state.0] {
                        o.u32(x);
                    }
                }
                Op::Shade { shading, to_node, state } => {
                    o.u8(2);
                    for x in [shading.0, to_node.0, state.0] {
                        o.u32(x);
                    }
                }
                Op::Image { image, to_node, state } => {
                    o.u8(3);
                    for x in [image.0, to_node.0, state.0] {
                        o.u32(x);
                    }
                }
                Op::Glyphs { run, state } => {
                    o.u8(4);
                    o.u32(run.0);
                    o.u32(state.0);
                }
                Op::Child { node, to_node, state } => {
                    o.u8(5);
                    for x in [node.0, to_node.0, state.0] {
                        o.u32(x);
                    }
                }
            }
        }
    }
    let paths: Vec<_> = (0..).map_while(|i| scene.paths.get(PathId(i))).collect();
    o.count(paths.len());
    for path in paths {
        let mut verbs = Vec::new();
        let mut points = Vec::new();
        for segment in path.segments() {
            match segment {
                Segment::Move(p) => {
                    verbs.push(0u8);
                    points.push(p);
                }
                Segment::Line(p) => {
                    verbs.push(1);
                    points.push(p);
                }
                Segment::Cubic(a, b, c) => {
                    verbs.push(2);
                    points.extend([a, b, c]);
                }
                Segment::Close => verbs.push(3),
            }
        }
        o.count(verbs.len());
        o.0.extend_from_slice(&verbs);
        o.count(points.len());
        for p in points {
            o.f64(p.x);
            o.f64(p.y);
        }
    }
    o.count(scene.states.len());
    for s in &scene.states {
        o.u32(s.clip.map_or(u32::MAX, |c| c.0));
        o.u8(s.blend as u8);
        o.f32(s.fill_alpha);
        o.f32(s.stroke_alpha);
        o.opt(s.soft_mask.as_ref(), |o, m| {
            o.u32(m.node.0);
            o.matrix(&m.to_node);
            o.opt(m.params.as_ref(), |o, p| o.mask(&format!("{p:?}")));
        });
    }
    o.count(scene.clips.len());
    for c in &scene.clips {
        o.u32(c.parent.map_or(u32::MAX, |p| p.0));
        o.u32(c.path.0);
        o.matrix(&c.to_node);
        o.u8(u8::from(matches!(c.rule, FillRule::EvenOdd)));
    }
    o.count(scene.shadings.len());
    for s in &scene.shadings {
        o.opt(s.background, |o, b| {
            for x in b {
                o.f32(x);
            }
        });
        o.opt(s.bbox, |o, r| o.rect(r));
        match &s.kind {
            ShadingKind::FunctionBased { domain, matrix, function } => {
                o.u8(0);
                o.reals(domain);
                o.matrix(matrix);
                o.function(&Value::parse(&format!("{function:?}")));
            }
            ShadingKind::Axial { coords, domain, function, extend } => {
                o.u8(1);
                o.reals(coords);
                o.reals(domain);
                o.function(&Value::parse(&format!("{function:?}")));
                o.u8(u8::from(extend[0]));
                o.u8(u8::from(extend[1]));
            }
            ShadingKind::Radial { coords, domain, function, extend } => {
                o.u8(2);
                o.reals(coords);
                o.reals(domain);
                o.function(&Value::parse(&format!("{function:?}")));
                o.u8(u8::from(extend[0]));
                o.u8(u8::from(extend[1]));
            }
            ShadingKind::LatticeMesh { columns, rows, vertices } => {
                o.u8(match vertices {
                    MeshVertices::Decoded(_) => 3,
                    MeshVertices::Packed(_) => 4,
                    MeshVertices::Compact(_) => 5,
                });
                o.u32(*columns);
                o.u32(*rows);
                match vertices {
                    MeshVertices::Decoded(_) => mesh(o, vertices),
                    MeshVertices::Packed(p) => {
                        tables(o, p.tables());
                        o.bytes(p.raw().as_flattened());
                    }
                    MeshVertices::Compact(c) => {
                        tables(o, c.tables());
                        o.bytes(&compact_bytes(c));
                    }
                }
            }
        }
    }
    o.count(scene.images.len());
    for image in &scene.images {
        o.u32(image.width);
        o.u32(image.height);
        o.u8(u8::from(image.interpolate));
        match &image.data {
            ImageData::Rgb(rgb) => {
                o.u8(0);
                o.bytes(rgb);
            }
            ImageData::Masked { rgb, alpha } => {
                o.u8(1);
                o.bytes(rgb);
                o.u32(alpha.width);
                o.u32(alpha.height);
                o.u8(u8::from(alpha.interpolate));
                o.u8(u8::from(alpha.replaces_soft_mask));
                o.bytes(&alpha.data);
            }
            ImageData::Pending(_) => o.u8(2),
            // Comprimida: `u32` y bytes, y el predictor (0, o 1 y `u8:png u32:colors u32:bits u32:columns`).
            ImageData::Flate { source, range, predictor, .. } => {
                o.u8(3);
                match source.get(range.clone()) {
                    Some(raw) => {
                        o.bytes(raw);
                        o.u8(1);
                    }
                    None => {
                        o.bytes(&[]);
                        o.u8(0);
                    }
                }
                match predictor {
                    Some(predictor) => {
                        let value = Value::parse(&format!("{predictor:?}"));
                        o.u8(1);
                        o.u8(u8::from(value.field("png").name() == "true"));
                        for name in ["colors", "bits", "columns"] {
                            o.u32(value.field(name).int() as u32);
                        }
                    }
                    None => o.u8(0),
                }
            }
        }
    }
    o.count(scene.strokes.len());
    for s in &scene.strokes {
        o.f64(s.width);
        o.u8(s.cap as u8);
        o.u8(s.join as u8);
        o.f64(s.miter_limit);
        o.count(s.dash.len());
        o.reals(&s.dash);
        o.f64(s.dash_phase);
    }
    o.count(scene.matrices.len());
    for m in &scene.matrices {
        o.matrix(m);
    }
    o.count(scene.paints.len());
    for p in &scene.paints {
        match p {
            Paint::Rgb(c) => {
                o.u8(0);
                for &x in c {
                    o.f32(x);
                }
            }
            Paint::Tiling(t) => {
                o.u8(1);
                o.u32(t.0);
            }
            Paint::Mark => o.u8(2),
        }
    }
    o.count(scene.tilings.len());
    for t in &scene.tilings {
        o.u32(t.cell.0);
        o.matrix(&t.to_node);
        o.rect(t.bbox);
        o.f64(t.x_step);
        o.f64(t.y_step);
    }
    o.count(scene.runs.len());
    for r in &scene.runs {
        o.matrix(&r.to_node);
        o.u32(r.paint.0);
        o.u32(r.glyphs.start);
        o.u32(r.glyphs.end);
    }
    o.count(scene.glyphs.len());
    for g in &scene.glyphs {
        o.u32(g.glyph.0);
        o.f32(g.x);
    }
    o.u64(scene.lost_text.chars);
    o.count(scene.lost_text.fonts.len());
    for font in &scene.lost_text.fonts {
        o.bytes(font.as_bytes());
    }
    o.u8(u8::from(scene.alpha_is_shape));
    o.u32(scene.skipped);
}

fn mesh(o: &mut Out, vertices: &MeshVertices) {
    let n = vertices.vertex_count();
    o.count(n);
    for i in 0..n {
        let v = vertices.vertex(i);
        o.f32(v.x);
        o.f32(v.y);
        o.0.extend_from_slice(&v.color);
    }
}

/// Las tablas de una malla: el `Decode` de x e y si da justo esos valores, o las tablas enteras.
fn tables(o: &mut Out, t: &VertexTables) {
    let ends = |v: &[f32; 65536]| (f64::from(v[0]), f64::from(v[65535]));
    let (x, y) = (ends(&t.x), ends(&t.y));
    let again = VertexTables::new(&[x, y, (0.0, 1.0), (0.0, 1.0), (0.0, 1.0)]);
    let same = |a: &[f32; 65536], b: &[f32; 65536]| a.iter().zip(b).all(|(a, b)| a.to_bits() == b.to_bits());
    if same(&again.x, &t.x) && same(&again.y, &t.y) {
        o.u8(0);
        o.reals(&[x.0, x.1, y.0, y.1]);
    } else {
        o.u8(1);
        for &v in t.x.iter().chain(t.y.iter()) {
            o.f32(v);
        }
    }
    for c in [&t.r, &t.g, &t.b] {
        o.0.extend_from_slice(c);
    }
}

/// El flujo de siete bytes por vértice de un almacén compacto. De un color solo se ve el ya convertido, así que se toma el
/// primer byte crudo que lo da.
fn compact_bytes(c: &CompactVertices) -> Vec<u8> {
    let t = c.tables();
    let back = |table: &[u8; 256]| {
        let mut out = [0u8; 256];
        for raw in (0..256).rev() {
            out[usize::from(table[raw])] = raw as u8;
        }
        out
    };
    let (r, g, b) = (back(&t.r), back(&t.g), back(&t.b));
    let mut out = Vec::with_capacity(c.len() * 7);
    for i in 0..c.len() {
        let (x, y) = c.raw_xy_at(i);
        let color = c.get(i).color;
        out.extend_from_slice(&x.to_be_bytes());
        out.extend_from_slice(&y.to_be_bytes());
        out.extend_from_slice(&[r[usize::from(color[0])], g[usize::from(color[1])], b[usize::from(color[2])]]);
    }
    out
}
