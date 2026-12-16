/* Exercise a function emitted by OpenSmash's lifter. Keep this object free of OS calls
 * so the host can execute the exact code that will also go in the PS5 test program. */
#include "recomp.h"

GuestFn opensmash_probe_entry;

int opensmash_cpu_check(void) {
    static const struct {
        u64 left, right, expected_result, expected_store;
    } cases[] = {
        {20, 22, 42, 42},
        {0, 0, 9, 0},
        {UINT64_MAX, 1, 9, 0},
    };
    for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        Cpu cpu;
        u64 stored = UINT64_MAX;
        cpu.x[0] = cases[i].left;
        cpu.x[1] = cases[i].right;
        cpu.x[2] = (uintptr_t)&stored;
        opensmash_probe_entry(&cpu);
        if (cpu.x[0] != cases[i].expected_result || stored != cases[i].expected_store)
            return (int)i + 1;
    }
    return 0;
}
