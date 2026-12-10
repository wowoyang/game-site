"""修复 games.genres 项的前导/尾随空格（纯 strip，不改值不删不增）。
用法：python3 fix_genres_ws.py           → 只预览
      python3 fix_genres_ws.py --apply   → 备份后写库
"""
import json
import shutil
import sqlite3
import sys
from datetime import datetime

DB = '/home/ubuntu/game_site/games.db'
APPLY = '--apply' in sys.argv

con = sqlite3.connect(DB, timeout=300)
con.execute('PRAGMA busy_timeout=300000')
rows = con.execute("SELECT platform, game_id, name, genres FROM games WHERE genres IS NOT NULL").fetchall()
fix = []
for platform, gid, name, genres in rows:
    try:
        v = json.loads(genres)
    except Exception:
        continue
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        continue
    s = [x.strip() for x in v]
    if s != v:
        assert len(s) == len(v) and [x.strip() for x in s] == s, (gid, v)   # 只去空白，项数不变
        fix.append((platform, gid, name, json.dumps(s, ensure_ascii=False), genres))

print(f'待修复 {len(fix)} 行')
for platform, gid, name, new, old in fix[:8]:
    print(f'  {platform} {gid} {name[:26]:26} {old}\n      → {new}')
if len(fix) > 8:
    print(f'  … 其余 {len(fix) - 8} 行同型')

if not APPLY:
    print('\n（预览模式，未写库。加 --apply 执行）')
    con.close()
    raise SystemExit(0)

bak = f'{DB}.bak_genres_{datetime.now():%m%d%H%M}'
shutil.copyfile(DB, bak)
print(f'\n已备份 → {bak}')

n = 0
for platform, gid, name, new, old in fix:
    cur = con.execute(
        "UPDATE games SET genres=? WHERE platform=? AND game_id=? AND genres=?",
        (new, platform, gid, old))          # WHERE 带旧值：并发下只在未被改动时生效
    n += cur.rowcount
    con.commit()                            # 每行立即 commit，不长时间持锁（unban_watch 持 fd）
print(f'已更新 {n} 行')

# 评估：写后重查
left = 0
for (genres,) in con.execute("SELECT genres FROM games WHERE genres IS NOT NULL"):
    try:
        v = json.loads(genres)
        if isinstance(v, list) and all(isinstance(x, str) for x in v) and [x.strip() for x in v] != v:
            left += 1
    except Exception:
        pass
leak = con.execute(
    "SELECT COUNT(*) FROM games WHERE platform='steam' AND genres LIKE '%\" Indie\"%' "
    "AND genres NOT LIKE '%\"Indie\"%'").fetchone()[0]
total = con.execute("SELECT COUNT(*) FROM games").fetchone()[0]
print(f'评估：仍带空格 {left} 行 | Indie 筛选漏掉 {leak} 款（修前 40）| 总行数 {total:,}')
con.close()
