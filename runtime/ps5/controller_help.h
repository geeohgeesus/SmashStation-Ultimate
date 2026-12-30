#pragma once
#include <stdint.h>
#include <string.h>

/* The connection and reconnect popups have face letters baked into the
 * pad silhouette. Match both complete, linear BC7 images from the supported
 * game version. Leave custom art and all unrelated textures alone. */
static inline int ps5_stock_pad_art(const uint8_t *blocks, unsigned width, unsigned height) {
    if (width != 256 || height != 240 || !blocks) return 0;
    uint64_t key = UINT64_C(14695981039346656037);
    for (unsigned i = 0; i < 256*240; ++i)
        key = (key ^ blocks[i]) * UINT64_C(1099511628211);
    return key == UINT64_C(0xc4e22c2347164bab) || key == UINT64_C(0xdf9c4b270bd736ac);
}

/* Original controller pictogram in the same 256 by 240 cell. Draw a
 * rounded stroke between two points, with a disk for equal endpoints. */
static void ps5_pad_stroke(uint8_t *buf, int x, int y, int x2, int y2, float r, unsigned rgb) {
    int dx = x2-x, dy = y2-y, m = (int)r+2;
    int x0 = (x<x2 ? x : x2)-m, x1 = (x>x2 ? x : x2)+m;
    int y0 = (y<y2 ? y : y2)-m, y1 = (y>y2 ? y : y2)+m;
    float inv = dx || dy ? 1.f / (dx*dx+dy*dy) : 0.f;
    for (int j = y0 < 0 ? 0 : y0; j <= y1 && j < 240; ++j)
        for (int i = x0 < 0 ? 0 : x0; i <= x1 && i < 256; ++i) {
            float u = ((i-x)*dx+(j-y)*dy)*inv;
            u = u < 0 ? 0 : u > 1 ? 1 : u;
            float a = i-x-u*dx, b = j-y-u*dy;
            float edge = .5f+(r*r-a*a-b*b)/(2*r);
            if (edge <= 0) continue;
            float alpha = edge >= 1 ? 1 : edge;
            uint8_t *p = buf + (j*256+i)*4;
            float keep = (1-alpha) * p[3] / 255.f;
            for (int c = 0; c < 3; ++c)
                p[c] = (uint8_t)((alpha*((rgb>>(16-8*c))&255)+keep*p[c])/(alpha+keep)+.5f);
            p[3] = (uint8_t)(255*(alpha+keep)+.5f);
        }
}

static inline void ps5_pad_diagram(uint8_t *buf) {
    const unsigned ink=0x101727, rim=0x364154, white=0xeff4fb, gray=0xc4cfdf, blue=0x478fff;
    memset(buf, 0, 256*240*4);
#define STROKE(x,y,x2,y2,r,c) ps5_pad_stroke(buf,x,y,x2,y2,r,c)
#define DOT(x,y,r,c) STROKE(x,y,x,y,r,c)
    for (int layer = 0; layer < 2; ++layer) {
        int extra = layer ? 0 : 3;
        for (int side = -1; side <= 1; side += 2) {
            int x = 128+side*72;
            if (!layer) STROKE(x-13,59,x+13,59,12,ink);
            for (int k = 0; k <= 9; ++k)
                DOT(x+side*k*2,92+9*k,45-2.6f*k+extra,layer ? (k>6 ? gray : white) : ink);
        }
        STROKE(63,93,193,93,46+extra,layer ? white : ink);
    }
    STROKE(96,125,160,125,29,ink);
    STROKE(100,88,156,88,22,ink);
    STROKE(93,61,163,61,9,blue);
    STROKE(101,81,155,81,12,blue);
    for (int j=0; j<12; ++j)
        STROKE(92+j/2,58+2*j,164-j/2,58+2*j,6,white);
    for (int side = -1; side <= 1; side += 2) {
        int x=128+side*34;
        DOT(x,132,23,ink);
        DOT(x,132,17,rim);
        DOT(x,132,14,0x242c3b);
        STROKE(128+side*55,64,128+side*55,70,2.8f,rim);
    }
    for (int i=-1;i<=1;++i) DOT(128+i*5,102,1.3f,gray);
    STROKE(125,127,131,127,3,white);
    STROKE(125,137,131,137,1.6f,gray);
    DOT(204,96,32,white);
    DOT(52,96,32,white);
    STROKE(37,96,68,96,6,ink);
    STROKE(52,81,52,111,6,ink);
    DOT(52,96,4,rim);
    DOT(204,76,10,ink); DOT(204,116,10,ink);
    DOT(184,96,10,ink); DOT(224,96,10,ink);
    STROKE(204,70,198,80,1.2f,0x69eebc);
    STROKE(204,70,210,80,1.2f,0x69eebc);
    STROKE(198,80,210,80,1.2f,0x69eebc);
    DOT(224,96,6.7f,0xff7979); DOT(224,96,4.4f,ink);
    STROKE(199,111,209,121,1.3f,0x78b8ff);
    STROKE(199,121,209,111,1.3f,0x78b8ff);
    for (int k=-5; k<=5; k+=10) {
        STROKE(184+k,91,184+k,101,1.1f,0xff9dda);
        STROKE(179,96+k,189,96+k,1.1f,0xff9dda);
    }
#undef DOT
#undef STROKE
}
