#ifndef TMF8829_SYNC_PRIVATE_H
#define TMF8829_SYNC_PRIVATE_H

#include "tmf8829_driver.h"

struct tmf8829_start_timing {
    unsigned long long spi_before_ns;
    unsigned long long spi_after_ns;
    int spi_rc;
};

/* Private to the SPI/INT synchronization driver. */
int8_t tmf8829StartMeasurementTimed(tmf8829Driver *driver,
                                  struct tmf8829_start_timing *timing);
int8_t tmf8829StopMeasurementChecked(tmf8829Driver *driver);
int8_t tmf8829ClearPendingInterruptsChecked(tmf8829Driver *driver, uint8_t *status);

#endif
