/* Read one game-card member without allocating or writing an entire 7z block. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "7z.h"
#include "7zCrc.h"
#include "Lzma2Dec.h"

enum { CHUNK = 256 * 1024, COPY = 0, LZMA = 0x030101, LZMA2 = 0x21 };
#ifndef OPENSMASH_CARD_MIN_SEEK
#define OPENSMASH_CARD_MIN_SEEK (256u << 20)
#endif
static const char capsule_name[] = "opensmash.game_card";
#if defined(OPENSMASH_PRIVATE_STARTUP_CHECK) || defined(OPENSMASH_GAME_PLAYER)
void opensmash_log(const char *format, ...);
#endif
typedef struct { ISzAlloc api; size_t available; } Budget;
typedef struct { _Alignas(16) size_t size; } Allocation;

static void *budget_alloc(ISzAllocPtr api, size_t size) {
    Budget *budget = (Budget *)api;
    if (!size || size > budget->available) return NULL;
    Allocation *block = malloc(sizeof(*block) + size);
    if (!block) return NULL;
    block->size = size;
    budget->available -= size;
    return block + 1;
}

static void budget_free(ISzAllocPtr api, void *ptr) {
    if (!ptr) return;
    Allocation *block = (Allocation *)ptr - 1;
    ((Budget *)api)->available += block->size;
    free(block);
}

/* long is 64-bit in both the PS5 ABI and the Linux test build. */
_Static_assert(sizeof(long) >= 8, "Game cards require 64-bit file offsets");
typedef struct { ISeekInStream api; FILE *fp; } ArchiveFile;

static SRes file_read(ISeekInStreamPtr api, void *dst, size_t *size) {
    FILE *fp = ((const ArchiveFile *)api)->fp;
    *size = fread(dst, 1, *size, fp);
    return ferror(fp) ? SZ_ERROR_READ : SZ_OK;
}

static SRes file_seek(ISeekInStreamPtr api, Int64 *at, ESzSeek origin) {
    FILE *fp = ((const ArchiveFile *)api)->fp;
    int whence = origin == SZ_SEEK_SET ? SEEK_SET : origin == SZ_SEEK_CUR ? SEEK_CUR : SEEK_END;
    if (fseek(fp, *at, whence) || (*at = ftell(fp)) < 0) return SZ_ERROR_READ;
    return SZ_OK;
}

typedef struct {
    CLzma2Dec state;
    UInt64 next_packed;
    Byte *history;
} DecoderPoint;

typedef struct {
    ArchiveFile file;
    Budget budget;
    CLzma2Dec decoder; /* LZMA1 uses the same decoder's inner state. */
    unsigned method;
    UInt64 pack_at, pack_size, packed_left, folder_size, member_at, member_size, decoded;
    size_t input_at, input_size, window_size;
    Byte input[CHUNK], window[CHUNK];
    UInt64 point_stride;
    size_t point_size;
    unsigned point_count;
    DecoderPoint points[8];
} GameCard;

static void close_card(GameCard *card) {
    for (unsigned i = 0; i < card->point_count; ++i)
        budget_free(&card->budget.api, card->points[i].history);
    Lzma2Dec_Free(&card->decoder, &card->budget.api);
    if (card->file.fp) fclose(card->file.fp);
    free(card);
}

static void drop_capsule(PyObject *obj) {
    GameCard *card = PyCapsule_GetPointer(obj, capsule_name);
    if (card) close_card(card);
}

typedef struct {
    ArchiveFile file;
    Budget budget;
    CLookToRead2 input;
    CSzArEx archive;
    UInt32 cached;
    Byte *block;
    size_t block_size;
    Byte read_buffer[CHUNK];
} ModArchive;

static void close_mod(ModArchive *mod) {
    SzArEx_Free(&mod->archive, &mod->budget.api);
    budget_free(&mod->budget.api, mod->block);
    if (mod->file.fp) fclose(mod->file.fp);
    free(mod);
}
static const char mod_capsule[] = "opensmash.mod_archive";
static void drop_mod(PyObject *obj) { close_mod(PyCapsule_GetPointer(obj, mod_capsule)); }

