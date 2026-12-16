/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include <vulkan/vulkan.h>

VkResult ps5_display_surface(PFN_vkGetInstanceProcAddr get_proc, VkInstance instance, VkPhysicalDevice gpu,
                             VkExtent2D preferred, uint32_t refresh_mhz, VkSurfaceKHR *surface, VkExtent2D *extent);
