"""把 tdtext 整理好的页面写成 GitHub Pages 静态网站（docs/），并从 ROM 导出网页用到的图片。

网站结构：
  index.html                首页：章节目录
  story/c00.html…           各章剧情，story/epilogue.html 结局
  chara/index.html          角色一览，chara/<头像编号>.html 角色主页（头像、说明、能力、入手、支援对象、敌方配置、结局、阵亡台词）
  data/                     资料：角色（含入手方式）、职业、武器与道具、敌军配置（含关卡地图）、支援组合、名词表
  other/                    阵亡与战斗台词、未使用的剧情文本、系统与说明文本、游戏音乐
"""
import html
import json
import os
import re
import zlib
from collections import Counter

import tdgfx
from tdtext import CHAPTER_DATA, KANA, POINTER_TABLE, RANKS, STATS

esc = html.escape
COVER = 'bg/34'  # 首页封面：草原
GROUPS = ('序章～第9章', '第10章～第19章', '第20章～第27章')
PATHS = {'阵亡与战斗台词': 'other/death.html', '支援组合': 'data/supports.html', '结局': 'story/epilogue.html',
         '未使用的剧情文本': 'other/unused.html', '其他文本（系统、说明、菜单等）': 'other/misc.html'}
NAV = (('剧情', 'story', 'index.html'), ('角色', 'chara', 'chara/index.html'), ('资料', 'data', 'data/characters.html'),
       ('其他', 'other', 'other/death.html'), ('搜索', 'search', 'search.html'))
TABS = {'data': (('角色', 'data/characters.html'), ('职业', 'data/classes.html'), ('武器与道具', 'data/items.html'),
                 ('敌军配置', 'data/enemies.html'), ('支援组合', 'data/supports.html'), ('名词表', 'data/names.html')),
        'other': (('阵亡与战斗台词', 'other/death.html'), ('未使用的剧情文本', 'other/unused.html'),
                  ('系统与说明文本', 'other/misc.html'), ('游戏音乐', 'other/music.html'))}
INTRO = {  # 页面开头的说明
    '阵亡与战斗台词': '撤退、阵亡时的台词，以及和特定敌人交战时的对话。只在某一章里出现的（大多是敌方首领）收在那一章的剧情页末尾。',
    '未使用的剧情文本': 'ROM 里没有任何事件用到的剧情对话，多是改写前的旧稿，游戏中看不到。说话人按头像推断，前后不一定连贯。',
    '其他文本（系统、说明、菜单等）': '系统提示、职业和道具说明、菜单文字等。本作以日版《烈火之剑》为底，军师、教学、评价等原版文本有一部分译成了中文但游戏里用不到，也收在这里；'
                        '没有翻译的原版日文不收。',
}
LINK = '\0'  # 写页面时的占位前缀：换成到网站根目录的相对路径
SORT_JS = ('<script>document.querySelectorAll("table.sort").forEach(function(t){t.tHead.querySelectorAll("th").forEach(function(th,i){'
           'var b=document.createElement("button");b.type="button";b.textContent=th.textContent;th.textContent="";th.appendChild(b);'
           'b.onclick=function(){var d=th.dataset.d=th.dataset.d?-th.dataset.d:(th.dataset.num?-1:1),body=t.tBodies[0];'
           '[].slice.call(body.rows).sort(function(x,y){var a=x.cells[i].dataset.v,c=y.cells[i].dataset.v;'
           'return (a!=null?a-c:x.cells[i].textContent.localeCompare(y.cells[i].textContent,"zh"))*d})'
           '.forEach(function(r){body.appendChild(r)});t.tHead.querySelectorAll("th").forEach(function(h){h.removeAttribute("aria-sort")});'
           'th.setAttribute("aria-sort",d<0?"descending":"ascending")}})})</script>')


def page_path(p):
    return f'story/c{p["name"][:2]}.html' if 'ks' in p else PATHS[p['name']]


def label_of(p):
    return p['title'].partition('　')[0]


