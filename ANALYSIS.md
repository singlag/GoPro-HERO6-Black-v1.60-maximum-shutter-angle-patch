# GoPro HERO6 Black v1.60 firmware analysis

Goal: 2.7K60 4:3, auto shutter/ISO (ISO Max 3200), cap maximum exposure
time at 1/120s (180° at 60fps) so ISO rises instead of shutter slowing
to 1/60s. Base firmware must stay v1.60 for Gyroflow gyro data.

## Downloaded file (2026-12-20, Softpedia link provided by Kan)

- `UPDATE-v1.60.zip` SHA-256:
  `becfa2f04c676dc98b3e4074cd622c08f083c47edc443d5611c2e2d56875be65`
- Contents: `CAMFWV.bin` (64 B), `DATA.bin` (174,693,952 B),
  `HD6UPD.txt` (`CAMERA:1`)
- `CAMFWV.bin`: magic `WFPG`, camera ID `0x18`, version string
  `01.60.00` at offset 0x14, CRC32 `0x9afe031d` at offset 0x24 (LE).
- Verified: CRC32(DATA.bin) = `0x9afe031d`, matching CAMFWV.bin.
  DATA.bin SHA-256:
  `5e48a179e91407a818e8e2146f845aa4d90b1386371f1c2f1fc29deae88c9c1a`
- Firmware strings show update validation checks: file size, magic,
  camera ID, CRC of DATA.bin. No cryptographic signature check seen
  in those strings (not yet proven exhaustive).

## Promising AE internals found in strings (DATA.bin offsets)

- `0x2b52c98` "AE Clear all exposure time limit"
- `0x2b57194` "Setting timeMax for mode %s to %.2f ms (%lu)"
- `0x2b571f8` "Setting timeMin for mode %s to %.2f ms (%lu)"
- `0x2b574a4` override types: timeMax/timeMin/gainMax/gainMin/isoMin/isoMax
- `0x2b59d94` `/ae/limits/%u/timeMax`, `0x2b59dac` `/ae/limits/%u/timeMin`
- `0x2b59e10` `/ae/shapes/%u/points/%u/time`,
  `0x2b59e30` `/ae/shapes/%u/points/%u/gain`
