# 软件架构与长期维护脉络（Docker 轻量版）

> 面向后续会话/维护者的第一手技术地图。上下文有限时，先读本文，再按需打开具体文件；本文不记录密钥，不复制大段代码。
> 仓库根目录：`E:\文件\武汉理工大学\软考\05-通用分发版\macos-docker`
> 上级目录：`E:\文件\武汉理工大学\软考`

## 0. 当前定位与事实源

- **唯一带持续 OTA 的版本**：本目录的 macOS Docker 轻量版（无原书 PDF，使用预渲染页面 + 题库 + OCR 数据）。
- **不在本仓库维护**：原版 04（`E:\文件\武汉理工大学\软考\04-学习计划程序`）、Windows 公共完整版/轻量版（`E:\文件\武汉理工大学\软考\05-通用分发版\软考学习助手*`）。它们没有 OTA。
- **版本读取顺序**：`app/VERSION`（当前 app 版本）、`CONTENT_VERSION`（当前素材版本，等同 `content/VERSION`）；线上实际发布版本以 GitHub Releases latest 与 Docker Hub 内容 tag 为准。
- **仓库远端**：`https://github.com/ruiqichen16-rgb/soft-exam-assistant`（公开）。
- **素材镜像**：`crqqq/soft-exam-assistant-content`（Docker Hub 公开，tag 形如 `content-2026.12.30.2`）。
- **交付压缩包**：`E:\文件\武汉理工大学\软考\05-通用分发版\软考学习助手-Docker-Mac版.zip`（从本目录打包，排除 `.git/`、`dist/`、`_release/`、`__pycache__`、`*.pyc`、日志）。

## 1. 运行时总体架构

```
macOS Docker Desktop
└─ container: soft-exam-assistant (python:3.12-slim + X11/noVNC)
   ├─ /app             ← volume soft-exam-app（代码 + content）
   │   ├─ *.py, assets/, VERSION, ota.py ...
   │   └─ content/     ← plan/question_bank/questions/pages/ocr_*/reading_notes...
   ├─ /app/data        ← volume soft-exam-data（用户数据，OTA 永不覆盖）
   ├─ /opt/app-seed/   ← 镜像内置初始 app + content（仅首次铺卷）
   ├─ /opt/defaults/   ← 默认配置/模板（仅缺失时复制到 /app/data）
   ├─ Xvfb :99（1400x1050x24）
   ├─ x11vnc :5900 → noVNC/websockify :6080
   └─ python3 /app/plan_app.py（Tk 主界面）
```

- 宿主访问：`http://localhost:6080/vnc.html?autoconnect=true&resize=scale`。
- 容器名固定 `soft-exam-assistant`，compose 端口 6080:6080。
- 字体使用 `Noto Sans CJK SC`；打开外部文件走 `app/platform_utils.py:open_external`（Linux 下依次 evince/mupdf/xdg-open）。
- Dockerfile：`python:3.12-slim` + apt（xvfb/x11vnc/novnc/websockify/libtk8.6/fonts-noto-cjk/evince/xdotool/imagemagick 等）+ pip（pillow/pymupdf，不固定小版本）+ COPY `app/`、`content/` 到 `/opt/app-seed/`，`defaults/` 到 `/opt/defaults/`。

### 内容与用户数据边界（关键不变量）

- **内容（随 OTA 更新，镜像内构建/发布）**：`plan.json`、`question_bank.json`、`question_bank.db`、`chapter_meta.json`、`reading_notes.json`、`questions/`、`pages/`、`ocr_boxes/`、`ocr_text/`。
- **用户数据（持久卷 `/app/data`，任何更新不得覆盖）**：`progress/`、`practice_daily/random/chapter/recent/custom.db`、`records.db`、`memory.db`、`profile/learning_profile.md`、`tutor/`、`analysis/`、`daily_extra/`、`logs/`、`inbox/`、`outbox/`、`reading/`、`qa_images/`、`llm_config.json`、`adjustments.json`、`schedule_state.json`。
- `entrypoint.sh` 每次启动：
  1. `/app/plan_app.py` 不存在时从 `/opt/app-seed/` 铺满（首次）。
  2. `/app/data` 缺失的默认文件从 `/opt/defaults/` 补齐（不覆盖已有）。
  3. 旧版本卷兼容：`/app/data` 中旧的 content 同名项（普通文件/目录）移入 `/app/data/_content_backup/`，然后建立指向 `/app/content/<item>` 的软链（`plan.json`、`question_bank.*`、`chapter_meta.json`、`reading_notes.json`、`questions`、`pages`、`ocr_boxes`、`ocr_text`）。
  4. 启动 Xvfb/x11vnc/websockify，最后 `exec python3 plan_app.py`。

