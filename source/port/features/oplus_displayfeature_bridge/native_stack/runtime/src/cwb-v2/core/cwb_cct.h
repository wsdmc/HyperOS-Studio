#pragma once
#include "cwb_core.h"
namespace cwb {
struct CctEstimate {double kelvin=-1;int ir_coeff=-1,coefficient_level=-1;};
// Mathematical estimator only. Does not select trusted color, clamp to the
// output interval, assign confidence, hold old CCT, or publish sensor events.
int estimate_cct_v21(const long double rgbc[4],long double ir,int level,CctEstimate*);
struct CctGateInput {
    float lux=0;
    double reference_lux_to_corrected_lux=0,leak_rgb_to_corrected_rgb=0;
    int rgb[3]{};
};
// Direct Main_1_3 checkWhetherPureColor result. Does not calculate the two
// input ratios; these must follow the original caller's vectors.
int accept_cct_v21(const CctGateInput&,bool* accepted,int* segment);
struct CctOutput {float kelvin=-1;int confidence=0;};
// Recovered V2_1 caller: reference=brightness linearities * calibration row3;
// estimate reference lux with regular coefficients (without count policy).
int make_cct_gate_v21(int brightness,const Sample&,const Calibration&,
                     const Result&,CctGateInput*);
class CctHistory {
public:
    void reset(){previous_=-1;}
    float previous()const{return previous_;}
    int choose(bool enabled,double lux,bool gate,double estimate,CctOutput*);
private:float previous_=-1;
};
// Performs the original caller sequence. History changes before lux filtering.
int update_cct_v21(bool enabled,int brightness,const Sample&,const Calibration&,
                   const Result&,CctHistory*,CctOutput*);
}
