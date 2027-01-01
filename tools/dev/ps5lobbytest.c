/* Start the real settings and lobby parser in a fresh process for each
 * save and reload. No sockets, accounts, app assets or network required. */
#define SSU_NET_MOD_TEST
#include "../../runtime/net_relay.c"
#include "../../runtime/net_region.c"
#include <assert.h>

const char *rt_data_dir;
u64 rt_now_ns(void) { return 0; }
int main(int argc, char **argv) {
    assert(argc == 4);
    rt_data_dir = argv[1];
    char *args[] = {"OpenSmash", argv[1], "--online"};
    settings_args(3, args);
    assert(settings_online());
    const char *server = config_path(CONFIG_ONLINE_SERVER);
    const char *setting = argv[3];
    char saved[256];
    assert(settings_line_read(server, saved, sizeof saved));
    if (!strcmp(argv[2], "protocol")) {
        /* The menu shows the saved value. Launch-only overrides must not replace it. */
        assert(strlen(setting) == 2 && !strcmp(saved, "auto"));
        assert(net_protocol_setting() == setting[0] - '0');
        configure();
        assert(configured && !hosting && !lan_mode && official_relay());
        assert(net_protocol_wanted() == setting[1] - '0');
        assert(proto == net_protocol_wanted());
        return 0;
    }
    if (!strcmp(argv[2], "save")) {
        if (!strcmp(setting, "auto Squad")) assert(!strcmp(saved, "auto"));
        assert(net_region_save(1));
        assert(settings_line_write(config_path(CONFIG_ONLINE_PROTOCOL), "3"));
        assert(settings_line_write(server, setting));
        return 0;
    }
    assert(!strcmp(saved, setting));
    assert(net_region_setting(NULL) == 1);
    configure();
    assert(configured == !!strcmp(setting, "off"));
    assert(proto_wanted == ((getenv("SSU_HDR_MODE") || !configured || hosting || lan_mode)
                              ? NET_PROTOCOL : NET_PROTOCOL_V3));
    char protocol[16];
    assert(settings_line_read(config_path(CONFIG_ONLINE_PROTOCOL), protocol, sizeof protocol));
    assert(!strcmp(protocol, "3"));
    const char *code = strchr(setting, ' ');
    int hdr_queue = getenv("SSU_HDR_MODE") && !getenv("SSU_HDR_NO_QUEUE") && !strcmp(setting, "auto");
    assert(room_named == (!!code || hdr_queue));
    assert(!strcmp(room, code ? code+1 : hdr_queue ? "hdr1" : "smash"));
    if (!strncmp(setting, "auto", 4)) {
        assert(!strcmp(relay_text, NET_REGIONS[1].lobby) && official_relay());
    } else {
        assert(!official_relay());
        if (!strcmp(setting, "off")) assert(!*relay_text && !hosting);
        else if (!strcmp(setting, "lan")) assert(!strcmp(relay_text, "lan") && !hosting);
        else if (!strncmp(setting, "host", 4)) assert(hosting && !strncmp(relay_text, "127.0.0.1:", 10));
        else assert(!hosting && !strcmp(relay_text, "127.0.0.1:39420"));
    }
    return 0;
}
