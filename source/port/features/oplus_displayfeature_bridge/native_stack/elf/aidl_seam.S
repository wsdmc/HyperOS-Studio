// Exact Android AIDL SensorHalWrapper seam; offline ELF patch, no runtime writes.
.arch armv8.5-a
.section .text.seam,"ax",%progbits
.balign 16
.global cwb_init_entry
cwb_init_entry:
 bti c
 paciasp
 stp x29,x30,[sp,#-16]!
 mov x29,sp
 bl original_log
 bl cwb_ensure_loaded
 ldp x29,x30,[sp],#16
 autiasp
 ret
// Also called from AIDL connect, before initializeSensorList/first activation.
// 0=unattempted, 1=loader in progress, 2=complete (success or fail-closed).
cwb_ensure_loaded:
 bti c
 paciasp
 stp x29,x30,[sp,#-48]!
 stp x19,x20,[sp,#16]
 stp x21,x22,[sp,#32]
 mov x29,sp
 adrp x19,cwb_callback_slot
 add x19,x19,:lo12:cwb_callback_slot
 add x20,x19,#8
0: ldaxr x8,[x20]
 cbnz x8,3f
 mov x9,#1
 stlxr w10,x9,[x20]
 cbnz w10,0b
 adr x0,cwb_library_name
 mov w1,#2
 bl original_dlopen
 cbz x0,1f
 mov x21,x0
 adr x1,cwb_batch_name
 bl original_dlsym
 mov x22,x0
 cbz x22,1f
 mov x0,x21
 adr x1,cwb_control_name
 bl original_dlsym
 cbz x0,1f
 add x8,x19,#16
 stlr x0,[x8]
 stlr x22,[x19]
1: mov x9,#2
 stlr x9,[x20]
 b 4f
3: clrex
 cmp x8,#1
 b.ne 4f
 yield
 ldar x8,[x20]
 b 3b
4: ldp x19,x20,[sp,#16]
 ldp x21,x22,[sp,#32]
 ldp x29,x30,[sp],#48
 autiasp
 ret
.balign 16
.global cwb_batch_entry
cwb_batch_entry:
 bti j
 // Flags from original SUBS are untouched: repeat original b.ne first.
 b.ne original_conversion_loop
 stp x29,x30,[sp,#-16]!
 mov x29,sp
 adrp x8,cwb_callback_slot
 add x8,x8,:lo12:cwb_callback_slot
 ldar x8,[x8]
 cbz x8,5f
 mov x9,#104
 msub x0,x21,x9,x19
 mov x1,x21
 mov x9,#96
 msub x2,x21,x9,x22
 blr x8
5: ldp x29,x30,[sp],#16
 b original_poll_epilogue
.balign 16
.global cwb_activate_entry
cwb_activate_entry:
 bti j
 // Original PACIASP remains; no original frame was allocated yet.
 stp x29,x30,[sp,#-16]!
 mov x29,sp
 mov w3,w2
 mov w2,w1
 mov w1,#0
 mov x4,#0
 bl cwb_dispatch_control
 ldp x29,x30,[sp],#16
 autiasp
 ret
.balign 16
.global cwb_config_entry
cwb_config_entry:
 bti j
 stp x29,x30,[sp,#-16]!
 mov x29,sp
 mov x4,x3
 mov x3,x2
 mov w2,w1
 mov w1,#1
 bl cwb_dispatch_control
 ldp x29,x30,[sp],#16
 autiasp
 ret
.balign 16
.global cwb_connect_entry
cwb_connect_entry:
 bti j
 // Called before HAL connect; keep its callback argument and original PAC LR.
 stp x29,x30,[sp,#-32]!
 stp x19,x20,[sp,#16]
 mov x29,sp
 mov x19,x0
 mov x20,x1
 bl cwb_ensure_loaded
 mov x0,x19
 mov w1,#2
 mov w2,#-1
 mov x3,#0
 mov x4,#0
 bl cwb_dispatch_control
 mov x0,x19
 mov x1,x20
 ldp x19,x20,[sp,#16]
 ldp x29,x30,[sp],#32
 sub sp,sp,#288
 b original_connect_body
.balign 16
.global cwb_reconnect_entry
cwb_reconnect_entry:
 bti j
 paciasp
 stp x29,x30,[sp,#-32]!
 str x19,[sp,#16]
 mov x29,sp
 mov x19,x0
 mov w1,#2
 mov w2,#-1
 mov x3,#0
 mov x4,#0
 bl cwb_dispatch_control
 mov x0,x19
 ldr x19,[sp,#16]
 ldp x29,x30,[sp],#32
 autiasp
 mov w8,#1
 b original_prepare_body
cwb_dispatch_control:
 bti c
 adrp x8,cwb_control_slot
 add x8,x8,:lo12:cwb_control_slot
 ldar x16,[x8]
 cbz x16,6f
 adr x5,cwb_call_original_activate
 adr x6,cwb_call_original_batch
 // IP0 preserves a call-compatible branch type into BTI/PAC function entries.
 br x16
6: cmp w1,#2
 b.eq 7f
 cbnz w1,8f
 mov w1,w2
 mov w2,w3
 b cwb_call_original_activate
8: mov w1,w2
 mov x2,x3
 mov x3,x4
 b cwb_call_original_batch
7: mov w0,#0
 ret
.balign 16
.global cwb_call_original_activate
cwb_call_original_activate:
 bti c
 paciasp
 stp x29,x30,[sp,#-32]!
 b original_activate_body
.balign 16
.global cwb_call_original_batch
cwb_call_original_batch:
 bti c
 paciasp
 stp x29,x30,[sp,#-32]!
 b original_batch_body
cwb_library_name: .asciz "/system/lib64/libop13_cwb_runtime_v2.so"
cwb_batch_name: .asciz "op13_cwb_runtime_after_aidl_v3"
cwb_control_name: .asciz "op13_cwb_runtime_control_aidl_v3"
