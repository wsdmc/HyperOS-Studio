#pragma once
#include <cerrno>
#include <cstdint>
namespace flickerv3 {
constexpr int kMode = 0xf301;
constexpr int kCookie = 0x465633;
constexpr unsigned kRequestMask = 7;
// This is a new protocol namespace; Xiaomi mode20 remains a separate boolean.
inline int panelMode(int ui) { return ui == 1 ? 0 : ui == 0 ? 1 : ui == 2 ? 2 : -1; }
struct Result {int status = -ENODATA, ui = -1, panel = -1; uint64_t requests = 0;};
class Requests {
public:
    // Caller serializes with the HAL's existing panel mutex. Return value means
    // setter return only: QService301 and physical DSI completion are unconfirmed.
    template<class Setter> int submit(int display, int ui, int cookie, Setter setter) {
        if (display != 0) return -EOPNOTSUPP;
        if (cookie != kCookie || panelMode(ui) < 0) return -EINVAL;
        last_.ui = ui; last_.panel = panelMode(ui); ++last_.requests;
        const int rc = setter(0, 201, last_.panel);
        last_.status = rc > 0 ? -EPROTO : rc;
        return last_.status;
    }
    Result status() const {return last_;}
private: Result last_;
};
}
