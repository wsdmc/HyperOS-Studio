#pragma once
#include <string>
// Explicit saving takes precedence over a retained performance preference.
inline int resolveMode(int lowPower,int miSave,const std::string& mode) {
    if(lowPower==1 || miSave==1 || mode=="ultimate" || mode=="ultimate_extra")return 1;
    if(mode=="performance")return 2;
    if(mode=="enhance" || mode=="normal" || mode=="disable" || mode=="sleep")return 0;
    return -1;
}
