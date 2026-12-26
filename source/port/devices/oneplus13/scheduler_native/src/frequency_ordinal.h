#pragma once
#include "bridge.h"
#include <array>
#include <set>

namespace schedbridge {
// Xiaomi MispeedMapConfig qcom/618: big=[4095,2284,1536],
// prime=[4095,3628,2784]. Quantized with the real OP13 frequency tables.
// 4095 is ordinary MHz in this QTI handler, NOT an all-maximum sentinel.
// Each MHz value below rounds to the same kernel OPP as that original input.
inline constexpr std::array<int,3> kOrdinalBigMHz{3532,2400,1555};
inline constexpr std::array<int,3> kOrdinalPrimeMHz{4204,3801,2841};
inline constexpr std::array<int,3> kOrdinalBigKHz{3532800,2400000,1555200};
inline constexpr std::array<int,3> kOrdinalPrimeKHz{4204800,3801600,2841600};
// Xiaomi initGpuFreqLevelValueQcom with qcom/618 N=13: indices 0,3,6.
// Original GPU request is min_pwrlevel (not MHz). OP13: 1100/900/660 MHz.
inline constexpr std::array<int,3> kOrdinalGpuPowerlevel{0,3,6};
// No Xiaomi DDR device override: initDdrFreqLevelValue selects the three
// highest available DDR entries; OP13 bus_dcvs and QTI both consume kHz.
inline constexpr std::array<int,3> kOrdinalDdrKHz{4761000,4224000,3686000};

inline Plan frequencyOrdinal(int duration,const std::vector<int32_t>& pairs) {
    auto rejected=[](Code c,const char* reason) {
        Plan p;p.code=c;p.reason=reason;return p;
    };
    // Contract reconstructed from parseBoostsListToFreqVec, not APK identity.
    if(pairs.empty() || pairs.size()>6 || pairs.size()%2)
        return rejected(Code::Invalid,"ordinal expects up to three hardware/level pairs");
    std::array<int,3> levels{};
    std::set<int> seen;
    for(size_t i=0;i<pairs.size();i+=2) {
        const int hardware=pairs[i],level=pairs[i+1];
        // PerfBoostPolicy allocates six ints and leaves unused pairs zeroed.
        if(hardware==0 && level==0)continue;
        if(hardware<1 || hardware>3)
            return rejected(Code::Unsupported,"unknown ordinal hardware type");
        if(!seen.insert(hardware).second)
            return rejected(Code::Invalid,"duplicate ordinal hardware type");
        if(level<0 || level>3)
            return rejected(Code::Invalid,"ordinal level must be 0..3");
        // Native parser skips level 0. Preserve disabled GPU/DDR pairs as well.
        if(level==0)continue;
        levels[hardware-1]=level;
    }
    if(levels==std::array<int,3>{})return rejected(Code::Unsupported,"no active frequency ordinal request");
    // PerfBoostPolicy scene handles are explicitly released on exit and its
    // timeout handler releases them after 3000 ms. The native finite timeout
    // also prevents a leaked floor after a bridge/client crash. Other finite
    // requests retain their caller-supplied duration and normal Engine checks.
    const int ms=duration==0?3000:duration;
    std::vector<int32_t> resources;
    if(levels[0])resources.insert(resources.end(),{0x40800000,kOrdinalBigMHz[levels[0]-1],
                                                   0x40800200,kOrdinalPrimeMHz[levels[0]-1]});
    if(levels[1])resources.insert(resources.end(),{0x42804000,kOrdinalGpuPowerlevel[levels[1]-1]});
    if(levels[2])resources.insert(resources.end(),{0x43498000,kOrdinalDdrKHz[levels[2]-1]});
    auto p=Policy().lock(ms,resources);
    if(p.code==Code::Accepted)
        p.reason="SoC618 CPU/GPU/DDR ordinal; OP13 OPPs and units; zero duration bounded to scene cleanup";
    return p;
}
}
