/* Run the PS5 game menu worker against the host pthread implementation.
 * No console, account, game files, network or Python subprocess required. */
#include <windows.h>
#include <assert.h>
#include "ps5/services.h"
#include "ps5/mod_rules.h"
#include "../ps5/launcher/mod_index.h"

static int toasts, calls, balance;

void menu_toast(const char *text) {
    assert(strstr(text, "reopen"));
    ++toasts;
}


/* Download cancel checks. The worker plays services.py/service_mods.py: it shows
 * the MOD_WAIT screens and brackets hops like smash_download does. */
static volatile LONG cancel_step;
static void mark(LONG step) { InterlockedExchange(&cancel_step, step); }
static void wait_step(LONG step) {
    for (int i = 0; i < 3000 && __atomic_load_n(&cancel_step, __ATOMIC_ACQUIRE) < step; ++i) Sleep(1);
    assert(__atomic_load_n(&cancel_step, __ATOMIC_ACQUIRE) >= step);
}
static Ps5ServiceView wait_screen(const char *hint) {
    Ps5ServiceView v = {.kind=MOD_WAIT};
    strcpy(v.hint, hint);
    return v;
}
static int cancel_serve(void) {
    Ps5ServiceView load = wait_screen("Loading GameBanana"), dl = wait_screen("Downloading mod");
    strcpy(dl.query, "download");
    Ps5ServiceView verify = wait_screen("Verifying download"), files = {.kind=MOD_FILES,.count=2};
    assert(ps5_mod_choose(&load)==0 && ps5_mod_download_cancel_state()==0);
    mark(1); wait_step(2);
    assert(ps5_mod_download_cancel_state()==0); /* X on a non-download wait does nothing */
    assert(ps5_mod_choose(&dl)==0 && ps5_mod_download_cancel_state()==1);
    mark(3); wait_step(4);
    assert(ps5_mod_download_cancel_state()==1); /* Circle and a held X do not cancel */
    ps5_mod_download_begin(); /* first hop */
    ps5_mod_progress(100, 1000);
    mark(5); wait_step(6);
    assert(ps5_mod_download_cancel_state()==2);
    ps5_mod_progress(0, 1000); /* redirect hop resets byte progress only */
    assert(ps5_mod_download_cancelled());
    assert(ps5_mod_download_finish(1)); /* redirect */
    assert(ps5_mod_choose(&dl)==0 && ps5_mod_download_cancel_state()==2); /* repeated wait keeps it */
    ps5_mod_download_begin(); /* redirected hop */
    assert(ps5_mod_download_cancelled());
    assert(ps5_mod_download_finish(0));
    assert(ps5_mod_download_cancel_state()==2); /* Cancelling... stays until the wait ends */
    mark(7); wait_step(8);
    assert(ps5_mod_choose(&load)==0);
    /* A new selection. The button from the last screen is still held. */
    assert(ps5_mod_choose(&dl)==0 && ps5_mod_download_cancel_state()==1);
    mark(9); wait_step(10);
    assert(ps5_mod_download_cancel_state()==1);
    ps5_mod_download_begin();
    assert(!ps5_mod_download_cancelled());
    mark(11); wait_step(12);
    assert(ps5_mod_download_cancelled()); /* pending before any hop data */
    ps5_mod_download_finish(0);
    /* Leaving the download ends it; the held X must not back out of the next page. */
    strcpy(files.hint, "Description");
    assert(ps5_mod_choose(&files)==PS5_LIBRARY);
    Ps5ServiceView about = {.kind=MOD_ABOUT,.count=2,.page=1,.pages=2};
    assert(ps5_mod_choose(&about)==PS5_NEXT);
    strcpy(files.rows[PS5_WARNING_ROW(1)], "Not compatible with this mode");
    assert(ps5_mod_choose(&files)==PS5_SEARCH);
    assert(files.index==1);
    assert(ps5_mod_download_cancel_state()==0);
    mark(13); wait_step(14);
    /* A finished download is no longer cancellable, and the next one starts fresh. */
    assert(ps5_mod_choose(&dl)==0);
    ps5_mod_download_begin();
    assert(!ps5_mod_download_finish(0));
    assert(ps5_mod_choose(&verify)==0 && ps5_mod_download_cancel_state()==0);
    mark(15); wait_step(16);
    assert(ps5_mod_download_cancel_state()==0);
    assert(ps5_mod_choose(&dl)==0 && ps5_mod_download_cancel_state()==1);
    ps5_mod_download_begin();
    mark(17); wait_step(18);
    assert(ps5_mod_download_cancel_state()==2);
    ps5_mod_download_finish(1); /* cancelled redirect hop */
    ps5_mod_download_begin();
    assert(ps5_mod_download_cancelled());
    ps5_mod_download_finish(0);
    assert(ps5_mod_choose(&verify)==0 && ps5_mod_download_cancel_state()==0);
    assert(ps5_mod_choose(&dl)==0);
    ps5_mod_progress(100, 1000);
    assert(ps5_mod_retry_transfer(350, 1000));
    Ps5ServiceView resumed;
    assert(ps5_service_view(&resumed) && resumed.kind==MOD_WAIT);
    assert(resumed.completed==350 && resumed.total==1000 && !resumed.download_mbps);
    assert(ps5_mod_download_cancel_state()==1);
    mark(19); wait_step(20);
    assert(!ps5_mod_retry_transfer(500, 1000));
    assert(ps5_mod_download_finish(0));
    assert(!ps5_mod_retry_transfer(500, 1000));
    return 1;
}

