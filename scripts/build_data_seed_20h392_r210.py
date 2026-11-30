#!/usr/bin/env python3
"""Create a mutable RAM Data seed using Apple's formatter and original 20H392 var.

Only public Apple IPSW input is fetched. No kernel, trust cache, private key,
personal Data volume, or complete IPSW is uploaded by the workflow.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import shutil
import stat
import struct
import subprocess
import sys
import zipfile
from apfs_seed_slots import inspect_slots

LAUNCHD = '12370e5ee35bf28ae479b6c4b4455f4f4693ab803e37c5eb3032537c18cac61c'
LOGICAL = 1536 * 1024**2


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def run(*args):
    return subprocess.check_output(list(map(str, args)))


def attach(image, target, readonly):
    target.mkdir()
    command = ['hdiutil', 'attach', '-nobrowse', '-owners', 'on',
               '-mountpoint', str(target), '-plist']
    if readonly:
        command += ['-readonly']
    entities = plistlib.loads(run(*command, image))['system-entities']
    mounted = [v for v in entities if v.get('mount-point') == str(target)]
    if len(mounted) != 1:
        raise RuntimeError('Expected exactly one mounted volume in image')
    return entities[0]['dev-entry'], mounted[0]['dev-entry']


def validate_tree(root, entries):
    for entry in entries:
        rel = PurePosixPath(entry['path'])
        if rel.is_absolute() or '..' in rel.parts:
            raise ValueError('Invalid expected path')
        path = root / rel
        value = path.lstat()
        expected = entry['type']
        actual = ('symlink' if stat.S_ISLNK(value.st_mode) else
                  'directory' if stat.S_ISDIR(value.st_mode) else
                  'file' if stat.S_ISREG(value.st_mode) else 'unsupported')
        if actual != expected or stat.S_IMODE(value.st_mode) != int(entry['mode'], 8):
            raise ValueError(f'Type/mode differs: {rel}')
        if (value.st_uid, value.st_gid) != (entry['uid'], entry['gid']):
            raise ValueError(f'Ownership differs: {rel}')
        if expected == 'file' and (value.st_size != entry['bytes'] or sha(path) != entry['sha256']):
            raise ValueError(f'Original content differs: {rel}')
        if expected == 'symlink' and os.readlink(path) != entry['target']:
            raise ValueError(f'Original symlink differs: {rel}')


def copy_tree(source, target, entries):
    # The source paths, kinds and contents were independently pinned on Linux.
    # Never traverse a symlink while creating children in the new filesystem.
    for entry in sorted(entries, key=lambda e: (len(PurePosixPath(e['path']).parts), e['path'])):
        src, dst = source / entry['path'], target / entry['path']
        if entry['type'] == 'directory':
            dst.mkdir(exist_ok=True)
        elif entry['type'] == 'symlink':
            dst.symlink_to(os.readlink(src))
        elif entry['type'] == 'file':
            shutil.copyfile(src, dst, follow_symlinks=False)
        else:
            raise ValueError('Unsupported seed entry')
        os.chown(dst, entry['uid'], entry['gid'], follow_symlinks=False)
        os.chmod(dst, int(entry['mode'], 8), follow_symlinks=False)
    validate_tree(target, entries)
    for name, mode, uid, gid in [('keybags', 0o700, 0, 0),
                                 ('mobile/tmp', 0o700, 501, 501),
                                 ('tmp', 0o1777, 0, 0), ('run', 0o755, 0, 0)]:
        p = target / name
        if not p.exists():
            p.mkdir(parents=True)
            os.chown(p, uid, gid)
            os.chmod(p, mode)
        if name == 'tmp':
            os.chmod(p, mode)
    # tzinit must perform its original symlink operation on the device.
    if (target / 'db/timezone/zoneinfo').is_symlink() or (target / 'db/timezone/zoneinfo').exists():
        raise ValueError('Do not pre-create tzinit output')


def prove_new_volume(raw, output, volume_uuid):
    # Exercise a live second-volume creation on an isolated copy of this artifact.
    copy = output / 'slot-probe.cdr'
    shutil.copyfile(raw, copy)
    device, volume = attach(copy, output / 'slot-probe-mount', False)
    try:
        def matching():
            rows = plistlib.loads(run('diskutil', 'apfs', 'list', '-plist'))['Containers']
            selected = [row for row in rows if any(v['DeviceIdentifier'] == Path(volume).name
                        for v in row['Volumes'])]
            if len(selected) != 1:
                raise ValueError('Cannot bind the temporary copy to one APFS container')
            return selected[0]

        before = matching()
        identity = [v['APFSVolumeUUID'] for v in before['Volumes']]
        if identity != [volume_uuid] or len(before['PhysicalStores']) != 1:
            raise ValueError('Unexpected APFS volumes in the temporary copy')
        run('diskutil', 'apfs', 'addVolume', before['ContainerReference'], 'APFS', 'SecondVolumeProbe')
        after = matching()
        names = sorted(v['Name'] for v in after['Volumes'])
        if after['ContainerReference'] != before['ContainerReference'] or names != ['OwnerData', 'SecondVolumeProbe']:
            raise ValueError('Native addVolume did not preserve and extend the test container')
        return dict(volumes_before=1, volumes_after=2, apple_add_volume_passed=True)
    finally:
        run('hdiutil', 'detach', device)
        copy.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unixnu', type=Path, required=True)
    parser.add_argument('--darwinboot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--gpu-addon', type=Path, required=True)
    parser.add_argument('--trust-json', type=Path, required=True)
    a = parser.parse_args()
    if platform.system() != 'Darwin' or os.geteuid() != 0:
        raise SystemExit('Requires macOS runner and sudo for original ownership')
    out = a.output.resolve()
    addon_src = a.gpu_addon.resolve()
    trust_src = a.trust_json.resolve()
    addon_bytes = addon_src.read_bytes()
    if len(addon_bytes) < 24 or addon_bytes[:8] != b'NGPUADD2':
        raise ValueError('Invalid NGPUADD2 gpu-addon input')
    addon_count, addon_pad, addon_total = struct.unpack_from('<IIQ', addon_bytes, 8)
    if addon_pad != 0 or addon_total != len(addon_bytes) or not (1 <= addon_count <= 256):
        raise ValueError('Corrupt NGPUADD2 header')
    if len(addon_bytes) > 22 * 1024**2:
        raise ValueError(f'gpu-addon too large for 96 MiB boot partition: {len(addon_bytes)}')
    addon_sha = sha(addon_src)
    trust_meta = json.loads(trust_src.read_text())
    trust_sha = sha(trust_src)
    out.mkdir(exist_ok=False)
    sys.path.insert(0, str(a.unixnu.resolve() / 'scripts'))
    from unixnu.ipsw import RangeFile
    sys.path.insert(0, str(a.darwinboot.resolve() / 'Test'))
    from packed_ramdisk import pack
    profile = {'url': 'https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77006/1158E502-D76D-4226-AA06-ED5E30CD1111/iPhone10,3,iPhone10,6_16.7.16_20H392_Restore.ipsw',
               'sha256': {'087-86698-044.dmg': '80f426d5b8fca8552f95be427434f1911dbb4c2c6d28aad94f2426ddd0c92483'}}
    stream = RangeFile(profile['url'])
    archive = zipfile.ZipFile(stream)
    manifest = plistlib.loads(archive.read('BuildManifest.plist'))
    if (manifest['ProductVersion'], manifest['ProductBuildVersion']) != ('16.7.16', '20H392'):
        raise ValueError('Wrong IPSW build')
    if 'iPhone10,3' not in manifest['SupportedProductTypes']:
        raise ValueError('Wrong IPSW product')
    identity = [i for i in manifest['BuildIdentities']
                if i['Info']['DeviceClass'] == 'd22ap' and i['Info']['RestoreBehavior'] == 'Erase'
                and int(i['ApChipID'], 16) == 32789 and int(i['ApBoardID'], 16) == 6]
    if len(identity) != 1:
        raise ValueError('Require unique original erase identity')
    member = identity[0]['Manifest']['OS']['Info']['Path']
    expected_hash = profile['sha256'][Path(member).name]
    dmg = out / 'original-os.dmg'
    print(f'Fetching only pinned OS member {member}', flush=True)
    with archive.open(member) as source, dmg.open('xb') as dest:
        shutil.copyfileobj(source, dest, 8 << 20)
    if sha(dmg) != expected_hash:
        raise ValueError('OS DMG hash mismatch')
    archive.close()
    expected = json.loads(Path(__file__).resolve().with_name('expected-var-20H392.json').read_text())['entries']
    os_device, _ = attach(dmg, out / 'os-mount', True)
    raw = out / 'data-20H392.cdr'
    try:
        os_mount = out / 'os-mount'
        if sha(os_mount / 'sbin/launchd') != LAUNCHD:
            raise ValueError('Original launchd pin mismatch')
        source = os_mount / 'private/var'
        validate_tree(source, expected)
        run('hdiutil', 'create', '-size', '1536m', '-layout', 'NONE', '-fs', 'APFS',
            '-volname', 'OwnerData', '-type', 'UDTO', raw)
        data_device, volume = attach(raw, out / 'data-mount', False)
        try:
            info = plistlib.loads(run('diskutil', 'info', '-plist', volume))
            volume_uuid = info['VolumeUUID']
            copy_tree(source, out / 'data-mount', expected)
            if any((out / 'data-mount/keybags').iterdir()):
                raise ValueError('Factory seed keybags directory is not empty')
            ngpu_dir = out / 'data-mount/ngpu'
            ngpu_dir.mkdir(mode=0o755, exist_ok=False)
            os.chown(ngpu_dir, 0, 0)
            os.chmod(ngpu_dir, 0o755)
            dst_addon = ngpu_dir / 'gpuaddon.bin'
            shutil.copyfile(addon_src, dst_addon)
            os.chown(dst_addon, 0, 0)
            os.chmod(dst_addon, 0o644)
            if sha(dst_addon) != addon_sha:
                raise ValueError('Staged gpuaddon.bin hash mismatch')
            dst_trust = ngpu_dir / 'trust.json'
            shutil.copyfile(trust_src, dst_trust)
            os.chown(dst_trust, 0, 0)
            os.chmod(dst_trust, 0o644)
            if sha(dst_trust) != trust_sha:
                raise ValueError('Staged trust.json hash mismatch')
            run('sync')
            run('diskutil', 'unmount', volume)
            with (out / 'fsck-apfs.log').open('wb') as log:
                result = subprocess.run(['/sbin/fsck_apfs', '-n', data_device], stdout=log, stderr=subprocess.STDOUT)
            if result.returncode:
                raise ValueError(f'Apple fsck_apfs failed: {result.returncode}')
        finally:
            run('hdiutil', 'detach', data_device)
    finally:
        run('hdiutil', 'detach', os_device)
    if raw.stat().st_size != LOGICAL or raw.open('rb').read(36)[32:36] != b'NXSB':
        raise ValueError('Expected raw APFS container, no GPT wrapper')

    with raw.open('rb') as raw_image:
        def read(offset, length):
            raw_image.seek(offset)
            return raw_image.read(length)
        slots = inspect_slots(read, LOGICAL)
    if slots['occupied_volumes'] != 1 or slots['free_volume_slots'] < 1:
        raise ValueError('Expected one occupied and one available volume slot')
    original_sha256 = sha(raw)
    proof = prove_new_volume(raw, out, volume_uuid)
    if sha(raw) != original_sha256:
        raise ValueError('Second-volume proof altered the original seed')
    metadata = pack(raw, out / 'data-20H392.dbr')
    if metadata['sha256'] != sha(raw):
        raise ValueError('Packed reconstruction differs from complete raw image')
    report = dict(metadata, volume_uuid=volume_uuid, source_build='20H392', apfs_slots=slots, slot_proof=proof,
                  gpu_addon_path='ngpu/gpuaddon.bin', gpu_addon_bytes=len(addon_bytes), gpu_addon_sha256=addon_sha,
                  gpu_addon_entries=addon_count, metal_trust=trust_meta, metal_trust_sha256=trust_sha,
                  source_os_member=member, source_os_sha256=expected_hash,
                  source_launchd_sha256=LAUNCHD,
                  source_entries=len(expected), source_regular_files=sum(e['type'] == 'file' for e in expected),
                  expected_var_sha256=sha(Path(__file__).resolve().with_name('expected-var-20H392.json')),
                  apple_fsck_passed=True, initial_tree_content_and_posix_metadata_checked=True,
                  guest_mutable=True, persistent=False, initial_seed_signature_verified=False,
                  owner_keybag_created=False, os_inputs_modified=False,
                  runtime_qualified=False,
                  limits=['Factory var tree only; staged_system_apps excluded.',
                          'Mutable RAM Data, discarded on reboot. No user keybag, signed Data policy, or production storage claim.',
                          'Native iOS APFS mount, tzinit and later userspace still require device evidence.'])
    (out / 'seed.json').write_text(json.dumps(report, indent=2) + '\n')
    shutil.copyfile(Path(__file__).resolve().with_name('expected-var-20H392.json'), out / 'expected-var-20H392.json')
    shutil.copyfile(trust_src, out / 'trust.json')
    shutil.copyfile(addon_src, out / 'gpuaddon-ios16.bin')
    print(json.dumps(report, indent=2), flush=True)
    dmg.unlink()
    raw.unlink()


if __name__ == '__main__':
    main()
