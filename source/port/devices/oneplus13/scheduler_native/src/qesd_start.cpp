#include <android/binder_ibinder.h>
#include <android/log.h>
#include <chrono>
#include <cerrno>
#include <csignal>
#include <dlfcn.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>
#include "package_cache.h"

// Preserve the module's one boot-time fallback. The unmodified application's
// boot receiver is the primary startup mechanism, not this process.
int main(int argc,char**argv) {
    if(argc==2 && strcmp(argv[1],"--invalidate-securitycenter-cache")==0) {
        auto result=invalidateSecurityCenterCache("/data/system/package_cache");
        __android_log_print(ANDROID_LOG_INFO,"SchedulerQesd",
            "SecurityCenter parse cache removed=%d failed=%d; application data untouched",result.removed,result.failed);
        return result.failed?5:0;
    }
    if(argc!=1)return 2;
    constexpr const char* service="vendor.qti.qesdsys.IQesdSys/default";
    void* lib=dlopen("libbinder_ndk.so",RTLD_NOW|RTLD_LOCAL);
    auto check=reinterpret_cast<AIBinder*(*)(const char*)>(lib?dlsym(lib,"AServiceManager_checkService"):nullptr);
    if(!check)return 2;
    auto registered=[&] {
        AIBinder* binder=check(service);
        if(binder)AIBinder_decStrong(binder);
        return binder!=nullptr;
    };
    if(registered()) {
        __android_log_print(ANDROID_LOG_INFO,"SchedulerQesd","QESDSys already registered");return 0;
    }
    pid_t child=fork();if(child<0)return 3;
    if(child==0) {
        setpgid(0,0);
        prctl(PR_SET_PDEATHSIG,SIGTERM);
        execl("/system/bin/am","am","startservice","--user","0","-n",
              "vendor.qti.frameworks.utils/.QesdkSysService",static_cast<char*>(nullptr));
        _exit(127);
    }
    setpgid(child,child);
    using Clock=std::chrono::steady_clock;
    auto deadline=Clock::now()+std::chrono::seconds(15);
    int status=0;bool exited=false;
    while(Clock::now()<deadline) {
        pid_t result=waitpid(child,&status,WNOHANG);
        if(result==child || (result<0&&errno==ECHILD)){exited=true;break;}
        usleep(100000);
    }
    if(!exited) {
        kill(-child,SIGKILL);
        for(int i=0;i<20;++i) {
            pid_t result=waitpid(child,&status,WNOHANG);
            if(result==child || (result<0&&errno==ECHILD))break;
            usleep(25000);
        }
        __android_log_print(ANDROID_LOG_WARN,"SchedulerQesd","single startup attempt timed out");
    } else {
        __android_log_print(ANDROID_LOG_INFO,"SchedulerQesd","single startup command status=%d",status);
    }
    for(int i=0;i<10;++i) {
        if(registered()) {
            __android_log_print(ANDROID_LOG_INFO,"SchedulerQesd","QESDSys registered");return 0;
        }
        sleep(1);
    }
    __android_log_print(ANDROID_LOG_WARN,"SchedulerQesd","QESDSys not registered; no retry this boot");
    return 4;
}
