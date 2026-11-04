# -*- coding: utf-8 -*-
"""XMP 手术式改星：**只动 Rating / Label / AutoCull 标签，其余字节原样保留**。

为什么必须这样（写星最容易毁数据的地方）：
  · Capture One 的**后期调整**（曝光/曲线/裁切…）也存在 alongside `.xmp` 里，
    一部分是 `rdf:Description` 上的 `crs:*` **属性**，一部分是 `<crs:ToneCurvePV2012>` 这类
    **子元素 + rdf:li 列表**（实测：`D:/PHOTO/<批次>/IMG_0018.xmp` 427 行全是这种）；
  · 旧版 `tools/write_xmp.py` 用固定模板**整份重建**，只抢救 `XCull\\d+:` 标签字符串
    → 只要这批照片在 C1 里调过，重写星就会把调整**全部抹掉**，照片本身看不出来，导出才发现；
  · 路线 A 要反复重写星（你看一轮 → 给反馈 → 重写），所以必须"手术"不能"重建"。

两种写法都要支持（实测）：
  ① C1 写的：`xmp:Rating="0"` 属性 + `crs:*` 属性/子元素，可能**没有** dc:subject；
  ② autocull 写的：`<xmp:Rating>2</xmp:Rating>` 元素 + `<dc:subject><rdf:Bag>` 标签。

Label（色标）只能写**元素 + 中文色名**（D-062，实测教训）：
  · 写 `xmp:Label="Green"` 属性 / 英文 Green，C1 导入后色标全空（_test_label 6 张全不绿）；
  · C1 自己「同步元数据」写出来的是 `<xmp:Label>绿色</xmp:Label>`（中文、元素、带 xpacket 剥离）；
  · 按 C1 自己的形态重写后（_test_label2 四张四种写法）全部识别为绿色。
"""
import re

TPL = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
       '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="autocull">\n'
       '  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
       '    <rdf:Description rdf:about=""\n'
       '        xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
       '        xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
       '{props}\n'
       '    </rdf:Description>\n'
       '  </rdf:RDF>\n'
       '</x:xmpmeta>\n'
       '<?xpacket end="w"?>')

# D-067 之后**星级不再带颜色**：绿色 = 这一档先看这些，蓝色 = 尾段精选，其余一律无色。
# 这里保留空表只为兼容老调用（以前是 {5:绿色,4:蓝色,3:黄色,2:紫色,1:红色}，
# 会让"新建 sidecar"的批次把 4★ 也染成蓝色，与深水区蓝撞车 —— v1.4.1 修）。
LBL = {5: "", 4: "", 3: "", 2: "", 1: "", 0: ""}
# C1 自己写色标时附带 photoshop:Urgency（实测 绿色=2）；不知映射的颜色不写
URG = {"绿色": 2}
DC_NS = 'xmlns:dc="http://purl.org/dc/elements/1.1/"'
XMP_NS = 'xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
PS_NS = 'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"'


def has_adjustments(text):
    """是否含 C1/LR 的调整（写前自检：有就必须走手术路径）。"""
    return bool(re.search(r"\bcrs:[A-Za-z]|\bxmlns:crs=", text))


def _indent_at(text, pos):
    ls = text.rfind("\n", 0, pos)
    line = text[ls + 1:pos]
    return line[:len(line) - len(line.lstrip())]


def _expand_desc(text):
    """把自闭合的 <rdf:Description ... /> 展开成开/闭标签，后续插入才安全。"""
    m = re.search(r"<rdf:Description\b[^>]*?/>", text, re.S)
    if not m:
        return text
    head = m.group(0)[:-2].rstrip()
    return text[:m.start()] + head + ">\n    </rdf:Description>" + text[m.end():]


def _desc_end(text):
    return text.find("</rdf:Description>")


def _ensure_ns(text, pfx, uri):
    """确保 rdf:Description 起始标签声明了 xmlns:pfx（只加一次）。"""
    dm = re.search(r"<rdf:Description\b[^>]*>", text, re.S)
    if dm is None:
        return text
    head = dm.group(0)
    if ("xmlns:%s=" % pfx) in head:
        return text
    new_head = head.replace("<rdf:Description", '<rdf:Description xmlns:%s="%s"' % (pfx, uri), 1)
    return text[:dm.start()] + new_head + text[dm.end():]


