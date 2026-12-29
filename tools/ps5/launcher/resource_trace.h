#ifndef SSU_RESOURCE_TRACE_H
#define SSU_RESOURCE_TRACE_H
#include <stdint.h>
#include <stddef.h>
#include <stdatomic.h>

/* Last completed resource reads only. Never retain data, paths, thread IDs
 * or destination addresses. A stop must not wait for a reader or Python. */
enum { SSU_READ_HISTORY = 12, SSU_STAGE_RANGES = 8192, SSU_STAGE_MIXED = 5 };
struct ssu_stage_range { uint64_t begin, end; unsigned kind; };
struct ssu_resource_read {
    uint64_t time, offset, bytes;
    unsigned kind, ok;
};
struct ssu_history {
    struct ssu_resource_read reads[SSU_READ_HISTORY], last_stage, last_stage_file;
    unsigned stage_reads[SSU_STAGE_MIXED + 1];
    unsigned next, count;
};
static struct ssu_stage_range ssu_ranges[SSU_STAGE_RANGES];
static unsigned ssu_range_count;
static _Thread_local struct ssu_resource_read ssu_worker_last;
static struct ssu_history ssu_recent;
static atomic_flag ssu_trace_busy = ATOMIC_FLAG_INIT;

static unsigned ssu_stage_kind(uint64_t offset, uint64_t size) {
    unsigned lo = 0, hi = ssu_range_count;
    while (lo < hi) {
        unsigned mid = lo + (hi - lo) / 2;
        if (ssu_ranges[mid].end <= offset) lo = mid + 1;
        else hi = mid;
    }
    if (!size || lo == ssu_range_count) return 0;
    uint64_t begin = ssu_ranges[lo].begin;
    if (begin > offset && begin - offset >= size) return 0;
    unsigned kind = ssu_ranges[lo].kind;
    for (unsigned i = lo + 1; i < ssu_range_count && ssu_ranges[i].begin - offset < size; ++i)
        if (ssu_ranges[i].kind != kind) return SSU_STAGE_MIXED;
    return kind;
}

static void ssu_record_read(uint64_t now, uint64_t offset, uint64_t bytes, int ok) {
    ssu_worker_last = (struct ssu_resource_read){now, offset, bytes, ssu_stage_kind(offset, bytes), !!ok};
    if (atomic_flag_test_and_set_explicit(&ssu_trace_busy, memory_order_acquire)) return;
    if (ssu_worker_last.kind) {
        ++ssu_recent.stage_reads[ssu_worker_last.kind];
        ssu_recent.last_stage = ssu_worker_last;
        if (ssu_worker_last.kind == 1) ssu_recent.last_stage_file = ssu_worker_last;
    }
    ssu_recent.reads[ssu_recent.next] = ssu_worker_last;
    ssu_recent.next = (ssu_recent.next + 1) % SSU_READ_HISTORY;
    if (ssu_recent.count < SSU_READ_HISTORY) ++ssu_recent.count;
    atomic_flag_clear_explicit(&ssu_trace_busy, memory_order_release);
}

static int ssu_read_snapshot(struct ssu_history *out) {
    if (atomic_flag_test_and_set_explicit(&ssu_trace_busy, memory_order_acquire)) return 0;
    *out = ssu_recent;
    atomic_flag_clear_explicit(&ssu_trace_busy, memory_order_release);
    return 1;
}
#endif
