#pragma once

#include "Registration.h"
#include <DepthSdk.hpp>
#include <QByteArray>
#include <QElapsedTimer>
#include <QList>
#include <deque>

struct ImagePair {
    QImage rgb, tofPreview;
    QList<QPointF> pixels;
    quint64 rgbSequence, tofSequence;
    int mountDegrees;
    bool canProject;
};

QImage overlayImage(const ImagePair &pair);

class Capture {
public:
    explicit Capture(const Calibration &calibration, const QByteArray &productSn = {});
    void start();
    void close();
    QString error() const;
    std::optional<ImagePair> latestPair() const;

private:
    struct Video { QImage image; qint64 arrival; quint64 sequence; };
    struct Depth {
        QImage preview;
        QList<QPointF> pixels;
        qint64 arrival;
        quint64 sequence;
        int mountDegrees;
        bool canProject;
    };

    static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthFrameEx *packet);
    static void CXWL_DEPTH_CALL event(void *user, uint32_t event);
    void readFrame(const CxwlDepthFrameEx &packet);
    void clearFrames();

    Calibration calibration_;
    QElapsedTimer clock_;
    std::deque<Video> videos_;
    std::optional<Depth> depth_;
    quint64 epoch_ = 0;
    QByteArray device_, generation_;
    QString error_;
    bool closing_ = false;
    QByteArray productSn_;
    std::optional<cxwl::Manager> manager_;
    std::optional<cxwl::Session> session_;
};
