#pragma once
#include <atomic>
#include <cstdint>
#include <cstring>
#include <cstddef>

namespace op13hook {
inline bool branchWord(uintptr_t from,uintptr_t to,uint32_t* out){
 const int64_t delta=static_cast<int64_t>(to)-static_cast<int64_t>(from);
 if(delta%4||delta<-(1LL<<27)||delta>=(1LL<<27))return false;
 *out=0x14000000|(static_cast<uint32_t>(delta/4)&0x03ffffff);return true;
}
inline bool checkHook(void* target,const uint32_t* expected,bool device,uint32_t deviceLoad=0xf9400808){
 if(!target)return false;
 if(expected&&std::memcmp(target,expected,20))return false;
 const auto* w=static_cast<const uint32_t*>(target);
 if(device)return w[0]==0xd503245f&&w[1]==deviceLoad&&
   (w[2]&0xff00001f)==0xb4000008&&w[3]==0xd503233f;
 if(w[0]!=0xd503233f)return false;
 for(unsigned i=0;i<5;++i){
  if((w[i]&0x1f000000)==0x10000000||(w[i]&0x3b000000)==0x18000000||
     (w[i]&0x7c000000)==0x14000000||(w[i]&0xff000010)==0x54000000||
     (w[i]&0x7e000000)==0x34000000||(w[i]&0x7e000000)==0x36000000)return false;
 }
 return true;
}
struct Hook {
 void *target,*replacement,*trampoline;
 bool device;
 void** original;
 const uint32_t* expected;
 uint32_t saved[5]{},entry[5]{},body[7]{};
 size_t entryBytes{8};
 uint32_t deviceLoad{0xf9400808};
};
struct Seam {
 void *target,*replacement;
 uint32_t expected,saved{},entry{};
};
enum class Result { complete,invalidEntry,branchRange,trampolineWrite,entryRestored,rollbackFailed,invalidLanding };
template<class Writer>
Result install(Hook* hooks,size_t count,Seam* seams,size_t seamCount,std::atomic<bool>& ready,Writer write){
 ready.store(false,std::memory_order_release);
 for(size_t i=0;i<count;++i){auto& h=hooks[i];
  if(!h.target||!h.replacement||!h.trampoline||!h.original||!checkHook(h.target,h.expected,h.device,h.deviceLoad))return Result::invalidEntry;
  std::memcpy(h.saved,h.target,20);h.entry[0]=0xd503245f;h.body[0]=0xd503245f;
  std::memcpy(h.body+1,h.saved,20);if(h.device)h.body[3]=0xd503201f;
  h.entryBytes=8;
  if(!branchWord(reinterpret_cast<uintptr_t>(h.target)+4,reinterpret_cast<uintptr_t>(h.replacement),h.entry+1)){
   // BR x16 supplies call-type BTI semantics; accept BTI c/jc or PACIASP/PACIBSP.
   uint32_t landing=0;std::memcpy(&landing,h.replacement,sizeof(landing));
   if(landing!=0xd503245f&&landing!=0xd50324df&&landing!=0xd503233f&&landing!=0xd503237f)return Result::invalidLanding;
   h.entry[1]=0x58000050; // LDR x16, literal at entry+12.
   h.entry[2]=0xd61f0200; // BR x16 preserves LR and argument registers.
   const uintptr_t address=reinterpret_cast<uintptr_t>(h.replacement);
   std::memcpy(h.entry+3,&address,sizeof(address));h.entryBytes=20;
  }
  // A mid-function resume is never an indirect branch under BTI.
  if(!branchWord(reinterpret_cast<uintptr_t>(h.trampoline)+24,reinterpret_cast<uintptr_t>(h.target)+20,h.body+6))return Result::branchRange;
 }
 for(size_t i=0;i<seamCount;++i){auto& s=seams[i];
  if(!s.target||!s.replacement)return Result::invalidEntry;
  std::memcpy(&s.saved,s.target,4);
  if(s.saved!=s.expected)return Result::invalidEntry;
  if(!branchWord(reinterpret_cast<uintptr_t>(s.target),reinterpret_cast<uintptr_t>(s.replacement),&s.entry))return Result::branchRange;
  s.entry|=0x80000000; // BL; preserve the original call's LR semantics.
 }
 for(size_t i=0;i<count;++i)if(!write(hooks[i].trampoline,hooks[i].body,sizeof(hooks[i].body)))return Result::trampolineWrite;
 for(size_t i=0;i<count;++i)*hooks[i].original=hooks[i].trampoline;
 for(size_t i=0;i<count;++i){
  if(write(hooks[i].target,hooks[i].entry,hooks[i].entryBytes))continue;
  bool restored=true;
  for(size_t n=i+1;n>0;--n)restored=write(hooks[n-1].target,hooks[n-1].saved,hooks[n-1].entryBytes)&&restored;
  return restored?Result::entryRestored:Result::rollbackFailed;
 }
 for(size_t i=0;i<seamCount;++i){
  if(write(seams[i].target,&seams[i].entry,4))continue;
  bool restored=true;
  for(size_t n=i+1;n>0;--n)restored=write(seams[n-1].target,&seams[n-1].saved,4)&&restored;
  for(size_t n=count;n>0;--n)restored=write(hooks[n-1].target,hooks[n-1].saved,hooks[n-1].entryBytes)&&restored;
  return restored?Result::entryRestored:Result::rollbackFailed;
 }
 ready.store(true,std::memory_order_release);return Result::complete;
}
template<class Writer>
Result install(Hook* hooks,size_t count,std::atomic<bool>& ready,Writer write){
 return install(hooks,count,nullptr,0,ready,write);
}
}
