#include "stc_control.h"
#include <cerrno>
#include <limits>
namespace stcfix {
int Control::attach(uint64_t epoch) {
    std::lock_guard<std::mutex> lock(mutex_);
    if(!epoch)return -EINVAL;
    if(state_.initialized)return -EBUSY;
    state_={};state_.epoch=epoch;state_.initialized=true;values_={};has_caps_=false;caps_={};return 0;
}
void Control::detach() {
    std::lock_guard<std::mutex> lock(mutex_);
    state_.initialized=false;state_.active=false;state_.dirty=false;
}
Status Control::status() {
    std::lock_guard<std::mutex> lock(mutex_);return state_;
}
int Control::request(uint64_t epoch,uint64_t expected,bool active,const Values& values) {
    const int rc=active?validate(values):0;if(rc)return rc;
    std::lock_guard<std::mutex> lock(mutex_);
    if(!state_.initialized)return -ENODEV;
    if(epoch!=state_.epoch)return -ESTALE;
    if(expected!=state_.requested)return -EAGAIN;
    if(state_.requested==static_cast<uint64_t>(std::numeric_limits<int64_t>::max()))return -EOVERFLOW;
    values_=values;state_.active=active;++state_.requested;state_.dirty=true;
    state_.last_error=0;return 0;
}
int Control::calibration(bool enabled) {
    std::lock_guard<std::mutex> lock(mutex_);
    state_.calibration=enabled;state_.dirty=true;return 0;
}
int Control::gamma_caps(const snapdragoncolor::PostBlendGammaHwConfig& caps) {
    std::lock_guard<std::mutex> lock(mutex_);
    if(caps.gamma_version!=sizeof(snapdragoncolor::GammaPostBlendConfig))return -EPROTO;
    caps_=caps;has_caps_=true;return 0;
}
int Control::process(const snapdragoncolor::ModeRenderInputParams& in,
                     snapdragoncolor::HwConfigOutputParams* out) {
    std::lock_guard<std::mutex> lock(mutex_);
    if(!state_.initialized)return -ENODEV;
    uint32_t changed=0;
    // Serialize publication against new requests: a completed disable request
    // cannot be followed by publication of an old in-flight expert frame here.
    const int rc=state_.active?(state_.calibration?-EAGAIN:compose(values_,in,out,&changed,has_caps_?&caps_:nullptr)):0;
    state_.last_error=rc;state_.changed=rc?0:changed;
    state_.dirty=false;
    if(!rc)state_.produced=state_.requested;
    return rc;
}
}
