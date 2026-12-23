#include "../include/tri_config.hpp"
#include <cassert>
#include <cstdio>
int main() {
    // Validate all explicit presets separately from the legacy wire profiles.
    unsigned valid = 0;
    for (unsigned hz : {15u, 30u}) for (unsigned id = 0; id < 14; ++id)
        for (auto policy : {tri::Sync::Phase,tri::Sync::Int,tri::Sync::Off})
        for (bool signal : {false,true}) for (auto imu : {tri::Imu::I2C,tri::Imu::Off}) {
            tri::Config c;
            c.hz = hz;
            c.set_mode(id);
            c.sync = policy;
            c.signal = signal;
            c.imu = imu;
            const auto v = tri::Config::decode(c.profile());
            assert(v.hz == hz && v.mode() == id && v.imu == imu && v.sync == policy && v.signal == signal);
            assert(v.accuracy == c.accuracy);
            assert(v.columns() == (id < 5 ? 8u : id < 8 ? 16u : id < 11 ? 32u : 48u));
            assert(v.rows() == (id < 5 ? 8u : id < 8 ? 16u : 32u));
            assert(v.frame_step() == (id < 8 ? 1u : 2u));
            assert(v.arguments() == c.arguments());
            ++valid;
        }
    assert(valid == 336);
    for (unsigned i = 0; i < 4096; ++i) {
        try {
            auto c = tri::Config::decode(i);
            assert(c.profile() == i && c.mode() < 14 && i < 2048);
        } catch (const std::invalid_argument &) {}
    }
    for (unsigned i = 0; i < 24; i++) {
        auto cfg = tri::Config::decode(i);
        assert(cfg.profile() == i);
        assert(cfg.mode() == ((i & 1) ? 5u : 11u) + ((i >> 1) & 1));
        assert(cfg.rows() * cfg.columns() == ((i & 1) ? 256u : 1536u));
        for (unsigned j = 0; j < 3; j++) {
            cfg.iq = tri::IQ(j);
            cfg.take_camera = true;
            cfg.frames = 123;
            std::printf("%s\n", cfg.arguments().c_str());
        }
    }
    for (unsigned p = 33; p < 56; p += 2) {
        auto cfg = tri::Config::decode(p);
        assert(cfg.hz==30 && cfg.period()==34 && cfg.profile()==p);
        assert(cfg.arguments().find("--tof-period-ms 34")!=std::string::npos);
    }
    auto preview = tri::Config::preview30(tri::Accuracy::High);
    assert(preview.mode()==6 && preview.sync==tri::Sync::Int && preview.period()==33);
    tri::Config c;
    assert(!c.h265 && c.arguments().find("--h265") == std::string::npos);
    c.h265 = true;
    assert(c.arguments().find("--h265") != std::string::npos);
    assert(c.profile() == tri::Config().profile());
    preview.h265 = true;
    try { preview.arguments(); return 1; } catch (const std::invalid_argument &) {}
    c.hz = 25;
    try {
        c.arguments();
        return 1;
    } catch (const std::invalid_argument &) {
    }
    try {
        tri::Config::decode(24);
        return 1;
    } catch (const std::invalid_argument &) {
    }
}
