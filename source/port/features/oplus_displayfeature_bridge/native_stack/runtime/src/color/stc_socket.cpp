// KSU-friendly control transport: abstract AF_UNIX + exact domain/UID check.
// No servicemanager label, VINTF changes, or system service restarts are needed.
#include "stc_wire.h"
#include <atomic>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <mutex>
#include <poll.h>
#include <pthread.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
namespace stcfix {
namespace {
std::mutex server_mutex;
std::atomic<bool> stopping{false};
pthread_t worker{};bool running=false;int listen_fd=-1;Control* target=nullptr;
socklen_t address(sockaddr_un* addr) {
    *addr={};addr->sun_family=AF_UNIX;
    std::memcpy(addr->sun_path+1,kSocketName,sizeof(kSocketName)-1);
    return static_cast<socklen_t>(offsetof(sockaddr_un,sun_path)+sizeof(kSocketName));
}
int timeouts(int fd) {
    timeval timeout{0,250000};
    if(setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout)) ||
       setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof(timeout)))return -errno;
    return 0;
}
bool peer_allowed(int fd,bool server_side=true) {
    ucred cred{};socklen_t n=sizeof(cred);
    if(getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&cred,&n)||n!=sizeof(cred))return false;
#ifdef __ANDROID__
    if(cred.uid!=1000)return false;
    char context[128]{};n=sizeof(context)-1;
    if(getsockopt(fd,SOL_SOCKET,SO_PEERSEC,context,&n)||n>=sizeof(context))return false;
    context[n]=0;
    return std::strcmp(context,server_side?"u:r:vendor_hal_display_color_default:s0":
                       "u:r:hal_graphics_composer_default:s0")==0;
#else
    (void)server_side;return cred.uid==getuid(); // host transport tests only
#endif
}
int exchange(int fd,const WireRequest& in,WireReply* out) {
    const auto sent=send(fd,&in,sizeof(in),MSG_NOSIGNAL);
    if(sent!=sizeof(in))return sent<0?-errno:-EIO;
    const auto got=recv(fd,out,sizeof(*out),MSG_TRUNC);
    if(got!=sizeof(*out))return got<0?-errno:-EPROTO;
    return 0;
}
void* serve(void*) {
    while(!stopping.load()) {
        pollfd p{listen_fd,POLLIN,0};
        const int ready=poll(&p,1,100);
        if(ready<=0)continue;
        if(!(p.revents&POLLIN))break;
        const int fd=accept4(listen_fd,nullptr,nullptr,SOCK_CLOEXEC);
        if(fd<0)continue;
        if(peer_allowed(fd)&&!timeouts(fd)) {
            WireRequest in{};WireReply out{};
            const auto got=recv(fd,&in,sizeof(in),MSG_TRUNC);
            if(got==sizeof(in)) {
                const int rc=dispatch_wire(target,in,&out);
                if(rc){out={};out.result=rc;}
                send(fd,&out,sizeof(out),MSG_NOSIGNAL);
            }
        }
        close(fd); // one bounded request per connection, no stale client slot
    }
    return nullptr;
}
}
int register_control_service(Control* control) {
    if(!control)return -EINVAL;
    std::lock_guard<std::mutex> lock(server_mutex);
    if(running)return target==control?0:-EBUSY;
    const int fd=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    if(fd<0)return -errno;
    sockaddr_un addr;const auto size=address(&addr);
    if(bind(fd,reinterpret_cast<sockaddr*>(&addr),size)||listen(fd,4)){
        const int rc=-errno;close(fd);return rc;
    }
    target=control;listen_fd=fd;stopping.store(false);
    const int rc=pthread_create(&worker,nullptr,serve,nullptr);
    if(rc){close(fd);listen_fd=-1;target=nullptr;return -rc;}
    running=true;return 0;
}
void stop_control_service() {
    std::lock_guard<std::mutex> lock(server_mutex);
    if(!running)return;
    stopping.store(true);pthread_join(worker,nullptr);close(listen_fd);
    listen_fd=-1;target=nullptr;running=false;
}
ControlClient::~ControlClient(){disconnect();}
void ControlClient::disconnect(){if(socket_>=0)close(socket_);socket_=-1;}
int ControlClient::connect() {
    disconnect();socket_=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    if(socket_<0)return -errno;
    sockaddr_un addr;const auto n=address(&addr);
    if(::connect(socket_,reinterpret_cast<sockaddr*>(&addr),n)){
        const int rc=-errno;disconnect();return rc;
    }
    // The tiny abstract connection must be immediate; no blocking backlog wait.
    if(!peer_allowed(socket_,false)){disconnect();return -EACCES;}
    const int flags=fcntl(socket_,F_GETFL,0);
    if(flags<0||fcntl(socket_,F_SETFL,flags&~O_NONBLOCK)<0){const int rc=-errno;disconnect();return rc;}
    const int rc=timeouts(socket_);if(rc)disconnect();return rc;
}
int ControlClient::read_status(Status* out) {
    if(!out)return -EINVAL;
    *out={};int rc=connect();if(rc)return rc;
    WireRequest in;WireReply reply;
    rc=exchange(socket_,in,&reply);disconnect();return rc?rc:decode_wire(reply,out);
}
int ControlClient::request(bool active,const Values& values,Status* out) {
    if(!out)return -EINVAL;
    int rc=read_status(out);if(rc)return rc;
    WireRequest in;in.operation=2;in.epoch=out->epoch;in.generation=out->requested;
    in.active=active;for(unsigned i=0;i<9;++i)in.values[i]=values.v[i];
    rc=connect();if(rc)return rc;WireReply reply;
    rc=exchange(socket_,in,&reply);disconnect();
    if(rc)return rc;
    rc=decode_wire(reply,out);if(rc)return rc;
    // A successful reply must describe this exact CAS, not an unrelated status.
    if(out->epoch!=in.epoch || out->requested!=in.generation+1 ||
       out->active!=active || !out->initialized)return -EPROTO;
    return 0;
}
}
