#include "mode_policy.h"
#include <cstdio>
#include "runtime_log.h"
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <vector>
#include <string>
#include <optional>
#include <fstream>
#include <sstream>
#include <chrono>
#include <csignal>
#include <unistd.h>
#include <poll.h>
#include <sys/wait.h>
#include <sys/prctl.h>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <cerrno>
struct Resource {int id;std::optional<std::string> value;};
static volatile sig_atomic_t running=1;
static void stop(int){running=0;}
static long long now(){return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
int main(int argc,char**argv){
    std::string state,observer;
    for(int i=1;i<argc;++i) {
        const std::string arg=argv[i];
        if(arg=="--state-dir" && i+1<argc)state=argv[++i];
        else if(arg=="--observer-jar" && i+1<argc)observer=argv[++i];
        else {runtimeLog("unknown or incomplete argument: %s",arg.c_str());return 2;}
    }
    if(state.empty() || observer.empty()) {
        runtimeLog("usage: scheduler-moded --state-dir PATH --observer-jar PATH");return 2;
    }
    umask(0077);
    // Observer shutdown must never hold up restoring an owned mode.
    auto stopChild=[](pid_t pid){
        kill(pid,SIGTERM);
        for(int i=0;i<20;++i){pid_t r=waitpid(pid,nullptr,WNOHANG);if(r==pid||(r<0&&errno==ECHILD))return;usleep(25000);}
        kill(pid,SIGKILL);
        for(int i=0;i<20;++i){pid_t r=waitpid(pid,nullptr,WNOHANG);if(r==pid||(r<0&&errno==ECHILD))return;usleep(25000);}
    };
    int lock=open((state+"/mode.lock").c_str(),O_CREAT|O_RDWR|O_CLOEXEC,0600);
    if(lock<0||flock(lock,LOCK_EX|LOCK_NB)!=0)return 3;
    signal(SIGTERM,stop);signal(SIGINT,stop);signal(SIGPIPE,SIG_IGN);
    int channel[2];if(pipe2(channel,O_CLOEXEC))return 4;
    pid_t child=fork();if(child<0)return 4;
    if(child==0){
        prctl(PR_SET_PDEATHSIG,SIGTERM);dup2(channel[1],STDOUT_FILENO);close(channel[0]);close(channel[1]);
        setenv("CLASSPATH",observer.c_str(),1);
        execl("/system/bin/app_process","app_process", "/system/bin", "ModeObserver",static_cast<char*>(nullptr));
        _exit(127);
    }
    close(channel[1]);fcntl(channel[0],F_SETFL,O_NONBLOCK);
    void* lib=dlopen("/system_ext/lib64/liboplus-uah-client.so",RTLD_NOW|RTLD_LOCAL);
    auto get=lib?reinterpret_cast<int(*)(int)>(dlsym(lib,"UahGetPMStatus")):nullptr;
    auto set=lib?reinterpret_cast<int(*)(int,int,const std::vector<Resource>&)>(dlsym(lib,"uahRuleCtl")):nullptr;
    if(!get||!set){runtimeLog("Original UAH library unavailable: %s\n",dlerror());stopChild(child);return 5;}
    std::vector<Resource> none;int original=-1;
    for(int i=0;i<=6;++i)if(get(i)==1){original=i;break;}
    int current=original;bool owned=false;long long fresh=now();std::string buffered,lastInput;
    auto writeState=[&](const std::string& input,int desired,int result){
        int normal=get(0),save=get(1),performance=get(2);
        int actual=normal==1?0:save==1?1:performance==1?2:-1;
        if((normal==1)+(save==1)+(performance==1)!=1)actual=-1;
        std::ofstream f(state+"/mode-state.tmp");
        f<<"input="<<input<<"\noriginal_mode="<<original<<"\ndesired_mode="<<desired<<"\nactual_mode="<<actual<<"\napply_result="<<result<<"\nreadback_normal="<<normal<<"\nreadback_save="<<save<<"\nreadback_performance="<<performance<<"\n";f.close();
        rename((state+"/mode-state.tmp").c_str(),(state+"/mode-state.txt").c_str());
        // Diagnostics reflect actual backend readback. Scene suppression also
        // respects the user's request when the backend temporarily fails.
        std::ofstream requested(state+"/requested-mode.tmp");requested<<desired<<"\n";requested.close();
        rename((state+"/requested-mode.tmp").c_str(),(state+"/requested-mode").c_str());
        std::ofstream out(state+"/effective-mode.tmp");out<<actual<<"\n";out.close();
        rename((state+"/effective-mode.tmp").c_str(),(state+"/effective-mode").c_str());
    };
    runtimeLog("mode observer started; original=%d\n",original);
    while(running){
        pollfd fd{channel[0],POLLIN,0};int p=poll(&fd,1,500);
        if(p>0&&(fd.revents&(POLLIN|POLLHUP))){
            char buf[1024];ssize_t n=read(channel[0],buf,sizeof(buf));if(n==0)break;
            if(n>0)buffered.append(buf,n);
            size_t e;
            while((e=buffered.find('\n'))!=std::string::npos){
                std::string line=buffered.substr(0,e);buffered.erase(0,e+1);
                std::istringstream s(line);std::string tag,mode;int low,save;
                if(!(s>>tag>>low>>save>>mode)||tag!="state")continue;
                int desired=resolveMode(low,save,mode);if(desired<0)continue;
                fresh=now();
                if(line==lastInput)continue;
                int rc=0;
                if(desired!=current || get(desired)!=1){rc=set(200,desired,none);usleep(120000);if(rc==0&&get(desired)==1){current=desired;owned=true;}}
                writeState(line,desired,rc);runtimeLog("%s -> UAH %d result=%d readback=%d\n",line.c_str(),desired,rc,get(desired));
                if(rc==0&&get(desired)==1)lastInput=line;
            }
            if(buffered.size()>4096)buffered.clear();
        }
        if(now()-fresh>8000){runtimeLog("Mode source unavailable; restoring prior state\n");break;}
    }
    stopChild(child);close(channel[0]);
    // Preserve a subsequent external rule change rather than overwriting it.
    if(owned&&original>=0&&get(current)==1){int rc=set(200,original,none);usleep(120000);writeState("stopped",original,rc);runtimeLog("restored mode=%d result=%d\n",original,rc);}
    else writeState("stopped",current,0);
    return 0;
}
