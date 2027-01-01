/* Compare the actual PC relay's JOIN block and Battle Arena key with the
 * console binding. The optional room test uses loopback only. */
#include <assert.h>
#include <time.h>
#ifdef SSU_REFERENCE
/* Compile this branch with -I pointing only to a clean upstream checkout. */
#include "net_relay.c"
#include "net_region.c"
#else
#define SSU_NET_MOD_TEST
#include "../../runtime/net_relay.c"
#include "../../runtime/net_region.c"
#include "../../runtime/ps5/mod_rules.h"
#include "../../runtime/ps5/online_notice.h"
#include "../../runtime/fp_mode.h"
#include "../../runtime/ps5/skyline_order.h"

static const char *modules[] = {
    "stock", "nro_hook", "one_slot_eff", "smashline", "the_csk_collection",
    "thevisitorluigiiceball", "ultimate_shadow",
    "gb_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", NULL
};
static const char *linked(unsigned index) { return modules[index]; }

static void gameplay(void) {
    const char *names[64];
    setenv("SSU_SKYLINE_GENERATION", "set-123", 1);
    assert(!ssu_skyline_active());
    setenv("SSU_MATCHED_GAMEPLAY_SET", "set-999", 1);
    assert(!ssu_skyline_active() && !ssu_rule_module("lua2cpp_luigi"));
    setenv("SSU_MATCHED_GAMEPLAY_SET", "set-123", 1);
    assert(ssu_skyline_active() && ssu_rule_module("lua2cpp_luigi"));
    assert(ssu_skyline_order(names, linked) == 7);
    assert(!strcmp(names[6], modules[7]));
    setenv("SSU_HDR_MODE", "1", 1);
    assert(ssu_skyline_order(names, linked) == 5);
    assert(!strcmp(names[0], "nro_hook") && !strcmp(names[1], "smashline"));
    assert(!strcmp(names[2], modules[5]) && !strcmp(names[4], modules[7]));
    assert(!strcmp(ssu_hdr_code(NET_REGIONS[0].lobby), "hdr2"));
    assert(!strcmp(ssu_hdr_code(NET_REGIONS[1].lobby), "hdr1"));
    assert(!strcmp(ssu_hdr_code(NET_REGIONS[2].lobby), "hdr3"));
    assert(!ssu_hdr_code("localhost:4444"));
    unsetenv("SSU_HDR_MODE");
    assert(!ssu_hdr_code(NET_REGIONS[0].lobby));
    const char *valid = modules[7];
    modules[7] = "unknown";
    assert(!ssu_skyline_order(names, linked));
    modules[7] = modules[5];
    assert(!ssu_skyline_order(names, linked));
    modules[7] = valid;
    setenv("SSU_STAGE_GENERATION", "set-123", 1);
    setenv("SSU_STAGE_ONLY", "1", 1);
    assert(ssu_stage_only() && !ssu_skyline_order(names, linked));
    unsetenv("SSU_MATCHED_GAMEPLAY_SET");
    unsetenv("SSU_SKYLINE_GENERATION");
    unsetenv("SSU_STAGE_GENERATION");
    unsetenv("SSU_STAGE_ONLY");
}
#endif

const char *rt_data_dir = "dump/modules";
const RtModule rt_module_main = {.build_id = "TEST"};
static int code;
int rt_code_patches_on(void) { return code; }
int settings_online(void) { return 0; }
int settings_line_read(const char *a, char *b, int n) { return 0; }
int settings_line_write(const char *a, const char *b) { return 0; }
const char *config_path(enum ConfigFile file) { return "unused"; }
u64 rt_now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (u64)t.tv_sec * 1000000000ull + t.tv_nsec;
}

/* Only the enclosing game is stubbed. Both processes use the real relay,
 * joining, mod negotiation and game datagram paths of their own tree. */
