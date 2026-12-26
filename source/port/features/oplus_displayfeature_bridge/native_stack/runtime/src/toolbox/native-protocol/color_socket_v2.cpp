#include "color_wire_v2.h"
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <fcntl.h>
#include <mutex>
#include <new>
#include <poll.h>
#include <pthread.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
namespace colorv2 {
namespace {
socklen_t address(Role role,sockaddr_un* address) {
    *address={};address->sun_family=AF_UNIX;
    const char* name=role==Role::Stc?kStcSocket:kHalSocket;
    const size_t length=std::strlen(name);std::memcpy(address->sun_path+1,name,length);
    return static_cast<socklen_t>(offsetof(sockaddr_un,sun_path)+length+1);
}
bool allowed(int fd,Role role,bool server) {
    ucred credentials{};socklen_t size=sizeof(credentials);
    if(getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&credentials,&size)||size!=sizeof(credentials))return false;
#ifdef __ANDROID__
    if(credentials.uid!=1000)return false;
    char context[128]{};size=sizeof(context)-1;
    if(getsockopt(fd,SOL_SOCKET,SO_PEERSEC,context,&size)||size>=sizeof(context))return false;
    context[size]=0;
    const char* expected=server?(role==Role::Stc?"u:r:vendor_hal_display_color_default:s0":"u:r:system_server:s0"):
        (role==Role::Stc?"u:r:hal_graphics_composer_default:s0":"u:r:vendor_hal_display_color_default:s0");
    return std::strcmp(context,expected)==0;
#else
    (void)role;(void)server;return credentials.uid==getuid();
#endif
}
int transfer(int fd,void* data,size_t size,bool writing) {
    size_t done=0;auto* bytes=static_cast<unsigned char*>(data);
    const auto deadline=std::chrono::steady_clock::now()+std::chrono::milliseconds(250);
    while(done<size) {
        const auto remaining=std::chrono::duration_cast<std::chrono::milliseconds>(deadline-std::chrono::steady_clock::now()).count();
        if(remaining<=0)return -ETIMEDOUT;
        pollfd event{fd,static_cast<short>(writing?POLLOUT:POLLIN),0};
        const int ready=poll(&event,1,static_cast<int>(remaining));
        if(ready<0&&errno==EINTR)continue;
        if(ready<0)return -errno;if(!ready)return -ETIMEDOUT;
        ssize_t count=writing?send(fd,bytes+done,size-done,MSG_NOSIGNAL|MSG_DONTWAIT):recv(fd,bytes+done,size-done,MSG_DONTWAIT);
        if(count<0&&errno==EINTR)continue;
        if(count<0&&(errno==EAGAIN||errno==EWOULDBLOCK))continue;
        if(count<=0)return count<0?-errno:-EPIPE;
        done+=static_cast<size_t>(count);
    }
    return 0;
}
}
struct Server::Impl {
    struct Slot {int fd=-1;uint64_t ticket=0;size_t used=0,sent=0;bool pending=false;Request request{};Reply reply{};};
    std::mutex mutex;std::atomic<bool> stopping{false};
    pthread_t thread{};bool running=false;int listen_fd=-1;uint64_t next_ticket=0;
    Endpoint* endpoint=nullptr;Role role=Role::Stc;
    std::array<Slot,8> slots{};
    void drop(Slot& slot) {
        if(slot.fd<0)return;
        close(slot.fd);endpoint->disconnected(slot.ticket);slot={};
    }
    static void* worker(void* value){static_cast<Impl*>(value)->serve();return nullptr;}
    void serve() {
        while(!stopping.load()) {
            std::array<pollfd,9> polls{};polls[0]={listen_fd,POLLIN,0};
            for(size_t i=0;i<slots.size();++i)polls[i+1]={slots[i].fd,static_cast<short>(slots[i].pending?POLLOUT:POLLIN),0};
            int ready=poll(polls.data(),polls.size(),100);if(ready<0&&errno==EINTR)continue;
            endpoint->idle();
            if(ready<=0)continue;
            // Drain EOF before accepting a replacement so old leases are revoked.
            for(size_t i=0;i<slots.size();++i) {
                auto& slot=slots[i];const short events=polls[i+1].revents;
                if(slot.fd<0||!events)continue;
                if(events&(POLLHUP|POLLERR|POLLNVAL)){drop(slot);continue;}
                if(slot.pending) {
                    if(!(events&POLLOUT))continue;
                    const ssize_t count=send(slot.fd,reinterpret_cast<const char*>(&slot.reply)+slot.sent,sizeof(Reply)-slot.sent,MSG_NOSIGNAL);
                    if(count<0&&(errno==EAGAIN||errno==EINTR))continue;
                    if(count<=0){drop(slot);continue;}
                    slot.sent+=static_cast<size_t>(count);
                    if(slot.sent==sizeof(Reply)){slot.pending=false;slot.sent=0;slot.reply={};}
                    continue;
                }
                if(!(events&POLLIN))continue;
                const ssize_t count=recv(slot.fd,reinterpret_cast<char*>(&slot.request)+slot.used,sizeof(Request)-slot.used,0);
                if(count<0&&(errno==EAGAIN||errno==EINTR))continue;
                if(count<=0){drop(slot);continue;}
                slot.used+=static_cast<size_t>(count);
                if(slot.used!=sizeof(Request))continue;
                int rc=endpoint->call(slot.ticket,slot.request,&slot.reply);
                if(rc){drop(slot);continue;}
                slot.pending=true;slot.sent=0;
                slot.used=0;slot.request={};
            }
            if(!(polls[0].revents&POLLIN))continue;
            const int fd=accept4(listen_fd,nullptr,nullptr,SOCK_CLOEXEC|SOCK_NONBLOCK);
            if(fd<0)continue;
            if(!allowed(fd,role,true)||next_ticket==INT64_MAX){close(fd);continue;}
            bool stored=false;
            for(auto& slot:slots)if(slot.fd<0){slot.fd=fd;slot.ticket=++next_ticket;endpoint->connected(slot.ticket);stored=true;break;}
            if(!stored)close(fd);
        }
        for(auto& slot:slots)drop(slot);
    }
};
Server::Server():impl_(new(std::nothrow) Impl){}
Server::~Server(){stop();delete impl_;}
int Server::start(Endpoint* endpoint,Role role) {
    if(!endpoint||!impl_)return -EINVAL;
    std::lock_guard<std::mutex> lock(impl_->mutex);if(impl_->running)return -EALREADY;
    int fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);if(fd<0)return -errno;
    sockaddr_un addr;const socklen_t length=address(role,&addr);
    if(bind(fd,reinterpret_cast<sockaddr*>(&addr),length)||listen(fd,8)){int rc=-errno;close(fd);return rc;}
    impl_->endpoint=endpoint;impl_->role=role;impl_->listen_fd=fd;impl_->stopping.store(false);
    int rc=pthread_create(&impl_->thread,nullptr,Impl::worker,impl_);
    if(rc){close(fd);impl_->listen_fd=-1;return -rc;}
    impl_->running=true;return 0;
}
void Server::stop() {
    if(!impl_)return;std::lock_guard<std::mutex> lock(impl_->mutex);
    if(!impl_->running)return;impl_->stopping.store(true);pthread_join(impl_->thread,nullptr);
    close(impl_->listen_fd);impl_->listen_fd=-1;impl_->running=false;
}
Client::~Client(){close();}
void Client::close(){if(fd_>=0)::close(fd_);fd_=-1;hello_={};}
bool Client::alive() {
    if(fd_<0)return false;char byte;
    const ssize_t count=recv(fd_,&byte,1,MSG_PEEK|MSG_DONTWAIT);
    if(count<0&&(errno==EAGAIN||errno==EWOULDBLOCK||errno==EINTR))return true;
    // Exchanges consume an entire reply. Unsolicited bytes cannot be the next
    // response and are as fatal to framing as EOF.
    close();return false;
}
int Client::connect(Role role) {
    close();fd_=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);if(fd_<0)return -errno;
    sockaddr_un addr;const auto length=address(role,&addr);
    if(::connect(fd_,reinterpret_cast<sockaddr*>(&addr),length)){int rc=-errno;close();return rc;}
    if(!allowed(fd_,role,false)){close();return -EACCES;}
    int flags=fcntl(fd_,F_GETFL);timeval timeout{0,250000};
    if(flags<0||fcntl(fd_,F_SETFL,flags&~O_NONBLOCK)||
       setsockopt(fd_,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout))||
       setsockopt(fd_,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof(timeout))){int rc=-errno;close();return rc;}
    Request request;Reply reply;int rc=exchange(request,&reply);
    if(rc||reply.result||(reply.capabilities&kCapabilities)!=kCapabilities){close();return rc?rc:reply.result?reply.result:-EPROTONOSUPPORT;}
    hello_=reply;return 0;
}
int Client::exchange(const Request& in,Reply* out) {
    if(fd_<0||!out)return -ENOTCONN;Request request=in;
    int rc=transfer(fd_,&request,sizeof(request),true);
    if(!rc)rc=transfer(fd_,out,sizeof(*out),false);
    if(!rc)rc=validate_reply(*out);
    if(!rc&&request.operation!=Hello&&(request.epoch!=out->epoch||request.ticket!=out->ticket))rc=-ESTALE;
    if(rc)close();return rc;
}
}
