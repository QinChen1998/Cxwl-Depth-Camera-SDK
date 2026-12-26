/* C11. Pass an absolute runtime directory, an absolute registry file and a saved device ID.
 * Streaming starts only after the selected device advertises support. */
#include <DepthSdk.h>
#include "SampleSupport.h"

typedef struct Reading {
    CxwlDepthImuSample last;
    uint64_t samples;
    uint32_t gaps;
} Reading;

static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthImuBatch *batch)
{
    Reading *out = (Reading *)user;
    if (batch->discontinuity) ++out->gaps;
    for (uint32_t i = 0; i < batch->count; ++i) {
        const CxwlDepthImuSample *s = batch->samples + i;
        ++out->samples;
        if (s->flags & CXWL_IMU_TIME_VALID) out->last = *s; /* copy while borrowed */
    }
}

int main(int argc, char **argv)
{
    if (argc != 4) {
        fputs("Usage: CxwlDepthImu RUNTIME REGISTRY SAVED_DEVICE_ID\n", stderr);
        return 2;
    }
    if (!sample_logging()) return 1;
    CxwlDepthOptions paths = {sizeof(paths), CXWL_DEPTH_ABI_VERSION, argv[1], argv[2]};
    CxwlDepthMotionOptions options = {sizeof(options), CXWL_MOTION_IMU, 0, 0};
    CxwlDepthMotionCapabilities caps = {0};
    CxwlDepthMotionStatus motion = {0};
    CxwlDepthSessionStatus state = {0};
    CxwlDepthSession *session = NULL;
    Reading data = {0};
    int ok = 0;
    uint64_t deadline = sample_deadline(90000);
    caps.size = sizeof(caps); motion.size = sizeof(motion); state.size = sizeof(state);
#define CALL(expr) do { CxwlDepthResult rc = (expr); if (rc) { sample_failure(session, #expr, rc); goto done; } } while (0)
    CALL(CxwlDepth_Open(&paths, &session));
    CALL(CxwlDepth_SelectDevice(session, argv[3]));
    CALL(CxwlDepth_GetMotionCapabilities(session, &caps));
    if (!(caps.imu_modes & (1u << (CXWL_DEPTH_BOARD - 1)))) {
        fputs("IMU unavailable for the selected camera mode\n", stderr);
        goto done;
    }
    CALL(CxwlDepth_SetMode(session, CXWL_DEPTH_BOARD));
    CALL(CxwlDepth_SetMotionOptions(session, &options));
    CALL(CxwlDepth_SubscribeImu(session, receive, &data));
    CALL(CxwlDepth_Start(session));
    while (sample_now_ms() < deadline) {
        uint32_t delivered = 0;
        CALL(CxwlDepth_WaitForEvent(session, 50, &delivered));
        CALL(CxwlDepth_GetSessionStatus(session, &state));
        if (state.state == CXWL_DEPTH_STATE_ERROR) break;
        if (state.state == CXWL_DEPTH_STATE_STREAMING && data.last.timestamp_ns && data.samples >= 3456) {
            CALL(CxwlDepth_GetMotionStatus(session, &motion));
            printf("%.1f Hz, %llu samples, %u gaps, Y %.6f rad/s, Z %.6f m/s^2\n",
                   motion.measured_hz, (unsigned long long)data.samples, data.gaps,
                   data.last.gyro_rad_s[1], data.last.specific_force_m_s2[2]);
            ok = 1;
            break;
        }
    }
    CALL(CxwlDepth_Stop(session));
done:
    return sample_disconnect(&session) && ok ? 0 : 1;
}
