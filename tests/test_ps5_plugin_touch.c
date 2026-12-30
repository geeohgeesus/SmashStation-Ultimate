/* Exercise the Skyline single-contact adapter without a console. */
#include <assert.h>
#include <stdint.h>
#include <string.h>

typedef uint64_t u64;
typedef struct { u64 x[31]; } Cpu;
typedef void GuestFn(Cpu *);
static GuestFn *reader;
static unsigned first, unavailable, exported = 1;
static unsigned char buffer[72];

static u64 rt_wrap_symbol(const char *name, GuestFn *fn) {
    assert(!strcmp(name,"_ZN2nn3hid19GetTouchScreenStateILm1EEEvPNS0_16TouchScreenStateIXT_EEE"));
    if (exported) reader = fn;
    return exported;
}

static void ps5_note(const char *message) {
    if (strstr(message,"first single-touch read")) ++first;
    else { assert(strstr(message,"export unavailable")); ++unavailable; }
}
static void st64(u64 at, u64 value) { assert(at == 8); memcpy(buffer + at, &value, 8); }
static void st32(u64 at, uint32_t value) { assert(at == 16); memcpy(buffer + at, &value, 4); }

#include "../runtime/ps5/plugin_touch.h"

int main(void) {
    Cpu c = {0};
    exported = 0;
    ssu_plugin_input_init();
    assert(!reader && unavailable == 1);
    exported = 1;
    ssu_plugin_input_init();
    assert(reader && first == 0);
    reader(&c);
    assert(first == 0);
    c.x[0] = 8;
    for (u64 i = 1; i <= 600; ++i) {
        memset(buffer,0xAB,sizeof buffer);
        reader(&c);
        u64 sample;
        uint32_t count;
        memcpy(&sample, buffer+8, 8);
        memcpy(&count, buffer+16, 4);
        assert(sample == i && count == 0 && first == 1);
        for (unsigned j = 0; j < sizeof buffer; ++j)
            if (j < 8 || j >= 20) assert(buffer[j] == 0xAB);
    }
    return 0;
}
