/* Late SDK calls use the same named-function table as the normal player.
 * Adding support to the runtime only requires relinking existing guest code. */
#include "host.h"
#include "net.h"
#ifdef __PROSPERO__
#include "platform.h"
#endif

_Noreturn void boot_reached(const char *, ...);
void boot_report(const char *, ...);

/* The isolated startup runs as the local player without a netplay session. */
int net_configured(void) { return 0; }
const char *net_player_name(void) { boot_reached("Guest requested a network player in an offline startup"); }

#ifdef __PROSPERO__
void boot_open_gamepads(void) { pad_open(); }
#endif

int boot_pad_connected(u32 id) {
#ifdef __PROSPERO__
    static u32 reported;
    if (id >= PAD_PLAYERS) return 0;
    struct pad first = {0};
    pad_poll(&first);
    u32 present = pad_players();
    if ((present & ~reported) != 0)
        boot_report("Game detected connected PS5 controller slots %#x", present);
    reported = present;
    return (present & (1u << id)) != 0;
#else
    (void)id;
    return 0; /* The laptop harness has no PS5 controller service. */
#endif
}

void boot_native(Cpu *cpu, const char *name) {
    static unsigned char seen[256];
    for (u32 i = 0; i < hle_count; ++i) {
        if (!strcmp(hle_table[i].name, name)) {
            int first = i < sizeof seen && !seen[i];
            if (first) {
                seen[i] = 1;
                boot_report("Game calling SDK %s", name);
            }
            hle_table[i].fn(cpu);
            if (first) boot_report("Game returned from SDK %s", name);
            return;
        }
    }
    boot_reached("Guest requested native function %s", name);
}
