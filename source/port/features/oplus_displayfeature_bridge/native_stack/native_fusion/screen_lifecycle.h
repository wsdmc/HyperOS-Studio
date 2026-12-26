#pragma once
namespace op13fusion {
struct ScreenLifecycle {
 bool registered{},registrationFailed{};
 int desired{-1},applied{-1};
 template<class Apply> int update(int panel,int state,Apply apply){
  if(panel!=0||state<0||state>3)return -22;
  desired=state;
  if(registrationFailed&&!registered)return -19;
  if(!registered)return 0; // Accepted genuine state; retained until registration.
  if(applied==state)return 0;
  int result=apply(panel,state);if(result==0)applied=state;return result;
 }
 template<class Apply> int onRegistered(Apply apply){
  registered=true;
  registrationFailed=false;
  return desired<0?0:update(0,desired,apply);
 }
 void onRegistrationFailed(){registrationFailed=true;}
};
}
