#pragma once
#include <stdint.h>
#include <stdio.h>

/* The regular status reporter samples these counters. No logging, locking,
 * paths, controller identities or guest addresses in the loading callbacks.
 * "Done" means the setup call returned, not that the fight is playable. */
enum { SSU_OTHER_SLOT = 8, SSU_PRE_BATTLE, SSU_STAGE_ROUTE, SSU_TASKS };
typedef struct {
    unsigned started, returned, pick, waits[4];
} SsuLoadTask;
extern SsuLoadTask ssu_load_tasks[SSU_TASKS];
extern _Thread_local SsuLoadTask *ssu_current_load;

static inline SsuLoadTask *ssu_setup_begin(unsigned slot, unsigned kind, unsigned colour) {
    SsuLoadTask *outer = ssu_current_load;
    SsuLoadTask *task = &ssu_load_tasks[slot];
    ssu_current_load = task;
    __atomic_store_n(&task->pick, ((kind & 255u) << 8) | (colour & 255u), __ATOMIC_RELAXED);
    __atomic_add_fetch(&task->started, 1, __ATOMIC_RELEASE);
    return outer;
}

static inline void ssu_setup_end(SsuLoadTask *outer) {
    __atomic_add_fetch(&ssu_current_load->returned, 1, __ATOMIC_RELEASE);
    ssu_current_load = outer;
}

static inline unsigned *ssu_setup_wait(unsigned op) {
    SsuLoadTask *task = ssu_current_load;
    if (!task) return NULL;
    unsigned i = op == 0x18 ? 0 : op == 0x1a ? 1 : op == 0x1c ? 2 : op == 0x34 ? 3 : 4;
    if (i == 4) return NULL;
    __atomic_add_fetch(&task->waits[i], 1, __ATOMIC_RELAXED);
    return &task->waits[i];
}

static inline void ssu_setup_report(void (*note)(const char *)) {
    static const char *const names[SSU_TASKS] = {"fighter 1", "fighter 2", "fighter 3", "fighter 4",
        "fighter 5", "fighter 6", "fighter 7", "fighter 8", "other fighter", "pre-battle", "stage route"};
    static const char *const labels[] = {"event", "mutex", "condition", "address"};
    static unsigned seen[SSU_TASKS];
    for (unsigned i = 0; i < SSU_TASKS; ++i) {
        SsuLoadTask *t = &ssu_load_tasks[i];
        unsigned end = __atomic_load_n(&t->returned, __ATOMIC_ACQUIRE);
        unsigned begin = __atomic_load_n(&t->started, __ATOMIC_ACQUIRE);
        if (begin == end && end == seen[i]) continue;
        seen[i] = end;
        unsigned pick = __atomic_load_n(&t->pick, __ATOMIC_RELAXED);
        const char *wait = "none";
        for (unsigned j = 0; j < 4; ++j)
            if (__atomic_load_n(&t->waits[j], __ATOMIC_RELAXED)) { wait = labels[j]; break; }
        char line[144];
        snprintf(line, sizeof line, "Load task: %s started=%u returned=%u wait=%s kind=%u costume=%u",
                 names[i], begin, end, wait, pick >> 8, pick & 255u);
        note(line);
    }
}
