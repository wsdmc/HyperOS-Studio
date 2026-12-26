#include "bridge.h"
#include "mode_policy.h"
#include <atomic>
#include <cassert>
#include <iostream>
#include <set>
#include <thread>
#include <unistd.h>
using namespace schedbridge;
struct Fake : Backend {
    int next=41; bool failAcquire=false,failRelease=false;std::function<void()> afterAcquire,afterRelease;
    std::set<int> active;std::vector<int> releases;Plan last;
    int acquire(const Plan& p) override {last=p;if(failAcquire)return -1;active.insert(++next);if(afterAcquire)afterAcquire();return next;}
    bool release(int h) override {releases.push_back(h);if(afterRelease)afterRelease();if(failRelease)return false;active.erase(h);return true;}
};
int main(int argc,char** argv) {
    int count=0;
    auto test=[&](const char* label,auto fn) {fn();std::cout<<"PASS "<<label<<"\n";++count;};
    Policy policy,experimental(true);Owner a{1000,123},b{1000,124};
    auto plan=policy.lock(300,{0x40800000,1900,0x40800200,1900});
    test("early activity and SpeeUI are finite explicit compatibility scenes",[&]{auto p=experimental.hint(0x1081,107,0,"pkg");assert(p.code==Code::Accepted&&p.leaseMs==600&&p.resources==plan.resources);p=experimental.hint(0x11a0,1,2000,"");assert(p.code==Code::Accepted&&p.leaseMs==2000);assert(experimental.hint(0x11a0,1,9000,"").leaseMs==2000);assert(experimental.hint(0x11a0,2,2000,"").code==Code::Unsupported);});
    test("saving takes precedence over retained performance",[&]{assert(resolveMode(1,0,"performance")==1);assert(resolveMode(0,1,"performance")==1);assert(resolveMode(0,0,"performance")==2);assert(resolveMode(0,0,"enhance")==0);assert(resolveMode(0,0,"ultimate")==1);assert(resolveMode(0,0,"unknown")==-1);});
    test("disabled OEM hints are not silently forwarded",[&]{assert(policy.hint(0x1081,1,600,"").code==Code::DisabledProfile);assert(policy.hint(0x1080,4,80,"").code==Code::DisabledProfile);});
    test("attach PID field is preserved without inventing timeout",[&]{auto p=policy.hint(0x1081,103,12345,"pkg");assert(p.wireDuration==12345 && p.leaseMs==0 && p.code==Code::Unsupported);});
    test("unmapped platform and unknown XML stay unsupported",[&]{assert(policy.hint(0x1081,106,600,"").code==Code::Unsupported);assert(policy.hint(0x1082,2,400,"").code==Code::Unsupported);});
    test("known enabled hint uses typed native call",[&]{auto p=policy.hint(0x1081,10,-1,"pkg");assert(p.code==Code::Accepted && p.kind==Plan::Hint && p.type==10 && p.leaseMs==2000);});
    test("drag requires finite lifetime",[&]{assert(policy.hint(0x1087,1,0,"").code==Code::Invalid);assert(policy.hint(0x1087,1,400,"").code==Code::Accepted);});
    test("experimental fallback requires opt-in and writes only CPU floor",[&]{auto p=experimental.hint(0x1081,4,-1,"");assert(p.code==Code::Accepted && p.leaseMs==600 && p.resources==plan.resources);assert(p.kind==Plan::Lock);});
    test("launch and scroll fallbacks cap long caller durations",[&]{assert(experimental.hint(0x1081,4,5000,"").leaseMs==600);assert(experimental.hint(0x1080,4,5000,"").leaseMs==80);assert(experimental.hint(0x1080,1,30,"").leaseMs==30);});
    test("reject unit/sentinel/opcode mistakes",[&]{assert(policy.lock(100,{0x40800000,1900000}).code==Code::Invalid);assert(policy.lock(100,{0x40800000,4095}).code==Code::Invalid);assert(policy.lock(100,{0x40804000,1900}).code==Code::Unsupported);assert(policy.lock(0,{0x40800000,1900}).code==Code::Invalid);assert(policy.lock(100,{0x40800000}).code==Code::Invalid);assert(policy.lock(100,{0x40800000,1900,0x40800000,2000}).code==Code::Invalid);});
    test("64 bit handles do not truncate and owners are isolated",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});int64_t h=(1LL<<45)+7;assert(e.submit(a,h,0,plan).code==Code::Accepted);assert(e.release(b,h).code==Code::NotFound);assert(e.submit(a,7,0,plan).code==Code::Accepted);assert(e.size()==2);assert(e.release(a,h).code==Code::Released);assert(e.size()==1);});
    test("failed update retains original lease",[&]{Fake f;Engine e(f,[]{return 0;});auto old=e.submit(a,1,0,plan);f.failAcquire=true;assert(e.submit(a,2,1,plan).code==Code::BackendFailed);assert(e.size()==1 && f.active.count(old.nativeHandle));assert(e.release(a,1).code==Code::Released);});
    test("successful update retires old client handle",[&]{Fake f;Engine e(f,[]{return 0;});auto old=e.submit(a,1,0,plan);auto n=e.submit(a,2,1,plan);assert(n.code==Code::Accepted);assert(!f.active.count(old.nativeHandle));assert(e.release(a,1).code==Code::NotFound);assert(e.release(a,2).code==Code::Released);});
    test("old timeout cannot remove updated lease",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});e.submit(a,1,0,plan);now=200;e.submit(a,2,1,plan);now=301;e.sweep();assert(e.size()==1);now=501;e.sweep();assert(e.size()==0);});
    test("expired native handle is never released after recycling",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});e.submit(a,1,0,plan);now=300;assert(e.release(a,1).code==Code::NotFound);assert(f.releases.empty());});
    test("slow update does not release an old handle after its native deadline",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});e.submit(a,1,0,plan);now=250;f.afterAcquire=[&]{now=350;};assert(e.submit(a,2,1,plan).code==Code::Accepted);assert(f.releases.empty());assert(e.size()==1);});
    test("shutdown skips expired handles even after a slow release",[&]{Fake f;int64_t now=0;{Engine e(f,[&]{return now;});e.submit(a,1,0,plan);e.submit(a,2,0,plan);f.afterRelease=[&]{now=300;};}assert(f.releases.size()==1);});
    test("cleanup rechecks time between blocking releases",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});e.submit(a,1,0,plan);e.submit(a,2,0,plan);f.failRelease=true;e.release(a,1);e.release(a,2);f.releases.clear();f.failRelease=false;f.afterRelease=[&]{now=300;};e.sweep();assert(f.releases.size()==1 && e.size()==0);});
    test("acquire cannot claim success after its entire local lease elapsed",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});f.afterAcquire=[&]{now=300;};assert(e.submit(a,1,0,plan).code==Code::Expired);assert(e.size()==0 && f.releases.empty());});
    test("recycled expired handle can be tracked as a new lease",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});e.submit(a,1,0,plan);now=250;f.next=41;f.afterAcquire=[&]{now=350;};assert(e.submit(a,2,1,plan).code==Code::Accepted);assert(e.size()==1 && f.releases.empty());});
    test("live native collision does not release another request",[&]{Fake f;Engine e(f,[]{return 0;});e.submit(a,1,0,plan);f.next=41;assert(e.submit(b,2,0,plan).code==Code::BackendFailed);assert(e.size()==1 && f.releases.empty());});
    test("engine rejects a mismatched native timeout",[&]{Fake f;Engine e(f,[]{return 0;});auto p=plan;p.wireDuration=0;assert(e.submit(a,1,0,p).code==Code::Invalid && f.active.empty());});
    test("release errors retain bounded cleanup state",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});e.submit(a,1,0,plan);f.failRelease=true;assert(e.release(a,1).code==Code::CleanupPending);assert(e.size()==1);f.failRelease=false;e.sweep();assert(e.size()==0);});
    test("update release failure tracks both leases",[&]{Fake f;Engine e(f,[]{return 0;});e.submit(a,1,0,plan);f.failRelease=true;assert(e.submit(a,2,1,plan).code==Code::CleanupPending);assert(e.size()==2);f.failRelease=false;e.sweep();assert(e.size()==1);});
    test("without process polling lease remains until finite timeout",[&]{Fake f;int64_t now=0;Engine e(f,[&]{return now;});e.submit(a,1,0,plan);now=100;e.sweep();assert(e.size()==1 && f.releases.empty());now=300;e.sweep();assert(e.size()==0 && f.releases.empty());});
    test("bounded state rejects duplicates and over-capacity",[&]{Fake f;Engine e(f,[]{return 0;},1);assert(e.submit(a,1,0,plan).code==Code::Accepted);assert(e.submit(a,1,0,plan).code==Code::Duplicate);assert(e.submit(b,2,0,plan).code==Code::Capacity);assert(e.submit(a,1,1,plan).code==Code::Invalid);});
    test("concurrent callers keep ownership and release matching handles",[&]{Fake f;Engine e(f,[]{return 0;});std::vector<std::thread> threads;for(int i=0;i<8;++i)threads.emplace_back([&,i]{Owner o{1000,1000+i};for(int j=1;j<=200;++j){assert(e.submit(o,j,0,plan).code==Code::Accepted);assert(e.release(o,j).code==Code::Released);}});for(auto& t:threads)t.join();assert(e.size()==0 && f.active.empty());});
    test("bookkeeping accepts every UID and ignores TID and proc identity",[&]{assert((clientKey(10001,44,{123,2147483647})==Owner{10001,123}));assert((clientKey(2000,99,{123})==Owner{2000,123}));assert((clientKey(1000,0,{})==Owner{1000,0}));assert((clientKey(1000,99,{-3,0,7})==Owner{1000,-3}));Fake f;Engine e(f,[]{return 0;});assert(e.submit(Owner{10001,0},1,0,plan).code==Code::Accepted);assert(e.release(Owner{10001,0},1).code==Code::Released);});
    test("explicit shutdown releases once and rejects subsequent submissions",[&]{Fake f;Engine e(f,[]{return 0;});assert(e.submit(a,1,0,plan).code==Code::Accepted);e.shutdown();assert(e.size()==0 && f.releases.size()==1);e.shutdown();assert(f.releases.size()==1);assert(e.submit(a,2,0,plan).code==Code::Invalid);});
    test("shutdown races serialize against concurrent submissions",[&]{Fake f;Engine e(f,[]{return 0;});std::thread t([&]{for(int i=1;i<=1000;++i) {auto r=e.submit(a,i,0,plan);assert(r.code==Code::Accepted || r.code==Code::Invalid || r.code==Code::Capacity);}});e.shutdown();t.join();assert(e.size()==0 && f.active.empty());});
    if(argc==2)test("real dlopen C ABI backend against independent fixture",[&]{QcomBackend q(argv[1]);assert(q.valid());int h=q.acquire(plan);assert(h==71);assert(q.release(h));auto p=policy.hint(0x1081,10,2000,"pkg");assert(q.acquire(p)==72);assert(q.release(72));});
    std::cout<<"PASS total="<<count<<"; offline core contract tests (no Binder/hardware)\n";
}
