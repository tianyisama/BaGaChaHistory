from __future__ import annotations

import urllib.request

import preferences


def opener(root):
    settings = preferences.load(root)
    mode = settings['proxy_mode']
    if mode == 'direct':
        proxies = {}
    elif mode == 'custom':
        proxies = {'http': settings['proxy_url'], 'https': settings['proxy_url']}
    else:
        proxies = urllib.request.getproxies()
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies))


def open_url(root, request, timeout=10):
    return opener(root).open(request, timeout=timeout)
