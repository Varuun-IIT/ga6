"""Load the live chart in headless Chromium and dump everything an analyst needs:
rendered DOM, page text, screenshots, every network response, chart-library data
objects, and all tooltip text seen while sweeping the mouse over the chart.
Usage: python harvest.py <url> <outdir>"""
import json, os, re, sys, time
from playwright.sync_api import sync_playwright

TIME_BUDGET = 240  # seconds for the whole harvest

LIB_DUMP = r"""() => {
  const out = {};
  const safe = (v) => { try { return JSON.parse(JSON.stringify(v, (k, x) => (x instanceof HTMLElement ? undefined : x))); } catch (e) { return String(e); } };
  try { if (window.Chart) out.chartjs = Object.values(Chart.instances || {}).map(c => safe({type: c.config.type, data: c.data, options: c.options && {plugins: c.options.plugins, scales: c.options.scales}})); } catch (e) {}
  try { if (window.echarts) out.echarts = [...document.querySelectorAll('*')].map(el => echarts.getInstanceByDom(el)).filter(Boolean).map(i => safe(i.getOption())); } catch (e) {}
  try { if (window.Highcharts) out.highcharts = Highcharts.charts.filter(Boolean).map(c => c.series.map(s => ({name: s.name, data: s.data.map(p => ({x: p.x, y: p.y, name: p.name, category: p.category}))}))); } catch (e) {}
  try { out.plotly = [...document.querySelectorAll('.js-plotly-plot')].map(g => safe(g.data)); } catch (e) {}
  try { if (window.vegaEmbed || window.VEGA_DEBUG) out.vega = safe(window.VEGA_DEBUG); } catch (e) {}
  try { out.d3_bound = [...document.querySelectorAll('svg *')].filter(e => e.__data__ !== undefined).slice(0, 5000).map(e => safe(e.__data__)); } catch (e) {}
  const std = new Set(Object.getOwnPropertyNames(document.createElement('iframe').contentWindow || {}));
  out.globals = {};
  for (const k of Object.getOwnPropertyNames(window)) {
    if (std.has(k) || /^(webkit|on)/.test(k)) continue;
    try { const v = window[k]; if (typeof v !== 'function' && v && typeof v === 'object' && !(v instanceof Node)) out.globals[k] = safe(v); else if (typeof v !== 'function') out.globals[k] = v; } catch (e) {}
  }
  return out;
}"""

VISIBLE_TEXT = r"""() => {
  const t = [];
  for (const el of document.querySelectorAll('body *')) {
    if (el.children.length && !(el.tagName === 'text' || el.tagName === 'tspan')) { /* leaf-ish only */
      if ([...el.childNodes].every(n => n.nodeType !== 3 || !n.textContent.trim())) continue; }
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || +s.opacity === 0) continue;
    const r = el.getBoundingClientRect(); if (!r.width && !r.height) continue;
    const txt = (el.innerText || el.textContent || '').trim(); if (txt && txt.length < 400) t.push(txt);
  }
  return t;
}"""


def main(url, out):
    t0 = time.time()
    os.makedirs(os.path.join(out, "net"), exist_ok=True)
    tips, order = {}, []
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1600, "height": 1100}, device_scale_factor=1)
        n = [0]

        def on_resp(r):
            try:
                body = r.body()
                n[0] += 1
                name = re.sub(r"[^\w.-]", "_", r.url.split("?")[0].rstrip("/").split("/")[-1])[:60] or "root"
                with open(os.path.join(out, "net", f"{n[0]:03d}_{name}"), "wb") as f:
                    f.write(body)
                with open(os.path.join(out, "net", "index.txt"), "a", encoding="utf-8") as f:
                    f.write(f"{n[0]:03d} {r.status} {r.request.method} {r.headers.get('content-type','')} {r.url.split('?')[0]}\n")
            except Exception:
                pass

        page.on("response", on_resp)
        page.on("console", lambda m: open(os.path.join(out, "console.txt"), "a", encoding="utf-8").write(m.text + "\n"))
        page.goto(url, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(2500)
        open(os.path.join(out, "rendered.html"), "w", encoding="utf-8").write(page.content())
        open(os.path.join(out, "page_text.txt"), "w", encoding="utf-8").write(page.inner_text("body"))
        page.screenshot(path=os.path.join(out, "screenshot_full.png"), full_page=True)
        try:
            libs = page.evaluate(LIB_DUMP)
            json.dump(libs, open(os.path.join(out, "chart_objects.json"), "w", encoding="utf-8"), indent=1, default=str)
        except Exception as e:
            open(os.path.join(out, "chart_objects.json"), "w").write(json.dumps({"error": str(e)}))

        base = set(page.evaluate(VISIBLE_TEXT))

        def record(x, y):
            for s in page.evaluate(VISIBLE_TEXT):
                if s not in base and s not in tips:
                    tips[s] = (round(x), round(y)); order.append(s)

        # 1) hover every SVG mark (rect/circle/path/line) at its centre
        try:
            marks = page.evaluate("""() => [...document.querySelectorAll('svg rect, svg circle, svg path, svg ellipse, svg polygon, [class*=bar], [class*=point], [class*=dot]')]
              .map(e => e.getBoundingClientRect()).filter(r => r.width > 0 && r.height > 0 && r.width < 400)
              .map(r => [r.x + r.width / 2, r.y + r.height / 2])""")
            for x, y in marks[:3000]:
                if time.time() - t0 > TIME_BUDGET * 0.45: break
                page.mouse.move(x, y); record(x, y)
        except Exception as e:
            print("svg sweep error", e)
        # 2) raster sweep over each canvas/svg/chart container
        boxes = page.evaluate("""() => [...document.querySelectorAll('canvas, svg, [class*=chart], [id*=chart]')]
            .map(e => e.getBoundingClientRect()).filter(r => r.width > 100 && r.height > 60)
            .map(r => [r.x + window.scrollX, r.y + window.scrollY, r.width, r.height])""")
        boxes = sorted({tuple(round(v) for v in bx) for bx in boxes}, key=lambda bx: -bx[2] * bx[3])[:3]
        for bx, by, bw, bh in boxes:
            page.evaluate(f"window.scrollTo(0, {max(0, by - 50)})")
            sy = page.evaluate("window.scrollY")
            for fy in (0.5, 0.75, 0.9, 0.3, 0.15, 0.97):
                y = by - sy + bh * fy
                x = bx + 1
                while x < bx + bw and time.time() - t0 < TIME_BUDGET:
                    page.mouse.move(x, y); record(x, y + sy); x += 2
            page.screenshot(path=os.path.join(out, f"screenshot_chart_{int(bx)}_{int(by)}.png"),
                            clip={"x": bx, "y": by, "width": min(bw, 1600), "height": min(bh, 1100)} if by + bh < 20000 else None)
        b.close()
    with open(os.path.join(out, "tooltips.txt"), "w", encoding="utf-8") as f:
        f.write("# texts that appeared while hovering (first x,y where seen), in order\n")
        for s in order:
            f.write(f"[{tips[s][0]},{tips[s][1]}] {s!r}\n")
    print(f"harvest done in {time.time()-t0:.0f}s: {len(order)} hover texts, {n[0]} responses")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
