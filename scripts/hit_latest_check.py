"""验证 hit_report.latest_full_steam_date：真实库 + 内存库模拟残缺日（只读主库，不写）。"""
import sqlite3
import sys

sys.path.insert(0, '/home/ubuntu/game_site')
from hit_report import latest_full_steam_date  # noqa: E402

print('═══ 真实库 ═══')
c = sqlite3.connect('file:/home/ubuntu/game_site/games.db?mode=ro', uri=True, timeout=300)
mx = c.execute("SELECT MAX(date) FROM daily_stats WHERE platform='steam'").fetchone()[0]
full = latest_full_steam_date(c)
print(f'  MAX(date)={mx}  → latest_full={full}  {"✅ 完整日取当天" if full == mx else "↩ 退回前一日（今天正在采集）"}')
assert full is not None
c.close()

print('\n═══ 内存库模拟：周一 09:00 采集窗口（当天只写了 13%）═══')
m = sqlite3.connect(':memory:')
m.execute("CREATE TABLE daily_stats (platform TEXT, date TEXT, game_id TEXT)")
# 前 5 天每天 7000 行
for d, n in (('2026-12-14', 7000), ('2026-12-15', 7100), ('2026-12-16', 6900), ('2026-12-17', 7050), ('2026-12-18', 7000)):
    m.executemany("INSERT INTO daily_stats VALUES ('steam', ?, ?)", [(d, str(i)) for i in range(n)])
# 当天残缺 1000 行（< 均值 90%）
m.executemany("INSERT INTO daily_stats VALUES ('steam', '2026-12-19', ?)", [(str(i),) for i in range(1000)])
r = latest_full_steam_date(m)
print(f'  MAX=2026-12-19(1000 行) → 返回 {r}  {"✅ 退回完整日" if r == "2026-12-18" else "❌"}')
assert r == '2026-12-18'
# 当天写满 6800 行（≥ 均值 90% = 6309）→ 取当天
m.executemany("INSERT INTO daily_stats VALUES ('steam', '2026-12-19', ?)", [('x' + str(i),) for i in range(5800)])
r2 = latest_full_steam_date(m)
print(f'  MAX=2026-12-19(6800 行) → 返回 {r2}  {"✅ 取当天" if r2 == "2026-12-19" else "❌"}')
assert r2 == '2026-12-19'
# 边界：表空 / 只有 1 天
e = sqlite3.connect(':memory:')
e.execute("CREATE TABLE daily_stats (platform TEXT, date TEXT, game_id TEXT)")
print(f'  空表 → {latest_full_steam_date(e)}  {"✅" if latest_full_steam_date(e) is None else "❌"}')
e.execute("INSERT INTO daily_stats VALUES ('steam','2026-12-20','1')")
print(f'  仅 1 天 → {latest_full_steam_date(e)}  {"✅" if latest_full_steam_date(e) == "2026-12-20" else "❌"}')
print('\n全部断言通过 ✅')
