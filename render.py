import os, io, html, requests
import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

W, H = 800, 480
TOKEN = os.environ["NOTION_TOKEN"]
PAGE_ID = os.environ["NOTION_PAGE_ID"]
HEAD = {"Authorization": f"Bearer {TOKEN}", "Notion-Version": "2022-06-28"}

SHOW_TITLE = True                                      # show the Notion page title at the top
DB_COLS = {"elements": ["Name", "symbol", "Select"]}   # column order per database title
DB_QUERY = {}                                          # optional per-database filter/sorts, keyed by title

esc = html.escape


# ---------- Notion API ----------
def fetch_blocks(block_id):
    out, cursor = [], None
    while True:
        params = {"page_size": 100}
        if cursor:
            params["start_cursor"] = cursor
        r = requests.get(f"https://api.notion.com/v1/blocks/{block_id}/children",
                         headers=HEAD, params=params, timeout=30)
        r.raise_for_status()
        j = r.json()
        out += j["results"]
        if not j.get("has_more"):
            return out
        cursor = j["next_cursor"]


def page_title():
    r = requests.get(f"https://api.notion.com/v1/pages/{PAGE_ID}", headers=HEAD, timeout=30)
    r.raise_for_status()
    for p in r.json()["properties"].values():
        if p["type"] == "title":
            return rich(p["title"])
    return ""


# ---------- HTML builders ----------
def rich(rt):
    s = ""
    for t in rt:
        txt = esc(t["plain_text"]).replace("\n", "<br>")
        a = t["annotations"]
        if a.get("code"):
            txt = f"<code>{txt}</code>"
        if a["bold"]:
            txt = f"<b>{txt}</b>"
        if a["italic"]:
            txt = f"<i>{txt}</i>"
        if a["strikethrough"]:
            txt = f"<s>{txt}</s>"
        if a["underline"] or t.get("href"):
            txt = f"<u>{txt}</u>"
        c = a["color"]
        if c not in ("default", "gray") and not c.endswith("_background"):
            txt = f'<span class="red">{txt}</span>'
        s += txt
    return s


def cb(on):
    return '<span class="cb on">&#10003;</span>' if on else '<span class="cb"></span>'


def prop_html(p):
    t = p["type"]
    v = p[t]
    if t == "title":
        return f'<span class="ttl">{rich(v)}</span>'      # underlined, like the Notion link
    if t == "rich_text":
        return rich(v)
    if t in ("select", "status"):
        return f'<span class="pill">{esc(v["name"])}</span>' if v else ""
    if t == "multi_select":
        return "".join(f'<span class="pill">{esc(o["name"])}</span>' for o in v)
    if t == "number":
        return "" if v is None else esc(str(v))
    if t == "checkbox":
        return cb(v)
    if t == "date":
        if not v:
            return ""
        return esc(v["start"][:10] + (" \u2192 " + v["end"][:10] if v.get("end") else ""))
    if t == "people":
        return esc(", ".join(x.get("name") or "?" for x in v))
    if t in ("url", "email", "phone_number"):
        return esc(v or "")
    if t in ("created_time", "last_edited_time"):
        return esc(v[:10])
    if t == "relation":
        return f"{len(v)} linked" if v else ""
    if t == "formula":
        ft = v["type"]
        x = v[ft]
        if ft == "boolean":
            return cb(x)
        if ft == "date":
            return esc(x["start"][:10]) if x else ""
        return "" if x is None else esc(str(x))
    return ""   # rollup, files, etc. are skipped


def db_html(b):
    title = b["child_database"].get("title", "")
    q = {"page_size": 100, **DB_QUERY.get(title, {})}
    r = requests.post(f"https://api.notion.com/v1/databases/{b['id']}/query",
                      headers={**HEAD, "Content-Type": "application/json"}, json=q, timeout=30)
    r.raise_for_status()
    rows = r.json()["results"]
    head = f"<h4>{esc(title)}</h4>" if title else ""
    if not rows:
        return head + "<p>(empty)</p>"

    props = rows[0]["properties"]
    cols = DB_COLS.get(title) or (
        [k for k, v in props.items() if v["type"] == "title"] +
        [k for k, v in props.items() if v["type"] != "title"])
    cols = [c for c in cols if c in props]
    n = len(cols)
    widths = [40] + [60 / (n - 1)] * (n - 1) if n > 1 else [100]

    out = [head, "<table><colgroup>" +
           "".join(f'<col style="width:{w:.2f}%">' for w in widths) + "</colgroup><tr>"]
    out += [f"<th>{esc(c)}</th>" for c in cols]
    out.append("</tr>")
    for row in rows:
        out.append("<tr>" + "".join(
            f"<td>{prop_html(row['properties'][c])}</td>" for c in cols) + "</tr>")
    out.append("</table>")
    return "".join(out)