def _set_elem(text, name, value):
    """把 name 统一写成**元素**（D-062）：
    ① 删掉属性写法（`name="x"`，C1 不认）；
    ② 元素写法只留一份并改值（**保留原有缩进**，否则每次重写都缩进一次，不幂等）；
    ③ 没有就插在 </rdf:Description> 前；value == "" 时两路都删干净。
    """
    text = re.sub(r'[ \t]*\b%s="[^"]*"\r?\n?' % re.escape(name), "", text, count=0)
    pat = r"([ \t]*)(<%s>)[^<]*(</%s>)" % (re.escape(name), re.escape(name))
    if re.search(pat, text):
        first = [True]

        def _f(m):
            if first[0]:
                first[0] = False
                if not value:
                    return ""
                return m.group(1) + m.group(2) + value + m.group(3)
            return ""
        return re.sub(pat, _f, text)
    if not value:
        return text
    end = _desc_end(text)
    if end < 0:
        return text
    ind = _indent_at(text, end) or "  "
    ls = text.rfind("\n", 0, end) + 1
    return text[:ls] + ind + "<%s>%s</%s>\n" % (name, value, name) + text[ls:]


def merge(text, rating, label="", tag="", strip_old=False):
    """在原文上改星；返回新文本。幂等。

    rating: 0-5 ｜ label: C1 中文色名（如 "绿色"）或 "" ｜ tag: 如 "AutoCull:bill"（"" = 不加）
    strip_old: 连带删掉旧体系（XCull15/16/17/4…）留在 dc:subject 里的标签。
               只动 dc:subject 的 Bag，绝不碰 crs: 的 Bag 与任何调整参数。
    """
    if not text or "<rdf:RDF" not in text:
        return _build(rating, label, tag)

    out = _expand_desc(text)
    if _desc_end(out) < 0:
        return _build(rating, label, tag)

    # ---- 1) 清掉旧 AutoCull 标签（历史 XCull15/16/17 默认保留）----
    out = re.sub(r"[ \t]*<rdf:li>AutoCull:[^<]*</rdf:li>\r?\n?", "", out)
    if strip_old:
        out = _strip_old_tags(out)

    # ---- 2) Rating：属性与元素**两种写法都要处理**，且只留一份
    # 坑：C1 写属性 `xmp:Rating="0"`，旧模板写元素 `<xmp:Rating>3</xmp:Rating>`；
    # 同一份 sidecar 里可能两个都有（人工/工具混写过），只改一处会留下过期的那一份。
    _had_r = False
    if re.search(r'\bxmp:Rating="\d+"', out):
        out = re.sub(r'(\bxmp:Rating=")\d+(")', r"\g<1>%d\g<2>" % rating, out, count=0)
        _had_r = True
    if re.search(r"<xmp:Rating>", out):
        _first = [True]

        def _r(m):
            if _first[0]:
                _first[0] = False
                return m.group(1) + str(rating) + m.group(2)
            return ""
        out = re.sub(r"[\t ]*(<xmp:Rating>)[^<]*(</xmp:Rating>)", _r, out)
        _had_r = True
    if not _had_r:
        out = _add_attr(out, 'xmp:Rating="%d"' % rating)

    # ---- 3) Label：只写元素 + 中文色名（D-062；属性/英文 C1 一律不认）----
    if label:
        out = _ensure_ns(out, "xmp", "http://ns.adobe.com/xap/1.0/")
    out = _set_elem(out, "xmp:Label", label or "")
    _u = URG.get(label)
    if _u:
        out = _ensure_ns(out, "photoshop", "http://ns.adobe.com/photoshop/1.0/")
        out = _set_elem(out, "photoshop:Urgency", str(_u))

    # ---- 4) AutoCull 标签：只在 dc:subject 的 Bag 里动（绝不碰 crs 的 Bag）----
    if tag:
        out = _add_tag(out, tag)
    return out


