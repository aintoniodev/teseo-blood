
// Sondas de `comparar/referencia`: lo de arriba es copia de `src/shading.rs`.
pub fn probe_thin(data: &[u8], width: usize, size: usize, most: usize) -> Result<(Vec<u8>, usize), Error> {
    thin::thin(data, (width, size), most)
}
pub fn probe_budget(room: usize) -> usize {
    thin::budget(room)
}
pub fn probe_axial(p: Point, coords: [f64; 4], domain: [f64; 2], extend: [bool; 2]) -> Option<f64> {
    axial::parameter(p, coords, domain, extend)
}
pub fn probe_radial(p: Point, coords: [f64; 6], domain: [f64; 2], extend: [bool; 2]) -> Option<f64> {
    radial_parameter(p, coords, domain, extend)
}
pub fn probe_mesh(bytes: &[u8], params: &MeshParams, general: Option<bool>) -> Result<(u32, u32, MeshVertices), Error> {
    let m = match general {
        None => LatticeMesh::decode(bytes, params)?,
        Some(g) => decode_mesh(bytes, params, g)?,
    };
    Ok((m.columns, m.rows, m.vertices))
}
pub fn probe_params(bpc: u32, bpcomp: u32, components: usize, decode: Vec<(f64, f64)>, vpr: u32) -> MeshParams {
    MeshParams { bits_per_coordinate: bpc, bits_per_component: bpcomp, components, decode, vertices_per_row: vpr }
}
pub fn probe_compact(
    cols: usize,
    chunks: &[(u64, &[u8])],
    total: usize,
    rows: usize,
    decode: &[(f64, f64)],
) -> Result<Option<CompactVertices>, Error> {
    let builder = compact::CompactBuilder::new(cols);
    for &(off, bytes) in chunks {
        builder.push_chunk(off, bytes);
    }
    builder.finish(total, rows, vertices::VertexTables::new(decode))
}
pub use compact::SlabView;
pub fn probe_layout(c: &CompactVertices) -> (usize, usize, usize, usize, Vec<SlabView<'_>>) {
    compact::probe_layout(c)
}