> 改启动逻辑时务必保持：旧卷迁移幂等、用户数据零覆盖、软链指向 `/app/content`（素材更新后再切换 `/app/content` 仍有效）。

## 2. Python 应用层模块

| 文件 | 责任 |
|---|---|
| `app/plan_app.py` | Tk 主窗口 `PlanApp`。顶部模块切换（三周快速上手/进阶刷题）、计划展示与打卡、动态排期接入、完成今日/累计分析（内嵌 LLM）、阅读 PDF 生成入口、OTA 按钮与轮询、卡片统计、`main_split` PanedWindow 可拖动分析区。 |
| `app/schedule_engine.py` | 动态排期。按实际完成（`progress/*.json` 有内容）映射内容单元 `unit_date`；周末默认休息、`force_dates` 可强制；`plan.json` 的日期是内容单元键，不等于实际日期。 |
| `app/practice_store.py` | 5 个独立 SQLite：`practice_daily/random/chapter/recent/custom.db`（custom=综合出题）。表 `seen(qid,first_chosen,first_correct,ever_wrong,times,last_chosen,last_correct...)`、`attempts(...,set_id)`、daily 额外 `daily_sets(date,unit_date,qids_json,extra_json)`、`meta`。关键语义：`record(..., redo=True)` 不改 `first_correct`/`ever_wrong`，attempts 的 `set_id` 加 `REDO|` 前缀并由 `today_wrong_ids`/`wrong_details(date)` 排除。旧 `practice_history.json` 由 `migrate_legacy` 一次迁移。 |
| `app/practice_logic.py` | 题目范围解析：`plan_scope(day)` 返回（实质章节，具体小节行，04 书页码范围）。规则：精读中只有带 `X.Y` 具体小节的章节算学习范围，只有“章首/考情/概要/附录”的章节不算；无精读章节时回退刷题/专项“第N章”；04 页码来自刷题/专项的 `pNN–pMM`。`today_qids()` 生成每日基础题（仅 `multi=0` 且有答案；若有实质章节则与刷题章节交集；按页范围过滤；每日最多 20）。 |
| `app/practice_gui.py` | 写题窗口 `PracticeWindow`：板块 home（daily/random/chapter/recent/custom）、随机/按章/近三年/综合出题/错题本、每日题与回看模式、AI 加题、加题范围约束、按轮正确率，支持 `tag`（today/extra/redo/redo_all）。错题本入口全部用 `start_review_session` 默认回顾（只读首答/解析），点“重做本题/重做全部”才 `start_session` 等待作答；`_redo_all_today` 使用当前 session；综合出题 `sample_custom(sel, 20|40)` 从勾选章节的可用题随机抽题，独立 `custom` 库。 |
| `app/advanced_gui.py` | “进阶刷题”页：统计卡（已练/累计错题/活跃板块/错题章节）、错题图谱 Canvas、画像面板、AI 更新画像/错题图谱、入口按钮。 |
| `app/annot_reading.py` | PyMuPDF 页面批注：黄色高亮 + 行尾 `Text` 便签（无 FreeText）；`reading_notes.json` 锚点在 OCR 行框中匹配；`add_point_note` 供计划模式精确批注。 |
| `app/qa_gui.py` | 问答窗口 `QAWindow`：新建会话、读取计划/近7天打卡/做题统计/最近分析作为快照、写 `tutor/outbox`、追加学习画像/记忆。 |
| `app/review_gui.py` | 复盘窗口 `ReviewWindow`：今日错题汇总（不写每日正确率）、调用 LLM 生成 6 段 1200–1800 字“知识点精讲”报告并追加画像；提示词禁止面向学生正文出现 Q 编号/题号（qid 仅内部画像溯源），`strip_qids()` 对生成报告/追问再做一次清理。 |
| `app/llm_client.py` | 内嵌 OpenAI 兼容客户端（仅标准库 urllib）。配置 `data/llm_config.json`：`base_url` 默认 `https://opencode.ai/zen/go/v1`、`model` 默认 `deepseek-v4.1-flash`、`reasoning=high`、`api_key`、`timeout`、`session_id`；必需头 `x-opencode-session`；`chat/chat_json/test_connection`。`chat/chat_json` 支持 `reasoning=` 单次覆盖：问答固定传 `medium`，其余模块用配置 `high`。04 QA 首轮用 Hermes `--reasoning medium --format stream-json` 新会话并解析 session_id，后续 `--resume`（中等推理策略随会话保留）。 |
| `app/memory_store.py` | `data/memory.db`：`memories(id,kind,content,tags,source,created_at,updated_at,status,date_key)` 与 `messages(...)`；默认只检索 `status=active`，旧条目可置 `superseded`。`study_state` 单例当前学习状态由 `add_state` 覆盖旧状态；`recent_active(since_date)` 取近 14 天有效记忆；`profile_recent` 只取画像近 14 天带日期条目；`build_learning_context` 统一拼出分析/复盘用的学习记忆+画像上下文；`ANTI_HALLUCINATION_RULES` 统一防幻觉提示。04 也新增同文件。 |
| `app/settings_gui.py` | API 设置弹窗：Key/URL/模型/推理（锁 high）/测试连接/保存。 |
| `app/ota.py` | GitHub Releases 检查 + 下载校验 + Docker Hub 内容层拉取 + 原子替换 + `restart_app`（见 §4）。 |
| `app/platform_utils.py` | Linux/macOS 外部打开（evince/mupdf/xdg-open/open）与 Windows startfile。 |
| `app/ui_kit.py` | 圆角按钮等 Tk 样式。 |

