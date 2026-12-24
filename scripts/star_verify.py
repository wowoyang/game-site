"""星标功能后端核验：用 Flask 测试客户端真实执行端点（不经 systemd 进程，代码路径与库完全相同）。
重点核对：①星打在谁身上（逐款列出，人工判口径）②被 Retro 规则排除的是谁③列表行 star 字段④性能。"""
import sys
import time

sys.path.insert(0, '/home/ubuntu/game_site')
from app import app  # noqa: E402

c = app.test_client()


def get(p):
    t = time.time()
    r = c.get(p)
    ms = (time.time() - t) * 1000
    assert r.status_code == 200, (p, r.status_code, r.data[:200])
    return r.get_json(), ms


print('═══ ① 已发售日历：近 4 个月逐月星标 ═══')
for mo in ('2026-09', '2026-10', '2026-11', '2026-12'):
    j, ms = get(f'/api/new-releases/cal?month={mo}')
    tot = sum(x['star_n'] for x in j['days'])
    print(f"\n{mo}  本月 {j['month_total']} 款新发售 · ★ {tot} 款 · {ms:.0f}ms")
    for x in j['days']:
        if x['star_n']:
            names = ' ｜ '.join(f"{g['name_cn'] or g['name']}〔{g['publisher'][:18]}〕" for g in x['star_list'])
            print(f"   {x['date']}  ★{x['star_n']}  当日共 {x['count']} 款   {names}")

print('\n═══ ② 11-05 那格：EA 老库是否被正确排除 ═══')
j, _ = get('/api/new-releases/cal?month=2026-11')
d1105 = next(x for x in j['days'] if x['date'] == '2026-11-05')
print(f"   2026-11-05 当日 {d1105['count']} 款，★ {d1105['star_n']} 款 → {d1105['stars']}")
assert d1105['star_n'] <= 1, 'EA 老库未被排除！'

print('\n═══ ③ 列表行 star 字段（按天精确查 11-05 与 10-22）═══')
for day in ('2026-11-05', '2026-10-22', '2026-12-03'):
    j, ms = get(f'/api/new-releases?date={day}')
    gs = [g for d in j['by_day'] for g in d['games']]
    st = [g for g in gs if g.get('star')]
    print(f"\n   {day}  共 {len(gs)} 款 · ★ {len(st)} 款 · {ms:.0f}ms")
    for g in gs[:40]:
        if g.get('publisher') and ('Electronic Arts' in (g.get('publisher') or '') or g.get('star')):
            print(f"      star={str(g.get('star')):5}  {g['name_cn'] or g['name'][:30]:30} | {(g.get('publisher') or '')[:16]:16} | why={g.get('star_why')}")
    assert all('star' in g for g in gs), '列表行缺 star 字段'

print('\n═══ ④ 预售售后端（当前 publisher 覆盖 0%，应 0 星且不报错）═══')
j, ms = get('/api/upcoming')
print(f"   items {len(j['items'])} · ★ {sum(1 for g in j['items'] if g.get('star'))} 款 · star_cal={j.get('star_cal')} · {ms:.0f}ms")
no_pub = sum(1 for g in j['items'] if not g.get('publisher'))
print(f"   publisher 未采集 {no_pub}/{len(j['items'])}（富化缺口，如实）")
print('\n全部断言通过 ✅')
