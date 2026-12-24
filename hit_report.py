"""Steam 爆款方向周报（独立游戏 / 大厂游戏分开）

=== 口径（全部真实观测，零估算）===
样本池：近 180 天发售 + Steam 评论数 ≥ 1（meta_json positive+negative，SteamSpy 观测）+ 有 SteamSpy tags。
        新游戏才谈得上「成为爆款」，老游戏长尾不进池。
爆款：评论数 ≥ 池内分位阈值（独立 p90 / 大厂 p75；大厂池小用 p75）。是规模指标，不是品质判断。
方向 = SteamSpy 玩家投票 tag。每个 tag 的「爆款提升度 lift」= 该 tag 样本爆款命中率 ÷ 全池爆款率。
        lift>1 说明该方向样本比平均更容易达爆款；样本 < MIN_GAMES 的 tag 不列（置信度不足）。
        泛标签（Singleplayer/Action/3D…出现在 >25% 游戏上）排除，它们是基本属性不是方向。
tag 分组：玩法 / 题材 / 氛围 三组，一份精简互斥词表（TAG_GROUP），未在词表的 tag 不进方向表（游戏榜仍显示）。
独立/大厂：大厂 = publisher 任一发行商（逗号切分）精确命中 AAA_PUBLISHERS，且 genres 不含 Indie；
          独立发行巨头（tinyBuild/Coffee Stain/Devolver…）明确归独立；其余默认独立。
产出：steam_hit_report 表（周报 JSON 快照，week=周一日期），/api/steam/hit-report 读最新一期。
"""
import json
import re
import sqlite3
import datetime as dt
import sys
from collections import defaultdict, Counter

DB = "/home/ubuntu/game_site/games.db"
WINDOW_DAYS = 180
MIN_GAMES = 8           # tag 样本少于 8 款不列方向（置信度不足）
MON = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}

# 泛标签：出现在 >25% 游戏上，描述「基本属性」不是「方向」
GENERIC_TAGS = {
    "Singleplayer", "Multiplayer", "Action", "Adventure", "Indie", "Casual", "Simulation", "Strategy", "RPG",
    "3D", "2D", "First-Person", "Third Person", "Atmospheric", "Exploration", "Early Access", "Free to Play",
    "Story Rich", "Sandbox", "Open World", "Relaxing", "Cute", "Fantasy", "Combat", "Pixel Graphics", "Funny",
    "Colorful", "Realistic", "Nature", "Stylized", "Top-Down", "Score Attack", "Arcade", "Classic", "Retro",
    "Old School", "Minimalist", "Hand-drawn", "Single-player", "Online", "Offline", "Cross-Platform", "Sports",
    "Steam Achievements", "Steam Cloud", "Steam Trading Cards", "Steam Workshop", "Family Sharing",
    "Captions available", "Partial Controller Support", "Full controller support", "Remote Play", "Stats",
    "Steam Leaderboards", "In-App Purchases", "Commentary available", "Level Editor", "VR", "VR Only",
    "VR Supported", "Steam Deck", " controller", "Keyboard (controller)", "Gamepad",
}

