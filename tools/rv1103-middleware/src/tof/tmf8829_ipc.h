#ifndef TMF8829_IPC_H
#define TMF8829_IPC_H

#include <stdint.h>
#include "tmf8829_frameparser.h"

#ifdef __cplusplus
extern "C" {
#endif

#define TMF8829_IPC_MAGIC        0x39464D54u /* "TMF9" little-endian */
#ifdef TMF_HOST_SIGNAL
#define TMF8829_IPC_VERSION 5u
#elif defined(TMF8829_DIAG08)
#define TMF8829_IPC_VERSION 4u
#else
#define TMF8829_IPC_VERSION 3u
#endif
#ifndef TMF8829_IPC_SOCKET_PATH
#define TMF8829_IPC_SOCKET_PATH  "/run/extrinsic_capture/tof.sock"
#endif
#define TMF8829_IPC_MAX_ROWS     32u
#define TMF8829_IPC_MAX_COLS     48u
#define TMF8829_IPC_MAX_ZONES    (TMF8829_IPC_MAX_ROWS * TMF8829_IPC_MAX_COLS)
#define TMF8829_IPC_MASK_BYTES   ((TMF8829_IPC_MAX_ZONES + 7u) / 8u)

enum tmf8829_ipc_flags {
    TMF8829_IPC_FRAME_VALID = 1u << 0,
    TMF8829_IPC_WARNING     = 1u << 1,
    TMF8829_IPC_DROPPED     = 1u << 2
};

typedef struct __attribute__((packed)) tmf8829_ipc_frame {
    uint32_t magic;
    uint16_t version;
    uint16_t header_size;
    uint32_t packet_size;
    uint32_t sequence;
    uint64_t monotonic_ns;
    uint32_t sensor_tick;
    uint16_t rows;
    uint16_t cols;
    uint8_t  peak_count;
    uint8_t  distance_unit; /* 0 = millimetres */
    uint16_t flags;
    uint32_t warning_flags;
    uint32_t dropped_frames;
    uint8_t  valid_mask[TMF8829_IPC_MASK_BYTES];
    uint16_t distance_mm[TMF8829_IPC_MAX_ZONES];
    uint16_t range_uq2[TMF8829_IPC_MAX_ZONES];
    uint8_t snr[TMF8829_IPC_MAX_ZONES];
    uint8_t fov_correction;
    int8_t temperature;
#ifdef TMF8829_DIAG08
    uint8_t raw_substatus[2];
    uint8_t aggregate_status;
    uint8_t reserved_diag;
#endif
#ifdef TMF_HOST_SIGNAL
    uint16_t signal[TMF8829_IPC_MAX_ZONES];
    uint8_t signal_present;
#endif
} tmf8829_ipc_frame_t;

#ifdef TMF_HOST_SIGNAL
_Static_assert(sizeof(tmf8829_ipc_frame_t) == 10995,
#elif defined(TMF8829_DIAG08)
_Static_assert(sizeof(tmf8829_ipc_frame_t) == 7922,
#else
_Static_assert(sizeof(tmf8829_ipc_frame_t) == 7918,
#endif
               "tmf8829_ipc_frame_t layout changed");

typedef struct tmf8829_ipc_server {
    int listen_fd;
    int client_fd;
    uint32_t sequence;
    uint32_t dropped_frames;
    char socket_path[108];
} tmf8829_ipc_server_t;

int tmf8829_ipc_server_open(tmf8829_ipc_server_t *server, const char *path);
void tmf8829_ipc_server_close(tmf8829_ipc_server_t *server);
void tmf8829_ipc_publish(const tmf8829FrameData_t *frame, void *userData);

int tmf8829_ipc_client_open(const char *path);
int tmf8829_ipc_client_read(int fd, tmf8829_ipc_frame_t *frame, int timeout_ms);
void tmf8829_ipc_client_close(int fd);

#ifdef __cplusplus
}
#endif

#endif
