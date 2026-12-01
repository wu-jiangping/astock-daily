# -*- coding: utf-8 -*-
"""
企业微信群机器人推送。
- 文本：markdown 概要
- 图片：PNG 先转 JPG（白色背景、控制在 1.9MB 内）再 base64 发送
仅依赖标准库 + PIL。
"""
import os
import json
import base64
import hashlib
import ssl
import io
import urllib.request

from PIL import Image

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

MAX_IMG_BYTES = 1900 * 1024  # 企业微信图片消息上限约 2MB，留余量


def _post(url, payload, timeout=25):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json; charset=utf-8",
                                          "User-Agent": "AStockDaily/1.0"})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def png_to_jpg_full(png_path, quality=82):
    """完整长图转 JPG：不压缩、不缩放，供微信图链 / GitHub Pages 使用。

    用户明确要求「用原图」；全量要闻后长图会超过企微 2MB 限额，
    但链接侧不受该限制，因此链接侧保留完整画质。
    """
    im = Image.open(png_path).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def load_page_images(png_path):
    """读取分页清单（shot.js 生成）；没有清单时退化为单张长图。"""
    meta_path = png_path + ".pages.json"
    if os.path.exists(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
            pages = [p for p in (meta.get("pages") or []) if os.path.exists(p)]
            if pages:
                return pages
        except Exception:
            pass
    return [png_path]


def png_to_jpg_parts(png_path, quality=82, max_bytes=MAX_IMG_BYTES):
    """分页长图 → 每页一张原尺寸 JPG（不缩放、不降质），逐张发送。

    切页已在渲染阶段按内容行边界完成，这里只做格式转换；
    仅当单页仍超过企业微信 2MB 时才逐级降质（不缩放）兜底。
    """
    import math

    def enc(img, q):
        b = io.BytesIO()
        img.save(b, "JPEG", quality=q, optimize=True)
        return b.getvalue()

    if os.path.exists(png_path + ".pages.json"):
        out = []
        for p in load_page_images(png_path):
            im = Image.open(p).convert("RGB")
            data, q = enc(im, quality), quality
            while len(data) > max_bytes and q > 60:
                q -= 4
                data = enc(im, q)
            if len(data) > max_bytes:
                # 极端兜底：单页再按高度二分，仍不缩放
                half = im.height // 2
                for box in [(0, 0, im.width, half), (0, half, im.width, im.height)]:
                    piece = im.crop(box)
                    d2, q2 = enc(piece, q), q
                    while len(d2) > max_bytes and q2 > 50:
                        q2 -= 5
                        d2 = enc(piece, q2)
                    out.append(d2)
            else:
                out.append(data)
        return out

    # —— 旧版兼容：没有分页清单时按高度分卷 ——
    im = Image.open(png_path).convert("RGB")
    whole = enc(im, quality)
    if len(whole) <= max_bytes:
        return [whole]
    n = max(2, math.ceil(len(whole) / (max_bytes * 0.85)))
    parts = []
    for _ in range(10):
        step = math.ceil(im.height / n)
        boxes = [(0, y, im.width, min(im.height, y + step))
                 for y in range(0, im.height, step)]
        parts, ok = [], True
        for box in boxes:
            crop = im.crop(box)
            data, q = enc(crop, quality), quality
            while len(data) > max_bytes and q > 38:
                q -= 6
                data = enc(crop, q)
            if len(data) > max_bytes:
                ok = False
            parts.append(data)
        if ok:
            return parts
        n += 1
    return parts


def png_to_jpg_bytes(png_path, quality=82):
    """把 PNG 铺到白底转 JPG；若超限则逐级降质并缩放（兼容旧调用）。"""
    im = Image.open(png_path).convert("RGB")
    q = quality
    scale = 1.0
    for _ in range(8):
        if scale < 1.0:
            w = max(1, int(im.width * scale))
            h = max(1, int(im.height * scale))
            cur = im.resize((w, h), Image.LANCZOS)
        else:
            cur = im
        buf = io.BytesIO()
        cur.save(buf, "JPEG", quality=q, optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_IMG_BYTES:
            return data
        if q > 55:
            q -= 8
        else:
            scale *= 0.9
    return buf.getvalue()


def send_text(webhook, content):
    """发送 markdown 文本。"""
    payload = {"msgtype": "markdown", "markdown": {"content": content}}
    return _post(webhook, payload)


PUSHPLUS_URL = "https://www.pushplus.plus/send"


def send_pushplus(token, title, content, template="html", channel="wechat"):
    """通过 PushPlus 推送到个人微信（需实名认证）。"""
    payload = {"token": token, "title": title, "content": content,
               "template": template, "channel": channel}
    return _post(PUSHPLUS_URL, payload)


def send_image(webhook, png_path, quality=82):
    """分页图逐张送达；单张失败不中断，避免后面的要闻/公告整批看不到。"""
    parts = png_to_jpg_parts(png_path, quality)
    last = {}
    failed = []
    for i, data in enumerate(parts, 1):
        b64 = base64.b64encode(data).decode("ascii")
        md5 = hashlib.md5(data).hexdigest()
        payload = {"msgtype": "image", "image": {"base64": b64, "md5": md5}}
        try:
            last = _post(webhook, payload)
            if last.get("errcode") not in (0, None):
                failed.append("%d:%s" % (i, last.get("errmsg")))
        except Exception as e:
            failed.append("%d:%s" % (i, e))
    if len(parts) > 1:
        last["分卷"] = "%d张" % len(parts)
    if failed:
        last["失败页"] = ",".join(failed)
        last["errmsg"] = "部分图片发送失败: " + last["失败页"]
    return last


def _clip_text(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[:n - 1] + "…"


def build_summary(data):
    """拼装 markdown 文本概要：分区排版，随长图一起发。"""
    s = data.get("场次", "早报")
    date = data.get("日期", "")
    lines = ["**%s** · %s 星期%s" % (SESSION_TITLE.get(s, "A股" + s), date, data.get("星期", "")),
             "————————————"]

    mkt = data.get("全球市场") or []
    if mkt:
        up = sum(1 for x in mkt if (x.get("涨跌幅") or 0) > 0)
        dn = sum(1 for x in mkt if (x.get("涨跌幅") or 0) < 0)
        seg = []
        for x in mkt[:4]:
            c = x.get("涨跌幅")
            seg.append("%s %s%.2f%%" % (x["名称"], "+" if (c or 0) > 0 else "", c or 0))
        lines.append("**【全球市场】** 涨 %d / 跌 %d" % (up, dn))
        lines.append("；".join(seg))

    fin = data.get("财报") or {}
    if fin.get("预喜") or fin.get("爆雷"):
        top = (fin.get("预喜") or [])[:1]
        if top and top[0].get("净利润同比") is not None:
            t = "预喜%d家（最高 %s %+.1f%%）" % (
                len(fin["预喜"]), top[0]["名称"], top[0]["净利润同比"])
        else:
            t = "预喜%d家" % len(fin["预喜"])
        lines.append("**【最新财报】** 当日新披露 %d 家；%s；爆雷 %d 家" % (
            fin.get("样本数", 0), t, len(fin.get("爆雷") or [])))

    un = data.get("解禁") or {}
    if un.get("今日") or un.get("临近"):
        tot = (un.get("今日") or []) + (un.get("临近") or [])
        if tot:
            lines.append("**【限售解禁】** 当日 %d 家；最大 %s 占总股本 %s" % (
                len(un.get("今日") or []), tot[0]["名称"], tot[0].get("解禁比例", "—")))

    focus = data.get("重点关注") or []
    if focus:
        lines.append("**【重点关注】** %d 条" % len(focus))
        for x in focus[:2]:
            lines.append("  %s[%s] %s" % (
                x.get("名称") or "", (x.get("角色") or "").split(" / ")[0],
                _clip_text(x.get("公告标题"), 26)))

    cnt = []
    if data.get("要闻"):
        cnt.append("要闻 %d 条" % len(data["要闻"]))
    if data.get("公告"):
        cnt.append("公告 %d 条" % len(data["公告"]))
    lines.append(("**【%s】** %s，详见下图。" % (
        "隔夜要闻" if s == "早报" else "今日要闻", " · ".join(cnt))) if cnt else "详见下图。")
    lines.append("————————————")
    lines.append("> 解读为程序化规则判断，仅供参考，不构成投资建议。")
    return "\n".join(lines)


SESSION_TITLE = {"早报": "A股早报", "午报": "A股午报", "晚报": "A股晚报"}


def push(webhook, data, png_path, cfg=None, wechat_html=None):
    """完整推送：企业微信文本+图片，可选 PushPlus 推个人微信。返回 (ok, detail)。"""
    cfg = cfg or {}
    results = []
    if webhook and cfg.get("推送文本摘要", True):
        try:
            r = send_text(webhook, build_summary(data))
            results.append("文本:%s" % (r.get("errmsg") or r.get("errcode")))
        except Exception as e:
            results.append("文本失败:%s" % e)
    if webhook and cfg.get("推送图片", True):
        try:
            r = send_image(webhook, png_path, cfg.get("图片质量", 82))
            results.append("图片:%s%s" % (
                r.get("errmsg") or r.get("errcode"),
                ("(共%s)" % r["分卷"]) if r.get("分卷") else ""))
        except Exception as e:
            results.append("图片失败:%s" % e)
    token = (cfg.get("pushplus_token") or "").strip()
    if token and cfg.get("推送微信", True) and wechat_html:
        try:
            title = "%s · %s" % (SESSION_TITLE.get(data.get("场次"), "A股简报"), data.get("日期", ""))
            r = send_pushplus(token, title[:100], wechat_html)
            results.append("微信:%s(%s)" % (r.get("msg"), r.get("code")))
        except Exception as e:
            results.append("微信失败:%s" % e)
    ok = bool(results) and all("失败" not in x for x in results)
    return ok, " | ".join(results)


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("usage: push.py <webhook_url> <png_path> [文本测试]")
        sys.exit(1)
    wh, png = sys.argv[1], sys.argv[2]
    ok, detail = push(wh, {"场次": "早报", "日期": "test", "星期": "一",
                           "财报": {"预喜": [], "爆雷": []}, "解禁": {"今日": [], "临近": []},
                           "全球市场": [], "要闻": [], "公告": []},
                      png, {"推送文本摘要": len(sys.argv) > 3, "推送图片": True})
    print(ok, detail)
