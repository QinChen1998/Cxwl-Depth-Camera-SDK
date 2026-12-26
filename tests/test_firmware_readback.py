"""Read-only firmware query, loopback-only TLS 1.3 targets. Never use a device or station root."""
import base64
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import secrets
import socketserver
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import uuid
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID as N, ExtendedKeyUsageOID as EKU

SERIAL = 'a123456789abcdef'
SN = 'TESTFWQBA234'
HOST = 'usb-' + SERIAL + '.cx101.invalid'
BUILD = 'EM105-TEST-02'
VERSION = '1.0.0-rc.1-usb-cx3'
BOOT = str(uuid.uuid4())
INSTANCE = uuid.uuid4().hex
KID = secrets.token_hex(32)
META = dict(version=VERSION, firmware='PRODUCTION', public_sn=SN, model='EMRGBD-105', revision='1',
            key_id=KID, part_no='EMRGBD-105-STD', source='FACTORY', config_sha256=secrets.token_hex(32),
            rgb_sha256=secrets.token_hex(32), modes=[24, 25, 30, 31, 32, 33], active=False,
            epoch=uuid.uuid4().hex, maintenance=True, dual_green=True)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def identities(folder):
    def pair():
        return ec.generate_private_key(ec.SECP256R1())

    def certificate(name, key, is_ca):
        now = dt.datetime.now(dt.timezone.utc)
        c = (x509.CertificateBuilder().subject_name(name).issuer_name(label).public_key(key.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=2))
             .not_valid_after(now + dt.timedelta(hours=2))
             .add_extension(x509.BasicConstraints(is_ca, 0 if is_ca else None), True)
             .add_extension(x509.KeyUsage(not is_ca, False, False, False, False, is_ca, is_ca, False, False), True))
        if not is_ca:
            c = (c.add_extension(x509.ExtendedKeyUsage([EKU.SERVER_AUTH]), False)
                 .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), False))
        return c.sign(root, hashes.SHA256())

    root = pair()
    label = x509.Name([x509.NameAttribute(N.COMMON_NAME, 'Temporary SDK fixture')])
    (folder / 'ca.pem').write_bytes(certificate(label, root, True).public_bytes(ser.Encoding.PEM))
    result = []
    attrs = [(N.COMMON_NAME, SN), (N.ORGANIZATION_NAME, META['model']), (N.ORGANIZATIONAL_UNIT_NAME, META['part_no']),
             (N.SERIAL_NUMBER, '1'), (N.USER_ID, KID)]
    for _ in range(2):
        k = pair()
        cert = certificate(x509.Name([x509.NameAttribute(n, v) for n, v in attrs]), k, False)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
        secret = secrets.token_urlsafe(24).encode()
        path = folder / 'fixture.pem'
        path.write_bytes(cert.public_bytes(ser.Encoding.PEM) + k.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.BestAvailableEncryption(secret)))
        ctx.load_cert_chain(path, password=secret)
        ctx.num_tickets = 0
        path.unlink()
        result.append(ctx)
    return result


def frame(b):
    return struct.pack('!I', len(b)) + b


