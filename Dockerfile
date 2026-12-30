FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc novnc websockify \
        libtk8.6 libtcl8.6 \
        fonts-noto-cjk fonts-dejavu-core \
        libgl1 libglib2.0-0 libxext6 libxrender1 libxft2 libxinerama1 libxi6 \
        x11-utils xdotool imagemagick \
        evince xdg-utils \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pillow pymupdf

WORKDIR /app

# 初始应用 + 素材（仅在 /app 数据卷为空时拷贝一次）
COPY app/ /opt/app-seed/
COPY content/ /opt/app-seed/content/

# 新用户默认配置/模板（仅缺失时写入 /app/data）
COPY defaults/ /opt/defaults/

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

EXPOSE 6080

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
