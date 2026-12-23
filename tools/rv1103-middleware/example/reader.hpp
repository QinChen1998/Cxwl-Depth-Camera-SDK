#pragma once
#include "../src/tri.h"
#include "../include/tri_config.hpp"
#include <winsock2.h>
#include <ws2tcpip.h>
#include <stdexcept>
#include <thread>
#include <chrono>
#include <cstring>

// Single ordered stream, little endian. Do not retain references across next().
class Reader {
    SOCKET s = INVALID_SOCKET;
    void read_exact(void *out, size_t bytes) {
        char *p = static_cast<char *>(out);
        while (bytes) {
            int n = recv(s, p, static_cast<int>(bytes), 0);
            if (n <= 0)
                throw std::runtime_error("incomplete stream / timeout");
            bytes -= n;
            p += n;
        }
    }

  public:
    tri::Config config;
    Header h{};
    Image image{};
    Batch batch{};
    Reader(const Reader &) = delete;
    Reader &operator=(const Reader &) = delete;
    explicit Reader(unsigned short port) {
        WSADATA w{};
        if (WSAStartup(MAKEWORD(2, 2), &w))
            throw std::runtime_error("Winsock");
        sockaddr_in a{};
        a.sin_family = AF_INET;
        a.sin_port = htons(port);
        a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        // A seven-stage IQ bracket and trial can delay the listener.
        auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(90);
        while (std::chrono::steady_clock::now()<deadline) {
            s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
            DWORD timeout = 6500;
            int receive_bytes = 4 * 1024 * 1024;
            setsockopt(s, SOL_SOCKET, SO_RCVBUF, (const char *)&receive_bytes, sizeof(receive_bytes));
            setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&timeout, sizeof(timeout));
            if (!connect(s, (sockaddr *)&a, sizeof a)) {
                int n = recv(s, (char *)&h, 1, MSG_PEEK);
                if (n == 1)
                    return;
            }
            closesocket(s);
            s = INVALID_SOCKET;
            std::this_thread::sleep_for(std::chrono::milliseconds(120));
        }
        WSACleanup();
        throw std::runtime_error("port unavailable");
    }
    ~Reader() {
        closesocket(s);
        WSACleanup();
    }
    bool next() {
        auto prev = h.index;
        read_exact(&h, sizeof h);
        if (h.magic != TRI_MAGIC || (prev && h.index != prev + 1))
            throw std::runtime_error("stream discontinuity");
        if (prev && config.profile() != (h.kind >> 8))
            throw std::runtime_error("profile changed");
        config = tri::Config::decode(h.kind >> 8);
        h.kind &= 255;
        if (h.kind == END && h.bytes == 0)
            return false;
        if (h.kind == IMU && h.bytes == sizeof batch)
            read_exact(&batch, sizeof batch);
        else if ((h.kind == FRAME || h.kind == PREVIEW) && h.bytes == sizeof image)
            read_exact(&image, sizeof image);
        else if (h.kind == DIAG && h.bytes == sizeof(Meta))
            read_exact(&image.m, sizeof(Meta));
        else
            throw std::runtime_error("invalid header");
        return true;
    }
};
