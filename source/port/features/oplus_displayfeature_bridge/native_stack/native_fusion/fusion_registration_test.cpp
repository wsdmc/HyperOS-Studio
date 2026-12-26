#include "fusion_registration.h"
#include <cassert>
#include <cstdio>
#include <vector>
int main(){
 unsigned char sensors[208]{};int old=17,rebound=29;
 std::memcpy(sensors+20,&rebound,4);
 op13fusion::Registration registration{sensors,2,sensors,old,false};
 std::vector<int> order;
 auto add=[&](unsigned char* raw,size_t n){int handle;std::memcpy(&handle,raw+20,4);assert(handle==old&&n==2);order.push_back(1);return true;};
 auto run=[&](){order.push_back(2);return -33;};
 assert(registration.beforeRun(add,run)==-33);
 assert(order==std::vector<int>({1,2})&&registration.invoked);
 assert(registration.beforeRun(add,run)==-33);
 assert(order==std::vector<int>({1,2,2}));
 op13fusion::Registration absent;
 assert(absent.beforeRun(add,run)==-33&&!absent.invoked);
 op13fusion::Registration failure{sensors,2,nullptr,-1,false};int attempts=0;
 auto retry=[&](unsigned char*,size_t){return ++attempts==2;};
 failure.beforeRun(retry,run);assert(!failure.invoked);
 failure.beforeRun(retry,run);assert(failure.invoked&&attempts==2);
 std::puts("PASS: restored alias, registration precedes thread run, one-shot, original status");
}
