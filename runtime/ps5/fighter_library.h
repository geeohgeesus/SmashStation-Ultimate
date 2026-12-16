/* Host services needed by the recompiled 13.0.5 stock fighter, item and common modules. */
#pragma once
#include "module.h"

#define PS5_FIGHTER_ABI 1
typedef struct Ps5FighterHost {
    u32 abi, size, cpu_size, module_size;
    GuestFn *(*lookup)(u64);
    GuestFn *(*lookup_cached)(u64, RtCache *);
    int (*call_landing)(Cpu *, GuestFn *, u64, u64);
    int (*lookup_landing)(Cpu *, u64, u64, u64);
    void (*trap)(Cpu *, u64, const char *);
    void (*control_fighter)(Cpu *, GuestFn *);
    void *(*fill)(void *, int, size_t);
} Ps5FighterHost;

typedef const RtModule *Ps5FighterEntry(const Ps5FighterHost *);
