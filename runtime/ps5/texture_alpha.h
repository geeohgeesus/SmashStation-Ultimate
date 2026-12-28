#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

int tex_decode_block_rgba8(int nf, const uint8_t *blk, uint8_t *out, int pitch);

/* Large sRGB textures already stay compressed unless the decoder finds a
 * near-black texel with alpha exactly 1. Test the possible blocks without
 * building all the RGBA mip levels just to throw them away. The tiled and
 * pitch layouts both keep each 16-byte block intact. Padding may cause an
 * extra decode but cannot hide a needed correction. */
static inline int ps5_bc7_candidate(const uint8_t *block) {
    unsigned mode = block[0];
    if (!mode || (mode & 15)) return 0; /* reserved or opaque modes 0..3 */
    if (!(mode & 0x70)) return 1;       /* mode 7 has two subsets */
    /* Modes 4/5/6 have one endpoint pair. Both nonzero raw endpoints
     * mean that channel is >= 2 after expansion, even after rotation. */
    unsigned bits = mode & 16 ? 5 : 7;
    unsigned mask = (1u << bits) - 1;
    uint64_t rgb;
    memcpy(&rgb, block, sizeof rgb);
    rgb >>= (mode & 0x30) ? 8 : 7;
    for (int c = 0; c < 3; ++c, rgb >>= 2 * bits)
        if ((rgb & mask) && ((rgb >> bits) & mask)) return 0;
    return 1;
}
static inline int ps5_bc_needs_rgba(int nf, const uint8_t *data, size_t size) {
    if (nf == 0x46 || nf == 0x47) return 0; /* BC1/2 cannot encode alpha 1 */
    if ((nf != 0x48 && nf != 0x4e) || !data || !size || (size & 15)) return 1;
    for (size_t offset = 0; offset < size; offset += 16) {
        const uint8_t *b = data + offset;
        if (nf == 0x4e) {
            if (!ps5_bc7_candidate(b)) continue;
        } else if ((b[0] > 1 && b[1] > 1) || !(b[0] | b[1])) continue;
        uint8_t pixels[64];
        if (tex_decode_block_rgba8(nf, b, pixels, 16)) return 1;
        for (unsigned i = 0; i < sizeof pixels; i += 4)
            if (pixels[i+3] == 1 && (pixels[i] | pixels[i+1] | pixels[i+2]) <= 1)
                return 1;
    }
    return 0;
}
