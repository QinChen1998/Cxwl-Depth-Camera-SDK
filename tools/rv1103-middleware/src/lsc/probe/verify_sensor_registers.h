#include <linux/i2c-dev.h>
#include <linux/i2c.h>

// Read only documented SC3336 registers. The first I2C message selects an
// address, and the repeated START reads its value in the same bus transfer.
class SensorRegisterReader {
    const int fd;

    unsigned byte(unsigned reg) const {
        uint8_t address[] = {static_cast<uint8_t>(reg >> 8), static_cast<uint8_t>(reg)};
        uint8_t data = 0;
        i2c_msg messages[] = {{0x30, 0, sizeof(address), address}, {0x30, I2C_M_RD, 1, &data}};
        i2c_rdwr_ioctl_data transfer{messages, 2};
        if (ioctl(fd, I2C_RDWR, &transfer) != 2)
            throw std::runtime_error("SC3336 documented register read failed");
        return data;
    }

public:
    SensorRegisterReader() : fd(open("/dev/i2c-4", O_RDWR | O_CLOEXEC)) {
        checked(fd, "open SC3336 I2C adapter for readback");
    }
    ~SensorRegisterReader() { close(fd); }
    SensorRegisterReader(const SensorRegisterReader&) = delete;
    SensorRegisterReader& operator=(const SensorRegisterReader&) = delete;

    void verify(unsigned requested_exposure, unsigned requested_gain) const {
        const unsigned chip = (byte(0x3107) << 8) | byte(0x3108);
        const unsigned flip = byte(0x3221);
        const unsigned exposure = ((byte(0x3e00) & 0x0f) << 12) |
                                  (byte(0x3e01) << 4) | (byte(0x3e02) >> 4);
        const unsigned digital = byte(0x3e06);
        const unsigned digital_fine = byte(0x3e07);
        const unsigned analog = byte(0x3e09);
        std::fprintf(stderr, "SENSOR_REG chip=0x%04x mirror_flip=0x%02x exposure=%u "
                     "analog=0x%02x digital=0x%02x digital_fine=0x%02x\n",
                     chip, flip, exposure, analog, digital, digital_fine);
        const unsigned expected_analog = requested_gain == 195 ? 0x40 : 0x00;
        const unsigned expected_fine = requested_gain == 192 ? 0xc0 : 0x80;
        if (chip != 0xcc41 || (flip & 0x66) || digital != 0 || analog != expected_analog ||
            digital_fine != expected_fine ||
            exposure != requested_exposure)
            throw std::runtime_error("unexpected SC3336 exposure, gain or Bayer phase register value");
    }
};
