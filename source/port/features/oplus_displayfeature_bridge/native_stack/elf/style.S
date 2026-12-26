// Exact Xiaomi picker seam. A requested SDR style is not an HDR intent.
// w22=raw HDR dataspace; w23=HDR virtual output; w0=secure result;
// w20=selected composition dataspace. Only x9 scratch is clobbered.
.arch armv8.5-a
.section .style,"ax"
.global style_entry
style_entry:
 bti j
 cmp w2,#301
 b.eq style
 cmp w2,#303
 b.eq style
 cmp w2,#307
 b.ne resume
style:
 // Keep the stock COLORIMETRIC selector for any HDR content, including
 // client-composited HDR and legacy-HDR paths with a nominal SDR output.
 cbnz w22,stock_default
 cbnz w23,stock_default
 tbnz w0,#0,stock_default
 mov w9,#0x8810000
 cmp w20,w9
 b.eq resume
 mov w9,#0x88a0000
 cmp w20,w9
 b.eq resume
stock_default:
 mov w2,#0
resume:
 cmp w2,#2 // replay displaced instruction, restore exact downstream flags
 b original_resume
