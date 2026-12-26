.text
.global op13_configure_hook
op13_configure_hook:
 sub sp, sp, #0x20
 stp x29, x30, [sp]
 str x19, [sp, #0x10]
 mov x29, sp
 adr x0, library
 mov w1, #2
.global call_dlopen
call_dlopen:
 bl call_dlopen
 cbz x0, done
 adr x1, method
.global call_dlsym
call_dlsym:
 bl call_dlsym
 cbz x0, done
 mov x16, x0
 mov x0, x28
 blr x16
done:
 ldr x19, [sp, #0x10]
 ldp x29, x30, [sp]
 add sp, sp, #0x20
 ldr x8, [x19, #0x2f8]
.global resume_configure
resume_configure:
 b resume_configure
library: .asciz "libop13tag.so"
method: .asciz "op13_inject"
.balign 4
