/* Exercise SSU's actual Local Wireless, NIFM and sign-in code. The account
 * page and OpenSmash server are simulated. No network or personal data. */
#include <assert.h>
#include <time.h>
#include "hle_net.c"
#include "ps5/online_settings.h"
static int ready, empty, requests, opens, signed_in, accept, official_mode = 1;
static int busy, blocked, osk_state, draws, room_count, scans, installs, down;
static ULONGLONG game_confirm, join_notice_until;
static Cpu cpu;
const NetBackend *net_backend;
NetLdnSink net_backend_ldn_sink;
static void note(const char *s) {
    if (!strcmp(s,"Local Wireless ready")) ready++;
    if (!strcmp(s,"Local Wireless opened without a connection")) empty++;
}
void (*ps5_startup_note)(const char *) = note;
int net_log(void) { return 0; }
u64 rt_now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC,&ts);
    return (u64)ts.tv_sec*1000000000ULL + ts.tv_nsec;
}
int ps5_authenticated(void) { return signed_in; }
int menu_blocks_input(void) { return blocked; }
static int menu_lobby_refused(void) { return 0; }
int ps5_service_open(const char *page, int n) {
    assert(!strcmp(page,"online") && !n && !signed_in);
    requests++;
    if (busy) return 0;
    opens++;
    return 1;
}
int ps5_service_active(void) { return draws < opens; }
int gfx_present_again(void) { draws++; signed_in=accept; return 1; }
int net_configured(void) { return signed_in && official_mode; }
int net_unreachable(void) { return down; }
const char *net_relay_address(void) { return official_mode ? "official" : NULL; }
int net_means_official_lobby(const char *h) { return h && !strcmp(h,"official"); }
u32 net_local_ip(void) { return net_configured() && !down ? 1 : 0; }
int net_lobby(void) { return !!net_local_ip(); }
void net_lobby_list(u32 seq) {
    assert(signed_in && !down);
    scans++;
    for (u32 id=1; id<=(u32)room_count; id++) {
        u8 info[NI_SIZE] = {0};
        put_u32(info+NODE(0),id);
        info[NI_NODE_MAX]=8;
        ldn_listing(seq,id,info);
    }
    ldn_list_end(seq);
}
u32 net_rooms_picked(void) { return 0; }
void net_send(u32 a,u16 b,u32 d,u16 e,const void *p,u32 n) { abort(); }
void kernel_signal_event(u32 h) {}
void input_seq_mark(const char *s) {}
void discord_note_room(int a, int b, int c, uint32_t d) {}
u64 rt_native(GuestFn *fn,const char *tag) { return 1; }
u64 rt_hook_function(u64 a,u64 b) { assert(signed_in); installs++; return 1; }
void rt_call(Cpu *c,u64 g) { abort(); }
#include "ps5_request.inc"

static void press(void) { game_confirm=GetTickCount64(); }
static void enter(void) {
    int before=ready;
    hle__ZN2nn3ldn10InitializeEv(&cpu);
    assert(!cpu.x[0] && ready==before+1 && L.state==LS_INITIALIZED && L.agent);
}
static void list(int want) {
    hle__ZN2nn3ldn11OpenStationEv(&cpu);
    assert(!cpu.x[0]);
    u8 rows[24*NI_SIZE],filter[128]={0}; u32 n=100;
    scan(&cpu,H2G(rows),H2G(&n),24,H2G(filter));
    assert(!cpu.x[0] && n==(u32)want);
    for(u32 i=0;i<n;i++) assert(get_u32(rows+NI_SIZE*i+NODE(0))==i+1);
}
static void leave(void) {
    hle__ZN2nn3ldn8FinalizeEv(&cpu);
    assert(L.state==LS_NONE);
}
int main(int argc,char **argv) {
    assert(argc==2);
    switch (atoi(argv[1])) {
    case 1: /* No user input, or an old unrelated confirmation. */
        enter(); list(0); leave();
        press(); game_confirm-=3001; enter(); leave();
        assert(!requests && empty==2 && !installs); break;
    case 2: /* Signed out. A single confirmation enables browsing right away. */
        press(); accept=1; enter(); room_count=7; list(7); leave();
        assert(!game_confirm && opens==1 && draws==1 && installs==1 && scans==1); break;
    case 3: /* Prior sign-in stays valid. Changing lists replace old results. */
        signed_in=1; press(); enter(); room_count=24; list(24); room_count=2; list(2);
        room_count=0; list(0); leave();
        assert(!requests && installs==1 && scans==3); break;
    case 4: /* Cancel, retry, leave, fresh confirmation. */
        press(); enter(); enter(); press(); enter(); list(0); leave();
        assert(opens==1 && !signed_in && !scans && !installs);
        press(); accept=1; enter(); room_count=4; list(4); leave();
        assert(opens==2 && installs==1); break;
    case 5: /* NIFM and LDN consume the same user action once, even on cancel. */
        press(); hle__ZN2nn4nifm20SubmitNetworkRequestEv(&cpu);
        enter(); list(0); leave();
        assert(opens==1 && draws==1 && !signed_in && !installs); break;
    case 6:
        press(); accept=1; hle__ZN2nn4nifm20SubmitNetworkRequestEv(&cpu);
        enter(); room_count=1; list(1); leave();
        assert(opens==1 && installs==1 && scans==1); break;
    case 7: /* Both offline and lobby outage must allow Back. */
        official_mode=0; press(); enter(); list(0); leave();
        official_mode=1; signed_in=1; down=1; press(); enter(); list(0); leave();
        assert(!opens && empty==2 && !scans); break;
    case 8:
        busy=1; press(); enter(); leave(); busy=0;
        osk_state=1; press(); enter(); leave(); osk_state=0;
        blocked=1; press(); enter(); leave();
        assert(requests==1 && !opens && !draws); break;
    case 9: {
        const char *names[]={"lan","lan-host","LAN-HOST","auto","off","host","example.invalid"};
        for (int i=0;i<7;i++) {
            char server[64],code[40]="group";
            strcpy(server,names[i]);
            ssu_lobby_selection(server,code);
            assert(!strcmp(server,i<3 ? "auto" : names[i]));
            assert(!strcmp(code,i<3 ? "" : "group"));
        }
        break;
    }
    default: abort();
    }
    return 0;
}
