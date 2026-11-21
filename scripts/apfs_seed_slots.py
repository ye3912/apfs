"""Read the APFS container's occupied and available volume slots."""
import struct
import uuid

PAGE = 4096
SLOT_GROWTH = 512 * 1024**2


def nx_checksum_valid(block):
    modulus = 0xffffffff
    low, high = 0, 0
    for (value,) in struct.iter_unpack('<I', block[8:]):
        low = (low + value) % modulus
        high = (high + low) % modulus
    check_low = modulus - ((low + high) % modulus)
    check_high = modulus - ((low + check_low) % modulus)
    return struct.unpack_from('<II', block) == (check_low, check_high)


def inspect_slots(read, length):
    primary = read(0, PAGE)
    if (len(primary) != PAGE or primary[32:36] != b'NXSB' or not nx_checksum_valid(primary) or
        struct.unpack_from('<IQ', primary, 36) != (PAGE, length // PAGE) or length % PAGE):
        raise ValueError('Invalid APFS primary container bounds or checksum')
    pages, _, first = struct.unpack_from('<IIQ', primary, 104)
    if not 0 < pages <= 4096 or first < 1 or first + pages > length // PAGE:
        raise ValueError('Unsupported APFS checkpoint descriptors')
    active = primary
    for index in range(first, first + pages):
        candidate = read(index * PAGE, PAGE)
        if (len(candidate) != PAGE or candidate[32:48] != primary[32:48] or
            candidate[72:88] != primary[72:88] or not nx_checksum_valid(candidate)):
            continue
        if struct.unpack_from('<Q', candidate, 16)[0] > struct.unpack_from('<Q', active, 16)[0]:
            active = candidate
    maximum, = struct.unpack_from('<I', active, 180)
    volumes = struct.unpack_from('<100Q', active, 184)
    if maximum != min(100, (length + SLOT_GROWTH - 1) // SLOT_GROWTH) or any(volumes[maximum:]):
        raise ValueError('APFS volume slots disagree with the container bounds')
    occupied = sum(bool(oid) for oid in volumes[:maximum])
    return dict(max_volumes=maximum, occupied_volumes=occupied, free_volume_slots=maximum - occupied,
                container_uuid=str(uuid.UUID(bytes=active[72:88])).upper(),
                checkpoint_xid=struct.unpack_from('<Q', active, 16)[0])
