#!/bin/bash
set -e

# 1) 应用卷：/app（代码 + content 素材）只在首次为空时从镜像种子拷贝；
#    之后 OTA 更新直接改 /app，Docker 重建容器也不会丢。
if [ ! -f /app/plan_app.py ]; then
  echo "[init] seeding /app from image ..."
  mkdir -p /app
  cp -a /opt/app-seed/. /app/
fi
mkdir -p /app/content

# 2) 用户数据卷：/app/data（进度/错题/画像/记忆/AI 分析/配置）——永远不覆盖已有文件
mkdir -p /app/data /app/data/analysis /app/data/daily_extra /app/data/inbox /app/data/logs \
         /app/data/outbox /app/data/progress /app/data/reading /app/data/profile /app/data/tutor /app/data/qa_images
for f in llm_config.json adjustments.json practice_daily.db practice_random.db practice_chapter.db practice_recent.db practice_custom.db; do
  if [ ! -f "/app/data/$f" ] && [ -f "/opt/defaults/$f" ]; then
    cp -a "/opt/defaults/$f" "/app/data/$f"
  fi
done
for f in profile/learning_profile.md tutor/learning_profile.md tutor/style_guide.md tutor/knowledge_notes.md tutor/README.md; do
  if [ ! -f "/app/data/$f" ] && [ -f "/opt/defaults/$f" ]; then
    mkdir -p "/app/data/$(dirname "$f")"
    cp -a "/opt/defaults/$f" "/app/data/$f"
  fi
done

# 3) 旧版本卷兼容 + 内容/用户数据分离：
#    旧卷里 plan.json/questions/pages 等是普通文件/目录；首次升级时挪到 _content_backup 并改为指向 /app/content 的软链。
#    用户数据（progress、practice_*.db、profile、tutor、memory.db、analysis、llm_config.json…）完全不动。
mkdir -p /app/data/_content_backup
for item in plan.json question_bank.json question_bank.db chapter_meta.json reading_notes.json questions pages ocr_boxes ocr_text; do
  if [ -e "/app/data/$item" ] && [ ! -L "/app/data/$item" ]; then
    mv "/app/data/$item" "/app/data/_content_backup/" 2>/dev/null || true
  fi
  ln -sfn "/app/content/$item" "/app/data/$item"
done

# 4) 虚拟显示器 + noVNC
export DISPLAY=:99
Xvfb :99 -screen 0 1400x1050x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 &
sleep 2

x11vnc -display :99 -forever -shared -nopw -rfbport 5900 -bg -quiet >/tmp/x11vnc.log 2>&1 || true
websockify --web=/usr/share/novnc 6080 localhost:5900 >/tmp/websockify.log 2>&1 &

cd /app
echo "[start] Soft Exam Assistant starting on noVNC http://localhost:6080/vnc.html"
exec python3 plan_app.py
