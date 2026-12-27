#pragma once
#include "RvImuDecoder.h"
#include "RvSyncReader.h"
#include "../sdk/windows/CameraTransport.h"
#include <QtCore/QElapsedTimer>
#include <QtCore/QTimer>
#include <functional>
#include <mutex>

namespace RvImu {
class Reader final : public QThread {
    DeviceService::Capture capture;
    const unsigned limit;
    mutable std::mutex mutex;
    std::deque<Packet> queue;
    std::deque<RvSync::Frame> groups;
    uint32_t dropped=0, intermediateDropped=0;
    CxwlDepthMotionStatus stats{};
    uint64_t startNs=0, startSeq=0;
    QString failure;
    void accept(const Wire &w, const Packet *packet) {
        std::lock_guard<std::mutex> lock(mutex);
        stats.state=CXWL_MOTION_RAW_READY;
        stats.samples_received+=count;
        stats.last_sequence=w.first+count-1;
        stats.imu_epoch=w.epoch;
        if(w.flags&CXWL_IMU_FIFO_RESTART)++stats.fifo_restarts;
        if(w.flags&CXWL_IMU_PIPE_GAP)++stats.pipe_gaps;
        if(!startNs || w.flags) { startNs=w.done; startSeq=w.first; stats.measured_hz=0; }
        else stats.measured_hz=double(w.first-startSeq)*1e9/double(w.done-startNs);
        if(!packet)return;
        stats.source_missing_samples+=packet->missing;
        for(const auto &sample:packet->samples)
            if(!(sample.flags&CXWL_IMU_TIME_VALID))++stats.invalid_time_samples;
        queue.push_back(*packet);
        if(queue.size()>limit) {
            const auto gap=queue.front().gap;
            const auto missing=queue.front().missing;
            queue.pop_front();
            queue.front().gap|=gap|CXWL_IMU_HOST_GAP;
            queue.front().missing+=count+missing;
            stats.host_dropped_samples+=count;
        }
        stats.queued_batches=uint32_t(queue.size());
        stats.queue_high_water=std::max(stats.queue_high_water,stats.queued_batches);
    }
    void run() override {
        using namespace DeviceService::Transport;
        try {
            if(capture.receipt["protocol"]=="SYN1") {
                // Keep the same depth time horizon at either RGB rate.
                const size_t imageLimit=capture.receipt["rgb_hz"]==30 ? 16u : 8u;
                RvSync::receive(capture,[this](const Wire &w,const Packet *p){accept(w,p);},
                    [this,imageLimit](RvSync::Frame f){
                        std::lock_guard<std::mutex> lock(mutex);
                        if(groups.size()>=imageLimit){
                            auto preview=std::find_if(groups.begin(),groups.end(),[](const auto &g){return g.previewOnly;});
                            if(preview!=groups.end()){groups.erase(preview);++intermediateDropped;}
                            else if(f.previewOnly){++intermediateDropped;return;}
                            else {groups.pop_front();++dropped;}
                        }
                        groups.push_back(std::move(f));
                    },[this]{return isInterruptionRequested();});
                return;
            }
            const auto &id=capture.identity;
            auto channel=openChannel(id.endpoint,id.instance,id.boot);
            if(isInterruptionRequested())return;
            const auto ack=exchange(channel,"DATA",capture.credential,
                {capture.generation.toLatin1(),capture.grant,"IMU"},4000)["body"].toObject();
            require(ack["version"].toInt()==1 && ack["batch_bytes"].toInt()==int(sizeof(Wire)),
                    QStringLiteral("IMU 通道格式不匹配"));
            auto &socket=*channel.socket;
            socket.setReadBufferSize(64*sizeof(Wire));
            Decoder decoder;
            QElapsedTimer last;
            last.start();
            while(!isInterruptionRequested()) {
                if(socket.bytesAvailable()<qint64(sizeof(Wire))) {
                    socket.waitForReadyRead(40);
                    if(socket.state()!=QAbstractSocket::ConnectedState || last.elapsed()>2000)
                        throw std::runtime_error("IMU channel closed or stalled");
                    continue;
                }
                Wire wire{};
                if(socket.read(reinterpret_cast<char*>(&wire),sizeof(wire))!=qint64(sizeof(wire)))
                    throw std::runtime_error("Short IMU batch");
                Packet packet{};
                const bool ready=decoder.push(wire,packet);
                accept(wire,ready?&packet:nullptr);
                last.restart();
            }
        } catch(const std::exception &e) {
            std::lock_guard<std::mutex> lock(mutex);
            failure=QString::fromUtf8(e.what());
            stats.state=CXWL_MOTION_FAULT;
        }
    }
public:
    Reader(const DeviceService::Capture &c, unsigned capacity, const CxwlDepthMotionStatus &initial)
        : capture(c), limit(capacity), stats(initial) {}
    ~Reader() override { requestInterruption(); wait(); }
    CxwlDepthMotionStatus snapshot() const {
        std::lock_guard<std::mutex> lock(mutex);
        return stats;
    }
    bool pop(Packet &packet,QString &error) {
        std::lock_guard<std::mutex> lock(mutex);
        error=failure;
        if(!error.isEmpty() || queue.empty())return false;
        packet=queue.front();queue.pop_front();
        stats.queued_batches=uint32_t(queue.size());
        stats.samples_dispatched+=count;
        return true;
    }
    bool popGroup(RvSync::Frame &f) {
        std::lock_guard<std::mutex> lock(mutex);
        if(groups.empty() || !failure.isEmpty())return false;
        f=std::move(groups.front());groups.pop_front();
        f.dropped=dropped;f.intermediateDropped=intermediateDropped;return true;
    }
};

// Owned by the controller, accessed only from its event loop. A single timer
// bounds work even when the application stops pumping events for a while.
class Stream {
    std::unique_ptr<Reader> reader;
    CxwlDepthMotionStatus last{};
    unsigned capacity=64;
    unsigned maxHz=1000;
    CxwlDepthImuRateLimiter rate{};
    uint32_t pendingFlags=0;
    uint64_t pendingMissing=0;
    QByteArray generation;
public:
    QTimer timer;
    std::function<void(const CxwlDepthImuBatch&)> deliver;
    std::function<void(const RvSync::Frame&,const QByteArray&)> deliverGroup;
    int syncRgbHz() const {
        return last.profile==CXWL_MOTION_SYNC_RGB30 ? 30 : last.profile==CXWL_MOTION_SYNC ? 15 : 0;
    }
    bool synchronized() const {return syncRgbHz()!=0;}
    bool enabled() const {return last.profile==CXWL_MOTION_IMU || synchronized();}
    CxwlDepthMotionStatus status() const {return reader?reader->snapshot():last;}
    void configure(uint32_t profile,uint32_t batches,uint32_t hz=1000) {
        capacity=batches?batches:64;
        maxHz=hz;rate={};pendingFlags=0;pendingMissing=0;
        last={}; last.size=sizeof(last); last.profile=profile;
    }
    void prepare() {
        end();
        configure(last.profile,capacity,maxHz);
        if(enabled())last.state=CXWL_MOTION_STARTING;
    }
    void begin(const DeviceService::Capture &capture,quint64 epoch) {
        if(!enabled())return;
        last.session_epoch=epoch;
        last.state=CXWL_MOTION_STARTING;
        generation=capture.generation.toLatin1();
        reader=std::make_unique<Reader>(capture,capacity,last);
        reader->start();
        timer.setTimerType(Qt::PreciseTimer);
        timer.start(5);
    }
    void end(bool fault=false) {
        timer.stop();
        if(reader) {
            reader->requestInterruption(); reader->wait();
            last=reader->snapshot();reader.reset();
            last.discarded_on_stop=last.samples_received-last.samples_dispatched-last.host_dropped_samples;
            last.queued_batches=0;
        }
        if(enabled() && (fault || last.state==CXWL_MOTION_FAULT))last.state=CXWL_MOTION_FAULT;
        else last.state=CXWL_MOTION_IDLE;
    }
    QString dispatch(quint64 epoch) {
        QElapsedTimer budget;budget.start();
        for(int i=0;reader && i<4 && budget.elapsed()<3;++i) {
            if(last.session_epoch!=epoch)break;
            Packet p;QString error;
            if(!reader->pop(p,error)){if(!error.isEmpty())return error;break;}
            CxwlDepthImuBatch batch{sizeof(CxwlDepthImuBatch),count,epoch,generation.constData(),
                p.epoch,p.gap,p.first,p.missing,p.done,p.samples.data()};
            if(synchronized() && maxHz) {
                pendingFlags|=p.gap;pendingMissing+=p.missing;
                uint32_t kept=0;
                for(uint32_t j=0;j<count;++j)
                    if(CxwlDepth_SelectImuSample(&rate,&batch,j,maxHz)==1)
                        p.samples[kept++]=p.samples[j];
                if(!kept)continue;
                batch.count=kept;batch.first_sequence=p.samples.front().sequence;
                batch.discontinuity=pendingFlags;batch.known_missing_before=pendingMissing;
                pendingFlags=0;pendingMissing=0;
            }
            if(deliver)deliver(batch);
        }
        RvSync::Frame f;
        if(reader && last.session_epoch==epoch && deliverGroup && reader->popGroup(f))
            deliverGroup(f,generation);
        return {};
    }
};
} // namespace RvImu
