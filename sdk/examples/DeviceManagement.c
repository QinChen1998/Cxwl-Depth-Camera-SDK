/* DeviceManagement: attached, firmware-sn, build-sn, connect-sn, calibrate-sn, restore-sn and legacy device management.
 * Use calibrate-sn only with the entire image filled by a uniformly lit white reference.
 * Only explicitly requested commands change device state. IDs come from list.
 * scan requires USB; connect-usb verifies the scan ID again before enrollment.
 * repair/maintain require a ready saved device and no capture session.
 * Prints JSON diagnostics; nonzero exit indicates failure or timeout. */
#include "SampleSupport.h"
#include "SampleJson.h"
static int wait_manager(CxwlDepthDeviceManager *manager)
{
    const uint64_t deadline=sample_deadline(SAMPLE_MANAGEMENT_TIMEOUT_MS);
    do {
        CxwlDepthManagerStatus status={0}; status.size=sizeof(status);
        CxwlDepthResult r=CxwlDepth_PollDeviceManager(manager);
        if(!r) r=CxwlDepth_GetManagerStatus(manager,&status);
        if(r) { sample_failure(NULL,"Poll/GetManagerStatus",r); return 0; }
        if(!status.busy && !status.maintenance_running) return 1;
        sample_sleep_ms(10);
    } while(sample_now_ms()<deadline);
    fputs("管理请求超时，等待清理 / Management request timed out; finishing pending cleanup before exit.\n",stderr); return 0;
}
/* The result object is authoritative. Poll at a modest rate while the operation is pending. */
static int wait_operation(CxwlDepthDeviceManager *manager, const char *operation, const char *expected_source)
{
    const uint64_t deadline = sample_deadline(SAMPLE_MANAGEMENT_TIMEOUT_MS);
    do {
        CxwlDepthResult result = CxwlDepth_PollDeviceManager(manager);
        if (result) { sample_failure(NULL, "PollDeviceManager", result); return 0; }
        char *json = sample_manager_json(manager, 0);
        if (!json) return 0;
        const char *entry = sample_json_member(json, operation);
        const char *state = sample_json_member(entry, "state");
        const int pending = sample_json_text(state, "running");
        int ready = sample_json_text(state, "ready");
        if (ready && expected_source) {
            const char *receipt = sample_json_member(entry, "rgb_lsc");
            ready = sample_json_text(sample_json_member(entry, "kind"), "dual_green")
                && sample_json_true(sample_json_member(receipt, "verified"))
                && sample_json_true(sample_json_member(receipt, "trial_loaded"))
                && sample_json_text(sample_json_member(receipt, "source"), expected_source);
        }
        if (!pending) puts(json);
        CxwlDepth_FreeJson(json);
        if (!pending) return ready;
        sample_sleep_ms(50);
    } while (sample_now_ms() < deadline);
    fprintf(stderr, "Timed out waiting for %s.\n", operation);
    return 0;
}

static int connect_and_wait(const CxwlDepthConnectOptions *options, CxwlDepthSession **session)
{
    CxwlDepthResult result = *session ? CXWL_DEPTH_OK
        : CxwlDepth_ConnectWithOptions(options, NULL, NULL, NULL, session);
    if (result != CXWL_DEPTH_OK) {
        sample_failure(NULL, "ConnectWithOptions", result);
        return 0;
    }
    const uint64_t deadline = sample_deadline(SAMPLE_CAPTURE_TIMEOUT_MS);
    uint32_t previous_stage = UINT32_MAX;
    do {
        CxwlDepthSessionStatus status = {0};
        if (!sample_poll_status(*session, &status)) return 0;
        if (status.state == CXWL_DEPTH_STATE_STREAMING && status.depth_available && status.video_available) {
            if (options->device_id_utf8 && strcmp(options->device_id_utf8, status.device_id_utf8) != 0) {
                fputs("设备 ID 不匹配 / Unexpected device ID.\n", stderr);
                return 0;
            }
            printf("深度和视频已就绪 / Both streams ready. ID=%s\n", status.device_id_utf8);
            return 1;
        }
        sample_capture_progress(&status, &previous_stage);
    } while (sample_now_ms() < deadline);
    fputs("等待深度和视频超时 / Timed out waiting for both streams.\n", stderr);
    return 0;
}

