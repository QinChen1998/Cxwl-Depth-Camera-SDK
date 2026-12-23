#ifndef RV1103_PREVIEW_NV12_FRAME_H
#define RV1103_PREVIEW_NV12_FRAME_H

#include "sensor_middleware.h"

#include <cstring>
#include <stdexcept>
#include <vector>

#include <fcntl.h>
#include <linux/videodev2.h>
#include <sys/ioctl.h>
#include <unistd.h>

namespace preview_rgb {
constexpr unsigned width = 2304;
constexpr unsigned height = 1296;
constexpr unsigned image_bytes = width * height * 3 / 2;

inline const uint8_t *chroma_plane(const sensor_mw::RgbFrame &frame) {
    if (!frame.nv12 || frame.width != width || frame.height != height ||
        frame.stride < width || frame.stride > 4096 || frame.stride % 2 ||
        frame.bytes > 16 * 1024 * 1024)
        throw std::runtime_error("unexpected NV12 frame dimensions");
    const auto stored_height = frame.bytes * 2 / (3 * frame.stride);
    if (stored_height < height || stored_height > 2304 || stored_height % 2 ||
        frame.bytes != frame.stride * stored_height * 3 / 2)
        throw std::runtime_error("unexpected NV12 plane layout");

    return frame.nv12 + frame.stride * stored_height;
}

inline void copy_nv12(const sensor_mw::RgbFrame &frame, std::vector<uint8_t> &image) {
    const auto *uv = chroma_plane(frame);
    if (image.size() != image_bytes)
        throw std::runtime_error("unexpected NV12 output size");
    for (unsigned y = 0; y < height; ++y)
        std::memcpy(image.data() + y * width, frame.nv12 + y * frame.stride, width);
    for (unsigned y = 0; y < height / 2; ++y)
        std::memcpy(image.data() + (height + y) * width, uv + y * frame.stride, width);
}

inline v4l2_pix_format_mplane read_format() {
    v4l2_format format{};
    format.type = V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;
    const int fd = open("/dev/video11", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0)
        return {};
    const int result = ioctl(fd, VIDIOC_G_FMT, &format);
    close(fd);
    if (result < 0 || format.fmt.pix_mp.pixelformat != V4L2_PIX_FMT_NV12)
        return {};
    return format.fmt.pix_mp;
}
} // namespace preview_rgb

#endif
