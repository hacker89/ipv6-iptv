#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并两个 IPTV 源仓库：ipv6-iptv + IPTV2026，去重后产出综合干净源。

综合两者「显示频道直播源的方式」：
  - ipv6-iptv: 带 #genre# 分类头的「频道名,URL」源（线路多、CCTV1-17 全）
  - IPTV2026: 同名分类 txt 目录（主频道/地方台），补独有频道
产出: tv/iptv4.clean.txt / .m3u（保留 #genre# 分类头，供 App 二级菜单分组）

清洗：恶意跳转域名/非流 URL/假频道名（时间戳、www.xxx.com、支持作者）全剔除；
同一频道多条线路按 URL 精确去重，两源线路合并。
分类归属：解析时记录每个频道的原始分类；合并时优先取源1分类，独有频道用源2分类。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BAD_HOSTS = ('jiduo.me', '3116598.xyz', 'kds666.top', 'api.php', 'redirect', 'jump.', 'goto.')
BAD_URL_RE = re.compile(r'(api\.php|/go\?|/jump|/redirect|\.html?($|\?)|/web/|/news/|/article/)', re.I)
BAD_NAME_RES = (
    re.compile(r'^\d{4}[-/]\d{2}[-/]\d{2}'),
    re.compile(r'^\d{8}(\s+\d{2}:\d{2})?$'),
    re.compile(r'^www\.', re.I),
    re.compile(r'^[a-z0-9-]+\.(com|cn|net|org|top|xyz|me)$', re.I),
)
BAD_NAMES = ('支持作者', '赞助作者', '打赏', '作者支持', '捐赠', '捐助', '测试频道', 'test channel')


def is_bad_url(url):
    u = url.strip().lower()
    if not (u.startswith('http://') or u.startswith('https://')):
        return True
    if any(h in u for h in BAD_HOSTS):
        return True
    return bool(BAD_URL_RE.search(u))


def is_bad_name(name):
    if any(b in name for b in BAD_NAMES):
        return True
    return any(r.match(name) for r in BAD_NAME_RES)


def parse_txt(path, default_group=''):
    """返回 (分类顺序列表, {频道名:{'group':分类,'urls':[...]}})"""
    groups, data, cur = [], {}, default_group
    with open(path, encoding='utf-8') as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            if s.endswith('#genre#'):
                cur = s.split(',')[0].strip()
                if cur and cur not in groups:
                    groups.append(cur)
                continue
            if ',' not in s:
                continue
            name, url = s.split(',', 1)
            name, url = name.strip(), url.strip()
            if not name or is_bad_name(name) or is_bad_url(url):
                continue
            entry = data.setdefault(name, {'group': cur, 'urls': []})
            if url not in entry['urls']:
                entry['urls'].append(url)
    return groups, data


def merge(srcs, out_path):
    all_groups, merged = [], {}
    for i, path in enumerate(srcs):
        groups, data = parse_txt(path)
        for g in groups:
            if g not in all_groups:
                all_groups.append(g)
        for name, info in data.items():
            if name not in merged:
                merged[name] = {'group': info['group'], 'urls': list(info['urls'])}
            else:
                for u in info['urls']:
                    if u not in merged[name]['urls']:
                        merged[name]['urls'].append(u)
        print('读入 %s: 频道 %d' % (os.path.basename(path), len(data)), flush=True)

    # 按分类分组输出（保持分类头顺序，频道在分类内保持首次出现顺序）
    by_group = {}
    for g in all_groups:
        by_group[g] = []
    for name, info in merged.items():
        g = info['group'] if info['group'] in by_group else (all_groups[-1] if all_groups else '综合频道')
        by_group.setdefault(g, []).append(name)

    lines = []
    for g in all_groups:
        chans = by_group.get(g, [])
        if not chans:
            continue
        lines.append(g + ',#genre#')
        for name in chans:
            for u in merged[name]['urls']:
                lines.append(name + ',' + u)

    with open(out_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines).rstrip() + '\n')
    total_urls = sum(len(v['urls']) for v in merged.values())
    print('产出 %s: 分类 %d 频道 %d 线路 %d' % (out_path, len(all_groups), len(merged), total_urls), flush=True)
    # 验证假频道/恶意串
    bad = [n for n in merged if is_bad_name(n)]
    print('残留假频道名:', len(bad), bad[:5], flush=True)


if __name__ == '__main__':
    args = sys.argv[1:]
    if len(args) < 2:
        print('用法: mergeSources.py <源1> [源2...] <输出>', file=sys.stderr)
        sys.exit(2)
    merge(args[:-1], args[-1])
