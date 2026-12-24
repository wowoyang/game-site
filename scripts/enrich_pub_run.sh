#!/bin/bash
# 等 Valve 限速桶空闲（unban_watch 富化停写日志 ≥6 分钟）后，自动跑 publisher 补抓（预发售优先，再补全站缺口）。
# 一次性任务；幂等（补抓脚本本身可续跑）。日志：logs/enrich_pub_run.log
set -u
cd /home/ubuntu/game_site || exit 1
LOG=logs/fullenrich.log
OUT=logs/enrich_pub_run.log
WAIT_MAX=$((3*3600))      # 最多等 3 小时
QUIET=$((6*60))           # 日志静默 6 分钟视为空闲（脚本安全闸是 5 分钟，留 1 分钟余量）
t0=$(date +%s)
echo "[$(date '+%m-%d %H:%M:%S')] 开始等待 Valve 桶空闲（fullenrich.log 静默 ≥ ${QUIET}s）" | tee -a "$OUT"
while :; do
  now=$(date +%s)
  mt=$(stat -c %Y "$LOG" 2>/dev/null || echo 0)
  quiet=$((now - mt))
  if [ "$quiet" -ge "$QUIET" ]; then
    echo "[$(date '+%m-%d %H:%M:%S')] 日志已静默 ${quiet}s → 启动补抓" | tee -a "$OUT"
    break
  fi
  if [ $((now - t0)) -ge "$WAIT_MAX" ]; then
    echo "[$(date '+%m-%d %H:%M:%S')] 等待超时（3h），放弃。桶仍被占用，需人工择时再跑" | tee -a "$OUT"
    exit 3
  fi
  sleep 60
done
echo "═══ 阶段 1：在售预发售 1,555 款 ═══" | tee -a "$OUT"
/usr/bin/python3 scripts/enrich_pub.py --scope upcoming --limit 2000 --apply >> "$OUT" 2>&1
rc1=$?
echo "[$(date '+%m-%d %H:%M:%S')] 阶段 1 退出码 $rc1" | tee -a "$OUT"
# 阶段 2 只在阶段 1 正常完成（0）时跑；被安全闸拦(2)/中止(其他)则不叠加请求
if [ "$rc1" -eq 0 ]; then
  echo "═══ 阶段 2：全站 publisher 缺口（先 2,000 行，串行慢爬）═══" | tee -a "$OUT"
  /usr/bin/python3 scripts/enrich_pub.py --scope all-missing --limit 2000 --apply >> "$OUT" 2>&1
  echo "[$(date '+%m-%d %H:%M:%S')] 阶段 2 退出码 $?" | tee -a "$OUT"
fi
echo "═══ 补抓后核对 ═══" | tee -a "$OUT"
/usr/bin/python3 - <<'PY' >> "$OUT" 2>&1
import sqlite3
c = sqlite3.connect('file:/home/ubuntu/game_site/games.db?mode=ro', uri=True, timeout=300)
n, p = c.execute("""SELECT COUNT(*), SUM(CASE WHEN g.publisher IS NOT NULL AND g.publisher<>'' THEN 1 ELSE 0 END)
    FROM steam_upcoming u JOIN games g ON g.game_id=u.game_id AND g.platform='steam' WHERE u.is_live=1""").fetchone()
print(f'在售预发售 {n} 款：有 publisher {p}（{p*100//max(n,1)}%）')
miss, = c.execute("SELECT COUNT(*) FROM games WHERE platform='steam' AND (publisher IS NULL OR publisher='')").fetchone()
print(f'全站 publisher 仍为空：{miss} 行')
PY
echo "[$(date '+%m-%d %H:%M:%S')] DONE" | tee -a "$OUT"
