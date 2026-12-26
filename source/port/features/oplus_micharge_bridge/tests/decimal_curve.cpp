#include "decimal_curve.h"
#include <cassert>
int main() {
    DecimalCurve curve;
    auto d=curve.sample(3825,3828,38,1000);
    assert(d.digits==25 && d.rate==30);
    // The captured raw/UI SOC mismatch used to discard this valid segment.
    d=curve.sample(3825,3828,35,1000);
    assert(d.digits==-1);
    d=curve.sample(3899,3902,39,2000);
    assert(d.digits==2 && d.rate==30);
    curve.reset();
    assert(curve.sample(3825,3825,38,1000).rate==0);
    assert(curve.sample(3825,3825,38,1500).rate==0);
    assert(curve.sample(3827,3827,38,2000).rate==20);
    curve.reset();
    assert(curve.sample(3827,3827,38,2500).rate==0);
    assert(curve.sample(0,0,38,3000).digits==-1);
    assert(curve.sample(3910,3900,39,3500).digits==-1);
    assert(curve.sample(10000,10000,100,4000).digits==-1);
    assert(curve.sample(3800,3851,38,4500).rate==500);
}
