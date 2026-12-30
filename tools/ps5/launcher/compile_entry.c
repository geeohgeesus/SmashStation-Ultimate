/* The in-process cc1 interface is provided by Adrià's Pit Stop compiler bridge (MIT). */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct SourceFile { const char *path, *data; size_t size; };
extern const struct SourceFile opensmash_headers[];
extern const int opensmash_header_count;
void *cc1_compile_with(const char *const *, int, const char *, const char *, size_t,
                       const struct SourceFile *, int, size_t *, char **);
void opensmash_log(const char *, ...);

void *opensmash_compile_unit(const char *source, size_t length, size_t *out_size, int cpp, int compact) {
    const char *path = cpp ? "/br/entry.cpp" : "/br/entry.c";
    /* full_program tags only bounded battle units. The marker is also part
     * of the unit cache digest. Keep the same FP semantics in every mode. */
    static const char prefix[] = "#define SSU_BATTLE_MATH 1\n";
    int battle = compact && length >= sizeof(prefix) - 1 &&
                 !memcmp(source, prefix, sizeof(prefix) - 1);
    const char *args[50] = {
        "-triple", "x86_64-sie-ps5", "-emit-obj", "-mrelocation-model", "pic", "-pic-level", "2",
        "-target-cpu", "znver2", "-ffp-contract=off", "-femulated-tls", battle ? "-O2" : "-O1",
        "-I/br/game", "-isystem", "/br/cxx", "-isystem", "/br/include",
        "-isystem", "/br/builtin", "-Wno-unreachable-code-generic-assoc", "-fgnuc-version=4.2.1",
        "-o", "/br/entry.o"
    };
    int nargs = 0;
    while (args[nargs]) ++nargs;
    if (battle) {
        args[nargs++] = "-relaxed-aliasing";
        args[nargs++] = "-vectorize-slp";
        args[nargs++] = "-vectorize-loops";
    }
    args[nargs++] = cpp ? "-std=gnu++20" : "-std=gnu11";
    if (cpp)
        args[nargs++] = "-fcxx-exceptions";
    if (cpp || compact) {
        args[nargs++] = "-fexceptions";
        args[nargs++] = "-funwind-tables=2";
    }
#ifdef SSU_CONSOLE_BUILD
    /* -mllvm parses process-global switches. Only feed per-invocation options
     * to independent compiler instances. Keep errors, skip repeated warnings. */
    args[nargs++] = "-w";
#else
    if (compact) {
        args[nargs++] = "-mllvm";
        args[nargs++] = "-enable-machine-outliner=always";
    }
#endif
    args[nargs++] = "-x";
    args[nargs++] = cpp ? "c++" : "c";
    args[nargs++] = path;
    char *diagnostics = NULL;
    size_t size = 0;
    unsigned char *obj = cc1_compile_with(args, nargs, path, source, length,
                                          opensmash_headers, opensmash_header_count, &size, &diagnostics);
    if (diagnostics && *diagnostics) opensmash_log("Compiler emitted a diagnostic");
    free(diagnostics);
    if (!obj) return NULL;
    if (size < 64 || memcmp(obj, "\x7f" "ELF", 4) || obj[4] != 2 || obj[5] != 1 ||
        obj[16] != 1 || obj[17] || obj[18] != 62 || obj[19]) { free(obj); return NULL; }
    *out_size = size;
    return obj;
}

int opensmash_compile_entry(const char *source, size_t length) {
    size_t size = 0;
    void *obj = opensmash_compile_unit(source, length, &size, 0, 0);
    if (!obj) return -1;
    const char *partial = "/data/opensmash/boot-entry.o.partial";
    FILE *file = fopen(partial,"wb");
    if (!file) { free(obj); return -3; }
    int written = fwrite(obj, 1, size, file) == size;
    int closed = fclose(file) == 0;
    free(obj);
    if (!written || !closed || rename(partial, "/data/opensmash/boot-entry.o") != 0) return -4;
    opensmash_log("On-console Clang wrote a verified x86-64 ELF object (%zu bytes)", size);
    return 0;
}
