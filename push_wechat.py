# -*- coding: utf-8 -*-
"""
把「原图长图」推送到个人微信（PushPlus）。
前提：run_report.py 已把最新长图写入 site\\latest.jpg，且该目录已发布为在线链接。
用法：
  python push_wechat.py 早报
  python push_wechat.py 早报 --text    # 降级为文字表格版（图片外链不可用时）
仅依赖标准库 + PIL。
"""
import sys
import os
import json
import time
from datetime import datetime, timedelta, timezone

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
OUT_DIR = os.path.join(BASE_DIR, "out")
CN_TZ = timezone(timedelta(hours=8))

SESSION_TAG = {"早报": "am", "午报": "noon", "晚报": "pm"}
SESSION_TITLE = {"早报": "A股早报", "午报": "A股午报", "晚报": "A股晚报"}
SESSION_SLOGAN = {"早报": "开盘前瞻 · 把握隔夜变量",
                  "午报": "午间复盘 · 跟踪盘中异动",
                  "晚报": "收盘总结 · 展望明日"}
SESSION_COLOR = {"早报": "#b71c1c", "午报": "#e65100", "晚报": "#1a237e"}


def load_cfg():
    cfg = {}
    p = os.path.join(BASE_DIR, "config.json")
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    # 云端（GitHub Actions）用环境变量注入密钥
    if os.environ.get("PUSHPLUS_TOKEN"):
        cfg["pushplus_token"] = os.environ["PUSHPLUS_TOKEN"]
    if os.environ.get("WX_CHANNEL"):
        cfg["微信渠道"] = os.environ["WX_CHANNEL"]
    if os.environ.get("IMAGE_URL") is not None:
        cfg["图片外链"] = os.environ["IMAGE_URL"]
    # 云端开关：ClawBot 之外是否再用服务号补发一张原图（"0"/"false"/"no" 关闭）
    if os.environ.get("WX_DUP_IMAGE") is not None:
        cfg["微信双推图片"] = os.environ["WX_DUP_IMAGE"].strip().lower() not in (
            "0", "false", "no", "off", "")
    # 兼容云端 workflow 尚未同步的情况：旧链接指向单张 latest.jpg（只能看到第 1 页），
    # 自动规范化为多图页面，保证点开能按顺序看完全部要闻与公告。
    u = (cfg.get("图片外链") or "").strip()
    if "wu-jiangping.github.io/astock-daily-img/latest.jpg" in u:
        cfg["图片外链"] = u.replace("latest.jpg", "")
    return cfg


def _clip(s, n):
    """长标题裁到 n 字，末尾带省略号，避免断在半句上。"""
    s = str(s or "")
    return s if len(s) <= n else s[:n - 1] + "…"


