/*
 ************************************************************************************
 * Copyright (c) [2025] ams-OSRAM AG                                                *
 *                                                                                  *
 * SPDX-License-Identifier: GPL-2.0 OR MIT                                          *
 *                                                                                  *
 * For the full license texts, see LICENSES-GPL-2.0.txt or LICENSES-MIT.TXT.        *
 ************************************************************************************
*/

/** @file This is the shim for raspberry pi
 * Defines, macro and functions to match the target platform.
 */

#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <fcntl.h>
#include <string.h>
#include <sys/ioctl.h>
#include <linux/spi/spidev.h>
#include <time.h>

#include "tmf8829_driver.h"
#include "tmf8829_shim.h"

/** @brief Debug print macros for two-level print control
 *  PRINT_DEBUG: Controlled by --debug flag, prints debug and tracking information
 *  PRINT_INFO:  Always prints, prints errors and important messages
 */
int g_debug_enabled = 0;

/////////////////////////////////////////////////

static char *sysfs_export = "/sys/class/gpio/export";
static char *sysfs_unexport = "/sys/class/gpio/unexport";
static char *sysfs_gpio = "/sys/class/gpio/gpio";

enum gpio_direction {
    IN_DIR,
    OUT_DIR,
    INVAL_DIR,
};

enum gpio_value {
    OFF = 0,
    ON  = 1,
};

bool gpio_is_init(uint32_t gpio)
{
    int32_t error = 0;
    char cmd[255] = {0};

    if (gpio == 0)
        return false;

    (void) snprintf(cmd, sizeof(cmd), "ls %s%u/value > /dev/null 2>&1", sysfs_gpio, gpio);

    error = system(cmd);
    return error ? false : true;
}

int32_t init_gpio(uint32_t gpio, uint32_t direction)
{
    int32_t error = 0;
    char cmd[255] = {0};

    if (gpio == 0 || direction >= INVAL_DIR)
        return -1;

    if (!gpio_is_init(gpio)) {
        (void) snprintf(cmd, sizeof(cmd), "echo %u > %s", gpio, sysfs_export);

        error = system(cmd);
        if (error)
            return error;
    }

    (void) snprintf(cmd, sizeof(cmd), "echo %s > %s%u/direction", direction ? "out" : "in", sysfs_gpio, gpio);

    error = system(cmd);

    return error;
}

int32_t deinit_gpio(uint32_t gpio)
{
    int32_t error = 0;
    char cmd[255] = {0};

    if (gpio == 0 || !gpio_is_init(gpio))
        return -1;

    (void) snprintf(cmd, sizeof(cmd), "echo %u > %s", gpio, sysfs_unexport);

    error = system(cmd);
    return error;
}

int32_t read_gpio(uint32_t gpio, uint32_t *value)
{
    int32_t error = 0;
    char cmd[255] = {0};
    FILE *fp;

    if (!gpio_is_init(gpio) || value == NULL)
        return -1;

    (void) snprintf(cmd, sizeof(cmd), "cat %s%u/value", sysfs_gpio, gpio);

    fp = popen(cmd, "r");
    if (fp == NULL)
        return -1;

    error = fscanf(fp, "%u", value);
    (void)pclose(fp);

    return error;
}

int32_t write_gpio(uint32_t gpio, uint32_t value)
{
    int32_t error = 0;
    char cmd[255] = {0};

    if (!gpio_is_init(gpio))
        return -1;

    (void) snprintf(cmd, sizeof(cmd), "echo %u > %s%u/value", value, sysfs_gpio, gpio);

    error = system(cmd);
    return error;
}
/////////////////////////////////////////////////

/////////////////////////////////////////////////
// spi implemented function

#define SPI_CHANNEL                0
#define SPI_DEFAULT_SPEED          1000000
#define SPI_WR_CMD                 0x02
#define SPI_RD_CMD                 0x03

static char data_buff[1024];
static char *spi_devname = "/dev/spidev0.0";
static uint32_t spi_speed_hz = SPI_DEFAULT_SPEED;
static int fd_spi = -1;

