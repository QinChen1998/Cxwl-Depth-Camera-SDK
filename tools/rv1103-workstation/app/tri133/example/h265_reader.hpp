#pragma once
#include <winsock2.h>
#include <ws2tcpip.h>
#include <cstdint>
#include <chrono>
#include <thread>
#include <stdexcept>
#include <vector>

namespace tri {
// Board loopback TCP 8840 via ADB. One little-endian header per Annex B access unit.
struct HevcHeader {
    uint32_t magic;
    uint16_t version, header_bytes;
    uint32_t payload_bytes, sequence;
    uint64_t rgb_ns;
};
static_assert(sizeof(HevcHeader) == 24, "invalid HEVC header layout");

class HevcReader {
    SOCKET socket_ = INVALID_SOCKET;
    bool read_exact(void *out, int bytes, bool allow_eof = false) {
        int pos = 0;
        while (pos < bytes) {
            const int n = recv(socket_, static_cast<char *>(out) + pos, bytes - pos, 0);
            if (!n && !pos && allow_eof)
                return false;
            if (n <= 0)
                throw std::runtime_error("H265 incomplete access unit or timeout");
            pos += n;
        }
        return true;
    }

  public:
    HevcHeader header{};
    std::vector<uint8_t> annex_b;
    HevcReader(const HevcReader &) = delete;
    HevcReader &operator=(const HevcReader &) = delete;
    explicit HevcReader(uint16_t port, unsigned timeout_s = 90) {
        WSADATA w{};
        if (WSAStartup(MAKEWORD(2, 2), &w))
            throw std::runtime_error("Winsock");
        sockaddr_in a{};
        a.sin_family = AF_INET;
        a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        a.sin_port = htons(port);
        auto end = std::chrono::steady_clock::now() + std::chrono::seconds(timeout_s);
        while (std::chrono::steady_clock::now() < end) {
            socket_ = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
            if (socket_ == INVALID_SOCKET)
                break;
            DWORD timeout = 6500;
            int buf = 4 * 1024 * 1024;
            setsockopt(socket_, SOL_SOCKET, SO_RCVBUF, (const char *)&buf, sizeof buf);
            setsockopt(socket_, SOL_SOCKET, SO_RCVTIMEO, (const char *)&timeout, sizeof timeout);
            char byte;
            // ADB accepts before the board service starts. Wait for actual data.
            if (!connect(socket_, (sockaddr *)&a, sizeof a) && recv(socket_, &byte, 1, MSG_PEEK) == 1)
                return;
            closesocket(socket_);
            socket_ = INVALID_SOCKET;
            std::this_thread::sleep_for(std::chrono::milliseconds(80));
        }
        WSACleanup();
        throw std::runtime_error("H265 listener unavailable");
    }
    ~HevcReader() {
        closesocket(socket_);
        WSACleanup();
    }
    // At EOF the caller still needs to compare counts with the expected run.
    bool next() {
        if (!read_exact(&header, sizeof header, true))
            return false;
        if (header.magic != 0x35363248u || header.version != 1 || header.header_bytes != 24 ||
            !header.rgb_ns || header.payload_bytes < 5 || header.payload_bytes > 1492992)
            throw std::runtime_error("bad H265 header");
        annex_b.resize(header.payload_bytes);
        read_exact(annex_b.data(), static_cast<int>(annex_b.size()));
        if (annex_b[0] || annex_b[1] ||
            (annex_b[2] != 1 && (annex_b[2] != 0 || annex_b[3] != 1)))
            throw std::runtime_error("bad H265 Annex B start code");
        return true;
    }
};
} // namespace tri
