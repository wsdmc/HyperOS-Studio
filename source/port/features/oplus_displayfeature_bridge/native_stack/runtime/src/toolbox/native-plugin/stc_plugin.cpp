#include "stc_control.h"
#include "toolbox_control.h"
#include "color_receiver_v2.h"
#include "publication.h"
#include "seed_integrated_worker.h"
#include "seed_panel_ndk.h"
#include <sys/random.h>
#include <cerrno>
#include <cstring>
#include <new>
namespace stcfix {
// Process lifetime objects; workers stop before controls or observer detach.
Control& control(){static auto* c=new Control;return *c;}
toolbox::Control& toolbox_control(){static auto* c=new toolbox::Control;return *c;}
colorv2::Receiver& receiver(){static auto* r=new colorv2::Receiver(control(),toolbox_control());return *r;}
colorv2::Server& server(){static auto* s=new colorv2::Server;return *s;}
#ifdef OP13_TOOLBOX_TEST_HOOKS
void toolbox_test_before_expert();
#endif
#ifndef OP13_SEED_CONTROLLED_PANEL
op13_seed::PanelChannel& seed_panel(){static auto* p=new op13_seed::NdkSeedPanel;return *p;}
#else
op13_seed::PanelChannel& seed_panel();
#endif
class Plugin final : public snapdragoncolor::ScPostBlendInterface {
public:
    ~Plugin() override {DeInit();}
    int Init(const std::string& panel) override {
        std::lock_guard<std::mutex> life(lifecycle_);
        std::lock_guard<std::mutex> frame(colorv2::publication_mutex());
        if(attached_)return -EALREADY;
        if(panel.find("AA545")==std::string::npos&&panel.find("AA569")==std::string::npos)return 0;
        uint64_t epoch=0;
        if(getrandom(&epoch,sizeof(epoch),0)!=sizeof(epoch))return 0;
        epoch&=INT64_MAX;if(!epoch)return 0;
        if(control().attach(epoch))return 0;
        if(toolbox_control().attach(epoch)){control().detach();return 0;}
        op13_seed::observer().attach(epoch);
        int rc=op13_seed::integratedWorker().start(op13_seed::observer(),seed_panel());
        if(rc){op13_seed::observer().detach();toolbox_control().detach();control().detach();return 0;}
        rc=server().start(&receiver(),colorv2::Role::Stc);
        if(rc){op13_seed::integratedWorker().stop();op13_seed::observer().detach();toolbox_control().detach();control().detach();return 0;}
        attached_=true;return 0;
    }
    int DeInit() override {
        std::lock_guard<std::mutex> life(lifecycle_);
        {std::lock_guard<std::mutex> frame(colorv2::publication_mutex());
         if(!attached_)return 0;attached_=false;}
        // Receiver shutdown can acquire publication; never join under that lock.
        server().stop();op13_seed::integratedWorker().stop();
        std::lock_guard<std::mutex> frame(colorv2::publication_mutex());
        op13_seed::observer().detach();toolbox_control().detach();control().detach();return 0;
    }
    int SetProperty(const snapdragoncolor::ScPayload& p) override {
        using namespace snapdragoncolor;
        std::lock_guard<std::mutex> frame(colorv2::publication_mutex());
        if(p.version!=sizeof(p))return -EINVAL;
        if(p.prop==6){
            if(!attached_||p.len!=sizeof(video_lut::GamutCaps)||!p.payload)return -EINVAL;
            return toolbox_control().gamut_caps(*reinterpret_cast<const video_lut::GamutCaps*>(p.payload));
        }
        if(p.prop==7){
            if(!attached_||p.len!=sizeof(PostBlendGammaHwConfig)||!p.payload)return -EINVAL;
            return control().gamma_caps(*reinterpret_cast<const PostBlendGammaHwConfig*>(p.payload));
        }
        if(p.prop!=kCalibration)return -EOPNOTSUPP;
        if(!attached_||p.len!=1||!p.payload)return -EINVAL;
        const auto value=*reinterpret_cast<const uint8_t*>(p.payload);
        if(value>1)return -EINVAL;
        toolbox_control().invalidate();return control().calibration(value!=0);
    }
    int GetProperty(snapdragoncolor::ScPayload* p) override {
        using namespace snapdragoncolor;
        std::lock_guard<std::mutex> frame(colorv2::publication_mutex());
        if(!p||p->version!=sizeof(*p)||!p->payload)return -EINVAL;
        if(p->prop==kModeList){
            if(p->len!=sizeof(ColorModeList))return -EINVAL;
            auto* list=reinterpret_cast<ColorModeList*>(p->payload);
            if(list->version!=sizeof(ColorModeList)+sizeof(ColorMode))return -EINVAL;
            list->list.clear();if(!attached_)return 0;
            ColorMode mode{};mode.gamut=ColorPrimaries_Max;mode.gamma=Transfer_Max;
            mode.intent=kOemModulateHw;mode.intent_name="standard";
            list->list.push_back(std::move(mode));return 0;
        }
        if(p->prop==kNeedsUpdate){
            if(p->len!=1)return -EINVAL;
            const auto tb=toolbox_control().status();
            const bool owned=tb.selection.game||tb.selection.video;
            // Retain expert dirtiness while toolbox owns output, then consume
            // it on the first fresh frame after toolbox release.
            *reinterpret_cast<bool*>(p->payload)=attached_&&(tb.dirty||(!owned&&control().status().dirty));return 0;
        }
        // Keep the original unsupported GetProperty 0x800 response: this C17
        // manager then advertises Gamut/IGC/GC, including real property-6 caps.
        return -EOPNOTSUPP;
    }
    int ProcessOps(snapdragoncolor::ScOps op,const snapdragoncolor::ScPayload& in,
                   snapdragoncolor::ScPayload* out) override {
        using namespace snapdragoncolor;
        std::lock_guard<std::mutex> frame(colorv2::publication_mutex());
        if(!attached_)return 0;
        if(in.version!=sizeof(in)||!out||out->version!=sizeof(*out))return -EINVAL;
        if(op==kScModeSwAssets)return 0;
        if(op!=kScModeRenderIntent)return -EOPNOTSUPP;
        if(in.prop!=kModeRenderInputParams||out->prop!=kHwConfigPayloadParam||
           in.len!=sizeof(ModeRenderInputParams)||out->len!=sizeof(HwConfigOutputParams)||!in.payload||!out->payload)return -EINVAL;
        auto& input=*reinterpret_cast<const ModeRenderInputParams*>(in.payload);
        auto* output=reinterpret_cast<HwConfigOutputParams*>(out->payload);
        if(input.version!=sizeof(input)||output->version!=sizeof(*output))return -EINVAL;
        // The seed mailbox observes the real preceding factory assets, retaining
        // original tri-state policy and asynchronous Binder-worker semantics.
        op13_seed::observer().publish(input,*output);
        bool owns=false;
        toolbox_control().process(input,output,control().status().calibration,&owns);
#ifdef OP13_TOOLBOX_TEST_HOOKS
        toolbox_test_before_expert();
#endif
        if(!owns)control().process(input,output);
        // Errors stay in diagnostics; never abort unrelated factory processing.
        return 0;
    }
private:
    std::mutex lifecycle_;bool attached_=false;
};
}
extern "C" __attribute__((visibility("default")))
snapdragoncolor::ScPostBlendInterface* GetScPostBlendInterface(uint32_t major,uint32_t minor){
    if(major!=2||minor!=0)return nullptr;
    return new(std::nothrow) stcfix::Plugin;
}
