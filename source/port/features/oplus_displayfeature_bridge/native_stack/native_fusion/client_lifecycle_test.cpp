#include "client_lifecycle.h"
#include <cassert>
#include <cstdio>
int main(){
 op13fusion::ClientLifecycle table;void* a=reinterpret_cast<void*>(1);void* device=reinterpret_cast<void*>(999);
 assert(!table.queue(device,a,false));assert(table.touch(a));
 assert(table.queue(device,a,false));assert(table.queue(device,a,false)&&table.events.size()==1);
 op13fusion::ClientLifecycle::Event event{};assert(table.take(event)&&table.valid(event));
 assert(table.queue(device,a,true));assert(table.take(event)&&table.valid(event)&&event.destroy);
 bool reused=false;assert(table.touch(a,&reused)&&reused&&!table.valid(event)); // Reused identity cannot receive stale destroy.
 assert(table.queue(device,a,true));assert(table.take(event));table.retire(event);assert(!table.valid(event));
 for(uintptr_t i=1;i<=128;++i)assert(table.touch(reinterpret_cast<void*>(i)));
 assert(!table.touch(reinterpret_cast<void*>(129)));
 table.retire(reinterpret_cast<void*>(1));assert(table.touch(reinterpret_cast<void*>(129)));
 op13fusion::ClientLifecycle retries;assert(retries.touch(a));assert(retries.queue(device,a,true));assert(retries.take(event));
 assert(retries.retry(event)&&retries.take(event)&&event.attempts==1);
 assert(retries.retry(event)&&retries.take(event)&&event.attempts==2);
 assert(!retries.retry(event));retries.retire(event);assert(!retries.valid(event));
 std::puts("PASS: bounded client identities, policy coalescing, destroyed pointer generation fencing, retirement");
}
