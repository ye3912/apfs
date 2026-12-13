// SPDX-License-Identifier: MIT
#include <metal_stdlib>
using namespace metal;

static inline uint ngp_sample_swar(
    device const uint *src,
    uint r0,
    uint r1,
    uint maxX,
    uint px,
    uint fy,
    uint ify)
{
    uint sx0 = px >> 16;
    uint fx = (px >> 8) & 255u;
    if (sx0 >= maxX) { sx0 = maxX; fx = 0u; }
    uint sx1 = (sx0 < maxX) ? (sx0 + 1u) : sx0;
    uint ifx = 256u - fx;

    uint c00 = src[r0 + sx0];
    uint c10 = src[r0 + sx1];
    uint c01 = src[r1 + sx0];
    uint c11 = src[r1 + sx1];

    uint rb0 = (((c00 & 0x00ff00ffu) * ifx + (c10 & 0x00ff00ffu) * fx + 0x00800080u) >> 8) & 0x00ff00ffu;
    uint g0  = (((c00 >> 8) & 0xffu) * ifx + ((c10 >> 8) & 0xffu) * fx + 128u) >> 8;
    uint rb1 = (((c01 & 0x00ff00ffu) * ifx + (c11 & 0x00ff00ffu) * fx + 0x00800080u) >> 8) & 0x00ff00ffu;
    uint g1  = (((c01 >> 8) & 0xffu) * ifx + ((c11 >> 8) & 0xffu) * fx + 128u) >> 8;

    uint rb  = ((rb0 * ify + rb1 * fy + 0x00800080u) >> 8) & 0x00ff00ffu;
    uint g   = (g0 * ify + g1 * fy + 128u) >> 8;
    return 0xff000000u | rb | (g << 8);
}

// Fast 4-pixels-per-thread coalesced 128-bit store kernel (requires (dstW & 3) == 0 && (dstStrideWords & 3) == 0).
// Zero integer divisions: stepX/stepY/offX/offY are precomputed 16.16 fixed-point on CPU.
kernel void ngp_scale_bgra4(
    device const uint *src [[buffer(0)]],
    device uint4 *dst4     [[buffer(1)]],
    constant uint4 *p      [[buffer(2)]],
    uint2 gid [[thread_position_in_grid]])
{
    uint4 a = p[0]; // x=srcW, y=srcH, z=srcStrideWords, w=dstW
    uint4 b = p[1]; // x=dstH, y=dstStrideWords, z=mode (0=nearest, 1=bilinear), w=pad
    uint4 c = p[2]; // x=stepX, y=stepY, z=offX, w=offY
    uint xBase = gid.x * 4u;
    if (xBase >= a.w || gid.y >= b.x) return;
    uint dstIdx = gid.y * (b.y >> 2) + gid.x;

    if (a.x == a.w && a.y == b.x) {
        if ((a.z & 3u) == 0u) {
            device const uint4 *src4 = (device const uint4 *)src;
            dst4[dstIdx] = src4[gid.y * (a.z >> 2) + gid.x] | uint4(0xff000000u);
        } else {
            uint s = gid.y * a.z + xBase;
            dst4[dstIdx] = uint4(
                src[s]      | 0xff000000u,
                src[s + 1u] | 0xff000000u,
                src[s + 2u] | 0xff000000u,
                src[s + 3u] | 0xff000000u);
        }
        return;
    }

    uint maxX = a.x - 1u;
    uint maxY = a.y - 1u;
    uint py = gid.y * c.y + c.w;

    if (b.z == 0u) {
        uint sy = (py + 32768u) >> 16;
        if (sy > maxY) sy = maxY;
        uint sr = sy * a.z;
        uint px = xBase * c.x + c.z + 32768u;
        uint sx0 = px >> 16; if (sx0 > maxX) sx0 = maxX; px += c.x;
        uint sx1 = px >> 16; if (sx1 > maxX) sx1 = maxX; px += c.x;
        uint sx2 = px >> 16; if (sx2 > maxX) sx2 = maxX; px += c.x;
        uint sx3 = px >> 16; if (sx3 > maxX) sx3 = maxX;
        dst4[dstIdx] = uint4(
            src[sr + sx0] | 0xff000000u,
            src[sr + sx1] | 0xff000000u,
            src[sr + sx2] | 0xff000000u,
            src[sr + sx3] | 0xff000000u);
        return;
    }

    uint y0 = py >> 16;
    uint fy = (py >> 8) & 255u;
    if (y0 >= maxY) { y0 = maxY; fy = 0u; }
    uint y1 = (y0 < maxY) ? (y0 + 1u) : y0;
    uint r0 = y0 * a.z;
    uint r1 = y1 * a.z;
    uint ify = 256u - fy;

    uint px = xBase * c.x + c.z;
    uint o0 = ngp_sample_swar(src, r0, r1, maxX, px, fy, ify); px += c.x;
    uint o1 = ngp_sample_swar(src, r0, r1, maxX, px, fy, ify); px += c.x;
    uint o2 = ngp_sample_swar(src, r0, r1, maxX, px, fy, ify); px += c.x;
    uint o3 = ngp_sample_swar(src, r0, r1, maxX, px, fy, ify);
    dst4[dstIdx] = uint4(o0, o1, o2, o3);
}

// Scalar fallback kernel (zero divisions) for any non-multiple-of-4 width or stride.
kernel void ngp_scale_bgra(
    device const uint *src [[buffer(0)]],
    device uint *dst       [[buffer(1)]],
    constant uint4 *p      [[buffer(2)]],
    uint2 gid [[thread_position_in_grid]])
{
    uint4 a = p[0]; // x=srcW, y=srcH, z=srcStrideWords, w=dstW
    uint4 b = p[1]; // x=dstH, y=dstStrideWords, z=mode (0=nearest, 1=bilinear), w=pad
    uint4 c = p[2]; // x=stepX, y=stepY, z=offX, w=offY
    if (gid.x >= a.w || gid.y >= b.x) return;

    if (a.x == a.w && a.y == b.x) {
        dst[gid.y * b.y + gid.x] = src[gid.y * a.z + gid.x] | 0xff000000u;
        return;
    }

    uint maxX = a.x - 1u;
    uint maxY = a.y - 1u;
    uint py = gid.y * c.y + c.w;

    if (b.z == 0u) {
        uint sx = (gid.x * c.x + c.z + 32768u) >> 16;
        uint sy = (py + 32768u) >> 16;
        if (sx > maxX) sx = maxX;
        if (sy > maxY) sy = maxY;
        dst[gid.y * b.y + gid.x] = src[sy * a.z + sx] | 0xff000000u;
        return;
    }

    uint y0 = py >> 16;
    uint fy = (py >> 8) & 255u;
    if (y0 >= maxY) { y0 = maxY; fy = 0u; }
    uint y1 = (y0 < maxY) ? (y0 + 1u) : y0;
    uint r0 = y0 * a.z;
    uint r1 = y1 * a.z;
    uint ify = 256u - fy;
    uint px = gid.x * c.x + c.z;
    dst[gid.y * b.y + gid.x] = ngp_sample_swar(src, r0, r1, maxX, px, fy, ify);
}