def build_text(data, img_url, cfg=None):
    """ClawBot 纯文字：速览模式下改为速览 + 在线完整版链接；关闭时仍用原分区排版。"""
    try:
        import reader
        import push as _push
        if _push.reader_enabled(cfg):
            return reader.build_brief_txt(data, img_url)
    except Exception:
        pass
    s = data.get("场次", "早报")
    title = SESSION_TITLE.get(s, "A股简报")
    L = ["%s ｜ %s 星期%s" % (title, data.get("日期", ""), data.get("星期", "")),
         SESSION_SLOGAN.get(s, ""), "————————————"]

    mkt = data.get("全球市场") or []
    if mkt:
        up = sum(1 for x in mkt if (x.get("涨跌幅") or 0) > 0)
        dn = sum(1 for x in mkt if (x.get("涨跌幅") or 0) < 0)
        L.append("【全球市场】涨 %d / 跌 %d" % (up, dn))
        for x in mkt[:6]:
            px = x.get("现价")
            L.append("  %s %s  %+.2f%%" % (
                x.get("名称") or "—", ("%.2f" % px) if px is not None else "—",
                x.get("涨跌幅") or 0))
        L.append("")

    fin = data.get("财报") or {}
    if fin.get("预喜") or fin.get("爆雷"):
        L.append("【最新财报】当日 %d 家 · 预喜 %d / 爆雷 %d" % (
            fin.get("样本数", 0), len(fin.get("预喜") or []), len(fin.get("爆雷") or [])))
        for x in (fin.get("预喜") or [])[:1]:
            yoy = x.get("净利润同比")
            if yoy is not None:
                L.append("  预喜最高 %s 净利同比 %+.1f%%" % (x.get("名称"), yoy))
        for x in (fin.get("爆雷") or [])[:2]:
            yoy = x.get("净利润同比")
            L.append("  爆雷 %s 净利同比 %s" % (
                x.get("名称"), "%+.1f%%" % yoy if yoy is not None else "—"))
        L.append("")

    un = data.get("解禁") or {}
    tot = (un.get("今日") or []) + (un.get("临近") or [])
    if tot:
        L.append("【限售解禁】当日 %d 家" % len(tot))
        for x in tot[:3]:
            L.append("  %s 占总股本 %s · %s" % (
                x.get("名称"), x.get("解禁比例") or "—", x.get("解禁市值") or "—"))
        L.append("")

    lhb = data.get("龙虎榜") or {}
    if lhb.get("买入") or lhb.get("卖出"):
        d = (lhb.get("交易日") or "")[5:]
        mark = "当日 %s" % d if lhb.get("是否当日") else ("%s 未披露" % d if d else "最近交易日")
        L.append("【龙虎榜】%s" % mark)
        for x in (lhb.get("买入") or [])[:1]:
            L.append("  净买 %s %.2f亿" % (x.get("名称"), (x.get("净买入") or 0) / 1e8))
        for x in (lhb.get("卖出") or [])[:1]:
            L.append("  净卖 %s %.2f亿" % (x.get("名称"), abs(x.get("净买入") or 0) / 1e8))
        L.append("")

    focus = data.get("重点关注") or []
    if focus:
        L.append("【重点关注】%d 条" % len(focus))
        for x in focus[:2]:
            L.append("  %s[%s] %s" % (
                x.get("名称") or "", (x.get("角色") or "").split(" / ")[0],
                _clip(x.get("公告标题"), 24)))
        L.append("")

    nw = data.get("要闻") or []
    an = data.get("公告") or []
    if nw or an:
        cnt = []
        if nw:
            cnt.append("要闻 %d 条" % len(nw))
        if an:
            cnt.append("公告 %d 条" % len(an))
        L.append("【%s】%s" % ("隔夜要闻" if s == "早报" else "今日要闻", " · ".join(cnt)))
        for x in nw[:3]:
            L.append("  %s %s" % ((x.get("时间") or "")[-5:], _clip(x.get("标题"), 26)))
        L.append("")

    L.append("————————————")
    if img_url:
        L.append("完整长图（分页展示 · 全部明细 + 逐条解读）：")
        L.append(img_url)
    else:
        L.append("完整长图（分页展示）见企业微信，含全部明细与逐条解读")
    L.append("解读为程序化规则判断，不构成投资建议")
    return "\n".join(L)


