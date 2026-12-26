#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
namespace op13fusion {
struct SensorSelection {
 unsigned char* raw{};unsigned char* alias{};int rawHandle{-1},aliasHandle{-1};bool valid{};
};
inline SensorSelection selectSensors(unsigned char* list,size_t count){
 SensorSelection selected;size_t rawCount=0,aliasCount=0;
 if(!list||!count||count>4096)return selected;
 for(size_t n=0;n<count;++n){auto* sensor=list+n*104;int type,handle;const char* name;
  std::memcpy(&type,sensor+24,4);std::memcpy(&handle,sensor+20,4);std::memcpy(&name,sensor,sizeof(name));
  if(handle==1001)return selected;
  if(type==33171070){++rawCount;selected.raw=sensor;selected.rawHandle=handle;}
  if(type==5&&name&&!std::strcmp(name,"Aliased Light Sensor")){++aliasCount;selected.alias=sensor;selected.aliasHandle=handle;}
 }
 if(rawCount!=1||aliasCount>1||selected.rawHandle<0)return selected;
 if(selected.alias&&(selected.rawHandle>std::numeric_limits<int>::max()-65536||selected.aliasHandle!=selected.rawHandle+65536))return selected;
 selected.valid=true;return selected;
}
}
