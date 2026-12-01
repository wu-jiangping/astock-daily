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
    if os.path.exists(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
            got = [p for p in (meta.get("pages") or []) if os.path.exists(p)]
            if got:
                pages = got
        except Exception as e:
            print("分页清单读取失败，退化为单图:", e)
    n = len(pages)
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
                "本次有 %d 张上传未成功，完整内容请查看企业微信群消息</div>") % (n - len(ok_idx))
    head = ("<!doctype html><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>A股日报长图</title>"
            "<body style='margin:0;background:#f5f6f8;font-family:sans-serif'>"
            "<div style='padding:12px;text-align:center;font-size:14px;color:#5f6d7c'>"
            "A股日报 · 当日全量 · 共 %d 张（按顺序浏览）</div>") % n
    # 只列上传成功的页，避免页面出现裂图
    body = "".join(
        ("<div style='padding:8px 12px 4px;font-size:13px;color:#8795a3'>第 %d / %d 张</div>"
         "<img src='latest_%d.jpg' style='width:100%%;display:block;margin-bottom:10px'>")
        % (i, n, i) for i in ok_idx)
    r2 = put_file("index.html", (head + warn + body + "</body>").encode("utf-8"), "update index")
    print("index.html ->", "ok" if r2.get("content") else r2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