def run(folder, tools):
    primary, other = identities(folder)
    visited, errors = [], []
    fault = ''

    class Peer(socketserver.BaseRequestHandler):
        def handle(self):
            raw = self.request
            raw.settimeout(5)
            try:
                self.exchange(raw)
            except (OSError, ssl.SSLError):
                if not fault:
                    errors.append('unexpected disconnect')
            except Exception as exc:
                errors.append(str(exc))

        def exchange(self, raw):
            inspect = self.server.inspect
            if inspect:
                visited.append(fault)
                if fault == 'unsupported':
                    return
                nonce = secrets.token_hex(32)
                blob = secrets.token_bytes(188)
                head = ['EM105-1', SERIAL, BOOT, '14', nonce, sha(blob), BUILD]
                if fault == 'boot':
                    head[2] = str(uuid.uuid4())
                if fault == 'header':
                    head[5] = secrets.token_hex(32)
                raw.sendall((' '.join(head) + '\n').encode() + base64.b64encode(blob) + b'\n')
                if fault in ('boot', 'header'):
                    assert raw.recv(1) == b''
                    return
                with raw.makefile('rb') as req:
                    assert req.read(74) == b'EM105-PORTABLE-1'.ljust(74)
            raw.sendall(b'CX3\n')
            ctx = other if inspect and fault == 'different-leaf' else primary
            with ctx.wrap_socket(raw, server_side=True) as tls:
                if not inspect:
                    tls.sendall(f'CX3 {SERIAL} {BOOT} {INSTANCE} {secrets.token_hex(16)}\n'.encode())
                    with tls.makefile('rb') as req:
                        msg = req.readline(769).decode().split()
                    assert msg[0] == 'CX3' and msg[2:] == ['HELLO', BOOT, '-', '-']
                    reply = dict(v=3, id=msg[1], code='ok', serial=SERIAL, boot=BOOT, instance=INSTANCE, body=META)
                    tls.sendall(frame(json.dumps(reply, separators=(',', ':')).encode()))
                    return
                if fault == 'different-leaf':
                    return
                body = ['EM105-PW1', nonce, SERIAL, SN, '1', secrets.token_hex(32), BUILD, BOOT]
                if fault == 'length':
                    tls.sendall(struct.pack('!I', 513))
                    return
                if fault:
                    body[int(fault)] = 'mismatch'
                tls.sendall(frame(' '.join(body).encode()))
                # Clients must not send any credentials or commands after read-only inspection.
                assert tls.recv(1) == b''

    def start(stack, inspect):
        server = stack.enter_context(socketserver.TCPServer(('127.0.0.1', 0), Peer))
        server.inspect = inspect
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        stack.callback(worker.join)
        stack.callback(server.shutdown)
        return str(server.server_address[1])

    transport = (tools / ('CxwlDepthSdk.dll' if os.name == 'nt' else 'libCxwlDepthSdk.so')).read_bytes()
    for marker in ('CX101_TEST_USB', 'CX101_TEST_PORT', 'CX101_TEST_INSPECT_PORT', 'CX101_TEST_CA'):
        if marker.encode() not in transport:
            raise ValueError('Use the standalone loopback test SDK only')
    with contextlib.ExitStack() as stack:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('RV_', 'CX101_', 'CXWL_', 'QT_'))}
        env.update(CX101_TEST_USB=SERIAL, CX101_TEST_CA=str(folder / 'ca.pem'),
                   CX101_TEST_PORT=start(stack, False), CX101_TEST_INSPECT_PORT=start(stack, True))
        for cpp in [False, True]:
            exe = 'CxwlDepth' + ('CppQuickStart' if cpp else 'DeviceManagement') + ('.exe' if os.name == 'nt' else '')
            cases = ['', 'unsupported', 'boot', 'header', 'different-leaf', 'length'] + [str(n) for n in range(8)]
            for case in ['plain'] + (cases[:2] if cpp else cases):
                fault = '' if case == 'plain' else case
                before = len(visited)
                mode = 'firmware' if case == 'plain' else 'build'
                cmd = '--' + mode if cpp else mode + '-sn'
                p = subprocess.run([tools / exe, cmd, SN], cwd=folder, capture_output=True, env=env, timeout=20)
                assert b'QThread' not in p.stderr and b'QWaitCondition' not in p.stderr
                assert p.returncode == (1 if fault else 0), (case, p.returncode, p.stderr[:400], p.stdout[:400])
                assert len(visited) - before == int(case != 'plain')
                if not fault:
                    data = json.loads(p.stdout.splitlines()[-1])
                    assert data['public_sn'] == SN and data['service_version'] == VERSION
                    assert data['image_build'] == (None if case == 'plain' else BUILD)
                    assert data['build_verified'] is (case != 'plain')
                else:
                    assert b'build_verified' not in p.stdout
                assert not errors, errors
            print(exe, 'accepted 2, refused', len(cases) - 1 if not cpp else 1, flush=True)
    assert not errors


if __name__ == '__main__':
    if sys.flags.optimize or len(sys.argv) != 2:
        raise RuntimeError('Pass the directory containing the test runners and loopback SDK')
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), Path(sys.argv[1]).resolve(strict=True))
