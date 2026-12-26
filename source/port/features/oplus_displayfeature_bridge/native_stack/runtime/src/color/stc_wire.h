#pragma once
#include "stc_control.h"
#include <cstddef>
namespace stcfix {
constexpr uint32_t kWireMagic=0x31435453;
constexpr char kSocketName[]="op13.stc.candidate.v1";
struct WireRequest {
    uint32_t magic=kWireMagic,operation=1;
    uint64_t epoch=0,generation=0;
    int32_t active=0;
    int32_t values[9]{};
};
struct WireReply {
    uint32_t magic=kWireMagic;int32_t result=0;
    uint64_t epoch=0,requested=0,produced=0;
    int32_t error=0;uint32_t changed=0,flags=0,reserved=0;
};
static_assert(sizeof(WireRequest)==64 && offsetof(WireRequest,values)==28);
static_assert(sizeof(WireReply)==48 && offsetof(WireReply,flags)==40);
int dispatch_wire(Control*,const WireRequest&,WireReply*);
int decode_wire(const WireReply&,Status*);
}