# tag 分组词表：精简、互斥（按顺序首次命中归组；玩法优先于题材优先于氛围）
_TAG_GROUPS = {
    "玩法": [
        "Survival", "Open World Survival Craft", "Crafting", "Base Building", "Base-Building", "Building",
        "Resource Management", "Management", "Automation", "Factory Building", "Factory-Building", "Colony Sim",
        "City Builder", "Sandbox", "Sokoban", "Programming", "Logic", "Puzzle", "Puzzle Platformer", "Match 3",
        "Roguelike", "Roguelite", "Rogue-lite", "Rogue-like", "Deckbuilding", "Deckbuilding Roguelike", "Card Game",
        "Card Battler", "Collectible Card Game", "Auto Battler", "Auto-Battler", "Tower Defense", "Tower Defence",
        "Idle", "Incremental", "Clicker", "Tycoon", "Farming Sim", "Farming", "Agriculture", "Life Sim",
        "Job Simulator", "Dating Sim", "Visual Novel", "Otome", "Hidden Object", "Point & Click",
        "Walking Simulator", "Interactive Fiction", "Text-Based", "FMV", "Platformer", "Precision Platformer",
        "Metroidvania", "Souls-like", "Hack and Slash", "Action RPG", "JRPG", "Tactical RPG", "Dungeon Crawler",
        "Turn-Based Tactics", "Turn-Based Combat", "Turn-Based Strategy", "Tactical", "Grand Strategy", "4X",
        "Real Time Tactics", "Wargame", "Tower Defence", "FPS", "Hero Shooter", "Arena Shooter", "Battle Royale",
        "Extraction Shooter", "Shooter", "Shoot 'Em Up", "Bullet Hell", "Twin-Stick Shooter", "Top-Down Shooter",
        "Looter Shooter", "MOBA", "MMORPG", "Fighting", "Beat 'em up", "Brawler", "Rhythm", "Music", "Racing",
        "Sim racing", "Flight", "Space Sim", "Naval", "Submarine", "Train", "Trading", "Economy", "Driving",
        "Motorbike", "Delivery", "Transportation", "Logistics", "Supply Chain", "Fishing", "Hunting", "Golf",
        "Cooking", "Restaurant", "Bartending", "Coffee", "Cafe", "Bakery", "Mining", "Horror", "Survival Horror",
        "Psychological Horror", "Stealth", "Heist", "Investigation", "Detective", "Mystery", "Pinball", "Physics",
        "God Game", "Creature Collector", "Monster Collecting", "Breeding", "Taming", "Collectathon", "Loot",
        "Party Game", "Trivia", "Tabletop", "Board Game", "Gambling", "Casino", "Poker", "Dice", "Co-op",
        "Online Co-Op", "Local Co-Op", "PvP", "PvE", "Asymmetric multiplayer", "Massively Multiplayer",
        "Character Customization", "Class-Based", "Perma Death", "Procedural Generation", "Time Management",
        "Action-Adventure", "Side Scroller", "2D Platformer", "3D Platformer", "Science", "Educational",
        "Swordplay", "Martial Arts", "Space Combat", "Dogfighting", "Tank", "Artillery", "Siege", "Thriller",
        "Crime", "Assassin", "Ninja", "Spy", "Hacking", "War", "Military", "Tactical",
    ],
    "题材": [
        "Fantasy", "Dark Fantasy", "Sci-fi", "Space", "Cyberpunk", "Steampunk", "Post-apocalyptic", "Zombies",
        "Demons", "Dragons", "Magic", "Wizards", "Medieval", "Historical", "Ancient", "Mythology", "Cthulhu Mythos",
        "Lovecraftian", "Supernatural", "Paranormal", "Vampire", "Werewolves", "Gothic", "Superhero", "Pirates",
        "Samurai", "Wuxia", "Xianxia", "Cultivation", "Three Kingdoms", "Sengoku", "Ancient China", "Chinese Mythology",
        "Animals", "Cats", "Dogs", "Pets", "Horses", "Dinosaurs", "Robots", "Mecha", "Aliens", "Ghosts", "Witches",
        "Underwater", "Nature", "Food", "School", "Anime", "Manga", "Mature", "NSFW", "Sexual Content", "Nudity",
        "Gore", "Violent", "Philosophical", "Emotional", "Choices Matter", "Multiple Endings", "Time Travel",
        "Time Manipulation", "Conspiracy", "Dystopian", "Comic Book", "Isometric", "Cinematic", "Remake", "Sequel",
        "Episodic", "Female Protagonist", "LGBTQ+", "Cartoony", "Cartoon", "Comedy", "Dark Humor", "Satire", "Parody",
        "Memes", "Capitalism", "Transhumanism", "Artificial Intelligence", "Alternate History", "Western",
        "Wild West", "Vikings", "Norse", "Greek", "Egyptian", "Roman", "Feudal Japan", "Warring States", "Cult Classic",
        "World War II", "Cold War", "Mystery", "Thriller", "Horror", "Psychological", "Dark", "Realistic",
        "Abstract", "Surreal", "Psychedelic", "Illuminati", "Cryptid", "Kung Fu", "Asian", "Oriental", "Eastern",
    ],
    "氛围": [
        "Beautiful", "Great Soundtrack", "Immersion", "Immersive Sim", "Loot", "Grind", "Replay Value", "Difficult",
        "Punishing", "Wholesome", "Cozy", "Comfort", "Slow Paced", "Fast-Paced", "Fast", "Intense", "Epic",
        "Depressing", "Gritty", "Noir", "Neon", "Vibrant", "Pastel", "Anime", "Narration", "Storytelling",
        "Atmospheric", "Relaxing", "Cute", "Funny", "Emotional", "Dark", "Stylized", "Hand-drawn", "Pixel Graphics",
        "Colorful", "Minimalist", "Surreal", "Abstract", "Psychedelic", "Whimsical", "Emotional", "Chill",
        "Feel free to leave", "Short", "Casual", "Retro", "Old School", "Classic", "Cult Classic", "Memes",
        "Illuminati", "Capitalism", "Transhumanism", "Satire", "Parody", "Comedy", "Dark Humor", "Noir",
    ],
}
TAG_GROUP = {}
for _g, _lst in _TAG_GROUPS.items():
    for _t in _lst:
        TAG_GROUP.setdefault(_t, _g)     # 玩法优先（dict 顺序）

