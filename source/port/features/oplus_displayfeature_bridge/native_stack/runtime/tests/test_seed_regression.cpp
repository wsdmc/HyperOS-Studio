#include "seed_integrated_worker.h"
#include "color_wire_v2.h"
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <iostream>
#include <thread>
extern "C" snapdragoncolor::ScPostBlendInterface* GetScPostBlendInterface(uint32_t,uint32_t);
namespace {
class ControlledPanel final : public op13_seed::PanelChannel {
public:
    std::mutex mutex; std::condition_variable changed;
    int calls=0,last=-1; bool hold=false,entered=false,release=false;
    op13_seed::Submission result{0,true};
    op13_seed::Submission submit(int seed) override {
        std::unique_lock<std::mutex> lock(mutex);++calls;last=seed;entered=true;changed.notify_all();
        changed.wait(lock,[&]{return !hold||release;});return result;
    }
    bool waitCalls(int count) {std::unique_lock<std::mutex> lock(mutex);
        return changed.wait_for(lock,std::chrono::seconds(2),[&]{return calls>=count;});}
    int count() {std::lock_guard<std::mutex> lock(mutex);return calls;}
    int lastSeed() {std::lock_guard<std::mutex> lock(mutex);return last;}
} panel;
unsigned checks=0;
void checked(bool value,int line){++checks;if(!value){std::cerr<<"failed line "<<line<<" check "<<checks<<std::endl;std::abort();}}
#define check(value) checked((value),__LINE__)
}
namespace stcfix {op13_seed::PanelChannel& seed_panel(){return panel;}}
int main(){
    using namespace snapdragoncolor;using namespace colorv2;
    auto* p=GetScPostBlendInterface(2,0);check(p&&p->Init("AA545")==0);
    ModeRenderInputParams in{};in.version=sizeof(in);in.color_mode.gamma=Transfer_sRGB;
    HwConfigOutputParams out{};out.version=sizeof(out);
    for(const char* name:{"PostBlendPCC","PostBlendPa","PostBlendGC"}){
        HwConfigPayload a{};a.version=sizeof(a);a.hw_asset=name;a.hw_payload=std::make_shared<int>(7);
        a.hw_payload_len=4;out.payload.push_back(a);}
    ScPayload ip{sizeof(ScPayload),sizeof(in),kModeRenderInputParams,reinterpret_cast<uint64_t>(&in)};
    ScPayload op{sizeof(ScPayload),sizeof(out),kHwConfigPayloadParam,reinterpret_cast<uint64_t>(&out)};
    auto frame=[&](int intent,bool hdr=false){in.valid_meta_data=hdr;in.color_mode.intent=static_cast<RenderIntent>(intent);
        in.color_mode.gamut=(intent%2)?ColorPrimaries_BT709_5:ColorPrimaries_DCIP3;
        check(p->ProcessOps(kScModeRenderIntent,ip,&op)==0);};
    auto waitObserved=[&](){const auto call=op13_seed::observer().latest().call;
        const auto end=std::chrono::steady_clock::now()+std::chrono::seconds(2);
        while(op13_seed::integratedWorker().status().observed_call!=call&&std::chrono::steady_clock::now()<end)
            std::this_thread::yield();
        check(op13_seed::integratedWorker().status().observed_call==call);};
    auto waitSnapshot=[&](){const auto sequence=op13_seed::integratedWorker().publishedSequence();
        const auto end=std::chrono::steady_clock::now()+std::chrono::seconds(2);
        while(op13_seed::integratedWorker().processedSequence()<sequence&&std::chrono::steady_clock::now()<end)
            std::this_thread::yield();
        check(op13_seed::integratedWorker().processedSequence()>=sequence);};
    Client client;check(client.connect(Role::Stc)==0);
    Request r;r.epoch=client.epoch();r.ticket=client.ticket();r.session=1;r.user=10;r.operation=Begin;
    Reply reply;auto send=[&](){Request wire=r;if(wire.operation==Policy){wire.values[0]=wire.policy_known;wire.values[1]=wire.policy_blocked;}const int rc=client.exchange(wire,&reply);
        if(rc||reply.result)std::cerr<<"operation "<<r.operation<<" session "<<r.session<<" revision "<<r.revision
            <<" transport "<<rc<<" result "<<reply.result<<std::endl;
        check(rc==0&&reply.result==0);};send();
    r.operation=Replace;r.revision=1;r.base_kind=1;r.base_value=r.values[0]=303;r.active=0;send();
    waitSnapshot();check(panel.count()==0); // Unknown policy doesn't write.
    r.operation=Policy;r.policy_revision=1;r.policy_known=1;r.policy_blocked=0;send();
    // Accepted before the first ProcessOps: call-zero is an empty mailbox,
    // not detach. It must remain pending until a real matching profile arrives.
    waitSnapshot();check(panel.count()==0);
    check(op13_seed::integratedWorker().status().phase==op13_seed::StockPhase::WaitingProfile);
    frame(304);check(panel.waitCalls(1));waitObserved();check(panel.lastSeed()==102);
    check(op13_seed::integratedWorker().status().phase==op13_seed::StockPhase::RequestReturnedUnconfirmed);
    check(op13_seed::integratedWorker().status().kernel_cache_may_differ);
    const auto firstSequence=op13_seed::integratedWorker().publishedSequence();
    r.policy_revision=2;send();frame(304);waitObserved();check(panel.count()==1);
    check(op13_seed::integratedWorker().publishedSequence()==firstSequence);
    r.operation=Replace;r.revision=2;r.base_value=r.values[0]=301;send();
    frame(303);waitObserved();check(panel.count()==1);
    frame(301,true);waitObserved();check(panel.count()==1);
    frame(301);check(panel.waitCalls(2));waitObserved();check(panel.lastSeed()==101);
    // A failure doesn't demand invented DMA proof before the next explicit request.
    {std::lock_guard<std::mutex> lock(panel.mutex);panel.result={-EPIPE,true};}
    r.revision=3;r.base_value=r.values[0]=307;send();frame(308);check(panel.waitCalls(3));waitObserved();
    check(op13_seed::integratedWorker().status().phase==op13_seed::StockPhase::FailedUnconfirmed);
    {std::lock_guard<std::mutex> lock(panel.mutex);panel.result={0,true};}
    r.revision=4;r.base_kind=2;r.base_value=r.values[0]=2;r.active=0;send();
    frame(301);waitObserved();check(panel.count()==3);
    frame(302);check(panel.waitCalls(4));waitObserved();check(panel.lastSeed()==101);
    r.revision=5;r.values[1]=200;send();frame(302);waitObserved();check(panel.count()==4);
    // Actual receiver Release races an already entered panel call; it must return
    // without holding the Binder worker or pretending to cancel the kernel cache.
    {std::lock_guard<std::mutex> lock(panel.mutex);panel.hold=true;panel.release=false;}
    r.revision=6;r.base_kind=1;r.base_value=r.values[0]=303;send();frame(303);check(panel.waitCalls(5));
    r.operation=Release;send();
    {std::lock_guard<std::mutex> lock(panel.mutex);panel.release=true;panel.changed.notify_all();}
    const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(2);
    while(!op13_seed::integratedWorker().staleDispatches()&&std::chrono::steady_clock::now()<deadline)std::this_thread::yield();
    check(op13_seed::integratedWorker().staleDispatches()>0);
    frame(303);waitSnapshot();waitObserved();check(panel.count()==5);
    check(op13_seed::integratedWorker().status().kernel_cache_may_differ);
    check(client.connect(Role::Stc)==0);r.ticket=client.ticket();r.epoch=client.epoch();
    r.operation=Begin;r.session=2;send();
    r.operation=Policy;r.policy_revision=1;r.policy_known=1;r.policy_blocked=0;send();
    r.operation=Replace;r.revision=1;r.base_kind=1;r.base_value=r.values[0]=307;send();
    frame(307);check(panel.waitCalls(6));waitObserved();check(panel.lastSeed()==100);
    r.operation=Policy;r.policy_revision=2;r.policy_blocked=1;send();frame(307);waitObserved();check(panel.count()==6);
    r.policy_revision=3;r.policy_blocked=0;send();frame(307);check(panel.waitCalls(7));waitObserved();
    // Revision checks happen at the real Receiver before a snapshot can escape.
    const auto beforeBad=op13_seed::integratedWorker().publishedSequence();
    r.operation=Replace;r.revision=2;r.base_kind=1;r.base_value=r.values[0]=303;r.policy_revision=2;
    check(client.exchange(r,&reply)==0&&reply.result==-ESTALE);
    check(op13_seed::integratedWorker().publishedSequence()==beforeBad);
    r.policy_revision=3;send();waitSnapshot();check(panel.count()==7);
    // Kind zero revokes a request that has not seen its matching profile.
    r.revision=3;r.base_kind=0;r.base_value=r.values[0]=-1;send();waitSnapshot();
    frame(303);waitObserved();check(panel.count()==7);
    r.revision=4;r.base_kind=2;r.base_value=r.values[0]=3;send();
    frame(302);waitObserved();check(panel.count()==7);
    frame(301);check(panel.waitCalls(8));waitObserved();check(panel.lastSeed()==101);
    // A new Begin revokes a pending request; arbitrary SDR cannot take ownership.
    r.revision=5;r.base_kind=1;r.base_value=r.values[0]=303;send();waitSnapshot();
    r.operation=Begin;r.session=3;send();waitSnapshot();frame(303);waitObserved();check(panel.count()==8);
    r.operation=Policy;r.policy_revision=1;r.policy_known=1;r.policy_blocked=0;send();
    r.operation=Replace;r.revision=1;r.base_kind=1;r.base_value=r.values[0]=307;send();waitSnapshot();
    const auto beforeClose=op13_seed::integratedWorker().publishedSequence();client.close();
    const auto closeDeadline=std::chrono::steady_clock::now()+std::chrono::seconds(2);
    while(op13_seed::integratedWorker().publishedSequence()==beforeClose&&std::chrono::steady_clock::now()<closeDeadline)
        std::this_thread::yield();
    check(op13_seed::integratedWorker().publishedSequence()>beforeClose);waitSnapshot();
    frame(307);waitObserved();check(panel.count()==8);
    const auto oldEpoch=r.epoch;check(p->DeInit()==0);
    check(p->Init("AA545")==0);check(client.connect(Role::Stc)==0);check(client.epoch()!=oldEpoch);
    r={};r.epoch=client.epoch();r.ticket=client.ticket();r.session=1;r.user=11;r.operation=Begin;send();waitSnapshot();
    check(op13_seed::integratedWorker().status().kernel_cache_may_differ);
    frame(301);waitObserved();check(panel.count()==8);
    r.operation=Policy;r.policy_revision=1;r.policy_known=1;r.policy_blocked=0;send();
    r.operation=Replace;r.revision=1;r.base_kind=1;r.base_value=r.values[0]=301;send();
    frame(302);check(panel.waitCalls(9));waitObserved();check(panel.lastSeed()==101);
    client.close();check(p->DeInit()==0);delete p;check(panel.count()==9);
    std::cout<<"PASS "<<checks<<" actual receiver/socket -> ProcessOps -> worker -> controlled PanelFeature4 checks\n";
}
