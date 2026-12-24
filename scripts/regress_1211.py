"""game 站本轮改动全量回归：厂商详情 API、游戏详情 500 修复、tags 双格式、genres 空格修复、日历星标。
用法：regress_1211.py          → 打线上进程（http://127.0.0.1:5002），验证「已部署」状态
      regress_1211.py --local  → 用 Flask 测试客户端跑工作区代码（服务未重启时验证「待部署」状态）"""
import json
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = 'http://127.0.0.1:5002'
LOCAL = '--local' in sys.argv
if LOCAL:
    sys.path.insert(0, '/home/ubuntu/game_site')
    from app import app as _flask_app
    _client = _flask_app.test_client()
fails = []
# 线上经 _GamePrefix 中间件剥掉 /game 前缀再转给 app（app 内路由是 /api/...）；测试客户端直打 app → 需等价剥前缀
_LOCAL_PREFIX = '/game'


def _local_path(p):
    """等价于 _GamePrefix 中间件：/game/api/x → /api/x；/game → /；其他原样。"""
    if p == _LOCAL_PREFIX:
        return '/'
    if p.startswith(_LOCAL_PREFIX + '/'):
        return p[len(_LOCAL_PREFIX):]
    return p


def get(path, timeout=120):
    if LOCAL:
        r = _client.get(_local_path(path))
        j = r.get_json(silent=True)
        if j is None:   # 非 JSON 响应（如 500 HTML）→ 如实带状态码与正文片段，调用方用 .get 时自然失败
            return r.status_code, {'ok': False, '__non_json': r.data[:120].decode('utf-8', 'replace')}
        return r.status_code, j
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, json.load(r)


