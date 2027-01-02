# 软考高项学习助手（Docker 轻量版）

面向软考高项（信息系统项目管理师）的备考桌面软件：每日学习计划、分板块刷题、教材精读批注、AI 问答/复盘/学情画像，全部运行在 macOS Docker 容器中，浏览器通过 noVNC 操作，支持应用内一键 OTA 更新。

> 本仓库仅维护 **Docker 轻量版**（含持续 OTA）；原版 Windows 04 与公共完整/轻量 zip 不在本仓库内，也不具备 OTA。
> 技术细节、维护地图见 [ARCHITECTURE.md](ARCHITECTURE.md)；macOS 首次安装见 [README-MAC.md](README-MAC.md)；开发发布命令见 [README-DEV.md](README-DEV.md)。

---

## 一、软件框架

```
┌──────────────────────────── Docker 容器（soft-exam-assistant）────────────────────────────┐
│ 浏览器(noVNC :6080) ⇄ Xvfb :99 ⇄ Tk 主程序 plan_app.py                                     │
│                                                                    ├─ ① 三周快速上手       │
│                                                                    └─ ② 进阶刷题           │
│  数据层：/app/data（用户卷 soft-exam-data，OTA 永不覆盖）                                  │
│    progress/ · practice_*.db · records.db · memory.db · profile/ · tutor/ · analysis/ …   │
│  内容层：/app/content（应用卷 soft-exam-app，随 OTA 更新）                                 │
│    plan.json · question_bank.* · questions/ · pages/ · ocr_* · reading_notes.json          │
│  外部接口：内嵌大模型（OpenAI 兼容，默认 OpenCode Go deepseek-v4.1-flash/high）             │
│  更新通道：GitHub Releases（app 小包） + Docker Hub 内容镜像（大素材/PDF）                    │
└────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **只有一个 OTA 版本**：本 Docker 轻量版；Windows 原版 04 / 公共完整版 / 公共轻量版不接入 OTA。
- **用户数据与素材分离**：升级只替换程序代码与素材目录，不触碰学习进度、错题、画像、AI 分析、记忆库与 API 配置。
- **私有数据位置**：容器内 `/app/data`；由 Docker 卷 `soft-exam-data` 持久化。

---

## 二、各系统功能与使用方法

### 1. 三周快速上手（学习计划）
- 入口：主界面顶部「① 三周快速上手」。
- 显示：当天日期、距考试天数、内容单元（`plan.json` 21 周 147 天，第一遍 21 天 + 后续强化）、动态顺排说明；任务分「精读 / 刷题 / 复盘」。
- 操作：
  - 勾选完成；点「未完成」记录原因；「保存草稿」/「完成今日并请 AI 分析」。
  - 动态排期按有效学习日消费内容：未完成的日期不消耗单元、自动顺延（周末默认休息，可强制学习）。
  - 上方统计卡：今日任务完成、今日答题、今日错题、累计错题本（每日任务不显示正确率）。
  - 分隔条可上下拖动调节「今日任务」与「今日分析」高度。
- 产出：`data/progress/YYYY-MM-DD.json`；分析写入 `data/analysis/YYYY-MM-DD.md/.json`（累计分析 `cumulative_YYYY-MM-DD.*`）。

### 2. 进阶刷题
顶部「② 进阶刷题」进入：四张统计卡（已练/累计错题/活跃板块/错题章节）、错题图谱（按章节薄弱度柱状图）、学习画像面板与四个题库入口：
- **每日任务题库**：按当天计划范围出题（默认最多 20 题，过滤多空/无答案解析题）；全部完成后按钮变为「回看今日题目（已完成）」，默认只看首答结果（我的答案/正确答案/解析图），不会强制重做；回看页每题有「重做本题」、顶部有「重做全部（N 题）」；有未做题时只从未做题开始。
- **AI 加题**：点「加题」后成功会直接进入新加题目的作答，完成后并入今日题目；范围严格限制在今日精读具体小节与 04 书页码，仅章首/考情/概要的章节不会出题；无足够范围题目时宁缺毋滥。
- **随机题库 / 近三年真题**：独立数据库、独立错题本；正确率只在**随机题库**与**近三年真题**按“本轮”显示，每开新轮重置。
- **按章练习**：按章节抽题，独立错题库。
- **综合出题（自选章节）**：自由勾选章节、选择 20 或 40 题，从所选章节的可用题目中随机抽题；使用独立 `practice_custom.db` 与错题本，不影响每日任务统计。
- **错题本**：所有错题本入口默认进入“回顾”模式（只读正确答案/解析，不立刻作答）；点「重做本题」或「重做全部（N 题）」才重新作答。`ever_wrong` 永久保留，重做答对也不移除；首答正确率/首答记录不因重做改变；重做答错不计入今日错题。
- 操作：选择 A–D 选项即判分显示答案与解析图；错题本入口包含「今日错题本」「累计错题本」。

### 3. 精读资料（PDF 批注）
- 在「精读」任务右侧点「打开资料」，生成并打开带批注的阅读 PDF（原书页面 + 黄色高亮 + 行尾可点击 Text 便签；不覆盖正文、无页角全文概述）。
- 批注来源：`data/reading_notes.json`（118 个考点锚点，按章节与 OCR 行框匹配）+ `ocr_boxes/`；D1 约 22 页 / 17 条批注。
- 容器内由 Evince 打开；轻量版使用 `/app/content/pages` 预渲染页面（145 DPI），首次生成缓存到 `data/reading/`。

### 4. AI 问答
- 入口：主界面「问答」或进阶页入口；独立 Tk 窗口 `qa_gui.py`。
- 每次新会话会带入：当前计划、近 7 天打卡、做题统计/错题章节、最近分析、`data/tutor` 记忆与画像；回答写 `data/tutor/outbox/` 并追加更新 `profile/learning_profile.md` / `tutor/*.md`，同时写入 `data/memory.db`。
- **图片问答**：输入框支持 `Ctrl+V`（macOS 为 `Command+V`）直接粘贴剪贴板图片；也可点顶部「粘贴图片」或「选图」。图片保存在 `data/qa_images/`，发送时随文字附给内嵌 AI；Docker 版把图片放进 `macos-docker/qa_images/`（已挂载到 `/app/data/qa_images`）后用「选图」选择。
- 首次使用前需配置 API Key（见下）。

### 5. 复盘
- 入口：任务行「开始复盘」或进阶页「复盘今日」。
- 读取今日错题 + 学习画像，生成 6 段复盘报告（今日概览 / 最需要补的知识点 / 易混概念对比或知识框架 / 错因归类 / 明日三步 / 提醒），1200–1800 字；按知识点主题归纳，用直白通俗的话把知识点讲清（专业术语照用但要用白话说透）。
- **复盘正文不出现 Q 编号/题号**：题号只留在内部学习画像与记忆里做溯源；程序还会对生成结果做一次 Q 编号清理。
- 报告保存 `data/analysis/review_YYYY-MM-DD.md`；支持追问继续复盘。

### 6. 学习画像、记忆与防幻觉
- 展示位置：进阶页右侧画像面板。
- 文件：`data/profile/learning_profile.md`（综合画像）、`data/tutor/learning_profile.md`、`style_guide.md`、`knowledge_notes.md`；`data/memory.db` 存长期记忆、会话消息与「当前学习状态」。
- 操作：进阶页「AI 更新画像」「AI 深度分析错题图谱」会汇总统计与错题并生成画像/分析；每日分析、累计分析、复盘、问答会自动更新画像与记忆。
- **分析必用学习记忆和画像**：每日分析/累计分析/复盘/画像/错题图谱提示词均注入：
  1. 实时统计与打卡（唯一事实源）；
  2. `study_state` 当前学习状态（每次分析后由程序按真实统计刷新，旧状态自动 `superseded`）；
  3. 最近 14 天有效学习记忆（active、带日期）；
  4. 最近 14 天带日期的画像动态（更旧画像条目不进入提示，避免过时结论污染）；
  5. **今日问答记录**（`data/tutor/qalog.jsonl` 当日问答；分析和复盘要求把今天问过仍未懂的疑点与错题/打卡一起分析）。
- **防幻觉/防过时规则**：提示词要求只依实时数据；记忆与画像仅作带日期历史线索，冲突时以实时数据为准并在画像更新中纠正；区分事实/推断/待确认，禁止编造进度、分数、日期。不可靠旧记忆标记失效，不再注入。

### 7. AI 设置
- 主界面右上角「API 设置」：填写 API Key、Base URL（默认 `https://opencode.ai/zen/go/v1`）、模型（默认 `deepseek-v4.1-flash`），推理强度固定 `high`；可点「测试连接」验证并保存到 `data/llm_config.json`。
- 主界面「测试 AI」按钮可随时弹出连通测试结果；默认分发包已预置 Key，接收者可直接使用。

### 8. 检查更新（应用内 OTA）
- 主界面顶部显示当前版本号（如 `v2026.12.31.1`）与紫色「检查更新」按钮。
- 点击后直接读取 **GitHub 最新 Release**（一次跳到最新版本，不按 1.1→1.2 逐个升级；素材层仅在同层 digest 相同时跳过，旧版本缺层会安全全量下载）：
  - 无更新：提示当前最新版本；
  - 有更新：弹窗显示新版本号与说明，点 **Yes** 后自动下载并校验（代码走 GitHub，素材变化时走 Docker Hub 内容层）→ 替换 `/app` 程序与 `/app/content` → 程序自动重启；所有用户数据保留。
- 接收者无需 GitHub / Docker Hub 账号或登录；公开仓库匿名拉取。

---

## 三、安装与启动（macOS）

1. 安装并启动 Docker Desktop for Mac（Apple Silicon / Intel 均可）。
2. 解压 `软考学习助手-Docker-Mac版.zip`，在终端进入 `macos-docker`：
   ```bash
   cd ~/Desktop/macos-docker
   docker compose up --build -d
   ```
   首次构建约 5–10 分钟（镜像含 Python/字体/noVNC/Evince 与全套素材）。
3. 浏览器打开：
   **http://localhost:6080/vnc.html?autoconnect=true&resize=scale**
   点一下画面内部即可操作；可双击 `start-mac.command` 启动并打开页面。
4. 首次使用可点「测试 AI」确认连通。
5. 停止/启动：`docker compose down` / `docker compose up -d`；数据卷保留。查看日志：`docker compose logs -f`。

---

## 四、数据、备份与重置

- 两个数据卷：
  - `soft-exam-app → /app`：程序 + `content/` 素材（OTA 写入；不要手动删除，否则回到初始镜像版本，可再点检查更新拉回最新）。
  - `soft-exam-data → /app/data`：用户数据（进度、错题、DB、画像、AI 分析、记忆、配置、阅读 PDF、问答图片 `qa_images/`）。
  - `./qa_images → /app/data/qa_images`：宿主机共享图片夹（放截图供 Docker 版“选图”）。
- 备份：停止容器后备份 `soft-exam-data` 卷。旧版只挂 `soft-exam-data` 的用户升级时会自动迁移：旧内容移入 `/app/data/_content_backup/`，新内容改为软链到 `/app/content`，用户数据不动。
- 重置为全新状态：`docker compose down -v`（同时删除两个卷，慎用），再 `docker compose up -d`。
- 端口被占用：改 `docker-compose.yml` 的 `"6080:6080"` 宿主端口，并访问对应端口。

---

## 五、开发、测试与发布

- 本地仓库：`git` 管理（`main` 分支）；`content/`、`defaults/`、`dist/`、`_release/`、`*.zip`、`*.log` 被忽略（大素材与默认 Key 不进 Git）。
- 核心测试：
  ```bash
  E:/Python314/python.exe tests/ci_test.py
  ```
- **代码发布**：`git add / commit / push` 即触发验证与部署：
  - GitHub Actions：`.github/workflows/ci-release.yml`（verify → 解析单调版本 → 构建 app zip + manifest → 创建 GitHub Release）；
  - 本地 `pre-push` 兜底：同步跑测试；通过后 `tools/local_deploy.py` 等远端收到提交后自动创建 Release（GitHub Actions 排队时仍可部署；日志 `.git/local_deploy.log`）。
  - 版本由 `app/VERSION` 为基础，`tools/resolve_version.py` 自动取已有后缀 max+1，不需手动改版本号。
- **大素材/PDF 发布**：素材走 Docker Hub 内容镜像（不进 Git）：
  ```bash
  # 改 content/ 并更新 content/VERSION
  python ota_release.py --push-content --content-dockerhub --notes "素材更新说明"
  # 同步了 CONTENT_VERSION；提交推送后发布对应 app Release
  git add CONTENT_VERSION && git commit -m "content: 新素材版本" && git push
  ```
- 手工发布（可选）：`python ota_release.py --notes "说明"`（仅代码）；`--content-dockerhub`（manifest 指向已有 Docker Hub 内容 tag）。
- 完整开发说明见 [README-DEV.md](README-DEV.md)；长期维护地图见 [ARCHITECTURE.md](ARCHITECTURE.md)。

---

## 六、排障速查

| 现象 | 处理 |
|---|---|
| 端口 6080 占用 | 改 compose 端口映射，访问新端口 |
| 首次构建卡在 apt/下载 | 等 Docker 构建完成；确保 Docker Desktop 运行且网络可达 |
| 检查更新失败 | 确认容器可访问 GitHub / Docker Hub；重试；看 `docker logs` |
| 更新后想恢复旧素材 | `/app/content.bak` 为上一版素材；可手动换回 |
| 旧版用户升级后内容路径 | 查看 `/app/data/_content_backup/` 与 `/app/data` 软链；用户数据在 `/app/data` 未动 |
| API 报错/未配置 | 顶部「API 设置」检查 Key/URL/模型；点「测试 AI」 |

---

## 七、文档索引

- `ARCHITECTURE.md`：模块、数据边界、OTA、CI/CD、维护操作清单（AI 维护首选）
- `README-MAC.md`：macOS 用户的 Docker 安装/OTA 使用详细版
- `README-DEV.md`：开发者 Git 发布流程、测试、素材发布
- `OTA-验证记录-20261230.md`：OTA/旧卷迁移/匿名公开验证记录
