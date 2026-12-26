#include "color_receiver_v2.h"
#include "seed_integrated_worker.h"
#include "publication.h"
#include <algorithm>
#include <cerrno>
#include <cstring>
#include <limits>
namespace colorv2 {
int Receiver::clear() {
    const auto s=control_.status();stcfix::Values identity;
    return control_.request(s.epoch,s.requested,false,identity);
}
int Receiver::apply() {
    const auto s=control_.status();stcfix::Values v;
    for(unsigned i=0;i<9;++i)v.v[i]=desired_.values[i];
    return control_.request(s.epoch,s.requested,has_desired_&&desired_.active&&known_&&!blocked_,v);
}
void Receiver::publish_seed() {
    const auto t=toolbox_.status();
    op13_seed::ReceiverSnapshot s; s.epoch=control_.status().epoch;
    s.ticket=owner_ticket_;s.session=session_;s.user=user_;s.revision=revision_;s.policy_revision=policy_revision_;
    s.known=known_&&t.initialized;s.blocked=blocked_||t.selection.game||t.selection.video;s.desired=has_desired_;
    s.base_kind=desired_.base_kind;s.base_value=desired_.base_value;
    op13_seed::integratedWorker().publish(s);
}
void Receiver::fill(uint64_t connection,Reply* reply) {
    const auto s=control_.status();*reply={};reply->epoch=s.epoch;reply->ticket=connection;
    reply->session=session_;reply->revision=revision_;reply->policy_revision=policy_revision_;reply->user=user_;
    reply->produced=s.produced;reply->generation=s.requested;reply->error=s.last_error;reply->changed=s.changed;
    reply->flags=(s.initialized?1U:0U)|(s.active?2U:0U)|(s.dirty?4U:0U)|(known_?8U:0U)|(blocked_?16U:0U);
    reply->capabilities|=kToolbox;
    const auto t=toolbox_.status();
    if(t.initialized&&t.epoch==s.epoch) {
        reply->flags|=kToolboxKnown|(t.selection.game?kToolboxGame:0U)|(t.selection.video?kToolboxVideo:0U);
        if(t.selection.game||t.selection.video) {
            reply->flags=(reply->flags&~4U)|(t.dirty?4U:0U);
            reply->produced=t.produced;reply->generation=t.generation;
            reply->error=t.error;reply->changed=t.changed;
        }
    }
}
int Receiver::call(uint64_t connection,const Request& r,Reply* reply) {
    if(!reply)return -EINVAL;
    std::lock_guard<std::mutex> publication(publication_mutex());
    std::lock_guard<std::mutex> lock(mutex_);
    fill(connection,reply);
    auto finish=[&](int rc){
        if(!rc&&r.operation!=Hello&&r.operation!=ToolboxInspect)publish_seed();fill(connection,reply);
        if(r.operation==ToolboxReplace||r.operation==ToolboxInspect) {
            const auto t=toolbox_.status();reply->revision=t.revision;
            reply->generation=t.generation;reply->produced=t.produced;reply->error=t.error;reply->changed=t.changed;
            reply->flags=(reply->flags&~4U)|(t.dirty?4U:0U);
            if(r.operation==ToolboxInspect) {
                reply->session=t.owner;reply->user=t.selection.game;
                reply->policy_revision=(uint64_t(t.selection.video)<<32)|uint64_t(t.skip_reason);
                reply->flags=(reply->flags&0xe0U)|(t.initialized?1U:0U)|(t.hard_known?2U:0U)|(t.hard_blocked?4U:0U)|(t.dirty?8U:0U);
            }
        }
        reply->result=rc;return 0;
    };
    int rc=validate_header(r);if(rc)return finish(rc);
    if(!connection||connection>INT64_MAX)return finish(-EINVAL);
    accepted_ticket_=std::max(accepted_ticket_,connection);
    const auto status=control_.status();if(!status.initialized)return finish(-ENODEV);
    if(r.operation==Hello)return finish(0);
    if(r.epoch!=status.epoch||r.ticket!=connection)return finish(-ESTALE);
    if(r.operation==ToolboxInspect)return finish(0);
    // This authenticated HAL connection owns an independent toolbox lease.
    // Its server ticket and revision must never borrow the expert user/session.
    if(r.operation==ToolboxReplace) {
        if(connection<=user_fence_ticket_)return finish(-ESTALE);
        return finish(toolbox_.replace(r.epoch,connection,r.revision,{r.values[0],r.values[1]}));
    }
    if(!r.session||r.session>INT64_MAX||r.user<0)return finish(-EINVAL);
    if(r.operation==Begin) {
        if(connection<=retired_ticket_&&connection==high_ticket_)return finish(-ESTALE);
        if(connection<high_ticket_)return finish(-ESTALE);
        if(connection==high_ticket_ && r.session<=session_) {
            if(connection==owner_ticket_&&r.session==session_&&r.user==user_)return finish(0);
            return finish(-ESTALE);
        }
        rc=clear();if(rc)return finish(rc);
        if(user_!=r.user){toolbox_.fence();user_fence_ticket_=accepted_ticket_;}
        toolbox_.protection(false,true);hard_known_=false;hard_blocked_=true;
        high_ticket_=owner_ticket_=connection;release_ticket_=0;session_=r.session;user_=r.user;
        revision_=policy_revision_=0;known_=false;blocked_=true;has_desired_=false;desired_={};
        return finish(0);
    }
    if(r.operation==Release&&connection==release_ticket_&&r.session==session_&&r.user==user_)return finish(0);
    if(connection!=owner_ticket_||r.session!=session_||r.user!=user_)return finish(-ESTALE);
    if(r.operation==Release) {
        rc=clear();if(rc)return finish(rc);
        toolbox_.protection(false,true);hard_known_=false;hard_blocked_=true;
        release_ticket_=connection;retired_ticket_=std::max(retired_ticket_,connection);
        owner_ticket_=0;has_desired_=false;known_=false;blocked_=true;return finish(0);
    }
    if(r.operation==Policy) {
        if((r.policy_known!=0&&r.policy_known!=1)||(r.policy_blocked!=0&&r.policy_blocked!=1)||
           (r.values[0]!=0&&r.values[0]!=1)||(r.values[1]!=0&&r.values[1]!=1)||
           !r.policy_revision||r.policy_revision>INT64_MAX)return finish(-EINVAL);
        if(r.policy_revision<policy_revision_)return finish(-ESTALE);
        if(r.policy_revision==policy_revision_)return finish(known_==bool(r.policy_known)&&blocked_==bool(r.policy_blocked)&&
            hard_known_==bool(r.values[0])&&hard_blocked_==bool(r.values[1])?0:-EALREADY);
        const bool old_known=known_,old_blocked=blocked_;known_=r.policy_known;blocked_=r.policy_blocked;
        rc=apply();if(rc){known_=old_known;blocked_=old_blocked;return finish(rc);}
        hard_known_=r.values[0];hard_blocked_=r.values[1];toolbox_.protection(hard_known_,hard_blocked_);
        policy_revision_=r.policy_revision;return finish(0);
    }
    if(r.operation!=Replace)return finish(-ENOSYS);
    if(r.policy_revision!=policy_revision_)return finish(-ESTALE);
    if(!r.revision||r.revision>INT64_MAX||r.active<0||r.active>1)return finish(-EINVAL);
    if(r.base_kind<0||r.base_kind>2||r.values[0]!=r.base_value)return finish(-EINVAL);
    if(r.base_kind==0 && (r.base_value!=-1||r.active))return finish(-EINVAL);
    if(r.base_kind==1 && (r.active||(r.base_value!=301&&r.base_value!=303&&r.base_value!=307)))return finish(-EINVAL);
    if(r.base_kind==2 && r.base_value!=2&&r.base_value!=3)return finish(-EOPNOTSUPP);
    if(r.active){stcfix::Values v;std::memcpy(v.v,r.values,sizeof(v.v));rc=stcfix::validate(v);if(rc)return finish(rc);}
    if(r.revision<revision_)return finish(-ESTALE);
    if(r.revision==revision_) {
        const bool same=has_desired_&&r.base_kind==desired_.base_kind&&r.base_value==desired_.base_value&&
            r.active==desired_.active&&std::memcmp(r.values,desired_.values,sizeof(r.values))==0;
        return finish(same?0:-EALREADY);
    }
    const auto previous=desired_;const bool had_desired=has_desired_;desired_=r;has_desired_=true;
    rc=apply();if(rc){desired_=previous;has_desired_=had_desired;return finish(rc);}
    revision_=r.revision;return finish(0);
}
void Receiver::disconnected(uint64_t connection) {
    std::lock_guard<std::mutex> publication(publication_mutex());
    std::lock_guard<std::mutex> lock(mutex_);
    const auto previous_toolbox=toolbox_.status();
    toolbox_.disconnected(connection);
    if(previous_toolbox.owner==connection)publish_seed();
    if(connection==release_ticket_)release_ticket_=0;
    if(connection!=owner_ticket_)return;
    retired_ticket_=std::max(retired_ticket_,connection);
    toolbox_.protection(false,true);hard_known_=false;hard_blocked_=true;
    (void)clear();owner_ticket_=0;known_=false;blocked_=true;has_desired_=false;publish_seed();
}
void Receiver::connected(uint64_t connection) {
    std::lock_guard<std::mutex> publication(publication_mutex());
    std::lock_guard<std::mutex> lock(mutex_);
    accepted_ticket_=std::max(accepted_ticket_,connection);
}
}
