#include "../sensors/RvImuDecoder.h"
#include "../sensors/RvSyncProtocol.h"
#include <cassert>
#include <cmath>
#include <string>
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
static void synchronizedFrames() {
    using namespace RvSync;
    auto reject=[](auto test) {
        try { test(); assert(false); } catch (const std::runtime_error &) {}
    };
    for (auto mode:{24,25,30,31,32,33}) {
        const auto cells=RvCaptureContract::columns(mode)*RvCaptureContract::rows(mode);
        Header h{0x314e5953,profile(mode)*256+2,uint32_t(sizeof(Meta)+cells*sizeof(Cell)),1};
        checkHeader(h,mode);
        --h.bytes;
        reject([&]{checkHeader(h,mode);});
        h.kind=profile(mode)*256+1; h.bytes=sizeof(Wire);
        checkHeader(h,mode);
        h.kind^=256;
        reject([&]{checkHeader(h,mode);});
    }
    Meta m{};
    m.sof0=1;m.sof=m.rgb=8000000;m.imu=8200000;m.center=7900000;
    m.span=300000;m.bound=410000;m.publish=10000000;m.seq=11;m.sample=9;m.streak=15;
    checkFrame(m,{});
    reject([]{Cadence invalid(24);});
    for (uint32_t id : {901u,902u}) {
        Meta p=m;p.rgbId=id;
        Cadence both(30),single(15);
        assert(!both.started() && !both.takeIntermediate(id,0));
        both.matched(p,0);single.matched(p,0);
        assert(both.started() && single.started());
        assert(!single.takeIntermediate(id+1,0));
        assert(!both.takeIntermediate(id+2,0));
        auto missing=both;
        assert(both.takeIntermediate(id+1,0) && !both.takeIntermediate(id+1,0));
        ++p.seq;++p.rgbId;
        single.matched(p,0);
        reject([&]{both.matched(p,0);});
        ++p.rgbId;
        reject([&]{missing.matched(p,0);});
        both.matched(p,0);
        assert(!both.takeIntermediate(id+3,1));
        p.rgbId+=11;p.seq+=5;
        both.matched(p,1);
        assert(both.takeIntermediate(p.rgbId+1,1));
    }
    reject([&]{checkFrame(m,m);});
    for (int i=0;i<6;++i) {
        auto bad=m;
        if (i==0) --bad.span;
        if (i==1) bad.bound=5000000;
        if (i==2) --bad.streak;
        if (i==3) bad.sof-=1000000;
        if (i==4) bad.reason=1;
        if (i==5) {bad.imu=9000000;bad.span=bad.bound=1100000;}
        reject([&]{checkFrame(bad,{});});
    }
    Cell c{4000,10,1,0,0,1};
    checkCell(c);
    c.z=0.9f;reject([&]{checkCell(c);});
    c.z=NAN;reject([&]{checkCell(c);});
    Video v{0x35363248,1,sizeof(Video),6000,1,1};
    checkVideo(v);
    v.bytes=0xffffffff;reject([&]{checkVideo(v);});
    auto nal=[](unsigned type) {
        return std::string({0,0,1,char(type*2),1,42});
    };
    auto packet=[](unsigned seq,const std::string &payload) {
        Video h{0x35363248,1,sizeof(Video),uint32_t(payload.size()),seq,seq*100ull};
        return std::string(reinterpret_cast<const char*>(&h),sizeof h)+payload;
    };
    const auto parameters=nal(32)+nal(33)+nal(34);
    const auto prefix=packet(1,nal(1))+packet(2,nal(32)+nal(34)+nal(19))+packet(3,parameters+nal(1));
    const auto a=packet(4,parameters+nal(19));
    const auto b=packet(5,'\0'+parameters+nal(20));
    const auto queued=prefix+a+b;
    assert(!prerollOffset(queued.data(),queued.size(),399));
    assert(prerollOffset(queued.data(),queued.size(),400)==prefix.size());
    assert(prerollOffset(queued.data(),queued.size()-1,500)==prefix.size());
    assert(prerollOffset(queued.data(),queued.size(),500)==prefix.size()+a.size());
    assert(!prerollOffset(queued.data(),sizeof(Video)-1,500));
    const auto invalid=prefix+std::string(sizeof(Video),0);
    reject([&]{prerollOffset(invalid.data(),invalid.size(),500);});
}
int main() {
    synchronizedFrames();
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
