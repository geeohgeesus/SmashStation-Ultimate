#include <assert.h>
#include <string.h>
#include "ps5/live_skins.h"
static unsigned invalidated;
static void mark(size_t size) { assert(size == 1024); ++invalidated; }
static void word(uint8_t *f, unsigned i, uint32_t n) { memcpy(f+i, &n, sizeof n); }

int main(void) {
    uint8_t a[1024+0xb0] = {0}, b[sizeof a], image[1024];
    uint8_t *f = a + 1024;
    memcpy(f+0x40," XNT",4);
    memcpy(f+0xa8," XET\1\0\2\0",8);
    word(f,0,1024); word(f,0x84,32); word(f,0x88,32); word(f,0x8c,1);
    word(f,0x98,1); word(f,0xa0,1); word(f,0xa4,1024);
    memcpy(b,a,sizeof b);
    b[3] = 42;
    memcpy(image,a,sizeof image);
    Ps5Skin pack[] = {{a,b,sizeof a},{a,b,sizeof a}};
    assert(!ps5_publish_skins(pack,2));
    assert(ps5_publish_skins(pack,1));
    b[1024+0x84] = 64;
    assert(!ps5_publish_skins(pack,1));
    b[3] = 16;
    assert(!ps5_skin_upload(image,sizeof image,32,32));
    assert(ps5_adopt_skins(mark) && invalidated == 1);
    assert(!ps5_skin_upload(image,sizeof image,32,64));
    image[0] = 5;
    assert(!ps5_skin_upload(image,sizeof image,32,32));
    image[0] = 0;
    assert(ps5_skin_upload(image,sizeof image,32,32) && image[3] == 42);
    assert(!a[3]);
    assert(ps5_publish_skins(NULL,0));
    assert(ps5_adopt_skins(mark) && invalidated == 2);
    assert(!ps5_skin_upload(a,sizeof image,32,32));
    return 0;
}
