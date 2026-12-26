#include "../src/gaze.h"
#include "../src/gesture.h"

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <initializer_list>
#include <iostream>
#include <limits>
#include <sstream>
#include <variant>

namespace {

using mio::aon::Observation;
using mio::aon::Window;
using mio::aon::decode;
using mio::aon::rotationFromGravity;

// This fixture exposes the subset of the NDK ResultData API used by decode().
struct Data {
    enum class Tag { intData, floatData, floatArrayData };

    Tag getTag() const { return static_cast<Tag>(value.index()); }
    template <Tag tag>
    const auto& get() const { return std::get<static_cast<std::size_t>(tag)>(value); }

    std::variant<std::int32_t, float, std::vector<float>> value;
};

struct Result {
    int resultType;
    Data resultData;
};

struct Callback {
    int serviceType;
    std::vector<Result> results;
};

constexpr auto U = Observation::Unknown;
constexpr auto N = Observation::NotLooking;
constexpr auto L = Observation::Looking;

void require(bool condition, const char* label) {
    if (!condition) {
        std::cerr << label << '\n';
        std::exit(EXIT_FAILURE);
    }
}

std::vector<float> record(float type) {
    auto values = std::vector<float>(20);
    values[0] = type;
    values[1] = 0.95f;
    values[2] = 10.0f;
    values[3] = 20.0f;
    values[4] = 60.0f;
    values[5] = 100.0f;
    return values;
}

Callback frame(std::initializer_list<float> types, std::vector<float> gaze) {
    std::vector<float> records;
    for (float type : types) {
        auto entry = record(type);
        records.insert(records.end(), entry.begin(), entry.end());
    }
    return {0x05, {{100, {0.0f}}, {101, {static_cast<std::int32_t>(types.size())}},
                   {102, {std::int32_t{20}}}, {103, {records}}, {300, {gaze}}}};
}

std::vector<float> closed(float x, float y) { return {x, y, 1, 8, 1, 8}; }

void testPredicate() {
    require(decode(frame({2}, closed(0, 0)), 0) == L, "coordinates alone can pass");
    require(decode(frame({2}, {99, 99, 1, 7, 1, 7}), 0) == L, "eye ratio equal to 7 passes");
    require(decode(frame({2}, closed(99, 99)), 0) == N, "both stock checks can fail");

    auto extended = closed(0, 0);
    extended.resize(23);
    require(decode(frame({2}, extended), 0) == L, "23-float gaze result uses same first six values");

    struct RotationCase {
        int rotation;
        float x, y, boundaryX, boundaryY;
    };
    for (const auto& c : {RotationCase{0, 0, 15, 0, 19.4f}, {90, -15, 0, -19.4f, 0},
                          {180, 0, -15, 0, -19.4f}, {270, 15, 0, 19.4f, 0}}) {
        require(decode(frame({2}, closed(c.x, c.y)), c.rotation) == L, "rotation interior");
        require(decode(frame({2}, closed(c.boundaryX, c.boundaryY)), c.rotation) == N,
                "rotation boundary is excluded");
        require(decode(frame({2}, closed(c.x, c.y)), (c.rotation + 180) % 360) == N,
                "same gaze fails in opposite rotation");
    }
    require(decode(frame({2}, closed(0, 0)), 45) == U, "invalid rotation is unknown");
    require(decode(frame({2}, closed(0, 0)), 360) == U, "full turn is not a valid index");
}

void testFaces() {
    const auto center = closed(0, 0);
    auto mixed = frame({3, 1, 2, 3}, center);
    std::reverse(mixed.results.begin(), mixed.results.end());
    mixed.results.push_back({200, {std::vector<float>{}}});
    require(decode(mixed, 0) == L, "one face suffices across multiple records and unordered tags");
    mixed.serviceType = 0x04;
    require(decode(mixed, 0) == L, "gaze-only mask can carry complete fusion");
    mixed.serviceType = 0x60;
    require(decode(mixed, 0) == L, "alternate stock gaze and fusion service bits");
    require(decode(frame({3, 1}, center), 0) == N, "eyes and gestures alone are not a face");
    require(decode(frame({}, center), 0) == N, "zero count with empty data explicitly means no face");

    auto face = frame({2}, center);
    Callback gaze{0x04, {face.results.back()}};
    face.results.pop_back();
    face.serviceType = 0x01;
    require(decode(face, 0) == U, "a face without gaze gives no decision");
    require(decode(gaze, 0) == U, "gaze does not borrow a face from the previous callback");

    auto absent = frame({}, center);
    absent.results.resize(3);
    absent.serviceType = 0x01;
    require(decode(absent, 0) == N, "stock permits omitted array for explicit zero count");
    absent.results.erase(absent.results.begin());
    require(decode(absent, 0) == U, "a zero count without its fusion header is incomplete");
}

void testMalformed() {
    const auto center = closed(0, 0);
    const auto nan = std::numeric_limits<float>::quiet_NaN();
    const auto inf = std::numeric_limits<float>::infinity();
    const auto max = std::numeric_limits<float>::max();

    require(decode(Callback{0x05, {}}, 0) == U, "empty callback is unknown");
    require(decode(frame({2}, {}), 0) == U, "empty gaze payload is unknown");
    require(decode(frame({2}, {0, 0, 1, 8, 1}), 0) == U, "short gaze payload is unknown");
    require(decode(frame({2}, closed(nan, 0)), 0) == U, "nonfinite gaze coordinate is unknown");
    require(decode(frame({2}, {0, 0, 1, inf, 1, 8}), 0) == U, "nonfinite eye value is unknown");
    require(decode(frame({2}, {99, 99, 1, 2, -1, 2}), 0) == U, "undefined ratio outside is unknown");
    require(decode(frame({2}, {99, 99, 1, max, 1, max}), 0) == U, "overflowing eye sum is unknown");
    require(decode(frame({nan, 2}, center), 0) == U, "nonfinite fusion type invalidates sample");

    auto frameWithWrongTag = frame({2}, center);
    frameWithWrongTag.results.back().resultData = Data{std::int32_t{6}};
    require(decode(frameWithWrongTag, 0) == U, "gaze discriminant is checked before access");
    frameWithWrongTag = frame({}, center);
    frameWithWrongTag.results[1].resultData = Data{0.0f};
    require(decode(frameWithWrongTag, 0) == U, "float zero is not a typed fusion count");

    auto badCount = frame({2}, center);
    badCount.results[1].resultData = Data{std::numeric_limits<std::int32_t>::max()};
    require(decode(badCount, 0) == U, "oversized count cannot overflow size validation");
    badCount.results[1].resultData = Data{std::int32_t{0}};
    require(decode(badCount, 0) == U, "zero count with nonempty data is contradictory");

    auto badStride = frame({2}, center);
    badStride.results[2].resultData = Data{std::int32_t{0}};
    require(decode(badStride, 0) == U, "zero stride is invalid");
    badStride.results[2].resultData = Data{std::int32_t{10}};
    require(decode(badStride, 0) == U, "count and stride must match the data length");

    auto missing = frame({2}, center);
    missing.results.erase(missing.results.begin() + 3);
    require(decode(missing, 0) == U, "positive count requires its fusion data");
    auto duplicate = frame({2}, center);
    duplicate.results.push_back({300, {closed(99, 99)}});
    require(decode(duplicate, 0) == U, "duplicate gaze tags are ambiguous");

    auto unrelated = frame({2}, center);
    unrelated.serviceType = 0x08;
    require(decode(unrelated, 0) == U, "unrelated service mask cannot yield an observation");
}

void testGravity() {
    require(rotationFromGravity(0, 9.8f, 0) == 0, "upright");
    require(rotationFromGravity(-9.8f, 0, 0) == 90, "left edge down");
    require(rotationFromGravity(0, -9.8f, 0) == 180, "upside down");
    require(rotationFromGravity(9.8f, 0, 0) == 270, "right edge down");
    require(rotationFromGravity(-1, 0, 9.8f) == 0, "mostly face up defaults to portrait");
    require(rotationFromGravity(1, 0, -9.8f) == 0, "mostly face down defaults to portrait");
    require(rotationFromGravity(-1, 0, 2) == 90, "exact flatness threshold keeps a bearing");
    require(rotationFromGravity(-1, 1, 0) == 90, "45 degree boundary starts the 90 degree bin");
    require(rotationFromGravity(-1, -1, 0) == 180, "135 degree boundary starts the 180 degree bin");
    require(rotationFromGravity(1, 1, 0) == 0, "315 degree boundary starts the portrait bin");
    require(rotationFromGravity(0, 0, 0) == 0, "no sensor value");
    require(rotationFromGravity(std::numeric_limits<float>::quiet_NaN(), 1, 0) == 0,
            "nonfinite gravity value");
}

void testWindow() {
    Window window;
    require(window.push(L) == U && window.push(L) == U, "two positives are insufficient");
    require(window.push(L) == L && window.push(L) == L, "three contiguous positives pass");
    require(window.push(N) == U && window.push(N) == U, "switching creates a new run");
    require(window.push(U) == U && window.push(N) == U && window.push(N) == U,
            "unknown interrupts a negative run");
    require(window.push(N) == N && window.push(N) == N, "three explicit negatives pass");
    require(window.push(L) == U && window.push(N) == U && window.push(L) == U,
            "mixed samples never pass");
    require(window.push(L) == U, "mixed sample starts a positive run afresh");
    window.reset();
    require(window.push(L) == U && window.push(L) == U && window.push(L) == L,
            "clearing a request clears prior evidence");
}

void testHandTrack() {
    using namespace std::chrono_literals;
    using namespace mio::aon;
    const auto sample = [](int pose, float x, float y, float score = 0.89f) {
        return Hands{Hand{pose, score, x, y, 42.0f, 60.0f}};
    };
    const auto now = std::chrono::steady_clock::time_point{} + 1s;
    GestureWindow up, down, stationary, lost;
    const auto label = [](const std::optional<GestureEvent>& event) {
        return event ? static_cast<int>(event->label) : 0;
    };
    require(!up.push(sample(1, 140, 145), now) &&
            label(up.push(sample(1, 141, 143), now + 100ms)) == 21 &&
            !up.push(sample(0, 117, 140, 0.54f), now + 200ms) &&
            label(up.push(sample(0, 115, 138, 0.59f), now + 300ms)) == 4 &&
            !up.push(sample(1, 140, 145), now + 400ms),
            "two opposite observations confirm up without changing the palm confidence floor");
    require(!down.push(sample(0, 145, 75), now) &&
            label(down.push(sample(0, 148, 76), now + 100ms)) == 20 &&
            !down.push(sample(1, 151, 99), now + 200ms) &&
            label(down.push(sample(1, 149, 107), now + 300ms)) == 3,
            "two opposite observations confirm down");
    GestureWindow jitter;
    jitter.push(sample(0, 100, 215), now);
    require(label(jitter.push(sample(0, 103, 216), now+100ms)) == 20 &&
            !jitter.push(sample(1, 102, 221, 0.60f), now+200ms) &&
            !jitter.push(sample(0, 101, 218), now+300ms) &&
            !jitter.push(sample(1, 103, 219, 0.60f), now+400ms) &&
            !jitter.push(Hands{}, now+500ms) &&
            !jitter.push(sample(1, 104, 220, 0.60f), now+600ms),
            "single opposite frames do not combine across a matching or missing frame");
    stationary.push(sample(0, 110, 100), now);
    stationary.push(sample(0, 110, 100), now + 100ms);
    stationary.push(sample(0, 110, 100), now + 200ms);
    require(!stationary.push(sample(0, 111, 142), now + 300ms),
            "one abrupt sample is not a completed gesture");
    require(!lost.push(sample(0, 110, 80), now) &&
            label(lost.push(sample(0, 111, 80), now + 100ms)) == 20 &&
            !lost.push(Hands{}, now + 300ms) && !lost.push(Hands{}, now + 500ms) &&
            !lost.push(Hands{}, now + 600ms) &&
            label(lost.push(Hands{}, now + 700ms)) == 12 &&
            !lost.push(sample(1, 111, 140), now + 800ms),
            "lost hand cancels readiness and cannot immediately complete");
    GestureWindow weak;
    require(!weak.push(sample(1, 55, 172, 0.52f), now) &&
            !weak.push(Hands{}, now + 100ms) &&
            !weak.push(sample(1, 56, 172, 0.54f), now + 200ms) &&
            label(weak.push(sample(1, 57, 171, 0.60f), now + 300ms)) == 21 &&
            label(weak.push(Hands{{}, true}, now + 400ms)) == 12,
            "marginal back track can bridge one missing sample, but two hands invalidate it");
    GestureWindow faint;
    for (int i = 0; i < 8; ++i)
        require(!faint.push(sample(1, 57, 171, 0.54f), now + 100ms * i),
                "persistently marginal noise does not arm");

    // v0.2.4 tutorial capture, 13:15:47.323 through 13:15:49.229.
    // The wrist turn was classified by Fusion; v0.2.4 canceled because
    // readiness was too old and the opposite-class box changed drastically.
    GestureWindow tutorial;
    const auto recorded = [&](int ms, int pose, float score, float x, float y, float w, float h) {
        return tutorial.push(Hands{Hand{pose, score, x, y, w, h}}, now + std::chrono::milliseconds(ms));
    };
    require(!recorded(0,1,0.55f,57.5f,172.5f,42.9f,34.6f) &&
            !recorded(107,1,0.65f,57.1f,172.7f,42.4f,33.9f) &&
            label(recorded(207,1,0.70f,56.8f,171.9f,41.7f,33.5f)) == 21,
            "captured back frames arm the correct tutorial pose");
    for (int ms : {301,403,503,602,703,799,1003,1104,1204,1304,1605,1703})
        require(!recorded(ms,1,0.65f,57,171,43,34), "held hand remains prepared without swiping");
    require(!recorded(1906,0,0.69f,129.5f,131.3f,98.9f,140.8f) &&
            label(recorded(2001,0,0.65f,127.1f,137.9f,98.8f,139.1f)) == 4,
            "captured sustained flip still passes despite the change in box geometry");
    const auto mixed = decodeHands(frame({2, 0, 3}, closed(0, 0)));
    require(mixed && mixed->single && mixed->single->pose == 0, "hand separate from face and eye");
    const auto two = decodeHands(frame({0, 1}, closed(0, 0)));
    require(two && !two->single && two->ambiguous, "two hands cannot trigger one gesture");
    require(gestureContext((1 << 16) | (1 << 22), 1).allowsVertical() &&
            !gestureContext((1 << 16) | (1 << 22), 2).allowsVertical() &&
            !gestureContext((1 << 17) | (1 << 22), 1).allowsVertical(),
            "MIUI scene mask admits only enabled portrait gestures");
    const auto raw = gesturePayload({startingLabel(true), startingPose(true), sample(1, 130, 120).single});
    require(raw[4] == 1 && raw[5] == 21 && raw[6] == 2 && raw[7] == 130 && raw[8] == 120 &&
            raw[9] == 42 && raw[10] == 60 && raw[11] == 0 &&
            gesturePayload({GestureLabel::Down, startingPose(false), {}})[5] == 3,
            "AOC raw payload offsets and stock up readiness");
}

void testPalmSwipe() {
    using namespace std::chrono_literals;
    using namespace mio::aon;
    const auto now = std::chrono::steady_clock::time_point{} + 1s;
    const auto hand = [](float x, float y, float scale = 1.0f) {
        return Hands{Hand{0, 0.61f, x, y, 94*scale, 150*scale}};
    };
    const auto arm = [&](GestureWindow& win, float y) {
        win.push(hand(112,y), now);
        win.push(hand(111,y+1), now+100ms);
        const auto r = win.push(hand(111,y), now+200ms);
        require(r && r->label == GestureLabel::FingersUp && r->preparation == 1,
                "palm prepares the down lesson with upright fingers");
    };
    GestureWindow up, down, side, zoom, gap, captured;
    arm(up, 230);
    require(!up.push(hand(114,209), now+300ms), "up needs multiple steps");
    const auto u = up.push(hand(113,187), now+400ms);
    require(u && u->label == GestureLabel::Up && u->palmSwipe && u->sendPreparation &&
            u->preparation == 2, "palm moving up re-arms Xiaomi tutorial before action");
    require(!up.push(hand(112,225), now+500ms), "return movement within cooldown is ignored");
    arm(down, 125);
    require(!down.push(hand(110,149), now+300ms), "down needs multiple steps");
    const auto d = down.push(hand(114,173), now+400ms);
    require(d && d->label == GestureLabel::Down && d->palmSwipe && !d->sendPreparation,
            "palm moving down reuses existing down preparation");
    arm(side, 180);
    require(!side.push(hand(140,190), now+300ms) &&
            !side.push(hand(169,201), now+400ms), "side movement cannot page vertically");
    arm(zoom, 140);
    require(!zoom.push(hand(112,161,1.32f), now+300ms) &&
            !zoom.push(hand(112,183,1.67f), now+400ms), "changing scale cannot page");
    arm(gap, 145);
    require(!gap.push(hand(112,164), now+300ms) &&
            !gap.push(Hands{}, now+400ms) && !gap.push(Hands{}, now+500ms) &&
            !gap.push(hand(112,210), now+600ms), "motion across missing frames is not a swipe");

    // v0.2.3 live capture, 12:44:20.980 through 12:44:22.279.
    const auto frame = [&](int ms, float x, float y, float w, float h) {
        return captured.push(Hands{Hand{0, 0.65f, x, y, w, h}}, now+std::chrono::milliseconds(ms));
    };
    frame(0,105.1f,224.2f,131.2f,174.7f);
    frame(99,107.4f,225.5f,130.9f,172.4f);
    frame(195,105.2f,226.4f,131.0f,176.6f);
    captured.push(Hands{}, now+297ms);
    frame(397,108.9f,222.9f,127.8f,172.8f);
    captured.push(Hands{}, now+497ms);
    captured.push(Hands{}, now+597ms);
    frame(696,113.7f,213.4f,133.9f,170.8f);
    frame(796,112.2f,201.6f,123.0f,165.4f);
    frame(899,114.8f,193.7f,123.4f,161.3f);
    for (int ms : {999,1099,1199})
        require(!captured.push(Hands{}, now+std::chrono::milliseconds(ms)), "brief loss after demonstrated motion");
    const auto live = frame(1299,118.0f,156.9f,130.5f,159.2f);
    require(live && live->label == GestureLabel::Up && live->palmSwipe,
            "live palm swipe survives loss of three consecutive frames");
}

void replayHands(const char* file) {
    using namespace std::chrono_literals;
    using namespace mio::aon;
    std::ifstream in(file);
    require(in.good(), "open gesture replay");
    GestureWindow window;
    unsigned frames = 0, hands = 0, up = 0, down = 0;
    for (std::string line; std::getline(in, line);) {
        if (line.empty() || line[0] == '#') continue;
        std::istringstream row(line);
        int time, angle;
        require(bool(row >> time >> angle), "read gesture replay header");
        std::vector<float> records;
        for (float value; row >> value;) records.push_back(value);
        require(row.eof() && records.size() % 6 == 0, "read gesture replay records");
        const int n = static_cast<int>(records.size() / 6);
        Callback cb{0x01, {{100, {static_cast<float>(angle)}}, {101, {n}},
                           {102, {std::int32_t{6}}}, {103, {records}}}};
        const auto decoded = decodeHands(cb);
        ++frames;
        if (decoded && decoded->single) ++hands;
        if (auto event = window.push(decoded, std::chrono::steady_clock::time_point{} + 1s +
                                               std::chrono::milliseconds(time))) {
            const auto label = event->label;
            up += label == GestureLabel::Up;
            down += label == GestureLabel::Down;
            std::cout << time << " ms: " << static_cast<int>(label)
                      << (event->palmSwipe ? " (palm track)" : "") << '\n';
        }
    }
    std::cout << "frames=" << frames << " hands=" << hands << " up=" << up << " down=" << down << '\n';

}

}  // namespace

int main(int argc, char** argv) {
    testPredicate();
    testFaces();
    testMalformed();
    testGravity();
    testWindow();
    testHandTrack();
    testPalmSwipe();
    std::cout << "gaze and gesture decoder tests passed\n";
    if (argc == 2) replayHands(argv[1]);
}
