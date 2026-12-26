#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <dlfcn.h>
#include <android/log.h>
#ifndef OP13_PACKAGE_INDEX
#error OP13_PACKAGE_INDEX must come from donor CHI catalogue
#endif
extern const void *metadata_lock(const void *) __asm__("_ZNK7android14CameraMetadata10getAndLockEv");
extern int metadata_unlock(const void *, const void *) __asm__("_ZNK7android14CameraMetadata6unlockEPK15camera_metadata");
extern int metadata_update(void *, uint32_t, const unsigned char *, size_t) __asm__("_ZN7android14CameraMetadata6updateEjPKhm");
extern uint64_t get_camera_metadata_vendor_id(const void *);
extern const char *get_local_camera_metadata_section_name_vendor_id(uint32_t, uint64_t);
extern const char *get_local_camera_metadata_tag_name_vendor_id(uint32_t, uint64_t);
extern int get_local_camera_metadata_tag_type_vendor_id(uint32_t, uint64_t);
typedef struct { const char *data; size_t count; } PackageView;
typedef PackageView (*PackageFn)(void);
/* C17 CHI proves packageName index 46, BYTE, count 128. Section base is
 * deliberately obtained from Android's registered per-provider descriptor.
 * No camera provider is loaded or started by this library. */
__attribute__((visibility("default"))) void op13_inject(void *metadata) {
    void *bridge = dlopen("libsatbridge.so", RTLD_NOW | RTLD_LOCAL);
    if (!bridge) return;
    PackageFn current = (PackageFn)dlsym(bridge, "oplus_pkg_get_current");
    if (!current) { dlclose(bridge); return; }
    PackageView pkg = current();
    if (!pkg.data || pkg.count != sizeof("com.oplus.camera") ||
        memcmp(pkg.data, "com.oplus.camera", sizeof("com.oplus.camera"))) {
        dlclose(bridge); return;
    }
    const void *raw = metadata_lock(metadata);
    uint64_t id = get_camera_metadata_vendor_id(raw);
    uint32_t found = 0;
    for (uint32_t section = 0x8000; section <= 0xffff; ++section) {
        uint32_t tag = (section << 16) | OP13_PACKAGE_INDEX;
        const char *name = get_local_camera_metadata_section_name_vendor_id(tag, id);
        if (!name || strcmp(name, "com.oplus")) continue;
        name = get_local_camera_metadata_tag_name_vendor_id(tag, id);
        if (name && !strcmp(name, "packageName") &&
            get_local_camera_metadata_tag_type_vendor_id(tag, id) == 0) {
            found = tag; break;
        }
    }
    int unlock_status = metadata_unlock(metadata, raw);
    int status = -2;
    if (found && !unlock_status)
        status = metadata_update(metadata, found, (const unsigned char *)pkg.data, pkg.count);
    __android_log_print(found && !status ? ANDROID_LOG_INFO : ANDROID_LOG_ERROR,
        "OP13C17Camera", "packageName tag=0x%08x vendor=%llu update=%d unlock=%d",
        found, (unsigned long long)id, status, unlock_status);
    dlclose(bridge);
}
