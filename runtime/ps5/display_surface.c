/* SPDX-License-Identifier: GPL-3.0-or-later
 * PS5 display-plane selection adapted from BarrelRollPS64, runtime/src/display_surface.c. */
#define VK_NO_PROTOTYPES
#include "display_surface.h"
#include <stdlib.h>

static int listed(VkResult r) {
    return r == VK_SUCCESS || r == VK_INCOMPLETE;
}

/* Use a plane already on this display first, then the first free plane that supports it. */
static VkResult display_plane(PFN_vkGetInstanceProcAddr get_proc, VkInstance instance, VkPhysicalDevice gpu,
                              VkDisplayKHR display, uint32_t *plane, uint32_t *stack) {
    PFN_vkGetPhysicalDeviceDisplayPlanePropertiesKHR properties =
        (PFN_vkGetPhysicalDeviceDisplayPlanePropertiesKHR)get_proc(instance, "vkGetPhysicalDeviceDisplayPlanePropertiesKHR");
    PFN_vkGetDisplayPlaneSupportedDisplaysKHR supported =
        (PFN_vkGetDisplayPlaneSupportedDisplaysKHR)get_proc(instance, "vkGetDisplayPlaneSupportedDisplaysKHR");
    if (!properties || !supported) return VK_ERROR_EXTENSION_NOT_PRESENT;
    uint32_t count = 0;
    VkResult r = properties(gpu, &count, NULL);
    if (r != VK_SUCCESS || !count) return r != VK_SUCCESS ? r : VK_ERROR_INCOMPATIBLE_DISPLAY_KHR;
    VkDisplayPlanePropertiesKHR *planes = calloc(count, sizeof(*planes));
    if (!planes) return VK_ERROR_OUT_OF_HOST_MEMORY;
    r = properties(gpu, &count, planes);
    if (listed(r)) {
        r = VK_ERROR_INCOMPATIBLE_DISPLAY_KHR;
        for (uint32_t i = 0; i < count; ++i) {
            if (planes[i].currentDisplay == display) {
                *plane = i;
                *stack = planes[i].currentStackIndex;
                r = VK_SUCCESS;
                break;
            }
            if (r == VK_SUCCESS || planes[i].currentDisplay) continue;
            uint32_t n = 0;
            if (supported(gpu, i, &n, NULL) != VK_SUCCESS || !n) continue;
            VkDisplayKHR *displays = calloc(n, sizeof(*displays));
            if (!displays) {
                r = VK_ERROR_OUT_OF_HOST_MEMORY;
                break;
            }
            if (listed(supported(gpu, i, &n, displays))) {
                for (uint32_t j = 0; j < n; ++j) {
                    if (displays[j] == display) {
                        *plane = i;
                        *stack = planes[i].currentStackIndex;
                        r = VK_SUCCESS;
                        break;
                    }
                }
            }
            free(displays);
        }
    }
    free(planes);
    return r;
}

VkResult ps5_display_surface(PFN_vkGetInstanceProcAddr get_proc, VkInstance instance, VkPhysicalDevice gpu,
                             VkExtent2D preferred, uint32_t refresh_mhz, VkSurfaceKHR *surface, VkExtent2D *extent) {
    if (!get_proc || !instance || !gpu || !surface || !extent) return VK_ERROR_INITIALIZATION_FAILED;
    *surface = VK_NULL_HANDLE;
    *extent = (VkExtent2D){0, 0};
    PFN_vkGetPhysicalDeviceDisplayPropertiesKHR properties =
        (PFN_vkGetPhysicalDeviceDisplayPropertiesKHR)get_proc(instance, "vkGetPhysicalDeviceDisplayPropertiesKHR");
    PFN_vkGetDisplayModePropertiesKHR modes =
        (PFN_vkGetDisplayModePropertiesKHR)get_proc(instance, "vkGetDisplayModePropertiesKHR");
    PFN_vkCreateDisplayPlaneSurfaceKHR create =
        (PFN_vkCreateDisplayPlaneSurfaceKHR)get_proc(instance, "vkCreateDisplayPlaneSurfaceKHR");
    if (!properties || !modes || !create) return VK_ERROR_EXTENSION_NOT_PRESENT;

    VkDisplayPropertiesKHR display;
    uint32_t count = 1;
    VkResult r = properties(gpu, &count, &display);
    if (!listed(r) || !count) return !listed(r) ? r : VK_ERROR_INCOMPATIBLE_DISPLAY_KHR;
    count = 0;
    r = modes(gpu, display.display, &count, NULL);
    if (r != VK_SUCCESS || !count) return r != VK_SUCCESS ? r : VK_ERROR_INCOMPATIBLE_DISPLAY_KHR;
    VkDisplayModePropertiesKHR *available = calloc(count, sizeof(*available));
    if (!available) return VK_ERROR_OUT_OF_HOST_MEMORY;
    r = modes(gpu, display.display, &count, available);
    if (!listed(r) || !count) {
        free(available);
        return !listed(r) ? r : VK_ERROR_INCOMPATIBLE_DISPLAY_KHR;
    }
    uint32_t pick = UINT32_MAX, best_rank = UINT32_MAX, best_diff = UINT32_MAX;
    for (uint32_t i = 0; i < count; ++i) {
        const VkDisplayModeParametersKHR mode = available[i].parameters;
        if (!mode.visibleRegion.width || !mode.visibleRegion.height || !mode.refreshRate) continue;
        const uint32_t rank = mode.visibleRegion.width == preferred.width && mode.visibleRegion.height == preferred.height ? 0 :
                              mode.visibleRegion.width == display.physicalResolution.width &&
                              mode.visibleRegion.height == display.physicalResolution.height ? 1 : 2;
        const uint32_t diff = mode.refreshRate > refresh_mhz ? mode.refreshRate - refresh_mhz : refresh_mhz - mode.refreshRate;
        if (rank < best_rank || (rank == best_rank && diff < best_diff)) {
            pick = i;
            best_rank = rank;
            best_diff = diff;
        }
    }
    if (pick == UINT32_MAX) {
        free(available);
        return VK_ERROR_INCOMPATIBLE_DISPLAY_KHR;
    }
    VkDisplaySurfaceCreateInfoKHR info = {0};
    info.sType = VK_STRUCTURE_TYPE_DISPLAY_SURFACE_CREATE_INFO_KHR;
    info.displayMode = available[pick].displayMode;
    info.imageExtent = available[pick].parameters.visibleRegion;
    info.transform = VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    info.globalAlpha = 1.0f;
    info.alphaMode = VK_DISPLAY_PLANE_ALPHA_OPAQUE_BIT_KHR;
    r = display_plane(get_proc, instance, gpu, display.display, &info.planeIndex, &info.planeStackIndex);
    if (r != VK_SUCCESS) { free(available); return r; }
    VkSurfaceKHR created = VK_NULL_HANDLE;
    r = create(instance, &info, NULL, &created);
    if (r == VK_SUCCESS) {
        *surface = created;
        *extent = info.imageExtent;
    }
    free(available);
    return r;
}