### 数据文件与产物

- `data/progress/YYYY-MM-DD.json`：`{date, unit_date, week, items:[{id,tag,text,minutes,status,remark}], submitted, submitted_at}`；`load_day` 以日期找 progress，无则按动态排期映射 `unit_date` 到 plan 内容。
- `data/analysis/`：`YYYY-MM-DD.md/json`（每日分析）、`cumulative_YYYY-MM-DD.md/json`、`review_YYYY-MM-DD.md`。
- `data/adjustments.json`：周级 `week_notes` / `day_overrides`；`data/schedule_state.json`：`force_dates`。
- `data/reading/`：按需生成的阅读 PDF（缓存键 `md5(ds|text|unit_key|ann6)`）；`data/ocr_boxes`、`data/ocr_text` 来自 content 软链。
- `data/profile/learning_profile.md`、`data/tutor/{learning_profile.md,style_guide.md,knowledge_notes.md}`、`data/memory.db`：学习画像/长期记忆。
- 每日题规则（不变量）：
  - `daily_sets.base_json` = 当日基础题；`extra_json` = AI 加题；`daily` 题库的 `seen`/`attempts` 全日期共享，不再按日分库。
  - 今日统计不显示“正确率”；随机题库/近三年真题的 `round_stats` 按 mode 分存，并在 `start_session` 清零（每轮刷新）。
  - 每日任务错题本 `wrong = SUM(ever_wrong)`；`redo` 不污染错题本；加题范围与 `today_qids` 共用 `plan_scope`。

## 3. AI 调用边界与提示约束

- 所有 AI 请求都经 `llm_client.chat/chat_json`，不依赖 Hermes CLI。模型默认 `deepseek-v4.1-flash`、`reasoning_effort=high`（不用 max）。
- 字数与 token 预算：每日分析 8000、累计分析 8000、复盘 7000、问答 7000、加题 6000、画像/图谱 7000；high 推理会占输出 token，过小会导致 content 空。
- 复盘报告格式：六段（今日概览 / 错题暴露的知识漏洞 / 知识点精讲 / 错因归类 / 明日三步 / 提醒），1200–1800 字，禁止只写页码/题号指针。每日任务正确率不得在报告/分析中推算或写出；只描述“已练 X、错题 Y”。
- 分析写入：
  - 每日分析：`analysis/{date}.md/.json`；满足条件时调用 `_merge_adjustments_from_analysis` 改 `adjustments.json`（只按周粒度调整，触发条件：累计完成率<80%、同主题连续2天未完成、里程碑未达、明显超前）。
  - 累计分析：`analysis/cumulative_{date}.*`。
  - 问答/复盘/画像：写入 `data/tutor/outbox/`、`data/memory.db`（`kind=analysis/extra/review/qa/...`）与 `profile/learning_profile.md`。

