# 提交、PR 与发布规则

## Issues

欢迎通过 [GitHub Issues](https://github.com/QinChen1998/Cxwl-Depth-Camera-SDK/issues) 反馈 SDK 使用问题、文档错误或功能建议。下面的格式供参考，按实际情况填写即可。

- **标题** 用一句话概括问题，例如「[Linux SDK] 3.1.0 包内 USB 接入说明链接失效」。
- **使用环境** 可注明 SDK 版本、操作系统和架构。
- **问题描述** 简述操作步骤、实际结果和预期结果。文档问题可附页面链接或文件路径，功能建议可说明使用场景和希望实现的效果。
- **补充材料** 如有相关报错、截图或脱敏日志，可一并附上。

## 提交前检查

- 每次提交使用 `类型: 中文说明`。类型可用 `feat`、`fix`、`doc`、`refactor`、`test`、`build`、`ci`、`chore`、`perf`、`style`、`revert`。合并时生成的 squash 提交也使用此格式。
- 源码、配置、文档和测试禁止存放明文密码、访问令牌、私钥及其他凭证。发现凭证时拒绝提交和推送。测试需要认证时，通过运行环境注入或临时生成所需材料。
- 相机登记档案、主机授权、实测原始数据和板端私有材料留在本地。公开分发范围见 [构建与分发](docs/SOURCE_DISTRIBUTION.md)。

本地需要 Python 3 和 [Gitleaks](https://github.com/gitleaks/gitleaks/releases)。从项目根目录启用随仓库提供的 Git hooks。Gitleaks 可从 `PATH` 运行，也可通过仓库级 Git 配置 `cxwl.gitleaks` 指定可执行文件。

```powershell
git config --local core.hooksPath .githooks
```

提交前检查暂存文件和凭证，提交时检查标题。GitHub 推送保护会另外拦截它能识别的凭证。发现疑似凭证时，先核实并清理，再重新运行检查。

## Pull Request

- 创建分支时按用途命名。分支名、PR 标题和正文均不得包含 `codex`。
- 每个 PR 使用具体中文标题，在正文说明改了什么以及如何验证。`PR1`、`PR2` 等占位标题不合格。
- `main` 必须通过 PR 合并。贡献检查通过后，PR 需要仓库所有者或任意一位现任管理员批准。提交发生变化后需重新取得审批。其他分支合并无此审批要求。
- `main` 的审批人维护在 `.github/CODEOWNERS`。管理员名单变化时，同时更新该文件和 GitHub 的 `Releases` 环境审批人。贡献者可通过 fork 提交 PR。

## GitHub Releases

主线以 [sdk/product.json](sdk/product.json) 记录当前 SDK 和 ABI 版本。合并 PR 只更新源码及文档。发布另行授权，使用一个 `v<版本号>` 标签和一个 Release，例如 `v3.2.0`。所有附件必须对应同一份已合并的 `main` 提交。

1. 按[本地交付流程](docs/SOURCE_DISTRIBUTION.md#windows-sdk-本地交付)完成三平台离线、实机和成品检查，再[汇总客户目录](docs/SOURCE_DISTRIBUTION.md#汇总三平台客户目录)。各平台的基础版和 IMU 适配版共用该平台的核心库。缺少某一版的验收时，不得用另一版代替。
2. 建立指向该提交完整 SHA 的草稿。对 `Base` 和 `IMU` 各上传 Windows x64 的 ZIP、Linux x86-64 和 ARM64 的两个 tar.gz，以及每个压缩包同名的 `.sha256` 文件，共十二个附件。保留制包工具的原始文件名和校验文件内容，摘要与文件名之间为两个空格。
3. 在 `main` 手动运行 **发布三平台 SDK**，输入完整提交 SHA 和六个归档各自的 SHA-256。工作流先核对草稿目标、附件清单和内容，再核对标签与附件是否变化。

发布工作流只能从 `main` 运行。`Releases` 环境要求仓库所有者或任意一位现任管理员审批，审批后复核草稿、提交和资产摘要，再发布到 GitHub。GitHub Releases 同时允许有写权限的账号直接操作，因此普通贡献者使用 fork，仓库写权限仅授予所有者和管理员。仓库发布和更正均走审批流程。
