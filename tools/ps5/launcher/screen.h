#pragma once
int open_screen(void);
enum boot_stage { BOOT_FILES, BOOT_UPDATE, BOOT_DLC, BOOT_VERIFY, BOOT_BUILD, BOOT_PLAY };
int show_boot(enum boot_stage stage, const char *detail);
int show_screen(const char *base, const char *update, const char *program, const char *action);
int show_services(const char *title, const char **rows, int count, int selected, const char *hint);
int player_loading_screen(int release);
void close_screen(void);
