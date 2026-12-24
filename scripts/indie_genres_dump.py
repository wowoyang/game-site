"""新端点 indie-genres 实测：先看真实数字，再写前端文案。"""
import json
import time
import urllib.request

t0 = time.time()
with urllib.request.urlopen('http://127.0.0.1:5002/game/api/steam/indie-genres', timeout=120) as r:
    raw = r.read()
    st = r.status
j = json.loads(raw)
print(f'HTTP {st} | {len(raw):,} B | {time.time() - t0:.2f}s | ok={j.get("ok")}')
print(f'样本 n={j["n"]:,} | p50={j["rev_p50"]} p75={j["rev_p75"]} p90={j["rev_p90"]} p99={j["rev_p99"]:,}')
print(f'总评论 {j["rev_total"]:,} | ≥1K评 {j["hit_1k"]:,} ({j["hit_1k"] / j["n"]:.2%}) | ≥10K评 {j["hit_10k"]:,} ({j["hit_10k"] / j["n"]:.2%})')
print(f'全池 ≥1K 率 base={j["base_k1_rate"]}')

print('\n══ 1. 类型 × 规模（含该类型 / 排他）══')
print(f'{"类型":20}{"款数":>7}{"≥1K率":>8}{"lift":>6}{"≥10K率":>8}{"中位":>6}{"均":>7}{"总评论":>12}{"均好评":>7}{"排他款":>6}{"排他≥1K率":>9}')
for d in j['genres']:
    a, s = d['all'], d['solo']
    print(f'{d["g"]:20}{a["n"]:>7,}{a["k1_rate"]:>8.2%}{a["lift_1k"]:>6}{a["k10_rate"]:>8.2%}{a["p50"]:>6}{a["mean"]:>7,.0f}{a["sum"]:>12,}{str(a["avg_us"]):>7}'
          f'{(s or {}).get("n", 0):>6,}{(s or {}).get("k1_rate", 0):>9.2%}')

print('\n══ 2. 规模分桶 ══')
tb = sum(b['n'] for b in j['rev_buckets'])
ts = sum(b['sum'] for b in j['rev_buckets'])
for b in j['rev_buckets']:
    print(f'  {b["label"]:9} {b["n"]:>7,} {b["n"] / tb:>7.2%}   评论 {b["sum"]:>13,} {b["sum"] / ts:>7.2%}')

print('\n══ 3. 发行模式 ══')
for p in j['publishing']:
    print(f'  {p["label"]:6} n={p["n"]:,} ≥1K率={p["k1_rate"]:.2%} lift={p["lift_1k"]} ≥10K={p["k10"]:,}(占爆款 {p["k10_share"]:.1%}) 中位={p["p50"]} 均好评={p["avg_us"]}')
print(f'  发行商未知 {j["n_pub_unknown"]:,}')

print('\n══ 4. 定价 × 规模 ══')
for p in j['price_scale']:
    print(f'  {p["label"]:7} n={p["n"]:>7,} ≥1K率={p["k1_rate"]:.2%} lift={p["lift_1k"]:>5} ≥10K={p["k10"]:>4,} 中位评论={p["p50"]:>6} 好评中位={p["p50_us"]}')

print('\n══ 5. 年份（同等积累期 ≥730 天；2025-06 后库内不全已剔除）══')
ym = j['year_meta']
print(f'  范围 {ym["min"]}–{ym["max"]} | 剔除 2025 后 {ym["n_excluded_after_cutoff"]:,} 款 | 剔除不满 {ym["min_age_days"]} 天 {ym["n_excluded_under_age"]:,} 款')
for y in j['by_year_scale']:
    print(f'  {y["y"]} n={y["n"]:,} 中位={y["p50"]:>5} p90={y["p90"]:>6,} ≥1K率={y["k1_rate"]:.2%} ≥10K={y["k10"]}')

print('\n══ 5b. 稳健性对照（仅 2025-05 及之前发售的稳定子集）══')
sc = j.get('stable_check') or {}
print(f'  稳定子集 n={sc.get("n", 0):,} base≥1K率={sc.get("base_k1_rate", 0):.2%}   （全池 base={j["base_k1_rate"]:.2%}）')
print(f'  {"类型":20}{"全池lift":>9}{"稳定lift":>9}{"全池n":>8}{"稳定n":>8}   判定')
for d in j['genres']:
    s = (sc.get('genres') or {}).get(d['g'])
    if s:
        same_sign = (d['all']['lift_1k'] - 1) * (s['lift_1k'] - 1) > 0 or abs(d['all']['lift_1k'] - 1) < 0.1
        rank_ok = abs(d['all']['lift_1k'] - s['lift_1k']) <= 0.35
        print(f'  {d["g"]:20}{d["all"]["lift_1k"]:>9}{s["lift_1k"]:>9}{d["all"]["n"]:>8,}{s["n"]:>8,}   {"一致" if same_sign and rank_ok else "⚠ 偏移"}')
    else:
        print(f'  {d["g"]:20}{d["all"]["lift_1k"]:>9}{"—":>9}{d["all"]["n"]:>8,}{"<50":>8}')
print('  发行模式:')
for p in j['publishing']:
    k = 'self' if p['label'] == '自发行' else 'external'
    s = (sc.get('publishing') or {}).get(k)
    print(f'    {p["label"]:6} 全池 lift={p["lift_1k"]}  稳定 lift={s["lift_1k"] if s else "—"}')
print('  定价:')
for p in j['price_scale']:
    s = (sc.get('price') or {}).get(p['label'])
    print(f'    {p["label"]:7} 全池 lift={p["lift_1k"]:>5}  稳定 lift={s["lift_1k"] if s else "—"}')

print('\n══ 6. 玩法标签 ══')
m = j['tags_meta']
print(f'  覆盖 {m["n_pool"]:,}/{j["n"]:,} = {m["coverage"]:.1%} | 池内 base ≥1K 率={m["base_k1_rate"]:.2%} | 满足 n≥40 的标签 {j["tags_all"]} 个')
print('  Top:')
for t in j['tags_top']:
    print(f'    {t["label"][:28]:28} n={t["n"]:>5,} ≥1K率={t["k1_rate"]:.2%} lift={t["lift_1k"]}')
print('  Bottom:')
for t in j['tags_bottom']:
    print(f'    {t["label"][:28]:28} n={t["n"]:>5,} ≥1K率={t["k1_rate"]:.2%} lift={t["lift_1k"]}')

print('\n══ 7. 各类型头部代表作 ══')
for g, lst in j['genre_top'].items():
    print(f'  [{g}] ' + ' | '.join(f'{x["name"][:16]}({x["rev"]:,})' for x in lst[:3]))
