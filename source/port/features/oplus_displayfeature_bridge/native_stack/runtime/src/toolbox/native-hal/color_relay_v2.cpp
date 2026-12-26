#include "color_relay_v2.h"
#include <algorithm>
#include <cerrno>
#include <mutex>
#include <cstdio>
#include <sys/random.h>
namespace colorv2 {
namespace {std::mutex protocol_mutex;std::atomic<bool> published_active{false};}
std::mutex& hal_protocol_mutex(){return protocol_mutex;}
void Relay::set_active(bool value){active_.store(value);if(publish_)published_active.store(value);}
void Relay::lost() {
    hard_known_=false;hard_blocked_=true;
    client_.close();set_active(false);last_={};last_.session=session_;last_.user=user_;last_.flags=16;
    if(refresh_)(void)refresh_();
}
void Relay::stamp(uint64_t ticket,Reply* reply){
    reply->epoch=epoch_;reply->ticket=ticket;
    reply->capabilities=(reply->capabilities&~(kNoGame19|kNoVideo27))|backend_|kToolbox;
    reply->flags=(reply->flags&31U)|(toolbox_last_.flags&0xe0U);
    if(toolbox_last_.flags&0xc0U){reply->generation=toolbox_last_.generation;reply->produced=toolbox_last_.produced;reply->error=toolbox_last_.error;reply->changed=toolbox_last_.changed;}
}
void Relay::toolbox_lost(){
    const bool had=(toolbox_last_.flags&0xc0U)!=0;
    toolbox_client_.close();toolbox_last_={};game_=video_=0;toolbox_revision_=0;
    if(had&&refresh_)(void)refresh_();
}
int Relay::toolbox_send(int game,int video){
    if(toolbox_revision_==INT64_MAX)return -EOVERFLOW;
    Request r;r.operation=ToolboxReplace;r.epoch=toolbox_client_.epoch();r.ticket=toolbox_client_.ticket();
    r.revision=++toolbox_revision_;r.values[0]=game;r.values[1]=video;
    Reply reply;int rc=toolbox_client_.exchange(r,&reply);
    if(rc){toolbox_lost();return rc;}
    if(reply.result)return reply.result;
    if(reply.revision!=r.revision||!(reply.flags&0x20U)){toolbox_lost();return -EPROTO;}
    toolbox_last_=reply;game_=game;video_=video;return 0;
}
int Relay::toolbox_probe(bool initialize){
    if(!toolbox_client_.alive()){
        toolbox_lost();
        if(!initialize)return -ENOTCONN;
        int rc=toolbox_client_.connect(Role::Stc);if(rc)return rc;
        rc=toolbox_send(0,0);if(rc){toolbox_lost();return rc;}
        // EOF-triggered clearing can happen after the initial loss refresh.
        // This accepted off state is authoritative before requesting a frame.
        if(refresh_)(void)refresh_();
    }
    Request r;Reply reply;int rc=toolbox_client_.exchange(r,&reply);
    if(rc||reply.result||!(reply.capabilities&kToolbox)||!(reply.flags&0x20U)){
        toolbox_lost();return rc?rc:reply.result?reply.result:-EPROTO;
    }
    toolbox_last_=reply;
    // A new numeric-user Begin fences prior selections inside STC. Do not
    // resurrect the other source from the HAL's previous request cache.
    if(!(reply.flags&0x40U))game_=0;
    if(!(reply.flags&0x80U))video_=0;
    return 0;
}
int Relay::toolbox_request(int mode,int value){
    std::lock_guard<std::mutex> lock(hal_protocol_mutex());
    if(mode!=19&&mode!=27)return -EINVAL;
    const bool supported=value>=0&&value<=4;
    int rc=toolbox_probe(true);if(rc)return rc;
    auto send=[&](){return toolbox_send(mode==19?(supported?value:0):game_,mode==27?(supported?value:0):video_);};
    rc=send();
    if(rc==-ESTALE){
        // A user fence retires this connection. Reconnect, explicitly clear,
        // then apply only the current command, never an old user's selection.
        toolbox_lost();rc=toolbox_probe(true);if(!rc)rc=send();
    }
    if(!rc&&refresh_)rc=refresh_();
    if(rc)return rc;
    return supported?0:-EOPNOTSUPP;
}
Reply Relay::snapshot(){
    std::lock_guard<std::mutex> lock(hal_protocol_mutex());
    if(toolbox_probe(false))return {};
    Request r;r.operation=ToolboxInspect;r.epoch=toolbox_client_.epoch();r.ticket=toolbox_client_.ticket();
    Reply reply;int rc=toolbox_client_.exchange(r,&reply);
    if(rc||reply.result){toolbox_lost();return {};}
    return reply;
}
int Relay::forward(const Request& request,Reply* reply) {
    Request next=request;next.epoch=client_.epoch();next.ticket=client_.ticket();
    int rc=client_.exchange(next,reply);if(rc){lost();return rc;}
    return reply->result;
}
int Relay::call(uint64_t ticket,const Request& request,Reply* reply) {
    std::lock_guard<std::mutex> lock(hal_protocol_mutex());
    if(active_.load()&&!client_.alive())lost();
    (void)toolbox_probe(true);
    if(!reply)return -EINVAL;*reply=last_;stamp(ticket,reply);
    auto failure=[&](int rc){reply->result=rc;return 0;};
    int rc=validate_header(request);if(rc)return failure(rc);
    if(request.operation>=ToolboxReplace)return failure(-EPERM);
    if(!ticket||ticket>INT64_MAX)return failure(-EINVAL);
    if(request.operation==Hello){
        if(request.session&&(!active_.load()||ticket!=owner_ticket_||request.session!=session_||request.user!=user_))return failure(-ESTALE);
        if(active_.load()){
            Request hello;Reply fresh;rc=client_.exchange(hello,&fresh);
            if(rc||fresh.result){lost();*reply=last_;stamp(ticket,reply);return failure(rc?rc:fresh.result);}
            last_=fresh;*reply=last_;stamp(ticket,reply);
        }
        reply->result=0;reply->flags|=1;return 0;
    }
    if(!ticket||ticket>INT64_MAX||request.epoch!=epoch_||request.ticket!=ticket)return failure(-ESTALE);
    if(!request.session||request.session>INT64_MAX||request.user<0)return failure(-EINVAL);
    if(request.operation==Begin) {
        if(ticket<=retired_ticket_&&ticket==high_ticket_)return failure(-ESTALE);
        if(ticket<high_ticket_)return failure(-ESTALE);
        if(ticket==high_ticket_&&request.session<=session_) {
            if(ticket!=owner_ticket_||request.session!=session_||request.user!=user_)return failure(-ESTALE);
            if(active_.load())return failure(refresh_?refresh_():-ENOSYS);
        }
        // Opening a new downstream connection gives a server-assigned ordering
        // ticket. No caller can choose a ticket that revives an old connection.
        // The fence advances before reconnecting: a failed new owner's Begin
        // cannot leave the previous upstream identity able to revive its lease.
        if(active_.load()) {
            Request release;release.operation=Release;release.session=session_;release.user=user_;
            Reply ignored;(void)forward(release,&ignored);
            if(refresh_)(void)refresh_();
        }
        set_active(false);client_.close();high_ticket_=owner_ticket_=ticket;release_ticket_=0;
        session_=request.session;user_=request.user;last_={};last_.session=session_;last_.user=user_;last_.flags=16;
        *reply=last_;stamp(ticket,reply);
        rc=client_.connect(Role::Stc);if(rc)return failure(rc);
        Reply downstream;rc=forward(request,&downstream);if(rc){client_.close();return failure(rc);}
        set_active(true);
        last_=downstream;
        hard_known_=false;hard_blocked_=true;
    }else {
        if(request.operation==Release&&ticket==release_ticket_&&request.session==session_&&request.user==user_)
            return failure(refresh_?refresh_():-ENOSYS);
        if(ticket!=owner_ticket_||request.session!=session_||request.user!=user_||!active_.load())return failure(-ESTALE);
        Reply downstream;rc=forward(request,&downstream);if(rc){*reply=last_;stamp(ticket,reply);return failure(rc);}last_=downstream;
        if(request.operation==Policy){hard_known_=request.values[0]!=0;hard_blocked_=request.values[1]!=0;}
        if(request.operation==Release){hard_known_=false;hard_blocked_=true;client_.close();set_active(false);release_ticket_=ticket;retired_ticket_=std::max(retired_ticket_,ticket);owner_ticket_=0;}
    }
    (void)toolbox_probe(false);*reply=last_;stamp(ticket,reply);
    // Refresh failure is retriable; receiver revision remains accepted and the
    // identical replacement will only retry this refresh, not add another layer.
    rc=refresh_?refresh_():-ENOSYS;reply->result=rc;return 0;
}
void Relay::disconnected(uint64_t ticket) {
    std::lock_guard<std::mutex> lock(hal_protocol_mutex());
    if(ticket==release_ticket_)release_ticket_=0;
    if(ticket!=owner_ticket_)return;
    hard_known_=false;hard_blocked_=true;
    retired_ticket_=std::max(retired_ticket_,ticket);
    // Explicit release completes the STC-side disable before refresh. Closing
    // the persistent socket independently revokes if this transaction fails.
    Request release;release.operation=Release;release.session=session_;release.user=user_;
    Reply ignored;if(active_.load())(void)forward(release,&ignored);
    client_.close();set_active(false);owner_ticket_=0;last_={};last_.session=session_;last_.user=user_;last_.flags=16;
    if(refresh_)(void)refresh_();
}
void Relay::idle(){std::lock_guard<std::mutex> lock(hal_protocol_mutex());if(active_.load()&&!client_.alive())lost();
    const auto now=std::chrono::steady_clock::now();if(now>=toolbox_poll_){toolbox_poll_=now+std::chrono::seconds(2);(void)toolbox_probe(true);}}
namespace {std::mutex mutex;Server server;Relay* relay=nullptr;}
int start_hal_relay(Refresh refresh,uint32_t backend) {
    if(backend&~(kNoGame19|kNoVideo27))return -EINVAL;
    std::lock_guard<std::mutex> lock(mutex);if(relay)return 0;
    uint64_t epoch=0;if(getrandom(&epoch,sizeof(epoch),0)!=sizeof(epoch))return -EIO;
    epoch&=INT64_MAX;if(!epoch)return -EIO;
    auto* value=new(std::nothrow) Relay(epoch,refresh,true,backend);if(!value)return -ENOMEM;
    int rc=server.start(value,Role::Hal);if(rc){delete value;return rc;}relay=value;return 0;
}
void stop_hal_relay(){std::lock_guard<std::mutex> lock(mutex);server.stop();delete relay;relay=nullptr;}
bool hal_relay_active(){return published_active.load();}
int hal_toolbox_request(int mode,int value){std::lock_guard<std::mutex> lock(mutex);return relay?relay->toolbox_request(mode,value):-ENODEV;}
void hal_color_diagnostics(char* out,size_t size){
    if(!out||!size)return;std::lock_guard<std::mutex> lock(mutex);
    if(!relay){std::snprintf(out,size,"STCv2: available=0 acknowledgement=cpu-generation-only\n");return;}
    const Reply s=relay->snapshot();
    static constexpr const char* names[]={"none","invalid_argument","unsupported_style","envelope_version","hdr_metadata","unsupported_transfer","unsupported_mode","hdr_asset","missing_gamut","duplicate_gamut","gamut_payload","gamut_version","gamut_enabled","base_count","base_nonuniform","base_grid","base_range","disabled_caps_missing","disabled_caps_version","disabled_caps_grid","disabled_caps_width"};
    const uint32_t reason=static_cast<uint32_t>(s.policy_revision);
    const char* why=reason<sizeof(names)/sizeof(*names)?names[reason]:"unknown_reason";
    std::snprintf(out,size,"STCv2-toolbox: available=%d stcEpoch=%llu owner=%llu revision=%llu requested=%llu produced=%llu error=%d changed=%u toolboxKnown=%d game=%d video=%u hardKnown=%d hardBlocked=%d dirty=%d skip=%s acknowledgement=cpu-generation-only\n",
        s.epoch!=0,static_cast<unsigned long long>(s.epoch),static_cast<unsigned long long>(s.session),static_cast<unsigned long long>(s.revision),
        static_cast<unsigned long long>(s.generation),static_cast<unsigned long long>(s.produced),s.error,s.changed,
        (s.flags&0x20U)!=0,s.user,static_cast<uint32_t>(s.policy_revision>>32),
        (s.flags&2U)!=0,(s.flags&4U)!=0,(s.flags&8U)!=0,why);
}
}
