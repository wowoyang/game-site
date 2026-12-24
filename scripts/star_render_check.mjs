// 星标前端渲染验证（Node，无浏览器）：把 index.html 的真实内联脚本整块放进 DOM 桩执行（不抽取函数，
// 避免正则截断），再用真实 API 数据驱动渲染函数，核对 ★ 出现的位置、title 文案、非大作行是否干净。
// 用法: node scripts/star_render_check.mjs <cal.json> <list.json> <list1105.json> <uc.json>
import fs from 'node:fs';
import vm from 'node:vm';

const html = fs.readFileSync('/home/ubuntu/game_site/templates/index.html', 'utf8');
const [calP, listP, list1105P, ucP] = process.argv.slice(2);
const cal = JSON.parse(fs.readFileSync(calP, 'utf8'));
const list = JSON.parse(fs.readFileSync(listP, 'utf8'));
const list1105 = JSON.parse(fs.readFileSync(list1105P, 'utf8'));
const uc = JSON.parse(fs.readFileSync(ucP, 'utf8'));

const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const src = scripts.sort((a, b) => b.length - a.length)[0];
const fails = [];
const check = (name, ok, detail = '') => {
  console.log((ok ? '  ✅ ' : '  ❌ ') + name + (detail ? '  ' + detail : ''));
  if (!ok) fails.push(name);
};

// ---- 极简 DOM 桩：足够让顶层副作用（事件绑定等）不抛错 ----
function mkEl(tag) {
  const el = { tagName: tag, className: '', _html: '', dataset: {}, style: {}, children: [], value: '',
    classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); } },
    appendChild(c) { this.children.push(c); return c; }, querySelectorAll() { return []; }, querySelector() { return null; },
    addEventListener() {}, removeEventListener() {}, setAttribute() {}, getAttribute() { return null; },
    insertAdjacentHTML() {}, focus() {}, closest() { return null; }, remove() {} };
  Object.defineProperty(el, 'innerHTML', { get() { return this._html; }, set(v) { this._html = String(v); this.children = []; } });
  Object.defineProperty(el, 'innerText', { get() { return this._html.replace(/<[^>]+>/g, ''); }, set(v) { this._html = String(v); } });
  return el;
}
const ids = ['nr-calendar', 'nr-body', 'uc-body', 'uc-cal-nav', 'cal-year', 'cal-month', 'uc-year', 'uc-month', 'uc-count',
  'uc-fetched', 'nr-scope-note', 'nr-days', 'nr-tab', 'uc-view', 'nr-filters', 'modal', 'nr-yoy', 'nr-yoy-box'];
const els = {};
for (const id of ids) els[id] = mkEl('div');
const document = {
  getElementById: id => els[id] || (els[id] = mkEl('div')),
  querySelector: () => mkEl('div'), querySelectorAll: () => [],
  createElement: t => mkEl(t), addEventListener() {}, body: mkEl('body'), documentElement: mkEl('html'),
  readyState: 'complete',
};
const window = { addEventListener() {}, location: { hash: '', search: '', href: 'http://x/' }, innerWidth: 1200, matchMedia: () => ({ matches: false, addEventListener() {} }) };
const ctx = { document, window, console, setTimeout, clearTimeout, setInterval, clearInterval, fetch: async () => ({ json: async () => ({}) }),
  NR_MONTH_CN: ['1月', '2月', '3月', '4月', '5月', '6月', '7月', '8月', '9月', '10月', '11月', '12月'], localStorage: { getItem: () => null, setItem() {} } };
vm.createContext(ctx);
try {
  vm.runInContext(src, ctx);
  check('整块内联脚本在桩环境执行无异常', true);
} catch (e) {
  // 顶层副作用（如 WebGL/图表库缺失）不应阻断本验证；记录但继续，只要被测函数存在即可
  console.log('  ℹ️ 顶层执行抛出（不阻断）：' + String(e && e.message).slice(0, 120));
}
const run = (code) => vm.runInContext(code, ctx);
const getHtml = id => run('$(' + JSON.stringify(id) + ').innerHTML');
const need = ['esc', 'nameHtml', 'platBadge', 'nrHeat', 'nrRenderCal', 'nrRenderList', 'ucItem', 'ucRenderCal', 'ucAiTag', 'ucDaysLeft', 'ucRenderList'];
const missing = need.filter(n => typeof ctx[n] !== 'function');
// `$` 是顶层 const（词法声明不挂到 context 对象）→ 单独用 run 探测
check('被测函数全部存在', missing.length === 0 && run('typeof $') === 'function', missing.length ? '缺: ' + missing.join(',') : '');
if (missing.length) { console.log('无法继续'); process.exit(1); }

