#pragma once
/* SSU private match diagnostics. Only process-local ordinal and progress
 * counters are published. Worker paths never format, log, allocate a buffer,
 * call a clock or take a lock. Each worker owns its row until it exits.
 * Bulk samples are approximate. Read two to distinguish a wait from a loop. */
#include <stdint.h>
#define FZ_R(n) __atomic_load_n(&(n), __ATOMIC_RELAXED)
#define FZ_W(n,v) __atomic_store_n(&(n),(v),__ATOMIC_RELAXED)
#define FZ_BUMP(n) FZ_W(n,FZ_R(n)+1u)  /* single writer only */
enum { FZ_LIMIT=160 };
enum { FZ_GAME=1, FZ_HELPER, FZ_COMMAND, FZ_DISPLAY };
enum { FZ_NONE, FZ_FRAME, FZ_KICK, FZ_TREE, FZ_FIGHTER, FZ_PLUGIN,
       FZ_NEW_FIBER, FZ_SWITCH, FZ_IDLE, FZ_JOB, FZ_SUBMIT, FZ_RETIRE,
       FZ_NOTIFY, FZ_GET_JOB, FZ_PICK, FZ_SHOW, FZ_GIVE, FZ_SHADER };
enum { FZ_RUN, FZ_EVENTS, FZ_MUTEX, FZ_CONDITION, FZ_ADDRESS, FZ_SLEEP,
       FZ_QUEUE, FZ_SPACE, FZ_IMAGE, FZ_SEND, FZ_FLIP, FZ_FRAME_FENCE,
       FZ_PICTURE_FENCE, FZ_RESULTS_FENCE, FZ_COMPUTE, FZ_GET_BUFFER,
       FZ_JOB_SLEEP, FZ_WAKE, FZ_QUEUE_LOCK, FZ_FIBER_LOCK, FZ_STACK_POOL };
typedef struct __attribute__((aligned(64))) {
    unsigned owner, serial, role; /* owner is used only for local comparisons */
    unsigned phase, steps, wait, group, call, last, calls, caller;
    unsigned switches, fiber, callback, slot, lines, task, frames;
    uint64_t target;
} FzWorker;
typedef struct {
    FzWorker rows[FZ_LIMIT];
    unsigned serial, full;
    uint64_t queued, entered, returned, finished, flips, empty, pending, taken, issued, blocked;
    unsigned fresh, reused, wraps, pooled, hits, misses, discharges;
    unsigned game, game_frames, kick_start, kick_end, tree_start, tree_end, fighters, tasks;
} FzStats;
extern FzStats ssu_fz;
extern _Thread_local FzWorker *ssu_fz_self;
static inline void fz_register(unsigned role, unsigned owner) {
    if (!owner || ssu_fz_self) return;
    for (unsigned i=0;i<FZ_LIMIT;i++) {
        FzWorker *r=&ssu_fz.rows[i];
        unsigned free_id=0;
        if (!__atomic_compare_exchange_n(&r->owner,&free_id,owner,0,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED)) continue;
        FZ_W(r->role,role);
        FZ_W(r->phase,0); FZ_W(r->steps,0); FZ_W(r->wait,0); FZ_W(r->group,0);
        FZ_W(r->call,0); FZ_W(r->last,0); FZ_W(r->calls,0); FZ_W(r->caller,0);
        FZ_W(r->switches,0); FZ_W(r->fiber,0); FZ_W(r->callback,0); FZ_W(r->slot,0);
        FZ_W(r->lines,0); FZ_W(r->task,0); FZ_W(r->frames,0); FZ_W(r->target,0);
        ssu_fz_self=r;
        __atomic_store_n(&r->serial,__atomic_add_fetch(&ssu_fz.serial,1,__ATOMIC_RELAXED),__ATOMIC_RELEASE);
        return;
    }
    __atomic_add_fetch(&ssu_fz.full,1,__ATOMIC_RELAXED);
}
static inline void fz_leave(void) {
    FzWorker *r=ssu_fz_self;
    if (!r) return;
    ssu_fz_self=0;
    __atomic_store_n(&r->serial,0,__ATOMIC_RELEASE);
    __atomic_store_n(&r->owner,0,__ATOMIC_RELEASE);
}
static inline unsigned fz_serial(unsigned owner) {
    if (!owner) return 0;
    for (unsigned i=0;i<FZ_LIMIT;i++) {
        FzWorker *r=&ssu_fz.rows[i];
        unsigned serial=__atomic_load_n(&r->serial,__ATOMIC_ACQUIRE);
        if (serial && FZ_R(r->owner)==owner) return serial;
    }
    return UINT32_MAX;
}
static inline void fz_phase(unsigned step) {
    FzWorker *r=ssu_fz_self;
    if (r) { FZ_W(r->phase,step); FZ_BUMP(r->steps); }
}
static inline void fz_wait(unsigned wait, uint64_t target) {
    FzWorker *r=ssu_fz_self;
    if (r) { FZ_W(r->target,target); FZ_W(r->wait,wait); FZ_BUMP(r->steps); }
}
/* A suspend/resume or a new round must not count toward a timeout. */
typedef struct { uint64_t last, changed, frames; unsigned round, reports; } FzClock;
static inline int fz_poll(FzClock *c,uint64_t ms,uint64_t frames,unsigned round,int active) {
    static const unsigned delays[]={3000,7000,15000,30000};
    if (!active || !frames || !round || c->round!=round || ms<c->last ||
        ms-c->last>3500 || frames!=c->frames) {
        int recovered=c->reports && frames!=c->frames && round==c->round && active;
        *c=(FzClock){ms,ms,frames,active?round:0,0};
        return recovered?-1:0;
    }
    c->last=ms;
    if (c->reports>=sizeof delays/sizeof delays[0] || ms-c->changed<delays[c->reports]) return 0;
    return (int)++c->reports;
}
