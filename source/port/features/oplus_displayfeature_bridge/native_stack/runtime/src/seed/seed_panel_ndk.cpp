#include "seed_panel_ndk.h"
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <dlfcn.h>
namespace op13_seed {
namespace {
constexpr char kDescriptor[] = "vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature";
constexpr char kService[] = "vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature/default";
void* created(void*) { return nullptr; }
void destroyed(void*) {}
binder_status_t incoming(AIBinder*, transaction_code_t, const AParcel*, AParcel*) {
    return STATUS_UNKNOWN_TRANSACTION;
}
struct Parcel { AParcel* value = nullptr; ~Parcel() { if (value) AParcel_delete(value); } };
int normalized(int value) { return value <= 0 ? value : -EPROTO; }
}
NdkSeedPanel::~NdkSeedPanel() { disconnect(); }
void NdkSeedPanel::disconnect() { if (binder_) AIBinder_decStrong(binder_); binder_ = nullptr; }
int NdkSeedPanel::connect() {
    if (binder_) return 0;
    static const AIBinder_Class* cls = AIBinder_Class_define(kDescriptor, created, destroyed, incoming);
    if (!cls) return -ENOMEM;
    using Check = AIBinder* (*)(const char*);
    auto check = reinterpret_cast<Check>(dlsym(RTLD_DEFAULT, "AServiceManager_checkService"));
    if (!check) return -ENOSYS;
    AIBinder* binder = check(kService);
    if (!binder) return -ENODEV;
    if (!AIBinder_associateClass(binder, cls)) { AIBinder_decStrong(binder); return -EPROTO; }
    binder_ = binder; return 0;
}
Submission NdkSeedPanel::submit(int seed) {
    reply_ = {};
    Submission result;
    if (seed != 100 && seed != 101 && seed != 102) { result.status = -EINVAL; return result; }
    result.status = connect(); if (result.status) return result;
    Parcel input, output;
    binder_status_t status = AIBinder_prepareTransaction(binder_, &input.value);
    const int32_t words[] = {4, 1, seed}; // primary feature, array length, value
    for (int word : words) if (status == STATUS_OK) status = AParcel_writeInt32(input.value, word);
    if (status != STATUS_OK) {
        reply_.transport = status; result.status = normalized(status);
        if (status == STATUS_DEAD_OBJECT) disconnect();
        return result;
    }
    result.dispatched = true;
    status = AIBinder_transact(binder_, 2, &input.value, &output.value, 0x10000000U);
    reply_.transport = status;
    if (status != STATUS_OK) {
        result.status = normalized(status); if (status == STATUS_DEAD_OBJECT) disconnect(); return result;
    }
    if (!output.value) { result.status = -EPROTO; return result; }
    AStatus* aidl = nullptr;
    status = AParcel_readStatusHeader(output.value, &aidl);
    if (status != STATUS_OK || !aidl) {
        if (aidl) AStatus_delete(aidl);
        result.status = status == STATUS_OK ? -EPROTO : normalized(status); return result;
    }
    reply_.exception = AStatus_getExceptionCode(aidl);
    reply_.service_specific = AStatus_getServiceSpecificError(aidl);
    const bool ok = AStatus_isOk(aidl);
    status = AStatus_getStatus(aidl);
    AStatus_delete(aidl);
    if (!ok) {
        reply_.transport = status; result.status = status ? normalized(status) : -EREMOTEIO;
        if (status == STATUS_DEAD_OBJECT) disconnect(); return result;
    }
    status = AParcel_readInt32(output.value, &reply_.remote);
    reply_.has_remote = status == STATUS_OK;
    if (status != STATUS_OK) { result.status = normalized(status); return result; }
    if (AParcel_getDataPosition(output.value) != AParcel_getDataSize(output.value)) {
        result.status = -EPROTO; return result;
    }
    result.status = normalized(reply_.remote);
    // Even zero does not prove DSI or cache contents. Owner retains uncertainty.
    return result;
}
} // namespace op13_seed
