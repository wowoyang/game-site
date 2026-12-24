"""导出星标渲染验证所需的 5 份真实 API 响应到 /tmp/gs_star/（Flask 测试客户端，不依赖 systemd 进程）。"""
import os
import sys

sys.path.insert(0, '/home/ubuntu/game_site')
from app import app  # noqa: E402

os.makedirs('/tmp/gs_star', exist_ok=True)
c = app.test_client()
for name, p in [('cal', '/api/new-releases/cal?month=2026-10'),
                ('list', '/api/new-releases?date=2026-10-22'),
                ('list1105', '/api/new-releases?date=2026-11-05'),
                ('uc', '/api/upcoming?month=2027-01')]:
    r = c.get(p)
    assert r.status_code == 200, (p, r.status_code)
    data = r.get_data(as_text=True)
    with open('/tmp/gs_star/' + name + '.json', 'w', encoding='utf-8') as f:
        f.write(data)
    print(name, len(data), 'bytes')
