#include "messages.hpp"
#include "SampleJson.h"
#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/msg/parameter_descriptor.hpp>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <exception>
#include <iostream>
#include <mutex>
#include <optional>
#include <string>
#include <thread>

namespace cxwl_ros {
// The SDK calls us on the session owner thread. A full-resolution DDS write
// must not block IMU dispatch or heartbeats. Only owned RGB pixels leave it.
class ColorWriter {
    using Output = rclcpp::Publisher<Image>::SharedPtr;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::deque<Image> queue_, spare_;
    std::thread worker_;
    bool closing_ = false;
    std::exception_ptr error_;

    void run(const Output &out) noexcept {
        try {
            std::unique_lock<std::mutex> lock(mutex_);
            for (;;) {
                cv_.wait(lock, [this] { return closing_ || !queue_.empty(); });
                if (queue_.empty()) break;
                auto msg = std::move(queue_.front());
                queue_.pop_front();
                lock.unlock();
                if (rclcpp::ok()) out->publish(msg);
                lock.lock();
                if (spare_.size() < 2) spare_.push_back(std::move(msg));
            }
        } catch (...) {
            std::lock_guard<std::mutex> lock(mutex_);
            error_ = std::current_exception();
        }
    }

    void join() {
        if (!worker_.joinable()) return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            closing_ = true;
        }
        cv_.notify_one();
        worker_.join();
    }
public:
    ~ColorWriter() { join(); }
    void finish() {
        join();
        if (error_) std::rethrow_exception(error_);
    }
    bool submit(const Output &out, const Header &h, const CxwlDepthImage &src) {
        if (!worker_.joinable()) worker_ = std::thread([this, out] { run(out); });
        std::unique_lock<std::mutex> lock(mutex_);
        if (error_) std::rethrow_exception(error_);
        const bool dropped = queue_.size() >= 6;
        Image msg;
        if (dropped) {
            msg = std::move(queue_.front());
            queue_.pop_front();
        } else if (!spare_.empty()) {
            msg = std::move(spare_.back());
            spare_.pop_back();
        }
        lock.unlock();
        check_plane(src, CXWL_DEPTH_PIXEL_RGB8, 3, src.width, src.height);
        if (msg.width != src.width || msg.height != src.height)
            msg = image(h, src.width, src.height, "rgb8", 3);
        msg.header = h;
        if (msg.step == src.row_stride_bytes)
            std::memcpy(msg.data.data(), src.data, msg.data.size());
        else for (uint32_t y = 0; y < src.height; ++y)
            std::memcpy(msg.data.data() + size_t(y) * msg.step, row(src, y), msg.step);
        lock.lock();
        queue_.push_back(std::move(msg));
        cv_.notify_one();
        return !dropped;
    }
};

class Camera : public rclcpp::Node {
    template<class T> using Publisher = typename rclcpp::Publisher<T>::SharedPtr;

    template<class T> T option(const std::string &name, const T &value) {
        rcl_interfaces::msg::ParameterDescriptor spec;
        spec.read_only = true;
        return declare_parameter<T>(name, value, spec);
    }

    static Header header(const std::string &frame_id, const rclcpp::Time &time) {
        Header h;
        h.frame_id = frame_id;
        h.stamp = time;
        return h;
    }

    static void CXWL_DEPTH_CALL on_frame(void *user, const CxwlDepthFrameEx *packet) noexcept {
        auto &self = *static_cast<Camera *>(user);
        try {
            if (self.streaming_ && !self.failure_ && rclcpp::ok()) self.publish_frame(*packet);
        } catch (...) {
            self.failure_ = std::current_exception();
        }
    }

    static void CXWL_DEPTH_CALL on_imu(void *user, const CxwlDepthImuBatch *batch) noexcept {
        auto &self = *static_cast<Camera *>(user);
        try {
            if (self.streaming_ && !self.failure_ && rclcpp::ok()) self.publish_imu(*batch);
        } catch (...) {
            self.failure_ = std::current_exception();
        }
    }

