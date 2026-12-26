"""ABI consumer for the separately built CX101_TRANSPORT_TEST library and local TLS fixture."""
import ctypes as c
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time


class Options(c.Structure):
    _fields_=[("size",c.c_uint32),("abi",c.c_uint32),("runtime",c.c_char_p),("store",c.c_char_p)]


def legacy_store(path, count):
    rows=[dict(id="qa_"+str(i), name="test-"+str(i), host="127.0.0.1", ssh_port=22,
               serial=f"{i+1:016x}", public_key="", username="test", calibration="unconfigured",
               camera_mount_rotation=0,legacy_coordinator=False,last_connected="",service_instance=f"{i+1:032x}")
          for i in range(count)]
    path.write_text(json.dumps(dict(kind="cxwl-depth-camera-devices",schema=1,
                                    active=rows[-1]["id"] if rows else "",devices=rows)))


def run(port,ca,usb,sn,extra=""):
    sdk_path=Path(os.environ["CX101_TEST_LIBRARY"]).resolve(strict=True)
    os.environ.update(CX101_TEST_PORT=port,CX101_TEST_CA=ca,CX101_TEST_USB=usb)
    lib=c.CDLL(str(sdk_path))
    ptr=c.c_void_p
    def bind(name,*args):
        fn=getattr(lib,"CxwlDepth_"+name)
        fn.restype=c.c_int
        fn.argtypes=args
        return fn
    open_manager=bind("OpenDeviceManager",c.POINTER(Options),ptr,ptr,c.POINTER(ptr))
    close=bind("CloseDeviceManager",ptr)
    free=bind("FreeJson",ptr)
    scan=bind("ListAttachedDevicesAlloc",ptr,c.POINTER(ptr),c.POINTER(c.c_uint32))
    saved=bind("ListSavedDevicesAlloc",ptr,c.POINTER(ptr),c.POINTER(c.c_uint32))
    query=bind("QueryFirmwareAlloc",ptr,c.c_char_p,c.c_char_p,c.c_uint32,c.POINTER(ptr),c.POINTER(c.c_uint32))
    info=bind("GetProductInfoAlloc",ptr,c.POINTER(ptr),c.POINTER(c.c_uint32))
    connect=bind("ConnectByProductSn",ptr,c.c_char_p,c.c_char_p,c.c_uint32,ptr,ptr,ptr,c.POINTER(ptr))
    disconnect=bind("Disconnect",ptr)
    from test_depth_sdk_extensions import ConnectOptions
    saved_only=bind("ConnectWithOptions",c.POINTER(ConnectOptions),ptr,ptr,ptr,c.POINTER(ptr))
    maintain=bind("MaintainBoardFiles",ptr,c.c_char_p,c.c_uint32)
    recover=bind("RecoverDevice",ptr,c.c_char_p)
    green=bind("ApplyDualGreen",ptr,c.c_char_p,c.c_char_p,c.c_uint32)
    poll=bind("PollDeviceManager",ptr)
    manager_state=bind("GetDeviceManagerStateAlloc",ptr,c.POINTER(ptr),c.POINTER(c.c_uint32))
    session_state=bind("GetStateAlloc",ptr,c.POINTER(ptr),c.POINTER(c.c_uint32))
    pump=bind("Poll",ptr)

    def result(fn,h,expected=0):
        raw,n=ptr(99),c.c_uint32(501)
        rc=fn(h,c.byref(raw),c.byref(n))
        assert rc==expected,(fn.__name__,rc,expected)
        if expected:
            assert not raw.value and not n.value
            return None
        assert raw.value and n.value and c.string_at(raw,n.value)[-1:]==b"\0"
        try:
            return json.loads(c.string_at(raw,n.value-1))
        finally:
            assert free(raw)==0

    with tempfile.TemporaryDirectory() as temporary:
        folder=Path(temporary)
        store=folder/"devices.json"
        for count in (0,256):
            legacy_store(store,count)
            old=store.read_bytes()
            options=Options(c.sizeof(Options),3,os.fsencode(sdk_path.parent),os.fsencode(store))
            manager,session=ptr(),ptr()
            assert open_manager(c.byref(options),None,None,c.byref(manager))==0
            try:
                assert len(result(saved,manager))==count
                if extra=="capture":
                    trace=Path(os.environ["CX101_TEST_TRACE"])
                    for mode in range(1,7):
                        token=result(scan,manager)["scan_id"].encode()
                        assert connect(manager,sn.encode(),token,mode,None,None,None,c.byref(session))==0
                        deadline=time.monotonic()+7
                        while time.monotonic()<deadline:
                            assert pump(session)==0
                            records=trace.read_text()
                            if all(records.count(k)==mode for k in ("DEPTH ","RGB ")):
                                break
                            time.sleep(.01)
                        assert all(trace.read_text().count(k)==mode for k in ("start ","DEPTH ","RGB ")), (mode, result(session_state,session))
                        time.sleep(.15)
                        deadline=time.monotonic()+4
                        while (code:=disconnect(session))==2 and time.monotonic()<deadline:
                            assert pump(session)==0
                            time.sleep(.01)
                        assert code==0 and trace.read_text().count("stop ")==mode
                        session=ptr()
                    assert store.read_bytes()==old
                    return
                if extra=="green":
                    first=result(scan,manager)["devices"][0]
                    assert first["dual_green"] and first["source"]=="FACTORY"
                    for op, source in ((1,"CUSTOMER"),(2,"FACTORY")):
                        token=result(scan,manager)["scan_id"].encode()
                        assert green(manager,sn.encode(),token,op)==0
                        assert green(manager,sn.encode(),token,op)==2
                        deadline=time.monotonic()+10
                        while time.monotonic()<deadline:
                            assert poll(manager)==0
                            progress=result(manager_state,manager)["maintenance"]
                            if progress["state"]!="running":
                                break
                            time.sleep(.01)
                        assert progress["kind"]=="dual_green" and progress["state"]=="ready",progress
                        receipt=progress["rgb_lsc"]
                        assert receipt["verified"] and receipt["trial_loaded"] and receipt["source"]==source
                        assert green(manager,sn.encode(),token,op)==4
                        actual=result(scan,manager)["devices"][0]
                        assert actual["public_sn"]==sn and actual["key_id"]==first["key_id"]
                        assert actual["rgb_sha256"]==receipt["iq_sha256"]
                        assert (actual["rgb_sha256"]==first["rgb_sha256"])==(op==2)
                    assert store.read_bytes()==old
                    print("CX3 SDK measured, committed, read back and restored factory in a temporary fixture")
                    continue
                errors=[]
                def background():
                    try:
                        result(scan,manager,3)
                    except BaseException as exc:
                        errors.append(exc)
                thread=threading.Thread(target=background)
                thread.start()
                thread.join()
                assert not errors
                os.environ["CX101_TEST_USB"]=usb+","+usb
                collision=result(scan,manager)
                assert len(collision["devices"])==2 and all(
                    row["status"]=="conflict" and not row["selectable"] for row in collision["devices"])
                os.environ["CX101_TEST_USB"]=usb
                first=result(scan,manager)
                row=first["devices"][0]
                assert row["selectable"] and row["verified"] and row["public_sn"]==sn,row
                def inspect(token,flag=0,code=0):
                    raw,count=ptr(1),c.c_uint32(99)
                    assert query(manager,sn.encode(),token.encode(),flag,c.byref(raw),c.byref(count))==code
                    if not code:
                        data=json.loads(c.string_at(raw,count.value-1))
                        assert free(raw)==0
                        assert data["public_sn"]==sn and data["service_version"]==row["version"]
                        assert data["image_build"] is None and data["build_verified"] is False
                        assert data["certificate_sha256"]==row["certificate_sha256"]
                    else:assert not raw.value and not count.value
                inspect(first["scan_id"])
                inspect(first["scan_id"],2,1)
                def start(number,token,mode=1):
                    return connect(manager,number.encode(),token.encode(),mode,None,None,None,c.byref(session))
                for bad in (usb, " "+sn,sn+" ",sn[:8]+"-"+sn[8:], "IO01AAAA2222",sn+"\n"):
                    assert start(bad,first["scan_id"])==1 and not session.value
                assert start(sn,first["scan_id"],7)==1
                second=result(scan,manager)
                inspect(first["scan_id"],0,4)
                assert start(sn,first["scan_id"])==4
                os.environ["CX101_TEST_USB"]="1111111111111111"
                assert start(sn,second["scan_id"])==4 and not session.value
                os.environ["CX101_TEST_USB"]=usb
                token=result(scan,manager)["scan_id"]
                grouped="-".join((sn[:4],sn[4:8],sn[8:]))
                for mode in range(1,7):
                    assert start(grouped,token,mode)==0
                    observed=result(info,session)
                    assert observed["public_sn"]==sn and observed["usb_serial"]==usb
                    assert observed["certificate_sha256"]==row["certificate_sha256"]
                    assert observed["device_id"]==row["device_id"]
                    assert observed["maintenance"] and "unitId" not in observed
                    inspect(token,0,2)
                    result(scan,manager,2)
                    # Disconnect before the queued start. This test makes no sensor/streaming claim.
                    assert disconnect(session)==0
                    session=ptr()
                    assert start(sn,token)==4
                    token=result(scan,manager)["scan_id"]
                if not count:
                    old_path=ConnectOptions(size=c.sizeof(ConnectOptions),abi=3,target=1,mode=1,policy=1)
                    assert saved_only(c.byref(old_path),None,None,None,c.byref(session))==4 and not session.value
                def operation(name,fn,*args):
                    selected=result(scan,manager)["devices"][0]
                    device_id=selected["device_id"].encode()
                    assert fn(manager,device_id,*args)==0
                    deadline=time.monotonic()+8
                    while time.monotonic()<deadline:
                        assert poll(manager)==0
                        state=result(manager_state,manager)[name]
                        if state["state"]!="running":
                            break
                        time.sleep(0.01)
                    assert state["state"]=="ready",state
                    if name=="recovery":
                        assert state["faults_cleared"]
                    assert fn(manager,device_id,*args)==4
                # The harness enforces a per-device cooldown for maintenance.
                time.sleep(5.1)
                if count:
                    operation("recovery",recover)
                else:
                    operation("maintenance",maintain,1)
                assert store.read_bytes()==old and len(result(saved,manager))==count
                print("CX3 scan, TLS, S/N selection, callback ownership, six request modes and unchanged",count,"profiles: OK")
            finally:
                if session.value:
                    disconnect(session)
                assert close(manager)==0


if __name__=="__main__":
    run(*sys.argv[1:])
