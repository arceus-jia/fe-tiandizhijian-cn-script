"""火焰纹章外传 天地之剑（同人作品，以日版《烈火之剑》AE7J 为底）文本解码。地址来自本 ROM 反汇编，换版本需重新确认。"""
import collections
import re
import struct

TEXT_COUNT = 4661
# 字库：按低字节查表（192 项，低字节 0x40 起），再沿链表找高字节相同的字模；见 0x0842FF08。
# 字模：[下一个][高字节][宽度][0][0] + 16 行，每行 u32，每像素 2 位
TALK_FONT, MENU_FONT = 0xBDC1E0, 0xBC1FEC


class Rom:
    def __init__(self, path):
        self.d = open(path, 'rb').read()
        self.tree = self.u32(0x6E0) - 0x08000000
        self.root = self.u32(self.u32(0x6DC) - 0x08000000) - 0x08000000
        self.table = self.u32(0x13370) - 0x08000000

    def u32(self, a):
        return struct.unpack_from('<I', self.d, a)[0]

    def u16(self, a):
        return struct.unpack_from('<H', self.d, a)[0]

    def raw(self, i):
        """第 i 条文本的原始字节（Huffman 解压后，不含结尾 0）。"""
        p = self.u32(self.table + i * 4)
        if p >= 0x88000000:  # 未压缩文本
            p -= 0x88000000
            return self.d[p:self.d.index(0, p)]
        p -= 0x08000000
        out, node, bit, cur = bytearray(), self.root, 0, self.d[p]
        while True:
            l, r = self.u16(node), self.u16(node + 2)
            if r & 0x8000:  # 叶子：低字节、高字节依次输出
                if l & 0xFF == 0:
                    return bytes(out)
                out.append(l & 0xFF)
                if l >> 8:
                    out.append(l >> 8)
                node = self.root
                continue
            b = (cur >> bit) & 1
            bit += 1
            if bit == 8:
                p, bit = p + 1, 0
                cur = self.d[p]
            node = self.tree + (r if b else l) * 4

    def glyph(self, code, font=TALK_FONT):
        """返回 (宽, 高, 像素行列表)，像素值 3=笔画；字库里没有的返回 None。单字节字（ASCII）按低字节 0x40 查。"""
        hi, lo = (code >> 8, code & 0xFF) if code > 0xFF else (code, 0x40)
        g = self.u32(font + (lo - 0x40) * 4)
        while g:
            g -= 0x08000000
            if self.d[g + 4] == hi:
                return self.d[g + 5], 16, [[(self.u32(g + 8 + 4 * r) >> 2 * x) & 3 for x in range(16)] for r in range(16)]
            g = self.u32(g)


def tokens(s):
    """切分成 (类型, 字节)：'char' 一个字（双字节，或单字节 ASCII），'ctl' 控制码（含参数）。"""
    k = 0
    while k < len(s):
        b = s[k]
        if b == 0x10:
            yield 'ctl', s[k:k + 3]; k += 3
        elif b == 0x80:
            yield 'ctl', s[k:k + 2]; k += 2
        elif b >= 0x81 and s[k + 1:k + 2] >= b'\x40':  # 高字节 >= 0x81 且低字节 >= 0x40 才是双字节字（见 0x0842FFC0）
            yield 'char', s[k:k + 2]; k += 2
        elif b >= 0x20:
            yield 'char', s[k:k + 1]; k += 1
        else:
            yield 'ctl', s[k:k + 1]; k += 1


CHAR_TABLE, CLASS_TABLE, ITEM_TABLE = 0xC4C124, 0xC4F468, 0xC51538  # 条目大小 0x34 / 0x54 / 0x24
# [OpenX] 0x08–0x0F 选中位置；0x80 0x0A–0x11 [MoveX] 把当前头像移到对应位置
MOVE_TO = {0x0A: 0x08, 0x0B: 0x09, 0x0C: 0x0A, 0x0D: 0x0B, 0x0E: 0x0C, 0x0F: 0x0D, 0x10: 0x0E, 0x11: 0x0F}
INLINE = {0x05: '{金额}', 0x20: '{军师名}', 0x22: '{道具}'}


def load_tbl(path):
    return {int(l.split('=', 1)[0], 16): l.split('=', 1)[1].rstrip('\n') for l in open(path, encoding='utf-8') if '=' in l}


def text(rom, tbl, i):
    """不含控制码的纯文本，换行保留。"""
    out = []
    for kind, b in tokens(rom.raw(i)):
        if kind == 'char':
            out.append(tbl.get(int.from_bytes(b, 'big'), '〓'))
        elif b == b'\x01':
            out.append('\n')
    return ''.join(out).strip()


def script(rom, tbl, i, faces, state=None, voice=None):
    """转成剧本行：[(说话人或None, 台词), ...]。faces: 头像编号 -> 人名。
    state: 场景里已显示的头像 {'slots', 'cur'}，传入则沿用并更新（同一场景跨多条文本时）。
    voice: 从没有头像的位置开口时的说话人（如「画外音」），默认不标。"""
    state = {'slots': {}, 'cur': None} if state is None else state
    lines, buf, slots, cur = [], [], state['slots'], state['cur']
    for slot, name in SLOT_FIXES.get(i, {}).items():  # 本段从未加载、只能按同组场景补上的位置
        slots.setdefault(slot, name)
    speaker = slots.get(cur)
    fresh = set()  # 本段文本里加载过头像的位置
    seen = set(slots)  # 本段里有人站过的位置：人移走后又从这里开口的，多半还是那个人，不算画外音
    mover, ghost = None, {}  # 刚移动完的人；紧接着从没人站过的旁边位置开口时，说话的就是他（作者用「原地移动」做动作，对话框另开在旁边）

    def off(c):
        if c in slots or c in seen:
            return slots.get(c)
        if mover:
            ghost[c] = mover
        return ghost.get(c, voice)
    pending_name = None  # 0x80 0x23 后第一行是名字标签

    def flush():
        s = ''.join(buf).strip()
        if s:
            lines.append((speaker, s))
        buf.clear()

    for kind, b in tokens(rom.raw(i)):
        if kind == 'char':
            ch = tbl.get(int.from_bytes(b, 'big'), '〓')
            (pending_name if pending_name is not None else buf).append(ch)
            continue
        c = b[0]
        if c == 0x01:
            if pending_name is not None:
                flush(); speaker = ''.join(pending_name).rstrip('：:'); pending_name = None
        elif c in (0x02, 0x03):
            flush()
        elif 0x08 <= c <= 0x0F:
            flush(); cur = c; speaker = off(c)
            mover = None if c in slots else mover
        elif c == 0x10:
            flush(); mover = None; face = b[1] + (b[2] << 8) - 0x100
            name = faces.get(face, '头像%02X' % face)
            for k in [k for k, v in slots.items() if v == name and name and k not in fresh]:
                del slots[k]  # 角色在本段换了位置：从上一段继承来的旧位置作废
            slots[cur] = name; speaker = name; fresh.add(cur); seen.add(cur)
        elif c == 0x11:
            flush(); slots.pop(cur, None); speaker = None
        elif c == 0x80:
            if b[1] in INLINE:
                buf.append(INLINE[b[1]])
            elif b[1] == 0x23:
                flush(); pending_name = []
            elif b[1] in MOVE_TO:  # 移到有人的位置时两人互换（如波鲁和加斯敏轮流站到前排）
                flush(); to = MOVE_TO[b[1]]
                seen.update((cur, to))
                moving = slots.pop(cur, None)
                if moving is not None:  # 原位置已空（重复的移动指令）时不互换，只切换当前位置
                    other = slots.pop(to, None)
                    slots[to] = moving
                    if other is not None:
                        slots[cur] = other
                cur, speaker = to, off(to)
                mover = slots.get(to)
    flush()
    state['cur'] = cur
    if i in SPEAKER_FIXES:  # 键是台词，或第几行（同一句话出现两次时）
        fix = SPEAKER_FIXES[i]
        lines = [(fix.get(n, fix.get(s, sp)), s) for n, (sp, s) in enumerate(lines)]
    return lines


