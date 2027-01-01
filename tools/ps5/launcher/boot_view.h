/* SSU boot UI. Draw exactly the same pixels in the PS5 and host preview builds.
 * SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include "screen.h"
#include "glyphs.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum { Width = 1920, Height = 1080, Left = 124, Track = 594 };
static uint32_t backdrop[Width * Height], canvas[Width * Height];

static void rectangle(int x, int y, int w, int h, uint32_t color) {
    for (int row = y; row < y + h; ++row)
        for (int col = x; col < x + w; ++col) canvas[row*Width + col] = color;
}

static void mask_at(int x, int y, const unsigned char *mask, int w, int h, int lean, uint32_t color) {
    if (x < 0 || y < 0 || x+w+lean > Width || y+h > Height) return;
    for (int j = 0; j < h; ++j) {
        uint32_t *row = canvas + (y+j)*Width + x + lean*(h-j)/h;
        for (int i = 0; i < w; ++i) {
            unsigned a = mask[j*w+i];
            if (!a) continue;
            uint32_t old = row[i], out = 0xff000000u;
            for (int shift = 0; shift <= 16; shift += 8) {
                unsigned bg = (old >> shift) & 255, fg = (color >> shift) & 255;
                out |= ((bg * (255-a) + fg*a + 127)/255) << shift;
            }
            row[i] = out;
        }
    }
}

static int glyph_index(char c) { return (c < 32 || c > 126 ? '?' : c) - 32; }

static void text_at(int x, int y, const char *s, uint32_t color) {
    for (; *s && x + GLYPH_W <= Width - 60; ++s) {
        int i = glyph_index(*s);
        mask_at(x, y, glyphs[i], GLYPH_W, GLYPH_H, 0, color);
        x += advance[i];
    }
}

/* Keep every diagnostic inside the dark left side, including long filenames. */
static int wrap_at(int y, const char *s, uint32_t color, int lines) {
    while (s && *s && lines-- > 0) {
        char line[120];
        int n = 0, space = 0, width = 0;
        while (s[n] && n < (int)sizeof(line)-1) {
            width += advance[glyph_index(s[n])];
            if (width > Track) break;
            if (s[n] == ' ') space = n;
            ++n;
        }
        if (s[n] && space) n = space;
        memcpy(line, s, n);
        line[n] = 0;
        text_at(Left, y, line, color);
        s += n;
        while (*s == ' ') ++s;
        y += 46;
    }
    return y;
}

static void heading(int y, int title) {
    mask_at(Left-2, y, titles[title], 420, 68, 13, 0xffffff);
}

static void track_at(int y, unsigned done, unsigned total, int steps) {
    int fill = total ? (int)((uint64_t)Track*done/total) : 0;
    for (int j = 0; j < 12; ++j) {
        int x = Left + (11-j)/2;
        rectangle(x, y+j, Track, 1, 0xff27334b);
        if (fill) {
            rectangle(x, y+j, fill, 1, j < 3 ? 0xffffdf82 : 0xffffac30);
            if (fill >= 6) rectangle(x+fill-6, y+j, 6, 1, 0xfffff1c5);
        }
        for (int i = 1; i < steps; ++i)
            rectangle(x + i*Track/steps-3, y+j, 6, 1, 0xff010412);
    }
}

/* Indeterminate progress during the game handoff. Never imply a completed
 * load just because all of the launcher's checks finished. */
enum { LoadingY = 523, LoadingH = 12 };
static void loading_track(unsigned tick) {
    const unsigned phase = tick % 64;
    const int length = 114;
    int pos = (int)(phase > 32 ? 64 - phase : phase) * (Track-length) / 32;
    for (int j = 0; j < LoadingH; ++j) {
        int x = Left + (LoadingH-1-j)/2;
        rectangle(x, LoadingY+j, Track, 1, 0xff27334b);
        rectangle(x+pos, LoadingY+j, length, 1, j < 3 ? 0xffffdf82 : 0xffffac30);
        rectangle(x+pos+(phase < 32 ? length-6 : 0), LoadingY+j, 6, 1, 0xfffff1c5);
    }
}

static void paint_boot(enum boot_stage stage, const char *detail) {
    memcpy(canvas, backdrop, sizeof(canvas));
    int building = stage == BOOT_BUILD;
    heading(433, building);
    char name[64], description[160], percent[12];
    unsigned done = 0, total = 0;
    if (building) {
        /* These counts are per module. Never present them as a whole-build ETA. */
        if (sscanf(detail, "%63[^:]: %u of %u", name, &done, &total) == 3 &&
            total && done <= total) {
            snprintf(description, sizeof description, "%s   /   %u of %u functions", name, done, total);
            detail = description;
        } else if (sscanf(detail, "Game module %u of %u", &done, &total) != 2 ||
                   !total || done > total) {
            total = 0;
        }
        if (total) {
            snprintf(percent, sizeof percent, "%u%%", (unsigned)(100ULL*done/total));
            int x = Left + Track;
            for (const char *s = percent; *s; ++s) x -= advance[glyph_index(*s)];
            text_at(x, 451, percent, 0xffc557);
        }
    }
    if (stage == BOOT_PLAY)
        loading_track(0);
    else if (!building)
        track_at(523, (unsigned)stage+1, 5, 5);
    else if (total)
        track_at(523, done, total, 1);
    else {
        /* A rule, not a bogus percentage for tasks with no known total. */
        rectangle(Left, 528, Track, 3, 0xff35415a);
        rectangle(Left, 528, 62, 3, 0xffffb441);
    }
    wrap_at(560, detail, 0xd4e2fa, 4);
    if (stage == BOOT_PLAY) {
        text_at(Left, 829, "Settings    R1 + Touchpad", 0xabbcd6);
        text_at(Left, 875, "Debug       L1 + Touchpad", 0xabbcd6);
    }
}

static void paint_result(const char *base, const char *update, const char *program, const char *action) {
    memcpy(canvas, backdrop, sizeof(canvas));
    heading(240, 2);
    rectangle(Left, 332, Track, 3, 0xffffb441);
    int y = wrap_at(368, action, 0xffcf73, 4) + 26;
    y = wrap_at(y, base, 0xd4e2fa, 2) + 10;
    y = wrap_at(y, update, 0xd4e2fa, 2) + 10;
    wrap_at(y, program, 0xd4e2fa, 2);
}
