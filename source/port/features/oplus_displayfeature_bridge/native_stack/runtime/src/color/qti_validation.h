#pragma once
#include "expert_color.h"
namespace expert {
void prepare_snapshot(Snapshot* b, Caps* c, PaRange* r);
int validate_snapshot(const Snapshot& b,const Caps& c,const PaRange& r);
}
