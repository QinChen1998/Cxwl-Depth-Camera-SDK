/* C++17. Use a saved, explicit device ID and absolute UTF-8 paths. */
#include <DepthSdk.hpp>
#include <chrono>
#include <iostream>

struct Reading {
    uint64_t count = 0;
    CxwlDepthImuSample last{};
};

static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthImuBatch *batch) noexcept {
    auto &data = *static_cast<Reading *>(user);
    if (batch->discontinuity) data = {};
    for (uint32_t i = 0; i < batch->count; ++i) {
        const auto &sample = batch->samples[i];
        ++data.count;
        if (sample.flags & CXWL_IMU_TIME_VALID) data.last = sample;
    }
}

int main(int argc, char **argv) {
    if (argc != 4) {
        std::cerr << "Usage: CxwlDepthCppImu RUNTIME REGISTRY SAVED_DEVICE_ID\n";
        return 2;
    }
    try {
        Reading data; // Remains alive until shutdown finishes.
        CxwlDepthOptions paths{sizeof(paths), CXWL_DEPTH_ABI_VERSION, argv[1], argv[2]};
        cxwl::Session camera(paths);
        auto *handle = camera.get();
        cxwl::check(CxwlDepth_SelectDevice(handle, argv[3]), handle);
        if (!(camera.motion_capabilities().imu_modes & (1u << (CXWL_DEPTH_BOARD - 1)))) {
            std::cerr << "IMU unavailable for the selected camera mode\n";
            return 1;
        }
        cxwl::check(CxwlDepth_SetMode(handle, CXWL_DEPTH_BOARD), handle);
        camera.set_motion(CXWL_MOTION_IMU);
        camera.subscribe_imu(receive, &data);
        cxwl::check(CxwlDepth_Start(handle), handle);
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(90);
        bool ok = false;
        while (std::chrono::steady_clock::now() < deadline) {
            camera.wait(50);
            auto state = cxwl::initialized<CxwlDepthSessionStatus>();
            cxwl::check(CxwlDepth_GetSessionStatus(handle, &state), handle);
            if (state.state == CXWL_DEPTH_STATE_ERROR) break;
            if (state.state == CXWL_DEPTH_STATE_STREAMING && data.last.timestamp_ns && data.count >= 3456) {
                const auto status = camera.motion_status();
                std::cout << status.measured_hz << " Hz, " << data.count << " samples, "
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