# 大厂名单（小写，按逗号切分 publisher 后精确比对）
AAA_PUBLISHERS = {
    "valve", "electronic arts", "ubisoft", "ubisoft entertainment", "rockstar games", "krafton", "krafton, inc.",
    "bethesda softworks", "xbox game studios", "cd projekt red", "capcom co., ltd.", "capcom", "playstation publishing llc",
    "playstation publishing", "sony interactive entertainment", "bandai namco entertainment", "bandai namco",
    "sega", "sega of america", "square enix", "konami", "konami digital entertainment", "2k", "2k games",
    "take-two interactive", "activision", "activision publishing", "blizzard entertainment", "netease",
    "netease games", "tencent", "tencent games", "perfect world", "nexon", "ncsoft", "pearl abyss", "paradox interactive",
    "focus entertainment", "thq nordic", "deep silver", "505 games", "warner bros. games", "rebellion",
    "frontier developments", "sports interactive", "bungie", "ea sports", "riot games", "epic games", "microids",
    "kalypso media", "arc system works", "koei tecmo", "atlus", "marvelous", "cyberconnect2", "level-5", "playway",
    "11 bit studios", "neowiz", "mail.ru", "my.games", "garena", "lilith games", "alibaba", "mihoyo", "hoyoverse",
    "kuro games", "papergames", "yostar", "yostar limited", "scopely", "zynga", "smilegate", "webzen", "joycity",
    "com2us", "netmarble", "kakao games", "line games", "shift up", "bloober team", "infinity ward", "treyarch",
    "dice", "relic entertainment", "firaxis games", "turn 10 studios", "343 industries", "insomniac games",
    "naughty dog", "guerrilla games", "sucker punch productions", "polyphony digital", "fromsoftware",
    "sega sammy", "sega europe", "sega america", "square enix holdings", "konami holdings", "bandai namco studios",
}
INDIE_PUB_HINTS = {"tinybuild", "coffee stain", "devolver digital", "devolver", "team17", "curve games",
                   "raw fury", "humble games", "daedalic entertainment", "annapurna interactive", "supergiant",
                   "finji", "panic", "adult swim games", "skybound games", "playism", "yacht club games",
                   "thunderful", "soedesco", "headup games", "neon doctrine", "super rare games"}


def parse_date(s):
    m = re.match(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})$", s or "")
    return dt.date(int(m.group(3)), MON[m.group(1)], int(m.group(2))) if m else None


def classify_tier(pub, genres):
    """大厂 / 独立。独立发行巨头明确归独立；genres 含 Indie 归独立；其余按 AAA 名单。"""
    p = (pub or "").lower()
    if any(h in p for h in INDIE_PUB_HINTS):
        return "indie"
    if "Indie" in (genres or []):
        return "indie"
    for tok in re.split(r"[,;/]", p):
        t = tok.replace("inc.", "").replace("ltd.", "").replace("llc", "").replace("co.,", "").strip(" .")
        if t in AAA_PUBLISHERS:
            return "aaa"
    return "indie"


