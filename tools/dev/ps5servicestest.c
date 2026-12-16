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
        assert(ps5_mod_choose(&v)==PS5_LIBRARY);
        v.kind=MOD_LIBRARY; v.card_count=1;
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
    tap(PS5_LIBRARY);
    wait_for(MOD_LIBRARY);
    tap(PS5_NEXT);
    settle();
    assert(!ps5_settings_mod() && !ps5_mod_dialog());
    return 0;
}
