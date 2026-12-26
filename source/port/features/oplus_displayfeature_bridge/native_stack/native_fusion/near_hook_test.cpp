#include "hook_engine.h"
#include "near_code.h"
#include <cassert>
#include <cstdio>
#include <fcntl.h>
#include <unistd.h>
using namespace op13hook;
static void* fixed(uintptr_t hint,size_t size){
 void* p=mmap(reinterpret_cast<void*>(hint),size,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED_NOREPLACE,-1,0);
 assert(p!=MAP_FAILED);return p;
}
struct Fixture {
 size_t size=static_cast<size_t>(sysconf(_SC_PAGESIZE));
 uint32_t* low=static_cast<uint32_t*>(fixed(0x200000000,size));
 uint32_t* high=static_cast<uint32_t*>(fixed(0x400000000,size));
 void* originals[2]{};std::atomic<bool> ready{false};Hook hooks[2];
 Fixture():hooks{{low,high,low+64,false,originals,nullptr},{low+16,high+16,low+96,false,originals+1,nullptr}}{
  for(unsigned i=0;i<2;++i){auto* w=low+i*16;w[0]=0xd503233f;w[1]=0xa9bf7bfd;w[2]=0xa9014ff4;w[3]=0x910003fd;w[4]=0xd503201f;high[i*16]=0xd503245f;}
  low[180]=0xd63f0100;
 }
 ~Fixture(){munmap(low,size);munmap(high,size);}
};
static uintptr_t decodeB(uintptr_t from,uint32_t word){int32_t delta=static_cast<int32_t>(word<<6)>>4;return from+delta;}
int main(){
 auto writer=[](void* a,const void* b,size_t n){std::memcpy(a,b,n);return true;};
 {Fixture f;Seam seam{f.low+180,f.low+192,0xd63f0100};
  assert(install(f.hooks,2,&seam,1,f.ready,writer)==Result::complete&&f.ready);
  for(unsigned i=0;i<2;++i){auto& h=f.hooks[i];const auto* w=static_cast<const uint32_t*>(h.target);uintptr_t ptr=0;std::memcpy(&ptr,w+3,8);
   assert(h.entryBytes==20&&w[0]==0xd503245f&&w[1]==0x58000050&&w[2]==0xd61f0200&&ptr==reinterpret_cast<uintptr_t>(h.replacement));
   const auto* t=static_cast<const uint32_t*>(h.trampoline);assert(t[0]==0xd503245f);
   assert((t[6]&0xfc000000)==0x14000000&&decodeB(reinterpret_cast<uintptr_t>(t+6),t[6])==reinterpret_cast<uintptr_t>(h.target)+20);
  }
  assert((f.low[180]&0xfc000000)==0x94000000&&decodeB(reinterpret_cast<uintptr_t>(f.low+180),f.low[180])==reinterpret_cast<uintptr_t>(f.low+192));
 }
 {Fixture f;f.high[16]=0xd503201f;int writes=0;auto w=[&](void*,const void*,size_t){++writes;return true;};assert(install(f.hooks,2,f.ready,w)==Result::invalidLanding&&writes==0&&!f.ready);}
 {Fixture f;f.hooks[0].trampoline=f.high+64;int writes=0;auto w=[&](void*,const void*,size_t){++writes;return true;};assert(install(f.hooks,2,f.ready,w)==Result::branchRange&&writes==0&&!f.ready);}
 {Fixture f;uint32_t saved[2][5];for(unsigned i=0;i<2;++i)std::memcpy(saved[i],f.low+i*16,20);int writes=0;
  auto w=[&](void* a,const void* b,size_t n){++writes;if(writes==4){std::memcpy(a,b,16);return false;}return writer(a,b,n);};
  assert(install(f.hooks,2,f.ready,w)==Result::entryRestored&&writes==6&&!f.ready);for(unsigned i=0;i<2;++i)assert(!std::memcmp(saved[i],f.low+i*16,20));
 }
 {Fixture f;uint32_t saved[2][5];for(unsigned i=0;i<2;++i)std::memcpy(saved[i],f.low+i*16,20);Seam seam{f.low+180,f.low+192,0xd63f0100};int writes=0;
  auto w=[&](void* a,const void* b,size_t n){++writes;if(writes==5){writer(a,b,n);return false;}return writer(a,b,n);};
  assert(install(f.hooks,2,&seam,1,f.ready,w)==Result::entryRestored&&!f.ready&&f.low[180]==0xd63f0100);for(unsigned i=0;i<2;++i)assert(!std::memcmp(saved[i],f.low+i*16,20));
 }
 {Fixture f;uint32_t saved[5];std::memcpy(saved,f.low,20);int writes=0;auto w=[&](void* a,const void* b,size_t n){++writes;if(writes==1)return false;return writer(a,b,n);};
  assert(install(f.hooks,2,f.ready,w)==Result::trampolineWrite&&!f.ready&&!f.originals[0]&&!f.originals[1]&&!std::memcmp(saved,f.low,20));
 }
 {Fixture f;f.high[0]=0xd503233f;f.high[16]=0xd50324df;assert(install(f.hooks,2,f.ready,writer)==Result::complete);}
 {Fixture f;int fd=open("/proc/self/exe",O_RDONLY|O_CLOEXEC);assert(fd>=0);const auto result=mapNearFile(f.low,fd,f.size,0);close(fd);
  assert(result.address&&result.error==0&&result.attempts>0);const int64_t delta=static_cast<int64_t>(reinterpret_cast<uintptr_t>(result.address))-static_cast<int64_t>(reinterpret_cast<uintptr_t>(f.low));assert(delta>-(1LL<<26)&&delta<(1LL<<26));
  assert(f.low[0]==0xd503233f);munmap(result.address,result.size);
  assert(mapNearFile(f.low,-1,f.size,0).error==EINVAL);assert(mapNearFile(f.low,1,8193,0).error==EINVAL);
 }
 std::puts("PASS: real 8GiB far entry, BTI landing, direct near resume, BL seam, full 20byte rollback, preflight/no entry mutation, file-backed safe near mapping");
}
