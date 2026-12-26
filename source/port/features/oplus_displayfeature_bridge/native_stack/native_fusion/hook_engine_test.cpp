#include "hook_engine.h"
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace op13hook;
struct Fixture {
 uint32_t words[2][80]{};
 uint32_t saved[2][5]{};
 void* originals[2]{};
 Hook hooks[2];
 std::atomic<bool> ready{false};
 Fixture():hooks{{words[0],words[0]+50,words[0]+20,false,originals,nullptr},
                 {words[1],words[1]+50,words[1]+20,false,originals+1,nullptr}}{
  for(auto& row:words){row[0]=0xd503233f;row[1]=0xa9bf7bfd;row[2]=0xa9014ff4;row[3]=0x910003fd;row[4]=0xd503201f;}
  for(unsigned i=0;i<2;++i)std::memcpy(saved[i],words[i],20);
 }
};
int main(){
 uint32_t branch;
 assert(branchWord(0x20000000,0x18000000,&branch)&&branch==0x16000000);
 assert(branchWord(0x20000000,0x27fffffc,&branch)&&branch==0x15ffffff);
 assert(!branchWord(0x20000000,0x28000000,&branch));
 assert(!branchWord(0x20000000,0x17fffffc,&branch));
 assert(!branchWord(0x20000000,0x20000001,&branch));
 {Fixture f;int writes=0;auto writer=[&](void* a,const void* b,size_t n){++writes;std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,2,f.ready,writer)==Result::complete&&f.ready&&writes==4);
  for(unsigned i=0;i<2;++i){assert(f.words[i][0]==0xd503245f);assert((f.words[i][1]&0xfc000000)==0x14000000);assert(f.originals[i]==f.words[i]+20);assert((f.words[i][26]&0xfc000000)==0x14000000);}}
 {Fixture f;int writes=0;f.words[1][1]=0x10000008;auto writer=[&](void*,const void*,size_t){++writes;return true;};
  assert(install(f.hooks,2,f.ready,writer)==Result::invalidEntry&&writes==0&&!f.ready);}
 {Fixture f;int writes=0;f.hooks[1].trampoline=reinterpret_cast<void*>(uintptr_t(f.words[1])+0x8000004);auto writer=[&](void*,const void*,size_t){++writes;return true;};
  assert(install(f.hooks,2,f.ready,writer)==Result::branchRange&&writes==0&&!f.ready);}
 {Fixture f;int writes=0;auto writer=[&](void* a,const void* b,size_t n){++writes;if(writes==2)return false;std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,2,f.ready,writer)==Result::trampolineWrite&&!f.ready);
  for(unsigned i=0;i<2;++i)assert(!std::memcmp(f.saved[i],f.words[i],20));}
 {Fixture f;int writes=0;auto writer=[&](void* a,const void* b,size_t n){++writes;if(writes==4){std::memcpy(a,b,4);return false;}std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,2,f.ready,writer)==Result::entryRestored&&!f.ready&&writes==6);
  for(unsigned i=0;i<2;++i)assert(!std::memcmp(f.saved[i],f.words[i],20));}
 {Fixture f;int writes=0;auto writer=[&](void* a,const void* b,size_t n){++writes;if(writes==4||writes==5)return false;std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,2,f.ready,writer)==Result::rollbackFailed&&!f.ready);}
 {Fixture f;f.hooks[0].device=true;f.words[0][0]=0xd503245f;f.words[0][1]=0xf9400808;f.words[0][2]=0xb4000048;f.words[0][3]=0xd503233f;
  auto writer=[](void* a,const void* b,size_t n){std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,1,f.ready,writer)==Result::complete);assert(f.words[0][23]==0xd503201f);}
 {Fixture f;uint32_t& word=f.words[0][70];word=0xd63f0100;Seam seam{&word,f.words[0]+50,word};
  auto writer=[](void* a,const void* b,size_t n){std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,2,&seam,1,f.ready,writer)==Result::complete&&f.ready);
  assert((word&0xfc000000)==0x94000000);}
 {Fixture f;uint32_t& word=f.words[0][70];word=0xd63f0100;Seam seam{&word,f.words[0]+50,word};int writes=0;
  auto writer=[&](void* a,const void* b,size_t n){++writes;if(writes==5){std::memcpy(a,b,n);return false;}std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,2,&seam,1,f.ready,writer)==Result::entryRestored&&!f.ready&&word==0xd63f0100);
  for(unsigned i=0;i<2;++i)assert(!std::memcmp(f.saved[i],f.words[i],20));}
 {Fixture f;uint32_t& word=f.words[0][70];word=0xd63f0100;Seam seam{&word,reinterpret_cast<void*>(uintptr_t(&word)+0x8000000),word};int writes=0;
  auto writer=[&](void*,const void*,size_t){++writes;return true;};
  assert(install(f.hooks,2,&seam,1,f.ready,writer)==Result::branchRange&&!f.ready&&writes==0);}
 {Fixture f;f.hooks[0].device=true;f.hooks[0].deviceLoad=0xf9407408;f.words[0][0]=0xd503245f;f.words[0][1]=0xf9407408;f.words[0][2]=0xb4000048;f.words[0][3]=0xd503233f;
  auto writer=[](void* a,const void* b,size_t n){std::memcpy(a,b,n);return true;};
  assert(install(f.hooks,1,f.ready,writer)==Result::complete);assert(f.words[0][22]==0xf9407408&&f.words[0][23]==0xd503201f);}
 std::puts("PASS: branch boundaries, BTI-direct resume, preflight, partial-write rollback, disabled routing");
}
