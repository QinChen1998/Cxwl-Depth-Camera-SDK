"""Collect an already accepted Windows + Linux pair of editions into a fresh local drop."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from customer_sdk import BANNED, HEADERS, ROOT, audit, digest, ensure, load, put
import sdk_extensions

FOLDERS = {'Base': 'SDK基础版', 'IMU': 'SDK IMU适配版'}
LINUX = {'x86-64': 'linux-x64', 'ARM64': 'linux-arm64'}
GUIDE = '00-SDK选型指南.md'


def linux_manifest(archive):
    """Read the Linux archive without materialising its ELF symlinks on Windows."""
    files, links, seen = {}, {}, set()
    payload, sums = None, None
    root = archive.name.removesuffix('.tar.gz')
    with tarfile.open(archive, 'r|gz') as handle:
        for item in handle:
            path = PurePosixPath(item.name)
            ensure(path.parts and path.parts[0] == root and '..' not in path.parts
                   and '\\' not in item.name and path not in seen and not BANNED.search(item.name), item.name)
            seen.add(path)
            name = path.relative_to(root).as_posix()
            if item.isdir():
                continue
            if item.issym():
                target = PurePosixPath(item.linkname)
                ensure(target.name == item.linkname and item.linkname not in ('', '.', '..'), name)
                links[name] = str(PurePosixPath(name).with_name(item.linkname))
                continue
            ensure(item.isfile(), name)
            with handle.extractfile(item) as content:
                data = content.read()
            if name == 'SHA256SUMS':
                sums = {line[66:]:line[:64] for line in data.decode().splitlines()}
                continue
            if name == 'sdk-manifest.json':
                payload = json.loads(data)
            if name == 'StartCapture.sh' or name.startswith('Example/bin/'):
                ensure(item.mode & 0o111, f'Not executable: {name}')
            files[name] = hashlib.sha256(data).hexdigest()
    for name, target in links.items():
        visited = {name}
        while target in links:
            ensure(target not in visited, f'Cyclic link: {name}')
            visited.add(target)
            target = links[target]
        files[name] = files[target]
    ensure(sums == files and payload, f'Bad checksum catalog: {archive}')
    files.pop('sdk-manifest.json')
    ensure(payload['sha256'] == files, f'Unexpected contents: {archive}')
    return payload


def zip_windows(root, archive):
    members = {}
    with ZipFile(archive, 'x', compression=ZIP_DEFLATED) as handle:
        for file in sorted(root.rglob('*')):
            if file.is_file():
                name = archive.stem + '/' + file.relative_to(root).as_posix()
                handle.write(file, name)
                members[name] = digest(file)
    with ZipFile(archive) as handle:
        ensure(len(handle.namelist()) == len(members), 'Windows file count')
        for key, sha in members.items():
            ensure(hashlib.sha256(handle.read(key)).hexdigest() == sha, key)


def collect(args):
    product = load(ROOT/'sdk/product.json')
    version, abi = product['sdk_version'], product['abi_version']
    inputs = {'x86-64': args.x64, 'ARM64': args.arm64}
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    for path in [*FOLDERS.values(), GUIDE]:
        ensure(not (output/path).exists(), f'Choose a fresh destination: {path}')
    headers = {'SDK/include/'+name:digest(ROOT/'sdk'/name) for name in HEADERS}
    shared = {}

    def compare(meta, platform, edition):
        ensure((meta['sdk_version'], meta['abi_version'], meta['platform'], meta['edition'], meta['audience'])
               == (version, abi, platform, edition, 'customer'), 'Version, ABI or architecture mismatch')
        files = meta['sha256']
        for name, sha in headers.items():
            ensure(files[name] == sha, f'Inconsistent header: {name}')
        for src, name in sdk_extensions.files(edition):
            ensure(files.get(name) == digest(src), f'Inconsistent binding: {name}')
        wheel = 'Example/python/' + sdk_extensions.wheel_name(version)
        ensure(files[wheel] == shared.setdefault('python_wheel', files[wheel]), 'Python wheels differ')
        sdk = {k:v for k,v in files.items() if k.startswith('SDK/') and not k.endswith('.exe')}
        ensure(sdk and shared.setdefault(platform, sdk) == sdk, 'Core SDK differs between editions')
        docs = {k:v for k,v in files.items() if k.startswith('Doc/')}
        ensure(docs and shared.setdefault('manual', docs) == docs, 'Inconsistent manual')

    with tempfile.TemporaryDirectory(dir=output, prefix='.sdk-') as scratch:
        temp = Path(scratch)
        for edition, folder in FOLDERS.items():
            prefix = 'CXWL-Depth-SDK-'+version+'-'+edition+'-'
            dest = temp/folder
            win = dest/'Windows-x64'
            source = args.windows/edition/win.name
            audit(source)
            shutil.copytree(source, win)
            print(audit(win), flush=True)
            compare(load(win/'sdk-manifest.json'), 'windows-x64', edition)
            zipped = dest/(prefix+'Windows-x64.zip')
            zip_windows(win, zipped)
            put(dest/(zipped.name+'.sha256'), f'{digest(zipped)}  {zipped.name}\n')
            for label, platform in LINUX.items():
                name = prefix+'Linux-'+label+'.tar.gz'
                path = inputs[label]/edition/name
                archive = dest/name
                shutil.copyfile(path, archive)
                expected = f'{digest(archive)}  {name}\n'
                ensure(path.with_name(name+'.sha256').read_text(encoding='ascii') == expected, name)
                compare(linux_manifest(archive), platform, edition)
                put(dest/(name+'.sha256'), expected)
                print(name, flush=True)
        guide = (ROOT/'tools/sdk_package/SDK选型指南.md.in').read_text(encoding='utf-8')
        guide = guide.replace('@VERSION@', version).replace('@ABI@', str(abi))
        ensure(not BANNED.search(guide), 'Unexpected wording in the guide')
        for link in re.findall(r'\]\(<([^>]+)>\)', guide):
            target = (temp/link).resolve()
            ensure(target.is_relative_to(temp) and target.exists(), link)
        put(temp/GUIDE, guide)
        for name in [*FOLDERS.values(), GUIDE]:
            (temp/name).rename(output/name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('windows','x64','arm64','output'):
        parser.add_argument('--'+key, type=Path, required=True)
    collect(parser.parse_args())
