#pragma once
#include "seed_stock_dispatcher.h"
#include "stc_observer.h"
#include <atomic>
#include <pthread.h>
namespace op13_seed {
struct ReceiverSnapshot {
    uint64_t epoch = 0, ticket = 0, session = 0, revision = 0, policy_revision = 0;
    int user = -1, base_kind = 0, base_value = -1;
    bool known = false, blocked = true, desired = false;
};
class IntegratedWorker {
public:
    ~IntegratedWorker();
    int start(StcObserver&, PanelChannel&);
    void stop();
    // Receiver calls this while owning its lock. Only value-copy/eventfd write.
    void publish(const ReceiverSnapshot&);
    StockStatus status();
    uint64_t publishedSequence() const { return sequence_.load(); }
    uint64_t processedSequence() const { return processed_sequence_.load(); }
    uint64_t staleDispatches() const { return stale_dispatches_.load(); }
private:
    static void* enter(void*);
    void run();
    std::mutex mutex_;
    ReceiverSnapshot pending_;
    Observation barrier_;
    StockStatus status_;
    StockDispatcher dispatcher_;
    uint64_t lifecycle_ = 0;
    std::atomic<uint64_t> sequence_{0}, stale_dispatches_{0};
    std::atomic<uint64_t> processed_sequence_{0};
    std::atomic<bool> stopping_{false};
    StcObserver* source_ = nullptr;
    PanelChannel* channel_ = nullptr;
    pthread_t thread_{};
    int wake_fd_ = -1;
    bool started_ = false, had_snapshot_ = false;
};
IntegratedWorker& integratedWorker();
} // namespace op13_seed
