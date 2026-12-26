#include "frequency_ordinal.h"
#include <algorithm>
#include <cassert>
#include <iostream>
using namespace schedbridge;

struct FakeBackend final:Backend {
    int next=100,acquired=0,released=0;
    Plan last;
    int acquire(const Plan& p) override {last=p;++acquired;return ++next;}
    bool release(int) override {++released;return true;}
};
static int nativeOpp(int mhz,const std::vector<int>& table) {
    const auto it=std::lower_bound(table.begin(),table.end(),mhz*1000);
    return it==table.end()?table.back():*it;
}
int main() {
    const std::vector<int> big{384000,556800,748800,960000,1152000,1363200,
        1555200,1785600,1996800,2227200,2400000,2745600,2918400,3072000,3321600,3532800};
    const std::vector<int> prime{1017600,1209600,1401600,1689600,1958400,2246400,
        2438400,2649600,2841600,3072000,3283200,3513600,3801600,4089600,4204800,4320000};
    const std::array<int,3> sourceBig{4095,2284,1536},sourcePrime{4095,3628,2784};
    for(int l=1;l<=3;++l) {
        auto p=frequencyOrdinal(0,{1,l,0,0,0,0});
        assert(p.code==Code::Accepted && p.kind==Plan::Lock);
        assert(p.wireDuration==3000 && p.leaseMs==3000);
        assert(p.resources.size()==4 && p.resources[0]==0x40800000 && p.resources[2]==0x40800200);
        assert(nativeOpp(p.resources[1],big)==nativeOpp(sourceBig[l-1],big));
        assert(nativeOpp(p.resources[3],prime)==nativeOpp(sourcePrime[l-1],prime));
        assert(nativeOpp(p.resources[1],big)==kOrdinalBigKHz[l-1]);
        assert(nativeOpp(p.resources[3],prime)==kOrdinalPrimeKHz[l-1]);
    }
    // Highest donor ordinal must NOT accidentally choose prime 4320000 kHz.
    assert(nativeOpp(frequencyOrdinal(100,{1,1}).resources[3],prime)==4204800);
    assert(frequencyOrdinal(1234,{0,0,1,2,0,0}).wireDuration==1234);
    assert(frequencyOrdinal(400,{1,2,2,0,3,0}).code==Code::Accepted);
    // Independent original contract outputs, including reversed domain order.
    for(int level=1;level<=3;++level) {
        const int gpuIndex[]={0,3,6},ddrKHz[]={4761000,4224000,3686000};
        auto gpu=frequencyOrdinal(100,{2,level});
        auto ddr=frequencyOrdinal(100,{3,level});
        assert(gpu.code==Code::Accepted && (gpu.resources==std::vector<int32_t>{0x42804000,gpuIndex[level-1]}));
        assert(ddr.code==Code::Accepted && (ddr.resources==std::vector<int32_t>{0x43498000,ddrKHz[level-1]}));
        auto mixed=frequencyOrdinal(100,{3,level,2,level,1,level});
        assert(mixed.code==Code::Accepted && mixed.resources.size()==8);
        assert(mixed.resources[5]==gpuIndex[level-1] && mixed.resources[7]==ddrKHz[level-1]);
    }
    assert(frequencyOrdinal(100,{1,1,2,2}).code==Code::Accepted);
    // Invalid mixed input must not execute the valid CPU subset.
    assert(frequencyOrdinal(100,{1,1,3,4}).code==Code::Invalid);
    assert(Policy().lock(100,{0x42804000,-1}).code==Code::Invalid);
    assert(Policy().lock(100,{0x42804000,14}).code==Code::Invalid);
    assert(Policy().lock(100,{0x43498000,4761}).code==Code::Invalid);
    assert(Policy().lock(100,{0x43498000,476100000}).code==Code::Invalid);
    assert(frequencyOrdinal(100,{0,0,0,0,0,0}).code==Code::Unsupported);
    assert(frequencyOrdinal(100,{1,0}).code==Code::Unsupported);
    assert(frequencyOrdinal(100,{1,1,1,2}).code==Code::Invalid);
    assert(frequencyOrdinal(100,{1,4}).code==Code::Invalid);
    assert(frequencyOrdinal(100,{1,-1}).code==Code::Invalid);
    assert(frequencyOrdinal(100,{1}).code==Code::Invalid);
    assert(frequencyOrdinal(100,{}).code==Code::Invalid);
    assert(frequencyOrdinal(100,{1,1,0,0,0,0,0,0}).code==Code::Invalid);
    assert(frequencyOrdinal(100,{9,1}).code==Code::Unsupported);
    assert(frequencyOrdinal(-1,{1,1}).code==Code::Invalid);
    assert(frequencyOrdinal(5001,{1,1}).code==Code::Invalid);
    FakeBackend b;int64_t now=1000;
    Engine e(b,[&]{return now;});const Owner o{1000,321};
    assert(e.submit(o,10,0,frequencyOrdinal(0,{1,1,0,0,0,0})).code==Code::Accepted);
    assert(b.last.wireDuration==3000 && e.size()==1);
    assert(e.submit(o,11,10,frequencyOrdinal(1000,{1,2})).code==Code::Accepted);
    assert(b.acquired==2 && b.released==1 && e.size()==1);
    assert(e.release(o,11).code==Code::Released && b.released==2 && e.size()==0);
    assert(e.submit(o,12,0,frequencyOrdinal(0,{1,1})).code==Code::Accepted);
    now+=3001;e.sweep();
    assert(e.size()==0 && b.released==2); // Finite native expiry, no stale release.
    assert(e.submit(o,13,0,frequencyOrdinal(900,{1,3,2,3,3,3})).code==Code::Accepted);
    int count=b.acquired;
    assert(e.submit(o,14,13,frequencyOrdinal(800,{1,1,3,9})).code==Code::Invalid);
    assert(b.acquired==count && e.size()==1);
    assert(e.submit(o,15,13,frequencyOrdinal(500,{2,2,3,2})).code==Code::Accepted);
    assert(e.size()==1 && b.last.resources.size()==4 && b.released==3);
    assert(e.release(o,15).code==Code::Released && e.size()==0 && b.released==4);
    std::cout<<"CPU/GPU/DDR mapping, units, mixed updates, all-or-nothing rejection and release: PASS\n";
}
