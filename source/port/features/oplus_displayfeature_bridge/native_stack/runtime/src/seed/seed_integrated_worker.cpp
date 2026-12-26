#include "seed_integrated_worker.h"
#include <poll.h>
#include <sys/eventfd.h>
#include <unistd.h>
namespace op13_seed {
namespace {
bool same(const ReceiverSnapshot& a, const ReceiverSnapshot& b) {
    return a.epoch == b.epoch && a.ticket == b.ticket && a.session == b.session &&
        a.user == b.user &&
        a.base_kind == b.base_kind && a.base_value == b.base_value && a.known == b.known &&
        a.blocked == b.blocked && a.desired == b.desired;
}
void wake(int fd) { if (fd < 0) return; uint64_t one = 1; ssize_t rc;
    do { rc = write(fd, &one, sizeof(one)); } while (rc < 0 && errno == EINTR); }
}
IntegratedWorker::~IntegratedWorker() { stop(); }
int IntegratedWorker::start(StcObserver& source, PanelChannel& channel) {
    if (started_) return -EALREADY;
    if (source.eventFd() < 0) return -ENOSYS;
    wake_fd_ = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC); if (wake_fd_ < 0) return -errno;
    source_ = &source; channel_ = &channel; stopping_.store(false);
    { std::lock_guard<std::mutex> lock(mutex_); had_snapshot_ = false; pending_ = {}; barrier_ = {}; }
    const int rc = pthread_create(&thread_, nullptr, enter, this);
    if (rc) { close(wake_fd_); wake_fd_ = -1; source_ = nullptr; channel_ = nullptr; return -rc; }
    started_ = true; return 0;
}
void IntegratedWorker::stop() {
    if (!started_) return;
    stopping_.store(true); sequence_.fetch_add(1); wake(wake_fd_);
    // A Binder already in progress has no cancellation/timeout claim. Shutdown
    // waits for its real return; no detach while that thread still uses objects.
    pthread_join(thread_, nullptr); close(wake_fd_); wake_fd_ = -1;
    started_ = false; source_ = nullptr; channel_ = nullptr;
}
void IntegratedWorker::publish(const ReceiverSnapshot& snapshot) {
    std::lock_guard<std::mutex> lock(mutex_);
    // Expert RGB/PA/gamma revision changes with the same base are not seed
    // requests. The original WCG caller likewise deduplicates loading styles.
    if (!source_ || stopping_.load() || (had_snapshot_ && same(snapshot, pending_))) return;
    pending_ = snapshot; barrier_ = source_->latest(); had_snapshot_ = true;
    sequence_.fetch_add(1); wake(wake_fd_);
}
StockStatus IntegratedWorker::status() { std::lock_guard<std::mutex> lock(mutex_); return status_; }
void* IntegratedWorker::enter(void* value) { static_cast<IntegratedWorker*>(value)->run(); return nullptr; }
void IntegratedWorker::run() {
    auto& dispatcher = dispatcher_; uint64_t consumed_sequence = 0;
    pollfd fds[] = {{wake_fd_, POLLIN, 0}, {source_->eventFd(), POLLIN, 0}};
    while (!stopping_.load()) {
        int rc; do { rc = poll(fds, 2, -1); } while (rc < 0 && errno == EINTR);
        if (rc < 0 || stopping_.load()) break;
        if ((fds[0].revents | fds[1].revents) & (POLLERR | POLLHUP | POLLNVAL)) break;
        if (fds[0].revents & POLLIN) { uint64_t count; ssize_t n;
            do { n = read(wake_fd_, &count, sizeof(count)); } while (n < 0 && errno == EINTR); }
        if (fds[1].revents & POLLIN) source_->drainNotification();
        ReceiverSnapshot next; Observation barrier; uint64_t current;
        { std::lock_guard<std::mutex> lock(mutex_); next = pending_; barrier = barrier_; current = sequence_.load(); }
        if (current != consumed_sequence) {
            consumed_sequence = current;
            Identity id{next.epoch ? next.epoch : 1, next.session ? next.session : 1,
                next.ticket ? next.ticket : 1, next.user >= 0 ? next.user : 0, 0};
            Lifecycle state{id, ++lifecycle_, KnownState::Unknown, KnownState::Unknown,
                KnownState::Unknown, next.known && !next.blocked ? KnownState::Inactive : KnownState::Active};
            dispatcher.lifecycle(state);
            const int intent = next.base_kind == 1 ? next.base_value :
                next.base_kind == 2 ? (next.base_value == 2 ? 302 : next.base_value == 3 ? 301 : -1) : -1;
            if (next.epoch && next.ticket && next.session && next.user >= 0 && next.desired &&
                next.known && !next.blocked && next.revision && seedForIntent(intent) >= 0) {
                Request r{id, next.revision, lifecycle_, intent, next.base_kind == 1};
                dispatcher.request(r, barrier);
            }
        }
        const auto observed = source_->latest();
        dispatcher.observe(observed);
        // Sampling this is only cancellation of already-queued work. A new
        // event racing the actual synchronous call can still change kernel cache.
        if (current == sequence_.load() && !stopping_.load()) {
            const auto before = dispatcher.status();
            dispatcher.drive(*channel_);
            if (before.phase == StockPhase::Pending && current != sequence_.load()) ++stale_dispatches_;
        }
        { std::lock_guard<std::mutex> lock(mutex_); status_ = dispatcher.status(); }
        // Diagnostic acknowledgement of mailbox consumption, never a panel
        // completion token or a prerequisite for requests.
        processed_sequence_.store(current);
    }
}
IntegratedWorker& integratedWorker() { static auto* value = new IntegratedWorker; return *value; }
} // namespace op13_seed
