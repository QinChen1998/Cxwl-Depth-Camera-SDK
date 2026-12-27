#pragma once
#include "RvImuClock.h"
#include "../sdk/DepthSdk.h"
#include <array>
#include <cstddef>
#include <deque>
#include <stdexcept>
#include <limits>

namespace RvImu {
constexpr double accelScale = 0.000061 * 9.80665;
constexpr double gyroScale = 0.00875 * 3.14159265358979323846 / 180.0;
constexpr unsigned count = 24;
// IMU1, little endian on all supported targets. Read into aligned storage.
struct Raw { int16_t gyro[3], accel[3]; uint32_t tick; };
struct Wire {
    uint64_t first, lo, hi, done;
    uint32_t timer, epoch, words, flags;
    Raw samples[count];
};
static_assert(sizeof(Wire)==432 && sizeof(Raw)==16 && offsetof(Wire,samples)==48);
struct Packet {
    uint32_t epoch=0, gap=0;
    uint64_t first=0, missing=0, done=0;
    std::array<CxwlDepthImuSample,count> samples{};
};

// Retain one batch for the two future neighbours in the v1.3.3 tick test.
// Never use arrival times, video timestamps or another generation as anchors.
class Decoder {
    std::deque<Wire> window;
    uint32_t gap=0;
    uint64_t missing=0;
    void convert(Packet &packet, const Wire *next) const {
        const auto &w=window.back();
        packet.epoch=w.epoch; packet.gap=gap; packet.first=w.first;
        packet.done=w.done; packet.missing=missing;
        ClockFit clock{};
        for(const auto &b:window) clock.a[clock.n++]={b.lo,b.hi,b.timer};
        const bool warm=clock.n==47 && next;
        const bool fitted=warm && fit(&clock);
        for(unsigned i=0;i<count;++i) {
            auto &s=packet.samples[i];
            const auto &raw=w.samples[i];
            s.sequence=w.first+i; s.tick24=raw.tick;
            for(int axis=0;axis<3;++axis) {
                s.gyro_raw[axis]=raw.gyro[axis]; s.accel_raw[axis]=raw.accel[axis];
                s.gyro_rad_s[axis]=float(raw.gyro[axis]*gyroScale);
                s.specific_force_m_s2[axis]=float(raw.accel[axis]*accelScale);
            }
            if(!fitted) {
                s.flags=warm ? CXWL_IMU_NO_FIT : CXWL_IMU_TIME_WARMUP;
                if(gap) s.flags|=CXWL_IMU_CLOCK_RESET;
                continue;
            }
            int good=0;
            for(int j=-2;j<=2;++j) {
                if(!j)continue;
                int k=int(i)+j;
                const auto &other=k<0 ? window[45].samples[k+24]
                    : (k>=24 ? next->samples[k-24] : w.samples[k]);
                if(abs(delta24(other.tick,raw.tick)-24*j)<=3)++good;
            }
            if(good<3) s.flags=CXWL_IMU_TICK_REJECTED;
            else if(project(&clock,raw.tick,&s.timestamp_ns,&s.earliest_ns,&s.latest_ns))
                s.flags=CXWL_IMU_TIME_VALID|CXWL_IMU_INTERVAL_VALID;
            else s.flags=CXWL_IMU_NO_FIT;
        }
    }
public:
    bool push(const Wire &w,Packet &packet,bool joinRunningStream=false) {
        if(!w.first || w.first>std::numeric_limits<uint64_t>::max()-count || (w.first-1)%count
            || w.words<216 || w.words>=2048 || !w.done || w.done>w.lo || w.lo>=w.hi
            || w.timer>0xffffff || (w.flags&~3u))throw std::runtime_error("Invalid IMU1 batch");
        for(const auto &s:w.samples)if(s.tick>0xffffff)throw std::runtime_error("Invalid IMU tick");
        uint32_t flags=w.flags;
        uint64_t lost=joinRunningStream?0:w.first-1;
        const bool output=!window.empty();
        if(output) {
            const auto &prev=window.back();
            if(w.first<prev.first+count || w.done<=prev.done || w.epoch<prev.epoch)
                throw std::runtime_error("IMU stream moved backwards");
            lost=w.first-prev.first-count;
            if(w.epoch!=prev.epoch && !flags)flags|=CXWL_IMU_UNKNOWN_LOSS;
            convert(packet,(flags || lost)?nullptr:&w);
        }
        if(flags&CXWL_IMU_FIFO_RESTART)flags|=CXWL_IMU_UNKNOWN_LOSS;
        if(lost)flags|=CXWL_IMU_SOURCE_GAP;
        if(flags)window.clear();
        if(window.size()==47)window.pop_front();
        window.push_back(w);
        gap=flags; missing=lost;
        return output;
    }
};
} // namespace RvImu