def check(name, cond, detail=''):
    print(('  ✅ ' if cond else '  ❌ ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        fails.append(name)


def http_ok(path, timeout=120):
    if LOCAL:
        r = _client.get(_local_path(path))
        return r.status_code, r.data
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b''
    except Exception as e:
        return f'ERR {type(e).__name__}', str(e).encode()


print(f'（模式：{"工作区代码 --local" if LOCAL else "线上进程 " + BASE}）')


print('══ A. 游戏详情页 500 修复（修前 Rust/Silksong/Hollow Knight 全 500）══')
for gid, nm in [(252490, 'Rust'), (1030300, 'Silksong'), (367520, 'Hollow Knight'),
                (1677110, 'Lightyear Frontier（tags 为列表格式）'), (2015050, 'Tattie Bogle（列表+曾带空格 genres）')]:
    try:
        st, j = get(f'/game/api/game/steam/{gid}')
        g = j.get('game') or j
        sim = j.get('similar') or g.get('similar') or []
        check(f'{nm} 详情 200 且有数据', st == 200 and j.get('ok', True) and bool(g.get('name')),
              f"name={g.get('name')!r} similar={len(sim)}")
    except urllib.error.HTTPError as e:
        check(f'{nm} 详情', False, f'HTTP {e.code}')

print('\n══ B. 相似游戏：tags 为列表的游戏也能算（修前崩）══')
st, j = get('/game/api/game/steam/1677110')
sim = j.get('similar') or (j.get('game') or {}).get('similar') or []
check('Lightyear Frontier 相似游戏列表可返回（可为空但不应 500）', isinstance(sim, list), f'n={len(sim)}')
st, j = get('/game/api/game/steam/252490')
sim = j.get('similar') or (j.get('game') or {}).get('similar') or []
check('Rust 相似游戏非空且 Jaccard 合理', len(sim) > 0 and all(0 < s['jaccard'] <= 1 for s in sim),
      f'n={len(sim)} top={sim[:2]}')

print('\n══ C. 标签聚合接口（三处 .items() 加了防御）══')
for path in ['/game/api/steam-relations?top=60', '/game/api/steam-relations?top=15',
             '/game/api/steam/indie-research']:
    st, body = http_ok(path, timeout=180)
    check(f'{path[:46]} 200', st == 200, f'HTTP {st} {len(body):,}B')

print('\n══ D. 明细页 tag_list（列表格式不再崩、不显示下标）══')
st, j = get('/game/api/steam-universe?platform=steam&q=Lightyear&size=5')
gs = j.get('games') or []
tgt = [g for g in gs if str(g.get('game_id')) == '1677110']
check('明细接口可查到 Lightyear Frontier', bool(tgt), f'命中 {len(tgt)}')
if tgt:
    tl = tgt[0].get('tag_list')
    check('tag_list 是标签名数组（非 ["0","Farming Sim"...]）',
          isinstance(tl, list) and tl and all(isinstance(x, str) and not x.isdigit() for x in tl),
          f'tag_list={tl}')
    gr = tgt[0].get('genres')
    check('genres 项无前导空格', isinstance(gr, list) and all(x == x.strip() for x in gr), f'genres={gr}')

print('\n══ E. 厂商详情 API（本轮新功能 + 修后断言）══')
st, j = get('/game/api/steam/indie-dev?dev=' + urllib.parse.quote('Klei Entertainment'))
check('Klei 200', st == 200 and j.get('ok') is True)
# 评论数每天自然增长（12-11 验收 632,597 → 12-24 实测 633,363）→ 用「款数精确 + 评论数区间 + 好评率」断言，
# 区间下限 = 验收值，上限留 30% 余量（增长超此说明口径变了，值得人工看）
_tr = j.get('total_reviews') or 0
check('Klei 4 款 / 评论数≥验收值 / 好评率 94.8%',
      j.get('n_games') == 4 and 632597 <= _tr <= 632597 * 1.3 and j.get('avg_us') == 94.8,
      f"{j.get('n_games')}/{_tr}/{j.get('avg_us')}")
st, j = get('/game/api/steam/indie-dev?dev=' + urllib.parse.quote('Mega Crit'))
_st2 = [g for g in (j.get('games') or []) if g.get('name') == 'Slay the Spire 2']
check('Mega Crit 可查且含 Slay the Spire 2', j.get('ok') is True and len(_st2) == 1,
      f"ok={j.get('ok')} n_games={j.get('n_games')} 命中={[g.get('name') for g in (j.get('games') or [])]}")
if _st2:
    st2 = _st2[0]
    check('userscore=0 脏值显示无评分', st2['userscore'] is None)
    check('Early Access 不进类型画像', all('Early Access' not in g['genre_list'] for g in j['games']))
st, j = get('/game/api/steam/indie-dev?dev=' + urllib.parse.quote('不存在的厂商xyz'))
check('不存在厂商 ok=False 带说明', j.get('ok') is False and '库内没有' in j.get('msg', ''))
st, j = get('/game/api/steam/indie-dev?dev=' + urllib.parse.quote('Spirit Crossing 不存在的dev'))
check('任意不存在厂商均 ok=False', j.get('ok') is False)

print('\n══ H. 快照基准日完整性（12-11 修复：采集窗口内 MAX(date) 漏掉 88% 游戏）══')
# 判据：基准日必须是「已采完」的 Steam 快照日——当日行数 ≥ 前 5 日均值的 90%
st, j = get('/game/api/steam/indie-research')
base_date = j.get('date')
check('indie-research 返回基准快照日', isinstance(base_date, str) and len(base_date) == 10, f'date={base_date}')
if base_date:
    con = sqlite3.connect('file:/home/ubuntu/game_site/games.db?mode=ro', uri=True, timeout=300)
    rows = con.execute("""SELECT date, COUNT(*) n FROM daily_stats
        WHERE platform='steam' GROUP BY date ORDER BY date DESC LIMIT 8""").fetchall()
    con.close()
    n_base = next((r[1] for r in rows if r[0] == base_date), None)
    prior = [r[1] for r in rows if r[0] < base_date][:5]
    avg_prior = sum(prior) / len(prior) if prior else 0
    latest_row = rows[0] if rows else None
    print(f'     基准日 {base_date} 行数 {n_base:,} | MAX(date)={latest_row[0]} 行数 {latest_row[1]:,} | 前 5 日均值 {avg_prior:,.0f}')
    check('基准日行数 ≥ 前 5 日均值的 90%（是完整快照）', n_base is not None and avg_prior > 0 and n_base >= avg_prior * 0.9,
          f'{n_base} vs {avg_prior:.0f}')
    check('基准日 = MAX(date) 或 MAX(date) 确实未采完（退回是合理行为）',
          base_date == latest_row[0] or latest_row[1] < avg_prior * 0.9,
          f'base={base_date} max={latest_row[0]} max_n={latest_row[1]}')
# Rocket League：userscore=0 脏值 / price 空 —— 接口原样返回，前端须归一为「未返回」而非「0%」「$null」
st, j = get('/game/api/game/steam/252950')
m = ((j.get('game') or {}).get('meta') or {})
check('Rocket League 详情接口 userscore 原样为 0（前端归一为「未返回」）', m.get('userscore') == 0,
      f"userscore={m.get('userscore')} positive={m.get('positive')}")
check('Rocket League 详情接口 price_usd 为空（前端显示「未返回」）', m.get('price_usd') is None,
      f"price_usd={m.get('price_usd')}")

print('\n══ F. Indie 筛选修复（40 款曾因 " Indie" 带空格被漏）══')
st, j = get('/game/api/steam-universe?platform=steam&genre=Indie&size=1')
tot = j.get('total')
print(f'     Indie 筛选总数 = {tot:,}' if isinstance(tot, int) else f'     Indie 筛选返回键 = {list(j.keys())}')
check('Indie 筛选接口 200 且返回总数', isinstance(tot, int) and tot > 0, f'total={tot}')
# 这 40 款的样本：Spirit Crossing(2321960) / Tattie Bogle(2015050) / Dungeon Sweeper(3282820)
for gid, nm in [(2321960, 'Spirit Crossing'), (2015050, 'Tattie Bogle'), (3282820, 'Dungeon Sweeper')]:
    st, j = get(f'/game/api/steam-universe?platform=steam&genre=Indie&q={urllib.parse.quote(nm)}&size=10')
    gs = j.get('games') or []
    hit = [g for g in gs if str(g.get('game_id')) == str(gid)]
    check(f'「{nm}」现在能被独立筛选命中', bool(hit), f'返回 {[g.get("name") for g in gs][:4]}')

print('\n══ G. 首页/新发售/预发售未受影响 ══')
for path in ['/game/api/new-releases?days=7', '/game/api/upcoming', '/game/?_v=30', '/game/steam?_v=30']:
    st, body = http_ok(path, timeout=120)
    check(f'{path[:40]} 200', st == 200, f'HTTP {st}')

print('\n══ I. 日历大作星标（★=大厂发行新作；怀旧复刻排除）══')
# 用 2026-10 做固定样本：当月已知 6 款 ★（NBA 2K27 在 9 月，此处验证 10 月的 6 款与 EA 老库排除）
st, j = get('/game/api/new-releases/cal?month=2026-10')
days = {d['date']: d for d in (j.get('days') or [])}
check('日历端点带 star_n 字段', all('star_n' in d for d in j.get('days') or []))
oct_stars = sorted((d_, x['star_n'], [g['name'] for g in x['star_list']]) for d_, x in days.items() if x['star_n'])
check('2026-10 共 6 款 ★ 分布在 5 天', sum(x[1] for x in oct_stars) == 6 and len(oct_stars) == 5,
      f"{len(oct_stars)} 天 {sum(x[1] for x in oct_stars)} 款")
check('10-22 = FINAL FANTASY RESONANCE + ONE PIECE（2 款）',
      days.get('2026-10-22', {}).get('star_n') == 2 and any('FINAL FANTASY' in n for n in days['2026-10-22']['stars']))
st, j = get('/game/api/new-releases/cal?month=2026-11')
d1105 = next((d for d in j.get('days') or [] if d['date'] == '2026-11-05'), {})
check('2026-11-05 EA 老库 24 款被排除（★≤1）', d1105.get('star_n', 99) <= 1, f"★{d1105.get('star_n')} {d1105.get('stars')}")
st, j = get('/game/api/new-releases?date=2026-11-05')
gs = [g for d in j.get('by_day') or [] for g in d.get('games') or []]
ult = [g for g in gs if 'Ultima' in (g.get('name') or '')]
check('明细行带 star 字段', all('star' in g for g in gs))
check('Ultima 各行 star=False 且 why 写明怀旧复刻', bool(ult) and all(g['star'] is False and '怀旧复刻' in (g.get('star_why') or '') for g in ult),
      f'{len(ult)} 行')
st, j = get('/game/api/upcoming')
check('预售售后端带 star / star_cal 字段（未富化时全 False）',
      all('star' in g for g in j.get('items') or []) and 'star_cal' in j)

print()
print('结果：%d 项失败 → %s' % (len(fails), fails) if fails else '结果：全部通过')
raise SystemExit(1 if fails else 0)