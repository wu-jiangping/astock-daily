# -*- coding: utf-8 -*-
"""
A股日报「速览阅读器」。

不改变抓取范围、判定体系、场次与渠道，只改变「怎么看」：
  1) build_brief_md(data, url)   企业微信 markdown：30 秒读完的一条消息
  2) build_brief_txt(data, url)  微信 ClawBot 纯文字：自包含速览，<=3600 字节，不依赖跳转
  3) build_reader_html(data, ...) 全量可交互网页：默认折叠中性，可筛选/搜索

命令行：python reader.py out/data_20261202_noon.json [输出.html] [速览.txt]
"""
import json
import os
import sys
import re

WEIGHT = {"重大利好": 5, "重大利空": 5, "利好": 4, "利空": 4,
          "小幅利好": 2, "小幅利空": 2, "中性": 0}
UP = {"重大利好", "利好", "小幅利好"}
DN = {"重大利空", "利空", "小幅利空"}
KIND_COLOR = {"up": "#c62828", "down": "#2e7d32", "neutral": "#8e8e8e"}
SESSION_COLOR = {"早报": "#b71c1c", "午报": "#e65100", "晚报": "#1a237e"}
DEFAULT_IMG_BASE = "https://wu-jiangping.github.io/astock-daily-img/"


def _s(x, *keys):
    for k in keys:
        v = x.get(k)
        if v not in (None, ""):
            return str(v)
    return ""


def _clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _kind(x):
    tag = _s(x, "标签", "档位")
    tier = _s(x, "档位")
    if tag in UP or tier in ("偏多", "利好"):
        return "up"
    if tag in DN or tier in ("偏空", "利空"):
        return "down"
    return "neutral"


def _item(g, title, x, name="", summary="", time="", extra_w=0):
    tag = _s(x, "标签", "档位") or "中性"
    kind = _kind(x)
    return {
        "g": g, "n": name, "t": time, "title": _clip(title, 120),
        "sum": _clip(summary, 420), "jd": _clip(_s(x, "解读"), 220),
        "url": _s(x, "链接"), "tag": tag, "k": kind,
        "c": _s(x, "配色") or KIND_COLOR[kind],
        "w": WEIGHT.get(tag, 0) + extra_w,
    }


def normalize(data):
    """把各板块统一成一条条可筛选、可展开的条目。当天没数据的板块整块不出现。"""
    items = []
    focus = data.get("重点关注") or []
    for x in focus:
        items.append(_item("重点关注", _s(x, "公告标题"), x,
                           name="%s(%s)" % (_s(x, "名称"), _s(x, "代码")),
                           time=_s(x, "公告时间"), extra_w=1))
    for x in (data.get("公告") or []):
        items.append(_item("公司公告", _s(x, "公告标题"), x,
                           name="%s(%s)" % (_s(x, "名称"), _s(x, "代码")),
                           time=_s(x, "公告时间")))
    for x in (data.get("要闻") or []):
        items.append(_item("要闻", _s(x, "标题"), x,
                           summary=_s(x, "摘要"), time=_s(x, "时间")))
    fin = data.get("财报") or {}
    for key in ("预喜", "爆雷"):
        for x in (fin.get(key) or []):
            yoy = x.get("净利润同比")
            head = "%s %s 净利同比 %s" % (
                _s(x, "名称"), _s(x, "报告期标签"),
                ("%+.1f%%" % yoy) if yoy is not None else "—")
            sum_ = "净利润 %s 元｜营收 %s 元｜营收同比 %s" % (
                _s(x, "净利润"), _s(x, "营业收入"), _s(x, "营收同比"))
            items.append(_item("最新财报", head, x, summary=sum_, time=_s(x, "披露日")))
    un = data.get("解禁") or {}
    for x in (un.get("今日") or []) + (un.get("临近") or []):
        head = "%s 解禁 %s（占总股本 %s）" % (
            _s(x, "名称"), _s(x, "解禁市值"), _s(x, "解禁比例"))
        items.append(_item("限售解禁", head, x, summary=_s(x, "解禁类型"),
                           time=_s(x, "解禁日期")))
    for x in (data.get("股权登记日") or []):
        head = "%s 股权登记日 %s · %s" % (
            _s(x, "名称"), _s(x, "股权登记日"), _s(x, "方案"))
        items.append(_item("股权登记日", head, x,
                           name=_s(x, "代码"),
                           summary="公告 %s · 除权除息 %s" % (
                               _s(x, "公告日期"), _s(x, "除权除息日")),
                           time=_s(x, "股权登记日")))
    lhb = data.get("龙虎榜") or {}
    if lhb.get("是否当日"):
        for x in (lhb.get("买入") or []):
            items.append(_item("龙虎榜", "%s 净买入 %.2f 亿" % (
                _s(x, "名称"), (x.get("净买入") or 0) / 1e8), x,
                time=_s(lhb, "交易日")))
        for x in (lhb.get("卖出") or []):
            items.append(_item("龙虎榜", "%s 净卖出 %.2f 亿" % (
                _s(x, "名称"), abs(x.get("净买入") or 0) / 1e8), x,
                time=_s(lhb, "交易日")))
    return items


