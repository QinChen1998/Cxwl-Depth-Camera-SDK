# Windows SDK 构建暂存区

本目录供维护者编译与验收，包含离线工具、Viewer 源码和运行材料。不能将整个目录压缩后直接交付。

- `Example/bin` 里的启动器调用 `SDK/bin` 中的程序。C/C++ 示例和配准源码位于 `Example`。
- 重新构建请使用 `Script/build-examples.ps1`，将编译与日志输出放在独立目录。
- 以该目录作为 `tools/package_depth_sdk.ps1 -CustomerStage` 的输入。基础版与 IMU 适配版分别使用 `Base` 和 `IMU`。
- 客户版从空目录生成，入口为 `StartCapture.cmd`，手册在 `Doc` 下。按项目的 `docs/SOURCE_DISTRIBUTION.md` 操作。
