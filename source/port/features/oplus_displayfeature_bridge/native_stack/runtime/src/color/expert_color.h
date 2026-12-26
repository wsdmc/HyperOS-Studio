#pragma once
#include <stddef.h>
#include <stdint.h>

// ABI recovered from this OnePlus 13 libsdm-disp-vndapis + libsdm-color.
// This is not a generic Qualcomm SDK header.
namespace expert {
struct Pcc { uint8_t flags; uint8_t reserved[7]; double c[3][11]; };
struct Pa { uint32_t flags; int32_t hue; float saturation, value, contrast, threshold; };
struct Lut {
    uint32_t flags, count, reserved;
    uint32_t blue[1024], red[1024], green[1024];
    uint32_t blue_extra[256], red_extra[256], green_extra[256];
};
struct LutMode { char name[256]; uint32_t count, bits; };
struct Caps { LutMode igc[5], gc[5]; };
static_assert(sizeof(Pcc)==272 && offsetof(Pcc,c)==8);
static_assert(sizeof(Pa)==24 && offsetof(Pa,value)==12);
static_assert(sizeof(Lut)==0x3c0c && offsetof(Lut,red)==0x100c);
static_assert(sizeof(Caps)==0xa50 && offsetof(Caps,gc)==0x528);

struct IntRange { int32_t max, min; uint32_t step; };
struct FloatRange { float max, min, step; };
struct PaRange { uint32_t flags; IntRange hue; FloatRange saturation,value,contrast,threshold; };
static_assert(sizeof(PaRange)==64 && offsetof(PaRange,value)==0x1c);
struct Values { int v[9] = {3,255,255,255,0,0,0,0,220}; };
struct Snapshot { int pcc_enabled=-1, pa_enabled=-1, gc_enabled=-1; Pcc pcc{}; Pa pa{}; Lut gc{}; };
struct Backend {
    void* context;
    int (*capture)(void*, Snapshot*, Caps*, PaRange*);
    int (*color_mode)(void*, int color_mode, int render_intent);
    int (*pcc)(void*, int, const Pcc*);
    int (*pa)(void*, int, const Pa*);
    int (*gc)(void*, int, const Lut*);
};
enum Stage { Idle, Capture, ColorMode, PictureAdjustment, Gamma, Rgb, Restore };
int validate(int cookie,int value);
int generate_gc(int gamma,const LutMode& cap,Lut* out);
class Controller {
public:
    explicit Controller(Backend backend): backend_(backend) {}
    int set(int cookie,int value);
    int apply();
    int leave();
    void backend_lost();
    bool active() const { return active_; }
    bool pending() const { return pending_; }
    int status() const { return status_; }
    Stage stage() const { return stage_; }
    const Values& values() const { return desired_; }
private:
    int finish(int status);
    int restore();
    Backend backend_;
    Values desired_{};
    Snapshot baseline_{};
    Caps caps_{};
    PaRange range_{};
    int gamut_=-1;
    bool captured_=false,active_=false,pending_=false,leaving_=false;
    int status_=0;
    Stage stage_=Idle;
};
}