def table_html(b):
    d = b["table"]
    col_hdr, row_hdr = d.get("has_column_header"), d.get("has_row_header")
    out = ["<table>"]
    for i, row in enumerate(fetch_blocks(b["id"])):
        cells = []
        for j, c in enumerate(row["table_row"]["cells"]):
            if col_hdr and i == 0:
                cells.append(f"<th>{rich(c)}</th>")
            elif row_hdr and j == 0:
                cells.append(f'<td class="rh">{rich(c)}</td>')
            else:
                cells.append(f"<td>{rich(c)}</td>")
        out.append("<tr>" + "".join(cells) + "</tr>")
    out.append("</table>")
    return "".join(out)


def block_html(b):
    t = b["type"]
    d = b[t]
    if t in ("heading_1", "heading_2", "heading_3"):
        n = t[-1]
        return f"<h{n}>{rich(d['rich_text'])}</h{n}>"
    if t == "paragraph":
        return f"<p>{rich(d['rich_text']) or '&nbsp;'}</p>"
    if t in ("bulleted_list_item", "numbered_list_item"):
        kids = render_blocks(fetch_blocks(b["id"])) if b.get("has_children") else ""
        return f"<li>{rich(d['rich_text'])}{kids}</li>"
    if t == "to_do":
        return f"<p>{cb(d['checked'])}{rich(d['rich_text'])}</p>"
    if t == "quote":
        return f"<blockquote>{rich(d['rich_text'])}</blockquote>"
    if t == "divider":
        return "<hr>"
    if t == "table":
        return table_html(b)
    if t == "child_database":
        return db_html(b)
    return ""


def render_blocks(blocks):
    out, cur = [], None
    for b in blocks:
        want = {"bulleted_list_item": "ul", "numbered_list_item": "ol"}.get(b["type"])
        if cur and cur != want:
            out.append(f"</{cur}>")
            cur = None
        if want and cur != want:
            out.append(f"<{want}>")
            cur = want
        out.append(block_html(b))
    if cur:
        out.append(f"</{cur}>")
    return "\n".join(out)


# ---------- Styling (black / white / red only) ----------
CSS = """
*{box-sizing:border-box}
html,body{margin:0;padding:0;width:800px;height:480px;overflow:hidden;background:#fff;color:#000}
body{font-family:'Liberation Sans',Arial,'DejaVu Sans',sans-serif;font-size:20px;line-height:1.4;padding:14px 18px}

h1,h2,h3,h4{color:#f00;font-weight:700;letter-spacing:-0.01em;line-height:1.2;margin:14px 0 4px}
h1{font-size:30px} h2{font-size:25px} h3{font-size:21px} h4{font-size:18px;margin:10px 0 2px}
.page-title{font-size:36px;margin:0 0 10px}

p{margin:6px 0}
ul,ol{margin:6px 0;padding-left:28px}
li{padding-left:2px}
.red{color:#f00}
u,a{text-decoration:underline}
code{font-family:'DejaVu Sans Mono',monospace;font-size:85%;border:1px solid #000;padding:0 3px}
blockquote{margin:8px 0;padding-left:12px;border-left:4px solid #000}
hr{border:0;border-top:2px solid #000;margin:10px 0}

table{border-collapse:collapse;width:100%;table-layout:fixed;margin:8px 0;font-size:17px}
th,td{border:1px solid #000;padding:3px 8px;height:30px;text-align:left;font-weight:normal;overflow-wrap:anywhere}
th{background:#f00;color:#fff;font-weight:700}
td.rh{font-weight:700}

.ttl{text-decoration:underline}
.pill{display:inline-block;border:1px solid #000;border-radius:4px;padding:0 7px;margin-right:4px;line-height:1.3}
.cb{display:inline-block;width:16px;height:16px;border:2px solid #000;margin-right:8px;vertical-align:-2px;
    text-align:center;line-height:12px;font-size:12px;color:#fff}
.cb.on{background:#f00;border-color:#f00}
"""

title_html = f'<h1 class="page-title">{page_title()}</h1>' if SHOW_TITLE else ""
body = title_html + render_blocks(fetch_blocks(PAGE_ID))
page = f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{body}</body></html>"

# ---------- Screenshot ----------
with sync_playwright() as p:
    br = p.chromium.launch(args=["--disable-lcd-text"])
    pg = br.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
    pg.set_content(page)
    png = pg.screenshot(clip={"x": 0, "y": 0, "width": W, "height": H})
    br.close()

# ---------- Split into three 1-bit planes ----------
img = np.array(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
r, g, b = img[..., 0], img[..., 1], img[..., 2]
lum = 0.299 * r + 0.587 * g + 0.114 * b

# "redness" catches pink anti-aliased edges of red text, which plain thresholds miss
red = (r - (g + b) / 2) > 120
black = ~red & (lum < 128)
white = ~red & ~black

os.makedirs("out", exist_ok=True)
for name, mask in (("black", black), ("white", white), ("red", red)):
    data = np.packbits(mask, axis=1).tobytes()   # 1 bit/pixel, MSB first, row-major
    assert len(data) == 48000, len(data)
    open(f"out/{name}.bin", "wb").write(data)

Image.open(io.BytesIO(png)).save("out/preview.png")
print("done")
