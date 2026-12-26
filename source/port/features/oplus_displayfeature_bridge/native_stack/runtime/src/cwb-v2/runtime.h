#pragma once
#include <stdint.h>
#include <stddef.h>
#include "core/cwb_worker_api.h"
#ifdef __cplusplus
extern "C" {
#endif
// No start-by-bitmask interface. Unknown observations always inhibit sampling.
enum Op13CwbFact { CWB_UNKNOWN=-1, CWB_FALSE=0, CWB_TRUE=1 };
enum Op13CwbBlock {
 CWB_BLOCK_BINDING=1, CWB_BLOCK_SUBSCRIPTION=2, CWB_BLOCK_RAW=4,
 CWB_BLOCK_HOST=8, CWB_BLOCK_DISPLAY=16, CWB_BLOCK_FOD=32,
 CWB_BLOCK_FLASH=64, CWB_BLOCK_OWNER=128, CWB_BLOCK_WORKER=256,
 CWB_BLOCK_SERVICE=512
};
// Compiled profile and audited raw-source contract, bound by nativeInit.
struct Op13CwbSourceBindingV2 {
 uint32_t size,version;
 uint64_t revision;
 int32_t exact_profile,raw_source_boottime;
};
// Same-process system_server observer, not an exported Binder/property command.
// revision increases before publishing each display/torch observation.
// fod_clear and screenshot_exclusive are retained ABI diagnostics only;
// availability from stock CwbService supplies its FOD-layer policy.
// display physical ID must match one of the two OP13 main-panel IDs.
struct Op13CwbHostObservationV2 {
 uint32_t size,version;
 uint64_t host_instance,revision,display_id;
 int64_t observed_boottime_ns;
 int32_t display_on,fod_clear,flash_clear,screenshot_exclusive;
 int32_t cct_subscribed,reserved;
};
struct Op13CwbRuntimeStatusV2 {
 uint32_t size,version,blocked,subscribed;
 uint64_t host_instance,host_revision,epoch,lifecycle;
 int32_t raw_handle,last_start_result;
};
int op13_cwb_runtime_bind_v2(const struct Op13CwbSourceBindingV2*);
int op13_cwb_runtime_host_v2(const struct Op13CwbHostObservationV2*);
void op13_cwb_runtime_host_lost_v2(uint64_t host_instance);
// Exact HIDL seam targets. They consume actual checked activate return values.
void op13_cwb_runtime_lifecycle_v2(uintptr_t,int32_t,int32_t,int32_t,uint32_t);
void op13_cwb_runtime_after_hidl_v2(void*,size_t,const void*);
// Dedicated control thread only. Never called in FMQ or a Binder death callback.
int op13_cwb_runtime_pump_v2(void);
int op13_cwb_runtime_guard_v2(void);
int op13_cwb_runtime_status_v2(struct Op13CwbRuntimeStatusV2*);
uint64_t op13_cwb_runtime_service_connect_v2(void);
void op13_cwb_runtime_service_available_v2(uint64_t connection,int available);
void op13_cwb_runtime_service_registered_v2(uint64_t connection);
int op13_cwb_runtime_observer_start_v2(void);
#ifdef __cplusplus
}
#endif
