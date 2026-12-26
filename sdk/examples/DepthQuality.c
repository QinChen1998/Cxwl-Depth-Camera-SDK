/* Copy depth, SNR and valid data from the SAME callback.
 * Requires a camera; reports coverage and the first usable distance in a copied frame.
 * Check capabilities and all dimensions/strides before copying. */
#include "SampleSupport.h"
#include <math.h>
typedef struct Sample {
    float *metres;
    unsigned char *snr, *valid;
    uint32_t width, height, depth_type;
    uint64_t sequence;
    int received, malformed;
} Sample;
static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthFrameEx *packet)
{
    Sample *sample = (Sample *)user;
    const CxwlDepthImage *depth = &packet->frame.image;
    if (sample->received || packet->frame.stream != CXWL_DEPTH_STREAM_DEPTH
        || !packet->snr.data || !packet->valid_mask.data) return;
    if (!sample_image(depth, CXWL_DEPTH_PIXEL_F32_LE, 4)
        || !sample_image(&packet->snr, CXWL_DEPTH_PIXEL_U8, 1)
        || !sample_image(&packet->valid_mask, CXWL_DEPTH_PIXEL_U8, 1)
        || !sample_same_grid(depth, &packet->snr) || !sample_same_grid(depth, &packet->valid_mask)
        || depth->width != sample->width || depth->height != sample->height) {
        sample->malformed = 1; return;
    }
    if (CxwlDepth_CopyDepthImage(&packet->frame, sample->depth_type, sample->metres,
                                 (uint64_t)depth->width * depth->height * 4, depth->width * 4) != CXWL_DEPTH_OK) {
        sample->malformed = 1; return;
    }
    for (uint32_t row = 0; row < depth->height; ++row) {
        memcpy(sample->snr + row * depth->width, (const char *)packet->snr.data + row * packet->snr.row_stride_bytes, depth->width);
        memcpy(sample->valid + row * depth->width, (const char *)packet->valid_mask.data + row * packet->valid_mask.row_stride_bytes, depth->width);
    }
    sample->sequence = packet->frame.sequence; sample->received = 1;
}
int main(int argc, char **argv)
{
    const char *sn = NULL;
    uint32_t type = CXWL_DEPTH_RADIAL;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--sn") && i+1 < argc && *argv[i+1] && !sn) sn = argv[++i];
        else if (!strcmp(argv[i], "--depth-type") && i+1 < argc) {
            const char *name = argv[++i];
            if (!strcmp(name, "z")) type = CXWL_DEPTH_Z;
            else if (!strcmp(name, "radial")) type = CXWL_DEPTH_RADIAL;
            else { fputs("Expected radial or z\n", stderr); return 2; }
        } else { fputs("CxwlDepthQuality [--sn SN] [--depth-type radial|z]\n", stderr); return 2; }
    }
    sample_console();
    CxwlDepthDeviceManager *manager = NULL;
    CxwlDepthSession *session = NULL;
    CxwlDepthCapabilities caps = {0}; caps.size = sizeof(caps);
    Sample sample = {0};
    sample.depth_type = type;
    int success = 0;
    if (!sample_logging()) return 1;
    CxwlDepthResult r = CxwlDepth_GetCapabilities(&caps);
    if (r) { sample_failure(NULL, "GetCapabilities", r); return 1; }
    if (!caps.has_snr || !caps.has_valid_mask) { fputs("质量图不可用 / Quality images unavailable.\n", stderr); return 1; }
    const size_t count = (size_t)caps.depth_width * caps.depth_height;
    sample.width = caps.depth_width; sample.height = caps.depth_height;
    sample.metres = (float *)calloc(count, sizeof(float));
    sample.snr = (unsigned char *)malloc(count); sample.valid = (unsigned char *)malloc(count);
    if (!sample.metres || !sample.snr || !sample.valid) goto cleanup;
    r = sample_connect(&manager, sn, CXWL_DEPTH_BOARD, NULL, NULL, NULL, &session);
    if (r) { sample_failure(NULL, "Connect", r); goto cleanup; }
    r = CxwlDepth_SubscribeEx(session, receive, NULL, &sample);
    if (r) { sample_failure(session, "SubscribeEx", r); goto cleanup; }
    const uint64_t deadline = sample_deadline(SAMPLE_CAPTURE_TIMEOUT_MS);
    while (!sample.received && !sample.malformed && sample_now_ms() < deadline)
        if (!sample_poll(session)) break;
    success = sample.received && !sample.malformed;
    if (success) {
        size_t usable = 0, first = 0;
        for (size_t i = 0; i < count; ++i) {
            /* The sensor flag can be set even when the distance is missing (zero). */
            if (sample.valid[i] == 1 && isfinite(sample.metres[i]) && sample.metres[i] > 0) {
                if (!usable) first = i;
                ++usable;
            }
        }
        printf("帧 / Frame %llu: %zu/%zu 可用点 / usable points\n",
            (unsigned long long)sample.sequence, usable, count);
        printf("Depth type: %s\n", type == CXWL_DEPTH_Z ? "z" : "radial");
        if (usable)
            printf("(%zu, %zu) %.4f m, SNR %u, valid %u\n", first % sample.width, first / sample.width,
                sample.metres[first], (unsigned)sample.snr[first], (unsigned)sample.valid[first]);
        else sample_depth_help();
    } else fputs("质量帧超时或布局不匹配 / No quality frame before timeout, or image layout mismatch.\n", stderr);
cleanup:
    if (!sample_disconnect(&session) || !sample_close_manager(&manager)) success = 0;
    free(sample.metres); free(sample.snr); free(sample.valid);
    return success ? 0 : 1;
}
