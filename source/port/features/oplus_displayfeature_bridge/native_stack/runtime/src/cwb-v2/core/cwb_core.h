#pragma once
#include "cwb_binder_death.h"
#include <stdint.h>
#include <stddef.h>
namespace cwb {
struct Rect { int32_t left,top,right,bottom; };
// CwbService::calcPixelsRGB output classification, not Binder/service errors.
constexpr uint32_t kPureRegion=1U, kBlackWhiteRegion=2U;
constexpr uint32_t kKnownSampleFlags=kPureRegion|kBlackWhiteRegion;
struct Sample { int rgb[3]{}; uint32_t flags=0; int64_t start_ns=0,end_ns=0; int32_t loading=0; };
struct Calibration { bool valid=false; long double white[9][4]{}; };
struct Result { int level=-1; long double linearity[4]{},leak[4]{},corrected[4]{}; double lux=0,ir=0; };
// Output is assigned only on success. Nine words are required for this weighted profile.
int decode_sample(int service_error,const int32_t* words,size_t count,Sample* out);
Rect profile_rect(); // normalized ROI encoded by the original FloatRect overload
int overlap(const Sample&,int64_t als_start_ns,int64_t exposure_ns,int64_t delay_ns,double* ratio);
long double polynomial35(const long double*,long double x,int r,int g,int b);
long double polynomial20(const long double*,int r,int g,int b);
int compensate(int brightness,const Sample&,const Calibration&,const long double raw[4],Result*);
// OnePlus AIDL v2 transport, owned by caller; serialize calls for a Client instance.
class Client {
public:
    Client()=default; ~Client();
    Client(const Client&)=delete; Client& operator=(const Client&)=delete;
    int capture(Sample*); void disconnect();
    int observe_availability(uint64_t generation,void (*notify)(uint64_t,int));
    void set_death_watch(uint64_t generation,DeathNotify notify){death_generation_=generation;death_notify_=notify;}
private:
    int connect();
    void* binder_=nullptr;void* death_=nullptr;void* callback_=nullptr;
    uint64_t death_generation_=0;DeathNotify death_notify_=nullptr;
};
}
