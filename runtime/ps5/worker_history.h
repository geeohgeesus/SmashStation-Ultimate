#pragma once
#include <stdint.h>
#include <stdio.h>

/* Written and read by the owning runtime worker only. Never store parameters,
 * handles, guest text or raw return values. No clock or I/O in the hot path. */
enum { SSU_WORKER_EVENTS = 16 };
typedef struct {
    struct { uint8_t op, status; } entries[SSU_WORKER_EVENTS];
    unsigned next, count;
} SsuWorkerHistory;

static inline void ssu_worker_record(SsuWorkerHistory *h, unsigned op, uint64_t result) {
    switch (op) {
    case 0x01: case 0x04: case 0x05: case 0x15: case 0x2c: case 0x2d: /* memory */
    case 0x08: case 0x09: case 0x11: case 0x12: case 0x16: case 0x17:
    case 0x18: case 0x19: case 0x1a: case 0x1b: case 0x1c: case 0x1d:
    case 0x34: case 0x35: case 0x45: /* thread, event and wait results */
    case 0x21: case 0x22: /* synchronous request result, never its contents */
        break;
    default:
        return;
    }
    unsigned status = result == R_OK ? 0 : result == R_TIMEOUT ? 1 : result == R_CANCELLED ? 2 :
                      result == R_INVALID_HANDLE ? 3 : result == R_INVALID_STATE ? 4 :
                      result == R_OUT_OF_MEMORY ? 5 : 6;
    h->entries[h->next].op = (uint8_t)op;
    h->entries[h->next].status = (uint8_t)status;
    h->next = (h->next + 1) % SSU_WORKER_EVENTS;
    if (h->count < SSU_WORKER_EVENTS) ++h->count;
}

static inline void ssu_worker_report(const SsuWorkerHistory *h, void (*note)(const char *)) {
    static const char *const labels[] = {"ok", "timeout", "cancel", "handle", "state", "memory", "other"};
    char line[256] = "Worker calls (oldest first, hex):";
    size_t pos = sizeof("Worker calls (oldest first, hex):") - 1;
    if (!h->count) { note("Worker calls: none recorded"); return; }
    for (unsigned i = 0; i < h->count; ++i) {
        unsigned j = (h->next + SSU_WORKER_EVENTS - h->count + i) % SSU_WORKER_EVENTS;
        unsigned status = h->entries[j].status;
        if (status >= sizeof labels / sizeof *labels) break;
        int n = snprintf(line + pos, sizeof line - pos, " %02x=%s", (unsigned)h->entries[j].op, labels[status]);
        if (n < 0 || (size_t)n >= sizeof line - pos) break;
        pos += (size_t)n;
    }
    note(line);
}