PyObject *smash_mod_7z(PyObject *self, PyObject *args) {
    PyObject *path;
    if (!PyArg_ParseTuple(args, "O&", PyUnicode_FSConverter, &path)) return NULL;
    ModArchive *m = calloc(1, sizeof(*m));
    if (!m) { Py_DECREF(path); return PyErr_NoMemory(); }
    m->budget = (Budget){{budget_alloc, budget_free}, 512u << 20};
    m->file.api.Read = file_read;
    m->file.api.Seek = file_seek;
    m->file.fp = fopen(PyBytes_AS_STRING(path), "rb");
    int open_error = errno;
    Py_DECREF(path);
    if (!m->file.fp) { free(m); errno = open_error; return PyErr_SetFromErrno(PyExc_OSError); }
    m->cached = UINT32_MAX;
    LookToRead2_CreateVTable(&m->input, False);
    m->input.realStream = &m->file.api;
    m->input.buf = m->read_buffer;
    m->input.bufSize = sizeof(m->read_buffer);
    LookToRead2_INIT(&m->input);
    CrcGenerateTable();
    SzArEx_Init(&m->archive);
    SRes rc = SzArEx_Open(&m->archive, &m->input.vt, &m->budget.api, &m->budget.api);
    if (rc != SZ_OK || m->archive.NumFiles > 16000) {
        close_mod(m); return PyErr_Format(PyExc_ValueError, "Unsupported 7z archive");
    }
    PyObject *capsule = PyCapsule_New(m, mod_capsule, drop_mod);
    if (!capsule) close_mod(m);
    return capsule;
}

PyObject *smash_mod_members(PyObject *self, PyObject *obj) {
    ModArchive *m = PyCapsule_GetPointer(obj, mod_capsule);
    if (!m) return NULL;
    PyObject *entries = PyList_New(0);
    if (!entries) return NULL;
    for (UInt32 i = 0; i < m->archive.NumFiles; ++i) {
        if (SzArEx_IsDir(&m->archive, i)) continue;
        size_t length = SzArEx_GetFileNameUtf16(&m->archive, i, NULL);
        if (!length || length > 1024) { Py_DECREF(entries); return PyErr_Format(PyExc_ValueError, "Invalid 7z member name"); }
        UInt16 name[1024];
        SzArEx_GetFileNameUtf16(&m->archive, i, name);
        int order = -1;
        PyObject *path = PyUnicode_DecodeUTF16((char *)name, 2*(length-1), "strict", &order);
        PyObject *item = path ? Py_BuildValue("(INK)", i, path, (unsigned long long)SzArEx_GetFileSize(&m->archive,i)) : NULL;
        if (!item || PyList_Append(entries,item) < 0) { Py_XDECREF(item); Py_DECREF(entries); return NULL; }
        Py_DECREF(item);
    }
    return entries;
}

PyObject *smash_unpack_member(PyObject *self, PyObject *args) {
    PyObject *obj; unsigned index; const char *dest = NULL;
    if (!PyArg_ParseTuple(args, "OI|s", &obj, &index, &dest)) return NULL;
    ModArchive *m = PyCapsule_GetPointer(obj, mod_capsule);
    if (!m) return NULL;
    if (index >= m->archive.NumFiles || SzArEx_IsDir(&m->archive,index) || SzArEx_GetFileSize(&m->archive,index) > (384u << 20))
        return PyErr_Format(PyExc_ValueError, "Invalid 7z member size");
    size_t offset = 0, size = 0;
    SRes rc = SzArEx_Extract(&m->archive, &m->input.vt, index, &m->cached, &m->block, &m->block_size,
                              &offset, &size, &m->budget.api, &m->budget.api);
    if (rc != SZ_OK) return PyErr_Format(PyExc_ValueError, "7z extraction failed (%d)", (int)rc);
    /* DLC inspection only needs this entry until the next one is read.
     * Copy out of the shared solid block without writing an archive path. */
    if (!dest)
        return PyBytes_FromStringAndSize(size ? (const char *)m->block + offset : "", (Py_ssize_t)size);
    FILE *out = fopen(dest, "wb");
    if (!out) return PyErr_SetFromErrno(PyExc_OSError);
    int ok = !size || fwrite(m->block + offset, 1, size, out) == size;
    if (fclose(out) || !ok) return PyErr_SetFromErrno(PyExc_OSError);
    Py_RETURN_NONE;
}

static int is_xci(const CSzArEx *db, UInt32 i) {
    if (!db->FileNames || SzArEx_IsDir(db, i)) return 0;
    size_t end = db->FileNameOffsets[i + 1];
    if (end - db->FileNameOffsets[i] < 5) return 0;
    const Byte *name = db->FileNames + (end - 5) * 2;
    for (unsigned k = 0; k < 4; ++k) {
        unsigned c = name[k * 2];
        if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
        if (name[k * 2 + 1] || c != (unsigned)".xci"[k]) return 0;
    }
    return 1;
}