def tag_group(t):
    if t in GENERIC_TAGS:
        return None
    return TAG_GROUP.get(t)


def _pct(values, q):
    if not values:
        return 0
    v = sorted(values)
    k = (len(v) - 1) * q
    f, c = int(k), min(int(k) + 1, len(v) - 1)
    return v[f] + (v[c] - v[f]) * (k - f)


def latest_full_steam_date(con):
    """最近一个「已采完」的 Steam 快照日。判据：当日行数 ≥ 前 5 日均值的 90%。
    必要性：每日 08:05 采集开始后 MAX(date) 即变为当天，但当天要 1-2 小时才写完；周报 cron 周一 09:00
    跑，几乎必然落在窗口内——用残缺日当 latest 会让 ~87% 游戏 cur 缺行、7 天增量算不出（与 app.py 同判据）。"""
    try:
        r = con.execute("SELECT MAX(date) FROM daily_stats WHERE platform='steam'").fetchone()
        latest = r[0] if r else None
        if not latest:
            return None
        n = con.execute("SELECT COUNT(*) FROM daily_stats WHERE platform='steam' AND date=?", (latest,)).fetchone()[0]
        prev = con.execute(
            "SELECT date, COUNT(*) FROM daily_stats WHERE platform='steam' AND date<? GROUP BY date ORDER BY date DESC LIMIT 5",
            (latest,)).fetchall()
        if prev and n < sum(x[1] for x in prev) / len(prev) * 0.9:
            return prev[0][0]   # 当天残缺 → 退回前一完整日
        return latest
    except Exception:
        r = con.execute("SELECT MAX(date) FROM daily_stats WHERE platform='steam'").fetchone()
        return r[0] if r else None


