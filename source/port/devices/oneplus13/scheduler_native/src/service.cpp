#include "bridge.h"
#define RUNTIME_LOG_TAG "SchedulerBridge"
#include "runtime_log.h"
#include "frequency_ordinal.h"
#include <aidl/vendor/xiaomi/hardware/uniperf/BnUniperf.h>
#include <android/binder_ibinder.h>
#include <android/log.h>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <dlfcn.h>
#include <memory>
#include <sstream>
#include <thread>
#include <unistd.h>
#include <array>
#include <csignal>
#include <cstdlib>
#include <fcntl.h>
#include <sys/file.h>
#include <cerrno>
#include <fstream>

using namespace schedbridge;
using Status=ndk::ScopedAStatus;
using Bn=aidl::vendor::xiaomi::hardware::uniperf::BnUniperf;
using I=aidl::vendor::xiaomi::hardware::uniperf::IUniperf;
class ShadowBackend : public Backend {
    int acquire(const Plan&) override {return -1;}
    bool release(int) override {return false;}
};
class Service final : public Bn {
public:
    Service(Backend& b,bool shadow,bool experimental,void (*mark)(AIBinder*),bool systemLocal,std::string modeFile):
        policy_(experimental),engine_(b,monotonicMs),
        shadow_(shadow),mark_(mark),systemLocal_(systemLocal),experimental_(experimental),modeFile_(std::move(modeFile)) {}
    void sweep() {engine_.sweep();}
    void shutdown() {engine_.shutdown();}
    Status perfLockAcquireAsync(int64_t h,int32_t d,const std::vector<int32_t>& a,const std::vector<int32_t>& r) override {
        return request(h,0,policy_.lock(d,a),r,lockInput(d,a));
    }
    Status perfLockAcquireUpdate(int64_t h,int64_t old,int32_t d,const std::vector<int32_t>& a,const std::vector<int32_t>& r) override {
        return request(h,old,policy_.lock(d,a),r,lockInput(d,a));
    }
    Status perfHintAsync(int64_t h,int32_t id,int32_t t,int32_t d,const std::string& u,const std::vector<int32_t>& r) override {
        return request(h,0,hintPolicy(id,t,d,u),r,hintInput(id,t,d));
    }
    Status perfHintUpdate(int64_t h,int64_t old,int32_t id,int32_t t,int32_t d,const std::string& u,const std::vector<int32_t>& r) override {
        return request(h,old,hintPolicy(id,t,d,u),r,hintInput(id,t,d));
    }
    Status perfReleaseAsync(int64_t h,const std::vector<int32_t>& r) override {
        const Owner o=clientKey(AIBinder_getCallingUid(),AIBinder_getCallingPid(),r);
        if(shadow_) {log(h,Code::Planned,"shadow release: no backend touched");return Status::ok();}
        auto result=engine_.release(o,h);log(h,result.code,result.reason);return Status::ok();
    }
    // No fabricated QoS, RTG, feedback or properties. Consumers receive their
    // existing negative/default result; unavailable oneway calls are logged.
    Status perfSetTidQos(int32_t,int32_t,bool,bool* out) override {return noBool(out,"perfSetTidQos");}
    Status perfSetTidQosLevel(int32_t,int32_t,int32_t,bool* out) override {return noBool(out,"perfSetTidQosLevel");}
    Status perfGetPidQos(int32_t,int32_t* out) override {*out=-1;return Status::ok();}
    Status perfGetTidQos(int32_t,int32_t* out) override {*out=-1;return Status::ok();}
    Status perfSetTaskRtg(int32_t,int32_t,bool* out) override {return noBool(out,"perfSetTaskRtg");}
    Status perfResetTaskRtg(int32_t,bool* out) override {return noBool(out,"perfResetTaskRtg");}
    Status perfEnableAsyncBinderFlag(int32_t,bool* out) override {return noBool(out,"perfEnableAsyncBinderFlag");}
    Status perfSetMiSchedRelaxed(int32_t) override {log(0,Code::Unsupported,"perfSetMiSchedRelaxed");return Status::ok();}
    Status perfSetMiSchedSync(int32_t) override {log(0,Code::Unsupported,"perfSetMiSchedSync");return Status::ok();}
    Status perfSetFreqlevel(int64_t h,int32_t d,const std::vector<int32_t>& a,const std::vector<int32_t>& r) override {return request(h,0,frequencyOrdinal(d,a),r,"input_ordinal "+lockInput(d,a));}
    Status perfSetFreqlevelUpdate(int64_t h,int64_t old,int32_t d,const std::vector<int32_t>& a,const std::vector<int32_t>& r) override {return request(h,old,frequencyOrdinal(d,a),r,"input_ordinal "+lockInput(d,a));}
    Status perfGetFeedback(int32_t,const std::string&,int32_t,const std::vector<int32_t>&,int32_t* out) override {*out=-1;return Status::ok();}
    Status perfGetProp(const std::string&,const std::string& fallback,std::string* out) override {*out=fallback;return Status::ok();}
protected:
    ndk::SpAIBinder createBinder() override {
        auto b=Bn::createBinder();mark_(b.get());return b;
    }
    binder_status_t dump(int fd,const char**,uint32_t) override {
        std::string s="Native UniPerf bridge r8; CPU/GPU/DDR levels + scene floors + UAH mode bridge\ncaller_validation=none\ncleanup=finite_native_timeout\nmode="+std::string(shadow_?"shadow":"qcom")+"\n"+engine_.snapshot();
        s+="scene_cpu_fallback="+std::to_string(experimental_)+"\nrequested_power_mode="+std::to_string(powerMode())+"\n";
        std::ifstream actual(modeFile_.substr(0,modeFile_.find_last_of('/'))+"/effective-mode");int actualMode=-1;actual>>actualMode;
        s+="actual_power_mode="+std::to_string(actualMode)+"\n";
        s+="stability="+std::string(systemLocal_?"system-local (vendor callers unsupported)":"vintf")+"\n";
        for(size_t i=0;i<counts_.size();++i) s+=std::string(name(static_cast<Code>(i)))+"="+std::to_string(counts_[i].load())+"\n";
        return write(fd,s.data(),s.size())==static_cast<ssize_t>(s.size())?STATUS_OK:STATUS_FAILED_TRANSACTION;
    }
private:
    int powerMode() const {int mode=-1;if(!modeFile_.empty()){std::ifstream f(modeFile_);f>>mode;}return mode;}
    Plan hintPolicy(int id,int type,int d,const std::string& u) const {
        // Ordinary client leases stay independent; only our additional scene
        // floor policy is disabled while the explicit saving mode is selected.
        return Policy(experimental_ && powerMode()!=1).hint(id,type,d,u);
    }
    static std::string lockInput(int d,const std::vector<int32_t>& args) {
        std::ostringstream s;s<<"input_lock duration="<<d<<" args=[";
        for(size_t i=0;i<args.size() && i<32;++i) s<<(i?",":"")<<args[i];
        s<<"] count="<<args.size()<<" ";return s.str();
    }
    static std::string hintInput(int id,int type,int duration) {
        std::ostringstream s;s<<"input_hint id=0x"<<std::hex<<id<<std::dec
            <<" type="<<type<<" duration="<<duration<<" ";return s.str();
    }
    static void log(int64_t h,Code c,const std::string& reason) {
        ++counts_[static_cast<size_t>(c)];
        // Android's logd has bounded ring buffers. Never mirror per-call logs
        // into an unbounded file. Cap request logging at 10 lines/sec.
        static std::mutex lock;
        static int64_t window=0;
        static unsigned emitted=0;
        std::lock_guard<std::mutex> guard(lock);
        int64_t now=monotonicMs();
        if(now-window>=1000) {window=now;emitted=0;}
        if(emitted++>=10) return;
        __android_log_print(ANDROID_LOG_INFO,"SchedulerBridge","handle=%lld status=%s %s",static_cast<long long>(h),name(c),reason.c_str());
    }
    static Status noBool(bool* out,const char* method) {*out=false;log(0,Code::Unsupported,method);return Status::ok();}
    Status request(int64_t h,int64_t old,const Plan& p,const std::vector<int32_t>& r,const std::string& input) {
        const Owner o=clientKey(AIBinder_getCallingUid(),AIBinder_getCallingPid(),r);
        if(h<=0 || old<0 || h==old) {log(h,Code::Invalid,"invalid handle");return Status::ok();}
        std::ostringstream detail;
        detail<<input<<"uid="<<o.uid<<" pid="<<o.pid<<" old="<<old<<" mapped_kind="<<(p.kind==Plan::Hint?"hint":"lock")
              <<" duration="<<p.wireDuration<<" hint="<<p.hint<<" type="<<p.type<<" resources=[";
        for(size_t i=0;i<p.resources.size();++i) detail<<(i?",":"")<<p.resources[i];
        detail<<"] ";
        if(shadow_) {log(h,p.code==Code::Accepted?Code::Planned:p.code,detail.str()+p.reason);return Status::ok();}
        auto result=engine_.submit(o,h,old,p);
        log(h,result.code,detail.str()+"native="+std::to_string(result.nativeHandle)+" "+result.reason);return Status::ok();
    }
    Policy policy_;Engine engine_;bool shadow_;void (*mark_)(AIBinder*);bool systemLocal_;bool experimental_;std::string modeFile_;
    inline static std::array<std::atomic<uint64_t>,static_cast<size_t>(Code::Expired)+1> counts_{};
};
int main(int argc,char** argv) {
    bool shadow=true,experimental=false,serve=false,probe=false,systemLocal=false;
    std::string instance="research",library="/vendor/lib64/libqti-perfd-client.so",lockPath,modeFile;
    for(int i=1;i<argc;++i) {
        std::string a=argv[i];
        if(a=="--serve")serve=true;
        else if(a=="--probe")probe=true;
        else if(a=="--system-local")systemLocal=true;
        else if(a=="--qcom")shadow=false;
        else if(a=="--experimental-cpu-fallback")experimental=true;
        else if(a=="--instance" && i+1<argc)instance=argv[++i];
        else if(a=="--library" && i+1<argc)library=argv[++i];
        else if(a=="--lock" && i+1<argc)lockPath=argv[++i];
        else if(a=="--power-mode-file" && i+1<argc)modeFile=argv[++i];
        else {runtimeLog("unknown/missing argument: %s\n",a.c_str());return 2;}
    }
    if(!serve && !probe) {puts("Native scheduler bridge. --probe checks symbols/backend without registering or acquiring. --serve [--qcom] --instance default [--system-local] [--experimental-cpu-fallback] [--lock FILE]. System-local serves system-side callers only.");return 0;}
    // Block signals before starting Binder/vendor threads; main receives them
    // synchronously. No mutex or vendor call is made inside a signal handler.
    sigset_t signals;sigemptyset(&signals);sigaddset(&signals,SIGTERM);sigaddset(&signals,SIGINT);
    if(pthread_sigmask(SIG_BLOCK,&signals,nullptr)!=0) return 7;
    int lockFd=-1;
    if(!lockPath.empty()) {
        lockFd=open(lockPath.c_str(),O_RDWR|O_CLOEXEC|O_NOFOLLOW);
        if(lockFd<0 || flock(lockFd,LOCK_EX|LOCK_NB)!=0) {runtimeLog("lock unavailable; refusing duplicate\n");return 8;}
    }
    if(instance!="research" && instance!="default") {runtimeLog("instance must be research or default\n");return 2;}
    void* binder=dlopen("libbinder_ndk.so",RTLD_NOW|RTLD_LOCAL);
    auto mark=reinterpret_cast<void(*)(AIBinder*)>(binder?dlsym(binder,"AIBinder_markVintfStability"):nullptr);
    auto downgrade=reinterpret_cast<void(*)(AIBinder*)>(binder?dlsym(binder,"AIBinder_forceDowngradeToSystemStability"):nullptr);
    auto add=reinterpret_cast<binder_status_t(*)(AIBinder*,const char*)>(binder?dlsym(binder,"AServiceManager_addService"):nullptr);
    auto check=reinterpret_cast<AIBinder*(*)(const char*)>(binder?dlsym(binder,"AServiceManager_checkService"):nullptr);
    auto threads=reinterpret_cast<bool(*)(uint32_t)>(binder?dlsym(binder,"ABinderProcess_setThreadPoolMaxThreadCount"):nullptr);
    auto start=reinterpret_cast<void(*)()>(binder?dlsym(binder,"ABinderProcess_startThreadPool"):nullptr);
    auto declared=reinterpret_cast<bool(*)(const char*)>(binder?dlsym(binder,"AServiceManager_isDeclared"):nullptr);
    if(!mark || !downgrade || !add || !check || !threads || !start || !declared) {runtimeLog("missing platform binder entry points\n");return 3;}
    std::string service=std::string(I::descriptor)+"/"+instance;
    ndk::SpAIBinder existing(check(service.c_str()));
    if(existing.get()) {runtimeLog("instance already exists; refusing replacement\n");return 4;}
    if(!systemLocal && !declared(service.c_str())) {runtimeLog("VINTF declaration absent; strict HAL registration unavailable\n");return 9;}
    std::unique_ptr<Backend> backend;
    if(shadow)backend=std::make_unique<ShadowBackend>();
    else {
        auto q=std::make_unique<QcomBackend>(library);
        if(!q->valid()) {runtimeLog("backend: %s\n",q->error().c_str());return 5;}
        backend=std::move(q);
    }
    if(probe) {printf("probe OK: entry points, free instance, backend symbols; stability=%s; no registration/acquisition performed\n",systemLocal?"system-local":"vintf");return 0;}
    auto impl=ndk::SharedRefBase::make<Service>(*backend,shadow,experimental,mark,systemLocal,modeFile);
    if(!threads(1)) {runtimeLog("cannot configure binder pool\n");return 10;}
    auto localBinder=impl->asBinder();
    // A system-side compatibility service, not a replacement vendor HAL.
    // The audited Java client uses getService, not waitForDeclaredService.
    // Keep r8 system-side Binder stability; do not broaden vendor callers.
    if(systemLocal) downgrade(localBinder.get());
    auto status=add(localBinder.get(),service.c_str());
    if(status!=STATUS_OK) {runtimeLog("registration failed: %d (VINTF/SELinux/namespace must be reviewed)\n",status);return 6;}
    start();
    runtimeLog("registered %s mode=%s experimental=%d stability=%s\n",service.c_str(),shadow?"shadow":"qcom",experimental,systemLocal?"system-local":"vintf");
    for(;;) {
        timespec timeout{0,50000000};
        int sig=sigtimedwait(&signals,nullptr,&timeout);
        if(sig==SIGTERM || sig==SIGINT) break;
        if(sig<0 && errno!=EAGAIN && errno!=EINTR) break;
        impl->sweep();
    }
    impl->shutdown();
    runtimeLog("shutdown: admissions closed, live leases released best-effort; native finite timeout is fallback\n");
    // Binder pool threads have no stop/join API; do not destroy objects while
    // they can still serve transactions. Kernel closes Binder/lock FDs on exit.
    std::_Exit(0);
}