static int archive_error(const char *stage, SRes rc) {
    PyErr_Format(PyExc_ValueError, "%s (7z error %d)", stage, rc);
    return -1;
}

static int select_member(GameCard *card, const CSzArEx *db, UInt64 file_size) {
    UInt32 member = UINT32_MAX;
    for (UInt32 i = 0; i < db->NumFiles; ++i) {
        if (!is_xci(db, i)) continue;
        if (member != UINT32_MAX) {
            PyErr_SetString(PyExc_ValueError, "Select a backup containing a single XCI");
            return -1;
        }
        member = i;
    }
    if (member == UINT32_MAX) {
        PyErr_SetString(PyExc_LookupError, "No XCI in this archive");
        return -1;
    }
    UInt32 index = db->FileToFolder[member];
    if (index >= db->db.NumFolders) return archive_error("Empty game-card member", SZ_ERROR_ARCHIVE);
    const CSzAr *ar = &db->db;
    const Byte *data = ar->CodersData + ar->FoCodersOffsets[index];
    CSzData spec = {data, ar->FoCodersOffsets[index + 1] - ar->FoCodersOffsets[index]};
    CSzFolder folder;
    SRes rc = SzGetNextFolderItem(&folder, &spec);
    if (rc != SZ_OK) return archive_error("Invalid 7z coder", rc);
    if (folder.NumCoders != 1 || folder.NumPackStreams != 1 || folder.NumBonds) {
        PyErr_SetString(PyExc_ValueError, "The game-card reader supports Copy, LZMA and LZMA2 without filters");
        return -1;
    }
    UInt32 pack = ar->FoStartPackStreamIndex[index];
    if (pack >= ar->NumPackStreams || db->dataPos > file_size ||
        ar->PackPositions[pack + 1] > file_size - db->dataPos ||
        ar->PackPositions[pack] > ar->PackPositions[pack + 1]) {
        return archive_error("Incomplete game-card archive", SZ_ERROR_INPUT_EOF);
    }
    card->pack_at = db->dataPos + ar->PackPositions[pack];
    card->pack_size = ar->PackPositions[pack + 1] - ar->PackPositions[pack];
    card->folder_size = SzAr_GetFolderUnpackSize(ar, index);
    card->member_at = db->UnpackPositions[member] - db->UnpackPositions[db->FolderToFile[index]];
    card->member_size = SzArEx_GetFileSize(db, member);
    if (card->member_at > card->folder_size || card->member_size > card->folder_size - card->member_at)
        return archive_error("Invalid game-card range", SZ_ERROR_ARCHIVE);
    const CSzCoderInfo *coder = &folder.Coders[0];
    const Byte *props = data + coder->PropsOffset;
    card->method = coder->MethodID;
    switch (card->method) {
    case COPY:
        if (card->pack_size != card->folder_size) return archive_error("Invalid stored game card", SZ_ERROR_DATA);
        break;
    case LZMA:
        rc = LzmaDec_Allocate(&card->decoder.decoder, props, coder->PropsSize, &card->budget.api);
        break;
    case LZMA2:
        rc = coder->PropsSize == 1 ? Lzma2Dec_Allocate(&card->decoder, props[0], &card->budget.api) : SZ_ERROR_DATA;
        break;
    default:
        PyErr_SetString(PyExc_ValueError, "The game-card member uses an unsupported 7z compression method");
        return -1;
    }
    return rc == SZ_OK ? 0 : archive_error("Could not open the game-card decoder", rc);
}

static int rewind_decoder(GameCard *card) {
    if (fseek(card->file.fp, (long)card->pack_at, SEEK_SET)) return archive_error("Cannot seek game card", SZ_ERROR_READ);
    card->packed_left = card->pack_size;
    card->decoded = card->window_size = card->input_at = card->input_size = 0;
    if (card->method == LZMA) LzmaDec_Init(&card->decoder.decoder);
    if (card->method == LZMA2) Lzma2Dec_Init(&card->decoder);
    return 0;
}

/* Save a few decoder states inside the existing memory budget. The dictionary and
 * probability arrays stay in this reader's process for the lifetime of the card. */
static void plan_seek_points(GameCard *card) {
    if (card->method == COPY) return;
    CLzmaDec *d = &card->decoder.decoder;
    card->point_size = d->dicBufSize + (size_t)d->numProbs * sizeof(*d->probs);
    size_t limit = 128u << 20;
    if (limit > card->budget.available) limit = card->budget.available;
    if (!card->point_size) return;
    size_t count = limit / card->point_size;
    if (count > 8) count = 8;
    if (!count) return;
    UInt64 stride = card->folder_size / (count + 2);
    if (stride < OPENSMASH_CARD_MIN_SEEK) stride = OPENSMASH_CARD_MIN_SEEK;
    card->point_stride = ((stride + CHUNK - 1) / CHUNK) * CHUNK;
    card->point_count = (unsigned)count;
}