def stats(data, items):
    by_g = {}
    for it in items:
        by_g[it["g"]] = by_g.get(it["g"], 0) + 1
    up = sum(1 for i in items if i["k"] == "up")
    dn = sum(1 for i in items if i["k"] == "down")
    neu = sum(1 for i in items if i["k"] == "neutral")
    mkt = data.get("全球市场") or []
    return {
        "by_g": by_g, "total": len(items), "up": up, "down": dn, "neutral": neu,
        "mkt_up": sum(1 for x in mkt if (x.get("涨跌幅") or 0) > 0),
        "mkt_dn": sum(1 for x in mkt if (x.get("涨跌幅") or 0) < 0),
        "mkt": mkt,
    }


def _norm_title(t):
    return re.sub(r"[\s，。、；：！？（）()\[\]【】“”‘’,.:;!?\-—/]+", "", str(t or ""))


def _dup_title(a, b):
    """同一事件被多家快讯重复转述时，速览层只留一条；全量层不动。"""
    x, y = _norm_title(a), _norm_title(b)
    if not x or not y:
        return False
    if x in y or y in x:
        return True
    n = 0
    for c1, c2 in zip(x, y):
        if c1 != c2:
            break
        n += 1
    return n >= 9


def must_read(items, limit=12):
    cand = [i for i in items if i["w"] >= 4]
    cand.sort(key=lambda i: i["t"], reverse=True)  # 同档位：新的在前
    cand.sort(key=lambda i: -i["w"])               # 档位优先（稳定排序保留时间序）
    uniq = []
    for i in cand:
        if not any(_dup_title(i["title"], j["title"]) for j in uniq):
            uniq.append(i)
    return uniq[:limit], len(uniq)


def _headline(data, st):
    s = data.get("场次", "早报")
    return "%s · %s 星期%s" % ("A股" + s, data.get("日期", ""), data.get("星期", ""))


def _overview(st):
    seg = ["全球 涨%d/跌%d" % (st["mkt_up"], st["mkt_dn"])]
    if st["by_g"].get("重点关注"):
        seg.append("重点关注 %d" % st["by_g"]["重点关注"])
    seg.append("方向性 利好%d / 利空%d" % (st["up"], st["down"]))
    if st["by_g"].get("最新财报"):
        seg.append("财报 %d" % st["by_g"]["最新财报"])
    if st["by_g"].get("限售解禁"):
        seg.append("解禁 %d" % st["by_g"]["限售解禁"])
    if st["by_g"].get("股权登记日"):
        seg.append("股权登记 %d" % st["by_g"]["股权登记日"])
    return " · ".join(seg)


