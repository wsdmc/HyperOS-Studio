#pragma once
#include <mutex>
namespace colorv2 {
// One publication boundary for protocol mutations, capability/calibration
// changes, and the entire toolbox/expert frame selection + composition.
// Always take this before Receiver or either Control's private mutex.
inline std::mutex& publication_mutex(){static auto* mutex=new std::mutex;return *mutex;}
}
