import os, io, html, requests
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

W, H = 800, 480
TOKEN = os.environ["NOTION_TOKEN"]
PAGE_ID = os.environ["NOTION_PAGE_ID"]
HEAD = {"Authorization": f"Bearer {TOKEN}", "Notion-Version": "2022-06-28"}

def fetch_blocks(block_id):
    out, cursor = [], None
    while True:
        params = {"page_size": 100}
        if cursor: params["start_cursor"] = cursor
        r = requests.get(f"https://api.notion.com/v1/blocks/{block_id}/children",
                         headers=HEAD, params=params, timeout=30)
        r.raise_for_status()
        j = r.json()
        out += j["results"]
        if not j.get("has_more"): return out
        cursor = j["next_cursor"]

def rich(rt):
    s = ""
    for t in rt:
        txt = html.escape(t["plain_text"])
        a = t["annotations"]
        if a["bold"]: txt = f"<b>{txt}</b>"
        if a["italic"]: txt = f"<i>{txt}</i>"
        if a["color"].startswith("red"): txt = f'<span class="red">{txt}</span>'
        s += txt
    return s
MAX_ROWS = 8          # rows that fit on 480px; raise/lower to taste
MAX_COLS = 4          # columns beyond this are dropped
HIDE_COLS = set()     # e.g. {"Notes", "Created"}: property names to skip

def prop_text(p):
    t = p["type"]; v = p[t]
    if t in ("title", "rich_text"):
        return html.escape("".join(x["plain_text"] for x in v))
    if t in ("select", "status"):
        if not v: return ""
        name = html.escape(v["name"])
        return f'<span class="red">{name}</span>' if v.get("color") == "red" else name
    if t == "multi_select":
        return html.escape(", ".join(o["name"] for o in v))
    if t == "number":
        return "" if v is None else str(v)
    if t == "checkbox":
        return "☑" if v else "☐"
    if t == "date":
        if not v: return ""
        s = v["start"][:10]
        return s + (" → " + v["end"][:10] if v.get("end") else "")
    if t == "people":
        return html.escape(", ".join(x.get("name") or "?" for x in v))
    if t in ("url", "email", "phone_number"):
        return html.escape(v or "")
    if t in ("created_time", "last_edited_time"):
        return v[:10]
    if t == "relation":
        return f"{len(v)} linked" if v else ""
    if t == "formula":
        ft = v["type"]
        return prop_text({"type": ft, ft: v[ft]}) if ft in ("string", "number", "boolean", "date") and ft != "string" and ft != "boolean" else (
            html.escape(v["string"] or "") if ft == "string" else
            ("☑" if v["boolean"] else "☐") if ft == "boolean" else "")
    return ""   # rollup, files, etc. are skipped

def db_html(b):
    title = b["child_database"].get("title", "")
    r = requests.post(f"https://api.notion.com/v1/databases/{b['id']}/query",
                      headers={**HEAD, "Content-Type": "application/json"},
                      json={"page_size": MAX_ROWS}, timeout=30)
    r.raise_for_status()
    rows = r.json()["results"]
    if not rows:
        return f"<h3>{html.escape(title)}</h3><p>(empty)</p>"

    props = rows[0]["properties"]
    cols = [k for k, v in props.items() if v["type"] == "title"]          # title first
    cols += [k for k, v in props.items() if v["type"] != "title" and k not in HIDE_COLS]
    cols = cols[:MAX_COLS]

    out = [f"<h3>{html.escape(title)}</h3><table><tr>"]
    out += [f"<th>{html.escape(c)}</th>" for c in cols]
    out.append("</tr>")
    for row in rows:
        out.append("<tr>" + "".join(
            f"<td>{prop_text(row['properties'][c]) if c in row['properties'] else ''}</td>"
            for c in cols) + "</tr>")
    out.append("</table>")
    return "".join(out)
def block_html(b):
    t = b["type"]; d = b[t]
    if t in ("heading_1", "heading_2", "heading_3"):
        return f"<h{t[-1]}>{rich(d['rich_text'])}</h{t[-1]}>"
    if t == "paragraph":
        return f"<p>{rich(d['rich_text'])}</p>"
    if t == "to_do":
        box = "☑" if d["checked"] else "☐"
        return f"<p>{box} {rich(d['rich_text'])}</p>"
    if t in ("bulleted_list_item", "numbered_list_item"):
        return f"<p>• {rich(d['rich_text'])}</p>"
    if t == "table":
        rows = fetch_blocks(b["id"])
        has_header = d.get("has_column_header", False)
        out = ["<table>"]
        for i, row in enumerate(rows):
            tag = "th" if (has_header and i == 0) else "td"
            cells = "".join(f"<{tag}>{rich(c)}</{tag}>" for c in row["table_row"]["cells"])
            out.append(f"<tr>{cells}</tr>")
        out.append("</table>")
        return "".join(out)
    if t == "child_database":
        return db_html(b)
    return ""

body = "\n".join(block_html(b) for b in fetch_blocks(PAGE_ID))

page = f"""<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;padding:0;width:{W}px;height:{H}px;overflow:hidden;background:#fff;color:#000}}
body{{font-family:'DejaVu Sans',Arial,sans-serif;font-size:22px;line-height:1.3;
     padding:16px;box-sizing:border-box;-webkit-font-smoothing:none}}
h1{{font-size:34px;margin:0 0 8px;border-bottom:3px solid #000}}
h2{{font-size:28px;margin:8px 0}} h3{{font-size:24px;margin:6px 0}}
p{{margin:4px 0}} .red{{color:#f00}}
table{{border-collapse:collapse;width:100%;margin:6px 0;font-size:20px}}
th,td{{border:2px solid #000;padding:3px 6px;text-align:left}}
th{{border-bottom:3px solid #000}}
</style></head><body>{body}</body></html>"""

with sync_playwright() as p:
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
    pg.set_content(page)
    png = pg.screenshot(clip={"x": 0, "y": 0, "width": W, "height": H})
    br.close()

img = np.array(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
r, g, b = img[..., 0], img[..., 1], img[..., 2]
lum = 0.299 * r + 0.587 * g + 0.114 * b

red = (r > 150) & (g < 110) & (b < 110)
black = ~red & (lum < 140)
white = ~red & ~black

os.makedirs("out", exist_ok=True)
for name, mask in (("black", black), ("white", white), ("red", red)):
    data = np.packbits(mask, axis=1).tobytes()   # 1 bit/pixel, MSB first, row-major
    assert len(data) == 48000, len(data)
    open(f"out/{name}.bin", "wb").write(data)

Image.open(io.BytesIO(png)).save("out/preview.png")
print("done")
