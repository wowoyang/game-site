#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
游戏趋势数据采集器 —— 只存真实观测值，抓不到就留空，绝不估算。

数据源（全部官方/权威 API）:
  Steam:
    1. api.steampowered.com/ISteamChartsService/GetMostPlayedGames  (Valve 官方)
       rank / last_week_rank / peak_in_game
    2. store.steampowered.com/api/appdetails  (Valve 官方, 仅新游戏补元数据)
       name / genres / release_date / price / recommendations.total
    3. store.steampowered.com/appreviews  (Valve 官方, 近30天评论)
    4. steamspy.com top100in2weeks + appdetails  (SteamSpy)
       tags(玩法标签) / average_2weeks / average_forever / owners 区间 / ccu
  Roblox:
    5. apis.roblox.com/explore-api/v1/get-sorts  (官方四榜单+实时 playerCount)
    6. games.roblox.com/v1/games   (playing/visits/favoritedCount/genre)
    7. thumbnails.roblox.com/v1/games/icons  (图标)
  Epic:
    8. store-site-backend-static.ak.epicgames.com/freeGamesPromotions (官方)
"""
import json
import os
import re
import html
import sqlite3
import ssl
import time
import urllib.request
import urllib.error
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "games.db")
LOG_PATH = os.path.join(BASE, "collect.log")

UA = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    date TEXT PRIMARY KEY,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS games (
    platform TEXT NOT NULL,
    game_id TEXT NOT NULL,
    name TEXT,
    name_cn TEXT,
    developer TEXT,
    publisher TEXT,
    genres TEXT,
    tags TEXT,
    release_date TEXT,
    first_seen TEXT,
    last_seen TEXT,
    meta_json TEXT,
    PRIMARY KEY (platform, game_id)
);
CREATE TABLE IF NOT EXISTS daily_stats (
    date TEXT NOT NULL,
    platform TEXT NOT NULL,
    game_id TEXT NOT NULL,
    ccu INTEGER,
    peak_in_game INTEGER,
    rk INTEGER,
    last_week_rank INTEGER,
    reviews_total INTEGER,
    reviews_delta_30d INTEGER,
    avg_playtime_2w INTEGER,
    avg_playtime_forever INTEGER,
    owners TEXT,
    players INTEGER,
    visits INTEGER,
    favorites INTEGER,
    extra_json TEXT,
    PRIMARY KEY (date, platform, game_id)
);
CREATE INDEX IF NOT EXISTS idx_ds_plat ON daily_stats(platform, date);
CREATE INDEX IF NOT EXISTS idx_games_name ON games(name);
CREATE TABLE IF NOT EXISTS steam_events (
    event_id TEXT PRIMARY KEY,        -- 公告 gid
    kind TEXT NOT NULL,               -- seasonal/nestfest/themed/awards/other
    title TEXT,
    title_cn TEXT,
    announced_date TEXT,              -- 公告发布日（真实观测）
    end_date TEXT,                    -- 官方正文提取的结束日（可空）
    url TEXT,
    fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS wx_minigame_news (
    page_id INTEGER PRIMARY KEY,      -- 微信广告官方资讯 page_id
    title TEXT,
    category TEXT,                    -- 资讯分类（流量变现/商业推广）
    classify TEXT,                    -- 细分（功能更新/产品上线/案例解析…）
    scene TEXT,                       -- 场景标签 JSON
    pub_date TEXT,                    -- 官方发布日（真实观测）
    url TEXT,                         -- 官方详情页
    summary TEXT,                     -- 官方摘要（desc 提取纯文本）
    related_game TEXT,                -- 从标题提取的游戏名（可空）
    fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_wxnews_date ON wx_minigame_news(pub_date);
CREATE TABLE IF NOT EXISTS wx_minigame_cases (
    page_id INTEGER PRIMARY KEY,      -- 官方案例 page_id
    game_name TEXT,                   -- 官方披露的游戏名（adverName）
    industry TEXT,                    -- 官方类型（角色扮演类/飞机射击类…）
    tag TEXT,                         -- 官方标签（用户增长/游戏优选…）
    title TEXT,                       -- 官方案例标题
    effect_json TEXT,                 -- 官方效果数据 [[name,data],…]
    avatar TEXT,                      -- 官方头像图
    banner TEXT,                      -- 官方 banner 图
    fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS wx_minigame_docs (
    page_id INTEGER PRIMARY KEY,      -- 官方文档 page_id
    title TEXT,                       -- 文档标题（官方层级路径）
    snippet TEXT,                     -- 官方正文摘要
    cate_id INTEGER,
    fetched_at TEXT
);
-- Valve 官方搜索接口逐日新发售计数（category1=998 仅游戏）。独立于 games 表：
-- games 表历史来自 SteamSpy 全量扫描（仅含达到拥有者阈值的游戏），不能做历年对比；
-- 本表由 collect_valve_daily 回填/每日追加，口径始终 = Valve 官方搜索页真实计数。
CREATE TABLE IF NOT EXISTS valve_daily_counts (
    date TEXT PRIMARY KEY,            -- YYYY-MM-DD（发售日）
    count INTEGER NOT NULL,           -- Valve 搜索页该日已发售条数
    complete INTEGER DEFAULT 1,       -- 1=翻页越过该日(计数完整) 0=该日在第一页范围外(可能截断)
    pages_scanned INTEGER,
    fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_valve_daily_date ON valve_daily_counts(date);
-- Steam 官方「AI 生成内容披露」：商店页 #game_area_content_descriptors 块（Valve 2024-01 起强制）。
-- ai_disclosure=1 为官方结构化标志；ai_desc 为开发者原文；ai_third_party 为官方「连接第三方 AI 服务」行。
-- ai_kinds 是对 ai_desc 的文本分类推断（live=游玩中生成 / pre=发售前生成），非官方字段，展示时标注「推断」。
CREATE TABLE IF NOT EXISTS steam_ai_disclosure (
    game_id INTEGER PRIMARY KEY,
    ai_disclosure INTEGER NOT NULL,      -- 1=有披露块 0=已抓取确认无（避免重复抓取）
    ai_desc TEXT,                        -- 开发者披露原文（英文，开发者只提交一次）
    ai_third_party TEXT,                 -- 官方「连接第三方服务」行（含服务商名），无则 NULL
    ai_kinds TEXT,                       -- 推断：JSON ["live","pre"]；仅 ai_disclosure=1 时有
    fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_ai_disclosure_flag ON steam_ai_disclosure(ai_disclosure);

-- Steam 预发售时间表（Valve 搜索 filter=popularcomingsoon&sort_by=Released_DESC：有明确/季度日期的未发售游戏，按日期升序）
-- release_date: 能解析成具体日子的 ISO 日期（Dec 3, 2026 → 2026-12-03）；只有「2026」「Q1 2027」等模糊文案时为 NULL
-- release_text: Valve 原始文案（真值，不推断）
-- 每日全量重抓（~18 页 ×100 行），is_live=本次抓到的；上次有本次无 = 已发售/下架/改期，保留 last_seen 供排查
CREATE TABLE IF NOT EXISTS steam_upcoming (
    game_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    release_date TEXT,                   -- ISO YYYY-MM-DD 或 NULL（模糊日期）
    release_text TEXT NOT NULL,          -- Valve 原文：'Dec 3, 2026' / 'Q1 2027' / '2026' / 'Coming soon'
    first_seen TEXT,
    last_seen TEXT,
    is_live INTEGER NOT NULL DEFAULT 1,  -- 最近一次抓取仍在预发售列表
    rank_pop INTEGER                     -- 热度序排名（popularcomingsoon 默认序，越小越热；仅热度页抓到的有）
);
CREATE INDEX IF NOT EXISTS idx_upcoming_date ON steam_upcoming(release_date);
CREATE INDEX IF NOT EXISTS idx_upcoming_live ON steam_upcoming(is_live, release_date);
"""

# 老库迁移：幂等加列
def _migrate(con):
    cols = {r[1] for r in con.execute("PRAGMA table_info(games)").fetchall()}
    if "name_cn" not in cols:
        con.execute("ALTER TABLE games ADD COLUMN name_cn TEXT")
        log("迁移: games.name_cn 已加列")
    if "desc_cn" not in cols:
        con.execute("ALTER TABLE games ADD COLUMN desc_cn TEXT")
        log("迁移: games.desc_cn 已加列")
    con.commit()


def today():
    return datetime.now().strftime("%Y-%m-%d")


def log(msg):
    line = f"[{datetime.now().strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def http_get(url, timeout=25, retries=2):
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=UA)
        try:
            r = urllib.request.urlopen(req, timeout=timeout, context=CTX)
            return r.status, r.read()
        except urllib.error.HTTPError as e:
            body = None
            try:
                body = e.read()
            except Exception:
                pass
            if e.code in (429, 500, 502, 503) and attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            return e.code, body
        except Exception as e:
            last = e
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
    return -1, None


def http_json(url, timeout=25):
    status, body = http_get(url, timeout)
    if status == 200 and body:
        try:
            return json.loads(body)
        except Exception:
            if b"Too many connections" in body:
                raise RuntimeError("steamspy 连接数限制")  # 让上层重试
            return None
    return None


def ensure_db():
    con = sqlite3.connect(DB_PATH, timeout=600)  # WAL 写锁等待（enrich 长事务）
    con.execute("PRAGMA busy_timeout=600000")
    con.executescript(SCHEMA)
    con.commit()
    return con


def has_cjk(s):
    """是否含 CJK 字符（判定官方是否提供了真实中文名）"""
    return bool(s) and any('\u4e00' <= c <= '\u9fff' for c in s)


def clean_cn_name(s):
    """清洗官方中文名：去《》包装；不含 CJK 视为无中文名，返回 None"""
    if not has_cjk(s):
        return None
    s = s.strip()
    if s.startswith("《") and s.endswith("》"):
        s = s[1:-1].strip()
    return s or None


def split_genres(s):
    """SteamSpy 的 genre 是逗号分隔串，分隔符有时 ", " 有时 ","。直接 split(", ") 会留下
    带前导空格的项（如 " Indie"），导致 genres LIKE '%"Indie"%' 筛选漏掉该游戏。
    统一：两种分隔符都切、每项 strip、丢弃空项。"""
    if not s:
        return None
    out = [x.strip() for x in s.replace(", ", ",").split(",")]
    return [x for x in out if x] or None


