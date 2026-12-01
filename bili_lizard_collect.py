#!/usr/bin/env python3
"""B站 UP 主「独立游戏蜥蜴君」(mid 413703) 推荐游戏采集器。

数据链：
  seasons_series_list  → 12 合集 + 1 系列（每条含 season_id/total/recent_aids）
  season_archives_list → 合集全量视频（需登录 Cookie；未登录只拿到 recent_aids 的 6 条）
  view + tags API      → 标题/简介/播放/点赞/标签
  简介首行「相关游戏：X」+ 标签 → 解析游戏名（不估算，解析不到留空）

Cookie 文件：/home/ubuntu/.config/bili_cookie.txt
  Netscape 格式（浏览器扩展 "Get cookies.txt LOCALLY" 导出）或单行 "k=v; k2=v2"
  必含 SESSDATA（登录态）；buvid3/buvid4/bili_jct 可选
"""
import json, os, re, sqlite3, sys, time, urllib.parse, urllib.request, gzip, ssl
from datetime import datetime

MID = 413703
UP_NAME = '独立游戏蜥蜴君'
DB = '/home/ubuntu/game_site/games.db'
COOKIE_FILE = os.path.expanduser('~/.config/bili_cookie.txt')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36'
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE

# 合集 → 内容类型（研究价值分类；直播回放不入库）
KIND_MAP = {
    39753:  ('recommend', '每周冷门游戏推荐'),
    4748968:('letsplay',  '小游戏Time'),
    603642: ('preview',   '每月独游前瞻'),
    308043: ('recommend', '安利冷门好游戏'),
    526319: ('ranking',   '肉鸽游戏排行榜'),
    4644483:('awards',    '年度独立游戏大赏'),
    478431: ('essay',     '蜥蜴肉鸽杂谈'),
    1740905:('essay',     '独游电台'),
    3984139:('localize',  '独立游戏汉化报告'),
    7707105:('essay',     '独乐乐'),
    7968781:('info',      '转正式/官方中文/DLC 信息'),
    7114070:('guide',     '大巴扎攻略'),
}
# 研究用合集（剔除攻略/信息汇总这类单一游戏或纯资讯）
RESEARCH_KINDS = {'recommend', 'letsplay', 'preview', 'ranking', 'awards', 'essay', 'localize'}

SCHEMA = """
CREATE TABLE IF NOT EXISTS bili_up_videos (
    bvid TEXT PRIMARY KEY,
    up_mid INTEGER NOT NULL,
    up_name TEXT,
    season_id INTEGER,
    season_name TEXT,
    kind TEXT,
    title TEXT NOT NULL,
    description TEXT,
    pub_date TEXT,
    duration INTEGER,
    views INTEGER,
    likes INTEGER,
    tags_json TEXT,
    game_names_json TEXT,
    fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_bili_up_season ON bili_up_videos(season_id);
CREATE INDEX IF NOT EXISTS idx_bili_up_kind ON bili_up_videos(kind);
CREATE TABLE IF NOT EXISTS bili_up_seasons (
    season_id INTEGER PRIMARY KEY,
    up_mid INTEGER,
    name TEXT, ptime TEXT, total INTEGER, description TEXT, fetched_at TEXT
);
"""

def load_cookie():
    if not os.path.exists(COOKIE_FILE):
        return None, 'cookie 文件不存在'
    raw = open(COOKIE_FILE, encoding='utf-8').read()
    pairs = {}
    # Netscape 格式
    for line in raw.splitlines():
        if not line.strip() or line.startswith('#'): continue
        parts = line.split('\t')
        if len(parts) >= 7:
            pairs[parts[5].strip()] = parts[6].strip()
    if not pairs:  # 单行 k=v; k2=v2
        for kv in re.split(r'[;\n]', raw):
            if '=' in kv:
                k, v = kv.split('=', 1); pairs[k.strip()] = v.strip()
    if 'SESSDATA' not in pairs:
        return None, 'cookie 缺 SESSDATA（未登录导出）'
    return '; '.join(f'{k}={v}' for k, v in pairs.items()), None

def getj(url, cookie=None, tmo=20):
    h = {'User-Agent': UA, 'Accept-Encoding': 'gzip', 'Referer': f'https://space.bilibili.com/{MID}',
         'Origin': 'https://space.bilibili.com'}
    if cookie: h['Cookie'] = cookie
    r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=tmo, context=ctx)
    raw = r.read()
    if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
    return json.loads(raw.decode('utf-8', 'replace'))

def check_login(cookie):
    """nav.isLogin 验证登录态真实有效"""
    try:
        j = getj('https://api.bilibili.com/x/web-interface/nav', cookie)
        d = j.get('data') or {}
        return bool(d.get('isLogin')), d.get('uname') or ''
    except Exception as e:
        return False, str(e)[:60]

def seasons(cookie):
    j = getj(f'https://api.bilibili.com/x/polymer/web-space/seasons_series_list?mid={MID}&page_size=20&page_num=1&web_location=333.1387', cookie)
    if j.get('code') != 0: raise RuntimeError(f"seasons_series_list {j.get('code')} {j.get('message')}")
    d = j['data']['items_lists']
    out = []
    for s in d.get('seasons_list', []):
        m = s['meta']; out.append(dict(season_id=m['season_id'], name=m['name'], ptime=m.get('ptime'), total=m['total'], description=m.get('description'), archives=s.get('archives') or []))
    return out

