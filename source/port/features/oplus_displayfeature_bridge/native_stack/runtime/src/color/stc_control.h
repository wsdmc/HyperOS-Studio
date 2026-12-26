#pragma once
#include "stc_assets.h"
#include <mutex>
namespace stcfix {
constexpr uint32_t kControlVersion=1;
constexpr char kControlDescriptor[]="vendor.op13.display.IStcControl";
constexpr char kControlInstance[]="vendor.op13.display.IStcControl/default";
// The acknowledgement reports CPU-side generation only, never a display fence.
struct Status {
    uint64_t epoch=0, requested=0, produced=0;
    int32_t last_error=0; uint32_t changed=0;
    bool initialized=false, active=false, dirty=false, calibration=false;
};
class Control {
public:
    int attach(uint64_t epoch);
    void detach();
    Status status();
    int request(uint64_t epoch,uint64_t expected_generation,bool active,const Values&);
    int calibration(bool enabled);
    int gamma_caps(const snapdragoncolor::PostBlendGammaHwConfig&);
    int process(const snapdragoncolor::ModeRenderInputParams&,
                snapdragoncolor::HwConfigOutputParams*);
private:
    std::mutex mutex_;
    Status state_{};
    Values values_{};
    snapdragoncolor::PostBlendGammaHwConfig caps_{};
    bool has_caps_=false;
};
// Abstract Unix socket worker, stopped before Control is detached.
int register_control_service(Control*);
void stop_control_service();
class ControlClient {
public:
    ~ControlClient();
    void disconnect();
    int read_status(Status*);
    int request(bool active,const Values&,Status*);
private:
    int connect();
#ifdef OP13_STC_BINDER_RESEARCH
    void* binder_=nullptr;
#else
    int socket_=-1;
#endif
};
}
