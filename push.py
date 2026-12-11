# -*- coding: utf-8 -*-
"""
企业微信群机器人推送。
- 文本：默认纯文字速览（微信「企业会话」只支持 text，markdown 会显示「暂不支持此消息类型」）；可切回 markdown
- 图片：PNG 先转 JPG（白色背景、控制在 1.9MB 内）再 base64 发送
仅依赖标准库 + PIL。
"""
import os
import json
import base64
import hashlib
import ssl
import io
import time
import threading
import urllib.request

from PIL import Image

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

MAX_IMG_BYTES = 1900 * 1024  # 企业微信图片消息上限约 2MB，留余量

# 企业微信群机器人限流 20 条/分钟。每张图前加一条编号短文字后消息数翻倍，
# 若不限速，后半批图片会被限流拒收（表面成功、实际丢内容）。
# 3.3s 间隔 ≈ 18 条/分钟，留安全余量；可用环境变量覆盖（本地验证设 0）。
WEC_MIN_SEND_GAP = float(os.environ.get("ASTOCK_SEND_GAP", "3.3"))
_SEND_LOCK = threading.Lock()
_LAST_SEND = [0.0]


def _post(url, payload, timeout=25):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json; charset=utf-8",
                                          "User-Agent": "AStockDaily/1.0"})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _throttled_post(url, payload, timeout=25):
    """全进程串行限速发送，保证任何 60 秒窗口内不超过 20 条。"""
    with _SEND_LOCK:
        wait = WEC_MIN_SEND_GAP - (time.time() - _LAST_SEND[0])
        if wait > 0:
            time.sleep(wait)
        try:
            return _post(url, payload, timeout)
        finally:
            _LAST_SEND[0] = time.time()


def _is_freq_limit(r):
    try:
        return (r.get("errcode") in (45009, 45033) or
                any(k in str(r.get("errmsg") or "").lower()
                    for k in ("freq", "limit", "too fast")))
    except Exception:
        return False


def _send_with_retry(url, payload, timeout=25):
    """万一仍撞上限流，退避后重试一次；不重试其它错误。"""
    r = _throttled_post(url, payload, timeout)
    if _is_freq_limit(r):
        time.sleep(WEC_MIN_SEND_GAP * 6)
        r = _throttled_post(url, payload, timeout)
    return r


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
    """发送 markdown 文本（并入全局限速，与后续编号文字/图片共用配额）。"""
    payload = {"msgtype": "markdown", "markdown": {"content": content}}
    return _throttled_post(webhook, payload)


def send_plain_text(webhook, content):
    """发送纯文本 text 消息：微信「企业会话」能直接显示，不需要跳企业微信。"""
    payload = {"msgtype": "text", "text": {"content": content}}
    return _throttled_post(webhook, payload)


# 唯一编号格式：<YYYYMMDD>-<AM|MD|PM>-<NN>，由 render.py 写进 pages.json
_CODE_SESSION = {"AM": "A股早报", "MD": "A股午报", "PM": "A股晚报"}


def page_codes(png_path):
    """读取每张分页图的唯一编号；云端 render.py 未同步时返回空列表。"""
    try:
        with open(png_path + ".pages.json", encoding="utf-8") as f:
            codes = json.load(f).get("codes") or []
        return codes if codes and len(codes) == len(set(codes)) else []
    except Exception:
        return []


def page_caption(i, total, code=""):
    """每张图前的短文字：序号 + 日期场次 + 唯一编号，聊天列表里也能定位。"""
    head = "**第 %d / %d 张**" % (i, total)
    p = (code or "").split("-")
    if len(p) == 3 and len(p[0]) == 8 and p[0].isdigit() and p[1] in _CODE_SESSION:
        date = "%s-%s-%s" % (p[0][:4], p[0][4:6], p[0][6:])
        return "%s · %s %s · 编号 %s" % (
            head, _CODE_SESSION[p[1]], date, code)
    return "%s · 共 %d 张，按顺序浏览" % (head, total)


PUSHPLUS_URL = "https://www.pushplus.plus/send"


def send_pushplus(token, title, content, template="html", channel="wechat"):
    """通过 PushPlus 推送到个人微信（需实名认证）。"""
    payload = {"token": token, "title": title, "content": content,
               "template": template, "channel": channel}
    return _post(PUSHPLUS_URL, payload)