# 本段文本没加载、但同组场景里固定由该角色站的位置：文本ID -> {位置: 说话人}
SLOT_FIXES = {}
# 原文站位码与实际站位对不上、推断不出的个别段落，按剧情手动指定：文本ID -> {台词: 说话人}
SPEAKER_FIXES = {  # 多是画面外先开口、随后才登场的人
    0x951: {'嘎啊！': '雷夫'},  # 扑向谢尔盖被打倒
    0x9CB: {'嘁！': '山贼'},  # 帕斯卡「喂，那边的矮子！」
    0x9D2: {'朱诺大人！大事不好了！': '士兵'}, 0x9D4: {'不可轻视她。': '洛基'},
    0x9FD: {'慢着！': '朱诺'},  # 下一段 #09F7 / #0A00 登场
    0xA05: {'喂喂！': '泰戈尔', '突然闯进来连招呼都不打！': '泰戈尔'}, 0xA0D: {'这样真的就不会被敌人探知到了吗？': '修道院长'},
    0xA2F: {0: '特莱吉娜', 1: '特莱吉娜'}, 0xA36: {'慢着！': '布露妮娅'},
    0xA3D: {'哎呀，把我忘了可不好办啊。': '希克妮'}, 0xA8E: {'打扰了！': '士兵'}, 0xB10: {'肯特，抬起头来。': '琳'},
    0xC84: {'族长，您就别为难大小姐啦。': '托格里尔'},  # 察丝接着喊「爷爷！」
    0xC3D: {'您在这种地方吗。': '阿鲁艾尔'},  # 随后登场
}
# 头像号 -> 名字：人物表里没有的头像，以及人物表里指向的是烈火残留条目、或小首领借用了杂兵头像的。逐个渲染出脸、对照台词认的
FACE_NAMES = {
    0x4A: '阿鲁艾尔',  # 运输队被击倒时的台词（残留文本 #0A7C，底作里是马利纳斯）
    0x8B: '米卡鲁',  # 《烈火之剑》的山贼，头像和底作同一张；只出现在残留文本 #08C8
    0x10: '琳', 0x57: '琳',  # 被俘后的琳（#0859、#094F）
    0x1B: '特修斯',  # 人物表里先出现的是阿特斯（残留条目）；#0859 葛拉哈称「洛基先生，特修斯先生」
    0x28: '朱诺',  # #09C4 自称「保守派盟主代理朱诺」
    0x29: '纳西恩',  # #089C 甘兹称「纳西恩大人」
    0x2A: '传令骑士',  # #0912 传达伯尔尼国王命令的龙骑士，没有报名字
    0x30: '泽农', 0x54: '泽农',  # 露出伤疤的脸（#0BCC）、幻影（#0A79）
    0x33: '艾妮奥',  # 不安的表情（#09A7）
    0x34: '苏',  # #08C2 萨娅喊「苏！」
    0x39: '莉迪亚',  # #09C9 戴眼罩的莉迪亚
    0x3A: '特莱吉娜', 0x3B: '泰戈尔',  # 人物表里先出现的是残留条目（察丝、阿鲁艾尔）
    0x3E: '司祭',  # #0A13 借给众人房子的神父，没有报名字
    0x3F: '吉迪翁',  # #0A74
    0x41: '安娜', 0xDF: '安娜',
    0x45: '雷纳多',  # #09CC「叫我雷纳多就行」
    0x46: '罗伊',  # #0B78
    0x47: '布露妮娅',  # #0A36 察丝称「布露妮娅殿下」；人物表里的是没有名字的残留条目
    0x53: '伊冬',  # #0A92 塞菲尔喊「伊冬在吗！」
    0x9B: '艾利乌德', 0x9D: '艾利乌德',  # 尾声（#0C3C、#0C8D）、泽农现身（#0A79）
    0x59: '肯特',  # #0B0B
    0x5D: '玛多克',  # #09DF
    0x7A: '奈哥尔',  # 剪影（#0BAB「那家伙就是奈哥尔」）
    0xA2: '修道院长',  # #0A0D
    0xA4: '伊斯特拉伯爵',  # #089C 纳西恩称「伯爵殿下」
    **{k: '士兵' for k in (0xA5, 0xA7, 0xA8)},
    0xA3: '士兵',  # #0C51「宴会准备好了。萨娅大人，各位」
    0xA6: '伯尔尼兵',  # 红甲杂兵；帕特（第24章小首领）也用这张脸
    0xBA: '蒙面人', 0xBC: '山贼', 0xBD: '山贼',
    **{k: '市民' for k in (0xAA, 0xAB, 0xB0, 0xB1, 0xB8, 0xB9)},
    0xFEFF: '（当前角色）',  # [LoadFace 0xFFFF]：触发事件的单位
}


def face_names(rom, tbl):
    """头像编号 -> 人名：人物表 +6 的头像号，其余手动补。"""
    faces = {}
    for _, name_id, a in table(rom, tbl, CHAR_TABLE, 0x34, 4):
        if rom.u16(a + 6) and text(rom, tbl, name_id) not in ('', BLANK):
            faces.setdefault(rom.u16(a + 6), text(rom, tbl, name_id))
    faces.update(FACE_NAMES)
    return faces


def table(rom, tbl, base, size, num_off):
    """遍历人物/职业/道具表，返回 [(编号, 名称文本ID, 条目地址)]。"""
    rows, k = [], 1
    while rom.d[base + k * size + num_off] == k and rom.u16(base + k * size) < TEXT_COUNT:
        a = base + k * size
        rows.append((k, rom.u16(a), a)); k += 1
    return rows


BLANK = '空'  # 译者把用不到的底包文本统一换成了「空」


def residue(rom, tbl, t):
    """用不到的底包文本（译者填成了「空」）。"""
    return text(rom, tbl, t) == BLANK


def reuses_faces(raw):
    """文本在加载某个位置的头像之前就用到了它（说话/清除/移动）：说明接着上一段的场面。"""
    loaded, cur = set(), None
    for kind, b in tokens(raw):
        if kind == 'char':
            if cur is not None and cur not in loaded:
                return True
        elif 0x08 <= b[0] <= 0x0F:
            cur = b[0]
        elif b[0] == 0x10:
            loaded.add(cur)
        elif (b[0] == 0x11 or (b[0] == 0x80 and b[1] in MOVE_TO)) and cur is not None and cur not in loaded:
            return True
    return False


def fmt(lines):
    return '\n'.join(f'{sp}：{s}' if sp else s for sp, s in lines)


# ---------------- 章节与事件 ----------------
CHAPTER_DATA = 0xD62184   # 第 0 章条目里「事件编号」字节的位置；条目 0x94 字节（开头在 -0x70），-4 处是章节名文本ID，+0xC 是章号 × 2（奇数是外传）
POINTER_TABLE = 0xD648F4  # 事件头等的指针表
WORLDMAP_IDX = 252        # 指针表 252 + 章节条目 +1 处的字节（0 = 没有）= 该章开头的世界地图旁白（指令 0xB4 文本ID）
EVENT_OPS = 0xC00038      # 事件指令表：每条 [处理函数][长度（字）]，0x00～0xEB，见 0x0800D550
OP_COUNT = 0xEC
CLEAR_UNITS = 0x0807B32D  # 指令 0x3C 调用的函数：清掉全部敌军和友军（换到过场地图、换回战场时用）
CLEAR_FACES = 0x0800EBBD  # 清掉头像和对话框
PARTY_FUNC, PARTY_LINES = 0x0807EA0D, 0xD87684  # 指令 0x40 调用的函数：按表（每项 8 字节 [角色][文本ID]，角色 0 结束）让出击的同伴各说一句
FINALE = {42: (0xD8A0E8, 0xD8A150)}  # 通关（指令 0x80）之后播放的剧情：片尾前、片尾后各一段，这里是存放脚本指针的地方（见 0x08013130、0x08013160 → 0x08D8A0E0、0x08D8A148）
CG_COUNT, BG_COUNT = 66, 95
SCRIPTS = range(0x08D00000, 0x09B00000)
# 剧情章节按 0x7F（进入下一章）指令连起来的播放顺序；其余章节条目（12、18、25、30、32、33、35、38、41、43～47）是没用到的烈火原版残留
STORY = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16, 17, 19, 20, 21, 22, 23, 24, 26, 27, 28, 29, 31, 34, 36, 37, 39, 40, 42]

OLD_FINALE = 0x08D89508  # 片尾后最后一段调用的《烈火之剑》原版片尾剧情（有通关记录时才播放，日文原文没改过），不收


def event_header(rom, k):
    return rom.u32(POINTER_TABLE + 4 * rom.d[CHAPTER_DATA + k * 0x94]) - 0x08000000


def chapter_label(rom, k):
    n = rom.d[CHAPTER_DATA + k * 0x94 + 0xC]
    return '序章' if not n else f'第{n // 2}章' + ('外传' if n & 1 else '')


def event_lists(rom, k):
    """第 k 章事件头里各张事件表的条目：[(类型, 条目类型号, 旗标, 脚本指针, 参数…)]。
    回合 [2, 旗标][脚本][起始回合, 结束回合, 阶段][模式]，[1, 旗标][脚本][条件旗标]；交谈 [3, 旗标][脚本][角色A, 角色B][-]；
    地点 [5/6, 旗标][脚本][x, y, 地形指令]；其他 [1, 旗标][脚本][条件旗标]、[11, 旗标][脚本][区域]、[14, 旗标][脚本][判断函数]。"""
    h, out = event_header(rom, k), []
    for off, kind in ((0, 'turn'), (4, 'talk'), (8, 'loca'), (0xC, 'misc')):
        e = rom.u32(h + off) - 0x08000000
        while rom.u32(e):
            c, size = rom.u16(e), 16 if rom.u16(e) in (2, 3, 4) else 12
            out.append((kind, c, rom.u16(e + 2), rom.u32(e + 4), rom.u32(e + 8)))
            e += size
    return out


