#include "bridge.h"
#include "profile_table.h"
#include <algorithm>
#include <chrono>
#include <dlfcn.h>
#include <set>
#include <sstream>

namespace schedbridge {
const char* name(Code c) {
    switch (c) {
    case Code::Accepted:return "accepted"; case Code::Released:return "released";
    case Code::Planned:return "planned_only"; case Code::Invalid:return "invalid";
    case Code::Unsupported:return "unsupported"; case Code::DisabledProfile:return "disabled_profile";
    case Code::NotFound:return "not_found"; case Code::Duplicate:return "duplicate";
    case Code::BackendFailed:return "backend_failed"; case Code::Capacity:return "capacity";
    case Code::CleanupPending:return "cleanup_pending";
    case Code::Expired:return "expired";
    } return "unknown";
}
static Plan reject(Code c, const char* reason) { Plan p; p.code=c;p.reason=reason;return p; }
Plan Policy::lock(int duration, const std::vector<int32_t>& resources) const {
    // Prototype bounds are contract validation, never a thermal throttle.
    if (duration < 1 || duration > 5000) return reject(Code::Invalid,"finite duration must be 1..5000 ms");
    if (resources.empty() || resources.size()>8 || resources.size()%2)
        return reject(Code::Invalid,"expected up to four CPU/GPU/DDR floor pairs");
    std::set<int> seen;
    for(size_t i=0;i<resources.size();i+=2) {
        if(!seen.insert(resources[i]).second) return reject(Code::Invalid,"duplicate resource");
        int v=resources[i+1];
        switch(resources[i]) {
        case 0x40800000: case 0x40800200:
            if(v<1 || v>5000 || v==4095)
                return reject(Code::Invalid,"ordinary CPU MHz required; sentinel or kHz rejected");
            break;
        case 0x42804000:
            // KGSL min_pwrlevel uses descending indices. Index zero is valid.
            if(v<0 || v>13)return reject(Code::Invalid,"GPU floor requires OP13 powerlevel index 0..13");
            break;
        case 0x43498000:
            // bus_dcvs DDR boost_freq takes kHz, not CPU MHz or a level index.
            if(v<547000 || v>4761000)return reject(Code::Invalid,"DDR floor requires OP13 kHz range");
            break;
        default:return reject(Code::Unsupported,"resource opcode not verified");
        }
    }
    Plan p;p.code=Code::Accepted;p.reason="audited CPU/GPU/DDR frequency floor request";
    p.resources=resources;p.leaseMs=p.wireDuration=duration;return p;
}
Plan Policy::hint(int id, int type, int duration, const std::string& userData) const {
    if(userData.size()>256 || userData.find('\0')!=std::string::npos)
        return reject(Code::Invalid,"invalid hint userData");
    // Observed HyperOS early-activity (PerfBoostPolicy) and SpeeUI requests.
    // CPU-only compatibility policy, not the missing Xiaomi private resources.
    if(experimental_ && ((id==0x1081&&type==107)||(id==0x11a0&&type==1))) {
        if(duration < -1)return reject(Code::Invalid,"invalid scene duration");
        int ms=id==0x1081?600:2000;
        if(duration>0)ms=std::min(duration,ms);
        auto p=lock(ms,{0x40800000,1900,0x40800200,1900});
        p.reason=id==0x1081?"early activity CPU-floor compatibility":"SpeeUI CPU-floor compatibility";
        return p;
    }
    const HintRow* row=nullptr;
    for(const auto& r:kHintRows) if(r.id==id && r.type==type) {row=&r;break;}
    if(!row || row->qcomId<0) return reject(Code::Unsupported,"no original Xiaomi qcom mapping");
    // Preserve this overloaded field even when not executable in this prototype.
    if(id==0x1081 && type==103) {
        Plan p=reject(Code::Unsupported,"attach duration carries PID; target validation/native semantics pending");
        p.kind=Plan::Hint;p.hint=row->qcomId;p.type=row->qcomType;p.wireDuration=duration;
        p.leaseMs=0;p.userData=userData;return p;
    }
    if(row->profile==0) {
        if(experimental_ && ((id==0x1081 && (type==1 || type==4)) || (id==0x1080 && (type==1 || type==4)))) {
            const bool launch=id==0x1081;
            int cap=launch?600:80;
            int ms=duration>0?std::min(duration,cap):cap;
            if(duration < -1) return reject(Code::Invalid,"invalid duration");
            // Explicit candidate policy, NOT an equivalent OEM mapping.
            // 1900 MHz values come from stock sun type6 CPU floors.
            Plan p=lock(ms,{0x40800000,1900,0x40800200,1900});
            if(p.code==Code::Accepted) p.reason="EXPERIMENTAL CPU-only fallback; no thermal/max-frequency writes";
            return p;
        }
        return reject(Code::DisabledProfile,"all matching sun/generic XML profiles disabled");
    }
    if(row->profile!=1) return reject(Code::Unsupported,"unknown or mixed profile; no automatic forwarding");
    if(!(id==0x1081 && type==10) && !(id==0x1087 && type==1))
        return reject(Code::Unsupported,"enabled XML alone is insufficient for this hint");
    int ms=duration;
    if(id==0x1081 && type==10 && (duration==0 || duration==-1)) ms=2000;
    if(ms<1 || ms>5000) return reject(Code::Invalid,"finite hint lease required (1..5000 ms)");
    Plan p;p.code=Code::Accepted;p.kind=Plan::Hint;p.hint=row->qcomId;p.type=row->qcomType;
    p.wireDuration=p.leaseMs=ms;p.userData=userData;p.reason="enabled sun hint; hardware effect unverified";return p;
}
QcomBackend::QcomBackend(const std::string& path) {
    library_=dlopen(path.c_str(),RTLD_NOW|RTLD_LOCAL);
    if(!library_) { const char* e=dlerror();error_=e?e:"dlopen failed";return; }
    acq_=reinterpret_cast<Acq>(dlsym(library_,"perf_lock_acq"));
    hint_=reinterpret_cast<Hint>(dlsym(library_,"perf_hint"));
    rel_=reinterpret_cast<Rel>(dlsym(library_,"perf_lock_rel"));
    if(!acq_ || !hint_ || !rel_) error_="missing Qualcomm C ABI symbol";
}
QcomBackend::~QcomBackend() { if(library_) dlclose(library_); }
int QcomBackend::acquire(const Plan& p) {
    if(!valid()) return -1;
    if(p.kind==Plan::Hint) return hint_(p.hint,p.userData.c_str(),p.wireDuration,p.type);
    auto args=p.resources;
    return acq_(0,p.wireDuration,args.data(),static_cast<int>(args.size()));
}
bool QcomBackend::release(int h) { return valid() && h>0 && rel_(h)==0; }
Engine::Engine(Backend& b,Clock c,size_t limit):backend_(b),clock_(c),maxEntries_(limit) {}
Engine::~Engine() {
    shutdown();
}
void Engine::shutdown() {
    std::lock_guard<std::mutex> l(mutex_);
    stopped_=true;
    for(auto& e:entries_) if(e.second.deadline>clock_()) backend_.release(e.second.nativeHandle);
    entries_.clear();
}
Result Engine::submit(const Owner& o,int64_t h,int64_t old,const Plan& p) {
    std::lock_guard<std::mutex> l(mutex_);
    if(stopped_) return {Code::Invalid,"service stopping"};
    sweepLocked();
    if(h<=0 || old<0 || old==h)
        return {Code::Invalid,"invalid handle/update"};
    if(p.code!=Code::Accepted) return {p.code,p.reason};
    if(p.leaseMs<1 || p.leaseMs>5000 || p.wireDuration!=p.leaseMs)
        return {Code::Invalid,"finite native duration must match tracked lease"};
    if(entries_.count(key(o,h))) return {Code::Duplicate,"client handle already exists"};
    auto previous=entries_.end();
    if(old) {
        previous=entries_.find(key(o,old));
        if(previous==entries_.end() || previous->second.cleanup) return {Code::NotFound,"old handle not active for owner"};
    }
    if(entries_.size()>=maxEntries_) return {Code::Capacity,"entry limit; old lease unchanged"};
    int64_t now=clock_();
    int native=backend_.acquire(p);
    if(native<=0) return {Code::BackendFailed,"backend acquisition failed; old lease unchanged"};
    // Acquisition can block. Remove newly expired bookkeeping before testing
    // collisions, without issuing releases for identifiers that may be reused.
    for(auto it=entries_.begin();it!=entries_.end();) {
        if(it->second.deadline<=clock_()) it=entries_.erase(it); else ++it;
    }
    previous=old?entries_.find(key(o,old)):entries_.end();
    if(now+p.leaseMs<=clock_())
        return {Code::Expired,"backend returned after local lease; finite native expiry required"};
    // Qualcomm handles must be unique among live allocations. Never release a
    // colliding value since it could belong to an existing request.
    for(const auto& e:entries_) if(e.second.nativeHandle==native)
        return {Code::BackendFailed,"backend reused active handle; existing entry retained"};
    entries_.emplace(key(o,h),Entry{o,native,now+p.leaseMs,false});
    if(previous!=entries_.end()) {
        if(previous->second.deadline<=clock_() || backend_.release(previous->second.nativeHandle)) entries_.erase(previous);
        else {previous->second.cleanup=true;return {Code::CleanupPending,"new active; old release failed and queued",native};}
    }
    return {Code::Accepted,p.reason,native};
}
Result Engine::release(const Owner& o,int64_t h) {
    std::lock_guard<std::mutex> l(mutex_);
    sweepLocked();
    auto it=entries_.find(key(o,h));
    if(it==entries_.end()) return {Code::NotFound,"no matching owner handle"};
    if(it->second.deadline<=clock_()) {entries_.erase(it);return {Code::NotFound,"lease expired during cleanup"};}
    if(!backend_.release(it->second.nativeHandle)) {it->second.cleanup=true;return {Code::CleanupPending,"release queued for retry"};}
    entries_.erase(it);return {Code::Released,"released"};
}
void Engine::sweepLocked() {
    for(auto it=entries_.begin();it!=entries_.end();) {
        auto& e=it->second;
        if(e.cleanup || e.deadline<=clock_()) {
            // Every submitted operation also has a finite native timeout. At
            // deadline discard without releasing a possibly recycled handle.
            if(e.deadline<=clock_() || backend_.release(e.nativeHandle)) {it=entries_.erase(it);continue;}
            e.cleanup=true;
        }
        ++it;
    }
}
void Engine::sweep() {std::lock_guard<std::mutex> l(mutex_);sweepLocked();}
size_t Engine::size() const {std::lock_guard<std::mutex> l(mutex_);return entries_.size();}
std::string Engine::snapshot() const {
    std::lock_guard<std::mutex> l(mutex_);std::ostringstream s;
    s<<"stopped="<<stopped_<<"\nactive_entries="<<entries_.size()<<"\n";
    for(const auto& [k,e]:entries_) s<<"uid="<<e.owner.uid<<" pid="<<e.owner.pid
        <<" client="<<std::get<2>(k)<<" native="<<e.nativeHandle<<" deadline_ms="<<e.deadline<<" cleanup="<<e.cleanup<<"\n";
    return s.str();
}
int64_t monotonicMs() {return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
Owner clientKey(int uid,int binderPid,const std::vector<int32_t>& reserved) {
    // Oneway Binder often reports sender PID=0. Xiaomi supplies a PID in
    // reserved[0]; use it for handle bookkeeping without verifying identity.
    // TID, UID allowlists, task membership and process starttime are irrelevant.
    return {uid,reserved.empty()?binderPid:reserved.front()};
}
}
