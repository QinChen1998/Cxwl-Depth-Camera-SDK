#pragma once
#include <string>
#include <stdexcept>
namespace tri {
enum class Accuracy { Standard, High, LongRange, Dual, LongRangeDual };
enum class Resolution { Auto, R8x8, R16x16, R32x32, R48x32 };
enum class Sync { Phase, Int, Off };
enum class Imu { I2C, Off };
enum class IQ { Saved, Verify, Recalibrate };
struct Config {
    unsigned hz = 15, frames = 5120;
    Accuracy accuracy = Accuracy::Standard;
    Sync sync = Sync::Phase;
    Imu imu = Imu::I2C;
    IQ iq = IQ::Saved;
    unsigned period_ms = 0; // 0 selects the nominal period of the selected preset.
    unsigned period() const { validate(); return period_ms ? period_ms : 1000 / hz; }
    bool take_camera = false;
    // Independent loopback HEVC output. Not a TRI1 wire-profile bit.
    bool h265 = false;
    Resolution resolution = Resolution::Auto;
    bool signal = true;
    Resolution dimensions() const {
        return resolution != Resolution::Auto ? resolution : hz == 15 ? Resolution::R48x32 : Resolution::R16x16;
    }
    bool dual() const { return accuracy == Accuracy::Dual || accuracy == Accuracy::LongRangeDual; }
    unsigned columns() const {
        static constexpr unsigned widths[] = {0, 8, 16, 32, 48};
        const unsigned r = unsigned(dimensions());
        if (r > 4) throw std::invalid_argument("invalid ToF resolution");
        return widths[r];
    }
    unsigned rows() const { return columns() == 48 ? 32 : columns(); }
    // On TMF8829 FW 1.2.194.0 (histogram dump disabled) the result
    // sequence advances per reported subframe, even in dual mode.
    unsigned frame_step() const { return columns() >= 32 ? 2u : 1u; }
    const char *resolution_name() const {
        static const char *const names[] = {"auto", "8x8", "16x16", "32x32", "48x32"};
        if (unsigned(resolution) > 4) throw std::invalid_argument("invalid ToF resolution");
        return names[unsigned(dimensions())];
    }
    const char *accuracy_name() const {
        static const char *const names[] = {"standard", "high", "long-range", "dual", "long-range-dual"};
        if (unsigned(accuracy) > 4) throw std::invalid_argument("invalid ToF preset");
        return names[unsigned(accuracy)];
    }
    void set_mode(unsigned id) {
        if (id > 13) throw std::invalid_argument("invalid ToF mode");
        if (id < 5) {
            resolution = Resolution::R8x8;
            static constexpr Accuracy presets[] = {Accuracy::Standard, Accuracy::LongRange, Accuracy::High,
                                                    Accuracy::Dual, Accuracy::LongRangeDual};
            accuracy = presets[id];
        } else {
            resolution = Resolution(2 + (id - 5) / 3);
            unsigned x = (id - 5) % 3;
            accuracy = x == 2 ? Accuracy::Dual : Accuracy(x);
        }
    }
    // Optional free-running 16x16 profile. No phase gate, all previews are explicit.
    static Config preview30(Accuracy preset = Accuracy::Standard) {
        Config c;
        c.hz = 30;
        c.accuracy = preset;
        c.sync = Sync::Int;
        return c;
    }
    void validate() const {
        if ((hz != 15 && hz != 30) || frames < 1 || frames > 400000 || unsigned(accuracy) > 4 ||
            unsigned(resolution) > 4 ||
            ((accuracy == Accuracy::LongRange || accuracy == Accuracy::LongRangeDual) && columns() != 8) ||
            unsigned(sync) > 2 || unsigned(imu) > 1 || unsigned(iq) > 2 ||
            (h265 && hz != 15) ||
            (period_ms && period_ms != 1000 / hz && !(hz == 30 && period_ms == 34)))
            throw std::invalid_argument("invalid sensor profile");
    }
    unsigned mode() const {
        validate();
        if (columns() == 8) {
            static constexpr unsigned ids[] = {0, 2, 1, 3, 4};
            return ids[unsigned(accuracy)];
        }
        return 5 + (unsigned(dimensions())-2)*3 + (dual() ? 2 : unsigned(accuracy));
    }
    unsigned profile() const {
        validate();
        // Legacy combinations retain the original six-bit value. An explicit
        // non-default preset encodes mode+1 so mode 0 is distinguishable.
        const bool legacy = unsigned(accuracy) <= 1 && columns() == (hz == 15 ? 48u : 16u);
        return (hz == 30) | (unsigned(accuracy == Accuracy::High) << 1) | (unsigned(imu) << 2) |
               (unsigned(sync) << 3) | (unsigned(period() == 34) << 5) |
               ((legacy ? 0u : mode()+1) << 6) | (unsigned(!signal) << 10);
    }
    const char *sync_name() const {
        validate();
        return sync == Sync::Phase ? "phase" : sync == Sync::Int ? "int" : "off";
    }
    const char *iq_name() const {
        validate();
        return iq == IQ::Saved ? "saved" : iq == IQ::Verify ? "verify" : "recalibrate";
    }
    std::string arguments() const {
        validate();
        return "--tof-hz " + std::to_string(hz) + " --tof-accuracy " +
               accuracy_name() + " --tof-resolution " + resolution_name() +
               " --tof-signal " + (signal ? "on" : "off") + " --sync-mode " + sync_name() +
               " --imu " + (imu == Imu::I2C ? "i2c" : "off") + " --rgb-startup " + iq_name() + " --frames " +
               std::to_string(frames) + (period_ms ? " --tof-period-ms " + std::to_string(period_ms) : "") +
               (take_camera ? " --take-camera" : "") + (h265 ? " --h265" : "");
    }
    static Config decode(unsigned p) {
        if (p > 2047)
            throw std::invalid_argument("invalid profile");
        Config c;
        c.hz = p & 1 ? 30 : 15;
        c.accuracy = Accuracy((p >> 1) & 1);
        c.imu = Imu((p >> 2) & 1);
        c.sync = Sync((p >> 3) & 3);
        c.period_ms = p & 32 ? 34 : 0;
        c.signal = !(p & 1024);
        const unsigned preset = (p >> 6) & 15;
        if (preset) c.set_mode(preset-1);
        if (c.profile() != p) throw std::invalid_argument("noncanonical TRI1 profile");
        return c;
    }
};
} // namespace tri