- GPCC-AE debug commands: shutter / isomin / isomax / iso / submodeinfo
- Tuning override console: `t frw gpcc forceparams set /ae/...`,
  tuning JSON load/dump via `C:\CCTUNING\<file>`, `C:\CCPARAMS\`

Interpretation: AE already supports per-mode exposure-time limits
(timeMax) and exposure "shapes" (time/gain points). Patch likely
means changing a tuning/limits value for the 2.7K60 4:3 mode (or the
shape point where gain starts rising), then updating CRC32 in
CAMFWV.bin. Still need to locate the actual values, their units and
which mode index corresponds to 2.7K60 4:3.

## Structure notes

- DATA.bin starts with `MILBEAUT` header; ARM Thumb code early on;
  load addresses around `0x3ffe....`.
- DTBs around `0x3113aa2`+, ELF/rootfs content from ~`0x46729f0`,
  squashfs signature at `0x51ef810`.
- AE strings cluster around `0x2b4d000`–`0x2b5f000`.

## Risks / unknowns

- No HERO6 available to test; flashing a patched build can brick.
- timeMax semantics/units and mode indexing unverified.
- Changing limits may affect other modes if table is shared.
- Gyro data path must remain untouched (v1.60 base).

## Deep analysis 2026-12-20 (subagent, read-only)

### DATA.bin layout
- `DATA.bin` is a sequence of `MILBEAUT` partitions: 16-byte header
  (magic 8, id u32, payload size u32), payload follows.
  - id 3 @0x0 size 0x10800; id 0x20004 @0x10810 size 0xdf20;
    **id 0x40004 @0x1e740, payload @0x1e750 size 0x344ea80** (main
    RTOS/framework+GPCC binary, ARM mode code);
    id 0x70004 @0x346d1d0 size 0x39e800 (bootloader/kernel);
    id 0x80004 @0x380b9e0 size 0x63ce000 (Linux/rootfs); then
    id 9/b/c/d/e near the end.
- Main binary load base **0xa0000000**: VA = 0xa0000000 + (file_off -
  0x1e750). Verified via capture-config name pointer table @file
  0x2b88f30 (179 entries); index 37 = "2704x2028 60 fps wide"
  (pointer @0x2b88fc4). Strings are referenced with ARM MOVW/MOVT.
- Tools: python3 + capstone 5.0.7 installed under `tools/`;
  helper scripts in `work/` (disasm.py, xref.py, scan*.py).

### AE limits structure (live params object)
- 9 ISGCC AE modes: 0 PREVIEW, 1 VIDEO, 2 STILL, 3 NIGHT,
  4 TIMELAPSE, 5 NIGHTLAPSE, 6 VIDEO_EIS, 7 BURST, 8 PREVIEW_NIGHT
  (from `t frw gpcc ae limit` handler @file 0xcc3574).
- `limits[mode]` at params+0x2e868+mode*0x50, stride 0x50:
  apertureMax/Min entries (u16) at +0x00/+0x08, then 0x10-byte
  entries timeMax +0x10, timeMin +0x20, gainMax +0x30, gainMin +0x40.
  Each entry: default value, default-set flag byte @+4, override
  value @+8, override-set flag @+0xc.
- **Units: exposure time = milliseconds in Q16 fixed point**
  (ms * 65536). Handler multiplies float ms by 65536.0 (const
  @file 0xcc39d0). 1/60s = 16.667ms = 0x10AAAA; 1/120s = 8.333ms =
  0x85555; gain likewise Q16. No 0x10AAAA constant exists in the
  binary — the cap is computed (below).

### Key GPCC functions (core.cpp)
- `gpcc::Core::setAeExpoTime(float sec, te_GPCC_AeMode)` VA
  0xa0c91650 / file 0xcafea0: fixed shutter; writes timeMax=timeMin
  defaults = sec*65536000, sets flags.
- `gpcc::Core::setAeMaxExpoTime(float sec, mode)` VA 0xa0c918d8 /
  file 0xcb0028: writes only timeMax default.
- `gpcc::Core::clearAeExpoTimeLimit(mode)` VA 0xa0c92470 /
  file 0xcb0bc0: per-mode path clears timeMax/timeMin default-set
  flags. **Mode 13 (all) path @file 0xcb0d88**: sets
  limits[PREVIEW].timeMax, limits[VIDEO].timeMax and
  limits[VIDEO_EIS].timeMax to `65536000 / fps`
  (fps = u32 at params+0x35320; udiv helper @VA 0xa057c81c),
  flags=1, and clears timeMin/other modes. 65536000 = 1000ms Q16
  * 1000, so timeMax = frame period. At 60fps: 1092266 = 16.667ms
  = 1/60s. This is exactly the observed behaviour: shutter slows to
  full frame period before gain/ISO rises.
- te_GPCC_AeMode -> ISGCC mapping (jump tables): 0->0, 1->8, 2->1
  (VIDEO), 3->6 (VIDEO_EIS), 4/5->2, 6->3, 7->7, 8-11->4, 12->5,
  13=all (clear only).
- No direct BL callers or vtable pointers found for these three
  functions (likely called via interface/vtable in another module
  or inlined wrappers); which path the framework takes on entering
  auto-shutter video (clear-all vs clear-per-mode vs
  setAeMaxExpoTime with IQ `shutter_limit`) is **not yet proven**.
  IQ settings log `shutter_limit=%f` (xref file 0xca6f8c).

### Most promising patch candidate (code, 3 sites)
In clear-all path, three identical instructions
`mov r0, #0x3e80000` (65536000) at file offsets **0xcb0d94,
0xcb0dac, 0xcb0dc4** (word 0xe3a007fa), each followed by
`udiv` by fps and store to PREVIEW / VIDEO / VIDEO_EIS timeMax.
- Change numerator to 32768000 (0x1f40000): word 0xe3a0077d
  (single byte 0xfa -> 0x7d at each site). Result: timeMax =
  frame period / 2 = 180-degree shutter cap at any fps;
  2.7K60 -> 8.333ms = 1/120s, ISO/gain must rise beyond that.
- Patching only the middle site (0xcb0dac, VIDEO) limits the change
  to VIDEO, leaving PREVIEW/VIDEO_EIS at frame period — but then
  preview AE behaviour differs from recording; unknown if preview
  uses VIDEO limits while recording.
- Side effects: all video fps get 180° cap (30fps -> 1/60s max,
  240fps -> 1/480s). STILL/NIGHT/TIMELAPSE/NIGHTLAPSE/BURST
  unaffected (flags cleared there). Fixed-shutter path unaffected.
  Gyro data path untouched.