def build_report(con, today=None):
    today = today or dt.date.today()
    since = today - dt.timedelta(days=WINDOW_DAYS)
    latest = latest_full_steam_date(con)
    week_ago = None
    if latest:
        week_ago = con.execute(
            "SELECT MAX(date) FROM daily_stats WHERE platform='steam' AND date<=?",
            ((dt.date.fromisoformat(latest) - dt.timedelta(days=7)).isoformat(),)).fetchone()[0]

    pool = []
    for gid, name, name_cn, pub, dev, genres, rd, mj, tags in con.execute(
            """SELECT game_id, name, name_cn, publisher, developer, genres, release_date, meta_json, tags
               FROM games WHERE platform='steam' AND json_extract(meta_json,'$.positive')>0
               AND release_date IS NOT NULL AND tags IS NOT NULL AND tags!=''"""):
        d = parse_date(rd)
        if not d or d < since:
            continue
        m = json.loads(mj or "{}")
        try:
            tg = json.loads(tags)
        except Exception:
            continue
        if isinstance(tg, list):
            tg = {t: 1 for t in tg if isinstance(t, str)}
        if not tg:
            continue
        pool.append({"id": gid, "name": name, "name_cn": name_cn, "pub": pub, "dev": dev,
                     "genres": json.loads(genres) if genres else [], "date": d.isoformat(),
                     "reviews": (m.get("positive") or 0) + (m.get("negative") or 0),
                     "userscore": m.get("userscore") or 0, "price": m.get("price_usd"), "tags": tg})
    if not pool:
        return {"ok": False, "msg": "样本池为空（近 180 天发售+有评论+有 tags 的游戏为 0）"}

    ccu = dict(con.execute("SELECT game_id, ccu FROM daily_stats WHERE platform='steam' AND date=?", (latest,)).fetchall()) if latest else {}
    growth = {}
    if week_ago:
        prev = dict(con.execute("SELECT game_id, reviews_total FROM daily_stats WHERE platform='steam' AND date=?", (week_ago,)).fetchall())
        cur = dict(con.execute("SELECT game_id, reviews_total FROM daily_stats WHERE platform='steam' AND date=?", (latest,)).fetchall())
        for gid, v in cur.items():
            pv = prev.get(gid)
            if v is not None and pv is not None and v > pv:
                growth[gid] = v - pv
    for g in pool:
        g["tier"] = classify_tier(g["pub"], g["genres"])
        g["ccu"] = ccu.get(g["id"])
        g["rev_7d"] = growth.get(g["id"])

    def tier_report(tier):
        gs = [g for g in pool if g["tier"] == tier]
        if not gs:
            return {"n": 0}
        revs = [g["reviews"] for g in gs]
        q = 0.90 if tier == "indie" else 0.75
        thresh = int(_pct(revs, q))
        hits = [g for g in gs if g["reviews"] >= max(thresh, 1)]
        base_rate = len(hits) / len(gs)
        hit_ids = {g["id"] for g in hits}
        tag_games = Counter(); tag_hits = Counter(); tag_rev = Counter(); tag_share = defaultdict(float)
        for g in gs:
            tot = sum(g["tags"].values()) or 1
            for t, v in g["tags"].items():
                if tag_group(t) is None:
                    continue
                tag_games[t] += 1
                tag_rev[t] += g["reviews"]
                tag_share[t] += v / tot
                if g["id"] in hit_ids:
                    tag_hits[t] += 1
        dirs = []
        for t, n in tag_games.items():
            if n < MIN_GAMES:
                continue
            hr = tag_hits[t] / n
            dirs.append({"tag": t, "group": tag_group(t), "games": n, "hits": tag_hits[t],
                         "hit_rate": round(hr, 3), "lift": round(hr / base_rate, 2) if base_rate else None,
                         "avg_reviews": round(tag_rev[t] / n, 1), "share": round(tag_share[t], 1)})
        dirs.sort(key=lambda x: (-(x["lift"] or 0), -x["hits"], -x["games"]))
        top_games = sorted(hits, key=lambda g: -g["reviews"])[:20]
        bands = [(0, 0, "免费"), (0.01, 9.99, "$0-10"), (10, 19.99, "$10-20"), (20, 29.99, "$20-30"), (30, 59.99, "$30-60"), (60, 99999, "$60+")]
        pb = []
        for lo, hi, lab in bands:
            bs = [g for g in gs if g["price"] is not None and lo <= g["price"] <= hi]
            us = [g["userscore"] for g in bs if g["userscore"] > 0]
            pb.append({"band": lab, "n": len(bs), "hits": sum(1 for g in bs if g["id"] in hit_ids),
                       "avg_us": round(sum(us) / len(us), 1) if us else None})
        us_all = [g["userscore"] for g in gs if g["userscore"] > 0]
        return {
            "n": len(gs), "hit_thresh": thresh, "n_hits": len(hits), "hit_rate": round(base_rate, 3),
            "p50": int(_pct(revs, .5)), "p90": int(_pct(revs, .9)), "max": max(revs),
            "avg_us": round(sum(us_all) / len(us_all), 1) if us_all else None,
            "n_us": len(us_all), "with_ccu": sum(1 for g in gs if g["ccu"]), "with_growth": sum(1 for g in gs if g["rev_7d"]),
            "directions": dirs[:40],
            "top_games": [{k: g[k] for k in ("id", "name", "name_cn", "pub", "date", "reviews", "userscore", "price", "ccu", "rev_7d", "genres")}
                          | {"tags_top": [t for t, _ in sorted(g["tags"].items(), key=lambda x: -x[1])[:5]]} for g in top_games],
            "price_bands": pb,
        }

    indie = tier_report("indie")
    aaa = tier_report("aaa")

    def conclusions(rep, label):
        out = []
        if not rep.get("n"):
            return out
        q = "p90" if label == "独立" else "p75"
        out.append(f"{label}样本 {rep['n']} 款（近 {WINDOW_DAYS} 天发售、评论≥1、有玩家标签）。爆款阈值=评论数 ≥ 池内 {q}（≥{rep['hit_thresh']} 评），命中 {rep['n_hits']} 款（{rep['hit_rate']:.0%}）；评论中位 {rep['p50']}、p90 {rep['p90']}。")
        for grp in ("玩法", "题材", "氛围"):
            ds = [d for d in rep["directions"] if d["group"] == grp and d["hits"] >= 2 and d["lift"] and d["lift"] > 1]
            if ds:
                s = "；".join(f"{d['tag']}（{d['hits']}/{d['games']} 命中，{d['lift']}×）" for d in ds[:4])
                out.append(f"{grp}方向提升度最高：{s}。（提升度=该方向命中率÷{label}全池命中率）")
        weak = [d for d in rep["directions"] if d["games"] >= 15 and d["lift"] and d["lift"] < 0.5]
        if weak:
            out.append("样本 ≥15 且提升度 <0.5× 的方向（本期出爆款明显偏少）：" + "、".join(d["tag"] for d in weak[:6]) + "。")
        pb = [b for b in rep["price_bands"] if b["n"] >= 5]
        if pb:
            best = max(pb, key=lambda b: b["hits"])
            out.append(f"定价带：爆款最多的是「{best['band']}」（{best['n']} 款中 {best['hits']} 款达阈值）；各带均好评率见下表（只计有评分样本）。")
        if rep["with_ccu"] < rep["n"]:
            out.append(f"当前在线/7 天增量只覆盖 Valve 日快照内 {rep['with_ccu']}/{rep['n']} 款，其余显示 —，不估算。")
        return out

    report = {
        "ok": True, "week": today.isoformat(), "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "window_days": WINDOW_DAYS, "snapshot_date": latest,
        "growth_window": [week_ago, latest] if week_ago else None,
        "pool_size": len(pool), "n_indie": indie.get("n", 0), "n_aaa": aaa.get("n", 0),
        "thresholds": {"indie_p90": indie.get("hit_thresh"), "aaa_p75": aaa.get("hit_thresh")},
        "indie": indie, "aaa": aaa,
        "conclusions": {"indie": conclusions(indie, "独立"), "aaa": conclusions(aaa, "大厂")},
        "method": ("样本=近180天发售+评论≥1+有SteamSpy玩家投票标签；爆款=评论数≥池内分位阈值（独立p90/大厂p75），是规模指标非品质判断；"
                   "方向提升度 lift=该标签样本爆款命中率÷全池命中率（>1 为更易出爆款），样本<8 的标签不列；"
                   "泛标签（Singleplayer/Action/3D 等 >25% 游戏都有）排除；独立=genres含Indie或发行商为独立发行巨头，"
                   "大厂=发行商精确命中 AAA 名单且非 Indie；当前在线/7天增量只覆盖 Valve 日快照内游戏；全部真实观测，不做估算"),
    }
    return report


