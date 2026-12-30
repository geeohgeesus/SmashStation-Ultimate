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

static int plugin_page(const Ps5ServiceView *v) {
    return v->kind==MOD_CATALOG && !strcmp(v->rows[2],"plugin_installers");
}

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
                    v->kind==MOD_TYPES ? "CATEGORIES" :
                    v->kind==MOD_TOOLS ? "MOD TOOLS" :
                    v->kind==MOD_LIBRARY ? "INSTALLED" :
                    v->kind==MOD_FILES ? "MOD DETAILS" :
                    v->kind==MOD_ABOUT && !strcmp(v->query,"conflict") ? "CONFLICT CHECK" :
                    v->kind==MOD_ABOUT && (!strcmp(v->query,"issues") || !strcmp(v->query,"report")) ? "CHECK RESULTS" :
                    v->kind==MOD_ABOUT && !strcmp(v->query,"sort") ? "AUTO-SORT" :
                    v->kind==MOD_ABOUT && !strcmp(v->query,"guide") ? "SETUP GUIDE" :
                    v->kind==MOD_ABOUT ? (!strcmp(v->query,"warnings")?"WARNINGS":"DESCRIPTION") :
                    v->kind==MOD_MANAGE ? "MANAGE MOD" :
                    v->kind==MOD_CONFIRM ? (!strcmp(v->query,"delete") ? "MANAGE MOD" : "INSTALL MOD") : "GAMEBANANA";
    int alert=v->kind==MOD_ABOUT && (!strcmp(v->query,"warnings") || !strcmp(v->query,"conflict") || !strcmp(v->query,"issues"));
    if (v->kind==MOD_CATALOG || v->kind==MOD_LIBRARY) {
        text(596,25,39,290,YELLOW,1,tab);
        text(918,31,27,137,BLUE,1,"CATEGORY");
        text(1068,29,29,390,WHITE,0,v->rows[0][0]?v->rows[0]:"All");
        if (!v->hint[0]) text(596,80,27,210,PAPER,0,v->rows[1]);
        if (v->query[0]) {
            text(821,80,27,104,BLUE,1,"SEARCH");
            text(938,80,27,518,WHITE,0,v->query);
        }
    } else text(596,57,39,570,alert?WARNING_TEXT:YELLOW,1,tab);
    if (plugin_page(v) && v->pages==2) {
        badge(1490,59,66,"R1");
        text(1575,61,28,275,WHITE,0,"Skyline mods");
    } else if (v->pages>1 && v->kind!=MOD_WAIT) {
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

static unsigned state_color(int state) {
    if (state==SSU_MOD_LOADED) return RGB(47,220,157);
    if (state==SSU_MOD_FAILED || state==SSU_MOD_SKIPPED) return WARNING_TEXT;
    return state==SSU_MOD_OFF ? RGB(100,183,255) : YELLOW;
}

static const char *state_text(int state) {
    switch (state) {
    case SSU_MOD_LOADED: return "LOADED";
    case SSU_MOD_START: return "NEXT LAUNCH";
    case SSU_MOD_STOP: return "OFF NEXT LAUNCH";
    case SSU_MOD_PARTIAL: return "PARTLY LOADED";
    case SSU_MOD_FAILED: return "FAILED";
    case SSU_MOD_SKIPPED: return "SKIPPED";
    case SSU_MOD_CHANGED: return "RESTART TO APPLY";
    default: return "OFF";
    }
}

static void plugin_tile(const Ps5ModCard *c,float x,float y,int focus,
                        const char *status,const char *purpose) {
    int shared=!c->author[0];
    unsigned accent=shared?BLUE:YELLOW;
    int ready=!strcmp(status,"Enabled") || (shared && !strcmp(status,"Installed"));
    unsigned dot=!strcmp(status,"Download")?SUB:ready?RGB(0,128,88):RGB(31,94,190);
    box(x,y,408,234,RGB(19,35,63));
    slash(x+96,y,170,234,134,OVL_RGBA(57,92,155,60));
    for (int k=0;k<4;k++) slash(x+280+k*21,y,9,90,51,OVL_RGBA(99,147,217,50));
    box(x,y,408,6,accent);
    text(x+22,y+23,23,365,accent,0,c->category);
    text(x+21,y+69,42,366,WHITE,1,c->name);
    wrap(x+22,y+141,26,360,PAPER,2,purpose);
    box(x,y+234,408,76,focus?YELLOW:PAPER);
    slash(x+22,y+259,11,26,12,dot);
    text(x+61,y+255,28,333,INK,0,status);
}

static void card(const Ps5ServiceView *v, int i, int focus, int local) {
    const Ps5ModCard *c=&v->cards[i];
    float x=96+(i%4)*440, y=192+(i/4)*352;
    if (focus) {
        box(x-13,y-13,434,336,RED);
        box(x-9,y-9,426,328,YELLOW);
        box(x-4,y-4,416,318,INK);
    } else {
        box(x+6,y+8,408,310,OVL_RGBA(0,0,0,144));
        box(x-3,y-3,414,316,INK);
    }
    if (plugin_page(v)) {
        plugin_tile(c,x,y,focus,v->rows[3+i],v->rows[3+v->card_count+i]);
        return;
    }
    box(x,y,408,310,focus ? YELLOW : PAPER);
    picture(c->id,x,y,408,225,0);
    float width=measure(c->name,27,0);
    wrap(x+15,y+(width<=378?250:234),27,378,INK,2,c->name);
    if (c->installed) {
        unsigned color=state_color(c->installed);
        box(x+391,y+225,17,85,color);
        if (local) {
            const char *label=state_text(c->installed);
            float w=measure(label,21,1)+34;
            box(x+408-w,y+186,w,39,INK);
            box(x+408-w,y+186,5,39,color);
            text(x+426-w,y+193,21,w-22,color,1,label);
        }
    }
}

static void grid(const Ps5ServiceView *v) {
    int local=v->kind==MOD_LIBRARY;
    for (int i=0;i<v->card_count;i++) {
        card(v,i,i==v->index,local);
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
        if (plugin_page(v) && sel->author[0])
            snprintf(by,sizeof by,"By %s    /    Enable with your mod and restart SSU",sel->author);
        else if (plugin_page(v))
            snprintf(by,sizeof by,"Shared support file    /    SSU loads it when needed");
        else snprintf(by,sizeof by,"%s%s%s%s%s",sel->category[0]?sel->category:local?"Installed mods":"GameBanana",
                 sel->author[0]?"    /    by ":"",sel->author,sel->installed && !local?"    /    ":"",
                 sel->installed && !local?"Installed":"");
        slash(96,887,10,37,18,YELLOW);
        text(135,887,28,plugin_page(v)?1270:980,WHITE,0,by);
        if (plugin_page(v) && v->pages==2) text(1440,887,27,394,WHITE,0,"R1   Browse GameBanana");
        else if (local) text(1170,887,27,650,WHITE,0,"Select a mod for status and setup");
        else if (v->pages>1) text(1505,887,27,336,WHITE,0,"L1 / R1   Change page");
    } else {
        int filtered=v->rows[0][0] && strcmp(v->rows[0],"All");
        centered(960,439,60,1580,WHITE,1,v->hint[0]?"CONNECTION LOST":
                 v->query[0] || filtered || !local?"NO MATCHES":"NO INSTALLED MODS");
        centered(960,538,33,1600,PAPER,0,v->hint[0]?v->hint:
                 v->query[0]?"Go back to clear the search or press R3 to change categories.":
                 filtered?"Press R3 and choose All to see every category.":
                 local?"Press Square to browse GameBanana.":"Try again later.");
    }
    if (v->card_count || v->hint[0]) hint(114,'O',v->hint[0]?"Retry":local?"Manage":plugin_page(v)?"Select":"Preview");
    hint(local?364:435,'T',"Search");
    hint(local?610:755,'S',local?"Browse":"Installed");
    float category_x=local?838:1092;
    badge(category_x,987,67,"R3");
    text(category_x+84,990,28,210,WHITE,0,"Categories");
    if (local) {
        badge(1160,987,137,"OPTIONS");
        text(1314,990,27,174,WHITE,0,"Mod tools");
    }
    hint(1548,'X',v->query[0]?"Clear search":"Back");
}

static void type_picker(const Ps5ServiceView *v) {
    text(96,183,35,950,YELLOW,1,v->hint);
    text(96,227,27,1700,PAPER,0,"Choose a category to filter the list and search results.");
    for (int i=0;i<v->count && i<15;++i) {
        float x=96+(i%MOD_TYPE_COLS)*584, y=306+(i/MOD_TYPE_COLS)*124;
        int focus=i==v->index, active=!strcmp(v->rows[i],v->query);
        if (focus) box(x-9,y-9,578,112,RED);
        box(x-3,y-3,566,100,INK);
        box(x,y,560,94,focus?YELLOW:NIGHT);
        box(x,y,8,94,focus?RED:active?BLUE:SUB);
        text(x+30,y+26,32,active?390:510,focus?INK:WHITE,0,v->rows[i]);
        if (active) {
            slash(x+433,y+25,111,44,12,INK);
            centered(x+493,y+33,22,96,BLUE,1,"ACTIVE");
        }
    }
    hint(114,'O',"Select");
    hint(1472,'X',"Cancel");
}

static void mod_tools(const Ps5ServiceView *v) {
    text(99,182,43,1690,YELLOW,1,v->query);
    text(101,240,28,1700,PAPER,0,v->hint);
    for(int i=0;i<v->count && i<6;i++) {
        float y=303+i*101;
        int focus=i==v->index;
        if(focus) box(92,y-6,1732,96,RED);
        box(98,y,1720,84,focus?YELLOW:NIGHT);
        box(98,y,10,84,focus?RED:BLUE);
        text(143,y+22,32,1626,focus?INK:WHITE,0,v->rows[i]);
    }
    hint(114,'O',"Select");
    hint(1472,'X',"Back");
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

static void download_info(const Ps5ServiceView *v) {
    int row = PS5_DETAIL_ROW(v->count,v->index);
    float y = 247 + 68*v->count;
    box(1026,y,798,938-y,INK);
    box(1026,y,798,3,YELLOW);
    text(1048,y+9,26,498,YELLOW,1,"SETUP & COMPATIBILITY");
    centered(1718,y+10,24,170,PAPER,0,v->rows[row]);
    for (int j=0; j<PS5_DETAIL_LINES(v->count); ++j) {
        const char *s = v->rows[row+1+j];
        if (!*s) break;
        unsigned color = *s=='!' ? WARNING_TEXT : *s=='+' ? BLUE : WHITE;
        text(1048,y+49+33*j,25,752,color,0,s+1);
    }
    badge(440,996,162,"LEFT / RIGHT");
    text(625,997,28,309,WHITE,0,"Scroll details");
    if (ps5_mod_warning(v,v->index)[0]) hint(1034,'T',"Show warning");
}

static void files(const Ps5ServiceView *v) {
    const Ps5ModCard *c=v->cards;
    const char *warning=ps5_mod_warning(v,v->index);
    int pick=v->kind==MOD_FILES;
    int details=ps5_mod_details(v);
    int requirements=pick && !strcmp(v->query,"requirements");
    int manage=v->kind==MOD_MANAGE;
    int preview=pick && v->hint[0];
    if (preview) {
        box(100,180,778,442,INK);
        picture(c->id,105,185,768,432,1);
        wrap(100,642,34,872,WHITE,2,c->name);
        wrap(100,774,27,870,PAPER,5,v->hint);
    } else if (v->kind==MOD_CONFIRM && !c->id &&
               (!strcmp(v->query,"plugin") || !strcmp(v->query,"support"))) {
        box(94,206,886,502,INK);
        box(99,211,876,492,RGB(19,35,63));
        slash(309,211,345,492,282,OVL_RGBA(57,92,155,60));
        for (int k=0;k<4;k++) slash(721+k*43,211,19,180,100,OVL_RGBA(99,147,217,50));
        text(148,369,32,770,BLUE,0,c->category);
        text(145,433,72,770,WHITE,1,c->name);
    } else {
        box(94,206,886,502,INK);
        picture(c->id,99,211,876,492,1);
        wrap(96,738,36,879,WHITE,2,c->name);
    }
    if (manage) hint(443,'S',"Setup guide");
    if (manage && c->id && !v->query[0]) {
        badge(737,879,129,"OPTIONS");
        text(887,882,25,125,WHITE,0,"Files");
    }
    if (c->author[0]) {
        char by[156];
        snprintf(by,sizeof by,"by %s",c->author);
        text(100,preview?729:841,28,867,BLUE,0,by);
    }
    text(1044,details?171:205,40,775,YELLOW,1,requirements?"FILES & REQUIREMENTS":pick?"DOWNLOADS":manage?"MOD STATUS":
        !strcmp(v->query,"delete")?"DELETE MOD?":
        !strcmp(v->query,"resume")?"DOWNLOAD PAUSED":
        !strcmp(v->query,"support")?"SHARED SUPPORT FILE":
        !strcmp(v->query,"plugin")?"OPTIONAL PLUGIN":
        !strcmp(v->query,"update")?"REVIEW UPDATE":
        !strcmp(v->query,"costume")?"COSTUME ONLY":!strcmp(v->query,"compatible")?"GAMEPLAY MOD":"CONFIRM DOWNLOAD");
    if (!pick) wrap(1045,296,29,765,manage?state_color(c->installed):WHITE,4,v->hint);
    for (int j=0; j<v->count; j++) {
        float y=details ? 234+j*68 : (pick?298:467)+j*98;
        float h=details ? 58 : 82;
        if (v->index==j) slash(1022,y-5,795,h+10,16,RED);
        slash(1027,y,785,h,16,v->index==j?YELLOW:PAPER);
        if (requirements && j<5) {
            const char *action=v->downloads[j].action;
            int built_in=!strcmp(action,"Built in");
            int ready=!strcmp(action,"Installed") || !strcmp(action,"Enabled") || built_in;
            float width=built_in?306:183;
            text(1060,y+(details?1:7),20,693-width,RGB(49,66,94),1,v->downloads[j].label);
            text(1060,y+(details?23:34),details?25:28,693-width,INK,0,v->rows[j]);
            slash(1778-width,y+7,width,h-14,12,ready?RGB(9,98,82):INK);
            centered(1778-width*.5f,y+h*.5f-15,23,width-19,WHITE,1,built_in?"Already built in SSU":action);
        } else if (details) {
            wrap(1060,y+(measure(v->rows[j],23,0)>721?0:14),23,721,INK,2,v->rows[j]);
        } else {
            wrap(1060,y+(measure(v->rows[j],26,0)>721?8:24),26,721,INK,2,v->rows[j]);
        }
        if (pick && ps5_mod_warning(v,j)[0]) {
            box(1036,y+7,16,h-14,RGB(165,17,24));
            centered(1044,y+h*.5f-18,29,15,WHITE,1,"!");
        }
    }
    const char *action = requirements && v->index >= 0 && v->index < v->count && v->index < 5 ? v->downloads[v->index].action : "";
    int included = !strcmp(action, "Built in"), external = !strcmp(action, "External");
    if (details) {
        download_info(v);
    } else if (*warning) {
        box(1028,792,796,146,INK);
        box(1028,792,9,146,RED);
        text(1054,800,26,730,WARNING_TEXT,1,"WARNING");
        wrap(1054,837,25,754,WARNING_TEXT,3,warning);
        hint(895,'T',"Warnings");
    } else if (pick && v->count) wrap(1042,815,25,773,WHITE,3,
        included ? "Already built in SSU. No separate download needed." :
        external ? "See the author's instructions for this requirement." : v->rows[v->index]);
    if (!pick && !*warning) wrap(1042,755,28,758,WHITE,3,v->kind==MOD_MANAGE ?
        "Press Square for load results, requirements and setup." :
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
    case MOD_TYPES: type_picker(v); break;
    case MOD_TOOLS: mod_tools(v); break;
    case MOD_KEYBOARD: keyboard(v); break;
    case MOD_FILES: case MOD_MANAGE: case MOD_CONFIRM: files(v); break;
    case MOD_ABOUT: {
        int warnings=!strcmp(v->query,"warnings") || !strcmp(v->query,"issues");
        int conflict=!strcmp(v->query,"conflict");
        box(91,190,1738,708,INK);
        box(91,190,10,708,warnings || conflict?RED:YELLOW);
        text(149,232,42,1614,YELLOW,1,v->cards[0].name);
        text(149,292,27,1614,conflict?WARNING_TEXT:BLUE,0,v->hint[0]?v->hint:v->cards[0].author);
        for (int i=0;i<v->count && i<4;++i)
            wrap(149,356+i*131,29,1614,warnings || conflict?WARNING_TEXT:PAPER,3,v->rows[i]);
        if (conflict || !strcmp(v->query,"sort")) {
            hint(114,'O',v->page<v->pages?"Next page":conflict?"Enable anyway":"Save order");
            hint(1472,'X',"Cancel");
        } else hint(114,'X',"Back");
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
