#include "messages.hpp"
#include "SampleJson.h"
#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/msg/parameter_descriptor.hpp>
#include <chrono>
#include <exception>
#include <iostream>
#include <optional>
#include <string>

namespace cxwl_ros {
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

    void publish_frame(const CxwlDepthFrameEx &packet) {
        const auto &f = packet.frame;
        const auto &src = f.image;
        if (f.stream == CXWL_DEPTH_STREAM_VIDEO) {
            if (!rgb_ || !color_rate_.accept(std::chrono::steady_clock::now())) return;
            auto h = header(color_frame_, now());
            if (rgb_->get_subscription_count())
                rgb_->publish(copy_image(h, src, CXWL_DEPTH_PIXEL_RGB8, "rgb8", 3));
            color_info_->publish(camera_info(h, src));
            color_time_->publish(timing(h, f));
            return;
        }
        if (f.stream != CXWL_DEPTH_STREAM_DEPTH || f.coordinate != CXWL_DEPTH_COORDINATE_SENSOR_RADIAL)
            return;
        auto h = header(tof_frame_, now());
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
        }
        last_receipt_ = receipt.nanoseconds();
        uint64_t published = 0;
        for (uint32_t i = 0; i < batch.count; ++i) {
            const auto &sample = batch.samples[i];
            if (!(sample.flags & CXWL_IMU_TIME_VALID)) continue;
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
        const bool enable_imu = option<bool>("enable_imu", false);
        color_rate_ = ColorRate(option<int64_t>("color_max_fps", enable_imu ? 5 : 0));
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
        session.configure_streams(mode_, imu_ ? CXWL_MOTION_IMU : CXWL_MOTION_OFF, 0, imu_ ? 256 : 0);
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
                if (status.state == CXWL_DEPTH_STATE_ERROR || status.board_files_required)
                    throw std::runtime_error("Capture failed, category " + std::to_string(status.error_category));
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
    }

private:
    uint32_t mode_{};
    std::chrono::seconds duration_{};
    ColorRate color_rate_;
    bool streaming_{};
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
    Publisher<Imu> imu_;
    Publisher<Timing> depth_time_, color_time_, imu_time_;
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
