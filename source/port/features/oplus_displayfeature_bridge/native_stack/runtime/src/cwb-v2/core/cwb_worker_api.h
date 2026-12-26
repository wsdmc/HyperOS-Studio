#pragma once
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
// All bits0..9 must be independently established by the current system host:
// bit0 profile,1 raw,2 clock,3 subscription,4 display,5 PWM,6 main,
// 7 no factory/FOD/flash,8 exclusive screenshots,9 host lifecycle binding.
// Use field mapping documented in WORKER_CANDIDATE.md. Bit10 is CCT subscriber.
struct Op13CwbSamplingLeaseV1 {
 uint32_t size,version;
 uint64_t epoch,lifecycle_generation;
 int64_t start_boottime_ns;
 int32_t raw_handle;
 uint32_t verified_flags;
};
// No host currently calls this API. Start is control-thread only; no retries.
int op13_cwb_sampler_start_v1(const struct Op13CwbSamplingLeaseV1*);
// Atomic invalidation and wake only: safe from external death notification.
void op13_cwb_sampler_cancel_v1(void);
// Control thread only: can block until an in-flight Binder transaction returns.
int op13_cwb_sampler_join_v1(void);
int op13_cwb_sampler_result_v1(void);
#ifdef __cplusplus
}
#endif
