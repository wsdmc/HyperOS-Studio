#include "color_wire_v2.h"
#include <cerrno>
namespace colorv2 {
int validate_header(const Request& r) {
    if(r.magic!=kMagic||r.version!=kVersion||r.size!=sizeof(r)||r.reserved)return -EPROTO;
    if(r.operation<Hello||r.operation>ToolboxInspect)return -ENOSYS;
    return 0;
}
int validate_reply(const Reply& r) {
    if(r.magic!=kMagic||r.version!=kVersion||r.size!=sizeof(r)||r.reserved||r.result>0||r.error>0||
       !r.epoch||!r.ticket||r.epoch>INT64_MAX||r.ticket>INT64_MAX||r.session>INT64_MAX||r.revision>INT64_MAX||
       r.policy_revision>INT64_MAX||r.generation>INT64_MAX||r.produced>r.generation||(r.flags&~255U)||(r.changed&~15U))return -EPROTO;
    return 0;
}
}
