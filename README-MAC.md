# 软考学习助手 · macOS Docker 版（带应用内 OTA 更新）

这个版本用 **Docker 容器**运行完整程序（界面、批注、题库、内嵌大模型），并提供**应用内「检查更新」**：有新版本时可以一键确认更新，自动下载新程序与素材，**所有用户数据（进度、错题、学情画像、AI 分析、记忆库、API 配置）原样保留**。

macOS 只需要 Docker Desktop + 浏览器；不需要 XQuartz、不需要安装 Python。

---

## 一、第一次打开

1. 安装并启动 **Docker Desktop for Mac**（Apple Silicon 选 Apple chip 版，Intel 选 Intel chip 版）：
   https://www.docker.com/products/docker-desktop/
2. 解压文件夹后打开「终端 Terminal」：
   ```bash
   cd ~/Desktop/macos-docker
   docker compose up --build -d
   ```
   第一次会构建镜像（约 5–10 分钟，取决于网速）。
3. 浏览器打开：
   **http://localhost:6080/vnc.html?autoconnect=true&resize=scale**
   点一下画面内部即可操作程序。
4. 点一下顶部 **「检查更新」** 可确认最新版本；点 **「测试 AI」** 可确认大模型连通（默认已配置 OpenCode Go Key）。
5. 也可直接双击 `start-mac.command`（第一次如果提示权限，在终端执行 `chmod +x start-mac.command`）。

---

## 二、应用内一键检查更新 / 选择更新

程序顶部导航栏新增 **「检查更新」** 按钮：

1. 点击后程序向 GitHub Releases 查询最新版本：
   - 已是最新：弹出「当前已是最新版本 v…」；
   - 有新版本：弹出新版本号、更新说明，并询问 **是否立即更新**。
2. 选择 **是**：后台自动下载更新包（显示进度），校验 SHA-256，应用后程序自动重启；新版本页面出现即完成。
3. 更新只替换：
   - `/app` 里的程序代码（应用卷 `soft-exam-app`）
   - `/app/content` 里的题库/页面/OCR 素材（同一应用卷）

   **不会改动** `/app/data` 用户数据卷：
   - 学习进度 `progress/`
   - 错题与做题记录 `practice_*.db`、`records.db`
   - 学习画像 `profile/`、`tutor/`、`memory.db`
   - AI 分析/复盘/每日报告 `analysis/`、`daily_extra/`、`logs/`
   - API 配置 `llm_config.json`、排期调整 `adjustments.json`、`schedule_state.json`
   - 你生成的阅读 PDF `reading/`
4. 如果更新内容包含新的题库/页面/OCR 素材，会整体切换 `/app/content` 并保留一份旧素材备份 `content.bak`（磁盘占用约多 600MB，可忽略）。

> 更新通道：程序代码（很小）走 GitHub Releases；大素材/PDF（题库图、页面、OCR 等）走 Docker Hub 公开内容镜像 `crqqq/soft-exam-assistant-content`（按内容版本 tag；应用内 OTA 自动从 Docker Hub Registry 下载，不要求本机登录 Docker Hub）。
> 首次安装不需要 GitHub/Docker Hub 也能用（初始镜像已带全套素材）；只有「检查更新」需要访问对应网络。

---

## 三、数据持久化与重置

- 代码/素材卷：`soft-exam-app`（由程序内更新写入，不要手动删，否则回到初始镜像版本；再点检查更新会重新拉最新）
- 用户数据卷：`soft-exam-data`（真正重要的数据，升级/更新不动）
- 从旧版（之前只有 `soft-exam-data`、没有 `soft-exam-app`）升级：
  - 直接覆盖新的 `Dockerfile / docker-compose.yml / entrypoint.sh / app / content / defaults` 后重新 `docker compose up --build -d`；
  - 启动时旧卷里的内容文件会自动移到 `/app/data/_content_backup/` 并改用 `/app/content` 软链，用户数据完全保留。
- 重置成全新初始状态（清空所有进度/错题/画像/AI 分析）：
  ```bash
  docker compose down -v
  docker compose up -d
  ```
  注意 `-v` 会同时删掉 `soft-exam-app` 与 `soft-exam-data` 两个卷。

---

## 四、日常操作
- 启动：`cd ~/Desktop/macos-docker && docker compose up -d`
- 停止：`docker compose down`（保留两个数据卷）
- 查看日志：`docker compose logs -f`
- 页面：`http://localhost:6080/vnc.html?autoconnect=true&resize=scale`
- 端口被占：改 `docker-compose.yml` 里的 `"6080:6080"` 左/右边数字（如 `"6081:6080"`），浏览器改对应端口。

---

## 五、发布者（开发者）如何发新版本
1. 修改本目录 `app/` 里的代码，更新 `app/VERSION`（如 `2026.12.30.2`）。
2. 若有题库/页面/OCR 等大素材改动，把新素材放入 `content/` 并更新 `content/VERSION`。
3. 若素材有变化（`content/VERSION` 已改）：先推 Docker Hub 内容镜像，再发布；
   或直接用一键参数（脚本会 `docker build -f Dockerfile.content` + `docker push crqqq/soft-exam-assistant-content:content-<content版本>`）：
   ```bash
   python ota_release.py --push-content --content-dockerhub --notes "本次更新说明"
   ```
   若仅代码变化：
   ```bash
   python ota_release.py --notes "本次更新说明"
   ```
   脚本会打包 `app-<版本>.zip`（代码走 GitHub Release 附件），并在 Release 说明 manifest 中写入版本、素材版本；
   素材走 Docker Hub 时写 `content_source=dockerhub`、`content_repo=crqqq/soft-exam-assistant-content`、`content_tag=content-<素材版本>`。
4. 已安装用户的程序里点「检查更新」→ 选择更新即可：
   - 代码：从 GitHub Release 下载 `app-<版本>.zip`（小包）；
   - 素材：若素材版本变化，从 Docker Hub Registry 匿名拉取 `content-<版本>` 镜像层并校验 sha256；不动 `/app/data`。
5. 所有用户数据保留。

**说明**：GitHub 仓库只存代码与小文件（`app/`、Dockerfile、脚本）；大素材不进 Git；大素材/PDF 走 Docker Hub 内容镜像 `crqqq/soft-exam-assistant-content`（公开，无需接收者登录）。
