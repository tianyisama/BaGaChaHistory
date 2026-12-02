from __future__ import annotations

import urllib.request

import preferences


def opener(root, cookie_jar=None):
    settings = preferences.load(root)
    mode = settings['proxy_mode']
    if mode == 'direct':
        proxies = {}
    elif mode == 'custom':
        proxies = {'http': settings['proxy_url'], 'https': settings['proxy_url']}
    else:
        proxies = urllib.request.getproxies()
    handlers = [urllib.request.ProxyHandler(proxies)]
    if cookie_jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(cookie_jar))
    return urllib.request.build_opener(*handlers)


def open_url(root, request, timeout=10):
    return opener(root).open(request, timeout=timeout)
