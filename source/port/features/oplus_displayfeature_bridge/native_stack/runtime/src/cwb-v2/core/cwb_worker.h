#pragma once
#include "cwb_core.h"
#include "cwb_sensor_feature.h"
#include <pthread.h>
#include <atomic>
namespace cwb {
// Runtime v2 issues these only after current observations pass its guard.
// The legacy ownership field means this process's worker claim; stock CWB
// permits multiple clients and supplies availability including FOD policy.
struct SamplingLease {
 uint64_t epoch=0,lifecycle_generation=0;
 int32_t raw_handle=-1;
 int64_t start_boottime_ns=0;
 bool exact_profile=false,raw_stream=false,clock_verified=false;
 bool subscribed=false,display_on=false,pwm=false,main_panel=false;
 bool no_factory_fod_flash=false,exclusive_screenshot_owner=false;
 bool cct_subscribed=false;
};
// Injectable transport only for offline tests. Production uses actual clients.
struct WorkerTransport {
 void* context=nullptr;
 int (*calibration)(void*,Calibration*)=nullptr;
 int (*capture)(void*,Sample*)=nullptr;
 int (*feedback)(void*,const Sample&,uint16_t)=nullptr;
 void (*disconnect)(void*)=nullptr;
};
// One process-wide worker. start/cancel/join/destruction are host control-thread
// methods; join can wait for a non-cancellable synchronous Binder transaction.
// FMQ and Binder death callbacks use cancel only, never join/start.
class SamplingWorker {
public:
 SamplingWorker();
 explicit SamplingWorker(const WorkerTransport&);
 ~SamplingWorker();
 SamplingWorker(const SamplingWorker&)=delete;
 SamplingWorker& operator=(const SamplingWorker&)=delete;
 int start(const SamplingLease&);
 void cancel();
 int join();
 int result()const{return result_.load(std::memory_order_acquire);}
 uint32_t feedback_count()const{return feedback_count_.load();}
private:
 static void* entry(void*);
 void run();
 bool wait_interval();
 WorkerTransport transport_{};
 Client cwb_{};SensorFeatureClient feature_{};
 SamplingLease lease_{};
 pthread_t thread_{};bool joinable_=false;
 pthread_mutex_t wake_mutex_=PTHREAD_MUTEX_INITIALIZER;
 pthread_cond_t wake_cond_{};
 bool cond_ready_=false;
 std::atomic<bool> cancelled_{false},launched_{false};
 std::atomic<int> result_{0};
 std::atomic<uint32_t> feedback_count_{0};
};
}
