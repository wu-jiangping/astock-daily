// 用 playwright-core 驱动本地 Chromium，把 HTML 渲染成「一组」分页 PNG。
// 用法: node shot.js <html绝对路径> <第一页png输出绝对路径> [图片宽度px]
//
// 全量要闻后单张长图会有数万像素高，浏览器与微信都吃不消。
// 这里保持完整版式，按 data-keep 内容行的边界把长图切成多张，
// 每张都是原尺寸、原画质，且绝不会把某一条内容拦腰截断。
const { chromium } = require("playwright-core");
const path = require("path");
const fs = require("fs");

const CHROME = (process.env.CHROME_PATH || "").trim() ||
  ["C:/Users/吴江平/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe"]
    .find((p) => fs.existsSync(p)) || undefined;

// 每页目标高度（CSS px）；实际高度会微调到最近的内容行边界
const PAGE_H = parseInt(process.env.PAGE_H_CSS || "4400", 10);

(async () => {
  const htmlPath = process.argv[2];
  const outPath = process.argv[3];
  const width = parseInt(process.argv[4] || "900", 10);
  if (!htmlPath || !outPath) {
    console.error("usage: node shot.js <html> <png> [width]");
    process.exit(2);
  }
  if (!fs.existsSync(htmlPath)) {
    console.error("html not found: " + htmlPath);
    process.exit(3);
  }

  const browser = await chromium.launch({
    executablePath: CHROME,
    args: ["--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--disable-dev-shm-usage"],
  });
  // 视口固定为一页高度：整页 DOM 可以很高，但合成纹理不会超浏览器上限
  const page = await browser.newPage({
    viewport: { width: width, height: PAGE_H },
    deviceScaleFactor: 1.5,
  });
  await page.goto("file:///" + htmlPath.replace(/\\/g, "/"), {
    waitUntil: "networkidle",
    timeout: 30000,
  });
  await page.waitForTimeout(600);

  const info = await page.evaluate(() => {
    const dpr = window.devicePixelRatio || 1;
    const rows = Array.from(document.querySelectorAll("[data-keep]")).map((e) => {
      const r = e.getBoundingClientRect();
      return {
        top: Math.floor(r.top),
        bottom: Math.ceil(r.bottom),
        cls: String(e.className || "").split(" ")[0],
      };
    });
    const bottoms = rows
      .map((r) => r.bottom)
      .filter((v) => v > 0)
      .sort((a, b) => a - b);
    const brand = document.querySelector(".top-brand");
    const br = brand ? brand.getBoundingClientRect() : null;
    let max = 0;
    for (const k of Array.from(document.body.children)) {
      const r = k.getBoundingClientRect();
      if (r.bottom > max) max = r.bottom;
    }
    return {
      dpr: dpr,
      rows: rows,
      bottoms: bottoms,
      total: Math.ceil(max + 8),
      brand: br ? { y: Math.floor(br.top), h: Math.ceil(br.height) } : null,
    };
  });

  // 底部补一段空白，保证最后一页也能精确滚动到它的起始位置
  await page.evaluate((extra) => {
    const s = document.createElement("div");
    s.style.cssText = "height:" + extra + "px;background:#f5f7fa;";
    document.body.appendChild(s);
  }, PAGE_H + 200);

  // 按行边界算切点。
  // 关键：候选位置必须通过 safeAt 校验——不能有任何一条内容行横跨该位置。
  // 早期用「行底 + 4px」做切点，但相邻行间距可能小于 4px（甚至行块轻微重叠），
  // 会把下一条切掉一半；这里改为逐个校验，宁可页面略长也绝不切内容。
  // 相邻行因时间轴连线/边框会有 1px 左右的轻微重叠：容差内视为「没被切断」，
  // 否则严格判定会找不到任何安全切点，把整页并成一张（超出浏览器视口反而丢内容）。
  const TOL = 4;
  const cand = Array.from(new Set(info.rows.map((r) => r.bottom + 1)))
    .sort((a, b) => a - b);
  const safeAt = (c) => c >= info.total ||
    !info.rows.some((r) => r.top < c - TOL && r.bottom > c + TOL);
  const cuts = [];
  let start = 0;
  while (start < info.total) {
    const target = Math.min(info.total, start + PAGE_H);
    let cut = target;
    // 优先取本页内最后一条完整结束的内容行之后
    for (let i = cand.length - 1; i >= 0; i--) {
      const c = cand[i];
      if (c > start + 1 && c <= target && safeAt(c)) {
        cut = c;
        break;
      }
    }
    if (!safeAt(cut)) {
      // 兜底只往前找，绝不让单页高度超过 viewport（超出会被浏览器静默截断）
      for (let i = cand.length - 1; i >= 0; i--) {
        const c = cand[i];
        if (c > start + 1 && c < cut && safeAt(c)) {
          cut = c;
          break;
        }
      }
    }
    cut = Math.min(cut, start + PAGE_H);
    // 剩余内容能装进一页就收尾，避免出现很矮的尾页；但绝不把页高撑过 viewport
    if (info.total - start <= PAGE_H) cut = info.total;
    if (cut <= start) cut = Math.min(info.total, start + PAGE_H);
    cuts.push([start, cut]);
    start = cut;
  }

  // 覆盖自检：每一条内容行都必须完整落在某一页，不能跨页、不能被漏掉
  let complete = 0;
  let splitRows = 0;
  let outside = 0;
  const counts = {};
  for (const r of info.rows) {
    counts[r.cls] = (counts[r.cls] || 0) + 1;
    const covered = cuts.some(([a, b]) => r.top >= a - TOL && r.bottom <= b + TOL);
    if (covered) {
      complete++;
    } else if (cuts.some(([a, b]) => r.top < b - TOL && r.bottom > a + TOL)) {
      splitRows++;
    } else {
      outside++;
    }
  }
  console.log("  coverage: rows=%d complete=%d split=%d outside=%d | nrow=%d arow=%d",
    info.rows.length, complete, splitRows, outside, counts.nrow || 0, counts.arow || 0);
  if (splitRows || outside) {
    console.error("  WARN: 有内容行未完整落在某一页，请检查切点");
  }

  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  const files = [];
  for (let i = 0; i < cuts.length; i++) {
    const y0 = cuts[i][0];
    const h = Math.max(1, cuts[i][1] - y0);
    const p = i === 0
      ? outPath
      : outPath.replace(/\.png$/i, "") + "_p" + (i + 1) + ".png";
    // 滚到本页顶部后按视口坐标截取，避免 clip 落在截图区域之外
    await page.evaluate((y) => window.scrollTo(0, y), y0);
    await page.waitForTimeout(80);
    const actual = await page.evaluate(() => window.scrollY || 0);
    const clipY = Math.max(0, y0 - actual);
    await page.screenshot({
      path: p,
      clip: { x: 0, y: clipY, width: width, height: h },
      animations: "disabled",
    });
    files.push(path.resolve(p));
    console.log("  page %d/%d  y=%d..%d  -> %s", i + 1, cuts.length, y0, y0 + h, path.basename(p));
  }
  fs.writeFileSync(outPath + ".pages.json", JSON.stringify({
    pages: files,
    scale: info.dpr,
    brand_y: info.brand ? info.brand.y : 0,
    brand_h: info.brand ? info.brand.h : 0,
    cuts: cuts,
    total: cuts.length,
    rows: info.rows,
    coverage: {
      rows: info.rows.length,
      complete: complete,
      split: splitRows,
      outside: outside,
      counts: counts,
    },
  }, null, 2), "utf-8");
  await browser.close();
  console.log("OK " + files.length + " pages -> " + outPath);
})().catch((e) => {
  console.error("FAIL " + (e && e.message ? e.message : e));
  process.exit(1);
});
