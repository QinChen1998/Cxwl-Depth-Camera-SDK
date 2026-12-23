
/*
 ************************************************************************************
 * Copyright (c) [2025] ams-OSRAM AG                                                *
 *                                                                                  *
 * SPDX-License-Identifier: GPL-2.0 OR MIT                                          *
 *                                                                                  *
 * For full license texts, see LICENSES-GPL-2.0.txt or LICENSES-MIT.TXT.        *
 ************************************************************************************
 */

#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <signal.h>
#include <time.h>
#include <getopt.h>

#include "tmf8829.h"
#include "tmf8829_driver.h"
#include "tmf8829_shim.h"
#include "tmf8829_frameparser.h"
#include "tmf8829_ipc.h"

#ifdef ENABLE_JSON_LOGGING
#include "tmf8829_json.h"
#endif
#ifdef ENABLE_KEYSTONE
#include "tmf8829_keystone.h"
#endif

static tmf8829_chip g_tof_chip;
static volatile sig_atomic_t g_stop_requested = 0;
static volatile sig_atomic_t g_stop_signal = 0;
static struct timespec g_stop_time;

static void log_lifecycle(const char *decision)
{
    struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
    const char *run = getenv("CANONICAL_RUN_ID");
    if (run) fprintf(stderr,"TOF_LIFECYCLE run_id=%s monotonic_ns=%llu decision=%s stop_request_ns=%llu signal=%d\n",run,
        (unsigned long long)now.tv_sec*1000000000ULL+now.tv_nsec,decision,
        (unsigned long long)g_stop_time.tv_sec*1000000000ULL+g_stop_time.tv_nsec,(int)g_stop_signal);
}
static void log_exit(void) { log_lifecycle("process_exit"); }

void tmf8829_request_stop(void)
{
    if (!g_stop_requested) clock_gettime(CLOCK_MONOTONIC, &g_stop_time);
    g_stop_requested = 1;
}

static void usage(const char *program)
{
    printf("\n\n");
    printf("Help: %s [options]\n", program);
    printf("\n\n");
    printf("Options:\n");
    printf("    -m, --measurement         : perform measurement\n");
    printf("    -b, --bus <type>          : bus type: 1=spi only\n");
    printf("    -d, --mode <mode>         : mode (0-13, default: 5):\n");
    printf("                                0:  8x8, 1: 8x8 long range, 2: 8x8 high accuracy, 3: 8x8 dual, 4: 8x8 long range dual\n");
    printf("                                5:  16x16,  6: 16x16 high accuracy,  7: 16x16 dual\n");
    printf("                                8:  32x32,  9: 32x32 high accuracy, 10: 32x32 dual\n");
    printf("                                11: 48x32, 12: 48x32 high accuracy, 13: 48x32 dual\n");
    printf("    -t, --timeout <seconds>   : timeout in seconds (default: 5), 0 means run forever\n");
    printf("    -i, --iterations <n>      : kilo-iterations (default: 600)\n");
    printf("    -s, --shortiterations <n> : number of short iterations (default: 100)\n");
    printf("    -r, --threshold <n>       : confidence threshold (default: 6)\n");
    printf("    -p, --period <ms>         : period value (default: 33)\n");
#ifdef ENABLE_HISTOGRAM
    printf("    -h, --histogram           : enable histogram information in result (default: disabled)\n");
#endif
    printf("    -g, --signal              : enable signal information in result (default: disabled)\n");
    printf("    -n, --noise               : enable noise information in result (default: disabled)\n");
    printf("    -x, --xtalk               : enable xtalk information in result (default: disabled)\n");
    printf("    -o, --objects <n>         : number of peaks in result (default: 1)\n");
#ifdef ENABLE_JSON_LOGGING
    printf("    -j, --json                : enable JSON file logging (default: disabled)\n");
#endif
#ifdef ENABLE_KEYSTONE
    printf("    -k, --keystone            : enable keystone angle calculation (default: disabled)\n");
#endif
    printf("    -u, --debug               : enable debug print output (default: disabled)\n");
    printf("    -a, --socket <path>       : publish ToF frames via Unix SOCK_SEQPACKET\n");
    printf("    -q, --quiet               : suppress per-frame console output\n");
    printf("    -w, --poll-us <us>        : sleep after each status poll (default: 1000; 0=busy poll)\n");
    printf("\n\n");
}

void catch_signal(int parm)
{
    g_stop_signal = parm;
    tmf8829_request_stop(); /* only sig_atomic_t and async-signal-safe clock_gettime */
}

