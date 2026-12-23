#!/usr/bin/env python3
"""Patch GoPro HERO6 Black firmware v1.60 to cap auto-exposure shutter time.

Stock behaviour: with auto shutter, AE lets exposure time grow to a full
frame period (1/60s at 60fps) before raising ISO, causing motion blur.
This patch caps maximum exposure time to a shutter angle (default 180
degrees, i.e. 1/120s at 60fps) so ISO rises instead. It is based on
v1.60, the version recommended for Gyroflow gyro data.

What it changes in DATA.bin (5 instruction words):
  * 0xca5630: vmov.f32 s16, #1.0 -> #<angle/360>
      auto-video timeMax = 1/capture_fps becomes (angle/360)/capture_fps
  * 0xca6b9c/0xca6ba0, 0xca7064/0xca7074: Auto Low Light maximum
      exposure constant ~1/30.5s -> (angle/360)/60 seconds
And recomputes the CRC32 in CAMFWV.bin at offset 0x24.

Usage:
  python3 patch_hero6_v160.py UPDATE.zip
  python3 patch_hero6_v160.py UPDATE.zip --angle 90
  python3 patch_hero6_v160.py /path/to/UPDATE-folder -o patched.zip

Input may be the stock UPDATE.zip or a folder containing CAMFWV.bin,
DATA.bin and HD6UPD.txt. Output is a zip containing an UPDATE/ folder
ready to copy to a microSD card root.

Safety: the script verifies the firmware version string (01.60.00),
camera ID, the stock CRC, and the expected original instruction words
before patching, and refuses to patch anything else. Flashing modified
firmware can brick a camera; keep a stock v1.60 UPDATE folder for
rollback (re-flash it the same way).
"""

import argparse
import hashlib
import os
import struct
import sys
import zipfile
import zlib

# vmov.f32 s16, #imm words for the supported shutter angles.
# imm8 encoding: 1.0=0x70, 0.5=0x60, 0.25=0x50, 0.125=0x40.
ANGLE_WORDS = {
    180: 0xEEB68A00,  # 0.5   -> 1/120s at 60fps
    90: 0xEEB58A00,   # 0.25  -> 1/240s at 60fps
    45: 0xEEB48A00,   # 0.125 -> 1/480s at 60fps
}
STOCK_NUMERATOR_WORD = 0xEEB78A00  # vmov.f32 s16, #1.0
NUMERATOR_OFFSET = 0xCA5630

# Auto Low Light max-exposure float constant, loaded via movw/movt pairs.
ALL_SITES = [  # (movw offset, movt offset, register)
    (0xCA6B9C, 0xCA6BA0, 2),
    (0xCA7064, 0xCA7074, 3),
]
STOCK_ALL_FLOAT_BITS = 0x3D064B8A  # ~0.032787s = ~1/30.5s


def movw_word(rd, imm16):
    return 0xE3000000 | ((imm16 & 0xF000) << 4) | (rd << 12) | (imm16 & 0x0FFF)


def movt_word(rd, imm16):
    return 0xE3400000 | ((imm16 & 0xF000) << 4) | (rd << 12) | (imm16 & 0x0FFF)


def read_input(path):
    """Return dict of filename -> bytes from a zip file or a folder."""
    names = ("CAMFWV.bin", "DATA.bin", "HD6UPD.txt")
    files = {}
    if os.path.isdir(path):
        # Accept either the UPDATE folder itself or its parent.
        for base in (path, os.path.join(path, "UPDATE")):
            if all(os.path.isfile(os.path.join(base, n)) for n in names):
                for n in names:
                    with open(os.path.join(base, n), "rb") as fh:
                        files[n] = fh.read()
                return files
        sys.exit(f"error: {path} does not contain {', '.join(names)}")
    try:
        with zipfile.ZipFile(path) as zf:
            by_basename = {os.path.basename(i.filename): i.filename
                           for i in zf.infolist() if not i.is_dir()}
            for n in names:
                if n not in by_basename:
                    sys.exit(f"error: {n} not found in {path}")
                files[n] = zf.read(by_basename[n])
    except zipfile.BadZipFile:
        sys.exit(f"error: {path} is not a zip file or folder")
    return files