def season_all_archives(season_id, total, cookie):
    """登录态下分页拉合集全量；每页 30"""
    arcs, pn = [], 1
    while True:
        u = (f'https://api.bilibili.com/x/polymer/web-space/season_archives_list?mid={MID}&season_id={season_id}'
             f'&sort_reverse=false&page_num={pn}&page_size=30&web_location=333.1387')
        j = getj(u, cookie)
        if j.get('code') != 0: raise RuntimeError(f"season_archives_list s={season_id} pn={pn} {j.get('code')} {j.get('message')}")
        page = (j.get('data') or {}).get('archives') or []
        if not page: break
        arcs.extend(page)
        if len(arcs) >= total or len(page) < 30: break
        pn += 1; time.sleep(0.6)
    return arcs

GAME_PAT = re.compile(r'相关游戏[:：]\s*(.+)')
STRIP_PAT = re.compile(r'\s*/\s*|\s*[|｜、，,]\s*')

def parse_games(desc, title, tags):
    """游戏名提取：①简介「相关游戏：」②标签（剔除通用标签）③标题【】内。全部是真实文本切分，不估算。"""
    names = []
    if desc:
        m = GAME_PAT.search(desc)
        if m:
            seg = m.group(1).split('\n')[0]
            names += [x.strip() for x in STRIP_PAT.split(seg) if x.strip()]
    generic = {'游戏', '独立游戏', 'STEAM', 'Steam', 'steam', '游戏推荐', '游戏杂谈', '游戏鉴赏家', '安利', '神作', 'RPG', '肉鸽', 'Roguelike', '单机游戏', 'PC游戏', '主机游戏', '独立游戏推荐', '冷门游戏', '推荐宝藏游戏', '小游戏', '直播', '实况', '攻略'}
    names += [t for t in tags if t not in generic and len(t) >= 2 and not t.isdigit()]
    bt = re.findall(r'【([^】]{2,20})】', title)
    names += [x for x in bt if not re.search(r'推荐|安利|实况|前瞻|排行榜|信息|报告|杂谈|电台|更新|上|下|中$', x)]
    seen, uniq = set(), []
    for n in names:
        k = n.lower()
        if k not in seen: seen.add(k); uniq.append(n)
    return uniq

def main():
    cookie, err = load_cookie()
    if cookie:
        ok, who = check_login(cookie)
        print(f'[cookie] 登录态: {"✅ " + who if ok else "❌ " + who}')
        if not ok: cookie = None
    else:
        print(f'[cookie] {err} → 以未登录态运行（仅每合集最近 6 条）')

    con = sqlite3.connect(DB, timeout=300); con.execute('PRAGMA busy_timeout=300000')
    con.executescript(SCHEMA)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ss = seasons(cookie)
    print(f'[seasons] {len(ss)} 个合集/系列')
    n_vid = n_game = n_fallback = 0
    for s in ss:
        sid = s['season_id']
        kind, label = KIND_MAP.get(sid, (None, None))
        con.execute('INSERT OR REPLACE INTO bili_up_seasons VALUES (?,?,?,?,?,?,?)',
                    (sid, MID, s['name'], str(s['ptime'] or ''), s['total'], s['description'] or '', now))
        if kind is None or kind not in RESEARCH_KINDS:
            print(f'  - 跳过 {s["name"]} (kind={kind}, 非研究类)'); continue
        arcs = s['archives']
        if cookie:
            try: arcs = season_all_archives(sid, s['total'], cookie)
            except Exception as e: print(f'  ! 全量分页失败 {e} → 退回 recent_aids'); 
        print(f'  [{kind:9}] {s["name"][3:]:20} total={s["total"]:4} 拿到={len(arcs)}')
        for a in arcs:
            bv = a['bvid']
            try:
                try:
                    v = getj(f'https://api.bilibili.com/x/web-interface/view?bvid={bv}', cookie)
                except Exception as e:
                    # view 被风控(412) → 用 seasons_series_list 嵌入的 archives 兜底（title/pubdate/view 真实）
                    if '412' in str(e) and a.get('title'):
                        st = a.get('stat') or {}
                        con.execute('INSERT OR REPLACE INTO bili_up_videos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (bv, MID, UP_NAME, sid, s['name'], kind, a['title'], '',
                             datetime.fromtimestamp(a['pubdate']).strftime('%Y-%m-%d') if a.get('pubdate') else '',
                             a.get('duration') or 0, st.get('view') or 0, 0, '[]', '[]', now))
                        n_vid += 1; n_fallback += 1
                        continue
                    raise
                if v.get('code') != 0: continue
                d = v['data']; st = d.get('stat', {})
                tg = getj(f'https://api.bilibili.com/x/tag/archive/tags?bvid={bv}', cookie)
                tags = [t.get('tag_name') for t in ((tg.get('data') or [])) if t.get('tag_name')]
                games = parse_games(d.get('desc') or '', d.get('title') or '', tags)
                con.execute('INSERT OR REPLACE INTO bili_up_videos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (bv, MID, UP_NAME, sid, s['name'], kind, d['title'], d.get('desc') or '',
                     datetime.fromtimestamp(d['pubdate']).strftime('%Y-%m-%d'), d.get('duration') or 0,
                     st.get('view') or 0, st.get('like') or 0, json.dumps(tags, ensure_ascii=False),
                     json.dumps(games, ensure_ascii=False), now))
                n_vid += 1; n_game += bool(games)
            except Exception as e:
                print(f'    ! {bv} {str(e)[:50]}')
            time.sleep(0.5)  # 礼貌限速
        con.commit()
    con.commit(); con.close()
    print(f'\n完成：视频 {n_vid} 条（其中兜底入库 {n_fallback} 条，无简介/标签），含游戏名 {n_game} 条')

if __name__ == '__main__':
    main()
