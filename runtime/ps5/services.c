/* In-game PS5 services. Only the worker waits for a choice. The renderer
 * always gets a copy, never a pointer into CPython or a locked callback. */
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include "services.h"

static SRWLOCK lock = SRWLOCK_INIT;
static Ps5Service run;
static Ps5ModList mods = {.patches = -1};
static Ps5ServiceView view;
static char page[32];
static int argument, answer, armed, last_buttons;
static ULONGLONG repeat_at;
static volatile LONG active, authenticated;
/* One cancel request spans redirects. Only the download screen arms it. */
enum { DL_IDLE, DL_ACTIVE, DL_CANCEL };
static int dl_phase;
static int dl_screen(void) { return view.kind == MOD_WAIT && !strcmp(view.query, "download"); }
enum { SERVICE_OTHER = 1, SERVICE_MOD_DIALOG = 2, SERVICE_SETTINGS_MOD = 3 };
void menu_toast(const char *);

void ps5_services_bind(Ps5Service fn, int signed_in) {
    run = fn;
    InterlockedExchange(&authenticated, signed_in);
}

int ps5_authenticated(void) { return __atomic_load_n(&authenticated, __ATOMIC_ACQUIRE) != 0; }
int ps5_service_active(void) { return __atomic_load_n(&active, __ATOMIC_ACQUIRE) != 0; }
int ps5_settings_mod(void) { return __atomic_load_n(&active, __ATOMIC_ACQUIRE) == SERVICE_SETTINGS_MOD; }
int ps5_mod_dialog(void) { return __atomic_load_n(&active, __ATOMIC_ACQUIRE) == SERVICE_MOD_DIALOG; }

/* Run only on the guest caller, never the renderer or the service worker.
 * The existing keyboard path also presents the menu over the last game frame.
 * If no frame exists yet, let the guest advance until there is one. */
int ps5_mod_pump(int (*present_again)(void)) {
    int frames = 0;
    while (ps5_mod_dialog() && present_again()) {
        ++frames;
        Sleep(16);
    }
    return frames;
}

void ps5_publish_mods(const Ps5ModList *list) {
    AcquireSRWLockExclusive(&lock);
    mods = *list;
    ReleaseSRWLockExclusive(&lock);
}

void ps5_read_mods(Ps5ModList *list) {
    AcquireSRWLockShared(&lock);
    *list = mods;
    ReleaseSRWLockShared(&lock);
}

static void label(char *dst, size_t size, const char *text) {
    size_t n = strlen(text);
    if (n >= size) {
        n = size - 1;
        while (n && (text[n] & 0xc0) == 0x80) --n;
    }
    for (size_t i = 0; i < n; ++i) dst[i] = (unsigned char)text[i] < 32 ? ' ' : text[i];
    dst[n] = 0;
}

static DWORD WINAPI service_thread(void *unused) {
    (void)unused;
    int ok = run(page, argument);
    if (ok && (!strcmp(page, "online") || !strcmp(page, "account")))
        InterlockedExchange(&authenticated, 1);
    if (ok && !strcmp(page, "patch"))
        menu_toast("Saved. Close and reopen SmashStation Ultimate from PS5 Home to apply.");
    if (ok && !strcmp(page, "apply_mods"))
        menu_toast("Mod selection saved. Reopen SSU to load changes marked for next launch.");
    fprintf(stderr, "[ps5] service %s %s\n", page, ok ? "complete" : "cancelled or unavailable");
    AcquireSRWLockExclusive(&lock);
    dl_phase = DL_IDLE;
    ReleaseSRWLockExclusive(&lock);
    InterlockedExchange(&active, 0);
    return 0;
}

int ps5_service_open(const char *name, int index) {
    if (!run) return 0;
    AcquireSRWLockExclusive(&lock);
    if (ps5_service_active()) {
        ReleaseSRWLockExclusive(&lock);
        return 0;
    }
    label(page, sizeof page, name);
    argument = index;
    memset(&view, 0, sizeof view);
    label(view.title, sizeof view.title, "SmashStation Ultimate");
    label(view.hint, sizeof view.hint, "Opening...");
    dl_phase = DL_IDLE;
    int modal = !strcmp(page, "mods") || !strcmp(page, "browse") ||
                !strcmp(page, "library") || !strcmp(page, "toggle") || !strcmp(page, "tools") ||
                !strcmp(page, "apply_mods") || !strcmp(page, "discard_mods");
    InterlockedExchange(&active, !modal ? SERVICE_OTHER :
                        !strcmp(page, "mods") ? SERVICE_MOD_DIALOG : SERVICE_SETTINGS_MOD);
    ReleaseSRWLockExclusive(&lock);
    fprintf(stderr, "[ps5] opening service %s\n", name);
    HANDLE t = CreateThread(NULL, 4u << 20, service_thread, NULL, 0, NULL);
    if (!t) {
        InterlockedExchange(&active, 0);
        menu_toast("Could not start the PS5 service.");
        return 0;
    }
    CloseHandle(t);
    return 1;
}