static int serve(const char *page, int arg) {
    assert(ps5_service_active());
    ++calls;
    if (!strcmp(page, "patch")) {
        balance += arg;
        return 1;
    }
    if (!strcmp(page, "online")) {
        assert(!ps5_mod_dialog());
        return arg;
    }
    if (!strcmp(page, "browse")) {
        if (arg == 7) return cancel_serve();
        Ps5ServiceView wait = {.kind=MOD_WAIT}, current;
        assert(ps5_settings_mod() && !ps5_mod_dialog());
        assert(ps5_mod_choose(&wait)==0);
        ps5_mod_progress(512,1024);
        assert(ps5_service_view(&current) && current.completed==512 && current.total==1024);
        assert(ps5_mod_choose(&wait)==0);
        assert(ps5_service_view(&current) && !current.completed && !current.total);
        Ps5ServiceView v = {.kind=MOD_CATALOG,.card_count=7,.page=1,.pages=2};
        assert(ps5_mod_choose(&v)==PS5_SEARCH && v.index==6);
        v.kind=MOD_KEYBOARD; v.index=10; v.card_count=0;
        assert(ps5_mod_choose(&v)==PS5_DONE && !strcmp(v.query,"Q W"));
        v.kind=MOD_CATALOG; v.card_count=0;
        assert(ps5_mod_choose(&v)==PS5_FILTER && v.index==0);
        v.kind=MOD_TYPES; v.count=15;
        assert(ps5_mod_choose(&v)==PS5_ACCEPT && v.index==4);
        v.kind=MOD_CATALOG;
        assert(ps5_mod_choose(&v)==PS5_LIBRARY);
        v.kind=MOD_LIBRARY; v.card_count=1;
        assert(ps5_mod_choose(&v)==PS5_FILTER);
        v.kind=MOD_TYPES; v.count=15; v.index=4;
        assert(ps5_mod_choose(&v)==PS5_BACK && v.index==1);
        v.kind=MOD_LIBRARY;
        assert(ps5_mod_choose(&v)==PS5_NEXT);
        return 1;
    }
    assert(!strcmp(page, "mods"));
    assert(ps5_mod_dialog() && !ps5_settings_mod());
    const char *rows[] = {"One", "Two"};
    int at = 0;
    int button = ps5_service_choose("Mods", rows, 2, "Choose", &at);
    assert(button == PS5_ACCEPT && at == 1);
    return 1;
}

