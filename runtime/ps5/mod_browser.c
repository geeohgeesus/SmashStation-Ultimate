/* DualSense mod browser. Draw through the game's own 1080p overlay so this
 * scales along with the picture, with no second display or input loop. */
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "mod_images.h"
#include "../gpu_overlay.h"
#include "../ui_utf8.h"

#include "overlay_style.h"

#define WARNING_TEXT RGB(255,113,110)

static void background(const Ps5ServiceView *v) {
    ovl_rect(0,0,left*2+1920*scale,1080*scale,OVL_RGBA(3,9,21,196));
    box(0,0,1920,1080,OVL_RGBA(12,22,46,222));
    slash(-500,128,945,826,480,OVL_RGBA(52,81,128,70));
    slash(-90,128,180,826,480,OVL_RGBA(80,107,154,26));
    slash(1180,128,360,826,480,OVL_RGBA(7,13,30,96));
    for (int j=0; j<13; ++j) slash(1440+j*35,128,13,826,480,OVL_RGBA(71,117,188,28));
    box(0,0,1920,139,INK);
    box(0,136,1920,5,RED);
    slash(-110,0,573,140,76,RED);
    slash(460,0,13,140,76,YELLOW);
    slash(481,0,6,140,76,WHITE);
    for(int j=0;j<6;++j) slash(315+j*23,0,13,136,76,OVL_RGBA(255,166,88,45));
    text(83,44,56,390,INK,1,"MOD BROWSER");
    text(79,39,56,390,WHITE,1,"MOD BROWSER");
    const char *tab=v->kind==MOD_WAIT && !strcmp(v->query,"selection") ? "APPLY MODS" :
                    v->kind==MOD_KEYBOARD ? "SEARCH" :
                    v->kind==MOD_LIBRARY ? "INSTALLED" :
                    v->kind==MOD_FILES ? "MOD DETAILS" :
                    v->kind==MOD_ABOUT ? (!strcmp(v->query,"warnings")?"WARNINGS":"DESCRIPTION") :
                    v->kind==MOD_MANAGE ? "MANAGE MOD" :
                    v->kind==MOD_CONFIRM ? (!strcmp(v->query,"delete") ? "MANAGE MOD" : "INSTALL MOD") : "GAMEBANANA";
    text(596,57,39,314,v->kind==MOD_ABOUT && !strcmp(v->query,"warnings")?WARNING_TEXT:YELLOW,1,tab);
    if (v->query[0] && (v->kind==MOD_CATALOG || v->kind==MOD_LIBRARY)) {
        char result[96];
        snprintf(result,sizeof result," /  %s",v->query);
        text(610+measure(tab,39,1),63,29,554,WHITE,0,result);
    }
    if (v->pages>1 && v->kind!=MOD_WAIT) {
        char pages[48];
        snprintf(pages,sizeof pages,"%d  /  %d",v->page,v->pages);
        badge(1490,59,66,"L1");
        centered(1661,58,34,179,WHITE,0,pages);
        badge(1766,59,66,"R1");
    }
    box(0,954,1920,126,INK);
    box(0,951,1920,3,RGB(66,83,112));
    for (int i=0;i<3;i++) slash(1810+i*28,954,16,126,70,i==2?RED:RGB(54,65,86));
}

static void picture(int id, float x, float y, float w, float h, int fit) {
    box(x,y,w,h,RGB(6,11,22));
    int state=mod_image_draw(id,left+x*scale,y*scale,w*scale,h*scale,fit);
    if (state!=1) {
        for (int i=0;i<3;i++) slash(x+w/2-50+i*30,y+h/2-42,21,37,18, i==1?YELLOW:RGB(63,84,122));
        centered(x+w/2,y+h/2+12,25,w-20,PAPER,0,state ? "No preview" : "Loading preview");
    }
}