def walk(rom, p, stop=frozenset(), depth=0):
    """事件脚本按 4 字节字线性走读：[(指令, 参数…)]。指令字低 16 位是指令、高 16 位是参数，长度取自 ROM 的指令表。
    走到 ENDA/ENDB（0x0A/0x0B）且没有还没遇到的前向标签为止；0xCC 调用子脚本（就地展开），0x56 转到另一段脚本。"""
    a, out, pending, scope = p - 0x08000000, [], set(), (depth, p)
    while True:
        op, hi = rom.u16(a), rom.u16(a + 2)
        if op >= OP_COUNT or op == 0 and hi or a + 0x08000000 != p and a + 0x08000000 in stop:
            return out
        n = rom.u32(EVENT_OPS + 8 * op + 4)
        arg = [rom.u32(a + 4 * j) for j in range(1, n)]
        if op in TEXT_OPS:
            first, cnt, keep = TEXT_OPS[op]
            ids = [t for t in arg[first:first + cnt] if 0 < t < TEXT_COUNT]
            if ids:
                out.append(('text', ids, keep))
        elif op == 0x05:
            out.append(('bg', f'bg/{hi:02d}' if hi < BG_COUNT else None))
        elif op in (0xD6, 0xDD):  # 剧情插画：0xD6 高 16 位是编号；0xDD 渐变切换，第 1 个参数是编号
            out.append(('cg', f'cg/{hi if op == 0xD6 else arg[0]:02d}'))
        elif op == 0x09 or op == 0x3C and arg[0] == CLEAR_FACES:
            out.append(('rema',))
        elif op == 0x3C and arg[0] == CLEAR_UNITS:
            out.append(('clear',))
        elif op == 0xDA:
            out.append(('caption', arg[0]))
        elif op in UNIT_OPS:
            for q in arg[UNIT_OPS[op]:]:
                out.append(('units', q))
        elif op == 0x63:
            out.append(('side', arg[0], arg[1]))  # 改变阵营：[角色][0 我方、0x40 友军、0x80 敌方]
        elif op == 0x40 and arg[0] == PARTY_FUNC:  # 最终章第1回合：出击的同伴依次各说一句
            a2 = PARTY_LINES
            while rom.u32(a2):
                out.append(('party', rom.u32(a2), rom.u32(a2 + 4))); a2 += 8
        elif op == 0x69:
            out.append(('remove', arg[0]))  # 撤下角色
        elif op in (0x74, 0x75):
            out.append(('setflag' if op == 0x74 else 'clrflag', hi))
        elif op == 0xCC and depth < 4 and arg[0] != OLD_FINALE:
            out += walk(rom, arg[0], stop, depth + 1)
        elif op == 0x7F:
            out.append(('next', hi))
        elif op == 0x42:
            pending.discard(arg[0]); out.append(('label', (scope, arg[0])))
        elif op == 0x43 or op in IF_OPS:
            lab = arg[0]
            pending.add(lab)
            always = ALWAYS.get((op, hi))  # 固定走困难模式、艾利乌德篇：这几个判断的结果不变
            if op == 0x43 or always:
                out.append(('goto', (scope, lab)))
            elif always is None:
                out.append(('if', (scope, lab), (op, hi, *arg[1:])))
        elif op in (0, 0x0A, 0x0B, 0x56):
            if op == 0x56 and depth < 4:
                out += walk(rom, arg[0], stop, depth + 1)
            if not ahead(rom, a + 4 * n, pending, stop):
                return out
            out.append(('stop',))
        a += 4 * n


def ahead(rom, a, labels, stop):
    """ENDA 之后还有没有这些标签（同一段脚本里，不越过别的脚本的开头）。"""
    for _ in range(400):
        op = rom.u16(a)
        if not labels or op >= OP_COUNT or op == 0 or a + 0x08000000 in stop:
            return False
        if op == 0x42 and rom.u32(a + 4) in labels:
            return True
        a += 4 * rom.u32(EVENT_OPS + 8 * op + 4)
    return False


# 显示文本的指令：(第几个参数开始是文本ID, 文本个数, 是否沿用上一条文本的头像)。0x17/0x18 是男/女军师两版，0x19～0x1B 是条件两版
TEXT_OPS = {0x0D: (0, 1, False), 0x11: (0, 1, True), 0xD2: (0, 1, True), 0xD4: (0, 1, True), 0xA5: (1, 1, False),
            0x0F: (0, 2, False), 0x12: (0, 2, True), 0x17: (0, 2, False), 0x18: (0, 2, True),
            0x19: (1, 2, False), 0x1A: (1, 2, False), 0x1B: (1, 2, False)}
UNIT_OPS = {0x30: 0, 0x31: 0, 0x32: 1, 0x33: 0, 0x34: 0, 0x35: 1, 0x36: 0}  # 载入部队：第几个参数开始是部队配置指针
# 条件判断（第一个参数是目标标签，第二个是角色、旗标或函数），语义来自反汇编 0x0800D3F0 起的处理函数：
# 0x44/0x45 角色不在队/未出击时跳转，0x46/0x47 函数为真/假时跳转，0x4A/0x4B 旗标已设/未设时跳转，0x4C 不是该角色触发时跳转，
# 0x53 角色没有阵亡时跳转，0x54 回合数达到时跳转，0x55 角色不在场时跳转（0x4C、0x55 高 16 位非 0 时相反）
IF_OPS = {*range(0x44, 0x56)}
ALWAYS = {(0x4D, 0): True, (0x4E, 0): False, (0x4F, 0): True, (0x52, 0): True}


def flag_names(rom, k, names):
    """事件旗标 -> 含义：阵亡台词表里每个角色阵亡时设的旗标（>= 0x66，全局），以及第 k 章里交谈、拜访设的旗标。"""
    out = {}
    for e in range(DEATH_TABLE, len(rom.d), 16):
        if not rom.d[e]:
            break
        if rom.u32(e + 12) > 0x65:
            out.setdefault(rom.u32(e + 12), names.get(rom.d[e], '?') + '阵亡')
    lists = event_lists(rom, k)
    for kind, c, f, p, w in lists:
        if not f or sum(x[2] == f for x in lists if x[3] in SCRIPTS) > 2:
            continue
        a, b = w & 0xFF, w >> 8 & 0xFF
        if kind == 'talk' and a in names and b in names:
            out.setdefault(f, f'{names[a]}与{names[b]}交谈过')  # 同一个旗标可能还有一行占位用的配对（第7章 萨娅×蒙塔古），以第一行为准
        elif c == 6:
            out.setdefault(f, '拜访过村庄')
    out.setdefault(2, '击败首领')
    for f, cs in RECRUITED.items():
        out[f] = ('【' + '、'.join(names.get(c, '?') for c in cs) + '没有加入时】', ''.join(f'【{names.get(c, "?")}加入时】' for c in cs))
    out.update(FLAG_SIDES.get(k, {}))
    return out


# 由事件脚本、首领表等设的旗标：{章节序号: {旗标: (没设时的标签, 设了时的标签)}}，逐个查过是谁设的
FLAG_SIDES = {
    10: {25: ('【村民未阵亡时】', '【村民阵亡时】')},
    15: {9: ('【没有说服希克妮时】', '【说服了希克妮时】')},  # 艾琳娜或法伊娜说服
    22: {0x88: ('【希克妮在队时】', '【希克妮不在队时】'), 36: ('【塞菲尔未阵亡时】', '【塞菲尔阵亡时】'), 6: ('【没有说服海因里希时】', '【说服了海因里希时】')},
    42: {0x88: ('【希克妮在队时】', '【希克妮不在队时】')},
    27: {3: ('【基林古未阵亡时】', '【基林古阵亡时】'), **{f: ('【还没有拜访完四个村庄时】', '【四个村庄都拜访过之后】') for f in (5, 6, 7, 8)}},
    29: {6: ('【防线没有被突破时】', '【防线被突破过时】')},
}
# 说服、救出加入时设的全局旗标（结尾用来判断）：旗标 -> 角色
RECRUITED = {0x69: (0x16,), 0x6A: (0x22,), 0x6B: (0x2C,), 0x6C: (0x31,), 0x6D: (0x32, 0x5B), 0x6E: (0x35,), 0x6F: (0x36,), 0x71: (0x23,)}
# 条件太绕、自动标不准的：文本ID -> 标签
STORY_TAGS = {
    0xA5B: '【救出过市民时】', 0xB33: '【敌军第2次突破防线时】', 0xB25: '【敌军第3次突破防线时】',
    0xA0B: '【说服了希克妮时】', 0xA09: '【没有说服希克妮，或希克妮已阵亡时】',  # 没有说服的话，本章结束时也会设上阵亡的旗标 0x88
    # 第17章外传：五个市民逐个检查是否在场
    0xABC: '【击败首领后】【市民全部牺牲时】', 0xACB: '【市民部分牺牲时】', 0xAB9: '【市民全部存活时】',
    0xA41: '【市民有人存活时】', 0xADC: '【市民全部牺牲时】', 0xAA9: '【市民全部存活时】',
}


