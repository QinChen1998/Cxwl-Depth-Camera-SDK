#include "warning_policy.h"
#include "tmf8829_ipc.h"

#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
extern void tmf8829_request_stop(void);

static int set_nonblocking(int fd)
{
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags < 0)
        return -1;
    return fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

int tmf8829_ipc_server_open(tmf8829_ipc_server_t *server, const char *path)
{
    struct sockaddr_un address;

    if (server == NULL || path == NULL || path[0] == '\0')
        return -EINVAL;
    if (strlen(path) >= sizeof(address.sun_path))
        return -ENAMETOOLONG;

    memset(server, 0, sizeof(*server));
    server->listen_fd = -1;
    server->client_fd = -1;
    strncpy(server->socket_path, path, sizeof(server->socket_path) - 1);

    server->listen_fd = socket(AF_UNIX, SOCK_SEQPACKET, 0);
    if (server->listen_fd < 0)
        return -errno;

    memset(&address, 0, sizeof(address));
    address.sun_family = AF_UNIX;
    strncpy(address.sun_path, path, sizeof(address.sun_path) - 1);
    unlink(path);

    if (bind(server->listen_fd, (struct sockaddr *)&address, sizeof(address)) < 0)
        goto fail;
    if (chmod(path, 0660) < 0)
        goto fail;
    if (listen(server->listen_fd, 1) < 0)
        goto fail;
    if (set_nonblocking(server->listen_fd) < 0)
        goto fail;

    return 0;

fail:
    {
        int result = -errno;
        tmf8829_ipc_server_close(server);
        return result;
    }
}

void tmf8829_ipc_server_close(tmf8829_ipc_server_t *server)
{
    if (server == NULL)
        return;
    if (server->client_fd >= 0)
        close(server->client_fd);
    if (server->listen_fd >= 0)
        close(server->listen_fd);
    if (server->socket_path[0] != '\0')
        unlink(server->socket_path);
    server->client_fd = -1;
    server->listen_fd = -1;
}

static void accept_client(tmf8829_ipc_server_t *server)
{
    int fd;

    if (server->client_fd >= 0)
        return;

    fd = accept(server->listen_fd, NULL, NULL);
    if (fd < 0)
        return;

    if (set_nonblocking(fd) < 0)
    {
        close(fd);
        return;
    }
    server->client_fd = fd;
}

