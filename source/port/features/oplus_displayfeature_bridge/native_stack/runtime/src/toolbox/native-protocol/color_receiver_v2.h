#pragma once
#include "color_wire_v2.h"
#include "stc_control.h"
#include "toolbox_control.h"
#include <mutex>
namespace colorv2 {
class Receiver final:public Endpoint {
public:
    Receiver(stcfix::Control& control,toolbox::Control& toolbox):control_(control),toolbox_(toolbox){}
    int call(uint64_t,const Request&,Reply*)override;
    void connected(uint64_t)override;
    void disconnected(uint64_t)override;
private:
    std::mutex mutex_;
    stcfix::Control& control_;
    toolbox::Control& toolbox_;
    uint64_t high_ticket_=0,owner_ticket_=0,retired_ticket_=0,release_ticket_=0,session_=0,revision_=0,policy_revision_=0;
    int user_=-1;bool known_=false,blocked_=true,has_desired_=false;
    bool hard_known_=false,hard_blocked_=true;
    uint64_t accepted_ticket_=0,user_fence_ticket_=0;
    Request desired_{};
    int apply();void fill(uint64_t,Reply*);int clear();void publish_seed();
};
}