def chapter_scripts(rom, k, names):
    """第 k 章的全部脚本，按播放顺序：[(类型, 指针, 标签)]。开场 → 回合 → 交谈 → 地点 → 其他 → 结束剧情。
    标签：交谈【A与B交谈】、拜访【村庄】【民家】、回合事件【第n回合】。"""
    h, lists = event_header(rom, k), event_lists(rom, k)
    begin, end = rom.u32(h + 0x38), rom.u32(h + 0x3C)
    out = [('open', begin, '')] if begin >= 0x09000000 else []  # 第40项（第26章后半）从第39项直接换地图过来，事件头里的开场是原版残留
    stop = {p for *_, p, _ in lists if p in SCRIPTS} | {begin, end}
    ops = {p: walk(rom, p, stop - {p}) for p in stop if p in SCRIPTS}
    clears = lambda p, f: ('clrflag', f) in ops[p]
    rows = []
    for kind, c, f, p, w in lists:
        if p not in SCRIPTS or c in (7, 8, 10) or p == GAME_OVER:  # 宝箱、门、商店的指针不是脚本；萨娅等人阵亡的游戏结束每章都有
            continue
        if kind == 'turn' and c == 2 and w & 0xFF == 0xFF:  # 起始回合填 255：作者停用的条目
            continue
        if kind == 'talk' and w & 0xFF == w >> 8 & 0xFF:  # 自己和自己交谈：占位条目，不会发生
            continue
        a, b, ph, tag, order = w & 0xFF, w >> 8 & 0xFF, {0x40: '・友军阶段', 0x80: '・敌方阶段'}.get(w >> 16 & 0xFF, ''), '', 0
        if kind == 'talk' and a in names and b in names:
            tag = f'【{names[a]}与{names[b]}交谈】'
        elif kind == 'talk' and b in names:
            tag = f'【与{names[b]}交谈】'
        elif kind == 'loca' and w >> 16 == 0x0E:
            tag = '【村庄】' if c == 6 else '【民家】'
        elif kind == 'turn' and c == 2:
            tag, order = f'【第{a}回合{ph}】' if b in (0, a) else f'【第{a}回合起{ph}】' if b == 0xFF else f'【第{a}～{b}回合{ph}】', a
            if b >= 90 and b != 0xFF:  # 「第1～96回合」：每回合判断一次，我方进入别的区域设了旗标后才出敌人
                tag, order = '【满足条件后】', 0x100
            by = [cc for kk, cc, _, pp, _ in lists if f and b == 0xFF and pp in ops and pp != p and clears(pp, f)]
            if f and b == 0xFF:  # 开场先设旗标，等别的事件清掉旗标后才触发（如进入区域后出增援）
                tag, order = f'【{"我方进入指定区域后" if 11 in by else "满足条件后"}{ph}】', 0x100
        elif kind == 'turn':
            tag, order = '【满足条件后】', 0x100
        elif kind == 'misc':
            enemy = ops[p][:1] and ops[p][0][2:] == ((0x46, 0, PLAYER_PHASE),) and ops[p][1][0] != 'clrflag'  # 我方回合就跳过的
            tag = {11: '【敌军进入指定区域时】' if enemy else '【我方进入指定区域时】', 14: '【全灭敌军后】' if w == ALL_DEAD else ''}.get(c, '【击败首领后】' if c == 1 and w == 2 else '')
        last = any(e[0] == 'next' for e in ops[p])  # 进入下一章的，也就是本章的结尾，排到最后
        rows.append((last, ('turn', 'talk', 'loca', 'misc').index(kind), order, kind, p, tag))
    out += [(kind, p, tag) for *_, kind, p, tag in sorted(rows, key=lambda r: r[:3])]
    # 结束剧情在旗标 3（占领、防守结束等）设上时播放；本章没有会设旗标 3 的事件时，事件头里的结束剧情是没用到的原版残留
    # （第19章：特修斯的阵亡台词带旗标 3）
    if any(f == 3 for _, _, f, _, _ in lists) or (k, 3) in boss_flags(rom) or any(('setflag', 3) in ops[p] for _, p, _ in out):
        out.append(('end', end, ''))
    for p in map(rom.u32, FINALE.get(k, ())):
        out.append(('end', p, '【通关后】'))
        ops[p] = walk(rom, p)
    seen, res = set(), []
    for kind, p, tag in out:
        if p not in seen and ops[p]:
            labels = {e[1] for e in ops[p] if e[0] == 'label'}  # 找不到标签的跳转，引擎不跳，接着往下执行（0x0800D384 返回 2）
            seen.add(p); res.append((kind, p, tag, [e for e in ops[p] if e[0] not in ('if', 'goto') or e[1] in labels]))
    return res


def boss_flags(rom):
    """阵亡台词表里限定章节的条目：{(章节序号, 阵亡时设的旗标)}。"""
    d, e, out = rom.d, DEATH_TABLE, set()
    while d[e]:
        out.add((d[e + 1], rom.u32(e + 12))); e += 16
    return out


GAME_OVER = 0x08D6F71C
ALL_DEAD = 0x0807AA5D  # 判断函数：敌军全灭
PLAYER_PHASE = 0x0807AD65  # 判断函数：现在是我方回合


def worldmap_texts(rom, k):
    """第 k 章开头的世界地图旁白文本ID（指令 0xB4）。"""
    idx = rom.d[CHAPTER_DATA + k * 0x94 + 1]
    p, out = rom.u32(POINTER_TABLE + 4 * (WORLDMAP_IDX + idx)) if idx else 0, []
    a = p - 0x08000000
    while p >= 0x09000000 and rom.u16(a) and rom.u16(a) < OP_COUNT:  # 低于 0x09000000 的是原版残留
        if rom.u16(a) == 0xB4:
            out.append(rom.u32(a + 4))
        a += 4 * rom.u32(EVENT_OPS + 8 * rom.u16(a) + 4)
    return list(dict.fromkeys(out))


def cond_sides(rom, cond, names, flags):
    """条件指令 -> (不跳转一侧的标签, 跳转一侧的标签)，认不出的返回 None。"""
    op, hi, *arg = cond
    x = arg[0] if arg else None
    if op in (0x44, 0x45, 0x4C, 0x53, 0x55) and x in names:
        n = names[x]
        sides = {0x44: (f'【{n}在队时】', f'【{n}不在队时】'), 0x45: (f'【{n}出击时】', f'【{n}未出击时】'), 0x4C: (f'【{n}到达时】', f'【{n}以外的人到达时】'),
                 0x53: (f'【{n}阵亡时】', f'【{n}未阵亡时】'), 0x55: (f'【{n}在场时】', f'【{n}不在场时】')}[op]
        return sides[::-1] if hi and op in (0x4C, 0x55) else sides
    if op in (0x4A, 0x4B) and x in flags:
        n = flags[x]
        if isinstance(n, tuple):
            return n if op == 0x4A else n[::-1]
        no = n[:-2] + '未阵亡' if n.endswith('阵亡') else n[:-3] + '没有交谈过' if n.endswith('交谈过') else f'没有{n[:-1]}' if n.endswith('过') else f'未{n}'
        sides = (f'【{no}时】', f'【{n}时】')
        return sides if op == 0x4A else sides[::-1]
    if op in (0x46, 0x47):
        a = x - 0x08000001  # push {lr}; movs r0, #角色; bl 判断函数
        if 0 < a < len(rom.d) and rom.u16(a) == 0xB500 and rom.u16(a + 2) >> 8 == 0x20 and rom.d[a + 2] in names:
            bl = rom.u16(a + 4) & 0x7FF, rom.u16(a + 6) & 0x7FF
            f = a + 8 + ((bl[0] << 12 | bl[1] << 1) - (bl[0] >> 10 << 23))
            n = names[rom.d[a + 2]]
            if f in CHAR_CHECKS:
                yes, no = CHAR_CHECKS[f]
                return (f'【{n}{no}】', f'【{n}{yes}】') if op == 0x46 else (f'【{n}{yes}】', f'【{n}{no}】')
    if op == 0x50:
        return '【选「是」】', '【选「否」】'
    if op == 0x54:
        return f'【第{hi}回合前】', f'【第{hi}回合起】'
    return None


