#include "cwb_core.h"
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <pthread.h>
#include <errno.h>
#include <new>
extern "C" AIBinder* AServiceManager_checkService(const char*);
extern "C" void AIBinder_markVintfStability(AIBinder*);
namespace cwb {
namespace {
constexpr char kDescriptor[]="vendor.oplus.hardware.cwb.ICwbService";
constexpr char kInstance[]="vendor.oplus.hardware.cwb.ICwbService/default";
pthread_mutex_t class_mutex=PTHREAD_MUTEX_INITIALIZER;
const AIBinder_Class* cls=nullptr;
const AIBinder_Class* callback_class=nullptr;
struct Callback { uint64_t generation;void (*notify)(uint64_t,int); };
void* callback_create(void* p){return p;}
void callback_destroy(void* p){delete static_cast<Callback*>(p);}
binder_status_t callback_transact(AIBinder* binder,transaction_code_t code,const AParcel* in,AParcel* out){
    if(code==1){
        bool available=false;int rc=AParcel_readBool(in,&available);if(rc)return rc;
        auto* c=static_cast<Callback*>(AIBinder_getUserData(binder));
        c->notify(c->generation,available?1:0);
        // Stock BpCwbCallback uses FLAG_ONEWAY. There is no reply header.
        return STATUS_OK;
    }
    if(code==16777215){
        AStatus* status=AStatus_newOk();int rc=AParcel_writeStatusHeader(out,status);AStatus_delete(status);
        return rc?rc:AParcel_writeInt32(out,2);
    }
    return STATUS_UNKNOWN_TRANSACTION;
}
void* on_create(void*) { return nullptr; }
void on_destroy(void*) {}
binder_status_t on_transact(AIBinder*,transaction_code_t,const AParcel*,AParcel*) { return STATUS_UNKNOWN_TRANSACTION; }
struct Transaction {
    AParcel* in=nullptr; AParcel* out=nullptr; AStatus* status=nullptr;
    ~Transaction() { AStatus_delete(status);AParcel_delete(out);AParcel_delete(in); }
    int run(AIBinder* binder,int code) {
        int rc=AIBinder_transact(binder,code,&in,&out,0x10000000U);if(rc)return rc;
        rc=AParcel_readStatusHeader(out,&status);if(rc)return rc;
        if(!status)return -EPROTO;
        if(!AStatus_isOk(status))return -EIO;
        return 0;
    }
    int service_result() {
        // Verified stock V2 BpCwbService: tx6 at c0d0/c0ec and tx7 at
        // c318/c334 read AStatus, then one int32 Error (not a bool).
        int32_t error=-1;const int rc=AParcel_readInt32(out,&error);
        return rc?rc:error?-EIO:0;
    }
};
int associate(AIBinder* b) {
    pthread_mutex_lock(&class_mutex);
    if(!cls)cls=AIBinder_Class_define(kDescriptor,on_create,on_destroy,on_transact);
    const auto* c=cls;
    pthread_mutex_unlock(&class_mutex);
    if(!c)return -ENOMEM;
    if(!AIBinder_associateClass(b,c))return -EPROTO;
    Transaction tx;int rc=AIBinder_prepareTransaction(b,&tx.in);if(rc)return rc;
    rc=tx.run(b,16777215);if(rc)return rc;
    int32_t version=-1;rc=AParcel_readInt32(tx.out,&version);if(rc)return rc;
    return version==2?0:-EPROTONOSUPPORT;
}
}
Client::~Client() { disconnect(); }
void Client::disconnect() {
    if(callback_&&binder_){
        Transaction tx;auto* b=static_cast<AIBinder*>(binder_);
        int rc=AIBinder_prepareTransaction(b,&tx.in);
        if(!rc)rc=AParcel_writeStrongBinder(tx.in,static_cast<AIBinder*>(callback_));
        if(!rc)rc=tx.run(b,7);
        if(!rc)rc=tx.service_result();
        // Best-effort teardown: local references must be released even if
        // the remote is dead, rejects unregister, or returns a short parcel.
        (void)rc;
    }
    if(callback_)AIBinder_decStrong(static_cast<AIBinder*>(callback_));
    callback_=nullptr;
    unwatch_binder_death(death_);death_=nullptr;
    if(binder_)AIBinder_decStrong(static_cast<AIBinder*>(binder_));
    binder_=nullptr;
}
int Client::connect() {
    if(!binder_) {
        AIBinder* b=AServiceManager_checkService(kInstance);if(!b)return -ENODEV;
        int rc=associate(b);if(rc) { AIBinder_decStrong(b);return rc; }
        if(death_notify_){
            rc=watch_binder_death(b,death_generation_,death_notify_,&death_);
            if(rc){AIBinder_decStrong(b);return rc;}
        }
        binder_=b;
    }
    return 0;
}
int Client::observe_availability(uint64_t generation,void (*notify)(uint64_t,int)){
    if(!generation||!notify||callback_)return -EINVAL;
    int rc=connect();if(rc)return rc;
    pthread_mutex_lock(&class_mutex);
    if(!callback_class)callback_class=AIBinder_Class_define("vendor.oplus.hardware.cwb.ICwbCallback",callback_create,callback_destroy,callback_transact);
    const auto* c=callback_class;pthread_mutex_unlock(&class_mutex);if(!c)return -ENOMEM;
    auto* cookie=new(std::nothrow)Callback{generation,notify};if(!cookie)return -ENOMEM;
    auto* callback=AIBinder_new(c,cookie);if(!callback){delete cookie;return -ENOMEM;}
    AIBinder_markVintfStability(callback);callback_=callback;
    auto* b=static_cast<AIBinder*>(binder_);Transaction tx;
    rc=AIBinder_prepareTransaction(b,&tx.in);
    if(!rc)rc=AParcel_writeStrongBinder(tx.in,callback);
    if(!rc)rc=tx.run(b,6);
    return rc?rc:tx.service_result();
}
int Client::capture(Sample* out) {
    if(!out)return -EINVAL;
    int connected=connect();if(connected)return connected;
    auto* b=static_cast<AIBinder*>(binder_);
    Transaction tx;int rc=AIBinder_prepareTransaction(b,&tx.in);
    Rect r=profile_rect();
    // BpCwbService::getCwbValue: featureId, non-null Rect, sized Rect,
    // output-array requested size. ID 1 is main display RGB with time/loading.
    const int32_t request[]={1,1,20,r.left,r.top,r.right,r.bottom,0};
    for(int32_t value:request) {if(rc)break;rc=AParcel_writeInt32(tx.in,value);}
    if(!rc)rc=tx.run(b,11);
    if(rc) {if(rc==-EPIPE)disconnect();return rc;}
    int32_t service_error=-1,count=-1;
    rc=AParcel_readInt32(tx.out,&service_error);if(rc)return rc;
    rc=AParcel_readInt32(tx.out,&count);if(rc)return rc;
    if(service_error)return service_error==3?-ENODATA:-EIO;
    if(count!=9)return -EPROTO;
    int32_t words[9]{};
    for(auto& word:words) { rc=AParcel_readInt32(tx.out,&word);if(rc)return rc; }
    return decode_sample(service_error,words,9,out);
}
}
