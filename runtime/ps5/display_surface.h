/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include <vulkan/vulkan.h>

/* If the GPU has just one graphics+compute family there is no selection
 * to make. We can check that family's presentation support when we have
 * a game picture. On other devices use the full surface-based selection. */
static inline int ps5_unique_draw_family(const VkQueueFamilyProperties *families, uint32_t count) {
    int family = -1;
    const VkQueueFlags draw = VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT;
    for (uint32_t i = 0; i < count; ++i) {
        if (!families[i].queueCount || (families[i].queueFlags & draw) != draw) continue;
        if (family >= 0) return -1;
        family = (int)i;
    }
    return family;
}

VkResult ps5_display_surface(PFN_vkGetInstanceProcAddr get_proc, VkInstance instance, VkPhysicalDevice gpu,
                             VkExtent2D preferred, uint32_t refresh_mhz, VkSurfaceKHR *surface, VkExtent2D *extent);
