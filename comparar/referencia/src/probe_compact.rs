
// Sonda de `comparar/referencia`: lo de arriba es copia de `src/shading/compact.rs`.
pub struct SlabView<'a> {
    pub endpoints: &'a [u8],
    pub residuals: &'a [u16],
    pub bits: &'a [u64],
    pub overflows: &'a [(u32, [u8; RAW_INTERIOR_BYTES])],
    pub extents: &'a [[u16; 4]],
}

pub(super) fn probe_layout(c: &CompactVertices) -> (usize, usize, usize, usize, Vec<SlabView<'_>>) {
    let i = &c.inner;
    let slabs = i
        .slabs
        .iter()
        .map(|s| SlabView {
            endpoints: &s.endpoints,
            residuals: &s.residuals,
            bits: &s.overflow_bits,
            overflows: &s.overflows,
            extents: &s.extents,
        })
        .collect();
    (i.cols, i.rows, i.spans_per_row, i.endpoints_per_row, slabs)
}
