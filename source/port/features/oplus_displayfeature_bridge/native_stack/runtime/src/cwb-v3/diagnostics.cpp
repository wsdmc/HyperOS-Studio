#include "diagnostics.h"
#include <atomic>
#include <cstdio>
namespace {
std::atomic<uint64_t> counters[CWB_D_COUNT]{};
std::atomic<int> last_stage{0},last_error{0};
}
void cwb_diag_add(CwbDiagKey key,uint64_t n){if(key>=0&&key<CWB_D_COUNT)counters[key].fetch_add(n,std::memory_order_relaxed);}
void cwb_diag_error(int stage,int error){if(error){last_stage=stage;last_error=error;}}
uint64_t cwb_diag_get(CwbDiagKey key){return key>=0&&key<CWB_D_COUNT?counters[key].load(std::memory_order_relaxed):0;}
void cwb_diag_append(char* out,size_t size){
 if(!out||!size)return;
 std::snprintf(out,size," aidl=%llu raw_seen=%llu alias_seen=%llu raw_valid=%llu raw_rejected=%llu layout_rejected=%llu alias_missing_raw=%llu conflict=%llu pipeline=%llu raw_updated=%llu alias_updated=%llu capture_req=%llu capture_ok=%llu tx8_req=%llu tx8_ok=%llu record_ok=%llu seq_match=%llu compensated=%llu force_compensated=%llu reused=%llu lifecycle_calls=%llu last_stage=%d last_errno=%d",
  (unsigned long long)cwb_diag_get(CWB_D_AIDL_BATCHES),(unsigned long long)cwb_diag_get(CWB_D_RAW_SEEN),
  (unsigned long long)cwb_diag_get(CWB_D_ALIAS_SEEN),(unsigned long long)cwb_diag_get(CWB_D_RAW_VALID),
  (unsigned long long)cwb_diag_get(CWB_D_RAW_REJECTED),(unsigned long long)cwb_diag_get(CWB_D_LAYOUT_REJECTED),
  (unsigned long long)cwb_diag_get(CWB_D_ALIAS_MISSING_RAW),(unsigned long long)cwb_diag_get(CWB_D_CONFLICT),
  (unsigned long long)cwb_diag_get(CWB_D_PIPELINE_COMPUTED),(unsigned long long)cwb_diag_get(CWB_D_RAW_COMMITTED),
  (unsigned long long)cwb_diag_get(CWB_D_ALIAS_COMMITTED),(unsigned long long)cwb_diag_get(CWB_D_CAPTURE_REQUESTED),
  (unsigned long long)cwb_diag_get(CWB_D_CAPTURE_OK),(unsigned long long)cwb_diag_get(CWB_D_TX8_REQUESTED),
  (unsigned long long)cwb_diag_get(CWB_D_TX8_OK),(unsigned long long)cwb_diag_get(CWB_D_RECORD_OK),
  (unsigned long long)cwb_diag_get(CWB_D_SEQUENCE_MATCH),(unsigned long long)cwb_diag_get(CWB_D_COMPENSATED),
  (unsigned long long)cwb_diag_get(CWB_D_FORCE_COMPENSATED),(unsigned long long)cwb_diag_get(CWB_D_REUSED),
  (unsigned long long)cwb_diag_get(CWB_D_LIFECYCLE_CALLS),last_stage.load(),last_error.load());
 const size_t used=__builtin_strlen(out);
 if(used<size)std::snprintf(out+used,size-used," raw_seq0=%llu raw_seq_nonzero=%llu raw_latest=%llu raw_force=%llu capture_accepted=%llu",
  (unsigned long long)cwb_diag_get(CWB_D_RAW_SEQUENCE_ZERO),(unsigned long long)cwb_diag_get(CWB_D_RAW_SEQUENCE_NONZERO),
  (unsigned long long)cwb_diag_get(CWB_D_RAW_LATEST),(unsigned long long)cwb_diag_get(CWB_D_RAW_FORCE),
  (unsigned long long)cwb_diag_get(CWB_D_CAPTURE_ACCEPTED));
}
