#include "cwb_binder_death.h"
#include <android/binder_ibinder.h>
#include <cerrno>
#include <new>
namespace cwb {
namespace {
struct Cookie {uint64_t generation;DeathNotify notify;};
void died(void* p){auto* c=static_cast<Cookie*>(p);c->notify(c->generation);}
void unlinked(void* p){delete static_cast<Cookie*>(p);}
}
int watch_binder_death(void* binder,uint64_t generation,DeathNotify notify,void** out){
 if(!out||!binder||!generation||!notify)return -EINVAL;
 *out=nullptr;
 auto* cookie=new(std::nothrow)Cookie{generation,notify};if(!cookie)return -ENOMEM;
 auto* recipient=AIBinder_DeathRecipient_new(died);
 if(!recipient){delete cookie;return -ENOMEM;}
 AIBinder_DeathRecipient_setOnUnlinked(recipient,unlinked);
 const int rc=AIBinder_linkToDeath(static_cast<AIBinder*>(binder),recipient,cookie);
 if(rc){
  // onUnlinked owns cookie even for link failure; may run after this return.
  AIBinder_DeathRecipient_delete(recipient);return rc;
 }
 *out=recipient;return 0;
}
void unwatch_binder_death(void* recipient){
 if(recipient)AIBinder_DeathRecipient_delete(static_cast<AIBinder_DeathRecipient*>(recipient));
}
}
