#include "seed_stock_dispatcher.h"
namespace op13_seed {
bool StockDispatcher::permitted() const {
    // Unknown FOD/UIR is NOT an invented failure of stock capabilities. The
    // original kernel checks them on each actual setter call. Known active
    // observations are an optional early skip, not a synchronization claim.
    return life_.screen_on != KnownState::Inactive && life_.blocked == KnownState::Inactive &&
        life_.fod != KnownState::Active && life_.uir != KnownState::Active;
}
int StockDispatcher::lifecycle(const Lifecycle& next) {
    if (!valid(next.id) || !next.revision) return -EINVAL;
    if (next.revision <= life_.revision) return -ESTALE;
    life_ = next; requested_ = false; attempted_ = false; latest_ = {};
    status_.phase = StockPhase::WaitingRequest;
    // Do not clear the fact that a previous request could be replayed by kernel.
    return 0;
}
int StockDispatcher::request(const Request& next, const Observation& at_request) {
    if (!valid(next.id) || !next.revision || !at_request.attachment || seedForIntent(next.sdr_intent) < 0) return -EINVAL;
    if (!(next.id == life_.id) || next.lifecycle != life_.revision) return -ESTALE;
    if (requested_ && next.revision <= desired_.revision) return -ESTALE;
    desired_ = next; requested_ = true; attempted_ = false;
    latest_ = at_request;
    // Requires a fresh observation after this request, not yesterday's profile.
    status_.phase = permitted() ? StockPhase::WaitingProfile : StockPhase::Suspended;
    status_.request_revision = next.revision;
    return 0;
}
int StockDispatcher::observe(const Observation& next) {
    if (!next.attachment) {
        latest_ = {}; requested_ = false; status_.phase = StockPhase::WaitingRequest;
        return -ENODEV;
    }
    if (latest_.attachment && latest_.attachment != next.attachment) {
        latest_ = next; requested_ = false; status_.phase = StockPhase::WaitingRequest;
        return -ESTALE;
    }
    // attach() publishes an attachment with call zero before ProcessOps runs.
    // A request accepted during that interval must survive until its first
    // real observation. Only detach or an attachment change revokes ownership.
    if (!next.call) return -EAGAIN;
    if (next.call <= latest_.call) return -ESTALE;
    latest_ = next; status_.attachment = next.attachment; status_.observed_call = next.call;
    if (!requested_) return -EAGAIN;
    if (!permitted()) { status_.phase = StockPhase::Suspended; return -EAGAIN; }
    if (next.rejected != Rejection::None || next.seed != seedForIntent(next.intent) ||
        next.seed != seedForIntent(desired_.sdr_intent) ||
        (!desired_.allow_paired_content && next.intent != desired_.sdr_intent)) {
        if (!attempted_) status_.phase = StockPhase::WaitingProfile;
        return -EAGAIN;
    }
    // Stock caches before its call and doesn't retry even on error. Here an
    // attempt is deduplicated without falsely naming it successfully applied.
    if (attempted_) return 0;
    status_.phase = StockPhase::Pending; return 0;
}
int StockDispatcher::drive(PanelChannel& channel) {
    if (!requested_ || !permitted() || status_.phase != StockPhase::Pending || attempted_) return -EAGAIN;
    attempted_ = true;
    const Submission reply = channel.submit(latest_.seed);
    status_.last_error = reply.status > 0 ? -EPROTO : reply.status;
    if (!reply.dispatched && !status_.last_error) status_.last_error = -EPROTO;
    if (reply.dispatched) {
        status_.kernel_cache_may_differ = true;
        status_.requested_seed = latest_.seed;
    }
    status_.phase = status_.last_error ? StockPhase::FailedUnconfirmed : StockPhase::RequestReturnedUnconfirmed;
    // New explicit revision can progress without fictitious DMA completion.
    // No automatic retry loop after any failure, including pre-dispatch failure.
    return status_.last_error;
}
} // namespace op13_seed