def upsert_game(con, platform, game_id, name=None, name_cn=None, developer=None,
                publisher=None, genres=None, tags=None, release_date=None, meta=None,
                desc_cn=None):
    d = today()
    # 入口兜底：任何通道传入的 genres 项都 strip、去空（SteamSpy 兜底路径曾写入 " Indie" 导致筛选漏）
    if genres:
        genres = [str(x).strip() for x in genres if x and str(x).strip()] or None
    if meta:  # 键级合并：新值只补/覆盖自己的键，不整体清掉旧 meta
        old = con.execute(
            "SELECT meta_json FROM games WHERE platform=? AND game_id=?",
            (platform, game_id)).fetchone()
        if old and old[0]:
            try:
                om = json.loads(old[0])
                om.update(meta)
                meta = om
            except Exception:
                pass
    con.execute(
        """INSERT INTO games (platform, game_id, name, name_cn, developer, publisher, genres,
             tags, release_date, first_seen, last_seen, meta_json, desc_cn)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(platform, game_id) DO UPDATE SET
             name=COALESCE(excluded.name, games.name),
             name_cn=COALESCE(excluded.name_cn, games.name_cn),
             developer=COALESCE(excluded.developer, games.developer),
             publisher=COALESCE(excluded.publisher, games.publisher),
             genres=COALESCE(excluded.genres, games.genres),
             tags=COALESCE(excluded.tags, games.tags),
             release_date=COALESCE(excluded.release_date, games.release_date),
             meta_json=COALESCE(excluded.meta_json, games.meta_json),
             desc_cn=COALESCE(excluded.desc_cn, games.desc_cn),
             first_seen=COALESCE(games.first_seen, excluded.first_seen),
             last_seen=excluded.last_seen""",
        (platform, game_id, name, name_cn, developer, publisher,
         json.dumps(genres, ensure_ascii=False) if genres else None,
         json.dumps(tags, ensure_ascii=False) if tags else None,
         release_date, d, d,
         json.dumps(meta, ensure_ascii=False) if meta else None,
         desc_cn),
    )


def upsert_stat(con, date, platform, game_id, ccu=None, peak_in_game=None, rk=None,
                last_week_rank=None, reviews_total=None, reviews_delta_30d=None,
                avg_playtime_2w=None, avg_playtime_forever=None, owners=None,
                players=None, visits=None, favorites=None, extra=None):
    con.execute(
        """INSERT INTO daily_stats (date, platform, game_id, ccu, peak_in_game, rk,
             last_week_rank, reviews_total, reviews_delta_30d, avg_playtime_2w,
             avg_playtime_forever, owners, players, visits, favorites, extra_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(date, platform, game_id) DO UPDATE SET
             ccu=COALESCE(excluded.ccu, daily_stats.ccu),
             peak_in_game=COALESCE(excluded.peak_in_game, daily_stats.peak_in_game),
             rk=COALESCE(excluded.rk, daily_stats.rk),
             last_week_rank=COALESCE(excluded.last_week_rank, daily_stats.last_week_rank),
             reviews_total=COALESCE(excluded.reviews_total, daily_stats.reviews_total),
             reviews_delta_30d=COALESCE(excluded.reviews_delta_30d, daily_stats.reviews_delta_30d),
             avg_playtime_2w=COALESCE(excluded.avg_playtime_2w, daily_stats.avg_playtime_2w),
             avg_playtime_forever=COALESCE(excluded.avg_playtime_forever, daily_stats.avg_playtime_forever),
             owners=COALESCE(excluded.owners, daily_stats.owners),
             players=COALESCE(excluded.players, daily_stats.players),
             visits=COALESCE(excluded.visits, daily_stats.visits),
             favorites=COALESCE(excluded.favorites, daily_stats.favorites),
             extra_json=COALESCE(excluded.extra_json, daily_stats.extra_json)""",
        (date, platform, game_id, ccu, peak_in_game, rk, last_week_rank,
         reviews_total, reviews_delta_30d, avg_playtime_2w, avg_playtime_forever,
         owners, players, visits, favorites,
         json.dumps(extra, ensure_ascii=False) if extra else None),
    )


# ================================================================ Steam ====

def collect_steam(con, date):
    ranks = http_json(
        "https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/?mine=0")
    if not (ranks and ranks.get("response", {}).get("ranks")):
        log("steam charts FAIL — 跳过 steam")
        return
    ranks = ranks["response"]["ranks"]
    log(f"steam charts OK: {len(ranks)} games (Valve 官方最热榜)")

    spy_top = http_json("https://steamspy.com/api.php?request=top100in2weeks") or {}
    log(f"steamspy top100in2weeks OK: {len(spy_top)} games")

    # ---- SteamSpy appdetails（tags / playtime / owners），限速 1.1s
    wanted = [str(r["appid"]) for r in ranks]
    for aid in list(spy_top.keys()):
        if aid not in wanted and len(wanted) < 110:
            wanted.append(aid)
    spy_detail = {}
    for i, aid in enumerate(wanted):
        d = http_json(f"https://steamspy.com/api.php?request=appdetails&appid={aid}")
        if d and "tags" in d:
            spy_detail[aid] = d
        if i % 25 == 24:
            log(f"  steamspy detail {i + 1}/{len(wanted)} ...")
        time.sleep(1.1)
    log(f"steamspy details OK: {len(spy_detail)}/{len(wanted)}")

    # ---- Valve appdetails：top30 榜首游戏每日观测累计评论数（后续按历史差值算增速）
    #     + 为库里缺 release_date 的游戏补元数据
    cur = con.execute(
        "SELECT game_id FROM games WHERE platform='steam' AND release_date IS NOT NULL")
    known = {r[0] for r in cur.fetchall()}
    need_meta = [aid for aid in wanted if aid not in known][:40]
    fetch_list = list(dict.fromkeys([str(r["appid"]) for r in ranks[:30]] + need_meta))
    valve_meta = {}
    for aid in fetch_list:
        j = http_json(
            f"https://store.steampowered.com/api/appdetails?appids={aid}&cc=us&l=en")
        node = (j or {}).get(aid) or {}
        if node.get("success") and node.get("data"):
            valve_meta[aid] = node["data"]
        time.sleep(0.5)
    log(f"valve appdetails OK: {len(valve_meta)}/{len(fetch_list)} "
        f"(含 top30 评论数观测 + {len(need_meta)} 新游戏元数据)")

    # ---- Valve appdetails l=schinese：官方中文店名 + 中文简介
    #     只有含 CJK 的才算真实中文，其余保持 None（不猜测、不机翻）
    cur = con.execute(
        "SELECT game_id FROM games WHERE platform='steam' AND name_cn IS NOT NULL")
    have_cn = {r[0] for r in cur.fetchall()}
    cn_need = [aid for aid in wanted if aid not in have_cn]
    cn_names = {}
    desc_map = {}
    # 中文简介：对 top30 榜首游戏用完整 appdetails(无 filters)拿 short_description
    for aid in [str(r["appid"]) for r in ranks[:30]]:
        j = http_json(
            f"https://store.steampowered.com/api/appdetails?appids={aid}"
            f"&l=schinese&cc=cn")
        node = (j or {}).get(aid) or {}
        dat = node.get("data") or {}
        if dat.get("short_description") and has_cjk(dat["short_description"]):
            desc_map[aid] = dat["short_description"].strip()
        nm = clean_cn_name(dat.get("name", ""))
        if nm:
            cn_names[aid] = nm
        time.sleep(0.4)
    log(f"steam 中文简介 OK: {len(desc_map)} 条；中文店名(完整) {len(cn_names)}")
    for aid in cn_need:  # 其余缺名游戏：轻量 filters=basic 仅取名
        if aid in cn_names:
            continue
        j = http_json(
            f"https://store.steampowered.com/api/appdetails?appids={aid}"
            f"&l=schinese&filters=basic")
        node = (j or {}).get(aid) or {}
        cn = clean_cn_name((node.get("data") or {}).get("name", ""))
        if cn:
            cn_names[aid] = cn
        time.sleep(0.4)
    log(f"steam 中文名 OK: {len(cn_names)}/{len(cn_need)} 含 CJK 的官方中文名")

    # ---- 写库
    for r in ranks:
        aid = str(r["appid"])
        sd = spy_detail.get(aid) or spy_top.get(aid) or {}
        vm = valve_meta.get(aid) or {}
        upsert_game(
            con, "steam", aid,
            name=vm.get("name") or sd.get("name"),
            name_cn=cn_names.get(aid),
            desc_cn=desc_map.get(aid),
            developer=sd.get("developer"),
            publisher=sd.get("publisher"),
            genres=vm.get("genres") and [g["description"] for g in vm["genres"]] or
                   split_genres(sd.get("genre")),
            tags=sd.get("tags"),
            release_date=(vm.get("release_date") or {}).get("date"),
            meta={
                **({"price_usd": vm["price_overview"]["final"] / 100}
                   if vm.get("price_overview") else
                   ({"price_usd": 0} if vm.get("is_free") else {})),
                **({"userscore": sd["userscore"], "positive": sd["positive"],
                    "negative": sd["negative"]}
                   if sd.get("userscore") is not None else {}),
            },
        )
        upsert_stat(
            con, date, "steam", aid,
            peak_in_game=r.get("peak_in_game"),
            rk=r.get("rank"),
            last_week_rank=r.get("last_week_rank"),
            ccu=sd.get("ccu"),
            avg_playtime_2w=sd.get("average_2weeks"),
            avg_playtime_forever=sd.get("average_forever"),
            owners=sd.get("owners"),
            reviews_total=(vm.get("recommendations") or {}).get("total"),
        )
    # spy top100 里不在官方榜的也记录（近两周热度观测）
    chart_ids = {str(r["appid"]) for r in ranks}
    for aid, row in spy_top.items():
        if aid in chart_ids:
            continue
        sd = spy_detail.get(aid) or {}
        vm = valve_meta.get(aid) or {}
        upsert_game(
            con, "steam", aid, name=row.get("name") or sd.get("name"),
            name_cn=cn_names.get(aid),
            developer=sd.get("developer") or row.get("developer"),
            genres=split_genres(sd.get("genre")),
            tags=sd.get("tags"),
            release_date=(vm.get("release_date") or {}).get("date"),
        )
        upsert_stat(
            con, date, "steam", aid,
            ccu=row.get("ccu"),
            avg_playtime_2w=row.get("average_2weeks"),
            avg_playtime_forever=row.get("average_forever"),
            owners=row.get("owners"),
        )
    con.commit()
    log(f"steam 写入完成: 官方榜 {len(ranks)} + spy 独有 "
        f"{max(0, len(spy_top) - len(chart_ids & set(spy_top)))} 行")