void ps5_mod_progress(size_t done, size_t total) {
    static size_t previous;
    ULONGLONG now = GetTickCount64();
    AcquireSRWLockExclusive(&lock);
    if (view.kind == MOD_WAIT) {
        if (!done || done < view.completed || view.total != total) {
            previous = done;
            view.download_sample_ms = now;
            view.download_mbps = 0;
        } else if (now - view.download_sample_ms >= 500) {
            view.download_mbps = (done - previous) / ((now - view.download_sample_ms) * 1000.);
            previous = done;
            view.download_sample_ms = now;
        }
        view.completed = done;
        view.total = total;
    }
    ReleaseSRWLockExclusive(&lock);
}

int ps5_mod_download_cancel_state(void) {
    AcquireSRWLockShared(&lock);
    int state = dl_phase;
    ReleaseSRWLockShared(&lock);
    return state;
}

int ps5_mod_download_cancelled(void) { return ps5_mod_download_cancel_state() == 2; }

/* Re-arming for a redirect never loses a pending request. */
void ps5_mod_download_begin(void) {
    AcquireSRWLockExclusive(&lock);
    if (dl_phase == DL_IDLE && dl_screen()) dl_phase = DL_ACTIVE;
    ReleaseSRWLockExclusive(&lock);
}

int ps5_mod_download_finish(int redirect) {
    AcquireSRWLockExclusive(&lock);
    int cancelled = dl_phase == DL_CANCEL;
    if (!redirect && !cancelled) dl_phase = DL_IDLE;
    ReleaseSRWLockExclusive(&lock);
    return cancelled;
}

/* The network workers are idle. Keep the archive open on the service thread
 * until the player resumes or discards it, without blocking the renderer. */
int ps5_mod_retry_transfer(size_t done, size_t total) {
    Ps5ServiceView dl;
    AcquireSRWLockExclusive(&lock);
    if (!dl_screen() || dl_phase != DL_ACTIVE) {
        ReleaseSRWLockExclusive(&lock);
        return 0;
    }
    dl_phase = DL_IDLE;
    dl = view;
    ReleaseSRWLockExclusive(&lock);
    Ps5ServiceView choice = {.kind=MOD_CONFIRM,.count=2,.card_count=dl.card_count};
    memcpy(choice.cards, dl.cards, sizeof choice.cards);
    strcpy(choice.query, "resume");
    strcpy(choice.rows[0], "Resume download");
    strcpy(choice.rows[1], "Cancel and discard");
    snprintf(choice.hint, sizeof choice.hint, "Download interrupted. %.1f of %.1f MB saved. Resume to fetch only the missing data.",
             done / 1e6, total / 1e6);
    int resume = ps5_mod_choose(&choice) == PS5_ACCEPT && !choice.index;
    if (resume) {
        dl.completed = dl.total = 0;
        dl.download_mbps = 0;
        ps5_mod_choose(&dl);
        ps5_mod_progress(done, total);
    } else {
        AcquireSRWLockExclusive(&lock);
        dl_phase = DL_CANCEL;
        ReleaseSRWLockExclusive(&lock);
    }
    return resume;
}

int ps5_service_view(Ps5ServiceView *out) {
    if (!ps5_service_active()) return 0;
    AcquireSRWLockShared(&lock);
    int visible = view.kind || view.count || (strcmp(page, "toggle") && strcmp(page, "discard_mods"));
    if (visible) *out = view;
    ReleaseSRWLockShared(&lock);
    return visible;
}

/* Keep navigation local to the render loop, including repeat and text editing.
 * The worker only wakes for a page, a selection, or a completed query. */
static void mod_input(int press) {
    if (press & PS5_BACK) { answer = PS5_BACK; return; }
    int keys = view.kind == MOD_KEYBOARD;
    int grid = view.kind == MOD_CATALOG || view.kind == MOD_LIBRARY;
    int cols = keys ? MOD_KEY_COLS : grid ? MOD_COLUMNS : view.kind == MOD_TYPES ? MOD_TYPE_COLS : 1;
    int n = view.count, i = view.index;
    if (keys) {
        size_t len = strlen(view.query);
        if (press & PS5_DONE) { answer = PS5_DONE; return; }
        if (press & PS5_LIBRARY) {
            if (len) view.query[len-1] = 0;
            return;
        }
        if (press & PS5_PREV) { view.query[0] = 0; return; }
        if (press & (PS5_ACCEPT | PS5_SEARCH)) {
            if (len < sizeof view.query - 1) {
                view.query[len] = (press & PS5_SEARCH) ? ' ' : MOD_KEYS[i];
                view.query[len+1] = 0;
            }
            return;
        }
    } else {
        if ((press & PS5_FILTER) && (grid || view.kind == MOD_TYPES)) {
            answer = grid ? PS5_FILTER : PS5_BACK;
            return;
        }
        if ((view.kind == MOD_LIBRARY || (view.kind == MOD_MANAGE && view.cards[0].id && !view.query[0]))
                && (press & PS5_DONE)) {
            answer = PS5_DONE;
            return;
        }
        if (ps5_mod_details(&view) && (press & (PS5_LEFT | PS5_RIGHT | PS5_LIBRARY))) {
            answer = (press & PS5_LEFT) ? PS5_LEFT : PS5_RIGHT;
            return;
        }
        if ((grid || view.kind == MOD_FILES || view.kind == MOD_MANAGE) && (press & PS5_LIBRARY)) {
            answer = PS5_LIBRARY;
            return;
        }
        if ((press & PS5_SEARCH) && (grid || ps5_mod_warning(&view, i)[0])) {
            answer = PS5_SEARCH;
            return;
        }
        if ((press & PS5_PREV) && view.page > 1) { answer = PS5_PREV; return; }
        if ((press & PS5_NEXT) && view.page < view.pages) { answer = PS5_NEXT; return; }
        if ((press & PS5_ACCEPT) && (n || (grid && view.hint[0]))) { answer = PS5_ACCEPT; return; }
    }
    if (!n) return;
    if (press & PS5_UP) i = i >= cols ? i-cols : i + (n-1-i)/cols*cols;
    else if (press & PS5_DOWN) {
        if (i+cols < n) i += cols;
        else if ((i/cols+1)*cols < n) i = n-1;
        else i %= cols;
    } else if (press & PS5_RIGHT) {
        if (grid && i+1 == n && view.page < view.pages) answer = PS5_NEXT;
        else i = (i+1) % n;
    } else if (press & PS5_LEFT) {
        if (grid && !i && view.page > 1) answer = PS5_PREV;
        else i = (i+n-1) % n;
    }
    view.index = i;
}