def verify_stock(camfwv, data):
    if len(camfwv) != 64 or camfwv[:4] != b"WFPG":
        sys.exit("error: CAMFWV.bin is not a GoPro firmware header (bad magic/size)")
    camera_id = struct.unpack_from("<I", camfwv, 4)[0]
    if camera_id != 0x18:
        sys.exit(f"error: unexpected camera ID 0x{camera_id:x} (expected HERO6 Black 0x18)")
    version = camfwv[0x14:0x1C].split(b"\x00")[0].decode("ascii", "replace")
    if version != "01.60.00":
        sys.exit(f"error: firmware version is {version!r}, this patch is only for v1.60 (01.60.00)")
    stored_crc = struct.unpack_from("<I", camfwv, 0x24)[0]
    actual_crc = zlib.crc32(data) & 0xFFFFFFFF
    if stored_crc != actual_crc:
        sys.exit("error: DATA.bin CRC does not match CAMFWV.bin; "
                 "input is corrupted or already modified")


def word_at(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def patch(data, angle):
    data = bytearray(data)
    current = word_at(data, NUMERATOR_OFFSET)
    if current != STOCK_NUMERATOR_WORD:
        sys.exit(f"error: unexpected instruction at 0x{NUMERATOR_OFFSET:x}: "
                 f"0x{current:08x} (expected stock 0x{STOCK_NUMERATOR_WORD:08x}); "
                 "refusing to patch")
    struct.pack_into("<I", data, NUMERATOR_OFFSET, ANGLE_WORDS[angle])

    all_seconds = (angle / 360.0) / 60.0
    all_bits = struct.unpack("<I", struct.pack("<f", all_seconds))[0]
    for movw_off, movt_off, rd in ALL_SITES:
        expect_lo = movw_word(rd, STOCK_ALL_FLOAT_BITS & 0xFFFF)
        expect_hi = movt_word(rd, STOCK_ALL_FLOAT_BITS >> 16)
        if word_at(data, movw_off) != expect_lo or word_at(data, movt_off) != expect_hi:
            sys.exit(f"error: unexpected Auto Low Light constant at "
                     f"0x{movw_off:x}/0x{movt_off:x}; refusing to patch")
        struct.pack_into("<I", data, movw_off, movw_word(rd, all_bits & 0xFFFF))
        struct.pack_into("<I", data, movt_off, movt_word(rd, all_bits >> 16))
    return bytes(data)


def main():
    ap = argparse.ArgumentParser(
        description="Patch HERO6 Black v1.60 firmware with a maximum "
                    "shutter-angle cap for auto exposure.")
    ap.add_argument("input", help="stock UPDATE.zip or folder containing "
                                  "CAMFWV.bin/DATA.bin/HD6UPD.txt")
    ap.add_argument("--angle", type=int, choices=sorted(ANGLE_WORDS), default=180,
                    help="maximum shutter angle in degrees (default 180 = "
                         "1/120s at 60fps; 90 = 1/240s at 60fps)")
    ap.add_argument("-o", "--output",
                    help="output zip path (default: HERO6-v1.60-patched-<angle>deg.zip)")
    args = ap.parse_args()

    files = read_input(args.input)
    verify_stock(files["CAMFWV.bin"], files["DATA.bin"])

    patched_data = patch(files["DATA.bin"], args.angle)
    camfwv = bytearray(files["CAMFWV.bin"])
    new_crc = zlib.crc32(patched_data) & 0xFFFFFFFF
    struct.pack_into("<I", camfwv, 0x24, new_crc)

    output = args.output or f"HERO6-v1.60-patched-{args.angle}deg.zip"
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("UPDATE/CAMFWV.bin", bytes(camfwv))
        zf.writestr("UPDATE/DATA.bin", patched_data)
        zf.writestr("UPDATE/HD6UPD.txt", files["HD6UPD.txt"])

    diff = sum(1 for a, b in zip(files["DATA.bin"], patched_data) if a != b)
    print(f"Patched HERO6 Black v1.60: max shutter angle {args.angle} degrees "
          f"(1/{round(60 * 360 / args.angle)}s at 60fps, "
          f"1/{round(50 * 360 / args.angle)}s at 50fps)")
    print(f"  DATA.bin: {diff} bytes changed, new CRC32 0x{new_crc:08x}")
    print(f"  Output: {output}")
    print(f"  SHA-256: {hashlib.sha256(open(output, 'rb').read()).hexdigest()}")
    print("  To install: unzip, copy the UPDATE folder to a formatted "
          "microSD root, insert, power on (battery >50%).")
    print("  Keep stock v1.60 handy for rollback. Flashing modified "
          "firmware is at your own risk.")


if __name__ == "__main__":
    main()
