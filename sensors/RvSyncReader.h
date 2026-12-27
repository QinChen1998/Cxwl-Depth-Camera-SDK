#pragma once
#include "RvHdVideoStream.h"
#include "RvSyncProtocol.h"
#include "../sdk/windows/CameraTransport.h"
#include <QtCore/QElapsedTimer>
#include <QtCore/QScopeGuard>
#include <map>

namespace RvSync {
struct Frame {
    bool previewOnly=false;
    Meta meta{};
    QImage image;
    QByteArray range,points,snr,valid;
    unsigned rejected=0, dropped=0, intermediateDropped=0;
    int sensorFov=-1, periodMs=0, iterations=0, threshold=0;
};

// This channel carries complete Annex B access units. Preserve their PTS even
// when the decoder delays a picture. Never substitute the last available RGB.
class Decoder {
    RvHdVideoStream::Api api;
    AVCodecContext *codec=nullptr;
    AVFrame *frame=nullptr;
    AVPacket *packet=nullptr;
    SwsContext *scale=nullptr;
    std::map<int64_t,uint32_t> sequences;
public:
    Decoder()=default;
    Decoder(const Decoder&)=delete;
    ~Decoder() {
        if(scale)api.sws_freeContext(scale);
        if(packet)api.av_packet_free(&packet);
        if(frame)api.av_frame_free(&frame);
        if(codec)api.avcodec_free_context(&codec);
    }
    void open(){
        const auto *hevc=api.avcodec_find_decoder(AV_CODEC_ID_HEVC);
        check(hevc,"Missing HEVC decoder");
        codec=api.avcodec_alloc_context3(hevc);
        packet=api.av_packet_alloc();frame=api.av_frame_alloc();
        check(codec && frame && packet,"HEVC allocation failed");
#if defined(Q_PROCESSOR_ARM_64)
        // Keep the decoder pipeline shorter than either pending queue.
        // The delayed output is matched by its own PTS, never by input order.
        codec->thread_count=5;
        codec->thread_type=FF_THREAD_FRAME;
#else
        codec->thread_count=1;
#endif
        check(!api.avcodec_open2(codec,hevc,nullptr),"HEVC decoder open failed");
    }
    template<class F> void feed(const Video &h,const char *payload,F decoded) {
        check(h.pts<=INT64_MAX && !payload[0] && !payload[1] &&
              (payload[2]==1 || (!payload[2] && payload[3]==1)),"Invalid Annex B packet");
        QByteArray storage(payload,h.bytes);
        storage.append(QByteArray(AV_INPUT_BUFFER_PADDING_SIZE,0));
        packet->data=reinterpret_cast<uint8_t*>(storage.data());
        packet->size=int(h.bytes);packet->pts=int64_t(h.pts);
        check(sequences.emplace(packet->pts,h.sequence).second && sequences.size()<=16,"H.265 PTS discontinuity");
        const int rc=api.avcodec_send_packet(codec,packet);
        api.av_packet_unref(packet);
        check(rc==0,"Invalid phase H.265 access unit");
        for(;;){
            const int r=api.avcodec_receive_frame(codec,frame);
            if(r==AVERROR(EAGAIN))break;
            check(r==0 && frame->width==2304 && frame->height==1296 && !frame->decode_error_flags,
                  "Invalid phase video frame");
            const auto it=sequences.find(frame->pts);
            check(it!=sequences.end(),"Unknown decoded PTS");
            QImage rgb(2304,1296,QImage::Format_RGB888);
            check(!rgb.isNull(),"Phase RGB allocation failed");
            auto fmt=AVPixelFormat(frame->format);
            bool full=frame->color_range==AVCOL_RANGE_JPEG;
            if(fmt==AV_PIX_FMT_YUVJ420P){fmt=AV_PIX_FMT_YUV420P;full=true;}
            scale=api.sws_getCachedContext(scale,2304,1296,fmt,2304,1296,AV_PIX_FMT_RGB24,
                                           SWS_BILINEAR,nullptr,nullptr,nullptr);
            check(scale,"Phase RGB conversion unavailable");
            const int matrix=frame->colorspace==AVCOL_SPC_BT709?SWS_CS_ITU709:
                             frame->colorspace==AVCOL_SPC_BT2020_NCL?SWS_CS_BT2020:SWS_CS_ITU601;
            auto coefficients=api.sws_getCoefficients(matrix);
            check(api.sws_setColorspaceDetails(scale,coefficients,full,coefficients,1,0,1<<16,1<<16)>=0,
                  "Phase color conversion failed");
            uint8_t *dst[]={rgb.bits(),nullptr,nullptr,nullptr};
            int stride[]={int(rgb.bytesPerLine()),0,0,0};
            check(api.sws_scale(scale,frame->data,frame->linesize,0,1296,dst,stride)==1296,"Short RGB frame");
            decoded(uint64_t(frame->pts),it->second,std::move(rgb));
            sequences.erase(it);api.av_frame_unref(frame);
        }
    }
};

template<class Batches,class Groups,class Stop>
void receive(const DeviceService::Capture &c,Batches batches,Groups groups,Stop stop) {
    using namespace DeviceService::Transport;
    const int mode=c.receipt["candidate_mode"].toInt();
    const int cells=RvCaptureContract::columns(mode)*RvCaptureContract::rows(mode);
    auto connect=[&](const char *name){
        auto ch=openChannel(c.identity.endpoint,c.identity.instance,c.identity.boot);
        exchange(ch,"DATA",c.credential,{c.generation.toLatin1(),c.grant,name},4000);
        ch.socket->setReadBufferSize(2*1024*1024);
        return ch;
    };
    Decoder decoder;decoder.open();
    auto sync=connect("SYN1");
    if(stop())return;
    auto hevc=connect("H265");
    QByteArray wire,video;
    std::deque<RvImu::Wire> history;
    std::deque<Frame> pending;
    struct Picture {uint64_t pts; uint32_t seq; QImage rgb;};
    std::deque<Picture> pictures;
    RvImu::Decoder clock;
    Meta last{};
    Cadence cadence(c.receipt["rgb_hz"].toInt(15));
    uint32_t expected=0,rejected=0;
    uint64_t lastPts=0;
    QElapsedTimer dataTime,videoTime,locked;
    dataTime.start();videoTime.start();locked.start();
    // Match immediately on either channel. A single USB read can contain
    // more video packets than the bounded waiting queue can hold.
    auto matchPictures=[&] {
        while(!pictures.empty()){
            const auto &picture=pictures.front();
            if(cadence.takeIntermediate(picture.seq,pending.empty()?rejected:pending.front().rejected)){
                check(pending.empty() || pending.front().meta.rgb>picture.pts,"Intermediate RGB overlaps a match");
                Frame extra;extra.previewOnly=true;
                extra.meta.rgb=picture.pts;extra.meta.rgbId=picture.seq;
                extra.image=std::move(pictures.front().rgb);pictures.pop_front();
                groups(std::move(extra));
                continue;
            }
            if(pending.empty())break;
            auto &f=pending.front();
            if(pictures.front().pts<f.meta.rgb){pictures.pop_front();continue;}
            check(pictures.front().pts==f.meta.rgb && pictures.front().seq==f.meta.rgbId,"H.265 sequence/PTS mismatch");
            cadence.matched(f.meta,f.rejected);
            f.image=std::move(pictures.front().rgb);pictures.pop_front();
            groups(std::move(f));pending.pop_front();locked.restart();
        }
    };
    const size_t pictureLimit=c.receipt["rgb_hz"]==30 ? 16u : 8u;
    constexpr size_t pendingLimit=12;
    constexpr qsizetype bufferLimit=2*1024*1024;
    auto hasVideoPacket=[&] {
        if(video.size()<qsizetype(sizeof(Video)))return false;
        Video h;std::memcpy(&h,video.constData(),sizeof h);checkVideo(h);
        return video.size()>=qsizetype(sizeof h+h.bytes);
    };
    while(!stop()) {
        const bool decoding=hasVideoPacket();
        if(!decoding && !sync.socket->bytesAvailable() && !hevc.socket->bytesAvailable())sync.socket->waitForReadyRead(3);
        // Blocking QTcpSockets have no event dispatcher in this worker.
        if(!hevc.socket->bytesAvailable())hevc.socket->waitForReadyRead(decoding?0:1);
        if(!sync.socket->bytesAvailable())sync.socket->waitForReadyRead(0);
        check(sync.socket->state()==QAbstractSocket::ConnectedState && hevc.socket->state()==QAbstractSocket::ConnectedState,
              "Synchronized media channel closed");
        if(wire.size()<bufferLimit && sync.socket->bytesAvailable())
            wire+=sync.socket->read(std::min<qint64>(sync.socket->bytesAvailable(),bufferLimit-wire.size()));
        if(video.size()<bufferLimit && hevc.socket->bytesAvailable())
            video+=hevc.socket->read(std::min<qint64>(hevc.socket->bytesAvailable(),bufferLimit-video.size()));
        while(!stop() && wire.size()>=qsizetype(sizeof(Header))){
            Header h;std::memcpy(&h,wire.constData(),sizeof h);
            checkHeader(h,mode);
            if(wire.size()<qsizetype(sizeof h+h.bytes))break;
            // USB can deliver both channels in bursts. Decode the waiting
            // video before consuming a thirteenth depth match. Leave that
            // complete record on the wire, including its sequence number.
            if((h.kind&255)==2 && pending.size()==pendingLimit)break;
            check(h.index==expected+1,"SYN1 sequence gap");expected=h.index;
            const char *p=wire.constData()+sizeof(h);
            dataTime.restart();
            if((h.kind&255)==1){
                RvImu::Wire w;std::memcpy(&w,p,sizeof w);
                RvImu::Packet packet;
                const bool ready=clock.push(w,packet,true);
                batches(w,ready?&packet:nullptr);
                if(w.flags)history.clear();
                history.push_back(w);
                if(history.size()>128)history.pop_front();
            } else if((h.kind&255)==3) {
                ++rejected;
            } else {
                Frame f;
                std::memcpy(&f.meta,p,sizeof(Meta));
                const auto &m=f.meta;
                checkFrame(m,last);
                auto batch=std::find_if(history.rbegin(),history.rend(),[&](const auto& b){
                    return m.sample>=b.first && m.sample-b.first<RvImu::count && m.epoch==b.epoch;
                });
                check(batch!=history.rend() && !std::memcmp(&batch->samples[m.sample-batch->first],&m.axes,sizeof(m.axes)),
                      "Unverified IMU sample in synchronized group");
                last=m;f.rejected=rejected;f.sensorFov=c.receipt["sensor_fov"].toInt(-1);
                f.periodMs=c.receipt["period_ms"].toInt();
                f.iterations=c.receipt["iterations"].toInt();
                f.threshold=c.receipt["threshold"].toInt();
                f.range.resize(4*cells);f.points.resize(12*cells);f.snr.resize(cells);f.valid.resize(cells);
                for(int i=0;i<cells;++i){
                    Cell cell;std::memcpy(&cell,p+sizeof(Meta)+sizeof(Cell)*i,sizeof cell);checkCell(cell);
                    const float d=cell.valid?cell.range*0.00025f:0;
                    std::memcpy(f.range.data()+4*i,&d,4);
                    std::memcpy(f.points.data()+12*i,&cell.x,12);
                    f.snr[i]=char(cell.snr);f.valid[i]=char(cell.valid);
                }
                pending.push_back(std::move(f));
                matchPictures();
            }
            wire.remove(0,qsizetype(sizeof h+h.bytes));
        }
        // Give the IMU and depth channel a turn during a decode backlog.
        for(int n=0;n<3 && !stop() && hasVideoPacket();++n){
#if defined(Q_PROCESSOR_ARM_64)
            if(!cadence.started() && !pending.empty()){
                const size_t skip=prerollOffset(video.constData(),size_t(video.size()),pending.front().meta.rgb);
                if(skip)video.remove(0,qsizetype(skip));
            }
#endif
            Video h;std::memcpy(&h,video.constData(),sizeof h);
            decoder.feed(h,video.constData()+sizeof h,[&](uint64_t pts,uint32_t seq,QImage image){
                check(pts>lastPts,"Phase PTS moved backwards");lastPts=pts;
                pictures.push_back({pts,seq,std::move(image)});
                matchPictures();
                if(pictures.size()>pictureLimit)pictures.pop_front();
            });
            video.remove(0,qsizetype(sizeof h+h.bytes));videoTime.restart();
        }
        check(dataTime.elapsed()<4000 && videoTime.elapsed()<5000 && locked.elapsed()<20000,"Phase lock or stream timed out");
    }
}
} // namespace RvSync
