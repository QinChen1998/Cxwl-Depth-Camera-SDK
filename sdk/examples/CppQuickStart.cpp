/* C++17 uses the same shared SDK library as C. Requires a camera.
 * Copy callback data before returning; exceptions must never cross the C callback boundary.
 * Expected output: version, copied depth dimensions and point count. */
#include <DepthSdk.hpp>
#include "SampleSupport.h"
#include "SampleJson.h"
#include <iostream>
#include <memory>
struct Capture {
    std::unique_ptr<cxwl::DepthFrame> frame;
    std::unique_ptr<cxwl::Image> cloud;
    std::vector<float> z;
    std::exception_ptr error;
};
static void CXWL_DEPTH_CALL receive(void *user,const CxwlDepthFrame *frame) {
    auto &capture=*static_cast<Capture *>(user);
    if(frame->stream!=CXWL_DEPTH_STREAM_DEPTH || capture.frame || capture.error) return;
    try {
        const auto cloud = cxwl::frame_point_cloud(*frame);
        capture.z = cxwl::depth_image(*frame, cxwl::DepthType::Z);
        capture.cloud = std::make_unique<cxwl::Image>(cloud.image);
        capture.frame = std::make_unique<cxwl::DepthFrame>(*frame);
    }
    catch (const cxwl::Error &e) {
        if (e.code != CXWL_DEPTH_UNAVAILABLE) capture.error = std::current_exception();
    }
    catch(...) { capture.error=std::current_exception(); }
}
int main(int argc,char **argv) {
    const char *sn=nullptr;
    const bool inspect=argc==3 && (!strcmp(argv[1],"--firmware") || !strcmp(argv[1],"--build"));
    if (inspect && *argv[2]) sn=argv[2];
    else if (argc==2 && *argv[1] && argv[1][0]!='-') sn=argv[1];
    else if (argc==3 && !strcmp(argv[1],"--sn") && *argv[2]) sn=argv[2];
    else if (argc!=1) return 2;
    sample_console();
    Capture capture;
    if(!sample_logging()) return 1;
    try {
        std::cout<<"SDK "<<cxwl::version().version_utf8<<"\n";
        // The manager must outlive a session selected from its current scan.
        std::unique_ptr<cxwl::Manager> manager;
        std::unique_ptr<cxwl::Session> session;
        if (sn) {
            manager=std::make_unique<cxwl::Manager>();
            const auto snapshot=cxwl::attached_devices(manager->get());
            char token[33];
            if (!sample_scan_id(snapshot.c_str(),token)) throw std::runtime_error("Missing scan ID");
            if (inspect) {
                const uint32_t flags=!strcmp(argv[1],"--build")?CXWL_DEPTH_FIRMWARE_REQUIRE_BUILD:0;
                std::cout << cxwl::query_firmware(manager->get(),sn,token,flags) << "\n";
                return 0;
            }
            session=std::make_unique<cxwl::Session>(manager->get(),sn,token,CXWL_DEPTH_BOARD,receive,nullptr,&capture);
            std::cout << cxwl::product_info(session->get()) << "\n";
        } else if (const char *store = sample_store()) {
            session=std::make_unique<cxwl::Session>(sample_saved_options(CXWL_DEPTH_BOARD, store),receive,nullptr,&capture);
        } else {
            session=std::make_unique<cxwl::Session>(CXWL_DEPTH_BOARD,receive,nullptr,&capture);
        }
        const auto deadline=sample_deadline(SAMPLE_CAPTURE_TIMEOUT_MS);
        while(!capture.frame && !capture.error && sample_now_ms()<deadline)
            if(!sample_poll(session->get())) return 1;
        if(capture.error) std::rethrow_exception(capture.error);
        if(!capture.frame) throw std::runtime_error("等待深度帧超时 / No depth frame before timeout");
        const auto image=capture.frame->image.view();
        const auto xyz=capture.cloud->view();
        for (const float z : capture.z)
            if (z > 0) { std::cout << "ToF Z: " << z << " m\n"; break; }
        std::cout<<"深度副本 / Owned depth "<<image.width<<"x"<<image.height<<", "<<xyz.width * xyz.height<<" points\n";
        return 0;
    } catch(const std::exception &error) { std::cerr<<error.what()<<"\n"; }
    return 1;
}
