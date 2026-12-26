"""Read-only lab scan with an isolated profile store. Never starts capture, enrollment or ADB."""
import argparse
import ctypes as c
import json
import os
from pathlib import Path
import tempfile
from contextlib import nullcontext

from test_cx101_loopback import Options, legacy_store


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--library",type=Path,required=True)
    parser.add_argument("--qt-bin",type=Path)
    parser.add_argument("--report",type=Path,required=True)
    parser.add_argument("--expect-legacy",action="store_true")
    args=parser.parse_args()
    sdk=args.library.resolve(strict=True)
    with (os.add_dll_directory(str(args.qt_bin)) if os.name=='nt' else nullcontext()), \
            tempfile.TemporaryDirectory() as tmp:
        lib=c.CDLL(str(sdk))
        registry=Path(tmp)/"devices.json"
        legacy_store(registry,0)
        old=registry.read_bytes()
        options=Options(c.sizeof(Options),3,str(sdk.parent).encode(),str(registry).encode())
        handle,data,n=c.c_void_p(),c.c_void_p(),c.c_uint32()
        assert lib.CxwlDepth_OpenDeviceManager(c.byref(options),None,None,c.byref(handle))==0
        try:
            assert lib.CxwlDepth_ListAttachedDevicesAlloc(handle,c.byref(data),c.byref(n))==0
            try:
                result=json.loads(c.string_at(data,n.value-1))
            finally:
                assert lib.CxwlDepth_FreeJson(data)==0
        finally:
            assert lib.CxwlDepth_CloseDeviceManager(handle)==0
        assert registry.read_bytes()==old
        rows=result["devices"]
        report=dict(count=len(rows),storeUnchanged=True,devices=[
            {"status":r["status"],"last4":r["usb_serial"][-4:],"selectable":r["selectable"],
             "productNumberReported":bool(r.get("public_sn"))} for r in rows])
        print(report)
        args.report.write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
        if args.expect_legacy:
            assert len(rows)==1 and rows[0]["status"]=="legacy_cx2" and not rows[0]["selectable"]
            assert not rows[0].get("public_sn") and not rows[0].get("device_id")


if __name__=="__main__":
    main()