def write_site(pages, glossary, units, items, music, enemies, site, art, chara):
    """生成整个网站。units / items: tdtext.unit_data / item_data 的结果；music: music.json；
    enemies: 与章节页对齐，每页 [tdtext.chapter_enemies 的结果]（第26章两张地图，其余一张）；art: export_art 的结果；chara: tdtext.people 的结果。"""
    found = []  # 全文搜索的索引：[(页面路径, 出处, 文本ID, 纯文本)]
    map_fig = lambda k: (  # 关卡地图，按 2 倍像素显示（窄屏缩到页面宽）
        f'<figure class="map"><img src="{LINK}{art["map"][k][0]}" width="{art["map"][k][1] * 2}" height="{art["map"][k][2] * 2}" '
        f'alt="地图" loading="lazy"></figure>' if k in art.get('map', {}) else '')
    maps = lambda ks: ''.join(dict.fromkeys(map_fig(k) for k in ks))
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tdsite.css'), encoding='utf-8') as f:
        css = f.read()
    with open(os.path.join(site, 'style.css'), 'w', encoding='utf-8') as f:
        f.write(css)
    open(os.path.join(site, '.nojekyll'), 'w').close()

    def doc(path, title, body, wide=False, pager=''):
        section = path.split('/')[0] if '/' in path else 'story' if path == 'index.html' else path[:-len('.html')]
        cur = lambda on: ' aria-current="page"' if on else ''
        nav = ''.join(f'<a href="{LINK}{href}"{cur(sec == section)}>{label}</a>' for label, sec, href in NAV)
        tabs = ''.join(f'<a href="{LINK}{href}"{cur(href == path)}>{label}</a>' for label, href in TABS.get(section, ()))
        page = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<title>{esc(title)}</title><link rel="stylesheet" href="{LINK}style.css"></head>'
                f'<body><header class="bar"><div class="in"><a class="brand" href="{LINK}index.html">天地之剑<small>汉化版文本</small></a>'
                f'<nav>{nav}</nav></div></header><main class="{"wide" if wide else "read"}">'
                + (f'<nav class="tabs">{tabs}</nav>' if tabs else '') + body + pager + '</main></body></html>\n')
        page = page.replace(LINK, '../' * path.count('/'))
        os.makedirs(os.path.dirname(os.path.join(site, path)), exist_ok=True)
        with open(os.path.join(site, path), 'w', encoding='utf-8') as f:
            f.write(page)

    def face(name):
        return f'<img class="av" src="{LINK}{art["face"][name]}" alt="" loading="lazy">' if name in art['face'] else ''

    def who(name):  # 头像 + 名字；每个角色固定一个颜色
        return f'{face(name)}<b style="--h:{zlib.crc32(name.encode()) % 360}">{esc(name)}</b>'

    home = {c['name']: f'{LINK}chara/{c["slug"]}.html' for c in chara}

    def who_link(name):  # 有角色主页的名字链到主页
        return f'<a class="who" href="{home[name]}">{who(name)}</a>' if name in home else who(name)

    def line(sp, s):
        return f'<p>{who(sp)}：{esc(s)}</p>' if sp else f'<p>{esc(s)}</p>'

    def jump(index):
        rows = ''.join(f'<p>{who(g) if len(index) > 1 else ""}'
                       + ''.join(f'<a href="#s{j}">{face(t)}{esc(t)}</a>' for t, j in links) + '</p>' for g, links in index)
        return f'<details id="idx" class="jump" open><summary>索引</summary>{rows}</details>'

    def heading(title):  # 「第5章　标题」-> 小字章号 + 标题
        label, _, rest = title.partition('　')
        return f'<h1><small>{esc(label)}</small>{esc(rest)}</h1>' if rest else f'<h1>{esc(title)}</h1>'

    def pagers(seq, i, prev_text, next_text):
        """seq: [(路径, 标题)]；返回 (顶部小链接, 底部大按钮)。"""
        here = seq[i][0]
        rel = lambda path: os.path.relpath(path, os.path.dirname(here))
        prev, nxt = (seq[i - 1] if i else None), (seq[i + 1] if i + 1 < len(seq) else None)
        top = (f'<a href="{rel(prev[0])}">‹ {prev_text}</a>' if prev else '<span></span>') + \
              (f'<a href="{rel(nxt[0])}">{next_text} ›</a>' if nxt else '<span></span>')
        big = (f'<a class="prev" href="{rel(prev[0])}"><small>{prev_text}</small>{esc(prev[1])}</a>' if prev else '') + \
              (f'<a class="next" href="{rel(nxt[0])}"><small>{next_text}</small>{esc(nxt[1])}</a>' if nxt else '')
        return f'<nav class="pager top">{top}</nav>', f'<nav class="pager">{big}</nav>'

    def article(t, tag, lines, src, head=True):
        """一段文本 -> HTML。src: (页面路径, 出处)，记进搜索索引；None 表示转载（角色主页），不重复索引。
        head=False 时不显示 #编号（结局卡片），锚点照留给搜索跳转。"""
        if src:
            found.append((*src, t, '\n'.join(f'{sp}：{x}' if sp else x for sp, x in lines)))
        tag_html = f'<span class="tag">{esc(tag)}</span>' if tag else ''
        header = f'<header><a href="#t{t:04X}">#{t:04X}</a>{tag_html}</header>' if head else ''
        return f'<article id="t{t:04X}">{header}' + ''.join(line(sp, s) for sp, s in lines) + '</article>'

    def ending_card(j, c, path):  # 头像（翻转成面朝正文）+ 称号与名字 + 各段结局；path=None：角色主页转载，不进搜索索引
        pics = ''.join(f'<img src="{LINK}{art["portrait"][n]}" alt="{esc(n)}" loading="lazy">' for n in c['who'] if n in art['portrait'])
        epithet, name = c['title']
        src = path and (path, '结局　' + name)
        if src:
            found.extend((*src, t, '　'.join(c['title'])) for t in c['ids'])
        names = ' × '.join(f'<a href="{home[n]}">{esc(n)}</a>' if n in home else esc(n) for n in name.split(' × '))
        h3 = (''.join(f'<span id="t{t:04X}"></span>' for t in c['ids'])
              + (f'<small>{esc(epithet)}</small>' if epithet else '') + names)
        return (f'<section class="ed" id="s{j}"><div class="pic">{pics or "<i></i>"}</div>'
                f'<div><h3>{h3}</h3>{"".join(article(*x, src, head=False) for x in c["texts"])}'
                + ('<p class="note">结局表里这一条登记有误，游戏中不会显示。</p>' if c['missing'] else '') + '</div></section>')

    def ending_page(p, path, pager):
        (_, _, cards), = p['endings']
        index = [('角色', [(c['title'][1], k) for k, c in enumerate(cards)])]
        doc(path, p['title'], pager[0] + heading(p['title']) + '<p class="note">通关后按角色依次显示，每人一段，没有双人结局。分行照原文。</p>'
            + jump(index).replace(' open>', '>') + ''.join(ending_card(k, c, path) for k, c in enumerate(cards)), pager=pager[1])

    def text_page(p, path, pager=('', ''), chmap=''):
        if p.get('endings'):
            return ending_page(p, path, pager)
        body = [pager[0], heading(p['title'])]
        if p.get('index'):
            body.append(jump(p['index']))
        for j, (head, items) in enumerate(p['sections']):
            if head:
                up = '<a class="up" href="#idx">↑ 索引</a>' if p.get('index') else ''
                body.append(f'<h2 id="s{j}">{esc(head)}{up}</h2>')
            src = (path, p['title'] + (f'　{head}' if head else ''))
            for t, tag, lines in items:
                if t in p.get('bgs', {}):
                    body.append(f'<figure class="scene"><img src="{LINK}img/{p["bgs"][t]}.png" alt="" loading="lazy"></figure>')
                body.append(article(t, tag, lines, src))
        said = ''.join(x for _, items in p['sections'] for _, _, lines in items for _, x in lines)
        notes = [INTRO[p['name']]] if p['name'] in INTRO else []
        if 'ks' in p:
            if any(t == 0x9C8 for _, items in p['sections'] for t, *_ in items):
                notes.append('本章结束时可以选择是否进入外传：选「是」接下一页的外传，选「否」直接到再下一章。')
            if KANA.search(said):
                notes.append('本章有几段台词汉化时没有译出，仍是日文原文。')
        if '?' in said:
            notes.append('半角的「?」是汉化文本里本来就缺的字，照原样保留。')
        if notes:
            body.insert(2, '<div class="note">' + ''.join(f'<p>{n}</p>' for n in notes) + '</div>')
        if chmap:  # 放在正文后面、默认收起，不抢剧情的注意力
            body.append(f'<details class="chmap"><summary>本章地图</summary>{chmap}</details>')
        doc(path, p['title'], ''.join(body), pager=pager[1])

    # 剧情：各章 + 结局，按顺序串起上一章 / 下一章
    chapters = [p for p in pages if 'ks' in p]
    epilogue = next(p for p in pages if p['name'] == '结局')
    story = [(page_path(p), p['title']) for p in chapters + [epilogue]]
    for i, p in enumerate(chapters + [epilogue]):
        text_page(p, story[i][0], pagers(story, i, '上一章', '下一章'), maps(p['ks']) if 'ks' in p else '')

    for p in pages:  # 其他：阵亡与战斗台词、未使用的文本、系统文本
        if page_path(p).startswith('other/'):
            text_page(p, page_path(p))

    pairs = {}  # 支援对象：名字 -> [名字]
    for a, b in next(p for p in pages if p.get('supports'))['supports']:
        pairs.setdefault(a, []).append(b)
        pairs.setdefault(b, []).append(a)
    write_data(doc, units, items, glossary, who_link, chapters, pairs)
    write_chara(doc, chara, pages, units, art, who, article, ending_card, pagers, chapters, pairs, enemies)
    write_enemies(doc, chapters, enemies, maps)
    write_home(doc, chapters, epilogue)
    write_search(doc, found, site)
    write_music(doc, music)


