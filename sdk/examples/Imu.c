/* C11. Select one verified product or one saved camera before starting capture.
 * Streaming starts only after the selected device advertises support. */
#include <DepthSdk.h>
#include "SampleSupport.h"

typedef struct Reading {
    CxwlDepthImuSample last;
    uint64_t samples, epoch, rgb, depth;
    uint32_t gaps;
} Reading;

static void CXWL_DEPTH_CALL frame(void *user, const CxwlDepthFrame *image)
{
    Reading *out = (Reading *)user;
    if (out->epoch != image->session_epoch) {
        memset(out, 0, sizeof(*out));
        out->epoch = image->session_epoch;
    }
    if (image->stream == CXWL_DEPTH_STREAM_VIDEO) ++out->rgb;
    if (image->stream == CXWL_DEPTH_STREAM_DEPTH) ++out->depth;
}

static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthImuBatch *batch)
{
    Reading *out = (Reading *)user;
    if (out->epoch != batch->session_epoch) {
        memset(out, 0, sizeof(*out));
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
        if (s->flags & CXWL_IMU_TIME_VALID) out->last = *s; /* copy while borrowed */
    }
}

int main(int argc, char **argv)
{
    const int by_sn = argc == 3 && !strcmp(argv[1], "--sn");
    const int by_id = argc == 3 && !strcmp(argv[1], "--id");
    if (!by_sn && !by_id && argc != 4) {
        fputs("Usage: CxwlDepthImu --sn SN | --id ID | RUNTIME REGISTRY SAVED_DEVICE_ID\n", stderr);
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
    CALL(CxwlDepth_ConfigureStreams(session, &options));
    CALL(CxwlDepth_Subscribe(session, frame, NULL, &data));
    CALL(CxwlDepth_SubscribeImu(session, receive, &data));
    CALL(CxwlDepth_Start(session));
    while (sample_now_ms() < deadline) {
        uint32_t delivered = 0;
        CALL(CxwlDepth_WaitForEvent(session, 50, &delivered));
        CALL(CxwlDepth_GetSessionStatus(session, &state));
        if (state.state == CXWL_DEPTH_STATE_ERROR) break;
        if (state.state == CXWL_DEPTH_STATE_STREAMING && state.session_epoch == data.epoch &&
            data.rgb && data.depth && data.last.timestamp_ns && data.samples >= 3456) {
            CALL(CxwlDepth_GetMotionStatus(session, &motion));
            printf("RGB %llu frames, ToF %llu frames, IMU ", (unsigned long long)data.rgb, (unsigned long long)data.depth);
            printf("%.1f Hz, %llu samples, %u gaps, Y %.6f rad/s, Z %.6f m/s^2\n",
                   motion.measured_hz, (unsigned long long)data.samples, data.gaps,
                   data.last.gyro_rad_s[1], data.last.specific_force_m_s2[2]);
            ok = 1;
            break;
        }
    }
    CALL(CxwlDepth_Stop(session));
done:
    return sample_disconnect(&session) && sample_close_manager(&manager) && ok ? 0 : 1;
}
