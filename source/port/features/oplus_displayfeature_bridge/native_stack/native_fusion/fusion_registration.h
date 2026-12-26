#pragma once
#include <cstdint>
#include <cstring>

namespace op13fusion {
struct Registration {
 unsigned char* sensors{};
 size_t count{};
 unsigned char* alias{};
 int oldHandle{-1};
 bool invoked{};
 void restoreAlias() {
  if(alias&&oldHandle!=-1)std::memcpy(alias+20,&oldHandle,4);
  alias=nullptr;oldHandle=-1;
 }
 template<class Register,class Run>
 int beforeRun(Register registration,Run run) {
  restoreAlias();
  if(!invoked&&sensors&&count)invoked=registration(sensors,count);
  return run();
 }
};
}
