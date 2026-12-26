#include "toolbox_control.h"
#include <cerrno>
#include <algorithm>
namespace toolbox {
void Control::clear(){state_.selection={};state_.owner=state_.revision=0;state_.dirty=true;state_.changed=0;state_.error=0;state_.skip_reason=video_lut::SkipReason::none;state_.block_reason=0;if(state_.generation<INT64_MAX)++state_.generation;}
int Control::attach(uint64_t epoch){std::lock_guard<std::mutex> l(mutex_);if(!epoch||epoch>INT64_MAX)return -EINVAL;if(state_.initialized)return -EBUSY;state_={};state_.epoch=epoch;state_.initialized=true;high_=retired_=0;caps_={};return 0;}
void Control::detach(){std::lock_guard<std::mutex> l(mutex_);clear();state_.initialized=false;state_.dirty=false;state_.hard_known=false;state_.hard_blocked=true;state_.caps_known=false;caps_={};}
int Control::replace(uint64_t epoch,uint64_t ticket,uint64_t revision,Selection s){
    int rc=validate(s);if(rc)return rc;
    std::lock_guard<std::mutex> l(mutex_);
    if(!state_.initialized)return -ENODEV;
    if(epoch!=state_.epoch)return -ESTALE;
    if(!ticket||ticket>INT64_MAX||!revision||revision>INT64_MAX)return -EINVAL;
    if(ticket<=retired_||ticket<high_)return -ESTALE;
    if(ticket==state_.owner){
        if(revision<state_.revision)return -ESTALE;
        if(revision==state_.revision)return s.game==state_.selection.game&&s.video==state_.selection.video?0:-EALREADY;
    }else{
        if(ticket==high_)return -ESTALE;
        high_=ticket;
    }
    if(state_.generation==INT64_MAX)return -EOVERFLOW;
    state_.owner=ticket;state_.revision=revision;state_.selection=s;
    ++state_.generation;state_.dirty=true;state_.error=0;state_.changed=0;state_.skip_reason=video_lut::SkipReason::none;state_.block_reason=0;return 0;
}
void Control::disconnected(uint64_t ticket){std::lock_guard<std::mutex> l(mutex_);if(ticket!=state_.owner)return;retired_=std::max(retired_,ticket);clear();}
void Control::fence(){std::lock_guard<std::mutex> l(mutex_);retired_=std::max(retired_,high_);clear();state_.hard_known=false;state_.hard_blocked=true;}
void Control::protection(bool known,bool blocked){std::lock_guard<std::mutex> l(mutex_);if(state_.hard_known==known&&state_.hard_blocked==blocked)return;state_.hard_known=known;state_.hard_blocked=blocked;state_.dirty=true;}
void Control::invalidate(){std::lock_guard<std::mutex> l(mutex_);if(state_.initialized)state_.dirty=true;}
int Control::gamut_caps(const video_lut::GamutCaps& caps){
    std::lock_guard<std::mutex> l(mutex_);if(!state_.initialized)return -ENODEV;
    // Preserve exact advertised fixed fields for validation and diagnostics;
    // never copy/dereference the optional capability vector's transient data.
    caps_.version=caps.version;caps_.grid=caps.grid;caps_.width=caps.width;
    state_.caps_known=true;state_.caps_version=caps.version;state_.caps_grid=caps.grid;state_.caps_width=caps.width;
    state_.dirty=true;return 0;
}
Status Control::status(){std::lock_guard<std::mutex> l(mutex_);return state_;}
int Control::process(const snapdragoncolor::ModeRenderInputParams& in,snapdragoncolor::HwConfigOutputParams* out,bool calibration,bool* owns){
    if(!owns)return -EINVAL;
    std::lock_guard<std::mutex> l(mutex_);*owns=false;
    if(!state_.initialized)return -ENODEV;
    *owns=state_.selection.game||state_.selection.video;
    state_.skip_reason=video_lut::SkipReason::none;state_.block_reason=0;
    if(in.version!=sizeof(in)||!out||out->version!=sizeof(*out)){
        state_.error=-EPROTO;state_.changed=0;return -EPROTO;
    }
    if(!*owns){state_.error=0;state_.changed=0;state_.dirty=false;state_.produced=state_.generation;return 0;}
    uint32_t changed=0;
    state_.block_reason=calibration?1:!state_.hard_known?2:state_.hard_blocked?3:0;
    const int rc=state_.block_reason?-EAGAIN:compose(state_.selection,in,out,&changed,
        state_.caps_known?&caps_:nullptr,&state_.skip_reason);
    state_.error=rc;state_.changed=rc?0:changed;state_.dirty=false;
    if(!rc)state_.produced=state_.generation;
    return rc;
}
}