void print_data(unsigned char *data, int len, char *msg)
{
    int i;
    int n = 0;

    return;
    if (len > 200)
    {
        PRINT_DEBUG("data len is too long, only print 100 bytes\n");
        len = 200;
    }
    //PRINT_DEBUG("%s"\n", msg);

    memset(data_buff, 0, sizeof(data_buff));
    n += sprintf(data_buff+n, "%s:", msg);
    for (i = 0; i <= len; i++)
    {
        if (i >= len)
        {
            PRINT_DEBUG("%s\n", data_buff);
            break;
        }
        if (i != 0 && i%8 == 0)
        {
            PRINT_DEBUG("%s\n", data_buff);
            memset(data_buff, 0, sizeof(data_buff));
            n = 0;
        }
        n += sprintf(data_buff+n, "0x%x ", data[i]);
    }
}

int spi_data_rw(unsigned char *writeData, int writeLen, unsigned char *readData, int readLen)
{
    struct spi_ioc_transfer spi[2];
    int transfer_count = 0;

    memset (spi, 0, sizeof (spi));

    if (writeLen)
    {
        spi[transfer_count].tx_buf        = (unsigned long)writeData;
        spi[transfer_count].len           = writeLen;
        spi[transfer_count].delay_usecs   = 0;
        spi[transfer_count].speed_hz      = spi_speed_hz;
        spi[transfer_count].bits_per_word = 8;
        transfer_count++;
    }

    if (readLen)
    {
        spi[transfer_count].rx_buf        = (unsigned long)readData;
        spi[transfer_count].len           = readLen;
        spi[transfer_count].delay_usecs   = 0;
        spi[transfer_count].speed_hz      = spi_speed_hz;
        spi[transfer_count].bits_per_word = 8;
        transfer_count++;
    }

    if (transfer_count == 0) {
        PRINT_INFO("SPI data transfer: no data to transfer\n");
        return -1;
    }

    return ioctl(fd_spi, SPI_IOC_MESSAGE(transfer_count), spi) ;
}

int spi_init(void)
{
    char spi_bits;
    uint32_t spi_speed;
    int mode;
    int ret;

    /* RK3576 port: select the validated spidev node without rebuilding. */
    {
        const char *spi_env = getenv("TMF8829_SPI_DEV");
        if (spi_env && spi_env[0] != '\0')
            spi_devname = (char *)spi_env;
    }
    {
        const char *speed_env = getenv("TMF8829_SPI_HZ");
        if (speed_env && speed_env[0] != '\0') {
            unsigned long value = strtoul(speed_env, NULL, 0);
            if (value < 100000 || value > 20000000) {
                PRINT_INFO("Invalid TMF8829_SPI_HZ=%s (valid: 100000..20000000)\n",
                           speed_env);
                return -1;
            }
            spi_speed_hz = (uint32_t)value;
        }
    }

    fd_spi = open(spi_devname, O_RDWR);
    if (fd_spi < 0)
    {
        PRINT_INFO("Failed to open SPI device %s, fd_spi = %d\n", spi_devname, fd_spi);
        return -1;
    }

    mode = 0;
    ret = ioctl(fd_spi, SPI_IOC_WR_MODE, &mode);
    if (ret < 0)
    {
        PRINT_INFO("Failed to set SPI mode\n");
        close(fd_spi);
        return ret;
    }

    spi_bits = 8;
    ret = ioctl(fd_spi, SPI_IOC_WR_BITS_PER_WORD, &spi_bits);
    if (ret < 0)
    {
        PRINT_INFO("Failed to set SPI bits per word\n");
        close(fd_spi);
        return ret;
    }

    spi_speed = spi_speed_hz;
    ret = ioctl(fd_spi, SPI_IOC_WR_MAX_SPEED_HZ, &spi_speed);
    if (ret < 0)
    {
        PRINT_INFO("Failed to set SPI max speed\n");
        close(fd_spi);
        return ret;
    }
    PRINT_DEBUG("SPI mode: 0x%x\n", mode);
    PRINT_DEBUG("SPI bits per word: %d\n", spi_bits);
    PRINT_DEBUG("SPI max speed: %u Hz (%u KHz)\n", spi_speed, spi_speed/1000);
    PRINT_INFO("Successfully initialized SPI %s, fd_spi = %d\n", spi_devname, fd_spi);

    return fd_spi;
}

