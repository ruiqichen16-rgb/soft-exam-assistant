# 更新日志（CHANGELOG）

本文件由维护者随每次更新维护；**任何改动 `app/` 的更新必须在同一提交里更新本文件**（CI 的 `tools/check_changelog.py` 会校验，缺少则拒绝发布），并在顶部新增一条带版本/日期的条目。（版本号取 `app/VERSION`；自动生成的发布后缀如 `.4.1` 可写在条目中。）

格式约定：`## [版本] - YYYY-MM-DD`；分「新增/修改/修复/维护」几项，说明对用户和 OTA 的影响。

## [2026.12.31.4.2] - 2027-01-02
### 修复（防长期记忆过度遗忘）
- `advanced_gui` AI 更新画像时改为同时送入旧画像长期全文（≤4000 字），要求保留长期有效结论、仅在冲突处纠正，不再只依据近 14 天内容整份覆盖。
- 覆盖画像前除 `learning_profile.last.md` 外再写 `profile/backups/learning_profile_<时间>.md`（保留最近 10 份），长期画像不丢底。
- `memory_store` 初始化将旧的无 `date_key` 记忆按 `created_at` 回填日期，既避免旧记忆伪装成近期内容，也保留其历史可检索性（不删除）。

## [2026.12.31.4.1] - 2026-12-31
### 维护
- 新增本更新日志 `CHANGELOG.md`；此后每次更新必须同步写日志。
- CI 新增 `tools/check_changelog.py`：验证日志存在且包含当前 `app/VERSION`；若本次提交改动 `app/**` 而未更新 `CHANGELOG.md`，验证失败并阻止发布。
- `tests/ci_test.py` 同步检查更新日志中的当前版本。

## [2026.12.31.4] - 2026-12-31
### 问答与 AI
- 问答模块推理强度降为 **medium（中）**：公共版/Docker 走 `llm_client` 单次 `reasoning` 覆盖，原版 04 用 Hermes 独立会话 `--reasoning medium` 创建后 `--resume` 续聊；其他分析/复盘/画像仍用 high。
### 分析、记忆与防幻觉
- 分析/复盘/画像/错题图谱/问答快照统一注入「实时事实 + 当前学习状态 + 近 14 天 active 记忆 + 近 14 天画像动态」。
- `memory_store.py` 升级：`status`（active/superseded）、`date_key`、`updated_at`；`study_state` 单例当前状态自动覆盖旧状态；旧记忆与旧画像日期条目不再注入当前提示。
- 新增防幻觉/防过时规则：只以实时快照为事实源、记忆画像冲突以实时为准、禁止编造进度/分数/日期、区分事实/推断/待确认；分析后按真实统计重建 `study_state`。
- 每日/累计分析输出 `memory_update` 并写入 `learning_note`；公共版/原版 04 同步。
### OTA
- OTA 直接读取最新 Release，一次跳至最新版本（不做 1.1→1.2 的逐个版本链）；内容镜像按层 digest 可跳过已有层，缺层安全全量下载。

## [2026.12.31.3] - 2026-12-31
### 修复
- 修复 `entrypoint.sh` 因 Windows CRLF 换行导致容器报 `entrypoint.sh: no such file or directory` 的问题；新增 `.gitattributes` 固定 shell 文件 LF。

## [2026.12.31.2] - 2026-12-31
### 新增
- 错题本（今日/累计/各板块）默认进入回顾模式（只读首答/答案/解析），点「重做本题」「重做全部」才重做；重做不污染首答正确率与错题本。
- 问答支持粘贴图片（Ctrl+V / Command+V）、粘贴图片按钮、选图；图片存 `data/qa_images/`，原版 04 用 Hermes `--image`，公共/Docker 用多模态 `image_url`；Docker 挂载 `./qa_images` 共享目录。
- 复盘正文禁止出现 Q 编号/题号（题号仅留内部画像/记忆）；改为按知识点主题、用通俗语言归纳讲解；`strip_qids` 兜底清理。
- 进阶刷题新增「综合出题（自选章节）」：自由勾选章节，可选 20/40 题，独立 `practice_custom.db` 与错题本。

## [2026.12.31.1] - 2026-12-31
### 发布
- 形成 Docker 轻量版正式交付包（app `2026.12.31.1` / content `2026.12.30.2`）；仅 Docker 轻量版接入持续 OTA。
- 修复 Docker Hub 内容通道与本地 OTA 测试；重建 Docker-Mac 交付 zip。

## [2026.12.31.1.1] - 2026-12-31
### 发布
- GitHub Actions 自动发布流程连通，补充版本解析（已有 tag 时自动取 `max(后缀)+1`）与本地 pre-push 兜底部署（Actions 排队时仍自动发布）。

## [2026.12.31.1.2] - 2026-12-31（维护）
### 文档
- 重写根目录 `README.md`（软件概述/框架/各系统使用）；新增 `ARCHITECTURE.md` 长期架构与维护脉络地图；该文档单独提交。
