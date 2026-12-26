#pragma once
#include <cstddef>
#include <cstdint>
namespace colorv2 {
constexpr uint32_t kMagic=0x32434644,kVersion=2;
constexpr char kStcSocket[]="op13.stc.candidate.v2";
constexpr char kHalSocket[]="op13.color.host.v2";
enum Operation:uint32_t {Hello=1,Begin=2,Replace=3,Policy=4,Release=5,ToolboxReplace=6,ToolboxInspect=7};
constexpr uint32_t kSessionFence=1,kReplaceState=2,kPolicyGuard=4,kCapabilities=7;
constexpr uint32_t kToolbox=0x400;
constexpr uint32_t kToolboxKnown=0x20,kToolboxGame=0x40,kToolboxVideo=0x80;
// Fixed little-endian ABI, shared by Android arm64 and the Java codec.
struct Request {
    uint32_t magic=kMagic,version=kVersion,size=120,operation=Hello;
    uint64_t epoch=0,ticket=0,session=0,revision=0,policy_revision=0;
    int32_t user=-1,base_kind=0,base_value=-1,active=0,policy_known=0,policy_blocked=1;
    int32_t values[9]={-1,255,255,255,0,0,0,0,220};
    uint32_t reserved=0;
};
struct Reply {
    uint32_t magic=kMagic,version=kVersion,size=96;
    int32_t result=0;
    uint64_t epoch=0,ticket=0,session=0,revision=0,policy_revision=0,produced=0,generation=0;
    uint32_t capabilities=kCapabilities,flags=0;
    int32_t error=0;uint32_t changed=0;
    int32_t user=-1;uint32_t reserved=0;
};
static_assert(sizeof(Request)==120 && offsetof(Request,values)==80 && offsetof(Request,reserved)==116);
static_assert(sizeof(Reply)==96 && offsetof(Reply,capabilities)==72);
class Endpoint {
public:
    virtual ~Endpoint()=default;
    virtual int call(uint64_t connection,const Request&,Reply*)=0;
    virtual void connected(uint64_t){}
    virtual void disconnected(uint64_t connection)=0;
    virtual void idle(){}
};
enum class Role {Stc,Hal};
class Server {
public:
    Server();~Server();
    Server(const Server&)=delete;Server& operator=(const Server&)=delete;
    int start(Endpoint*,Role);void stop();
private:
    struct Impl;Impl* impl_;
};
class Client {
public:
    ~Client();
    int connect(Role);int exchange(const Request&,Reply*);void close();bool alive();
    uint64_t epoch()const{return hello_.epoch;}
    uint64_t ticket()const{return hello_.ticket;}
private:
    int fd_=-1;Reply hello_{};
};
int validate_header(const Request&);
int validate_reply(const Reply&);
}
