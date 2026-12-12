"""Validate JSON Schema files, examples and real offline DLL JSON responses."""
import argparse
from contextlib import nullcontext
import ctypes as c
import json
import os
from pathlib import Path
from test_depth_sdk_abi import Options, write_registry

def run(dll_path, schemas, output, selftests=()):
    from jsonschema import Draft202012Validator
    definitions = {p.name.removesuffix('.schema.json'): json.loads(p.read_text(encoding='utf-8'))
                   for p in schemas.glob('*.schema.json')}
    for schema in definitions.values():
        Draft202012Validator.check_schema(schema)
    validators = {name: Draft202012Validator(schema) for name, schema in definitions.items()}
    for report in selftests:
        data = json.loads(report.read_text(encoding='utf-8'))
        validators['SelfTestReport'].validate(data)
        assert not validators['SelfTestReport'].is_valid({**data, 'schema': 0})
    samples = json.loads((schemas / 'samples.json').read_text(encoding='utf-8'))
    for name, sample in samples.items():
        validators[name.split('_')[0]].validate(sample)
    for invalid in (-1, 0, 7, 24, 25, 30, 31, 32, 33, '3', None):
        assert not validators['GetState'].is_valid({**samples['GetState_Connect'], 'mode': invalid})
    for field, invalid in [('modes', [1, 2, 3]), ('supported_modes', [1, 24])]:
        assert not validators['ListDevices'].is_valid([{**samples['ListDevices'][0], field: invalid}])
    presets = [(48, 32, 11, 24), (48, 32, 12, 25), (8, 8, 0, 30),
               (8, 8, 2, 31), (16, 16, 5, 32), (16, 16, 6, 33)]
    for index, (w, h, sensor, board) in enumerate(presets):
        metadata = dict(samples['FrameMetadata'], width=w, height=h, dtof_width=w, dtof_height=h,
                        dtof_bytes=w*h*4, sensor_mode=sensor, candidate_mode=board)
        validators['FrameMetadata'].validate(metadata)
        # Flip just one field, including the precision preset on the same grid.
        other_w, other_h, _, _ = presets[(index + 2) % len(presets)]
        _, _, other_sensor, other_board = presets[index ^ 1]
        for key, value in dict(width=other_w, height=other_h, dtof_width=other_w, dtof_height=other_h,
                               dtof_bytes=other_w*other_h*4, sensor_mode=other_sensor, candidate_mode=other_board).items():
            assert not validators['FrameMetadata'].is_valid({**metadata, key: value}), (board, key)
    assert not validators['GetUsbStatus'].is_valid({'state': 'idle'})
    assert not validators['FrameMetadata'].is_valid({**samples['FrameMetadata'], 'width': 640})
    for value in (2**53 - 1, 2**53, 2**53 + 1):
        metadata = {**samples['FrameMetadata'], 'tof_timestamp_ns': value, 'raw_host_dispatch_ns': str(value)}
        validators['FrameMetadata'].validate(metadata)
        assert not validators['FrameMetadata'].is_valid({**metadata, 'raw_host_dispatch_ns': value})
        assert not validators['FrameMetadata'].is_valid({**metadata, 'tof_timestamp_ns': str(value)})
        usb = {**samples['GetUsbStatus'], 'check_id': value}
        validators['GetUsbStatus'].validate(usb)
        assert not validators['GetUsbStatus'].is_valid({**usb, 'check_id': str(value)})
    manager_sample = samples['GetDeviceManagerState']
    assert not validators['GetDeviceManagerState'].is_valid({**manager_sample, 'usb': {**manager_sample['usb'], 'device_id': 'example'}})
    assert "rgb_lsc" not in definitions["GetDeviceManagerState"]["properties"]
    dll = c.CDLL(str(dll_path))
    def bind(name, *args):
        f=getattr(dll,'CxwlDepth_'+name); f.argtypes=args; f.restype=c.c_int32; return f
    handle=c.c_void_p
    open_sdk=bind('Open',c.POINTER(Options),c.POINTER(handle))
    close=bind('Close',handle)
    set_mode=bind('SetMode',handle,c.c_uint32)
    manager_open=bind('OpenDeviceManager',c.POINTER(Options),handle,handle,c.POINTER(handle))
    manager_close=bind('CloseDeviceManager',handle)
    functions={n:bind(n,handle,handle,c.POINTER(c.c_uint32)) for n in
               ('ListDevices','GetState','GetUsbStatus','ListSavedDevices','GetDeviceManagerState')}
    def read(name, h):
        size=c.c_uint32()
        assert functions[name](h,None,c.byref(size))==0 and size.value>0
        for _ in range(8):
            buffer=c.create_string_buffer(size.value)
            result=functions[name](h,buffer,c.byref(size))
            if result==5: continue
            assert result==0
            value=json.loads(buffer.value.decode('utf-8'))
            validators[name].validate(value)
            return value
        raise AssertionError('JSON grew repeatedly')
    registry=output/'devices.json'; write_registry(registry)
    options=Options(c.sizeof(Options),3,str(dll_path.parent).encode(),str(registry).encode())
    session=handle()
    assert open_sdk(c.byref(options),c.byref(session))==0
    observed={}
    try:
        for name in ('ListDevices','GetState','GetUsbStatus'): observed[name]=read(name,session)
        for mode in range(1, 7):
            assert set_mode(session, mode) == 0
            assert read('GetState', session)['mode'] == mode
    finally: assert close(session)==0
    manager=handle()
    assert manager_open(c.byref(options),None,None,c.byref(manager))==0
    try:
        for name in ('ListSavedDevices','GetDeviceManagerState'): observed[name]=read(name,manager)
    finally: assert manager_close(manager)==0
    # These contain only synthetic fixture identities; never query live registries.
    (output/'observed-json.json').write_text(json.dumps(observed,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'PASS {len(validators)} schemas, {len(selftests)} SelfTest reports, samples, 64-bit boundaries and five live library queries offline')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dll',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--schemas',type=Path,default=Path(__file__).resolve().parents[1]/'docs/sdk/schemas')
    p.add_argument('--selftest-report', action='append', type=Path, default=[])
    args=p.parse_args()
    os.environ['RV_TEST_OFFLINE_ONLY']='1'
    args.output.mkdir(parents=True,exist_ok=False)
    with (os.add_dll_directory(str(args.dll.resolve().parent)) if os.name == "nt" else nullcontext()):
        run(args.dll.resolve(),args.schemas,args.output.resolve(),args.selftest_report)