## 4. OTA（应用内一键更新）设计

### 发布物结构
- **GitHub Releases**：
  - tag `v<version>`；Release body 是 JSON manifest：
    ```json
    {"version":"2026.12.31.1","content_version":"2026.12.30.2","notes":"...",
     "app_asset":"app-2026.12.31.1.zip","app_sha256":"...",
     "content_source":"dockerhub","content_repo":"crqqq/soft-exam-assistant-content",
     "content_tag":"content-2026.12.30.2"}
    ```
  - asset `app-<version>.zip` 只含 `app/`（含 VERSION，不含 content/data）。GitHub 仓库仅存代码与小文件。
- **Docker Hub 内容镜像**：`crqqq/soft-exam-assistant-content:content-<cver>`，由 `Dockerfile.content`（`FROM scratch; COPY content/ /content/`）构建；大文件走这里。
- 版本：`app/VERSION` 基础版；`tools/resolve_version.py` 若 `v<base>` 已存在则取已有 `v<base>.<n>` 的最大 n+1（本地/Actions 统一）；`CONTENT_VERSION` 跟踪素材版本。
- **直连最新版，不做版本链**：`check_for_update()` 只取 GitHub `releases/latest`，app zip 自包含；内容镜像按 `content_tag` 整版拉取（`prev_tag/base_dir` 只是跳过同 digest 层的优化，旧版找不到上一 tag 时自动下载全部层）。因此 1.0 用户可直接升到最新 1.2/1.x，不需先升 1.1；仅当未来大框架改动需桥接时，才在 manifest 中额外声明桥接要求（当前无此字段）。

### 客户端 `app/ota.py`
- `check_for_update()`：GET GitHub latest release；解析 body manifest 与 assets；比较 `version_key`（按点分数字元组）判断代码/素材是否有更新。
- `apply_update(info, progress)`：
  - 代码更新：下载 `app_asset` → sha256 校验 → 解压 staging → 校验 `plan_app.py` → 覆盖 `/app`（跳过 `content`/`data`）。
  - 素材更新：manifest `content_source=dockerhub` 时 `_dockerhub_fetch_content(repo, tag, staging, prev_tag=content-<当前素材版本>, base_dir=/app/content)`：
    - 匿名 token（`auth.docker.io`）→ registry manifest（兼容 manifest list，取第一个子 manifest）→ 逐层下载 blob → sha256 校验 → tar 解压。
    - **层跳过**：先取上一版 tag manifest 的 layer digests；相同 digest 的层跳过，把当前 `/app/content` 复制到 staging 叠加新层。新内容镜像基于旧内容镜像构建时只下载新增小层。
    - 若无重层缓存（全量新镜像），下载全部层（首版 517MB 实测 178 秒）。
    - 替换：旧 `/app/content` → `content.bak`，新目录 rename 为 `/app/content`。
  - 不动 `/app/data`；`restart_app()` = `os.chdir(APP_DIR); os.execv(sys.executable, [sys.executable, plan_app.py])`（容器 PID1 Python 被替换，Xvfb/vnc 不重启）。
- UI：`plan_app.py` 顶部按钮“检查更新” + 版本号 `lbl_ver`；`check_updates()` 状态机：检查中→无更新提示/发现新版本 askyesno→下载进度（`lbl_api` 文本）→完成 900ms 后 `restart_app`。线程用 `queue.Queue` + `root.after` 轮询，不直接跨线程触碰 Tk。

### 异常与恢复
- 更新失败：应用不替换（先 staging/校验再替换）；错误在弹窗显示并恢复 API 状态标签；临时 `_ota_tmp` 清理。
- 旧素材保留 `/app/content.bak`；用户卷不受影响。回滚可在下次发布/本地替换 content 后重试。
- `ota.py` 不依赖 Docker socket、无需本机 Docker 命令；接收者无需登录 GitHub/Docker Hub（均公开匿名可拉）。

## 5. Git / CI / 本地发布链路

