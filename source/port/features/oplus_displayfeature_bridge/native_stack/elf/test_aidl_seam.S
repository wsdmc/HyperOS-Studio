.arch armv8.5-a
.section .ro,"a"
.incbin "original_ro.bin"
.section .log,"ax"
b test_log
.section .dlopen,"ax"
b test_dlopen
.section .dlsym,"ax"
b test_dlsym
.section .conversion,"ax"
.incbin "conversion.bin"
.section .converter,"ax"
b test_converter
.section .real_converter,"ax"
.incbin "converter.bin"
.section .epilogue,"ax"
.incbin "poll_epilogue.bin"
.section .seam,"ax"
.incbin "seam.bin"
.section .slot,"aw",%nobits
.skip 24
.section .activate,"ax"
.incbin "activate.bin"
.section .batch,"ax"
.incbin "batch.bin"
.section .prepare,"ax"
.incbin "prepare.bin"
.section .connect,"ax"
.incbin "connect_prologue.bin"
// Exact original prologue followed by its ABI-equivalent epilogue.
ldp x20,x19,[sp,#272]
ldp x22,x21,[sp,#256]
ldp x24,x23,[sp,#240]
ldp x28,x25,[sp,#224]
ldp x29,x30,[sp,#208]
add sp,sp,#288
autiasp
mov w0,#1
ret
.section .status,"ax"
b test_status
.section .destructor,"ax"
b test_destructor
.section .wake,"ax"
b test_wake
.section .text,"ax"
.global _start
_start:
mov x19,#19
mov x20,#20
mov x21,#21
mov x22,#22
mov x23,#23
mov x24,#24
mov x25,#25
mov x26,#26
mov x27,#27
mov x28,#28
mov x29,#29
// Initialization happens on connect, before the threadLoop fallback logger.
adr x0,wrapper
mov x1,#1234
bl original_connect
cmp w0,#1
b.ne fail
bl check_preserved
mov x0,#3
mov x1,#101
mov x2,#102
bl cwb_init_entry
bl check_preserved
bl test_poll
cmp x0,#3
b.ne fail
bl check_preserved
// A zero/error/injected return goes directly to the original epilogue.
bl test_poll_bypass
cmn x0,#32
b.ne fail
bl check_preserved
adr x0,wrapper
mov w1,#27
movk w1,#1,lsl #16
mov w2,#1
bl original_activate
cbnz w0,fail
bl check_preserved
adr x0,wrapper
mov w1,#27
movk w1,#1,lsl #16
mov x2,#200
mov x3,#19
bl original_batch
cbnz w0,fail
bl check_preserved
adr x8,return_value
mov w9,#-5
str w9,[x8]
adr x0,wrapper
mov w1,#27
movk w1,#1,lsl #16
mov w2,#0
bl original_activate
cmn w0,#5
b.ne fail
bl check_preserved
adr x0,wrapper
str xzr,[x0,#16]
mov w1,#27
movk w1,#1,lsl #16
mov w2,#1
bl original_activate
cmn w0,#19
b.ne fail
bl check_preserved
adr x0,wrapper
bl original_prepare
adr x8,wrapper
ldrb w9,[x8,#8]
cmp w9,#1
b.ne fail
bl check_preserved
// Verify successful path totals before testing independent loader failures.
adr x8,counts
ldr w9,[x8]
cmp w9,#1 // one batch callback, bypass never calls it
b.ne fail
ldr w9,[x8,#4]
cmp w9,#1 // one log fallback
b.ne fail
ldr w9,[x8,#8]
cmp w9,#1 // connect loaded exactly once
b.ne fail
ldr w9,[x8,#12]
cmp w9,#6 // connect reset + 3 activate + batch + prepare reset
b.ne fail
// Four independent loader failures: no library, no symbols, each partial export.
mov x24,#1
0: adr x8,phase
str w24,[x8]
adrp x8,cwb_callback_slot
add x8,x8,:lo12:cwb_callback_slot
stp xzr,xzr,[x8]
str xzr,[x8,#16]
adr x0,wrapper
mov x1,#1234
bl original_connect
adrp x8,cwb_callback_slot
add x8,x8,:lo12:cwb_callback_slot
ldr x9,[x8]
cbnz x9,fail
ldr x9,[x8,#16]
cbnz x9,fail
bl test_poll
cmp x0,#3
b.ne fail
// Missing runtime must preserve the original direct control path.
adr x0,wrapper
adr x8,hal_object
str x8,[x0,#16]
mov w1,#27
movk w1,#1,lsl #16
mov w2,#1
bl original_activate
cmn w0,#5
b.ne fail
add x24,x24,#1
cmp x24,#5
b.ne 0b
adr x8,counts
ldr w9,[x8]
cmp w9,#1
b.ne fail
mov x0,#0
mov x8,#93
svc #0
check_preserved:
cmp x19,#19
b.ne fail
cmp x20,#20
b.ne fail
cmp x21,#21
b.ne fail
cmp x22,#22
b.ne fail
cmp x23,#23
b.ne fail
cmp x24,#24
b.ne fail
cmp x25,#25
b.ne fail
cmp x28,#28
b.ne fail
cmp x29,#29
b.ne fail
ret
test_poll:
paciasp
sub sp,sp,#240
stp x29,x30,[sp,#160]
str x25,[sp,#176]
stp x24,x23,[sp,#192]
stp x22,x21,[sp,#208]
stp x20,x19,[sp,#224]
add x29,sp,#160
adr x19,events
mov x21,#3
adr x22,aidl_events
b original_conversion
test_poll_bypass:
paciasp
sub sp,sp,#240
stp x29,x30,[sp,#160]
str x25,[sp,#176]
stp x24,x23,[sp,#192]
stp x22,x21,[sp,#208]
stp x20,x19,[sp,#224]
add x29,sp,#160
mov x21,#-32
b original_epilogue
test_converter:
bti c
adr x8,aidl_events
adr x9,events
adr x10,conversion_index
ldr x11,[x10]
mov x12,#96
madd x8,x11,x12,x8
cmp x0,x8
b.ne fail
mov x12,#104
madd x9,x11,x12,x9
cmp x1,x9
b.ne fail
add x11,x11,#1
cmp x11,#3
csel x11,xzr,x11,eq
str x11,[x10]
b original_converter
test_callback:
bti c
adr x8,events
cmp x0,x8
b.ne fail
cmp x1,#3
b.ne fail
adr x8,aidl_events
cmp x2,x8
b.ne fail
adr x9,expected_events
mov x10,#312
1: ldrb w11,[x0],#1
ldrb w12,[x9],#1
cmp w11,w12
b.ne fail
subs x10,x10,#1
b.ne 1b
adr x8,counts
ldr w9,[x8]
add w9,w9,#1
str w9,[x8]
mov x0,#900
mov x1,#901
mov x2,#902
mov x8,#908
mov x9,#909
cmp x0,#1000
ret
test_log:
bti c
cmp x0,#3
b.ne fail
cmp x1,#101
b.ne fail
cmp x2,#102
b.ne fail
adr x8,counts
ldr w9,[x8,#4]
add w9,w9,#1
str w9,[x8,#4]
ret
test_dlopen:
bti c
cmp w1,#2
b.ne fail
adr x8,expected_library
2: ldrb w9,[x0],#1
ldrb w10,[x8],#1
cmp w9,w10
b.ne fail
cbnz w9,2b
adr x8,counts
ldr w9,[x8,#8]
add w9,w9,#1
str w9,[x8,#8]
adr x8,phase
ldr w9,[x8]
cmp w9,#1
mov x0,#123
csel x0,xzr,x0,eq
ret
test_dlsym:
bti c
cmp x0,#123
b.ne fail
mov x12,x1
adr x8,expected_symbol
3: ldrb w9,[x1],#1
ldrb w10,[x8],#1
cmp w9,w10
b.ne control_symbol
cbnz w9,3b
adr x0,test_callback
mov w13,#4
b symbol_found
control_symbol:
mov x1,x12
adr x8,expected_control
4: ldrb w9,[x1],#1
ldrb w10,[x8],#1
cmp w9,w10
b.ne fail
cbnz w9,4b
adr x0,test_control
mov w13,#3
symbol_found:
adr x8,phase
ldr w9,[x8]
cmp w9,#2
csel x0,xzr,x0,eq
cmp w9,w13
csel x0,xzr,x0,eq
ret
test_control:
bti c
adr x8,wrapper
cmp x0,x8
b.ne fail
adr x8,counts
ldr w9,[x8,#12]
add w9,w9,#1
str w9,[x8,#12]
cmp w1,#2
b.eq reset_control
mov w8,#27
movk w8,#1,lsl #16
cmp w2,w8
b.ne fail
cbnz w1,batch_control
cmp x3,#1
b.hi fail
cbnz x4,fail
mov w1,w2
mov w2,w3
mov x16,x5
br x16
batch_control:
cmp w1,#1
b.ne fail
cmp x3,#200
b.ne fail
cmp x4,#19
b.ne fail
mov w1,w2
mov x2,x3
mov x3,x4
mov x16,x6
br x16
reset_control:
cmn w2,#1
b.ne fail
cbnz x3,fail
cbnz x4,fail
mov x0,#0
ret
test_hal_activate:
bti c
adr x10,hal_object
cmp x0,x10
b.ne fail
mov w10,#27
movk w10,#1,lsl #16
cmp w1,w10
b.ne fail
cmp w2,#1
b.hi fail
mov x10,#123
str x10,[x8]
ret
test_hal_batch:
bti c
cmp x2,#200
b.ne fail
cmp x3,#19
b.ne fail
mov w2,#1
b test_hal_activate
test_status:
bti c
ldr x8,[x0]
cmp x8,#123
b.ne fail
adr x8,return_value
ldr w0,[x8]
ret
test_destructor:
bti c
cmp x0,#123
b.ne fail
mov x0,#1234
ret
test_wake:
bti c
cmp x0,#123
b.ne fail
mov w8,#65536
cmp w1,w8
b.ne fail
ret
fail:
mov x0,#1
mov x8,#93
svc #0
expected_library: .asciz "/system/lib64/libop13_cwb_runtime_v2.so"
expected_symbol: .asciz "op13_cwb_runtime_after_aidl_v3"
expected_control: .asciz "op13_cwb_runtime_control_aidl_v3"
.section .data,"aw"
.balign 16
conversion_index: .quad 0
phase: .word 0
counts: .word 0,0,0,0
.balign 16
events: .skip 312
aidl_events: .incbin "aidl_events.bin"
expected_events: .incbin "native_events.bin"
.balign 16
return_value: .word 0
.balign 16
hal_vtable: .skip 48
.quad test_hal_activate,test_hal_batch
hal_object: .quad hal_vtable
wrapper: .quad 0,0,hal_object
.skip 40
.quad 123

.section .note.gnu.property,"a",%note
.balign 8
.long 4,16,5
.asciz "GNU"
.long 0xc0000000,4
.long 3,0
