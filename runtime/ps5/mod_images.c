/* Only service workers decode. The present thread owns one RGBA atlas.
 * Focus, paging through files and keyboard input never trigger a new upload. */
#include <windows.h>
#include <stdlib.h>
#include <string.h>
#include "../gpu_overlay.h"
#include "services.h"
#include "mod_images.h"

#define STBI_ONLY_JPEG
#define STBI_ONLY_PNG
#define STBI_NO_STDIO
#define STBI_NO_LINEAR
#define STBI_NO_HDR
#define STBI_NO_SIMD
#define STBI_MAX_DIMENSIONS 2048
#define STB_IMAGE_STATIC
#define STB_IMAGE_IMPLEMENTATION
#include "../../third_party/stb/stb_image.h"

enum { CW = 530, CH = 332, AW = CW*MOD_COLUMNS, AH = CH*2, CACHE = MOD_CARDS*3 };
typedef struct {
    int id, w, h;
    ULONGLONG age, retry;
    unsigned char *rgba;
} Picture;
static SRWLOCK pics_lock = SRWLOCK_INIT;
static Picture cache[CACHE];
static unsigned char *atlas;
static struct { int id, w, h; } slots[MOD_CARDS];
static unsigned version = 0x53000000u;
static ULONGLONG sequence;

static Picture *find_pic(int id) {
    if (id <= 0) return NULL;
    for (int i=0; i<CACHE; i++)
        if (cache[i].id == id) return &cache[i];
    return NULL;
}

int ps5_mod_cached(int id) {
    AcquireSRWLockExclusive(&pics_lock);
    Picture *p = find_pic(id);
    int ok = p && (p->rgba || p->retry > GetTickCount64());
    if (ok) p->age = ++sequence;
    ReleaseSRWLockExclusive(&pics_lock);
    return ok;
}

int ps5_mod_preview(int id, const unsigned char *bytes, size_t length) {
    if (id <= 0 || length > (2u << 20)) return 0;
    unsigned char *data = NULL;
    int w=0, h=0, n=0, x=0, y=0;
    if (bytes && length >= 8 && stbi_info_from_memory(bytes,(int)length,&x,&y,&n) &&
        x > 0 && y > 0 && (size_t)x*y <= 2097152) {
        unsigned char *src = stbi_load_from_memory(bytes,(int)length,&x,&y,&n,4);
        if (src) {
            w = x > CW ? CW : x;
            h = y*w/x;
            if (h > CH) { h=CH; w=x*h/y; }
            if (w && h) data = malloc((size_t)w*h*4);
            if (data) {
                if (w == x && h == y) memcpy(data,src,(size_t)w*h*4);
                else for (int j=0; j<h; ++j)
                    for (int i=0; i<w; ++i)
                        memcpy(data+4*(j*w+i),src+4*((j*y/h)*x+i*x/w),4);
            }
            stbi_image_free(src);
        }
    }
    AcquireSRWLockExclusive(&pics_lock);
    Picture *p = find_pic(id);
    if (!p) {
        p = cache;
        for (int i=1; i<CACHE; ++i) if (cache[i].age < p->age) p = &cache[i];
    }
    if (!data && p->id == id && p->rgba) {
        ReleaseSRWLockExclusive(&pics_lock);
        return 1;
    }
    free(p->rgba);
    *p = (Picture){id,w,h,++sequence,GetTickCount64()+20000,data};
    ReleaseSRWLockExclusive(&pics_lock);
    return data != NULL;
}

/* Slots carry submission IDs, never indices from a pending HTTP request.
 * Keep a selected card resident when changing between grid and full preview. */
void mod_images_sync(const Ps5ServiceView *v) {
    if (!v->card_count) return;
    if (!atlas) atlas = calloc((size_t)AW*AH,4);
    if (!atlas) return;
    int used[MOD_CARDS] = {0};
    AcquireSRWLockExclusive(&pics_lock);
    for (int j=0; j<MOD_CARDS; j++)
        for (int i=0; i<v->card_count; i++)
            if (slots[j].id > 0 && slots[j].id == v->cards[i].id) used[j]=1;
    for (int i=0; i<v->card_count; i++) {
        int id = v->cards[i].id, slot=0, found=0;
        Picture *p = find_pic(id);
        if (!p || !p->rgba) continue;
        for (int j=0; j<MOD_CARDS; j++) if (slots[j].id==id) found=1;
        if (found) continue;
        while (slot<MOD_CARDS && used[slot]) ++slot;
        if (slot>=MOD_CARDS) break;
        used[slot]=1;
        slots[slot].id=id; slots[slot].w=p->w; slots[slot].h=p->h;
        unsigned char *dst=atlas+4*((slot/MOD_COLUMNS)*CH*AW+(slot%MOD_COLUMNS)*CW);
        for (int j=0;j<p->h;++j) memcpy(dst+4*j*AW,p->rgba+4*j*p->w,(size_t)4*p->w);
        version++;
    }
    ReleaseSRWLockExclusive(&pics_lock);
}

int mod_image_draw(int id, float x, float y, float w, float h, int fit) {
    if (!atlas || id<=0) return -1;
    for (int i=0; i<MOD_CARDS; i++) {
        if (slots[i].id != id) continue;
        float sw=slots[i].w, sh=slots[i].h;
        float sx=(i%MOD_COLUMNS)*CW, sy=(i/MOD_COLUMNS)*CH;
        float ratio = sw/sh, target = w/h;
        if (fit || ratio < target*.67f || ratio > target*1.45f) {
            if (ratio > target) { y+=(h-w/ratio)*.5f; h=w/ratio; }
            else { x+=(w-h*ratio)*.5f; w=h*ratio; }
        } else if (ratio>target) { sx+=(sw-sh*target)*.5f; sw=sh*target; }
        else { sy+=(sh-sw/target)*.5f; sh=sw/target; }
        ovl_image_tint(atlas,AW,AH,version,sx+.5f,sy+.5f,sw>1?sw-1:sw,sh>1?sh-1:sh,
                       x,y,w,h,0xffffffffu,1);
        return 1;
    }
    return ps5_mod_cached(id) ? -1 : 0;
}