CHAR_CHECKS = {0x7A754: ('在场时', '不在场时'), 0x7A7B4: ('在队时', '不在队时'), 0x7AA74: ('还在场时', '已不在场时')}  # 我方在场 / 在队 / 友军或敌方单位还在


def branch_tags(rom, ev, names, flags):
    """条件分支 -> {事件下标: 标签}。对每个条件判断，分别求「跳转」和「不跳转」各自能走到、而另一边走不到的台词；
    两边都有台词的标具体条件，认不出条件的标【分支n·情况1/2】；只有一边有台词的，认得出条件才标。"""
    def target(i, lab):
        return next((j for j in range(i + 1, len(ev)) if ev[j] == ('label', lab)), None)

    def reach(start):
        seen, todo = set(), [start]
        while todo:
            i = todo.pop()
            if i is None or i >= len(ev) or i in seen:
                continue
            seen.add(i)
            if ev[i][0] == 'goto':
                todo.append(target(i, ev[i][1]))
            elif ev[i][0] != 'stop':
                todo.append(i + 1)
                if ev[i][0] == 'if':
                    todo.append(target(i, ev[i][1]))
        return {i for i in seen if ev[i][0] == 'text'}

    tags, n = {}, 0
    for i, e in enumerate(ev):
        if e[0] != 'if':
            continue
        then, jump = reach(i + 1), reach(target(i, e[1]))
        ids = lambda ps: {ev[p][1][0] for p in ps}  # 同一条文本两边都有的，不算分支
        then, jump = {p for p in then if ev[p][1][0] not in ids(jump)}, {p for p in jump if ev[p][1][0] not in ids(then)}
        sides = cond_sides(rom, e[2], names, flags)
        if not sides:
            if not then or not jump or e[2][0] in (0x4A, 0x4B) and ('setflag', e[2][2]) in ev:  # 自己设的旗标：分几次触发的计数，不是分支
                continue
            n += 1
            sides = (f'【分支{n}·情况1】', f'【分支{n}·情况2】')
        for side, ps in zip(sides, (then, jump)):
            for p in ps:
                tags.setdefault(p, []).append(side)
    return {p: in_party(''.join(dict.fromkeys(v))) for p, v in tags.items()}


def in_party(tag):
    """同时要求「加入」和「未阵亡」的，合并成「在队」。"""
    for n in re.findall('【([^【】]+?)加入时】', tag):
        if n.endswith('没有'):
            continue
        if f'【{n}在队时】' in tag:
            tag = tag.replace(f'【{n}加入时】', '').replace(f'【{n}未阵亡时】', '')
        elif f'【{n}未阵亡时】' in tag:
            tag = tag.replace(f'【{n}加入时】', '').replace(f'【{n}未阵亡时】', f'【{n}在队时】')
    return tag


BLACK = 'bg/91'  # 全黑的背景，不当场景图


def scene_story(rom, tbl, faces, k, names):
    """第 k 章的剧情 -> (剧情 [(文本ID, 标签, 剧本行)], 背景 {文本ID: 'bg/NN'})。
    说话人状态：换背景、清除头像或新的一段脚本是新场面；文本没载入就开口时，同一场面接着用上一段的头像，
    新场面里则是画面外的声音（画外音）。分支跳转时保存状态，到标签处恢复。"""
    story, bgs, seen, flags = [], {}, set(), flag_names(rom, k, names)
    copy = lambda st: st and {'slots': dict(st['slots']), 'cur': st['cur']}
    for kind, p, stag, ev in chapter_scripts(rom, k, names):
        btags = branch_tags(rom, ev, names, flags)
        state, saved, dead, new_scene, bg, shown_bg, caption = None, {}, False, True, None, None, ''
        for pos, e in enumerate(ev):
            op = e[0]
            if op == 'bg':
                bg, new_scene = None if e[1] == BLACK else e[1], True
            elif op == 'cg':
                bg = e[1]
            elif op == 'rema':
                new_scene = True
            elif op == 'party':
                lines = script(rom, tbl, e[2], faces)
                if e[2] not in seen and lines:
                    story.append((e[2], f'{stag}【{names.get(e[1], "?")}出击时】', lines))
                seen.add(e[2])
            elif op == 'caption':
                caption = text(rom, tbl, e[1]).replace('\n', '')
            elif op == 'stop':
                dead = True
            elif op in ('label', 'goto', 'if'):
                if op == 'label' and e[1] in saved:
                    if dead or not state:  # 只能从跳转进入
                        state, new_scene = copy(saved[e[1]][0]), saved[e[1]][1]
                    elif saved[e[1]][0]:  # 分支汇合：顺流路径为准，空着的位置用跳转路径的头像补上
                        state = {'slots': {**saved[e[1]][0]['slots'], **state['slots']}, 'cur': state['cur']}
                    dead = False
                elif op != 'label':
                    saved[e[1]] = (copy(state), new_scene)
                dead = dead or op == 'goto'
            elif op == 'text':
                for j, t in enumerate(e[1]):  # 两版文本：男/女军师等，第二版只记一下
                    reuse = e[2] or reuses_faces(rom.raw(t))
                    st = state if reuse and not new_scene and state else {'slots': {}, 'cur': None}
                    lines = script(rom, tbl, t, faces, st, '画外音' if reuse and new_scene else None)
                    if text(rom, tbl, t).startswith('～通关条件～'):
                        lines = by_line(rom, tbl, t)
                    state, new_scene = st, False
                    if t not in seen and lines:
                        b = btags.get(pos, '')
                        if t in STORY_TAGS:
                            stag, b = '', STORY_TAGS[t]
                        story.append((t, stag + b + (f'〔{caption}〕' if caption else '') + ('【另一版】' if j else ''), lines))
                        if bg is not None and bg != shown_bg:
                            bgs[t] = shown_bg = bg
                        caption = stag = ''
                    seen.add(t)
    return story, bgs


# ---------------- 战斗对话、阵亡台词、支援 ----------------
BATTLE_TABLE = 0xD66CE0   # 16 字节 [角色A, 角色B, 章节, -][文本ID][事件指针][旗标]，角色A 为 0 结束；见 0x08079A94
BOSS_TABLE = 0x1929D00    # 12 字节 [角色, 章节, -, -][文本ID][旗标]（首领开战台词，重定位过，见 0x08079BEE）
TRIANGLE_TABLE = 0xD67070  # 同上格式：三角攻击
DEATH_TABLE = 0x1929300   # 16 字节 [角色, 章节, -, -][文本ID][事件指针][旗标]（重定位过，见 0x08079D20）
SUPPORT_TABLE = 0x1927D00  # 20 字节 [角色A, 角色B, -, -][C][B][A 文本ID][-]（重定位过，见 0x08079264）
SUPPORT_STUB = 0x970      # 支援对话统一指向的空文本
ANY_CHAPTER = 0x45


def quote_tables(rom, tbl):
    """-> (文本标签 {文本ID: 标签}, 文本所属章节序号（不限章节为 None）, 支援 [(角色A, 角色B)], 人物名)。
    章节填 1 的战斗对话是作者停用的原版条目（第 1 章里不会有这些人），不收。"""
    names = {k: text(rom, tbl, nid).replace('\n', '') for k, nid, _ in table(rom, tbl, CHAR_TABLE, 0x34, 4)}
    d, tags, chapter, supports = rom.d, {}, {}, []

    def add(t, tag, ch):
        if 0 < t < TEXT_COUNT and rom.raw(t) and not residue(rom, tbl, t):
            tags.setdefault(t, tag)
            chapter.setdefault(t, ch if ch in STORY else None)
    e = BATTLE_TABLE
    while d[e]:
        if d[e + 2] != 1:
            add(rom.u32(e + 4), f'【战斗对话】{names[d[e]]} × {names[d[e + 1]]}', d[e + 2])
        e += 16
    for base, kind in ((BOSS_TABLE, '战斗对话'), (TRIANGLE_TABLE, '三角攻击')):
        e = base
        while d[e]:
            if d[e] != 0xFF:
                add(rom.u32(e + 4), f'【{kind}】{names[d[e]]}', d[e + 1])
            e += 12
    e = DEATH_TABLE
    while d[e]:
        add(rom.u32(e + 4), f'【阵亡台词】{names[d[e]]}', d[e + 1])
        e += 16
    e = SUPPORT_TABLE
    while d[e]:
        if d[e] in JOIN and d[e + 1] in JOIN:  # 0x38 × 西蒙：0x38 是底包残留的条目，不会加入
            supports.append((d[e], d[e + 1]))
        e += 20
    return tags, chapter, supports, names


# ---------------- 能力、道具、敌军 ----------------
STATS = ('HP', '力量', '技术', '速度', '幸运', '守备', '魔防', '体格', '移动')
UNIT_DEFS = (range(0x08D8E000, 0x08DB0000), range(0x09900000, 0x09920000), range(0x09270000, 0x092A0000))  # 部队配置所在的区域（原版地址、作者扩展区、1.22 版新加的）


