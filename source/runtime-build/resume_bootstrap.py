"""Resume only this task's interrupted initial bootstrap after package extraction."""
import build_root as b

copier=b.Copier()
b.python_packages()
b.gcc_tools(copier)
b.ndk_tools(copier)
b.copy_tree(b.PORT)
b.busybox(copier)
b.guest_files(copier)
copier.seed_tree(b.ROOT)
copier.close()
b.configs()
b.kernel_and_initrd()
print('STAGED',b.measure(b.ROOT),'ELF',len(copier.dependencies),flush=True)
