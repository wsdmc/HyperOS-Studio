#pragma once
#include <cstdint>
#include <cstddef>
#include <cerrno>
#include <sys/mman.h>
namespace op13hook {
struct NearMap { void* address{}; size_t size{}; int error{}; unsigned attempts{}; };
inline NearMap mapNearFile(void* anchor,int fd,size_t pageSize,uintptr_t fileOffset,int extraProtection=0){
 NearMap state{};
 if(!anchor||fd<0||pageSize<4096||(pageSize&(pageSize-1))||pageSize>16384||fileOffset%pageSize){state.error=EINVAL;return state;}
 state.size=pageSize;
 const uintptr_t aligned=reinterpret_cast<uintptr_t>(anchor)&~(pageSize-1);
 // Non-fixed hints never replace an existing VMA. Reject every distant result.
 for(unsigned index=1;index<=126;++index){
  const intptr_t delta=static_cast<intptr_t>((index+1)/2)*(1<<20)*(index%2?1:-1);
  if(delta<0&&aligned<static_cast<uintptr_t>(-delta))continue;
  ++state.attempts;
  void* value=mmap(reinterpret_cast<void*>(aligned+delta),pageSize,PROT_READ|PROT_EXEC|extraProtection,MAP_PRIVATE,fd,static_cast<off_t>(fileOffset));
  if(value==MAP_FAILED){state.error=errno;continue;}
  const int64_t distance=static_cast<int64_t>(reinterpret_cast<uintptr_t>(value))-static_cast<int64_t>(aligned);
  if(distance>-(1LL<<26)&&distance<(1LL<<26)){state.address=value;state.error=0;return state;}
  munmap(value,pageSize);state.error=ERANGE;
 }
 return state;
}
}
