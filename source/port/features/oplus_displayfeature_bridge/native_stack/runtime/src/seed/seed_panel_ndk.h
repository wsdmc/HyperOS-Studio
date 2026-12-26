#pragma once
#include "seed_owner.h"
struct AIBinder;
namespace op13_seed {
struct PanelReply {
    int transport = 0, exception = 0, service_specific = 0, remote = 0;
    bool has_remote = false;
};
// Only primary PanelFeature4 with 100/101/102. No 322, mode26, sysfs, or getter.
class NdkSeedPanel final : public PanelChannel {
public:
    ~NdkSeedPanel() override;
    Submission submit(int seed) override;
    void disconnect();
    PanelReply reply() const { return reply_; }
private:
    AIBinder* binder_ = nullptr;
    PanelReply reply_;
    int connect();
};
} // namespace op13_seed
