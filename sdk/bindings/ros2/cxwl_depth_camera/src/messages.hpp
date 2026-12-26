#pragma once

#include <DepthSdk.hpp>
#include <sensor_msgs/msg/camera_info.hpp>
#include <sensor_msgs/msg/image.hpp>
#include <sensor_msgs/msg/imu.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <std_msgs/msg/header.hpp>
#include <std_msgs/msg/u_int64_multi_array.hpp>
#include <chrono>
#include <cmath>
#include <limits>
#include <optional>
#include <utility>

namespace cxwl_ros {
using sensor_msgs::msg::CameraInfo;
using sensor_msgs::msg::Image;
using sensor_msgs::msg::Imu;
using sensor_msgs::msg::PointCloud2;
using sensor_msgs::msg::PointField;
using std_msgs::msg::Header;
using Timing = std_msgs::msg::UInt64MultiArray;

// Decide before copying RGB. The SDK owner thread also dispatches IMU batches.
class ColorRate {
    using Clock = std::chrono::steady_clock;
    std::chrono::nanoseconds interval_{};
    std::optional<Clock::time_point> last_;

public:
    explicit ColorRate(int64_t fps = 0) {
        if (fps < 0) throw std::invalid_argument("color_max_fps must be non-negative");
        if (fps) interval_ = std::chrono::nanoseconds(1 + 999999999 / fps);
    }

    bool accept(Clock::time_point tick) {
        if (last_ && tick - *last_ < interval_) return false;
        last_ = tick;
        return true;
    }
};

inline void check_plane(const CxwlDepthImage &source, uint32_t format, uint32_t bpp,
                        uint32_t width, uint32_t height) {
    const uint64_t row = uint64_t(width) * bpp;
    if (!width || !height || !source.data || source.pixel_format != format ||
        source.width != width || source.height != height || source.row_stride_bytes < row ||
        source.byte_count < uint64_t(height - 1) * source.row_stride_bytes + row)
        throw std::runtime_error("Inconsistent SDK image layout");
}

inline const uint8_t *row(const CxwlDepthImage &source, uint32_t y) {
    return static_cast<const uint8_t *>(source.data) + size_t(y) * source.row_stride_bytes;
}

inline Image image(const Header &header, uint32_t width, uint32_t height,
                   const char *encoding, uint32_t bytes_per_pixel) {
    Image out;
    out.header = header;
    out.width = width;
    out.height = height;
    out.encoding = encoding;
    out.is_bigendian = false;
    out.step = width * bytes_per_pixel;
    out.data.resize(size_t(out.step) * height);
    return out;
}

inline Image copy_image(const Header &header, const CxwlDepthImage &source,
                        uint32_t format, const char *encoding, uint32_t bpp) {
    check_plane(source, format, bpp, source.width, source.height);
    auto out = image(header, source.width, source.height, encoding, bpp);
    for (uint32_t y = 0; y < source.height; ++y)
        std::memcpy(out.data.data() + size_t(y) * out.step, row(source, y), out.step);
    return out;
}

inline CameraInfo camera_info(const Header &header, const CxwlDepthImage &image) {
    // K[0] = 0 indicates that no matching optical model was supplied.
    CameraInfo out;
    out.header = header;
    out.width = image.width;
    out.height = image.height;
    return out;
}

inline PointCloud2 organized_cloud(const Header &header, uint32_t width, uint32_t height) {
    PointCloud2 out;
    out.header = header;
    out.width = width;
    out.height = height;
    out.is_bigendian = false;
    out.is_dense = false;
    for (uint32_t i = 0; i < 3; ++i) {
        PointField field;
        field.name = std::string(1, "xyz"[i]);
        field.offset = i * sizeof(float);
        field.datatype = PointField::FLOAT32;
        field.count = 1;
        out.fields.push_back(field);
    }
    out.point_step = sizeof(CxwlDepthPoint);
    out.row_step = width * out.point_step;
    out.data.resize(size_t(height) * out.row_step);
    return out;
}

// Z and XYZ are taken from one borrowed board plane. Never reconstruct rays from nominal FOV.
inline void fill_geometry(const CxwlDepthFrameEx &packet, const CxwlDepthImage &xyz,
                          Image *z, PointCloud2 *points) {
    const auto &r = packet.frame.image;
    const auto &mask = packet.valid_mask;
    check_plane(r, CXWL_DEPTH_PIXEL_F32_LE, 4, r.width, r.height);
    check_plane(xyz, CXWL_DEPTH_PIXEL_XYZ_F32_LE, sizeof(CxwlDepthPoint), r.width, r.height);
    if (mask.data) check_plane(mask, CXWL_DEPTH_PIXEL_U8, 1, r.width, r.height);
    const float nan = std::numeric_limits<float>::quiet_NaN();
    for (uint32_t y = 0; y < r.height; ++y) {
        for (uint32_t x = 0; x < r.width; ++x) {
            float range;
            CxwlDepthPoint p;
            std::memcpy(&range, row(r, y) + x * sizeof(float), sizeof(float));
            std::memcpy(&p, row(xyz, y) + x * sizeof(p), sizeof(p));
            if (!(range > 0) || !std::isfinite(range) || (mask.data && !row(mask, y)[x]) ||
                !std::isfinite(p.x_m) || !std::isfinite(p.y_m) || !std::isfinite(p.z_m) || !(p.z_m > 0))
                p = {nan, nan, nan};
            const size_t index = size_t(y) * r.width + x;
            if (z) std::memcpy(z->data.data() + index * sizeof(float), &p.z_m, sizeof(float));
            if (points) std::memcpy(points->data.data() + index * sizeof(p), &p, sizeof(p));
        }
    }
}

inline Imu imu_message(const Header &header, const CxwlDepthImuSample &sample) {
    Imu out;
    out.header = header;
    out.orientation_covariance[0] = -1.0;
    out.angular_velocity.x = sample.gyro_rad_s[0];
    out.angular_velocity.y = sample.gyro_rad_s[1];
    out.angular_velocity.z = sample.gyro_rad_s[2];
    out.linear_acceleration.x = sample.specific_force_m_s2[0];
    out.linear_acceleration.y = sample.specific_force_m_s2[1];
    out.linear_acceleration.z = sample.specific_force_m_s2[2];
    return out;
}

inline uint64_t stamp_ns(const Header &header) {
    return uint64_t(header.stamp.sec) * 1000000000ULL + header.stamp.nanosec;
}

inline Timing timing(const Header &header, const CxwlDepthFrame &frame) {
    Timing out;
    out.data = {stamp_ns(header), frame.session_epoch, frame.sequence, frame.timestamp_ns,
                frame.clock_domain, frame.mode};
    return out;
}
} // namespace cxwl_ros
