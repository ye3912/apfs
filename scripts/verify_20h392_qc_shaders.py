#!/usr/bin/env python3
"""Verify patched metal2vulkan compiles real iOS 16.7.16 (20H392) QuartzCore shaders
including fixed_frag_lph_cph / fixed_frag_lph_cpf with MTLDataTypeUChar3 constants."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

IPSW_URL = (
    'https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77006/'
    '1158E502-D76D-4226-AA06-ED5E30CD1111/'
    'iPhone10,3,iPhone10,6_16.7.16_20H392_Restore.ipsw'
)
OS_DMG_SHA256 = '80f426d5b8fca8552f95be427434f1911dbb4c2c6d28aad94f2426ddd0c92483'
QC_METALLIB_SHA256 = '11c74cc42ce5137b73d44d427f75764f886656d4ddb374422d56b609ed2762d9'


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(8 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def fetch_20h392_qc_metallib(unixnu: Path, dest: Path) -> None:
    sys.path.insert(0, str(unixnu / 'scripts'))
    from unixnu.ipsw import RangeFile

    with tempfile.TemporaryDirectory(prefix='qc20h392-') as td:
        work = Path(td)
        stream = RangeFile(IPSW_URL)
        archive = zipfile.ZipFile(stream)
        manifest = plistlib.loads(archive.read('BuildManifest.plist'))
        assert (manifest['ProductVersion'], manifest['ProductBuildVersion']) == ('16.7.16', '20H392')
        identity = [
            i for i in manifest['BuildIdentities']
            if i['Info']['DeviceClass'] == 'd22ap'
            and i['Info']['RestoreBehavior'] == 'Erase'
            and int(i['ApChipID'], 16) == 32789
            and int(i['ApBoardID'], 16) == 6
        ]
        assert len(identity) == 1
        member = identity[0]['Manifest']['OS']['Info']['Path']
        dmg = work / 'os.dmg'
        print(f'Fetching {member} from pinned 20H392 IPSW...', flush=True)
        with archive.open(member) as src, dmg.open('wb') as dst:
            shutil.copyfileobj(src, dst, 8 << 20)
        archive.close()
        assert sha256_file(dmg) == OS_DMG_SHA256, '20H392 OS DMG SHA-256 mismatch'

        mount = work / 'mnt'
        mount.mkdir()
        raw = subprocess.check_output(
            ['hdiutil', 'attach', '-nobrowse', '-readonly', '-mountpoint', str(mount), '-plist', str(dmg)]
        )
        dev = plistlib.loads(raw)['system-entities'][0]['dev-entry']
        try:
            src_lib = mount / 'System/Library/Frameworks/QuartzCore.framework/default.metallib'
            shutil.copyfile(src_lib, dest)
        finally:
            subprocess.run(['hdiutil', 'detach', dev], check=True)
    got = sha256_file(dest)
    assert got == QC_METALLIB_SHA256, f'QuartzCore default.metallib SHA-256 mismatch: {got}'
    print(f'PASS: extracted verified 20H392 QuartzCore default.metallib ({dest.stat().st_size} B)', flush=True)


def base_frag_constants(**overrides):
    consts = {
        'fc_generic': ('bool', 'false'),
        'fc_vertex_layout': ('uchar', '0'),
        'fc_framebuffer_fetch': ('bool', 'false'),
        'fc_framebuffer_sample': ('bool', 'false'),
        'fc_attachment_count': ('uchar', '1'),
        'fc_has_lod_bias': ('bool', 'false'),
        'fc_has_noise_scale': ('bool', 'false'),
        'fc_has_ycbcr_matrix': ('bool', 'false'),
        'fc_has_gamma_luts': ('bool', 'false'),
        'fc_has_asg_77_weights': ('bool', 'false'),
        'fc_has_attachment_0': ('bool', 'false'),
        'fc_has_attachment_1': ('bool', 'false'),
        'fc_has_attachment_2': ('bool', 'false'),
        'fc_has_image_0A': ('bool', 'false'),
        'fc_has_image_1A': ('bool', 'false'),
        'fc_has_image_0B': ('bool', 'false'),
        'fc_has_image_1B': ('bool', 'false'),
        'fc_has_image_0C': ('bool', 'false'),
        'fc_has_image_1C': ('bool', 'false'),
        'fc_has_noise_tex': ('bool', 'false'),
        'fc_has_lut_tex': ('bool', 'false'),
        'fc_has_color_params': ('bool', 'false'),
        'fc_has_color_trc0': ('bool', 'false'),
        'fc_has_color_trc1': ('bool', 'false'),
        'fc_has_color_cube0': ('bool', 'false'),
        'fc_has_color_cube1': ('bool', 'false'),
        'fc_texture_function': ('uchar', '0'),
        'fc_blend_function': ('uchar', '0'),
        'fc_destination_function': ('uchar', '0'),
        'fc_image_count': ('uchar', '0'),
        'fc_dest_index': ('uchar', '0'),
        'fc_dest_count': ('uchar', '1'),
        'fc_noise_width': ('uchar', '0'),
        'fc_clamp_color': ('bool', 'false'),
        'fc_extended_range': ('bool', 'false'),
        'fc_unbounded_range': ('bool', 'false'),
        'fc_debug_xr': ('bool', 'false'),
        'fc_has_premultiply': ('bool', 'false'),
        'fc_has_hdr_scale': ('bool', 'false'),
        'fc_has_edr_factor': ('bool', 'false'),
        'fc_image_function0': ('uchar', '0'),
        'fc_image_function1': ('uchar', '0'),
        'fc_coord_function0': ('uchar', '0'),
        'fc_coord_function1': ('uchar', '0'),
        'fc_plane_count0': ('uchar', '0'),
        'fc_plane_count1': ('uchar', '0'),
        'fc_texcoord_count0': ('uchar', '0'),
        'fc_texcoord_count1': ('uchar', '0'),
        'fc_memoryless_index0': ('uchar', '0'),
        'fc_memoryless_index1': ('uchar', '0'),
        'fc_color_inputs0': ('uchar', '0'),
        'fc_color_inputs1': ('uchar', '0'),
        'fc_color_opcodes0': ('uchar3', '0,0,0'),
        'fc_color_opcodes1': ('uchar3', '0,0,0'),
        'fc_color_opaque0': ('bool', 'false'),
        'fc_color_opaque1': ('bool', 'false'),
        'fc_filter0': ('uchar', '0'),
        'fc_filter1': ('uchar', '0'),
    }
    consts.update(overrides)
    args = []
    for k, (ty, val) in consts.items():
        args.extend(['--constant', f'{k}:{ty}:{val}'])
    return args


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--unixnu', type=Path, required=True)
    args = p.parse_args()
    unixnu = args.unixnu.resolve()
    m2v_src = unixnu / '.cache/gpu-reference/metal2vulkan'
    target_dir = unixnu / 'build/m2v-cli-target'

    print('Building patched metal2vulkan CLI for host verification...', flush=True)
    subprocess.run(
        [
            'cargo', '+1.98.0', 'build', '--release',
            '--manifest-path', str(m2v_src / 'Cargo.toml'),
            '-p', 'metal2vulkan', '--features', 'cli',
            '--target-dir', str(target_dir),
        ],
        check=True,
    )
    cli = target_dir / 'release/metal2vulkan'
    assert cli.is_file(), f'Missing CLI binary {cli}'
    profile = m2v_src / 'crates/metal2vulkan-validation/profiles/roadmap-2022.json'
    assert profile.is_file(), f'Missing profile {profile}'

    with tempfile.TemporaryDirectory(prefix='m2v-qc20h392-') as td:
        work = Path(td)
        metallib = work / 'default.metallib'
        fetch_20h392_qc_metallib(unixnu, metallib)

        vdesc_spc = work / 'vertex_descriptor_spc.json'
        vdesc_spc.write_text(json.dumps({
            'layouts': {
                '0': {'stride': 48, 'step_function': 'PerVertex', 'step_rate': 1},
            },
            'attributes': {
                '0': {'format': 'Float4', 'offset': 0, 'buffer_index': 0},
                '1': {'format': 'Float2', 'offset': 16, 'buffer_index': 0},
                '2': {'format': 'Float2', 'offset': 24, 'buffer_index': 0},
                '3': {'format': 'Half4', 'offset': 32, 'buffer_index': 0},
                '4': {'format': 'Float', 'offset': 40, 'buffer_index': 0},
            },
        }))
        vdesc_std = work / 'vertex_descriptor_std.json'
        vdesc_std.write_text(json.dumps({
            'layouts': {
                '0': {'stride': 32, 'step_function': 'PerVertex', 'step_rate': 1},
            },
            'attributes': {
                '0': {'format': 'Float4', 'offset': 0, 'buffer_index': 0},
                '1': {'format': 'Float2', 'offset': 16, 'buffer_index': 0},
                '3': {'format': 'Half4', 'offset': 24, 'buffer_index': 0},
            },
        }))

        cases = [
            (
                'spc_cph_solid_uchar3',
                'fixed_vert_lph_spc',
                'fixed_frag_lph_cph',
                vdesc_spc,
                base_frag_constants(),
            ),
            (
                'spc_cph_textured_uchar3',
                'fixed_vert_lph_spc',
                'fixed_frag_lph_cph',
                vdesc_spc,
                base_frag_constants(
                    fc_image_count=('uchar', '1'),
                    fc_has_image_0A=('bool', 'true'),
                    fc_image_function0=('uchar', '1'),
                    fc_coord_function0=('uchar', '1'),
                    fc_plane_count0=('uchar', '1'),
                    fc_texcoord_count0=('uchar', '1'),
                    fc_color_inputs0=('uchar', '1'),
                    fc_color_opcodes0=('uchar3', '0,0,0'),
                    fc_filter0=('uchar', '1'),
                    fc_texture_function=('uchar', '1'),
                    fc_blend_function=('uchar', '1'),
                ),
            ),
            (
                'spc_cpf_textured_uchar3',
                'fixed_vert_lph_spc',
                'fixed_frag_lph_cpf',
                vdesc_spc,
                base_frag_constants(
                    fc_image_count=('uchar', '1'),
                    fc_has_image_0A=('bool', 'true'),
                    fc_image_function0=('uchar', '1'),
                    fc_coord_function0=('uchar', '1'),
                    fc_plane_count0=('uchar', '1'),
                    fc_texcoord_count0=('uchar', '1'),
                    fc_color_inputs0=('uchar', '1'),
                    fc_color_opcodes0=('uchar3', '0,0,0'),
                    fc_filter0=('uchar', '1'),
                    fc_texture_function=('uchar', '1'),
                    fc_blend_function=('uchar', '1'),
                ),
            ),
            (
                'gen_cph_generic',
                'fixed_vert_lph_gen',
                'fixed_frag_lph_cph',
                None,
                base_frag_constants(
                    fc_generic=('bool', 'true'),
                    fc_base_color=('bool', 'true'),
                    fc_has_image_0A=('bool', 'true'),
                ),
            ),
            (
                'std_vert0_upsample',
                'std_vert0_lph',
                'upsample_frag_lph',
                vdesc_std,
                [],
            ),
        ]

        for label, vert, frag, vdesc_path, cargs in cases:
            out_spv = work / f'{label}.spv'
            cmd = [
                str(cli), str(metallib), str(out_spv),
                '--profile', str(profile),
                '--function', vert,
                '--fragment', frag,
                '--color-format', '0:BGRA8Unorm',
                '--timeout-ms', '60000',
            ]
            if vdesc_path is not None:
                cmd.extend(['--vertex-descriptor', str(vdesc_path)])
            cmd.extend(cargs)
            print(f'Testing {label}: {vert} + {frag} ...', flush=True)
            res = subprocess.run(cmd, capture_output=True, text=True)
            print(res.stdout.strip(), flush=True)
            if res.stderr.strip():
                print(res.stderr.strip(), flush=True)
            if res.returncode != 0:
                raise SystemExit(f'FAIL {label} (rc={res.returncode})')
        print(f'ALL {len(cases)} 20H392 QUARTZCORE SHADER SPECIALIZATION CASES PASSED WITH SPIRV-VAL!', flush=True)


if __name__ == '__main__':
    main()
