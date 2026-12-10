"""抽出模板里所有内联 <script>，逐块用 node 做语法检查，定位 SyntaxError 的块与行列。
用途：改模板后页面 JS 整体不执行（连 boot 都 undefined）时快速定位。"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TPL = Path(sys.argv[1] if len(sys.argv) > 1 else '/home/ubuntu/game_site/templates/steam.html')
src = TPL.read_text(encoding='utf-8')
# 去掉 jinja 标签，避免 {{ }} 被当成 JS 对象/块语法
plain = re.sub(r'\{\{.*?\}\}', 'null', src, flags=re.S)
plain = re.sub(r'\{%.*?%\}', '', plain, flags=re.S)
blocks = [(m.start(), m.group(1), m.group(2)) for m in
          re.finditer(r'<script([^>]*)>(.*?)</script>', plain, flags=re.S)]
print(f'{TPL.name}: {len(blocks)} 个 script 块')
bad = 0
for i, (pos, attrs, body) in enumerate(blocks):
    if 'src=' in attrs and not body.strip():
        continue
    if 'application/json' in attrs or 'type="application/ld+json"' in attrs:
        continue
    line0 = plain.count('\n', 0, pos) + 1
    with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as f:
        f.write(body)
        path = f.name
    r = subprocess.run(['node', '--check', path], capture_output=True, text=True)
    if r.returncode == 0:
        print(f'  ✅ 块 {i}（起始行 {line0}，{body.count(chr(10)) + 1} 行）')
    else:
        bad += 1
        print(f'  ❌ 块 {i}（起始行 {line0}）')
        err = (r.stderr or '').strip().splitlines()
        for ln in err[:12]:
            print('       ' + ln)
        m = re.search(r'\[.*?:(\d+):(\d+)\]', r.stderr)
        if m:
            ln_no, col = int(m.group(1)), int(m.group(2))
            lines = body.splitlines()
            tgt = line0 + ln_no - 1
            print(f'       ↳ 模板第 {tgt} 行附近:')
            for k in range(max(0, ln_no - 3), min(len(lines), ln_no + 2)):
                mark = '>>' if k == ln_no - 1 else '  '
                print(f'         {mark} {line0 + k}: {lines[k][:150]}')
    Path(path).unlink(missing_ok=True)
print('结果：' + ('有语法错误' if bad else '全部通过'))
sys.exit(1 if bad else 0)