def enrich_steam(con, max_games=3000, date=None):
    """滚动富化（活跃优先 + 每日限额）：
    为库内 steam 游戏补 Valve appdetails 元数据（价格/好评率/发行日/
    类型/中文店名/中文简介）。
    87K 全量逐款富化需 ~40h API 时间，不可一次跑完——
    P0 当日活跃游戏优先，P1 冷门按入库序（≈拥有量降序）滚动，每日限额。
    幂等：发行日+类型+价格已齐的跳过。userscore 已有的不再打 SteamSpy。"""
    date = date or today()
    try:
        act = {r[0] for r in con.execute(
            "SELECT game_id FROM daily_stats WHERE platform='steam' AND date=?",
            (date,))}
    except Exception:
        act = set()
    rows = con.execute(
        "SELECT game_id, name, release_date, genres, meta_json FROM games "
        "WHERE platform='steam' ORDER BY rowid").fetchall()
    todo = []
    for aid, name, rel, genres, mj in rows:
        m = json.loads(mj or '{}')
        if rel and genres and m.get("price_usd") is not None:
            continue  # 关键字段已齐
        todo.append((aid, name, rel, genres, m))
    act_todo = [t for t in todo if t[0] in act]
    cold_todo = [t for t in todo if t[0] not in act]
    todo = (act_todo + cold_todo)[:max_games]
    log(f"steam enrich: 待补 {len(act_todo)} 活跃 + {len(cold_todo)} 冷门，"
        f"本轮限额 {max_games} 款")
    done = 0
    for aid, name, rel, genres, m in todo:
        # 英文完整版：价格/发行日/类型/评论数
        j = http_json(
            f"https://store.steampowered.com/api/appdetails?appids={aid}&cc=us&l=en")
        node = (j or {}).get(aid) or {}
        dat = node.get("data") or {}
        meta = {}
        if dat:
            if (dat.get("price_overview") or {}).get("final") is not None:
                meta["price_usd"] = dat["price_overview"]["final"] / 100
                meta["price_src"] = "valve"
            elif dat.get("is_free"):
                meta["price_usd"] = 0
                meta["price_src"] = "valve"  # F2P 官方标记（无 price_overview 的免费游戏）
            if (dat.get("recommendations") or {}).get("total") is not None:
                meta["reviews_total_store"] = dat["recommendations"]["total"]
        cn = None
        if dat:
            # 中文版同游戏再拉一次（官方中文店名+简介）
            jc = http_json(
                f"https://store.steampowered.com/api/appdetails?appids={aid}"
                f"&l=schinese&cc=cn")
            datc = ((jc or {}).get(aid) or {}).get("data") or {}
            nm = clean_cn_name(datc.get("name", ""))
            if nm:
                cn = nm
            if datc.get("short_description") and has_cjk(datc["short_description"]):
                con.execute(
                    "UPDATE games SET desc_cn=? WHERE platform='steam' AND game_id=?",
                    (datc["short_description"].strip(), aid))
        # SteamSpy 口碑数——仅缺 userscore 时才打（省 1 次请求+限速）
        if m.get("userscore") is None:
            spy = http_json(f"https://steamspy.com/api.php?request=appdetails&appid={aid}")
            if spy and spy.get("userscore"):
                meta["userscore"] = spy["userscore"]
                meta["positive"] = spy["positive"]
                meta["negative"] = spy["negative"]
        # 发行日/类型从英文版取
        rel_v = ((dat.get("release_date") or {}).get("date")) or rel
        gen_v = [g["description"] for g in (dat.get("genres") or [])] or None
        if meta or rel_v != rel or gen_v:
            con.execute(
                """UPDATE games SET release_date=?, genres=?, meta_json=?
                   WHERE platform='steam' AND game_id=?""",
                (rel_v,
                 json.dumps(gen_v, ensure_ascii=False) if gen_v else genres,
                 json.dumps({**m, **meta}, ensure_ascii=False),
                 aid))
        if cn:
            con.execute(
                "UPDATE games SET name_cn=? WHERE platform='steam' AND game_id=? "
                "AND (name_cn IS NULL OR name_cn='')",
                (cn, aid))
        done += 1
        if done % 20 == 0:
            log(f"  enrich {done}/{len(todo)} ...")
            con.commit()
        time.sleep(0.4)
    con.commit()
    log(f"steam enrich 完成: 本轮 {done} 款")


def collect_steam_universe(con, date=None):
    """Steam 全量游戏宇宙（用户要求：深研覆盖所有游戏，不只热门）。
    SteamSpy /all 全量清单 87 页 × 1000 款（按拥有量降序）：
    - games 表：全量 upsert（名称/厂商/价格/评分/拥有量区间等直接观测）
    - daily_stats：只写有活跃信号（ccu>0 或 avg_2w>0）的当日观测行
    - 空名游戏跳过（多为下架，不造名）
    每日重刷 ≈ 87 × 1.1s ≈ 2 分钟，字段滚动更新到最新观测。"""
    date = date or today()
    added = 0
    stats = 0
    skipped = 0
    failed_pages = []
    for page in range(0, 90):
        d = None
        for attempt in range(6):  # Too many connections 需长退避
            try:
                d = http_json(
                    f"https://steamspy.com/api.php?request=all&page={page}")
                break
            except Exception as ex:
                wait = min(5 * (attempt + 1), 30)
                if attempt < 5:
                    time.sleep(wait)
                else:
                    log(f"  universe p{page} 6次重试全失败 → 记入回补队列")
                    failed_pages.append(page)
        if not d:
            continue  # 失败页跳过，最后统一回补
        for aid, e in d.items():
            aid = str(aid)
            name = (e.get("name") or "").strip()
            if not name:
                skipped += 1
                continue
            price = e.get("price")
            meta = {
                "price_usd": int(price) / 100 if price not in (None, "") else None,
                "initialprice_usd": int(e.get("initialprice") or 0) / 100 or None,
                "discount": e.get("discount") or None,
                "userscore": e.get("userscore"),
                "positive": e.get("positive"),
                "negative": e.get("negative"),
                "score_rank": e.get("score_rank") or None,
                "median_2w": e.get("median_2weeks"),
                "median_forever": e.get("median_forever"),
            }
            meta = {k: v for k, v in meta.items() if v is not None}
            upsert_game(con, "steam", aid, name=name,
                        developer=e.get("developer") or None,
                        publisher=e.get("publisher") or None,
                        meta=meta)
            added += 1
            ccu = e.get("ccu") or 0
            a2w = e.get("average_2weeks") or 0
            if ccu > 0 or a2w > 0:
                reviews = (e.get("positive") or 0) + (e.get("negative") or 0)
                upsert_stat(con, date, "steam", aid,
                            ccu=ccu or None,
                            avg_playtime_2w=e.get("average_2weeks") or None,
                            avg_playtime_forever=e.get("average_forever") or None,
                            owners=e.get("owners"),
                            reviews_total=reviews or None)
                stats += 1
        if page % 10 == 0:
            con.commit()
            log(f"  universe p{page}: 累计 {added} 款, 活跃 {stats}")
        time.sleep(1.1)
    # 失败页回补（再给 3 轮机会，间歇性 DB 过载通常几十秒后恢复）
    for rnd in range(1, 4):
        if not failed_pages:
            break
        time.sleep(30)
        still = []
        for page in failed_pages:
            try:
                d = http_json(
                    f"https://steamspy.com/api.php?request=all&page={page}")
            except Exception:
                still.append(page)
                continue
            if not d:
                still.append(page)
                continue
            for aid, e in d.items():
                aid = str(aid)
                name = (e.get("name") or "").strip()
                if not name:
                    continue
                meta = _universe_meta(e)
                upsert_game(con, "steam", aid, name=name,
                            developer=e.get("developer") or None,
                            publisher=e.get("publisher") or None,
                            meta=meta)
                added += 1
                if (e.get("ccu") or 0) > 0 or (e.get("average_2weeks") or 0) > 0:
                    reviews = (e.get("positive") or 0) + (e.get("negative") or 0)
                    upsert_stat(con, date, "steam", aid,
                                ccu=e.get("ccu") or None,
                                avg_playtime_2w=e.get("average_2weeks") or None,
                                avg_playtime_forever=e.get("average_forever") or None,
                                owners=e.get("owners"),
                                reviews_total=reviews or None)
                    stats += 1
            time.sleep(2)
        failed_pages = still
        log(f"  universe 回补第{rnd}轮: 剩余失败页 {failed_pages}")
    con.commit()
    log(f"steam universe 完成: 全量 {added} 行(空名跳过 {skipped}), "
        f"活跃快照 {stats} 行, 未恢复页 {failed_pages}")


def _universe_meta(e):
    price = e.get("price")
    meta = {
        "price_usd": int(price) / 100 if price not in (None, "") else None,
        "initialprice_usd": int(e.get("initialprice") or 0) / 100 or None,
        "discount": e.get("discount") or None,
        # /all 端点 userscore 对部分游戏恒返 0（Dota2 等明显脏值），
        # 0 不入库——好评率以 appdetails 富化的真实观测为准
        "userscore": e.get("userscore") or None,
        "positive": e.get("positive"),
        "negative": e.get("negative"),
        "score_rank": e.get("score_rank") or None,
        "median_2w": e.get("median_2weeks"),
        "median_forever": e.get("median_forever"),
    }
    return {k: v for k, v in meta.items() if v is not None}


# =============================================================== Roblox ====

SORT_KEYS = {
    "Top Trending": "trending",
    "Up-and-Coming": "upcoming",
    "Top Playing Now": "playing",
    "Top Revisited": "revisited",
}


