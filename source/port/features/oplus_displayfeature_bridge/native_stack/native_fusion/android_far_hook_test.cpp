#include "hook_engine.h"
#include "near_code.h"
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>
#include <dlfcn.h>
using namespace op13hook;
using Function=int(*)();
static Function original;
static unsigned calls;
extern "C" __attribute__((noinline)) int farReplacement(){++calls;return original()+1;}
static bool writeCode(void* address,const void* bytes,size_t n){
 int fd=open("/proc/self/mem",O_RDWR|O_CLOEXEC);if(fd<0)return false;
 ssize_t written=pwrite(fd,bytes,n,reinterpret_cast<uintptr_t>(address));close(fd);
 if(written!=static_cast<ssize_t>(n))return false;
 __builtin___clear_cache(static_cast<char*>(address),static_cast<char*>(address)+n);return true;
}
static int failed(const char* reason){std::printf("FAIL %s errno=%d\n",reason,errno);return 1;}
int main(){
 const long page=sysconf(_SC_PAGESIZE);if(page<4096||page>16384)return failed("page");
 const size_t size=static_cast<size_t>(page);const uintptr_t replacement=reinterpret_cast<uintptr_t>(farReplacement);
 Dl_info info{};if(!dladdr(reinterpret_cast<void*>(replacement),&info)||!info.dli_fname)return failed("dladdr");
 const int fd=open(info.dli_fname,O_RDONLY|O_CLOEXEC);if(fd<0)return failed("open executable");
 void* target=MAP_FAILED;unsigned attempts=0;
 // Hint only; never replace any VMA. An actual >128MiB mapping is required.
 for(unsigned i=1;i<=126;++i){
  ++attempts;const intptr_t delta=static_cast<intptr_t>(256+(i+1)/2)*(1<<20)*(i%2?1:-1);
  const uintptr_t hint=(replacement&~(size-1))+delta;
  target=mmap(reinterpret_cast<void*>(hint),size,PROT_READ|PROT_EXEC|0x10,MAP_PRIVATE,fd,0);
  if(target==MAP_FAILED)continue;
  const int64_t d=static_cast<int64_t>(reinterpret_cast<uintptr_t>(target))-static_cast<int64_t>(replacement);
  if(d>=(1LL<<27)||d<-(1LL<<27))break;
  munmap(target,size);target=MAP_FAILED;
 }
 if(target==MAP_FAILED){close(fd);return failed("distant file map");}
 NearMap near=mapNearFile(target,fd,size,0,0x10);close(fd);
 if(!near.address)return failed("near file map");
 // Known safe original: PACIASP, stack/LR save, finite copied 5 words, return42.
 const uint32_t code[]={0xd503233f,0xa9bf7bfd,0x910003fd,0xd503201f,0xd503201f,0x52800540,0xa8c17bfd,0xd50323bf,0xd65f03c0};
 if(!writeCode(target,code,sizeof(code)))return failed("seed code");
 Function entry=reinterpret_cast<Function>(target);
 if(entry()!=42)return failed("original return");
 std::atomic<bool> ready{false};
 Hook hook{target,reinterpret_cast<void*>(replacement),near.address,false,reinterpret_cast<void**>(&original),code};
 Result result=install(&hook,1,ready,writeCode);
 if(result!=Result::complete||!ready||hook.entryBytes!=20)return failed("far install");
 const int value=entry();if(value!=43||calls!=1)return failed("actual PAC BTI far execution");
 // Real full restoration after a simulated partial 16byte entry write.
 if(!writeCode(target,code,sizeof(code)))return failed("restore seed");
 unsigned writes=0;auto partial=[&](void* a,const void* b,size_t n){++writes;if(writes==2){writeCode(a,b,16);return false;}return writeCode(a,b,n);};
 result=install(&hook,1,ready,partial);
 if(result!=Result::entryRestored||ready||std::memcmp(target,code,20)||entry()!=42)return failed("far rollback");
 // A far indirect replacement with NOP instead of a legal landing is rejected.
 // Build a deterministic invalid landing in a second distant file-backed page.
 const int source=open(info.dli_fname,O_RDONLY|O_CLOEXEC);if(source<0)return failed("reopen");
 void* badMap=mmap(nullptr,size,PROT_READ|PROT_EXEC|0x10,MAP_PRIVATE,source,0);close(source);
 if(badMap==MAP_FAILED)return failed("invalid map");
 uint32_t nop=0xd503201f;if(!writeCode(badMap,&nop,4))return failed("invalid seed");
 uint32_t branch=0;
 if(branchWord(reinterpret_cast<uintptr_t>(target)+4,reinterpret_cast<uintptr_t>(badMap),&branch))return failed("invalid map unexpectedly near");
 hook.replacement=badMap;writes=0;auto noWrite=[&](void*,const void*,size_t){++writes;return true;};
 result=install(&hook,1,ready,noWrite);
 if(result!=Result::invalidLanding||writes||ready||entry()!=42)return failed("invalid landing preflight");
 std::printf("PASS actual far entry=%p replacement=%p delta=%lld island=%p attempts=%u landing=%08x value=%d calls=%u rollback=restored invalid_landing=rejected\n",target,reinterpret_cast<void*>(replacement),static_cast<long long>(static_cast<int64_t>(replacement)-static_cast<int64_t>(reinterpret_cast<uintptr_t>(target))),near.address,attempts,*reinterpret_cast<const uint32_t*>(replacement),value,calls);
 munmap(badMap,size);munmap(near.address,near.size);munmap(target,size);return 0;
}
