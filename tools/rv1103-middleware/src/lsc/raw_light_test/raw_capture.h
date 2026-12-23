#include <sys/mman.h>
#include <poll.h>
#include <memory>

void checked(int rc, const char *what) {
    if (rc < 0) throw std::runtime_error(std::string(what) + ": " + std::strerror(errno));
}
void sensor_controls(const char *phase) {
    const int fd = open("/dev/v4l-subdev2", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return;
    for (const unsigned id : {V4L2_CID_EXPOSURE, V4L2_CID_ANALOGUE_GAIN, V4L2_CID_VBLANK}) {
        v4l2_control c{}; c.id = id;
        if (ioctl(fd, VIDIOC_G_CTRL, &c) == 0)
            std::fprintf(stderr, "CONTROL phase=%s id=%u value=%d\n", phase, id, c.value);
    }
    close(fd);
}
struct FixedControls {
    int fd=-1, exposure=0, gain=0, pattern=0;
    bool saved=false;
    FixedControls() {
        fd=open("/dev/v4l-subdev2",O_RDWR|O_CLOEXEC);
        checked(fd,"open sensor controls");
        v4l2_control c{}; c.id=V4L2_CID_EXPOSURE;
        checked(ioctl(fd,VIDIOC_G_CTRL,&c),"get exposure"); exposure=c.value;
        c.id=V4L2_CID_ANALOGUE_GAIN;
        checked(ioctl(fd,VIDIOC_G_CTRL,&c),"get gain"); gain=c.value;
        c.id=V4L2_CID_TEST_PATTERN;
        checked(ioctl(fd,VIDIOC_G_CTRL,&c),"get test pattern"); pattern=c.value; saved=true;
    }
    void set(unsigned id,int value) {
        v4l2_control c{}; c.id=id;c.value=value;
        checked(ioctl(fd,VIDIOC_S_CTRL,&c),"set fixed control");
        checked(ioctl(fd,VIDIOC_G_CTRL,&c),"verify fixed control");
        if(c.value!=value) throw std::runtime_error("control readback differs");
    }
    ~FixedControls() {
        if(saved) {
            v4l2_control c{}; c.id=V4L2_CID_EXPOSURE;c.value=exposure;
            int a=ioctl(fd,VIDIOC_S_CTRL,&c);
            c.id=V4L2_CID_ANALOGUE_GAIN;c.value=gain;
            int b=ioctl(fd,VIDIOC_S_CTRL,&c);
            c.id=V4L2_CID_TEST_PATTERN;c.value=pattern;
            int d=ioctl(fd,VIDIOC_S_CTRL,&c);
            std::fprintf(stderr,"CONTROLS_RESTORED exposure=%d gain=%d pattern=%d result=%d,%d,%d\n",exposure,gain,pattern,a,b,d);
        }
        if(fd>=0) close(fd);
    }
};
struct RawCapture {
    int fd = -1;
    void *data = MAP_FAILED;
    size_t length = 0;
    void *maps[2] = {MAP_FAILED, MAP_FAILED};
    size_t lengths[2] = {0,0};
    bool streaming = false;
    v4l2_format format{};
    v4l2_buffer buffer{};
    v4l2_plane plane{};
    RawCapture() = default;
    void init() {
        fd = open("/dev/video0", O_RDWR | O_NONBLOCK | O_CLOEXEC);
        checked(fd, "open raw");
        format.type = V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;
        checked(ioctl(fd, VIDIOC_G_FMT, &format), "raw format");
        const auto &p = format.fmt.pix_mp;
        if (p.width != 2304 || p.height != 1296 || p.pixelformat != V4L2_PIX_FMT_SBGGR10 || p.num_planes != 1)
            throw std::runtime_error("unexpected raw format");
        std::fprintf(stderr, "RAW_FORMAT width=%u height=%u fourcc=%u stride=%u size=%u\n", p.width,p.height,p.pixelformat,p.plane_fmt[0].bytesperline,p.plane_fmt[0].sizeimage);
        v4l2_requestbuffers req{};
        req.type = format.type; req.memory = V4L2_MEMORY_MMAP; req.count = 2;
        checked(ioctl(fd, VIDIOC_REQBUFS, &req), "raw reqbufs");
        if (req.count != 2) throw std::runtime_error("unexpected raw buffer count");
        buffer.type = format.type; buffer.memory = V4L2_MEMORY_MMAP;
        buffer.length = 1; buffer.m.planes = &plane;
        for (unsigned i=0;i<2;++i) {
            buffer.index=i;
            checked(ioctl(fd, VIDIOC_QUERYBUF, &buffer), "raw querybuf");
            lengths[i] = plane.length;
            maps[i] = mmap(nullptr, lengths[i], PROT_READ | PROT_WRITE, MAP_SHARED, fd, plane.m.mem_offset);
            if (maps[i] == MAP_FAILED) throw std::runtime_error("raw mmap failed");
            checked(ioctl(fd, VIDIOC_QBUF, &buffer), "raw qbuf");
        }
        auto type = format.type;
        checked(ioctl(fd, VIDIOC_STREAMON, &type), "raw streamon");
        streaming = true;
    }
    ~RawCapture() {
        if (streaming) { auto type = format.type; ioctl(fd, VIDIOC_STREAMOFF, &type); }
        for (unsigned i=0;i<2;++i) if (maps[i] != MAP_FAILED) munmap(maps[i], lengths[i]);
        if (fd >= 0) close(fd);
    }
    void get() {
        pollfd p{fd, POLLIN, 0};
        if (poll(&p, 1, 5000) <= 0) throw std::runtime_error("raw frame timeout");
        checked(ioctl(fd, VIDIOC_DQBUF, &buffer), "raw dqbuf");
        if (buffer.index >= 2) throw std::runtime_error("raw index invalid");
        data=maps[buffer.index]; length=lengths[buffer.index];
        if ((buffer.flags & V4L2_BUF_FLAG_ERROR) || plane.bytesused != format.fmt.pix_mp.plane_fmt[0].sizeimage || plane.bytesused > length)
            throw std::runtime_error("invalid RAW payload");
    }
    void put() { checked(ioctl(fd, VIDIOC_QBUF, &buffer), "raw requeue"); }
};
