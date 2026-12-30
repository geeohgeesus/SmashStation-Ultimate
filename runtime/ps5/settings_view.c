/* DualSense settings use the same type, quads and button shapes as the mod browser. */
#include "settings_view.h"
#include "overlay_style.h"

#define MUTED RGB(172,193,221)
#define GOLD RGB(255,201,61)
#define PANEL OVL_RGBA(11,21,44,238)
#define HAIR OVL_RGBA(157,192,234,66)

static void target(const SsuSettings *v,int kind,int i,float x,float y,float w,float h,float mid) {
    if (v->hit) v->hit(kind,i,left+x*scale,y*scale,w*scale,h*scale,left+mid*scale);
}

static void tab_strip(const SsuSettings *v,float y) {
    /* Longer labels get more space. text() also fits localized labels. */
    static const int widths[SSU_TABS]={265,180,169,170,163,301,196};
    box(108,y,1704,86,OVL_RGBA(8,16,34,220));
    badge(142,y+22,65,"L1");
    badge(1708,y+22,65,"R1");
    target(v,SSU_PREV,0,135,y,82,86,0);
    target(v,SSU_NEXT,0,1700,y,82,86,0);
    float x=238;
    for(int i=0;i<SSU_TABS;++i) {
        float width=widths[i];
        int on=i==v->active;
        if (on) {
            slash(x-6,y+11,width-8,64,18,YELLOW);
            slash(x-6,y+71,width-8,4,1,RGB(255,148,25));
        }
        centered(x+width/2,y+24,31,width-28,on?INK:MUTED,0,v->tabs[i]);
        target(v,SSU_TAB,i,x,y,width,86,0);
        x+=width;
    }
}

static void setting(const SsuSettings *v,int n,float y) {
    const SsuSetting *r=&v->rows[n];
    if (r->space) {
        box(161,y+30,993,2,HAIR);
        return;
    }
    int on=!v->foot && v->first+n==v->selected;
    if (on) {
        slash(137,y+3,1020,58,12,RED);
        slash(137,y+3,8,58,12,YELLOW);
        for(int i=0;i<4;i++) slash(1070+i*20,y+3,9,58,12,OVL_RGBA(255,175,79,45));
    } else if (r->selectable) {
        slash(144,y+3,1013,58,12,OVL_RGBA(56,86,134,83));
    }
    int value=r->value && *r->value;
    int arrows=r->choice && on;
    int note=r->note && *r->note;
    float end=1122;
    if (r->restart) { slash(1134,y+24,11,16,4,on?WHITE:GOLD); }
    if (note) {
        float tw=measure(r->note,23,0);
        if (tw>215) tw=215;
        text(end-tw,y+18,23,tw,on?WHITE:MUTED,0,r->note);
        end-=tw+24;
    }
    float valw=value ? measure(r->value,28,0)+(arrows?68:0) : 0;
    if (valw>end-565) valw=end-565;
    if (valw<0) valw=0;
    float vx=end-valw;
    text(175,y+13,30,vx-200,r->selectable?WHITE:MUTED,0,r->label);
    if (value) {
        if (arrows) {
            text(vx,y+11,31,25,YELLOW,0,"<");
            text(end-23,y+11,31,25,YELLOW,0,">");
        }
        text(vx+(arrows?34:0),y+15,28,valw-(arrows?68:0),
             on?WHITE:r->warn?GOLD:r->selectable?BLUE:MUTED,0,r->value);
    } else if (r->selectable) text(end-17,y+11,31,25,on?YELLOW:WHITE,0,">");
    target(v,SSU_ROW,n,142,y,1024,64,(vx+end)/2);
}

static void action(const SsuSettings *v,float x,float y,float width,int index,const char *name) {
    int on=v->foot==index;
    slash(x,y,width,56,12,on?YELLOW:RGB(40,57,87));
    centered(x+width/2+6,y+11,27,width-18,on?INK:WHITE,0,name);
    target(v,index==1?SSU_APPLY:SSU_QUIT,0,x,y,width,56,0);
}