def build_image_html(data, img_url):
    """图片版：深色标题条 + 圆角原图，内容极小不会触发长度限制。"""
    s = data.get("场次", "早报")
    title = SESSION_TITLE.get(s, "A股简报")
    color = SESSION_COLOR.get(s, "#1a237e")
    # 服务号图片版需要具体图片地址；多图页面地址作为 <img src> 会裂图，退回首页原图
    if img_url and not img_url.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png")):
        img_url = img_url.rstrip("/") + "/latest.jpg"
    return ('<div style="padding:12px 14px;margin-bottom:10px;border-radius:10px;'
            'background:linear-gradient(120deg,%s,#37474f);color:#fff;'
            'font-size:16px;font-weight:bold">%s · %s 星期%s</div>'
            '<img src="%s" style="width:100%%;display:block;border-radius:10px" />'
            '<div style="font-size:12px;color:#999;margin-top:10px">'
            '点击查看大图｜数据源：东方财富/新浪财经｜解读为程序化规则判断，不构成投资建议</div>'
            % (color, title, data.get("日期", ""), data.get("星期", ""), img_url))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    session = args[0] if args else "早报"

    cfg = load_cfg()
    token = (cfg.get("pushplus_token") or "").strip()
    if not token:
        print("未配置 pushplus_token，跳过微信推送")
        return 1
    if not cfg.get("推送微信", True):
        print("config.json 中 推送微信=false，跳过")
        return 0

    now = datetime.now(CN_TZ)
    tag = SESSION_TAG.get(session, "am")
    data_path = os.path.join(OUT_DIR, "data_%s_%s.json" % (now.strftime("%Y%m%d"), tag))
    data = {}
    if os.path.exists(data_path):
        try:
            with open(data_path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    data.setdefault("场次", session)
    data.setdefault("日期", now.strftime("%Y-%m-%d"))

    title = "%s · %s" % (SESSION_TITLE.get(session, "A股简报"), now.strftime("%m-%d"))

    img_url = (cfg.get("图片外链") or "").strip()
    use_text = "--text" in flags

    import push
    channel = (cfg.get("微信渠道") or "wechat").strip() or "wechat"
    if "--wechat" in flags:
        channel = "wechat"

    sep = "&" if "?" in img_url else "?"
    stamp = now.strftime("%Y%m%d%H%M")
    real_url = ("%s%s_v=%s" % (img_url, sep, stamp)) if img_url else ""

    def fallback(reason):
        """ClawBot 不可用 / 未激活时的兜底：走服务号。"""
        print("%s，降级为服务号图文 ..." % reason)
        if img_url and not use_text:
            c = build_image_html(data, real_url)
            kind2 = "图片"
        else:
            import render
            c = render.render_wechat(data, session)
            kind2 = "文字表格"
        r2 = push.send_pushplus(token, title, c, template="html", channel="wechat")
        print("降级结果(%s) code=%s msg=%s" % (kind2, r2.get("code"), r2.get("msg")))
        return 0 if r2.get("code") == 200 else 2

    if channel == "clawbot":
        # 微信 ClawBot 只下发文字 → 正文给速览，末尾给在线完整版链接
        content = build_text(data, real_url, cfg)
        print("微信渠道: ClawBot  模式: 速览文字+完整版链接  内容字节: %d" % len(content.encode("utf-8")))
        r = push.send_pushplus(token, title, content, template="txt", channel="clawbot")
        print("ClawBot code=%s msg=%s" % (r.get("code"), r.get("msg")))

        if r.get("code") != 200:
            return fallback("ClawBot 未激活或已达频控（每 10 条 / 每 24 小时需主动发起一次对话）")

        # 双推：ClawBot 不支持图片，再走服务号发一张原图，保证微信里能直接看到图
        if cfg.get("微信双推图片", True) and real_url:
            c2 = build_image_html(data, real_url)
            r3 = push.send_pushplus(token, title, c2, template="html", channel="wechat")
            print("双推原图(服务号) code=%s msg=%s" % (r3.get("code"), r3.get("msg")))
        return 0

    if img_url and not use_text:
        content = build_image_html(data, real_url)
        kind = "图片"
    else:
        import render
        content = render.render_wechat(data, session)
        kind = "文字表格"

    print("微信渠道: 服务号  模式: %s  内容字节: %d" % (
        kind, len(content.encode("utf-8"))))
    r = push.send_pushplus(token, title, content, template="html", channel="wechat")
    print("code=%s msg=%s" % (r.get("code"), r.get("msg")))
    return 0 if r.get("code") == 200 else 2


if __name__ == "__main__":
    sys.exit(main())
