/* Sites 1..24 are three callbacks per method. 25 is the selected method,
 * 26 a fallback, 27 the handoff, 28 its parent and 29 the enclosing calls.
 * Sites 30..137 are the 108 step calls, 138 is the step itself.
 * 139..152 are the 14 calls in step #9, 153..156 are two helpers,
 * 157..371 are 50 candidate methods and 372..411 their shared helper.
 * Counters belong only to the innermost timed call. No dynamic allocation.
 * All site times are elapsed. CPU is read only at the outer update boundary. */
#pragma once
#include <stdint.h>
#include <string.h>

enum { JOB_SITES = 411, JOB_HASH_BITS = 9, JOB_TARGETS = 1u << JOB_HASH_BITS,
       JOB_BANDS = 3, JOB_WORDS = (JOB_SITES + 63) / 64, JOB_FRAME_MAX = 8 };
_Static_assert(JOB_WORDS == 7, "Check the printed job mask");
_Static_assert(JOB_FRAME_MAX < 32, "Frame occupancy must fit one word");
struct JobRow {
    uint64_t self, inclusive, longest, longest_inclusive;
    uint64_t exception_ns;
    uint32_t calls, target, peak_at;
    uint32_t reads, bypass, throws, waits, yields;
};
struct JobTarget {
    uint64_t self, inclusive, longest_inclusive;
    uint32_t target, calls;
    unsigned site, parent;
};
struct JobSample {
    struct JobRow site[JOB_SITES];
    struct JobTarget targets[JOB_TARGETS];
    uint64_t wall, cpu, covered;
    unsigned roots, calls, overflow;
};
struct JobWalk {
    struct JobSample data;
    uint64_t children;
    unsigned depth, generation, lost, active;
};
/* The ordinal comes from the outer timer. A rejected root leaves a gap
 * instead of moving later samples into the wrong frame position. Only
 * occupied slots are copied or written. Never clear the whole array per frame. */
struct JobFrame {
    unsigned valid, peak;
    struct JobSample step[JOB_FRAME_MAX];
};
static inline void job_frame_reset(struct JobFrame *f) {
    f->valid = f->peak = 0;
}
static inline void job_frame_put(struct JobFrame *f, const struct JobSample *s,
                                 uint64_t ordinal, int peak) {
    if (peak) f->peak = 0;
    if (ordinal == 0 || ordinal > JOB_FRAME_MAX || !s || s->roots != 1) return;
    unsigned slot = (unsigned)ordinal - 1;
    f->step[slot] = *s;
    f->valid |= 1u << slot;
    if (peak) f->peak = (unsigned)ordinal;
}
static inline void job_frame_copy(struct JobFrame *out, const struct JobFrame *f) {
    out->valid = f->valid;
    out->peak = f->peak;
    for (unsigned i = 0; i < JOB_FRAME_MAX; i++)
        if (f->valid & (1u << i)) out->step[i] = f->step[i];
}
/* Band 3 retains the previous peak semantics. Band 4 is the independent
 * interval maximum. Other frame slots get bands 5..12 in original order. */
static inline unsigned job_frame_band(const struct JobFrame *f, unsigned slot) {
    return f->peak == slot + 1 ? JOB_BANDS : JOB_BANDS + 2 + slot;
}
static inline void job_mask(const struct JobSample *s, unsigned long long mask[JOB_WORDS]) {
    for (unsigned i = 0; i < JOB_WORDS; ++i) mask[i] = 0;
    for (unsigned i = 0; i < JOB_SITES; ++i)
        if (s->site[i].calls) mask[i / 64] |= 1ull << (i % 64);
}
struct JobVisit {
    uint64_t start, siblings;
    unsigned depth, generation, parent;
};
static inline void job_reset(struct JobWalk *w) {
    unsigned next = w->generation + 1;
    memset(w, 0, sizeof *w);
    w->generation = next;
}
static inline struct JobVisit job_begin(struct JobWalk *w, uint64_t now) {
    struct JobVisit v = {now, w->children, ++w->depth, w->generation, w->active};
    w->children = 0;
    w->active = 0;
    return v;
}
static inline struct JobVisit job_enter(struct JobWalk *w, unsigned site, uint64_t now) {
    struct JobVisit v = job_begin(w, now);
    if (site && site <= JOB_SITES) w->active = site;
    else ++w->lost;
    return v;
}
static inline struct JobRow *job_current(struct JobWalk *w) {
    return w->active && !w->lost ? &w->data.site[w->active - 1] : NULL;
}
/* Generated from the verified dispatch sites in battle_profile.py.
 * Tests compare every entry. Direct sites already have an unambiguous
 * destination and do not need hash probes. */
