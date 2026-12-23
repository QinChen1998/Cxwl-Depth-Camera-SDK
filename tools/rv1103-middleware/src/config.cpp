#include "../include/tri_config.hpp"
#include <cstdio>
using namespace tri;
int main(int argc, char **argv) {
    Config c;
    bool preset = false, dimensions = false, accuracy = false;
    for (int i = 1; i < argc; i++) {
        std::string k = argv[i];
        if (k == "--h265") {
            c.h265 = true;
            continue;
        }
        if (k == "--take-camera") {
            c.take_camera = true;
            continue;
        }
        if (++i == argc)
            return 2;
        std::string v = argv[i];
        if (k == "--tof-hz" && (v == "15" || v == "30"))
            c.hz = v == "15" ? 15 : 30;
        else if (k == "--tof-period-ms" && (v == "33" || v == "34" || v == "66"))
            c.period_ms = std::stoul(v);
        else if (k == "--tof-mode" && !preset && !dimensions && !accuracy) {
            if (v.empty() || v.size()>2 || v.find_first_not_of("0123456789") != std::string::npos ||
                std::stoul(v)>13) return 2;
            c.set_mode(std::stoul(v));
            preset = true;
        } else if (k == "--tof-resolution" && !preset && !dimensions) {
            dimensions = true;
            if (v == "8x8") c.resolution = Resolution::R8x8;
            else if (v == "16x16") c.resolution = Resolution::R16x16;
            else if (v == "32x32") c.resolution = Resolution::R32x32;
            else if (v == "48x32") c.resolution = Resolution::R48x32;
            else if (v != "auto") return 2;
        } else if (k == "--tof-accuracy" && !preset && !accuracy) {
            accuracy = true;
            if (v == "standard") c.accuracy = Accuracy::Standard;
            else if (v == "high") c.accuracy = Accuracy::High;
            else if (v == "long-range") c.accuracy = Accuracy::LongRange;
            else if (v == "dual") c.accuracy = Accuracy::Dual;
            else if (v == "long-range-dual") c.accuracy = Accuracy::LongRangeDual;
            else return 2;
        } else if (k == "--tof-signal" && (v == "on" || v == "off"))
            c.signal = v == "on";
        else if (k == "--imu" && (v == "off" || v == "i2c"))
            c.imu = v == "off" ? Imu::Off : Imu::I2C;
        else if (k == "--sync-mode" && (v == "phase" || v == "int" || v == "off"))
            c.sync = v == "phase" ? Sync::Phase : v == "int" ? Sync::Int : Sync::Off;
        else if (k == "--rgb-startup" && (v == "saved" || v == "verify" || v == "recalibrate"))
            c.iq = v == "saved" ? IQ::Saved : v == "verify" ? IQ::Verify : IQ::Recalibrate;
        else if (k == "--frames" && v.size() <= 6 && !v.empty() &&
                 v.find_first_not_of("0123456789") == std::string::npos) {
            c.frames = std::stoul(v);
            if (!c.frames || c.frames > 400000)
                return 2;
        } else
            return 2;
    }
    try { c.validate(); } catch (const std::invalid_argument &) { return 2; }
    printf("%u %u %u %u %u %s %s %u %s %u %u %s %s %u\n", c.frames, unsigned(c.take_camera), c.hz, c.mode(),
           unsigned(c.imu == Imu::I2C), c.sync_name(), c.iq_name(), c.profile(),
           c.accuracy_name(), c.period(), unsigned(c.h265), c.resolution_name(), c.signal ? "on" : "off", c.frame_step());
}