static void card(const Ps5ModCard *c, int i, int focus) {
    float x=96+(i%4)*440, y=192+(i/4)*352;
    if (focus) {
        box(x-13,y-13,434,336,RED);
        box(x-9,y-9,426,328,YELLOW);
        box(x-4,y-4,416,318,INK);
    } else {
        box(x+6,y+8,408,310,OVL_RGBA(0,0,0,144));
        box(x-3,y-3,414,316,INK);
    }
    box(x,y,408,310,focus ? YELLOW : PAPER);
    picture(c->id,x,y,408,225,0);
    float width=measure(c->name,27,0);
    wrap(x+15,y+(width<=378?250:234),27,378,INK,2,c->name);
    if (c->installed) {
        box(x+391,y+225,17,85,c->installed==2?RGB(16,182,116):RGB(31,128,201));
    }
}

static void grid(const Ps5ServiceView *v) {
    int local=v->kind==MOD_LIBRARY;
    for (int i=0;i<v->card_count;i++) {
        card(&v->cards[i],i,i==v->index);
        if (v->rows[PS5_WARNING_ROW(i)][0]) {
            float x=105+(i%4)*440, y=201+(i/4)*352;
            box(x,y,142,39,INK);
            box(x,y,6,39,RED);
            text(x+15,y+6,23,121,WARNING_TEXT,1,"WARNING");
        }
    }
    if (v->card_count) {
        const Ps5ModCard *sel=&v->cards[v->index];
        char by[340];
        snprintf(by,sizeof by,"%s%s%s%s%s",sel->category[0]?sel->category:local?"Installed mods":"GameBanana",
                 sel->author[0]?"    /    by ":"",sel->author,sel->installed?"    /    ":"",
                 sel->installed==2?"On next launch":sel->installed?(local?"Off":"Installed"):"");
        slash(96,887,10,37,18,YELLOW);
        text(135,887,28,980,WHITE,0,by);
        if (local) text(1294,887,27,531,WHITE,0,"Green = On next launch     Blue = Off");
        else if (v->pages>1) text(1505,887,27,336,WHITE,0,"L1 / R1   Change page");
    } else {
        centered(960,439,60,1580,WHITE,1,v->hint[0]?"CONNECTION LOST":v->query[0]?"NO MATCHES":"NO INSTALLED MODS");
        centered(960,538,33,1600,PAPER,0,v->hint[0]?v->hint:v->query[0]?"Try a different search or press X to clear it.":"Press Square to browse GameBanana.");
    }
    if (v->card_count || v->hint[0]) hint(114,'O',v->hint[0]?"Retry":local?"Manage":"Preview");
    hint(483,'T',"Search");
    hint(860,'S',local?"Browse":"Installed");
    hint(1472,'X',v->query[0]?"Clear search":"Back");
}

static void keyboard(const Ps5ServiceView *v) {
    box(244,196,1432,104,PAPER);
    box(244,296,1432,6,YELLOW);
    text(278,222,38,1350,v->query[0]?INK:SUB,0,v->query[0]?v->query:"Enter a mod name");
    if (v->query[0] && measure(v->query,38,0)<1340) box(283+measure(v->query,38,0),227,4,43,RED);
    for (int i=0; i<(int)sizeof MOD_KEYS-1; ++i) {
        float x=244+(i%10)*145, y=352+(i/10)*115;
        int active=i==v->index;
        char key[2]={MOD_KEYS[i],0};
        if (active) box(x-6,y-6,139,108,RED);
        box(x,y,127,96,active?YELLOW:i<10?RGB(187,210,240):PAPER);
        centered(x+63,y+21,43,100,INK,0,key);
    }
    badge(257,858,67,"L1");
    text(354,861,27,370,WHITE,0,"Clear all");
    slash(1182,838,469,80,32,YELLOW);
    centered(1428,855,36,424,INK,1,"OPTIONS    SEARCH");
    hint(114,'O',"Type");
    hint(483,'T',"Space");
    hint(860,'S',"Delete");
    hint(1472,'X',"Cancel");
}

