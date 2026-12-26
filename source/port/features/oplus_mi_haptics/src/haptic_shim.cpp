#include "platform_binder_compat.h"
#include "haptic_contract.h"
#include <android/binder_parcel.h>
#include <android/log.h>
#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <dlfcn.h>
#include <fcntl.h>
#include <map>
#include <mutex>
#include <string>
#include <sys/mman.h>
#include <thread>
#include <unistd.h>
#include <vector>
namespace {
constexpr char tag[]="OplusMiHaptics";
constexpr char baseDesc[]="android.hardware.vibrator.IVibrator";
constexpr char miDesc[]="vendor.hardware.vibratorfeature.IVibratorExt";
constexpr char cbDesc[]="android.hardware.vibrator.IVibratorCallback";
constexpr char rtpCbDesc[]="vendor.aac.hardware.richtap.vibrator.IRichtapCallback";
constexpr binder_flags_t privateFlag=0x10000000;
using DefineFn=AIBinder_Class*(*)(const char*,AIBinder_Class_onCreate,AIBinder_Class_onDestroy,AIBinder_Class_onTransact);
using ExtensionFn=binder_status_t(*)(AIBinder*,AIBinder*);
DefineFn realDefine;
ExtensionFn realExtension;
AIBinder_Class_onTransact baseDispatch;
AIBinder_Class* baseClass;
AIBinder* baseBinder;
AIBinder* rtpBinder;
AIBinder* rtpCallback;
AIBinder_Class* completeClass;
std::recursive_mutex mutex;
float userStrength=1.0f,directStrength=-1.0f,bclStrength=-1.0f;
std::map<int,float> effectStrength;
struct Wave { std::vector<int8_t> bytes; bool longStereo; };
std::map<int,Wave> waves;
std::atomic<uint64_t> generation{0};
bool playing=false;
bool strengthConfigured=false;
std::condition_variable_any completionChanged;
AIBinder* pendingComplete=nullptr;
std::chrono::steady_clock::time_point completionDeadline;
uint64_t completionToken=0;
bool completionThreadStarted=false;
int rtpPlayCode=0,rtpStopCode=0,rtpGainCode=0;
float clamp(float v,float hi=1.0f) { return std::isfinite(v)?std::clamp(v,0.0f,hi):1.0f; }
void* create(void*) {return nullptr;}
void destroy(void*) {}
binder_status_t ok(AParcel* out) {
    auto* status=AStatus_newOk();auto e=AParcel_writeStatusHeader(out,status);AStatus_delete(status);return e;
}
binder_status_t unsupported(AParcel* out) {
    auto* status=AStatus_fromExceptionCode(EX_UNSUPPORTED_OPERATION);
    auto e=AParcel_writeStatusHeader(out,status);AStatus_delete(status);return e;
}
binder_status_t textReply(AParcel* out,const char* s) {
    auto e=ok(out);return e==STATUS_OK?AParcel_writeString(out,s,strlen(s)):e;
}
binder_status_t rtpCallbackDispatch(AIBinder*,transaction_code_t code,const AParcel* in,AParcel* out) {
    if(code==0xfffffe)return textReply(out,RTP_CB_HASH);
    if(code==0xffffff){auto e=ok(out);return e==STATUS_OK?AParcel_writeInt32(out,2):e;}
    if(code==1){int32_t ack;return AParcel_readInt32(in,&ack);}
    return STATUS_UNKNOWN_TRANSACTION;
}
binder_status_t reject(AIBinder*,transaction_code_t,const AParcel*,AParcel*) {return STATUS_UNKNOWN_TRANSACTION;}
binder_status_t rtpCall(int code,int value=-1,int fd=-1) {
    if(!rtpBinder || !code)return STATUS_NO_INIT;
    AParcel* in=nullptr;AParcel* out=nullptr;
    auto e=AIBinder_prepareTransaction(rtpBinder,&in);
    if(e==STATUS_OK && value>=0)e=AParcel_writeInt32(in,value);
    if(e==STATUS_OK && fd>=0)e=AParcel_writeParcelFileDescriptor(in,fd);
    if(e==STATUS_OK)e=AParcel_writeStrongBinder(in,rtpCallback);
    if(e==STATUS_OK)e=AIBinder_transact(rtpBinder,code,&in,&out,privateFlag|FLAG_ONEWAY);
    else AParcel_delete(in);
    AParcel_delete(out);return e;
}
void stopRtp() {
    generation.fetch_add(1);
    if(playing)rtpCall(rtpStopCode);
    playing=false;
    if(pendingComplete){AIBinder_decStrong(pendingComplete);pendingComplete=nullptr;}
    completionChanged.notify_all();
}
const Wave* waveform(int effect) {
    if(effect<=12)return nullptr;
    auto it=waves.find(effect);if(it!=waves.end())return &it->second;
    char path[160];snprintf(path,sizeof(path),"/odm/etc/vibrator/miui_rtp/effect_%d.bin",effect);
    FILE* f=fopen(path,"rb");if(!f)return nullptr;
    if(fseek(f,0,SEEK_END)){fclose(f);return nullptr;}
    long size=ftell(f);rewind(f);
    if(size<=0 || size>4*1024*1024){fclose(f);return nullptr;}
    std::vector<int8_t> bytes(size);
    bool valid=fread(bytes.data(),1,bytes.size(),f)==bytes.size();fclose(f);
    if(!valid)return nullptr;
    bool longStereo=bytes.size()>24000;
    if(longStereo) {
        // Source's long files use interleaved signed 8-bit stereo at 24 kHz.
        std::vector<int8_t> mono((bytes.size()+1)/2);
        for(size_t i=0;i<mono.size();i++) {
            int l=bytes[i*2],r=i*2+1<bytes.size()?bytes[i*2+1]:l;
            mono[i]=(l+r)/2;
        }
        size_t lead=0,limit=std::min(mono.size(),size_t((effect==192?160:60)*24));
        while(lead<limit && std::abs(int(mono[lead]))<=1)++lead;
        bytes.assign(mono.begin()+lead,mono.end());
    }
    return &waves.emplace(effect,Wave{std::move(bytes),longStereo}).first->second;
}
float consumeStrength(int effect) {
    float s=userStrength;
    if(directStrength>=0){s=directStrength;directStrength=-1;}
    else {
        auto it=effectStrength.find(effect);
        if(it!=effectStrength.end()){if(it->second>0)s*=it->second;effectStrength.erase(it);}
    }
    s=clamp(s);
    if(bclStrength>=0 && s>0.4f)s=clamp(bclStrength);
    return s;
}
void notifyCompletion(AIBinder* callback) {
    if(!callback)return;
    if(AIBinder_associateClass(callback,completeClass)) {
        AParcel* in=nullptr;AParcel* out=nullptr;
        if(AIBinder_prepareTransaction(callback,&in)==STATUS_OK)
            AIBinder_transact(callback,1,&in,&out,privateFlag|FLAG_ONEWAY);
        AParcel_delete(out);
    }
    AIBinder_decStrong(callback);
}
void completionLoop() {
    std::unique_lock<std::recursive_mutex> guard(mutex);
    for(;;) {
        completionChanged.wait(guard,[]{return pendingComplete!=nullptr;});
        auto token=completionToken;auto deadline=completionDeadline;
        if(completionChanged.wait_until(guard,deadline,[token]{return !pendingComplete || completionToken!=token;}))continue;
        auto* callback=pendingComplete;pendingComplete=nullptr;playing=false;
        guard.unlock();notifyCompletion(callback);guard.lock();
    }
}
int play(int effect,AIBinder* callback,bool sliderPreview=false) {
    const auto* source=waveform(effect);
    if(!source || !rtpBinder)return -1;
    auto bytes=source->bytes;bool longWave=source->longStereo;
    if(sliderPreview) {
        if(bytes.size()<179)return -1;
        bytes=std::vector<int8_t>(bytes.begin()+6,bytes.begin()+179);
        longWave=false;
    }
    float scale=consumeStrength(sliderPreview?1:effect);
    float motorScale=(1.0f/3.0f)+(1.30f-1.0f/3.0f)*scale;
    int ceiling=sliderPreview?255:(longWave?136:((effect==162||effect==163)?229:176));
    int amplitude=std::clamp(int(std::lround(ceiling*motorScale)),1,255);
    float waveformGain=sliderPreview?1.0f+0.30f*scale:((effect==162||effect==163)?1.44f:1.0f);
    if(waveformGain>1.001f)
        for(auto& b:bytes)b=std::clamp(int(std::lround(b*waveformGain)),-127,127);
    int fd=memfd_create("miui-haptic-rtp",MFD_CLOEXEC|MFD_ALLOW_SEALING);
    if(fd<0)return -1;
    size_t offset=0;
    while(offset<bytes.size()) {
        ssize_t n=write(fd,bytes.data()+offset,bytes.size()-offset);
        if(n<=0){close(fd);return -1;}offset+=n;
    }
    lseek(fd,0,SEEK_SET);fcntl(fd,F_ADD_SEALS,F_SEAL_SHRINK|F_SEAL_GROW|F_SEAL_WRITE);
    stopRtp();
    auto e=rtpCall(rtpGainCode,amplitude);
    if(e==STATUS_OK)e=rtpCall(rtpPlayCode,-1,fd);
    close(fd);
    if(e!=STATUS_OK)return -1;
    playing=true;
    int duration=std::max(sliderPreview?32:20,int((bytes.size()+23)/24));
    if(callback) {
        AIBinder_incStrong(callback);pendingComplete=callback;
        completionToken=generation.load();
        completionDeadline=std::chrono::steady_clock::now()+std::chrono::milliseconds(duration);
        if(!completionThreadStarted){completionThreadStarted=true;std::thread(completionLoop).detach();}
        completionChanged.notify_all();
    }
    return duration;
}
binder_status_t miDispatch(AIBinder*,transaction_code_t code,const AParcel* in,AParcel* out) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if(code==0xfffffe)return textReply(out,MI_VIB_HASH);
    if(code==0xffffff){auto e=ok(out);return e==STATUS_OK?AParcel_writeInt32(out,1):e;}
    if(code==MI_setAmplitudeExt) {
        float amplitude;int32_t flag;
        if(AParcel_readFloat(in,&amplitude)||AParcel_readInt32(in,&flag))return STATUS_BAD_VALUE;
        if(flag==0) {
            userStrength=clamp(amplitude);strengthConfigured=true;
            __android_log_print(ANDROID_LOG_INFO,tag,"USER strength=%.3f",userStrength);
        }
        else if(flag==1)directStrength=amplitude>=0&&amplitude<=1.5f&&std::isfinite(amplitude)?amplitude:-1;
        else if(flag==2 && amplitude<=0)stopRtp();
        else if(flag==3)bclStrength=amplitude<=0?-1:clamp(amplitude,1.5f);
        return ok(out);
    }
    if(code==MI_configStrengthForEffect) {
        int32_t effect;float strength;
        if(AParcel_readInt32(in,&effect)||AParcel_readFloat(in,&strength))return STATUS_BAD_VALUE;
        effectStrength[effect]=clamp(strength,1.5f);return ok(out);
    }
    if(code==MI_stop){stopRtp();return ok(out);}
    if(code==MI_setUsageExt){int32_t usage;if(AParcel_readInt32(in,&usage))return STATUS_BAD_VALUE;return ok(out);}
    return unsupported(out); // Dynamic JSON play/seek/pause are not raw RTP.
}
bool allocInts(void* data,int32_t size,int32_t** out) {
    if(size<0 || size>10000)return false;
    auto* v=static_cast<std::vector<int32_t>*>(data);v->resize(size);*out=v->data();return true;
}
void setNativeStrength(AIBinder* binder,int effect) {
    if(!baseDispatch)return;
    int strength=std::clamp(int(std::lround(800+1600*consumeStrength(effect))),800,2400);
    AParcel* in=nullptr;AParcel* out=nullptr;
    if(AIBinder_prepareTransaction(binder,&in)==STATUS_OK) {
        AParcel_writeFloat(in,1.0f+strength/2400.0f);
        // Calls our dispatch again, which forwards amplitude to original HAL.
        AIBinder_transact(binder,BASE_setAmplitude,&in,&out,privateFlag);
    }
    AParcel_delete(out);
}
binder_status_t dispatch(AIBinder* binder,transaction_code_t code,const AParcel* in,AParcel* out) {
    std::lock_guard<std::recursive_mutex> guard(mutex);
    if(code==BASE_off || code==BASE_on || code==BASE_compose || code==BASE_composePwle)stopRtp();
    if(code==BASE_getSupportedEffects && rtpBinder) {
        auto e=baseDispatch(binder,code,in,out);
        if(e!=STATUS_OK)return e;
        int end=AParcel_getDataPosition(out);
        AParcel_setDataPosition(out,0);
        AStatus* result=nullptr;std::vector<int32_t> ids;
        bool good=AParcel_readStatusHeader(out,&result)==STATUS_OK && AStatus_isOk(result)
                  && AParcel_readInt32Array(out,&ids,allocInts)==STATUS_OK;
        AStatus_delete(result);
        if(!good){AParcel_setDataPosition(out,end);return e;}
        for(int effect:PACKAGED_EFFECTS)if(effect>12)ids.push_back(effect);
        std::sort(ids.begin(),ids.end());ids.erase(std::unique(ids.begin(),ids.end()),ids.end());
        AParcel_setDataPosition(out,0);
        e=ok(out);return e==STATUS_OK?AParcel_writeInt32Array(out,ids.data(),ids.size()):e;
    }
    if(code==BASE_perform) {
        int pos=AParcel_getDataPosition(in),effect;int8_t strength;AIBinder* callback=nullptr;
        if(AParcel_readInt32(in,&effect) || AParcel_readByte(in,&strength) || AParcel_readStrongBinder(in,&callback))
            return STATUS_BAD_VALUE;
        // Only the official per-effect slider preview takes the short 162 cycle.
        // Ordinary effect 1 remains the actuator's original native waveform.
        bool sliderPreview=effect==1 && effectStrength.count(1);
        int asset=sliderPreview?162:effect;
        if(waveform(asset)) {
            int duration=play(asset,callback,sliderPreview);
            if(callback)AIBinder_decStrong(callback);
            if(duration<0)return unsupported(out);
            auto e=ok(out);return e==STATUS_OK?AParcel_writeInt32(out,duration):e;
        }
        if(callback)AIBinder_decStrong(callback);
        // A native effect also replaces an outstanding custom RTP session.
        stopRtp();
        AParcel_setDataPosition(in,pos);
        // Xiaomi's keyboard scene is effect 7. The source calibration maps it
        // to OnePlus 2: native 7 is a low-amplitude tick, not the keyboard click.
        // Consume configuration under the Xiaomi ID before changing the ID.
        int nativeEffect=effect==7?2:effect;
        bool calibrated=effect>=0 && effect<=12 &&
            (strengthConfigured || directStrength>=0 || effectStrength.count(effect));
        if(nativeEffect!=effect || calibrated) {
            if(calibrated)setNativeStrength(binder,effect);
            if(nativeEffect!=effect) {
                static bool logged=false;
                if(!logged) {
                    __android_log_print(ANDROID_LOG_INFO,tag,
                        "native keyboard route 7 -> 2; calibrated strength range 800..2400");
                    logged=true;
                }
            }
            // On this Oplus HAL, encoded amplitude updates periodic magnitude
            // (this+84). STRONG updates a separate constant field (this+102),
            // so it does not overwrite the stored prebaked gain.
            AParcel* patched=nullptr;
            if(AIBinder_prepareTransaction(binder,&patched)!=STATUS_OK)return STATUS_NO_INIT;
            int argsPosition=AParcel_getDataPosition(patched);
            AParcel_writeInt32(patched,nativeEffect);
            AParcel_writeByte(patched,calibrated?2:strength);
            AIBinder* originalCallback=nullptr;
            AParcel_readInt32(in,&effect);AParcel_readByte(in,&strength);
            AParcel_readStrongBinder(in,&originalCallback);
            AParcel_writeStrongBinder(patched,originalCallback);
            if(originalCallback)AIBinder_decStrong(originalCallback);
            AParcel_setDataPosition(patched,argsPosition);
            auto result=baseDispatch(binder,code,patched,out);
            AParcel_delete(patched);
            return result;
        }
    }
    return baseDispatch(binder,code,in,out);
}
}
extern "C" __attribute__((visibility("default")))
AIBinder_Class* AIBinder_Class_define(const char* descriptor,AIBinder_Class_onCreate onCreate,
                                     AIBinder_Class_onDestroy onDestroy,AIBinder_Class_onTransact onTransact) {
    if(!realDefine)realDefine=reinterpret_cast<DefineFn>(dlsym(RTLD_NEXT,"AIBinder_Class_define"));
    if(!realDefine)return nullptr;
    if(strcmp(descriptor,baseDesc)==0) {
        baseDispatch=onTransact;
        baseClass=realDefine(descriptor,onCreate,onDestroy,dispatch);
        return baseClass;
    }
    return realDefine(descriptor,onCreate,onDestroy,onTransact);
}
extern "C" __attribute__((visibility("default")))
binder_status_t AIBinder_setExtension(AIBinder* binder,AIBinder* extension) {
    if(!realExtension)realExtension=reinterpret_cast<ExtensionFn>(dlsym(RTLD_NEXT,"AIBinder_setExtension"));
    if(!realExtension)return STATUS_NO_INIT;
    if(AIBinder_getClass(binder)!=baseClass || !extension)return realExtension(binder,extension);
    auto* cls=AIBinder_getClass(extension);
    const char* desc=cls?AIBinder_Class_getDescriptor(cls):"";
    if(strcmp(desc,"vendor.oplus.hardware.oplusvibrator.IOplusVibrator")==0) {
        rtpPlayCode=OP_performRtp;rtpStopCode=OP_stop;rtpGainCode=OP_setAmplitude;
    } else if(strcmp(desc,"vendor.aac.hardware.richtap.vibrator.IRichtapVibrator")==0) {
        rtpPlayCode=RT_performRtp;rtpStopCode=RT_stop;rtpGainCode=RT_setAmplitude;
    } else {
        __android_log_print(ANDROID_LOG_ERROR,tag,"Unsupported native extension %s",desc);
        return realExtension(binder,extension);
    }
    baseBinder=binder;AIBinder_incStrong(baseBinder);
    rtpBinder=extension;AIBinder_incStrong(rtpBinder);
    auto* callbackClass=realDefine(rtpCbDesc,create,destroy,rtpCallbackDispatch);
    rtpCallback=AIBinder_new(callbackClass,nullptr);AIBinder_markVintfStability(rtpCallback);
    completeClass=realDefine(cbDesc,create,destroy,reject);
    auto* miClass=realDefine(miDesc,create,destroy,miDispatch);
    AIBinder* shim=AIBinder_new(miClass,nullptr);AIBinder_markVintfStability(shim);
    auto result=realExtension(binder,shim);
    AIBinder_decStrong(shim);
    __android_log_print(ANDROID_LOG_INFO,tag,"Xiaomi strength/RTP extension attached over %s status=%d",desc,result);
    return result;
}
