// Test-only executable. Never shipped; all paths are inside an isolated mount namespace.
#include <sys/system_properties.h>
#include <bionic_property_compat.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <stdint.h>
#include <string>
#include <vector>
#include <atomic>

namespace tango { int properties(); int filesystem(); }
static void check(bool ok,const char* msg){if(!ok){fprintf(stderr,"TEST FAIL: %s\n",msg);exit(90);}}
struct Region {void* addr;size_t size;};
static std::vector<Region> make_writable(){
  const char* keys[]={"ro.product.cpu.abilist64","ro.product.cpu.abilist32","ro.product.cpu.abilist","ro.vendor.mi_fake_32bit_support","ro.vendor.mi_support_zygote32_lazyload","test.unrelated","test.concurrent"};
  for(const char* key:keys)(void)__system_property_find(key);
  FILE* f=fopen("/proc/self/maps","r");check(f,"maps");
  char line[1024];std::vector<Region> result;
  while(fgets(line,sizeof(line),f)){
    char* path=strstr(line,"/dev/__properties__/");if(!path||strstr(path,"property_info"))continue;
    path[strcspn(path,"\r\n")]=0;unsigned long long start,end;
    check(sscanf(line,"%llx-%llx",&start,&end)==2,"map parse");int fd=open(path,O_RDWR|O_CLOEXEC);check(fd>=0,"fixture writable open");
    check(mmap((void*)start,end-start,PROT_READ|PROT_WRITE,MAP_SHARED|MAP_FIXED,fd,0)==(void*)start,"fixture remap");close(fd);result.push_back({(void*)start,(size_t)(end-start)});
  }
  fclose(f);return result;
}
static void seed(){
  auto regions=make_writable();
  const char* keys[]={"ro.product.cpu.abilist64","ro.product.cpu.abilist32","ro.product.cpu.abilist","ro.vendor.mi_fake_32bit_support","ro.vendor.mi_support_zygote32_lazyload","test.unrelated","test.concurrent"};
  const char* values[]={"arm64-v8a","","arm64-v8a","false","true","preserved","a"};
  for(unsigned i=0;i<7;++i)check(__system_property_add(keys[i],strlen(keys[i]),values[i],strlen(values[i]))==0,"seed add");
  for(const auto& r:regions)check(mprotect(r.addr,r.size,PROT_READ)==0,"fixture readonly restore");
}
struct Wait {const prop_info* pi;uint32_t old_serial;bool woke;uint32_t new_serial;};
static void* waiter(void* arg){auto* w=(Wait*)arg;timespec timeout{2,0};w->woke=__system_property_wait(w->pi,w->old_serial,&w->new_serial,&timeout);return nullptr;}
static std::string value(const char* key){std::string s;const prop_info* p=__system_property_find(key);check(p,"value exists");__system_property_read_callback(p,[](void* c,const char*,const char* v,uint32_t){*(std::string*)c=v;},&s);return s;}
static int concurrent_writer(){
  auto regions=make_writable();prop_info* pi=const_cast<prop_info*>(__system_property_find("test.concurrent"));
  check(pi,"concurrent key exists");uint32_t last=__system_property_area_serial();unsigned count=0;bool decreased=false;
  puts("WRITER READY");fflush(stdout);
  while(access("/dev/__properties__/test-stop",F_OK)!=0){
    check(__system_property_update(pi,"b",1)==0,"concurrent writer");++count;
    uint32_t now=__system_property_area_serial();if(now<last)decreased=true;last=now;
  }
  for(const auto& r:regions)(void)mprotect(r.addr,r.size,PROT_READ);
  printf("OBSERVATION: concurrent unrelated context updates=%u, final_serial=%u, observed_decrease=%s; Bionic single-writer race freedom is not established\n",count,last,decreased?"true":"false");
  return 0;
}
int main(int argc,char** argv){
  if(argc==2&&strcmp(argv[1],"--properties-only")==0)return tango::properties()?1:0;
  if(argc==2&&strcmp(argv[1],"--filesystem-only")==0)return tango::filesystem()?1:0;
  if(argc==2&&strcmp(argv[1],"--seed")==0){seed();return 0;}
  if(argc==2&&strcmp(argv[1],"--seed-unsupported")==0){seed();auto regions=make_writable();auto* pi=const_cast<prop_info*>(__system_property_find("ro.product.cpu.abilist64"));check(__system_property_update(pi,"x86_64",6)==0,"seed unsupported");for(const auto& r:regions)check(mprotect(r.addr,r.size,PROT_READ)==0,"seed readonly");return 0;}
  if(argc==2&&strcmp(argv[1],"--concurrent-writer")==0)return concurrent_writer();
  check(argc==1,"test CLI");
  seed();uint32_t before=__system_property_area_serial();
  const prop_info* pi=__system_property_find("ro.product.cpu.abilist32");
  uint32_t old_key=__system_property_serial(pi);
  Wait key_wait{pi,old_key,false,0},global_wait{nullptr,before,false,0};pthread_t key_thread,global_thread;
  check(pthread_create(&key_thread,nullptr,waiter,&key_wait)==0,"key wait thread");
  check(pthread_create(&global_thread,nullptr,waiter,&global_wait)==0,"global wait thread");
  check(tango::properties()==0,"production properties");
  pthread_join(key_thread,nullptr);pthread_join(global_thread,nullptr);
  check(key_wait.woke&&key_wait.new_serial!=old_key,"property serial/futex wake");
  check(global_wait.woke&&global_wait.new_serial!=before,"global serial/futex wake");
  check(__system_property_area_serial()==before+4,"global serial changed once for four Update");
  check((__system_property_serial(pi)&0xffffff)==((old_key+2)&0xffffff),"per-key serial advances by 2");
  check(value("ro.product.cpu.abilist64")=="arm64-v8a","64 ABI");
  check(value("ro.product.cpu.abilist32")=="armeabi-v7a,armeabi","32 ABI");
  check(value("ro.product.cpu.abilist")=="arm64-v8a,armeabi-v7a,armeabi","full ABI");
  check(value("ro.vendor.mi_fake_32bit_support")=="true","fake support");
  check(value("ro.vendor.mi_support_zygote32_lazyload")=="false","lazy support");
  check(value("test.unrelated")=="preserved","unrelated value preserved");
  uint32_t stable=__system_property_area_serial();
  check(tango::properties()==0&&__system_property_area_serial()==stable,"second execution is unchanged");
  FILE* maps=fopen("/proc/self/maps","r");check(maps,"post maps");char line[1024];
  while(fgets(line,sizeof(line),maps))if(strstr(line,"/dev/__properties__/")){char perms[5];unsigned long long a,b;check(sscanf(line,"%llx-%llx %4s",&a,&b,perms)==3&&perms[1]=='-',"all property mappings restored readonly");}
  fclose(maps);puts("PASS: genuine Bionic Update, per-key/global serial and futex, idempotence, unrelated data, readonly restoration");return 0;
}
