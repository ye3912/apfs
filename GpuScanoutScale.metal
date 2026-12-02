// SPDX-License-Identifier: MIT
#include <metal_stdlib>
using namespace metal;

kernel void ngp_scale_bgra(
    device const uint *src [[buffer(0)]],
    device uint *dst       [[buffer(1)]],
    constant uint4 *p      [[buffer(2)]],
    uint2 gid [[thread_position_in_grid]])
{
    uint4 a = p[0]; // x=srcW, y=srcH, z=srcStrideWords, w=dstW
    uint4 b = p[1]; // x=dstH, y=dstStrideWords, z=mode (0=nearest, 1=bilinear), w=pad
    if (gid.x >= a.w || gid.y >= b.x) return;
    if (a.x == a.w && a.y == b.x) {
        dst[gid.y * b.y + gid.x] = src[gid.y * a.z + gid.x] | 0xff000000u;
        return;
    }
    if (b.z == 0u) {
        uint sx = ((2u * gid.x + 1u) * a.x) / (2u * a.w);
        uint sy = ((2u * gid.y + 1u) * a.y) / (2u * b.x);
        if (sx >= a.x) sx = a.x - 1u;
        if (sy >= a.y) sy = a.y - 1u;
        dst[gid.y * b.y + gid.x] = src[sy * a.z + sx] | 0xff000000u;
        return;
    }
    uint qx = ((2u * gid.x + 1u) * a.x * 128u) / a.w;
    uint px = (qx > 128u) ? (qx - 128u) : 0u;
    uint x0 = px >> 8;
    uint fx = px & 255u;
    if (x0 + 1u >= a.x) { x0 = a.x - 1u; fx = 0u; }
    uint x1 = (x0 + 1u < a.x) ? (x0 + 1u) : x0;

    uint qy = ((2u * gid.y + 1u) * a.y * 128u) / b.x;
    uint py = (qy > 128u) ? (qy - 128u) : 0u;
    uint y0 = py >> 8;
    uint fy = py & 255u;
    if (y0 + 1u >= a.y) { y0 = a.y - 1u; fy = 0u; }
    uint y1 = (y0 + 1u < a.y) ? (y0 + 1u) : y0;

    uint r0 = y0 * a.z;
    uint r1 = y1 * a.z;
    uint c00 = src[r0 + x0];
    uint c10 = src[r0 + x1];
    uint c01 = src[r1 + x0];
    uint c11 = src[r1 + x1];

    uint w00 = (256u - fx) * (256u - fy);
    uint w10 = fx * (256u - fy);
    uint w01 = (256u - fx) * fy;
    uint w11 = fx * fy;

    uint cb = ((c00 & 255u) * w00 + (c10 & 255u) * w10 + (c01 & 255u) * w01 + (c11 & 255u) * w11 + 32768u) >> 16;
    uint cg = (((c00 >> 8) & 255u) * w00 + ((c10 >> 8) & 255u) * w10 + ((c01 >> 8) & 255u) * w01 + ((c11 >> 8) & 255u) * w11 + 32768u) >> 16;
    uint cr = (((c00 >> 16) & 255u) * w00 + ((c10 >> 16) & 255u) * w10 + ((c01 >> 16) & 255u) * w01 + ((c11 >> 16) & 255u) * w11 + 32768u) >> 16;
    dst[gid.y * b.y + gid.x] = 0xff000000u | (cr << 16) | (cg << 8) | cb;
}
