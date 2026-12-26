#pragma once
#include <algorithm>
#include <cstdint>
#include <vector>
namespace op13fusion {
// Caller protects this table with lifecycleLock. Keys are never dereferenced.
class ClientLifecycle {
 struct Identity{void* client;uint64_t generation;bool live;};
 std::vector<Identity> identities;
 uint64_t nextGeneration{};
public:
 struct Event{void* device;void* client;uint64_t generation;bool destroy;unsigned attempts{};};
 std::vector<Event> events;
 bool touch(void* client,bool* reused=nullptr){
  if(reused)*reused=false;
  auto it=std::find_if(identities.begin(),identities.end(),[&](const Identity& i){return i.client==client;});
  if(it!=identities.end()){if(!it->live){it->generation=++nextGeneration;it->live=true;if(reused)*reused=true;}return true;}
  if(identities.size()>=128)return false;
  identities.push_back({client,++nextGeneration,true});return true;
 }
 void retire(void* client){
  identities.erase(std::remove_if(identities.begin(),identities.end(),[&](const Identity& i){return i.client==client;}),identities.end());
 }
 bool queue(void* device,void* client,bool destroy){
  auto it=std::find_if(identities.begin(),identities.end(),[&](const Identity& i){return i.client==client;});
  if(it==identities.end())return false;
  if(destroy)it->live=false;
  const uint64_t generation=it->generation;
  auto pending=std::find_if(events.begin(),events.end(),[&](const Event& e){return e.client==client&&e.generation==generation;});
  if(pending!=events.end()){pending->destroy=pending->destroy||destroy;return true;}
  // Remove already invalid events before accepting this bounded identity set.
  events.erase(std::remove_if(events.begin(),events.end(),[&](const Event& e){return !valid(e);}),events.end());
  events.push_back({device,client,generation,destroy});return true;
 }
 bool valid(const Event& event)const{
  return std::any_of(identities.begin(),identities.end(),[&](const Identity& i){return i.client==event.client&&i.generation==event.generation&&(event.destroy||i.live);});
 }
 bool take(Event& event){if(events.empty())return false;event=events.front();events.erase(events.begin());return true;}
 bool retry(Event event){if(!valid(event)||event.attempts>=2)return false;++event.attempts;events.push_back(event);return true;}
 void retire(const Event& event){if(valid(event)&&event.destroy)retire(event.client);}
};
}