int spi_uninit(void)
{
    int ret;

    if (fd_spi < 0)
        return 0;

    PRINT_DEBUG("SPI uninitializing, fd_spi: %d\n", fd_spi);
    ret = close(fd_spi);
    if (0 != ret)
    {
        PRINT_INFO("Failed to close SPI, ret = %d\n", ret);
    }
    else
    {
        fd_spi = -1;
        PRINT_INFO("Successfully closed SPI, ret = %d\n", ret);
    }

    return 0;
}

int spi_write(uint8_t regAddr, const char *data, int len)
{
    int ret;
    unsigned char *writebuf;

    if (len < 0 || (len > 0 && data == NULL))
        return -1;

    writebuf = malloc((size_t)len + 2U);
    if (writebuf == NULL) {
        PRINT_INFO("SPI write: out of memory (%d bytes)\n", len + 2);
        return -1;
    }

    writebuf[0] = SPI_WR_CMD;
    writebuf[1] = regAddr;
    if (len > 0)
        memcpy(writebuf + 2, data, (size_t)len);

    print_data(writebuf, len + 2, "spi write");

    ret = spi_data_rw(writebuf, len + 2, 0, 0);
    free(writebuf);
    if (ret < 0)
    {
        PRINT_INFO("SPI write failed\n");
        return ret;
    }

    return 0;
}

int spi_read(uint8_t regAddr, unsigned char *rxData, int len)
{
    int ret = 0;
    unsigned char wrbuf[3];
    int offset = 0;
    int chunkSize;
    int maxChunkSize = 4096;  /* Linux SPI driver typically has 4KB limit */

    wrbuf[0] = SPI_RD_CMD;
    wrbuf[1] = regAddr;
    wrbuf[2] = 0;          // dummy

    print_data(wrbuf, 2, "spi read cmd");

    /* Read data in chunks for large transfers */
    while (offset < len)
    {
        chunkSize = len - offset;
        if (chunkSize > maxChunkSize)
        {
            chunkSize = maxChunkSize;
        }

        ret = spi_data_rw(wrbuf, 3, rxData + offset, chunkSize);
        if (ret < 0)
        {
            PRINT_INFO("SPI read failed (offset %d, chunk %d)\n", offset, chunkSize);
            return ret;
        }

        offset += chunkSize;
    }

    print_data(rxData, len, "spi read data");

    return 0;
}
////////////////////////////////////////////////////////////////

////////////////////////////////////////////////////////////////
static int writePin(uint32_t gpio, uint8_t value)
{
    return write_gpio(gpio, value);
}

void delayInMicroseconds(uint32_t wait)
{
    usleep(wait);
}

uint32_t getSysTick(void) //Note: is only for 70 minutes
{
    struct timespec ts;

    clock_gettime(CLOCK_REALTIME, &ts);

    return (uint32_t)(ts.tv_sec * 1000000 + ts.tv_nsec / 1000);
}

uint8_t readProgramMemoryByte(uintptr_t address)
{
    const uint8_t *ptr = (const uint8_t *)address;
    return *ptr;
}

int8_t txReg(void *dptr, uint8_t slaveAddr, uint8_t regAddr, uint16_t toTx, uint8_t *txData)
{
    (void)dptr; (void)slaveAddr;
    return spi_write(regAddr, (const char *)txData, toTx);
}

int8_t rxReg(void *dptr, uint8_t slaveAddr, uint8_t regAddr, uint16_t toRx, uint8_t *rxData)
{
    (void)dptr; (void)slaveAddr;
    return spi_read(regAddr, rxData, toRx);
}

int enablePinHigh(void *dptr)
{
    tmf8829_chip *driver = (tmf8829_chip *)dptr;

	if (init_gpio(driver->gpiod_enable,  OUT_DIR)) {
        PRINT_INFO("Error initializing CE pin\n");
        return -1;
    }
    return writePin(driver->gpiod_enable, 1);
}

int enablePinLow(void *dptr)
{
    tmf8829_chip *driver = (tmf8829_chip *)dptr;

    if (init_gpio(driver->gpiod_enable, OUT_DIR)) {
        PRINT_INFO("Error initializing CE pin\n");
        return -1;
    }
    return writePin(driver->gpiod_enable, 0);
}