- Then recompute CRC32(DATA.bin) into CAMFWV.bin @0x24.
- Confidence: high that these instructions compute the video
  timeMax default; medium that clear-all is the path taken for
  auto-shutter video (callers not traced). If framework instead
  calls setAeMaxExpoTime(frame_period) or clear-per-mode, patch
  would have no effect (but also likely harmless).

### Alternatives assessed
- (a) Tuning table value: no plain limits[9] default table found
  in partition 4 (pattern scan only false positives); defaults are
  computed/set at runtime, tuning data likely elsewhere/compressed.
  Not promising.
- (b) Code patch above: smallest, targeted. Main risk is flashing
  untested firmware (brick), plus unknown caller path.
- (c) Runtime override: `t frw gpcc ae limit VIDEO timeMax 8.33`
  sets override entry (params+0x2e8d0 area) — exactly the desired
  semantics, and forceparams/tuning JSON via C:\CCPARAMS /
  C:\CCTUNING on SD. But no evidence the `t` console is reachable
  on a stock camera (no autoexec/telnet strings in RTOS partition;
  telnet only in Linux rootfs), and no evidence JSON is auto-loaded
  at boot. Would need hardware experimentation.

### Unknowns
- Caller path for auto-shutter video; fps field update timing
  (params+0x35320) when switching 60->30fps etc.
- Whether AE algorithm raises gain promptly at timeMax or shapes
  (exposure program points) also need adjustment; by design of
  limits + tcommand override it should, unverified on hardware.
- Whether update validation has any check beyond magic/camera
  ID/CRC (strings suggest not; not exhaustive).

## Hardware test + follow-up analysis 2026-12-21

Kan flashed a patched variant (180/90 unconfirmed): no brick, update
accepted, but auto shutter did not raise ISO at 1/120. Telemetry
(GX010437, 449 samples, cts step mostly 40ms): shutter ONLY
10.00ms (258 samples, ISO 702-2401) and 19.97ms (191, ISO 1210-2401).
Full sub-analyses: work/findings-callers.md,
work/findings-shapes-afk.md, work/findings-fps-init.md.

### Why clear-all patch was ineffective (high confidence)

Framework AE-apply F (file 0xca51cc, VA 0xa0c86a7c) is the only
caller of clearAeExpoTimeLimit(13) (bl file 0xca526c) and
immediately overwrites timeMax afterwards:
- PREVIEW := 1/nominal_fps (vmov s0,#1.0 file 0xca5270, vdiv,
  setAeMax mode0 file 0xca5290).
- Video auto, Auto Low Light ON (ctx+0x13c): PREVIEW+VIDEO/EIS :=
  ctx+0x144 = 1/30.5s (float bits 0x3d064b8a, set file
  0xca6b9c/0xca6ba0 and duplicate 0xca7064/0xca7074; applied file
  0xca55cc/0xca55dc).
- Video auto, ALL off, capture_fps>2 (ctx+0x17c): PREVIEW+VIDEO/EIS
  := 1/capture_fps (vmov s16,#1.0 file 0xca5630, vdiv file
  0xca5644/0xca5658, setAeMax file 0xca5648/0xca565c).
- Only if capture_fps==0 (or <=2 timelapse-like) does clear-all
  VIDEO value survive.
No other direct/literal/MOVW-MOVT callers of the three Core
functions; only C-API wrapper tail branches (file 0xcab8dc setExpo,
0xcab90c setMax, 0xcab92c clear). Override entries only written by
tcommand ae limit handler (~file 0xcc3574). IQ shutter_limit field
is logged but not consumed in traced video config; operative cap
is capture_fps / ALL constant. Manual shutter: setAeExpoTime
preview+record (file 0xca53b4/0xca53c4), but ALL branch is tested
before manual in video case (recheck before relying).

### Shapes, limits defaults, AFK (high confidence)