int rt_upnp_add(u16 p, const char *lan, const char *what, char *pub, size_t n) { abort(); }
void rt_upnp_remove(void) {}
int ldn_in_network(u32 ip) { return 1; }
void ldn_listing(u32 seq, u32 owner, const u8 *info) {}
void ldn_list_end(u32 seq) {}
double net_heard_ago(u32 ip) { return 1e12; }
static volatile LONG received;
void vsock_deliver(u32 src, u16 sport, u32 dst, u16 dport, const void *data, u32 len) {
    if (src == dst || sport != 19001 || dport != 19002 || len != 4) return;
    if (hosting && !memcmp(data, "peer", 4))
        InterlockedExchange(&received, 1);
    if (!hosting && !memcmp(data, "host", 4))
        InterlockedCompareExchange(&received, 1, 0);
    if (!hosting && !memcmp(data, "done", 4))
        InterlockedCompareExchange(&received, 2, 1);
}

static int room_client(void) {
    int announced = 0;
    char why[1024];
    for (u64 until = rt_now_ns() + 6000000000ull; rt_now_ns() < until; Sleep(10)) {
        int state = net_join_state(why, sizeof why);
        if (state == NET_JOIN_REFUSED) {
#ifndef SSU_REFERENCE
            if (getenv("SSU_TEST_NOTICE")) {
                const char *msg = ssu_lobby_notice();
                puts(msg ? msg : "OTHER");
                reject_say(0, "", "");
                assert(!ssu_lobby_notice());
                return 2;
            }
#endif
            printf("REFUSED %s\n", why);
            return 2;
        }
        if (state != NET_JOIN_JOINED) continue;
        if (!announced) { puts("JOINED"); fflush(stdout); announced = 1; }
        u32 members[8], me = net_local_ip();
        if (net_room_members(members, 8) != 2 || !me) continue;
        u32 other = members[members[0] == me];
        assert(other && other != me);
        LONG progress = InterlockedCompareExchange(&received, 0, 0);
        if (hosting && !progress) net_send(me, 19001, other, 19002, "host", 4);
        if (!hosting && progress == 1) net_send(me, 19001, other, 19002, "peer", 4);
        if ((hosting && progress == 1) || (!hosting && progress == 2)) {
            /* Keep the host alive until the peer receives its acknowledgement. */
            if (hosting) {
                for (int i = 0; i < 3; ++i) {
                    net_send(me, 19001, other, 19002, "done", 4);
                    Sleep(10);
                }
            }
            puts("RECEIVED");
            return 0;
        }
    }
    return 3;
}

int main(int argc, char **argv) {
#ifndef SSU_REFERENCE
    if (argc == 2 && !strcmp(argv[1], "fp")) {
        uint32_t saved = fp_mode_get();
        fp_mode_set(FP_MODE_USUAL | 0x2000u | 1u);
        assert(fp_mode_check(1) && !fp_mode_check(0));
        assert((fp_mode_get() & 1u) == 1u);
        fp_mode_set(saved);
        return 0;
    }
#endif
    assert(argc >= 3 && !((argc-3)%2));
    int patches = atoi(argv[2]), count = (argc-3)/2;
    code = patches < 0 ? count != 0 : patches;
    char pc_key[32], ps5_key[32];
    net_part_key(pc_key, sizeof pc_key);
    int room_test = !strcmp(argv[1], "room");
#ifdef SSU_REFERENCE
    if (room_test) return room_client();
#endif
    int n = mod_set_len;
    u8 pc[MOD_SET_MAX];
    memcpy(pc, mod_set, n);
    if (!room_test) {
        printf("%s ", pc_key);
        for (int j = 0; j < n; ++j) printf("%02x", pc[j]);
        puts("");
    }
#ifndef SSU_REFERENCE
    assert(count <= 4096);
    SsuNetMod *roots = calloc((size_t)count + 1, sizeof *roots);
    assert(roots);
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
    assert(ok);
    if (room_test) { free(roots); return room_client(); }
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
    gameplay();
    setenv("OPENSMASH_SESSION_MODE", "online", 1);
    assert(ssu_resource_set() && !ssu_local_set() && !ssu_rule_module("lua2cpp_luigi"));
    gameplay();
    if (count && same) {
        assert(ssu_prepare_net_mods(roots, count, !code));
        net_part_key(ps5_key, sizeof ps5_key);
        assert(strcmp(ps5_key, pc_key) && !mod_sets_same(pc, mod_set));
    }
    free(roots);
#endif
    return 0;
}
