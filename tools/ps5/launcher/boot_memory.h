/* The private startup check keeps the SDK and thread-local data at host
 * allocations and translates their addresses before calling native code. */
#pragma once
#include <stdint.h>
#include <stddef.h>
typedef struct BootSegment {
    uint64_t base;
    size_t size, ro, data, offset;
} BootSegment;
extern const BootSegment boot_segments[];
extern const size_t boot_segment_count, boot_image_size;
void *boot_address(uint64_t address);
int boot_guest_buffer_mapped(uint64_t address, uint64_t size, int output);
uint64_t boot_guest_address(const void *ptr);
#define RT_HOST(address) boot_address(address)
#define RT_MEMBASE 0ull
#define H2G(ptr) boot_guest_address(ptr)
