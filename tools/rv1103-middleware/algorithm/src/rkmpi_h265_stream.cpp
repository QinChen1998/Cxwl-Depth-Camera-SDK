#include "rkmpi_h265_stream.h"

#include <arpa/inet.h>
#include <atomic>
#include <new>
#include <poll.h>
#include <errno.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

extern "C" {
#include "rk_mpi_mb.h"
#include "rk_mpi_sys.h"
#include "rk_mpi_venc.h"
#include "rk_mpi_vi.h"
}

#define H265_WIRE_MAGIC 0x35363248u
#define MAX_STREAM_PACKS 8
#define VENC_STREAM_BUFFER_BYTES 1492992u

typedef struct {
    uint32_t magic;
    uint16_t version;
    uint16_t header_bytes;
    uint32_t payload_bytes;
    uint32_t sequence;
    uint64_t monotonic_ns;
} h265_wire_header_t;

static_assert(sizeof(h265_wire_header_t) == 24, "H265 wire header ABI");

struct rkmpi_h265_stream {
    int vi_channel;
    int venc_channel;
    int server_fd;
    int client_fd;
    bool sys_initialized;
    bool vi_enabled;
    bool venc_created;
    bool venc_started;
    std::atomic<bool> running{false};
    std::atomic<unsigned> encoded{0};
    unsigned submitted = 0, rejected = 0, sent = 0, failed = 0;
    bool thread_started;
    pthread_t thread;
    void *aiq_lib;
    void *aiq;
    bool aiq_started;
    bool frame_held;
    VIDEO_FRAME_INFO_S held_frame;
};

template <typename T>
static T aiq_symbol(void *library, const char *name) {
    return reinterpret_cast<T>(dlsym(library, name));
}

static int init_aiq(rkmpi_h265_stream *s, unsigned width, unsigned height) {
    s->aiq_lib = dlopen("librkaiq.so", RTLD_NOW | RTLD_GLOBAL);
    if (!s->aiq_lib)
        return -1;
    auto sensor_name = aiq_symbol<const char *(*)(const char *)>(
        s->aiq_lib, "rk_aiq_uapi2_sysctl_getBindedSnsEntNmByVd");
    auto preinit = aiq_symbol<int (*)(const char *, const char *, const char *)>(
        s->aiq_lib, "rk_aiq_uapi2_sysctl_preInit_scene");
    auto init = aiq_symbol<void *(*)(const char *, const char *, void *, void *)>(
        s->aiq_lib, "rk_aiq_uapi2_sysctl_init");
    auto prepare = aiq_symbol<int (*)(void *, uint32_t, uint32_t, int)>(
        s->aiq_lib, "rk_aiq_uapi2_sysctl_prepare");
    auto start = aiq_symbol<int (*)(void *)>(s->aiq_lib,
                                             "rk_aiq_uapi2_sysctl_start");
    if (!sensor_name || !preinit || !init || !prepare || !start)
        return -1;
    const char *sensor = sensor_name("/dev/video11");
    if (!sensor || preinit(sensor, "normal", "day") < 0)
        return -1;
    s->aiq = init(sensor, "/oem/usr/share/iqfiles", nullptr, nullptr);
    if (!s->aiq || prepare(s->aiq, width, height, 0) < 0 || start(s->aiq) < 0)
        return -1;
    s->aiq_started = true;
    return 0;
}

static void close_aiq(rkmpi_h265_stream *s) {
    if (s->aiq_started) {
        auto stop = aiq_symbol<int (*)(void *, bool)>(
            s->aiq_lib, "rk_aiq_uapi2_sysctl_stop");
        if (stop)
            stop(s->aiq, false);
    }
    if (s->aiq) {
        auto deinit = aiq_symbol<void (*)(void *)>(
            s->aiq_lib, "rk_aiq_uapi2_sysctl_deinit");
        if (deinit)
            deinit(s->aiq);
    }
    if (s->aiq_lib)
        dlclose(s->aiq_lib);
    s->aiq_started = false;
    s->aiq = nullptr;
    s->aiq_lib = nullptr;
}

