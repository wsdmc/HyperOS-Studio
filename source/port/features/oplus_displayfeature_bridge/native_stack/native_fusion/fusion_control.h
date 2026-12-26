#pragma once
#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <limits>
#include <utility>
#include <vector>

namespace op13fusion {
// The caller serializes each control operation. Hardware callbacks are not
// called while holding any shared table mutex.
class Controls {
 struct Config { void* client; int64_t period,timeout; };
 std::vector<void*> clients;
 std::vector<void*> suspended;
 std::vector<Config> configs;
 bool appliedEnabled=false;
 int64_t appliedPeriod=-1,appliedTimeout=-1;
 std::vector<void*> pendingRemoval;
 void finishRemovals(){
  for(void* client:pendingRemoval)configs.erase(std::remove_if(configs.begin(),configs.end(),[client](const Config& c){return c.client==client;}),configs.end());
  pendingRemoval.clear();
 }
 Config forClient(void* client) const {
  for(const auto& c:configs)if(c.client==client)return c;
  return {client,200000000LL,0};
 }
 bool effective(void* client)const{return std::find(suspended.begin(),suspended.end(),client)==suspended.end();}
 bool wanted()const{for(void* client:clients)if(effective(client))return true;return false;}
 std::pair<int64_t,int64_t> aggregate() const {
  int64_t p=std::numeric_limits<int64_t>::max(),t=p;
  for(void* client:clients){if(!effective(client))continue;auto c=forClient(client);p=std::min(p,c.period);t=std::min(t,c.timeout);}
  if(p==std::numeric_limits<int64_t>::max())p=200000000LL;
  if(t==std::numeric_limits<int64_t>::max())t=0;
  return {p,t};
 }
 template<class Batch> int applyBatch(std::pair<int64_t,int64_t> config,Batch hardware){
  if(config.first==appliedPeriod&&config.second==appliedTimeout)return 0;
  const int rc=hardware(config.first,config.second);
  if(!rc){appliedPeriod=config.first;appliedTimeout=config.second;}
  return rc;
 }
public:
 size_t count() const{return clients.size();}
 bool enabled() const{return appliedEnabled;}
 void forget(void* client){
  clients.erase(std::remove(clients.begin(),clients.end(),client),clients.end());
  suspended.erase(std::remove(suspended.begin(),suspended.end(),client),suspended.end());
  configs.erase(std::remove_if(configs.begin(),configs.end(),[&](const Config& c){return c.client==client;}),configs.end());
  pendingRemoval.erase(std::remove(pendingRemoval.begin(),pendingRemoval.end(),client),pendingRemoval.end());
 }
 template<class Batch,class Activate> int destroy(void* client,Batch batch,Activate activate){
  // Object retirement discards desired state even if hardware rejects a
  // transition. Successful applied state remains truthful and reconcile retries.
  forget(client);return reconcile(batch,activate);
 }
 template<class Batch,class Activate> int activate(void* client,bool on,Batch batch,Activate activate){
  auto it=std::find(clients.begin(),clients.end(),client);
  if(on){if(it==clients.end()){if(clients.size()>=128)return -ENOSPC;clients.push_back(client);}pendingRemoval.erase(std::remove(pendingRemoval.begin(),pendingRemoval.end(),client),pendingRemoval.end());}
  else {if(it!=clients.end())clients.erase(it);suspended.erase(std::remove(suspended.begin(),suspended.end(),client),suspended.end());if(std::find(pendingRemoval.begin(),pendingRemoval.end(),client)==pendingRemoval.end()){if(pendingRemoval.size()>=128)return -ENOSPC;pendingRemoval.push_back(client);}}
  return reconcile(batch,activate);
 }
 template<class Batch,class Activate> int reconcile(Batch batch,Activate activate){
  const bool enabledWanted=wanted();
  if(enabledWanted){const int rc=applyBatch(aggregate(),batch);if(rc)return rc;}
  if(enabledWanted!=appliedEnabled){const int rc=activate(enabledWanted);if(rc)return rc;appliedEnabled=enabledWanted;if(!enabledWanted)appliedPeriod=appliedTimeout=-1;}
  finishRemovals();
  return 0;
 }
 void setSuspended(void* client,bool disabled){
  auto it=std::find(suspended.begin(),suspended.end(),client);
  if(disabled&&it==suspended.end()){if(suspended.size()<128)suspended.push_back(client);}
  else if(!disabled&&it!=suspended.end())suspended.erase(it);
 }
 template<class Batch,class Activate> int suspend(void* client,bool disabled,Batch batch,Activate activate){
  if(std::find(clients.begin(),clients.end(),client)==clients.end())return reconcile(batch,activate);
  setSuspended(client,disabled);return reconcile(batch,activate);
 }
 template<class Batch> int batch(void* client,int64_t period,int64_t timeout,Batch hardware){
  if(period<=0)period=200000000LL;
  auto it=std::find_if(configs.begin(),configs.end(),[client](const Config& c){return c.client==client;});
  if(it==configs.end()){if(configs.size()>=128)return -ENOSPC;configs.push_back({client,period,timeout});}
  else *it={client,period,timeout};
  const bool active=std::find(clients.begin(),clients.end(),client)!=clients.end()&&effective(client);
  if(!clients.empty()&&!active)return 0;
  return applyBatch(wanted()?aggregate():std::make_pair(period,timeout),hardware);
 }
};
}
