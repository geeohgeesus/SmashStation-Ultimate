#pragma once
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define SSU_RELEASE "1.0.8"

/* Lifted code and plugins supply the reason. Never forward their strings
 * to a log, even if the beginning looks like a known message. */
static inline const char *ssu_trap_reason(const char *why) {
    static const char *const known[] = {
        "unsupported", "udf", "exception-generating instruction", "jump table miss",
        "jump table could not be resolved statically", "fell off the end of a function",
        "function not recompiled", "no code at call target",
        "wrapped guest function missing from this build's modules"
    };
    if (why)
        for (unsigned i = 0; i < sizeof known / sizeof *known; ++i)
            if (!strcmp(why, known[i])) return known[i];
    return "unclassified";
}

/* Only fixed classifications may leave the plugin's error dialog. Its
 * details can contain account names, host paths or arbitrary private text. */
static inline const char *ssu_plugin_error(const char *title, const char *detail) {
    const char prefix[] = "ingame-dev has panicked";
    if (strncmp(title, prefix, sizeof prefix - 1) && strncmp(detail, prefix, sizeof prefix - 1))
        return "Plugin error dialog";
    char sample[1501];
    size_t n = 0;
    while (n < sizeof sample - 1 && detail[n]) { sample[n] = detail[n]; ++n; }
    sample[n] = 0;
    if (strstr(sample, "ruzstd") || strstr(sample, "zstd_decoder"))
        return "Ingame Dev panic in decompression";
    if (strstr(sample, "smash-arc") || strstr(sample, "smash_arc"))
        return "Ingame Dev panic in archive lookup";
    if (strstr(sample, "motion_lib") || strstr(sample, "motion-lib"))
        return "Ingame Dev panic in motion parsing";
    if (strstr(sample, "PoisonError")) return "Ingame Dev panic on poisoned lock";
    if (strstr(sample, "index out of bounds")) return "Ingame Dev panic on index bounds";
    if (strstr(sample, "allocation of") || strstr(sample, "capacity overflow"))
        return "Ingame Dev panic on allocation";
    if (strstr(sample, "unwrap()")) return "Ingame Dev panic on unwrap";
    return "Ingame Dev panic unclassified";
}

/* Bounded, nonblocking deduplication for fatal records only. An earlier
 * reporter can be stuck. Preserve the first fault on another worker without
 * writing thousands of entries for a single recursive shutdown. */
enum { SSU_FAULT_WORKERS = 16 };
typedef struct { uint32_t worker[SSU_FAULT_WORKERS]; } SsuFaultWorkers;
static inline int ssu_first_worker_fault(SsuFaultWorkers *seen, uint32_t thread) {
    if (!thread) thread = UINT32_MAX;
    for (unsigned i = 0; i < SSU_FAULT_WORKERS; ++i) {
        uint32_t empty = 0;
        if (__atomic_compare_exchange_n(&seen->worker[i], &empty, thread, 0,
                                        __ATOMIC_RELAXED, __ATOMIC_RELAXED)) return 1;
        if (empty == thread) return 0;
    }
    return 0;
}

/* The player and third-party libraries print arbitrary text, including pad
 * user IDs. Their FILE handles must never point at a log. If the null device
 * isn't available a read-only stream still prevents writes. */
static inline FILE *ssu_discard_stream(const char *dir) {
    FILE *f = fopen("/dev/null", "w");
    if (f) return f;
    char path[256];
    snprintf(path, sizeof path, "%s/launch.log", dir);
    return fopen(path, "r");
}

/* Only the player's own numeric performance counters get copied out of
 * stderr. Check the format before expansion. Never filter after writing. */
static inline int ssu_performance_format(const char *fmt) {
    if (strncmp(fmt, "[ps5-perf] ", 11)) return 0;
    while ((fmt = strchr(fmt, '%'))) {
        ++fmt;
        if (*fmt == '%') { ++fmt; continue; }
        fmt += strspn(fmt, "-+ #0.123456789hljzt");
        if (!*fmt || !strchr("diouxXfFeEgG", *fmt)) return 0;
        ++fmt;
    }
    return 1;
}

/* Only rotate a nonempty file. /app0 and the homebrew path can be aliases.
 * A failed rotation must never truncate the only copy of the old log. */
static inline FILE *ssu_session_log(const char *dir, const char *name) {
    char path[256], previous[256];
    struct stat st;
    snprintf(path, sizeof path, "%s/%s", dir, name);
    if (!stat(path, &st) && st.st_size > 0) {
        snprintf(previous, sizeof previous, "%s/previous", dir);
        mkdir(previous, 0755);
        snprintf(previous, sizeof previous, "%s/previous/%s", dir, name);
        if (rename(path, previous)) {
            FILE *f = fopen(path, "a");
            if (f) fputs("\n--- new SSU session (log rotation failed) ---\n", f);
            return f;
        }
    }
    return fopen(path, "a");
}

/* A small independent history survives repeated launches. The formatted
 * report can fail if the thread was inside stdio or the allocator. */
typedef struct {
    int fd;
    uint64_t run, seconds, frames;
} SsuFaultLog;

static inline int ssu_fault_open(const char *dir) {
    char path[256], old[256];
    struct stat st;
    snprintf(path, sizeof path, "%s/faults.log", dir);
    if (!stat(path, &st) && st.st_size >= 128 * 1024) {
        snprintf(old, sizeof old, "%s/faults.previous.log", dir);
        rename(path, old);
    }
    return open(path, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0644);
}

static inline char *ssu_number(char *out, const char *label, uint64_t value, unsigned base) {
    char digits[20];
    unsigned count = 0;
    while (*label) *out++ = *label++;
    do {
        digits[count++] = "0123456789abcdef"[value % base];
        value /= base;
    } while (value);
    while (count) *out++ = digits[--count];
    return out;
}

/* Signal path: fixed data only, no heap, symbol lookup, stdio or locks.
 * Called after rejecting intentional write tracking and handled reads. */
static inline void ssu_record_fault(const SsuFaultLog *log, int sig, int code, uint64_t thread,
                                    uint64_t pc, uint64_t address) {
    if (log->fd < 0) return;
    char line[320], *p = line;
    p = ssu_number(p, "SSU " SSU_RELEASE " run=", log->run, 10);
    p = ssu_number(p, " signal=", (unsigned)sig, 10);
    p = ssu_number(p, " code=0x", (unsigned)code, 16);
    p = ssu_number(p, " tid=", thread, 10);
    p = ssu_number(p, " pc=0x", pc, 16);
    p = ssu_number(p, " addr=0x", address, 16);
    p = ssu_number(p, " last_status_s=", __atomic_load_n(&log->seconds, __ATOMIC_RELAXED), 10);
    p = ssu_number(p, " frames=", __atomic_load_n(&log->frames, __ATOMIC_RELAXED), 10);
    *p++ = '\n';
    ssize_t written;
    do { written = write(log->fd, line, (size_t)(p - line)); } while (written < 0 && errno == EINTR);
}
