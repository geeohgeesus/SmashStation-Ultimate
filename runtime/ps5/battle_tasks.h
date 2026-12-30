/* Test-only, single game-thread recorder. Times are elapsed intervals. The
 * enclosing frame timer independently measures CPU. No node addresses, locks,
 * allocations, guest names or calls to the thread CPU clock in the tree walk. */
#pragma once
#include <stdint.h>
#include <string.h>
enum { TASK_CLASSES = 256, TASK_TOP = 5 };
struct TaskRow {
    uint64_t self, longest;
    uint32_t offset, calls, longest_visit, reads, bypass, throws, yields, waits;
};
struct TaskPeak {
    struct TaskRow top[TASK_TOP];
    uint64_t wall, ordinal, unattributed;
    unsigned classes, visits, unknown, lost;
};
struct TaskWalk {
    struct TaskRow rows[TASK_CLASSES + 1];
    uint64_t children;
    unsigned current, depth, visits, unknown, lost, generation;
};
struct TaskVisit {
    uint64_t start, sibling_time;
    unsigned parent, index, visit, generation, depth;
};
static inline void task_reset(struct TaskWalk *t) {
    unsigned generation = t->generation + 1;
    memset(t, 0, sizeof *t);
    t->generation = generation;
}
static inline unsigned task_slot(struct TaskWalk *t, uint32_t offset) {
    if (!offset) { ++t->unknown; return TASK_CLASSES; }
    unsigned slot = ((offset >> 3) * 2654435761u) >> 24;
    for (unsigned n = 0; n < 12; ++n) {
        struct TaskRow *row = &t->rows[slot];
        if (!row->calls || row->offset == offset) {
            row->offset = offset;
            return slot;
        }
        slot = (slot + 1) & (TASK_CLASSES - 1);
    }
    ++t->lost;
    return TASK_CLASSES;
}
static inline struct TaskVisit task_begin(struct TaskWalk *t, uint32_t offset, uint64_t now) {
    unsigned i = task_slot(t, offset);
    struct TaskVisit v = {now, t->children, t->current, i, ++t->rows[i].calls,
                          t->generation, ++t->depth};
    ++t->visits;
    t->current = i;
    t->children = 0;
    return v;
}
static inline uint64_t task_end(struct TaskWalk *t, struct TaskVisit v, uint64_t now) {
    if (v.generation != t->generation) return 0;
    /* An unwound child never returned through this hook. Do not assign
     * the missing interval to its parent or carry it into the next update. */
    if (t->depth != v.depth || now < v.start || now - v.start < t->children) {
        ++t->lost;
        t->depth = v.depth - 1;
        t->children = v.sibling_time + (now >= v.start ? now - v.start : 0);
        t->current = v.parent;
        return 0;
    }
    uint64_t elapsed = now - v.start, self = elapsed - t->children;
    struct TaskRow *r = &t->rows[v.index];
    r->self += self;
    if (self > r->longest) { r->longest = self; r->longest_visit = v.visit; }
    --t->depth;
    t->children = v.sibling_time + elapsed;
    t->current = v.parent;
    return elapsed;
}
static inline void task_rank(struct TaskPeak *p, const struct TaskWalk *t, uint64_t ordinal) {
    *p = (struct TaskPeak){.wall=t->children, .ordinal=ordinal, .visits=t->visits,
                           .unknown=t->unknown, .lost=t->lost, .unattributed=t->children};
    for (unsigned i = 0; i <= TASK_CLASSES; ++i) {
        struct TaskRow r = t->rows[i];
        if (!r.calls) continue;
        if (r.self <= p->unattributed) p->unattributed -= r.self;
        else { p->unattributed = 0; ++p->lost; }
        ++p->classes;
        for (unsigned j = 0; j < TASK_TOP; ++j) {
            if (r.self <= p->top[j].self) continue;
            struct TaskRow prev = p->top[j];
            p->top[j] = r;
            r = prev;
        }
    }
}