def stat_table(head, rows, heat=0):
    """可排序的能力表。head: 列名；rows: [(第一格 HTML, [值...])]，值为数字、HTML 文字、(HTML 文字, 排序值) 或 None（显示「—」）；
    heat: 前几个数值列按大小加底色（成长率）。"""
    text_col = [k == 0 or any(isinstance(r[1][k - 1], (str, tuple)) for r in rows) for k in range(len(head))]  # 文字列表头靠左
    th = ''.join(f'<th{" data-num=1" if k else ""}{" class=l" if k and text_col[k] else ""}>{esc(h)}</th>' for k, h in enumerate(head))
    trs = []
    for first, vals in rows:
        tds = []
        for j, v in enumerate(vals):
            if isinstance(v, tuple):
                tds.append(f'<td class="l" data-v="{v[1]}">{v[0]}</td>')
            elif isinstance(v, str):
                tds.append(f'<td class="l">{v}</td>')
            elif v is None:
                tds.append('<td data-v="-999">—</td>')
            else:
                tds.append(f'<td class="g" style="--v:{v}" data-v="{v}">{v}</td>' if j < heat else f'<td data-v="{v}">{v}</td>')
        trs.append(f'<tr><td>{first}</td>{"".join(tds)}</tr>')
    return f'<div class="tbl"><table class="stat sort"><thead><tr>{th}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'


def sections_page(doc, path, title, intro, parts, sort=True):
    """带索引的资料页：parts = [(小标题, HTML)]。"""
    nav = '<details id="idx" class="jump" open><summary>索引</summary><p>' + \
          ''.join(f'<a href="#s{j}">{esc(h)}</a>' for j, (h, _) in enumerate(parts)) + '</p></details>'
    doc(path, title, f'<h1>{title}</h1>{intro}{nav}'
        + ''.join(f'<h2 id="s{j}">{esc(h)}<a class="up" href="#idx">↑ 索引</a></h2>{body}' for j, (h, body) in enumerate(parts))
        + (SORT_JS if sort else ''), wide=True)


def chapter_links(chapters):
    """章节序号（ROM 里的编号）-> 带链接的章号。"""
    return {k: f'<a href="{LINK}{page_path(p)}">{esc(label_of(p))}</a>' for p in chapters for k in p['ks']}


