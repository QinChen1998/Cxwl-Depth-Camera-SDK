#pragma once
#include "DepthSdk.h"
#include "../sensors/RvImagingSchemes.h"
#include <QtCore/QJsonArray>
#include <QtCore/QJsonObject>
#include <stdexcept>

// Protocol adapters feed this common description. Only the modes for which this
// library can decode frames and preserve same-frame XYZ are exposed to clients.
namespace DeviceProfiles {
inline bool knownMount(int degrees)
{
    return degrees == CXWL_TOF_MOUNT_0 || degrees == CXWL_TOF_MOUNT_90;
}

inline uint32_t modeBit(uint32_t mode)
{
    return RvDtofCandidates::schemeForSdkMode(mode) ? 1u << (mode - 1) : 0;
}

inline uint32_t modeMask(const QList<int> &boardModes)
{
    uint32_t mask = 0;
    for (const auto &scheme : RvDtofCandidates::ImagingSchemes)
        if (boardModes.contains(scheme.boardMode)) mask |= modeBit(scheme.sdkMode);
    return mask;
}

inline bool supports(const CxwlDepthDeviceCapabilities &caps, uint32_t mode, uint32_t index, bool imu)
{
    // A second ToF needs distinct wire IDs, calibrations and per-source frame queues.
    // Never substitute the primary stream for an unimplemented source.
    return index == 0 && index < caps.tof_count && (caps.depth_modes & modeBit(mode))
        && (!imu || (caps.imu_modes & modeBit(mode)));
}

inline CxwlDepthDeviceCapabilities fromHello(const QList<int> &boardModes, const QJsonObject &body)
{
    CxwlDepthDeviceCapabilities caps{};
    caps.size = sizeof(caps);
    caps.rgb_count = caps.tof_count = 1;
    caps.depth_modes = modeMask(boardModes);
    caps.tof_mount_degrees = CXWL_TOF_MOUNT_UNKNOWN;
    if (!caps.depth_modes) throw std::runtime_error("No compatible depth mode");
    if (body.value("imu_protocol") == 1) caps.imu_modes = caps.depth_modes;

    // An absent descriptor is the legacy single-source protocol. Explicit but
    // unsupported hardware must not be driven with the RV1103 acquisition path.
    if (body.contains("device_profile")) {
        const auto p = body.value("device_profile").toObject();
        if (p.value("schema") != 1 || p.value("soc") != "RV1103"
            || p.value("rgb_count") != 1 || p.value("tof_count") != 1)
            throw std::runtime_error("Unsupported camera platform or sensor layout");
        caps.platform = CXWL_PLATFORM_RV1103;
        if (p.contains("tof_mount_degrees")) {
            const auto degrees = p.value("tof_mount_degrees").toInt(-1);
            if (!knownMount(degrees)) throw std::runtime_error("Invalid ToF mounting angle");
            caps.tof_mount_degrees = degrees;
            caps.mount_source = CXWL_MOUNT_SOURCE_DEVICE;
        }
        if (p.contains("imu_modes")) {
            if (!p.value("imu_modes").isArray()) throw std::runtime_error("Invalid IMU modes");
            QList<int> compatible;
            for (const auto &item : p.value("imu_modes").toArray()) {
                const int boardMode = item.toInt(-1);
                if (boardMode < 0) throw std::runtime_error("Invalid IMU mode");
                if (boardModes.contains(boardMode)) compatible.append(boardMode);
            }
            caps.imu_modes &= modeMask(compatible);
        }
    }
    caps.imu_count = caps.imu_modes ? 1 : 0;
    return caps;
}

inline QJsonObject snapshot(const CxwlDepthDeviceCapabilities &c)
{
    return {{"platform", int(c.platform)}, {"rgb_count", int(c.rgb_count)}, {"tof_count", int(c.tof_count)},
            {"imu_count", int(c.imu_count)}, {"depth_modes", int(c.depth_modes)}, {"imu_modes", int(c.imu_modes)},
            {"tof_mount_degrees", c.tof_mount_degrees}, {"mount_source", int(c.mount_source)}};
}
} // namespace DeviceProfiles