/* Uses the current user's device store. A mount setting has no effect on the camera. */
static int profile_command(CxwlDepthDeviceManager *manager, CxwlDepthSession **session,
                           int by_sn, const char *identifier, const char *angle)
{
    int32_t degrees = CXWL_TOF_MOUNT_UNKNOWN;
    if (angle) {
        if (!strcmp(angle, "0")) degrees = CXWL_TOF_MOUNT_0;
        else if (!strcmp(angle, "90")) degrees = CXWL_TOF_MOUNT_90;
        else if (strcmp(angle, "clear")) {
            fputs("Expected 0, 90 or clear\n", stderr);
            return 0;
        }
    }
    CxwlDepthResult r = sample_open_selected(manager, by_sn, identifier, session);
    if (r) { sample_failure(NULL, "OpenSelectedDevice", r); return 0; }
    if (angle) {
        r = CxwlDepth_SetTofMount(*session, 0, degrees);
        if (r) { sample_failure(*session, "SetTofMount", r); return 0; }
    }
    CxwlDepthDeviceCapabilities caps = {0};
    caps.size = sizeof(caps);
    r = CxwlDepth_GetDeviceCapabilities(*session, &caps);
    if (r) { sample_failure(*session, "GetDeviceCapabilities", r); return 0; }
    printf("{\"platform\":%u,\"rgb_count\":%u,\"tof_count\":%u,\"imu_count\":%u,"
           "\"depth_modes\":%u,\"imu_modes\":%u,\"tof_mount_degrees\":%d,\"mount_source\":%u}\n",
           caps.platform, caps.rgb_count, caps.tof_count, caps.imu_count, caps.depth_modes,
           caps.imu_modes, caps.tof_mount_degrees, caps.mount_source);
    return !angle || (degrees == CXWL_TOF_MOUNT_UNKNOWN
        ? caps.mount_source != CXWL_MOUNT_SOURCE_LOCAL
        : caps.mount_source == CXWL_MOUNT_SOURCE_LOCAL && caps.tof_mount_degrees == degrees);
}

