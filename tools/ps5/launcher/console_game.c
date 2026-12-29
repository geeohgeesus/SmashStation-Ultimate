/* OpenSmash's game DLL interface with BRPS64's PS5 guest library support.
 * Only SSU's verified local links may load. A pinned guest plugin can never
 * supply host functions or choose a file path. */
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdarg.h>
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>
#include "game_dll.h"
#include "../../../runtime/ps5/skyline_order.h"

void opensmash_log(const char *, ...);
extern int blob_elf_map(int, void *(*)(const char *,int,void *), void *, void **);
extern void *blob_symbol(void *,const char *);
extern void __unw_add_dynamic_eh_frame_section(uintptr_t);

void (*host_rip_describe)(uint64_t, char *, size_t);
static int loader_denied;
int ssu_player_memory_denied(void) { return loader_denied; }
size_t rt_registered_count(void) { return 0; } /* BRPS64's optional constructor diagnostics */
void host_log_sync(const char *tag, const char *fmt, ...) {
    /* Keep only the first unsigned result from known loader messages.
     * Never expand the supplied format or read its address/path arguments. */
    if (!tag || strcmp(tag, "guest") || !fmt) return;
    static const struct { const char *format, *step; } results[] = {
        {"AllocateDirectMemory rc=0x%08x bytes=%zu", "allocation"},
        {"Mprotect rx rc=0x%08x va=%p len=%llu", "memory protection"},
        {"JitCreateSharedMemory rwx rc=0x%08x", "shared memory 1"},
        {"JitCreateSharedMemory rx rc=0x%08x", "shared memory 2"},
        {"JitCreateAlias rw rc=0x%08x", "shared memory alias"},
        {"JitMapSharedMemory rx rc=0x%08x va=%p", "shared mapping 1"},
        {"JitMapSharedMemory rwx rc=0x%08x va=%p", "shared mapping 2"},
        {"JitMapSharedMemory rw rc=0x%08x va=%p", "shared mapping 3"},
    };
    for (size_t i = 0; i < sizeof results / sizeof *results; ++i) {
        if (strcmp(fmt, results[i].format)) continue;
        va_list ap;
        va_start(ap, fmt);
        unsigned rc = va_arg(ap, unsigned);
        va_end(ap);
        if (rc == 0x8002000dU || rc == 0x80020001U) loader_denied = 1;
        opensmash_log("Player loader %s result 0x%08x", results[i].step, rc);
        return;
    }
}

/* Use addresses only. The translated code calls these with the target ABI. */
#define IMPORT(x) extern unsigned char ssu_ref_##x[] __asm__(#x);
#define ABI_SYMBOLS(X) X(_Unwind_Resume) X(_ZSt9terminatev) X(_ZTVN10__cxxabiv117__class_type_infoE) \
    X(__cxa_begin_catch) X(__cxa_end_catch) X(__cxa_rethrow) X(__gxx_personality_v0) \
    X(__isinff) X(__signbit) X(__signbitf) X(memcpy) X(memmove) X(memset) \
    X(rt_ps5_call_landing) X(rt_ps5_lookup_landing) X(setjmp)
ABI_SYMBOLS(IMPORT)
#undef IMPORT
static void *player_import(const char *name, int weak, void *unused) {
    (void)unused;
#define IMPORT(x) if (!strcmp(name,#x)) return ssu_ref_##x;
    ABI_SYMBOLS(IMPORT)
#undef IMPORT
    if (!weak) opensmash_log("Player link requires an unavailable function");
    return NULL;
}

int ssu_plugin_player(void) { return ssu_skyline_active(); }

RtGameEntry *ssu_game_library(const char *path) {
    static int opened;
    static RtGameEntry *entry;
    if (!path || strcmp(path, SSU_PLAYER_DIR "/game.so")) return NULL;
    if (ssu_plugin_player()) path = SSU_PLAYER_DIR "/skyline/dump/modules/game.so";
    if (opened) return entry;
    loader_denied = 0;
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        opensmash_log("Player loader file open failed, errno %d", errno);
        return NULL;
    }
    void *base = NULL;
    int rc = blob_elf_map(fd, player_import, NULL, &base);
    close(fd);
    /* No mapped image means a later, manual rescan can try again. Never
     * map a second image over a partially initialized one. */
    opened = base != NULL;
    if (rc || !base) {
        opensmash_log("Player loader failed, result %d", rc);
        return NULL;
    }
    loader_denied = 0;
    void *frames = blob_symbol(base, "ssu_eh_start");
    RtGameEntry *tables = (RtGameEntry *)blob_symbol(base, RT_GAME_ENTRY);
    if (!frames || !tables) {
        opensmash_log("Player loader missing tables, frames %d, entry %d", !frames, !tables);
        return NULL;
    }
    __unw_add_dynamic_eh_frame_section((uintptr_t)frames);
    entry = tables;
    opensmash_log("Player loader ready");
    return entry;
}
