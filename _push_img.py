# -*- coding: utf-8 -*-
"""
把当日报图上传到公开图仓（GitHub Pages 托管），供微信 ClawBot 点链接看原图。
用法：GH_TOKEN=xxx python _push_img.py [png_path]
仅依赖标准库 + PIL；云端/本地通用。
"""
import os
import sys
import json
import ssl
import base64
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OWNER = os.environ.get("GH_OWNER", "wu-jiangping")
REPO = os.environ.get("IMG_REPO", "astock-daily-img")
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def api(path, method="GET", payload=None, timeout=120):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request("https://api.github.com/%s" % path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "astock-bot")
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        b = r.read().decode("utf-8", "replace")
    return json.loads(b) if b.strip() else {}


def put_file(path, content_bytes, msg):
    """创建或更新文件（自动带 sha）。"""
    sha = None
    try:
        sha = api("repos/%s/%s/contents/%s" % (OWNER, REPO, path)).get("sha")
    except Exception:
        sha = None
    payload = {"message": msg, "content": base64.b64encode(content_bytes).decode("ascii")}
    if sha:
        payload["sha"] = sha
    return api("repos/%s/%s/contents/%s" % (OWNER, REPO, path), "PUT", payload)


PAGE_BASE = "https://wu-jiangping.github.io/astock-daily-img/"
MAX_INDEX_BYTES = 900 * 1024  # GitHub Contents API 单文件约 1MB 上限，留余量


def _reader_on():
    """与 push.py 的 reader_enabled 保持同一口径（本脚本独立运行，不读外部 cfg）。"""
    v = os.environ.get("ASTOCK_READER")
    if v is not None and v.strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        with open(os.path.join(BASE_DIR, "config.json"), encoding="utf-8") as f:
            c = json.load(f)
        if "速览模式" in c:
            return bool(c["速览模式"])
    except Exception:
        pass
    return True


def _load_data(png):
    """由主图文件名定位当天结构化数据（run_report.py 落盘）。"""
    import re
    m = re.search(r'report_(\d{8})_(am|noon|pm)', os.path.basename(png))
    if not m:
        return None
    p = os.path.join(BASE_DIR, "out", "data_%s_%s.json" % (m.group(1), m.group(2)))
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print("结构化数据读取失败:", e)
        return None


def _legacy_index(n, ok_idx, theme, warn, code_of):
    """原「分页长图」页面：阅读器不可用或数据缺失时的兜底。"""
    nav = "".join(
        ("<a href='#p%d' style='display:inline-block;min-width:38px;padding:6px 0;margin:2px 3px;"
         "border-radius:6px;background:%s;color:#fff;text-decoration:none;font-size:13px'>%02d</a>")
        % (i, theme, i) for i in ok_idx)
    head = ("<!doctype html><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>A股日报长图</title>"
            "<style>body{margin:0;background:#f5f6f8;font-family:sans-serif}"
            ".nav{position:sticky;top:0;z-index:9;background:#fff;padding:7px 6px 9px;"
            "text-align:center;box-shadow:0 1px 4px rgba(0,0,0,.1)}"
            ".cap{padding:10px 12px 5px;font-size:14px;color:#455a64;font-weight:bold}</style>"
            "<body><div class='nav'><div style='font-size:13px;color:#5f6d7c;margin-bottom:6px'>"
            "本期共 %d 张 · 点击数字跳转</div>%s</div>"
            "<div style='padding:11px;text-align:center;font-size:14px;color:#5f6d7c'>"
            "A股日报 · 当日全量 · 每张图顶部均有唯一编号</div>") % (n, nav)
    # 只列上传成功的页，避免页面出现裂图；标题用与图上一致的编号
    body = "".join(
        ("<div id='p%d' class='cap'>第 %d / %d 张 · 编号 %s</div>"
         "<img src='latest_%d.jpg' style='width:100%%;display:block;margin-bottom:10px'>")
        % (i, i, n, code_of(i), i) for i in ok_idx)
    return head + warn + body + "</body>"


