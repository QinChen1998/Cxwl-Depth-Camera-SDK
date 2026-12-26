#include "Capture.h"
#include "SampleSupport.h"
#include <QColor>
#include <QEventLoop>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPainter>
#include <QTimer>
#include <algorithm>
#include <cmath>
#include <cstring>

namespace {
bool layout(const CxwlDepthImage &image, unsigned format, unsigned w, unsigned h, unsigned bytes)
{
    return image.width == w && image.height == h && sample_image(&image, format, bytes);
}

const uchar *row(const CxwlDepthImage &image, unsigned y)
{
    return static_cast<const uchar *>(image.data) + size_t(y) * image.row_stride_bytes;
}
}

Capture::Capture(const Calibration &calibration, const QByteArray &productSn)
    : calibration_(calibration), productSn_(productSn)
{
    clock_.start();
}

void Capture::start()
{
    auto options = cxwl::initialized<CxwlDepthConnectOptions>();
    options.abi_version = CXWL_DEPTH_ABI_VERSION;
    options.mode = CXWL_DEPTH_BOARD;
    options.target = CXWL_DEPTH_TARGET_SAVED;
    options.policy = CXWL_DEPTH_CONNECT_SAVED_ONLY;
    try {
        if (!productSn_.isEmpty()) {
            manager_.emplace();
            const auto devices = cxwl::attached_devices(manager_->get());
            char token[33];
            if (!sample_scan_id(devices.c_str(), token)) throw std::runtime_error("Missing scan ID");
            session_.emplace(manager_->get(), productSn_.constData(), token, options.mode, nullptr, nullptr, nullptr);
        } else {
            options.device_store_utf8 = sample_store();
            session_.emplace(options);
        }
        cxwl::check(CxwlDepth_SubscribeEx(session_->get(), receive, event, this), session_->get());
    } catch (const std::exception &e) {
        error_ = QString::fromUtf8(e.what());
    }
}

void Capture::close()
{
    closing_ = true;
    // Qt 宿主在所有者线程派发事件，等 SDK 确认停采后再销毁回调上下文。
    while (session_ && !session_->try_close()) {
        QEventLoop wait;
        QTimer::singleShot(20, &wait, &QEventLoop::quit);
        wait.exec();
    }
    session_.reset();
    manager_.reset();
}

QString Capture::error() const
{
    if (!session_ || !error_.isEmpty()) return error_;
    auto state = cxwl::initialized<CxwlDepthSessionStatus>();
    if (CxwlDepth_GetSessionStatus(session_->get(), &state) == CXWL_DEPTH_OK &&
        state.state == CXWL_DEPTH_STATE_ERROR)
        return QStringLiteral("SDK error %1").arg(state.error_category);
    return {};
}

void Capture::clearFrames()
{
    videos_.clear();
    depth_.reset();
}

void CXWL_DEPTH_CALL Capture::event(void *user, uint32_t type)
{
    if (type == CXWL_DEPTH_EVENT_DEPTH_CLEARED || type == CXWL_DEPTH_EVENT_VIDEO_CLEARED)
        static_cast<Capture *>(user)->clearFrames();
}

void CXWL_DEPTH_CALL Capture::receive(void *user, const CxwlDepthFrameEx *packet)
{
    auto &self = *static_cast<Capture *>(user);
    if (self.closing_ || !self.error_.isEmpty()) return;
    try {
        self.readFrame(*packet);
    } catch (const std::exception &e) {
        self.error_ = QString::fromUtf8(e.what());
    } catch (...) {
        self.error_ = QStringLiteral("Cannot read SDK frame");
    }
}