Embedded tuning defaults near partition end: limits[9] file
0x3466ce0 stride 0x14, shapes[9] file 0x3466d94 stride 0x7c.
VIDEO limits timeMax 0x21547a=33.33ms (file 0x3466cf8), VIDEO_EIS
same (0x3466d5c). VIDEO shape (dark->bright): (33.33ms,gain90.4)
(33.33,16.95)(8.33,16.95)(8.33,1.4125)(0.06,1.4125); gain16.95 =
ISO~1200 (gain_Q16=ISO*924). So shape holds 8.33ms while ISO rises
to ~1200, then shutter slows 8.33->33.33 at fixed gain, then gain
rises. Effective limit = GPCC forced if set-flag else tuning
default; shape points are clamped to effective limits before
interpolation, so a real 8.33ms timeMax collapses shape and ISO
must rise. AFK 50Hz (helper file 0xe37b38) quantizes exposure to
multiples of 10ms (step 0xa0000; 60Hz step 0x8553f=8.333ms),
preferring round-down with inverse gain compensation, only if
result within effective limits; no-op below 7ms (cmp file
0xe37b58). AFK cannot exceed timeMax and does not force 1/50.
Observed 1/50<->1/100 ISO x2 = AFK quantization of shape time
segment (cmd t in [20,30)ms -> 20ms; [10,20) -> 10ms) under
effective timeMax >=20ms (ALL 32.8ms, or capture_fps=50 cap 20ms,
or tuning default 33.3ms). Which branch Kan took unconfirmed:
need fps/PAL-NTSC, ALL on/off, EIS, ISO min/max, variant flashed.
Sample step 40ms suggests 25fps telemetry or ALL fps drop; 19.97ms
exposure implies fps<=50 at those moments.

### ALL fps drop / fps field

ALL fps-change block file 0xc9738c-0xc97574: on SVR change divides
current fps by power of two, calls setFrameRate(newFPS, ctx+0x17c)
file 0xc974e0, updates ctx+0x140; no timeMax recomputation there.
setFrameRate (file 0xcae4ac) writes params+0x3531c float fps,
+0x35320 rounded u32 (clear-all divisor), +0x35324 second arg.
Nominal fps from capture config struct +0x80/+0x84 (179 configs,
index37=2704x2028 60 wide; structs in RAM, contents not in this
partition; no per-config shutter_limit found). ALL availability/
factor from config byte +0xf4 (0->off/factor1, 1->2, 2->4, 3->8)
but stored MaxExpTime is hardcoded 1/30.5 regardless.

### Ranked next patch candidates (not built)

1. F capture_fps numerator halve: file 0xca5630 word 0xeeb78a00
   (vmov.f32 s16,#1.0) -> 0xeeb68a00 (#0.5). ALL-off auto video
   cap = 0.5/capture_fps: 60fps->1/120, 50fps->1/100, 30->1/60,
   240->1/480. Preview+record. Manual/ALL unaffected. High conf.
2. ALL constant 1/30.5 -> 1/120 (needed if ALL on): file
   0xca6b9c 0xe3042b8a->0xe3082889, 0xca6ba0 0xe3432d06->
   0xe3432c08, 0xca7064 0xe3043b8a->0xe3083889, 0xca7074
   0xe3433d06->0xe3433c08 (float bits 0x3d064b8a->0x3c088889).
   Absolute 1/120 preview+record when ALL on, any fps; fps may
   still drop. No effect ALL off. High conf sites.
   Recommended coverage build: 1+2 combined (keep clear-all patch
   optional insurance). Then AFK cannot round 8.33 up to 10ms
   because hi>timeMax invalid; exact 1/120 expected at 60fps.
3. Shape dark-end points 33.33->8.33ms: VIDEO pt0/pt1 time file
   0x3466e14/0x3466e20, EIS 0x3467080/0x346708c, word 0x0021547a
   ->0x0008547a. Works even if forced timeMax large, but AFK 50Hz
   may round cmd 8.33 up to 10ms if timeMax>=10 (1/100 in HK).
   All-fps absolute cap. Belt-and-braces alternative/complement.
4. Embedded limits timeMax 33.33->8.33: VIDEO file 0x3466cf8,
   EIS 0x3466d5c (byte 0x21->0x08 at +2). Likely no-op alone
   because F sets forced limit; harmless insurance.
5. Preview initial numerator halve: file 0xca5270 0xeeb70a00->
   0xeeb60a00. Preview consistency / capture_fps==0 only.
6. AFK threshold 7->9ms: file 0xe37b58 0xe3560807->0xe3560909.
   Only needed with candidate 3 to avoid 8.33->10ms AFK round-up;
   flicker risk 7-9ms. Not needed with 1+2 (timeMax blocks hi).
Not recommended: disabling ALL enable stores + clear-all alone
(loses ALL, capture_fps branch still overwrites); AFK disable
(file 0xe37b40 beq->nop) flicker risk all modes.

Settings-only test before next flash: ALL off + NTSC 60fps should
make current flashed 180 variant still show 1/60 cap (F overwrite
1/60, AFK 50Hz -> 1/50/1/100 steps), confirming diagnosis; ALL on
shows cap 32.8ms bounded by shape/AFK/sensor.
