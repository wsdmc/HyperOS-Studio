import build_root as b
b.copy_tree(b.NDK/'toolchains/llvm/prebuilt/linux-x86_64/lib64/clang/14.0.7/share')
c=b.Copier()
c.copy(b.NDK/'toolchains/llvm/prebuilt/linux-x86_64/bin/ld')
b.copy_tree(b.NDK/'toolchains/llvm/prebuilt/linux-x86_64/lib64/clang/14.0.7/lib/linux/aarch64',excludes=('lldb-server',))
