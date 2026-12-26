#pragma once
#include <cstdint>
#include <functional>
#include <map>
#include <mutex>
#include <string>
#include <tuple>
#include <vector>

namespace schedbridge {
struct Owner {
    int uid = -1, pid = -1;
    auto key() const { return std::make_tuple(uid, pid); }
    bool operator==(const Owner& o) const { return key() == o.key(); }
};
enum class Code { Accepted, Released, Planned, Invalid, Unsupported, DisabledProfile,
                  NotFound, Duplicate, BackendFailed, Capacity, CleanupPending, Expired };
const char* name(Code);
struct Plan {
    Code code = Code::Unsupported;
    std::string reason;
    enum Kind { Lock, Hint } kind = Lock;
    int hint = 0, type = 0, wireDuration = 0, leaseMs = 0;
    std::string userData;
    std::vector<int32_t> resources;
};
class Policy {
public:
    explicit Policy(bool experimental = false) : experimental_(experimental) {}
    Plan lock(int duration, const std::vector<int32_t>& resources) const;
    Plan hint(int id, int type, int duration, const std::string& userData) const;
private:
    bool experimental_;
};
struct Result { Code code; std::string reason; int nativeHandle = -1; };
class Backend {
public:
    virtual ~Backend() = default;
    virtual int acquire(const Plan&) = 0;
    virtual bool release(int handle) = 0;
};
class QcomBackend : public Backend {
public:
    explicit QcomBackend(const std::string& library);
    ~QcomBackend() override;
    int acquire(const Plan&) override;
    bool release(int handle) override;
    bool valid() const { return error_.empty(); }
    const std::string& error() const { return error_; }
private:
    void* library_ = nullptr;
    using Acq = int (*)(int,int,int*,int);
    using Hint = int (*)(int,const char*,int,int);
    using Rel = int (*)(int);
    Acq acq_ = nullptr; Hint hint_ = nullptr; Rel rel_ = nullptr;
    std::string error_;
};

// Serializes backend calls and state transitions. No stale timeout callbacks:
// sweep examines the current entry and current deadline under the same lock.
class Engine {
public:
    using Clock = std::function<int64_t()>;
    Engine(Backend& b, Clock clock, size_t maxEntries = 256);
    ~Engine();
    Result submit(const Owner&, int64_t handle, int64_t oldHandle, const Plan&);
    Result release(const Owner&, int64_t handle);
    void sweep();
    void shutdown();
    size_t size() const;
    std::string snapshot() const;
private:
    using Key = std::tuple<int,int,int64_t>;
    struct Entry { Owner owner; int nativeHandle; int64_t deadline; bool cleanup = false; };
    static Key key(const Owner& o, int64_t h) { return {o.uid,o.pid,h}; }
    void sweepLocked();
    Backend& backend_; Clock clock_; size_t maxEntries_;
    mutable std::mutex mutex_;
    bool stopped_ = false;
    std::map<Key,Entry> entries_;
};

// A namespace for client handles, not authentication. Never reads caller /proc.
Owner clientKey(int binderUid, int binderPid, const std::vector<int32_t>& reserved);
int64_t monotonicMs();
}
