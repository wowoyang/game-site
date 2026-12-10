"""给爆款分析样本池补 SteamSpy tags（带票数）。只补：近 180 天发售 + 评论≥1 + tags 为空。
SteamSpy 限速 1.1s；每款立即 commit（不跨 sleep 持锁）。幂等，可随时中断续跑。"""
import sqlite3, json, re, sys, time, urllib.request, datetime as dt
DB = "/home/ubuntu/game_site/games.db"
MON = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"}
LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 2000
def pd(s):
    m = re.match(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})$", s or "")
    return dt.date(int(m.group(3)), MON[m.group(1)], int(m.group(2))) if m else None
con = sqlite3.connect(DB, timeout=600); con.execute("PRAGMA busy_timeout=600000")
since = dt.date.today() - dt.timedelta(days=180)
rows = con.execute("""SELECT game_id, name, release_date, json_extract(meta_json,'$.positive')+json_extract(meta_json,'$.negative') rev
  FROM games WHERE platform='steam' AND json_extract(meta_json,'$.positive')>0 AND release_date IS NOT NULL
  AND (tags IS NULL OR tags='')""").fetchall()
todo = [(g, n, r) for g, n, rd, r in rows if (d := pd(rd)) and d >= since]
todo.sort(key=lambda x: -x[2])     # 评论多的先补（爆款分析最需要的）
print(f"待补 tags: {len(todo)} 款（限 {LIMIT}）", flush=True)
ok = miss = err = 0
for i, (gid, nm, rev) in enumerate(todo[:LIMIT]):
    try:
        r = urllib.request.urlopen(urllib.request.Request(
            f"https://steamspy.com/api.php?request=appdetails&appid={gid}", headers=UA), timeout=20)
        d = json.loads(r.read().decode("utf-8", "replace"))
        tg = d.get("tags")
        if tg:
            con.execute("UPDATE games SET tags=? WHERE platform='steam' AND game_id=?", (json.dumps(tg, ensure_ascii=False), gid))
            con.commit(); ok += 1
        else:
            miss += 1
    except Exception as e:
        err += 1
        if "429" in str(e) or "Too Many" in str(e):
            time.sleep(15)
    if i % 100 == 99:
        print(f"  {i+1} 补到 {ok} 无tags {miss} 错 {err}  最近: {nm[:30]}", flush=True)
    time.sleep(1.1)
print(f"完成：补到 {ok} / SteamSpy 无 tags {miss} / 错 {err}", flush=True)
