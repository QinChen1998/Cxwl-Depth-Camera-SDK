#ifndef RKMPI_H265_STREAM_H
#define RKMPI_H265_STREAM_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct rkmpi_h265_stream rkmpi_h265_stream_t;

typedef struct rkmpi_rgb_frame {
    const uint8_t *data;
    uint64_t monotonic_ns;
    uint32_t sequence;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t bytes;
    uint32_t flags;
    int dma_fd;
} rkmpi_rgb_frame_t;

/* port=0 selects raw RGB capture without VENC/TCP allocation. */
rkmpi_h265_stream_t *rkmpi_h265_stream_open(unsigned int width,
                                             unsigned int height,
                                             unsigned int fps,
                                             unsigned int bitrate_kbps,
                                             unsigned int port,
                                             int vi_channel,
                                             int venc_channel);
void rkmpi_h265_stream_close(rkmpi_h265_stream_t *stream);
int rkmpi_h265_stream_acquire_latest(rkmpi_h265_stream_t *stream,
                                      rkmpi_rgb_frame_t *frame,
                                      int timeout_ms,
                                      unsigned int *dropped);
void rkmpi_h265_stream_release(rkmpi_h265_stream_t *stream);

#ifdef __cplusplus
}
#endif

#endif
