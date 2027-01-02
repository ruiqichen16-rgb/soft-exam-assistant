# 开发与发布说明（Git + GitHub Actions 自动化）

## 代码与素材边界
- **Git 跟踪**：`app/`（程序源码与小图标）、`Dockerfile`、`entrypoint.sh`、`docker-compose.yml`、`Dockerfile.content`、`ota_release.py`、`tests/`、`tools/`、`.github/workflows/`、`README*`、`CONTENT_VERSION`。
- **Git 忽略（本地保留）**：
  - `content/`：大素材（pages/questions/ocr 等），构建 Docker 镜像与推送 Docker Hub 内容镜像时使用；
  - `defaults/`：默认配置/用户数据模板（含默认 API 配置，不进 Git）；
  - `_release/`、`dist/`、`*.zip`、`*.log`。
- `CONTENT_VERSION`：当前线上素材版本（与 Docker Hub `crqqq/soft-exam-assistant-content:content-<版本>` 对应）；素材改动并推送内容镜像后同步更新此文件并提交。

## 日常发布：本地 git push 自动验证 + 发布
`.github/workflows/ci-release.yml` 在 push 到 `main` 时自动执行：

1. **验证 job**
   - `python tests/ci_test.py`：全部 `app/*.py` 编译、OTA 版本比较、`plan_scope` 章首排除/页码范围、`practice_store` 重做语义（不改首答/错题本）、版本文件检查；
2. **发布 job**（验证通过才运行）
   - 读取 `app/VERSION` 作为基础版本；若该 tag 已存在，自动追加 `.<GITHUB_RUN_NUMBER>`，保证新版本单调递增（无需每次手改版本号也能部署）；
   - `python tools/ci_build_release.py` 生成 `app-<版本>.zip` 与 manifest（`content_version` 取自 `CONTENT_VERSION`，`content_source=dockerhub`，`content_repo=crqqq/soft-exam-assistant-content`，`content_tag=content-<素材版本>`）；
   - `gh release create` 创建 GitHub Release，Release body 即 manifest JSON；
   - 容器端「检查更新」读到最新 release 即可升级（代码从 GitHub 下、素材从 Docker Hub 拉、用户数据保留）。

因此代码类更新只需：
```bash
git add -A
git commit -m "说明"
git push
```
推送后 Actions 自动验证并发布；无需人工跑 `ota_release.py`，也不消耗对话 token。

## 素材（大文件/PDF）更新
素材不进 Git，因此素材更新在本机执行：
```bash
# 修改 content/ 并更新 content/VERSION
python ota_release.py --push-content --content-dockerhub --notes "素材更新说明"
# 脚本会推送 Docker Hub 内容镜像，并同步 CONTENT_VERSION；随后把它提交推送到 GitHub：
git add CONTENT_VERSION
git commit -m "content: <新版本>"
git push   # Actions 会自动发新 app release，manifest 指向新 content tag
```
> 也可只推送内容镜像后把 `CONTENT_VERSION` 更新提交，由 Actions 自动生成 release。

## 本地构建初始镜像（新用户）
```bash
docker compose up --build -d
```
`content/`、`defaults/` 仍在本地（被 .gitignore 忽略），确保存在即可。

## 分支与版本
- 分支：`main`（唯一部署分支）。
- 回滚：在 GitHub Releases 回退旧 tag / 容器端改 compose 镜像或回滚 `/app/content.bak`；或 `git revert` 后 push 自动发布新版本。

## 本地 pre-push 兜底（GitHub Actions 排队/不可用时）
- 仓库提供 `hooks/pre-push`：`git push` 时先同步跑 `tests/ci_test.py`（失败则阻止推送），通过后后台启动 `tools/local_deploy.py`，等待远端收到提交后自动构建 app zip + manifest 并创建 GitHub Release（素材仍走 Docker Hub manifest）。
- 本机安装一次：`cp hooks/pre-push .git/hooks/pre-push && chmod +x .git/hooks/pre-push`。
- 这样即使 GitHub Actions 暂时排队，本地 `git push` 仍会自动完成验证与部署；Actions 恢复后由 `.github/workflows/ci-release.yml` 正常执行。

## 更新日志（强制）
- 每次更新（尤其改动 `app/**`）必须在仓库根目录 `CHANGELOG.md` 顶部新增条目（版本/日期 + 变更说明），与代码同一提交；版本写 `app/VERSION` 基础版，自动发布后缀可附注。
- CI `verify` 运行 `tools/check_changelog.py`：`app/**` 改动但未更新 `CHANGELOG.md` 会阻止发布；`tests/ci_test.py` 也会检查 `CHANGELOG.md` 包含当前 `app/VERSION`。
- 发布 Release 的 notes 应与 CHANGELOG 本次条目一致或为该条目的摘要。

