// Copyright (C) 2026. SPDX-License-Identifier: Apache-2.0
// Fixed Tango post-fs-data helper. No general property or filesystem CLI.
#include <sys/system_properties.h>
#include <bionic_property_compat.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/sysmacros.h>
#include <fcntl.h>
#include <signal.h>
#include <unistd.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#include <limits.h>
#include <time.h>
#include <algorithm>
#include <set>
#include <string>
#include <vector>
#include <property_info_parser/property_info_parser.h>

namespace tango {
using android::properties::PropertyInfoAreaFile;
using android::properties::PropertyInfoAreaHeader;
using android::properties::PropertyEntry;
using android::properties::TrieNodeInternal;
struct Pair { const char* key; const char* value; };
static const Pair kProps[] = {
  {"ro.product.cpu.abilist64", "arm64-v8a"},
  {"ro.product.cpu.abilist32", "armeabi-v7a,armeabi"},
  {"ro.product.cpu.abilist", "arm64-v8a,armeabi-v7a,armeabi"},
  {"ro.vendor.mi_fake_32bit_support", "true"},
  {"ro.vendor.mi_support_zygote32_lazyload", "false"},
};
// Read-only layout guards from AOSP android16-release prop_area.h. All mutation
// uses NDK bionic Update; these structs are never written by this helper.
struct AreaHeader { uint32_t bytes_used, serial, magic, version, reserved[28]; };
static_assert(sizeof(AreaHeader) == 128);
static_assert(offsetof(AreaHeader, magic) == 8);
static_assert(offsetof(AreaHeader, version) == 12);
struct InfoPrefix { uint32_t serial; char value[PROP_VALUE_MAX]; };
static_assert(sizeof(InfoPrefix) == 96);
constexpr uint32_t kAreaMagic = 0x504f5250;
constexpr uint32_t kAreaVersion = 0xfc6ed0ab;
constexpr uint32_t kLongFlag = 1u << 16;
constexpr long kBinfmtMagic = 0x42494e4d;
constexpr char kRoot[] = "/dev/__properties__/";
struct Mapping { uintptr_t start, end; uint64_t offset, inode; unsigned major, minor; std::string path; };
struct Writable { Mapping map; int fd; };
static int fail(const char* reason) {
  fprintf(stderr, "op13-tango-postfs: %s (errno=%d)\n", reason, errno);
  return -1;
}
static bool clean_context(const char* value) {
  if (!value || strncmp(value,"u:object_r:",11)!=0 || strlen(value)>150) return false;
  for (const unsigned char* p=(const unsigned char*)value;*p;++p)
    if (!( (*p>='a'&&*p<='z') || (*p>='A'&&*p<='Z') || (*p>='0'&&*p<='9') || *p=='_' || *p==':' )) return false;
  return true;
}
// Bionic also parses this file at process initialization. Before our own lookup,
// validate every referenced span and trie node rather than trusting offsets.
static bool validate_property_info(const android::properties::PropertyInfoArea* area) {
  const auto* base=reinterpret_cast<const unsigned char*>(area);
  const auto* h=reinterpret_cast<const PropertyInfoAreaHeader*>(base);
  const uint32_t size=h->size;
  if(h->current_version!=1 || h->minimum_supported_version>1 || size<sizeof(*h) || size>16*1024*1024)return false;
  auto span=[&](uint32_t off,uint64_t len){return off>=sizeof(*h)&&off%4==0&&off<=size&&len<=size-off;};
  auto text=[&](uint32_t off)->const char*{if(off<sizeof(*h)||off>=size)return nullptr;return memchr(base+off,0,size-off)?reinterpret_cast<const char*>(base+off):nullptr;};
  auto table=[&](uint32_t off,uint32_t* count){if(!span(off,4))return false;*count=*reinterpret_cast<const uint32_t*>(base+off);if(*count>100000||!span(off,4ull+4ull**count))return false;for(uint32_t i=0;i<*count;++i)if(!text(*reinterpret_cast<const uint32_t*>(base+off+4+4*i)))return false;return true;};
  uint32_t contexts=0,types=0;
  if(!table(h->contexts_offset,&contexts)||!contexts||!table(h->types_offset,&types)||!types)return false;
  auto entry=[&](uint32_t off){if(!span(off,sizeof(PropertyEntry)))return false;const auto* e=reinterpret_cast<const PropertyEntry*>(base+off);const char* name=text(e->name_offset);return name&&strlen(name)==e->namelen&&(e->context_index==UINT32_MAX||e->context_index<contexts)&&(e->type_index==UINT32_MAX||e->type_index<types);};
  struct Pending {uint32_t off,depth;};
  std::vector<Pending> pending{{h->root_offset,0}};std::set<uint32_t> visited;
  while(!pending.empty()){
    Pending next=pending.back();pending.pop_back();
    if(next.depth>128||visited.size()>100000||!visited.insert(next.off).second||!span(next.off,sizeof(TrieNodeInternal)))return false;
    const auto* node=reinterpret_cast<const TrieNodeInternal*>(base+next.off);
    if(!entry(node->property_entry))return false;
    const uint32_t counts[]={node->num_child_nodes,node->num_prefixes,node->num_exact_matches};
    const uint32_t arrays[]={node->child_nodes,node->prefix_entries,node->exact_match_entries};
    for(unsigned kind=0;kind<3;++kind){
      if(counts[kind]>100000||(counts[kind]&&!span(arrays[kind],4ull*counts[kind])))return false;
      for(uint32_t i=0;i<counts[kind];++i){uint32_t off=*reinterpret_cast<const uint32_t*>(base+arrays[kind]+4*i);if(kind==0)pending.push_back({off,next.depth+1});else if(!entry(off))return false;}
    }
  }
  return true;
}
static int maps(std::vector<Mapping>* out) {
  FILE* f=fopen("/proc/self/maps","re"); if(!f)return fail("cannot read own mappings");
  char* line=nullptr;size_t cap=0;
  while(getline(&line,&cap,f)>0) {
    unsigned long long start,end,off,ino;unsigned maj,min;char perm[5]={};int n=0;
    if(sscanf(line,"%llx-%llx %4s %llx %x:%x %llu %n",&start,&end,perm,&off,&maj,&min,&ino,&n)!=7)continue;
    char* path=line+n;while(*path==' ')++path;path[strcspn(path,"\r\n")]=0;
    if(strncmp(path,kRoot,sizeof(kRoot)-1)!=0)continue;
    if(perm[0]!='r'||perm[2]!='-'||perm[3]!='s'||end<=start) {free(line);fclose(f);return fail("unsafe property mapping");}
    out->push_back({(uintptr_t)start,(uintptr_t)end,off,ino,maj,min,path});
  }
  free(line);fclose(f);return 0;
}
static bool same_stat(const struct stat& a,const struct stat& b) {
 return a.st_dev==b.st_dev && a.st_ino==b.st_ino && a.st_size==b.st_size && a.st_uid==b.st_uid && a.st_gid==b.st_gid && a.st_mode==b.st_mode;
}
static int prepare_mapping(const std::string& path,const std::vector<Mapping>& all,Writable* result) {
 const Mapping* found=nullptr;
 for(const auto& m:all)if(m.path==path){if(found)return fail("split/duplicate property mapping");found=&m;}
 if(!found)return fail("required property area was not mapped by bionic");
 long page=sysconf(_SC_PAGESIZE);
 if(page<=0||(page&(page-1))||found->start%(uintptr_t)page||found->offset!=0)return fail("unaligned property mapping");
 int fd=open(path.c_str(),O_RDWR|O_CLOEXEC|O_NOFOLLOW);if(fd<0)return fail("cannot open required property area writable");
 struct stat st{},ls{};AreaHeader header{};
 if(fstat(fd,&st)||lstat(path.c_str(),&ls)||!S_ISREG(st.st_mode)||!same_stat(st,ls)||st.st_uid||st.st_gid||(st.st_mode&(S_IWGRP|S_IWOTH))||st.st_size<(off_t)sizeof(header)||st.st_size>1024*1024||st.st_nlink!=1||major(st.st_dev)!=found->major||minor(st.st_dev)!=found->minor||(uint64_t)st.st_ino!=found->inode||found->end-found->start != ((uint64_t)st.st_size+page-1)/(uint64_t)page*(uint64_t)page||pread(fd,&header,sizeof(header),0)!=(ssize_t)sizeof(header)||header.magic!=kAreaMagic||header.version!=kAreaVersion||header.bytes_used>(uint64_t)st.st_size-sizeof(header)||memcmp((void*)(found->start+offsetof(AreaHeader,magic)),&header.magic,8)) {
   close(fd);return fail("property area identity/layout validation failed");
 }
 // All currently supported property areas are the same size (AOSP static pa_size_).
 // Other capacities require a new layout review before writable remapping.
 if(st.st_size!=128*1024 && st.st_size!=1024*1024){close(fd);return fail("unsupported property area capacity");}
 for(uint32_t x:header.reserved)if(x){close(fd);return fail("property area reserved layout changed");}
 *result={*found,fd};return 0;
}
static int verify_info(const prop_info* pi,const char* expected,const Mapping& area) {
 uintptr_t ptr=(uintptr_t)pi;size_t keylen=strlen(expected);
 if(ptr<area.start+sizeof(AreaHeader)||ptr+sizeof(InfoPrefix)+keylen+1>area.end)return fail("property pointer outside expected context area");
 uint32_t serial=__system_property_serial(pi);
 if((serial&1)||(serial&kLongFlag)||(serial>>24)>=PROP_VALUE_MAX)return fail("unsupported dirty/long property value");
 const InfoPrefix* p=(const InfoPrefix*)pi;
 const char* name=(const char*)pi+sizeof(InfoPrefix);
 if(memcmp(name,expected,keylen+1)||p->value[serial>>24]!=0)return fail("property name/value layout mismatch");
 return 0;
}
static std::string read_value(const prop_info* pi) {
 std::string out;
 __system_property_read_callback(pi,[](void* cookie,const char*,const char* value,uint32_t){*(std::string*)cookie=value;},&out);
 return out;
}
static bool supported_old_value(size_t i,const std::string& value) {
 if(i==0)return value=="arm64-v8a";
 if(i==1)return value.empty()||value=="armeabi-v7a,armeabi";
 if(i==2)return value=="arm64-v8a"||value=="arm64-v8a,armeabi-v7a,armeabi";
 return value.empty()||value=="true"||value=="false";
}
int properties() {
 if(getuid()!=0)return fail("root is required");
 // The API initialization has already happened before main. Find also maps the
 // correct context area when a key is absent, without creating a property.
 PropertyInfoAreaFile info;if(!info.LoadDefaultPath()||!validate_property_info(info.operator->()))return fail("current property_info cannot be parsed safely");
 std::vector<std::string> contexts;std::set<std::string> paths;
 paths.insert(std::string(kRoot)+"properties_serial");
 for(const auto& p:kProps){const char* context=nullptr;info->GetPropertyInfo(p.key,&context,nullptr);if(!clean_context(context))return fail("unrecognized current property context");contexts.emplace_back(context);paths.insert(std::string(kRoot)+context);(void)__system_property_find(p.key);}
 std::vector<Mapping> all;if(maps(&all))return -1;
 std::vector<Writable> writable;
 for(const auto& path:paths){Writable w{};if(prepare_mapping(path,all,&w)){for(auto& old:writable)close(old.fd);return -1;}writable.push_back(w);}
 // Before any write verify every existing key. No private bionic offsets are
 // written: the read guards match source layout, and Update performs mutation.
 for(size_t i=0;i<5;++i){const prop_info* pi=__system_property_find(kProps[i].key);auto it=std::find_if(writable.begin(),writable.end(),[&](const Writable& w){return w.map.path==std::string(kRoot)+contexts[i];});if(!pi||it==writable.end()||verify_info(pi,kProps[i].key,it->map)||!supported_old_value(i,read_value(pi))){for(auto& w:writable)close(w.fd);return fail("required fixed property is missing or has unsupported value");}}
 size_t remapped=0;
 for(auto& w:writable){void* wanted=(void*)w.map.start;void* actual=mmap(wanted,w.map.end-w.map.start,PROT_READ|PROT_WRITE,MAP_SHARED|MAP_FIXED,w.fd,0);if(actual!=wanted){for(size_t i=0;i<remapped;++i)(void)mprotect((void*)writable[i].map.start,writable[i].map.end-writable[i].map.start,PROT_READ);for(auto& old:writable)close(old.fd);return fail("cannot remap validated area writable");}++remapped;}
 int result=0;unsigned changed=0;
 for(const auto& p:kProps) {
  const prop_info* pi=__system_property_find(p.key);
  if(pi && read_value(pi)==p.value)continue;
  uint32_t before=__system_property_serial(pi);
  // All five names are ro.* and already exist. init refuses later writes to
  // these names. We never allocate trie entries while property service runs.
  // Bionic retains a single-writer contract for shared dirty backup/global
  // serial, so this is a bounded boot-time operation, not a general setter.
  int rc=__system_property_update(const_cast<prop_info*>(pi),p.value,strlen(p.value));
  uint32_t expected=(strlen(p.value)<<24)|((before+2)&0xffffff);
  if(rc || __system_property_serial(pi)!=expected){result=fail("fixed property update failed or target writer raced");break;}
  pi=__system_property_find(p.key);
  if(!pi||read_value(pi)!=p.value){result=fail("property readback failed");break;}
  ++changed;
 }
 for(auto& w:writable){if(mprotect((void*)w.map.start,w.map.end-w.map.start,PROT_READ)&&!result)result=fail("cannot restore read-only mapping");close(w.fd);}
 if(!result)fprintf(stderr,"op13-tango-postfs: fixed properties ready (%u changed)\n",changed);
 return result;
}
static int mkdir_one(const char* path,mode_t mode) {
 if(mkdir(path,mode)&&errno!=EEXIST)return fail("cannot create fixed Tango directory");
 int fd=open(path,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);if(fd<0)return fail("fixed Tango directory is unsafe");
 int rc=fchmod(fd,mode);close(fd);if(rc)return fail("cannot set fixed Tango directory mode");return 0;
}
int filesystem() {
 if(mkdir_one("/data/tango",0755)||mkdir_one("/data/tango/log",0777)||mkdir_one("/data/tango/pretrans_log",0777))return -1;
 if(chmod("/dev/tango32",0666)&&errno!=ENOENT)return fail("cannot chmod Tango device");
 struct statfs fs{};if(statfs("/proc/sys/fs/binfmt_misc",&fs))return fail("cannot inspect binfmt mount point");
 if(fs.f_type!=kBinfmtMagic && mount("binfmt_misc","/proc/sys/fs/binfmt_misc","binfmt_misc",0,nullptr)&&errno!=EBUSY)return fail("cannot mount binfmt_misc");
 struct stat handler{};
 if(lstat("/proc/sys/fs/binfmt_misc/tango_translator",&handler)==0)return 0;
 if(errno!=ENOENT)return fail("cannot check fixed Tango handler");
 static const char registration[] = ":tango_translator:M::\x7f" "ELF\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\x28\x00:\xff\xff\xff\xff\xff\xff\xff\x00\x00\x00\x00\x00\x00\x00\x00\x00\xfe\xff\xff\xff:/system_ext/bin/tango_translator:POCF";
 int fd=open("/proc/sys/fs/binfmt_misc/register",O_WRONLY|O_CLOEXEC|O_NOFOLLOW);if(fd<0)return fail("cannot open binfmt registration");
 ssize_t count=write(fd,registration,sizeof(registration)-1);int saved=errno;close(fd);errno=saved;
 if(count!=(ssize_t)sizeof(registration)-1)return fail("fixed binfmt registration failed");return 0;
}
int fallback() {
 struct stat socket{};
 if(lstat("/dev/socket/zygote_secondary",&socket)==0){if(!S_ISSOCK(socket.st_mode))return fail("secondary socket path is not a socket");return 0;}
 if(errno!=ENOENT)return fail("cannot check secondary zygote socket");
 // Used only by an asynchronous class late_start service, never exec_start.
 // Alarm bounds libc's property-socket wait, and this never blocks init.
 alarm(2);
 int rc=__system_property_set("ctl.start","zygote_mi_secondary");
 alarm(0);if(rc)return fail("secondary zygote fallback request failed");return 0;
}
} // namespace tango
#ifndef TANGO_TEST_DRIVER
int main(int argc,char** argv) {
 if(argc==2&&strcmp(argv[1],"--fallback")==0)return tango::fallback()?1:0;
 if(argc!=1){fprintf(stderr,"op13-tango-postfs: only --fallback is supported\n");return 64;}
 // A hard upper bound on unexpected libc waits; no retries/sleeps in main mode.
 alarm(5);
 int rc=tango::properties();if(!rc)rc=tango::filesystem();alarm(0);return rc?1:0;
}
#endif