def unit_group(rom, tbl, ptr):
    """部队配置：每人 16 字节 [人物][职业][队长][等级<<3 | 阵营<<1 | 自动升级][出现坐标][移动到][物品×4][AI×4]，
    人物为 0 结束。阵营 0 我方、1 友军、2 敌方；有头像（人物表 +6）的算头目。"""
    d, p, out = rom.d, ptr - 0x08000000, []
    while any(p + 0x08000000 in r for r in UNIT_DEFS) and d[p]:
        cls = d[p + 1] if d[p + 1] in range(1, 0x5B) else d[CHAR_TABLE + d[p] * 0x34 + 5]  # 第27章开场的萨娅写的是 0xFF
        out.append({'id': d[p], 'cls': cls, 'name': text(rom, tbl, rom.u16(CHAR_TABLE + d[p] * 0x34)), 'boss': rom.u16(CHAR_TABLE + d[p] * 0x34 + 6) > 0,
                    'class': text(rom, tbl, rom.u16(CLASS_TABLE + cls * 0x54)), 'lv': d[p + 3] >> 3, 'side': d[p + 3] >> 1 & 3,
                    'items': [text(rom, tbl, rom.u16(ITEM_TABLE + x * 0x24)) for x in d[p + 8:p + 12] if x]})
        p += 16
    return out


MAP_AFTER = {40: (39, 'end')}  # 第26章后半的地图：敌人在前半（第39项）的结束剧情里清场、换地图之后载入
PREP = -0x67  # 章节条目 +0xD（相对 CHAPTER_DATA）：有没有战前准备。有的话开场剧情里载入的人全部清掉，换成事件头里的部队配置（见 0x08030D88 → 0x08018D70）
HEADER_ENEMY = 0x1C  # 事件头里的敌军：0x18 普通、0x1C 困难（本作固定是困难模式）、0x20/0x24 赫克托耳篇；见 0x080799E4


def chapter_enemies(rom, tbl, k, names):
    """第 k 章（一张地图）的敌军：{'main': 开场敌军, 'reinf': [(回合事件标签, 敌人)], 'other': [(触发, 敌人)]（交谈、地点等其他事件载入的）}。
    脚本里载入后又撤下的（过场演出）不算；回合等事件里清过场的是过场剧情，载入的不算。"""
    def field(ev):
        units = []
        for e in ev:
            if e[0] == 'units':
                units += [dict(u) for u in unit_group(rom, tbl, e[1])]
            elif e[0] == 'clear':
                units = [u for u in units if u['side'] == 0]
            elif e[0] == 'remove':
                u = next((u for u in units if u['id'] == e[1]), None)
                if u:
                    units.remove(u)
            elif e[0] == 'side':
                for u in units:
                    if u['id'] == e[1]:
                        u['side'] = {0: 0, 0x40: 1, 0x80: 2}.get(e[2], 2)
        return [u for u in units if u['side'] == 2]
    out = {'main': [], 'reinf': [], 'other': []}
    if rom.d[CHAPTER_DATA + k * 0x94 + PREP]:
        out['main'] = [u for u in unit_group(rom, tbl, rom.u32(event_header(rom, k) + HEADER_ENEMY)) if u['side'] == 2]
    elif k in MAP_AFTER:
        src, want = MAP_AFTER[k]
        out['main'] = field(next(ev for kind, _, _, ev in chapter_scripts(rom, src, names) if kind == want))
    for kind, p, tag, ev in chapter_scripts(rom, k, names):
        if kind == 'open':
            out['main'] = out['main'] or field(ev)
        elif kind != 'end' and not any(e[0] == 'clear' for e in ev):
            here = {u['id'] for u in out['main'] if u['boss']}
            us = [u for u in field(ev) if not (tag == '【第1回合】' and u['id'] in here)]  # 第1回合的对话里重新摆一次的首领
            if us:
                out['reinf' if kind == 'turn' else 'other'].append((tag.strip('【】') or '满足条件后', us))
    return out


SOLO_ENDINGS = {0x39: 0xD6E}  # 布鲁诺的结局：顺序表里这一条的人物编号填成了霍尔格，所以游戏里不会播放
ENDING_TITLES = 0x1924000  # 结局称号：每项 8 字节 [人物][-][称号文本]，人物 0 结束；51 人，就是全部我方角色（重定位过）
# 加入方式：人物编号 -> (章节序号, 说明)，从各章事件脚本里的载入 / 改变阵营指令读出来；等级、职业、携带物品取自那一章的部队配置
# （人物表里的等级和职业不一定是实际加入时的：雅拉夫表里 8 级、加入时 5 级，莉赛特表里是轻骑士、加入时是修女）
JOIN = {
    0x01: (0, '章节开始时加入'),
    **{c: (1, '章节开始时加入') for c in (0x07, 0x09, 0x04, 0x05, 0x06)},
    0x28: (2, '章节开始时加入（运输队）'), 0x08: (2, '第3回合加入'), 0x0D: (2, '第3回合加入'), 0x0B: (2, '第5回合加入'), 0x0E: (2, '第5回合加入'),
    0x10: (3, '友军，让尤因去交谈（或让萨娅与奥托交谈），拉比和奥托一起加入'), 0x5D: (3, '友军，让萨娅去交谈（或让尤因与拉比交谈），拉比和奥托一起加入'),
    **{c: (3, '第5回合加入') for c in (0x11, 0x12, 0x13)},
    0x14: (4, '章节开始时加入'), 0x16: (4, '第8回合作为敌人出现，让莉赛特去交谈'), 0x17: (4, '第10回合加入'),
    0x18: (6, '章节开始时加入'), 0x19: (6, '章节开始时加入'), 0x1A: (6, '第4回合敌方阶段加入'), 0x1B: (6, '第4回合敌方阶段加入'),
    0x1C: (7, '第1回合加入'), 0x59: (7, '拜访村庄'),
    0x1D: (8, '第1回合加入'), 0x1E: (8, '拜访村庄'), 0x56: (8, '拜访村庄'), 0x1F: (8, '第11回合作为敌人出现，让艾琳娜或谢尔盖去交谈'),
    0x20: (9, '第1回合加入'), 0x21: (9, '第1回合加入'), 0x22: (9, '敌人，让西蒙或卡米拉去交谈'),
    0x23: (10, '第1回合加入'), 0x24: (11, '本章结束后加入'),
    0x3E: (13, '拜访村庄'), 0x2A: (13, '萨娅到达撤离地点，本章结束时加入'),
    0x2E: (15, '敌人，让萨娅或格雷布去交谈'), 0x30: (15, '拜访村庄'), 0x2F: (16, '第1回合加入'),
    0x2C: (17, '第6回合作为敌人出现，让萨娅去交谈'), 0x2B: (19, '救出戴杨时一起出现，让萨娅与戴杨交谈'),
    0x31: (20, '敌人，让文斯去交谈'), 0x32: (21, '被关押的友军，救出后加入'), 0x5B: (21, '被关押的友军，救出后加入'),
    0x33: (22, '第1回合加入'), 0x34: (22, '第1回合加入'), 0x36: (22, '第5回合作为敌人出现，让伊莱莎或埃德加去交谈'),
    0x35: (23, '第1回合加入'), 0x39: (27, '本章结束时加入'), 0x37: (34, '本章结束后加入（前面的战斗中没有击败过察丝时）'), 0x5E: (37, '拜访村庄'),
}
CLASS_COUNT = 0x5B
TRANSPORT = 0x59  # 阿鲁艾尔转职后的运输队，和转职前（0x44）同名
ENEMY_CLASSES = (0x39, 0x4E, 0x45, 0x4A, 0x46, 0x43, 0x3E, 0x42, 0x07, 0x09)  # 只有敌方、友军用的职业，另加进职业页


def join_unit(rom, tbl, c):
    """角色 c 在加入那一章的部队配置里的一条（取带着物品的、等级最高的）。"""
    k = JOIN[c][0]
    groups = [rom.u32(event_header(rom, k) + HEADER_ENEMY)] + [e[1] for *_, ev in chapter_scripts(rom, k, {}) for e in ev if e[0] == 'units']
    return max((u for p in groups for u in unit_group(rom, tbl, p) if u['id'] == c), key=lambda u: (bool(u['items']), u['lv']))