def write_data(doc, units, items, glossary, who, chapters, pairs):
    chars, shown, classes = units
    growth_stats = [s for s in STATS if s not in ('体格', '移动')]
    label = lambda k: esc(classes[k]['label'])

    growth_rows = [(who(c['name']), [c['growth'][s] for s in growth_stats] + [sum(c['growth'][s] for s in growth_stats)]) for c in chars]
    base_rows = [(who(c['name']), [label(c['class']), c['lv']] + [c['base'][s] for s in STATS]) for c in chars]
    chap = chapter_links(chapters)
    recruit = '<div class="tbl"><table class="recruit"><thead><tr><th>角色</th><th>加入章节</th><th>入手方式</th><th>携带物品</th></tr></thead>' + ''.join(
        f'<tr><td>{who(c["name"])}</td><td>{chap[c["ch"]]}</td><td>{esc(c["how"])}</td><td>{esc("、".join(c["items"])) or "—"}</td></tr>'
        for c in chars) + '</table></div>'
    sections_page(doc, 'data/characters.html', '角色资料',
                  '<div class="note"><p>入手方式从各章的事件脚本里读出，按加入顺序排列；等级、职业和携带物品取自加入那一章的部队配置。点章节名可以阅读该章剧情。</p>'
                  '<p>成长率是每次升级时该项能力 +1 的概率（%）。初期能力是角色加入时的数值，已加上职业基础值；'
                  '魔法职业的「力量」即魔力。点表头可以排序。</p></div>',
                  [('入手方式', recruit), ('成长率', stat_table(['角色', *growth_stats, '合计'], growth_rows, heat=len(growth_stats))),
                   ('初期能力', stat_table(['角色', '职业', 'Lv', *STATS], base_rows))])

    # 职业：上限（只列不是统一 60/20 的）、转职加成（每个转职方向一行）、基础值、职业成长率
    default_cap = {**{s: 20 for s in STATS}, 'HP': 60, '幸运': 30, '移动': None}
    cap_stats = [s for s in STATS if s not in ('幸运', '移动')]
    promo_stats = cap_stats[:-1]
    cap_rows = [(label(c['id']), [c['cap'][s] for s in cap_stats]) for c in shown if c['cap'] != default_cap]
    promo_rows = [(label(c['id']), [label(to)] + [classes[to]['promo'][s] for s in promo_stats]) for c in shown for to in c['to'] if to in classes]
    base_rows = [(label(c['id']), [c['base'][s] for s in STATS if s != '幸运']) for c in shown]
    growth_rows = [(label(c['id']), [c['growth'][s] for s in growth_stats]) for c in shown]
    parts = [('能力上限', '<p class="note">幸运上限都是 30。未列出的职业上限都是 HP 60、其余 20。</p>'
              + stat_table(['职业', *cap_stats], cap_rows)),
             ('转职加成', '<p class="note">转职时各项能力增加的数值。</p>'
              + stat_table(['转职前', '转职后', *promo_stats], promo_rows)),
             ('基础值', '<p class="note">职业本身的能力，角色的能力 = 职业基础值 + 个人加成。</p>'
              + stat_table(['职业', *[s for s in STATS if s != '幸运']], base_rows)),
             ('职业成长率', '<p class="note">只用于敌方单位升级。我方角色升级只看个人成长率（见角色资料）。</p>'
              + stat_table(['职业', *growth_stats], growth_rows, heat=len(growth_stats)))]
    sections_page(doc, 'data/classes.html', '职业资料',
                  '<p class="note">同名职业有男女或角色专属的不同版本，括号里是使用这个版本的角色。只列我方用到的职业和几种敌方、友军专用的职业。点表头可以排序。</p>', parts)

    # 武器与道具：按种类分节；等级按 E < D < C < B < A < S < 专用 排序
    rank = lambda r: (esc(r), [*RANKS.values()].index(r[0]) if r[0] in RANKS.values() else 6) if r else None
    rng = lambda r: (r, r[:1])
    wrap = lambda x: f'<span class="w">{esc(x)}</span>' if x else ''
    name = lambda i: f'<img class="ic" src="{LINK}img/i/{i["icon"]:02x}.png" alt="" loading="lazy">{esc(i["name"])}'

    def weapon_row(i):
        eff = i['effective']
        eff_html = f'<span title="{esc("、".join(eff[1]))}">{esc(eff[0])}</span>' if eff else ''
        return (name(i), [rank(i['rank']), i['might'], i['hit'], i['crit'], i['weight'], rng(i['range']), i['uses'], i['price'],
                          eff_html, esc(i['bonus']), wrap(i['desc'])])
    parts = []
    for kind in dict.fromkeys(i['type'] for i in items):
        group = [i for i in items if i['type'] == kind]
        if kind == '杖':
            body = stat_table(['名称', '等级', '命中', '重量', '射程', '耐久', '价格', '说明'],
                              [(name(i), [rank(i['rank']), i['hit'], i['weight'], rng(i['range']), i['uses'], i['price'], wrap(i['desc'])])
                               for i in group])
        elif kind == '道具':
            body = stat_table(['名称', '次数', '价格', '能力加成', '说明'],
                              [(name(i), [i['uses'], i['price'], esc(i['bonus']), wrap(i['desc'])]) for i in group])
        else:
            body = stat_table(['名称', '等级', '威力', '命中', '必杀', '重量', '射程', '耐久', '价格', '特效', '能力加成', '说明'],
                              [weapon_row(i) for i in group])
        parts.append((kind, body))
    sections_page(doc, 'data/items.html', '武器与道具',
                  '<p class="note">价格是商店买价（单次价格 × 耐久），「—」表示不能买卖。武器等级是装备需要的熟练度，'
                  '「专用」的只有该角色（或职业）能用。鼠标移到特效上可以看到具体职业。点表头可以排序。</p>', parts)

    # 支援组合：只有组合，没有对话
    doc('data/supports.html', '支援组合', f'<h1>支援组合</h1><p class="note">ROM 里登记了 {sum(map(len, pairs.values())) // 2} 组支援对象，但没有写支援对话：'
        '所有组合的 C、B、A 文本都指向同一条空文本。</p><div class="tbl"><table class="recruit"><thead><tr><th>角色</th><th>支援对象</th></tr></thead>' + ''.join(
            f'<tr><td>{who(c["name"])}</td><td><div class="pair">{"".join(who(o) for o in pairs[c["name"]])}</div></td></tr>'
            for c in chars if c['name'] in pairs) + '</table></div>', wide=True)

    # 名词表：人物、职业、道具的名称与说明
    kinds = list(dict.fromkeys(r[0] for r in glossary[1:]))
    parts = []
    for kind in kinds:
        uniq = dict.fromkeys((r[2], r[3]) for r in glossary[1:] if r[0] == kind)  # 同名同说明的重复条目只留一条
        parts.append((kind, '<table><tr><th>名称</th><th>说明</th></tr>'
                      + ''.join(f'<tr><td>{esc(n)}</td><td>{esc(d)}</td></tr>' for n, d in uniq) + '</table>'))
    sections_page(doc, 'data/names.html', '名词表', '', parts, sort=False)


