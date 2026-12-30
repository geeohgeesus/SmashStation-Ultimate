#pragma once
#include "mod_rules.h"

/* An offline comparison build can omit a single exact guest module.
 * Do not edit the library, change plugin priority, or alter matched games. */
static inline int ssu_local_comparison(const char *name) {
#ifdef SSU_TEST_LOCAL_PLUGIN
    return ssu_local_set() && !strcmp(name, SSU_TEST_LOCAL_PLUGIN);
#else
    (void)name;
    return 0;
#endif
}

/* Use the verified, linked table in memory. Never reopen a mod-supplied
 * plugins.txt or load a path from it. Online mounts must match the JOIN list. */
static inline int ssu_skyline_active(void) {
    const char *set = ssu_gameplay_set();
    const char *built = getenv("SSU_SKYLINE_GENERATION");
    return set && built && !strcmp(set, built);
}

/* A stage-only build has two inline callbacks but no guest plugins. */
static inline int ssu_stage_only(void) {
    const char *stages = getenv("SSU_STAGE_GENERATION");
    const char *flag = getenv("SSU_STAGE_ONLY");
    return flag && !strcmp(flag, "1") && ssu_skyline_active() &&
           stages && !strcmp(stages, ssu_gameplay_set());
}

/* The compiler emits the stock roster first, then the four dependencies,
 * then the selected guest modules. Never learn module names from a path. */
static inline int ssu_skyline_order(const char **list, const char *(*linked)(unsigned)) {
    static const char *const deps[] = {"nro_hook", "one_slot_eff", "smashline", "the_csk_collection"};
    if (!ssu_skyline_active() || ssu_stage_only()) return 0;
    int n = 0;
    for (unsigned i = 0; ; ++i) {
        const char *name = linked(i);
        if (!name) break;
        if (!n && strcmp(name, deps[0])) continue;
        if (n >= 64) return 0;
        if (n < 4) {
            if (strcmp(name, deps[n])) return 0;
        } else if (strcmp(name, "thevisitorluigiiceball") && strcmp(name, "ultimate_shadow") &&
                   (strncmp(name, "gb_", 3) || strlen(name) != 67 ||
                    strspn(name + 3, "0123456789abcdef") != 64)) {
            return 0;
        }
        for (int j = 0; j < n; ++j) if (!strcmp(name, list[j])) return 0;
        list[n++] = name;
    }
    /* Slot effects can use the four standard modules without a moveset. */
    const char *effects = getenv("SSU_EFFECTS_GENERATION");
    if (effects) {
        if (n != 4 || strcmp(effects, ssu_gameplay_set())) return 0;
    } else if (n <= 4) return 0;
    /* OpenSmash HDR_PLUGINS. ARCropolis is native, the stage modules
     * belong to the verified HDR pack. Keep the link layout unchanged. */
    const char *hdr = getenv("SSU_HDR_MODE");
    if (hdr && !strcmp(hdr, "1")) {
        list[1] = list[2]; /* Smashline immediately after NRO Hook */
        for (int j = 4; j < n; j++) list[j - 2] = list[j];
        n -= 2;
    }
    return n;
}
