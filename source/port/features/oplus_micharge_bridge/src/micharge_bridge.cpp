#include "platform_binder_compat.h"
#include "charge_contract.h"
#include "decimal_curve.h"
#include <android/binder_parcel.h>
#include <android/log.h>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>

namespace {
constexpr char kTag[] = "OplusMiCharge";
constexpr char kOplus[] = "vendor.oplus.hardware.charger.ICharger";
constexpr char kOplusService[] = "vendor.oplus.hardware.charger.ICharger/default";
constexpr char kMi[] = "vendor.xiaomi.hardware.micharge.IMiCharge";
constexpr char kMiService[] = "vendor.xiaomi.hardware.micharge.IMiCharge/default";
constexpr binder_flags_t kPrivate = 0x10000000;
std::mutex lock;
AIBinder* backend;
AIBinder_Class* backendClass;
void* create(void*) { return nullptr; }
void destroy(void*) {}
binder_status_t reject(AIBinder*, transaction_code_t, const AParcel*, AParcel*) {
    return STATUS_UNKNOWN_TRANSACTION;
}
bool allocString(void* ctx, int32_t n, char** out) {
    if (n < 0) { static_cast<std::string*>(ctx)->clear(); *out = nullptr; return true; }
    if (n > 1024 * 1024) return false;
    auto& s = *static_cast<std::string*>(ctx);
    s.resize(static_cast<size_t>(n));
    *out = s.data();
    return true;
}
bool readString(const AParcel* p, std::string& s) {
    if (AParcel_readString(p, &s, allocString) != STATUS_OK) return false;
    if (!s.empty() && s.back() == '\0') s.pop_back();
    return true;
}
bool connect() {
    if (backend && AIBinder_isAlive(backend)) return true;
    if (backend) AIBinder_decStrong(backend);
    backend = AServiceManager_checkService(kOplusService);
    if (!backend) return false;
    if (!AIBinder_associateClass(backend, backendClass)) {
        AIBinder_decStrong(backend); backend = nullptr; return false;
    }
    return true;
}
bool transact(int code, int* value, std::string* text, bool config = false) {
    if (!connect()) return false;
    AParcel* in = nullptr; AParcel* out = nullptr;
    auto err = AIBinder_prepareTransaction(backend, &in);
    if (err == STATUS_OK && config) err = AParcel_writeInt32(in, 30);
    if (err == STATUS_OK && config) err = AParcel_writeString(in, "Update", 6);
    if (err == STATUS_OK && config) err = AParcel_writeInt32(in, 1);
    if (err == STATUS_OK) err = AIBinder_transact(backend, code, &in, &out, kPrivate);
    else AParcel_delete(in);
    AStatus* result = nullptr;
    bool ok = err == STATUS_OK && AParcel_readStatusHeader(out, &result) == STATUS_OK
              && AStatus_isOk(result);
    if (ok && text) ok = readString(out, *text);
    if (ok && value) ok = AParcel_readInt32(out, value) == STATUS_OK;
    AStatus_delete(result); AParcel_delete(out);
    return ok;
}
int integer(int code, int fallback = -1) {
    int n; return transact(code, &n, nullptr) ? n : fallback;
}
// Only numeric fields in the HAL's Update object are consumed. No path or
// command supplied by callers is passed through to Oplus.
int jsonNumber(const std::string& s, const char* key) {
    const auto pos = s.find(std::string("\"") + key + "\"");
    if (pos == std::string::npos) return 0;
    auto colon = s.find(':', pos);
    if (colon == std::string::npos) return 0;
    const char* start = s.c_str() + colon + 1;
    while (*start == ' ' || *start == '"') ++start;
    char* end; long value = strtol(start, &end, 10);
    return end == start || value < 0 || value > 100000000 ? 0 : static_cast<int>(value);
}
int watts(int n) { return n >= 1000 ? n / 1000 : std::max(n, 0); }
struct Snapshot { bool available = false, online = false; int quick = 0, power = 0, wireless = 0; };
Snapshot current;
std::chrono::steady_clock::time_point sampled;
Snapshot sample() {
    auto now = std::chrono::steady_clock::now();
    if (current.available && now - sampled < std::chrono::milliseconds(200)) return current;
    Snapshot s;
    int usb = integer(OP_getPsyUsbOnline);
    int ac = integer(OP_getPsyAcOnline);
    int wireless = integer(OP_getWirelessOnline);
    s.wireless = std::max(0, wireless);
    s.available = usb >= 0 || ac >= 0 || wireless >= 0;
    s.online = usb > 0 || ac > 0 || s.wireless > 0;
    std::string raw;
    int profile = 0, fast = 0, icon = 0;
    if (transact(OP_getChgConfig, nullptr, &raw, true)) {
        profile = jsonNumber(raw, "ppsCharging");
        fast = jsonNumber(raw, "fastCharge");
        icon = jsonNumber(raw, "uiIconType");
        s.power = std::max({watts(jsonNumber(raw,"uiPower")),
                           watts(jsonNumber(raw,"cpaPower")),
                           watts(jsonNumber(raw,"ppsChargePower"))});
    } else {
        profile = std::max(0,integer(OP_getBattPPSChgIng));
        fast = std::max(0,integer(OP_getFastCharge));
        s.power = watts(integer(OP_getBattPPSChgPower,0));
    }
    if (s.online) {
        if (profile > 0 || icon >= 3 || (s.power >= 50 && (fast > 0 || icon > 0))) s.quick = 4;
        else if (fast > 0 || icon > 0) s.quick = 2;
        if (s.wireless) {
            s.power = std::max(s.power,watts(integer(OP_getWirelessAdapterPower,0)));
            if (s.power >= 30) s.quick = 4;
            else if (s.power >= 10) s.quick = 2;
        }
    } else s.power = 0;
    s.power = std::min(s.power,300);
    if (s.available && (!current.available || s.quick != current.quick || s.online != current.online || s.power != current.power)) {
        __android_log_print(ANDROID_LOG_INFO,kTag,"online=%d quick=%d max=%dW wireless=%d",
                            s.online,s.quick,s.power,s.wireless);
    }
    current=s; sampled=now; return s;
}
// Oplus getPsyBatteryLevel returns raw SOC (35 on the captured device
// while BatteryService and capacity report 38). It is not a UI SOC base.
int uiCapacity() {
    FILE* file = fopen("/sys/class/power_supply/battery/capacity", "re");
    if (!file) return -1;
    int level = -1;
    const int scanned = fscanf(file, "%d", &level);
    fclose(file);
    return scanned == 1 && level >= 0 && level <= 100 ? level : -1;
}
Decimal decimal;
DecimalCurve decimalCurve;
std::chrono::steady_clock::time_point decimalAt;
Decimal sampleDecimal() {
    auto now = std::chrono::steady_clock::now();
    if (now - decimalAt < std::chrono::milliseconds(150)) return decimal;
    decimalAt=now; decimal={};
    if (!sample().online) { decimalCurve.reset(); return decimal; }
    std::string pair;
    if (!transact(OP_healthd_update_ui_soc_decimal,nullptr,&pair)) {
        decimalCurve.reset(); return decimal;
    }
    int initial=0,end=0;
    char trailing=0;
    std::replace(pair.begin(),pair.end(),',',' ');
    if (sscanf(pair.c_str(),"%d %d %c",&initial,&end,&trailing)!=2) {
        decimalCurve.reset(); return decimal;
    }
    decimal=decimalCurve.sample(initial,end,uiCapacity(),
        std::chrono::duration_cast<std::chrono::milliseconds>(now.time_since_epoch()).count());
    return decimal;
}
binder_status_t ok(AParcel* p) {
    AStatus* s=AStatus_newOk(); auto status=AParcel_writeStatusHeader(p,s); AStatus_delete(s); return status;
}
binder_status_t stringReply(AParcel* p,const std::string& value) {
    auto e=ok(p); return e==STATUS_OK ? AParcel_writeString(p,value.c_str(),value.size()) : e;
}
binder_status_t boolReply(AParcel* p,bool value) {
    auto e=ok(p); return e==STATUS_OK ? AParcel_writeBool(p,value) : e;
}
binder_status_t dispatch(AIBinder*,transaction_code_t code,const AParcel* in,AParcel* out) {
    std::lock_guard<std::mutex> guard(lock);
    if (code==0xffffff) { auto e=ok(out); return e==STATUS_OK?AParcel_writeInt32(out,MI_VERSION):e; }
    if (code==0xfffffe) return stringReply(out,MI_HASH);
    Snapshot s;
    switch (code) {
    case MI_getQuickChargeType: s=sample(); return stringReply(out,s.available?std::to_string(s.quick):"");
    case MI_getChargingPowerMax: s=sample(); return stringReply(out,s.available?std::to_string(s.power):"");
    case MI_getCarChargingType: return stringReply(out,"-1");
    case MI_getSocDecimal: {auto d=sampleDecimal();return stringReply(out,d.digits>=0?std::to_string(d.digits):"");}
    case MI_getSocDecimalRate:{auto d=sampleDecimal();return stringReply(out,d.rate>=0?std::to_string(d.rate):"");}
    case MI_getBatteryCapacity: {int n=uiCapacity();return stringReply(out,n>=0?std::to_string(n):"");}
    case MI_getWirelessChargingStatus: return stringReply(out,std::to_string(sample().wireless));
    case MI_getTxAdapt: return stringReply(out,"0");
    case MI_isWirelessChargingSupported: return boolReply(out,true);
    case MI_isBatteryLifeFunctionSupported:
    case MI_isDPConnected:
    case MI_isUSB32:
    case MI_isWiressFwUpdateSupported: return boolReply(out,false);
    case MI_isFunctionSupported: { std::string key;if(!readString(in,key))return STATUS_BAD_VALUE;return boolReply(out,false); }
    case MI_getMiChargePath:
    case MI_getChargeCommonInfo:
    case MI_getBatteryCommonInfo:
    case MI_getTypeCCommonInfo: {
        std::string key;if(!readString(in,key))return STATUS_BAD_VALUE;
        if(key=="quick_charge_type")return stringReply(out,std::to_string(sample().quick));
        if(key=="charging_power_max")return stringReply(out,std::to_string(sample().power));
        return stringReply(out,"");
    }
    default:
        if (miIsStringGetter(code)) return stringReply(out,"");
        if (miIsSetter(code)) {
            AStatus* status=AStatus_fromExceptionCode(EX_UNSUPPORTED_OPERATION);
            auto e=AParcel_writeStatusHeader(out,status);AStatus_delete(status);return e;
        }
        return STATUS_UNKNOWN_TRANSACTION;
    }
}
}
int main() {
    backendClass=AIBinder_Class_define(kOplus,create,destroy,reject);
    auto* cls=AIBinder_Class_define(kMi,create,destroy,dispatch);
    AIBinder* service=AIBinder_new(cls,nullptr);
    AIBinder_markVintfStability(service);
    ABinderProcess_setThreadPoolMaxThreadCount(4);
    auto status=AServiceManager_addService(service,kMiService);
    if(status!=STATUS_OK){__android_log_print(ANDROID_LOG_ERROR,kTag,"register=%d",status);return 1;}
    __android_log_print(ANDROID_LOG_INFO,kTag,"MiCharge V%d read-only Oplus presentation bridge registered",MI_VERSION);
    ABinderProcess_joinThreadPool();return 0;
}
