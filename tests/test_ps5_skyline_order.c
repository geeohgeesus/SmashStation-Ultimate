#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include "../runtime/ps5/skyline_order.h"

static const char *modules[] = {
    "stock", "nro_hook", "one_slot_eff", "smashline", "the_csk_collection", NULL, NULL
};

static const char *linked(unsigned i) {
    return modules[i];
}

int main(void) {
    const char *list[64];
    setenv("OPENSMASH_SESSION_MODE", "local", 1);
    setenv("SSU_LOCAL_MOD_SET", "set-1", 1);
    setenv("SSU_SKYLINE_GENERATION", "set-1", 1);
    assert(!ssu_local_comparison("ultimate_shadow"));
#ifdef SSU_TEST_LOCAL_PLUGIN
    assert(ssu_local_comparison(SSU_TEST_LOCAL_PLUGIN));
    assert(!ssu_local_comparison(SSU_TEST_LOCAL_PLUGIN "_extra"));
#else
    assert(!ssu_local_comparison("gb_0000000000000000000000000000000000000000000000000000000000000000"));
#endif
    unsetenv("SSU_HDR_MODE");
    unsetenv("SSU_STAGE_ONLY");
    unsetenv("SSU_EFFECTS_GENERATION");
    assert(ssu_skyline_order(list, linked) == 0);
    setenv("SSU_EFFECTS_GENERATION", "set-2", 1);
    assert(ssu_skyline_order(list, linked) == 0);
    setenv("SSU_EFFECTS_GENERATION", "set-1", 1);
    assert(ssu_skyline_order(list, linked) == 4);
    modules[3] = NULL;
    assert(ssu_skyline_order(list, linked) == 0);
    modules[3] = "smashline";
    modules[5] = "ultimate_shadow";
    assert(ssu_skyline_order(list, linked) == 0);
    unsetenv("SSU_EFFECTS_GENERATION");
    assert(ssu_skyline_order(list, linked) == 5);
    modules[5] = NULL;
    setenv("OPENSMASH_SESSION_MODE", "online", 1);
#ifdef SSU_TEST_LOCAL_PLUGIN
    assert(!ssu_local_comparison(SSU_TEST_LOCAL_PLUGIN));
    setenv("OPENSMASH_SESSION_MODE", "ready", 1);
    assert(!ssu_local_comparison(SSU_TEST_LOCAL_PLUGIN));
    setenv("OPENSMASH_SESSION_MODE", "online", 1);
#endif
    setenv("SSU_EFFECTS_GENERATION", "set-1", 1);
    setenv("SSU_ONLINE_MOD_SET", "set-1", 1);
    unsetenv("SSU_MATCHED_GAMEPLAY_SET");
    assert(ssu_skyline_order(list, linked) == 0);
    setenv("SSU_MATCHED_GAMEPLAY_SET", "set-1", 1);
    assert(ssu_skyline_order(list, linked) == 4);
    return 0;
}
