#include "stc_observer.h"
#include <sys/eventfd.h>
#include <unistd.h>
#include <limits>
namespace op13_seed {
using namespace snapdragoncolor;
Observation inspect(uint64_t attachment, uint64_t call, const ModeRenderInputParams& in,
                    const HwConfigOutputParams& out) {
    Observation o; o.attachment = attachment; o.call = call;
    if (!attachment || !call || in.version != sizeof(in) || out.version != sizeof(out)) return o;
    const auto& mode = in.color_mode;
    o.mode_id = in.mode_id; o.intent = mode.intent; o.gamut = mode.gamut; o.transfer = mode.gamma;
    auto reject = [&](Rejection why) { o.rejected = why; return o; };
    if (in.valid_meta_data) return reject(Rejection::Metadata);
    if (mode.gamma != Transfer_sRGB) return reject(Rejection::Transfer);
    o.seed = seedForIntent(o.intent);
    if (o.seed < 0) return reject(Rejection::Intent);
    const auto expected = (o.intent % 2) ? ColorPrimaries_BT709_5 : ColorPrimaries_DCIP3;
    if (mode.gamut != expected) return reject(Rejection::Gamut);
    for (const auto& name : in.hw_assets_for_mode)
        if (name == "PostBlendHdrBlob") return reject(Rejection::HdrAsset);
    for (const auto& name : mode.hw_assets)
        if (name == "PostBlendHdrBlob") return reject(Rejection::HdrAsset);
    unsigned pcc = 0, pa = 0, gc = 0;
    for (const auto& asset : out.payload) {
        if (asset.hw_asset == "PostBlendHdrBlob") return reject(Rejection::HdrAsset);
        if (asset.version != sizeof(asset) || !asset.hw_payload || !asset.hw_payload_len)
            return reject(Rejection::BadFactoryAsset);
        if (asset.hw_asset == "PostBlendPCC") ++pcc;
        if (asset.hw_asset == "PostBlendPa") ++pa;
        if (asset.hw_asset == "PostBlendGC") ++gc;
    }
    if (pcc > 1 || pa > 1 || gc > 1) return reject(Rejection::DuplicateFactoryAsset);
    if (pcc != 1 || pa != 1 || gc != 1) return reject(Rejection::MissingFactoryAssets);
    // These names and envelope checks establish presence, not calibration identity.
    // A trusted SF/frame provider still must bind the actual factory profile.
    return reject(Rejection::None);
}
StcObserver::StcObserver() : fd_(eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC)) {}
StcObserver::~StcObserver() { if (fd_ >= 0) close(fd_); }
void StcObserver::notify() {
    if (fd_ < 0) return;
    uint64_t one = 1;
    ssize_t result;
    do { result = write(fd_, &one, sizeof(one)); } while (result < 0 && errno == EINTR);
    // EAGAIN means a wakeup is already pending; no count represents a frame.
}
void StcObserver::attach(uint64_t attachment) {
    { std::lock_guard<std::mutex> lock(mutex_); attachment_ = attachment; call_ = 0;
      latest_ = {}; latest_.attachment = attachment; }
    notify();
}
void StcObserver::detach() { attach(0); }
void StcObserver::publish(const ModeRenderInputParams& in, const HwConfigOutputParams& out) {
    // No worker, Binder or panel call while holding this short mailbox lock.
    { std::lock_guard<std::mutex> lock(mutex_);
      if (!attachment_ || call_ == std::numeric_limits<uint64_t>::max()) {
          latest_ = {}; attachment_ = 0;
      } else latest_ = inspect(attachment_, ++call_, in, out); }
    notify();
}
Observation StcObserver::latest() { std::lock_guard<std::mutex> lock(mutex_); return latest_; }
void StcObserver::drainNotification() {
    if (fd_ < 0) return;
    uint64_t ignored;
    ssize_t result;
    do { result = read(fd_, &ignored, sizeof(ignored)); } while (result < 0 && errno == EINTR);
}
StcObserver& observer() { static auto* value = new StcObserver; return *value; }
} // namespace op13_seed
