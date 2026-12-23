# Changelog

This log covers the RV1103 Windows workstation. V1.3.3 identifies the middleware version.

## [Unreleased]

### Added

- Select any of the 14 ToF presets across four resolutions. The 8×8 options include long range and long-range dual mode. Dual mode still supplies one peak per zone.
- Toggle photon intensity independently of distance and SNR. Turning it off hides the intensity view and leaves exported intensity values blank.
- Check the device's preset command, period, dual mode and result format against the requested settings. Include the preset ID in the interface and session results.
- Exercise 56 combinations of preset, frequency and intensity using simulated packets and the Windows C++ receiver.

### Changed

- Use the [V1.3.3 C++ interface at 789d44a](https://github.com/Alert123456/Technology/commit/789d44a20e934a85be1f6d59a997cac59f1c66e2). Rebuild the Windows tools and use the matching board payload. The launch script expects 14 configuration fields.
- Allow phase synchronization at 15 Hz in standard and high accuracy at all four resolutions. Match optional 2304×1296 H.265 video by the original board PTS. Only FRAME messages enter the synchronization pipeline.
- Restrict 30 Hz to the small preview. Long-range, dual and 30 Hz modes support joint acquisition without a synchronization verdict.

### Fixed

- Count ToF sequence gaps with the hardware frame increment for each resolution. The increment is one for 8×8 and 16×16 and two for 32×32 and 48×32.

[Unreleased]: https://github.com/QinChen1998/Cxwl-Depth-Camera-SDK/compare/b6927c87fbeb946ebdd6d11ee75719dbb39dc690...feat/rv1103-rgb-tof-workstation