console.log('\n═══ A. 已发售日历格（2026-10，API 说 ★6 款 / 5 天）═══');
ctx.__cal = cal; ctx.__list = list; ctx.__list1105 = list1105; ctx.__uc = uc;
run('NR_STATE.month="2026-10";NR_STATE.date=null;NR_STATE.f=new Set()');
// nrRenderCal 是 async（内部 await fetch）→ 必须 await 完成再读 innerHTML
run('fetch=async(u)=>({json:async()=>String(u).includes("new-releases/cal")?__cal:{}})');
await run('nrRenderCal()');
const calHtml = getHtml('nr-calendar');
const apiStarDays = cal.days.filter(d => d.star_n).map(d => d.date);
const htmlStarDays = [...calHtml.matchAll(/class="cal-day star[^"]*" data-date="([^"]+)"/g)].map(m => m[1]);
check('带星格的日期 = API star 日期', JSON.stringify(apiStarDays) === JSON.stringify(htmlStarDays), htmlStarDays.join(','));
check('★ 元素数 = 带星日期数（多星日合并为一颗带角标）', (calHtml.match(/cal-star/g) || []).length === apiStarDays.length, '实际 ' + (calHtml.match(/cal-star/g) || []).length + ' / 日期 ' + apiStarDays.length);
const m1022 = calHtml.match(/data-date="2026-10-22" title="([^"]+)"/);
check('10-22 tooltip 列出 2 款（含发行商）', !!(m1022 && m1022[1].includes('FINAL FANTASY RESONANCE') && m1022[1].includes('ONE PIECE') && m1022[1].includes('Square Enix')), m1022 ? m1022[1].slice(0, 150) : '无');
check('10-22 多星带数字角标 data-n=2', /class="cal-star n" data-n="2"/.test(calHtml));
check('说明行写出本月星数', /★ 本月 6 款大作发售/.test(calHtml));
check('日历格仍保留热力背景与计数（未破坏原渲染）', /style="background:/.test(calHtml) && /class="n">85</.test(calHtml));

console.log('\n═══ B. 已发售明细行 10-22（★2 / 85 款）═══');
run('NR_DATA=__list');
run('nrRenderList()');
const listHtml = getHtml('nr-body');
check('列表行 ★ 数 = 2', (listHtml.match(/class="uc-star"/g) || []).length === 2, '实际 ' + (listHtml.match(/class="uc-star"/g) || []).length);
check('★ 的 title 写明依据', /class="uc-star" title="★ 大厂发行新作（发行商命中 AAA 名单）"/.test(listHtml));
check('大作行显示发行商', /发行：Square Enix/.test(listHtml) && /发行：Bandai Namco Ent/.test(listHtml));
check('「发行：」只在大作行出现 2 次（非大作行无噪音）', (listHtml.match(/发行：/g) || []).length === 2, '实际 ' + (listHtml.match(/发行：/g) || []).length);
check('表格行数仍为 85（未破坏原渲染）', (listHtml.match(/<tr>/g) || []).length === 86, '实际 ' + (listHtml.match(/<tr>/g) || []).length + '（含表头）');

console.log('\n═══ C. 11-05 那天：EA 老库 24 款必须 0 星 ═══');
run('NR_DATA=__list1105');
run('nrRenderList()');
const h1105 = getHtml('nr-body');
check('265 行里 ★ 只有 1 个（K-Pop Rising）', (h1105.match(/class="uc-star"/g) || []).length === 1, '实际 ' + (h1105.match(/class="uc-star"/g) || []).length);
check('K-Pop Rising 行带星', /uc-star" title="[^"]*">★<\/span>[^<]*<\/div>[\s\S]{0,80}K-Pop Rising|★<\/span><\/div><div class="gname"[^>]*>[^<]*K-Pop Rising/.test(h1105) || /uc-star[\s\S]{0,400}K-Pop Rising/.test(h1105));
const ultimaBlocks = h1105.split('<tr>').filter(b => /Ultima/.test(b));
check('Ultima 各行均无 ★', ultimaBlocks.length > 0 && ultimaBlocks.every(b => !/uc-star/.test(b)), '检查 ' + ultimaBlocks.length + ' 行');
const wcBlocks = h1105.split('<tr>').filter(b => /Wing Commander|Crusader|Strike Commander|Theme Hospital|暴力摩托/.test(b));
check('Wing Commander/Crusader/Theme Hospital/暴力摩托 行均无 ★', wcBlocks.length > 0 && wcBlocks.every(b => !/uc-star/.test(b)), '检查 ' + wcBlocks.length + ' 行');
check('「发行：」只出现 1 次（只在大作行）', (h1105.match(/发行：/g) || []).length === 1, '实际 ' + (h1105.match(/发行：/g) || []).length);

console.log('\n═══ D. 预发售日历 + 列表（当前 publisher 0% → 应 0 星、不报错、名字照常渲染）═══');
run('UC_DATA=__uc;UC_STATE.month="2027-01";UC_STATE.view="cal";UC_STATE.date=null;UC_STATE.more={}');
run('ucRenderCal()');
const ucHtml = getHtml('uc-body');
check('日历渲染有游戏名', /uc-item/.test(ucHtml), '长度 ' + ucHtml.length);
check('预发售 0 星（与 API 一致，不凭空打星）', (ucHtml.match(/uc-star/g) || []).length === 0 && !/class="uc-day star/.test(ucHtml));
run('ucRenderList()');
const ucList = getHtml('uc-body');
check('列表渲染正常', /<tr>/.test(ucList) && /class="gname"/.test(ucList));
check('预发售列表 0 星', (ucList.match(/uc-star/g) || []).length === 0);
check('预发售列表无「发行：」（publisher 未采集不硬塞）', (ucList.match(/发行：/g) || []).length === 0);

console.log('\n═══ E. 合成数据：预发售若出现大厂新作，星要能正确渲染（数据补齐后即生效）═══');
run(`UC_DATA={...__uc,items:[
  {game_id:'1',name:'Fake AAA',name_cn:'虚构大作',release_date:'2027-01-15',days_left:20,rank_pop:null,star:true,star_why:'大厂发行新作（发行商命中 AAA 名单）',publisher:'Square Enix',developer:'X',genres:[]},
  {game_id:'2',name:'Retro Pack',name_cn:'老游戏合集',release_date:'2027-01-15',days_left:20,rank_pop:null,star:false,star_why:'大厂发行的怀旧复刻（Retro）',publisher:'Electronic Arts',developer:'Y',genres:[]},
  {game_id:'3',name:'Indie Gem',release_date:'2027-01-15',days_left:20,rank_pop:null,star:false,star_why:'非大厂发行',publisher:'Devolver Digital',developer:'Z',genres:[]}]};
  UC_STATE.month='2027-01';UC_STATE.view='cal';UC_STATE.date=null;UC_STATE.more={}`);
run('ucRenderCal()');
const fk = getHtml('uc-body');
check('合成：日历里恰 1 颗星', (fk.match(/class="uc-star"/g) || []).length === 1, '实际 ' + (fk.match(/class="uc-star"/g) || []).length);
check('合成：星在大作名前', /<span class="uc-star">★<\/span>虚构大作/.test(fk));
check('合成：格子角标 ★1 + 金边', /★1</.test(fk) && /class="uc-day star/.test(fk));
check('合成：title 含依据且用 &#10; 换行', /title="Fake AAA · 虚构大作 · X&#10;★ 大厂发行新作/.test(fk), (fk.match(/title="Fake AAA[^"]*"/) || [''])[0]);
check('合成：老游戏合集/独立游戏无星', !/★<\/span>老游戏合集/.test(fk) && !/★<\/span>Indie Gem/.test(fk));
check('合成：非大作 tooltip 不带星依据', !/title="Retro Pack[^"]*★/.test(fk));
run('ucRenderList()');
const fl = getHtml('uc-body');
check('合成：列表里恰 1 颗星 + 显示发行商', (fl.match(/class="uc-star"/g) || []).length === 1 && /发行：Square Enix/.test(fl));
check('合成：列表里 publisher 已采集的非大作也显示发行商（依据可见）', /发行：Devolver Digital/.test(fl) && /发行：Electronic Arts/.test(fl));

console.log(fails.length ? '\n结果：❌ ' + fails.length + ' 项失败 → ' + fails.join('；') : '\n结果：全部通过 ✅');
process.exit(fails.length ? 1 : 0);