static void settle(void) {
    for (int i = 0; i < 1000 && ps5_service_active(); ++i) Sleep(1);
    assert(!ps5_service_active());
}

static void wait_for(int kind) {
    Ps5ServiceView v;
    for (int i=0; i<500; i++) {
        if (ps5_service_view(&v) && v.kind==kind) {ps5_service_input(0);return;}
        Sleep(2);
    }
    assert(0);
}

static void tap(int button) {
    ps5_service_input(button);
    ps5_service_input(0);
}

static int redraws;
static int redraw(void) {
    Ps5ServiceView view;
    ++redraws;
    if (ps5_service_view(&view) && view.count==2) {
        ps5_service_input(0);
        ps5_service_input(PS5_DOWN);
        ps5_service_input(0);
        ps5_service_input(PS5_ACCEPT);
    }
    return redraws < 100;
}

int main(void) {
    uint64_t keys[] = {0x20000000001ULL,0,0x10000000001ULL,0xff003300adULL};
    uint64_t sorted[4], temp[4];
    ssu_sort_hashes((void *)keys,sizeof keys,(void *)sorted,(void *)temp);
    assert(!sorted[0] && sorted[1]==keys[0] && sorted[2]==keys[2] && sorted[3]==keys[3]);
    setenv("SSU_MOD_RULES", "ice_ball_c01", 1);
    setenv("SSU_LOCAL_MOD_SET", "set-789", 1);
    setenv("OPENSMASH_SESSION_MODE", "local", 1);
    assert(ssu_rule_module("lua2cpp_luigi") && !ssu_rule_module("lua2cpp_mario"));
    const uint64_t fire = UINT64_C(0x13beb18342);
    assert(ssu_element(fire,"luigi_fireball",1)==UINT64_C(0x12c7990841));
    assert(ssu_element(fire,"luigi_fireball",0)==fire);
    assert(ssu_element(fire,"mario_fireball",1)==fire);
    for (int slot=0; slot<8; ++slot) {
        assert(ssu_projectile_tint(0x11792d62a0ull,"luigi_fireball",slot)==(slot==1));
        assert(ssu_projectile_tint(0x1183225fc3ull,"luigi_fireball",slot)==(slot==1));
        assert(!ssu_projectile_tint(0x11792d62a0ull,"mario_fireball",slot));
        assert(!ssu_projectile_tint(fire,"luigi_fireball",slot));
    }
    setenv("OPENSMASH_SESSION_MODE", "online", 1);
    assert(!ssu_rule_module("lua2cpp_luigi"));
    setenv("OPENSMASH_SESSION_MODE", "ready", 1);
    assert(!ssu_rule_module("lua2cpp_luigi"));
    assert(!ps5_service_open("mods", 0));
    ps5_services_bind(serve, 0);
    Ps5ModList list = {.installed = 2, .enabled = 1, .running = 0, .patches = -1};
    strcpy(list.mods[0].title, "Example");
    list.mods[0].enabled = 1;
    ps5_publish_mods(&list);
    memset(&list, 0, sizeof list);
    ps5_read_mods(&list);
    assert(list.installed == 2 && list.enabled == 1 && list.running == 0 && list.patches == -1);
    assert(!strcmp(list.mods[0].title, "Example") && list.mods[0].enabled);
    for (int i = 0; i < 12; ++i) {
        assert(ps5_service_open("patch", i & 1 ? -1 : 1));
        settle();
        assert(!ps5_authenticated());
    }
    assert(toasts == 12 && balance == 0 && calls == 12);
    assert(ps5_service_open("mods", 0));
    Ps5ServiceView view = {0};
    for (int i = 0; i < 1000; ++i) {
        assert(ps5_service_view(&view));
        if (view.count) break;
        Sleep(1);
    }
    assert(view.count == 2 && view.index == 0 && !strcmp(view.title, "Mods"));
    assert(!ps5_service_open("patch", 1));
    ps5_service_input(PS5_ACCEPT); /* The button that opened it is still held. */
    ps5_service_input(0);
    ps5_service_input(PS5_DOWN);
    ps5_service_input(PS5_DOWN);
    assert(ps5_service_view(&view) && view.index == 1);
    ps5_service_input(0);
    ps5_service_input(PS5_ACCEPT);
    settle();
    assert(!ps5_service_view(&view) && !ps5_authenticated());
    assert(ps5_service_open("online", 0));
    settle();
    assert(!ps5_authenticated());
    assert(ps5_service_open("online", 1));
    settle();
    assert(ps5_authenticated() && calls == 15);
    assert(ps5_service_open("mods", 0));
    assert(ps5_mod_pump(redraw)>0 && redraws < 100);
    settle();
    assert(!ps5_mod_dialog() && ps5_mod_pump(redraw)==0);
    assert(ps5_service_open("browse",0));
    wait_for(MOD_CATALOG);
    assert(ps5_mod_pump(redraw)==0);
    tap(PS5_RIGHT); tap(PS5_RIGHT); tap(PS5_DOWN); tap(PS5_SEARCH);
    wait_for(MOD_KEYBOARD);
    tap(PS5_ACCEPT); tap(PS5_SEARCH); tap(PS5_ACCEPT); tap(PS5_LIBRARY);
    tap(PS5_RIGHT); tap(PS5_ACCEPT); tap(PS5_DONE);
    wait_for(MOD_CATALOG);
    tap(PS5_FILTER);
    wait_for(MOD_TYPES);
    tap(PS5_RIGHT); tap(PS5_DOWN); tap(PS5_ACCEPT);
    wait_for(MOD_CATALOG);
    tap(PS5_LIBRARY);
    wait_for(MOD_LIBRARY);
    tap(PS5_FILTER);
    wait_for(MOD_TYPES);
    tap(PS5_UP); tap(PS5_FILTER);
    wait_for(MOD_LIBRARY);
    tap(PS5_NEXT);
    settle();
    assert(!ps5_settings_mod() && !ps5_mod_dialog());

    /* Download cancel. */
    assert(ps5_service_open("browse", 7));
    wait_step(1);
    tap(PS5_BACK); tap(PS5_ACCEPT);
    mark(2);
    wait_step(3);
    ps5_service_input(PS5_BACK); /* held from here */
    ps5_service_input(PS5_BACK);
    mark(4);
    wait_step(5);
    ps5_service_input(PS5_BACK);
    assert(ps5_mod_download_cancel_state()==1);
    ps5_service_input(0);
    tap(PS5_BACK);
    mark(6);
    wait_step(7);
    ps5_service_input(PS5_BACK); /* held across the end of the download */
    mark(8);
    wait_step(9);
    ps5_service_input(PS5_BACK);
    mark(10);
    wait_step(11);
    ps5_service_input(0);
    ps5_service_input(PS5_BACK);
    mark(12);
    wait_for(MOD_FILES);
    tap(PS5_LIBRARY);
    wait_for(MOD_ABOUT);
    tap(PS5_NEXT);
    wait_for(MOD_FILES);
    tap(PS5_SEARCH); /* the clean file ignores Triangle */
    tap(PS5_DOWN);
    tap(PS5_SEARCH);
    wait_step(13);
    mark(14);
    wait_step(15);
    tap(PS5_BACK);
    mark(16);
    wait_step(17);
    ps5_service_input(0);
    tap(PS5_BACK);
    mark(18);
    wait_for(MOD_CONFIRM);
    assert(ps5_mod_download_cancel_state()==0);
    tap(PS5_ACCEPT);
    wait_step(19);
    mark(20);
    wait_for(MOD_CONFIRM);
    tap(PS5_BACK);
    settle();
    return 0;
}
