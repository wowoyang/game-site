#!/bin/bash
# B站「独立游戏蜥蜴君」采集：Cookie 文件到位后每日自动跑；未到位则静默跳过。
# 由 crontab 调用（每天 08:25，错开 08:05 的 Steam 主采集）。
COOKIE=/home/ubuntu/.config/bili_cookie.txt
LOG=/home/ubuntu/game_site/logs/bili_collect.log
LOCK=/tmp/bili_collect_cron.lock

[ -s "$COOKIE" ] || exit 0            # Cookie 未到位：静默跳过
exec 9>"$LOCK"; flock -n 9 || exit 0  # 防并发

cd /home/ubuntu/game_site || exit 1
{
  echo "===== $(date '+%F %T') 开始 ====="
  /usr/bin/python3 bili_lizard_collect.py
  echo "===== $(date '+%F %T') 结束 rc=$? ====="
} >> "$LOG" 2>&1
