/* Inline ARM64 stub for the dynamically validated scalar-return block in AssetManager2.
 * All registers and stack offsets are resolved live from the target ROM's ELF.
 */
#ifndef MIUI_RESOURCE_ID
#error A verified screen-off resource ID is required
#endif
#ifndef MIO_AOC_PROPERTY
#define MIO_AOC_PROPERTY 0
#endif
#ifndef DATA_W
#define DATA_W w10
#endif
#ifndef RESID_W
#define RESID_W w20
#endif
#ifndef TYPE_W
#define TYPE_W w8
#define TYPE_X x8
#endif
#ifndef SAVE_PAIR_X
#define SAVE_PAIR_X x9
#endif
#ifndef DATA_SP_OFF
#define DATA_SP_OFF 4
#endif
#ifndef PKG_SP_OFF
#define PKG_SP_OFF 0xa0
#endif
#ifndef S0_W
#define S0_W w11
#define S0_X x11
#endif
#ifndef S1_W
#define S1_W w12
#define S1_X x12
#endif
#ifndef S2_W
#define S2_W w13
#define S2_X x13
#endif
#ifndef S3_X
#define S3_X x14
#endif

.text
.p2align 2
.globl screen_off_gate
.type screen_off_gate, %function
screen_off_gate:
    ldr     DATA_W, [sp, #DATA_SP_OFF] // replay the replaced scalar data load
    cbnz    DATA_W, .Lreturn
    movz    S0_W, #(MIUI_RESOURCE_ID & 0xffff)
    movk    S0_W, #((MIUI_RESOURCE_ID >> 16) & 0xffff), lsl #16
    eor     S0_W, RESID_W, S0_W
    cbnz    S0_W, .Lreturn
    and     S0_W, TYPE_W, #0xff        // original strb consumes only the low byte
    mov     S1_W, #0x12                // Res_value::TYPE_INT_BOOLEAN
    eor     S0_W, S0_W, S1_W
    cbnz    S0_W, .Lreturn
    mrs     S3_X, nzcv

    /* FindEntryResult::package_name. GetResourceName verifies the placement
     * and libc++ string representation before the patcher admits this ABI.
     */
    ldr     S0_X, [sp, #PKG_SP_OFF]
    cbz     S0_X, .Lflags
    ldrb    S1_W, [S0_X]
    tbnz    S1_W, #0, .Llong
    cmp     S1_W, #24                  // short string length 12, shifted by 1
    b.ne    .Lflags
    add     S0_X, S0_X, #1
    b       .Lcompare
.Llong:
    ldp     S1_X, S0_X, [S0_X, #8]     // length and character pointer
    cmp     S1_X, #12
    b.ne    .Lflags
    cbz     S0_X, .Lflags
.Lcompare:
    movz    S2_X, #0x6e61
    movk    S2_X, #0x7264, lsl #16
    movk    S2_X, #0x696f, lsl #32
    movk    S2_X, #0x2e64, lsl #48     // "android." as little-endian bytes
    ldr     S1_X, [S0_X]
    cmp     S1_X, S2_X
    b.ne    .Lflags
    movz    S2_W, #0x696d
    movk    S2_W, #0x6975, lsl #16     // "miui"
    ldr     S1_W, [S0_X, #8]
    cmp     S1_W, S2_W
#if MIO_AOC_PROPERTY
    b.ne    .Lflags
    /* Only the authenticated scalar path reaches here. Preserve live caller-saved
     * registers across __system_property_get and leave a full 96-byte buffer. */
    sub     sp, sp, #224
    stp     x0, x1, [sp, #96]
    stp     x2, x3, [sp, #112]
    stp     x4, x5, [sp, #128]
    stp     x6, x7, [sp, #144]
    stp     TYPE_X, SAVE_PAIR_X, [sp, #160]
    stp     q0, q1, [sp, #176]
    stp     S3_X, x30, [sp, #208]
    adr     x0, .Lproperty
    mov     x1, sp
    strb    wzr, [sp]
    .inst   0x94000000                 // generator binds __system_property_get@plt
    ldrb    DATA_W, [sp]
    mov     S0_W, #'1'
    cmp     w0, #1
    ccmp    DATA_W, S0_W, #0, eq
    csetm   DATA_W, eq
    ldp     S3_X, x30, [sp, #208]
    ldp     q0, q1, [sp, #176]
    ldp     TYPE_X, SAVE_PAIR_X, [sp, #160]
    ldp     x6, x7, [sp, #144]
    ldp     x4, x5, [sp, #128]
    ldp     x2, x3, [sp, #112]
    ldp     x0, x1, [sp, #96]
    add     sp, sp, #224
#else
    csetm   DATA_W, eq                 // Android true = 0xffffffff; false = 0
#endif
.Lflags:
    msr     nzcv, S3_X
#if MIO_AOC_PROPERTY
    b       .Lreturn
.Lproperty:
    .asciz  "ro.miui.support.aon.faceaoc"
    .p2align 2
#endif
.Lreturn:
    .inst   0x14000000                 // generator connects this B to resume_va
.size screen_off_gate, . - screen_off_gate
