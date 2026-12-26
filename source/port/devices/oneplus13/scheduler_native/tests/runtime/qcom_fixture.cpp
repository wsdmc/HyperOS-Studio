// Independent ABI fixture checks exact native argument order and width.
extern "C" int perf_lock_acq(int handle,int duration,int* args,int count) {
    return handle==0 && duration==300 && count==4 && args && args[0]==0x40800000 && args[1]==1900 && args[2]==0x40800200 && args[3]==1900 ? 71 : -1;
}
extern "C" int perf_hint(int id,const char* name,int duration,int type) {
    return id==0x1081 && name && name[0]=='p' && duration==2000 && type==10 ? 72 : -1;
}
extern "C" int perf_lock_rel(int h) {return h==71 || h==72 ? 0 : -1;}
