#pragma once
#include <cerrno>
#include <cstdint>

namespace op13_seed {
// These are observations, never SF frame numbers or panel commit receipts.
enum class Rejection : uint32_t { None, BadAbi, Metadata, Transfer, Intent,
    Gamut, HdrAsset, MissingFactoryAssets, BadFactoryAsset, DuplicateFactoryAsset };
struct Observation {
    uint64_t attachment = 0, call = 0;
    int32_t mode_id = 0, intent = 0, gamut = 0, transfer = 0, seed = -1;
    Rejection rejected = Rejection::BadAbi;
};
struct Identity {
    uint64_t owner = 0, user_generation = 0, display_generation = 0;
    int32_t user = -1, display = -1;
};
inline bool operator==(const Identity& a, const Identity& b) {
    return a.owner == b.owner && a.user_generation == b.user_generation &&
        a.display_generation == b.display_generation && a.user == b.user && a.display == b.display;
}
inline bool valid(const Identity& i) {
    return i.owner && i.user_generation && i.display_generation && i.user >= 0 && i.display == 0;
}
enum class KnownState : uint8_t { Unknown, Inactive, Active };
struct Lifecycle {
    Identity id;
    uint64_t revision = 0; // Owner-worker sequence; never resets on user/display changes.
    KnownState screen_on = KnownState::Unknown, fod = KnownState::Unknown,
        uir = KnownState::Unknown, blocked = KnownState::Unknown;
    bool ready() const {
        return valid(id) && revision && screen_on == KnownState::Active &&
            fod == KnownState::Inactive && uir == KnownState::Inactive && blocked == KnownState::Inactive;
    }
};
struct Request {
    Identity id;
    uint64_t revision = 0, lifecycle = 0;
    int32_t sdr_intent = 0; // 301/302, 303/304, 307/308; no mode26 input.
    bool allow_paired_content = false; // Ordinary WCG SDR pair only; expert stays exact.
};
inline int seedForIntent(int intent) {
    switch (intent) { case 301: case 302: return 101;
        case 303: case 304: return 102; case 307: case 308: return 100; default: return -1; }
}
// A future trusted SF/HWC observer must produce this after matching the actual
// SF selection and the specific STC invocation. No current production producer.
struct FrameMatch {
    Identity id;
    uint64_t lifecycle = 0, request = 0, attachment = 0, stc_call = 0;
    uint64_t sf_generation = 0;
    int32_t selected_intent = 0;
};
struct Ticket {
    Identity id;
    uint64_t operation = 0, lifecycle = 0, request = 0, sf_generation = 0;
    uint64_t attachment = 0, stc_call = 0;
    int32_t seed = -1;
};
inline bool operator==(const Ticket& a, const Ticket& b) {
    return a.id == b.id && a.operation == b.operation && a.lifecycle == b.lifecycle &&
        a.request == b.request && a.sf_generation == b.sf_generation &&
        a.attachment == b.attachment && a.stc_call == b.stc_call && a.seed == b.seed;
}
struct Submission { int status = -ENOSYS; bool dispatched = false; };
class PanelChannel {
public:
    virtual ~PanelChannel() = default;
    virtual Submission submit(int seed) = 0;
};
// Acquiring must serialize the real profile/FOD/UIR/power transitions against
// the ENTIRE synchronous Binder call, without any STC/SF/DFMS lock held by caller.
// Sampling fields/getters or checking a revision twice cannot implement this.
class SynchronizedGate {
public:
    virtual ~SynchronizedGate() = default;
    virtual int acquire(const Ticket&) = 0;
    virtual void release(const Ticket&) = 0;
};
enum class Phase : uint32_t { Disabled, WaitingFrame, Ready, Sending,
    SubmittedUnconfirmed, RecoveryRequired, PanelCommandConfirmed };
struct Status {
    Phase phase = Phase::Disabled;
    int last_error = 0, last_requested_seed = -1, cached_seed = -1;
    bool cache_uncertain = false;
    Ticket last;
};
// Serial worker only. Cross-thread ingress must serialize before calling this.
// No cache getter, forceScreenRefresh, STC produced, or Binder return confirms it.
class Owner {
public:
    int lifecycle(const Lifecycle& next);
    int request(const Request& next);
    void observationInvalidated() { if (status_.phase == Phase::Ready) status_.phase = Phase::WaitingFrame; }
    int match(const Observation&, const FrameMatch&);
    int drive(SynchronizedGate&, PanelChannel&);
    int commandCompleted(const Ticket&, uint64_t command_batch, uint32_t expected_packets,
        uint32_t completed_packets, bool all_dma_completed, int command_error);
    void cachedValueObserved(int value) { status_.cached_seed = value; }
    void revoke(int reason);
    Status status() const { return status_; }
private:
    Lifecycle life_;
    Request wanted_;
    bool has_request_ = false;
    bool has_dispatched_ = false;
    uint64_t operation_ = 0, last_stc_call_ = 0, attachment_ = 0;
    Status status_;
};
constexpr uint32_t kFlickerUiMask = 7, kFlickerNativeMask = 0;
inline int panelModeForUi(int mode) {
    switch (mode) { case 1: return 0; case 0: return 1; case 2: return 2; default: return -1; }
}
} // namespace op13_seed
