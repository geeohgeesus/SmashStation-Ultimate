/* OpenSmash's game DLL interface with BRPS64's PS5 guest library support.
 * Only SSU's verified local links may load. A pinned guest plugin can never
 * supply host functions or choose a file path. */
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdarg.h>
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
size_t rt_registered_count(void) { return 0; } /* BRPS64's optional constructor diagnostics */
void host_log_sync(const char *tag, const char *fmt, ...) {
    char detail[640];
    va_list ap;
    va_start(ap,fmt);
    vsnprintf(detail,sizeof detail,fmt,ap);
    va_end(ap);
    opensmash_log("SSU %s %s",tag,detail);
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
    if (!weak) opensmash_log("Player link requires an unavailable function %.140s",name);
    return NULL;
}

int ssu_plugin_player(void) { return ssu_skyline_active(); }

RtGameEntry *ssu_game_library(const char *path) {
    static int opened;
    static RtGameEntry *entry;
    if (!path || strcmp(path, SSU_PLAYER_DIR "/game.so")) return NULL;
    if (ssu_plugin_player()) path = SSU_PLAYER_DIR "/skyline/dump/modules/game.so";
    if (opened) return entry;
    int fd = open(path, O_RDONLY);
    if (fd < 0) return NULL;
    opened = 1;
    void *base = NULL;
    int rc = blob_elf_map(fd, player_import, NULL, &base);
    close(fd);
    if (rc || !base) return NULL;
    void *frames = blob_symbol(base, "ssu_eh_start");
    RtGameEntry *tables = (RtGameEntry *)blob_symbol(base, RT_GAME_ENTRY);
    if (!frames || !tables) return NULL;
    __unw_add_dynamic_eh_frame_section((uintptr_t)frames);
    entry = tables;
    return entry;
}
