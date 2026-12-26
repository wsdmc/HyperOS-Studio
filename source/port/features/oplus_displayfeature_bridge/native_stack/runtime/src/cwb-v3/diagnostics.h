#pragma once
#include <stddef.h>
#include <stdint.h>
// Counters contain no raw sensor values, ROI pixels, calibration, or app data.
enum CwbDiagKey {
 CWB_D_AIDL_BATCHES, CWB_D_RAW_SEEN, CWB_D_ALIAS_SEEN, CWB_D_RAW_VALID,
 CWB_D_RAW_REJECTED, CWB_D_LAYOUT_REJECTED, CWB_D_ALIAS_MISSING_RAW,
 CWB_D_CONFLICT, CWB_D_PIPELINE_COMPUTED, CWB_D_RAW_COMMITTED,
 CWB_D_ALIAS_COMMITTED, CWB_D_CAPTURE_REQUESTED, CWB_D_CAPTURE_OK,
 CWB_D_TX8_REQUESTED, CWB_D_TX8_OK, CWB_D_RECORD_OK,
 CWB_D_SEQUENCE_MATCH, CWB_D_COMPENSATED, CWB_D_FORCE_COMPENSATED,
 CWB_D_REUSED, CWB_D_LIFECYCLE_CALLS, CWB_D_RAW_SEQUENCE_ZERO,
 CWB_D_RAW_SEQUENCE_NONZERO,CWB_D_RAW_LATEST,CWB_D_RAW_FORCE,CWB_D_CAPTURE_ACCEPTED,CWB_D_COUNT
};
void cwb_diag_add(CwbDiagKey key,uint64_t amount=1);
void cwb_diag_error(int stage,int error);
uint64_t cwb_diag_get(CwbDiagKey key);
void cwb_diag_append(char* out,size_t size);
// Read-only rendering API. No command can alter guards or start a worker.
extern "C" int op13_cwb_runtime_diagnostic_v3(char*,size_t);
