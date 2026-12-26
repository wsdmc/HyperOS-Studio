#include "profile_identity.h"
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <sys/system_properties.h>
#include <cerrno>
#include <cstring>
extern "C" AIBinder* AServiceManager_checkService(const char*);
namespace {
constexpr char descriptor[]="vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature";
void* create(void*){return nullptr;}
void destroy(void*){}
binder_status_t transact(AIBinder*,transaction_code_t,const AParcel*,AParcel*){return STATUS_UNKNOWN_TRANSACTION;}
struct Transaction {
 AParcel* in=nullptr;AParcel* out=nullptr;AStatus* status=nullptr;
 ~Transaction(){AStatus_delete(status);AParcel_delete(out);AParcel_delete(in);}
 int run(AIBinder* binder,int code){
  int rc=AIBinder_transact(binder,code,&in,&out,0x10000000U);
  if(!rc)rc=AParcel_readStatusHeader(out,&status);
  return rc?rc:(!status||!AStatus_isOk(status))?-EIO:0;
 }
};
struct Panel {char values[2][64]{};int length[2]{};bool allocated=false;};
bool allocate(void* opaque,int32_t count){
 auto* p=static_cast<Panel*>(opaque);
 if(p->allocated||count!=2)return false;
 p->allocated=true;return true;
}
bool element(void* opaque,size_t index,int32_t length,char** buffer){
 *buffer=nullptr;auto* p=static_cast<Panel*>(opaque);
 if(!p->allocated||index>=2||length<=0||length>64||p->length[index])return false;
 p->length[index]=length;*buffer=p->values[index];return true;
}
bool property(const char* key,const char* expected){
 char value[PROP_VALUE_MAX]{};
 return __system_property_get(key,value)>0&&strcmp(value,expected)==0;
}
}
int cwb_verify_live_profile(){
 // This deliberately supports only the board + panel revision proven by
 // stock FusionLightArgs and identical selected profile bytes on this phone.
 // ro.product.device is ROM-dependent; the boot project and SoC are not.
 if(!property("ro.boot.prjname","23821")||!property("ro.board.platform","sun"))return -ENODEV;
 AIBinder* binder=AServiceManager_checkService("vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature/default");
 if(!binder)return -EAGAIN;
 static const AIBinder_Class* cls=AIBinder_Class_define(descriptor,create,destroy,transact);
 int rc=!cls?-ENOMEM:!AIBinder_associateClass(binder,cls)?-EPROTO:0;
 {
  Transaction tx;int32_t version=-1;
  if(!rc)rc=AIBinder_prepareTransaction(binder,&tx.in);
  if(!rc)rc=tx.run(binder,16777215);
  if(!rc)rc=AParcel_readInt32(tx.out,&version);
  if(!rc&&version!=1)rc=-EPROTONOSUPPORT;
 }
 {
  Transaction tx;int32_t result=-1;Panel panel;
  if(!rc)rc=AIBinder_prepareTransaction(binder,&tx.in);
  if(!rc)rc=AParcel_writeInt32(tx.in,9);
  // Original V1 BpDisplayPanelFeature::getDisplayPanelInfo at 0x8c84:
  // tx3(feature), reply AStatus, int32 result, String[] {version,manufacturer}.
  if(!rc)rc=tx.run(binder,3);
  if(!rc)rc=AParcel_readInt32(tx.out,&result);
  if(!rc&&result)rc=-EIO;
  if(!rc)rc=AParcel_readStringArray(tx.out,&panel,allocate,element);
  if(!rc&&(panel.length[0]!=6||panel.length[1]!=4||
      memcmp(panel.values[0],"A0019",6)||memcmp(panel.values[1],"P_3",4)))rc=-ENODEV;
 }
 AIBinder_decStrong(binder);return rc;
}