static void files(const Ps5ServiceView *v) {
    const Ps5ModCard *c=v->cards;
    const char *warning=ps5_mod_warning(v,v->index);
    int pick=v->kind==MOD_FILES;
    int requirements=pick && !strcmp(v->query,"requirements");
    int preview=pick && v->hint[0];
    if (preview) {
        box(100,180,778,442,INK);
        picture(c->id,105,185,768,432,1);
        wrap(100,642,34,872,WHITE,2,c->name);
        wrap(100,774,27,870,PAPER,5,v->hint);
        hint(510,'S',"Description");
    } else {
        box(94,206,886,502,INK);
        picture(c->id,99,211,876,492,1);
        wrap(96,738,36,879,WHITE,2,c->name);
    }
    if (c->author[0]) {
        char by[156];
        snprintf(by,sizeof by,"by %s",c->author);
        text(100,preview?729:841,28,867,BLUE,0,by);
    }
    text(1044,205,40,775,YELLOW,1,requirements?"FILES & REQUIREMENTS":pick?"SELECT A FILE":v->kind==MOD_MANAGE?"INSTALLED FILE":
        !strcmp(v->query,"delete")?"DELETE MOD?":
        !strcmp(v->query,"resume")?"DOWNLOAD PAUSED":
        !strcmp(v->query,"support")?"SHARED SUPPORT FILE":
        !strcmp(v->query,"update")?"REVIEW UPDATE":
        !strcmp(v->query,"costume")?"COSTUME ONLY":!strcmp(v->query,"compatible")?"GAMEPLAY MOD":"CONFIRM DOWNLOAD");
    if (!pick) wrap(1045,304,29,765,WHITE,3,v->hint);
    for (int j=0; j<v->count; j++) {
        float y=(pick?298:467)+j*98;
        if (v->index==j) slash(1022,y-5,795,92,16,RED);
        slash(1027,y,785,82,16,v->index==j?YELLOW:PAPER);
        if (requirements && j<5) {
            const char *action=v->downloads[j].action;
            int built_in=!strcmp(action,"Built in");
            int ready=!strcmp(action,"Installed") || !strcmp(action,"Enabled") || built_in;
            float width=built_in?306:183;
            text(1060,y+7,20,693-width,RGB(49,66,94),1,v->downloads[j].label);
            text(1060,y+34,28,693-width,INK,0,v->rows[j]);
            slash(1778-width,y+12,width,58,12,ready?RGB(9,98,82):INK);
            centered(1778-width*.5f,y+25,23,width-19,WHITE,1,built_in?"Already built in SSU":action);
        } else {
            wrap(1060,y+(measure(v->rows[j],26,0)>721?8:24),26,721,INK,2,v->rows[j]);
        }
        if (pick && ps5_mod_warning(v,j)[0]) {
            box(1036,y+13,16,56,RGB(165,17,24));
            centered(1044,y+22,29,15,WHITE,1,"!");
        }
    }
    const char *action = requirements && v->index >= 0 && v->index < v->count && v->index < 5 ? v->downloads[v->index].action : "";
    int included = !strcmp(action, "Built in"), external = !strcmp(action, "External");
    if (*warning) {
        box(1028,792,796,146,INK);
        box(1028,792,9,146,RED);
        text(1054,800,26,730,WARNING_TEXT,1,"WARNING");
        wrap(1054,837,25,754,WARNING_TEXT,3,warning);
        hint(895,'T',"Warnings");
    } else if (pick && v->count) wrap(1042,815,25,773,WHITE,3,
        included ? "Already built in SSU. No separate download needed." :
        external ? "See the author's instructions for this requirement." : v->rows[v->index]);
    if (!pick && !*warning) wrap(1042,755,28,758,WHITE,3,v->kind==MOD_MANAGE ?
        "Changes apply after you close and reopen the game." :
        !strcmp(v->query,"delete") ? "Saved games and original FTP files are kept." :
        !strcmp(v->query,"resume") ? "Leaving this download discards the partial file." :
        !strcmp(v->query,"support") ? "SSU loads verified support files with compatible plugins." :
        "Enable mods in Installed. Online players need matching mods.");
    hint(114,'O',included || external ? "Details" : "Select");
    hint(1472,'X',"Back");
}

/* Keep the three slashes moving even while the network or disk is silent.
 * Only the lower fill and number represent completed work. */