void tmf8829_ipc_publish(const tmf8829FrameData_t *frame, void *userData)
{
    tmf8829_ipc_server_t *server = (tmf8829_ipc_server_t *)userData;
    tmf8829_ipc_frame_t packet;
    struct timespec now;
    int row, col, zone_count;
    ssize_t sent;

    if (frame == NULL || server == NULL || server->listen_fd < 0)
        return;
    if (frame->numRows <= 0 || frame->numCols <= 0)
        return;
    zone_count = frame->numRows * frame->numCols;
    if (frame->numRows > (int)TMF8829_IPC_MAX_ROWS ||
        frame->numCols > (int)TMF8829_IPC_MAX_COLS ||
        zone_count > (int)TMF8829_IPC_MAX_ZONES)
        return;

    ++server->sequence;

    memset(&packet, 0, sizeof(packet));
    packet.magic = TMF8829_IPC_MAGIC;
    packet.version = TMF8829_IPC_VERSION;
    packet.header_size = (uint16_t)offsetof(tmf8829_ipc_frame_t, valid_mask);
    packet.packet_size = sizeof(packet);
    packet.sequence = server->sequence;
    if (clock_gettime(CLOCK_MONOTONIC, &now) == 0)
        packet.monotonic_ns = (uint64_t)now.tv_sec * 1000000000ULL + (uint64_t)now.tv_nsec;
    packet.sensor_tick = frame->systick;
    packet.rows = (uint16_t)frame->numRows;
    packet.cols = (uint16_t)frame->numCols;
    packet.fov_correction = frame->fov_correction;
    packet.temperature = frame->temperature;
    packet.peak_count = 1;
    packet.distance_unit = 0;
    packet.warning_flags = frame->warnings;
#ifdef TMF8829_DIAG08
    memcpy(packet.raw_substatus, frame->raw_substatus, 2);
    packet.aggregate_status = frame->frameStatus;
#endif
    packet.dropped_frames = server->dropped_frames;
    if ((frame->frameStatus & TMF8829_FRAME_VALID) != 0)
        packet.flags |= TMF8829_IPC_FRAME_VALID;
    if (frame->warnings != 0)
        packet.flags |= TMF8829_IPC_WARNING;
    if (server->dropped_frames != 0)
        packet.flags |= TMF8829_IPC_DROPPED;

    for (row = 0; row < frame->numRows; ++row)
    {
        for (col = 0; col < frame->numCols; ++col)
        {
            int index = row * frame->numCols + col;
            const tmf8829PixelResult_t *pixel = &frame->pixelResults[index];
            packet.distance_mm[index] = pixel->peaks[0].distance;
            packet.range_uq2[index] = pixel->peaks[0].range_uq2;
            packet.snr[index] = pixel->peaks[0].snr;
#ifdef TMF_HOST_SIGNAL
            packet.signal[index] = pixel->peaks[0].signal;
            /* Field presence follows the verified result format. */
            packet.signal_present = frame->signal_present;
#endif
            if (pixel->numPeaks > 0)
                packet.valid_mask[index / 8] |= (uint8_t)(1u << (index % 8));
        }
    }

    /* Observe every completed frame before subscriber/drop/pairing selection. */
    {
        const char *run = getenv("CANONICAL_RUN_ID");
        unsigned good = 0;
        if (run && strspn(run,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != strlen(run)) run = "invalid_run_id";
        for (row=0; row<zone_count; ++row)
            good += !!((packet.valid_mask[row/8]>>(row%8))&1) && packet.snr[row]>=6 && packet.range_uq2[row]>=400 && packet.range_uq2[row]<=40000;
        if (run || frame->warnings) {
            fprintf(stderr,"TOF_ALL {\"run_id\":\"%s\",\"pid\":%ld,\"monotonic_ns\":%llu,\"sequence\":%u,\"frame_number\":%u,\"sensor_tick\":%u,\"raw_frame_status\":%u,\"warnings\":%u,\"rows\":%u,\"cols\":%u,\"F\":%u,\"temperature\":%d,\"good_zones\":%u,\"dropped\":%u,\"packet_bytes\":%u,\"complete\":true,\"decision\":\"observe\"}\n",run?run:"unidentified",(long)getpid(),(unsigned long long)packet.monotonic_ns,packet.sequence,frame->frameNumber,packet.sensor_tick,frame->frameStatus,frame->warnings,packet.rows,packet.cols,packet.fov_correction,packet.temperature,good,packet.dropped_frames,(unsigned)sizeof(packet));
            fflush(stderr);
        }
        if (tmf8829_warning_fatal(frame->warnings)) {
            /* Latch stop in the driver even when no IPC consumer exists. */
            fprintf(stderr,"TOF_WARNING run_id=%s monotonic_ns=%llu sequence=%u raw_status=0x%02x warnings=0x%02x\n",run?run:"unidentified",(unsigned long long)packet.monotonic_ns,packet.sequence,frame->frameStatus,frame->warnings);
            fflush(stderr);
            tmf8829_request_stop();
        }
    }
    accept_client(server);
    if (server->client_fd < 0)
        return;

    sent = send(server->client_fd, &packet, sizeof(packet), MSG_DONTWAIT | MSG_NOSIGNAL);
    if (sent == (ssize_t)sizeof(packet))
        return;

    if (sent < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
    {
        ++server->dropped_frames;
        return;
    }

    close(server->client_fd);
    server->client_fd = -1;
}

int tmf8829_ipc_client_open(const char *path)
{
    struct sockaddr_un address;
    int fd;

    if (path == NULL || path[0] == '\0')
        return -EINVAL;
    if (strlen(path) >= sizeof(address.sun_path))
        return -ENAMETOOLONG;

    fd = socket(AF_UNIX, SOCK_SEQPACKET, 0);
    if (fd < 0)
        return -errno;

    memset(&address, 0, sizeof(address));
    address.sun_family = AF_UNIX;
    strncpy(address.sun_path, path, sizeof(address.sun_path) - 1);
    if (connect(fd, (struct sockaddr *)&address, sizeof(address)) < 0)
    {
        int result = -errno;
        close(fd);
        return result;
    }
    return fd;
}

int tmf8829_ipc_client_read(int fd, tmf8829_ipc_frame_t *frame, int timeout_ms)
{
    struct pollfd pfd;
    ssize_t received;
    int result;

    if (fd < 0 || frame == NULL)
        return -EINVAL;

    pfd.fd = fd;
    pfd.events = POLLIN;
    pfd.revents = 0;
    result = poll(&pfd, 1, timeout_ms);
    if (result == 0)
        return -ETIMEDOUT;
    if (result < 0)
        return -errno;
    if ((pfd.revents & POLLIN) == 0)
        return -ENOTCONN;

    received = recv(fd, frame, sizeof(*frame), 0);
    if (received == 0)
        return -ENOTCONN;
    if (received < 0)
        return -errno;
    if (received != (ssize_t)sizeof(*frame) ||
        frame->magic != TMF8829_IPC_MAGIC ||
        frame->version != TMF8829_IPC_VERSION ||
        frame->packet_size != sizeof(*frame))
        return -EPROTO;
    return 0;
}

void tmf8829_ipc_client_close(int fd)
{
    if (fd >= 0)
        close(fd);
}