static void save_seek_point(GameCard *card) {
    if (!card->point_count || card->decoded % card->point_stride) return;
    UInt64 number = card->decoded / card->point_stride;
    if (!number || number > card->point_count) return;
    DecoderPoint *point = &card->points[number - 1];
    if (point->history) return;
    point->history = budget_alloc(&card->budget.api, card->point_size);
    if (!point->history) return;
    CLzmaDec *d = &card->decoder.decoder;
    memcpy(point->history, d->dic, d->dicBufSize);
    memcpy(point->history + d->dicBufSize, d->probs, card->point_size - d->dicBufSize);
    point->state = card->decoder;
    point->state.decoder.buf = NULL;
    point->next_packed = card->pack_size - card->packed_left - (card->input_size - card->input_at);
}

static int position_decoder(GameCard *card, UInt64 at) {
    if (at >= card->decoded - card->window_size && at < card->decoded) return 0;
    UInt64 number = card->point_count ? at / card->point_stride : 0;
    if (number > card->point_count) number = card->point_count;
    while (number && !card->points[number - 1].history) --number;
    UInt64 decoded = number * card->point_stride;
    if (at >= card->decoded && decoded <= card->decoded) return 0;
    if (!number) return rewind_decoder(card);
    DecoderPoint *point = &card->points[number - 1];
    if (fseek(card->file.fp, (long)(card->pack_at + point->next_packed), SEEK_SET))
        return archive_error("Cannot resume game-card decoding", SZ_ERROR_READ);
    card->decoder = point->state;
    CLzmaDec *d = &card->decoder.decoder;
    memcpy(d->dic, point->history, d->dicBufSize);
    memcpy(d->probs, point->history + d->dicBufSize, card->point_size - d->dicBufSize);
    card->packed_left = card->pack_size - point->next_packed;
    card->decoded = decoded;
    card->window_size = card->input_size = card->input_at = 0;
#if defined(OPENSMASH_PRIVATE_STARTUP_CHECK) || defined(OPENSMASH_GAME_PLAYER)
    opensmash_log("Game card decoder resumed at %llu MiB", (unsigned long long)(decoded >> 20));
#endif
    return 0;
}

PyObject *opensmash_open_card(PyObject *self, PyObject *args) {
    const char *path;
    if (!PyArg_ParseTuple(args, "s", &path)) return NULL;
    GameCard *card = calloc(1, sizeof(*card));
    if (!card) return PyErr_NoMemory();
    card->budget = (Budget){{budget_alloc, budget_free}, 256u << 20};
    card->file = (ArchiveFile){{file_read, file_seek}, fopen(path, "rb")};
    if (!card->file.fp || fseek(card->file.fp, 0, SEEK_END)) {
        PyErr_SetFromErrnoWithFilename(PyExc_OSError, path);
        close_card(card);
        return NULL;
    }
    long length = ftell(card->file.fp);
    if (length < 0 || fseek(card->file.fp, 0, SEEK_SET)) {
        PyErr_SetFromErrnoWithFilename(PyExc_OSError, path);
        close_card(card);
        return NULL;
    }
    CLookToRead2 input = {0};
    LookToRead2_CreateVTable(&input, False);
    input.realStream = &card->file.api;
    input.buf = card->input;
    input.bufSize = sizeof(card->input);
    CrcGenerateTable();
    CSzArEx archive;
    SzArEx_Init(&archive);
    SRes rc = SzArEx_Open(&archive, &input.vt, &card->budget.api, &card->budget.api);
    int failed = rc == SZ_OK ? select_member(card, &archive, (UInt64)length) : archive_error("Cannot read 7z directory", rc);
    SzArEx_Free(&archive, &card->budget.api);
    if (failed || rewind_decoder(card)) { close_card(card); return NULL; }
    plan_seek_points(card);
#if defined(OPENSMASH_PRIVATE_STARTUP_CHECK) || defined(OPENSMASH_GAME_PLAYER)
    opensmash_log("Game card archive method %s", card->method == COPY ? "Copy" : card->method == LZMA ? "LZMA" : "LZMA2");
    if (card->point_count)
        opensmash_log("Game card decoder can retain %u seek points spaced %llu MiB apart",
                      card->point_count, (unsigned long long)(card->point_stride >> 20));
#endif
    PyObject *capsule = PyCapsule_New(card, capsule_name, drop_capsule);
    if (!capsule) { close_card(card); return NULL; }
    return Py_BuildValue("NK", capsule, (unsigned long long)card->member_size);
}