static int send_all(int fd, const void *data, size_t bytes) {
    const uint8_t *p = static_cast<const uint8_t *>(data);
    while (bytes) {
        ssize_t n = send(fd, p, bytes, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            pollfd out{fd, POLLOUT, 0};
            if (poll(&out, 1, 100) > 0 && (out.revents & POLLOUT))
                continue;
        }
        if (n <= 0)
            return -1;
        p += n;
        bytes -= static_cast<size_t>(n);
    }
    return 0;
}

static void disconnect_client(rkmpi_h265_stream *s) {
    if (s->client_fd >= 0)
        close(s->client_fd);
    s->client_fd = -1;
}

static int listen_local(rkmpi_h265_stream *s, unsigned port) {
    s->server_fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (s->server_fd < 0)
        return -1;
    int one = 1;
    setsockopt(s->server_fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons(static_cast<uint16_t>(port));
    if (bind(s->server_fd, reinterpret_cast<sockaddr *>(&address), sizeof(address)) < 0 ||
        listen(s->server_fd, 1) < 0) {
        fprintf(stderr, "H265 bind/listen port=%u errno=%d\n", port, errno);
        return -1;
    }
    return 0;
}

static void accept_client(rkmpi_h265_stream *s) {
    if (s->client_fd >= 0)
        return;
    s->client_fd = accept4(s->server_fd, nullptr, nullptr,
                           SOCK_CLOEXEC | SOCK_NONBLOCK);
    if (s->client_fd >= 0 && s->encoded.load() > 0)
        RK_MPI_VENC_RequestIDR(s->venc_channel, RK_TRUE);
    if (s->client_fd < 0 && errno != EAGAIN && errno != EWOULDBLOCK)
        fprintf(stderr, "RKMPI H265 accept failed errno=%d\n", errno);
}

static void *stream_thread(void *opaque) {
    rkmpi_h265_stream *s = static_cast<rkmpi_h265_stream *>(opaque);
    VENC_PACK_S packs[MAX_STREAM_PACKS];
    memset(packs, 0, sizeof(packs));

    while (s->running) {
        VENC_STREAM_S stream;
        memset(&stream, 0, sizeof(stream));
        stream.pstPack = packs;
        stream.u32PackCount = MAX_STREAM_PACKS;
        RK_S32 ret = RK_MPI_VENC_GetStream(s->venc_channel, &stream, 200);
        if (ret != RK_SUCCESS)
            continue;

        accept_client(s);
        if (s->client_fd >= 0 && stream.u32PackCount > 0 && stream.u32PackCount <= MAX_STREAM_PACKS) {
            uint64_t pts_us = 0;
            uint64_t payload = 0;
            for (RK_U32 i = 0; i < stream.u32PackCount; ++i) {
                const auto &pack = stream.pstPack[i];
                // This RV1103 BSP maps the pack itself. u32Offset is its offset in
                // the encoder ring, already reflected in Handle2VirAddr().
                if (!pack.pMbBlk || !pack.u32Len ||
                    pack.u32Len > RK_MPI_MB_GetSize(pack.pMbBlk)) {
                    payload = 0;
                    break;
                }
                payload += pack.u32Len;
                if (!i)
                    pts_us = stream.pstPack[i].u64PTS;
            }
            if (!payload || payload > VENC_STREAM_BUFFER_BYTES) {
                fprintf(stderr, "H265 invalid packet seq=%u\n", stream.u32Seq);
                ++s->failed;
                disconnect_client(s);
            } else {
                h265_wire_header_t header = {
                    H265_WIRE_MAGIC, 1, sizeof(header),
                    static_cast<uint32_t>(payload), stream.u32Seq,
                    pts_us * 1000ULL
                };
                bool failed = send_all(s->client_fd, &header, sizeof(header)) < 0;
                for (RK_U32 i = 0; !failed && i < stream.u32PackCount; ++i) {
                    uint8_t *base = static_cast<uint8_t *>(
                        RK_MPI_MB_Handle2VirAddr(stream.pstPack[i].pMbBlk));
                    if (!base || send_all(s->client_fd,
                                          base, stream.pstPack[i].u32Len) < 0)
                        failed = true;
                }
                if (failed) {
                    fprintf(stderr, "H265 send failed seq=%u errno=%d\n", stream.u32Seq, errno);
                    ++s->failed;
                    disconnect_client(s);
                } else {
                    ++s->sent;
                }
            }
        }
        RK_MPI_VENC_ReleaseStream(s->venc_channel, &stream);
        ++s->encoded;
    }
    return nullptr;
}

static int init_vi(rkmpi_h265_stream *s, unsigned width, unsigned height) {
    VI_DEV_ATTR_S dev_attr;
    memset(&dev_attr, 0, sizeof(dev_attr));
    RK_S32 ret = RK_MPI_VI_GetDevAttr(0, &dev_attr);
    if (ret == RK_ERR_VI_NOT_CONFIG) {
        ret = RK_MPI_VI_SetDevAttr(0, &dev_attr);
        if (ret != RK_SUCCESS)
            return -1;
    } else if (ret != RK_SUCCESS) {
        return -1;
    }

    if (RK_MPI_VI_GetDevIsEnable(0) != RK_SUCCESS) {
        if (RK_MPI_VI_EnableDev(0) != RK_SUCCESS)
            return -1;
        VI_DEV_BIND_PIPE_S bind_pipe;
        memset(&bind_pipe, 0, sizeof(bind_pipe));
        bind_pipe.u32Num = 1;
        bind_pipe.PipeId[0] = 0;
        bind_pipe.bDataOffline = RK_FALSE;
        if (RK_MPI_VI_SetDevBindPipe(0, &bind_pipe) != RK_SUCCESS)
            return -1;
    }

    VI_CHN_ATTR_S attr;
    memset(&attr, 0, sizeof(attr));
    attr.stIspOpt.u32BufCount = 2;
    attr.stIspOpt.enMemoryType = VI_V4L2_MEMORY_TYPE_DMABUF;
    attr.stIspOpt.stMaxSize.u32Width = width;
    attr.stIspOpt.stMaxSize.u32Height = height;
    attr.stSize.u32Width = width;
    attr.stSize.u32Height = height;
    attr.enPixelFormat = RK_FMT_YUV420SP;
    attr.enCompressMode = COMPRESS_MODE_NONE;
    // The pair and VENC share one VI buffer. Rockit requires depth < buffer count.
    attr.u32Depth = 1;
    RK_S32 ret_attr = RK_MPI_VI_SetChnAttr(0, s->vi_channel, &attr);
    if (ret_attr != RK_SUCCESS) {
        fprintf(stderr, "RK_MPI_VI_SetChnAttr(%d) failed: %#x\n",
                s->vi_channel, ret_attr);
        return -1;
    }

    RK_S32 ret_enable = RK_MPI_VI_EnableChn(0, s->vi_channel);
    if (ret_enable != RK_SUCCESS) {
        fprintf(stderr, "RK_MPI_VI_EnableChn(%d) failed: %#x\n",
                s->vi_channel, ret_enable);
        return -1;
    }
    s->vi_enabled = true;
    return 0;
}

static int init_venc(rkmpi_h265_stream *s, unsigned width, unsigned height,
                     unsigned fps, unsigned kbps) {
    VENC_CHN_ATTR_S attr;
    memset(&attr, 0, sizeof(attr));
    attr.stVencAttr.enType = RK_VIDEO_ID_HEVC;
    attr.stVencAttr.enPixelFormat = RK_FMT_YUV420SP;
    attr.stVencAttr.u32MaxPicWidth = width;
    attr.stVencAttr.u32MaxPicHeight = height;
    attr.stVencAttr.u32PicWidth = width;
    attr.stVencAttr.u32PicHeight = height;
    attr.stVencAttr.u32VirWidth = width;
    attr.stVencAttr.u32VirHeight = height;
    attr.stVencAttr.u32StreamBufCnt = 2;
    attr.stVencAttr.u32BufSize = VENC_STREAM_BUFFER_BYTES;
    attr.stVencAttr.bByFrame = RK_TRUE;
    attr.stVencAttr.enMirror = MIRROR_NONE;
    attr.stRcAttr.enRcMode = VENC_RC_MODE_H265CBR;
    attr.stRcAttr.stH265Cbr.u32Gop = fps;
    attr.stRcAttr.stH265Cbr.u32SrcFrameRateNum = fps;
    attr.stRcAttr.stH265Cbr.u32SrcFrameRateDen = 1;
    attr.stRcAttr.stH265Cbr.fr32DstFrameRateNum = fps;
    attr.stRcAttr.stH265Cbr.fr32DstFrameRateDen = 1;
    attr.stRcAttr.stH265Cbr.u32BitRate = kbps;
    attr.stRcAttr.stH265Cbr.u32StatTime = 1;
    RK_S32 ret_create = RK_MPI_VENC_CreateChn(s->venc_channel, &attr);
    if (ret_create != RK_SUCCESS) {
        fprintf(stderr, "RK_MPI_VENC_CreateChn(%d) failed: %#x\n",
                s->venc_channel, ret_create);
        return -1;
    }
    s->venc_created = true;

    VENC_CHN_REF_BUF_SHARE_S share;
    memset(&share, 0, sizeof(share));
    share.bEnable = RK_TRUE;
    if (RK_MPI_VENC_SetChnRefBufShareAttr(s->venc_channel, &share) != RK_SUCCESS)
        return -1;

    VENC_RECV_PIC_PARAM_S receive;
    memset(&receive, 0, sizeof(receive));
    receive.s32RecvPicNum = -1;
    if (RK_MPI_VENC_StartRecvFrame(s->venc_channel, &receive) != RK_SUCCESS)
        return -1;
    s->venc_started = true;
    return 0;
}

extern "C" rkmpi_h265_stream_t *rkmpi_h265_stream_open(
    unsigned width, unsigned height, unsigned fps, unsigned kbps,
    unsigned port, int vi_channel, int venc_channel) {
    if (!width || !height || !fps || !kbps) {
        errno = EINVAL;
        return nullptr;
    }
    rkmpi_h265_stream *s = new (std::nothrow) rkmpi_h265_stream{};
    if (!s)
        return nullptr;
    s->vi_channel = vi_channel;
    s->venc_channel = venc_channel;
    s->server_fd = -1;
    s->client_fd = -1;

    if (init_aiq(s, width, height) < 0)
        goto fail;
    if (RK_MPI_SYS_Init() != RK_SUCCESS)
        goto fail;
    s->sys_initialized = true;
    if (init_vi(s, width, height) < 0 || (port && init_venc(s, width, height, fps, kbps) < 0))
        goto fail;
    // Let an early receiver queue during AE warmup. Keep all VI warmup frames out of the stream.
    if (port && listen_local(s, port) < 0)
        goto fail;

    if (getenv("RV1103_SYNC_MODE") && strcmp(getenv("RV1103_SYNC_MODE"), "phase") == 0) {
        for(int n=0;n<90;n++) {
            VIDEO_FRAME_INFO_S warm{};
            if(RK_MPI_VI_GetChnFrame(0,s->vi_channel,&warm,1000)!=RK_SUCCESS) goto fail;
            RK_MPI_VI_ReleaseChnFrame(0,s->vi_channel,&warm);
        }
        auto lock=aiq_symbol<int (*)(void *,bool)>(s->aiq_lib,"rk_aiq_uapi2_setAeLock");
        int rc=lock?lock(s->aiq,true):-999;
        printf("SYNC_AE_LOCK rc=%d warm_frames=90\n",rc); fflush(stdout);
        if(rc) goto fail;
        if(const char *path=getenv("SYNC_AE_READY_FILE")) {FILE *f=fopen(path,"w"); if(!f)goto fail; fputs("ready\n",f);fclose(f);}
    }
    if (!port) { fprintf(stderr, "RGB raw acquisition ready (H265 disabled)\n"); return s; }

    s->running = true;
    if (pthread_create(&s->thread, nullptr, stream_thread, s) != 0)
        goto fail;
    s->thread_started = true;
    fprintf(stderr,
            "RKMPI H265 ready VI[%d] -> VENC[%d] tcp://127.0.0.1:%u "
            "%ux%u@%u %ukbps\n",
            vi_channel, venc_channel, port, width, height, fps, kbps);
    return s;

fail:
    rkmpi_h265_stream_close(s);
    return nullptr;
}

extern "C" int rkmpi_h265_stream_acquire_latest(
    rkmpi_h265_stream_t *opaque, rkmpi_rgb_frame_t *frame,
    int timeout_ms, unsigned int *dropped) {
    rkmpi_h265_stream *s = opaque;
    if (!s || !frame || s->frame_held) {
        errno = EINVAL;
        return -1;
    }
    VIDEO_FRAME_INFO_S selected;
    memset(&selected, 0, sizeof(selected));
    RK_S32 ret = RK_MPI_VI_GetChnFrame(0, s->vi_channel, &selected, timeout_ms);
    if (ret != RK_SUCCESS)
        return 0;
    unsigned count = 0;
    for (;;) {
        VIDEO_FRAME_INFO_S next;
        memset(&next, 0, sizeof(next));
        if (RK_MPI_VI_GetChnFrame(0, s->vi_channel, &next, 0) != RK_SUCCESS)
            break;
        RK_MPI_VI_ReleaseChnFrame(0, s->vi_channel, &selected);
        selected = next;
        ++count;
    }
    VIDEO_FRAME_S &v = selected.stVFrame;
    void *address = RK_MPI_MB_Handle2VirAddr(v.pMbBlk);
    int fd = RK_MPI_MB_Handle2Fd(v.pMbBlk);
    if (!address || fd < 0 || v.u32Width != 2304 || v.u32Height != 1296 ||
        v.u32VirWidth != 2304 || v.enPixelFormat != RK_FMT_YUV420SP ||
        v.enCompressMode != COMPRESS_MODE_NONE) {
        RK_MPI_VI_ReleaseChnFrame(0, s->vi_channel, &selected);
        errno = EPROTO;
        return -1;
    }
    s->held_frame = selected;
    s->frame_held = true;
    // Send exactly the VI buffer selected for TRI1, preserving its PTS.
    // A slow encoder must never stall the ToF/IMU acquisition loop.
    if (s->venc_started) {
        const auto rc = RK_MPI_VENC_SendFrame(s->venc_channel, &s->held_frame, 0);
        if (rc == RK_SUCCESS)
            ++s->submitted;
        else if (++s->rejected <= 3)
            fprintf(stderr, "H265 submit failed rc=%#x pts_us=%llu\n", rc, (unsigned long long)v.u64PTS);
    }
    frame->data = static_cast<const uint8_t *>(address);
    frame->monotonic_ns = v.u64PTS * 1000ULL;
    frame->sequence = v.u32TimeRef;
    frame->width = v.u32Width;
    frame->height = v.u32Height;
    frame->stride = v.u32VirWidth;
    frame->bytes = v.u32VirWidth * v.u32VirHeight * 3 / 2;
    frame->flags = v.u32FrameFlag;
    frame->dma_fd = fd;
    if (dropped)
        *dropped = count;
    return 1;
}

extern "C" void rkmpi_h265_stream_release(rkmpi_h265_stream_t *opaque) {
    rkmpi_h265_stream *s = opaque;
    if (!s || !s->frame_held)
        return;
    RK_MPI_VI_ReleaseChnFrame(0, s->vi_channel, &s->held_frame);
    memset(&s->held_frame, 0, sizeof(s->held_frame));
    s->frame_held = false;
}

extern "C" void rkmpi_h265_stream_close(rkmpi_h265_stream_t *opaque) {
    rkmpi_h265_stream *s = opaque;
    if (!s)
        return;
    for (int n = 0; s->thread_started && s->encoded.load() < s->submitted && n < 100; ++n)
        usleep(5000);
    s->running = false;
    if (s->thread_started)
        pthread_join(s->thread, nullptr);
    disconnect_client(s);
    if (s->server_fd >= 0)
        close(s->server_fd);
    rkmpi_h265_stream_release(s);



    if (s->thread_started)
        fprintf(stderr, "H265_STATS submitted=%u rejected=%u encoded=%u sent=%u failed=%u\n",
                s->submitted, s->rejected, s->encoded.load(), s->sent, s->failed);
    if (s->venc_started)
        RK_MPI_VENC_StopRecvFrame(s->venc_channel);
    if (s->venc_created)
        RK_MPI_VENC_DestroyChn(s->venc_channel);
    if (s->vi_enabled)
        RK_MPI_VI_DisableChn(0, s->vi_channel);
    if (s->sys_initialized)
        RK_MPI_SYS_Exit();
    close_aiq(s);
    delete s;
}
