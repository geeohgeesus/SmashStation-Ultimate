#pragma once
#include <stddef.h>
#include "../module.h"

/* Only the pinned One Slot Effects build in skyline_build.RELEASES. Its two
 * leaf callbacks read the current object or clear it. Neither modifies the
 * inline context. Other revisions, detours and unrecognised exports use the
 * normal guest callback. Never infer a callback from a battle site alone. */
typedef struct {
    GuestFn **entry;
    GuestFn *original;
    u64 object_id;
    int clear;
} SsuEffectTracker;

static inline SsuEffectTracker ssu_effect_binding(const RtModule *mod, u64 addr,
                                                   GuestFn **table) {
    u64 off = addr - mod->base;
    if ((off != 0x9bb4 && off != 0x9bf4) || !mod->name || strcmp(mod->name, "one_slot_eff") ||
        !mod->build_id || strcmp(mod->build_id, "094A6F4BC185149F38FCE2212966BEA994063E57BC0E4D60DB8FEF4709D096A4") ||
        mod->text_size != 0x1f000 || mod->image_size < 0x52fb4 || !table)
        return (SsuEffectTracker){0};
    int clear = off == 0x9bf4;
    const char *name = clear ? "unset_current_exe_obj" : "set_current_exe_obj";
    for (u32 j = 0; j < mod->export_count; ++j) {
        if (mod->exports[j].addr != addr || strcmp(mod->exports[j].name, name)) continue;
        for (u32 k = 0; k < mod->func_count; ++k) {
            const RtFunc *fn = mod->funcs + k;
            if (fn->addr == addr && fn->fn)
                return (SsuEffectTracker){table + (off >> 2), fn->fn, mod->base + 0x52fb0, clear};
        }
        break;
    }
    return (SsuEffectTracker){0};
}

static inline int ssu_effect_apply(Cpu *c, const SsuEffectTracker *tracker) {
    /* A later plugin may redirect an existing function. Check the live
     * dispatch table each time, including when the same hook runs twice. */
    if (!tracker->entry || __atomic_load_n(tracker->entry, __ATOMIC_ACQUIRE) != tracker->original)
        return 0;
    /* Preserve even the guest scratch bytes and the order of memory accesses.
     * Only the copy back and the temporary register swap can be elided. */
    u64 ctx = (c->sp - 0x400) & ~15ull;
    memcpy(RT_HOST(ctx), c, offsetof(Cpu, fpcr));
    st32(tracker->object_id, tracker->clear ? 0x50000000u : ld32(c->x[0] + 8));
    return 1;
}

SsuEffectTracker ps5_effect_tracker(u64 callback);
