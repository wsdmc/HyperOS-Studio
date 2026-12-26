// Source reconstruction of the supplied native Fusion/ROI adapter.
// The ColorOS algorithm and calibration libraries remain unmodified inputs.
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <android/log.h>
#include <jni.h>
#include <dlfcn.h>
#include <pthread.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/system_properties.h>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <algorithm>
#include <atomic>
#include <limits>
#include <memory>
#include <vector>
#include <current_sensor_contract.inc>
#include "hook_engine.h"
#include "near_code.h"
#include "fusion_control.h"
#include "fusion_registration.h"
#include "screen_lifecycle.h"
#include "client_lifecycle.h"
#include "sensor_selection.h"

namespace {
constexpr int kFusionHandle=1001, kHandleOffset=20;
constexpr int64_t kRoiWaitNs=450000000LL;
constexpr char kTag[]="OP13FusionBootstrap";
#define LOG(level,...) __android_log_print(level,kTag,__VA_ARGS__)
struct Lock { pthread_mutex_t* p; explicit Lock(pthread_mutex_t& x):p(&x){pthread_mutex_lock(p);} ~Lock(){pthread_mutex_unlock(p);} };
struct Rect { int32_t left,top,right,bottom; };
static_assert(sizeof(Rect)==16);
using OnFirst=void(*)(void*);
using Activate=int(*)(void*,void*,int,int);
using Batch=int(*)(void*,void*,int,int,int64_t,int64_t);
using ClientEvent=void(*)(void*,void*);
using ClientDisabled=bool(*)(const void*,void*);
using CwbActivate=int(*)(void*,Rect,bool);
using CwbGet=int(*)(void*,Rect,int64_t,std::vector<int>*,int*);
OnFirst originalFirst;
Activate originalActivate;
Batch originalBatch;
ClientEvent originalUpdateClient,originalDestroyClient;
ClientDisabled isClientDisabled;
CwbActivate originalCwbActivate;
CwbGet originalCwbGet;
void* serviceExtension;
void* deviceExtension;
void* extensionLibrary;
using DeviceGet=void*(*)();
DeviceGet getSensorDevice;
using SensorList=size_t(*)(void*,const unsigned char**);
SensorList getSensorList;
using FactoryCreate=void*(*)();
using FactoryMethod=void*(*)(void*);
using Found=void(*)(void*,const void*,size_t);
using Register=void(*)(void*,const void*,size_t,void*);
using SensorInterfaceGet=std::shared_ptr<void>(*)(void*,int);
using FusionActivate=int(*)(void*,int,bool);
using FusionBatch=int(*)(void*,int,int64_t,int64_t);
Found onSensorFound;
Register registerSensors;
FusionActivate activateFusion;
FusionBatch batchFusion;
pthread_mutex_t extensionLock=PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t fusionApplyLock=PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t lifecycleLock=PTHREAD_MUTEX_INITIALIZER;
pthread_cond_t lifecycleReady=PTHREAD_COND_INITIALIZER;
op13fusion::ClientLifecycle clientLifecycle;
op13fusion::Registration fusionRegistration;
op13fusion::ScreenLifecycle screenLifecycle;
op13fusion::Controls fusionControls;
std::atomic<bool> sensorHooksReady{false},cwbHooksReady{false};
std::atomic<int> sensorInstallReason{-1},nearMapError{0};
std::atomic<uintptr_t> sensorNearMap{0};
std::atomic<size_t> sensorNearMapSize{0};
std::atomic<unsigned> nearMapAttempts{0};
void* mapNearCode(void* anchor,uintptr_t fileOffset,bool sensor){
 Dl_info info{};op13hook::NearMap state{};
 if(!dladdr(anchor,&info)||!info.dli_fname){state.error=ENOENT;}
 else {
  const int fd=open(info.dli_fname,O_RDONLY|O_CLOEXEC);
  if(fd<0)state.error=errno;
  else {const long page=sysconf(_SC_PAGESIZE);state=op13hook::mapNearFile(anchor,fd,page>0?size_t(page):0,fileOffset,0x10);close(fd);}
 }
 if(sensor){sensorNearMap.store(reinterpret_cast<uintptr_t>(state.address));sensorNearMapSize.store(state.size);nearMapError.store(state.error);nearMapAttempts.store(state.attempts);}
 LOG(state.address?ANDROID_LOG_INFO:ANDROID_LOG_ERROR,"near file-backed code=%p anchor=%p size=%zu offset=%zu attempts=%u errno=%d",state.address,anchor,state.size,size_t(fileOffset),state.attempts,state.error);
 return state.address;
}

extern "C" {
void firstTrampoline(); void activateTrampoline(); void batchTrampoline();
void cwbActivateTrampoline(); void cwbGetTrampoline();
void updateClientTrampoline();void destroyClientTrampoline();
void threadRunSeam();
using ThreadRun=int(*)(void*,const char*,int,size_t);
int fusionBeforeThreadRun(void*,const char*,int,size_t,ThreadRun,void*);
}
// Static executable areas avoid anonymous executable allocation.
asm(".pushsection .text.op13tramp,\"ax\",%progbits\n"
    ".balign 64\n.global firstTrampoline\nfirstTrampoline: hint #34\n.rept 32\nnop\n.endr\n"
    ".balign 64\n.global activateTrampoline\nactivateTrampoline: hint #34\n.rept 32\nnop\n.endr\n"
    ".balign 64\n.global batchTrampoline\nbatchTrampoline: hint #34\n.rept 32\nnop\n.endr\n"
    ".balign 64\n.global cwbActivateTrampoline\ncwbActivateTrampoline: hint #34\n.rept 32\nnop\n.endr\n"
    ".balign 64\n.global cwbGetTrampoline\ncwbGetTrampoline: hint #34\n.rept 32\nnop\n.endr\n"
    ".balign 64\n.global updateClientTrampoline\nupdateClientTrampoline: hint #34\n.rept 32\nnop\n.endr\n"
    ".balign 64\n.global destroyClientTrampoline\ndestroyClientTrampoline: hint #34\n.rept 32\nnop\n.endr\n"
    ".balign 64\n.global threadRunSeam\nthreadRunSeam: hint #34\nmov x4,x8\nmov x5,x19\nb fusionBeforeThreadRun\n"
    ".popsection\n");
bool writeCode(void* address,const void* bytes,size_t n){
 int fd=open("/proc/self/mem",O_RDWR|O_CLOEXEC);
 if(fd<0){LOG(ANDROID_LOG_ERROR,"open /proc/self/mem failed: %d",errno);return false;}
 ssize_t wrote=pwrite(fd,bytes,n,reinterpret_cast<uintptr_t>(address));
 int err=errno;close(fd);
 if(wrote!=static_cast<ssize_t>(n)){LOG(ANDROID_LOG_ERROR,"write executable memory failed: wrote=%zd errno=%d",wrote,err);return false;}
 __builtin___clear_cache(static_cast<char*>(address),static_cast<char*>(address)+n);return true;
}
using op13hook::Hook;
using op13hook::checkHook;
bool installHooks(Hook* hooks,size_t count,std::atomic<bool>& ready,op13hook::Seam* seams=nullptr,size_t seamCount=0){
 // All near trampolines and far landing checks precede entry writes.
 const auto result=op13hook::install(hooks,count,seams,seamCount,ready,writeCode);
 if(&ready==&sensorHooksReady)sensorInstallReason.store(int(result),std::memory_order_release);
 if(result!=op13hook::Result::complete)
  LOG(ANDROID_LOG_ERROR,"hook installation rejected/rolled back: reason=%d; routing disabled",int(result));
 return result==op13hook::Result::complete;
}
pthread_mutex_t cwbInstallLock=PTHREAD_MUTEX_INITIALIZER;
bool cwbAttempted,cwbInstalled;
int hookedCwbActivate(void*,Rect,bool);
int hookedCwbGet(void*,Rect,int64_t,std::vector<int>*,int*);
bool installCwb(){
 Lock lock(cwbInstallLock);if(cwbAttempted)return cwbInstalled;cwbAttempted=true;
 void* lib=dlopen(kCurrentCwbPath,RTLD_NOW);
 if(!lib){LOG(ANDROID_LOG_ERROR,"dlopen CWB client failed: %s",dlerror());return false;}
 void* a=dlsym(lib,"_ZN9CwbClient18activateScreenShotEN7android4RectEb");
 void* g=dlsym(lib,"_ZN9CwbClient12getScreenRGBEN7android4RectElPNSt3__16vectorIiNS2_9allocatorIiEEEERi");
 if(!checkHook(a,kCwbActivatePrologue,false)||!checkHook(g,kCwbGetPrologue,false)){
  LOG(ANDROID_LOG_ERROR,"ColorOS Rect CWB entry points failed current-source preflight");return false;
 }
 void* nearCode=mapNearCode(a,kCurrentCwbMapFileOffset,false);if(!nearCode)return false;
 Hook hooks[]={{a,reinterpret_cast<void*>(hookedCwbActivate),nearCode,false,reinterpret_cast<void**>(&originalCwbActivate),kCwbActivatePrologue},
               {g,reinterpret_cast<void*>(hookedCwbGet),static_cast<char*>(nearCode)+128,false,reinterpret_cast<void**>(&originalCwbGet),kCwbGetPrologue}};
 cwbInstalled=installHooks(hooks,2,cwbHooksReady);
 LOG(ANDROID_LOG_INFO,"HyperOS native ROI -> ColorOS CWB hooks installed=%d",cwbInstalled);return cwbInstalled;
}
bool loadExtension(){
 Lock lock(extensionLock);
 if(serviceExtension&&deviceExtension)return true;
 extensionLibrary=dlopen(kCurrentExtensionPath,RTLD_NOW);
 if(!extensionLibrary){LOG(ANDROID_LOG_ERROR,"dlopen official extension failed: %s",dlerror());return false;}
 auto factoryCreate=reinterpret_cast<FactoryCreate>(dlsym(extensionLibrary,kEntryFactoryCreate));
 auto createService=reinterpret_cast<FactoryMethod>(dlsym(extensionLibrary,kEntryCreateService));
 auto createDevice=reinterpret_cast<FactoryMethod>(dlsym(extensionLibrary,kEntryCreateDevice));
 onSensorFound=reinterpret_cast<Found>(dlsym(extensionLibrary,kEntryOnSensorFound));
 registerSensors=reinterpret_cast<Register>(dlsym(extensionLibrary,kEntryRegisterSensors));
 activateFusion=reinterpret_cast<FusionActivate>(dlsym(extensionLibrary,kEntryActivateFusion));
 batchFusion=reinterpret_cast<FusionBatch>(dlsym(extensionLibrary,kEntryBatchFusion));
 if(!factoryCreate||!createService||!createDevice||!onSensorFound||!registerSensors||!activateFusion||!batchFusion){LOG(ANDROID_LOG_ERROR,"official extension entry points incomplete");return false;}
 void* factory=factoryCreate();if(!factory)return false;
 serviceExtension=createService(factory);deviceExtension=createDevice(factory);
 if(!serviceExtension||!deviceExtension)return false;
 if(kUseNativeSampling){if(!installCwb())LOG(ANDROID_LOG_WARN,"native ROI CWB hooks unavailable; hardware fallback retained");}
 else LOG(ANDROID_LOG_INFO,"hardware CWB backend selected; official capture path retained");
 return true;
}
int applyScreenState(int panel,int state){
 using PanelPower=void(*)(int,int);
 auto panelPower=reinterpret_cast<PanelPower>(dlsym(extensionLibrary,kEntryPanelPower));
 if(!panelPower)return -ENOSYS;
 panelPower(panel,state);return 0;
}

void hookedFirst(void* service){
 if(!sensorHooksReady.load(std::memory_order_acquire)){originalFirst(service);return;}
 // The generated locator uses current onFirstRef call graph + Singleton GOTs.
 void* device=getSensorDevice?getSensorDevice():nullptr;
 const unsigned char* list=nullptr;
 const size_t listCount=device&&getSensorList?getSensorList(device,&list):0;
 bool valid=list&&listCount>0&&listCount<=4096;
 // The audited native list API returns mutable SensorDevice vector storage
 // through a const view. Only the alias handle is changed and restored.
 unsigned char* begin=const_cast<unsigned char*>(list);
 const auto selection=valid?op13fusion::selectSensors(begin,listCount):op13fusion::SensorSelection{};
 valid=valid&&selection.valid;
 unsigned char* alias=selection.alias;int oldHandle=selection.aliasHandle;
 if(valid&&loadExtension()&&alias)memcpy(alias+kHandleOffset,&selection.rawHandle,4);
 if(valid){fusionRegistration.sensors=begin;fusionRegistration.count=listCount;fusionRegistration.alias=alias;fusionRegistration.oldHandle=oldHandle;}
 originalFirst(service);
 // The one-shot registration is performed by the real Thread::run seam,
 // before threadLoop takes its once-only virtual-sensor count snapshot.
 fusionRegistration.restoreAlias();
 if(valid&&!fusionRegistration.invoked)LOG(ANDROID_LOG_ERROR,"SensorService run seam did not invoke Fusion registration");
}
extern "C" int fusionBeforeThreadRun(void* thread,const char* name,int priority,size_t stack,ThreadRun run,void* service){
 if(!run)return -EINVAL;
 if(!sensorHooksReady.load(std::memory_order_acquire))return run(thread,name,priority,stack);
 return fusionRegistration.beforeRun([&](unsigned char* sensors,size_t count){
  if(!loadExtension()){LOG(ANDROID_LOG_ERROR,"official Fusion unavailable before SensorService thread run");return false;}
  auto getInterface=reinterpret_cast<SensorInterfaceGet>(dlsym(RTLD_DEFAULT,"_ZNK7android13SensorService28getSensorInterfaceFromHandleEi"));
  if(!getInterface){LOG(ANDROID_LOG_ERROR,"current SensorService registration verification API missing");return false;}
  if(getInterface(service,kFusionHandle)){LOG(ANDROID_LOG_ERROR,"current handle1001 already occupied; official registration rejected before mutation");return false;}
  for(size_t i=0;i<count;++i)onSensorFound(serviceExtension,sensors,i);
  registerSensors(serviceExtension,sensors,count,service);
  auto sensor=getInterface(service,kFusionHandle);
  if(!sensor){LOG(ANDROID_LOG_ERROR,"official Fusion registration did not provide handle1001");return false;}
  using SensorRef=const void*(*)(void*);
  using SensorInt=int(*)(const void*);
  using SensorName=const void*(*)(const void*);
  void** vtable;memcpy(&vtable,sensor.get(),sizeof(vtable));
  auto getSensor=reinterpret_cast<SensorRef>(vtable[7]);
  auto handle=reinterpret_cast<SensorInt>(dlsym(RTLD_DEFAULT,"_ZNK7android6Sensor9getHandleEv"));
  auto type=reinterpret_cast<SensorInt>(dlsym(RTLD_DEFAULT,"_ZNK7android6Sensor7getTypeEv"));
  auto nameGetter=reinterpret_cast<SensorName>(dlsym(RTLD_DEFAULT,"_ZNK7android6Sensor7getNameEv"));
  if(!getSensor||!handle||!type||!nameGetter){LOG(ANDROID_LOG_ERROR,"current Sensor registration identity API missing");return false;}
  const void* data=getSensor(sensor.get());
  const void* string8=data?nameGetter(data):nullptr;
  const char* identity=nullptr;if(string8)memcpy(&identity,string8,sizeof(identity));
  constexpr char expectedName[]="OPLUS Fusion Light Sensor Next Gen";
  if(!data||handle(data)!=kFusionHandle||type(data)!=5||!identity||strncmp(identity,expectedName,sizeof(expectedName))){
   LOG(ANDROID_LOG_ERROR,"handle1001 does not match official Fusion Next Gen identity");return false;
  }
  LOG(ANDROID_LOG_INFO,"official Fusion registered BEFORE SensorService thread run; raw count=%zu",count);
  {Lock lock(fusionApplyLock);int result=screenLifecycle.onRegistered(applyScreenState);
   if(result)LOG(ANDROID_LOG_ERROR,"retained genuine initial screen state could not apply: %d",result);}
  return true;
 },[&](){if(!fusionRegistration.invoked){Lock lock(fusionApplyLock);screenLifecycle.onRegistrationFailed();}return run(thread,name,priority,stack);});
}
int hookedActivate(void* device,void* client,int handle,int on){
 if(!sensorHooksReady.load(std::memory_order_acquire)||!fusionRegistration.invoked||handle!=kFusionHandle||!loadExtension()){
  void* base;memcpy(&base,static_cast<char*>(device)+16,8);return base?originalActivate(device,client,handle,on):-ENODEV;
 }
 // Query native policy before taking Fusion lock. Official raw activation
 // reenters the SensorDevice lock and must never invert that lock ordering.
 const bool disabled=isClientDisabled?isClientDisabled(device,client):true;
 Lock apply(fusionApplyLock);
 bool reused=false;{Lock lifecycle(lifecycleLock);if(on&&!clientLifecycle.touch(client,&reused))return -ENOSPC;}
 if(reused)fusionControls.forget(client);
 if(on)fusionControls.setSuspended(client,disabled);
 const int rc=fusionControls.activate(client,on,
  [](int64_t p,int64_t t){return batchFusion(deviceExtension,kFusionHandle,p,t);},
  [](bool enabled){return activateFusion(deviceExtension,kFusionHandle,enabled);});
 if(!on&&!rc){Lock lifecycle(lifecycleLock);clientLifecycle.retire(client);}
 LOG(ANDROID_LOG_INFO,"Fusion aggregate transition: enabled=%d clients=%zu result=%d",fusionControls.enabled(),fusionControls.count(),rc);return rc;
}
int hookedBatch(void* device,void* client,int handle,int flags,int64_t period,int64_t timeout){
 if(!sensorHooksReady.load(std::memory_order_acquire)||!fusionRegistration.invoked||handle!=kFusionHandle||!loadExtension()){
  void* base;memcpy(&base,static_cast<char*>(device)+16,8);return base?originalBatch(device,client,handle,flags,period,timeout):-ENODEV;
 }
 Lock apply(fusionApplyLock);
 bool reused=false;{Lock lifecycle(lifecycleLock);if(!clientLifecycle.touch(client,&reused))return -ENOSPC;}
 if(reused)fusionControls.forget(client);
 return fusionControls.batch(client,period,timeout,[](int64_t p,int64_t t){return batchFusion(deviceExtension,kFusionHandle,p,t);});
}
void queueClientEvent(void* device,void* client,bool destroy){
 Lock lock(lifecycleLock);
 // Only the worker dereferences stable process-lifetime SensorDevice. Client
 // pointer is an opaque identity key, never an object that can be dereferenced.
 if(clientLifecycle.queue(device,client,destroy))pthread_cond_signal(&lifecycleReady);
}
void hookedUpdateClient(void* device,void* client){
 // The copied prologue omits its PC-relative CBZ, as with activate/batch.
 // Its finite current contract proves x0+0xe8 is the Info vector count.
 size_t sensorCount=0;memcpy(&sensorCount,static_cast<char*>(device)+0xe8,sizeof(sensorCount));
 if(sensorCount)originalUpdateClient(device,client);
 if(sensorHooksReady.load(std::memory_order_acquire))queueClientEvent(device,client,false);
}
void hookedDestroyClient(void* device,void* client){
 // Complete original native map deletion first. The event retains identity
 // only; no connection object is accessed after destroy.
 originalDestroyClient(device,client);
 if(sensorHooksReady.load(std::memory_order_acquire))queueClientEvent(device,client,true);
}
void* clientLifecycleWorker(void*){
 for(;;){
  op13fusion::ClientLifecycle::Event event{};
  {Lock lock(lifecycleLock);while(!clientLifecycle.take(event))pthread_cond_wait(&lifecycleReady,&lifecycleLock);}
  const bool disabled=event.destroy?false:isClientDisabled(event.device,event.client);
  if(!sensorHooksReady.load(std::memory_order_acquire)||!loadExtension())continue;
  Lock apply(fusionApplyLock);
  {Lock lock(lifecycleLock);if(!clientLifecycle.valid(event))continue;}
  auto batch=[](int64_t p,int64_t t){return batchFusion(deviceExtension,kFusionHandle,p,t);};
  auto activate=[](bool enabled){return activateFusion(deviceExtension,kFusionHandle,enabled);};
  int result=event.destroy?fusionControls.destroy(event.client,batch,activate):fusionControls.suspend(event.client,disabled,batch,activate);
  bool retried=false;
  {Lock lock(lifecycleLock);if(result)retried=clientLifecycle.retry(event);if(event.destroy&&!retried)clientLifecycle.retire(event);if(retried)pthread_cond_signal(&lifecycleReady);}
  if(result)LOG(ANDROID_LOG_ERROR,"Fusion native client lifecycle failed: destroy=%d disabled=%d result=%d",event.destroy,disabled,result);
 }
 return nullptr;
}
pthread_mutex_t pixelLock=PTHREAD_MUTEX_INITIALIZER, binderLock=PTHREAD_MUTEX_INITIALIZER;
pthread_cond_t pixelReady=PTHREAD_COND_INITIALIZER;
bool haveSample,nativeSelected,pixelRegistered;
uint64_t generation;
int sampleR,sampleG,sampleB,sampleCount;
AIBinder *nbiBinder,*pixelBinder;
AIBinder_Class *nbiClass,*pixelClass;
void* binderCreate(void* p){return p;}
void binderDestroy(void*){}
struct PixelContext { uint64_t generation; };
void pixelDestroy(void* p){delete static_cast<PixelContext*>(p);}
binder_status_t unusedTransaction(AIBinder*,transaction_code_t,const AParcel*,AParcel*){return STATUS_UNKNOWN_TRANSACTION;}
struct PixelArray { int32_t* data;int32_t count; };
bool allocatePixels(void* p,int32_t n,int32_t** out){
 if(n<0||n>1048576)return false;auto* a=static_cast<PixelArray*>(p);a->count=n;a->data=n?static_cast<int32_t*>(malloc(size_t(n)*4)):nullptr;
 if(n&&!a->data)return false;*out=a->data;return true;
}
binder_status_t pixelTransaction(AIBinder* binder,transaction_code_t code,const AParcel* in,AParcel*){
 if(code!=2)return STATUS_OK;
 auto* context=static_cast<PixelContext*>(AIBinder_getUserData(binder));if(!context)return STATUS_BAD_VALUE;
 PixelArray array{};int rc=AParcel_readInt32Array(in,&array,allocatePixels);
 if(rc||!array.data||array.count<=0){free(array.data);return rc?rc:STATUS_BAD_VALUE;}
 uint64_t r=0,g=0,b=0;for(int i=0;i<array.count;++i){uint32_t v=array.data[i];r+=v&255;g+=(v>>8)&255;b+=(v>>16)&255;}
 int round=array.count/2;int rr=(r+round)/array.count,gg=(g+round)/array.count,bb=(b+round)/array.count;free(array.data);
 {Lock lock(pixelLock);if(context->generation!=generation)return STATUS_OK;sampleR=rr;sampleG=gg;sampleB=bb;sampleCount=array.count;haveSample=true;pthread_cond_broadcast(&pixelReady);}
 return STATUS_OK;
}
int finishTransaction(int rc,AParcel* in,AParcel* out){
 if(!rc){AStatus* status=nullptr;rc=out?AParcel_readStatusHeader(out,&status):STATUS_BAD_VALUE;
  if(!rc){if(!status)rc=STATUS_BAD_VALUE;else if(!AStatus_isOk(status))rc=AStatus_getStatus(status);}
  if(status)AStatus_delete(status);
 }
 if(in)AParcel_delete(in);if(out)AParcel_delete(out);return rc;
}
int unregisterPixels(){
 if(!pixelBinder)return 0;
 if(!pixelRegistered||!nbiBinder){AIBinder_decStrong(pixelBinder);pixelBinder=nullptr;pixelRegistered=false;return 0;}
 AParcel *in=nullptr,*out=nullptr;int rc=AIBinder_prepareTransaction(nbiBinder,&in);
 if(!rc)rc=AParcel_writeStrongBinder(in,pixelBinder);
 if(!rc)rc=AIBinder_transact(nbiBinder,3,&in,&out,0);
 rc=finishTransaction(rc,in,out);pixelRegistered=false;AIBinder_decStrong(pixelBinder);pixelBinder=nullptr;
 if(rc==STATUS_DEAD_OBJECT){AIBinder_decStrong(nbiBinder);nbiBinder=nullptr;}
 return rc;
}
bool bindPixels(){
 if(nbiBinder&&!AIBinder_isAlive(nbiBinder)){AIBinder_decStrong(nbiBinder);nbiBinder=nullptr;}
 if(nbiBinder)return true;
 if(!nbiClass)nbiClass=AIBinder_Class_define("com.miui.nbi.IMiuiNBI",binderCreate,binderDestroy,unusedTransaction);
 if(!pixelClass)pixelClass=AIBinder_Class_define("android.gui.IRegionSamplingListener",binderCreate,pixelDestroy,pixelTransaction);
 if(!nbiClass||!pixelClass)return false;
 void* lib=dlopen("libbinder_ndk.so",RTLD_NOW);if(!lib)return false;
 using GetService=AIBinder*(*)(const char*);
 auto getService=reinterpret_cast<GetService>(dlsym(lib,"AServiceManager_getService"));if(!getService)return false;
 nbiBinder=getService("miui_navigation_bar_immersive");
 if(!nbiBinder||!AIBinder_associateClass(nbiBinder,nbiClass)){if(nbiBinder)AIBinder_decStrong(nbiBinder);nbiBinder=nullptr;return false;}
 return true;
}
int registerPixels(Rect input){
 Lock lock(binderLock);unregisterPixels();if(!bindPixels())return -ENODEV;
 char res[92]{};int width=1440,height=3168;
 if(__system_property_get("persist.sys.miui_resolution",res)>0){int w,h;if(sscanf(res,"%d,%d",&w,&h)==2&&w>0&&h>0){width=w;height=h;}}
 if(input.left<0||input.top<0||input.right<=input.left||input.bottom<=input.top)input={1010,148,1048,190};
 Rect scaled{int((int64_t(input.left)*width+720)/1440),int((int64_t(input.top)*height+1584)/3168),int((int64_t(input.right)*width+720)/1440),int((int64_t(input.bottom)*height+1584)/3168)};
 int64_t count=int64_t(scaled.right-scaled.left)*(scaled.bottom-scaled.top);
 if(count<=0||count>4096)return -EINVAL;
 uint64_t currentGeneration;{Lock pixels(pixelLock);currentGeneration=generation;}
 auto* context=new PixelContext{currentGeneration};pixelBinder=AIBinder_new(pixelClass,context);
 if(!pixelBinder){delete context;return -ENOMEM;}
 std::vector<int32_t> rectangles;rectangles.reserve(size_t(count)*4);
 for(int y=scaled.top;y<scaled.bottom;++y)for(int x=scaled.left;x<scaled.right;++x){rectangles.push_back(x);rectangles.push_back(y);rectangles.push_back(x+1);rectangles.push_back(y+1);}
 AParcel *in=nullptr,*out=nullptr;int rc=AIBinder_prepareTransaction(nbiBinder,&in);
 if(!rc)rc=AParcel_writeStrongBinder(in,pixelBinder);
 if(!rc)rc=AParcel_writeInt32(in,0);
 if(!rc)rc=AParcel_writeInt32Array(in,rectangles.data(),rectangles.size());
 if(!rc)rc=AParcel_writeInt32(in,1);
 int32_t start=0,end=0;
 if(!rc){start=AParcel_getDataPosition(in);rc=AParcel_writeInt32(in,0);}
 if(!rc)rc=AParcel_writeString(in,"Fusion",6);
 if(!rc)rc=AParcel_writeInt32(in,300);
 if(!rc)rc=AParcel_writeFloat(in,1.0f);
 if(!rc)rc=AParcel_writeString(in,"OP13ColorOSFusionBridge",23);
 if(!rc){end=AParcel_getDataPosition(in);rc=AParcel_setDataPosition(in,start);}
 if(!rc)rc=AParcel_writeInt32(in,end-start);
 if(!rc)rc=AParcel_setDataPosition(in,end);
 if(!rc)rc=AIBinder_transact(nbiBinder,2,&in,&out,0);
 rc=finishTransaction(rc,in,out);pixelRegistered=!rc;
 if(rc){AIBinder_decStrong(pixelBinder);pixelBinder=nullptr;if(rc==STATUS_DEAD_OBJECT){AIBinder_decStrong(nbiBinder);nbiBinder=nullptr;}}
 return rc;
}
int hookedCwbActivate(void* self,Rect rect,bool on){
 if(!cwbHooksReady.load(std::memory_order_acquire))return originalCwbActivate(self,rect,on);
 {Lock lock(pixelLock);++generation;haveSample=false;pthread_cond_broadcast(&pixelReady);}
 if(!on){bool handled;{Lock lock(binderLock);handled=nativeSelected;if(handled){unregisterPixels();nativeSelected=false;}}return handled?0:originalCwbActivate(self,rect,false);}
 int rc=registerPixels(rect);
 {Lock lock(binderLock);nativeSelected=!rc;}
 if(!rc)return 0;
 LOG(ANDROID_LOG_WARN,"native ROI activation failed; using official CWB fallback");return originalCwbActivate(self,rect,true);
}
int hookedCwbGet(void* self,Rect rect,int64_t when,std::vector<int>* rgb,int* result){
 if(!cwbHooksReady.load(std::memory_order_acquire))return originalCwbGet(self,rect,when,rgb,result);
 uint64_t requestGeneration=0;bool selected;
 {Lock binder(binderLock);selected=nativeSelected;if(selected){Lock pixel(pixelLock);requestGeneration=generation;}}
 if(!selected)return originalCwbGet(self,rect,when,rgb,result);
 timespec deadline{};clock_gettime(CLOCK_REALTIME,&deadline);deadline.tv_nsec+=kRoiWaitNs;if(deadline.tv_nsec>=1000000000LL){deadline.tv_sec+=deadline.tv_nsec/1000000000LL;deadline.tv_nsec%=1000000000LL;}
 int r=0,g=0,b=0,count=0;bool ok=false;
 {Lock lock(pixelLock);
  while(!haveSample&&generation==requestGeneration){int rc=pthread_cond_timedwait(&pixelReady,&pixelLock,&deadline);if(rc)break;}
  ok=haveSample&&generation==requestGeneration;if(ok){r=sampleR;g=sampleG;b=sampleB;count=sampleCount;haveSample=false;}
 }
 if(rgb&&ok)*rgb={r,g,b};else ok=false;
 if(result)*result=ok?0:-EAGAIN;
 {Lock binder(binderLock);bool same;{Lock pixel(pixelLock);same=generation==requestGeneration;if(same){++generation;haveSample=false;pthread_cond_broadcast(&pixelReady);}}if(same)unregisterPixels();}
 LOG(ok?ANDROID_LOG_INFO:ANDROID_LOG_WARN,"native CWB bridge result: pixels=%d R/G/B=%d/%d/%d",count,r,g,b);
 return ok?0:-EAGAIN;
}

__attribute__((constructor)) void initialize(){
 void* first=dlsym(RTLD_DEFAULT,"_ZN7android13SensorService10onFirstRefEv");
 void* act=dlsym(RTLD_DEFAULT,"_ZN7android12SensorDevice8activateEPvii");
 void* batch=dlsym(RTLD_DEFAULT,"_ZN7android12SensorDevice5batchEPviill");
 void* update=dlsym(RTLD_DEFAULT,"_ZN7android12SensorDevice37updateSensorActivationsForIdentLockedEPv");
 void* destroy=dlsym(RTLD_DEFAULT,"_ZN7android12SensorDevice25notifyConnectionDestroyedEPv");
 isClientDisabled=reinterpret_cast<ClientDisabled>(dlsym(RTLD_DEFAULT,"_ZNK7android12SensorDevice16isClientDisabledEPv"));
 if(!checkHook(first,kFirstPrologue,false)||!checkHook(act,kActivatePrologue,true)||!checkHook(batch,kBatchPrologue,true)||
    !checkHook(update,kUpdateClientPrologue,true,kUpdateClientPrologue[1])||!checkHook(destroy,kDestroyClientPrologue,false)||!isClientDisabled){
  sensorInstallReason.store(-2);LOG(ANDROID_LOG_ERROR,"current sensor hook contract rejected");return;
 }
 Dl_info info{};if(!dladdr(first,&info)||!info.dli_fbase){sensorInstallReason.store(-3);return;}
 void* runWindow=static_cast<char*>(info.dli_fbase)+kRunWindowVA;
 if(memcmp(runWindow,kRunWindowWords,sizeof(kRunWindowWords))){sensorInstallReason.store(-4);LOG(ANDROID_LOG_ERROR,"current SensorService Thread run seam window rejected");return;}
 // This per-build address is generated from the current file, not an old ROM.
 getSensorDevice=reinterpret_cast<DeviceGet>(static_cast<char*>(info.dli_fbase)+kCurrentGetInstance);
 getSensorList=reinterpret_cast<SensorList>(dlsym(RTLD_DEFAULT,"_ZN7android12SensorDevice13getSensorListEPPK8sensor_t"));
 if(!getSensorList){sensorInstallReason.store(-5);LOG(ANDROID_LOG_ERROR,"current SensorDevice list API missing");return;}
 void* nearCode=mapNearCode(first,kCurrentSensorMapFileOffset,true);
 if(!nearCode){sensorInstallReason.store(-6);return;}
 auto island=[nearCode](unsigned slot){return static_cast<char*>(nearCode)+slot*128;};
 // Move the original BLR x8 target before the far jump clobbers x16 only.
 const uintptr_t seamTarget=reinterpret_cast<uintptr_t>(fusionBeforeThreadRun);
 uint32_t seamWords[]={0xd503245f,0xaa0803e4,0xaa1303e5,0x58000050,0xd61f0200,0,0};
 memcpy(seamWords+5,&seamTarget,sizeof(seamTarget));
 uint32_t landing=0;memcpy(&landing,reinterpret_cast<void*>(seamTarget),4);
 if(landing!=0xd503245f&&landing!=0xd50324df&&landing!=0xd503233f&&landing!=0xd503237f){sensorInstallReason.store(int(op13hook::Result::invalidLanding));return;}
 if(!writeCode(island(5),seamWords,sizeof(seamWords))){sensorInstallReason.store(int(op13hook::Result::trampolineWrite));return;}
 Hook hooks[]={{first,reinterpret_cast<void*>(hookedFirst),island(0),false,reinterpret_cast<void**>(&originalFirst),kFirstPrologue},
               {act,reinterpret_cast<void*>(hookedActivate),island(1),true,reinterpret_cast<void**>(&originalActivate),kActivatePrologue},
               {batch,reinterpret_cast<void*>(hookedBatch),island(2),true,reinterpret_cast<void**>(&originalBatch),kBatchPrologue},
               {update,reinterpret_cast<void*>(hookedUpdateClient),island(3),true,reinterpret_cast<void**>(&originalUpdateClient),kUpdateClientPrologue},
               {destroy,reinterpret_cast<void*>(hookedDestroyClient),island(4),false,reinterpret_cast<void**>(&originalDestroyClient),kDestroyClientPrologue}};
 hooks[3].deviceLoad=kUpdateClientPrologue[1];
 pthread_t worker{};int workerResult=pthread_create(&worker,nullptr,clientLifecycleWorker,nullptr);
 if(workerResult){sensorInstallReason.store(-7);LOG(ANDROID_LOG_ERROR,"native event-only lifecycle worker start failed: %d",workerResult);return;}
 pthread_detach(worker);
 op13hook::Seam seam{static_cast<char*>(info.dli_fbase)+kRunSeamVA,island(5),kRunWindowWords[7]};
 bool ok=installHooks(hooks,5,sensorHooksReady,&seam,1);
 LOG(ANDROID_LOG_INFO,"bootstrap hook installation: %s",ok?"complete":"failed");
}
}

