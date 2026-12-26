#include "toolbox_control.h"
#include "color_receiver_v2.h"
#include "publication.h"
#include "seed_integrated_worker.h"
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <future>
#include <iostream>
#include <thread>
extern "C" snapdragoncolor::ScPostBlendInterface* GetScPostBlendInterface(uint32_t,uint32_t);
namespace {
std::mutex hook_mutex;std::condition_variable hook_event;bool hold=false,entered=false,release=false;
struct Panel:op13_seed::PanelChannel{op13_seed::Submission submit(int)override{return {0,true};}} panel;
unsigned checks=0;
void check(bool value){++checks;assert(value);}
}
namespace stcfix {
Control& control();toolbox::Control& toolbox_control();colorv2::Receiver& receiver();
op13_seed::PanelChannel& seed_panel(){return panel;}
void toolbox_test_before_expert(){std::unique_lock<std::mutex> lock(hook_mutex);if(!hold)return;entered=true;hook_event.notify_all();hook_event.wait(lock,[]{return release;});}
}
using namespace snapdragoncolor;
template<class T> HwConfigPayload asset(const char* name,std::shared_ptr<T> ptr){HwConfigPayload a{};a.version=sizeof(a);a.hw_asset=name;a.hw_payload=ptr;a.hw_payload_len=sizeof(T);return a;}
HwConfigOutputParams output(bool gamut_enabled=true){
 HwConfigOutputParams o{};o.version=sizeof(o);
 auto p=std::make_shared<stcfix::PccConfig>();p->version=sizeof(*p);p->enabled=1;p->data.flags=1;for(int r=0;r<3;r++)p->data.c[r][r+1]=1;
 auto pa=std::make_shared<stcfix::PaConfig>();pa->version=sizeof(*pa);pa->enabled=1;pa->flags=1;
 auto gamut=std::make_shared<video_lut::GamutConfig>();gamut->version=sizeof(*gamut);gamut->enabled=gamut_enabled;gamut->lut=*video_lut::factory(1);
 o.payload={asset("PostBlendPCC",p),asset("PostBlendPa",pa),asset("PostBlendGamut",gamut)};return o;
}
int main(){
 using namespace colorv2;auto* plugin=GetScPostBlendInterface(2,0);check(plugin&&plugin->Init("AA545")==0);
 ModeRenderInputParams in{};in.version=sizeof(in);in.color_mode.gamma=Transfer_sRGB;in.color_mode.gamut=ColorPrimaries_BT709_5;in.color_mode.intent=static_cast<RenderIntent>(301);
 auto frame=[&](HwConfigOutputParams& out){ScPayload a{sizeof(ScPayload),sizeof(in),kModeRenderInputParams,reinterpret_cast<uint64_t>(&in)};
  ScPayload b{sizeof(ScPayload),sizeof(out),kHwConfigPayloadParam,reinterpret_cast<uint64_t>(&out)};return plugin->ProcessOps(kScModeRenderIntent,a,&b);};
 auto dirty=[&](){bool value=false;ScPayload p{sizeof(p),sizeof(value),kNeedsUpdate,reinterpret_cast<uint64_t>(&value)};check(plugin->GetProperty(&p)==0);return value;};
 const auto epoch=stcfix::control().status().epoch;Request r;r.epoch=epoch;r.ticket=1;r.session=1;r.user=10;r.operation=Begin;Reply reply;
 auto send=[&](){check(stcfix::receiver().call(1,r,&reply)==0);check(reply.result==0);};send();
 r.operation=Policy;r.policy_known=1;r.policy_blocked=0;r.values[0]=1;r.values[1]=0;r.policy_revision=1;send();
 r.operation=Replace;r.revision=1;r.active=1;r.base_kind=2;r.base_value=r.values[0]=3;r.values[1]=128;send();
 auto expert=output();check(frame(expert)==0);check(static_cast<stcfix::PccConfig*>(expert.payload[0].hw_payload.get())->data.c[0][1]<0.6);
 // Pause a real render exactly between toolbox decision and expert output.
 {std::lock_guard<std::mutex> lock(hook_mutex);hold=true;entered=false;release=false;}
 auto racing=output();auto render=std::async(std::launch::async,[&]{return frame(racing);});
 {std::unique_lock<std::mutex> lock(hook_mutex);check(hook_event.wait_for(lock,std::chrono::seconds(2),[]{return entered;}));}
 Request tb;tb.epoch=epoch;tb.ticket=2;tb.operation=ToolboxReplace;tb.revision=1;tb.values[0]=0;tb.values[1]=1;
 std::atomic<bool> attempted{false};auto request=std::async(std::launch::async,[&]{attempted=true;Reply a;int rc=stcfix::receiver().call(2,tb,&a);return rc?rc:a.result;});
 while(!attempted)std::this_thread::yield();check(request.wait_for(std::chrono::milliseconds(30))==std::future_status::timeout);
 {std::lock_guard<std::mutex> lock(hook_mutex);release=true;hold=false;hook_event.notify_all();}
 check(render.get()==0);check(request.get()==0);
 auto vivid=output();auto original_pcc=vivid.payload[0].hw_payload;check(frame(vivid)==0);check(vivid.payload[0].hw_payload==original_pcc);
 check(stcfix::toolbox_control().status().changed==8);check(!dirty());
 // Exact disabled-caps diagnostic, then property-6 callback enables the block.
 auto disabled=output(false);auto old=disabled.payload[2].hw_payload;check(frame(disabled)==0);check(disabled.payload[2].hw_payload==old);
 check(stcfix::toolbox_control().status().skip_reason==video_lut::SkipReason::disabled_caps_missing);
 video_lut::GamutCaps caps{sizeof(video_lut::GamutConfig),17,12,{}};
 ScPayload cap{sizeof(cap),sizeof(caps),static_cast<ScProperty>(6),reinterpret_cast<uint64_t>(&caps)};
 check(plugin->SetProperty(cap)==0);caps.grid=9;check(dirty()); // copy, not borrowed
 auto supported=output(false);check(frame(supported)==0);check(stcfix::toolbox_control().status().changed==8);
 check(stcfix::toolbox_control().status().caps_grid==17);
 // Calibration and unknown hard protection keep fresh assets untouched.
 uint8_t calibration=1;ScPayload cp{sizeof(cp),1,kCalibration,reinterpret_cast<uint64_t>(&calibration)};check(plugin->SetProperty(cp)==0);
 auto blocked=output();auto unchanged=blocked.payload[2].hw_payload;check(frame(blocked)==0);check(blocked.payload[2].hw_payload==unchanged);check(stcfix::toolbox_control().status().block_reason==1);
 calibration=0;check(plugin->SetProperty(cp)==0);check(dirty());
 auto hdr=output();in.hw_assets_for_mode={"PostBlendHdrBlob"};check(frame(hdr)==0);check(stcfix::toolbox_control().status().skip_reason==video_lut::SkipReason::hdr_asset);in.hw_assets_for_mode.clear();
 // All supported LUT selections route to the right factory ID.
 for(int style:{2,3,4}){tb.revision++;tb.values[0]=style==4?4:0;tb.values[1]=style==4?0:style;check(stcfix::receiver().call(2,tb,&reply)==0&&reply.result==0);
  auto o=output(false);check(frame(o)==0);check(static_cast<video_lut::GamutConfig*>(o.payload[2].hw_payload.get())->lut.id==unsigned(style==3?407:404));}
 // Monochrome/game paths also skip HDR listed only in the outer input list.
 for(auto select:{toolbox::Selection{1,0},toolbox::Selection{0,4}}){auto o=output();auto before=o.payload;uint32_t changed=99;in.hw_assets_for_mode={"PostBlendHdrBlob"};check(toolbox::compose(select,in,&o,&changed)==-EAGAIN&&changed==0);check(o.payload[0].hw_payload==before[0].hw_payload&&o.payload[1].hw_payload==before[1].hw_payload);in.hw_assets_for_mode.clear();}
 tb.revision++;tb.values[0]=0;tb.values[1]=0;check(stcfix::receiver().call(2,tb,&reply)==0&&reply.result==0);check(dirty());
 auto restored=output();check(frame(restored)==0);check(static_cast<stcfix::PccConfig*>(restored.payload[0].hw_payload.get())->data.c[0][1]<0.6);
 auto state=stcfix::toolbox_control().status();check(!state.dirty&&state.produced==state.generation&&state.changed==0);check(!dirty());
 tb.revision++;tb.values[1]=3;check(stcfix::receiver().call(2,tb,&reply)==0&&reply.result==0);stcfix::receiver().disconnected(2);check(dirty());auto cleared=output();check(frame(cleared)==0);check(!stcfix::toolbox_control().status().dirty);
 check(stcfix::receiver().call(2,tb,&reply)==0&&reply.result==-ESTALE);
 // An unsupported request must not mutate the current generation.
 auto before=stcfix::toolbox_control().status();tb.ticket=3;tb.revision=1;tb.values[1]=11;check(stcfix::receiver().call(3,tb,&reply)==0&&reply.result==-EOPNOTSUPP);check(stcfix::toolbox_control().status().generation==before.generation);
 check(plugin->DeInit()==0);check(plugin->Init("AA545")==0);check(stcfix::control().status().epoch!=epoch);check(!stcfix::toolbox_control().status().caps_known);
 check(plugin->DeInit()==0);delete plugin;
 std::cout<<"PASS "<<checks<<" integrated plugin/control/property/restore/publication-race checks\n";
}
