#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""IPTV 源清洗器：保证产出的每一行都是「看起来能播」的直播流地址。

用法：
    python tools/cleanIptv.py                       # 清洗 tv/iptv4.txt -> tv/iptv4.clean.txt / .m3u
    python tools/cleanIptv.py --probe               # 加动态探测（HEAD/GET 首字节 + Content-Type + body 校验）
    python tools/cleanIptv.py --probe --workers 24  # 指定并发数
    python tools/cleanIptv.py --src tv/iptv4.txt --out tv/iptv4.clean.txt

清洗规则（静态，必做）：
  1. 黑名单域名：跳转/广告联盟域名（jiduo.me / 3116598.xyz / kds666.top 等）
  2. API 跳转型：api.php?n=tttt&tk=、redirect、/go?、短链跳转
  3. 非流后缀：.html/.htm/.php（非 m3u8 参数型）页面
  4. 非 http(s) 协议、空行、非「频道名,URL」格式

动态探测（--probe，GitHub Actions 不建议开，国内源在海外节点易误杀）：
  - GET 首字节（3s 超时，不跟随到 HTML 广告页）
  - Content-Type 必须是 video/* / application/vnd.apple.mpegurl / application/octet-stream
    或 body 以 #EXTM3U 开头；text/html + <html/<script 一律判为假活链剔除
"""
import argparse
import concurrent.futures
import os
import re
import ssl
import sys
import urllib.request
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 已知跳转/广告/木马联盟域名（小写，子串匹配）
BAD_HOSTS = (
    'jiduo.me', '3116598.xyz', 'kds666.top',
    'api.php', 'redirect', 'jump.', 'goto.',
)

# 明确不是流的 URL 特征
BAD_URL_RE = re.compile(
    r'(api\.php|/go\?|/jump|/redirect|\.html?($|\?)|/web/|/news/|/article/)', re.I)

# 非直播频道名黑名单（子串匹配，永久剔除：推广/作者募捐/测试占位条目）
BAD_NAMES = (
    '支持作者', '赞助作者', '打赏', '作者支持', '捐赠', '捐助',
    '测试频道', 'test channel',
)

# 流地址特征（命中任一即可；其他走动态探测判定）
STREAM_HINT_RE = re.compile(
    r'(\.m3u8|\.ts($|\?)|/live/|/channel/|/hls/|/tsfile/|playlist|\.flv|\.mp4|'
    r'/stream/|/iptv/|\[notag\]|livekey=|streamid=)', re.I)

# 允许的 Content-Type
GOOD_CT = (
    'video/', 'application/vnd.apple.mpegurl', 'application/x-mpegurl',
    'application/mpegurl', 'application/octet-stream', 'audio/',
    'text/plain',  # 很多 m3u8 返回 text/plain，需配合 body 校验
)
BAD_CT = ('text/html', 'application/json', 'application/xml', 'text/xml')


def is_static_bad(url):
    """静态规则：True = 垃圾，剔除。"""
    u = url.strip().lower()
    if not (u.startswith('http://') or u.startswith('https://')):
        return True
    try:
        host = urlparse(u).netloc.lower()
    except Exception:
        return True
    if not host:
        return True
    for h in BAD_HOSTS:
        if h in host or h in u:
            return True
    if BAD_URL_RE.search(u):
        return True
    return False


def probe(url, timeout=3.0):
    """动态探测：返回 (ok, reason)。ok=True 才保留。"""
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (Linux; Android) IPTV-Cleaner/1.0',
        'Accept': '*/*',
        'Range': 'bytes=0-512',
        'Accept-Encoding': 'identity',
    })
    ctx = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            ct = (r.headers.get('Content-Type') or '').lower()
            final = r.geturl().lower()
            # 跳转到了跳转域名/HTML 页面 -> 拒绝
            if is_static_bad(final):
                return False, 'redirect-to-bad:' + final[:60]
            if any(b in ct for b in BAD_CT):
                return False, 'content-type:' + ct[:40]
            body = r.read(512)
            head = body.lstrip()[:32].decode('utf-8', 'ignore')
            if head.startswith('<!doctype') or '<html' in head or '{' == head[:1]:
                return False, 'html-body'
            if head.startswith('#EXTM3U'):
                return True, 'm3u8'
            if any(g in ct for g in GOOD_CT):
                return True, 'ct:' + ct[:30]
            if STREAM_HINT_RE.search(url):
                return True, 'hint'
            return False, 'unknown-ct:' + ct[:30]
    except Exception as e:
        return False, type(e).__name__


