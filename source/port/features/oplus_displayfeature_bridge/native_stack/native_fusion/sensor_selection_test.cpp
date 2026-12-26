#include "sensor_selection.h"
#include <cassert>
#include <cstdio>
int main(){
 unsigned char data[312]{};auto set=[&](size_t n,int type,int handle,const char* name){auto* row=data+n*104;std::memcpy(row,&name,8);std::memcpy(row+20,&handle,4);std::memcpy(row+24,&type,4);};
 set(0,33171070,29,"physical raw");set(1,5,65565,"Aliased Light Sensor");set(2,1,55,"other");
 auto s=op13fusion::selectSensors(data,3);assert(s.valid&&s.raw==data&&s.alias==data+104);
 assert(op13fusion::selectSensors(data,1).valid); // Raw-only device is accepted.
 set(2,33171070,31,"duplicate raw");assert(!op13fusion::selectSensors(data,3).valid);
 set(2,5,65565,"Aliased Light Sensor");assert(!op13fusion::selectSensors(data,3).valid);
 set(2,1,1001,"occupied");assert(!op13fusion::selectSensors(data,3).valid);
 set(2,1,55,"other");set(1,5,65566,"Aliased Light Sensor");assert(!op13fusion::selectSensors(data,3).valid);
 set(0,33171070,-1,"bad");assert(!op13fusion::selectSensors(data,1).valid);
 assert(!op13fusion::selectSensors(nullptr,1).valid&&!op13fusion::selectSensors(data,0).valid);
 std::puts("PASS: unique raw, exact alias identity/relation, optional alias, occupied1001, malformed source rejection");
}
