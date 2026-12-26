// Check message construction with padded input rows. No ROS graph or device required.
#include "messages.hpp"

namespace {
void require(bool value) {
    if (!value) throw std::runtime_error("Unexpected message contents");
}

float value(const std::vector<unsigned char> &data, size_t index) {
    float result;
    if (data.size() < (index+1)*sizeof(float)) throw std::runtime_error("Truncated output");
    std::memcpy(&result, data.data() + index * sizeof(float), sizeof(float));
    return result;
}
}

int main() {
    using namespace cxwl_ros;
    using namespace std::chrono;
    const auto start = steady_clock::time_point{};
    ColorRate full, limited(5);
    require(full.accept(start) && full.accept(start));
    require(limited.accept(start) && !limited.accept(start + milliseconds(199)));
    require(limited.accept(start + milliseconds(200)));
    require(limited.accept(start + seconds(1)) && !limited.accept(start + milliseconds(1001)));
    bool rejected = false;
    try { (void)ColorRate(-1); } catch (const std::invalid_argument &) { rejected = true; }
    require(rejected);
    Header h;
    h.frame_id = "tof_optical_frame";
    h.stamp.sec = 4;
    h.stamp.nanosec = 567;
    const float ranges[] = {5, 0, 99, 13, 5};
    const unsigned char mask[] = {1, 1, 99, 0, 1};
    const CxwlDepthPoint grid[] = {{3,0,4}, {0,0,0}, {9,9,9}, {12,0,5}, {0,-4,3}};
    CxwlDepthFrameEx packet{};
    auto &frame = packet.frame;
    frame.image = {ranges, sizeof ranges, 2, 2, 12, CXWL_DEPTH_PIXEL_F32_LE};
    frame.mode = 1;
    frame.clock_domain = 2;
    frame.sequence = 567;
    frame.session_epoch = 3;
    frame.timestamp_ns = 1234;
    packet.valid_mask = {mask, sizeof mask, 2, 2, 3, CXWL_DEPTH_PIXEL_U8};
    CxwlDepthImage cloud{grid, sizeof grid, 2, 2, 36, CXWL_DEPTH_PIXEL_XYZ_F32_LE};
    auto r = copy_image(h, frame.image, CXWL_DEPTH_PIXEL_F32_LE, "32FC1", 4);
    auto z = image(h, 2, 2, "32FC1", sizeof(float));
    auto points = organized_cloud(h, 2, 2);
    fill_geometry(packet, cloud, &z, &points);
    require(r.header == z.header && r.header == points.header && r.step == 8 && !r.is_bigendian);
    require(value(r.data, 0)==5 && value(r.data, 1)==0 && value(r.data, 2)==13 && value(r.data, 3)==5);
    require(value(z.data, 0)==4 && std::isnan(value(z.data, 1)) && std::isnan(value(z.data, 2)) && value(z.data, 3)==3);
    require(!points.is_dense && points.point_step == 12 && points.row_step == 24 && points.data.size() == 48);
    require(points.fields.at(2).name == "z" && points.fields.at(2).offset == 8 && value(points.data, 10)==-4);
    for (size_t i=3; i<9; ++i) require(std::isnan(value(points.data, i)));
    require(camera_info(h, frame.image).k[0] == 0);
    require(timing(h, frame).data == std::vector<uint64_t>{4000000567ULL, 3, 567, 1234, 2, 1});
    CxwlDepthImuSample sample{};
    sample.gyro_rad_s[0] = 1.25f;
    sample.specific_force_m_s2[2] = -9.75f;
    auto m = imu_message(h, sample);
    require(m.orientation_covariance[0] == -1 && m.angular_velocity.x == 1.25 && m.linear_acceleration.z == -9.75);
    packet.valid_mask = {};
    fill_geometry(packet, cloud, &z, nullptr);
    require(value(z.data, 2)==5);
    --cloud.byte_count;
    try { fill_geometry(packet, cloud, nullptr, &points); }
    catch (const std::runtime_error &) { return 0; }
    return 1;
}
