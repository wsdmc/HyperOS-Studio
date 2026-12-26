#include "screen_lifecycle.h"
#include <cassert>
#include <cstdio>
int main(){
 op13fusion::ScreenLifecycle screen;int calls=0,mode=-1;
 auto apply=[&](int panel,int state){assert(panel==0);++calls;mode=state;return 0;};
 assert(screen.update(0,2,apply)==0&&calls==0&&screen.desired==2);
 assert(screen.update(0,1,apply)==0&&calls==0);
 assert(screen.onRegistered(apply)==0&&calls==1&&mode==1);
 assert(screen.update(0,1,apply)==0&&calls==1);
 int attempts=0;auto failing=[&](int,int){return ++attempts==1?-5:0;};
 assert(screen.update(0,0,failing)==-5&&screen.applied==1);
 assert(screen.update(0,0,failing)==0&&screen.applied==0&&attempts==2);
 assert(screen.update(1,2,apply)==-22&&screen.desired==0);
 assert(screen.update(0,4,apply)==-22&&screen.desired==0);
 op13fusion::ScreenLifecycle failed;failed.onRegistrationFailed();
 assert(failed.update(0,2,apply)==-19);
 assert(failed.onRegistered(apply)==0&&failed.applied==2);
 std::puts("PASS: genuine initial event retained, latest queued state, registered apply, failed same-state retry, invalid mapping");
}
