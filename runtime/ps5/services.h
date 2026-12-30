#pragma once
#include <stddef.h>

/* The game owns VideoOut and the pads. The service thread owns the catalog,
 * downloads, account browser and mod files. Never call Python in a frame. */
#define PS5_MOD_PREVIEW 32
#define PS5_SERVICE_ROWS 64
enum {
    PS5_UP = 0x10, PS5_RIGHT = 0x20, PS5_DOWN = 0x40, PS5_LEFT = 0x80,
    PS5_ACCEPT = 0x4000, PS5_BACK = 0x2000,
    PS5_PREV = 0x400, PS5_NEXT = 0x800, PS5_SEARCH = 0x1000, PS5_LIBRARY = 0x8000, PS5_DONE = 8,
    PS5_FILTER = 4
};
enum { MOD_CATALOG = 1, MOD_LIBRARY, MOD_FILES, MOD_KEYBOARD, MOD_WAIT, MOD_CONFIRM, MOD_MANAGE, MOD_NOTICE, MOD_ABOUT, MOD_TYPES, MOD_TOOLS };
#define MOD_TYPE_COLS 3
#define MOD_COLUMNS 4
#define MOD_CARDS 8
#define MOD_KEY_COLS 10
#define MOD_KEYS "1234567890QWERTYUIOPASDFGHJKL-ZXCVBNM.'_"
/* Matches mod_feedback.py. Reuse the existing state fields in the player ABI. */
enum { SSU_MOD_NONE, SSU_MOD_OFF, SSU_MOD_START, SSU_MOD_LOADED, SSU_MOD_STOP,
       SSU_MOD_PARTIAL, SSU_MOD_FAILED, SSU_MOD_SKIPPED, SSU_MOD_CHANGED, SSU_MOD_EDIT };
typedef struct {
    int id, installed;
    char name[192], author[96], category[80];
} Ps5ModCard;
typedef struct {
    int installed, enabled, running, patches, pending;
    struct { char title[144]; int enabled, running, status; } mods[PS5_MOD_PREVIEW];
} Ps5ModList;
typedef struct {
    char title[192], hint[320], rows[PS5_SERVICE_ROWS][192];
    /* Visible file rows may have an independent label and action button. */
    struct { char label[20], action[20]; } downloads[5];
    int count, index;
    int kind, page, pages, card_count;
    char query[46];
    Ps5ModCard cards[MOD_CARDS];
    size_t completed, total;
    double download_mbps; /* decimal megabytes per second */
    unsigned long long download_sample_ms;
} Ps5ServiceView;

/* Mod views use at most eight visible choices. The last eight unused text
 * slots carry the warning previews, preserving the existing player ABI. */
#define PS5_WARNING_ROW(i) (PS5_SERVICE_ROWS - MOD_CARDS + (i))
/* Download screens have at most five choices. Cache the heading and current
 * block of text for each choice between those rows and the warning slots.
 * This keeps switching files local to the renderer, with no ABI change. */
#define PS5_DETAIL_LINES(count) (9 + 2 * (5 - (count)))
#define PS5_DETAIL_ROW(count,i) (5 + (1 + PS5_DETAIL_LINES(count)) * (i))
static inline int ps5_mod_details(const Ps5ServiceView *v) {
    return v->kind == MOD_FILES && v->count > 0 && v->count <= 5 &&
           v->index >= 0 && v->index < v->count && v->rows[PS5_DETAIL_ROW(v->count,v->index)][0];
}
static inline const char *ps5_mod_warning(const Ps5ServiceView *v, int i) {
    return (v->kind == MOD_FILES || v->kind == MOD_CONFIRM || v->kind == MOD_MANAGE) &&
           v->count <= MOD_CARDS && i >= 0 && i < v->count ? v->rows[PS5_WARNING_ROW(i)] : "";
}
typedef int (*Ps5Service)(const char *page, int index);

void ps5_services_bind(Ps5Service run, int authenticated);
void ps5_publish_mods(const Ps5ModList *list);
void ps5_read_mods(Ps5ModList *list);
int ps5_authenticated(void);
int ps5_service_open(const char *page, int index);
int ps5_service_active(void);
int ps5_mod_dialog(void);
int ps5_settings_mod(void);
int ps5_mod_pump(int (*present_again)(void));
int ps5_service_view(Ps5ServiceView *out);
void ps5_service_input(int buttons);
int ps5_service_choose(const char *heading, const char **rows, int count, const char *hint, int *index);
int ps5_mod_choose(Ps5ServiceView *screen);
int ps5_mod_preview(int id, const unsigned char *data, size_t length);
int ps5_mod_cached(int id);
void ps5_mod_progress(size_t done, size_t total);
int ps5_mod_retry_transfer(size_t done, size_t total);
/* GameBanana download cancel. State: 0 no active download, 1 downloading (X
 * cancels), 2 cancel requested. download_begin/finish bracket each native
 * download hop; a redirect hop keeps a cancel requested before or during it. */
int ps5_mod_download_cancel_state(void);
void ps5_mod_download_begin(void);
int ps5_mod_download_cancelled(void);
int ps5_mod_download_finish(int redirect);
void ps5_mod_draw(const Ps5ServiceView *screen, float w, float h);
void ps5_online_request(void);
