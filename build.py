"""一键生成：从中文版 ROM 提取全部文本和数据，写出纯文本版（output/）和网站（docs/），最后跑自检。

用法：python3 build.py [ROM 路径]（默认取 rom/ 目录下的 1.22 版）
"""
import csv
import glob
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 用 python3 -I 运行时也能导入同目录模块
from tdtext import (BLANK, CHAPTER_DATA, CHAR_TABLE, CLASS_TABLE, ITEM_TABLE, JOIN, STORY, TEXT_COUNT, Rom, build_pages, chapter_enemies,
                    face_names, fmt, item_data, load_tbl, name_faces, people, residue, script, table, text, unit_data, write_txt)
from tdsite import export_art, write_site


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    rom = Rom(sys.argv[1] if len(sys.argv) > 1 else glob.glob(os.path.join(here, 'rom', '*1.22*.gba'))[0])
    tbl = load_tbl(os.path.join(here, 'td_cn.tbl'))
    out, site = os.path.join(here, 'output'), os.path.join(here, 'docs')
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(os.path.join(out, '章节'))
    faces = face_names(rom, tbl)
    pages = build_pages(rom, tbl, faces)

    with open(os.path.join(out, '全文本.txt'), 'w', encoding='utf-8') as f:
        for i in range(TEXT_COUNT):
            body = script(rom, tbl, i, faces)
            if body and not residue(rom, tbl, i):
                f.write('#%04X\n%s\n\n' % (i, fmt(body)))

    glossary = [['类别', '编号', '名称', '说明']]
    for kind, base, size, off in (('人物', CHAR_TABLE, 0x34, 4), ('职业', CLASS_TABLE, 0x54, 4), ('道具', ITEM_TABLE, 0x24, 6)):
        for k, name_id, a in table(rom, tbl, base, size, off):
            name, desc = text(rom, tbl, name_id).replace('\n', ''), text(rom, tbl, rom.u16(a + 2)).replace('\n', ' ')
            if name not in ('', BLANK):
                glossary.append([kind, '%02X' % k, name, '' if desc in (name, '萨娅', BLANK) else desc])
    told = {(r[0], r[2]) for r in glossary if r[3]}
    glossary = [r for r in glossary if r[3] or (r[0], r[2]) not in told]  # 没有说明的同名条目
    with open(os.path.join(out, '名词表.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        csv.writer(f).writerows(glossary)
    for p in pages:
        write_txt(p, os.path.join(out, '章节' if 'ks' in p else '', p['name'] + '.txt'))

    names = {k: text(rom, tbl, nid) for k, nid, _ in table(rom, tbl, CHAR_TABLE, 0x34, 4)}
    units, items = unit_data(rom, tbl), item_data(rom, tbl)
    music = json.load(open(os.path.join(here, 'music.json'), encoding='utf-8'))  # 曲目表，音频在 music/
    chapters = [p for p in pages if 'ks' in p]
    enemies = [[chapter_enemies(rom, tbl, k, names) for k in p['ks']] for p in chapters]
    pids = name_faces(rom, tbl, faces, units[0])
    chara = people(rom, tbl, pages, units[0], pids)
    shutil.rmtree(site, ignore_errors=True)  # docs/ 全部由脚本生成，先清空，免得留下改名前的旧页面
    os.makedirs(site)
    shutil.copytree(os.path.join(here, 'music'), os.path.join(site, 'music'))
    art = export_art(rom, pids, pages, chara, items, site)
    write_site(pages, glossary, units, items, music, enemies, site, art, chara)  # GitHub Pages：main 分支 /docs

    # ---- 自检：人工核对过的原文和数据，每一条对应一个修过的错误 ----
    page = {p['title'].partition('　')[0]: p for p in pages}
    tags = lambda n: {t: tag for _, items in page[n]['sections'] for t, tag, _ in items}
    said = lambda n, t: [x for _, items in page[n]['sections'] for tt, _, lines in items if tt == t for x in lines]
    # 章节：33 章 34 张地图，章号从 ROM 读出
    assert len(chapters) == 33 and [k for p in chapters for k in p['ks']] == STORY and len(art['map']) == 34
    assert [p['title'] for p in chapters][:1] + [p['title'] for p in chapters][-2:] == ['序章　启程之时', '第26章　伟大的神', '第27章　黎明']
    assert [n for n in page if n.endswith('外传')] == ['第4章外传', '第8章外传', '第16章外传', '第17章外传', '第24章外传']
    assert all(0x9C8 in tags(n) for n in ('第4章', '第8章', '第16章', '第17章', '第24章')) and 0x9C8 not in tags('第5章')  # 「要进入外传地图吗？」
    assert '漩涡' in page['第3章']['title']  # 码表：漩（9DB6）
    assert '〓' not in ''.join(x for p in pages for _, items in p['sections'] for *_, ls in items for _, x in ls)  # 码表没有缺字
    assert '故乡' in ''.join(x for p in chapters for _, items in p['sections'] for *_, ls in items for _, x in ls)  # 码表：乡（3F），不是缺字的「？」
    # 世界地图旁白按章节条目里的编号取；序章第一句是汉化者署名，按原文分行
    assert said('序章', 0x837)[:3] == [(None, '蓝本来源：苍碧之瞳'), (None, '重置汉化：堇天'), (None, '艾雷布大陆')], said('序章', 0x837)[:3]
    assert 0xB6F in tags('第24章') and 0xBA2 in tags('第24章外传') and 0xBA8 in tags('第25章') and 0xBA3 in tags('第26章')
    # 分支和结尾
    assert not any('【分支' in tag for p in pages for _, items in p['sections'] for _, tag, _ in items)  # 条件全部认出来了
    assert {0xAF3, 0xAAF, 0xB0F, 0xAE8, 0xAF4, 0xB04, 0xAFB} <= set(tags('第19章'))  # 旗标 3 由特修斯的阵亡台词设上，结尾才会播放
    assert tags('第6章')[0x8AB] == '【第15回合】【未击败首领时】'  # 1.22 版补上了跳转的标签
    assert not any(a == b for tag in tags('第5章').values() for a, b in re.findall('【(.+?)与(.+?)交谈】', tag))  # 自己和自己交谈的占位条目
    assert tags('第17章')[0xA92] == '【第7回合】【塞菲尔未阵亡时】' and tags('第8章外传')[0xBFF] == '【多尔卡斯不在场时】【村民阵亡时】'  # 只在本章有效的阵亡旗标
    assert (tags('第12章')[0xA0B], tags('第12章')[0xA09]) == ('【说服了希克妮时】', '【没有说服希克妮，或希克妮已阵亡时】')  # 旗标 0x88 在没有说服时也会设上
    assert sum(tag.startswith('【通关后】') for tag in tags('第27章').values()) >= 1  # 通关后的剧情接在最后
    assert 'bg/91' not in {b for p in chapters for b in p['bgs'].values()}  # 全黑的背景不当场景图
    # 说话人
    speakers = {sp for p in chapters for _, items in p['sections'] for *_, lines in items for sp, _ in lines}
    assert not any(sp and sp.startswith('头像') for sp in speakers)  # 每张头像都认出了人
    assert ('泰戈尔', '喂喂！') in [x for p in chapters for _, items in p['sections'] for t, _, ls in items if t == 0xA05 for x in ls]
    assert all(sp for _, items in page['阵亡与战斗台词']['sections'] for *_, ls in items for sp, _ in ls)  # 每句都有说话人（#08EE 是萨娅先开口）
    assert ('阿鲁艾尔', '您在这种地方吗。') in said('第27章', 0xC3D) and '画外音' not in speakers
    # 战斗台词、支援、结局、没用到的文本
    assert len([s for s in page['结局']['endings'][0][2]]) == 51 and [c['who'] for c in page['结局']['endings'][0][2] if c['missing']] == [['海尔佳'], ['布鲁诺']]
    assert len(page['支援组合']['supports']) == 132  # 0x38 × 西蒙是底包残留的条目
    assert len(page['未使用的剧情文本']['sections'][0][1]) == 60
    assert not any(x == '空' for p in pages for _, items in p['sections'] for *_, ls in items for _, x in ls)  # 译者把没用到的原版文本改成了「空」，不收
    # 角色、职业、道具、敌军
    chars, _, classes = units
    char = {c['name']: c for c in chars}
    assert len(chars) == 51 == len(JOIN) and char['雅拉夫']['lv'] == 5 and classes[char['莉赛特']['class']]['name'] == '修女'  # 取加入那一章的配置，不是人物表
    assert list(char['萨娅']['growth'].values())[:7] == [75, 40, 45, 60, 50, 25, 15] and classes[2]['to'] == [8]
    assert len(items) == 155 and items[0]['name'] == '铁剑'
    assert sum(len(e['main']) for es in enemies for e in es) == 818 and all(e['main'] for es in enemies for e in es)  # 有战前准备的章节取事件头的部队
    assert next(m for m in music if 8 in m['ids'])['from'] == '封印之剑'  # 1.22 版把友军回合的曲子换成了《封印之剑》的原曲
    # 音乐：各章地图用到的曲子都在曲目表里；40 是没有音轨的静音
    ids = {i for m in music for i in m['ids']}
    assert {rom.u16(CHAPTER_DATA - 0x74 + k * 0x94 + 0x16 + 2 * j) for k in STORY for j in range(3)} <= ids
    assert {m['file'] for m in music} == set(os.listdir(os.path.join(site, 'music')))
    # 网页：内部链接和图片都存在，锚点有效
    files = {os.path.relpath(os.path.join(d, f), site) for d, _, fs in os.walk(site) for f in fs}
    assert '天と地' not in open(os.path.join(site, 'index.html'), encoding='utf-8').read()  # 日文名是「天地の剣」
    read = {f: open(os.path.join(site, f), encoding='utf-8').read() for f in files if f.endswith('.html')}
    anchors = {f: set(re.findall(r'\bid="?([^" >]+)', s)) for f, s in read.items()}
    for f, s in read.items():
        for url in re.findall(r'(?:href|src|data-src)="([^"]+)"', re.sub('<script>.*?</script>', '', s, flags=re.S)):
            if not url.startswith('http'):
                path, _, frag = url.partition('#')
                target = os.path.normpath(os.path.join(os.path.dirname(f), path)) if path else f
                assert target in files and (not frag or frag in anchors[target]), (f, url)
    assert len({c['slug'] for c in chara}) == len(chara) == len(art['portrait']) == 89
    ray = read[f'chara/{next(c["slug"] for c in chara if c["name"] == "萨娅")}.html']
    assert all(x in ray for x in ('草原的霸者', '罗鲁卡族长琳迪斯的女儿', '初期能力', '出场章节')) and 'feh' not in ray
    c01 = read['story/c01.html']  # 剧情页在正文后放收起的「本章地图」
    assert c01.index('<details class="chmap">') > c01.rindex('class="av"') and read['story/c31.html'].count('img/map/') == 2
    assert all(r[3] for r in glossary if r[0] == '人物' and r[2] == '耶克')  # 没有说明的同名条目不列
    mpage = read['other/music.html']  # 播放器浮在顶部时 ⋮ 菜单往上展开，「下载」会出屏幕：原生菜单去掉下载，播放器栏另放链接
    assert 'controlslist="nodownload"' in mpage and 'id="dl"' in mpage and mpage.index('class="player"') < mpage.index('class="tracks"')
    assert not any('>空<' in h for h in read.values())  # 译者填的占位名字不出现在网页上
    assert not any(re.search('>头像[0-9A-F]{2}<', h) for h in read.values())  # 网页上的说话人都有名字
    print('完成：', out, site)


if __name__ == '__main__':
    main()
