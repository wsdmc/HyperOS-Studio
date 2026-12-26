#include "pulse_request.h"
#include <cassert>
#include <iostream>
int main(int argc,char**) {
    flickerv3::Requests r;int calls=0,mode=-1,error=0;unsigned checks=0;
    auto setter=[&](int display,int feature,int value){assert(display==0&&feature==201);++calls;mode=value;return error;};
    if(argc>1){int value;while(std::cin>>value){const int rc=r.submit(0,value,flickerv3::kCookie,setter);
        std::cout<<rc<<' '<<mode<<' '<<calls<<std::endl;}return 0;}
    for(int ui:{1,0,2}){++checks;assert(!r.submit(0,ui,flickerv3::kCookie,setter));++checks;assert(mode==flickerv3::panelMode(ui));}
    ++checks;assert(r.submit(1,1,flickerv3::kCookie,setter)==-EOPNOTSUPP);
    ++checks;assert(r.submit(0,3,flickerv3::kCookie,setter)==-EINVAL);
    ++checks;assert(r.submit(0,1,0,setter)==-EINVAL);++checks;assert(calls==3);
    error=-EPIPE;++checks;assert(r.submit(0,2,flickerv3::kCookie,setter)==-EPIPE);
    error=0;++checks;assert(!r.submit(0,0,flickerv3::kCookie,setter));
    ++checks;assert(calls==5&&r.status().requests==5&&r.status().panel==1);
    error=7;++checks;assert(r.submit(0,1,flickerv3::kCookie,setter)==-EPROTO);
    std::cout<<"PASS "<<checks<<" Panel201 request protocol checks; no DMA/frame prerequisite\n";
}
