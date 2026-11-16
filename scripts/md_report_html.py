#!/usr/bin/env python3
"""把进度报告 Markdown 转成自包含 HTML（图片内嵌 base64），双击即可看。

用法:
  ai312/bin/python scripts/md_report_html.py \
    submission/2026-11-17/01_进度报告.md \
    -o submission/2026-11-17/01_进度报告.html
"""
import argparse
import base64
import mimetypes
import os
import re

import markdown


def inline_images(html, base_dir):
    def repl(m):
        src = m.group(1)
        if src.startswith(("http://", "https://", "data:")):
            return m.group(0)
        path = os.path.normpath(os.path.join(base_dir, src))
        if not os.path.exists(path):
            return m.group(0)
        mime = mimetypes.guess_type(path)[0] or "image/png"
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        return f'src="data:{mime};base64,{b64}"'
    return re.sub(r'src="([^"]+)"', repl, html)


CSS = """
:root{color-scheme:light}
body{max-width:900px;margin:40px auto;padding:0 20px;font:16px/1.75 -apple-system,"PingFang SC","Hiragino Sans GB",sans-serif;color:#1f2328;background:#fff}
h1{border-bottom:2px solid #d0d7de;padding-bottom:8px}
h2{border-bottom:1px solid #d8dee4;padding-bottom:6px;margin-top:32px}
h3{margin-top:24px}
code{background:#f6f8fa;padding:2px 5px;border-radius:4px;font-size:90%}
pre{background:#f6f8fa;padding:12px;border-radius:8px;overflow:auto}
pre code{background:none;padding:0}
table{border-collapse:collapse;margin:12px 0;width:100%}
th,td{border:1px solid #d0d7de;padding:6px 10px;text-align:left;vertical-align:top}
th{background:#f6f8fa}
img{max-width:100%;border:1px solid #d0d7de;border-radius:8px;margin:8px 0}
blockquote{color:#57606a;border-left:4px solid #d0d7de;margin:0;padding-left:12px}
hr{border:none;border-top:1px solid #d8dee4;margin:28px 0}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("-o", "--out", default="")
    args = ap.parse_args()
    src = args.src
    base = os.path.dirname(os.path.abspath(src))
    text = open(src, encoding="utf-8").read()
    html = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists", "nl2br"])
    html = inline_images(html, base)
    title = os.path.splitext(os.path.basename(src))[0]
    doc = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{CSS}</style></head>
<body>{html}</body></html>"""
    out = args.out or os.path.splitext(src)[0] + ".html"
    open(out, "w", encoding="utf-8").write(doc)
    print("saved", out, f"({os.path.getsize(out)/1024:.0f} KB)")


if __name__ == "__main__":
    main()