def collect_roblox(con, date):
    j = http_json(
        "https://apis.roblox.com/explore-api/v1/get-sorts?sessionId=hermes&pageType=home")
    if not (j and j.get("sorts")):
        log("roblox sorts FAIL — 跳过 roblox")
        return
    # 汇总每个 universeId 的榜单位置
    places = {}   # uid -> {sortKey: rank}
    info = {}     # uid -> {name, playerCount, totalUpVotes, genreL1}
    for s in j["sorts"]:
        key = SORT_KEYS.get(s.get("sortDisplayName", ""))
        games = s.get("games") or []
        if not key or not games:
            continue
        for pos, g in enumerate(games, 1):
            uid = str(g.get("universeId") or "")
            if not uid:
                continue
            places.setdefault(uid, {})[key] = pos
            if uid not in info:
                info[uid] = {
                    "name": g.get("name"),
                    "playerCount": g.get("playerCount"),
                    "totalUpVotes": g.get("totalUpVotes"),
                    "totalDownVotes": g.get("totalDownVotes"),
                    "rootPlaceId": g.get("rootPlaceId"),
                    "genreL1": g.get("genreL1"),
                }
    log(f"roblox sorts OK: {len(info)} games "
        f"({', '.join(sorted({k for v in places.values() for k in v}))})")

    # ---- games.roblox.com 批量详情（接口上限 50/批）
    uids = list(info.keys())
    detail = {}
    for i in range(0, len(uids), 50):
        batch = ",".join(uids[i:i + 50])
        d = http_json(f"https://games.roblox.com/v1/games?universeIds={batch}")
        for g in (d or {}).get("data") or []:
            detail[str(g["id"])] = g
        time.sleep(0.5)
    log(f"roblox games detail OK: {len(detail)}/{len(uids)}")

    # ---- 图标
    icons = {}
    for i in range(0, len(uids), 100):
        batch = ",".join(uids[i:i + 100])
        d = http_json(
            "https://thumbnails.roblox.com/v1/games/icons?universeIds="
            f"{batch}&size=256x256&format=Png&isCircular=false")
        for t in (d or {}).get("data") or []:
            if t.get("state") == "Completed" and t.get("imageUrl"):
                icons[str(t["targetId"])] = t["imageUrl"]
        time.sleep(0.5)
    log(f"roblox icons OK: {len(icons)}")

    for uid in uids:
        g = detail.get(uid) or {}
        o = info[uid]
        upsert_game(
            con, "roblox", uid,
            name=g.get("name") or o["name"],
            developer=(g.get("creator") or {}).get("name"),
            genres=[o["genreL1"]] if o.get("genreL1") else
                   ([g["genre"]] if g.get("genre") else None),
            release_date=g.get("created"),
            meta={
                **({"icon": icons[uid]} if uid in icons else {}),
                **({"upVotes": o["totalUpVotes"]} if o["totalUpVotes"] is not None else {}),
                **({"downVotes": o["totalDownVotes"]} if o.get("totalDownVotes") is not None else {}),
                **({"rootPlaceId": o["rootPlaceId"]} if o.get("rootPlaceId") else {}),
                **({"maxPlayers": g["maxPlayers"]} if g.get("maxPlayers") else {}),
            },
        )
        upsert_stat(
            con, date, "roblox", uid,
            players=g.get("playing") or o["playerCount"],
            visits=g.get("visits"),
            favorites=g.get("favoritedCount"),
            extra={"sorts": places[uid], "playerCountInSort": o["playerCount"]},
        )
    con.commit()
    log(f"roblox 写入完成: {len(uids)} 行")


# ================================================================ Epic =====

def collect_epic(con, date):
    j = http_json(
        "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
        "?locale=en-US&countryCode=US&allowCountries=US")
    elements = ((j or {}).get("data") or {}).get("Catalog", {}).get(
        "searchStore", {}).get("elements") or []
    if not elements:
        log("epic freeGames FAIL — 跳过 epic")
        return
    # ---- Epic 官方 zh-CN 目录：真实中文标题（无 CJK 则无中文名）
    jcn = http_json(
        "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
        "?locale=zh-CN&countryCode=US&allowCountries=US")
    cn_map = {}
    for el in ((jcn or {}).get("data") or {}).get("Catalog", {}).get(
            "searchStore", {}).get("elements") or []:
        if el.get("id"):
            cn = clean_cn_name(el.get("title") or "")
            if cn:
                cn_map[el["id"]] = cn
    log(f"epic 中文名 OK: {len(cn_map)}/{len(elements)} 含 CJK 的官方中文名")
    # ---- Epic 官方 zh-CN 目录同步取中文简介（同一响应的 description 字段）
    desc_map = {}
    for el in ((jcn or {}).get("data") or {}).get("Catalog", {}).get(
            "searchStore", {}).get("elements") or []:
        d = (el.get("description") or "").strip()
        if el.get("id") and d and has_cjk(d):
            desc_map[el["id"]] = d
    log(f"epic 中文简介 OK: {len(desc_map)} 条")
    n = 0
    for e in elements:
        gid = e.get("id")
        if not gid:
            continue
        promos = e.get("promotions") or {}
        cur = (promos.get("promotionalOffers") or [])
        upc = (promos.get("upcomingPromotionalOffers") or [])
        img = None
        for k in e.get("keyImages") or []:
            if k.get("type") in ("DieselGameBox", "OfferImageWide") and k.get("url"):
                img = k["url"]
                break
        price = ((e.get("price") or {}).get("totalPrice") or {})
        # 商店页 slug：优先 productSlug，空则用 catalogNs.mappings(productHome)
        slug = e.get("productSlug")
        if not slug:
            for mp in ((e.get("catalogNs") or {}).get("mappings") or []):
                if mp.get("pageType") == "productHome" and mp.get("pageSlug"):
                    slug = mp["pageSlug"]
                    break
        upsert_game(
            con, "epic", gid,
            name=e.get("title"),
            name_cn=cn_map.get(gid),
            desc_cn=desc_map.get(gid),
            developer=((e.get("seller") or {}).get("name")),
            meta={
                **({"icon": img} if img else {}),
                "productSlug": slug,
                "originalPrice_usd": price.get("originalPrice") / 100
                if price.get("originalPrice") is not None else None,
            },
        )
        upsert_stat(
            con, date, "epic", gid,
            extra={
                "freeNow": bool(cur),
                "freeUpcoming": bool(upc),
                "promoDetail": (cur[:1] + upc[:1]),
            },
        )
        n += 1
    con.commit()
    log(f"epic 写入完成: {n} 行 (freeNow="
        f"{sum(1 for e in elements if (e.get('promotions') or {}).get('promotionalOffers'))})")


# ================================================================ main =====

TT_XUA = ("V=1&PN=WebAppIntl2&LANG=en_US&VN_CODE=116&LOC=CN&PLT=PC&DS=Android"
          "&UID=c4334cf3-124b-471f-8ea2-126d93d2e229&VN=0.1.0&OS=Linux&OSV=x86_64&DT=PC")


def collect_taptap(con, date):
    """TapTap 国际版（taptap.io 官方，数据中心 IP 可达；中文版 taptap.cn 被封无法访问）。
    通道1: webapiv2/i/library/v1/list 榜单（X-UA 为 query 参数，分页 9/页）
    通道2: /app/{id} SSR 页 ld+json（评分/评分人数/中文简介不适用——内容全英文，无 CJK 只留空）
    """
    import urllib.parse
    import re as _re

    def http_html(url):
        req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]})
        with urllib.request.urlopen(req, timeout=20, context=CTX) as r:
            return r.read().decode("utf-8", "ignore")

    apps = []       # 榜单顺序 [{id, title, icon, devs, tags}]
    from0 = 0
    for _ in range(6):   # 最多 6 页 ≈ 54 款
        u = ("https://www.taptap.io/webapiv2/i/library/v1/list"
             f"?from={from0}&limit=9&platform=android&show=9&show_type=1"
             "&X-UA=" + urllib.parse.quote(TT_XUA, safe=""))
        j = http_json(u)
        lst = ((j or {}).get("data") or {}).get("list") or []
        if not lst:
            break
        for it in lst:
            a = it.get("app") or {}
            if not a.get("id"):
                continue
            apps.append({
                "id": str(a["id"]),
                "title": a.get("title"),
                "icon": ((a.get("icon") or {}).get("url")),
                "devs": [d.get("name") for d in (a.get("developers") or []) if d.get("name")],
                "tags": [t.get("value") for t in (a.get("tags") or []) if t.get("value")],
            })
        if len(lst) < 9:
            break
        from0 += 9
        time.sleep(0.5)
    log(f"taptap 榜单 OK: {len(apps)} 款")
    if not apps:
        return

    # 通道2: SSR ld+json 详情（评分/评分人数/简介/发布日期）— 只对 top20 拉详情
    details = {}
    for a in apps[:20]:
        try:
            html = http_html(f"https://www.taptap.io/app/{a['id']}")
            for m in _re.finditer(
                    r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, _re.S):
                try:
                    j = json.loads(m.group(1))
                except Exception:
                    continue
                if j.get("@type") != "MobileApplication":
                    continue
                rating = j.get("aggregateRating") or {}
                details[a["id"]] = {
                    "score": rating.get("ratingValue"),
                    "rating_count": rating.get("ratingCount"),
                    "desc_en": (j.get("description") or "").strip()[:600] or None,
                    "released": (j.get("datePublished") or "")[:10] or None,
                    "os": j.get("operatingSystem"),
                }
                break
        except Exception as e:
            log(f"taptap detail {a['id']} FAIL: {type(e).__name__}")
        time.sleep(0.6)
    log(f"taptap 详情 OK: {len(details)}/{min(20, len(apps))}")

    n = 0
    for i, a in enumerate(apps):
        det = details.get(a["id"]) or {}
        upsert_game(
            con, "taptap", a["id"],
            name=a["title"],
            developer="、".join(a["devs"]) if a["devs"] else None,
            genres=a["tags"] or None,
            release_date=det.get("released"),
            desc_cn=None,   # 国际版无中文内容，按铁律留空（cn 版被封锁）
            meta={
                "icon": a["icon"],
                "score": det.get("score"),
                "rating_count": det.get("rating_count"),
                "desc_en": det.get("desc_en"),
                "os": det.get("os"),
                "tt_url": f"https://www.taptap.io/app/{a['id']}",
            },
        )
        upsert_stat(
            con, date, "taptap", a["id"],
            rk=i + 1,
            extra={"score": det.get("score"), "rating_count": det.get("rating_count")},
        )
        n += 1
    con.commit()
    log(f"taptap 写入完成: {n} 行")


# ================================================================ 洞察 =====
# 热门/冷门原因分析信号源（全部官方/权威 API 直接观测）：
# 1. Valve ISteamNews: 官方更新节奏（标题+日期）→ "更新驱动" 证据
# 2. HN Algolia: 全网技术社区提及 → "全网注意力" 证据
# 3. 评论趋势: reviews_total 历史差值 → "评论加速" 证据（appreviews 端点
#    对本服务器 IP 返商店首页 HTML，判死刑；改用累计值日差——仍是真实观测）
# 归因规则不做臆测：每条结论都带证据链（数值+来源+口径）。


