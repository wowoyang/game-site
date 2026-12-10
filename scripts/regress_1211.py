"""game 站本轮改动全量回归：厂商详情 API、游戏详情 500 修复、tags 双格式、genres 空格修复。"""
import json
import urllib.error
import urllib.parse
import urllib.request

BASE = 'http://127.0.0.1:5002'
fails = []


def get(path, timeout=120):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, json.load(r)


def check(name, cond, detail=''):
    print(('  ✅ ' if cond else '  ❌ ') + name + (f'  [{detail}]' if detail else ''))
    if not cond:
        fails.append(name)


def http_ok(path, timeout=120):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b''
    except Exception as e:
        return f'ERR {type(e).__name__}', str(e).encode()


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
check('Klei 4 款/633K/94.8%', (j['n_games'], j['total_reviews'], j['avg_us']) == (4, 632597, 94.8),
      f"{j['n_games']}/{j['total_reviews']}/{j['avg_us']}")
st, j = get('/game/api/steam/indie-dev?dev=' + urllib.parse.quote('Mega Crit'))
st2 = [g for g in j['games'] if g['name'] == 'Slay the Spire 2'][0]
check('userscore=0 脏值显示无评分', st2['userscore'] is None)
check('Early Access 不进类型画像', all('Early Access' not in g['genre_list'] for g in j['games']))
st, j = get('/game/api/steam/indie-dev?dev=' + urllib.parse.quote('不存在的厂商xyz'))
check('不存在厂商 ok=False 带说明', j.get('ok') is False and '库内没有' in j.get('msg', ''))
st, j = get('/game/api/steam/indie-dev?dev=' + urllib.parse.quote('Spirit Crossing 不存在的dev'))
check('任意不存在厂商均 ok=False', j.get('ok') is False)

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

print()
print('结果：%d 项失败 → %s' % (len(fails), fails) if fails else '结果：全部通过')
raise SystemExit(1 if fails else 0)