static void panel(float w,float h,float y,float height,float list,float body) {
    scale=w/1920 < h/1080 ? w/1920 : h/1080;
    left=(w-1920*scale)*.5f;
    ovl_rect(0,0,w,h,OVL_RGBA(1,6,15,118));
    box(108,y+10,1704,height,OVL_RGBA(0,2,14,95));
    box(108,y,1704,height,PANEL);
    slash(109,list,278,body,body*.53f,OVL_RGBA(63,103,168,32));
    for(int i=0;i<8;i++) slash(1170+i*30,list,10,body,body*.53f,OVL_RGBA(60,93,150,40));
    box(108,y,1704,104,INK);
    slash(108,y,355,104,55,RED);
    box(108,y,60,104,RED);
    for (int i=0; i<4; ++i) slash(353+i*22,y,11,104,55,OVL_RGBA(255,185,87,55));
    slash(461,y,11,104,55,YELLOW);
    slash(480,y,5,104,55,WHITE);
    box(108,y+101,1704,4,RED);
    text(165,y+27,50,262,INK,1,"SETTINGS");
    text(162,y+23,50,262,WHITE,1,"SETTINGS");
}

/* Account, library, folder and confirmation dialogs share the SSU settings
 * artwork. Keep the worker's original cursor, actions and localized hints. */
void ps5_settings_service(const Ps5ServiceView *v,float w,float h) {
    if (w<=0 || h<=0) return;
    int info = !v->count || (v->count==1 && !strcmp(v->rows[0],"Back"));
    int count=v->count>SSU_VISIBLE?SSU_VISIBLE:v->count;
    int start=v->index-count+1;
    if (start<0) start=0;
    float body=info?284:76*(count<3?3:count)+52;
    float height=body+216, y=(1080-height)*.5f, list=y+104, footer=list+body;
    panel(w,h,y,height,list,body);
    text(559,y+28,39,1010,GOLD,1,v->title);
    if (info) {
        box(162,list+36,7,body-72,BLUE);
        wrap(207,list+55,32,1490,WHITE,5,v->hint);
    } else {
        char pos[48];
        snprintf(pos,sizeof pos,"%d / %d",v->index+1,v->count);
        centered(1689,y+33,30,185,MUTED,0,pos);
        for (int i=0;i<count;++i) {
            int row=start+i, on=row==v->index;
            float at=list+25+76*i;
            slash(145,at,1596,69,15,on?RED:OVL_RGBA(56,86,134,115));
            if (on) slash(145,at,9,69,15,YELLOW);
            const char *label=v->rows[row];
            int yes=!strncmp(label,"On    ",6), no=!strncmp(label,"Off   ",6);
            if (yes || no) {
                text(1584,at+17,27,121,on?WHITE:yes?BLUE:MUTED,0,yes?"On":"Off");
                label+=6;
            }
            float area=(yes || no)?1350:1490;
            int long_row=measure(label,30,0)>area;
            wrap(192,at+(long_row?3:15),long_row?25:30,area,WHITE,2,label);
        }
        if (v->count>count) {
            float track=76*count-7, thumb=track*count/v->count;
            box(1772,list+25,5,track,HAIR);
            box(1772,list+25+(track-thumb)*start/(v->count-count),5,thumb,BLUE);
        }
    }
    box(108,footer,1704,112,INK);
    box(108,footer,1704,2,HAIR);
    if (!v->count) {
        for(int i=0;i<3;++i) slash(166+i*27,footer+37,17,38,19,i==2?YELLOW:RED);
        text(287,footer+38,27,1370,PAPER,0,"SmashStation Ultimate");
    } else if (info) {
        button(178,footer+57,'X');
        text(221,footer+39,27,476,WHITE,0,"Back");
    } else {
        badge(161,footer+34,109,"D-pad");
        text(297,footer+38,27,253,WHITE,0,"Navigate");
        if (!strcmp(v->hint,"Select / Back") || !strcmp(v->hint,"Select or toggle / Cancel")) {
            int toggle = strstr(v->hint,"toggle") != NULL;
            button(586,footer+57,'O');
            text(624,footer+38,27,370,PAPER,0,toggle?"Select or toggle":"Select");
            button(1064,footer+57,'X');
            text(1102,footer+38,27,360,PAPER,0,toggle?"Cancel":"Back");
        } else wrap(568,footer+28,25,1180,PAPER,2,v->hint);
    }
}

