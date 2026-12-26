#include "stc_wire.h"
#include <cerrno>
namespace stcfix {
int dispatch_wire(Control* c,const WireRequest& in,WireReply* out) {
    if(!c||!out)return -EINVAL;
    *out={};int rc=0;
    if(in.magic!=kWireMagic)return -EPROTO;
    if(in.operation==2) {
        if(in.active!=0&&in.active!=1)return -EINVAL;
        Values v;for(unsigned i=0;i<9;++i)v.v[i]=in.values[i];
        rc=c->request(in.epoch,in.generation,in.active,v);
    } else if(in.operation!=1)return -ENOSYS;
    const auto s=c->status();out->result=rc;out->epoch=s.epoch;
    out->requested=s.requested;out->produced=s.produced;out->error=s.last_error;
    out->changed=s.changed;
    out->flags=(s.initialized?1:0)|(s.active?2:0)|(s.dirty?4:0)|(s.calibration?8:0);
    return 0;
}
int decode_wire(const WireReply& in,Status* out) {
    if(!out)return -EINVAL;
    *out={};
    if(in.magic!=kWireMagic||in.reserved||(in.flags&~15)||(in.changed&~7)||!in.epoch||
       in.result>0||in.error>0||in.produced>in.requested)return -EPROTO;
    *out={in.epoch,in.requested,in.produced,in.error,in.changed,
          bool(in.flags&1),bool(in.flags&2),bool(in.flags&4),bool(in.flags&8)};
    return in.result;
}
}