    void publish_color(const CxwlDepthFrame &f, const rclcpp::Time &stamp, uint64_t tof_sequence = 0) {
        if (!rgb_ || !color_rate_.accept(std::chrono::steady_clock::now())) return;
        auto h = header(color_frame_, stamp);
        if (rgb_->get_subscription_count()) {
            if (!synchronized_)
                rgb_->publish(copy_image(h, f.image, CXWL_DEPTH_PIXEL_RGB8, "rgb8", 3));
            else if (!color_writer_.submit(rgb_, h, f.image))
                RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 3000,
                                     "Color output queue full. Lower color_max_fps");
        }
        color_info_->publish(camera_info(h, f.image));
        auto info = timing(h, f);
        // Keep the six existing fields for independent and 1:1 captures.
        if (synchronized_ && rgb_hz_ == 30) info.data.push_back(tof_sequence);
        color_time_->publish(info);
    }

    void publish_frame(const CxwlDepthFrameEx &packet) {
        const auto &f = packet.frame;
        const auto &src = f.image;
        if (f.stream == CXWL_DEPTH_STREAM_VIDEO) {
            if (!synchronized_) publish_color(f, now());
            else if (rgb_hz_ == 30 && !CxwlDepth_SynchronizedColor(&packet) && imu_anchor_ &&
                     session_epoch_ == f.session_epoch && f.capture_generation_utf8 &&
                     generation_ == f.capture_generation_utf8 && f.clock_domain == CXWL_DEPTH_CLOCK_BOARD_MONOTONIC) {
                const auto ns = *imu_anchor_ + int64_t(f.timestamp_ns);
                if (ns >= 0) publish_color(f, rclcpp::Time(ns, get_clock()->get_clock_type()));
            }
            return;
        }
        if (f.stream != CXWL_DEPTH_STREAM_DEPTH || f.coordinate != CXWL_DEPTH_COORDINATE_SENSOR_RADIAL)
            return;
        auto stamp = now();
        if (synchronized_) {
            const auto *pair = CxwlDepth_SynchronizedFrame(&packet);
            if (!pair || f.clock_domain != CXWL_DEPTH_CLOCK_BOARD_MONOTONIC)
                throw std::runtime_error("Expected synchronized capture");
            // Use one translation for all three streams. Preserve native stamps in timing.
            if (!imu_anchor_ || session_epoch_ != f.session_epoch || imu_epoch_ != pair->imu_epoch)
                return;
            const auto ns = *imu_anchor_ + int64_t(f.timestamp_ns);
            if (ns < 0) return;
            stamp = rclcpp::Time(ns, stamp.get_clock_type());
            auto color = f;
            color.image = pair->rgb;
            color.stream = CXWL_DEPTH_STREAM_VIDEO;
            color.timestamp_ns = pair->rgb_ns;
            color.sequence = pair->rgb_sequence;
            publish_color(color, stamp, f.sequence);
            sync_imu_->publish(imu_message(header(imu_frame_, stamp), pair->imu));
            Timing timing;
            timing.data = {uint64_t(ns), f.session_epoch, f.sequence, f.timestamp_ns,
                           pair->rgb_sequence, pair->rgb_ns, pair->imu_epoch, pair->imu.sequence,
                           pair->imu.timestamp_ns, pair->span_ns, pair->bound_ns, pair->warning,
                           pair->rejected, pair->host_dropped};
            sync_time_->publish(timing);
        }
        auto h = header(tof_frame_, stamp);
        depth_info_->publish(camera_info(h, src));
        depth_time_->publish(timing(h, f));
        if (radial_) radial_->publish(copy_image(h, src, CXWL_DEPTH_PIXEL_F32_LE, "32FC1", 4));
        if (packet.snr.data) snr_->publish(copy_image(h, packet.snr, CXWL_DEPTH_PIXEL_U8, "mono8", 1));
        if (packet.valid_mask.data)
            mask_->publish(copy_image(h, packet.valid_mask, CXWL_DEPTH_PIXEL_U8, "mono8", 1));
        if (!points_ && !z_) return;

        auto xyz = cxwl::initialized<CxwlDepthFrame>();
        const auto status = CxwlDepth_GetFramePointCloud(&f, &xyz);
        if (status == CXWL_DEPTH_UNAVAILABLE) {
            RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 5000,
                                 "Board XYZ unavailable, skipping Z and points");
            return;
        }
        cxwl::check(status);
        std::optional<Image> z;
        std::optional<PointCloud2> points;
        if (z_) z = image(h, src.width, src.height, "32FC1", sizeof(float));
        if (points_) points = organized_cloud(h, src.width, src.height);
        fill_geometry(packet, xyz.image, z ? &*z : nullptr, points ? &*points : nullptr);
        if (z) z_->publish(*z);
        if (points) points_->publish(*points);
    }

    void publish_imu(const CxwlDepthImuBatch &batch) {
        const auto receipt = now();
        const auto generation = std::string(batch.capture_generation_utf8 ? batch.capture_generation_utf8 : "");
        if (batch.discontinuity || batch.known_missing_before) {
            RCLCPP_WARN(get_logger(), "IMU discontinuity 0x%x, known missing %llu",
                        batch.discontinuity, static_cast<unsigned long long>(batch.known_missing_before));
        }
        if (!imu_anchor_ || batch.session_epoch != session_epoch_ || batch.imu_epoch != imu_epoch_ ||
            generation != generation_ || batch.discontinuity || batch.known_missing_before ||
            receipt.nanoseconds() < last_receipt_) {
            session_epoch_ = batch.session_epoch;
            imu_epoch_ = batch.imu_epoch;
            generation_ = generation;
            imu_anchor_ = receipt.nanoseconds() - int64_t(batch.fifo_done_ns);
            imu_rate_.reset();
        }
        last_receipt_ = receipt.nanoseconds();
        uint64_t published = 0;
        for (uint32_t i = 0; i < batch.count; ++i) {
            const auto &sample = batch.samples[i];
            // Select by measurement time, even when many batches arrive in one dispatch.
            if (!imu_rate_.accept(batch, i)) continue;
            if (sample.flags & CXWL_IMU_CLOCK_RESET)
                imu_anchor_ = receipt.nanoseconds() - int64_t(batch.fifo_done_ns);
            const int64_t ns = *imu_anchor_ + int64_t(sample.timestamp_ns);
            if (ns < 0) continue;
            const auto h = header(imu_frame_, rclcpp::Time(ns, receipt.get_clock_type()));
            imu_->publish(imu_message(h, sample));
            ++published;
        }
        Timing data;
        data.data = {uint64_t(receipt.nanoseconds()), batch.session_epoch, batch.imu_epoch,
                     batch.first_sequence, batch.fifo_done_ns, batch.count, published,
                     batch.discontinuity, batch.known_missing_before};
        imu_time_->publish(data);
    }

