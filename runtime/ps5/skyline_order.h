#pragma once
#include "mod_rules.h"

/* Use the verified, linked table in memory. Never reopen a mod-supplied
 * plugins.txt or load a path from it. Only a local, unchanged mount qualifies. */
static inline int ssu_skyline_active(void) {
    const char *set = ssu_local_set();
    const char *built = getenv("SSU_SKYLINE_GENERATION");
    return set && built && !strcmp(set, built);
}

static inline int ssu_skyline_order(const char **list, int (*linked)(const char *)) {
    static const char *const deps[] = {"nro_hook", "one_slot_eff", "smashline", "the_csk_collection"};
    static const char *const mods[] = {"thevisitorluigiiceball", "ultimate_shadow"};
    if (!ssu_skyline_active()) return 0;
    int n = 0;
    for (size_t i = 0; i < sizeof deps / sizeof *deps; i++) {
        if (!linked(deps[i])) return 0;
        list[n++] = deps[i];
    }
    int first = n;
    for (size_t i = 0; i < sizeof mods / sizeof *mods; i++)
        if (linked(mods[i])) list[n++] = mods[i];
    return n == first ? 0 : n;
}