def _strip_old_tags(text):
    """删掉旧体系（XCull15/16/17/4…）在 dc:subject 里的标签；只动 dc:subject 的 Bag。
    按行处理，不用换行转义的正则。
    """
    sm = re.search(r"<dc:subject[^>]*>", text)
    if sm is None:
        return text
    send = text.find("</dc:subject>", sm.end())
    if send < 0:
        return text
    body = text[sm.start():send]
    lines = body.split(chr(10))
    kept = [ln for ln in lines if not re.search(r"<rdf:li>XCull(?!18:)[0-9]+:", ln)]
    new = chr(10).join(kept)
    if new == body:
        return text
    return text[:sm.start()] + new + text[send:]


def _add_attr(text, attr):
    """把一条属性插进 rdf:Description 起始标签（新起一行，不切断任何已有行）。"""
    dm = re.search(r"<rdf:Description\b[^>]*>", text, re.S)
    if dm is None:
        return text
    head = dm.group(0)
    pfx = attr.split("=")[0].split(":")
    pfx = pfx[0] if len(pfx) > 1 else "xmp"
    ns = ""
    if ("xmlns:%s=" % pfx) not in head:
        uri = ("http://ns.adobe.com/xap/1.0/" if pfx == "xmp"
               else "http://purl.org/dc/elements/1.1/")
        ns = ' xmlns:%s="%s"' % (pfx, uri)
    gt = dm.end() - 1                       # 起始标签最后的 '>'
    indent = _indent_at(text, dm.start())
    line_start = text.rfind("\n", 0, gt)
    if line_start > dm.start():
        # 起始标签是多行：插在最后一行的**行首**，那一行（可能含 crs:）原样不动
        return text[:line_start + 1] + indent + attr + ns + "\n" + text[line_start + 1:]
    return text[:gt] + ns + "\n" + indent + attr + text[gt:]


def _add_tag(text, tag):
    li = "<rdf:li>%s</rdf:li>" % tag
    dm = re.search(r"<rdf:Description\b[^>]*>", text, re.S)
    base = _indent_at(text, dm.start()) if dm else ""
    sm = re.search(r"<dc:subject\b[^>]*>", text)

    if sm is None:
        # 没有 subject：按 desc 的缩进建一个（li 再缩 4）
        end = _desc_end(text)
        if "xmlns:dc=" not in dm.group(0):
            head = dm.group(0)[:-1].rstrip()
            text = text[:dm.start()] + head + "\n" + base + "  " + DC_NS + ">" + text[dm.end():]
            dm = re.search(r"<rdf:Description\b[^>]*>", text, re.S)
            base = _indent_at(text, dm.start())
            end = _desc_end(text)
        ind = base + "  "
        block = ("<dc:subject><rdf:Bag>\n"
                 + ind + "    " + li + "\n"
                 + ind + "</rdf:Bag></dc:subject>")
        ls = text.rfind("\n", 0, end) + 1        # 插在闭合标签那一行的**行首**
        return text[:ls] + ind + block + "\n" + text[ls:]

    subj_ind = _indent_at(text, sm.start())
    send = text.find("</dc:subject>", sm.end())
    body = text[sm.start():send]
    bm = re.search(r"<rdf:Bag\b[^>]*>", body)
    if bm is None:
        ind = subj_ind + "    "
        return (text[:send] + "<rdf:Bag>\n" + ind + li + "\n"
                + subj_ind + "  </rdf:Bag>" + text[send:])
    abs_end = sm.start() + bm.end()
    ind = subj_ind + "    "
    nxt = text[abs_end:abs_end + 2]
    tail = "" if nxt[:1] in ("\n", chr(13)) else "\n" + ind
    return text[:abs_end] + "\n" + ind + li + tail + text[abs_end:]


def _build(rating, label, tag):
    props = ["      <xmp:Rating>%d</xmp:Rating>" % rating]
    if label:
        props.append("      <xmp:Label>%s</xmp:Label>" % label)
    if tag:
        props.append("      <dc:subject><rdf:Bag>\n"
                     "          <rdf:li>%s</rdf:li>\n"
                     "      </rdf:Bag></dc:subject>" % tag)
    return TPL.format(props="\n".join(props))
