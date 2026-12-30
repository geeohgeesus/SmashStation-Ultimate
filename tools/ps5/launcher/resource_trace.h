#ifndef SSU_RESOURCE_TRACE_H
#define SSU_RESOURCE_TRACE_H
#include <stdint.h>
#include <stddef.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

/* Never retain data, paths, thread IDs or destination addresses. Neither
 * a live status sample nor a stop can wait for a reader or for Python. */
enum { SSU_READ_HISTORY = 12, SSU_STAGE_RANGES = 8192, SSU_STAGE_MIXED = 5,
       SSU_MOD_RANGES = 16384, SSU_READ_SLOTS = 32 };
struct ssu_stage_range { uint64_t begin, end; unsigned kind; };
struct ssu_mod_range { uint64_t begin, end; unsigned position, entry, kind; };
struct ssu_resource_read {
    uint64_t time, offset, bytes;
    unsigned kind, ok, mod;
};
struct ssu_history {
    struct ssu_resource_read reads[SSU_READ_HISTORY], last_stage, last_stage_file;
    struct ssu_resource_read last_mod, last_fighter;
    uint64_t completed, failures, added_reads, multi_reads, fighter_reads[64];
    unsigned stage_reads[SSU_STAGE_MIXED + 1];
    unsigned next, count;
};
static struct ssu_stage_range ssu_ranges[SSU_STAGE_RANGES];
static unsigned ssu_range_count;
static struct ssu_mod_range ssu_mod_ranges[SSU_MOD_RANGES];
static unsigned ssu_mod_count;
static _Thread_local struct ssu_resource_read ssu_worker_last;
static struct ssu_history ssu_recent;
static atomic_flag ssu_trace_busy = ATOMIC_FLAG_INIT;

/* Zero is idle, UINT64_MAX is being filled. An active reader owns its
 * slot until it returns, even if another thread takes a progress sample. */
struct ssu_pending {
    _Atomic uint64_t start, offset, bytes;
    atomic_uint reading;
};
struct ssu_wait {
    uint64_t start, offset, bytes;
    unsigned count, reading, overflow;
};
static struct ssu_pending ssu_pending_reads[SSU_READ_SLOTS];
static atomic_uint ssu_pending_overflow;

static inline struct ssu_pending *ssu_begin_read(uint64_t now, uint64_t offset, uint64_t bytes) {
    for (unsigned i = 0; i < SSU_READ_SLOTS; ++i) {
        struct ssu_pending *p = &ssu_pending_reads[i];
        uint64_t zero = 0;
        if (!atomic_compare_exchange_strong(&p->start, &zero, UINT64_MAX)) continue;
        atomic_store_explicit(&p->offset, offset, memory_order_relaxed);
        atomic_store_explicit(&p->bytes, bytes, memory_order_relaxed);
        atomic_store_explicit(&p->reading, 0, memory_order_relaxed);
        atomic_store(&p->start, now ? now : 1);
        return p;
    }
    atomic_fetch_add(&ssu_pending_overflow, 1);
    return NULL;
}

static inline void ssu_read_acquired(struct ssu_pending *p) {
    if (p) atomic_store(&p->reading, 1);
}

static inline void ssu_end_read(struct ssu_pending *p) {
    if (p) atomic_store(&p->start, 0);
}

static inline struct ssu_wait ssu_read_wait(void) {
    struct ssu_wait w = {0};
    w.overflow = atomic_load(&ssu_pending_overflow);
    for (unsigned i = 0; i < SSU_READ_SLOTS; ++i) {
        struct ssu_pending *p = &ssu_pending_reads[i];
        uint64_t start = atomic_load(&p->start);
        if (!start || start == UINT64_MAX) continue;
        uint64_t offset = atomic_load(&p->offset), bytes = atomic_load(&p->bytes);
        unsigned reading = atomic_load(&p->reading);
        if (atomic_load(&p->start) != start) continue;
        ++w.count;
        if (!w.start || start < w.start) {
            w.start = start;
            w.offset = offset;
            w.bytes = bytes;
            w.reading = reading;
        }
    }
    return w;
}