void ps5_service_input(int buttons) {
    AcquireSRWLockExclusive(&lock);
    int pressed = buttons & ~last_buttons;
    if (view.kind && view.kind != MOD_WAIT) {
        ULONGLONG now = GetTickCount64();
        int repeat = buttons & (PS5_UP | PS5_DOWN | PS5_LEFT | PS5_RIGHT |
                                (view.kind == MOD_KEYBOARD ? PS5_LIBRARY : 0));
        if (!buttons || buttons != last_buttons) repeat_at = now + 320;
        else if (repeat && now >= repeat_at) {
            pressed |= repeat;
            repeat_at = now + 96;
        }
    }
    last_buttons = buttons;
    if (!buttons) armed = 1;
    if (view.kind) {
        /* Only X (PS5_BACK) on an armed press cancels an active download. MOD_WAIT
         * screens reset armed, so a held X never cancels or leaks to the next page. */
        if (armed && (pressed & PS5_BACK) && dl_phase == DL_ACTIVE)
            dl_phase = DL_CANCEL;
        if (armed && view.kind != MOD_WAIT && !answer && pressed) mod_input(pressed);
    } else if (armed && view.count && !answer) {
        if (pressed & (PS5_UP | PS5_DOWN))
            view.index = (view.index + ((pressed & PS5_UP) ? view.count - 1 : 1)) % view.count;
        else if (pressed & PS5_BACK) answer = PS5_BACK;
        else if (pressed & PS5_ACCEPT) answer = PS5_ACCEPT;
        else if (pressed & PS5_LEFT) answer = PS5_LEFT;
        else if (pressed & PS5_RIGHT) answer = PS5_RIGHT;
    }
    ReleaseSRWLockExclusive(&lock);
}

int ps5_mod_choose(Ps5ServiceView *screen) {
    if (!ps5_service_active()) return PS5_BACK;
    AcquireSRWLockExclusive(&lock);
    view = *screen;
    if (view.kind == MOD_KEYBOARD) view.count = sizeof MOD_KEYS - 1;
    if (view.kind == MOD_LIBRARY || view.kind == MOD_CATALOG) view.count = view.card_count;
    if (view.index < 0 || view.index >= view.count) view.index = 0;
    answer = armed = last_buttons = 0;
    if (!dl_screen()) dl_phase = DL_IDLE;
    else if (dl_phase == DL_IDLE) dl_phase = DL_ACTIVE;
    ReleaseSRWLockExclusive(&lock);
    if (screen->kind == MOD_WAIT) return 0;
    for (;;) {
        Sleep(8);
        AcquireSRWLockShared(&lock);
        int result = answer;
        if (result) {
            screen->index = view.index;
            memcpy(screen->query, view.query, sizeof view.query);
        }
        ReleaseSRWLockShared(&lock);
        if (result) return result;
    }
}

int ps5_service_choose(const char *heading, const char **rows, int count, const char *hint, int *index) {
    if (count < 0 || count > PS5_SERVICE_ROWS || !ps5_service_active()) return PS5_BACK;
    AcquireSRWLockExclusive(&lock);
    view.kind = 0;
    label(view.title, sizeof view.title, heading);
    label(view.hint, sizeof view.hint, hint);
    for (int i = 0; i < count; ++i) label(view.rows[i], sizeof view.rows[i], rows[i]);
    view.count = count;
    view.index = *index >= 0 && *index < count ? *index : 0;
    answer = armed = last_buttons = 0;
    ReleaseSRWLockExclusive(&lock);
    if (!count) return 0;
    for (;;) {
        Sleep(16);
        AcquireSRWLockShared(&lock);
        int result = answer;
        *index = view.index;
        ReleaseSRWLockShared(&lock);
        if (result) return result;
    }
}
