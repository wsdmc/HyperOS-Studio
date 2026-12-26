#pragma once

#include "gaze.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <optional>

namespace mio::aon {

constexpr int kGesture = 258;
constexpr int kVertical = 1; // IMiAON support mask
constexpr int kFusionService = 0x01;
// The current front HAL negotiates 320x240 but emits Fusion rectangles
// in its portrait model space. The right/bottom boundaries are 240/320.
constexpr float kHandWidth = 240.0f, kHandHeight = 320.0f;
// Keep the Fusion 1 detector's marginal candidates for an already-prepared
// flip. Arming uses stronger evidence below.
constexpr float kHandMinScore = 0.50f;

struct GestureContext {
    int rotation = -1;
    int fold = -1;
    int actions = 0;
    bool operator==(const GestureContext&) const = default;
    bool allowsVertical() const { return rotation == 0 && fold == 0 && (actions & kVertical); }
};

inline GestureContext gestureContext(int32_t scene, int32_t actions) {
    const uint32_t v = static_cast<uint32_t>(scene);
    GestureContext c;
    for (int r = 0; r < 4; ++r)
        if (((v >> 16) & 0xf) == (1u << r)) c.rotation = r;
    for (int f = 0; f < 2; ++f)
        if (((v >> 22) & 3) == (1u << f)) c.fold = f;
    if (actions >= 0) c.actions = actions & 0xf;
    return c;
}

struct Hand {
    int pose; // Fusion 0 = palm, 1 = back of hand
    float score, x, y, width, height;
};

// A disengaged outer optional is a malformed/absent Fusion result. An empty
// hand inside a valid frame means no unambiguous single hand was found.
struct Hands { std::optional<Hand> single; bool ambiguous = false; };

template<class CallbackInfo>
bool hasFusion(const CallbackInfo& info) {
    return std::any_of(info.results.begin(), info.results.end(), [](const auto& r) {
        return r.resultType >= 100 && r.resultType <= 103;
    });
}

template<class CallbackInfo>
std::optional<Hands> decodeHands(const CallbackInfo& info) {
    using Data = std::decay_t<decltype(info.results.front().resultData)>;
    using Tag = typename Data::Tag;
    if (info.serviceType <= 0 || !(info.serviceType & 0x45)) return {};
    const Data *count = nullptr, *stride = nullptr, *records = nullptr;
    for (const auto& r : info.results) {
        const Data** dest;
        Tag tag;
        switch (r.resultType) {
            case 101: dest = &count; tag = Tag::intData; break;
            case 102: dest = &stride; tag = Tag::intData; break;
            case 103: dest = &records; tag = Tag::floatArrayData; break;
            default: continue;
        }
        if (*dest || r.resultData.getTag() != tag) return {};
        *dest = &r.resultData;
    }
    if (!count || !stride) return {};
    const int n = count->template get<Tag::intData>(), m = stride->template get<Tag::intData>();
    if (n < 0 || n > 32 || m < 6 || m > 20 || (!records && n)) return {};
    if (!records) return Hands{};
    const auto& values = records->template get<Tag::floatArrayData>();
    if (values.size() != static_cast<size_t>(n * m)) return {};
    Hands hands;
    int candidates = 0;
    for (int i = 0; i < n; ++i) {
        const float* v = values.data() + i * m;
        if (!detail::finitePrefix(v, 6) || v[0] < 0 || v[0] > 64) return {};
        const int pose = static_cast<int>(std::trunc(v[0] + 0.5f));
        if (pose != 0 && pose != 1) continue;
        if (v[1] < kHandMinScore || v[1] > 1.0f) continue;
        if (v[2] < 0 || v[3] < 0 || v[4] <= v[2] || v[5] <= v[3] ||
            v[4] > kHandWidth + 1 || v[5] > kHandHeight + 1) continue;
        // Canonicalize normalized boxes to the same portrait pixel space.
        const bool normalized = v[4] <= 1.0f && v[5] <= 1.0f;
        const float sx = normalized ? kHandWidth : 1.0f, sy = normalized ? kHandHeight : 1.0f;
        const float width = (v[4]-v[2])*sx, height = (v[5]-v[3])*sy;
        if (width < 10.0f || height < 10.0f) continue;
        if (++candidates > 1) return Hands{{}, true};
        hands.single = Hand{pose, v[1], (v[2]+v[4])*0.5f*sx, (v[3]+v[5])*0.5f*sy,
                            width, height};
    }
    return hands;
}

enum class GestureLabel : int32_t {
    Down = 3, Up = 4, Cancel = 12, FingersUp = 20, FingersDown = 21
};

// The ready labels describe the starting pose, not the action. Xiaomi's
// up lesson arms on fingers down (21/25) and the down lesson on fingers up (20/24).
inline GestureLabel startingLabel(bool swipeUp) {
    return swipeUp ? GestureLabel::FingersDown : GestureLabel::FingersUp;
}

inline int startingPose(bool swipeUp) {
    return swipeUp ? 2 : 1;  // data[2]: 1 fingers up, 2 fingers down.
}

struct GestureEvent {
    GestureLabel label;
    int preparation;
    std::optional<Hand> hand;
    bool palmSwipe = false;
    bool sendPreparation = false;
};

class GestureWindow {
    using Clock = std::chrono::steady_clock;
    using Time = Clock::time_point;
public:
    void reset() { clearTrack(); lastTime_ = {}; }
    std::optional<GestureEvent> push(const std::optional<Hands>& frame, Time now) {
        using namespace std::chrono_literals;
        constexpr auto kFlipGap = 550ms;
        constexpr auto kPrepareGap = 250ms;
        const auto hand = frame ? frame->single : std::nullopt;
        const auto frameBudget = ready_ ? kFlipGap : kPrepareGap;
        if (lastTime_ != Time{} && (now <= lastTime_ || now - lastTime_ > frameBudget)) {
            lastTime_ = now;
            return cancel();
        }
        lastTime_ = now;
        if (now < next_) return {};
        if (!frame || frame->ambiguous) return cancel();
        const auto handGap = now - lastHandTime_;
        if (!hand) {
            pendingFlipTime_ = {};
            // Preserve readiness across missing detections during the wrist turn.
            // A low-score preparation can also survive one dropped frame at 10 Hz.
            if (ready_ && handGap <= kFlipGap && now < readyUntil_) return {};
            if (!ready_ && anchor_ && handGap <= kPrepareGap) return {};
            return cancel();
        }
        if (ready_ && (handGap > kFlipGap || now >= readyUntil_)) return cancel();

        // Require two consecutive opposite-class observations after arming:
        // the first within 350 ms of the last armed-class observation, and
        // the second within 230 ms of the first.
        if (ready_ && hand->pose != anchor_->pose) {
            if (pendingFlipTime_ != Time{}) {
                if (now - pendingFlipTime_ <= 230ms)
                    return complete(anchor_->pose == 1, hand, now, false);
                return cancel();
            }
            if (handGap > 350ms) return cancel();
            pendingFlipTime_ = now;
            return {};
        }
        pendingFlipTime_ = {};

        const auto previous = last_;
        lastHandTime_ = now;
        if (ready_ && previous) {
            const float change = std::max(hand->width / previous->width, previous->width / hand->width);
            const float dx = std::abs(hand->x - previous->x);
            const float dy = std::abs(hand->y - previous->y);
            if (dx > std::max(30.0f, previous->width * 0.75f) ||
                dy > std::max(65.0f, previous->height * 0.9f) || change > 2.2f)
                return cancel();
        }
        last_ = hand;
        if (!ready_) {
            // Two nearby, same-class samples can prepare when the first
            // exceeds the stock score threshold. Weak poses need three
            // observations, including at least one >= the previous floor.
            if (!anchor_ || handGap > kPrepareGap || hand->pose != anchor_->pose ||
                std::hypot(hand->x - anchor_->x, hand->y - anchor_->y) > 22.0f) {
                anchor_ = hand;
                stable_ = 1;
                peakScore_ = hand->score;
                return {};
            }
            peakScore_ = std::max(peakScore_, hand->score);
            ++stable_;
            if ((!previous || previous->score <= 0.62f) && (stable_ < 3 || peakScore_ < 0.55f)) return {};
            ready_ = true;
            readyUntil_ = now + 5s;
            motionStart_ = hand;
            motionSince_ = now;
            const bool up = anchor_->pose == 1;
            return GestureEvent{startingLabel(up), startingPose(up), hand};
        }
        if (hand->pose != 0 || !previous) return {};
        if (handGap > (motionSteps_ >= 2 ? 460ms : 230ms)) {
            motionStart_ = hand;
            motionSince_ = now;
            motionDirection_ = motionSteps_ = 0;
            return {};
        }
        if (const auto up = palmMotion(*previous, *hand, now))
            return complete(*up, hand, now, true);
        return {};
    }

private:
    std::optional<bool> palmMotion(const Hand& previous, const Hand& hand, Time now) {
        using namespace std::chrono_literals;
        // Require two consistent vertical steps. A stationary hand, lateral
        // movement, or an abrupt scale change is not a swipe.
        if (!motionStart_ || now - motionSince_ > 900ms || previous.pose != 0) {
            motionStart_ = previous.pose == 0 ? previous : hand;
            motionSince_ = now;
            motionDirection_ = motionSteps_ = 0;
        }
        const float stepY = hand.y - previous.y;
        const float stepX = hand.x - previous.x;
        const int direction = stepY < 0 ? -1 : 1;
        const bool verticalStep = std::abs(stepY) >= 7.0f && std::abs(stepY) >= std::abs(stepX);
        if (verticalStep) {
            if (!motionSteps_) {
                motionStart_ = previous;
                motionSince_ = now;
            }
            if (motionDirection_ && motionDirection_ != direction) {
                motionStart_ = previous;
                motionSince_ = now;
                motionSteps_ = 0;
            }
            motionDirection_ = direction;
            ++motionSteps_;
        } else if (!motionSteps_) {
            motionStart_ = hand;
            motionSince_ = now;
        }
        const auto& origin = *motionStart_;
        const float dx = hand.x - origin.x, dy = hand.y - origin.y;
        const float minTravel = std::clamp(origin.height * 0.24f, 33.0f, 52.0f);
        const auto scaleChange = [](float a, float b) { return std::max(a/b, b/a); };
        if (motionSteps_ < 2 || now - motionSince_ < 70ms || dy * motionDirection_ < minTravel ||
            std::abs(dy) < 1.45f * std::abs(dx) ||
            scaleChange(origin.width, hand.width) > 1.55f ||
            scaleChange(origin.height, hand.height) > 1.55f) return {};
        return dy < 0;
    }

