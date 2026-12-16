/* Included once in each stock library. The compiler supplies the module descriptor name. */
#include "fighter_library.h"

extern const RtModule OPENSMASH_FIGHTER_DESCRIPTOR;
static const Ps5FighterHost *fighter_host;

GuestFn *rt_lookup(u64 addr) { return fighter_host->lookup(addr); }
GuestFn *rt_lookup_cached(u64 addr, RtCache *cache) { return fighter_host->lookup_cached(addr, cache); }
int rt_ps5_call_landing(Cpu *c, GuestFn *fn, u64 sp, u64 lp) {
    return fighter_host->call_landing(c, fn, sp, lp);
}
int rt_ps5_lookup_landing(Cpu *c, u64 addr, u64 sp, u64 lp) {
    return fighter_host->lookup_landing(c, addr, sp, lp);
}
_Noreturn void rt_trap(Cpu *c, u64 pc, const char *why) {
    fighter_host->trap(c, pc, why);
    __builtin_unreachable();
}
void hle_wrap__ZN7lua2cpp16L2CFighterCommon31sys_line_system_control_fighterEv(Cpu *c, GuestFn *orig) {
    fighter_host->control_fighter(c, orig);
}
void *memset(void *dst, int c, size_t n) { return fighter_host->fill(dst, c, n); }

__attribute__((visibility("default")))
const RtModule *opensmash_fighter(const Ps5FighterHost *host) {
    if (!host || host->abi != PS5_FIGHTER_ABI || host->size != sizeof(*host)
            || host->cpu_size != sizeof(Cpu) || host->module_size != sizeof(RtModule)
            || !host->lookup || !host->lookup_cached || !host->call_landing || !host->lookup_landing
            || !host->trap || !host->control_fighter || !host->fill)
        return NULL;
    fighter_host = host;
    return &OPENSMASH_FIGHTER_DESCRIPTOR;
}
