// Offline C++ consumer test; links only the public SDK import library.
#pragma pack(push, 1)
#include <DepthSdk.h>
struct CallerPacked { char tag; unsigned value; };
#pragma pack(pop)
static_assert(offsetof(CallerPacked, value) == 1, "SDK must restore the caller's packing");
static_assert(sizeof(CxwlDepthFrame) == 104 && offsetof(CxwlDepthFrame, image) == 64);
#include <DepthSdk.hpp>
#include <type_traits>
static_assert(!std::is_move_constructible_v<cxwl::Session> && !std::is_move_assignable_v<cxwl::Manager>);
#include <cassert>
#include <cstring>
#include <cmath>
#include <iostream>
#include <filesystem>
#include <utility>
static void check_imu_rate() {
    static_assert(sizeof(CxwlDepthStreamOptions)==20 && sizeof(CxwlDepthSyncOptions)==24);
    static_assert(offsetof(CxwlDepthSyncFrame,depth)==0 && offsetof(CxwlDepthSyncOptions,streams)==0);
    CxwlDepthSyncFrame pair{};
    pair.depth.frame.stream=CXWL_DEPTH_STREAM_DEPTH;
    pair.depth.size=sizeof(CxwlDepthFrameEx);
    assert(!CxwlDepth_SynchronizedFrame(&pair.depth));
    pair.depth.size=sizeof(pair);
    assert(CxwlDepth_SynchronizedFrame(&pair.depth)==&pair);
    pair.depth.frame.stream=CXWL_DEPTH_STREAM_VIDEO;
    assert(!CxwlDepth_SynchronizedFrame(&pair.depth) && !CxwlDepth_SynchronizedFrame(nullptr));
    CxwlDepthSyncColor color{};
    color.color.frame.stream=CXWL_DEPTH_STREAM_VIDEO;
    color.color.size=sizeof(CxwlDepthFrameEx);
    assert(!CxwlDepth_SynchronizedColor(&color.color) && !CxwlDepth_SynchronizedColor(nullptr));
    color.color.size=sizeof(color);color.tof_sequence=72;
    assert(CxwlDepth_SynchronizedColor(&color.color)->tof_sequence==72);
    assert(!CxwlDepth_SynchronizedFrame(&color.color));
    color.color.frame.stream=CXWL_DEPTH_STREAM_DEPTH;
    assert(!CxwlDepth_SynchronizedColor(&color.color));
    for(unsigned hz : {0u,14u,16u,29u,31u})
        assert(CxwlDepth_ConfigureSynchronizedRgb(nullptr,1,hz,1000,0)==CXWL_DEPTH_INVALID_ARGUMENT);
    for (unsigned hz : {1u,333u,500u,1000u}) {
        cxwl::ImuRateLimiter bins(hz);
        CxwlDepthImuSample s{};
        s.flags=CXWL_IMU_TIME_VALID;
        CxwlDepthImuBatch input{};
        input.size=sizeof(input);input.samples=&s;input.count=1;
        unsigned n=0;
        for (uint64_t i=0;i<3426;++i) {
            s.timestamp_ns=UINT64_MAX-2000000000ULL+i*1000000000ULL/1713;
            if (bins.accept(input,0)) ++n;
        }
        assert(n==2*hz);
    }
    CxwlDepthImuSample data[4]{};
    CxwlDepthImuBatch b{};
    b.size=sizeof(b); b.samples=data; b.count=4;
    for (auto &s:data) s.flags=CXWL_IMU_TIME_VALID;
    data[0].flags=0;
    data[1].timestamp_ns=100;
    data[2].timestamp_ns=1000099;
    data[3].timestamp_ns=1000100;
    cxwl::ImuRateLimiter rate(1000), full;
    assert(!rate.accept(b,0) && !full.accept(b,0));
    assert(rate.accept(b,1) && full.accept(b,1));
    assert(!rate.accept(b,2) && full.accept(b,2));
    assert(rate.accept(b,3));
    // Carry the last accepted timestamp over a batch boundary, not over a gap.
    data[0].flags=CXWL_IMU_TIME_VALID;
    data[0].timestamp_ns=1500000;
    assert(!rate.accept(b,0));
    ++b.session_epoch;
    assert(rate.accept(b,0));
    ++b.imu_epoch;
    assert(rate.accept(b,0));
    b.discontinuity=CXWL_IMU_HOST_GAP;
    assert(rate.accept(b,0) && !rate.accept(b,1));
    b.discontinuity=0; b.known_missing_before=24;
    assert(rate.accept(b,0));
    data[1].flags=CXWL_IMU_CLOCK_RESET;
    assert(!rate.accept(b,1) && rate.accept(b,2));
    rate.reset();
    assert(rate.accept(b,2));
    CxwlDepthImuRateLimiter c{};
    assert(CxwlDepth_SelectImuSample(&c,&b,b.count,500)==-1);
    assert(CxwlDepth_SelectImuSample(&c,&b,0,1001)==-1);
    assert(CxwlDepth_SelectImuSample(nullptr,&b,0,0)==-1);
    try { (void)cxwl::ImuRateLimiter(-1); assert(false); } catch(const std::invalid_argument &) {}
    try { (void)cxwl::ImuRateLimiter(1001); assert(false); } catch(const std::invalid_argument &) {}
}
int main(int argc, char **argv) {
    check_imu_rate();
    assert(cxwl::version().abi_version == CXWL_DEPTH_ABI_VERSION);
    assert(cxwl::capabilities().max_sessions == 1);
    unsigned char source[16] = {1,2,3,4,99,99,99,99,5,6,7,8,99,99,99,99};
    CxwlDepthImage padded{source,sizeof(source),4,2,8,CXWL_DEPTH_PIXEL_U8};
    cxwl::Image copy(padded);
    std::memset(source,0,sizeof(source));
    auto owned=copy.view();
    assert(owned.row_stride_bytes==4 && owned.byte_count==8);
    assert(static_cast<const unsigned char *>(owned.data)[0]==1 && static_cast<const unsigned char *>(owned.data)[7]==8);
    auto second=copy; copy=cxwl::Image();
    assert(static_cast<const unsigned char *>(second.view().data)[7]==8);
    auto moved=std::move(second);
    assert(moved.view().byte_count==8);
    assert(!second.view().data && !second.view().width && !second.view().height);
    padded.byte_count=3;
    bool rejected=false;
    try { cxwl::Image bad(padded); } catch(const std::invalid_argument &) { rejected=true; }
    assert(rejected);
    float depth[48*32]; for(auto &v:depth) v=1;
    CxwlDepthImage radial{depth,sizeof(depth),48,32,48*4,CXWL_DEPTH_PIXEL_F32_LE};
    char metadata[]="{\"sequence\":17}";
    CxwlDepthFrame frame{}; frame.stream=CXWL_DEPTH_STREAM_DEPTH; frame.image=radial;
    frame.metadata_json_utf8=metadata; frame.sequence=17; frame.session_epoch=3;
    cxwl::DepthFrame stored(frame); metadata[0]='!'; depth[0]=0;
    assert(stored.metadata[0]=='{' && stored.sequence==17 && stored.epoch==3);
    float copiedDepth=0;
    std::memcpy(&copiedDepth,stored.image.view().data,sizeof(copiedDepth));
    assert(copiedDepth==1);
    try { (void)cxwl::frame_point_cloud(frame); return 1; }
    catch (const cxwl::Error &error) { assert(error.code == CXWL_DEPTH_UNAVAILABLE); }
    frame.size = sizeof(frame);
    frame.coordinate = CXWL_DEPTH_COORDINATE_SENSOR_RADIAL;
    auto metres = cxwl::depth_image(frame);
    assert(metres.size() == 1536 && metres.front() == 0 && metres.back() == 1);
    try { (void)cxwl::depth_image(frame, cxwl::DepthType::Z); return 1; }
    catch (const cxwl::Error &error) { assert(error.code == CXWL_DEPTH_UNAVAILABLE); }
    float rows[] = {1,2,0,3,4}, out[] = {5,5,5,5,5};
    frame.image = {rows, sizeof(rows), 2, 2, 12, CXWL_DEPTH_PIXEL_F32_LE};
    assert(CxwlDepth_CopyDepthImage(&frame, 7, out, sizeof(out), 12) == CXWL_DEPTH_INVALID_ARGUMENT);
    assert(CxwlDepth_CopyDepthImage(&frame, 0, out, sizeof(out), 7) == CXWL_DEPTH_INVALID_ARGUMENT);
    assert(CxwlDepth_CopyDepthImage(&frame, 0, out, sizeof(out)-1, 12) == CXWL_DEPTH_BUFFER_TOO_SMALL);
    assert(CxwlDepth_CopyDepthImage(&frame, 1, out, sizeof(out), 12) == CXWL_DEPTH_UNAVAILABLE);
    assert(out[0]==5 && out[4]==5);
    assert(CxwlDepth_CopyDepthImage(&frame, 0, out, sizeof(out), 12) == CXWL_DEPTH_OK);
    assert(out[0]==1 && out[1]==2 && out[2]==5 && out[3]==3 && out[4]==4);
    unsigned char rgb[] = {20,40,60};
    frame.stream = CXWL_DEPTH_STREAM_VIDEO;
    frame.image = {rgb, sizeof(rgb), 1, 1, 3, CXWL_DEPTH_PIXEL_RGB8};
    cxwl::VideoFrame video(frame);
    rgb[0] = 0;
    assert(static_cast<const unsigned char *>(video.image.view().data)[0]==20 && video.sequence==17);
    rejected = false;
    frame.image.data = nullptr;
    try { cxwl::DepthFrame wrongStream(frame); }
    catch(const std::invalid_argument &error) { rejected = std::string(error.what()) == "Expected a depth frame"; }
    assert(rejected);
    try { cxwl::check(CxwlDepth_GetCapabilities(nullptr)); return 1; }
    catch(const cxwl::Error &error) {
        assert(error.code==CXWL_DEPTH_INVALID_ARGUMENT && error.info.code==error.code);
        assert(std::string(error.info.function_utf8)=="CxwlDepth_GetCapabilities" && error.info.message_utf8[0]);
    }
    try { cxwl::check(CXWL_DEPTH_BUSY); return 1; }
    catch (const cxwl::Error &error) {
        assert(error.code == CXWL_DEPTH_BUSY && error.info.code == CXWL_DEPTH_INVALID_ARGUMENT);
        assert(std::string(error.what()).find("previous thread error") != std::string::npos);
    }
    if (argc == 2) {
        auto paths = cxwl::initialized<CxwlDepthOptions>();
        paths.abi_version = CXWL_DEPTH_ABI_VERSION;
        const auto runtime = std::filesystem::absolute(argv[0]).parent_path().u8string();
        paths.runtime_directory_utf8 = runtime.c_str();
        paths.device_store_utf8 = argv[1];
        {
            cxwl::Manager manager(&paths);
            try { cxwl::Session invalid(manager.get(), "not-a-device"); return 1; }
            catch (const cxwl::Error &error) { assert(error.code == CXWL_DEPTH_DEVICE_NOT_FOUND); }
            auto malformed = +[](CxwlDepthDeviceManager *, char **out, uint32_t *count) -> CxwlDepthResult {
                *out = nullptr; *count = 0; return CXWL_DEPTH_OK;
            };
            try { cxwl::json_snapshot(manager.get(), malformed); return 1; }
            catch (const std::runtime_error &error) { assert(std::string(error.what()) == "Invalid SDK JSON snapshot"); }
            auto truncated = +[](CxwlDepthDeviceManager *m, char **out, uint32_t *count) -> CxwlDepthResult {
                const auto result = CxwlDepth_ListSavedDevicesAlloc(m, out, count);
                if (!result) *count = 1;
                return result;
            };
            try { cxwl::json_snapshot(manager.get(), truncated); return 1; }
            catch (const std::runtime_error &error) { assert(std::string(error.what()) == "Invalid SDK JSON snapshot"); }
            const auto list = cxwl::devices(manager.get()), status = cxwl::manager_state(manager.get());
            assert(!list.empty() && list.front() == '[' && status.find("can_manage") != std::string::npos);
        }
        {
            cxwl::Session session(paths);
            assert(!session.wait(0));
            try { session.set_tof_mount(45); return 1; }
            catch (const cxwl::Error &error) { assert(error.code == CXWL_DEPTH_INVALID_ARGUMENT); }
            try { session.configure_streams(CXWL_DEPTH_BOARD, CXWL_MOTION_OFF, 1); return 1; }
            catch (const cxwl::Error &error) { assert(error.code == CXWL_DEPTH_UNAVAILABLE); }
            try { session.device_capabilities(); return 1; }
            catch (const cxwl::Error &error) {
                assert(error.code == CXWL_DEPTH_DEVICE_NOT_FOUND || error.code == CXWL_DEPTH_UNAVAILABLE);
            }
            assert(cxwl::state(session.get()).find("connection_state") != std::string::npos);
            try { cxwl::check(CxwlDepth_SetMode(session.get(), 0), session.get()); return 1; }
            catch (const cxwl::Error &error) {
                assert(error.session_status && error.session_status->state==CXWL_DEPTH_STATE_STOPPED);
                assert(std::string(error.info.function_utf8)=="CxwlDepth_SetMode");
            }
        }
        cxwl::Session fresh(paths);
        assert(fresh.try_close() && fresh.try_close() && !fresh.get());
    }
    std::cout<<"PASS C++ consumer: ABI, padded images, owned copies, metadata lifetime, board XYZ callback scope, JSON snapshots and errors\n";
}
