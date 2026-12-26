#pragma once
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
// Single main-panel session. Caller owns capture/sensor lifecycle. Start only
// after confirming exact profile, unmodified raw stream, same BOOTTIME clock,
// single screenshot owner and current HAL calibration. Merely dlopening this
// library does not start a session, sensor, worker or Binder call.
// white is row-major W_VIEW_[R/G/B/C]_[0..8], not profile coefficients.
int op13_cwb_begin_v1(uint64_t epoch,int32_t raw_handle,const double* white,size_t count,int cct_enabled);
// New host/worker starts bind to a captured lifecycle generation, including
// calibration performed asynchronously. A mismatch never silently refreshes it.
uint64_t op13_cwb_lifecycle_generation_v1(void);
// A delayed old service-death notification cannot revoke a new generation.
void op13_cwb_revoke_at_v1(uint64_t lifecycle);
int op13_cwb_begin_at_v1(uint64_t epoch,int32_t raw_handle,const double* white,
                        size_t count,int cct_enabled,uint64_t lifecycle);
int op13_cwb_end_v1(uint64_t epoch);
// Worker-side validation before each new capture/feedback operation.
int op13_cwb_capture_allowed_v1(uint64_t epoch);
// Call after tx8 exact written byte count. A raw sequence still must confirm it.
// words are the ICwbService v2 9-int screenshot result (service_error==0).
int op13_cwb_record_written_v1(uint64_t epoch,uint16_t sequence,const int32_t* words,size_t count);
// Observation only: phase0 before a real HIDL activation, phase1 its checked
// status, phase2 before reconnect. Does not authorize/start a CWB session.
// Every before/reconnect invalidates an active session even if its mutex is busy.
void op13_cwb_lifecycle_v1(uintptr_t wrapper,int32_t handle,int32_t enabled,
                         int32_t status,uint32_t phase);
// ABI consumed by the injected normal-FMQ veneer. Always nonblocking trylock;
// no session/lock contention/error leaves incoming sensor bytes unchanged.
void op13_cwb_after_fmq_v1(void* events,size_t count);
// New exact seam also supplies the retained80-byte HIDL input buffer.
// Do not mix this and the old after_fmq route within one session.
void op13_cwb_after_hidl_v1(void* events,size_t count,const void* hidl_events);
#ifdef __cplusplus
}
#endif
