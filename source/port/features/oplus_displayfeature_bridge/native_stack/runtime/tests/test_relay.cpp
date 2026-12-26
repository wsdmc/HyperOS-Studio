#include "color_relay_v2.h"
#include "color_receiver_v2.h"
#include "toolbox_control.h"
#include "publication.h"
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <atomic>
using namespace colorv2;
static int checks=0;static std::atomic<int> refreshes{0};
#define CHECK(x) do{++checks;if(!(x)){std::fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x);std::abort();}}while(0)
static int refresh(){++refreshes;return 0;}
int main(){
 stcfix::Control expert;toolbox::Control toolbox;CHECK(expert.attach(9911)==0);CHECK(toolbox.attach(9911)==0);
 Receiver receiver(expert,toolbox);Server stc;CHECK(stc.start(&receiver,Role::Stc)==0);
 Relay relay(5511,refresh);Request r;Reply out;
 auto call=[&](uint64_t ticket,Request q,int expected=0){CHECK(relay.call(ticket,q,&out)==0);CHECK(validate_reply(out)==0);CHECK(out.result==expected);return out;};
 auto hello=call(1,r);CHECK((hello.flags&0xe0)==0x20);CHECK((hello.capabilities&0x700)==0x400);
 r.operation=Begin;r.epoch=5511;r.ticket=1;r.session=1;r.user=10;call(1,r);CHECK(toolbox.status().selection.game==0);
 Request p=r;p.operation=Policy;p.policy_revision=1;p.policy_known=1;p.policy_blocked=0;p.values[0]=1;p.values[1]=0;call(1,p);
 CHECK(relay.toolbox_request(19,1)==0);CHECK(toolbox.status().selection.game==1);CHECK(toolbox.status().hard_known&&!toolbox.status().hard_blocked);
 Request h;h.session=1;h.user=10;auto active=call(1,h);CHECK((active.flags&0xe0)==0x60);
 CHECK(relay.toolbox_request(27,4)==0);CHECK(toolbox.status().selection.game==1&&toolbox.status().selection.video==4);
 CHECK(relay.toolbox_request(27,99)==-EOPNOTSUPP);CHECK(toolbox.status().selection.game==1&&toolbox.status().selection.video==0);
 CHECK(relay.toolbox_request(19,4)==0);CHECK(toolbox.status().selection.game==4);
 CHECK(relay.toolbox_request(19,-1)==-EOPNOTSUPP);CHECK(toolbox.status().selection.game==0);
 CHECK(relay.toolbox_request(27,1)==0);
 p.policy_revision=2;p.policy_blocked=1;p.values[0]=1;p.values[1]=0;call(1,p);
 CHECK(toolbox.status().selection.video==1&&!toolbox.status().hard_blocked);
 p.policy_revision=3;p.values[1]=1;call(1,p);CHECK(toolbox.status().hard_blocked);
 auto before=toolbox.status();auto inspect=relay.snapshot();auto after=toolbox.status();
 CHECK(inspect.session==before.owner&&inspect.revision==before.revision&&inspect.user==0&&(inspect.policy_revision>>32)==1);
 CHECK(inspect.flags&4);CHECK(before.generation==after.generation&&before.owner==after.owner);
 Request forbidden;forbidden.operation=ToolboxReplace;call(1,forbidden,-EPERM);forbidden.operation=ToolboxInspect;call(1,forbidden,-EPERM);
 relay.disconnected(1);CHECK(!toolbox.status().hard_known&&toolbox.status().selection.video==1);
 r.ticket=2;r.session=1;r.user=10;call(2,r);CHECK(toolbox.status().selection.video==1);
 call(2,r);CHECK(toolbox.status().selection.video==1); // same Begin is idempotent
 r.ticket=3;r.user=11;call(3,r);CHECK(!toolbox.status().selection.game&&!toolbox.status().selection.video&&!toolbox.status().hard_known);
 CHECK(relay.toolbox_request(19,2)==0);CHECK(toolbox.status().selection.game==2&&!toolbox.status().selection.video);
 CHECK(relay.toolbox_request(19,0)==0);CHECK(!toolbox.status().selection.game);
 relay.disconnected(3);stc.stop();auto missing=relay.snapshot();CHECK(!missing.epoch);
 CHECK(refreshes>0);std::printf("PASS actual Relay/socket/toolbox transitions checks=%d\n",checks);
}
