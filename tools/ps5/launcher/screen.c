/* VideoOut tiling follows SwanStationPS5 and the PS5_Vulkan PS5 platform kit.
 * SPDX-License-Identifier: GPL-3.0-or-later */
#include "screen.h"
#include "boot_view.h"
#include <ps5platform/videoout.h>
#include <stdint.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

size_t sceKernelGetDirectMemorySize(void);
int sceKernelAllocateDirectMemory(int64_t, int64_t, size_t, size_t, int, int64_t *);
int sceKernelMapDirectMemory(void **, size_t, int, int, int64_t, size_t);
int sceKernelMunmap(void *, size_t);
int sceKernelReleaseDirectMemory(int64_t, size_t);

enum { Stride = Width, SurfaceBytes = 0x1000000, Alignment = 0x200000 };
static int handle = -1, registered, allocated;
static int64_t physical, marker;
static uint32_t *mapping;

int open_screen(void) {
    if (registered) return 0;
    FILE *file = fopen("/app0/setup.bgra", "rb");
    if (!file) return -1;
    size_t pixels = fread(backdrop, sizeof(*backdrop), Width * Height, file);
    fclose(file);
    if (pixels != Width * Height) return -2;
    handle = sceVideoOutOpen(PS5_VIDEO_OUT_USER_SYSTEM, 0, 0, NULL);
    if (handle < 0) return handle;
    int rc = sceKernelAllocateDirectMemory(0, (int64_t)sceKernelGetDirectMemorySize(),
                                           2 * SurfaceBytes, Alignment, 3, &physical);
    if (rc < 0) { close_screen(); return rc; }
    allocated = 1;
    void *address = NULL;
    rc = sceKernelMapDirectMemory(&address, 2 * SurfaceBytes, 0x33, 0, physical, Alignment);
    if (rc < 0) { close_screen(); return rc; }
    mapping = address;
    struct ps5_video_out_buffer surfaces[2] = {{.data = mapping}, {.data = mapping + SurfaceBytes/4}};
    uint64_t attributes[PS5_VIDEO_OUT_ATTRIBUTE_BYTES/8] = {0};
    sceVideoOutSetBufferAttribute2(attributes, PS5_VIDEO_OUT_PIXEL_FORMAT_B8G8R8A8_SDR,
                                   PS5_VIDEO_OUT_TILING_64KB_R_X, Stride, Height, 0, 0, 0);
    rc = sceVideoOutRegisterBuffers2(handle, 0, 0, surfaces, 2, attributes, 0, NULL);
    if (rc >= 0) {
        registered = 1;
        sceVideoOutSetFlipRate(handle, 0);
    } else close_screen();
    return rc;
}

static int present_area(unsigned x0, unsigned y0, unsigned x1, unsigned y1) {
    const int idx = (int)(marker & 1);
    uint32_t *buffer = mapping + idx * SurfaceBytes/4;
    for (unsigned y = y0; y < y1; ++y) {
        unsigned ly = y & 127;
        unsigned row = ((ly << 4) & 0x70) ^ ((ly << 5) & 0xf00) ^
                       ((ly << 9) & 0x1000) ^ ((ly << 8) & 0x4000);
        for (unsigned x = x0; x < x1; ++x) {
            unsigned lx = x & 127;
            unsigned col = ((lx << 2) & 0xc) ^ ((lx << 5) & 0x380) ^ ((lx << 4) & 0x400) ^
                           ((lx << 6) & 0x800) ^ ((lx << 9) & 0xa000);
            buffer[((y/128)*(Stride/128) + x/128)*16384 + ((row^col)/4)] = canvas[y*Width+x];
        }
    }
    __asm__ volatile("sfence" ::: "memory");
    int64_t serial = ++marker;
    int rc = sceVideoOutSubmitFlip(handle, idx, PS5_VIDEO_OUT_FLIP_VSYNC, serial);
    if (rc < 0) return rc;
    for (int tries = 0; tries < 120; ++tries) {
        uint64_t status[PS5_VIDEO_OUT_FLIP_STATUS_WORDS] = {0};
        rc = sceVideoOutGetFlipStatus(handle, status);
        if (rc < 0) return rc;
        if ((int64_t)status[PS5_VIDEO_OUT_FLIP_STATUS_SHOWN_ARGUMENT] == serial) return 0;
        sceVideoOutWaitVblank(handle);
    }
    return -3;
}

static int present_canvas(void) {
    return present_area(0, 0, Width, Height);
}

/* The caller of show_boot owns both buffers until player startup. From
 * then on only the host's wait loop and Vulkan's first mode query meet
 * here. Finish the current flip before releasing buffers to the driver. */
static pthread_mutex_t loading_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned loading_tick;
static int animate;

int player_loading_screen(int release) {
    pthread_mutex_lock(&loading_lock);
    if (release) {
        animate = 0;
        close_screen();
    } else if (registered && mapping && animate) {
        loading_track(++loading_tick);
        /* Initialize the other buffer once, then retile just the moving strip. */
        int rc = loading_tick == 1 ? present_canvas() :
                 present_area(Left, LoadingY, Left+Track+5, LoadingY+LoadingH);
        if (rc < 0) animate = 0;
    }
    int active = animate && registered;
    pthread_mutex_unlock(&loading_lock);
    return active;
}

int show_screen(const char *base, const char *update, const char *program, const char *action) {
    if (!registered || !mapping) return -1;
    paint_result(base, update, program, action);
    return present_canvas();
}

int show_boot(enum boot_stage stage, const char *detail) {
    if (!registered || !mapping) return -1;
    paint_boot(stage, detail);
    int rc = present_canvas();
    loading_tick = 0;
    animate = stage == BOOT_PLAY && rc == 0;
    return rc;
}

int show_services(const char *title, const char **rows, int count, int selected, const char *hint) {
    if (!registered || !mapping) return -1;
    memcpy(canvas, backdrop, sizeof(canvas));
    rectangle(0, 364, Width, Height-364, 0xff070d20);
    rectangle(0, 448, Width, 3, 0xffffb441);
    text_at(136, 384, title, 0xffc557);
    int first = selected >= 6 ? selected - 5 : 0;
    for (int i = first; i < count && i < first + 6; ++i) {
        int y = 478 + 72*(i-first);
        if (i == selected) {
            rectangle(132, y, 1656, 68, 0xff1c3259);
            rectangle(132, y, 8, 68, 0xffffb441);
        }
        text_at(164, y+8, rows[i], 0xeff5fa);
    }
    text_at(136, 954, hint, 0xa2b5c2);
    return present_canvas();
}

void close_screen(void) {
    if (registered) sceVideoOutUnregisterBuffers(handle, 0);
    if (handle >= 0) sceVideoOutClose(handle);
    if (mapping) sceKernelMunmap(mapping, 2 * SurfaceBytes);
    if (allocated) sceKernelReleaseDirectMemory(physical, 2 * SurfaceBytes);
    registered = allocated = 0;
    mapping = NULL;
    physical = marker = 0;
    handle = -1;
}