static void waiting(const Ps5ServiceView *v, unsigned ms) {
    int folders=!strcmp(v->query,"folders");
    int unpack_kib=!strcmp(v->query,"unpack_kib");
    int unpack=unpack_kib || folders || !strcmp(v->query,"files");
    size_t done=unpack ? (size_t)v->page : v->completed;
    size_t total=unpack ? (size_t)v->pages : v->total;
    if (done>total) done=total;
    for (unsigned j=0;j<3;++j) {
        int t=(int)((ms+1200-j*240)%1200);
        if (t>600) t=1200-t;
        float intensity=t<340 ? (340-t)/340.f : 0;
        float y=429-17*intensity;
        unsigned color=RGB(238+(unsigned)(17*intensity),50+(unsigned)(170*intensity),41);
        slash(884+j*46,y+6,34,67,28,INK);
        slash(884+j*46,y,34,67,28,color);
    }
    centered(960,535,40,1650,WHITE,0,v->hint);
    if (!total) return;
    unsigned pct=(unsigned)((unsigned long long)done*100/total);
    char detail[80];
    if (unpack_kib)
        snprintf(detail,sizeof detail,"%u%%    /    %.1f of %.1f MB",pct,done*0.001024,total*0.001024);
    else if (unpack)
        snprintf(detail,sizeof detail,"%u%%    /    %zu of %zu %s",pct,done,total,folders?"folders":"files");
    else if (v->download_mbps > 0 && done < total) {
        double rate = GetTickCount64() - v->download_sample_ms < 2000 ? v->download_mbps : 0;
        snprintf(detail,sizeof detail,"%u%%    /    %.1f of %.1f MB    /    %.1f MB/s",
                 pct,done/1000000.,total/1000000.,rate);
    }
    else
        snprintf(detail,sizeof detail,"%u%%    /    %.1f of %.1f MB",pct,done/1000000.,total/1000000.);
    for (unsigned j=0;j<3;++j) {
        float x=624+226*j;
        double fill=3.0*done/total-j;
        slash(x,620,214,16,8,RGB(61,76,106));
        if (fill>0) slash(x,620,214*(fill<1 ? (float)fill : 1.f),16,8,YELLOW);
    }
    centered(960,671,29,1200,PAPER,0,detail);
}

void ps5_mod_draw(const Ps5ServiceView *v, float w, float h) {
    if (w<=0 || h<=0) return;
    scale=w/1920 < h/1080 ? w/1920 : h/1080;
    left=(w-1920*scale)*.5f;
    mod_images_sync(v);
    background(v);
    switch (v->kind) {
    case MOD_LIBRARY: case MOD_CATALOG: grid(v); break;
    case MOD_KEYBOARD: keyboard(v); break;
    case MOD_FILES: case MOD_MANAGE: case MOD_CONFIRM: files(v); break;
    case MOD_ABOUT: {
        int warnings=!strcmp(v->query,"warnings");
        box(91,190,1738,708,INK);
        box(91,190,10,708,warnings?RED:YELLOW);
        text(149,232,42,1614,YELLOW,1,v->cards[0].name);
        text(149,292,27,1614,BLUE,0,v->cards[0].author);
        for (int i=0;i<v->count && i<4;++i)
            wrap(149,356+i*131,29,1614,warnings?WARNING_TEXT:PAPER,3,v->rows[i]);
        hint(114,'X',warnings?"Back":"Back to files");
        break;
    }
    case MOD_WAIT: {
        waiting(v,(unsigned)(GetTickCount64()%1200));
        int state=ps5_mod_download_cancel_state();
        if (state==1) hint(1472,'X',"Cancel");
        else if (state==2) text(1472,990,28,300,WHITE,0,"Cancelling...");
        break;
    }
    default:
        for (int j=0;j<3;++j) slash(890+j*43,417,30,61,26,j==1?YELLOW:RED);
        centered(960,523,39,1650,WHITE,0,v->hint);
        if (v->kind==MOD_NOTICE) hint(114,'O',"Continue");
        break;
    }
}
