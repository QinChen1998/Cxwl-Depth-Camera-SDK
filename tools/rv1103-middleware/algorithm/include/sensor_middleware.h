#ifndef SENSOR_MIDDLEWARE_H
#define SENSOR_MIDDLEWARE_H

#include <cstddef>
#include <cstdint>

namespace sensor_mw {

constexpr std::size_t kTofMaxRows = 32;
constexpr std::size_t kTofMaxCols = 48;
constexpr std::size_t kTofMaxZones = kTofMaxRows * kTofMaxCols;
constexpr std::size_t kTofMaskBytes = (kTofMaxZones + 7) / 8;

struct Config {
    unsigned width = 2304;
    unsigned height = 1296;
    unsigned fps = 15;
    unsigned bitrate_kbps = 4096;
    unsigned h265_port = 8840;
    int vi_channel = 0;
    int venc_channel = 0;
    bool enable_tof = true;
    bool enable_h265 = true; // optional encoder; false keeps raw RGB acquisition
    bool enable_rgb = true; // false permits independent ToF consumers
    const char *tof_socket = "/run/extrinsic_capture/tof.sock";
    unsigned rgb_timeout_ms = 100;
    unsigned tof_wait_ms = 20;
    uint64_t max_pair_delta_ns = 200000000ULL;
};

/* A borrowed zero-copy NV12 frame. Valid only until release(). */
struct RgbFrame {
    const uint8_t *nv12 = nullptr;
    std::size_t bytes = 0;
    uint64_t monotonic_ns = 0;
    uint32_t sequence = 0;
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t stride = 0;
    uint32_t flags = 0;
    int dma_fd = -1;
};

/* Stable ToF value object. It contains no TMF8829 driver-private types. */
struct TofFrame {
    uint64_t monotonic_ns = 0;
    uint32_t sequence = 0;
    uint32_t sensor_tick = 0;
    uint16_t rows = 0;
    uint16_t cols = 0;
    uint8_t peak_count = 0;
    uint32_t warning_flags = 0;
    uint32_t dropped_frames = 0;
    uint8_t fov_correction = 0;
    int8_t temperature_c = 0;
    uint8_t valid_mask[kTofMaskBytes]{};
    uint16_t distance_mm[kTofMaxZones]{};
    uint16_t range_uq2[kTofMaxZones]{};
    uint8_t snr[kTofMaxZones]{};
    bool signal_present = false;
    uint16_t signal[kTofMaxZones]{}; // raw sensor signal; not calibrated optical power
};

struct SensorPair {
    RgbFrame rgb;
    TofFrame tof;
    int64_t tof_minus_rgb_ns = 0;
};

class SensorMiddleware {
public:
    explicit SensorMiddleware(const Config &config = Config());
    ~SensorMiddleware();
    SensorMiddleware(const SensorMiddleware &) = delete;
    SensorMiddleware &operator=(const SensorMiddleware &) = delete;

    /* RGB-only path. The caller must release a successful frame. */
    bool acquire_rgb(RgbFrame &frame);

    /* Independent latest ToF snapshot; no RGB lease. */
    bool acquire_tof(TofFrame &frame);

    /* RGB+ToF transport pairing only. No geometry/model/F policy is applied. */
    bool acquire_pair(SensorPair &pair);

    void begin_cpu_read(RgbFrame &frame);
    void end_cpu_read(RgbFrame &frame);
    void release(RgbFrame &frame);

    unsigned dropped_rgb_frames() const;

private:
    struct Impl;
    Impl *impl_;
};

}  // namespace sensor_mw

#endif
