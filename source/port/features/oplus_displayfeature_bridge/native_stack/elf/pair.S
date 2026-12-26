// Xiaomi addColorMode, after obtaining the chosen mode's actual intent list.
// Keep original key on stack: map (P3,303) to advertised P3/304, etc.
// Search/fallback still runs against the real HWC list; no capabilities added.
.arch armv8.5-a
.section .pair,"ax"
.global pair_entry
pair_entry:
 bti j
 cmp w21,#9 // requested mode must be DISPLAY_P3
 b.ne 1f
 cmp w27,#9 // selected mode must also be DISPLAY_P3, not a gamut fallback
 b.ne 1f
 cmp w20,#301
 b.eq 2f
 cmp w20,#303
 b.eq 2f
 cmp w20,#307
 b.ne 1f
2: add w20,w20,#1
1: mov w0,#4 // replay the only replaced instruction
 b original_resume