def write_chara(doc, chara, pages, units, art, who, article, ending_card, pagers, chapters, pairs, enemies):
    """角色主页：chara/index.html 一览 + 每人一页，全部取自网站其他页面用的同一份数据。"""
    chars, _, classes = units
    mine, names, chap = {c['name']: c for c in chars}, {c['name']: c for c in chara}, chapter_links(chapters)
    quotes = {}  # 名字 -> [(小标题, 文本)]：不限章节的阵亡、战斗台词，加上各章页末尾只在本章出现的
    for head, items in next(p for p in pages if p['name'] == '阵亡与战斗台词')['sections']:
        both, _, kind = head.partition('（')
        for n in both.split(' × '):
            quotes.setdefault(n, []).append((kind.rstrip('）') + (f'（{both}）' if ' × ' in both else '') if kind else '阵亡台词', items))
    for p in chapters:
        for head, items in p['sections']:
            for t, tag, lines in items if head.startswith('本章的') else ():
                kind, _, both = tag[1:].partition('】')
                for n in both.split(' × '):
                    quotes.setdefault(n, []).append((f'{kind}（{label_of(p)}）', [(t, '', lines)]))
    cards = {c['who'][0]: c for c in next(p for p in pages if p.get('endings'))['endings'][0][2]}
    seen = {}  # 名字 -> [(章号, 页面路径, 第一次开口的文本ID, 台词句数)]
    for p in chapters:
        count, first = Counter(), {}
        for _, items in p['sections']:
            for t, _, lines in items:
                for sp, _ in lines:
                    if sp in names:
                        count[sp] += 1
                        first.setdefault(sp, t)
        for n in count:
            seen.setdefault(n, []).append((label_of(p), page_path(p), first[n], count[n]))
    foes = {}  # 名字 -> [(章节链接, [时机, 职业, 等级, 物品])]
    for p, ds in zip(chapters, enemies):
        for data in ds:
            for when, us in [('开场', data['main']), *data['reinf'], *data['other']]:
                for u in us:
                    if u['name'] in names:
                        row = (chap[p['ks'][0]], [esc(when), esc(u['class']), u['lv'], esc('、'.join(u['items']))])
                        if row not in foes.setdefault(u['name'], []):
                            foes[u['name']].append(row)
    growth_stats = [s for s in STATS if s not in ('体格', '移动')]
    chips = lambda links: f'<div class="chips">{links}</div>'

    seq = [(f'chara/{c["slug"]}.html', c['name']) for c in chara]
    for i, c in enumerate(chara):
        n, path = c['name'], seq[i][0]
        u, parts = mine.get(n), []
        if u:
            g = [u['growth'][s] for s in growth_stats]
            parts.append(('能力', '<div class="cs"><h3>初期能力</h3>' + stat_table(['', '职业', 'Lv', *STATS], [
                ('加入时', [esc(classes[u['class']]['label']), u['lv']] + [u['base'][s] for s in STATS])])
                + '<h3>成长率（%）</h3>' + stat_table(['', *growth_stats, '合计'], [('成长率', g + [sum(g)])], heat=len(growth_stats)) + '</div>'))
        if n in foes:
            parts.append(('作为敌人登场', stat_table(['章节', '时机', '职业', 'Lv', '持有物品'], foes[n])))
        if n in cards:
            parts.append(('结局', ending_card(0, cards[n], None)))
        if n in quotes:
            parts.append(('阵亡与战斗台词', ''.join(
                f'<h3>{esc(kind)}</h3>' + ''.join(article(t, tag, lines, None) for t, tag, lines in items)
                for kind, items in sorted(quotes[n], key=lambda x: x[0] != '阵亡台词'))))
        if n in seen:
            parts.append(('出场章节', f'<details class="more"{"" if len(seen[n]) > 8 else " open"}>'
                                   f'<summary>出场 {len(seen[n])} 章，共 {sum(k for *_, k in seen[n])} 句台词</summary>'
                                   '<p class="note">数字是该章里的台词句数，点章节跳到第一次开口的地方。</p>' + chips(''.join(
                                       f'<a href="{LINK}{p}#t{t:04X}">{esc(lab)}<small>{k}</small></a>' for lab, p, t, k in seen[n]))
                                   + '</details>'))

        # 上方：游戏头像放大做主图 + 称号与名字、人物说明、职业 / 加入 / 支援
        facts = []
        if u:
            facts += [('职业', esc(classes[u['class']]['name'])), ('加入', f'<p>{chap[u["ch"]]}<br>{esc(u["how"])}</p>')]
            if u['items']:
                facts.append(('携带', esc('、'.join(u['items']))))
        if n in pairs:
            facts.append(('支援', chips(''.join(f'<a class="f" href="{names[o]["slug"]}.html">{who(o)}</a>' for o in pairs[n]))))
        title = cards[n]['title'][0] if n in cards else ''
        hero = (f'<section class="hero px"><figure class="art px"><img src="{LINK}{art["portrait"][n]}" alt="{esc(n)}"></figure>'
                f'<div class="id"><h1>{f"<small>{esc(title)}</small>" if title else ""}{esc(n)}</h1>'
                + (f'<p class="desc">{esc(c["desc"]).replace(" ", "<br>")}</p>' if c['desc'] else '')
                + ('<dl>' + ''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in facts) + '</dl>' if facts else '') + '</div></section>')
        top, bottom = pagers(seq, i, '上一位', '下一位')
        doc(path, n, top + hero + '<div class="cb"><nav class="toc">'
            + ''.join(f'<a href="#k{j}">{h}</a>' for j, (h, _) in enumerate(parts)) + '</nav><div class="sec">'
            + ''.join(f'<h2 id="k{j}">{h}</h2>{body}' for j, (h, body) in enumerate(parts)) + '</div></div>' + (SORT_JS if n in foes else ''),
            wide=True, pager=bottom)

    grid = lambda cs: '<ul class="people">' + ''.join(
        f'<li><a href="{LINK}chara/{c["slug"]}.html"><img src="{LINK}{art["portrait"][c["name"]]}" alt="" loading="lazy"><span>{esc(c["name"])}</span></a></li>'
        for c in cs) + '</ul>'
    doc('chara/index.html', '角色',
        '<h1>角色</h1><p class="note">点头像打开角色主页：人物说明、能力、入手方式、支援对象、出场章节、结局、阵亡与战斗台词。我方角色按加入顺序排列。'
        '头像和说明都取自游戏。</p>'
        f'<h2>我方角色（{len(chars)} 人）</h2>' + grid(c for c in chara if c['mine'])
        + '<h2>其他人物</h2><p class="note">不能加入我方、但台词较多的人物，按台词数排列。</p>' + grid(c for c in chara if not c['mine']),
        wide=True)