int main (int argc, char * argv[])
{
    setvbuf(stderr, NULL, _IOLBF, 0);
    int c;
    int is_measurement = 0;
    int mode = 5;      /* TMF8829 16x16 */
    int preConfiguration = 0;
    int dualMode = 0;
    int timeout = 5;  /* default 5 seconds */
    int iterations = 600;   /* 16x16 at approximately 30 Hz */
    int short_iterations = 100;  /* default 100 short iterations */
    int threshold = 6;  /* default 6 threshold */
    int period = 33;  /* default 33 period */
    int enable_signal = 0;  /* default 0: disabled */
    int enable_noise = 0;   /* default 0: disabled */
    int enable_xtalk = 0;   /* default 0: disabled */
#ifdef ENABLE_HISTOGRAM
    int enable_histogram = 0;  /* default 0: disabled */
#endif
#ifdef ENABLE_JSON_LOGGING
    int enable_json = 0;      /* default 0: disabled */
#endif
#ifdef ENABLE_KEYSTONE
    int enable_keystone = 0;   /* default 0: disabled */
#endif
    int num_peaks = 1;      /* default 1 */
    const char *socket_path = NULL;
    int quiet = 0;
    int poll_sleep_us = 1000; /* Accepted default: lower CPU without losing 30 Hz frames. */
    tmf8829_ipc_server_t ipc_server;
    time_t start_time;
    tmf8829_cfg_t tof_cfg;
    tmf8829_chip *tof_chip = &g_tof_chip;

#ifndef TMF8829_EMBEDDED
    signal(SIGINT, catch_signal);
    signal(SIGTERM, catch_signal);
    signal(SIGHUP, catch_signal);
    signal(SIGPIPE, catch_signal);
    signal(SIGALRM, catch_signal);
    atexit(log_exit);
#endif

    /* Define long options */
    static struct option long_options[] = {
        {"measurement",     no_argument,       0, 'm'},
        {"bus",             required_argument, 0, 'b'},
        {"mode",            required_argument, 0, 'd'},
        {"timeout",         required_argument, 0, 't'},
        {"iterations",      required_argument, 0, 'i'},
        {"shortiterations", required_argument, 0, 's'},
        {"threshold",       required_argument, 0, 'r'},
        {"period",          required_argument, 0, 'p'},
#ifdef ENABLE_HISTOGRAM
        {"histogram",       no_argument,       0, 'h'},
#endif
        {"signal",          no_argument,       0, 'g'},
        {"noise",           no_argument,       0, 'n'},
        {"xtalk",           no_argument,       0, 'x'},
        {"objects",         required_argument, 0, 'o'},
#ifdef ENABLE_JSON_LOGGING
        {"json",            no_argument,       0, 'j'},
#endif
#ifdef ENABLE_KEYSTONE
        {"keystone",        no_argument,       0, 'k'},
#endif
        {"debug",           no_argument,       0, 'u'},
        {"socket",          required_argument, 0, 'a'},
        {"quiet",           no_argument,       0, 'q'},
        {"poll-us",         required_argument, 0, 'w'},
        {0, 0, 0, 0}
    };

    while ((c = getopt_long(argc, argv, "mb:d:t:i:s:r:p:hgnxo:jkua:qw:", long_options, NULL)) != -1) {
        switch (c) {
            case 'm':
                is_measurement = 1;
                break;
            case 'b':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);

                if (strcmp(parg, "1") != 0) {
                    PRINT_INFO("Error: SPI only.\n");
                    return 1;
                }
                PRINT_INFO("bus type: %s\n", "spi");
                break;
            }
            case 'd':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);

                sscanf(parg, "%d", &mode);
                PRINT_INFO("mode:%d\n", mode);
                break;
            }
            case 't':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);
                sscanf(parg, "%d", &timeout);
                PRINT_INFO("timeout:%d seconds\n", timeout);
                break;
            }
            case 'i':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);
                sscanf(parg, "%d", &iterations);
                PRINT_INFO("iterations:%d\n", iterations);
                break;
            }
            case 's':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);
                sscanf(parg, "%d", &short_iterations);
                PRINT_INFO("short iterations:%d\n", short_iterations);
                break;
            }
            case 'r':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);
                sscanf(parg, "%d", &threshold);
                PRINT_INFO("threshold:%d\n", threshold);
                break;
            }
            case 'p':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);
                sscanf(parg, "%d", &period);
                PRINT_INFO("period:%d\n", period);
                break;
            }
