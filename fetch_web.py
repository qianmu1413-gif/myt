#!/opt/homebrew/bin/python3.12
"""
通用网页获取工具
自动判断是否需要代理访问
"""
import sys
import urllib.request
import ssl

def fetch_url(url, use_proxy=False):
    """获取网页内容"""
    try:
        # 创建 SSL 上下文
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        if use_proxy:
            # 使用代理
            proxy = urllib.request.ProxyHandler({
                'http': 'http://127.0.0.1:7897',
                'https': 'http://127.0.0.1:7897'
            })
            opener = urllib.request.build_opener(proxy, urllib.request.HTTPSHandler(context=ctx))
        else:
            # 不使用代理
            opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))

        urllib.request.install_opener(opener)

        # 添加请求头
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
        })

        response = urllib.request.urlopen(req, timeout=10)
        content = response.read().decode('utf-8')
        return content

    except Exception as e:
        return f"错误: {e}"

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: fetch_web.py <url> [--proxy]")
        print("示例: fetch_web.py https://example.com")
        print("      fetch_web.py https://google.com --proxy")
        sys.exit(1)

    url = sys.argv[1]
    use_proxy = "--proxy" in sys.argv

    content = fetch_url(url, use_proxy)
    print(content)
