#pragma once
#include "seed_owner.h"
namespace op13_seed {
enum class StockPhase : uint32_t { WaitingRequest, WaitingProfile, Pending,
    Suspended, RequestReturnedUnconfirmed, FailedUnconfirmed };
struct StockStatus {
    StockPhase phase = StockPhase::WaitingRequest;
    int last_error = 0, requested_seed = -1;
    bool kernel_cache_may_differ = false;
    uint64_t attachment = 0, observed_call = 0, request_revision = 0;
};
// A separate minimal request contract matching the stock caller's guarantees:
// no DMA/fence promise and no invented frame-token requirement. A single host
// worker must serialize all methods. Kernel FOD/UIR checks remain authoritative.
// It must be wired to the real active color owner; the diagnostic plugin does
// not create requests or silently take control of a factory writer.
class StockDispatcher {
public:
    int lifecycle(const Lifecycle&);
    // Snapshot observer.latest() at request ingress, before queueing work; the
    // call barrier excludes old observations delivered after the new request.
    int request(const Request&, const Observation& at_request);
    int observe(const Observation&);
    int drive(PanelChannel&);
    StockStatus status() const { return status_; }
private:
    bool permitted() const;
    Lifecycle life_;
    Request desired_;
    Observation latest_;
    StockStatus status_;
    bool requested_ = false, attempted_ = false;
};
} // namespace op13_seed