#ifdef ENABLE_HISTOGRAM
            case 'h':
            {
                enable_histogram = 1;
                PRINT_INFO("histogram information enabled\n");
                break;
            }
#endif
            case 'g':
            {
                enable_signal = 1;
                PRINT_INFO("signal information enabled\n");
                break;
            }
            case 'n':
            {
                enable_noise = 1;
                PRINT_INFO("noise information enabled\n");
                break;
            }
            case 'x':
            {
                enable_xtalk = 1;
                PRINT_INFO("xtalk information enabled\n");
                break;
            }
            case 'o':
            {
                char *parg = (optarg == NULL ? "NULL" : optarg);
                sscanf(parg, "%d", &num_peaks);
                PRINT_INFO("number of peaks:%d\n", num_peaks);
                break;
            }
#ifdef ENABLE_JSON_LOGGING
            case 'j':
            {
                enable_json = 1;
                PRINT_INFO("JSON logging enabled\n");
                break;
            }
#endif
#ifdef ENABLE_KEYSTONE
            case 'k':
            {
                enable_keystone = 1;
                PRINT_INFO("Keystone angle calculation enabled\n");
                break;
            }
#endif
            case 'u':
            {
                g_debug_enabled = 1;
                PRINT_INFO("Debug output enabled\n");
                break;
            }
            case 'a':
                socket_path = optarg;
                break;
            case 'q':
                quiet = 1;
                break;
            case 'w':
            {
                char *end = NULL;
                long value = strtol(optarg, &end, 0);
                if (end == optarg || *end != '\0' || value < 0 || value > 100000)
                {
                    PRINT_INFO("Error: invalid poll sleep '%s' (expected 0..100000 us).\n", optarg);
                    return 1;
                }
                poll_sleep_us = (int)value;
                PRINT_INFO("poll sleep:%d us\n", poll_sleep_us);
                break;
            }
            default:
                PRINT_INFO("Error parsing cmdline args.\n");
                usage(argv[0]);
                return 1;
        }
    }

    /* Display help if no arguments provided */
    if (argc == 1) {
        usage(argv[0]);
        return 0;
    }

#ifdef TMF8829_REFERENCE_SCHEDULE
    if (schedule_path) {
        const char *sync_mode = getenv("RV1103_SYNC_MODE");
        if (schedule_path[0] != '/' || !sync_mode || strcmp(sync_mode, "phase") ||
            !getenv("SYNC_VERIFY_INT") || getenv("SYNC_GPIO6_GATE") ||
            !is_measurement || mode != 11) {
            fprintf(stderr, "TOF_SCHED_ERROR reason=requires_standard_spi_irq_phase_and_absolute_path\n");
            return 1;
        }
    }
#endif

    PRINT_DEBUG("driver size:%zu, chip size:%zu\n", sizeof(tmf8829Driver), sizeof(tmf8829_chip));

    memset(tof_chip, 0, sizeof(*tof_chip));

    /* RK3576 port: override the Raspberry Pi GPIO 40 default at runtime. */
    {
        const char *gpio_env = getenv("TMF8829_ENABLE_GPIO");
        tof_chip->gpiod_enable = gpio_env ? (uint32_t)strtoul(gpio_env, NULL, 0) : 54;
        PRINT_INFO("TMF8829 enable GPIO: %u\n", tof_chip->gpiod_enable);
    }
    /* Match the supplied STM32 example: EN low for 100 ms, then high for
     * 3000 ms before the first SPI transaction. */
    if (enablePinLow(tof_chip) == -1)
        return 1;
    delayInMicroseconds(100000);
    if (enablePinHigh(tof_chip) == -1)
        return 1;
    delayInMicroseconds(3000000);

    calculatePreconfigurationAndDualMode(mode, &preConfiguration, &dualMode);

    tof_cfg.conf_threshold = threshold;
    tof_cfg.deadtime = 60;
    tof_cfg.period = period;
    /* Configure resultFormat based on command line options */
    tof_cfg.resultFormat = 0x01;  /* Default: result enabled */
    /* Configure number of peaks (objects) - low 3 bits */
    tof_cfg.resultFormat = (tof_cfg.resultFormat & ~TMF8829_CFG_RESULT_FORMAT_NR_PEAKS_MASK) |
                          (num_peaks & TMF8829_CFG_RESULT_FORMAT_NR_PEAKS_MASK);
    if (enable_signal) {
        tof_cfg.resultFormat |= TMF8829_CFG_RESULT_FORMAT_SIGNAL_STRENGTH_MASK;  /* Enable signal */
    }
    if (enable_noise) {
        tof_cfg.resultFormat |= TMF8829_CFG_RESULT_FORMAT_NOISE_STRENGTH_MASK;  /* Enable noise */
    }
    if (enable_xtalk) {
        tof_cfg.resultFormat |= TMF8829_CFG_RESULT_FORMAT_XTALK_MASK;  /* Enable xtalk */
    }
    tof_cfg.iteration = iterations;
    tof_cfg.shortIteration = short_iterations;
