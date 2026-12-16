#pragma once
#include <stdint.h>

enum Ps5FrameThread { PS5_GAME_THREAD, PS5_COMMAND_THREAD, PS5_PRESENT_THREAD, PS5_FRAME_THREADS };
enum Ps5FightWork { PS5_BATTLE_TASKS, PS5_LUA_GC, PS5_FIGHT_WORK_COUNT };
struct Cpu;

void ps5_frame_profile_start(void);
int ps5_compare_descriptor_cache(void);
int ps5_compare_texture_samples(void);
int ps5_compare_write_blocks(void);
void ps5_guest_reads_save_mask(int enabled);
int ps5_frame_profile_enabled(void);
void ps5_frame_profile_refresh(uint64_t missed);
void ps5_frame_profile_fighter_line(void);
void ps5_frame_profile_sample(enum Ps5FrameThread role, uint64_t command_ns);
void ps5_time_fight_work(enum Ps5FightWork work, struct Cpu *cpu, void (*run)(struct Cpu *));
void ps5_frame_profile_report(uint64_t frames);
void ps5_vk_profile_report(void);