- 本地仓库：`macos-docker/.git`，分支 `main`，remote origin `https://github.com/ruiqichen16-rgb/soft-exam-assistant.git`。
- **Git 忽略**：`content/`、`defaults/`、`dist/`、`_release/`、`*.zip`、`*.log`、`__pycache__/`（`defaults/llm_config.json` 含默认 Key，严禁提交）。
- 提交内容：`app/**`、Dockerfile、entrypoint、compose、`Dockerfile.content`、`ota_release.py`、`tests/`、`tools/`、`hooks/`、`.github/workflows/`、README/架构文档、`CONTENT_VERSION`。
- **GitHub Actions** `.github/workflows/ci-release.yml`：
  - `push main`（路径 app/tests/tools/CONTENT_VERSION/workflow）或 workflow_dispatch；
  - `verify`：Python 3.12，`python tests/ci_test.py`（编译 app 全文件、版本比较、plan_scope 章首排除/页范围、practice_store redo 语义、版本文件检查）；
  - `release`：`tools/resolve_version.py` → `tools/ci_build_release.py --version --notes` → `gh release create v<ver> dist/app-<ver>.zip --notes-file dist/manifest.json`。
  - 实测瓶颈：本机账号的 GitHub-hosted runner 曾长时间 `queued/pending`（GitHub 侧未分配 runner，非 YAML 错误）；因此本地仓库安装了 pre-push 兜底。
- **本地 `pre-push` 钩子**（`hooks/pre-push`，模板已提交；本机安装到 `.git/hooks/pre-push`）：
  1. 仅对 main 推送生效；同步运行 `tests/ci_test.py`，失败则阻止 push；
  2. 通过后后台启动 `tools/local_deploy.py`：等待远端 main 收到本次提交 → `resolve_version` → `ci_build_release.py` → GitHub API 创建 Release 并上传 app zip（日志 `.git/local_deploy.log`）。
  - 实测两次 push 自动发布成功；`local_deploy.py` 使用 `E:/Python314/python.exe` 与 Git Credential Manager 中的 GitHub 凭据（`E:/Git/mingw64/bin/git-credential-manager.exe`），不落盘 token。
- **手工发布脚本** `ota_release.py`：
  - `python ota_release.py --notes "说明"`：仅代码发布（GitHub Release，素材版本取 `content/VERSION`）。
  - `python ota_release.py --content-dockerhub --notes "说明"`：manifest 指向 Docker Hub 内容 tag（不带 GitHub 素材附件）。
  - `python ota_release.py --push-content --content-dockerhub --notes "说明"`：先 `docker build/push crqqq/soft-exam-assistant-content:content-<cver>` 再发 Release；同步写 `CONTENT_VERSION`。
  - 凭据同 GCM；GitHub token 需 repo/workflow 作用域；Docker Hub 已由 PAT `soft-exam-ota-write` 登录到 Docker Desktop credential store。
- 初始 Docker 镜像由接收者本地 `docker compose up --build -d` 构建（context 含 `content/`、`defaults/`）；日常 OTA 不重新构建镜像。
- 供 AI 检索的关键脚本：`tests/ci_test.py`、`tools/ci_build_release.py`、`tools/resolve_version.py`、`tools/local_deploy.py`、`ota_release.py`。

## 6. 常用命令与验收

```bash
# 本地核心测试（不依赖 Tk/网络）
E:/Python314/python.exe tests/ci_test.py

# 构建/启动容器（本机）
docker build -t soft-exam-assistant:latest .
docker compose up -d          # 或 docker compose -p test up -d
docker logs -f soft-exam-assistant
curl -s -o /dev/null -w "%{http_code}" http://localhost:6080/vnc.html

# 容器内自检
docker exec soft-exam-assistant bash -lc "cat /app/VERSION; cat /app/content/VERSION; python3 -c \"import sys;sys.path.insert(0,'/app');import ota;print(ota.check_for_update()['update_available'])\""

# 匿名公开性检查
DOCKER_CONFIG=$(mktemp -d) docker manifest inspect crqqq/soft-exam-assistant-content:content-2026.12.30.2
curl -sI https://github.com/ruiqichen16-rgb/soft-exam-assistant/releases/latest

# 查看本地 push 自动部署日志
tail -20 .git/local_deploy.log
```