def collect_insights(con, date=None, max_games=120):
    """每日洞察采集：当日活跃 Top N 游戏（按 CCU）的三路信号。
    存 games.meta_json.insights 键（键级合并保护其他富化字段）。"""
    date = date or today()
    rows = con.execute(
        """SELECT s.game_id, g.name FROM daily_stats s
           JOIN games g ON g.platform=s.platform AND g.game_id=s.game_id
           WHERE s.platform='steam' AND s.date=?
           ORDER BY (s.ccu + COALESCE(s.peak_in_game,0)) DESC LIMIT ?""",
        (date, max_games)).fetchall()
    log(f"insights: 采集 {len(rows)} 款 Top 活跃游戏的三路信号")
    for i, (aid, name) in enumerate(rows):
        ins = {}
        # 1) 官方更新节奏（Valve ISteamNews，无墙）
        try:
            j = http_json(
                "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/"
                f"?appid={aid}&count=10&maxlength=0")
            items = ((j or {}).get("appnews") or {}).get("newsitems") or []
            if items:
                latest = items[0]
                age_days = max(0, (time.time() - latest["date"]) / 86400)
                ins["news"] = {
                    "count_10": len(items),
                    "latest_title": latest["title"][:80],
                    "latest_age_days": round(age_days, 1),
                    "recent_30d": sum(
                        1 for it in items if time.time() - it["date"] < 30*86400),
                }
        except Exception:
            pass
        # 2) HN 提及（全网注意力）
        try:
            import urllib.parse as _up
            q = _up.quote(name.split(":")[0].strip()[:40])
            j = http_json(
                f"https://hn.algolia.com/api/v1/search?query={q}"
                f"&tags=story&hitsPerPage=30")
            hits = (j or {}).get("hits") or []
            if hits:
                m30 = sum(1 for h in hits if h.get("created_at_i", 0) > time.time() - 30*86400)
                ins["hn"] = {
                    "total": j.get("nbHits") or len(hits),
                    "recent_30d": m30,
                    "top_points": max((h.get("points") or 0) for h in hits),
                    "top_title": max(
                        hits, key=lambda h: h.get("points") or 0
                    ).get("title", "")[:80],
                }
        except Exception:
            pass
        # 3) 评论趋势（累计值日差——今日首次记录基线，明日起有速度）
        try:
            r = con.execute(
                "SELECT reviews_total FROM daily_stats WHERE platform='steam' "
                "AND game_id=? AND date < ? ORDER BY date DESC LIMIT 1",
                (aid, date)).fetchone()
            cur = con.execute(
                "SELECT reviews_total FROM daily_stats WHERE platform='steam' "
                "AND game_id=? AND date=?", (aid, date)).fetchone()
            if r and r[0] and cur and cur[0]:
                delta = (cur[0] or 0) - (r[0] or 0)
                ins["reviews_velocity"] = {
                    "yesterday": r[0], "today": cur[0],
                    "delta": delta,
                }
        except Exception:
            pass
        if ins:
            mj = con.execute(
                "SELECT meta_json FROM games WHERE platform='steam' AND game_id=?",
                (aid,)).fetchone()
            m = json.loads(mj[0] or "{}") if mj else {}
            m["insights"] = {**(m.get("insights") or {}), **ins,
                             "updated": date}
            con.execute(
                "UPDATE games SET meta_json=? WHERE platform='steam' AND game_id=?",
                (json.dumps(m, ensure_ascii=False), aid))
        if (i + 1) % 20 == 0:
            con.commit()
            log(f"  insights {i+1}/{len(rows)}")
        time.sleep(0.3)
    con.commit()
    log(f"insights 完成: {len(rows)} 款已采集")


def collect_new_releases(con, date, days=10, max_pages=30):
    """Steam 每日新发售追踪（官方搜索接口 sort_by=Released_DESC）。
    只入库真实观测：appid+名称+官方发售日字符串；含当日新游戏时顺带
    l=schinese 中文名探测（可失败，不影响入库）。幂等。
    返回 (新增数, 入库总数)。"""
    import urllib.request
    UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    def _fetch(start):
        url = ("https://store.steampowered.com/search/results/?query"
               f"&start={start}&count=50&sort_by=Released_DESC&infinite=1"
               "&cc=us&l=en&category1=998")
        req = urllib.request.Request(url, headers=UA)
        j = json.loads(urllib.request.urlopen(req, timeout=20).read())
        html = j.get("results_html", "")
        items = []
        # ⚠️ 2026-12-02 修复 appid 错位 bug：旧法 split('search_result_row') 使每块的开头是 class="...search_result_row..."
        # 而该 <a> 锚的 data-ds-appid/href 落在「上一块」的尾部 → 每款游戏拿到的是「下一款」的 appid（名称/日期正确，
        # 但 appid/价格/类型/开发商全错，富化后整个商店页对不上）。正确法：按 <a 锚拆分，appid 从 href 或锚属性取，
        # 且必须与胶囊图 appid 一致才可信。
        for a in re.findall(r'<a\b[^>]*\bsearch_result_row\b[^>]*>.*?</a>', html, re.S):
            m_href = re.search(r'href="[^"]*/(?:app|bundle|package)/(\d+)/', a)
            m_ds = re.search(r'data-ds-appid="(\d+)', a)
            m_cap = re.search(r'/store_item_assets/steam/apps/(\d+)/', a)
            aid = (m_ds or m_href)
            if not aid: continue
            aid = aid.group(1)
            cap = m_cap.group(1) if m_cap else None
            # 自检：胶囊图 appid 必须等于 data-ds-appid（不一致=包体/拆分错位，丢弃不写）
            if cap and cap != aid: continue
            m_name = re.search(r'class="title">\s*([^<]+)', a)
            m_date = re.search(r'responsive_secondrow">\s*([A-Z][a-z]{2} \d{1,2}, \d{4})', a)
            coming = 'Coming soon' in a
            items.append((aid, (m_name.group(1) if m_name else '').strip(),
                          m_date.group(1) if m_date else None, coming))
        return items

    import datetime as _dt
    cutoff = _dt.date.today() - _dt.timedelta(days=days)
    added, seen = 0, 0
    for page in range(max_pages):
        try:
            items = _fetch(page * 50)
        except Exception as e:
            log(f"new_releases page {page} fail: {e}")
            break
        if not items:
            break
        stop = False
        for aid, name, rdate, coming in items:
            if coming or not rdate:
                continue  # 未发售跳过
            try:
                d = _dt.datetime.strptime(rdate, "%b %d, %Y").date()
            except ValueError:
                continue
            if d < cutoff:
                stop = True
                break
            seen += 1
            exists = con.execute(
                "SELECT 1 FROM games WHERE platform='steam' AND game_id=?",
                (aid,)).fetchone()
            if exists:
                continue
            con.execute(
                "INSERT OR IGNORE INTO games (platform, game_id, name, release_date) "
                "VALUES ('steam',?,?,?)", (aid, name, rdate))
            added += 1
        if stop:
            break
        time.sleep(1.2)
    con.commit()
    log(f"new_releases: 窗口 {days}d 新增 {added} 款（扫描 {seen} 款已发售）")
    return added, seen


