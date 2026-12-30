/* SSU's menu convention is separate from the controller layout used in a fight. */
#pragma once
#include <stdint.h>
#include <string.h>

#ifdef __PROSPERO__
int ps5_cross_select(void);
int ps5_gameplay_input(void);
#else
/* Host previews of the PS5 overlays use the default unless explicitly overridden. */
#ifndef SSU_PROMPT_TEST
static inline int ps5_cross_select(void) { return 0; }
#endif
#endif

static inline const char *ps5_confirm_name(void) { return ps5_cross_select() ? "Cross" : "Circle"; }
static inline const char *ps5_back_name(void) { return ps5_cross_select() ? "Circle" : "Cross"; }

static inline char ps5_prompt_symbol(char key) {
    if (!ps5_cross_select()) return key;
    return key == 'O' ? 'X' : key == 'X' ? 'O' : key;
}

/* Physical DualSense south/east are bits 0/1 in Raw. The game's menu
 * consumes bits 0/1 as accept/back. Do not edit the pad's saved sources. */
static inline uint64_t ps5_navigation(uint64_t mapped, unsigned faces) {
    return (mapped & ~UINT64_C(3)) | (faces & 3u);
}

/* The input thread owns one gate per controller. Sample both representations
 * on every poll, even during a menu. A held button crossing the scene boundary
 * must be released before it can count as a new action. */
typedef struct { unsigned prior, held, gameplay; } SsuFaceGate;
static inline uint64_t ps5_game_buttons(SsuFaceGate *gate, uint64_t mapped, unsigned faces, int gameplay) {
    unsigned pair = (faces & 3u) | ((unsigned)(mapped & 3) << 2);
    if (gate->gameplay != (unsigned)gameplay) {
        gate->held = gate->prior;
        gate->gameplay = gameplay;
    }
    gate->held &= pair;
    gate->prior = pair;
    return gameplay ? mapped & ~(uint64_t)(gate->held >> 2)
                    : ps5_navigation(mapped, faces & ~gate->held);
}

static inline const char *ps5_control_label(unsigned index) {
    static const char *const names[] = {
        "Circle", "Cross", "Triangle", "Square", "L3", "R3", "L1", "R1", "L2", "R2",
        "Options", "Touchpad", "D-pad left", "D-pad up", "D-pad right", "D-pad down"
    };
    return index < 16 ? names[index] : "?";
}

/* Replace only exact source tokens, never user text, mod titles or config keys. */
static inline void ps5_binding_text(char *out, size_t room, const char *src) {
    static const struct { const char *raw, *label; } labels[] = {
        {"east","Circle"}, {"south","Cross"}, {"north","Triangle"}, {"west","Square"},
        {"leftshoulder","L1"}, {"rightshoulder","R1"}, {"lefttrigger","L2"}, {"righttrigger","R2"},
        {"leftstick","L3"}, {"rightstick","R3"}, {"back","Touchpad"}, {"touchpad","Touchpad"},
        {"start","Options"}, {"dpup","D-pad up"}, {"dpdown","D-pad down"},
        {"dpleft","D-pad left"}, {"dpright","D-pad right"}, {"none","Unassigned"}
    };
    if (!room) return;
    while (*src && room > 1) {
        size_t n = strcspn(src, ",");
        const char *label = src;
        size_t count = n;
        for (unsigned j = 0; j < sizeof labels / sizeof labels[0]; ++j)
            if (strlen(labels[j].raw) == n && !memcmp(labels[j].raw, src, n)) {
                label = labels[j].label;
                count = strlen(label);
                break;
            }
        if (count >= room) count = room - 1;
        memcpy(out, label, count);
        out += count;
        room -= count;
        src += n;
        if (!*src || room <= 3) break;
        *out++ = ',';
        *out++ = ' ';
        room -= 2;
        do ++src; while (*src == ' ');
    }
    *out = 0;
}
