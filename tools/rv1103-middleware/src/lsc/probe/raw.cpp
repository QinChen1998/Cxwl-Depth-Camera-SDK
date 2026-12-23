#include "../tiles.hpp"
#include "../rgb_delivery_check/nv12_frame.h"
#include "../raw_light_test/raw_capture.h"
#include <cstdlib>
#include "verify_sensor_registers.h"

#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstddef>
#include <cstdio>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>

namespace {
using namespace preview_rgb;
using Clock = std::chrono::steady_clock;
volatile std::sig_atomic_t stopping = 0;
void stop(int) { stopping = 1; }

int target_control(const char *name, int min_value, int max_value) {
    const char *text = std::getenv(name);
    char *end = nullptr;
    if (!text || !*text)
        throw std::runtime_error("missing RAW target control");
    const auto value = std::strtol(text, &end, 10);
    if (*end || value < min_value || value > max_value)
        throw std::runtime_error("invalid RAW target control");
    return static_cast<int>(value);
}

void stream(const char *phase) {
    const int exposure = target_control("AMBIENT_RAW_EXPOSURE", 1, 8191);
    const int gain = target_control("AMBIENT_RAW_GAIN", 128, 100000);
    FixedControls controls;
    if (controls.pattern != 0)
        throw std::runtime_error("test pattern is already active");
    RawCapture raw;
    raw.init();
    if (raw.format.fmt.pix_mp.plane_fmt[0].bytesperline != 3072 ||
        raw.format.fmt.pix_mp.plane_fmt[0].sizeimage != 3072 * 1296)
        throw std::runtime_error("unexpected compact Bayer layout");
    SensorRegisterReader registers;
    controls.set(V4L2_CID_EXPOSURE, exposure);
    controls.set(V4L2_CID_ANALOGUE_GAIN, gain);
    for (unsigned index = 0; index < 9; ++index) {
        if (stopping)
            throw std::runtime_error("RAW capture was interrupted");
        raw.get();
        if (index >= 6) {
            sensor_controls("raw_frame");
            registers.verify(exposure, gain);
            if (raw.plane.bytesused != 3072 * 1296)
                throw std::runtime_error("short RAW");
            summarize(static_cast<const unsigned char *>(raw.data), phase, index - 6);
        }
        raw.put();
    }
}

} // namespace

int main(int argc, char **argv) {
    if (argc != 2 || !std::getenv("TRI_LSC_DIR") || std::strchr(argv[1], '/'))
        return 2;
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
    std::signal(SIGHUP, stop);
    try {
        stream(argv[1]);
        return 0;
    } catch (const std::exception &e) {
        std::fprintf(stderr, "LSC_RAW_ERROR %s\n", e.what());
        return 1;
    }
}
