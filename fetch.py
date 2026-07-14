#!/usr/bin/env python3
import sys
import urllib3
from urllib3.util.ssl_ import create_urllib3_context

# 禁用警告
urllib3.disable_warnings()

# 创建一个宽松的 SSL 上下文
class CustomHTTPAdapter(urllib3.poolmanager.PoolManager):
    def __init__(self, *args, **kwargs):
        ctx = create_urllib3_context()
        ctx.check_hostname = False
        ctx.verify_mode = 0
        ctx.set_ciphers('DEFAULT@SECLEVEL=1')
        kwargs['ssl_context'] = ctx
        super().__init__(*args, **kwargs)

if len(sys.argv) < 2:
    print("用法: python3 fetch.py <url>")
    sys.exit(1)

url = sys.argv[1]
proxies = {
    'http': 'http://127.0.0.1:7897',
    'https': 'http://127.0.0.1:7897'
}

try:
    http = CustomHTTPAdapter()
    response = http.request('GET', url, headers={
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
    })
    print(response.data.decode('utf-8'))
except Exception as e:
    print(f"错误: {e}", file=sys.stderr)
    sys.exit(1)
