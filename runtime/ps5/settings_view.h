/* Platform presentation only. gpu_menu.c owns the settings, navigation and actions. */
#pragma once
#include "services.h"
enum { SSU_TABS = 7, SSU_VISIBLE = 9 };
enum { SSU_TAB, SSU_PREV, SSU_NEXT, SSU_ROW, SSU_APPLY, SSU_QUIT, SSU_YES, SSU_NO };
typedef struct {
    const char *label, *value, *note;
    int selectable, choice, space, restart, warn;
} SsuSetting;

typedef struct {
    const char *tabs[SSU_TABS], *message, *help, *title, *note;
    int active, first, count, selected, foot, restart, debug;
    SsuSetting rows[SSU_VISIBLE];
    void (*hit)(int kind, int index, float x, float y, float w, float h, float mid);
} SsuSettings;
void ps5_settings_draw(const SsuSettings *v, float width, float height);
void ps5_settings_service(const Ps5ServiceView *v, float width, float height);
void ps5_settings_confirm(const char *question, const char *detail);
