/* Presentation: the display's buffer queue hands over the buffer to show; the back end
 * draws the render target that lives at that buffer's memory.
 *
 * The buffer arrives as the driver flattened it: a parcel header (3 words), the Android
 * GraphicBuffer ("RFBG", width, height, stride, format, usage, ...) and then the native
 * handle the NVIDIA driver attaches - whose words include the nvmap handle of the memory
 * (word 32) and the buffer's byte offset in it (word 33), its width and height (26, 27). */
#define _CRT_SECURE_NO_WARNINGS
#include <stdio.h>

#include "gpu_backend.h"
#include "present.h"
#ifdef __PROSPERO__
#include <windows.h>
#include "ps5/services.h"
#include "ps5/romfs.h"
void watchdog_pause(int);
int gfx_present_again(void);
int net_room_members(u32 *, int);
#endif

void present_frame(const u8 *graphic_buffer, u32 size) {
    const u32 *w = (const u32 *)graphic_buffer;
    if (size < 34 * 4 || w[3] != 0x47424652) {
        static int warned;
        if (!warned++) fprintf(stderr, "[present] unexpected graphic buffer layout (%u bytes)\n", size);
        return;
    }
    u32 handle = w[32], offset = w[33];
    if (!handle || handle >= NVMAP_MAX || !gpu_maps[handle].addr) {
#ifdef __PROSPERO__
        static int reported;
        if (!reported) {
            reported = 1;
            fprintf(stderr, "[present] game queued a %ux%u display buffer with unmapped handle %u\n", w[26], w[27], handle);
        }
#endif
        return;
    }
#ifdef __PROSPERO__
    static int first_mapped = 1;
    if (first_mapped) {
        first_mapped = 0;
        fprintf(stderr, "[present] sending first mapped game buffer (%ux%u) to the renderer\n", w[26], w[27]);
        ps5_note("First game display buffer submitted to renderer");
    }
#endif
    gfx_present(gpu_maps[handle].addr + offset, w[26], w[27]);
#ifdef __PROSPERO__
    /* Settings runs on the presenter. Keep the current buffer until the local
     * dialog closes. The game cannot start an attract fight while browsing.
     * gfx_present_again draws the overlay directly, outside this queue. The
     * shop applet owns its separate guest-side pump. Never hold a net match. */
    if (ps5_settings_mod()) {
        u32 peer;
        if (!net_room_members(&peer, 1)) {
            watchdog_pause(1);
            unsigned repeats = 0;
            while (ps5_settings_mod() && gfx_present_again()) {
                ++repeats;
                Sleep(16);
            }
            watchdog_pause(0);
            fprintf(stderr, "[mods] Settings dialog drew %u frames\n", repeats);
        }
    }
#endif
}