def unit_data(rom, tbl):
    """我方角色和职业的能力数据（能力按 STATS 顺序，表里没有的项为 None）。
    人物表（0x34 字节）：+5 职业，+0xB 等级，+0xC 起 HP/力/技/速/守/魔防/幸运/体格 的个人加成（有符号），
    +0x1C 起 HP/力/技/速/守/魔防/幸运 成长率。
    职业表（0x54 字节）：+5 转职后（已转职的指回转职前），+0xB 起 HP/力/技/速/守/魔防/体格/移动 基础值，
    +0x13 起 HP～体格 上限（幸运上限固定 30），+0x1B 起成长率，+0x22 起 HP～魔防 转职加成，+0x29 bit0 = 已转职。"""
    d = rom.d
    s8 = lambda b: b - 256 if b > 127 else b
    pick = lambda vals, order: {s: dict(zip(order, vals)).get(s) for s in STATS}
    char_order, class_order = ('HP', '力量', '技术', '速度', '守备', '魔防', '幸运', '体格'), ('HP', '力量', '技术', '速度', '守备', '魔防', '体格', '移动')
    growth_order = ('HP', '力量', '技术', '速度', '守备', '魔防', '幸运')
    classes = {}
    for k in range(1, CLASS_COUNT):
        a = CLASS_TABLE + k * 0x54
        promoted = bool(d[a + 0x29] & 1)
        classes[k] = {'id': k, 'name': text(rom, tbl, rom.u16(a)), 'promoted': promoted, 'to': [d[a + 5]] if d[a + 5] and not promoted else [],
                      'base': pick(d[a + 0xB:a + 0x13], class_order), 'cap': {**pick(d[a + 0x13:a + 0x1A], class_order), '幸运': 30},
                      'growth': pick(d[a + 0x1B:a + 0x22], growth_order), 'promo': pick(d[a + 0x22:a + 0x28], class_order)}
    chars = []
    for c, (ch, how) in JOIN.items():
        e, u = CHAR_TABLE + c * 0x34, join_unit(rom, tbl, c)
        own = pick([s8(b) for b in d[e + 0xC:e + 0x14]], char_order)
        base = {s: (classes[u['cls']]['base'][s] or 0) + (own[s] or 0) for s in STATS}  # 显示值 = 职业基础值 + 个人加成
        chars.append({'id': c, 'name': text(rom, tbl, rom.u16(e)), 'class': u['cls'], 'lv': u['lv'], 'items': u['items'],
                      'ch': ch, 'how': how, 'base': base, 'growth': pick(d[e + 0x1C:e + 0x23], growth_order)})
    # 列出我方用到的职业、它们的转职目标，再加敌方专属职业；同名职业（男女版等）用第一个使用者区分
    shown = {}
    for ch in chars:
        for k in (ch['class'], *classes[ch['class']]['to']):
            shown.setdefault(k, ch['name'])
    for k in ENEMY_CLASSES:
        shown.setdefault(k, None)
    names = [classes[k]['name'] for k in shown]
    shown[TRANSPORT] = '转职后'
    for k, user in shown.items():
        c = classes[k]
        c['label'] = f'{c["name"]}（{user}）' if names.count(c['name']) > 1 and user else c['name']
    return chars, [classes[k] for k in sorted(shown)], classes


ITEM_TYPES = {0: '剑', 1: '枪', 2: '斧', 3: '弓', 5: '理魔法', 6: '光魔法', 7: '暗魔法', 11: '龙石、敌方专用', 4: '杖', 9: '道具'}
RANKS = {1: 'E', 31: 'D', 71: 'C', 121: 'B', 181: 'A', 251: 'S'}  # 武器等级 = 所需熟练度
# 专用武器的属性位，对应职业表 +0x28 的属性：0x100000 只有萨娅的领主职业（0x40000000），0x40000 艾利乌德系领主（0x10000000），
# 0x200000 大贤者（0x80000000），0x1000 剑士、剑圣和萨娅的领主职业（0x20000），0x400 龙（0x40000）
ITEM_LOCKS = {0x100000: '萨娅', 0x40000: '艾利乌德系领主', 0x200000: '大贤者', 0x1000: '剑士系、萨娅', 0x400: '龙'}
EFFECTIVE = {0xD5FB4E: '重甲', 0xD5FB54: '骑兵、重甲', 0xD5FB65: '剑系步兵', 0xD5FB6F: '骑兵',
             0xD5FB7D: '龙、龙骑士', 0xD5FB83: '龙、龙骑士、灾祸招致者', 0xD5FB8A: '飞行'}  # 特效对象表（职业编号列表，0 结束）的概括
BONUS_ORDER = ('HP', '力量', '技术', '速度', '守备', '魔防', '幸运', '移动', '体格')
GOLD_BAR = 0x76  # 金块：说明文本编号指到了「萨娅」这个名字上，不是说明


def item_data(rom, tbl):
    """武器和道具。道具表（0x24 字节）：+0 名称，+2 说明，+7 种类，+8 属性位，+0xC 能力加成表，+0x10 特效对象表，
    +0x14 耐久，+0x15 威力，+0x16 命中，+0x17 重量，+0x18 必杀，+0x19 射程（高 4 位最小、低 4 位最大，最大 0 = 魔力/2），
    +0x1A 单次价格，+0x1C 武器等级，+0x1D 图标。"""
    d, items = rom.d, []
    for k, nid, a in table(rom, tbl, ITEM_TABLE, 0x24, 6):
        kind, attr, uses, rk, rng = d[a + 7], rom.u32(a + 8), d[a + 0x14], d[a + 0x1C], d[a + 0x19]
        if kind not in ITEM_TYPES or residue(rom, tbl, nid):  # 舞蹈、吹奏不是实际道具；没用到的道具名字是「空」
            continue
        bonus, eff = rom.u32(a + 0xC) - 0x08000000, rom.u32(a + 0x10) - 0x08000000
        targets = []
        while eff > 0 and d[eff + len(targets)]:
            targets.append(text(rom, tbl, rom.u16(CLASS_TABLE + d[eff + len(targets)] * 0x54)))
        targets = list(dict.fromkeys(targets))
        lock = next((n for bit, n in ITEM_LOCKS.items() if attr & bit), None)
        rank = RANKS.get(rk)
        lo, hi = rng >> 4, rng & 15
        items.append({
            'id': k, 'icon': d[a + 0x1D], 'name': ''.join(s for _, s in script(rom, tbl, nid, {})), 'type': ITEM_TYPES[kind],
            'desc': text(rom, tbl, rom.u16(a + 2)).replace('\n', ' ') if k != GOLD_BAR else '',
            'rank': f'{rank}（{lock}专用）' if rank and lock else rank or (f'{lock}专用' if lock else None),
            'might': d[a + 0x15], 'hit': d[a + 0x16], 'crit': d[a + 0x18], 'weight': d[a + 0x17], 'uses': uses or None,
            'range': f'{lo}～魔力/2' if not hi else str(lo) if lo == hi else f'{lo}～{hi}',
            'price': rom.u16(a + 0x1A) * (uses or 1) or None,
            'effective': (EFFECTIVE.get(eff, '、'.join(targets)), targets) if targets else None,  # (概括, 职业名)
            'bonus': '　'.join(f'{s}+{v}' for s, v in zip(BONUS_ORDER, d[bonus:bonus + 9]) if v) if bonus > 0 else ''})
    return items


def name_faces(rom, tbl, faces, chars):
    """人名 -> 网页上用哪张头像：我方角色用人物表登记的；其余在同名的几张里取对话中用得最多的，对话里没出现的用人物表的。"""
    used = collections.Counter(b[1] + (b[2] << 8) - 0x100 for t in range(TEXT_COUNT) if rom.u32(rom.table + t * 4) >= 0x88000000
                               for kind, b in tokens(rom.raw(t)) if kind == 'ctl' and b[0] == 0x10)
    out = {}
    for pid, n in sorted(faces.items(), key=lambda x: (-used[x[0]], x[0])):
        out.setdefault(n, pid)
    for _, nid, a in table(rom, tbl, CHAR_TABLE, 0x34, 4):
        if rom.u16(a + 6):
            out.setdefault(text(rom, tbl, nid), rom.u16(a + 6))
    out.update((c['name'], rom.u16(CHAR_TABLE + c['id'] * 0x34 + 6)) for c in chars)
    return out


CROWD = {'市民', '伯尔尼兵', '士兵', '山贼', '司祭', '修道院长', '伊斯特拉伯爵'}  # 没有名字的路人，不做角色主页


def people(rom, tbl, pages, chars, pids):
    """有角色主页的人：我方全部，加上剧情里台词不少于 8 句的有名字的人（按台词数排）。
    [{'name', 'slug': 头像编号, 'desc': 人物表里的说明, 'mine': 是否我方}]。同名条目有几条的（原版残留、不同章节的敌方版本），说明取第一条中文的。"""
    own, desc = {c['name'] for c in chars}, {}
    for k, nid, a in table(rom, tbl, CHAR_TABLE, 0x34, 4):
        n, d = text(rom, tbl, nid), text(rom, tbl, rom.u16(a + 2)).replace('\n', ' ').replace('\u3000', ' ')
        if d and d not in (n, BLANK) and n not in own:
            desc.setdefault(n, d)
    for c in chars:
        a = CHAR_TABLE + c['id'] * 0x34
        desc[c['name']] = text(rom, tbl, rom.u16(a + 2)).replace('\n', ' ').replace('\u3000', ' ')
    said = collections.Counter(sp for p in pages if 'ks' in p for _, items in p['sections'] for *_, lines in items for sp, _ in lines if sp)
    rest = [n for n, v in said.most_common() if v >= 8 and n not in own | CROWD]
    return [{'name': n, 'slug': 'p%02x' % pids[n], 'desc': desc.get(n, ''), 'mine': n in own}
            for n in [c['name'] for c in chars] + rest]