def collect_valve_daily(con, date, backfill_days=0, max_pages=40):
    """Valve 官方逐日新发售计数 → valve_daily_counts（历年同期对比的唯一口径）。
    与 collect_new_releases 共用搜索接口，但只做「按日计数」不入 games 表。
    backfill_days=0 → 每日增量：从最新翻到已有完整记录的第一天为止；
    backfill_days=N → 一次性回填最近 N 天（用于补齐历史，可断点续跑）。
    429 自动退避；每 10 页 commit 一次。"""
    import urllib.request, datetime as _dt
    UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    MON = {m: i + 1 for i, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}

    def _parse(rd):
        m = re.match(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", rd or "")
        return _dt.date(int(m.group(3)), MON[m.group(1)], int(m.group(2))) if m else None

    # 起点（floor）：每日增量 → 库内最近的 complete=1 日期（只需补它之后的空缺）；
    # 回填模式 → 今天 - backfill_days。翻页越过 floor 即停。
    if backfill_days:
        floor = _dt.date.today() - _dt.timedelta(days=backfill_days)
    else:
        row = con.execute("SELECT MAX(date) FROM valve_daily_counts WHERE complete=1 AND date < date('now','-1 day')").fetchone()
        floor = _dt.date.fromisoformat(row[0]) if row and row[0] else _dt.date.today() - _dt.timedelta(days=7)
        # 最多回看 20 天，避免库内长期空缺时每日任务翻太多页
        hard_floor = _dt.date.today() - _dt.timedelta(days=20)
        if floor < hard_floor: floor = hard_floor
    counts, oldest, stopped_by_floor = {}, None, False
    for page in range(max_pages):
        j = None
        for attempt in range(6):
            try:
                url = ("https://store.steampowered.com/search/results/?query"
                       f"&start={page * 100}&count=100&sort_by=Released_DESC&infinite=1&cc=us&l=en&category1=998")
                j = json.loads(urllib.request.urlopen(
                    urllib.request.Request(url, headers=UA), timeout=25).read())
                break
            except Exception as e:
                if "429" in str(e) or "timeout" in str(e).lower():
                    time.sleep(5 * (attempt + 1)); continue
                log(f"valve_daily page {page} fail: {e}"); break
        if j is None: break
        html = j.get("results_html", "")
        if not html: break
        n = 0
        for blk in html.split("search_result_row"):
            if "Coming soon" in blk: continue
            m = re.search(r'responsive_secondrow">\s*([A-Z][a-z]{2} \d{1,2}, \d{4})', blk)
            d = _parse(m.group(1)) if m else None
            if not d: continue
            counts[d] = counts.get(d, 0) + 1; n += 1
        if n == 0: break
        oldest = min(counts)
        if oldest < floor:                 # 已越过目标 → 最旧那天完整（翻页穿过了它），可停
            stopped_by_floor = True; break
        time.sleep(1.1)
    if not counts:
        log("valve_daily: 无数据"); return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    written = 0
    for d, c in counts.items():
        # 规则：翻页「越过」了某天（之后还看到更早的日期）→ 该天计数完整；
        # 停在最旧那天且未越过（页数用尽/被截断）→ complete=0，下次补。
        complete = 1 if (d != oldest or stopped_by_floor) else 0
        # 今天/昨天可能还在增加（时区/延迟上架），也标 0，由每日任务刷新
        if d >= _dt.date.today() - _dt.timedelta(days=1): complete = 0
        con.execute("INSERT INTO valve_daily_counts (date,count,complete,pages_scanned,fetched_at) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(date) DO UPDATE SET count=excluded.count, complete=excluded.complete, "
                    "pages_scanned=excluded.pages_scanned, fetched_at=excluded.fetched_at "
                    "WHERE excluded.complete>=valve_daily_counts.complete",
                    (d.isoformat(), c, complete, max_pages, now))
        written += 1
    con.commit()
    log(f"valve_daily: 写入 {written} 天（{min(counts)} ~ {max(counts)}），floor={floor}")
    return written


def collect_steam_ai_disclosure(con, date, days=14, max_games=600):
    """Steam 官方 AI 生成内容披露 → steam_ai_disclosure。
    源：商店页 #game_area_content_descriptors（Valve 2024-01 起对所有新上架强制；老游戏若后来补充也会有）。
    只抓「未抓取过」的近期发售游戏（默认 14 天内，上限 max_games），幂等。
    用商店页 HTML 而非 appdetails：后者被富化任务长期占配额(429)，商店页未限速且字段更全（含第三方服务行）。
    真实观测：ai_disclosure / ai_desc / ai_third_party 为官方内容；ai_kinds 为文本推断，单独存放。"""
    import urllib.request as _u, gzip as _gz, re as _re
    UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
          "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip", "Cookie": "birthtime=0; wants_mature_content=1"}
    MON = {m: i + 1 for i, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
    today_ = datetime.now().date()
    cutoff = today_ - timedelta(days=days)
    have = {str(r[0]) for r in con.execute("SELECT game_id FROM steam_ai_disclosure")}
    todo = []
    seen = set()
    for (gid, rd) in con.execute(
            "SELECT game_id, release_date FROM games WHERE platform='steam' AND release_date IS NOT NULL "
            "AND release_date NOT LIKE 'To be%' AND release_date NOT LIKE 'soon%' AND release_date NOT LIKE '%2027%' AND release_date NOT LIKE '%2028%' AND release_date NOT LIKE '%2029%'"):
        m = _re.match(r"([A-Z][a-z]{2}) (\d{1,2}),? (\d{4})", rd or "")
        if not m: continue
        try:
            dd = datetime(int(m.group(3)), MON[m.group(1)], int(m.group(2))).date()
        except ValueError:
            continue
        if dd < cutoff or dd > today_: continue
        if gid in have or gid in seen: continue
        seen.add(gid); todo.append((gid, dd))
    todo.sort(key=lambda x: -x[1].toordinal())   # 最新发售优先
    todo = todo[:max_games]
    if not todo:
        log("ai_disclosure: 无待抓游戏"); return 0
    log(f"ai_disclosure: 待抓 {len(todo)} 款（近 {days} 天，未抓过）")

    def fetch(gid):
        for attempt in range(3):
            try:
                r = _u.urlopen(_u.Request(f"https://store.steampowered.com/app/{gid}/?l=english&cc=us", headers=UA), timeout=25)
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip": b = _gz.decompress(b)
                return b.decode("utf-8", "replace"), r.status
            except Exception as e:
                if "429" in str(e): time.sleep(8 * (attempt + 1)); continue
                return None, str(e)[:40]
        return None, "429x3"

    def parse(h):
        # ⚠️ game_area_content_descriptors 容器同时承载「Mature Content Description」和「AI Generated Content Disclosure」
        #    两类块（各自一个 <h2>），只凭容器存在判定会把血腥/成人内容游戏误标成 AI → 必须定位 AI 专用 h2
        i = h.find('id="game_area_content_descriptors"')
        if i < 0: return 0, None, None, None
        seg = h[i:i + 12000]
        j = seg.find("game_page_autocollapse sys_req")
        if j > 0: seg = seg[:j]
        # AI 块起点：AI 专用 h2（en/zh 两种文案）；找不到 = 该容器只是 Mature Content 块 → flag=0
        m_h2 = _re.search(r"<h2[^>]*>\s*(?:AI Generated Content Disclosure|AI 生成内容披露)\s*</h2>", seg, _re.I)
        if not m_h2:
            return 0, None, None, None
        seg = seg[m_h2.end():]           # 只解析 AI h2 之后的内容
        # 若 AI 块之后又出现别的 <h2>（理论上不会，防御性）→ 截断
        j2 = _re.search(r"<h2", seg)
        if j2: seg = seg[:j2.start()]
        m = _re.search(r"<p><i>(.*?)</i>\s*</p>", seg, _re.S)
        desc = m.group(1) if m else ""
        desc = _re.sub(r"<br\s*/?>", "\n", desc); desc = _re.sub(r"<[^>]+>", "", desc)
        desc = _re.sub(r"[ \t\r]+", " ", desc).strip() or None
        t = _re.search(r"Connects to 3rd-Party Service for AI Content Generation:.*?(?:</p>|$)", seg, _re.S)
        third = None
        if t:
            third = _re.sub(r"<[^>]+>", " ", t.group(0)); third = _re.sub(r"\s+", " ", third).strip() or None
        # 文本分类推断（非官方字段）：live=游玩中生成；pre=发售前生成
        dl = (desc or "").lower()
        kinds = []
        if _re.search(r"during (game\s*)?play|live[- ]generated|in real[- ]?time|at runtime|generated (?:during|while|as you)", dl):
            kinds.append("live")
        if _re.search(r"prior to release|before release|ships? with|pre[- ]?generated|fixed content|during development|(?:created|made|produced|generated) (?:with|using|via)|used .*? to (?:help )?(?:create|generate)", dl):
            kinds.append("pre")
        return 1, desc, third, json.dumps(kinds) if kinds else None

    n_has = n_no = n_err = 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for idx, (gid, dd) in enumerate(todo, 1):
        h, st = fetch(gid)
        if h is None:
            n_err += 1
            if n_err >= 15: log("ai_disclosure: 连续错误过多，中止"); break
            continue
        n_err = 0
        if len(h) < 2000:           # 下架/年龄墙/区域限制等 → 不写，下次再试
            continue
        flag, desc, third, kinds = parse(h)
        try:
            gid_i = int(gid)
        except (TypeError, ValueError):
            continue
        con.execute("INSERT INTO steam_ai_disclosure (game_id,ai_disclosure,ai_desc,ai_third_party,ai_kinds,fetched_at) VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(game_id) DO UPDATE SET ai_disclosure=excluded.ai_disclosure, ai_desc=excluded.ai_desc, "
                    "ai_third_party=excluded.ai_third_party, ai_kinds=excluded.ai_kinds, fetched_at=excluded.fetched_at",
                    (gid_i, flag, desc, third, kinds, now))
        if flag: n_has += 1
        else: n_no += 1
        if idx % 20 == 0:
            con.commit(); log(f"  ai_disclosure {idx}/{len(todo)}  有披露 {n_has} / 无 {n_no}")
        time.sleep(1.5)
    con.commit()
    log(f"ai_disclosure 完成: 抓 {n_has + n_no} 款，有 AI 披露 {n_has}（{round(n_has / max(1, n_has + n_no) * 100)}%）")
    return n_has


def collect_steam_events(con, date):
    """Steam 本年度事件表：官方公告流（ISteamNews appid=593110 Steam 客户端新闻）
    真实观测。kind 分类规则（基于官方标题用词，非猜测）：
      seasonal  = 大促（Autumn/Winter/Summer/Spring Sale）
      nextfest  = 新品节 Next Fest
      themed    = 主题节（xxx Fest / Scream 等主题活动）
      awards    = Steam 大奖
      other     = 客户端更新等非事件公告（不入库）
    end_date 从公告正文提取官方结束日（可空=未提及）。"""
    url = ("https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/"
           "?appid=593110&count=100&maxlength=800")
    j = http_json(url) or {}
    items = (j.get("appnews") or {}).get("newsitems") or []
    month_re = re.compile(
        r"(January|February|March|April|May|June|July|August|September|"
        r"October|November|December)\s+(\d{1,2})(?:st|nd|rd|th)?", re.I)
    MONTHS = {m: i + 1 for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"])}
    kept = 0
    year_now = datetime.now().year
    for it in items:
        title = (it.get("title") or "").strip()
        t = title.lower()
        if "next fest" in t:
            kind = "nextfest"
        elif re.search(r"(autumn|winter|summer|spring) sale", t):
            kind = "seasonal"
        elif "award" in t and "steam" in t:
            kind = "awards"
        elif re.search(r"fest|scream|_demofest", t):
            kind = "themed"
        else:
            continue  # 客户端更新/杂项公告非事件
        ann = datetime.fromtimestamp(it["date"]).strftime("%Y-%m-%d")
        if not ann.startswith(str(year_now)):
            continue  # 仅本年度
        # 正文提取结束日（official wording: "through November 3rd", "October 27th at 10 a.m. PT"）
        end_date = None
        body = (it.get("contents") or "").replace("\n", " ")
        for m in month_re.finditer(body):
            mon = MONTHS.get(m.group(1).lower())
            day = int(m.group(2))
            if mon and day:
                # 取不早于公告日的第一个完整日期（事件期内的日期）
                cand_y = int(ann[:4])
                try:
                    import datetime as _d
                    cand = _d.date(cand_y, mon, day)
                    ann_d = _d.date.fromisoformat(ann)
                    if cand >= ann_d - _d.timedelta(days=7):
                        end_date = cand.isoformat()
                        break
                except ValueError:
                    continue
        con.execute(
            "INSERT OR REPLACE INTO steam_events "
            "(event_id, kind, title, title_cn, announced_date, end_date, url, fetched_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (str(it.get("gid") or it["date"]), kind, title, None, ann,
             end_date, it.get("url"), datetime.now().isoformat(timespec="seconds")))
        kept += 1
    con.commit()
    log(f"steam_events: 本年度事件 {kept} 条（公告池 {len(items)}）")
    return kept


def collect_wx_minigame_news(con, date):
    """微信小游戏 IAA 动态：微信广告官方资讯流（designapi news_v2，公开接口）。
    只收与小游戏/IAA 变现相关的条目（标题关键词过滤，规则页内透明标注）。
    全部为官方一手观测：标题/分类/发布日/摘要。"""
    import urllib.request, gzip, ssl, json as _json, re, html as _H
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0",
          "Referer": "https://ad.weixin.qq.com/", "Accept-Encoding": "gzip"}

    def get(url):
        req = urllib.request.Request(url, headers=UA)
        r = urllib.request.urlopen(req, timeout=25, context=ctx)
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")

    rows, page = [], 1
    while page <= 5:  # 上限 500 条，官方池约 300
        try:
            b = get(f"https://ad.weixin.qq.com/designapi/v1/wxad/news_v2?page={page}&page_size=100")
            d = _json.loads(b)["data"]
            rows += d["rows"]
            if len(rows) >= d["count"] or not d["rows"]:
                break
            page += 1
        except Exception:
            break

    # 小游戏/IAA 相关关键词（标题或场景标签命中即收）
    KW = ["小游戏", "IAA", "流量主", "激励广告", "游戏圈", "试玩", "直玩", "回流出价"]
    def _txt(x):
        """官方 desc 结构转纯文本（截断）"""
        if isinstance(x, str):
            return x[:200]
        if isinstance(x, dict):
            parts = []
            for v in x.get("content", x.get("blocks", [])) if isinstance(x.get("content") or x.get("blocks"), list) else []:
                if isinstance(v, dict):
                    parts.append(str(v.get("text", v.get("value", ""))))
            return ("".join(parts) or x.get("text") or "")[:200]
        return ""

    n = 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for r in rows:
        title = (r.get("page_title") or "").strip()
        data = r.get("data") or {}
        nf = data.get("news_filter") or {}
        scenes = [s for s in (nf.get("scene") or []) if isinstance(s, str)]
        hit = any(k in title for k in KW) or any(any(k in s for k in KW) for s in scenes)
        if not hit:
            continue
        ts = data.get("date")
        pub = ""
        if isinstance(ts, (int, float)):
            import datetime as _dt
            pub = _dt.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d")
        related = ""
        m = re.search(r"《([^《》]{2,16})》", title)
        if m:
            related = m.group(1)
        con.execute(
            """INSERT OR REPLACE INTO wx_minigame_news
               (page_id, title, category, classify, scene, pub_date, url, summary, related_game, fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (r.get("page_id"), title, nf.get("type") or "", nf.get("classify") or "",
             _json.dumps(scenes, ensure_ascii=False), pub,
             f"https://ad.weixin.qq.com/latest/article/{r.get('page_id')}",
             _txt(data.get("desc")), related, now))
        n += 1
    con.commit()
    log(f"wx_minigame_news: 官方池 {len(rows)} 条，IAA 相关入库 {n} 条")
    return n


def collect_wx_minigame_cases(con, date):
    """微信小游戏官方标杆案例：微信广告官网"优秀案例"（designapi pages?frame_id=43，公开）。
    只收 role=minigame 的条目——官方按类型披露的标杆小游戏+官方效果数据，全部一手观测。"""
    import urllib.request, gzip, ssl, json as _json
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0",
          "Referer": "https://ad.weixin.qq.com/", "Accept-Encoding": "gzip"}

    def get(url):
        req = urllib.request.Request(url, headers=UA)
        r = urllib.request.urlopen(req, timeout=25, context=ctx)
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")

    n = 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        rows = _json.loads(get(
            "https://ad.weixin.qq.com/designapi/v1/wxad/pages?frame_id=43")).get("data") or []
    except Exception as e:
        log(f"wx_minigame_cases: 官方案例接口失败 {e}")
        return 0
    for x in rows:
        try:
            rd = _json.loads(x.get("release_data") or "{}")
        except Exception:
            continue
        f = {c.get("name"): c.get("value") for c in rd.get("content", []) if isinstance(c, dict)}
        if (f.get("role") or "").strip() != "minigame":
            continue
        eff = f.get("effect")
        if isinstance(eff, str):
            try:
                eff = _json.loads(eff)
            except Exception:
                eff = None
        eff_norm = []
        if isinstance(eff, list):
            for row in eff:
                if isinstance(row, list):
                    d = {c.get("name"): c.get("value") for c in row if isinstance(c, dict)}
                    if d:
                        eff_norm.append([d.get("name", ""), d.get("data", "")])
        con.execute(
            """INSERT OR REPLACE INTO wx_minigame_cases
               (page_id, game_name, industry, tag, title, effect_json, avatar, banner, fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (x.get("page_id"), f.get("adverName") or "", f.get("industry") or "",
             f.get("tag") or "", x.get("page_title") or "",
             _json.dumps(eff_norm, ensure_ascii=False), f.get("avatar") or "",
             f.get("bannerImg") or "", now))
        n += 1
    con.commit()
    log(f"wx_minigame_cases: 官方池 {len(rows)} 条，minigame 标杆入库 {n} 条")
    return n


def collect_wx_minigame_docs(con, date):
    """微信小游戏 IAA 官方文档库：微信广告站内搜索接口（公开），关键词全量收录。
    每条含官方正文摘要（snippet），供深研页 IAA 运营知识检索。"""
    import urllib.request, gzip, ssl, json as _json, re as _re, urllib.parse as _up
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0",
          "Referer": "https://ad.weixin.qq.com/", "Accept-Encoding": "gzip"}

    def get(url):
        req = urllib.request.Request(url, headers=UA)
        r = urllib.request.urlopen(req, timeout=25, context=ctx)
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")

    n = 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for kw in ["小游戏流量主", "小游戏商业化工具箱", "小游戏广告组件", "小游戏回传"]:
        page = 1
        while page <= 3:
            try:
                b = get("https://ad.weixin.qq.com/designapi/v1/wxad/search?keyword="
                        + _up.quote(kw) + f"&page={page}&page_size=20")
                d = _json.loads(b)["data"]
            except Exception:
                break
            for it in d.get("list") or []:
                src = it.get("source") or {}
                pid = src.get("page_id")
                if not pid:
                    continue
                snip = _re.sub(r"</?hightlight>", "", it.get("search_content_highlight") or "")[:400]
                con.execute(
                    """INSERT OR REPLACE INTO wx_minigame_docs (page_id, title, snippet, cate_id, fetched_at)
                       VALUES (?,?,?,?,?)""",
                    (pid, src.get("page_title") or "", snip, src.get("cate_id"), now))
                n += 1
            if len(d.get("list") or []) < 20 or page * 20 >= (d.get("total") or 0):
                break
            page += 1
    con.commit()
    log(f"wx_minigame_docs: 官方文档库入库（去重后见总数）本轮写入 {n} 条")
    return n