static inline int job_tracks_target(unsigned site) {
    static const uint64_t enabled[JOB_WORDS] = {
        0x0002a260ffffffffull,
        0x0000000000000000ull,
        0x410b000167025800ull,
        0x0dd7000779645beeull,
        0xac400002c7c4e860ull,
        0x249059000b5e0160ull,
        0x0000000000424222ull
    };
    if (!site || site > JOB_SITES) return 0;
    return (int)((enabled[(site-1)/64] >> ((site-1)%64)) & 1u);
}
static inline void job_target(struct JobSample *s, unsigned site, unsigned parent,
                              uint32_t target, uint64_t self, uint64_t inclusive,
                              uint64_t longest_inclusive, unsigned calls) {
    if (!job_tracks_target(site)) return;
    unsigned slot = ((target >> 2) * 2654435761u + site * 2246822519u
                     + parent * 3266489917u) >> (32 - JOB_HASH_BITS);
    for (unsigned n = 0; n < JOB_TARGETS; ++n) {
        struct JobTarget *t = &s->targets[(slot + n) & (JOB_TARGETS - 1)];
        if (!t->calls || (t->site == site && t->parent == parent && t->target == target)) {
            t->target = target;
            t->site = site;
            t->parent = parent;
            t->self += self;
            t->inclusive += inclusive;
            if (longest_inclusive > t->longest_inclusive) t->longest_inclusive = longest_inclusive;
            t->calls += calls;
            return;
        }
    }
    s->overflow += calls; /* Site counts/times stay complete. */
}
static inline void job_add(struct JobRow *r, uint64_t self, uint64_t elapsed,
                           unsigned calls, uint64_t peak, uint64_t peak_inclusive,
                           uint32_t target, uint32_t peak_at) {
    r->self += self;
    r->inclusive += elapsed;
    if (peak_inclusive > r->longest_inclusive) r->longest_inclusive = peak_inclusive;
    if (!r->calls || peak > r->longest) {
        r->longest = peak;
        r->target = target;
        r->peak_at = peak_at;
    }
    r->calls += calls;
}
static inline void job_end(struct JobWalk *w, struct JobVisit v, unsigned site,
                           uint32_t target, uint64_t now) {
    if (w->generation != v.generation) return;
    if (w->depth != v.depth || !site || site > JOB_SITES || (w->active && w->active != site) ||
        now < v.start || now - v.start < w->children) {
        ++w->lost;
        return;
    }
    uint64_t elapsed = now - v.start;
    uint64_t self = elapsed - w->children;
    struct JobRow *r = &w->data.site[site - 1];
    job_add(r, self, elapsed, 1, self, elapsed, target, r->calls + 1);
    job_target(&w->data, site, v.parent, target, self, elapsed, elapsed, 1);
    ++w->data.calls;
    --w->depth;
    w->active = v.parent;
    w->children = v.siblings + elapsed;
}
static inline int job_finish(struct JobWalk *w, uint64_t wall, uint64_t cpu) {
    if (w->lost || w->depth || w->children > wall) return 0;
    uint64_t sum = 0;
    for (unsigned i = 0; i < JOB_SITES; ++i) sum += w->data.site[i].self;
    if (sum != w->children) return 0;
    w->data.covered = sum;
    w->data.wall = wall;
    w->data.cpu = cpu;
    w->data.roots = 1;
    return 1;
}
static inline unsigned job_band(uint64_t wall) {
    return wall < 12000000 ? 0 : wall < 20000000 ? 1 : 2;
}
/* Preserve a whole individual update, even if the slowest frame contained
 * two shorter updates. Never merge this sample into the duration bands. */
static inline void job_keep_longest(struct JobSample *peak, const struct JobSample *s) {
    if (s->roots == 1 && (!peak->roots || s->wall > peak->wall)) *peak = *s;
}
static inline void job_merge(struct JobSample *out, const struct JobSample *s) {
    out->roots += s->roots;
    out->wall += s->wall;
    out->cpu += s->cpu;
    out->calls += s->calls;
    out->covered += s->covered;
    out->overflow += s->overflow;
    for (unsigned i = 0; i < JOB_SITES; ++i) {
        const struct JobRow *r = &s->site[i];
        if (!r->calls) continue;
        struct JobRow *d = &out->site[i];
        job_add(d, r->self, r->inclusive, r->calls, r->longest, r->longest_inclusive,
                r->target, r->peak_at);
        d->reads += r->reads;
        d->bypass += r->bypass;
        d->throws += r->throws;
        d->exception_ns += r->exception_ns;
        d->waits += r->waits;
        d->yields += r->yields;
    }
    for (unsigned i = 0; i < JOB_TARGETS; ++i) {
        const struct JobTarget *t = &s->targets[i];
        if (t->calls) job_target(out, t->site, t->parent, t->target, t->self,
                                 t->inclusive, t->longest_inclusive, t->calls);
    }
}
