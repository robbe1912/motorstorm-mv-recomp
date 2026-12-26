#pragma once
/* Bounded persistent host worker pool for direct vehicle physics waves.
   Each worker thread owns one isolated scratch store. The calling thread
   participates in every wave with its own scratch store and waits with a
   bounded pause before blocking on a condition variable. */

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <new>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

#if defined(__x86_64__) || defined(_M_X64) || defined(__i386__) || defined(_M_IX86)
#include <emmintrin.h>
#endif

namespace motorstorm {
namespace vehicle_detail {

inline void cpu_relax() noexcept {
#if defined(__x86_64__) || defined(_M_X64) || defined(__i386__) || defined(_M_IX86)
    _mm_pause();
#elif defined(__aarch64__) || defined(_M_ARM64)
    __asm__ __volatile__("yield" ::: "memory");
#else
    std::this_thread::yield();
#endif
}

template <typename Scratch>
class VehicleWorkerPool {
public:
    static constexpr uint32_t kMaxWorkers = 11u;
    static constexpr uint32_t kDefaultWorkers = 3u;
    static constexpr uint32_t kWaitSpinLimit = 256u;

    struct WaveTask {
        using Fn = void (*)(Scratch& scratch, void* user) noexcept;
        Fn fn = nullptr;
        void* user = nullptr;
    };

    explicit VehicleWorkerPool(uint32_t wanted = kDefaultWorkers) noexcept {
        const uint32_t target = compute_worker_count(wanted);
        if (target == 0u) return;
        try {
            workers_.reserve(target);
        } catch (...) {
            return;
        }
        for (uint32_t i = 0u; i < target; ++i) {
            const uint32_t slot = i + 1u;
            try {
                auto scratch = std::make_unique<Scratch>();
                workers_.emplace_back(&VehicleWorkerPool::worker_main, this, slot,
                                      std::move(scratch));
            } catch (const std::bad_alloc&) {
                break;
            } catch (const std::system_error&) {
                break;
            }
        }
    }

    ~VehicleWorkerPool() {
        std::lock_guard<std::mutex> dispatch_lk(dispatch_mutex_);
        {
            std::lock_guard<std::mutex> lk(mutex_);
            stop_ = true;
        }
        cv_work_.notify_all();
        for (std::thread& worker : workers_) {
            if (worker.joinable()) worker.join();
        }
    }

    VehicleWorkerPool(const VehicleWorkerPool&) = delete;
    VehicleWorkerPool& operator=(const VehicleWorkerPool&) = delete;

    uint32_t worker_count() const noexcept {
        return static_cast<uint32_t>(workers_.size());
    }

    void run_wave(uint32_t job_count, uint32_t max_threads,
                  Scratch& caller_scratch, WaveTask task) noexcept {
        const uint32_t pool_workers = worker_count();
        uint32_t want_workers = 0u;
        if (job_count > 1u && max_threads > 1u && pool_workers > 0u) {
            const uint32_t cap = max_threads - 1u;
            const uint32_t by_jobs = job_count - 1u;
            want_workers = pool_workers;
            if (cap < want_workers) want_workers = cap;
            if (by_jobs < want_workers) want_workers = by_jobs;
        }
        if (want_workers == 0u) {
            task.fn(caller_scratch, task.user);
            return;
        }

        std::lock_guard<std::mutex> dispatch_lk(dispatch_mutex_);
        {
            std::lock_guard<std::mutex> lk(mutex_);
            current_task_ = task;
            active_workers_ = want_workers;
            remaining_workers_.store(want_workers, std::memory_order_relaxed);
            ++generation_;
        }
        cv_work_.notify_all();

        task.fn(caller_scratch, task.user);

        for (uint32_t spin = 0u; spin < kWaitSpinLimit; ++spin) {
            if (remaining_workers_.load(std::memory_order_acquire) == 0u) return;
            cpu_relax();
        }
        if (remaining_workers_.load(std::memory_order_acquire) != 0u) {
            std::unique_lock<std::mutex> lk(mutex_);
            cv_done_.wait(lk, [&] {
                return remaining_workers_.load(std::memory_order_acquire) == 0u;
            });
        }
    }

private:
    static uint32_t compute_worker_count(uint32_t wanted) noexcept {
        const unsigned hw = std::thread::hardware_concurrency();
        const uint32_t limit = wanted < kMaxWorkers ? wanted : kMaxWorkers;
        if (hw == 0u) return limit;
        if (hw <= 1u) return 0u;
        const uint32_t desired = static_cast<uint32_t>(hw - 1u);
        return desired < limit ? desired : limit;
    }

    void worker_main(uint32_t slot, std::unique_ptr<Scratch> scratch) noexcept {
        uint64_t seen_gen = 0u;
        for (;;) {
            WaveTask task{};
            bool run = false;
            {
                std::unique_lock<std::mutex> lk(mutex_);
                cv_work_.wait(lk, [&] { return stop_ || generation_ != seen_gen; });
                if (stop_) return;
                seen_gen = generation_;
                if (slot <= active_workers_) {
                    task = current_task_;
                    run = true;
                }
            }
            if (run) {
                if (task.fn) task.fn(*scratch, task.user);
                if (remaining_workers_.fetch_sub(1u, std::memory_order_acq_rel) == 1u) {
                    std::lock_guard<std::mutex> lk(mutex_);
                    cv_done_.notify_one();
                }
            }
        }
    }

    std::mutex dispatch_mutex_;
    std::mutex mutex_;
    std::condition_variable cv_work_;
    std::condition_variable cv_done_;
    bool stop_ = false;
    uint64_t generation_ = 0u;
    uint32_t active_workers_ = 0u;
    WaveTask current_task_{};
    std::atomic<uint32_t> remaining_workers_{0u};
    std::vector<std::thread> workers_;
};

}  // namespace vehicle_detail
}  // namespace motorstorm
