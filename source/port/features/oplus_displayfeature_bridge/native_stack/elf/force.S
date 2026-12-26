// Read-only, local per-frame decision. No persistent state is changed.
// Entry: x20=refresh args, w21=original best dataspace, w23=HDR virtual.
// Scratch: w8 (displaced load), w9/w10 (dead at the original continuation).
.arch armv8.5-a
.section .force,"ax"
.global force_entry
force_entry:
 bti j
 ldr w8,[x20,#100]
 ldr w9,[x20,#96]
 cmp w9,#301
 b.ne normal
 cmp w8,#7
 b.eq expert
 cmp w8,#9
 b.ne normal
expert:
 ldur w10,[x29,#-4]
 cbnz w10,skip_force
 cbnz w23,skip_force
 mov w9,#0x8810000
 cmp w21,w9
 b.eq normal
 mov w9,#0x88a0000
 cmp w21,w9
 b.ne skip_force
normal:
 b original_resume
skip_force:
 b after_force
