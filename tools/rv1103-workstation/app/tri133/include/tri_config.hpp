#pragma once
#include <string>
#include <stdexcept>
namespace tri {
enum class Accuracy { Standard, High };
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
    // Optional free-running 16x16 profile. No phase gate, all previews are explicit.
    static Config preview30(Accuracy preset = Accuracy::Standard) {
        Config c;
        c.hz = 30;
        c.accuracy = preset;
        c.sync = Sync::Int;
        return c;
    }
    void validate() const {
        if ((hz != 15 && hz != 30) || frames < 1 || frames > 400000 || unsigned(accuracy) > 1 ||
            unsigned(sync) > 2 || unsigned(imu) > 1 || unsigned(iq) > 2 ||
            (h265 && hz != 15) ||
            (period_ms && period_ms != 1000 / hz && !(hz == 30 && period_ms == 34)))
            throw std::invalid_argument("invalid sensor profile");
    }
    unsigned mode() const {
        validate();
        return (hz == 15 ? 11 : 5) + unsigned(accuracy);
    }
    unsigned profile() const {
        validate();
        return (hz == 30) | (unsigned(accuracy) << 1) | (unsigned(imu) << 2) | (unsigned(sync) << 3) |
               (unsigned(period() == 34) << 5);
    }
    unsigned columns() const { return hz == 15 ? 48 : 16; }
    unsigned rows() const { return hz == 15 ? 32 : 16; }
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
               (accuracy == Accuracy::High ? "high" : "standard") + " --sync-mode " + sync_name() +
               " --imu " + (imu == Imu::I2C ? "i2c" : "off") + " --rgb-startup " + iq_name() + " --frames " +
               std::to_string(frames) + (period_ms ? " --tof-period-ms " + std::to_string(period_ms) : "") +
               (take_camera ? " --take-camera" : "") + (h265 ? " --h265" : "");
    }
    static Config decode(unsigned p) {
        if (p > 63)
            throw std::invalid_argument("invalid profile");
        Config c;
        c.hz = p & 1 ? 30 : 15;
        c.accuracy = Accuracy((p >> 1) & 1);
        c.imu = Imu((p >> 2) & 1);
        c.sync = Sync((p >> 3) & 3);
        c.period_ms = p & 32 ? 34 : 0;
        c.validate();
        return c;
    }
};
} // namespace tri