extern "C" __attribute__((visibility("default"))) int op13_fusion_bootstrap_diagnostics(char* out,size_t capacity){
 const bool ready=sensorHooksReady.load(std::memory_order_acquire);
 const int reason=sensorInstallReason.load(std::memory_order_acquire);
 if(out&&capacity)snprintf(out,capacity,"ready=%d hook_result=%d island=%p island_size=%zu near_errno=%d near_attempts=%u cwb_ready=%d",int(ready),reason,reinterpret_cast<void*>(sensorNearMap.load()),sensorNearMapSize.load(),nearMapError.load(),nearMapAttempts.load(),int(cwbHooksReady.load()));
 return ready?0:(reason<0?reason:-(100+reason));
}

extern "C" JNIEXPORT jint JNICALL Java_research_fusion_FusionSystemObserver_nativeScreenState(JNIEnv*,jclass,jint panel,jint state){
 if(panel!=0||state<0||state>3)return -EINVAL;
 if(!sensorHooksReady.load(std::memory_order_acquire)||!loadExtension())return -ENODEV;
 Lock lock(fusionApplyLock);
 // NextGen is the proved registered raw-light algorithm. This is its audited
 // static API; no old SensorService pointer or inactive-main state is touched.
 return screenLifecycle.update(panel,state,applyScreenState);
}

