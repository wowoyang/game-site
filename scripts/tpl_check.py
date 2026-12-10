"""模板改动后的安全检查（提交/重启前必跑）：
① Jinja 预解析
② `${` 紧跟 `{` 陷阱（会触发 Jinja → 整站 500）
③ 内联 <script> 的 JS 语法（用 node --check）
   —— 2026-12-11 教训：少写一个 `}` 让 steam.html 整块脚本不执行（连 boot 都 undefined），
      页面看似正常加载但所有交互全死；只查 Jinja 拦不住这类错误，所以必须加 JS 检查。"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path('/home/ubuntu/game_site')
TPL_DIR = ROOT / 'templates'
env = Environment(loader=FileSystemLoader(str(TPL_DIR)))
bad = 0


def js_check(name: str, plain: str) -> int:
    """逐块 node --check；返回错误块数。plain 为已去除 jinja 标签的全文。"""
    nbad = 0
    for m in re.finditer(r'<script([^>]*)>(.*?)</script>', plain, flags=re.S):
        attrs, body = m.group(1), m.group(2)
        if ('src=' in attrs and not body.strip()) or 'application/json' in attrs:
            continue
        line0 = plain.count('\n', 0, m.start()) + 1
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as f:
            f.write(body)
            path = f.name
        r = subprocess.run(['node', '--check', path], capture_output=True, text=True)
        Path(path).unlink(missing_ok=True)
        if r.returncode:
            nbad += 1
            loc = re.search(r'\[.*?:(\d+):(\d+)\]', r.stderr or '')
            ln = int(loc.group(1)) if loc else 0
            print(f'  ❌ JS 语法错误：{name} 模板第 {line0 + ln - 1 if ln else "?"} 行附近')
            for x in (r.stderr or '').strip().splitlines()[:6]:
                print('       ' + x)
            if ln:
                lines = body.splitlines()
                for k in range(max(0, ln - 3), min(len(lines), ln + 1)):
                    print(f'         {"=>" if k == ln - 1 else "  "} {line0 + k}: {lines[k][:140]}')
    return nbad


for name in ('index.html', 'steam.html'):
    src = (TPL_DIR / name).read_text(encoding='utf-8')
    try:
        env.get_template(name)
        jinja = 'OK'
    except Exception as e:
        jinja = f'FAIL {e}'
        bad += 1
    n1 = src.count('${{')
    n2 = len(re.findall(r'\$\{\s*\{', src))
    plain = re.sub(r'\{%.*?%\}', '', re.sub(r'\{\{.*?\}\}', 'null', src, flags=re.S), flags=re.S)
    njs = js_check(name, plain)
    bad += n1 + n2 + njs
    print(f'{name}: Jinja {jinja} | 美元双花括号 = {n1} | 美元花括号紧跟花括号 = {n2} | JS 语法错误块 = {njs}')

print('结果：' + ('有问题，不要提交/重启' if bad else '全部通过'))
sys.exit(1 if bad else 0)
