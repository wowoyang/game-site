"""提交前检查：① 暂存区/改动文件无凭据 ② 无数据库/备份文件被加入 ③ 两个模板 Jinja 预解析。"""
import re
import subprocess
import sys

REPO = '/home/ubuntu/game_site'
FILES = ['app.py', 'collect.py', 'templates/index.html', 'templates/steam.html',
         'scripts/tpl_check.py', 'scripts/fix_genres_ws.py', 'scripts/regress_1211.py']

# 高置信度凭据模式（避免把占位符/变量名误报）
PATTERNS = {
    'AWS Access Key': re.compile(r'AKIA[0-9A-Z]{16}'),
    'GitHub Token': re.compile(r'gh[pousr]_[A-Za-z0-9]{36,}'),
    'Slack Token': re.compile(r'xox[baprs]-[0-9A-Za-z-]{10,}'),
    'Private Key Block': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    'Bilibili SESSDATA': re.compile(r'SESSDATA\s*=\s*[0-9a-f]{32,}'),
    'Bearer Token': re.compile(r'Bearer\s+[A-Za-z0-9._~+/=-]{40,}'),
    'Steam Web API Key': re.compile(r'\b[0-9A-F]{32}\b'),
    'URL 内嵌密码': re.compile(r'[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@'),
}

bad = 0
print('① 凭据扫描')
for f in FILES:
    try:
        src = open(f'{REPO}/{f}', encoding='utf-8').read()
    except FileNotFoundError:
        print(f'  ⚠ 文件不存在: {f}')
        continue
    hits = []
    for name, pat in PATTERNS.items():
        for m in pat.finditer(src):
            # 排除明显的测试/示例值
            ctx = src[max(0, m.start() - 40):m.end() + 40]
            if re.search(r'example|REDACTED|\*\*\*|xxx|占位|<your', ctx, re.I):
                continue
            hits.append((name, m.group(0)[:12] + '…', ctx.replace('\n', ' ')))
    if hits:
        bad += 1
        print(f'  ❌ {f}')
        for h in hits:
            print(f'       {h[0]}: {h[1]}   上下文: …{h[2][:90]}…')
    else:
        print(f'  ✅ {f}')

print('\n② 不该入库的文件')
out = subprocess.run(['git', '-C', REPO, 'status', '--short', '--untracked-files=all'],
                     capture_output=True, text=True).stdout
risky = [l for l in out.splitlines() if re.search(r'\.db\b|\.db-|\.bak|\.log$|\.env|cookie|credential|\.sqlite', l, re.I)]
if risky:
    bad += 1
    for l in risky:
        print(f'  ⚠ 工作区存在（须确保不 add）: {l[:90]}')
else:
    print('  ✅ 无')
print('  → 提交时只显式 add 源码文件')

print('\n③ 模板预解析')
sys.path.insert(0, f'{REPO}/scripts')
r = subprocess.run([sys.executable, f'{REPO}/scripts/tpl_check.py'], capture_output=True, text=True)
print('  ' + (r.stdout.strip() or r.stderr.strip()).replace('\n', '\n  '))
if r.returncode:
    bad += 1

print('\n结果：' + ('发现问题，停止提交' if bad else '可以提交'))
raise SystemExit(1 if bad else 0)