int main(int argc,char **argv)
{
    sample_console();
    const char *command=argc>1?argv[1]:"list";
    if (!strcmp(command, "profile") || !strcmp(command, "profile-sn")) {
        if (argc < 3 || argc > 4) {
            fputs("CxwlDepthDeviceManagement profile ID [0|90|clear]\n"
                  "CxwlDepthDeviceManagement profile-sn SN [0|90|clear]\n", stderr);
            return 2;
        }
        CxwlDepthDeviceManager *device_manager = NULL;
        CxwlDepthSession *selected = NULL;
        if (!sample_logging() || CxwlDepth_OpenDeviceManager(NULL, NULL, NULL, &device_manager)) return 1;
        const int ok = profile_command(device_manager, &selected, !strcmp(command, "profile-sn"),
                                       argv[2], argc == 4 ? argv[3] : NULL);
        const int released = sample_disconnect(&selected);
        const int closed = sample_close_manager(&device_manager);
        return ok && released && closed ? 0 : 1;
    }
    const int connect_saved = !strcmp(command, "connect-saved");
    const int measure = !strcmp(command,"calibrate-sn");
    const int restore = !strcmp(command,"restore-sn");
    const int build = !strcmp(command,"build-sn");
    const int firmware = !strcmp(command,"firmware-sn") || build;
    const int by_sn = !strcmp(command,"connect-sn") || measure || restore || firmware;
    const int with_id=by_sn || connect_saved || !strcmp(command,"select") || !strcmp(command,"remove") || !strcmp(command,"repair") || !strcmp(command,"maintain") || !strcmp(command,"recover");
    if(argc>3 || (with_id && argc!=3) || (!with_id && argc>2)
        || (!with_id && strcmp(command,"attached") && strcmp(command,"list") && strcmp(command,"scan") && strcmp(command,"connect-usb"))) {
        fputs("用法 / Usage: CxwlDepthDeviceManagement [attached|firmware-sn SN|build-sn SN|connect-sn SN|calibrate-sn SN|restore-sn SN|list|scan|connect-usb|connect-saved ID|select ID|remove ID|repair ID|maintain ID|recover ID]\n"
              "  profile ID [0|90|clear] | profile-sn SN [0|90|clear]\n",stderr); return 2;
    }
    if(!sample_logging()) return 1;
    CxwlDepthDeviceManager *manager=NULL;
    CxwlDepthSession *session=NULL;
    CxwlDepthConnectOptions options = {0};
    options.size = sizeof(options);
    options.abi_version = CXWL_DEPTH_ABI_VERSION;
    options.mode = CXWL_DEPTH_BOARD;
    if (connect_saved) {
        options.target = CXWL_DEPTH_TARGET_SAVED;
        options.policy = CXWL_DEPTH_CONNECT_SAVED_ONLY;
        options.device_id_utf8 = argv[2];
        const int ready = connect_and_wait(&options, &session);
        const int released = sample_disconnect(&session);
        return ready && released ? 0 : 1;
    }
    CxwlDepthResult r=CxwlDepth_OpenDeviceManager(NULL,NULL,NULL,&manager);
    if(r) { sample_failure(NULL,"OpenDeviceManager",r); return 1; }
    int success=0;
    if(by_sn || !strcmp(command,"attached")) {
        char *json=NULL;
        uint32_t bytes=0;
        char token[33];
        r=CxwlDepth_ListAttachedDevicesAlloc(manager,&json,&bytes);
        if(r) { sample_failure(NULL,"ListAttachedDevicesAlloc",r); goto cleanup; }
        puts(json);
        success=sample_scan_id(json,token);
        CxwlDepth_FreeJson(json);
        if(!success || !by_sn) goto cleanup;
        success=0;
        if(firmware) {
            json=NULL;
            r=CxwlDepth_QueryFirmwareAlloc(manager,argv[2],token,build?CXWL_DEPTH_FIRMWARE_REQUIRE_BUILD:0,&json,&bytes);
            if(r) sample_failure(NULL,"QueryFirmwareAlloc",r);
            else { puts(json); success=CxwlDepth_FreeJson(json)==CXWL_DEPTH_OK; }
            goto cleanup;
        }
        if(measure || restore) {
            r=CxwlDepth_ApplyDualGreen(manager,argv[2],token,
                measure?CXWL_DEPTH_RGB_MEASURE:CXWL_DEPTH_RGB_RESTORE_FACTORY);
            if(r) sample_failure(NULL,"ApplyDualGreen",r);
            else success=wait_operation(manager,"maintenance",measure?"CUSTOMER":"FACTORY");
            goto cleanup;
        }
        r=CxwlDepth_ConnectByProductSn(manager,argv[2],token,options.mode,NULL,NULL,NULL,&session);
        if(r) { sample_failure(NULL,"ConnectByProductSn",r); goto cleanup; }
        json=NULL;
        r=CxwlDepth_GetProductInfoAlloc(session,&json,&bytes);
        if(r) { sample_failure(session,"GetProductInfoAlloc",r); goto cleanup; }
        puts(json);
        CxwlDepth_FreeJson(json);
        success=connect_and_wait(&options,&session);
    } else if(!strcmp(command,"list")) {
        char *json=sample_manager_json(manager,1);
        if(json) { puts(json); CxwlDepth_FreeJson(json); success=1; }
    } else if(!strcmp(command,"scan") || !strcmp(command,"connect-usb")) {
        fputs("正在检查 USB 设备 / Scanning USB device...\n", stderr);
        r=CxwlDepth_ScanUsb(manager);
        if(r) { sample_failure(NULL,"ScanUsb",r); goto cleanup; }
        if(!wait_manager(manager)) goto cleanup;
        CxwlDepthManagerStatus status={0}; status.size=sizeof(status);
        r=CxwlDepth_GetManagerStatus(manager,&status);
        if(r) { sample_failure(NULL,"GetManagerStatus",r); goto cleanup; }
        char *json = sample_manager_json(manager, 0);
        if (!json) goto cleanup;
        puts(json);
        CxwlDepth_FreeJson(json);
        if(!status.usb_check_id) { fputs("未发现已核验的 USB 设备 / No verified USB attachment.\n",stderr); goto cleanup; }
        success=1;
        if(!strcmp(command,"connect-usb")) {
            options.target = CXWL_DEPTH_TARGET_USB;
            options.usb_check_id = status.usb_check_id;
            success = connect_and_wait(&options, &session);
        }
    } else if(!strcmp(command,"select") || !strcmp(command,"remove")) {
        r=!strcmp(command,"select")?CxwlDepth_SetActiveDevice(manager,argv[2]):CxwlDepth_RemoveSavedDevice(manager,argv[2]);
        if(r) sample_failure(NULL,command,r);
        else success=1;
    } else {
        const int recovering=!strcmp(command,"recover");
        r=recovering?CxwlDepth_RecoverDevice(manager,argv[2]):CxwlDepth_MaintainBoardFiles(manager,argv[2],!strcmp(command,"repair")?CXWL_DEPTH_BOARD_REPAIR:CXWL_DEPTH_BOARD_MAINTENANCE);
        if(r) sample_failure(NULL,recovering?"RecoverDevice":"MaintainBoardFiles",r);
        else {
            fprintf(stderr, "等待板端操作完成 / Waiting for %s...\n", command);
            success=wait_operation(manager,recovering?"recovery":"maintenance",NULL);
        }
    }
cleanup:
    if(!sample_disconnect(&session)) success=0;
    if(!sample_close_manager(&manager)) success=0;
    return success?0:1;
}
