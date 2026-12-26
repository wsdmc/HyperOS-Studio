#include "cwb_sensor_feature.h"
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <errno.h>
#include <pthread.h>
#include <string.h>

extern "C" AIBinder* AServiceManager_checkService(const char*);
extern "C" AIBinder* AServiceManager_waitForService(const char*);
namespace cwb {
namespace {
constexpr char kDescriptor[] = "vendor.oplus.hardware.oplusSensor.ISensorFeature";
constexpr char kInstance[] = "vendor.oplus.hardware.oplusSensor.ISensorFeature/default";
constexpr char kNode[] = "ssc_screenshot_info";
pthread_mutex_t class_mutex = PTHREAD_MUTEX_INITIALIZER;
const AIBinder_Class* sensor_class = nullptr;
void* on_create(void*) { return nullptr; }
void on_destroy(void*) {}
binder_status_t on_transact(AIBinder*, transaction_code_t, const AParcel*, AParcel*) {
    return STATUS_UNKNOWN_TRANSACTION;
}
struct Transaction {
    AParcel* in = nullptr;
    AParcel* out = nullptr;
    AStatus* status = nullptr;
    ~Transaction() { AStatus_delete(status); AParcel_delete(out); AParcel_delete(in); }
    int run(AIBinder* binder, int code) {
        int rc = AIBinder_transact(binder, code, &in, &out, 0x10000000U);
        if (rc) return rc;
        rc = AParcel_readStatusHeader(out, &status);
        if (rc) return rc;
        if (!status) return -EPROTO;
        return AStatus_isOk(status) ? 0 : -EIO;
    }
};
struct ReplyBuffer {
    char text[kCalibrationTextCapacity]{};
    size_t length = 0;
    bool supplied = false;
};
bool allocate_reply(void* opaque, int32_t length, char** buffer) {
    auto* reply = static_cast<ReplyBuffer*>(opaque);
    *buffer = nullptr;
    if (reply->supplied || length <= 0 ||
        static_cast<size_t>(length) > sizeof(reply->text)) return false;
    reply->supplied = true;
    reply->length = static_cast<size_t>(length) - 1; // NDK length includes NUL.
    *buffer = reply->text;
    return true;
}
}

SensorFeatureClient::~SensorFeatureClient() { disconnect(); }
void SensorFeatureClient::disconnect() {
    unwatch_binder_death(death_);death_=nullptr;
    if (binder_) AIBinder_decStrong(static_cast<AIBinder*>(binder_));
    binder_ = nullptr;
}
int SensorFeatureClient::connect() {
    if (binder_) return 0;
    AIBinder* binder = AServiceManager_checkService(kInstance);
    // The stock service is lazy (disabled + oneshot + interface aidl).
    // checkService alone never requests its startup. This wait is confined to
    // the retained sampling worker: Java/FMQ/callbacks never join it while
    // result is EINPROGRESS. The NDK has no cancellable/timed equivalent;
    // cancellation fences its eventual return before capture/feedback.
    if (!binder) binder = AServiceManager_waitForService(kInstance);
    if (!binder) return -ENODEV;
    pthread_mutex_lock(&class_mutex);
    if (!sensor_class) sensor_class = AIBinder_Class_define(
        kDescriptor, on_create, on_destroy, on_transact);
    const AIBinder_Class* cls = sensor_class;
    pthread_mutex_unlock(&class_mutex);
    int rc = !cls ? -ENOMEM : !AIBinder_associateClass(binder, cls) ? -EPROTO : 0;
    Transaction tx;
    if (!rc) rc = AIBinder_prepareTransaction(binder, &tx.in);
    if (!rc) rc = tx.run(binder, 16777215);
    int32_t version = -1;
    if (!rc) rc = AParcel_readInt32(tx.out, &version);
    if (!rc && version != 1) rc = -EPROTONOSUPPORT;
    if (rc) { AIBinder_decStrong(binder); return rc; }
    if(death_notify_){
        rc=watch_binder_death(binder,death_generation_,death_notify_,&death_);
        if(rc){AIBinder_decStrong(binder);return rc;}
    }
    binder_ = binder;
    return 0;
}
int SensorFeatureClient::read_calibration(Calibration* out) {
    if (!out) return -EINVAL;
    *out = Calibration{};
    int rc = connect();
    if (rc) return rc;
    auto* binder = static_cast<AIBinder*>(binder_);
    Transaction tx;
    rc = AIBinder_prepareTransaction(binder, &tx.in);
    if (!rc) rc = AParcel_writeInt32(tx.in, 0x1fa267e);
    if (!rc) rc = tx.run(binder, 2);
    if (rc) { if (rc == STATUS_DEAD_OBJECT) disconnect(); return rc; }
    ReplyBuffer reply;
    rc = AParcel_readString(tx.out, &reply, allocate_reply);
    if (rc) return rc;
    if (!reply.supplied || reply.text[reply.length] != '\0') return -EPROTO;
    return parse_calibration_reply(reply.text, reply.length, out);
}
int SensorFeatureClient::send_screenshot(const Sample& sample, uint16_t sequence) {
    char text[64];
    size_t length = 0;
    int rc = format_screenshot_feedback(sample, sequence, text, sizeof(text), &length);
    if (rc) return rc;
    rc = connect();
    if (rc) return rc;
    auto* binder = static_cast<AIBinder*>(binder_);
    Transaction tx;
    rc = AIBinder_prepareTransaction(binder, &tx.in);
    if (!rc) rc = AParcel_writeString(tx.in, kNode, sizeof(kNode) - 1);
    if (!rc) rc = AParcel_writeString(tx.in, text, static_cast<int32_t>(length));
    if (!rc) rc = tx.run(binder, 8);
    if (rc) { if (rc == STATUS_DEAD_OBJECT) disconnect(); return rc; }
    int32_t written = -1;
    rc = AParcel_readInt32(tx.out, &written);
    return rc ? rc : check_screenshot_write_count(written, length);
}
}