// The supplied adapter satisfies unrelated Oplus UI references with stubs.
// Preserve these link contracts; none claims to implement frame policies.
extern "C" {
#define EMPTY(symbol) void symbol() __asm__(#symbol); void symbol(){}
#define ZERO(symbol) uintptr_t symbol() __asm__(#symbol); uintptr_t symbol(){return 0;}
EMPTY(_ZN7android13GuiExtFactoryC2Ev)
EMPTY(_ZN7android13GuiExtFactoryD2Ev)
EMPTY(_ZN7android23SensorServiceExtFactoryC2Ev)
EMPTY(_ZN7android23SensorServiceExtFactoryD2Ev)
ZERO(_ZN7android5oplus10getUpsInfoERNS_7UpsInfoE)
ZERO(_ZN7android5oplus11getFrtcInfoERNS_8FrtcInfoE)
ZERO(_ZN7android5oplus11getOgfrInfoERNS_8OgfrInfoE)
ZERO(_ZN7android5oplus14isGppFrcEnableEv)
EMPTY(_ZN7android5oplus14updateFrtcInfoEiiNSt3__112basic_stringIcNS1_11char_traitsIcEENS1_9allocatorIcEEEE)
EMPTY(_ZN7android5oplus14updateUpsStateEbiii)
ZERO(_ZN7android5oplus16getFStabHintTypeEv)
EMPTY(_ZN7android5oplus17updateGppFrcStateEb)
EMPTY(_ZN7android5oplus17updateStFrameRateEi)
EMPTY(_ZN7android5oplus18executeFrtcControlEl)
EMPTY(_ZN7android5oplus18executeOgfrControlEl)
EMPTY(_ZN7android5oplus19updateFStabHintTypeEi)
ZERO(_ZN7android5oplus26isFrameStabilizationEnableEv)
ZERO(_ZN7android13SensorService15hasSensorRecordEi)
EMPTY(_ZN7android13SensorService28setSensorStateForTemporarilyEib)
EMPTY(_ZN7android13SensorService14onUidIdleForceEj)
ZERO(_ZNK7android12SensorDevice14isSensorActiveEi)
}
