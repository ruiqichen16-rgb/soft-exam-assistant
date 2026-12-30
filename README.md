# 软考高项学习助手 · Docker + GitHub OTA

- `app/`：容器内运行的程序代码（与 Windows 版共用核心，适配 Linux 字体/打开方式）。
- `Dockerfile` / `entrypoint.sh` / `docker-compose.yml`：macOS Docker 构建与启动配置。
- `ota_release.py`：在本机发布新版本到 GitHub Releases（需要本机 GitHub 凭据）。
- 大素材（`questions/`、`pages/`、`ocr_boxes/`、`ocr_text/`、题库、计划）不进 Git；初始由发布目录里的 `content/` 打包进镜像，之后通过 GitHub Release assets 更新。
- 容器内「检查更新」按钮读取 GitHub Releases 的 latest manifest；更新 `/app`（代码）与 `/app/content`（素材），`/app/data` 用户数据卷保持不变。
