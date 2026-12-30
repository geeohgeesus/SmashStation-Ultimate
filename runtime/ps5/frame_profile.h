#pragma once
#include <stdint.h>

enum Ps5FrameThread { PS5_GAME_THREAD, PS5_COMMAND_THREAD, PS5_PRESENT_THREAD, PS5_FRAME_THREADS };
/* Preserve small timing errors in the clock rather than accumulating drift.
 * If the next two releases would be less than half a refresh apart, rebase. */
static inline int ps5_tick_overdue(int64_t now, int64_t due, int64_t period) {
    return now - due >= (period + 1) / 2;
}

/* Pack count and longest duration (microseconds) in one lock-free snapshot.
 * No writes for ordinary frames, no allocation or output on a game thread. */
static inline void ps5_record_gap(uint64_t *counter, uint64_t ns) {
    if (ns < 50000000ull) return;
    uint64_t us = ns / 1000;
    if (us > UINT32_MAX) us = UINT32_MAX;
    uint64_t prev = __atomic_load_n(counter, __ATOMIC_RELAXED);
    for (;;) {
        uint64_t peak = (uint32_t)prev;
        uint64_t next = (((prev >> 32) + 1) << 32) | (peak > us ? peak : us);
        if (__atomic_compare_exchange_n(counter, &prev, next, 0, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) return;
    }
}
/* Same rolling window as the HUD. Count successful present intervals back
 * to one second, even when the overlay is hidden. Only the renderer writes
 * each window. Discard the interval crossing into a new phase. */
struct Ps5FpsWindow {
    uint64_t samples[240], ns;
    unsigned head, count;
    int started;
};
static inline unsigned ps5_fps_tenths(struct Ps5FpsWindow *w, uint64_t ns) {
    if (!w->started) { w->started = 1; return 0; }
    if (!ns) return 0;
    const unsigned cap = sizeof w->samples / sizeof *w->samples;
    if (w->count == cap) {
        w->ns -= w->samples[w->head];
        --w->count;
    }
    w->samples[w->head] = ns;
    w->head = (w->head + 1) % cap;
    ++w->count;
    w->ns += ns;
    if (w->ns < 1000000000ull) return 0;
    while (w->count > 1) {
        uint64_t first = w->samples[(w->head + cap - w->count) % cap];
        if (w->ns - first < 1000000000ull) break;
        w->ns -= first;
        --w->count;
    }
    return (unsigned)((w->count * 10000000000ull + w->ns / 2) / w->ns);
}
void ps5_present_interval(uint64_t ns);
/* Preserve the polling deadline and the independent 50 ms slot age limit.
 * Leave the last millisecond to check the fence directly. */
static inline unsigned ps5_progress_wait_ms(double remaining_ms, uint64_t age_ns) {
    if (!(remaining_ms >= 2.0) || age_ns >= 49000000ull) return 0;
    unsigned left = (unsigned)((50000000ull - age_ns) / 1000000ull);
    if (remaining_ms < left) left = (unsigned)remaining_ms;
    return left - 1;
}
void ps5_display_wait(int empty, int pending, uint64_t us);
void ps5_display_late_frame(void);
void ps5_command_begin(void);
void ps5_command_lock_wait(uint64_t ns);
void ps5_command_fence_wait(uint64_t ns);
void ps5_command_draw_time(uint64_t ns);
void ps5_command_dispatch_time(uint64_t ns);
void ps5_command_compile_wait(uint64_t ns);
void ps5_command_texture_time(uint64_t ns);
enum Ps5FightWork { PS5_BATTLE_TASKS, PS5_FIGHTER_CONTROL,
                     PS5_LINE_PLUGIN, PS5_FIGHT_WORK_COUNT };
void ps5_match_change(int active);
void ps5_match_sample(int active, uint64_t missed);
struct Ps5MatchMark {
    unsigned round, active, frames, missed, after, roots, last_plugin, in_plugin;
};
extern struct Ps5MatchMark ps5_match_mark;
unsigned ps5_profile_plugin_begin(unsigned number);
void ps5_profile_plugin_end(unsigned previous);
struct Cpu;

void ps5_frame_profile_start(void);
int ps5_compare_descriptor_cache(void);
int ps5_compare_texture_samples(void);
int ps5_compare_write_blocks(void);
void ps5_guest_reads_save_mask(int enabled);
int ps5_frame_profile_enabled(void);
void ps5_frame_profile_refresh(uint64_t missed);
void ps5_refresh_charge(uint64_t requested, uint64_t allowed);
void ps5_profile_unmap(uint64_t ns);
void ps5_frame_profile_fighter_line(void);
void ps5_frame_profile_sample(enum Ps5FrameThread role, uint64_t command_ns);
void ps5_time_fight_work(enum Ps5FightWork work, struct Cpu *cpu, void (*run)(struct Cpu *));
void ps5_frame_profile_report(uint64_t frames);
void ps5_vk_diagnostics(char *out, unsigned capacity);
void ps5_vk_profile_report(void);