/* First possible intersection. Stored ranges are sorted and disjoint. */
static inline unsigned ssu_mod_first(uint64_t offset) {
    unsigned lo = 0, hi = ssu_mod_count;
    if (!hi || offset >= ssu_mod_ranges[hi-1].end) return hi;
    while (lo < hi) {
        unsigned mid = lo + (hi - lo) / 2;
        if (ssu_mod_ranges[mid].end <= offset) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

/* A request spanning two entries cannot name a single file. */
static inline unsigned ssu_mod_at(uint64_t offset, uint64_t size) {
    unsigned lo = ssu_mod_first(offset);
    if (!size || lo == ssu_mod_count || !ssu_mod_ranges[lo].position) return 0;
    uint64_t begin = ssu_mod_ranges[lo].begin;
    if (begin > offset && begin - offset >= size) return 0;
    if (lo + 1 < ssu_mod_count && ssu_mod_ranges[lo+1].begin - offset < size) return 0;
    return lo + 1;
}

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
    ssu_worker_last = (struct ssu_resource_read){now, offset, bytes, ssu_stage_kind(offset, bytes), !!ok,
                                                 ssu_mod_at(offset, bytes)};
    /* The loader also streams entire folders. Count each overlapping fighter
     * pack once per request. Never assign a shared range to an individual. */
    uint64_t owners = 0;
    unsigned hits = 0;
    if (bytes && !ssu_worker_last.mod) {
        for (unsigned i = ssu_mod_first(offset); i < ssu_mod_count; ++i) {
            struct ssu_mod_range r = ssu_mod_ranges[i];
            if (r.begin > offset && r.begin - offset >= bytes) break;
            ++hits;
            if (r.kind == 1 && r.position && r.position <= 64)
                owners |= UINT64_C(1) << (r.position - 1);
        }
    }
    if (atomic_flag_test_and_set_explicit(&ssu_trace_busy, memory_order_acquire)) return;
    ++ssu_recent.completed;
    if (!ok) ++ssu_recent.failures;
    if (ssu_worker_last.mod) {
        ++ssu_recent.added_reads;
        ssu_recent.last_mod = ssu_worker_last;
        struct ssu_mod_range tag = ssu_mod_ranges[ssu_worker_last.mod - 1];
        if (tag.kind == 1) {
            ssu_recent.last_fighter = ssu_worker_last;
            if (tag.position && tag.position <= 64) ++ssu_recent.fighter_reads[tag.position - 1];
        }
    } else if (hits > 1) {
        ++ssu_recent.multi_reads;
        for (unsigned i = 0; owners; ++i, owners >>= 1)
            if (owners & 1) ++ssu_recent.fighter_reads[i];
    }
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

static inline uint64_t ssu_age_ms(uint64_t now, uint64_t then) {
    return then && now > then ? (now - then) / 1000000 : 0;
}

static inline void ssu_mod_label(char *out, size_t n, unsigned mod) {
    static const char *const types[] = {
        "mixed", "fighter", "effect", "camera", "sound", "UI", "stage", "other"
    };
    if (mod && mod <= ssu_mod_count) {
        struct ssu_mod_range r = ssu_mod_ranges[mod - 1];
        if (r.kind && r.kind < sizeof types / sizeof *types) {
            snprintf(out, n, "#%u/%u %s", r.position, r.entry, types[r.kind]);
            return;
        }
    }
    snprintf(out, n, "unattributed");
}

/* The existing five-second status reporter calls this, never the renderer
 * or file reader. Menu idle time by itself is not evidence of a hang. */
static inline void ssu_load_sample(const char *status, uint64_t now,
                                   void (*log)(const char *, ...)) {
    static _Thread_local uint64_t previous, fighters[64];
    static _Thread_local unsigned textures, unchanged, sampled;
    static _Thread_local int in_fight;
    if (!strstr(status, ", fight=0,")) {
        if (!in_fight && strstr(status, ", fight=1,")) {
            log("Load trace: fight started");
            in_fight = 1;
            textures = unchanged = sampled = 0;
        }
        return;
    }
    struct ssu_wait wait = ssu_read_wait();
    if (wait.start) {
        char owner[48];
        ssu_mod_label(owner, sizeof owner, ssu_mod_at(wait.offset, wait.bytes));
        log("Load pending: %u active, oldest %llu ms, %s, byte %llu length %llu, %s",
            wait.count, (unsigned long long)ssu_age_ms(now, wait.start),
            wait.reading ? "reading" : "waiting for Python",
            (unsigned long long)wait.offset, (unsigned long long)wait.bytes, owner);
    }
    struct ssu_history h;
    if (!ssu_read_snapshot(&h)) return;
    if (in_fight) log("Load trace: fight ended");
    in_fight = 0;
    struct ssu_resource_read last = h.reads[(h.next + SSU_READ_HISTORY - 1) % SSU_READ_HISTORY];
    char mod[48], fighter[48], changes[384] = {0};
    ssu_mod_label(mod, sizeof mod, h.last_mod.mod);
    ssu_mod_label(fighter, sizeof fighter, h.last_fighter.mod);
    size_t used = 0;
    for (unsigned i = 0; i < 64; ++i) {
        if (h.fighter_reads[i] != fighters[i] && sizeof changes - used >= 32) {
            uint64_t difference = h.fighter_reads[i] - fighters[i];
            int wrote = snprintf(changes + used, sizeof changes - used,
                                 " #%u+%llu", i + 1, (unsigned long long)difference);
            if (wrote > 0 && (size_t)wrote < sizeof changes - used) used += (size_t)wrote;
        }
        fighters[i] = h.fighter_reads[i];
    }
    log("Load trace: reads=%llu delta=%llu errors=%llu pending=%u untracked=%u "
        "latest=%llu+%llu age=%llu ms stage=%u stageAge=%llu ms added=%llu "
        "multi=%llu lastMod=%s age=%llu ms lastFighter=%s age=%llu ms fighterReads%s",
        (unsigned long long)h.completed, (unsigned long long)(h.completed - previous),
        (unsigned long long)h.failures, wait.count, wait.overflow,
        (unsigned long long)last.offset, (unsigned long long)last.bytes,
        (unsigned long long)ssu_age_ms(now, last.time), h.stage_reads[1],
        (unsigned long long)ssu_age_ms(now, h.last_stage_file.time),
        (unsigned long long)h.added_reads, (unsigned long long)h.multi_reads,
        mod, (unsigned long long)ssu_age_ms(now, h.last_mod.time),
        fighter, (unsigned long long)ssu_age_ms(now, h.last_fighter.time),
        used ? changes : " none");
    previous = h.completed;
    /* One history per quiet interval, even if audio continues to read.
     * Ordinary menus also qualify, so this is a sample, not an error. */
    const char *field = strstr(status, ", textures=");
    unsigned current;
    if (field && sscanf(field, ", textures=%u", &current) == 1) {
        if (current != textures) {
            textures = current;
            unchanged = sampled = 0;
        } else if (unchanged < 3) {
            ++unchanged;
        }
    }
    if (sampled || !h.count || (unchanged < 3 && ssu_age_ms(now, wait.start) < 2000)) return;
    sampled = 1;
    char recent[1024];
    used = 0;
    for (unsigned i = 0; i < h.count; ++i) {
        struct ssu_resource_read r = h.reads[(h.next + SSU_READ_HISTORY - h.count + i) % SSU_READ_HISTORY];
        int wrote = snprintf(recent + used, sizeof recent - used, " %llu+%llu%s",
                             (unsigned long long)r.offset, (unsigned long long)r.bytes,
                             r.ok ? "" : "!");
        if (wrote <= 0 || (size_t)wrote >= sizeof recent - used) break;
        used += (size_t)wrote;
    }
    if (used) log("Load history: oldest first, byte+length, ! means failure:%s", recent);
}
#endif
