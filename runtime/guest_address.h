#pragma once
#include <stdint.h>

/* ---- guest address space ---------------------------------------------------------
 * Everything the guest can see lives below 2^39, as on the console. */
#define NATIVE_BASE  0x7300000000ull   /* guest addresses standing for native functions */
#define HEAP_BASE    0x7400000000ull   /* svcSetHeapSize */
#define HEAP_LIMIT   0x200000000ull
#define ALIAS_BASE   0x6000000000ull   /* 64 GiB, as on the console: the game reserves 62 GiB of it */
#define ALIAS_SIZE   0x1000000000ull
#define STACK_BASE   0x7700000000ull   /* thread stacks mapped by svcMapMemory, and the main stack */
#define STACK_SIZE   0x80000000ull
#define KERNEL_BASE  0x7780000000ull   /* thread-local regions */
#define SHARED_BASE  0x7800000000ull   /* memory system services share with the game (fonts) */
#define ASPACE_BASE  0x8000000ull
#define ASPACE_SIZE  0x7FF8000000ull

typedef struct GuestRegion {
    uint64_t base, size;
    uint32_t state, perm;
} GuestRegion;

/* QueryMemory receives sorted, disjoint mappings. A gap is returned as a
 * single free region running up to the next mapping or the address limit. */
static inline GuestRegion guest_query_region(const GuestRegion *regions, uint32_t count, uint64_t address) {
    const uint64_t end = ASPACE_BASE + ASPACE_SIZE;
    if (address >= end) {
        GuestRegion inaccessible = {end, 0 - end, 0x10, 0};
        return inaccessible;
    }
    uint32_t i = 0, hi = count;
    while (i < hi) {
        uint32_t mid = i + (hi - i) / 2;
        if (regions[mid].base + regions[mid].size <= address) i = mid + 1;
        else hi = mid;
    }
    if (i < count && regions[i].base <= address) return regions[i];
    uint64_t prev = i ? regions[i - 1].base + regions[i - 1].size : 0;
    uint64_t next = i < count ? regions[i].base : end;
    GuestRegion free_region = {prev, next - prev, 0, 0};
    return free_region;
}
