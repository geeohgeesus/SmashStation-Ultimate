/* Compare the actual PC relay's JOIN block and Battle Arena key with the
 * console binding. No accounts, game data, network, or client reimplementation. */
#define SSU_NET_MOD_TEST
#include "../../runtime/net_relay.c"
#include "../../runtime/net_region.c"
#include "../../runtime/ps5/mod_rules.h"
#include <assert.h>

const char *rt_data_dir = "dump/modules";
const RtModule rt_module_main = {.build_id = "TEST"};
static int code;
int rt_code_patches_on(void) { return code; }
int settings_online(void) { return 0; }
int settings_line_read(const char *a, char *b, int n) { return 0; }
int settings_line_write(const char *a, const char *b) { return 0; }
const char *config_path(enum ConfigFile file) { return "unused"; }
u64 rt_now_ns(void) { return 0; }

int main(int argc, char **argv) {
    assert(argc >= 3 && !((argc-3)%2));
    int patches = atoi(argv[2]), count = (argc-3)/2;
    code = patches < 0 ? count != 0 : patches;
    char pc_key[32], ps5_key[32];
    net_part_key(pc_key, sizeof pc_key);
    int n = mod_set_len;
    u8 pc[MOD_SET_MAX];
    memcpy(pc, mod_set, n);
    printf("%s ", pc_key);
    for (int j = 0; j < n; ++j) printf("%02x", pc[j]);
    puts("");
#ifndef SSU_REFERENCE
    SsuNetMod roots[64] = {0};
    assert(count <= 64);
    /* Read the launcher's streamed (root index, length, relative path) records.
     * The PC side walks its own folders independently. */
    for (int j = 0; j < count; ++j) roots[j].name = argv[4+2*j];
    char line[1200];
    while (fgets(line, sizeof line, stdin)) {
        int j, start = 0;
        unsigned long long bytes;
        assert(sscanf(line, "%d %llu %n", &j, &bytes, &start) == 2);
        assert(j >= 0 && j < count && start > 0);
        line[strcspn(line, "\n")] = 0;
        assert(ssu_net_mod_file(&roots[j], line + start, bytes));
    }
    int ok = ssu_prepare_net_mods(roots, count, patches);
    if (!strcmp(argv[1], "invalid")) return ok ? 1 : 0;
    assert(ok);
    net_part_key(ps5_key, sizeof ps5_key);
    int same = !strcmp(argv[1], "same");
    assert(mod_sets_same(pc, mod_set) == same);
    assert((!strcmp(pc_key, ps5_key)) == same);
    if (same) {
        assert(n == mod_set_len && !memcmp(pc, mod_set, n));
    } else {
        Mod theirs[MODS_MAX], ours[MODS_MAX];
        char why[512] = "";
        int nt = mods_read(pc, n, theirs, MODS_MAX);
        int no = mods_read(mod_set, mod_set_len, ours, MODS_MAX);
        assert(nt >= 0 && no >= 0);
        mods_diff_text(theirs, nt, ours, no, "this room", why, sizeof why);
        assert(*why);
    }
    setenv("OPENSMASH_SESSION_MODE", "ready", 1);
    setenv("SSU_ONLINE_MOD_SET", "set-123", 1);
    setenv("SSU_MOD_RULES", "ice_ball_c01", 1);
    assert(ssu_resource_set() && !ssu_local_set() && !ssu_rule_module("lua2cpp_luigi"));
    setenv("OPENSMASH_SESSION_MODE", "online", 1);
    assert(ssu_resource_set() && !ssu_local_set() && !ssu_rule_module("lua2cpp_luigi"));
#endif
    return 0;
}
