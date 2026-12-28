#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static inline const char *ssu_checked_set(const char *name) {
    if (!name || strncmp(name,"set-",4)) return NULL;
    size_t n = strspn(name+4,"0123456789");
    return n && n <= 20 && !name[n+4] ? name : NULL;
}

static inline const char *ssu_local_set(void) {
    const char *mode = getenv("OPENSMASH_SESSION_MODE");
    return mode && !strcmp(mode,"local") ? ssu_checked_set(getenv("SSU_LOCAL_MOD_SET")) : NULL;
}

/* Only data generated for the mounted overlay. Live texture changes remain
 * local so a running online selection never differs from the JOIN list. */
static inline const char *ssu_resource_set(void) {
    const char *mode = getenv("OPENSMASH_SESSION_MODE");
    if (mode && (!strcmp(mode, "online") || !strcmp(mode, "ready")))
        return ssu_checked_set(getenv("SSU_ONLINE_MOD_SET"));
    return ssu_local_set();
}

static inline const char *ssu_gameplay_set(void) {
    const char *local = ssu_local_set();
    if (local) return local;
    const char *set = ssu_resource_set();
    const char *matched = getenv("SSU_MATCHED_GAMEPLAY_SET");
    return set && matched && !strcmp(set, matched) ? set : NULL;
}

static inline int ssu_rule_module(const char *module) {
    if (strcmp(module,"lua2cpp_luigi")) return 0;
    const char *rules = getenv("SSU_MOD_RULES");
    return rules && !strcmp(rules,"ice_ball_c01") && ssu_gameplay_set();
}

static inline uint64_t ssu_element(uint64_t attr, const char *agent, int slot) {
    /* Hash40 for collision_attr_fire and collision_attr_ice. */
    if (attr == UINT64_C(0x13beb18342) && slot == 1 && !strcmp(agent,"luigi_fireball"))
        return UINT64_C(0x12c7990841);
    return attr;
}

/* Hash40s sent by the two directions of the projectile's effect script.
 * The owner, slot and effect must all agree, even in a mirror match. */
static inline int ssu_projectile_tint(uint64_t effect, const char *agent, int slot) {
    return (effect == UINT64_C(0x11792d62a0) || effect == UINT64_C(0x1183225fc3)) &&
           slot == 1 && !strcmp(agent, "luigi_fireball");
}
