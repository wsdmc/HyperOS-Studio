#pragma once
#include "color_wire_v2.h"
#include <atomic>
#include <mutex>
#include <chrono>
namespace colorv2 {
using Refresh=int (*)();
constexpr uint32_t kNoGame19=0x100,kNoVideo27=0x200;
class Relay final:public Endpoint {
public:
    Relay(uint64_t epoch,Refresh refresh,bool publish=false,uint32_t backend=0):epoch_(epoch),refresh_(refresh),publish_(publish),backend_(backend){}
    int call(uint64_t,const Request&,Reply*)override;
    void disconnected(uint64_t)override;
    void idle()override;
    bool active()const{return active_.load();}
    int toolbox_request(int mode,int value);
    Reply snapshot();
    bool hard_known()const{return hard_known_;}
    bool hard_blocked()const{return hard_blocked_;}
private:
    Client client_;
    Client toolbox_client_;
    Reply toolbox_last_{};
    uint64_t toolbox_revision_=0;
    int game_=0,video_=0;
    std::atomic<bool> hard_known_{false},hard_blocked_{true};
    std::chrono::steady_clock::time_point toolbox_poll_{};
    int toolbox_probe(bool initialize);
    int toolbox_send(int game,int video);
    void toolbox_lost();
    const uint64_t epoch_;Refresh refresh_;const bool publish_;const uint32_t backend_;
    uint64_t high_ticket_=0,owner_ticket_=0,retired_ticket_=0,release_ticket_=0,session_=0;int user_=-1;
    std::atomic<bool> active_{false};
    Reply last_{};
    int forward(const Request&,Reply*);
    void stamp(uint64_t,Reply*);
    void set_active(bool);void lost();
};
// Serializes legacy base writes with the complete lease/refresh transaction.
// Lock order: this mutex, then the bridge's existing state mutex.
std::mutex& hal_protocol_mutex();
int start_hal_relay(Refresh,uint32_t backend=0);void stop_hal_relay();bool hal_relay_active();
int hal_toolbox_request(int mode,int value);
void hal_color_diagnostics(char*,size_t);
}