def write_enemies(doc, chapters, enemies, maps):
    """敌军配置：每张地图的关卡地图、开场敌军、头目、按回合和按条件出现的增援。"""
    tally = lambda us: '、'.join(f'{c} {n}' for c, n in Counter(u['class'] for u in us if not u['boss']).items())
    boss = lambda u: f'{u["name"]}（{u["class"]} Lv{u["lv"]}{"，" + "、".join(u["items"]) if u["items"] else ""}）'
    units = lambda us: '、'.join(filter(None, [tally(us), *dict.fromkeys(boss(u) for u in us if u['boss'])]))

    def body(data):
        out, main = [], data['main']
        if main:
            count = Counter(u['class'] for u in main if not u['boss'])
            named = dict.fromkeys(boss(u) for u in main if u['boss'])
            out.append(stat_table(['职业', f'开场（{len(main)}人）'], [(esc(c), [n]) for c, n in count.items()]) if count else f'<p>开场 {len(main)} 人。</p>')
            if named:
                out.append(f'<p class="boss"><b>头目</b>{esc("　".join(named))}</p>')
        rows = [(esc(t), [esc(units(us))]) for t, us in data['reinf'] + data['other']]
        if rows:
            out.append('<h4>增援</h4>' + stat_table(['时机', '敌军'], rows))
        return ''.join(out) or '<p class="note">这一章没有敌人。</p>'

    parts = []
    for p, ds in zip(chapters, enemies):
        halves = ('前半', '后半') if len(ds) > 1 else ('',)
        parts.append((f'<a href="{LINK}{page_path(p)}">{esc(p["title"])}</a>', label_of(p),
                      ''.join((f'<h3>{h}</h3>' if h else '') + maps([k]) + body(data) for h, k, data in zip(halves, p['ks'], ds))))
    nav = '<details id="idx" class="jump"><summary>索引</summary><p>' + \
          ''.join(f'<a href="#s{j}">{esc(label)}</a>' for j, (_, label, _) in enumerate(parts)) + '</p></details>'
    doc('data/enemies.html', '敌军配置',
        '<h1>敌军配置</h1><div class="note"><p>每章开头是关卡地图（开场时的地形，从游戏里解出）。开场时的敌军按职业统计，数字是人数；头目另列出等级和持有物品。'
        '「增援」按回合事件、交谈、地点等触发条件列出，标了回合范围的在范围内每回合各出现一次。等级是部队配置里的数值。</p></div>' + nav
        + ''.join(f'<h2 id="s{j}">{h}<a class="up" href="#idx">↑ 索引</a></h2>{b}' for j, (h, _, b) in enumerate(parts))
        + SORT_JS, wide=True)


