/* Cache writes must not occupy workers compiling the next draw. The compiler
 * retains ownership of the original code. The writer owns a bounded copy. */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "shader_writer.h"

#define CACHE_BUDGET (24u << 20)
/* Battle defers disk writes. Keep room for the small warm-list records and
 * compute shaders even when graphics translations have filled the queue. */
#define COMPUTE_RESERVE (8u << 20)
typedef struct Entry {
    struct Entry *next;
    Ps5WriteCache append;
    size_t bytes;
    char path[1200];
    unsigned char data[];
} Entry;

static SRWLOCK lock = SRWLOCK_INIT;
static CONDITION_VARIABLE changed = CONDITION_VARIABLE_INIT;
static Ps5WriteCache store_file;
static Entry *head, *tail;
static size_t pending;
static ULONGLONG paused_until;
static int in_battle;
static unsigned dropped;

static DWORD WINAPI write_loop(void *unused) {
    (void)unused;
    for (;;) {
        AcquireSRWLockExclusive(&lock);
        for (;;) {
            ULONGLONG now = GetTickCount64();
            if (head && !in_battle && now >= paused_until) break;
            DWORD timeout = head && !in_battle ? (DWORD)(paused_until - now) : INFINITE;
            SleepConditionVariableSRW(&changed, &lock, timeout, 0);
        }
        Entry *item = head;
        head = item->next;
        size_t cost = sizeof *item + item->bytes;
        unsigned char *batch = NULL;
        if (item->append && head && item->append == head->append) {
            if (item->bytes <= (128u << 10)) batch = malloc(128u << 10);
            if (batch) {
                memcpy(batch, item->data, item->bytes);
                while (head && head->append == item->append && head->bytes <= (128u << 10) - item->bytes) {
                    Entry *next = head;
                    head = next->next;
                    memcpy(batch + item->bytes, next->data, next->bytes);
                    item->bytes += next->bytes;
                    cost += sizeof *next + next->bytes;
                    free(next);
                }
            }
        }
        if (!head) tail = NULL;
        ReleaseSRWLockExclusive(&lock);

        ULONGLONG started = GetTickCount64();
        int ok = (item->append ? item->append : store_file)(item->path, batch ? batch : item->data, item->bytes);
        free(batch);
        ULONGLONG elapsed = GetTickCount64() - started;
        free(item);
        AcquireSRWLockExclusive(&lock);
        pending -= cost;
        size_t remaining = pending;
        ReleaseSRWLockExclusive(&lock);
        if (!ok || elapsed >= 100)
            fprintf(stderr, "[ps5-perf] Shader cache write %s in %llu ms, %zu KiB queued\n",
                    ok ? "completed" : "failed", (unsigned long long)elapsed, remaining >> 10);
    }
}

void ps5_shader_writer_start(Ps5WriteCache store) {
    AcquireSRWLockExclusive(&lock);
    if (!store_file && store) {
        HANDLE thread = CreateThread(NULL, 2u << 20, write_loop, NULL, 0, NULL);
        if (thread) {
            store_file = store;
            CloseHandle(thread);
        } else fprintf(stderr, "[vulkan] Shader cache writer unavailable. Existing cache remains readable.\n");
    }
    ReleaseSRWLockExclusive(&lock);
}

static int enqueue(Ps5WriteCache append, const char *path, const void *header, size_t prefix, const void *data, size_t size, size_t budget) {
    if (!path || !data || !size || (prefix && !header) || strlen(path) >= sizeof(((Entry *)0)->path) ||
        prefix > CACHE_BUDGET - sizeof(Entry) || size > CACHE_BUDGET - sizeof(Entry) - prefix) return 0;
    size_t cost = sizeof(Entry) + prefix + size;
    AcquireSRWLockExclusive(&lock);
    if (!store_file || pending > budget - cost) {
        int warn = ++dropped == 1;
        ReleaseSRWLockExclusive(&lock);
        if (warn) fprintf(stderr, "[vulkan] Optional shader cache write skipped. Compiled graphics remain available.\n");
        return 0;
    }
    pending += cost;
    ReleaseSRWLockExclusive(&lock);
    Entry *entry = malloc(cost);
    int queued = entry != NULL;
    if (entry) {
        entry->next = NULL;
        entry->append = append;
        entry->bytes = prefix + size;
        strcpy(entry->path, path);
        if (prefix) memcpy(entry->data, header, prefix);
        memcpy(entry->data + prefix, data, size);
    }
    AcquireSRWLockExclusive(&lock);
    if (entry) {
        if (tail) tail->next = entry;
        else head = entry;
        tail = entry;
    } else pending -= cost;
    ReleaseSRWLockExclusive(&lock);
    if (queued) WakeConditionVariable(&changed);
    return queued;
}

int ps5_cache_shader(const char *path, const void *header, size_t prefix, const void *data, size_t size) {
    return enqueue(NULL, path, header, prefix, data, size, CACHE_BUDGET);
}

int ps5_cache_compute(const char *path, const void *header, size_t prefix, const void *data, size_t size) {
    return enqueue(NULL, path, header, prefix, data, size, CACHE_BUDGET + COMPUTE_RESERVE);
}

int ps5_cache_records(Ps5WriteCache append, const void *records, size_t size) {
    return append && enqueue(append, "", NULL, 0, records, size, CACHE_BUDGET + COMPUTE_RESERVE);
}

/* Defer disk activity during a stage entrance. A cancelled load cannot keep
 * the writer paused indefinitely, even when combat never begins. */
void ps5_defer_shader_writes(unsigned ms) {
    AcquireSRWLockExclusive(&lock);
    paused_until = ms ? GetTickCount64() + ms : 0;
    ReleaseSRWLockExclusive(&lock);
    WakeConditionVariable(&changed);
}

/* A stage deadline protects loading. Keep the same bounded queue in memory
 * through the fight, then flush it on the existing background worker. */
void ps5_hold_fight_cache(int active) {
    AcquireSRWLockExclusive(&lock);
    in_battle = active;
    ReleaseSRWLockExclusive(&lock);
    if (!active) WakeConditionVariable(&changed);
}

int ps5_shader_writes_drain(unsigned ms) {
    ULONGLONG until = GetTickCount64() + ms;
    ps5_hold_fight_cache(0);
    ps5_defer_shader_writes(0);
    for (;;) {
        AcquireSRWLockShared(&lock);
        size_t remaining = pending;
        ReleaseSRWLockShared(&lock);
        if (!remaining) return 1;
        if (GetTickCount64() >= until) return 0;
        Sleep(1);
    }
}