def build_brief_md(data, url, items=None, limit=12):
    """企业微信 markdown：一条消息读完，<=4096 字节。"""
    items = items if items is not None else normalize(data)
    st = stats(data, items)
    top, n_top = must_read(items, limit)
    L = ["**%s**" % _headline(data, st),
         "> 全量 %d 条，其中中性 %d 条已收进完整版；这里只列需要看的。" % (
             st["total"], st["neutral"]),
         "**【一眼看懂】** " + _overview(st), ""]
    if top:
        L.append("**【今日必看】** 共 %d 条，先显示 %d 条" % (n_top, len(top)))
        for i in top:
            color = "warning" if i["k"] == "up" else ("info" if i["k"] == "down" else "comment")
            nm = (i["n"] + " ") if i["n"] else ""
            L.append("> <font color=\"%s\">%s</font> %s%s" % (
                color, i["tag"], nm, _clip(i["title"], 34)))
        L.append("")
    cnt = " · ".join("%s %d" % (k, v) for k, v in st["by_g"].items())
    L.append("**【全量明细】** " + cnt)
    if url:
        L.append("[点开完整版：可筛选 / 搜索 / 逐条解读](%s)" % url)
    L.append("> 解读为程序化规则判断，不构成投资建议")
    return "\n".join(L)


def _bytes(s):
    return len(str(s).encode("utf-8"))


def build_brief_txt(data, url, items=None, limit=12):
    """微信 ClawBot 专用：一条纯文字在微信里直接读完，不依赖点链接 / 不跳 App。

    ClawBot 只推送文字（PushPlus 官方：非 txt 模板仅展示前 50 字，其余要点
    「查询详情」），消息里的链接在微信里也可能点不开、或被交给了企业微信。
    因此按优先级把「必看（含解读）→ 其余方向性 → 板块分布」直接写进正文，
    严格控制在 3400 字节内；链接降级为可选，免责声明永远保留。
    """
    items = items if items is not None else normalize(data)
    st = stats(data, items)
    # 微信侧尽量把「必看」一次列全；企业微信 markdown 侧仍按 limit 显示
    top, n_top = must_read(items, max(limit, 30))

    head = [
        _headline(data, st),
        "【一眼看懂】" + _overview(st),
        "全量 %d 条 · 中性 %d 条已折叠，下面只列要紧的" % (st["total"], st["neutral"]),
        "————————————",
    ]
    group = "【板块】" + " · ".join("%s %d" % (k, v) for k, v in st["by_g"].items())
    tail = ["————————————",
            "以上即今日全部要点，微信内直接读完，无需跳转任何应用。"]
    if url:
        tail.append("全量逐条解读（可选，链接打不开不影响上面内容）：")
        tail.append(url)
    else:
        tail.append("全量明细与逐条解读见在线完整版")
    tail.append("解读为程序化规则判断，不构成投资建议")

    BUDGET = 3400
    # 预留 160 字节给「省略提示」与换行，避免尾部被截断
    used = _bytes("\n".join(head + [group] + tail)) + 160
    body = []

    def add(line):
        nonlocal used
        cost = _bytes(line) + 1
        if used + cost > BUDGET:
            return False
        body.append(line)
        used += cost
        return True

    if top:
        add("【今日必看】共 %d 条" % n_top)
    shown_top = 0
    for i, x in enumerate(top, 1):
        nm = (x["n"] + " ") if x["n"] else ""
        if not add("%2d [%s] %s%s" % (i, x["tag"], nm, _clip(x["title"], 55))):
            break
        shown_top += 1
        # 解读只留「依据」，去掉「重大利好：对个股正向｜」这类套话，把字节让给完整标题
        jd = (x["jd"].split("｜", 1)[-1] if "｜" in x["jd"] else x["jd"])
        jd = _clip(jd.replace("依据 ", ""), 26)
        if jd and x["k"] != "neutral":
            add("    解读：" + jd)  # 预算不足时自动省略解读，不影响主条目
    if shown_top < n_top:
        body.append("（其余 %d 条必看见在线完整版）" % (n_top - shown_top))

    rest = [x for x in items if x["w"] >= 2 and not any(
        _dup_title(x["title"], y["title"]) for y in top)]
    rest.sort(key=lambda x: (x["w"], x["t"]), reverse=True)
    shown_rest = 0
    if rest and shown_top == len(top):
        add("【其余方向性】利好 %d / 利空 %d" % (st["up"], st["down"]))
        for x in rest:
            nm = (x["n"] + " ") if x["n"] else ""
            if not add(" · [%s] %s%s" % (x["tag"], nm, _clip(x["title"], 38))):
                break
            shown_rest += 1
        if shown_rest < len(rest):
            body.append("（其余 %d 条方向性见在线完整版）" % (len(rest) - shown_rest))

    lines = head + body + [group] + tail
    # 兜底：极端情况下只删正文，保证头尾（含链接与免责声明）完整
    while _bytes("\n".join(lines)) > BUDGET and len(lines) > len(head) + len(tail) + 1:
        lines.pop(len(head))
    return "\n".join(lines)