def send_image(webhook, png_path, quality=82, caption=True):
    """分页图逐张送达，每张前先发一条编号短文字，方便聊天列表定位。

    编号文字使消息数翻倍，故文字与图片统一走限速；任一单条失败都不中断，
    避免后面的要闻/公告整批看不到。
    """
    parts = png_to_jpg_parts(png_path, quality)
    total = len(parts)
    with_caption = bool(caption and total > 1)
    codes = page_codes(png_path) if with_caption else []
    last = {}
    failed = []
    cap_failed = []
    cap_ok = 0
    for i, data in enumerate(parts, 1):
        if with_caption:
            code = codes[i - 1] if i <= len(codes) else ""
            # 编号短文字也用 text：微信「企业会话」不渲染 markdown
            cap = {"msgtype": "text",
                   "text": {"content": page_caption(i, total, code).replace("**", "")}}
            try:
                r = _send_with_retry(webhook, cap)
                if r.get("errcode") in (0, None):
                    cap_ok += 1
                else:
                    cap_failed.append("%d:%s" % (i, r.get("errmsg")))
            except Exception as e:
                cap_failed.append("%d:%s" % (i, e))
        b64 = base64.b64encode(data).decode("ascii")
        md5 = hashlib.md5(data).hexdigest()
        payload = {"msgtype": "image", "image": {"base64": b64, "md5": md5}}
        try:
            last = _send_with_retry(webhook, payload)
            if last.get("errcode") not in (0, None):
                failed.append("%d:%s" % (i, last.get("errmsg")))
        except Exception as e:
            failed.append("%d:%s" % (i, e))
    if total > 1:
        last["分卷"] = "%d张" % total
    if with_caption:
        last["编号文字"] = "%d条" % cap_ok
    if cap_failed:
        last["编号文字失败"] = ",".join(cap_failed)
    if failed:
        last["失败页"] = ",".join(failed)
        last["errmsg"] = "部分图片发送失败: " + last["失败页"]
    return last


