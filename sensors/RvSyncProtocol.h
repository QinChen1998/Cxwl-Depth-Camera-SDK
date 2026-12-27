#pragma once
#include "RvImuDecoder.h"
#include "../tools/rv_capture/Contract.h"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <stdexcept>

// The whole record is tied to the authenticated service generation. The two
// TCP channels carry independent length-delimited streams, never arrival-time pairs.
namespace RvSync {
struct Header { uint32_t magic, kind, bytes, index; };
struct Video { uint32_t magic; uint16_t version, size; uint32_t bytes, sequence; uint64_t pts; };
struct Meta {
    uint64_t rgb, center, publish, imu, sample, sof0, sof, span, bound;
    uint32_t rgbId, seq, frame, epoch, warning, reason, streak, drops;
    RvImu::Raw axes;
};
struct Cell { uint16_t range; uint8_t snr, valid; float x,y,z; };
static_assert(sizeof(Header)==16 && sizeof(Video)==24 && sizeof(Meta)==120 && sizeof(Cell)==16);
inline uint64_t distance(uint64_t a,uint64_t b) {return a>b?a-b:b-a;}
inline void check(bool ok,const char *what){if(!ok)throw std::runtime_error(what);}
// Only the frame immediately after a verified 2:1 match can stand alone.
// Lock acquisition may start on either RGB parity. A rejected group breaks the run.
class Cadence {
    const bool dual;
    uint32_t lastRgb=0, lastTof=0, lastRejected=0;
    bool due=false;
public:
    explicit Cadence(int hz) : dual(hz==30) {check(dual || hz==15,"Invalid SYN1 RGB rate");}
    bool started() const { return lastTof!=0; }
    bool takeIntermediate(uint32_t rgbId,uint32_t rejected) {
        if(!due || rejected!=lastRejected || rgbId!=lastRgb+1)return false;
        due=false;
        return true;
    }
    void matched(const Meta &m,uint32_t rejected) {
        if(lastTof && m.seq==lastTof+1 && rejected==lastRejected)
            check(m.rgbId==lastRgb+(dual?2u:1u) && !due,"Unexpected RGB cadence for SYN1 match");
        lastRgb=m.rgbId;lastTof=m.seq;lastRejected=rejected;due=dual;
    }
};
inline uint32_t profile(int mode) {
    switch(mode) {
    case 24:return 0;
    case 25:return 2;
    case 30:return 64;
    case 31:return 194;
    case 32:return 384;
    case 33:return 450;
    default:throw std::invalid_argument("Unsupported phase mode");
    }
}
inline void checkHeader(const Header &h,int mode) {
    unsigned kind=h.kind&255;
    const auto cells=RvCaptureContract::columns(mode)*RvCaptureContract::rows(mode);
    check(h.magic==0x314e5953 && (h.kind>>8)==profile(mode) &&
        ((kind==1 && h.bytes==sizeof(RvImu::Wire)) || (kind==3 && h.bytes==sizeof(Meta)) ||
         (kind==2 && h.bytes==sizeof(Meta)+cells*sizeof(Cell))),"Unexpected SYN1 header");
}
inline void checkVideo(const Video &h) {
    check(h.magic==0x35363248 && h.version==1 && h.size==sizeof(Video) &&
          h.pts>0 && h.bytes>=5 && h.bytes<=1492992,"Invalid phase H.265 header");
}
// Only restart on an Annex B access unit with in-band VPS, SPS, PPS and IDR.
// The normal decoder still validates the bitstream and returns the actual PTS.
inline bool independentPicture(const char *data,size_t bytes) {
    const auto *p=reinterpret_cast<const unsigned char *>(data);
    unsigned parameters=0;
    for(size_t i=2;i+3<bytes;++i){
        if(p[i]!=1 || p[i-1] || p[i-2])continue;
        const unsigned type=(p[i+1]>>1)&63;
        if((p[i+1]&128) || !(p[i+2]&7))return false;
        if(type<32)return (type==19 || type==20) && parameters==7;
        if(type<=34)parameters|=1u<<(type-32);
        i+=2;
    }
    return false;
}
// Scan only complete packets already in the bounded video buffer. Never skip
// the first requested picture or infer a match from packet arrival order.
inline size_t prerollOffset(const char *data,size_t bytes,uint64_t target) {
    size_t best=0;
    for(size_t offset=0;bytes-offset>=sizeof(Video);){
        Video h;
        std::memcpy(&h,data+offset,sizeof h);
        checkVideo(h);
        const size_t length=sizeof h+h.bytes;
        if(length>bytes-offset || h.pts>target)break;
        if(offset && independentPicture(data+offset+sizeof h,h.bytes))best=offset;
        if(h.pts==target)break;
        offset+=length;
    }
    return best;
}
inline void checkFrame(const Meta &m,const Meta &previous) {
    const uint64_t span=std::max({m.rgb,m.center,m.imu})-std::min({m.rgb,m.center,m.imu});
    check(m.sof0 && m.sof>=m.sof0 && m.rgb && m.center && m.imu && m.publish>=m.center &&
          m.sample && m.seq && !m.reason && m.streak>=15 && m.axes.tick<=0xffffff &&
          distance(m.sof,m.rgb)<1000000 && distance(m.rgb,m.imu)<1000000 &&
          m.span==span && m.bound>=span && m.bound<5000000 && !m.drops &&
          m.rgb>previous.rgb && m.center>previous.center && m.imu>previous.imu &&
          m.sample>previous.sample && m.seq>previous.seq,"Invalid phase match");
}
inline void checkCell(const Cell &c) {
    const bool measured=c.valid && c.range;
    const double radius=double(c.range)*0.00025;
    check(c.valid<=1 && std::isfinite(c.x) && std::isfinite(c.y) && std::isfinite(c.z) &&
          (measured ? c.z>0 && std::abs(std::sqrt(double(c.x)*c.x+double(c.y)*c.y+double(c.z)*c.z)-radius)<0.00001 :
            c.x==0 && c.y==0 && c.z==0),"SYN1 cell and board point disagree");
}
inline CxwlDepthImuSample measurement(const Meta &m) {
    CxwlDepthImuSample s{};
    s.sequence=m.sample;s.timestamp_ns=m.imu;s.flags=CXWL_IMU_TIME_VALID;s.tick24=m.axes.tick;
    for(int i=0;i<3;++i){
        s.gyro_raw[i]=m.axes.gyro[i];s.accel_raw[i]=m.axes.accel[i];
        s.gyro_rad_s[i]=float(s.gyro_raw[i]*RvImu::gyroScale);
        s.specific_force_m_s2[i]=float(s.accel_raw[i]*RvImu::accelScale);
    }
    return s;
}
} // namespace RvSync
