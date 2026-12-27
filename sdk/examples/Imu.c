/* C11. Select one verified product or one saved camera before starting capture.
 * Streaming starts only after the selected device advertises support. */
#include <DepthSdk.h>
#include "SampleSupport.h"

typedef struct Reading {
    int sync;
    CxwlDepthImuRateLimiter rate;
    CxwlDepthImuSample last;
    uint64_t samples, epoch, rgb, paired, depth, matched, span;
    uint32_t gaps;
} Reading;

static void CXWL_DEPTH_CALL frame(void *user, const CxwlDepthFrameEx *packet)
{
    const CxwlDepthFrame *image = &packet->frame;
    const CxwlDepthSyncFrame *pair = CxwlDepth_SynchronizedFrame(packet);
    Reading *out = (Reading *)user;
    if (out->epoch != image->session_epoch) {
        const int sync = out->sync;
        memset(out, 0, sizeof(*out));
        out->sync = sync;
        out->epoch = image->session_epoch;
    }
    if (image->stream == CXWL_DEPTH_STREAM_VIDEO) ++out->rgb;
    if (CxwlDepth_SynchronizedColor(packet)) ++out->paired;
    if (image->stream == CXWL_DEPTH_STREAM_DEPTH) ++out->depth;
    if (pair) {
        out->matched = pair->imu.sequence;
        out->span = pair->span_ns;
    }
}

static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthImuBatch *batch)
{
    Reading *out = (Reading *)user;
    if (out->epoch != batch->session_epoch) {
        const int sync = out->sync;
        memset(out, 0, sizeof(*out));
        out->sync = sync;
        out->epoch = batch->session_epoch;
    }
    if (batch->discontinuity) {
        ++out->gaps;
        out->samples = 0;
        out->last.timestamp_ns = 0;
    }
    for (uint32_t i = 0; i < batch->count; ++i) {
        const CxwlDepthImuSample *s = batch->samples + i;
        ++out->samples;
        /* Keep the raw count. Limit only the readings used by the application. */
        if (CxwlDepth_SelectImuSample(&out->rate, batch, i, out->sync ? 0 : 1000) == 1) out->last = *s;
    }
}

int main(int argc, char **argv)
{
    uint32_t hz = 1000, rgb_hz = 15;
    const int original = argc;
    while (argc >= 4) {
        const int rgb = !strcmp(argv[argc-2], "--rgb-hz");
        if (!rgb && strcmp(argv[argc-2], "--imu-max-hz")) break;
        const char *arg = argv[argc-1];
        if (!*arg || strlen(arg) > 4 || strspn(arg, "0123456789") != strlen(arg)) return 2;
        const uint32_t value = (uint32_t)atoi(arg);
        if (rgb) {
            if (value != 15 && value != 30) return 2;
            rgb_hz = value;
        } else {
            if (value > 1000) return 2;
            hz = value;
        }
        argc -= 2;
    }
    const int sync = argc >= 3 && !strcmp(argv[argc-1], "--sync");
    if (sync) --argc;
    else if (argc != original) return 2;
    const int by_sn = argc == 3 && !strcmp(argv[1], "--sn");
    const int by_id = argc == 3 && !strcmp(argv[1], "--id");
    if (!by_sn && !by_id && argc != 4) {
        fputs("Usage: CxwlDepthImu (--sn SN | --id ID | RUNTIME REGISTRY SAVED_DEVICE_ID) [--sync [--rgb-hz 15|30] [--imu-max-hz 0..1000]]\n", stderr);
        return 2;
    }
    if (!sample_logging()) return 1;
    CxwlDepthDeviceManager *manager = NULL;
    CxwlDepthStreamOptions options = {sizeof(options), CXWL_DEPTH_BOARD, 0, CXWL_MOTION_IMU, 256};
    CxwlDepthDeviceCapabilities caps = {0};
    CxwlDepthMotionStatus motion = {0};
    CxwlDepthSessionStatus state = {0};
    CxwlDepthSession *session = NULL;
    Reading data = {0};
    data.sync = sync;
    int ok = 0;
    uint64_t deadline = sample_deadline(90000);
    caps.size = sizeof(caps); motion.size = sizeof(motion); state.size = sizeof(state);
#define CALL(expr) do { CxwlDepthResult rc = (expr); if (rc) { sample_failure(session, #expr, rc); goto done; } } while (0)
    if (by_sn || by_id) {
        CALL(CxwlDepth_OpenDeviceManager(NULL, NULL, NULL, &manager));
        CALL(sample_open_selected(manager, by_sn, argv[2], &session));
    } else {
        CxwlDepthOptions paths = {sizeof(paths), CXWL_DEPTH_ABI_VERSION, argv[1], argv[2]};
        CALL(CxwlDepth_Open(&paths, &session));
        CALL(CxwlDepth_SelectDevice(session, argv[3]));
    }
    CALL(CxwlDepth_GetDeviceCapabilities(session, &caps));
    if (!(caps.imu_modes & (1u << (CXWL_DEPTH_BOARD - 1)))) {
        fputs("IMU unavailable for the selected camera mode\n", stderr);
        goto done;
    }
    if (sync) {
        CALL(CxwlDepth_ConfigureSynchronizedRgb(session, options.mode, rgb_hz, hz, 256));
    } else {
        CALL(CxwlDepth_ConfigureStreams(session, &options));
    }
    CALL(CxwlDepth_SubscribeEx(session, frame, NULL, &data));
    CALL(CxwlDepth_SubscribeImu(session, receive, &data));
    CALL(CxwlDepth_Start(session));
    while (sample_now_ms() < deadline) {
        uint32_t delivered = 0;
        CALL(CxwlDepth_WaitForEvent(session, 50, &delivered));
        CALL(CxwlDepth_GetSessionStatus(session, &state));
        if (state.state == CXWL_DEPTH_STATE_ERROR) break;
        if (state.state == CXWL_DEPTH_STATE_STREAMING && state.session_epoch == data.epoch &&
            data.rgb && data.depth && data.last.timestamp_ns &&
            (sync ? data.matched && data.paired == data.depth && (rgb_hz == 15 || data.rgb > data.paired) : data.samples >= 3456)) {
            CALL(CxwlDepth_GetMotionStatus(session, &motion));
            printf("RGB %llu frames, ToF %llu frames, IMU ", (unsigned long long)data.rgb, (unsigned long long)data.depth);
            printf("source %.1f Hz, %llu samples, %u gaps, Y %.6f rad/s, Z %.6f m/s^2\n",
                   motion.measured_hz, (unsigned long long)data.samples, data.gaps,
                   data.last.gyro_rad_s[1], data.last.specific_force_m_s2[2]);
            if (sync) printf("RGB target %u Hz, %llu paired\n", rgb_hz, (unsigned long long)data.paired);
            if (sync) printf("Matched IMU sequence %llu, span %llu ns\n",
                             (unsigned long long)data.matched, (unsigned long long)data.span);
            ok = 1;
            break;
        }
    }
    CALL(CxwlDepth_Stop(session));
done:
    return sample_disconnect(&session) && sample_close_manager(&manager) && ok ? 0 : 1;
}
