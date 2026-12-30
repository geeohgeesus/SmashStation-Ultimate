/* Shared SSU overlay elements. The caller sets scale and left once per frame. */
#pragma once
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "../gpu_overlay.h"
#include "../ui_utf8.h"
#include "prompt_controls.h"

#undef RGB
#define RGB(r,g,b) OVL_RGBA(r,g,b,255)
#define INK RGB(10,15,29)
#define NIGHT RGB(22,32,54)
#define WHITE RGB(255,255,255)
#define PAPER RGB(247,248,251)
#define YELLOW RGB(255,220,45)
#define RED RGB(238,50,41)
#define SUB RGB(78,87,105)
#define BLUE RGB(79,212,255)

static float scale, left;

static void box(float x,float y,float w,float h,unsigned color) {
    ovl_rect(left+x*scale,y*scale,w*scale,h*scale,color);
}

static void slash(float x,float y,float w,float h,float lean,unsigned color) {
    float a=left+x*scale, b=y*scale, c=a+w*scale, d=b+h*scale, s=lean*scale;
    float p[8]={a+s,b,c+s,b,c,d,a,d};
    ovl_quad_soft(p,color);
}

static float measure(const char *s, float size, int title) {
    float w=0;
    while (*s) w+=ovl_mod_glyph(0,0,size,0,title,ui_utf8_next(&s));
    return w;
}

static void text(float x,float y,float size,float max,unsigned color,int title,const char *s) {
    float w=measure(s,size,title);
    if (w>max) {
        float small=size*max/w;
        size=small<size*.83f ? size*.83f : small;
    }
    float dots=measure("...",size,title);
    int clip=measure(s,size,title)>max+.1f;
    float at=0;
    while (*s) {
        unsigned cp=ui_utf8_next(&s);
        if (clip && at+ovl_mod_glyph(0,0,size,0,title,cp)+dots>max) {
            s="...";
            clip=0;
            continue;
        }
        at+=ovl_mod_glyph(left+(x+at)*scale,y*scale,size*scale,color,title,cp)/scale;
    }
}

static void centered(float cx,float y,float sz,float max,unsigned c,int title,const char *s) {
    float w=measure(s,sz,title);
    text(cx-(w>max?max:w)*.5f,y,sz,max,c,title,s);
}

static void wrap(float x,float y,float sz,float max,unsigned c,int lines,const char *s) {
    while (*s && lines>0) {
        if (--lines==0 || measure(s,sz,0)<=max) {text(x,y,sz,max,c,0,s); break;}
        const char *p=s, *end=s, *word=NULL;
        float w=0;
        while (*p) {
            if (*p==' ') word=p;
            w+=ovl_mod_glyph(0,0,sz,0,0,ui_utf8_next(&p));
            if (w>max || p-s>=318) break;
            end=p;
        }
        if (word && word>s) end=word;
        if (end==s) return;
        char line[320];
        memcpy(line,s,end-s); line[end-s]=0;
        text(x,y,sz,max,c,0,line);
        s=end;
        while (*s==' ') ++s;
        y+=sz*1.24f;
    }
}

/* Face symbols are vector strokes, independent of the current font. */
static void line(float x,float y,float x1,float y1,float dx,float dy,unsigned color) {
    float p[8]={x-dx,y-dy,x1-dx,y1-dy,x1+dx,y1+dy,x+dx,y+dy};
    for (int i=0; i<8; ++i) p[i]=p[i]*scale+(i%2?0:left);
    ovl_quad_soft(p,color);
}
static void button(float x,float y,char k) {
    k = ps5_prompt_symbol(k);
    if (k=='X') {
        line(x-12,y-12,x+12,y+12,-2,2,BLUE);
        line(x+12,y-12,x-12,y+12,2,2,BLUE);
    } else if (k=='O') {
        float dx=14,dy=0;
        for(int j=0;j<20;++j) {
            float nx=dx*.9510565f-dy*.309017f, ny=dy*.9510565f+dx*.309017f;
            line(x+dx,y+dy,x+nx,y+ny,(dx+nx)*.093f,(dy+ny)*.093f,RGB(255,102,106));
            dx=nx;dy=ny;
        }
    } else if (k=='T') {
        unsigned t=RGB(75,242,183);
        line(x-16,y+12,x,y-15,2.2f,1.25f,t);
        line(x,y-15,x+16,y+12,-2.2f,1.25f,t);
        box(x-18,y+10,36,5,t);
    } else {
        unsigned t=RGB(255,151,220);
        box(x-15,y-15,30,5,t); box(x-15,y+10,30,5,t);
        box(x-15,y-10,5,20,t); box(x+10,y-10,5,20,t);
    }
}

static inline void hint(float x, char k, const char *s) {
    button(x,1007,k);
    text(x+32,990,28,242,WHITE,0,s);
}

static void badge(float x,float y,float w,const char *s) {
    slash(x,y,w,41,6,PAPER);
    centered(x+w/2+2,y+5,25,w-6,INK,0,s);
}