static const SsuSettings *drawn;
void ps5_settings_draw(const SsuSettings *v,float w,float h) {
    if (w<=0 || h<=0) return;
    drawn=v;
    int visible=v->count-v->first;
    if (visible>SSU_VISIBLE) visible=SSU_VISIBLE;
    int slots=visible<5?5:visible;
    float body=slots*64+50, height=body+286, y=(1080-height)*.5f;
    float list=y+190, footer=list+body;
    panel(w,h,y,height,list,body);
    if (v->message && *v->message) wrap(562,y+23,25,1196,GOLD,2,v->message);
    else text(564,y+34,32,1150,GOLD,1,"SMASHSTATION ULTIMATE");
    tab_strip(v,y+104);
    for (int n=0;n<visible;++n) setting(v,n,list+25+n*64);
    if (v->count>visible && visible>0) {
        float track=64*visible-6, thumb=track*visible/v->count;
        if (thumb<28) thumb=28;
        box(1179,list+28,5,track,HAIR);
        box(1179,list+28+(track-thumb)*v->first/(v->count-visible),5,thumb,BLUE);
    }
    /* The right column stays fixed as the list scrolls. */
    box(1214,list+28,558,body-56,OVL_RGBA(3,10,27,175));
    box(1214,list+28,558,3,HAIR);
    box(1214,list+28,74,3,v->restart?GOLD:BLUE);
    text(1245,list+56,32,497,WHITE,0,v->title);
    if (v->help && *v->help) {
        char copy[1800];
        snprintf(copy,sizeof copy,"%s",v->help);
        for (char *p=copy;*p;++p) if (*p=='\n'||*p=='\r') *p=' ';
        int lines=(int)((body-160-(v->restart||v->note?46:0))/32);
        wrap(1245,list+113,25,493,MUTED,lines,copy);
    }
    if (v->restart || v->note) {
        slash(1245,footer-83,9,25,6,v->restart?GOLD:BLUE);
        text(1272,footer-86,24,464,v->restart?GOLD:BLUE,0,
             v->restart?"Applies on next launch":v->note);
    }
    box(108,footer,1704,96,INK);
    box(108,footer,1704,2,HAIR);
    badge(149,footer+28,109,"D-pad");
    text(284,footer+32,26,250,WHITE,0,"Move / change");
    button(540,footer+49,'O');
    text(572,footer+32,26,146,WHITE,0,"Select");
    button(725,footer+49,'X');
    text(757,footer+32,26,138,WHITE,0,"Back");
    if (!v->debug) {
        badge(908,footer+28,214,"L1 + Touchpad");
        text(1146,footer+32,26,135,WHITE,0,"Debug");
    }
    action(v,1319,footer+21,225,1,"How to apply");
    action(v,1568,footer+21,192,2,"Quit game");
}

void ps5_settings_confirm(const char *question,const char *detail) {
    if (!drawn) return;
    box(0,0,1920,1080,OVL_RGBA(0,4,13,176));
    box(515,374,890,332,NIGHT);
    box(515,374,890,6,RED);
    text(570,413,40,780,WHITE,0,question);
    wrap(570,486,27,780,MUTED,3,detail);
    button(601,638,'O'); text(637,621,28,324,WHITE,0,"Confirm");
    button(1001,638,'X'); text(1037,621,28,299,WHITE,0,"Cancel");
    target(drawn,SSU_YES,0,564,603,373,70,0);
    target(drawn,SSU_NO,0,965,603,374,70,0);
}