def save_report(con, report):
    con.execute("""CREATE TABLE IF NOT EXISTS steam_hit_report (
        week TEXT PRIMARY KEY, generated_at TEXT NOT NULL, report_json TEXT NOT NULL)""")
    con.execute("INSERT OR REPLACE INTO steam_hit_report (week, generated_at, report_json) VALUES (?,?,?)",
                (report["week"], report["generated_at"], json.dumps(report, ensure_ascii=False)))
    con.commit()


if __name__ == "__main__":
    week = sys.argv[1] if len(sys.argv) > 1 else None   # 允许 --week=YYYY-MM-DD 覆盖（重跑某期）
    if week and week.startswith("--week="):
        week = week.split("=", 1)[1]
    con = sqlite3.connect(DB, timeout=600)
    con.execute("PRAGMA busy_timeout=600000")
    today = dt.date.fromisoformat(week) if week else dt.date.today()
    rep = build_report(con, today)
    if rep.get("ok"):
        save_report(con, rep)
        print(f"✅ 周报 {rep['week']}：池 {rep['pool_size']}（独立 {rep['n_indie']} / 大厂 {rep['n_aaa']}），阈值 独立≥{rep['thresholds']['indie_p90']} 大厂≥{rep['thresholds']['aaa_p75']}")
        for k in ("indie", "aaa"):
            r = rep[k]
            if not r.get("n"):
                continue
            print(f"  [{k}] 爆款 {r['n_hits']} 款（{r['hit_rate']:.0%}）；方向 Top6 (lift×, 命中/样本):")
            for d in r["directions"][:6]:
                print(f"       {d['tag']:26} {d['lift']}×  {d['hits']}/{d['games']}")
    else:
        print("❌", rep.get("msg"))
