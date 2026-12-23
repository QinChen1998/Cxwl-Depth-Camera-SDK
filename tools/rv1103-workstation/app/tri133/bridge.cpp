// Isolate blocking Winsock reads from Tk. stdout is a binary pipe, never a log.
#define NOMINMAX
#include "example/reader.hpp"
#include "example/h265_reader.hpp"
#include <io.h>
#include <fcntl.h>
#include <charconv>
#include <cstdio>
#include <memory>
#include <algorithm>
static_assert(sizeof(Header)==16 && sizeof(Meta)==120 && sizeof(Image)==132408 && sizeof(Batch)==432);
using namespace tri;
static unsigned number(const char* s, unsigned limit) {
    unsigned v{};
    auto end=s+strlen(s);
    auto result=std::from_chars(s,end,v);
    if(result.ec!=std::errc{} || result.ptr!=end || v>limit) throw std::invalid_argument("invalid setting");
    return v;
}
static void send_bytes(const void* ptr,size_t n) {
    if(fwrite(ptr,1,n,stdout)!=n) throw std::runtime_error("host pipe closed");
}
int main(int argc,char **argv) {
    try {
        if(argc==3 && !strcmp(argv[1],"--video")) {
            _setmode(_fileno(stdout),_O_BINARY);
            HevcReader video(static_cast<uint16_t>(number(argv[2],65535)));
            uint64_t last=0;
            while(video.next()) {
                if(video.header.rgb_ns<=last) throw std::runtime_error("invalid HEVC PTS order");
                last=video.header.rgb_ns;
                send_bytes(&video.header,sizeof video.header);
                send_bytes(video.annex_b.data(),video.annex_b.size());
                if(fflush(stdout)) throw std::runtime_error("video pipe closed");
            }
            return 0;
        }
        if(argc!=10) throw std::invalid_argument("port(0=config) hz high imu iq frames take_camera h265 sync");
        auto port=number(argv[1],65535), hz=number(argv[2],30);
        auto accuracy=Accuracy(number(argv[3],1));
        Config c=hz==30?Config::preview30(accuracy):Config{};
        c.hz=hz;
        c.accuracy=accuracy;
        c.imu=number(argv[4],1)?Imu::I2C:Imu::Off;
        c.iq=IQ(number(argv[5],2));
        const bool continuous=!strcmp(argv[6],"live");
        if(!continuous) c.frames=number(argv[6],400000);
        c.take_camera=number(argv[7],1)!=0;
        c.h265=number(argv[8],1)!=0;
        c.sync=Sync(number(argv[9],2));
        if(hz==30 && c.sync==Sync::Phase) throw std::invalid_argument("30 Hz is preview only");
        c.validate();
        if(!port) {
            auto args=c.arguments();
            if(continuous) {
                const auto limit=" --frames "+std::to_string(c.frames);
                args.erase(args.find(limit),limit.size());
                args="--continuous "+args;
            }
            printf("%u %u %u %u %u %s\n",c.profile(),c.mode(),c.rows(),c.columns(),c.period(),args.c_str());
            return 0;
        }
        _setmode(_fileno(stdout),_O_BINARY);
        auto r=std::make_unique<Reader>(static_cast<unsigned short>(port));
        bool seen=false;
        unsigned prev=0;
        for(;;) {
            bool more=r->next();
            const auto &h=r->h;
            if(r->config.profile()!=c.profile()) throw std::runtime_error("unexpected profile");
            if(seen && h.index!=prev+1) throw std::runtime_error("packet gap");
            seen=true; prev=h.index;
            if((h.kind==IMU && c.imu==Imu::Off) || (h.kind==FRAME && c.sync!=Sync::Phase) ||
               (h.kind==PREVIEW && c.sync==Sync::Phase)) throw std::runtime_error("unexpected packet type");
            if(h.kind==FRAME) {
                const auto& m=r->image.m;
                auto lo=std::min(m.rgb,m.center), hi=std::max(m.rgb,m.center);
                if(c.imu==Imu::I2C) {
                    if(!m.imu_seq || !m.imu) throw std::runtime_error("missing paired IMU");
                    lo=std::min(lo,m.imu);hi=std::max(hi,m.imu);
                }
                if(!lo || !m.sof0 || !m.sof || m.reason || m.streak<15 ||
                   m.span!=hi-lo || m.bound<m.span || m.bound>=5000000)
                    throw std::runtime_error("invalid FRAME gate");
            }
            send_bytes(&h,sizeof h);
            if(more) {
                if(h.kind==IMU) send_bytes(&r->batch,h.bytes);
                else send_bytes(&r->image,h.bytes);
            }
            if(fflush(stdout)) throw std::runtime_error("output failed");
            if(!more) break;
        }
        return 0;
    } catch(const std::exception &e) {
        fprintf(stderr,"%s\n",e.what());
        return 2;
    }
}