def _clip_text(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[:n - 1] + "…"


def reader_enabled(cfg):
    """速览模式开关（默认开启）。

    一键切回原样：config.json 加 "速览模式": false，或设环境变量 ASTOCK_READER=0。
    云端 config.json 里没有这个键时按开启处理，不需要改配置文件。
    """
    v = os.environ.get("ASTOCK_READER")
    if v is not None and v.strip().lower() in ("0", "false", "no", "off"):
        return False
    if "速览模式" in (cfg or {}):
        return bool(cfg["速览模式"])
    return True


def _reader():
    """reader.py 未同步到云端时返回 None，自动退回原模式，绝不中断推送。"""
    try:
        import reader
        return reader
    except Exception:
        return None


WEC_TEXT_MAX = 1900  # 企业微信 text.content 上限 2048 字节，留余量


def plain_text_enabled(cfg=None):
    """默认发纯文本；设 WEC_MARKDOWN=1 或 cfg「企微消息类型」=markdown 可切回原样。"""
    v = os.environ.get("WEC_MARKDOWN")
    if v is not None and v.strip().lower() in ("1", "true", "yes", "on"):
        return False
    if str((cfg or {}).get("企微消息类型", "")).strip().lower() == "markdown":
        return False
    return True


def build_plain_summary(data, url="", cfg=None):
    """企业微信 text 专用速览：一条 <=1900 字节纯文字，微信「企业会话」直接可读。

    markdown / 图文卡片在微信端会变成「暂不支持此消息类型，点击前往企业微信查看」，
    所以这条不含任何富文本标记；完整必看与逐条解读由 ClawBot 那条和在线页承载。
    """
    r = _reader()
    if r and reader_enabled(cfg):
        try:
            items = r.normalize(data)
            st = r.stats(data, items)
            top, n_top = r.must_read(items, 30)
            head = [
                "A股%s · %s 星期%s" % (data.get("场次", "早报"),
                                    data.get("日期", ""), data.get("星期", "")),
                "【一眼看懂】" + r._overview(st),
                "全量 %d 条 · 中性 %d 条已折叠" % (st["total"], st["neutral"]),
                "————————————",
            ]
            tail = ["————————————",
                    "本条为纯文字，微信里直接可读，无需跳转企业微信。"]
            if url:
                tail.append("全量逐条解读（可选）：" + url)
            tail.append("解读为程序化规则判断，不构成投资建议")
            # 板块统计行（含新增的股权登记日）无条件保留：先把它计入预算，
            # 让正文为它让路，避免极端情况下顶过企微 2048 字节上限落到兜底分支。
            board_line = "【板块】" + " · ".join(
                "%s %d" % (k, v) for k, v in st["by_g"].items())
            used = [len("\n".join(head + [board_line] + tail).encode("utf-8")) + 160]
            body = []

            def add(line):
                cost = len(line.encode("utf-8")) + 1
                if used[0] + cost > WEC_TEXT_MAX:
                    return False
                body.append(line)
                used[0] += cost
                return True

            if top:
                add("【今日必看】共 %d 条" % n_top)
            shown = 0
            for i, x in enumerate(top, 1):
                nm = (x["n"] + " ") if x["n"] else ""
                if not add("%2d [%s] %s%s" % (
                        i, x["tag"], nm, r._clip(x["title"], 42))):
                    break
                shown += 1
            if shown < n_top:
                body.append("（其余 %d 条见微信 ClawBot 速览 / 在线完整版）" % (n_top - shown))
            body.append(board_line)
            txt = "\n".join(head + body + tail)
            if len(txt.encode("utf-8")) <= 2048:
                return txt
        except Exception:
            pass
    # 兜底：旧 markdown 概要洗成纯文字，硬截时保留免责声明
    import re
    try:
        md = build_summary(data, url=url, cfg=cfg)
    except Exception:
        md = "A股%s · %s\n全量明细见在线版" % (
            data.get("场次", ""), data.get("日期", ""))
    plain = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 \2", md)
    plain = plain.replace("**", "").replace("`", "").replace("> ", "")
    note = "\n解读为程序化规则判断，不构成投资建议"
    return (plain.encode("utf-8")[:WEC_TEXT_MAX - len(note.encode("utf-8"))]
            .decode("utf-8", errors="ignore") + note)


def build_summary(data, url="", cfg=None):
    """速览模式：一条 30 秒读完的 markdown；关闭时仍返回原分区概要。"""
    r = _reader()
    if r and reader_enabled(cfg):
        try:
            # 企业微信 markdown 上限 4096 字节；条目多时逐级减少「必看」条数
            for limit in (12, 9, 6, 3):
                md = r.build_brief_md(data, url, limit=limit)
                if len(md.encode("utf-8")) <= 3800:
                    return md
            return md
        except Exception:
            pass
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
    """完整推送：企业微信文本+图片，可选 PushPlus 推个人微信。返回 (ok, detail)。

    速览模式下企业微信只发 1 条速览；分页长图照常生成、照常上传，
    只是移到在线阅读器底部的「原图模式」归档区，不再逐张刷屏。
    """
    cfg = cfg or {}
    brief = reader_enabled(cfg) and bool(_reader())
    url = (cfg.get("图片外链") or "").strip()
    # 微信/企业会话会按 URL 缓存网页。固定地址会让下一场消息点开时命中上一场缓存，
    # 出现「发的是早报、点开还是昨天晚报」。加时间戳强制每场拉新页（与 ClawBot 一致）。
    if url:
        _sep = "&" if "?" in url else "?"
        url = "%s%s_v=%s" % (url, _sep, time.strftime("%Y%m%d%H%M"))
    results = []
    if webhook and cfg.get("推送文本摘要", True):
        try:
            if plain_text_enabled(cfg):
                # 微信「企业会话」只渲染 text；markdown 会变成「暂不支持此消息类型」
                content = build_plain_summary(data, url=url, cfg=cfg)
                r = send_plain_text(webhook, content)
                kind = "纯文本"
            else:
                content = build_summary(data, url=url, cfg=cfg)
                r = send_text(webhook, content)
                kind = "markdown"
            results.append("文本(%s):%s" % (kind, r.get("errmsg") or r.get("errcode")))
        except Exception as e:
            results.append("文本失败:%s" % e)
    # 原模式仍按 cfg 逐张发图；速览模式想保留刷图可显式设「速览模式仍发图」
    send_imgs = bool(cfg.get("速览模式仍发图", False)) if brief else cfg.get("推送图片", True)
    if webhook and send_imgs:
        try:
            r = send_image(webhook, png_path, cfg.get("图片质量", 82),
                           caption=cfg.get("图片编号文字", True))
            results.append("图片:%s%s%s" % (
                r.get("errmsg") or r.get("errcode"),
                ("(共%s)" % r["分卷"]) if r.get("分卷") else "",
                ("(编号文字%s)" % r["编号文字"]) if r.get("编号文字") else ""))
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
    detail = " | ".join(results)
    return ok, ("[速览模式] " if brief else "") + detail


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