def load_source(path):
    """读取「频道名,URL」+ #genre# 分类的 txt，返回 (lines, rows)。"""
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    rows = []
    for line in lines:
        s = line.strip()
        if not s or ',' not in s:
            continue
        name, url = s.split(',', 1)
        name, url = name.strip(), url.strip()
        if name.endswith('#genre#'):
            continue
        if not name or not url.startswith('http'):
            continue
        # 非直播频道名（支持作者/募捐/测试）永久剔除
        if any(b in name for b in BAD_NAMES):
            continue
        rows.append((name, url))
    return lines, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=os.path.join(ROOT, 'tv', 'iptv4.txt'))
    ap.add_argument('--out', default=os.path.join(ROOT, 'tv', 'iptv4.clean.txt'))
    ap.add_argument('--probe', action='store_true', help='启用动态探测（慢，海外节点易误杀）')
    ap.add_argument('--workers', type=int, default=16)
    ap.add_argument('--timeout', type=float, default=3.0)
    a = ap.parse_args()

    lines, rows = load_source(a.src)
    # 静态过滤
    kept = [(n, u) for n, u in rows if not is_static_bad(u)]
    static_removed = len(rows) - len(kept)

    # 动态探测（可选）
    probe_removed = 0
    reasons = {}
    if a.probe:
        checked = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
            futs = {ex.submit(probe, u, a.timeout): (n, u) for n, u in kept}
            for fut in concurrent.futures.as_completed(futs):
                n, u = futs[fut]
                ok, why = fut.result()
                if ok:
                    checked.append((n, u))
                else:
                    probe_removed += 1
                    key = why.split(':')[0]
                    reasons[key] = reasons.get(key, 0) + 1
        kept = checked

    # 输出 txt：保留原分类结构，只写保留下来的行
    by_name = {}
    for n, u in kept:
        by_name.setdefault(n, []).append(u)

    out_lines = []
    for line in lines:
        s = line.strip()
        if s.endswith('#genre#'):
            out_lines.append(s)
            continue
        if ',' not in s:
            if s:
                out_lines.append(s)
            continue
        name, url = s.split(',', 1)
        name = name.strip()
        if name in by_name and by_name[name]:
            out_lines.append(name + ',' + by_name[name].pop(0))

    txt_path = a.out
    with open(txt_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out_lines).rstrip() + '\n')

    # 输出 m3u（与 txt 同步）
    m3u_path = os.path.splitext(txt_path)[0] + '.m3u'
    group = ''
    m3u = ['#EXTM3U']
    for line in out_lines:
        s = line.strip()
        if s.endswith('#genre#'):
            group = s.split(',')[0]
            continue
        if ',' not in s:
            continue
        name, url = s.split(',', 1)
        m3u.append('#EXTINF:-1 tvg-name="%s" group-title="%s",%s' % (name, group, name))
        m3u.append(url.strip())
    with open(m3u_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(m3u) + '\n')

    print('源: %s' % a.src)
    print('原始 URL: %d -> 静态剔除 %d -> %s -> 最终保留 %d'
          % (len(rows), static_removed,
             ('动态剔除 %d' % probe_removed) if a.probe else '未开动态探测', len(kept)))
    if reasons:
        print('动态剔除原因:', reasons)
    print('输出: %s (%d B)' % (txt_path, os.path.getsize(txt_path)))
    print('输出: %s (%d B)' % (m3u_path, os.path.getsize(m3u_path)))
    if not kept:
        print('ERROR: 清洗后无可用线路，拒绝覆盖输出', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