def build_index_html(png, pages, codes, ok_idx, theme, warn="", img_base=PAGE_BASE):
    """生成在线页：优先可筛选阅读器；异常时退回原多图页面。

    无论走哪条分支，页面源码里都必须出现本场编号 <YYYYMMDD>-<AM|MD|PM>-，
    workflow 的补推/巡查 gate 靠它判断「本场是否已推」，丢了就会重复推送。
    """
    import re
    m = re.search(r'report_(\d{8})_(am|noon|pm)', os.path.basename(png))
    se_map = {"am": "AM", "noon": "MD", "pm": "PM"}
    se = se_map.get(m.group(2), "") if m else ""
    day = m.group(1) if m else ""
    n = len(pages)

    def code_of(i):
        if i <= len(codes) and codes[i - 1]:
            return codes[i - 1]
        if day and se:
            return "%s-%s-%02d" % (day, se, i)
        return "%02d" % i

    legacy = _legacy_index(n, ok_idx, theme, warn, code_of)
    marker = ""
    if day and se:
        marker = ("\n<!-- 本场编号 %s-%s-01 起共 %d 张；供补推幂等判断，请勿删除 -->"
                  % (day, se, n))

    data = _load_data(png)
    if not data:
        print("未找到结构化数据，在线页保持原多图模式")
        return legacy + marker
    try:
        import reader
        if not _reader_on():
            print("速览模式已关闭，在线页保持原多图模式")
            return legacy + marker
        # 编号与文件名严格按上传成功的页对齐，避免归档区裂图
        ok_codes = [code_of(i) for i in ok_idx]
        ok_files = ["latest_%d.jpg" % i for i in ok_idx]
        html = reader.build_reader_html(data, img_base=img_base, codes=ok_codes,
                                        img_files=ok_files, url=img_base)
        if warn:
            html = html.replace("</body>", warn + "</body>", 1)
        if len(html.encode("utf-8")) > MAX_INDEX_BYTES:
            print("阅读器页面 %.0f KB 超出上传上限，退回原多图模式"
                  % (len(html.encode("utf-8")) / 1024))
            return legacy + marker
        return html + marker
    except Exception as e:
        print("阅读器生成失败，退回原多图页面:", e)
        return legacy + marker


def main():
    if not os.environ.get("GH_TOKEN"):
        print("缺少 GH_TOKEN，跳过图片上传")
        return 1
    png = sys.argv[1] if len(sys.argv) > 1 else None
    if not png or not os.path.exists(png):
        import glob
        cands = sorted(glob.glob(os.path.join(BASE_DIR, "out", "report_*.png")))
        if not cands:
            print("未找到报告 PNG")
            return 1
        # 云端 workflow 不传参数：必须选带分页清单的「主图」。
        # 按文件名排序会挑到 _p9.png 这类尾页，导致只上传一张、其余全看不到。
        mains = [p for p in cands if os.path.exists(p + ".pages.json")]
        png = sorted(mains)[-1] if mains else max(cands, key=os.path.getmtime)
        print("自动选中主图:", os.path.basename(png))

    # 渲染阶段已按内容行边界分好页：这里逐页上传原图，不缩放、不二次切分。
    import io
    from PIL import Image

    # 自包含读取分页清单：即使 push.py 未同步到新版也不会中断上传
    meta_path = png + ".pages.json"
    pages = [png]
    codes = []
    if os.path.exists(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
            got = [p for p in (meta.get("pages") or []) if os.path.exists(p)]
            if got:
                pages = got
            codes = meta.get("codes") or []
        except Exception as e:
            print("分页清单读取失败，退化为单图:", e)
    n = len(pages)

    # 与图片顶部横幅完全一致的唯一编号；清单缺失时按主图文件名兜底
    import re
    m = re.search(r'report_(\d{8})_(am|noon|pm)', os.path.basename(png))
    se_map = {"am": "AM", "noon": "MD", "pm": "PM"}
    se = se_map.get(m.group(2), "") if m else ""
    theme = {"AM": "#b71c1c", "MD": "#e65100", "PM": "#1a237e"}.get(se, "#37474f")

    first = None
    first_ok = False
    ok_idx = []
    for i, p in enumerate(pages, 1):
        im = Image.open(p).convert("RGB")
        b = io.BytesIO()
        im.save(b, "JPEG", quality=82, optimize=True)
        data = b.getvalue()
        if first is None:
            first = data
        ok = False
        for attempt in (1, 2):
            try:
                r = put_file("latest_%d.jpg" % i, data,
                             "update page %d of %s" % (i, os.path.basename(png)))
                ok = bool(r.get("content"))
                if ok:
                    break
            except Exception as e:
                print("  第 %d 页第 %d 次上传失败: %s" % (i, attempt, e))
        if ok:
            ok_idx.append(i)
            if i == 1:
                first_ok = True
        print("  latest_%d.jpg %.0f KB (%s) -> %s" % (
            i, len(data) / 1024, "%dx%d" % im.size, "ok" if ok else "FAILED"))
    if not ok_idx:
        print("全部图片上传失败")
        return 1
    # 旧链接 latest.jpg 仍指向第一张，避免历史消息里的链接失效
    if first_ok:
        r0 = put_file("latest.jpg", first, "update latest")
        print("latest.jpg ->", "ok" if r0.get("content") else r0)
    else:
        print("第 1 页上传失败，latest.jpg 保持上一期，避免指向错误内容")

    warn = ""
    if len(ok_idx) < n:
        warn = ("<div style='padding:9px 12px;background:#fff3e0;color:#a85b00;font-size:13px'>"
                "本次有 %d 张原图未上传成功；上方速览与全量明细完整，不受影响，无需跳转其它应用</div>"
                ) % (n - len(ok_idx))
    page = build_index_html(png, pages, codes, ok_idx, theme, warn=warn)
    print("在线页: %s · %.0f KB" % (
        "速览阅读器" if "const D =" in page else "原多图页面",
        len(page.encode("utf-8")) / 1024))
    r2 = put_file("index.html", page.encode("utf-8"), "update index")
    print("index.html ->", "ok" if r2.get("content") else r2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
