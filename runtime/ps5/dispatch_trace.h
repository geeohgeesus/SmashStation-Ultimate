#pragma once
#include <stdint.h>

/* For a test build only. Retain the innermost runtime-to-game calls on
 * this thread without reading a suspended stack. Recursion saves and
 * restores the overwritten address. Never retain arguments or data. */
enum { SSU_CALL_DEPTH = 8 };
struct SsuDispatchTrace {
    uint64_t call[SSU_CALL_DEPTH];
    unsigned depth;
};
struct SsuDispatchScope {
    uint64_t saved;
    unsigned depth;
};
static inline struct SsuDispatchScope ssu_enter_call(struct SsuDispatchTrace *trace, uint64_t target) {
    unsigned depth = __atomic_load_n(&trace->depth, __ATOMIC_RELAXED);
    uint64_t *slot = &trace->call[depth % SSU_CALL_DEPTH];
    struct SsuDispatchScope scope = {__atomic_load_n(slot, __ATOMIC_RELAXED), depth};
    __atomic_store_n(slot, target, __ATOMIC_RELAXED);
    __atomic_store_n(&trace->depth, depth + 1, __ATOMIC_RELEASE);
    return scope;
}
static inline void ssu_leave_call(struct SsuDispatchTrace *trace, struct SsuDispatchScope scope) {
    __atomic_store_n(&trace->depth, scope.depth, __ATOMIC_RELEASE);
    __atomic_store_n(&trace->call[scope.depth % SSU_CALL_DEPTH], scope.saved, __ATOMIC_RELAXED);
}
