#pragma once
#ifdef __ANDROID__
#include <android/log.h>
#include <atomic>
#include <time.h>
// Each call site emits at most once per minute. Never log calibration values.
#define CWB_LOG_RATE(...) do { \
 static std::atomic<long long> cwb_last{0};timespec cwb_time{}; \
 clock_gettime(CLOCK_BOOTTIME,&cwb_time); \
 long long cwb_now=cwb_time.tv_sec+1,cwb_old=cwb_last.load(); \
 if((!cwb_old||cwb_now-cwb_old>=60)&&cwb_last.compare_exchange_strong(cwb_old,cwb_now)) \
  __android_log_print(ANDROID_LOG_INFO,"Op13Cwb",__VA_ARGS__); \
} while(0)
#else
#define CWB_LOG_RATE(...) do {} while(0)
#endif