/* Keep the last decoded block so rereading a short header does not restart the stream. */
static int next_window(GameCard *card) {
    UInt64 left = card->folder_size - card->decoded;
    size_t wanted = left < CHUNK ? (size_t)left : CHUNK, done = 0;
    while (done < wanted) {
        if (card->input_at == card->input_size && card->packed_left) {
            size_t n = card->packed_left < CHUNK ? (size_t)card->packed_left : CHUNK;
            if (fread(card->input, 1, n, card->file.fp) != n)
                return archive_error("Truncated compressed game card", SZ_ERROR_INPUT_EOF);
            card->input_at = 0;
            card->input_size = n;
            card->packed_left -= n;
        }
        size_t taken = card->input_size - card->input_at, made = wanted - done;
        const Byte *src = card->input + card->input_at;
        Byte *dst = card->window + done;
        ELzmaStatus status;
        SRes rc = card->method == LZMA
            ? LzmaDec_DecodeToBuf(&card->decoder.decoder, dst, &made, src, &taken, LZMA_FINISH_ANY, &status)
            : Lzma2Dec_DecodeToBuf(&card->decoder, dst, &made, src, &taken, LZMA_FINISH_ANY, &status);
        if (rc != SZ_OK || (!made && !taken))
            return archive_error("Incomplete or corrupt game-card stream", rc == SZ_OK ? SZ_ERROR_DATA : rc);
        card->input_at += taken;
        done += made;
    }
    card->window_size = done;
    card->decoded += done;
    save_seek_point(card);
    return 0;
}

PyObject *opensmash_read_card(PyObject *self, PyObject *args) {
    PyObject *capsule;
    long long offset;
    Py_ssize_t size;
    if (!PyArg_ParseTuple(args, "OLn", &capsule, &offset, &size)) return NULL;
    GameCard *card = PyCapsule_GetPointer(capsule, capsule_name);
    if (!card) return NULL;
    if (offset < 0 || size < 0 || size > (64 << 20) || (UInt64)offset > card->member_size ||
        (UInt64)size > card->member_size - (UInt64)offset) {
        PyErr_SetString(PyExc_ValueError, "Invalid game-card read range");
        return NULL;
    }
    PyObject *result = PyBytes_FromStringAndSize(NULL, size);
    if (!result || !size) return result;
    UInt64 at = card->member_at + (UInt64)offset;
    char *dst = PyBytes_AS_STRING(result);
    if (card->method == COPY) {
        if (fseek(card->file.fp, (long)(card->pack_at + at), SEEK_SET) || fread(dst, 1, size, card->file.fp) != (size_t)size) {
            archive_error("Incomplete stored game card", SZ_ERROR_INPUT_EOF);
            goto fail;
        }
        return result;
    }
    if (position_decoder(card, at)) goto fail;
#if defined(OPENSMASH_PRIVATE_STARTUP_CHECK) || defined(OPENSMASH_GAME_PLAYER)
    const int long_seek = at > card->decoded && at - card->decoded >= ((UInt64)1 << 30);
    if (long_seek)
        opensmash_log("Game card decoder advancing from %llu MiB to %llu MiB", (unsigned long long)(card->decoded >> 20), (unsigned long long)(at >> 20));
#endif
    while (size) {
        while (at >= card->decoded) {
#if defined(OPENSMASH_PRIVATE_STARTUP_CHECK) || defined(OPENSMASH_GAME_PLAYER)
            UInt64 previous = card->decoded;
#endif
            if (next_window(card)) goto fail;
#if defined(OPENSMASH_PRIVATE_STARTUP_CHECK) || defined(OPENSMASH_GAME_PLAYER)
            if (long_seek && (previous >> 30) != (card->decoded >> 30))
                opensmash_log("Game card decoder reached %llu MiB", (unsigned long long)(card->decoded >> 20));
#endif
        }
        size_t index = (size_t)(at - (card->decoded - card->window_size));
        size_t count = card->window_size - index;
        if (count > (size_t)size) count = (size_t)size;
        memcpy(dst, card->window + index, count);
        dst += count;
        at += count;
        size -= count;
    }
    return result;
fail:
    Py_DECREF(result);
    return NULL;
}
