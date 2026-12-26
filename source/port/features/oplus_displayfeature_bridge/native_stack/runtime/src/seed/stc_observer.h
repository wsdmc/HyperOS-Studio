#pragma once
#include "seed_owner.h"
#include "stc_abi.h"
#include <mutex>
namespace op13_seed {
// This examines the original factory output in the SAME ProcessOps invocation.
// Profile/assets are only CPU-side input evidence, not a DRM frame receipt.
Observation inspect(uint64_t attachment, uint64_t call,
    const snapdragoncolor::ModeRenderInputParams&, const snapdragoncolor::HwConfigOutputParams&);
class StcObserver {
public:
    StcObserver();
    ~StcObserver();
    void attach(uint64_t attachment);
    void detach();
    void publish(const snapdragoncolor::ModeRenderInputParams&, const snapdragoncolor::HwConfigOutputParams&);
    Observation latest();
    int eventFd() const { return fd_; } // Borrowed nonblocking fd, never a frame fence.
    void drainNotification();
private:
    std::mutex mutex_;
    Observation latest_;
    uint64_t attachment_ = 0, call_ = 0;
    int fd_ = -1;
    void notify();
};
StcObserver& observer();
} // namespace op13_seed
