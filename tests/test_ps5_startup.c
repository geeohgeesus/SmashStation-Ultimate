/* Host regression for the console startup path. Compile using the build's
 * generated glyphs, platform header and a mock VideoOut backend. */
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "../tools/ps5/launcher/screen.c"
#define VK_NO_PROTOTYPES
#include "../runtime/ps5/display_surface.h"

static int closes, releases, unregs, flips, fail, last_idx;
static int64_t last_shown;
static atomic_int holding, waiting, allow_flip, released, started;
static uint32_t *buffers;
int sceVideoOutUnregisterBuffers(int32_t h, int32_t set) {
    assert(!set && h == 7 && registered && !holding);
    ++unregs;
    return 0;
}
int sceVideoOutClose(int32_t h) {
    assert(h == 7 && unregs == closes+1 && !holding);
    ++closes;
    return 0;
}
int sceKernelMunmap(void *p, size_t size) {
    assert(p == buffers && size == 2 * SurfaceBytes && !holding);
    return 0;
}
int sceKernelReleaseDirectMemory(int64_t p, size_t size) {
    assert(p == 12 && size == 2 * SurfaceBytes && closes == releases+1 && !holding);
    ++releases;
    return 0;
}
int sceVideoOutSubmitFlip(int32_t h, int32_t idx, uint32_t mode, int64_t arg) {
    assert(registered && h == 7 && mode == PS5_VIDEO_OUT_FLIP_VSYNC);
    if (fail) return -1;
    assert(idx == ((arg-1)&1));
    ++flips;
    last_idx = idx;
    last_shown = arg;
    return 0;
}
int sceVideoOutGetFlipStatus(int32_t h, uint64_t *s) {
    assert(h == 7 && registered && mapping);
    if (holding) {
        waiting = 1;
        while (!allow_flip) usleep(100);
        holding = 0;
    }
    s[PS5_VIDEO_OUT_FLIP_STATUS_SHOWN_ARGUMENT] = last_shown;
    return 0;
}
int sceVideoOutWaitVblank(int32_t h) { (void)h; return 0; }

static void setup(void) {
    registered = allocated = 1;
    handle = 7;
    mapping = buffers;
    physical = 12;
    assert(show_boot(BOOT_PLAY, "Starting the game")==0);
}

static void *animate_one(void *data) {
    (void)data;
    assert(player_loading_screen(0));
    return NULL;
}
static void *handoff(void *data) {
    (void)data;
    started = 1;
    assert(!player_loading_screen(1));
    released = 1;
    return NULL;
}

static void check_strip(void) {
    /* Compare the incremental physical frame to a full retile into the
     * other buffer after a whole animation cycle and on both directions. */
    int prev = last_idx;
    assert(present_canvas()==0 && last_idx != prev);
    assert(!memcmp(buffers, buffers + SurfaceBytes/4, SurfaceBytes));
}

static void queues(void) {
    VkQueueFamilyProperties q[3] = {0};
    assert(ps5_unique_draw_family(q,0)==-1);
    q[0].queueFlags = VK_QUEUE_COMPUTE_BIT; q[0].queueCount=2;
    q[1].queueFlags = VK_QUEUE_GRAPHICS_BIT|VK_QUEUE_COMPUTE_BIT;
    q[2].queueFlags = q[1].queueFlags;
    assert(ps5_unique_draw_family(q,3)==-1);
    q[1].queueCount = 2;
    assert(ps5_unique_draw_family(q,3)==1);
    q[2].queueCount = 1;
    assert(ps5_unique_draw_family(q,3)==-1);
    q[1].queueFlags = VK_QUEUE_GRAPHICS_BIT;
    assert(ps5_unique_draw_family(q,3)==2);
    puts("PASS unique draw queue, absent, zero-count and multiple queue fallback");
}

int main(int argc, char **argv) {
    assert(argc == 2);
    FILE *art=fopen(argv[1],"rb");
    assert(art && fread(backdrop,1,sizeof backdrop,art)==sizeof backdrop);
    fclose(art);
    buffers = calloc(2,SurfaceBytes);
    assert(buffers);
    queues();
    setup();
    uint32_t *original=malloc(sizeof canvas);
    assert(original);
    memcpy(original,canvas,sizeof canvas);
    for (int i=1;i<=128;i++) {
        assert(player_loading_screen(0));
        if (i==1 || i==2 || i==31 || i==32 || i==33 || i==63 || i==65 || i==128) {
            check_strip();
            assert(!memcmp(original,canvas,Width*LoadingY*4));
            size_t end = (LoadingY+LoadingH)*Width;
            assert(!memcmp(original+end,canvas+end,sizeof canvas-end*4));
            assert((memcmp(original,canvas,sizeof canvas)==0) == (i%64==0));
        }
    }
    puts("PASS 128 animation updates, both buffers, strip matches full render, artwork unchanged");
    pthread_t tick, close;
    holding = 1;
    assert(!pthread_create(&tick,NULL,animate_one,NULL));
    while (!waiting) usleep(100);
    assert(!pthread_create(&close,NULL,handoff,NULL));
    while (!started) usleep(100);
    usleep(4000);
    assert(!released && !closes);
    allow_flip=1;
    pthread_join(tick,NULL); pthread_join(close,NULL);
    assert(released && !registered && !allocated && !mapping && handle==-1);
    int before=flips;
    assert(!player_loading_screen(0) && !player_loading_screen(1));
    assert(flips==before && closes==1 && unregs==1 && releases==1);
    puts("PASS concurrent display transfer waits for the last flip, single release, no redraw after release");
    setup();
    fail=1;
    assert(!player_loading_screen(0) && registered && mapping);
    fail=0;
    assert(!player_loading_screen(0));
    assert(!show_screen("Base", "Update", "Program", "Startup failed"));
    assert(!player_loading_screen(1) && closes==2 && unregs==2 && releases==2);
    puts("PASS failed animation stops cleanly, early player return can still show a startup error");
    free(buffers);
    free(original);
    return 0;
}
