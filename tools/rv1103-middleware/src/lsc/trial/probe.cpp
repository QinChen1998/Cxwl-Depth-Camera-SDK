// Verify RKAIQ actually opened the selected file and VI delivered a full RGB frame.
#include "rkmpi_h265_stream.h"
#include <sys/inotify.h>
#include <unistd.h>
#include <cstdio>
#include <cstdlib>
#include <string>

int main(int argc, char **argv) {
    if (argc != 3 || setenv("SC3336_TRIAL_DIR", argv[1], 1)) return 2;
    std::string path = std::string(argv[1]) + "/" + argv[2];
    int fd = inotify_init1(IN_NONBLOCK);
    if (fd < 0 || inotify_add_watch(fd, path.c_str(), IN_OPEN) < 0) return 1;
    auto stream = rkmpi_h265_stream_open(2304, 1296, 15, 4096, 0, 0, 0);
    if (!stream) return 1;
    rkmpi_rgb_frame_t frame{};
    unsigned dropped = 0;
    bool got = rkmpi_h265_stream_acquire_latest(stream, &frame, 5000, &dropped) == 1;
    bool full = got && frame.data && frame.width == 2304 && frame.height == 1296
                && frame.bytes >= 2304 * 1296 * 3 / 2;
    if (got) rkmpi_h265_stream_release(stream);
    alignas(inotify_event) char events[4096];
    bool opened = read(fd, events, sizeof(events)) >= (ssize_t)sizeof(inotify_event);
    rkmpi_h265_stream_close(stream);
    close(fd);
    if (!opened || !full) return 1;
    puts("SC3336_TRIAL_FRAME_OK");
    return 0;
}
