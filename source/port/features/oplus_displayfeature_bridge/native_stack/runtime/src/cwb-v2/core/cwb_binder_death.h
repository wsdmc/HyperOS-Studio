#pragma once
#include <stdint.h>
namespace cwb {
using DeathNotify=void(*)(uint64_t);
// API33 onUnlinked owns cookie destruction, including failed link operations.
// Callback never points into a Client/Worker object. Owner supplies a generation
// and a function that rejects obsolete generations.
int watch_binder_death(void* binder,uint64_t generation,DeathNotify,void** recipient);
void unwatch_binder_death(void* recipient);
}