    GestureEvent complete(bool up, const std::optional<Hand>& hand, Time now, bool palmSwipe) {
        using namespace std::chrono_literals;
        next_ = now + 1250ms;
        clearTrack();
        return GestureEvent{up ? GestureLabel::Up : GestureLabel::Down, startingPose(up), hand,
                            palmSwipe, palmSwipe && up};
    }

    std::optional<GestureEvent> cancel() {
        std::optional<GestureEvent> event;
        if (ready_) event = GestureEvent{GestureLabel::Cancel, startingPose(anchor_->pose == 1), {}};
        clearTrack();
        return event;
    }
    void clearTrack() {
        anchor_.reset();
        last_.reset();
        motionStart_.reset();
        pendingFlipTime_ = {};
        ready_ = false;
        stable_ = 0;
        peakScore_ = 0;
        motionDirection_ = motionSteps_ = 0;
    }

    std::optional<Hand> anchor_, last_, motionStart_;
    Time readyUntil_{}, lastTime_{}, lastHandTime_{}, next_{}, pendingFlipTime_{};
    Time motionSince_{};
    bool ready_ = false;
    unsigned stable_ = 0;
    float peakScore_ = 0;
    int motionDirection_ = 0, motionSteps_ = 0;
};

inline std::array<int32_t, 12> gesturePayload(const GestureEvent& event) {
    // AOC copies raw[4..] to data[0..]. Both consumers read data[1] for
    // the label; the tutorial also uses data[2] when checking hand readiness.
    std::array<int32_t, 12> raw{};
    raw[5] = static_cast<int32_t>(event.label);
    raw[6] = event.preparation;
    if (event.hand) {
        const auto& hand = *event.hand;
        raw[4] = 1;
        raw[7] = static_cast<int32_t>(std::lround(hand.x));
        raw[8] = static_cast<int32_t>(std::lround(hand.y));
        raw[9] = static_cast<int32_t>(std::lround(hand.width));
        raw[10] = static_cast<int32_t>(std::lround(hand.height));
    }
    return raw;
}

} // namespace mio::aon