HTML_TMPL = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股日报 · 速览</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f5f7fa;color:#1f2937;font:14px/1.65 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}
.wrap{max-width:820px;margin:0 auto;padding:0 12px 60px}
header{background:linear-gradient(120deg,__THEME__,#37474f);color:#fff;padding:18px 18px 20px;border-radius:0 0 14px 14px}
header h1{margin:0;font-size:20px}header .sub{opacity:.9;font-size:13px;margin-top:4px}
.hero{background:#fff;border-radius:12px;margin-top:-10px;padding:16px 18px;box-shadow:0 4px 16px rgba(0,0,0,.07);position:relative}
.hero .lead{font-size:15px;font-weight:700;margin-bottom:8px}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{background:#f1f3f6;border-radius:20px;padding:4px 11px;font-size:12.5px;color:#455a64}
.chip b{color:#111827}
.bar{position:sticky;top:0;z-index:20;background:rgba(255,255,255,.97);border-bottom:1px solid #e5e7eb;padding:9px 0;margin-top:14px;backdrop-filter:blur(6px)}
.filters{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.fbtn{border:1px solid #d7dde5;background:#fff;color:#455a64;border-radius:18px;padding:4px 12px;font-size:12.5px;cursor:pointer}
.fbtn.on{background:__THEME__;border-color:__THEME__;color:#fff}
#q{flex:1;min-width:130px;border:1px solid #d7dde5;border-radius:18px;padding:5px 12px;font-size:13px;outline:none}
#q:focus{border-color:__THEME__}
.count{font-size:12.5px;color:#6b7280;margin-top:6px}
.sec{margin-top:18px}
.sech{display:flex;align-items:center;justify-content:space-between;background:#fff;border-radius:10px 10px 0 0;padding:10px 14px;border-bottom:1px solid #eceff3;cursor:pointer}
.sech b{font-size:15px}.sech .n{font-size:12.5px;color:#6b7280}
.secbody{background:#fff;border-radius:0 0 10px 10px;overflow:hidden}
.row{border-bottom:1px solid #f1f3f6;padding:10px 14px;cursor:pointer}
.row:last-child{border-bottom:none}
.row .top{display:flex;gap:8px;align-items:flex-start}
.tag{flex:none;font-size:11.5px;color:#fff;border-radius:4px;padding:1px 6px;margin-top:2px;white-space:nowrap}
.tt{flex:1;font-size:13.8px;line-height:1.5}
.tt .nm{color:#6b7280;font-size:12.5px;margin-right:5px}
.tm{flex:none;color:#9aa4b2;font-size:11.5px;margin-top:3px;white-space:nowrap}
.detail{display:none;margin:9px 0 2px 0;padding:10px 12px;background:#f8fafc;border-radius:8px;font-size:13px;color:#475569}
.detail p{margin:0 0 7px}.detail p:last-child{margin-bottom:0}
.detail .jd{color:#334155;font-weight:600}
.detail a{color:__THEME__;word-break:break-all}
.row.open .detail{display:block}
.fold{padding:11px 14px;background:#fff;border-radius:10px;color:__THEME__;font-size:13.5px;cursor:pointer;text-align:center;border:1px dashed #c9d3df;margin-top:8px}
.must{background:#fff;border-radius:12px;padding:14px 16px;margin-top:14px;box-shadow:0 2px 8px rgba(0,0,0,.04)}
.must h2{font-size:16px;margin:0 0 4px}.must .tip{font-size:12.5px;color:#6b7280;margin-bottom:10px}
.mrow{display:flex;gap:8px;padding:7px 0;border-bottom:1px solid #f1f3f6;font-size:13.5px;align-items:flex-start}
.mrow:last-child{border-bottom:none}
.imgs{margin-top:18px;background:#fff;border-radius:12px;padding:14px 16px}
.imgs h2{font-size:16px;margin:0 0 8px}.imgs .g{display:none;flex-wrap:wrap;gap:6px;margin-top:8px}.imgs .g.on{display:flex}
.imgs a{display:inline-block;border:1px solid #dde3ea;border-radius:6px;padding:5px 9px;font-size:12px;color:__THEME__;text-decoration:none}
footer{text-align:center;color:#8a94a3;font-size:12px;margin-top:22px}
</style></head><body>
<header><div class="wrap" style="padding:0"><h1 id="h1"></h1><div class="sub" id="sub"></div></div></header>
<div class="wrap">
  <div class="hero"><div class="lead" id="lead"></div><div class="chips" id="chips"></div></div>
  <div class="bar">
    <div class="filters">
      <button class="fbtn on" data-f="all">全部</button>
      <button class="fbtn" data-f="up">利好</button>
      <button class="fbtn" data-f="down">利空</button>
      <button class="fbtn" data-f="neutral">中性</button>
      <button class="fbtn" data-f="focus">重点关注</button>
      <input id="q" placeholder="搜索标题 / 股票 / 关键词">
    </div>
    <div class="count" id="count"></div>
  </div>
  <div class="must"><h2>今日必看</h2><div class="tip">按影响档位排序，中性资讯不进这里</div><div id="must"></div></div>
  <div id="list"></div>
  <div class="imgs"><h2>原图模式（分页长图 · 编号归档）</h2>
    <div style="font-size:12.5px;color:#6b7280">原来的分页长图仍完整保留，默认收起，点开可查看对应原图。</div>
    <div class="fold" id="imgbtn" onclick="toggleImgs()">展开原图编号（<span id="imgn">0</span> 张）</div>
    <div class="g" id="imgnav"></div></div>
  <footer>解读为程序化规则判断，仅供参考，不构成投资建议</footer>
</div>
<script>
const D = __DATA__;
const TH = "__THEME__";
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;"}[c]));
const $ = id => document.getElementById(id);
document.title = D.meta.title + " · 速览";
$("h1").textContent = D.meta.title;
$("sub").textContent = D.meta.sub;
$("lead").textContent = D.meta.lead;
$("chips").innerHTML = D.meta.chips.map(c => '<span class="chip">'+esc(c[0])+' <b>'+esc(c[1])+'</b></span>').join("");
$("imgnav").innerHTML = D.codes.length
  ? D.codes.map((c,i) => '<a href="'+D.imgBase+(D.imgFiles[i] || ('latest_'+(i+1)+'.jpg'))+'" target="_blank">'+esc(c)+'</a>').join("")
  : '<span style="font-size:12.5px;color:#8a94a3">本期未生成分页长图</span>';
$("imgn").textContent = D.codes.length;
function toggleImgs(){
  var g = $("imgnav"), b = $("imgbtn");
  var on = g.classList.toggle("on");
  b.innerHTML = on ? "收起原图编号" : "展开原图编号（" + D.codes.length + " 张）";
}

let filt = "all", query = "", openFold = false;
const GROUPS = ["重点关注","公司公告","要闻","最新财报","限售解禁","股权登记日","龙虎榜"];
function match(it){
  if (filt === "focus" && it.g !== "重点关注") return false;
  if (["up","down","neutral"].includes(filt) && it.k !== filt) return false;
  if (query){
    const hay = (it.title+" "+it.n+" "+it.sum+" "+it.jd+" "+it.g).toLowerCase();
    if (!hay.includes(query)) return false;
  }
  return true;
}
function rowHTML(it){
  const nm = it.n ? '<span class="nm">'+esc(it.n)+'</span>' : "";
  let d = "";
  if (it.sum) d += '<p>'+esc(it.sum)+'</p>';
  if (it.jd) d += '<p class="jd">'+esc(it.jd)+'</p>';
  if (it.url) d += '<p><a href="'+esc(it.url)+'" target="_blank" onclick="event.stopPropagation()">查看原文 ↗</a></p>';
  return '<div class="row" onclick="this.classList.toggle(&quot;open&quot;)">'
    + '<div class="top"><span class="tag" style="background:'+esc(it.c)+'">'+esc(it.tag)+'</span>'
    + '<div class="tt">'+nm+esc(it.title)+'</div><span class="tm">'+esc(it.t)+'</span></div>'
    + (d ? '<div class="detail">'+d+'</div>' : '') + '</div>';
}
function renderMust(){
  const top = D.must;
  $("must").innerHTML = top.length ? top.map(i =>
    '<div class="mrow"><span class="tag" style="background:'+esc(i.c)+'">'+esc(i.tag)+'</span>'
    + '<div>'+(i.n?'<b>'+esc(i.n)+'</b> ':'')+esc(i.title)+'</div></div>').join("")
    : '<div style="font-size:13px;color:#6b7280">本场无重大方向性信息</div>';
}
function render(){
  const hit = D.items.filter(match);
  let h = "", shown = 0;
  GROUPS.forEach(g => {
    const all = D.items.filter(i => i.g === g);
    if (!all.length) return;
    const rows = hit.filter(i => i.g === g);
    if (!rows.length) return;
    const neutralG = (g === "要闻" || g === "公司公告");
    const dirRows = rows.filter(i => i.k !== "neutral");
    const neuRows = rows.filter(i => i.k === "neutral");
    h += '<div class="sec"><div class="sech"><b>'+esc(g)+'</b><span class="n">共 '+all.length+' 条 · 当前 '+rows.length+' 条</span></div><div class="secbody">';
    h += dirRows.map(rowHTML).join("");
    shown += dirRows.length;
    if (neuRows.length && neutralG && !openFold && !query && filt === "all"){
      h += '<div class="fold" onclick="openFold=true;render()">展开 '+neuRows.length+' 条中性资讯（默认收起，点击展开）</div>';
    } else {
      h += neuRows.map(rowHTML).join("");
      shown += neuRows.length;
    }
    h += '</div></div>';
  });
  $("list").innerHTML = h || '<div style="padding:26px;text-align:center;color:#8a94a3;background:#fff;border-radius:12px;margin-top:16px">没有匹配的内容</div>';
  $("count").innerHTML = "当前显示 "+shown+" / "+hit.length+" 条命中 · 全量 "+D.items.length+" 条"
    + (openFold ? ' · <a href="javascript:void(0)" onclick="openFold=false;render()">收起中性</a>' : '');
}
document.querySelectorAll(".fbtn").forEach(b => b.onclick = () => {
  document.querySelectorAll(".fbtn").forEach(x => x.classList.remove("on"));
  b.classList.add("on"); filt = b.dataset.f; render();
});
$("q").oninput = e => { query = e.target.value.trim().toLowerCase(); render(); };
renderMust(); render();
</script></body></html>"""


def build_reader_payload(data, img_base=DEFAULT_IMG_BASE, codes=None, url="", img_files=None):
    """构造阅读器数据载荷（与页面生成解耦，供大数据量外部分片复用）。"""
    items = normalize(data)
    st = stats(data, items)
    top, n_top = must_read(items, 18)
    s = data.get("场次", "早报")
    title = "A股%s" % s
    chips = [["全量", "%d 条" % st["total"]],
             ["利好", "%d 条" % st["up"]],
             ["利空", "%d 条" % st["down"]],
             ["中性", "%d 条（默认折叠）" % st["neutral"]],
             ["必看", "%d 条" % n_top]]
    return {
        "meta": {
            "title": title,
            "sub": "%s 星期%s · 生成于 %s · 数据仅取当天" % (
                data.get("日期", ""), data.get("星期", ""), data.get("生成时间", "")),
            "lead": "一眼看懂：" + _overview(st),
            "chips": chips,
        },
        "items": items,
        "must": top,
        "codes": codes or [],
        "imgFiles": img_files or [],
        "imgBase": img_base,
    }


def build_reader_html(data, img_base=DEFAULT_IMG_BASE, codes=None, url="", img_files=None,
                      data_script=None, payload=None):
    """生成阅读器页面。

    data_script 为外部 JS 分片地址列表时，数据不内嵌在 HTML 里，
    页面保持在 ~15KB，避免晚报全量数据撑爆 GitHub Contents API 1MB 上限
    而退回「原多图页面」（用户反馈晚报发图、加载慢的根因）。
    """
    if payload is None:
        payload = build_reader_payload(data, img_base=img_base, codes=codes,
                                       url=url, img_files=img_files)
    theme = SESSION_COLOR.get(payload["meta"]["title"].replace("A股", "", 1), "#37474f")
    if data_script:
        tags = "".join('<script src="%s"></script>' % s for s in data_script)
        return (HTML_TMPL
                .replace("<script>", tags + "\n<script>", 1)
                .replace("const D = __DATA__;", "const D = window.__ASTOCK_D;")
                .replace("__THEME__", theme))
    js = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return (HTML_TMPL.replace("__DATA__", js)
            .replace("__THEME__", theme))


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else None
    if not src or not os.path.exists(src):
        print("用法: python reader.py <data_YYYYMMDD_xxx.json> [输出.html] [速览.txt]")
        return 1
    with open(src, encoding="utf-8") as f:
        data = json.load(f)
    out_html = sys.argv[2] if len(sys.argv) > 2 else os.path.splitext(src)[0] + "_reader.html"
    out_txt = sys.argv[3] if len(sys.argv) > 3 else os.path.splitext(src)[0] + "_brief.txt"

    codes = []
    meta = src.replace("data_", "report_").replace(".json", ".png.pages.json")
    if os.path.exists(meta):
        try:
            with open(meta, encoding="utf-8") as f:
                codes = json.load(f).get("codes") or []
        except Exception:
            pass

    page_url = DEFAULT_IMG_BASE
    items = normalize(data)
    st = stats(data, items)
    html = build_reader_html(data, codes=codes, url=page_url)
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html)
    brief_md = build_brief_md(data, page_url, items)
    brief_txt = build_brief_txt(data, page_url, items)
    with open(out_txt, "w", encoding="utf-8") as f:
        f.write("【企业微信 markdown 速览】%d 字节\n%s\n\n%s\n" % (
            len(brief_md.encode("utf-8")), brief_md, "=" * 40))
        f.write("【微信 ClawBot 纯文字速览】%d 字节\n%s\n" % (
            len(brief_txt.encode("utf-8")), brief_txt))
    print("全量 %d 条 | 利好 %d / 利空 %d / 中性 %d | 必看 %d 条" % (
        st["total"], st["up"], st["down"], st["neutral"], must_read(items)[1]))
    print("网页: %s (%.0f KB)" % (out_html, os.path.getsize(out_html) / 1024))
    print("速览: 企业微信 %d B / 微信 %d B -> %s" % (
        len(brief_md.encode("utf-8")), len(brief_txt.encode("utf-8")), out_txt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