#ifdef ENABLE_HISTOGRAM
    tof_cfg.histogram_dump = enable_histogram;  /* Enable histogram dumping if requested */
#else
    tof_cfg.histogram_dump = 0;  /* Histogram dumping disabled */
#endif
    tof_cfg.dualMode = dualMode;
    fprintf(stderr,"TOF_PRESET mode=%d command=0x%02x\n", mode,preConfiguration);
    tof_cfg.fpMode = preConfiguration; /* Store fp mode for config */

#ifdef ENABLE_JSON_LOGGING
    tof_chip->json_enabled = enable_json;
#endif
#ifdef ENABLE_KEYSTONE
    tof_chip->keystoneEnabled = enable_keystone;
#endif

    if (spi_init() < 0)
        return 1;
    if (tmf8829_probe(tof_chip) == -1)
        return 1;

    if (tmf8829ConfigMode(tof_chip, preConfiguration) != 0)
        return 1;

    if (tmf8829SettingConfiguration(tof_chip, &tof_cfg) != 0)
        return 1;

    memset(&ipc_server, 0, sizeof(ipc_server));
    ipc_server.listen_fd = -1;
    ipc_server.client_fd = -1;
    if (socket_path != NULL)
    {
        int ipc_result = tmf8829_ipc_server_open(&ipc_server, socket_path);
        if (ipc_result != 0)
        {
            PRINT_INFO("Failed to create TMF8829 socket %s: %d\n", socket_path, ipc_result);
            tmf8829_cleanup(tof_chip);
            return 1;
        }
        tmf8829SetFrameReadyCallback(&tof_chip->frameParser,
                                     tmf8829_ipc_publish, &ipc_server);
        PRINT_INFO("TMF8829 socket ready: %s (SOCK_SEQPACKET, packet=%zu bytes)\n",
                   socket_path, sizeof(tmf8829_ipc_frame_t));
    }
    tmf8829SetConsoleOutput(&tof_chip->frameParser, !quiet);

#ifdef ENABLE_JSON_LOGGING
    /* Save configuration to JSON logger */
    if (tof_chip->jsonLogger.is_open)
    {
        tmf8829_json_save_config(&tof_chip->jsonLogger, &tof_cfg);
    }
#endif

    if (is_measurement)
    {
        if (g_stop_requested) { tmf8829_cleanup(tof_chip); tmf8829_ipc_server_close(&ipc_server); return 1; }
        log_lifecycle("start_measurement_request");
#ifdef TMF8829_REFERENCE_SCHEDULE
        if (schedule_path) {
            if (schedule_initial_start(tof_chip) != 0) {
                tmf8829StopMeasurement(&tof_chip->tof_core);
                tmf8829_cleanup(tof_chip);
                tmf8829_ipc_server_close(&ipc_server);
                return 1;
            }
        } else
#endif
        if (tmf8829StartMeasurement(&tof_chip->tof_core) != 0)
            return 0;

        start_time = time(NULL);
        while (!g_stop_requested) {
            tmf8829_app_process_irq(tof_chip);
            if (poll_sleep_us > 0)
                delayInMicroseconds((uint32_t)poll_sleep_us);

            /* Check timeout */
            if (timeout > 0 && (time(NULL) - start_time) >= timeout) {
                PRINT_INFO("Timeout reached (%d seconds), stopping...\n", timeout);
                tmf8829_request_stop();
            }
        }

        log_lifecycle("stop_measurement_request");
        /* Parser cleanup alone does not send the sensor STOP command. */
        int stop_result = tmf8829StopMeasurement(&tof_chip->tof_core);
        log_lifecycle(stop_result == 0 ? "stop_command_acknowledged" : "stop_command_failed");
        /* Print FPS statistics before exiting */
        tmf8829PrintFpsStats(&tof_chip->frameParser);

        /* Cleanup on exit */
        tmf8829_cleanup(tof_chip);
        log_lifecycle("cleanup_complete");
    }

    tmf8829_ipc_server_close(&ipc_server);

#ifdef TMF8829_REFERENCE_SCHEDULE
    if (schedule_failed)
        return 1;
#endif
    return 0;
}
