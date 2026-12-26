/* C++17. Select one verified product or one saved camera before starting capture. */
#include <DepthSdk.hpp>
#include "SampleJson.h"
#include <chrono>
#include <iostream>
#include <optional>
#include <string_view>

struct Reading {
    uint64_t count = 0, epoch = 0, rgb = 0, depth = 0, gaps = 0;
    CxwlDepthImuSample last{};
    void select(uint64_t current) noexcept {
        if (epoch != current) {
            *this = {};
            epoch = current;
        }
    }
};

static void CXWL_DEPTH_CALL frame(void *user, const CxwlDepthFrame *image) noexcept {
    auto &data = *static_cast<Reading *>(user);
    data.select(image->session_epoch);
    if (image->stream == CXWL_DEPTH_STREAM_VIDEO) ++data.rgb;
    if (image->stream == CXWL_DEPTH_STREAM_DEPTH) ++data.depth;
}

static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthImuBatch *batch) noexcept {
    auto &data = *static_cast<Reading *>(user);
    data.select(batch->session_epoch);
    if (batch->discontinuity) {
        ++data.gaps;
        data.count = 0;
        data.last = {};
    }
    for (uint32_t i = 0; i < batch->count; ++i) {
        const auto &sample = batch->samples[i];
        ++data.count;
        if (sample.flags & CXWL_IMU_TIME_VALID) data.last = sample;
    }
}

int main(int argc, char **argv) {
    const bool bySn = argc == 3 && std::string_view(argv[1]) == "--sn";
    const bool byId = argc == 3 && std::string_view(argv[1]) == "--id";
    if (!bySn && !byId && argc != 4) {
        std::cerr << "Usage: CxwlDepthCppImu --sn SN | --id ID | RUNTIME REGISTRY SAVED_DEVICE_ID\n";
        return 2;
    }
    try {
        Reading data; // Remains alive until shutdown finishes.
        std::optional<cxwl::Manager> manager;
        std::optional<cxwl::Session> selected;
        if (bySn || byId) {
            manager.emplace();
            char token[33];
            if (bySn && !sample_scan_id(cxwl::attached_devices(manager->get()).c_str(), token))
                throw std::runtime_error("Missing scan ID");
            selected.emplace(manager->get(), argv[2], bySn ? token : nullptr);
        } else {
            CxwlDepthOptions paths{sizeof(paths), CXWL_DEPTH_ABI_VERSION, argv[1], argv[2]};
            selected.emplace(paths);
            cxwl::check(CxwlDepth_SelectDevice(selected->get(), argv[3]), selected->get());
        }
        auto &camera = *selected;
        auto *handle = camera.get();
        const auto caps = camera.device_capabilities();
        if (!(caps.imu_modes & (1u << (CXWL_DEPTH_BOARD - 1)))) {
            std::cerr << "IMU unavailable for the selected camera mode\n";
            return 1;
        }
        camera.configure_streams(CXWL_DEPTH_BOARD, CXWL_MOTION_IMU, 0, 256);
        cxwl::check(CxwlDepth_Subscribe(handle, frame, nullptr, &data), handle);
        camera.subscribe_imu(receive, &data);
        cxwl::check(CxwlDepth_Start(handle), handle);
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(90);
        bool ok = false;
        while (std::chrono::steady_clock::now() < deadline) {
            camera.wait(50);
            auto state = cxwl::initialized<CxwlDepthSessionStatus>();
            cxwl::check(CxwlDepth_GetSessionStatus(handle, &state), handle);
            if (state.state == CXWL_DEPTH_STATE_ERROR) break;
            if (state.state == CXWL_DEPTH_STATE_STREAMING && state.session_epoch == data.epoch &&
                data.rgb && data.depth && data.last.timestamp_ns && data.count >= 3456) {
                const auto status = camera.motion_status();
                std::cout << "RGB " << data.rgb << " frames, ToF " << data.depth << " frames, IMU "
                          << status.measured_hz << " Hz, " << data.count << " samples, " << data.gaps << " gaps, "
                          << data.last.gyro_rad_s[1] << " rad/s, "
                          << data.last.specific_force_m_s2[2] << " m/s^2\n";
                ok = true;
                break;
            }
        }
        cxwl::check(CxwlDepth_Stop(handle), handle);
        while (!camera.try_close()) camera.wait(50);
        return ok ? 0 : 1;
    } catch (const std::exception &e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
