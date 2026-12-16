/* Keep the native C++ landing sites out of the many thousands of guest call
 * sites in the fighter modules. The guest's own landing code still runs in
 * its original frame, with the register reload emitted by the lifter. */
#include "recomp.h"

template <class Call>
static int call_with_landing(Call call, u64 sp, u64 lp) {
    try {
        call();
        return 0;
    } catch (const RtEhSignal &signal) {
        if (!rt_eh_filter(&signal, sp, lp))
            throw;
        return 1;
    }
}

extern "C" int rt_ps5_call_landing(Cpu *c, GuestFn *fn, u64 sp, u64 lp) {
    return call_with_landing([&] { fn(c); }, sp, lp);
}

extern "C" int rt_ps5_lookup_landing(Cpu *c, u64 address, u64 sp, u64 lp) {
    return call_with_landing([&] { rt_lookup(address)(c); }, sp, lp);
}
