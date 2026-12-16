/* Horizon's application address layout and svcGetInfo contract. The caller
 * supplies its mapped image/heap usage and its clock. */
#pragma once
#include "fight_test.h"

#include "guest_address.h"

static inline uint32_t guest_get_info(uint32_t id, uint64_t sub, uint64_t used,
                                      uint64_t (*clock_ns)(void), uint64_t *out) {
    switch (id) {
    case 0: *out = 0x7; break;                      /* application cores */
    case 1: *out = 0x0FFFFFFFF0000000ull; break;   /* priorities 28..59 */
    case 2: *out = ALIAS_BASE; break;
    case 3: *out = ALIAS_SIZE; break;
    case 4: *out = HEAP_BASE; break;
    case 5: *out = HEAP_LIMIT; break;
    case 6: case 21: *out = 0xCD500000ull; break;
    case 7: case 22: *out = used; break;
    case 8: *out = 0; break;
    case 11: {
        static int fixed = -1;
        static uint64_t seed;
        if (fixed < 0) fixed = fixed_seed_parse(getenv("SSBU_FIXED_SEED"), &seed);
        *out = fixed ? fixed_entropy(seed, sub) : 0x9E3779B97F4A7C15ull * (sub + 1) ^ clock_ns();
        break;
    }
    case 12: *out = ASPACE_BASE; break;
    case 13: *out = ASPACE_SIZE; break;
    case 14: *out = STACK_BASE; break;
    case 15: *out = STACK_SIZE; break;
    case 16: *out = 0x1000000; break;
    case 17: *out = 0; break;
    case 18: *out = 0x01006A800016E000ull; break;
    case 20: *out = 0; break;
    case 23: *out = 1; break;
    default: return 0xF001;  /* InvalidEnum */
    }
    return 0;
}
