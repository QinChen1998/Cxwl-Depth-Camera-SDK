#include "sensor_middleware.h"
#include "rkmpi_h265_stream.h"

#include <cerrno>
#include <cstring>
#include <stdexcept>
#include <string>

#include <linux/dma-buf.h>
#include <poll.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

namespace sensor_mw {
namespace {

constexpr uint32_t kTofMagic = 0x39464d54u;
constexpr uint16_t kTofVersion = 4u;
constexpr uint16_t kTofFrameValid = 1u << 0;

#pragma pack(push, 1)
struct TofWireFrame {
    uint32_t magic;
    uint16_t version;
    uint16_t header_size;
    uint32_t packet_size;
    uint32_t sequence;
    uint64_t monotonic_ns;
    uint32_t sensor_tick;
    uint16_t rows;
    uint16_t cols;
    uint8_t peak_count;
    uint8_t distance_unit;
    uint16_t flags;
    uint32_t warning_flags;
    uint32_t dropped_frames;
    uint8_t valid_mask[kTofMaskBytes];
    uint16_t distance_mm[kTofMaxZones];
    uint16_t range_uq2[kTofMaxZones];
    uint8_t snr[kTofMaxZones];
    uint8_t fov_correction;
    int8_t temperature;
    uint8_t raw_substatus[2];
    uint8_t aggregate_status;
    uint8_t reserved_diag;
};
struct TofWireFrameV5 {
    TofWireFrame base;
    uint16_t signal[kTofMaxZones];
    uint8_t signal_present;
};
#pragma pack(pop)
static_assert(sizeof(TofWireFrameV5) == 10995, "IPC v5 size");

static_assert(sizeof(TofWireFrame) == 7922, "TMF8829 IPC v4 ABI changed");

uint64_t abs_delta(uint64_t a, uint64_t b) {
    return a > b ? a - b : b - a;
}

void dma_sync(int fd, uint64_t flags) {
    dma_buf_sync sync{flags};
    int rc;
    do {
        rc = ioctl(fd, DMA_BUF_IOCTL_SYNC, &sync);
    } while (rc < 0 && errno == EINTR);
    if (rc < 0)
        throw std::runtime_error("DMA_BUF_IOCTL_SYNC");
}

int connect_tof(const char *path) {
    if (!path || std::strlen(path) >= sizeof(sockaddr_un::sun_path)) {
        errno = EINVAL;
        return -1;
    }
    int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    std::strcpy(address.sun_path, path);
    if (connect(fd, reinterpret_cast<sockaddr *>(&address), sizeof(address)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

bool decode_tof(const TofWireFrame &wire, TofFrame &out) {
    if (wire.magic != kTofMagic || (wire.version != kTofVersion && wire.version != 5) ||
        wire.packet_size != (wire.version == 5 ? sizeof(TofWireFrameV5) : sizeof(wire)) || wire.header_size != 44 ||
        !(wire.flags & kTofFrameValid) ||
        !((wire.rows == 8 && wire.cols == 8) ||
          (wire.rows == 16 && wire.cols == 16) ||
          (wire.rows == 32 && wire.cols == 32) ||
          (wire.rows == 32 && wire.cols == 48)))
        return false;
    out.monotonic_ns = wire.monotonic_ns;
    out.sequence = wire.sequence;
    out.sensor_tick = wire.sensor_tick;
    out.rows = wire.rows;
    out.cols = wire.cols;
    out.peak_count = wire.peak_count;
    out.warning_flags = wire.warning_flags;
    out.dropped_frames = wire.dropped_frames;
    out.fov_correction = wire.fov_correction;
    out.temperature_c = wire.temperature;
    std::memcpy(out.valid_mask, wire.valid_mask, sizeof(out.valid_mask));
    std::memcpy(out.distance_mm, wire.distance_mm, sizeof(out.distance_mm));
    std::memcpy(out.range_uq2, wire.range_uq2, sizeof(out.range_uq2));
    std::memcpy(out.snr, wire.snr, sizeof(out.snr));
    return true;
}

}  // namespace

struct SensorMiddleware::Impl {
    explicit Impl(const Config &value) : config(value) {}
    Config config;
    rkmpi_h265_stream_t *video = nullptr;
    int tof_fd = -1;
    bool rgb_held = false;
    bool cpu_read = false;
    int held_dma_fd = -1;
    unsigned dropped = 0;
    TofFrame latest_tof{};
    bool have_tof = false;

    bool read_latest_tof(unsigned wait_ms) {
        pollfd descriptor{tof_fd, POLLIN, 0};
        int rc;
        do {
            rc = poll(&descriptor, 1, static_cast<int>(wait_ms));
        } while (rc < 0 && errno == EINTR);
        if (rc <= 0)
            return have_tof;
        do {
            TofWireFrameV5 packet{};
            auto &wire = packet.base;
            const ssize_t count = recv(tof_fd, &packet, sizeof(packet), MSG_DONTWAIT | MSG_TRUNC);
            if (count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
                break;
            if (!((wire.version == 4 && count == sizeof(TofWireFrame)) ||
                  (wire.version == 5 && count == sizeof(TofWireFrameV5))))
                throw std::runtime_error("TMF8829 IPC packet");
            TofFrame decoded{};
            if (!decode_tof(wire, decoded))
                throw std::runtime_error("TMF8829 IPC protocol");
            if (wire.version == 5) {
                decoded.signal_present = packet.signal_present != 0;
                if (decoded.signal_present)
                    std::memcpy(decoded.signal, packet.signal, sizeof(decoded.signal));
            }
            latest_tof = decoded;
            have_tof = true;
        } while (true);
        return have_tof;
    }
};

SensorMiddleware::SensorMiddleware(const Config &config) : impl_(new Impl(config)) {
    if (!config.width || !config.height || !config.fps ||
        config.max_pair_delta_ns > 200000000ULL) {
        delete impl_;
        impl_ = nullptr;
        throw std::invalid_argument("middleware configuration");
    }
    if (config.enable_rgb) impl_->video = rkmpi_h265_stream_open(
        config.width, config.height, config.fps, config.bitrate_kbps,
        config.enable_h265 ? config.h265_port : 0, config.vi_channel, config.venc_channel);
    if (config.enable_rgb && !impl_->video) {
        delete impl_;
        impl_ = nullptr;
        throw std::runtime_error("RK_MPI RGB/H265 open");
    }
    if (config.enable_tof)
        impl_->tof_fd = connect_tof(config.tof_socket);
    if (config.enable_tof && impl_->tof_fd < 0) {
        if (impl_->video) rkmpi_h265_stream_close(impl_->video);
        delete impl_;
        impl_ = nullptr;
        throw std::runtime_error("TMF8829 IPC connect");
    }
}

SensorMiddleware::~SensorMiddleware() {
    if (!impl_)
        return;
    if (impl_->cpu_read && impl_->rgb_held && impl_->held_dma_fd >= 0) {
        dma_buf_sync sync{DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ};
        ioctl(impl_->held_dma_fd, DMA_BUF_IOCTL_SYNC, &sync);
    }
    if (impl_->rgb_held)
        rkmpi_h265_stream_release(impl_->video);
    if (impl_->tof_fd >= 0)
        close(impl_->tof_fd);
    if (impl_->video) rkmpi_h265_stream_close(impl_->video);
    delete impl_;
}

bool SensorMiddleware::acquire_rgb(RgbFrame &frame) {
    if (!impl_->video) throw std::logic_error("RGB disabled");
    if (impl_->rgb_held)
        throw std::logic_error("previous RGB frame not released");
    rkmpi_rgb_frame_t source{};
    unsigned dropped = 0;
    const int rc = rkmpi_h265_stream_acquire_latest(
        impl_->video, &source, static_cast<int>(impl_->config.rgb_timeout_ms),
        &dropped);
    if (rc < 0)
        throw std::runtime_error("RK_MPI_VI_GetChnFrame");
    if (rc == 0)
        return false;
    frame.nv12 = source.data;
    frame.bytes = source.bytes;
    frame.monotonic_ns = source.monotonic_ns;
    frame.sequence = source.sequence;
    frame.width = source.width;
    frame.height = source.height;
    frame.stride = source.stride;
    frame.flags = source.flags;
    frame.dma_fd = source.dma_fd;
    impl_->rgb_held = true;
    impl_->held_dma_fd = source.dma_fd;
    impl_->dropped = dropped;
    return true;
}

bool SensorMiddleware::acquire_tof(TofFrame &frame) {
    if (impl_->tof_fd < 0) throw std::logic_error("ToF disabled");
    impl_->have_tof = false; // never return cached data after a timeout
    if (!impl_->read_latest_tof(impl_->config.tof_wait_ms)) return false;
    frame = impl_->latest_tof;
    return true;
}

bool SensorMiddleware::acquire_pair(SensorPair &pair) {
    if (impl_->tof_fd < 0)
        throw std::logic_error("ToF input disabled");
    if (!acquire_rgb(pair.rgb))
        return false;
    try {
        if (!impl_->read_latest_tof(impl_->config.tof_wait_ms) ||
            abs_delta(pair.rgb.monotonic_ns, impl_->latest_tof.monotonic_ns) >
                impl_->config.max_pair_delta_ns) {
            release(pair.rgb);
            return false;
        }
        pair.tof = impl_->latest_tof;
        pair.tof_minus_rgb_ns =
            static_cast<int64_t>(pair.tof.monotonic_ns) -
            static_cast<int64_t>(pair.rgb.monotonic_ns);
        return true;
    } catch (...) {
        release(pair.rgb);
        throw;
    }
}

void SensorMiddleware::begin_cpu_read(RgbFrame &frame) {
    if (!impl_->rgb_held || frame.dma_fd < 0)
        throw std::logic_error("RGB frame not held");
    if (!impl_->cpu_read) {
        dma_sync(frame.dma_fd, DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ);
        impl_->cpu_read = true;
    }
}

void SensorMiddleware::end_cpu_read(RgbFrame &frame) {
    if (impl_->cpu_read) {
        dma_sync(frame.dma_fd, DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ);
        impl_->cpu_read = false;
    }
}

void SensorMiddleware::release(RgbFrame &frame) {
    if (!impl_->rgb_held)
        return;
    end_cpu_read(frame);
    rkmpi_h265_stream_release(impl_->video);
    impl_->rgb_held = false;
    impl_->held_dma_fd = -1;
    frame = RgbFrame{};
}

unsigned SensorMiddleware::dropped_rgb_frames() const {
    return impl_->dropped;
}

}  // namespace sensor_mw