_UP_MON = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def _upcoming_parse_date(text):
    """Valve 预发售文案 → (ISO date | None, 精度)。
    'Dec 3, 2026' → ('2026-12-03','day')；'December 2026' → (None,'month')；'Q1 2027' → (None,'quarter')；
    '2026' → (None,'year')；'Coming soon'/'To be announced' → (None,'tbd')。只解析，不推断。"""
    t = (text or "").strip()
    m = re.match(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})$", t)
    if m:
        try:
            return datetime(int(m.group(3)), _UP_MON[m.group(1)], int(m.group(2))).strftime("%Y-%m-%d"), "day"
        except (KeyError, ValueError):
            return None, "bad"
    if re.match(r"^(Q[1-4]) (\d{4})$", t): return None, "quarter"
    if re.match(r"^[A-Z][a-z]+ \d{4}$", t): return None, "month"
    if re.match(r"^\d{4}$", t): return None, "year"
    return None, "tbd"


def collect_steam_upcoming(con, date, max_pages=40, with_pop=False):
    """Steam 预发售时间表：Valve 搜索 filter=popularcomingsoon。
    主源 sort_by=Released_DESC（实测 2026-12-02：1,768 款有日期的未发售游戏，按日期由近及远：具体日 → 季度/年份）
      - 全量重抓 ~18 页 ×100 行，幂等 upsert；本次没出现的行 is_live=0（已发售/下架/改期），保留 last_seen
      - with_pop=True 时再抓热度序首页（默认序 60,224 款只抓前 N 页）写 rank_pop（越小越热）
    解析规则同 new_releases：按 <a> 锚拆分、胶囊图自检（appid 错位教训 2026-12-02）。"""
    def _fetch(start, pop=False):
        url = ("https://store.steampowered.com/search/results/?query"
               f"&start={start}&count=100&infinite=1&cc=us&l=en&category1=998&filter=popularcomingsoon")
        if not pop:
            url += "&sort_by=Released_DESC"
        status, body = http_get(url)
        if status != 200 or not body:
            return None, status
        try:
            return json.loads(body.decode("utf-8", "replace")), 200
        except Exception:
            return None, -1

    def _parse(h):
        out = []
        for a in re.findall(r'<a\b[^>]*\bsearch_result_row\b[^>]*>.*?</a>', h, re.S):
            m_ds = re.search(r'data-ds-appid="(\d+)', a)
            m_cap = re.search(r'/store_item_assets/steam/apps/(\d+)/', a)
            if not m_ds:
                continue
            aid = m_ds.group(1)
            if m_cap and m_cap.group(1) != aid:
                continue  # 胶囊图自检：不等=包体/错位，丢弃
            m_name = re.search(r'class="title">\s*([^<]+)', a)
            m_date = re.search(r'responsive_secondrow">\s*([^<]+)', a)
            nm = html.unescape(m_name.group(1)).strip() if m_name else ""
            txt = html.unescape(m_date.group(1)).strip() if m_date else ""
            if nm:
                out.append((aid, nm, txt))
        return out

    seen_live = set()
    n_rows = n_dated = 0
    complete = True   # 只有翻完整列表才敢把「本次没出现」标 is_live=0（中途 429/失败中断则不动旧行）
    for page in range(max_pages):
        j, st = _fetch(page * 100)
        if not j:
            if st in (429, 403):
                log(f"upcoming: page {page} HTTP {st}，退避后重试一次"); time.sleep(8)
                j, st = _fetch(page * 100)
            if not j:
                log(f"upcoming: page {page} 失败 HTTP {st}，中断（本次不标下线）"); complete = False; break
        items = _parse(j.get("results_html", ""))
        if not items:
            break
        for aid, nm, txt in items:
            seen_live.add(aid)
            iso, prec = _upcoming_parse_date(txt)
            n_rows += 1; n_dated += 1 if iso else 0
            con.execute(
                """INSERT INTO steam_upcoming (game_id, name, release_date, release_text, first_seen, last_seen, is_live)
                   VALUES (?,?,?,?,?,?,1)
                   ON CONFLICT(game_id) DO UPDATE SET
                     name=excluded.name,
                     release_date=CASE WHEN excluded.release_date IS NOT NULL THEN excluded.release_date ELSE steam_upcoming.release_date END,
                     release_text=excluded.release_text,
                     last_seen=excluded.last_seen, is_live=1""",
                (aid, nm, iso, txt, date, date))
            # 预发售游戏也进 games 表（无 release_date，富化可补类型/开发商/中文名；不进新发售列表因为日期为 NULL）
            if not con.execute("SELECT 1 FROM games WHERE platform='steam' AND game_id=?", (aid,)).fetchone():
                con.execute("INSERT OR IGNORE INTO games (platform, game_id, name, first_seen) VALUES ('steam',?,?,?)",
                            (aid, nm, date))
        # 翻完：下一页为空 或 本页全是模糊日期且已翻过具体日期段（DESC 序具体日在前，模糊在后）
        if len(items) < 100:
            break
        time.sleep(1.2)
    # 热度排名（可选）：默认序前 5 页 = 前 500 热门
    n_pop = 0
    if with_pop:
        for page in range(5):
            j, st = _fetch(page * 100, pop=True)
            if not j:
                break
            items = _parse(j.get("results_html", ""))
            if not items:
                break
            for i, (aid, nm, txt) in enumerate(items):
                con.execute("UPDATE steam_upcoming SET rank_pop=? WHERE game_id=?", (page * 100 + i + 1, aid)); n_pop += 1
            time.sleep(1.2)
    # 本次没出现 → is_live=0（只在完整翻完时执行；中断则保留旧行状态，下次再判）
    n_off = 0
    if complete and seen_live:
        live_ids = ",".join("?" * len(seen_live))
        n_off = con.execute(f"UPDATE steam_upcoming SET is_live=0 WHERE game_id NOT IN ({live_ids})", list(seen_live)).rowcount
    con.commit()
    log(f"upcoming: 抓 {n_rows} 行（具体日期 {n_dated}）{'完整' if complete else '中断'}，在售预发售 {len(seen_live)} 款，本次下线 {n_off}，热度排名 {n_pop}")
    return len(seen_live)