- 功能验收核心（29/29 脚本，历史）：`E:\文件\武汉理工大学\软考\03-审校\题目功能全量验证脚本-20261230.py`，覆盖 147 天范围、64 天有题日期的回看/重做/部分未做/加题自动开始、redo 语义、随机/近三年按轮正确率、12-30 extra 清理等。改动题目逻辑时重跑并同步 `03-审校` 报告。
- Docker OTA 验收：必须覆盖 (a) 旧数据卷迁移保留用户数据；(b) GUI 点“检查更新”→确认→自动重启，版本与 content 变化；(c) `/app/data` 下 progress/profile/analysis marker 不变；(d) Docker Hub 匿名拉取、GitHub asset 匿名 HEAD 200。

## 7. 维护行动指南（新会话先看这里）

1. **读状态**：`ARCHITECTURE.md` → `README.md` → `git log -5 --oneline` → `git status` → `app/VERSION`/`CONTENT_VERSION` → GitHub latest release 与 Docker Hub 内容 tag。
2. **只改 Docker 轻量版范围**：不触碰 04/Windows 公共版，除非明确要求同步。
3. **代码改动**：改 `app/` → `tests/ci_test.py` → 本地构建/容器实测 OTA 与核心 UI → `git add/commit/push`（pre-push 自动测试与发布；如 Actions 队列正常也会触发）。不要把 `content/`、`defaults/` 纳入 Git。
4. **素材改动**：更新 `content/VERSION` → 推 Docker Hub 内容镜像（建议基于旧内容镜像叠层以利用层跳过）→ 更新 `CONTENT_VERSION` → 提交推送；manifest 指向新 `content-<cver>`。
5. **改数据规则时守住不变量**：
   - 旧卷迁移幂等、`/app/data` 用户数据绝不被覆盖；
   - 每日任务不显示正确率；随机/近三年按轮且 `start_session` 清零；综合出题（custom）独立库、20/40 题、自选章节；错题本入口默认回顾、需主动点重做；
  - 分析/复盘/画像提示词必须带「实时事实 + study_state + 近14天 active 记忆 + 近14天画像 + 今日问答记录」并附 `ANTI_HALLUCINATION_RULES`；`build_learning_context` 通过 `today_qa_context` 读取 `data/tutor/qalog.jsonl` 当日问答复盘亦纳入（历史日期不混入）；旧 study_state 自动 superseded；每日/累计分析后 `_refresh_study_state` 按 PS 真实统计重算状态；memory_update 写入 `learning_note`；
   - `redo=True` 不写 `ever_wrong`/今日错题/首答；
   - `plan_scope` 仅实质小节章节（无章首/附录）；`today_qids`/加题候选过滤 multi 与空答案；
   - 复盘/分析提示禁止每日正确率，复盘需含知识点精讲；面向学生复盘正文禁 Q 编号/题号（内部画像/记忆可留 qid），`strip_qids` 兜底。
6. **交付包**：重建 `软考学习助手-Docker-Mac版.zip`（排除 `.git`、`dist`、`_release`、`__pycache__`、`*.pyc`、日志）并确认 `app/VERSION` 与 `CONTENT_VERSION`。
7. **已知环境坑**：
   - 本机 Docker 常用命令 `docker`（Desktop 29.x）；Git 用 `E:/Git/cmd/git.exe`（Hermes 内置 git 的 credential helper 不同）；GitHub token 来自 Git Credential Manager；Docker Hub 来自 `docker login` credential store。
   - Docker 首次构建 apt 下载 Debian trixie 依赖较慢（数百包），缓存层存在后增量构建约 20 秒。
   - 容器下载大层首次约 178 秒（517MB），基于旧内容镜像的层更新可由 `prev_tag/base_dir` 跳过旧层（实测秒级）。
   - noVNC 操作坐标基于 1400×1050 虚拟屏；用 xdotool 点击时先截图确认按钮坐标。容器内截图 `import -window root`。
   - Docker Hub 公开仓库/ GitHub 公开仓库都做匿名 HEAD/manifest inspect；任何人无需登录可拉取，切勿把私有 PAT 写入镜像或 Git。
   - 不要把本目录的 `content/defaults` 加到 Git；不要把大素材打进 GitHub 仓库；`content/` 只作为本机构建上下文与 Docker Hub 内容镜像源。