# ---------------- 页面 ----------------
def by_line(rom, tbl, t):
    """世界地图旁白、结局：行末多半没有标点，保留原文分行。"""
    return [(None, s.strip('　 ')) for s in text(rom, tbl, t).split('\n') if s.strip('　 ')]


def build_pages(rom, tbl, faces):
    """整理成页面：[{'name', 'title', 'sections': [(小标题, [(文本ID, 标签, 剧本行)])],
    'index': [(分组名, [(链接文字, 第几个小标题)])]（可选，网页顶部的索引）}]，每条文本在剧情里可以出现多次，别的页面只收没出现过的。
    底包《烈火之剑》的日文原文残留（residue，且没有被剧情、战斗台词、结局用到的）不收，build.py 另存成本地文件。"""
    tags, table_ch, supports, names = quote_tables(rom, tbl)
    done, pages = set(), []

    def entries(ids, tag=None, carry=False):
        out, st, prev = [], None, None
        for t in ids:
            if not (carry and prev == t - 1 and reuses_faces(rom.raw(t))):  # 编号紧接上一段、没载入就开口：接着上一段的场面
                st = {'slots': {}, 'cur': None}
            lines, prev = script(rom, tbl, t, faces, st), t
            if t in tags:  # 战斗、阵亡台词：说话的就是表里登记的人（杂兵头像的小首领帕特、伊蒙等按表里的名字）
                lines = quote_speaker(lines, tags[t], faces)
            if t not in done and lines:
                out.append((t, tag(t) if tag else tags.get(t, ''), lines))
            done.add(t)
        return out

    groups = [[k] for k in STORY if k not in MAP_AFTER]
    for ks in groups:
        ks += [k for k, (src, _) in MAP_AFTER.items() if src == ks[0]]
    stories = []
    for ks in groups:
        parts = [scene_story(rom, tbl, faces, k, names) for k in ks]
        stories.append(([x for s, _ in parts for x in s], {t: b for _, bg in reversed(parts) for t, b in bg.items()}))
        done.update(t for t, *_ in stories[-1][0])
    for n, (ks, (story, bgs)) in enumerate(zip(groups, stories)):
        k = ks[0]
        title, label = text(rom, tbl, rom.u16(CHAPTER_DATA + k * 0x94 - 4)), chapter_label(rom, k)
        sections = []
        wm = [(t, '', by_line(rom, tbl, t)) for t in worldmap_texts(rom, k)]
        done.update(t for t, *_ in wm)
        if wm:
            sections.append(('世界地图旁白', wm))
        sections.append(('剧情', story))
        rest = entries(sorted(t for t in tags if t not in done and table_ch[t] in ks))
        if rest:
            sections.append(('本章的战斗对话与阵亡台词', rest))
        pages.append({'name': f'{n:02d}_{label}_{title}', 'title': f'{label}　{title}', 'sections': sections, 'bgs': bgs, 'ks': ks})

    # 战斗对话与阵亡台词：不限章节的，按角色分节
    who = {}
    for t in sorted(tags):
        if t not in done:
            kind, _, n = tags[t][1:].partition('】')
            who.setdefault(n if kind == '阵亡台词' else f'{n}（{kind}）', []).append(t)
    order = {n: i for i, n in enumerate(dict.fromkeys([names[c] for c in JOIN] + list(names.values())))}
    rows = sorted(who.items(), key=lambda kv: ('（' in kv[0], order.get(kv[0].partition('（')[0].partition(' × ')[0], 999)))
    sections = [(n, entries(ids, tag=lambda t: '')) for n, ids in rows]
    sections = [s for s in sections if s[1]]
    pages.append({'name': '阵亡与战斗台词', 'title': '阵亡与战斗台词', 'sections': sections,
                  'index': [('角色', [(n, i) for i, (n, _) in enumerate(sections)])]})

    pages.append({'name': '支援组合', 'title': '支援组合', 'sections': [], 'supports': [(names[a], names[b]) for a, b in supports]})
    pages.append(ending_page(rom, tbl, names, entries, done))

    rest = [t for t in range(TEXT_COUNT) if t not in done and not residue(rom, tbl, t)
            and not PLACEHOLDER.fullmatch(''.join(s for _, s in script(rom, tbl, t, {})).replace('\n', ''))]
    unused = entries([t for t in rest if t in UNUSED_STORY], carry=True)
    pages.append({'name': '未使用的剧情文本', 'title': '未使用的剧情文本', 'sections': [('', unused)]})
    pages.append({'name': '其他文本（系统、说明、菜单等）', 'title': '其他文本（系统、说明、菜单等）',
                  'sections': [('', entries([t for t in rest if t not in UNUSED_STORY]))]})
    return pages


def quote_speaker(lines, tag, faces):
    """战斗、阵亡台词的说话人：登记了两个人的按头像认；只登记了一个人的，全部是此人说的（头像可能借用别人的），
    除非按头像认出此人和别人都说了话（#0A15 戴杨阵亡时萨娅的呼喊）。"""
    who = tag.partition('】')[2]
    sp = {s for s, _ in lines}
    return lines if ' × ' in who or who in sp and len(sp) > 1 else [(who, s) for _, s in lines]


# 没有任何脚本或表格引用、但明显是本作剧情的文本（早期版本的对话、改写过的重复段落），逐条看过后挑出来的；
# 其余没用到的多是《烈火之剑》军师、教学、评价部分的译文，归在「其他文本」
UNUSED_STORY = {int(x, 16) for x in """
858 88B 8B3 8D1 8DD 8DE 8F2 8F4 8FC 8FF 900 904 91D 920 925 927 92E 92F 935 936 937 939 93A 940 942 945 948 9A0 9A1 9A2 9BC 9C2 9DE 9F1
A0E A2A A2D AD3 AD5 AE9 AF5 AF8 AFD B09 B0A B19 B1A B1D B36 B39 B44 B45 B54 B9B BD3 BF6 C4F C71 C7B F50
""".split()}
PLACEHOLDER = re.compile('不要|空|[・…。 ]*')  # 占位文本：整条只有「不要」（＝不需要）、「空」或省略号


def ending_page(rom, tbl, names, entries, done):
    """结局：按 ROM 里的结局表排成卡片：'endings': [(分组, 说明, [{'who': [头像角色], 'title': (称号, 名字),
    'ids': [称号文本ID], 'texts': [(文本ID, 标签, 剧本行)]}])]；'sections' 是同样内容的纯文本版。"""
    title = lambda t: tuple(text(rom, tbl, t).replace('\n', '').partition('　')[::2])
    order, a = {}, rom.u32(ENDING_LISTS) - 0x08000000
    while rom.d[a] != 5:
        t = rom.u32(a + 4)
        if t and not residue(rom, tbl, t):
            order.setdefault(rom.d[a + 1], (rom.d[a], t))
        a += 8
    cards, a = [], ENDING_TITLES
    while rom.d[a]:
        c, title_id = rom.d[a], rom.u32(a + 4)
        done.add(title_id)
        t = order[c][1] if c in order else SOLO_ENDINGS[c]
        done.add(t)
        texts = [(t, '', by_line(rom, tbl, t))]
        cards.append({'who': [names[c]], 'ids': [title_id], 'title': title(title_id), 'texts': texts, 'missing': order.get(c, (0,))[0] != 1})
        a += 8
    rank = {c: n for n, c in enumerate(JOIN)}
    cards.sort(key=lambda x: next(n for c, n in rank.items() if names[c] == x['who'][0]))
    sections = [('　'.join(filter(None, c['title'])), c['texts']) for c in cards]
    return {'name': '结局', 'title': '结局', 'endings': [('个人结局', '通关后按角色依次显示。', cards)], 'sections': sections}


ENDING_LISTS = 0xDB85EC  # 结局顺序表的指针（第一个是艾利乌德篇，本作用这张；第二个是没用到的赫克托耳篇残留）：每项 8 字节 [类型][人物1][人物2][-][文本]，类型 1 个人结局，5 结束


def write_txt(page, path):
    body = [f'# {page["title"]}']
    body += ['、'.join(f'{a} × {b}' for a, b in page['supports'])] if 'supports' in page else []
    for head, items in page['sections']:
        if head:
            body.append(f'【{head}】')
        body += [f'#{t:04X}{tag}\n{fmt(lines)}' for t, tag, lines in items]
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n\n'.join(body) + '\n')