def main():
    started = time.time()
    date = today()
    con = ensure_db()
    con.execute("INSERT OR IGNORE INTO snapshots VALUES (?,?)",
                (date, datetime.now().isoformat(timespec="seconds")))
    con.commit()

    for fn in (collect_steam, collect_steam_universe, collect_new_releases,
               collect_valve_daily, collect_steam_upcoming, collect_steam_ai_disclosure,
               collect_roblox, collect_epic, collect_taptap, collect_insights,
               collect_steam_events, collect_wx_minigame_news,
               collect_wx_minigame_cases, collect_wx_minigame_docs):
        name = fn.__name__
        try:
            fn(con, date)
        except Exception as e:
            log(f"{name} EXCEPTION: {type(e).__name__}: {e}")
        con.commit()

    cur = con.execute(
        "SELECT platform, COUNT(*) FROM daily_stats WHERE date=? GROUP BY platform", (date,))
    parts = ", ".join(f"{p}={n}" for p, n in cur.fetchall()) or "无数据"
    log(f"== 快照 {date} 完成 [{parts}] 耗时 {time.time() - started:.0}s ==")
    con.close()


if __name__ == "__main__":
    import sys as _sys
    # 一次性回填 Valve 逐日计数（历年对比口径）：python3 collect.py --valve-backfill 400
    if "--valve-backfill" in _sys.argv:
        i = _sys.argv.index("--valve-backfill")
        n = int(_sys.argv[i + 1]) if i + 1 < len(_sys.argv) and _sys.argv[i + 1].isdigit() else 365
        _con = ensure_db()
        collect_valve_daily(_con, today(), backfill_days=n, max_pages=10_000)
        _con.close()
    # 一次性回填 AI 披露：python3 collect.py --ai-backfill [days] [max_games]
    elif "--ai-backfill" in _sys.argv:
        i = _sys.argv.index("--ai-backfill")
        a = _sys.argv[i + 1:]; d = int(a[0]) if a and a[0].isdigit() else 60
        g = int(a[1]) if len(a) > 1 and a[1].isdigit() else 3000
        _con = ensure_db()
        collect_steam_ai_disclosure(_con, today(), days=d, max_games=g)
        _con.close()
    # 预发售时间表全量重抓（含热度排名前 500）：python3 collect.py --upcoming
    elif "--upcoming" in _sys.argv:
        _con = ensure_db()
        collect_steam_upcoming(_con, today(), max_pages=40, with_pop=True)
        _con.close()
    else:
        main()


# ============================================================ 并行富化 =====
def enrich_steam_parallel(con, max_games=5000, workers=5, skip_spy=False):
    """多线程并行版全量富化（专用任务用，cron 的串行版保持不变）。
    HTTP 阶段并行（Valve appdetails en+cn + SteamSpy），写库集中串行
    （SQLite 写安全 + 服务器读不受锁）。
    幂等判据与串行版一致：发行日+类型+price_usd 已齐则跳过。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import queue as _q
    date = today()
    try:
        act = {r[0] for r in con.execute(
            "SELECT game_id FROM daily_stats WHERE platform='steam' AND date=?",
            (date,))}
    except Exception:
        act = set()
    rows = con.execute(
        "SELECT game_id, name, release_date, genres, meta_json FROM games "
        "WHERE platform='steam' ORDER BY rowid").fetchall()
    todo = []
    for aid, name, rel, genres, mj in rows:
        m = json.loads(mj or '{}')
        if rel and genres and m.get("price_usd") is not None:
            continue  # 关键字段已齐
        if m.get("enrich_tried"):
            continue  # 已尝试过（Valve 空返回/无价格数据的游戏）——防死循环
        todo.append((aid, name, rel, genres, m))
    # 新发售优先：用户先看到的是最近 30 天的行（rowid 序会把 INSERT 补回的新行排到最后，等 1h+ 才补齐）
    _MON = {m_: i + 1 for i, m_ in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
    def _rel_key(t):
        m_ = re.match(r"([A-Z][a-z]{2}) (\d+), (\d{4})", t[2] or "")
        return (int(m_.group(3)), _MON[m_.group(1)], int(m_.group(2))) if m_ else (0, 0, 0)
    todo.sort(key=_rel_key, reverse=True)
    act_todo = [t for t in todo if t[0] in act]
    cold_todo = [t for t in todo if t[0] not in act]
    todo = (act_todo + cold_todo)[:max_games]
    log(f"parallel enrich: 待补 {len(act_todo)} 活跃 + {len(cold_todo)} 冷门, "
        f"{workers} workers, 本轮限额 {max_games}")
    if not todo:
        return 0
    done = 0
    results = _q.Queue()

    def fetch_one(item):
        aid, name, rel, genres, m = item
        meta = {}
        cn = None
        desc_cn = None
        j = http_json(
            f"https://store.steampowered.com/api/appdetails?appids={aid}&cc=us&l=en")
        node = (j or {}).get(aid) or {}
        dat = node.get("data") or {}
        # 403/网络失败 → 请求不可信，不记 tried（下轮重试）；
        # Valve 正常返回但 data 为空 → 游戏无商店数据，记 tried 终止重试
        api_ok = bool(node) and node.get("success") is not None
        if not api_ok:
            return (aid, None, None, None, None, None, None, False)
        if dat:
            if (dat.get("price_overview") or {}).get("final") is not None:
                meta["price_usd"] = dat["price_overview"]["final"] / 100
                meta["price_src"] = "valve"
            elif dat.get("is_free"):
                meta["price_usd"] = 0
                meta["price_src"] = "valve"
            if (dat.get("recommendations") or {}).get("total") is not None:
                meta["reviews_total_store"] = dat["recommendations"]["total"]
            jc = http_json(
                f"https://store.steampowered.com/api/appdetails?appids={aid}"
                f"&l=schinese&cc=cn")
            datc = ((jc or {}).get(aid) or {}).get("data") or {}
            nm = clean_cn_name(datc.get("name", ""))
            if nm:
                cn = nm
            sd = datc.get("short_description") or ""
            if sd and has_cjk(sd):
                desc_cn = sd.strip()
        if m.get("userscore") is None and not skip_spy:
            spy = http_json(
                f"https://steamspy.com/api.php?request=appdetails&appid={aid}")
            if spy and spy.get("userscore"):
                meta["userscore"] = spy["userscore"]
                meta["positive"] = spy["positive"]
                meta["negative"] = spy["negative"]
        rel_v = ((dat.get("release_date") or {}).get("date")) or rel
        gen_v = [g["description"] for g in (dat.get("genres") or [])] or None
        # 有 dat 但关键字段仍缺（如 Deadlock 未发行）→ 记 tried
        m2 = {**m, **meta}
        if dat and m2.get("price_usd") is None:
            m2["enrich_tried"] = True
        return (aid, rel_v, gen_v, genres, m2, cn, desc_cn, True)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(fetch_one, item) for item in todo]
        api_fail = 0
        for fut in as_completed(futs):
            try:
                aid, rel_v, gen_v, genres, m2, cn, desc_cn, api_ok = fut.result()
            except Exception:
                api_fail += 1
                continue
            if not api_ok:
                api_fail += 1
                continue  # 请求失败不写库，下轮重试
            try:
                if cn:
                    con.execute(
                        "UPDATE games SET name_cn=? WHERE platform='steam' "
                        "AND game_id=? AND (name_cn IS NULL OR name_cn='')",
                        (cn, aid))
                if desc_cn:
                    con.execute(
                        "UPDATE games SET desc_cn=? WHERE platform='steam' "
                        "AND game_id=?",
                        (desc_cn, aid))
                con.execute(
                    """UPDATE games SET release_date=?, genres=?, meta_json=?
                       WHERE platform='steam' AND game_id=?""",
                    (rel_v,
                     json.dumps(gen_v, ensure_ascii=False) if gen_v else genres,
                     json.dumps(m2, ensure_ascii=False),
                     aid))
                done += 1
                # 每款立即 commit：绝不跨 worker 的 HTTP 等待持有写锁（429 慢爬时一款可达数十秒，
                # 旧版每 100 款才 commit → 其他写进程（AI 回填/tags 补采）等锁超时崩溃）
                con.commit()
                if done % 100 == 0:
                    log(f"  parallel enrich {done}/{len(todo)} ...")
            except sqlite3.OperationalError as e:
                log(f"  write skip {aid}: {e}")
    con.commit()
    # API 大面积失败 → 抛异常让外层暂停（防 403 时空转）
    if api_fail > len(todo) * 0.5 and len(todo) > 50:
        raise RuntimeError(f"API 失败率过高 ({api_fail}/{len(todo)})，疑似被封，暂停")
    log(f"parallel enrich 完成: 本轮 {done}/{len(todo)} 款")
    return done


def spy_backfill(con, max_games=100000):
    """SteamSpy userscore 单线程回填（限速 1.15s/次，独立慢速通道）。
    核心字段（发行日/类型/价格/中文名）已由 enrich_steam_parallel 高速补齐，
    本函数只补口碑三件套：userscore/positive/negative。幂等。"""
    rows = con.execute(
        "SELECT game_id, meta_json FROM games WHERE platform='steam' "
        "ORDER BY rowid").fetchall()
    todo = []
    for aid, mj in rows:
        m = json.loads(mj or '{}')
        if m.get("userscore") is None:
            todo.append((aid, m))
    todo = todo[:max_games]
    log(f"spy backfill: 待补 userscore {len(todo)} 款")
    done = 0
    for aid, m in todo:
        spy = http_json(
            f"https://steamspy.com/api.php?request=appdetails&appid={aid}")
        if spy and spy.get("userscore"):
            m2 = {**m, "userscore": spy["userscore"],
                  "positive": spy["positive"], "negative": spy["negative"]}
            con.execute(
                "UPDATE games SET meta_json=? WHERE platform='steam' AND game_id=?",
                (json.dumps(m2, ensure_ascii=False), aid))
        done += 1
        if done % 100 == 0:
            log(f"  spy backfill {done}/{len(todo)} ...")
            con.commit()
        time.sleep(1.15)
    con.commit()
    log(f"spy backfill 完成: 本轮 {done} 款")
    return done
