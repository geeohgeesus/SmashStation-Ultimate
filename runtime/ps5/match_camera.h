#pragma once
#include "../module.h"

/* 13.0.5 main. The fight camera manager outlives its current camera while
 * the results scene takes over. The mode predicate already returns false
 * without a manager. An empty camera slot has the same meaning. Sample each
 * link once, since checking and then calling the old reader would load the
 * slot twice. Preserve both outputs, including the zero extension of w8. */
#define SSU_CAMERA_QUERY 0x7100696bb0ull
#define SSU_CAMERA_MANAGER 0x71052b8f00ull

#ifdef SSU_TEST_FIGHT_PROFILE
static unsigned ssu_empty_camera_queries;
#endif

static inline void ssu_read_camera_mode(Cpu *c, u64 manager_slot) {
    u64 manager = lda64(manager_slot);
    u64 camera = manager ? lda64(manager) : 0;
    u32 state = camera ? ld32(camera + 4) : 0;
    c->x[0] = state == 2;
    c->x[8] = state;
#ifdef SSU_TEST_FIGHT_PROFILE
    if (manager && !camera)
        __atomic_fetch_add(&ssu_empty_camera_queries, 1, __ATOMIC_RELAXED);
#endif
}

static void ssu_camera_mode(Cpu *c) {
    ssu_read_camera_mode(c, SSU_CAMERA_MANAGER);
}

/* Resolve only the original main-table entry, before the first cached
 * lookup. A build with an explicit plugin hook keeps its own route. */
static inline GuestFn *ssu_camera_binding(const RtModule *mod, const RtFunc *entry,
                                          const char *build, int hooked) {
    if (entry->addr != SSU_CAMERA_QUERY || !entry->fn || hooked ||
        mod->base != 0x7100000000ull || !mod->name || strcmp(mod->name, "main") ||
        !mod->build_id || strcmp(mod->build_id, build) ||
        mod->text_size <= SSU_CAMERA_QUERY - mod->base ||
        mod->image_size < SSU_CAMERA_MANAGER - mod->base + sizeof(u64))
        return entry->fn;
    return ssu_camera_mode;
}
