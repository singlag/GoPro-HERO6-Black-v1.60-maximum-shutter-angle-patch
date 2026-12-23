# GoPro HERO6 Black v1.60 — maximum shutter angle patch

**Problem:** With auto shutter, the HERO6 Black lets exposure time grow
to a full frame period (1/60s at 60fps) before raising ISO, causing
strong motion blur — bad for Gyroflow stabilization. GoPro Labs' Maximum Shutter
Angle feature doesn't support the HERO6.

**Why this patch is needed:**
- **Stock Auto Shutter issue (excessive motion blur):** In low-to-medium light, stock firmware lets the shutter drop to 1/60–1/50s before boosting ISO. This creates heavy motion blur that degrades post-stabilization performance in Gyroflow.
- **Fixed Shutter issue (overexposure in bright light):** Locking the shutter manually (e.g., 1/120s) prevents motion blur, but causes severe overexposure/highlight clipping in bright outdoor environments even at base ISO 100.
- **Patched Auto Shutter solution:** Capping auto shutter at 1/120s forces ISO to ramp up in darker scenes to preserve crisp frames for Gyroflow, while keeping full auto-shutter capability in bright conditions (automatically speeding up to e.g. 1/1000s) to prevent blown-out highlights.

**Fix:** Patch firmware **v1.60** (the version recommended for
Gyroflow gyro data) so auto exposure caps shutter time at a shutter
angle — 180° by default, i.e. **1/120s at 60fps** — and raises ISO
instead.

**Status: working, hardware-tested 2026-12-21.** Telemetry from the
patched camera (extracted with goprotelemetryextractor.com):

- 60fps clip: slowest shutter exactly **1/120s**, ISO rising to 2665
  in low light instead of shutter slowing further.
- 50fps clip: slowest shutter exactly **1/100s** (180° at 50fps),
  ISO rising to 2060.
- Gyroflow loads the patched clips and stabilizes using the gyro
  data normally (confirmed 2026-12-21).
- GoPro Player HyperSmooth tested without problem.

## Quick start

You need the stock HERO6 Black v1.60 `UPDATE.zip` (contains
`CAMFWV.bin`, `DATA.bin`, `HD6UPD.txt`) and Python 3:

```bash
python3 patch_hero6_v160.py UPDATE.zip              # 180° cap (default)
python3 patch_hero6_v160.py UPDATE.zip --angle 90   # 90° cap = 1/240s at 60fps
python3 patch_hero6_v160.py UPDATE.zip --angle 45   # 45° cap = 1/480s at 60fps
```

This produces `HERO6-v1.60-patched-<angle>deg.zip` containing an
`UPDATE/` folder. The script verifies the version string
(`01.60.00`), camera ID, stock CRC and the expected original
instructions before patching, and refuses anything else (including
already-patched firmware).

### Install

1. Charge the battery above 50%; use a freshly formatted microSD.
2. Unzip the patched zip and copy the **`UPDATE` folder** (not the
   zip, and not `UPDATE` inside `UPDATE`) to the card root.
3. Insert the card and power on; the update starts automatically.
   Don't power off during the update.

### Rollback

Copy the stock v1.60 `UPDATE` folder to a formatted card and repeat
the same manual update.

## What the patch changes

Five instruction words in `DATA.bin` (11 bytes), plus the CRC32 in
`CAMFWV.bin` (offset 0x24) recomputed over the patched `DATA.bin`.
Version string stays `01.60.00`; gyro recording is untouched.

| Offset | Change | Effect |
|---|---|---|
| `0xca5630` | `vmov.f32 s16, #1.0` → `#0.5` | auto-video `timeMax = 0.5/capture_fps` instead of `1/capture_fps` |
| `0xca6b9c`, `0xca6ba0` | float `~1/30.5s` → `1/120s` | Auto Low Light max exposure cap |
| `0xca7064`, `0xca7074` | same float change | duplicate definition of the same constant |

(For `--angle 90`/`45`, the numerator becomes 0.25/0.125 and the
Auto Low Light constant 1/240s / 1/480s.)

### How stock AE behaves (from reverse engineering)

- The framework sets the AE `timeMax` for auto-shutter video to
  `1/capture_fps`, or ~1/30.5s with Auto Low Light on. This is the
  operative cap; an earlier patch attempt against
  `clearAeExpoTimeLimit` had no effect because this code overwrites
  its result immediately.
- The stock exposure program already holds 8.33ms until ~ISO 1200
  (VIDEO) / ~ISO 2400 (VIDEO_EIS), then slows shutter toward 33ms
  before raising gain further. The patched `timeMax` clamps that
  segment, forcing gain up instead.
- 50/60Hz anti-flicker quantizes exposure times (e.g. 1/50s, 1/100s
  under 50Hz) but cannot exceed `timeMax`, so it doesn't undo the cap.
- Update validation is magic + camera ID + CRC32 only (no signature),
  which is why the patched firmware is accepted.

### Side effects

- The cap is a shutter *angle*, so it scales with fps: 180° =
  1/120s @60fps, 1/100s @50fps, 1/60s @30fps, 1/480s @240fps.
- In very low light at ISO Max, footage will be darker than stock
  (shutter no longer slows past the cap) — that's the intent.
- Auto Low Light can still drop frame rate, but exposure won't
  lengthen past the cap.
- Still, night, timelapse, burst and fixed-shutter modes are
  unaffected.

## Files in this folder

- `patch_hero6_v160.py` — the patcher (see above)
- `ANALYSIS.md` — full reverse-engineering notes
- `README-PATCHED.md` — patch notes


## Disclaimer

Experimental firmware modification. Flashing modified firmware can
brick a camera; do it at your own risk and keep the stock v1.60
`UPDATE` folder for rollback.
