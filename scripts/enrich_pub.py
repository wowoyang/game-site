"""补抓 Steam 游戏的 publisher / developer（独立脚本，不改 collect.py）。

背景（2026-12-24 查实）：enrich_steam_parallel 只抓价格/评论数/中文名/简介/类型/发行日，从不碰
publishers/developers 列；全站 91% 的 publisher 覆盖全部来自 SteamSpy 原始扫描。预发售 1,555 款不走
SteamSpy → publisher 0%，日历★大作星标在预发售侧一颗也打不出来。

口径：
  · 数据源 = Valve appdetails 的 publishers/developers 数组（官方一手字段），逗号连接成串，与 SteamSpy 通道同格式
  · 只在 publisher 为空时写（不覆盖 SteamSpy 已有值，保持口径稳定）
  · Valve 429 → 退避重试（最多 N 次），仍失败则该款留待下次（不标任何终态，不污染 enrich_tried）
  · 每款立即 commit（铁律：不跨 HTTP 等待持写锁）
  · 幂等：重复运行只处理仍为空的行

用法：
  enrich_pub.py                 预览：只统计待补数量，不发请求
  enrich_pub.py --scope upcoming --limit 2000 --apply   实抓：只补在售预发售游戏
  enrich_pub.py --scope all-missing --limit 500 --apply  实抓：全站 publisher 为空的行（含未发售后补）
限速：串行，每款之间 SLEEP 秒（默认 1.2s ≈ Valve 安全线）；Valve 桶与 collect.py/unban_watch 共享，
      运行前务必确认 unban_watch 的 enrich 不在跑（logs/fullenrich.log 最近 5 分钟无 "parallel enrich" 行）。
"""
import argparse
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DB = '/home/ubuntu/game_site/games.db'
UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/120.0 Safari/537.36')


def log(msg):
    print(f"[{datetime.now().strftime('%m-%d %H:%M:%S')}] {msg}", flush=True)


def fetch_pub(aid, retries=4):
    """返回 (publishers_str|None, developers_str|None, status)。
    status: ok / empty(Valve 正常返回但无 publishers) / 429 / error"""
    url = f'https://store.steampowered.com/api/appdetails?appids={aid}&cc=us&l=en'
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'en-US,en;q=0.9'})
            with urllib.request.urlopen(req, timeout=25) as r:
                j = json.loads(r.read().decode('utf-8', 'replace'))
            node = j.get(aid) or {}
            dat = node.get('data') or {}
            if node.get('success') is None:
                return None, None, 'error'
            pubs = [p for p in (dat.get('publishers') or []) if p and p.strip()]
            devs = [d for d in (dat.get('developers') or []) if d and d.strip()]
            return (', '.join(pubs) or None), (', '.join(devs) or None), ('ok' if pubs else 'empty')
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = 20 * (i + 1)
                log(f'  429 限速，等待 {wait}s 后重试（{i + 1}/{retries}）')
                time.sleep(wait)
                continue
            return None, None, f'http{e.code}'
        except Exception as e:
            time.sleep(3)
            if i == retries - 1:
                return None, None, f'error:{type(e).__name__}'
    return None, None, '429'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--scope', default='upcoming', choices=['upcoming', 'all-missing'])
    ap.add_argument('--limit', type=int, default=2000)
    ap.add_argument('--sleep', type=float, default=1.2)
    ap.add_argument('--apply', action='store_true', help='实际写库（缺省只预览统计）')
    a = ap.parse_args()

    con = sqlite3.connect(DB, timeout=300)
    con.row_factory = sqlite3.Row
    if a.scope == 'upcoming':
        sql = ("SELECT g.game_id, g.name FROM games g JOIN steam_upcoming u ON u.game_id=g.game_id "
               "WHERE g.platform='steam' AND u.is_live=1 AND (g.publisher IS NULL OR g.publisher='') "
               "ORDER BY u.release_date, g.name")
    else:
        sql = ("SELECT game_id, name FROM games WHERE platform='steam' "
               "AND (publisher IS NULL OR publisher='') ORDER BY rowid")
    rows = con.execute(sql).fetchall()
    total_scope = con.execute("SELECT COUNT(*) FROM steam_upcoming WHERE is_live=1").fetchone()[0] \
        if a.scope == 'upcoming' else None
    log(f'范围 {a.scope}：publisher 为空 {len(rows)} 行'
        + (f'（在售预发售共 {total_scope}）' if total_scope else ''))
    if not rows:
        con.close()
        return 0
    todo = rows[:a.limit]
    if not a.apply:
        log(f'预览模式（不加 --apply 不发请求）。本次将处理 {len(todo)} 行，前 10：')
        for r in todo[:10]:
            log(f'   {r["game_id"]:>8}  {r["name"][:50]}')
        est = len(todo) * a.sleep / 60
        log(f'预计耗时 ≈ {est:.0f} 分钟（串行 {a.sleep}s/款，429 时更长）')
        con.close()
        return 0

    # 安全闸：unban_watch 的 Valve 富化在跑则拒绝启动（共享 429 桶，并行会互相拖死）
    try:
        import os
        lg = '/home/ubuntu/game_site/logs/fullenrich.log'
        if os.path.exists(lg) and time.time() - os.path.getmtime(lg) < 300:
            log('⛔ logs/fullenrich.log 5 分钟内有写入——Valve 富化在跑，共享限速桶，拒绝并行。稍后再试。')
            con.close()
            return 2
    except Exception:
        pass

    ok = empty = fail = processed = 0
    t0 = time.time()
    for i, r in enumerate(todo, 1):
        processed = i
        pubs, devs, st = fetch_pub(r['game_id'])
        if st in ('ok', 'empty'):
            # 只在仍为空时写（不覆盖 SteamSpy 已有值）；developer 同理
            if pubs:
                con.execute("UPDATE games SET publisher=? WHERE platform='steam' AND game_id=? "
                            "AND (publisher IS NULL OR publisher='')", (pubs, r['game_id']))
            if devs:
                con.execute("UPDATE games SET developer=? WHERE platform='steam' AND game_id=? "
                            "AND (developer IS NULL OR developer='')", (devs, r['game_id']))
            con.commit()
            ok += 1 if pubs else 0
            empty += 0 if pubs else 1
        else:
            fail += 1
            if st == '429' and fail >= 5:
                log('⛔ 连续 429，Valve 桶已满，中止（已写库的保留，下次续跑）')
                break
        if i % 50 == 0:
            el = (time.time() - t0) / 60
            log(f'  进度 {i}/{len(todo)}  写入 {ok} · Valve 无发行商 {empty} · 失败 {fail} · {el:.1f} 分')
        time.sleep(a.sleep)
    log(f'完成：处理 {processed} · 写入 publisher {ok} · Valve 返回无发行商 {empty} · 失败 {fail}')
    con.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