public:
    Camera() : Node("cxwl_depth_camera") {
        const auto output = option<std::string>("depth_output", "z");
        if (output != "z" && output != "radial" && output != "both")
            throw std::invalid_argument("depth_output must be z, radial or both");
        const auto selected_mode = option<int64_t>("mode", 1);
        if (selected_mode < 1 || selected_mode > 6) throw std::invalid_argument("mode must be 1..6");
        mode_ = static_cast<uint32_t>(selected_mode);
        const auto seconds = option<int64_t>("duration_s", 0);
        if (seconds < 0 || seconds > 86400)
            throw std::invalid_argument("duration_s must be 0..86400");
        duration_ = std::chrono::seconds(seconds);
        runtime_ = option<std::string>("runtime", "");
        registry_ = option<std::string>("registry", "");
        if (runtime_.empty() != registry_.empty())
            throw std::invalid_argument("Set both runtime and registry, or leave both empty for SDK defaults");
        device_ = option<std::string>("device_id", "");
        serial_ = option<std::string>("product_sn", "");
        if (device_.empty() == serial_.empty())
            throw std::invalid_argument("Specify exactly one of device_id or product_sn");
        tof_frame_ = option<std::string>("tof_frame", "tof_optical_frame");
        color_frame_ = option<std::string>("color_frame", "color_optical_frame");
        imu_frame_ = option<std::string>("imu_frame", "imu_link");
        if (tof_frame_.empty() || color_frame_.empty() || imu_frame_.empty())
            throw std::invalid_argument("Frame IDs cannot be empty");
        const auto qos = rclcpp::SensorDataQoS();
        if (output != "radial") z_ = create_publisher<Image>("depth/image", qos);
        if (output != "z") radial_ = create_publisher<Image>("tof/radial_m", qos);
        if (option<bool>("publish_points", true))
            points_ = create_publisher<PointCloud2>("tof/points", qos);
        snr_ = create_publisher<Image>("tof/snr", qos);
        mask_ = create_publisher<Image>("tof/valid_mask", qos);
        depth_info_ = create_publisher<CameraInfo>("depth/camera_info", qos);
        depth_time_ = create_publisher<Timing>("tof/timing", qos);
        synchronized_ = option<bool>("synchronized", false);
        const auto rgb_hz = option<int64_t>("rgb_hz", 15);
        if (rgb_hz != 15 && !(synchronized_ && rgb_hz == 30))
            throw std::invalid_argument("rgb_hz must be 15 or 30. 30 requires synchronized=true");
        rgb_hz_ = static_cast<uint32_t>(rgb_hz);
        const bool enable_imu = option<bool>("enable_imu", false) || synchronized_;
        imu_rate_ = cxwl::ImuRateLimiter(option<int64_t>("imu_max_hz", 500));
        color_rate_ = ColorRate(option<int64_t>("color_max_fps", enable_imu && !synchronized_ ? 5 : 0));
        if (synchronized_) {
            sync_imu_ = create_publisher<Imu>("sync/imu", qos);
            sync_time_ = create_publisher<Timing>("sync/timing", qos);
        }
        if (option<bool>("publish_color", true)) {
            rgb_ = create_publisher<Image>("color/image_raw", qos);
            color_info_ = create_publisher<CameraInfo>("color/camera_info", qos);
            color_time_ = create_publisher<Timing>("color/timing", qos);
        }
        if (enable_imu) {
            imu_ = create_publisher<Imu>("imu/data_raw", rclcpp::SensorDataQoS().keep_last(256));
            imu_time_ = create_publisher<Timing>("imu/timing", qos);
        }
    }

    void capture(rclcpp::Executor &executor) {
        const CxwlDepthOptions paths{sizeof(CxwlDepthOptions), CXWL_DEPTH_ABI_VERSION,
                                     runtime_.c_str(), registry_.c_str()};
        cxwl::Manager manager(registry_.empty() ? nullptr : &paths);
        char token[33] = {};
        if (!serial_.empty() && !sample_scan_id(cxwl::attached_devices(manager.get()).c_str(), token))
            throw std::runtime_error("Unable to read USB scan ID");
        cxwl::Session session(manager.get(), serial_.empty() ? device_.c_str() : serial_.c_str(),
                              serial_.empty() ? nullptr : token);
        const auto caps = session.device_capabilities();
        const uint32_t bit = 1u << (mode_ - 1);
        if (!(caps.depth_modes & bit) || (imu_ && !(caps.imu_modes & bit)))
            throw std::runtime_error("Selected camera does not support the requested streams");
        // Select exactly once, in publish_imu. Keep FIFO accounting for imu/timing.
        if (synchronized_) session.configure_synchronized(mode_, 0, 256, rgb_hz_);
        else session.configure_streams(mode_, imu_ ? CXWL_MOTION_IMU : CXWL_MOTION_OFF, 0, imu_ ? 256 : 0);
        cxwl::check(CxwlDepth_SubscribeEx(session.get(), on_frame, nullptr, this));
        if (imu_) session.subscribe_imu(on_imu, this);
        cxwl::check(CxwlDepth_Start(session.get()));
        streaming_ = true;
        RCLCPP_INFO(get_logger(), "Starting mode %u, ToF mount %d, IMU %s",
                    mode_, caps.tof_mount_degrees, imu_ ? "on" : "off");
        std::optional<std::chrono::steady_clock::time_point> started;
        try {
            while (rclcpp::ok()) {
                session.wait(10);
                if (!rclcpp::ok()) break;
                if (failure_) std::rethrow_exception(failure_);
                auto status = cxwl::initialized<CxwlDepthSessionStatus>();
                cxwl::check(CxwlDepth_GetSessionStatus(session.get(), &status));
                if (status.state == CXWL_DEPTH_STATE_ERROR || status.board_files_required) {
                    auto message = "Capture failed, category " + std::to_string(status.error_category);
                    const auto snapshot = cxwl::state(session.get());
                    const char *detail = sample_json_member(snapshot.c_str(), "depth_clear_reason");
                    if (detail && *detail == '"') {
                        const char *end = sample_json_skip(detail, 0);
                        if (end && end > detail + 2) message += " " + std::string(detail + 1, end - 1);
                    }
                    throw std::runtime_error(message);
                }
                if (duration_.count() > 0) {
                    const auto tick = std::chrono::steady_clock::now();
                    if (!started && status.state == CXWL_DEPTH_STATE_STREAMING) started = tick;
                    if (started && tick - *started >= duration_) break;
                }
                executor.spin_some(std::chrono::milliseconds(2));
            }
        } catch (...) {
            streaming_ = false;
            throw;
        }
        streaming_ = false;
        while (!session.try_close()) session.wait(50);
        color_writer_.finish();
    }