def write_home(doc, chapters, epilogue):
    def card(p, img):
        label, _, title = p['title'].partition('　')
        pic = f'<img src="{LINK}img/{img}.png" alt="" loading="lazy">' if img else '<i></i>'
        return f'<li><a href="{LINK}{page_path(p)}">{pic}<span><small>{esc(label)}</small>{esc(title or label)}</span></a></li>'

    used = {COVER}

    def first_img(p):  # 章节卡片配图：优先用前面卡片没用过的对话背景
        imgs = list(p.get('bgs', {}).values())
        k = next((k for k in imgs if k not in used), imgs[0] if imgs else None)
        used.add(k)
        return k

    grid = lambda ps: '<ul class="chapters">' + ''.join(card(p, first_img(p)) for p in ps) + '</ul>'
    quick = (('角色主页', 'chara/index.html'), ('角色入手方式', 'data/characters.html'), ('角色成长率', 'data/characters.html#s1'),
             ('职业上限与成长率', 'data/classes.html'), ('武器与道具', 'data/items.html'), ('敌军配置', 'data/enemies.html'),
             ('支援组合', 'data/supports.html'), ('名词表', 'data/names.html'), ('游戏音乐', 'other/music.html'),
             ('阵亡与战斗台词', 'other/death.html'), ('未使用的剧情文本', 'other/unused.html'), ('结局', 'story/epilogue.html'))
    num = lambda p: int(re.sub(r'\D', '', label_of(p)) or 0)  # 序章 = 0
    groups = ''.join(f'<h2>{g}</h2>' + grid([p for p in chapters if min(num(p) // 10, 2) == j]) for j, g in enumerate(GROUPS))
    groups = groups[:-len('</ul>')] + card(epilogue, None) + '</ul>'
    body = (f'<figure class="cover"><img src="{LINK}img/{COVER}.png" alt="">'
            '<figcaption><h1>火焰纹章 天地之剑</h1><p>《烈火之剑》同人改版，中文版全文本与资料</p></figcaption></figure>'
            '<div class="note intro"><p>日本作者 38% 以《火焰纹章 烈火之剑》为底制作的同人作品（日文名「天地の剣」，英文名 Sword of Heaven and Earth），'
            '讲述琳的女儿萨娅在《封印之剑》同一时期的萨卡草原与伯尔尼作战的故事。中文版由 Logia（B 站：蒼碧の瞳，ROM 内署名「苍碧之瞳」）汉化。</p>'
            '<p>本站的文本和数据直接从中文版 ROM 中提取，仅供查阅参考，版权归原作者、汉化者和原作《火焰纹章》的权利方所有。</p></div>'
            + search_form('index.html')
            + '<ul class="quick">' + ''.join(f'<li><a href="{LINK}{href}">{t}</a></li>' for t, href in quick) + '</ul>'
            + groups
            + '<h2>阅读说明</h2><div class="note">'
            '<p>外传可以不打：到了岔路，游戏会在上一章结束时问要不要进入。</p>'
            '<p>【】里是触发条件，例如【第3回合】【萨娅与戴杨交谈】；标着相反条件的段落（如【查干在队时】和【查干不在队时】）一次只会看到其中一种。</p>'
            '<p>译文照 ROM 原样收录，人名前后写法不一（如莉蒂亚、莉蒂雅）和错别字都没有改动。'
            '每段开头的 #编号 是游戏内文本编号，可以用来精确定位和引用。</p></div>')
    doc('index.html', '火焰纹章 天地之剑 汉化版文本', body, wide=True)


SEARCH_JS = r"""(function(){
var f=document.querySelector("main form.search"),q=f.q,st=document.getElementById("st"),res=document.getElementById("res"),timer;
function esc(s){return s.replace(/[&<>"]/g,function(c){return{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]})}
function run(){
  var s=q.value.trim(),D=window.SEARCH_DATA;
  try{history.replaceState(null,"",s?"?q="+encodeURIComponent(s):location.pathname)}catch(_){}
  if(!s){st.textContent="";res.innerHTML="";return}
  if(!D){st.textContent="正在载入文本……";return}
  var terms=s.toLowerCase().split(/\s+/),id=/^#?[0-9a-f]{3,4}$/i.test(s)?("000"+s.replace("#","")).slice(-4).toUpperCase():null,hits=[];
  D.e.forEach(function(e){var low=e[2].toLowerCase();
    if(e[1]==id||terms.every(function(w){return low.indexOf(w)>=0}))hits.push(e)});
  st.textContent=hits.length?"找到 "+hits.length+" 段"+(hits.length>200?"，下面列出前 200 段":""):"没有找到包含「"+s+"」的文本";
  var re=new RegExp(terms.map(function(w){return esc(w).replace(/[.*+?^${}()|[\]\\]/g,"\\$&")}).join("|"),"gi");
  res.innerHTML=hits.slice(0,200).map(function(e){
    var p=D.p[e[0]],x=e[2],k=Math.max(0,x.toLowerCase().indexOf(terms[0])),a=x.lastIndexOf("\n",k)+1,b=k+terms[0].length+90;if(k-a>40)a=k-40;
    var snip=(a?"……":"")+x.slice(a,b).replace(/\n/g,"　")+(b<x.length?"……":"");
    return '<li><a href="'+p[0]+"#t"+e[1]+'"><small>'+esc(p[1])+" #"+e[1]+"</small>"+esc(snip).replace(re,"<mark>$&</mark>")+"</a></li>"}).join("")}
f.onsubmit=function(){run();return false};
q.oninput=function(){clearTimeout(timer);timer=setTimeout(run,200)};
q.value=new URLSearchParams(location.search).get("q")||"";
var js=document.createElement("script");js.src="search-data.js";js.onload=run;document.body.appendChild(js);run();
})()"""


def search_form(path):
    return (f'<form class="search" role="search" action="{LINK}search.html"><input type="search" name="q" '
            f'placeholder="搜索台词、人名、地名或文本编号" aria-label="搜索文本"{" autofocus" if path == "search.html" else ""}>'
            '<button>搜索</button></form>')


def write_search(doc, found, site):
    """全文搜索：全部文本写进 search-data.js（用 script 标签载入，本地直接打开网页也能用），在浏览器里查找。"""
    pages, entries = {}, []
    for path, where, t, s in found:
        entries.append([pages.setdefault((path, where), len(pages)), f'{t:04X}', s])
    with open(os.path.join(site, 'search-data.js'), 'w', encoding='utf-8') as f:
        f.write('window.SEARCH_DATA=' + json.dumps({'p': [list(k) for k in pages], 'e': entries},
                                                   ensure_ascii=False, separators=(',', ':')) + ';\n')
    doc('search.html', '全文搜索', '<h1>全文搜索</h1>' + search_form('search.html')
        + '<p class="note">搜索全部剧情、阵亡与战斗台词、结局和系统文本。多个关键词用空格隔开，表示同时包含；'
          '也可以输入文本编号（如 0940）。</p><p class="note" id="st"></p><ol class="results" id="res"></ol>'
        + f'<script>{SEARCH_JS}</script>')


MUSIC_SRC = (('封印之剑', 'https://serenesforest.net/music/binding-blade-game-rip/'), ('烈火之剑', 'https://serenesforest.net/music/blazing-sword-game-rip/'))
MUSIC_JS = """(function(){
var au=document.getElementById("au"),now=document.getElementById("now"),dl=document.getElementById("dl"),bs=[].slice.call(document.querySelectorAll(".tracks button")),cur=-1;
function play(i){if(cur>=0)bs[cur].removeAttribute("aria-current");cur=i;bs[i].setAttribute("aria-current","true");
  au.src=dl.href=bs[i].dataset.src;au.play();now.textContent=bs[i].querySelector("span").textContent+"　"+bs[i].querySelector("b").textContent;
  dl.download=now.textContent.replace("　"," ")+".m4a";dl.hidden=false}
bs.forEach(function(b,i){b.onclick=function(){if(i!=cur)play(i);else if(au.paused)au.play();else au.pause()}});
au.onended=function(){if(cur+1<bs.length)play(cur+1)};
})()"""


def write_music(doc, music):
    """游戏音乐：本作用到的曲子，音频在 docs/music/（《封印之剑》《烈火之剑》原声录音转成的 AAC）。"""
    row = lambda m: (f'<li><button type="button" data-src="{LINK}music/{esc(m["file"])}"><span>{m["no"]:03d}</span><b>{esc(m["title"])}</b>'
                     f'<small>{esc(m["zh"])}　《{m["from"]}》<br>{esc(m["note"])}</small></button></li>')
    lists = ''.join(f'<h2>{g}</h2><ol class="tracks">{"".join(row(m) for m in music if m["group"] == g)}</ol>' for g in dict.fromkeys(m['group'] for m in music))
    src = '、'.join(f'<a href="{u}" target="_blank" rel="noopener">《{n}》</a>' for n, u in MUSIC_SRC)
    n = Counter(m['from'] for m in music)
    doc('other/music.html', '游戏音乐',
        f'<h1>游戏音乐</h1><div class="note"><p>本作没有新作的曲子：逐首比对乐谱数据，用的是《烈火之剑》的原曲（{n["烈火之剑"]} 首）和从《封印之剑》移植来的曲子（{n["封印之剑"]} 首）。'
        '这里列出本作实际用到的曲目，章节出处从章节数据和事件脚本里读出；「系统」一组按底作里同一编号的用途标注。</p>'
        f'<p>音频是 Serenes Forest 录制的{src}原声（为减小体积重新压缩过），音色与本作可能略有差别。曲名是官方英文名，中文名取自两作中文版的音乐室。'
        '剧情里的环境音效不在音乐室里，没有收录。点曲名开始播放，播完自动接下一首。</p></div>'
        # 播放器浮在顶部。Chrome 的 ⋮ 菜单从按钮往上展开，有「下载」一项时会被挤出屏幕，
        # 所以原生菜单去掉下载（只剩播放速度，放得下），另在播放器栏里放下载链接
        '<div class="player"><p><span id="now">点下面的曲名开始播放</span><a id="dl" hidden>下载</a></p>'
        '<audio id="au" controls controlslist="nodownload" preload="none"></audio></div>'
        f'{lists}<script>{MUSIC_JS}</script>')


def export_art(rom, pids, pages, chara, items, site):
    """生成网页用到的图片（docs/img/）：说话人头像 f/（脸部 56×56）、有主页的角色的大头像 p/（96×80）、
    对话背景 bg/、剧情插画 cg/（240×160）、道具图标 i/（16×16）、关卡地图 map/（每格 16×16）。pids: tdtext.name_faces 的结果。
    返回 {'face': {名字: 路径}, 'portrait': {名字: 路径}, 'map': {章节序号: (路径, 宽, 高)}}。"""
    speakers, scenes, portraits = set(), {COVER}, {c['name'] for c in chara}
    for p in pages:
        scenes.update(p.get('bgs', {}).values())
        speakers.update(sp for _, sec in p['sections'] for _, _, lines in sec for sp, _ in lines if sp)
        speakers.update(n for pair in p.get('supports', ()) for n in pair)
    art = {'face': {}, 'portrait': {}, 'map': {}}
    for sub in ('f', 'p', 'bg', 'cg', 'i', 'map'):
        os.makedirs(os.path.join(site, 'img', sub), exist_ok=True)
    for name in speakers | portraits:
        pid = pids.get(name)
        face = None if pid is None else tdgfx.face_crop(rom.d, pid)
        if face is None:
            continue
        art['face'][name] = f'img/f/{pid:02x}.png'
        face.png(os.path.join(site, art['face'][name]))
        if name in portraits:
            art['portrait'][name] = f'img/p/{pid:02x}.png'
            tdgfx.portrait(rom.d, pid).png(os.path.join(site, art['portrait'][name]))
    for k in scenes:  # 'bg/NN' 对话背景、'cg/NN' 剧情插画，十进制编号
        (tdgfx.background if k[:2] == 'bg' else tdgfx.cg)(rom.d, int(k[3:])).png(os.path.join(site, 'img', k + '.png'), alpha=False)
    for k in {i['icon'] for i in items}:
        tdgfx.icon(rom.d, k).png(os.path.join(site, 'img', 'i', f'{k:02x}.png'))
    for k in [k for p in pages for k in p.get('ks', ())]:
        m = tdgfx.chapter_map(rom.d, POINTER_TABLE, CHAPTER_DATA - 0x70 + k * 0x94)
        art['map'][k] = (f'img/map/{k:02x}.png', m.w, m.h)
        m.png(os.path.join(site, art['map'][k][0]), alpha=False)
    return art