void Capture::readFrame(const CxwlDepthFrameEx &packet)
{
    const auto &f = packet.frame;
    const QByteArray device(f.device_id_utf8), generation(f.capture_generation_utf8);
    if (device != device_ || f.session_epoch != epoch_ || generation != generation_) {
        clearFrames();
        device_ = device;
        epoch_ = f.session_epoch;
        generation_ = generation;
    }
    if (f.mode != CXWL_DEPTH_BOARD) return;
    const auto now = clock_.elapsed();
    if (f.stream == CXWL_DEPTH_STREAM_VIDEO) {
        if (!layout(f.image, CXWL_DEPTH_PIXEL_RGB8, 2304, 1296, 3))
            throw std::runtime_error("Expected 2304x1296 RGB8 video");
        QImage borrowed(row(f.image, 0), 2304, 1296, f.image.row_stride_bytes, QImage::Format_RGB888);
        videos_.push_back({borrowed.copy(), now, f.sequence});
        if (videos_.size() > 6) videos_.pop_front();
        return;
    }
    if (f.stream != CXWL_DEPTH_STREAM_DEPTH) return;
    if (!layout(f.image, CXWL_DEPTH_PIXEL_F32_LE, 48, 32, 4))
        throw std::runtime_error("Expected 48x32 radial depth");

    auto cloud = cxwl::initialized<CxwlDepthFrame>();
    const auto result = CxwlDepth_GetFramePointCloud(&f, &cloud);
    if (result == CXWL_DEPTH_UNAVAILABLE) return;
    cxwl::check(result, session_->get());
    if (cloud.coordinate != CXWL_DEPTH_COORDINATE_SENSOR_XYZ || cloud.sequence != f.sequence ||
        cloud.timestamp_ns != f.timestamp_ns || cloud.session_epoch != f.session_epoch ||
        !layout(cloud.image, CXWL_DEPTH_PIXEL_XYZ_F32_LE, 48, 32, 12))
        throw std::runtime_error("Expected XYZ from the same depth frame");
    const auto &mask = packet.valid_mask;
    if (mask.data && !layout(mask, CXWL_DEPTH_PIXEL_U8, 48, 32, 1))
        throw std::runtime_error("Invalid depth mask layout");

    const auto metadata = QJsonDocument::fromJson(QByteArray(f.metadata_json_utf8)).object();
    const int degrees = metadata.value("tof_mount_degrees").toInt(CXWL_TOF_MOUNT_UNKNOWN);
    const bool canProject = metadata.value("tof_index") == 0 && compatibleMount(calibration_, degrees);
    Depth next{QImage(48, 32, QImage::Format_RGB32), {}, now, f.sequence, degrees, canProject};
    next.preview.fill(Qt::black);
    next.pixels.reserve(48 * 32);
    for (unsigned y = 0; y < 32; ++y) {
        for (unsigned x = 0; x < 48; ++x) {
            if (mask.data && !row(mask, y)[x]) continue;
            float range;
            std::memcpy(&range, row(f.image, y) + x * sizeof(range), sizeof(range));
            if (!(range > 0) || !std::isfinite(range)) continue;
            const float hue = 0.69f * std::clamp((range - 0.25f) / 1.75f, 0.f, 1.f);
            next.preview.setPixelColor(int(x), int(y), QColor::fromHsvF(hue, .88f, .94f));
            if (!canProject) continue;
            CxwlDepthPoint point;
            std::memcpy(&point, row(cloud.image, y) + x * sizeof(point), sizeof(point));
            if (auto pixel = projectToRgb(point, calibration_)) next.pixels.append(*pixel);
        }
    }
    next.preview = orientTofPreview(next.preview, degrees, canProject && calibration_.modelToSdk[0][0] < 0);
    depth_ = std::move(next);
}

std::optional<ImagePair> Capture::latestPair() const
{
    if (!depth_ || videos_.empty()) return {};
    const auto now = clock_.elapsed();
    if (now - depth_->arrival > 650 || now - videos_.back().arrival > 650) return {};
    auto skew = [&](const Video &v) { return std::abs(v.arrival - depth_->arrival); };
    const auto &v = *std::min_element(videos_.begin(), videos_.end(),
        [&](const Video &a, const Video &b) { return skew(a) < skew(b); });
    if (skew(v) > 120) return {};
    return ImagePair{v.image, depth_->preview, depth_->pixels, v.sequence, depth_->sequence,
                     depth_->mountDegrees, depth_->canProject};
}

QImage overlayImage(const ImagePair &pair)
{
    QImage rgb = pair.rgb.copy();
    QPainter painter(&rgb);
    painter.setPen(QPen(QColor(55, 255, 138), 9, Qt::SolidLine, Qt::RoundCap));
    painter.drawPoints(pair.pixels.constData(), int(pair.pixels.size()));
    return rgb;
}
