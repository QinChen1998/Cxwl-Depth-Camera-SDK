#include "../sensors/RvImuDecoder.h"
#include <cassert>
#include <cmath>
using namespace RvImu;
static Wire sample(unsigned n) {
    Wire b{};
    b.first=uint64_t(n)*24+1; b.words=216;
    b.done=30000000000ull+n*14400000ull; b.lo=b.done+1000; b.hi=b.lo+100000;
    b.timer=(0xffc000u+n*576)&0xffffff;
    for(unsigned i=0;i<24;++i) {
        b.samples[i].tick=(b.timer-(24-i)*24)&0xffffff;
        b.samples[i].gyro[1]=-100; b.samples[i].accel[2]=16384;
    }
    return b;
}
int main() {
    Decoder d;
    Packet p{};
    assert(!d.push(sample(0),p));
    for(unsigned n=1;n<47;++n) {
        p={};
        assert(d.push(sample(n),p));
        assert(p.samples.front().flags==CXWL_IMU_TIME_WARMUP);
    }
    p={};
    assert(d.push(sample(47),p));
    for(const auto &s:p.samples) {
        assert(s.flags==3 && s.earliest_ns<=s.timestamp_ns && s.timestamp_ns<=s.latest_ns);
        assert(s.gyro_raw[1]==-100 && s.accel_raw[2]==16384);
        assert(std::abs(s.gyro_rad_s[1]+100*gyroScale)<1.e-6);
        assert(std::abs(s.specific_force_m_s2[2]-16384*accelScale)<1.e-6);
    }
    auto bad=sample(48);
    bad.samples[5].tick+=500;
    assert(d.push(bad,p));
    p={};
    assert(d.push(sample(49),p) && p.samples[5].flags==CXWL_IMU_TICK_REJECTED);
    auto gap=sample(52);gap.flags=3;gap.epoch=1;
    assert(d.push(gap,p));
    auto after=sample(53);after.epoch=1;
    p={};
    assert(d.push(after,p) && p.missing==48 && p.gap==(1u|2u|8u|16u));
    assert(p.samples[0].flags==(CXWL_IMU_CLOCK_RESET|CXWL_IMU_TIME_WARMUP));
    for(int kind=0;kind<4;++kind) {
        auto invalid=sample(54);
        invalid.epoch=1;
        if(kind==0)invalid.first=after.first;
        if(kind==1)invalid.hi=invalid.lo;
        if(kind==2)invalid.samples[5].tick=0x1000000;
        if(kind==3)invalid.flags=4;
        try {d.push(invalid,p);assert(false);}catch(const std::runtime_error&){}
    }
}
