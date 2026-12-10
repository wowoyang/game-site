"""模板改动后的安全检查：Jinja 预解析 + `${` 紧跟 `{` 陷阱（会触发 Jinja → 整站 500）。"""
import re
import sys
from jinja2 import Environment, FileSystemLoader

env = Environment(loader=FileSystemLoader('/home/ubuntu/game_site/templates'))
bad = 0
for name in ('index.html', 'steam.html'):
    src = open(f'/home/ubuntu/game_site/templates/{name}', encoding='utf-8').read()
    try:
        env.get_template(name)
        jinja = 'OK'
    except Exception as e:
        jinja = f'FAIL {e}'
        bad += 1
    n1 = src.count('${{')
    n2 = len(re.findall(r'\$\{\s*\{', src))
    print(f'{name}: Jinja {jinja} | ${{{{ = {n1} | ${{ 紧跟 {{ = {n2}')
    if n1 or n2:
        bad += 1
sys.exit(1 if bad else 0)