private:
    uint32_t mode_{}, rgb_hz_{15};
    std::chrono::seconds duration_{};
    ColorRate color_rate_;
    cxwl::ImuRateLimiter imu_rate_;
    bool streaming_{}, synchronized_{};
    std::exception_ptr failure_;
    std::string runtime_, registry_, device_, serial_, tof_frame_, color_frame_, imu_frame_;
    std::optional<int64_t> imu_anchor_;
    int64_t last_receipt_{};
    uint64_t session_epoch_{};
    uint32_t imu_epoch_{};
    std::string generation_;
    Publisher<Image> rgb_, z_, radial_, snr_, mask_;
    Publisher<CameraInfo> depth_info_, color_info_;
    Publisher<PointCloud2> points_;
    Publisher<Imu> imu_, sync_imu_;
    Publisher<Timing> depth_time_, color_time_, imu_time_, sync_time_;
    ColorWriter color_writer_;
};
} // namespace cxwl_ros

int main(int argc, char **argv) {
    try {
        rclcpp::init(argc, argv);
        rclcpp::executors::SingleThreadedExecutor executor;
        auto node = std::make_shared<cxwl_ros::Camera>();
        executor.add_node(node);
        node->capture(executor);
        rclcpp::shutdown();
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        if (rclcpp::ok()) rclcpp::shutdown();
        return 1;
    }
}
