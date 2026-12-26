#include <atomic>
#include <string>
#include <vector>
#include <optional>
#include <cstdio>
#include <cstdlib>
struct Resource {int id;std::optional<std::string> value;};
static int current=0;
extern "C" int UahGetPMStatus(int mode){return mode==current;}
extern "C" int uahRuleCtl(int rule,int mode,const std::vector<Resource>&){
    if(rule!=200)return -1;
    if(std::getenv("MODE_FAIL")&&mode==2)return -8;
    current=mode;return 0;
}
