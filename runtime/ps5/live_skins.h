#pragma once
#include <stddef.h>
#include <stdint.h>

/* One local selection at a time. Prepare outside the graphics lock, adopt on present.
 * Textures are compared against a private upload snapshot. Guest memory stays intact. */
#define SSU_MAX_SKINS 96
#define SSU_MAX_SKIN_BYTES (32u << 20)
typedef struct {
    const uint8_t *before, *after;
    size_t size;
} Ps5Skin;
int ps5_publish_skins(const Ps5Skin *pairs, size_t count);
int ps5_adopt_skins(void (*invalidate)(size_t));
int ps5_skin_upload(uint8_t *snapshot, size_t size, unsigned width, unsigned height);
