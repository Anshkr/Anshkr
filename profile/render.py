#!/usr/bin/env python3
"""Generates the animated SVG cards for the Anshkr profile README.

    python profile/render.py            # animated cards  -> profile/cards/*.svg
    STATIC=1 python profile/render.py   # final frame only (no animation)

Needs: fonttools, pillow.  Optional env: GITHUB_TOKEN (real data), STATIC=1.
Every card is a self-contained SVG: no JavaScript, only inline CSS keyframes and
SMIL, fonts subset to the exact characters used and embedded as base64 WOFF.
"""
import base64, datetime as dt, io, json, math, os, random, re, sys, urllib.request
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("CARDS_DIR", HERE / "cards"))
STATIC = os.environ.get("STATIC") == "1"
ALWAYS_MOTION = os.environ.get("MOTION") == "always"   # ignore prefers-reduced-motion (for testing)
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
CFG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
ICONS = json.loads((HERE / "icons.json").read_text(encoding="utf-8"))
USER = CFG["username"]
TODAY = dt.date.today()

BG, BORDER, TEXT, MUTED = "#0F1012", "#26292E", "#F3EEE6", "#A29C94"
TANG, BUTTER, SAGE, BLUSH = "#FF8A3D", "#FFD45C", "#8FD694", "#FF9EB1"
HEAT = ["#1C1E22", "#2E4429", "#4C7A38", "#8FD694", "#FFD45C", "#FF8A3D"]
INK = "#17120D"          # dark text on solid-colour cards
SAND, CLAY = "#E8C9A0", "#C9744A"
LANG_COLORS = [TANG, BUTTER, SAGE, BLUSH, SAND, CLAY]

# --------------------------------------------------------------------------- helpers
def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

def hex2rgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

def rgb2hex(c):
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(v)))) for v in c)

def mix(a, b, t):
    A, B = hex2rgb(a), hex2rgb(b)
    return rgb2hex([A[i] + (B[i] - A[i]) * t for i in range(3)])

def lum(h):
    r, g, b = [v / 255 for v in hex2rgb(h)]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b

def shade(h, t):          # t>0 lighten, t<0 darken
    return mix(h, "#FFFFFF", t) if t > 0 else mix(h, "#000000", -t)

def fmt(n):
    return f"{int(round(n)):,}"

def dstr(d):
    return f"{d:%b} {d.day}, {d.year}"

def f1(v):
    return f"{v:.1f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)

def icon(slug, cx, cy, size, fill, extra=""):
    ic = ICONS[slug]
    s = size / 24
    return f'<path transform="translate({cx - size / 2:.2f} {cy - size / 2:.2f}) scale({s:.4f})" d="{ic["path"]}" fill="{fill}" {extra}/>'

def lift_brand(h):        # make dark brand colours readable on the charcoal cards
    return mix(h, "#FFFFFF", 0.62) if lum(h) < 0.30 else h

def darken_brand(h):      # make very light brand colours readable on the cream balls
    return mix(h, "#000000", 0.45) if lum(h) > 0.62 else h

def keyframes(name, stops):
    """stops: list of (pct, css) -> @keyframes text."""
    return "@keyframes %s{%s}" % (name, "".join(f"{p:.2f}%{{{c}}}" for p, c in stops))

def pct(t, total):
    return t / total * 100

# --------------------------------------------------------------------------- fonts
FONT_FILES = {
    "b5": "bricolage-grotesque-latin-500-normal.woff",
    "b7": "bricolage-grotesque-latin-700-normal.woff",
    "b8": "bricolage-grotesque-latin-800-normal.woff",
    "m": "fragment-mono-latin-400-normal.woff",
}

class Fonts:
    def __init__(self):
        self.path = {k: HERE / "fonts" / v for k, v in FONT_FILES.items()}
        self.cm, self.hm, self.upm = {}, {}, {}
        for k, p in self.path.items():
            f = TTFont(p)
            self.cm[k] = f.getBestCmap(); self.hm[k] = f["hmtx"].metrics; self.upm[k] = f["head"].unitsPerEm
        self._cache = {}

    def w(self, text, k, size, ls=0.0):
        """exact advance width from hmtx (kerning/ligatures are stripped from the subset)."""
        tot = 0.0
        for ch in text:
            g = self.cm[k].get(ord(ch))
            tot += (self.hm[k][g][0] / self.upm[k] * size) if g else 0.6 * size
            tot += ls
        return tot

    def b64(self, k, chars):
        key = (k, "".join(sorted(chars)))
        if key in self._cache:
            return self._cache[key]
        opts = subset.Options()
        opts.flavor = "woff"; opts.layout_features = []; opts.hinting = False
        opts.name_IDs = []; opts.notdef_outline = False; opts.glyph_names = False
        font = TTFont(self.path[k])
        sub = subset.Subsetter(opts); sub.populate(text="".join(sorted(set(chars) | {" "})))
        sub.subset(font)
        buf = io.BytesIO(); font.flavor = "woff"; font.save(buf)
        out = base64.b64encode(buf.getvalue()).decode()
        self._cache[key] = out
        return out

FONTS = Fonts()

# --------------------------------------------------------------------------- svg builder
BASE_CSS = (
    ".b5{font-family:'B5',sans-serif}.b7{font-family:'B7',sans-serif}.b8{font-family:'B8',sans-serif}"
    ".m{font-family:'M',ui-monospace,monospace}text{white-space:pre}"
    ".rm-show{display:none}"
    ".fb{transform-box:fill-box;transform-origin:center}"
)
REDUCED_CSS = ("@media (prefers-reduced-motion:reduce){*{animation:none!important}"
               ".rm-hide{display:none}.rm-show{display:inline}}")

class Svg:
    def __init__(self, w, h, title, frame=True, sample=False, radius=18):
        self.w, self.h, self.title, self.sample = w, h, title, sample
        self.parts, self.defs, self.static_css, self.anim_css = [], [], [], []
        self.chars = {k: set(" ") for k in FONT_FILES}
        self.n = 0
        self.frame, self.radius = frame, radius
        self.uses_motion = False

    def uid(self, p="i"):
        self.n += 1; return f"{p}{self.n}"

    def add(self, *m):
        self.parts.extend(m)

    def d(self, *m):
        self.defs.extend(m)

    def css(self, c):                 # static styles, always kept
        self.static_css.append(c)

    def anim(self, c):                # animation styles, dropped in STATIC mode
        if not STATIC:
            self.anim_css.append(c)

    def T(self, x, y, text, f="b7", size=16, fill=TEXT, anchor="start", cls="", attrs="", ls=0, op=None):
        self.chars[f].update(text)
        a = f' text-anchor="{anchor}"' if anchor != "start" else ""
        l = f' letter-spacing="{ls}"' if ls else ""
        o = f' opacity="{op}"' if op is not None else ""
        c = f"{f} {cls}".strip()
        return f'<text class="{c}" x="{x:.2f}" y="{y:.2f}" font-size="{size}" fill="{fill}"{a}{l}{o} {attrs}>{esc(text)}</text>'

    def tw(self, text, f, size, ls=0.0):
        return FONTS.w(text, f, size, ls)

    def motion(self, animated, static):
        """SMIL block with a static twin: the twin shows under prefers-reduced-motion / STATIC=1."""
        if STATIC:
            return static
        self.uses_motion = True
        return f'<g class="rm-hide">{animated}</g><g class="rm-show">{static}</g>'

    def sample_chip(self):
        if not self.sample:
            return ""
        t = "SAMPLE DATA"
        wd = self.tw(t, "m", 11, 1) + 18
        x = self.w - 24 - wd
        return (f'<rect x="{x:.1f}" y="18" width="{wd:.1f}" height="20" rx="10" fill="none" stroke="{BLUSH}" stroke-opacity=".6"/>'
                + self.T(x + wd / 2, 32, t, "m", 11, BLUSH, "middle", ls=1))

    def title_block(self, title, sub=None, y=54, x=36):
        out = f'<rect x="{x}" y="{y - 22}" width="5" height="26" rx="2.5" fill="{TANG}"/>'
        out += self.T(x + 18, y, title, "b8", 26, TEXT)
        if sub:
            out += self.T(x + 18 + self.tw(title, "b8", 26) + 14, y - 1, sub, "m", 13, MUTED)
        return out

    def render(self):
        faces = "".join(
            f"@font-face{{font-family:'{k.upper()}';src:url(data:font/woff;base64,{FONTS.b64(k, ch)}) format('woff')}}"
            for k, ch in self.chars.items() if len(ch) > 1)
        css = faces + BASE_CSS + "".join(self.static_css) + "".join(self.anim_css)
        if not STATIC and not ALWAYS_MOTION:
            css += REDUCED_CSS
        frame = (f'<rect x=".5" y=".5" width="{self.w - 1}" height="{self.h - 1}" rx="{self.radius}" fill="{BG}" stroke="{BORDER}"/>'
                 if self.frame else "")
        chip = self.sample_chip()
        return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                f'width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{esc(self.title)}">'
                f'<title>{esc(self.title)}</title><defs>{"".join(self.defs)}</defs><style>{css}</style>'
                f'{frame}{"".join(self.parts)}{chip}</svg>')

# --------------------------------------------------------------------------- data
def http(url, data=None, headers=None, timeout=25):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "anshkr-profile-cards", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def gql(query):
    raw = http("https://api.github.com/graphql", json.dumps({"query": query}).encode(),
               {"Authorization": f"bearer {TOKEN}", "Content-Type": "application/json"})
    j = json.loads(raw)
    if "errors" in j and not j.get("data"):
        raise RuntimeError(j["errors"])
    return j["data"]

def fetch_real():
    created = gql('{user(login:"%s"){createdAt}}' % USER)["user"]["createdAt"]
    cy = int(created[:4])
    years = list(range(cy, TODAY.year + 1))
    yq = "".join(
        'y%d:contributionsCollection(from:"%d-01-01T00:00:00Z",to:"%d-12-31T23:59:59Z"){totalCommitContributions '
        'contributionCalendar{totalContributions weeks{contributionDays{date contributionCount}}}}\n' % (y, y, y) for y in years)
    q = """{user(login:"%s"){name avatarUrl createdAt
      followers{totalCount}
      pullRequests{totalCount} issues{totalCount}
      repositoriesContributedTo(first:1,contributionTypes:[COMMIT,ISSUE,PULL_REQUEST,REPOSITORY]){totalCount}
      repositories(ownerAffiliations:OWNER,privacy:PUBLIC,isFork:false,first:100){totalCount nodes{stargazerCount
        languages(first:8,orderBy:{field:SIZE,direction:DESC}){edges{size node{name}}}}}
      %s
      cur:contributionsCollection{restrictedContributionsCount contributionCalendar{totalContributions weeks{contributionDays{date contributionCount}}}}
    }}""" % (USER, yq)
    u = gql(q)["user"]
    days = {}
    for y in years:
        for wk in u[f"y{y}"]["contributionCalendar"]["weeks"]:
            for d in wk["contributionDays"]:
                days[dt.date.fromisoformat(d["date"])] = d["contributionCount"]
    for wk in u["cur"]["contributionCalendar"]["weeks"]:
        for d in wk["contributionDays"]:
            days[dt.date.fromisoformat(d["date"])] = d["contributionCount"]
    try:
        web = scrape_days()
        merged = 0
        for d, v in web.items():
            if v > days.get(d, 0):
                merged += v - days.get(d, 0); days[d] = v
        if merged:
            print(f"[github] merged {merged} contributions the API could not see (private) from the public heatmap", file=sys.stderr)
            u["cur"]["restrictedContributionsCount"] = 0
    except Exception as e:
        print(f"[github] public heatmap merge skipped: {e}", file=sys.stderr)
    langs = {}
    for r in u["repositories"]["nodes"]:
        for e in r["languages"]["edges"]:
            langs[e["node"]["name"]] = langs.get(e["node"]["name"], 0) + e["size"]
    return dict(
        sample=False, hidden=u["cur"].get("restrictedContributionsCount", 0), name=u["name"] or CFG["name"], avatar_url=u["avatarUrl"],
        created=dt.date.fromisoformat(u["createdAt"][:10]), days=days,
        commits=sum(u[f"y{y}"]["totalCommitContributions"] for y in years),
        prs=u["pullRequests"]["totalCount"], issues=u["issues"]["totalCount"],
        stars=sum(r["stargazerCount"] for r in u["repositories"]["nodes"]),
        followers=u["followers"]["totalCount"], repos=u["repositories"]["totalCount"],
        contributed_to=u["repositoriesContributedTo"]["totalCount"], langs=langs)

def scrape_days():
    """Day counts exactly as the public profile heatmap shows them (includes private contributions when the
    user enabled 'Private contributions'). No token needed. Returns {date: count}."""
    def one(url):
        h = http(url, headers={"User-Agent": "Mozilla/5.0 (profile-cards)"}).decode("utf8", "ignore")
        ids = {m.group(2): m.group(1) for m in re.finditer(r'data-date="([\d-]+)"[^>]*?id="(contribution-day-component-[\d-]+)"', h)}
        out = {}
        for m in re.finditer(r'for="(contribution-day-component-[\d-]+)"[^>]*>\s*(No|\d[\d,]*) contributions?\s+on', h):
            if m.group(1) in ids:
                out[dt.date.fromisoformat(ids[m.group(1)])] = 0 if m.group(2) == "No" else int(m.group(2).replace(",", ""))
        return out
    days = {}
    base = f"https://github.com/users/{USER}/contributions"
    days.update(one(base))                                         # last 12 months, same as the profile page
    return days


def fetch_sample():
    rnd = random.Random(7)
    days = {}
    start = TODAY - dt.timedelta(days=364 + 365)
    for i in range(365 * 2 + 1):
        d = start + dt.timedelta(days=i)
        age = (TODAY - d).days
        base = 0.55 if age < 365 else 0.3
        wk = 1.0 if d.weekday() < 5 else 0.5
        burst = 1 + 1.6 * math.sin(i / 23.0) ** 2
        v = 0
        if rnd.random() < base * wk:
            v = int(rnd.expovariate(1 / (3.2 * burst))) + 1
        days[d] = min(v, 24)
    for i in range(0, 23):                       # a believable current streak
        days[TODAY - dt.timedelta(days=i)] = max(days.get(TODAY - dt.timedelta(days=i), 0), 1 + (i * 7) % 5)
    for i in range(120, 168):
        days[TODAY - dt.timedelta(days=i)] = 1 + (i * 5) % 6
    peak = TODAY - dt.timedelta(days=41)
    days[peak] = 27
    return dict(sample=True, name=CFG["name"], avatar_url=None, created=TODAY - dt.timedelta(days=365 * 2 + 40), days=days,
                commits=612, prs=38, issues=17, stars=64, followers=41, repos=23, contributed_to=9,
                langs={"Python": 640000, "Jupyter Notebook": 210000, "JavaScript": 120000, "HTML": 80000, "CSS": 45000, "Shell": 20000, "TypeScript": 9000})

def fetch_avatar(url):
    try:
        raw = http(url or f"https://avatars.githubusercontent.com/{USER}?s=460&v=4")
        return Image.open(io.BytesIO(raw)).convert("RGB"), False
    except Exception as e:
        print(f"[avatar] fallback to generated sample: {e}", file=sys.stderr)
        return sample_avatar(), True

def sample_avatar(n=460):
    im = Image.new("RGB", (n, n), "#1C1E22")
    px = im.load()
    c1, c2 = hex2rgb(TANG), hex2rgb(BUTTER)
    for y in range(n):
        for x in range(n):
            t = (x + y) / (2 * n)
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    d = ImageDraw.Draw(im)
    d.ellipse([n * .33, n * .20, n * .67, n * .54], fill="#17120D")
    d.ellipse([n * .14, n * .60, n * .86, n * 1.30], fill="#17120D")
    d.ellipse([n * .39, n * .26, n * .61, n * .48], fill="#F3EEE6")
    return im

def fetch_achievements():
    try:
        html = http(f"https://github.com/{USER}?tab=achievements").decode("utf8", "ignore")
        found = []
        for m in re.finditer(r'alt="Achievement: ([^"]+)"', html):
            name = m.group(1)
            if name in [a["name"] for a in found]:
                continue
            tail = html[m.end(): m.end() + 1500]
            nxt = re.search(r'alt="Achievement:', tail)
            tail = tail[: nxt.start()] if nxt else tail
            t = re.search(r">\s*x(\d+)\s*<", tail)
            found.append({"name": name, "tier": int(t.group(1)) if t else 1})
        if found:
            return found, False
        print("[achievements] none found on page, using sample", file=sys.stderr)
    except Exception as e:
        print(f"[achievements] fallback to sample: {e}", file=sys.stderr)
    return [{"name": "Pull Shark", "tier": 2}, {"name": "Quickdraw", "tier": 1}, {"name": "YOLO", "tier": 1},
            {"name": "Galaxy Brain", "tier": 1}, {"name": "Starstruck", "tier": 1}, {"name": "Pair Extraordinaire", "tier": 1}], True

def streaks(days):
    dates = sorted(days)
    longest, run, rs, best = 0, 0, None, None
    prev = None
    for d in dates:
        if days[d] > 0:
            if prev is not None and (d - prev).days == 1 and run > 0:
                run += 1
            else:
                run, rs = 1, d
            if run > longest:
                longest, best = run, (rs, d)
            prev = d
        else:
            run = 0; prev = d
    cur, d = 0, TODAY
    if days.get(d, 0) == 0:
        d -= dt.timedelta(days=1)
    end = d
    while days.get(d, 0) > 0:
        cur += 1; d -= dt.timedelta(days=1)
    cur_range = (d + dt.timedelta(days=1), end) if cur else None
    return dict(current=cur, cur_range=cur_range, longest=longest, long_range=best)

def rank_of(D):
    score = D["commits"] + D["prs"] * 8 + D["issues"] * 4 + D["stars"] * 10 + D["followers"] * 6 + D["repos"] * 2
    for lab, t in (("S", 3000), ("A+", 1500), ("A", 800), ("A-", 400), ("B+", 150)):
        if score >= t:
            return lab, score
    return "B", score

TROPHIES = [  # key, label, bronze, silver, gold
    ("commits", "COMMITS", 100, 500, 1500), ("stars", "STARS", 5, 25, 100), ("prs", "PULL REQUESTS", 5, 25, 100),
    ("repos", "REPOS", 5, 15, 40), ("followers", "FOLLOWERS", 10, 50, 200), ("issues", "ISSUES", 5, 20, 60),
    ("years", "YEARS", 1, 3, 5)]

def load_data():
    D = None
    if TOKEN:
        try:
            D = fetch_real()
        except Exception as e:
            print(f"[github] GraphQL failed, using sample data: {e}", file=sys.stderr)
    else:
        print("[github] no GITHUB_TOKEN, using clearly labelled sample data", file=sys.stderr)
    if D is None:
        D = fetch_sample()
    if D.get("hidden"):
        print(f"[github] WARNING: {D['hidden']} private contributions are hidden from this token, so totals/streaks will be lower "
              f"than your profile. Add a classic PAT with the read:user scope as the repo secret PROFILE_TOKEN.", file=sys.stderr)
    D["avatar"], D["avatar_sample"] = fetch_avatar(D.get("avatar_url"))
    D["achievements"], D["ach_sample"] = fetch_achievements()
    D["years"] = max(1, round((TODAY - D["created"]).days / 365.25))
    D["streak"] = streaks(D["days"])
    D["rank"], D["score"] = rank_of(D)
    start = TODAY - dt.timedelta(days=364)
    first = start - dt.timedelta(days=(start.weekday() + 1) % 7)
    D["first_col"] = first
    D["grid"] = {}
    for c in range(53):
        for r in range(7):
            d = first + dt.timedelta(days=c * 7 + r)
            if start <= d <= TODAY:
                D["grid"][(c, r)] = (d, D["days"].get(d, 0))
    D["year_total"] = sum(v for _, v in D["grid"].values())
    D["lifetime_total"] = sum(D["days"].values())
    tot = sum(D["langs"].values()) or 1
    items = sorted(D["langs"].items(), key=lambda kv: -kv[1])
    top = items[:5]; rest = sum(v for _, v in items[5:])
    if rest:
        top.append(("Other", rest))
    D["lang_pct"] = [(n, v / tot * 100) for n, v in top]
    return D

def level(v, mx):
    if v <= 0:
        return 0
    r = v / max(mx, 1)
    return 1 if r <= .15 else 2 if r <= .35 else 3 if r <= .6 else 4 if r <= .82 else 5

def jpeg_b64(img, size, q=82):
    im = img.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=q, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()

def write(name, svg):
    OUT.mkdir(parents=True, exist_ok=True)
    s = svg.render()
    (OUT / name).write_text(s, encoding="utf-8")
    print(f"  {name:34s} {len(s) / 1024:7.1f} KB")


# =========================================================================== CARD 1 · HEADER
RISE_CSS = ("@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}"
            ".rise{animation:rise .9s cubic-bezier(.2,.8,.2,1) both}"
            "@keyframes spin{to{transform:rotate(360deg)}}@keyframes spinr{to{transform:rotate(-360deg)}}"
            "@keyframes draw{from{stroke-dashoffset:90}to{stroke-dashoffset:0}}"
            "@keyframes blink{0%,49%{opacity:1}50%,100%{opacity:0}}"
            "@keyframes pulse{0%{transform:scale(1);opacity:.7}100%{transform:scale(2.6);opacity:0}}.pls{animation:pulse 2.2s ease-out infinite}")

def delay(t):
    return f'style="animation-delay:{t}s"'

def card_header(D):
    W, H = 1280, 520
    s = Svg(W, H, f"{D['name']} · GitHub profile header", sample=D["sample"] or D["avatar_sample"])
    s.anim(RISE_CSS)
    cx, cy, R = 270, 262, 120
    LOOP = 14

    # ---- avatar tiles -------------------------------------------------------
    img = D["avatar"].resize((240, 240), Image.LANCZOS)
    small = img.resize((24, 24), Image.BOX)
    rnd = random.Random(3)
    tiles = []
    for j in range(24):
        for i in range(24):
            x, y = i * 10 + 5 - R, j * 10 + 5 - R
            if math.hypot(x, y) <= 119.5:
                grp = int(((math.atan2(y, x) + math.pi) / (2 * math.pi)) * 10) % 10
                a, dist = rnd.uniform(0, 2 * math.pi), rnd.uniform(170, 430)
                tiles.append((x, y, rgb2hex(small.getpixel((i, j))), grp, math.cos(a) * dist, math.sin(a) * dist, rnd.uniform(-240, 240)))
    s.css(".t{transform-box:fill-box;transform-origin:center}")
    kf = ""
    for k in range(10):
        o, a, sc = k * 1.3, k * 1.3 + 12, 77 + k * .6
        placed = "opacity:1;transform:translate(0,0) rotate(0deg) scale(1)"
        away = "transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.3)"
        stops = [(0, "opacity:0;" + away), (o + .01, "opacity:0;" + away), (a, placed), (sc, placed),
                 (sc + 11, "opacity:0;transform:translate(calc(var(--dx)*-.8),calc(var(--dy)*-.8)) rotate(calc(var(--r)*-1)) scale(.3)"),
                 (100, "opacity:0;transform:translate(calc(var(--dx)*-.8),calc(var(--dy)*-.8)) rotate(calc(var(--r)*-1)) scale(.3)")]
        kf += keyframes(f"tg{k}", stops) + f".g{k}{{animation-name:tg{k}}}"
    s.anim(kf + f".t{{animation-duration:{LOOP}s;animation-iteration-count:infinite;animation-fill-mode:both;animation-timing-function:cubic-bezier(.22,.8,.3,1)}}")
    s.anim(keyframes("photo", [(0, "opacity:0"), (21, "opacity:0"), (29, "opacity:1"), (72, "opacity:1"), (77, "opacity:0"), (100, "opacity:0")])
           + f".photo{{animation:photo {LOOP}s infinite both}}")
    s.anim(keyframes("sweep", [(0, "transform:translateX(-200px);opacity:0"), (30, "transform:translateX(-200px);opacity:0"), (31, "transform:translateX(-200px);opacity:1"),
                               (40, "transform:translateX(330px);opacity:1"), (41, "transform:translateX(330px);opacity:0"), (100, "transform:translateX(330px);opacity:0")])
           + f".sweep{{animation:sweep {LOOP}s ease-in-out infinite both}}")
    s.anim(f".ring{{transform-origin:{cx}px {cy}px;animation:spin 9s linear infinite}}")
    s.d(f'<clipPath id="avc"><circle cx="{cx}" cy="{cy}" r="{R}"/></clipPath>',
        f'<linearGradient id="rg" gradientUnits="userSpaceOnUse" x1="{cx - 134}" y1="{cy}" x2="{cx + 134}" y2="{cy}">'
        f'<stop offset="0" stop-color="{TANG}"/><stop offset=".35" stop-color="{BUTTER}"/><stop offset=".7" stop-color="{SAGE}"/><stop offset="1" stop-color="{TANG}"/></linearGradient>',
        '<linearGradient id="swg" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".5"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>',
        f'<radialGradient id="glow" cx=".5" cy=".5" r=".5"><stop offset=".55" stop-color="{TANG}" stop-opacity=".16"/><stop offset="1" stop-color="{TANG}" stop-opacity="0"/></radialGradient>')

    s.add(f'<circle cx="{cx}" cy="{cy}" r="236" fill="url(#glow)"/>')

    # ---- halo of 52 weekly bars --------------------------------------------
    weeks = []
    for c in range(1, 53):
        weeks.append(sum(v for (cc, r), (d, v) in D["grid"].items() if cc == c))
    mx = max(weeks) or 1
    bars, hk = "", ""
    for i, wv in enumerate(weeks):
        ang = math.radians(-90 + i * 360 / 52)
        ln = 6 + 38 * (wv / mx) ** .8
        x1, y1 = cx + 144 * math.cos(ang), cy + 144 * math.sin(ang)
        x2, y2 = cx + (144 + ln) * math.cos(ang), cy + (144 + ln) * math.sin(ang)
        col = HEAT[level(wv, mx)] if wv else "#2A2D33"
        bars += (f'<line class="hb h{i % 4}" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{col}" '
                 f'stroke-width="4.2" stroke-linecap="round" style="--l:{ln + 2:.1f}px"/>')
    for k in range(4):
        o = 3 + k * 2.2
        hk += keyframes(f"hb{k}", [(0, "stroke-dashoffset:var(--l)"), (o, "stroke-dashoffset:var(--l)"), (o + 14, "stroke-dashoffset:0"), (80, "stroke-dashoffset:0"),
                                   (90, "stroke-dashoffset:var(--l)"), (100, "stroke-dashoffset:var(--l)")]) + f".h{k}{{animation-name:hb{k}}}"
    s.anim(hk + f".hb{{stroke-dasharray:var(--l);animation-duration:{LOOP}s;animation-iteration-count:infinite;animation-fill-mode:both;animation-timing-function:ease-out}}")
    s.add(bars)

    # ---- orbit ------------------------------------------------------------
    s.add(f'<circle cx="{cx}" cy="{cy}" r="218" fill="none" stroke="{MUTED}" stroke-opacity=".35" stroke-dasharray="3 9" stroke-linecap="round"/>')
    s.anim(f".orb{{transform-origin:{cx}px {cy}px;animation:spin 60s linear infinite}}.ctr{{animation:spinr 60s linear infinite}}")
    s.css(".ctr{transform-box:fill-box;transform-origin:center}")
    logos = CFG["orbit_logos"][:8]
    orb = ""
    for i, slug in enumerate(logos):
        a = math.radians(-90 + i * 360 / len(logos))
        x, y = cx + 218 * math.cos(a), cy + 218 * math.sin(a)
        orb += (f'<g transform="translate({x:.1f} {y:.1f})"><g class="ctr"><circle r="21" fill="#17191D" stroke="{BORDER}" stroke-width="1.5"/>'
                f'{icon(slug, 0, 0, 22, lift_brand(ICONS[slug]["hex"]))}</g></g>')
    s.add(f'<g class="orb">{orb}</g>')

    # ---- avatar ring, tiles, photo -----------------------------------------
    s.add(f'<circle cx="{cx}" cy="{cy}" r="{R + 14}" fill="{BG}"/>')
    t_markup = "".join(
        f'<rect class="t g{g}" x="{cx + x - 5.2:.1f}" y="{cy + y - 5.2:.1f}" width="10.4" height="10.4" fill="{c}" style="--dx:{dx:.0f}px;--dy:{dy:.0f}px;--r:{r:.0f}deg"/>'
        for x, y, c, g, dx, dy, r in tiles)
    s.add(f'<g>{t_markup}</g>',
          f'<circle cx="{cx}" cy="{cy}" r="{R + 4.5}" fill="none" stroke="{BG}" stroke-width="9"/>',
          f'<circle class="ring" cx="{cx}" cy="{cy}" r="{R + 10}" fill="none" stroke="url(#rg)" stroke-width="5"/>')
    uri = jpeg_b64(D["avatar"], 240)
    s.add(f'<g clip-path="url(#avc)"><g class="photo"><image xlink:href="{uri}" x="{cx - R}" y="{cy - R}" width="240" height="240" preserveAspectRatio="xMidYMid slice"/></g>'
          f'<g class="sweep"><rect x="{cx - R - 40}" y="{cy - R - 20}" width="70" height="{2 * R + 40}" fill="url(#swg)" transform="skewX(-18)"/></g></g>')

    # ---- status bubble ------------------------------------------------------
    st = CFG["status"]
    bw = s.tw(st, "m", 12.5) + 44
    bx, by = cx + 62, cy - 232
    s.add(f'<g class="rise" {delay(1.2)}><path d="M{bx + 18} {by + 28} l-8 12 l20 -12 z" fill="#1B1D21" stroke="{BORDER}"/>'
          f'<rect x="{bx}" y="{by}" width="{bw:.1f}" height="30" rx="15" fill="#1B1D21" stroke="{BORDER}"/>'
          f'<rect x="{bx + 14}" y="{by + 15 - 5}" width="10" height="10" rx="5" fill="{SAGE}"/>'
          f'<circle class="fb pls" cx="{bx + 19}" cy="{by + 15}" r="5" fill="{SAGE}"/>'
          + s.T(bx + 32, by + 20, st, "m", 12.5, TEXT) + "</g>")
    s.add(f'<rect x="{bx + 1}" y="{by + 25}" width="20" height="6" fill="#1B1D21"/>')

    # ---- right column -------------------------------------------------------
    x0 = 560
    p1, p2 = "~/github", " $ "
    s.add(f'<g class="rise" {delay(.15)}>' + s.T(x0, 80, p1, "m", 20, SAGE)
          + s.T(x0 + s.tw(p1, "m", 20), 80, p2, "m", 20, TANG) + s.T(x0 + s.tw(p1 + p2, "m", 20), 80, "whoami", "m", 20, TEXT) + "</g>")
    s.add(f'<g class="rise" {delay(.3)}>' + s.T(x0 - 3, 160, D["name"], "b8", 70, TEXT) + "</g>")

    # typewriter ---------------------------------------------------------------
    roles = CFG["roles"][:4]
    adv = FONTS.w("M", "m", 26)
    seg = 100 / len(roles)
    ty, pre = 222, "> "
    tx = x0 + s.tw(pre, "m", 26)
    s.add(s.T(x0, ty, pre, "m", 26, TANG))
    tw_css, tw_markup = "", ""
    for r, role in enumerate(roles):
        n = len(role); a = r * seg
        tw_css += keyframes(f"ro{r}", [(0, f"opacity:{1 if r == 0 else 0}"), (max(a - .01, 0), f"opacity:{1 if r == 0 else 0}"), (a + .001, "opacity:1"),
                                       (a + seg - .02, "opacity:1"), (a + seg, "opacity:0"), (100, "opacity:0")]) if r else \
                  keyframes("ro0", [(0, "opacity:1"), (seg - .02, "opacity:1"), (seg, "opacity:0"), (100, "opacity:0")])
        st_ = [(a, f"transform:scaleX(1);animation-timing-function:steps({n},end)"), (a + .4 * seg, "transform:scaleX(0)"),
               (a + .8 * seg, f"transform:scaleX(0);animation-timing-function:steps({n},end)"), (a + .95 * seg, "transform:scaleX(1)")]
        cs = ([(0, "transform:scaleX(1)")] if r else []) + st_ + [(100, "transform:scaleX(1)")]
        if r == 0:
            cs = [(0, f"transform:scaleX(1);animation-timing-function:steps({n},end)")] + st_[1:] + [(100, "transform:scaleX(1)")]
            # first segment starts at 0%: typing 0 -> .4seg
        tw_css += keyframes(f"cv{r}", cs)
        cu = [(a, f"transform:translateX(0);animation-timing-function:steps({n},end)"), (a + .4 * seg, f"transform:translateX({n * adv:.2f}px)"),
              (a + .8 * seg, f"transform:translateX({n * adv:.2f}px);animation-timing-function:steps({n},end)"), (a + .95 * seg, "transform:translateX(0)")]
        cu = ([(0, "transform:translateX(0)")] if r else []) + cu + [(100, "transform:translateX(0)")]
        tw_css += keyframes(f"cu{r}", cu)
        tw_css += (f".ro{r}{{animation:ro{r} 20s linear infinite both}}.cv{r}{{transform-origin:{tx + n * adv + 2:.1f}px 0px;animation:cv{r} 20s linear infinite both}}"
                   f".cu{r}{{animation:cu{r} 20s linear infinite both}}")
        tw_markup += (f'<g class="ro{r}" opacity="{1 if r == 0 else 0}">' + s.T(tx, ty, role, "m", 26, TEXT)
                      + f'<rect class="cv{r}" x="{tx - 1:.1f}" y="{ty - 25}" width="{n * adv + 3:.1f}" height="34" fill="{BG}" style="transform:scaleX(0)"/>'
                      + f'<g class="cu{r}" style="transform:translateX({n * adv:.2f}px)"><rect class="blink" x="{tx + 1:.1f}" y="{ty - 23}" width="{adv * .78:.1f}" height="30" fill="{TANG}"/></g></g>')
    s.anim(tw_css + ".blink{animation:blink 1s steps(1) infinite}")
    s.add(f'<g class="rise" {delay(.7)}>{tw_markup}</g>')

    # info lines ---------------------------------------------------------------
    ico = {
        "pin": '<path d="M12 21s-6.5-5.6-6.5-10.6a6.5 6.5 0 1 1 13 0C18.5 15.4 12 21 12 21z"/><circle cx="12" cy="10.4" r="2.4"/>',
        "cap": '<path d="M2 9l10-5 10 5-10 5z"/><path d="M6 11.6V16c0 1.6 2.7 3 6 3s6-1.4 6-3v-4.4"/><path d="M22 9v6"/>',
        "book": '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5"/><path d="M9 8h7"/>'}
    lines = [("pin", CFG["location"]), ("cap", f"{CFG['college']} · {CFG['year']}"), ("book", f"Learning: {CFG['learning']}")]
    s.anim(".dr{stroke-dasharray:90;animation:draw 1.3s ease-out both}")
    out = ""
    for i, (k, txt) in enumerate(lines):
        y = 276 + i * 44
        out += (f'<g transform="translate({x0} {y - 20})" fill="none" stroke="{TANG}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
                f'<g class="dr" {delay(1.0 + i * .25)}>{ico[k]}</g></g>')
        out += f'<g class="rise" {delay(.9 + i * .15)}>' + s.T(x0 + 40, y, txt, "b5", 22, TEXT) + "</g>"
    s.add(out)

    # stats ---------------------------------------------------------------------
    stats = [(fmt(D["followers"]), "FOLLOWERS", TANG), (fmt(D["stars"]), "STARS", BUTTER), (fmt(D["repos"]), "REPOS", SAGE), (fmt(D["year_total"]), "CONTRIBUTIONS · 1Y", BLUSH)]
    colw = [170, 170, 170, 210]
    xx = x0
    s.add(f'<line x1="{x0}" y1="400" x2="{W - 50}" y2="400" stroke="{BORDER}"/>')
    for i, (v, lab, col) in enumerate(stats):
        s.add(f'<g class="rise" {delay(1.4 + i * .12)}>' + s.T(xx, 454, v, "b8", 44, col) + s.T(xx + 2, 482, lab, "m", 12.5, MUTED, ls=1) + "</g>")
        xx += colw[i]
    write("01-header.svg", s)


# =========================================================================== CARD 2 · ABOUT (CHAT)
def wrap(text, f, size, maxw):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if FONTS.w(t, f, size) <= maxw or not cur:
            cur = t
        else:
            lines.append(cur); cur = w
    if cur:
        lines.append(cur)
    return lines

def card_about(D):
    W = 1280
    qa = CFG["about"][:4]
    bubbles = []
    for q, a in qa:
        bubbles.append(("q", q)); bubbles.append(("a", a))
    FS, LH, PX, PY, GAP = 20, 28, 22, 14, 20
    y = 122
    layout = []
    for side, text in bubbles:
        lines = wrap(text, "b5", FS, 790)
        wd = max(FONTS.w(l, "b5", FS) for l in lines) + 2 * PX
        h = len(lines) * LH + 2 * PY
        layout.append((side, lines, max(wd, 96), h, y)); y += h + GAP
    H = int(y + 78)
    s = Svg(W, H, "About me · chat", sample=D["avatar_sample"])
    LOOP = 22
    s.anim(".dd{animation:bnc .9s ease-in-out infinite}")
    s.css(".bq{transform-box:fill-box;transform-origin:left bottom}.ba{transform-box:fill-box;transform-origin:right bottom}")
    s.anim("@keyframes bnc{0%,60%,100%{transform:translateY(0)}30%{transform:translateY(-6px)}}@keyframes pulse{0%{transform:scale(1);opacity:.7}100%{transform:scale(2.6);opacity:0}}.pls{animation:pulse 2.2s ease-out infinite}")
    # header
    s.d(f'<clipPath id="mav"><circle cx="64" cy="54" r="26"/></clipPath>')
    s.add(f'<rect x="1" y="1" width="{W - 2}" height="92" rx="17" fill="#15171A"/><rect x="1" y="60" width="{W - 2}" height="33" fill="#15171A"/>'
          f'<line x1="1" y1="93" x2="{W - 1}" y2="93" stroke="{BORDER}"/>')
    s.add(f'<circle cx="64" cy="54" r="29" fill="none" stroke="{TANG}" stroke-width="2"/>'
          f'<g clip-path="url(#mav)"><image xlink:href="{jpeg_b64(D["avatar"], 104, 80)}" x="38" y="28" width="52" height="52"/></g>'
          f'<circle cx="85" cy="75" r="8" fill="#15171A"/><circle cx="85" cy="75" r="5.5" fill="{SAGE}"/>'
          f'<circle class="fb pls" cx="85" cy="75" r="5.5" fill="{SAGE}"/>')
    s.add(s.T(112, 50, D["name"], "b7", 24, TEXT) + s.T(112, 74, "online · usually replies in a commit", "m", 14, MUTED))
    # bubbles
    css = ""
    for i, (side, lines, wd, h, y) in enumerate(layout):
        ts = 0.8 + i * 2.4
        a_, b_ = pct(ts, LOOP), pct(ts + 1.2, LOOP)
        css += keyframes(f"dots{i}", [(0, "opacity:0"), (a_, "opacity:0"), (a_ + .6, "opacity:1"), (b_ - .6, "opacity:1"), (b_, "opacity:0"), (100, "opacity:0")])
        hid = "opacity:0;transform:scale(.6)"
        css += keyframes(f"bub{i}", [(0, hid), (b_, hid), (b_ + 1.6, "opacity:1;transform:scale(1.05)"), (b_ + 2.7, "opacity:1;transform:scale(1)"),
                                    (94, "opacity:1;transform:scale(1)"), (98.5, "opacity:0;transform:scale(1)"), (100, "opacity:0;transform:scale(1)")])
        css += f".dots{i}{{animation:dots{i} {LOOP}s linear infinite both}}.bub{i}{{animation:bub{i} {LOOP}s cubic-bezier(.3,1.4,.5,1) infinite both}}"
        isq = side == "q"
        x = 40 if isq else W - 40 - wd
        fill, tcol = ("#262930", TEXT) if isq else (TANG, INK)
        dcol = MUTED if isq else INK
        body = f'<rect x="{x:.1f}" y="{y}" width="{wd:.1f}" height="{h}" rx="22" fill="{fill}"/>'
        ox = x if isq else x + wd - 22
        body += f'<rect x="{x if isq else x + wd - 22:.1f}" y="{y + h - 22}" width="22" height="22" rx="4" fill="{fill}"/>'
        for li, l in enumerate(lines):
            body += s.T(x + PX, y + PY + 20 + li * LH, l, "b5", FS, tcol)
        s.add(f'<g class="{"bq" if isq else "ba"} bub{i}">{body}</g>')
        ix = 40 if isq else W - 40 - 78
        dots = "".join(f'<circle class="dd" cx="{ix + 24 + k * 15}" cy="{y + 22}" r="4.2" fill="{dcol}" style="animation-delay:{k * .15}s"/>' for k in range(3))
        s.add(f'<g class="dots{i}" opacity="0"><rect x="{ix}" y="{y}" width="78" height="44" rx="22" fill="{fill}"/>{dots}</g>')
    s.anim(css)
    # input bar
    iy = H - 62
    s.add(f'<rect x="40" y="{iy}" width="{W - 150}" height="42" rx="21" fill="#17191D" stroke="{BORDER}"/>'
          + s.T(66, iy + 27, "Message Ansh...", "m", 15, MUTED)
          + f'<circle cx="{W - 66}" cy="{iy + 21}" r="21" fill="{TANG}"/><path d="M{W - 74} {iy + 21}h14m-6 -7l7 7l-7 7" fill="none" stroke="{INK}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>')
    write("02-about.svg", s)


# =========================================================================== CARD 3 · TECH STACK
def card_stack(D):
    W, H = 1280, 830
    s = Svg(W, H, "Tech stack · 36 tools on three rotating rings")
    s.d('<radialGradient id="bal" cx=".35" cy=".3" r=".85"><stop offset="0" stop-color="#FFFFFF"/><stop offset=".45" stop-color="#F2EADB"/><stop offset="1" stop-color="#B7AD9E"/></radialGradient>',
        '<radialGradient id="rim" cx=".5" cy=".5" r=".5"><stop offset=".62" stop-color="#3a2d20" stop-opacity="0"/><stop offset="1" stop-color="#3a2d20" stop-opacity=".5"/></radialGradient>',
        '<radialGradient id="spec" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#fff" stop-opacity=".95"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient>',
        '<radialGradient id="shd" cx=".5" cy=".5" r=".5"><stop offset=".3" stop-color="#000" stop-opacity=".55"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>')
    Rb = 30
    s.add(s.title_block("Tech Stack", "36 tools · 3 orbits"))
    cys, tilts, dirs = [232, 462, 692], [5, -5, 5], [1, -1, 1]
    a_, b_ = 520, 62
    T = 36
    idx = 0
    ring_titles = ""
    for r, ring in enumerate(CFG["stack"][:3]):
        items = ring["items"][:12]
        cy_ = cys[r]
        ids = []
        for slug in items:
            ic = ICONS[slug]
            s.d(f'<g id="b{idx}"><circle cx="5" cy="9" r="{Rb * 1.08}" fill="url(#shd)"/><circle r="{Rb}" fill="url(#bal)"/>'
                f'{icon(slug, 0, 0, Rb * 1.0, darken_brand(ic["hex"]))}<circle r="{Rb}" fill="url(#rim)"/>'
                f'<ellipse cx="{-Rb * .32:.1f}" cy="{-Rb * .46:.1f}" rx="{Rb * .34:.1f}" ry="{Rb * .19:.1f}" transform="rotate(-32 {-Rb * .32:.1f} {-Rb * .46:.1f})" fill="url(#spec)"/></g>')
            ids.append(idx); idx += 1
        d = dirs[r]
        path = f"M{a_} 0A{a_} {b_} 0 1 1 {-a_} 0A{a_} {b_} 0 1 1 {a_} 0"
        n = len(items)
        s.d(f'<clipPath id="bk{r}"><rect x="-700" y="-300" width="1400" height="300.8"/></clipPath><clipPath id="fr{r}"><rect x="-700" y="-0.8" width="1400" height="300.8"/></clipPath>')
        sc_vals = ";".join(f"{0.74 + 0.46 * (math.sin(d * 2 * math.pi * k / 24) + 1) / 2:.3f}" for k in range(25))
        op_vals = ";".join(f"{0.45 + 0.55 * (math.sin(d * 2 * math.pi * k / 24) + 1) / 2:.3f}" for k in range(25))
        kp = "0;1" if d > 0 else "1;0"
        anim_items, stat_items = "", []
        for j, bid in enumerate(ids):
            ph = j / n * T
            anim_items += (f'<g><animateMotion dur="{T}s" begin="-{ph:.2f}s" repeatCount="indefinite" path="{path}" keyPoints="{kp}" keyTimes="0;1" calcMode="linear"/>'
                           f'<g><animateTransform attributeName="transform" type="scale" values="{sc_vals}" dur="{T}s" begin="-{ph:.2f}s" repeatCount="indefinite"/>'
                           f'<animate attributeName="opacity" values="{op_vals}" dur="{T}s" begin="-{ph:.2f}s" repeatCount="indefinite"/>'
                           f'<use xlink:href="#b{bid}"/></g></g>')
            th = d * 2 * math.pi * (j / n)
            stat_items.append((math.sin(th), f'<use xlink:href="#b{bid}" transform="translate({a_ * math.cos(th):.1f} {b_ * math.sin(th):.1f}) scale({0.74 + 0.46 * (math.sin(th) + 1) / 2:.3f})" opacity="{0.45 + 0.55 * (math.sin(th) + 1) / 2:.3f}"/>'))
        stat_items.sort(key=lambda t: t[0])
        static_markup = "".join(m for _, m in stat_items)
        col = ring["color"]
        track = (f'<ellipse rx="{a_}" ry="{b_}" fill="none" stroke="{col}" stroke-opacity=".22" stroke-dasharray="2 9" stroke-linecap="round"/>')
        glow = (f'<ellipse rx="{a_ * .5}" ry="{b_ * .55}" fill="{col}" fill-opacity=".05"/>'
                + s.T(0, 22, f"0{r + 1}", "b8", 110, TEXT, "middle", op=.06))
        s.add(f'<g transform="translate({W / 2} {cy_}) rotate({tilts[r]})">{track}'
              f'<g clip-path="url(#bk{r})">{s.motion(anim_items, static_markup)}</g>{glow}'
              f'<g clip-path="url(#fr{r})">{s.motion(anim_items, static_markup)}</g></g>')
        ring_titles += s.T(W / 2, cy_ - b_ - 50, ring["title"], "m", 15, col, "middle", ls=2)
    s.add(ring_titles)
    write("03-stack.svg", s)


# =========================================================================== CARD 4a · GITHUB STATS
C30, S30, T30 = math.cos(math.radians(30)), 0.5, math.tan(math.radians(30))

def card_stats(D):
    W, H = 630, 470
    s = Svg(W, H, "GitHub stats · isometric bars and rank coin", sample=D["sample"])
    s.add(s.title_block("GitHub Stats", "log-scaled", y=52, x=28))
    metrics = [("COMMITS", D["commits"], TANG), ("PRS", D["prs"], BUTTER), ("ISSUES", D["issues"], SAGE),
               ("STARS", D["stars"], BLUSH), ("REPOS", D["repos"], TANG), ("FOLLOW", D["followers"], BUTTER)]
    ox, oy, gap, bw, hmax = 78, 258, 54, 34, 150
    P = lambda u, v, z=0: (ox + (u - v) * C30, oy + (u + v) * S30 - z)
    U = 5 * gap + bw
    pts = lambda L: " ".join(f"{x:.1f},{y:.1f}" for x, y in L)
    # floor
    fl = [P(-18, -18), P(U + 18, -18), P(U + 18, bw + 18), P(-18, bw + 18)]
    s.add(f'<polygon points="{pts(fl)}" fill="#131518" stroke="{BORDER}"/>')
    for i in range(6):
        a, b = P(i * gap + bw / 2, -18), P(i * gap + bw / 2, bw + 18)
        s.add(f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" stroke="{BORDER}" stroke-opacity=".6"/>')
    mxlog = math.log10(max(m[1] for m in metrics) + 1) or 1
    LOOP = 9
    css = (".fa{transform-box:fill-box;transform-origin:50% 100%}.vp{transform-box:fill-box;transform-origin:50% 100%}")
    s.css(css)
    kfs, cls = "", ""
    for k in range(6):
        o = 4 + k * 3
        kfs += keyframes(f"gr{k}", [(0, "transform:scaleY(0)"), (o, "transform:scaleY(0)"), (o + 18, "transform:scaleY(1)"), (88, "transform:scaleY(1)"), (96, "transform:scaleY(0)"), (100, "transform:scaleY(0)")])
        kfs += keyframes(f"tr{k}", [(0, "transform:translateY(var(--h))"), (o, "transform:translateY(var(--h))"), (o + 18, "transform:translateY(0)"), (88, "transform:translateY(0)"), (96, "transform:translateY(var(--h))"), (100, "transform:translateY(var(--h))")])
        hid = "opacity:0;transform:scale(.3)"
        kfs += keyframes(f"vp{k}", [(0, hid), (o + 17, hid), (o + 21, "opacity:1;transform:scale(1.3)"), (o + 24, "opacity:1;transform:scale(1)"), (88, "opacity:1;transform:scale(1)"), (92, hid), (100, hid)])
        cls += f".gr{k}{{animation-name:gr{k}}}.tr{k}{{animation-name:tr{k}}}.vp{k}{{animation-name:vp{k}}}"
    s.anim(kfs + cls + f".fa,.tp,.vp{{animation-duration:{LOOP}s;animation-iteration-count:infinite;animation-fill-mode:both;animation-timing-function:cubic-bezier(.22,1,.36,1)}}")
    labels = []
    for k, (name, val, col) in enumerate(metrics):
        h = 10 + (hmax - 10) * (math.log10(val + 1) / mxlog)
        u, v = k * gap, 0
        lx, ly = P(u, v + bw, h)
        rx, ry = P(u + bw, v + bw, h)
        top = [P(u, v, h), P(u + bw, v, h), P(u + bw, v + bw, h), P(u, v + bw, h)]
        tcx, tcy = P(u + bw / 2, v + bw / 2, h)
        s.add(f'<g style="--h:{h:.1f}px">'
              f'<g transform="translate({lx:.1f} {ly:.1f}) matrix(1 {T30:.5f} 0 1 0 0)"><rect class="fa gr{k}" width="{bw * C30:.1f}" height="{h:.1f}" fill="{shade(col, -.30)}"/></g>'
              f'<g transform="translate({rx:.1f} {ry:.1f}) matrix(1 {-T30:.5f} 0 1 0 0)"><rect class="fa gr{k}" width="{bw * C30:.1f}" height="{h:.1f}" fill="{shade(col, -.52)}"/></g>'
              f'<g class="tp tr{k}"><polygon points="{pts(top)}" fill="{shade(col, .12)}"/></g></g>')
        vw = s.tw(fmt(val), "b8", 15) + 14
        labels.append(f'<g class="vp vp{k}"><rect x="{tcx - vw / 2:.1f}" y="{tcy - 49:.1f}" width="{vw:.1f}" height="24" rx="12" fill="{BG}" fill-opacity=".92" stroke="{col}" stroke-opacity=".7"/>'
                      + s.T(tcx, tcy - 32, fmt(val), "b8", 15, col, "middle") + "</g>")
        nx, ny = P(u + bw / 2, v + bw, 0)
        s.add(s.T(nx - 4, ny + 20, name, "m", 10, MUTED, "middle", ls=.5))
    s.add("".join(labels))
    # rank coin
    ccx, ccy, R = 508, 250, 66
    rank, score = D["rank"], D["score"]
    s.d('<linearGradient id="gd1" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFF0B8"/><stop offset=".45" stop-color="#FFD45C"/><stop offset="1" stop-color="#B9790F"/></linearGradient>',
        '<linearGradient id="gd2" x1="1" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFE48A"/><stop offset=".55" stop-color="#F2B735"/><stop offset="1" stop-color="#C98A12"/></linearGradient>')
    s.anim(keyframes("cflip", [(0, "transform:scaleX(0)"), (5, "transform:scaleX(1)"), (45, "transform:scaleX(1)"), (50, "transform:scaleX(0)"), (55, "transform:scaleX(1)"), (95, "transform:scaleX(1)"), (100, "transform:scaleX(0)")])
           + keyframes("cfa", [(0, "opacity:1"), (49.9, "opacity:1"), (50, "opacity:0"), (99.9, "opacity:0"), (100, "opacity:1")])
           + keyframes("cfb", [(0, "opacity:0"), (49.9, "opacity:0"), (50, "opacity:1"), (99.9, "opacity:1"), (100, "opacity:0")])
           + f".coin{{transform-origin:{ccx}px {ccy}px;animation:cflip 12s ease-in-out infinite both}}.cfa{{animation:cfa 12s linear infinite both}}.cfb{{animation:cfb 12s linear infinite both}}")
    s.add(f'<ellipse cx="{ccx}" cy="{ccy + R + 22}" rx="{R * .85}" ry="9" fill="#000" fill-opacity=".45"/>')
    rim = "".join(f'<circle cx="{ccx + (R - 4.5) * math.cos(a):.1f}" cy="{ccy + (R - 4.5) * math.sin(a):.1f}" r="1.5" fill="#B9790F"/>' for a in [i * math.pi / 18 for i in range(36)])
    coin = (f'<circle cx="{ccx}" cy="{ccy + 7}" r="{R}" fill="#8A5A0C"/><circle cx="{ccx}" cy="{ccy}" r="{R}" fill="url(#gd1)"/>{rim}'
            f'<circle cx="{ccx}" cy="{ccy}" r="{R - 12}" fill="url(#gd2)" stroke="#FFF0B8" stroke-opacity=".7"/>')
    front = (s.T(ccx + 1.5, ccy + 21.5, rank, "b8", 50, "#FFF3C4", "middle") + s.T(ccx, ccy + 20, rank, "b8", 50, "#8A5A0C", "middle")
             + s.T(ccx, ccy - 32, "RANK", "m", 11, "#8A5A0C", "middle", ls=2))
    back = (s.T(ccx, ccy - 14, "SCORE", "m", 11, "#8A5A0C", "middle", ls=2) + s.T(ccx + 1.2, ccy + 21.2, fmt(score), "b8", 30, "#FFF3C4", "middle")
            + s.T(ccx, ccy + 20, fmt(score), "b8", 30, "#8A5A0C", "middle"))
    s.add(f'<g class="coin">{coin}<g class="cfa">{front}</g><g class="cfb" opacity="0">{back}</g></g>')
    s.add(s.T(ccx, ccy + R + 52, "S · A+ · A · A- · B+ · B", "m", 11, MUTED, "middle", ls=.5))
    write("04a-stats.svg", s)


# =========================================================================== CARD 4b · LANGUAGES
def card_langs(D):
    W, H = 630, 470
    s = Svg(W, H, "Most used languages · 3D donut", sample=D["sample"])
    s.add(s.title_block("Most Used Languages", None, y=52, x=28))
    cx, cy, rx, ry, hole, depth = 190, 262, 150, 88, .56, 30
    irx, iry = rx * hole, ry * hole
    langs = D["lang_pct"]
    t = -math.pi / 2
    slices = []
    for i, (name, p) in enumerate(langs):
        t1 = t + p / 100 * 2 * math.pi
        slices.append((name, p, t, t1, LANG_COLORS[i % len(LANG_COLORS)])); t = t1

    def arc(rx_, ry_, a, b):
        n = max(2, int(abs(b - a) / math.radians(2.5)) + 2)
        return [(cx + rx_ * math.cos(a + (b - a) * i / (n - 1)), cy + ry_ * math.sin(a + (b - a) * i / (n - 1))) for i in range(n)]
    P_ = lambda L: " ".join(f"{x:.1f},{y:.1f}" for x, y in L)
    s.add(f'<ellipse cx="{cx}" cy="{cy + depth + 12}" rx="{rx * .92}" ry="{ry * .8}" fill="#000" fill-opacity=".32"/>')
    s.css(".sl{transform-box:fill-box;transform-origin:center}")
    kfs, cls = "", ""
    LOOP = 9
    for i, (name, p, a, b, col) in enumerate(slices):
        o = 2 + i * 4.5
        st = [(0, "opacity:0;transform:translateY(-90px)"), (o, "opacity:0;transform:translateY(-90px)"), (o + 11, "opacity:1;transform:translateY(0)")]
        if i == 0:
            st += [(40, "transform:translateY(0)"), (47, "transform:translateY(-16px)"), (62, "transform:translateY(-16px)"), (69, "transform:translateY(0)")]
        st += [(90, "opacity:1;transform:translateY(0)"), (96, "opacity:0;transform:translateY(-50px)"), (100, "opacity:0;transform:translateY(-50px)")]
        kfs += keyframes(f"sd{i}", st); cls += f".sd{i}{{animation-name:sd{i}}}"
        body = ""
        # inner back wall (hole's far side)
        for lo, hi in ((a, min(b, 0)), (max(a, math.pi), b)):
            if hi - lo > 0.001:
                top = arc(irx, iry, lo, hi)
                body += f'<polygon points="{P_(top + [(x, y + depth) for x, y in reversed(top)])}" fill="{shade(col, -.58)}"/>'
        lo, hi = max(a, 0), min(b, math.pi)
        if hi - lo > 0.001:
            top = arc(rx, ry, lo, hi)
            body += f'<polygon points="{P_(top + [(x, y + depth) for x, y in reversed(top)])}" fill="{shade(col, -.38)}"/>'
        face = arc(rx, ry, a, b) + arc(irx, iry, b, a)
        body += f'<polygon points="{P_(face)}" fill="{col}" stroke="{BG}" stroke-width="1.6" stroke-linejoin="round"/>'
        s.add(f'<g class="sl sd{i}">{body}</g>')
    s.anim(kfs + cls + f".sl{{animation-duration:{LOOP}s;animation-iteration-count:infinite;animation-fill-mode:both;animation-timing-function:cubic-bezier(.3,1.35,.5,1)}}")
    # legend
    lx, ly0 = 372, 168
    s.add(s.T(lx, ly0 - 30, "BY BYTES · PUBLIC REPOS", "m", 11, MUTED, ls=1.2))
    for i, (name, p, a, b, col) in enumerate(slices):
        y = ly0 + i * 38
        s.add(f'<circle cx="{lx + 7}" cy="{y - 6}" r="6.5" fill="{col}"/>' + s.T(lx + 22, y, name, "b7", 16, TEXT)
              + s.T(W - 28, y, f"{p:.1f}%", "m", 15, MUTED, "end"))
    write("04b-languages.svg", s)


# =========================================================================== CARD 5 · STREAK
def card_streak(D):
    W, H = 1280, 300
    s = Svg(W, H, "Contribution streaks", sample=D["sample"])
    st = D["streak"]
    cols = [213, 640, 1067]
    rng = lambda r: f"{dstr(r[0])} – {dstr(r[1])}" if r else "no active streak"
    s.add(f'<line x1="426" y1="48" x2="426" y2="258" stroke="{BORDER}"/><line x1="853" y1="48" x2="853" y2="258" stroke="{BORDER}"/>')
    s.anim(RISE_CSS + keyframes("fl", [(0, "transform:scale(1,1) rotate(0)"), (25, "transform:scale(1.05,.95) rotate(-2.5deg)"), (50, "transform:scale(.95,1.07) rotate(1.5deg)"), (75, "transform:scale(1.03,.98) rotate(-1deg)"), (100, "transform:scale(1,1) rotate(0)")])
           + ".flame{transform-box:fill-box;transform-origin:50% 100%;animation:fl 1.6s ease-in-out infinite}")
    s.d(f'<linearGradient id="fg" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="{TANG}"/><stop offset="1" stop-color="{BUTTER}"/></linearGradient>')
    # left
    s.add('<g class="rise" style="animation-delay:.1s">' + s.T(cols[0], 160, fmt(D["lifetime_total"]), "b8", 70, SAGE, "middle")
          + s.T(cols[0], 246, "Total Contributions", "b7", 21, TEXT, "middle") + s.T(cols[0], 272, f"{dstr(D['created'])} – Present", "m", 14, MUTED, "middle") + "</g>")
    # centre ring
    r_, cy_ = 76, 138
    circ = 2 * math.pi * r_
    ratio = min(1, st["current"] / max(st["longest"], 1))
    LOOP = 9
    s.anim(keyframes("rf", [(0, f"stroke-dashoffset:{circ:.1f}"), (14, f"stroke-dashoffset:{circ * (1 - ratio):.1f}"), (90, f"stroke-dashoffset:{circ * (1 - ratio):.1f}"), (97, f"stroke-dashoffset:{circ:.1f}"), (100, f"stroke-dashoffset:{circ:.1f}")])
           + f".rf{{animation:rf {LOOP}s cubic-bezier(.3,.8,.3,1) infinite both}}")
    s.add(f'<circle cx="{cols[1]}" cy="{cy_}" r="{r_}" fill="none" stroke="{BORDER}" stroke-width="9"/>'
          f'<circle class="rf" cx="{cols[1]}" cy="{cy_}" r="{r_}" fill="none" stroke="{TANG}" stroke-width="9" stroke-linecap="round" '
          f'stroke-dasharray="{circ:.1f}" stroke-dashoffset="{circ * (1 - ratio):.1f}" transform="rotate(-90 {cols[1]} {cy_})"/>'
          f'<circle cx="{cols[1]}" cy="{cy_ - r_}" r="32" fill="{BG}"/>')
    flame = ('<g transform="translate(%.1f %.1f) scale(2.3)"><g class="flame"><path d="M12 2c1 3.5 5 5.5 5 10a5 5 0 0 1-10 0c0-2 .9-3.4 2-4.5.3 1.6 1 2.3 1.8 2.5C10.6 7.4 11 4.6 12 2z" fill="url(#fg)"/>'
             '<path d="M12 16.6a2.4 2.4 0 0 0 2.4-2.4c0-1.4-1.3-2.2-2.4-3.5-1.1 1.3-2.4 2.1-2.4 3.5a2.4 2.4 0 0 0 2.4 2.4z" fill="%s"/></g></g>') % (cols[1] - 27.6, cy_ - r_ - 22, "#FFF0B8")
    s.add(flame)
    s.add('<g class="rise" style="animation-delay:.25s">' + s.T(cols[1], cy_ + 24, str(st["current"]), "b8", 66, TANG, "middle")
          + s.T(cols[1], 246, "Current Streak", "b7", 21, TEXT, "middle") + s.T(cols[1], 272, rng(st["cur_range"]), "m", 14, MUTED, "middle") + "</g>")
    # right
    s.add('<g class="rise" style="animation-delay:.4s">' + s.T(cols[2], 160, str(st["longest"]), "b8", 70, BLUSH, "middle")
          + s.T(cols[2], 246, "Longest Streak", "b7", 21, TEXT, "middle") + s.T(cols[2], 272, rng(st["long_range"]), "m", 14, MUTED, "middle") + "</g>")
    s.add(s.T(cols[0], 106, "DAYS WITH CODE", "m", 11, MUTED, "middle", ls=1.5, op=0) if False else "")
    write("05-streak.svg", s)


# =========================================================================== CARD 6 · CONTRIBUTION TETRIS
def card_tetris(D):
    W = 1280
    PITCH, CELL = 21.2, 17.6
    gx0, gy0 = 84, 226
    H = 440
    s = Svg(W, H, "Contribution Tetris · the last year, one block per day", sample=D["sample"])
    LOOP = 16
    s.add(s.title_block("Contribution Tetris", None, y=54, x=36))
    s.add(s.T(W - 36, 52, f"{fmt(D['year_total'])} contributions in the last year", "m", 14, MUTED, "end"))
    grid = D["grid"]
    mx = max(v for _, v in grid.values()) or 1
    cx_ = lambda c: gx0 + c * PITCH
    cy_ = lambda r: gy0 + r * PITCH
    # crane frame --------------------------------------------------------------
    s.d(f'<pattern id="haz" width="12" height="12" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="12" height="12" fill="{INK}"/><rect width="6" height="12" fill="{BUTTER}"/></pattern>',
        '<linearGradient id="sw" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".55"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>')
    xl, xr = 38, cx_(52) + CELL + 28
    s.add(f'<rect x="{xl}" y="94" width="{xr - xl + 10:.1f}" height="12" rx="3" fill="#2B2E34"/><rect x="{xl}" y="102" width="{xr - xl + 10:.1f}" height="4" fill="url(#haz)" opacity=".85"/>'
          f'<rect x="{xl}" y="94" width="10" height="298" rx="3" fill="#2B2E34"/><rect x="{xr}" y="94" width="10" height="298" rx="3" fill="#2B2E34"/>'
          f'<rect x="{xl - 8}" y="388" width="26" height="8" rx="3" fill="#34373D"/><rect x="{xr - 8}" y="388" width="26" height="8" rx="3" fill="#34373D"/>')
    # months + weekdays -----------------------------------------------------------
    last_m, last_c = None, -9
    for c in range(53):
        d0 = D["first_col"] + dt.timedelta(days=c * 7)
        if (d0.day <= 7) and d0.month != last_m and c - last_c >= 3 and c <= 50:
            s.add(s.T(cx_(c), gy0 - 10, f"{d0:%b}", "m", 12, MUTED)); last_m, last_c = d0.month, c
    for r, nm in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        s.add(s.T(gx0 - 10, cy_(r) + CELL - 4, nm, "m", 11, MUTED, "end"))
    # cells + keyframes -----------------------------------------------------------
    BLOCK_Y = 168                              # top of the block held by the claw
    kfs, cls = "", ""
    cells, maskp = "", ""
    for c in range(53):
        p0 = pct(0.6 + 0.17 * c, LOOP)
        q = 84 + c * .12
        place = "opacity:1;transform:translateY(0) scale(1,1)"
        hid = "opacity:0;transform:translateY(calc(var(--d)*-1)) scale(1,1)"
        kfs += keyframes(f"cd{c}", [
            (0, hid), (p0, hid),
            (p0 + .2, "opacity:1;transform:translateY(calc(var(--d)*-1)) scale(1,1);animation-timing-function:cubic-bezier(.5,0,.9,.55)"),
            (p0 + 2.7, "opacity:1;transform:translateY(0) scale(1.12,.84);animation-timing-function:cubic-bezier(.2,.7,.3,1)"),
            (p0 + 3.8, "opacity:1;transform:translateY(-8px) scale(.97,1.05);animation-timing-function:ease-in"),
            (p0 + 4.7, "opacity:1;transform:translateY(0) scale(1.05,.95)"),
            (p0 + 5.5, "opacity:1;transform:translateY(-2px) scale(1,1)"),
            (p0 + 6.3, place), (q, place),
            (q + 1.3, "opacity:1;transform:translateY(0) scale(1.4,1.4)"), (q + 3.2, "opacity:0;transform:translateY(0) scale(0,0)"), (100, "opacity:0;transform:translateY(0) scale(0,0)")])
        cls += f".cd{c}{{animation-name:cd{c}}}"
    s.anim(kfs + cls + f".cl{{animation-duration:{LOOP}s;animation-iteration-count:infinite;animation-fill-mode:both;animation-timing-function:linear}}")
    s.css(".cl{transform-box:fill-box;transform-origin:center}")
    busiest = None
    for (c, r), (d, v) in sorted(grid.items()):
        x, y = cx_(c), cy_(r)
        cells += (f'<rect class="cl cd{c}" x="{x:.1f}" y="{y:.1f}" width="{CELL}" height="{CELL}" rx="4" fill="{HEAT[level(v, mx)]}" style="--d:{y - BLOCK_Y:.0f}px"/>')
        maskp += f"M{x:.1f} {y:.1f}h{CELL}v{CELL}h-{CELL}z"
        if busiest is None or v > busiest[2]:
            busiest = (c, r, v, d)
    s.add(f'<g>{cells}</g>')
    # sweep through the squares (mask) ----------------------------------------------
    s.d(f'<mask id="cm"><path d="{maskp}" fill="#fff"/></mask>')
    s.anim(keyframes("swp", [(0, "transform:translateX(0);opacity:0"), (60, "transform:translateX(0);opacity:0"), (61, "transform:translateX(0);opacity:1"), (74, f"transform:translateX({1180}px);opacity:1"), (75, f"transform:translateX({1180}px);opacity:0"), (100, f"transform:translateX({1180}px);opacity:0")])
           + f".swp{{animation:swp {LOOP}s ease-in-out infinite both}}")
    s.add(f'<g mask="url(#cm)"><g class="swp" opacity="0"><rect x="{gx0 - 140}" y="{gy0 - 12}" width="110" height="{7 * PITCH + 24:.0f}" fill="url(#sw)" transform="skewX(-18)"/></g></g>')
    # busiest tooltip ------------------------------------------------------------------
    bc, br, bv, bd = busiest
    tip = f"{dstr(bd)} · {bv} contributions"
    tw_ = s.tw(tip, "b7", 13) + 26
    crane_x = cx_(52) + CELL / 2                       # the trolley parks here while the tooltip is visible
    tx_ = min(max(cx_(bc) + CELL / 2 - tw_ / 2, gx0), crane_x - 34 - tw_)
    px_ = min(max(cx_(bc) + CELL / 2, tx_ + 16), tx_ + tw_ - 16)
    ty_ = gy0 - 70
    s.anim(keyframes("tip", [(0, "opacity:0;transform:translateY(8px)"), (61, "opacity:0;transform:translateY(8px)"), (64, "opacity:1;transform:translateY(0)"), (79, "opacity:1;transform:translateY(0)"), (82, "opacity:0;transform:translateY(8px)"), (100, "opacity:0")])
           + f".tip{{animation:tip {LOOP}s ease-out infinite both}}")
    s.add(f'<g class="tip"><rect x="{cx_(bc) - 2:.1f}" y="{cy_(br) - 2:.1f}" width="{CELL + 4}" height="{CELL + 4}" rx="6" fill="none" stroke="{TEXT}" stroke-width="1.6"/><line x1="{px_:.1f}" y1="{ty_ + 28}" x2="{cx_(bc) + CELL / 2:.1f}" y2="{cy_(br) - 3:.1f}" stroke="{TEXT}" stroke-opacity=".5" stroke-dasharray="2 3"/>'
          f'<rect x="{tx_:.1f}" y="{ty_}" width="{tw_:.1f}" height="28" rx="9" fill="{TEXT}"/>'
          f'<path d="M{px_ - 6:.1f} {ty_ + 28} l6 7 l6 -7z" fill="{TEXT}"/>' + s.T(tx_ + tw_ / 2, ty_ + 19, tip, "b7", 13, INK, "middle") + '</g>')
    # today pulse ------------------------------------------------------------------------
    tc = max(c for (c, r) in grid); tr = max(r for (c, r) in grid if c == tc)
    pul = [(0, "opacity:0;transform:scale(1)"), (60, "opacity:0;transform:scale(1)")]
    for k in range(4):
        b0 = 61 + k * 5.5
        pul += [(b0, "opacity:.95;transform:scale(1)"), (b0 + 4.5, "opacity:0;transform:scale(2.1)"), (b0 + 4.6, "opacity:0;transform:scale(1)")]
    pul += [(100, "opacity:0;transform:scale(1)")]
    s.anim(keyframes("tdy", pul) + f".tdy{{animation:tdy {LOOP}s ease-out infinite both}}")
    s.add(f'<rect class="fb tdy" x="{cx_(tc) - 1.5:.1f}" y="{cy_(tr) - 1.5:.1f}" width="{CELL + 3}" height="{CELL + 3}" rx="5" fill="none" stroke="{BUTTER}" stroke-width="2"/>')
    # crane --------------------------------------------------------------------------------
    c0x = cx_(0) + CELL / 2
    span = 52 * PITCH
    s.anim(keyframes("trol", [(0, "transform:translateX(0)"), (pct(.6, LOOP), "transform:translateX(0)"), (pct(.6 + .17 * 52, LOOP), f"transform:translateX({span:.1f}px)"), (81, f"transform:translateX({span:.1f}px)"),
                              (95, "transform:translateX(0);animation-timing-function:ease-in-out"), (100, "transform:translateX(0)")])
           + f".trol{{animation:trol {LOOP}s linear infinite both}}"
           + keyframes("claw", [(0, "transform:scaleX(1)"), (pct(.6, LOOP), "transform:scaleX(1)"), (82, "transform:scaleX(1)"), (84, "transform:scaleX(1)"), (100, "transform:scaleX(1)")]))
    s.add(f'<g class="trol" style="transform:translateX({span:.1f}px)"><g transform="translate({c0x:.1f} 0)">'
          f'<rect x="-24" y="84" width="48" height="18" rx="4" fill="{BUTTER}"/><rect x="-24" y="84" width="48" height="5" rx="2" fill="#FFF0B8" opacity=".8"/>'
          f'<circle cx="-14" cy="104" r="4.5" fill="{INK}"/><circle cx="14" cy="104" r="4.5" fill="{INK}"/>'
          f'<line x1="0" y1="102" x2="0" y2="{BLOCK_Y - 14}" stroke="#8A8F97" stroke-width="2.2"/>'
          f'<rect x="-8" y="{BLOCK_Y - 16}" width="16" height="10" rx="2" fill="{BUTTER}"/>'
          f'<path d="M-7 {BLOCK_Y - 8} L-{CELL / 2 + 3:.1f} {BLOCK_Y - 2} L-{CELL / 2 + 3:.1f} {BLOCK_Y + CELL * .6:.1f}" fill="none" stroke="#C9CCD2" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
          f'<path d="M7 {BLOCK_Y - 8} L{CELL / 2 + 3:.1f} {BLOCK_Y - 2} L{CELL / 2 + 3:.1f} {BLOCK_Y + CELL * .6:.1f}" fill="none" stroke="#C9CCD2" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
          f'<rect x="-{CELL / 2:.1f}" y="{BLOCK_Y}" width="{CELL}" height="{CELL}" rx="4" fill="{TANG}"/></g></g>')
    # legend -------------------------------------------------------------------------------------
    ly = gy0 + 7 * PITCH + 38
    lw = s.tw("Less", "m", 12) + s.tw("More", "m", 12) + 6 * 20 + 24
    lx = W - 36 - lw
    s.add(s.T(36, ly + 11, "one block = one day", "m", 12, MUTED))
    s.add(s.T(lx, ly + 11, "Less", "m", 12, MUTED))
    x = lx + s.tw("Less", "m", 12) + 12
    for i in range(6):
        s.add(f'<rect x="{x + i * 20:.1f}" y="{ly}" width="14" height="14" rx="3.5" fill="{HEAT[i]}"/>')
    s.add(s.T(x + 6 * 20 + 4, ly + 11, "More", "m", 12, MUTED))
    write("06-tetris.svg", s)


# =========================================================================== CARD 7 · ACTIVITY (60 DAYS)
def card_activity(D):
    W, H = 1280, 500
    s = Svg(W, H, "Contribution activity · last 60 days as a 3D ribbon", sample=D["sample"])
    days = [TODAY - dt.timedelta(days=59 - i) for i in range(60)]
    cnt = [D["days"].get(d, 0) for d in days]
    mxc = max(cnt) or 1
    x0, x1, yf, hmax = 100, 1030, 410, 225
    vx, vy = 66, -32
    dx = (x1 - x0) / 59
    hs = [max(3, c / mxc * hmax) for c in cnt]
    Pf = [(x0 + i * dx, yf - hs[i]) for i in range(60)]
    LOOP = 12
    s.add(s.title_block("Contribution Activity", "last 60 days", y=54, x=36))
    total, avg = sum(cnt), sum(cnt) / 60
    right = [("PEAK", str(mxc), BLUSH), ("AVG", f"{avg:.1f}/day", BUTTER), ("TOTAL", fmt(total), TANG)]
    xx = W - 36
    for lab, val, col in right:
        wv = s.tw(val, "b8", 22); s.add(s.T(xx, 60, val, "b8", 22, col, "end"))
        wl = s.tw(lab, "m", 12, 1); s.add(s.T(xx - wv - 8, 60, lab, "m", 12, MUTED, "end", ls=1)); xx -= wv + wl + 40
    s.d(f'<linearGradient id="rf" gradientUnits="userSpaceOnUse" x1="0" y1="{yf - hmax}" x2="0" y2="{yf}"><stop offset="0" stop-color="{TANG}"/><stop offset=".6" stop-color="#B8561F"/><stop offset="1" stop-color="#3A2314"/></linearGradient>')
    # floor ----------------------------------------------------------------------------------
    fl = [(x0 - 14, yf), (x1 + 14, yf), (x1 + 14 + vx, yf + vy), (x0 - 14 + vx, yf + vy)]
    s.add(f'<polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in fl)}" fill="#131518" stroke="{BORDER}"/>')
    for i in range(0, 60, 6):
        a = x0 + i * dx
        s.add(f'<line x1="{a:.1f}" y1="{yf}" x2="{a + vx:.1f}" y2="{yf + vy}" stroke="{BORDER}" stroke-opacity=".7"/>')
    for f_ in (.33, .66):
        s.add(f'<line x1="{x0 - 14 + vx * f_:.1f}" y1="{yf + vy * f_:.1f}" x2="{x1 + 14 + vx * f_:.1f}" y2="{yf + vy * f_:.1f}" stroke="{BORDER}" stroke-opacity=".7"/>')
    # ribbon ----------------------------------------------------------------------------------
    roofs = ""
    for i in range(59):
        r_ = ((hs[i] + hs[i + 1]) / 2 - 3) / hmax
        col = mix(BUTTER, TANG, min(1, max(0, r_ * 1.15)))
        q = [Pf[i], Pf[i + 1], (Pf[i + 1][0] + vx, Pf[i + 1][1] + vy), (Pf[i][0] + vx, Pf[i][1] + vy)]
        roofs += f'<polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in q)}" fill="{col}" stroke="{col}" stroke-width=".7" stroke-linejoin="round"/>'
    front = "M" + " L".join(f"{a:.1f},{b:.1f}" for a, b in Pf) + f" L{x1},{yf} L{x0},{yf}Z"
    endq = [(x1, yf), Pf[-1], (Pf[-1][0] + vx, Pf[-1][1] + vy), (x1 + vx, yf + vy)]
    ridge = "M" + " L".join(f"{a:.1f},{b:.1f}" for a, b in Pf)
    s.add(f'<g class="rib"><polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in endq)}" fill="#7A3A12"/>{roofs}<path d="{front}" fill="url(#rf)"/>'
          f'<path d="{ridge}" fill="none" stroke="{BUTTER}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></g>')
    s.anim(keyframes("rise3", [(0, "transform:scaleY(.001)"), (14, "transform:scaleY(1.04)"), (19, "transform:scaleY(1)"), (90, "transform:scaleY(1)"), (97, "transform:scaleY(.001)"), (100, "transform:scaleY(.001)")])
           + f".rib{{transform-origin:0px {yf}px;animation:rise3 {LOOP}s cubic-bezier(.3,.9,.3,1) infinite both}}")
    # labels ------------------------------------------------------------------------------------
    for i in range(0, 60, 10):
        s.add(s.T(x0 + i * dx, yf + 26, f"{days[i]:%b} {days[i].day}", "m", 12, MUTED, "middle"))
    s.add(s.T(x1, yf + 26, "today", "m", 12, TANG, "middle"))
    # peak tag + dot ----------------------------------------------------------------------------
    pk = max(range(60), key=lambda i: cnt[i])
    px_, py_ = Pf[pk][0] + vx / 2, Pf[pk][1] + vy / 2
    label = f"peak · {cnt[pk]} · {days[pk]:%b} {days[pk].day}"
    lw_ = s.tw(label, "b7", 14) + 24
    tx_ = min(max(px_ - lw_ / 2, 30), W - 30 - lw_)
    s.anim(keyframes("ptag", [(0, "opacity:0;transform:translateY(8px)"), (17, "opacity:0;transform:translateY(8px)"), (22, "opacity:1;transform:translateY(0)"), (90, "opacity:1;transform:translateY(0)"), (94, "opacity:0"), (100, "opacity:0")])
           + f".ptag{{animation:ptag {LOOP}s ease-out infinite both}}")
    s.add(f'<g class="ptag"><line x1="{px_:.1f}" y1="{py_ - 4:.1f}" x2="{px_:.1f}" y2="{py_ - 30:.1f}" stroke="{TEXT}" stroke-opacity=".6" stroke-dasharray="2 3"/>'
          f'<rect x="{tx_:.1f}" y="{py_ - 58:.1f}" width="{lw_:.1f}" height="28" rx="14" fill="{TEXT}"/>' + s.T(tx_ + lw_ / 2, py_ - 39, label, "b7", 14, INK, "middle") + '</g>')
    rid = [(a + vx / 2, b + vy / 2) for a, b in Pf]
    path = "M" + " L".join(f"{a:.1f},{b:.1f}" for a, b in rid)
    dot_a = ('<g><animateMotion dur="%ds" repeatCount="indefinite" path="%s" keyPoints="0;0;1;1" keyTimes="0;.25;.85;1" calcMode="linear"/>'
             '<animate attributeName="opacity" values="0;0;1;1;0;0" keyTimes="0;.249;.25;.85;.9;1" dur="%ds" repeatCount="indefinite"/>'
             '<circle r="13" fill="%s" fill-opacity=".22"/><circle r="7" fill="%s" stroke="#FFF7DC" stroke-width="2"/></g>') % (LOOP, path, LOOP, BUTTER, BUTTER)
    dot_s = f'<g transform="translate({px_:.1f} {py_:.1f})"><circle r="13" fill="{BUTTER}" fill-opacity=".22"/><circle r="7" fill="{BUTTER}" stroke="#FFF7DC" stroke-width="2"/></g>'
    s.add(s.motion(dot_a, dot_s))
    write("07-activity.svg", s)


# =========================================================================== CARD 8 · TROPHY CABINET
METALS = {"gold": ("#7A4E08", "#E0A21E", "#FFF1B0"), "silver": ("#5C6068", "#B9BDC6", "#F8F9FB"),
          "bronze": ("#5A2D12", "#C27A3E", "#F6BF92"), "none": ("#26282D", "#3F4249", "#5A5E67")}
TIER_COL = {"gold": BUTTER, "silver": "#D5D8DE", "bronze": "#E39A5E", "none": MUTED}

def card_trophies(D):
    W, H = 1280, 590
    s = Svg(W, H, "Trophy cabinet · auto-ranked 3D trophies", sample=D["sample"])
    s.add(s.title_block("Trophy Cabinet", "auto-ranked · gold / silver / bronze", y=54, x=36))
    vals = dict(commits=D["commits"], stars=D["stars"], prs=D["prs"], repos=D["repos"], followers=D["followers"], issues=D["issues"], years=D["years"])
    # shared defs ---------------------------------------------------------------------------
    s.d('<g id="tro"><rect x="-30" y="-10" width="60" height="10" rx="3" stroke="none"/><rect x="-21" y="-19" width="42" height="10" rx="3" stroke="none"/>'
        '<path d="M-7 -19L7 -19L4.5 -52L-4.5 -52Z" stroke="none"/><ellipse cx="0" cy="-35" rx="11" ry="4.5" stroke="none"/>'
        '<path d="M-39 -144L39 -144C39 -92 23 -62 0 -55C-23 -62 -39 -92 -39 -144Z" stroke="none"/>'
        '<path d="M-38 -130C-64 -130 -64 -94 -35 -86" fill="none" stroke="inherit" stroke-width="7" stroke-linecap="round"/>'
        '<path d="M38 -130C64 -130 64 -94 35 -86" fill="none" stroke="inherit" stroke-width="7" stroke-linecap="round"/>'
        '<ellipse cx="0" cy="-144" rx="39" ry="7.5" fill="#000" fill-opacity=".38" stroke="none"/></g>')
    for t, (dk, md, lt) in METALS.items():
        stops = f'<stop offset="0" stop-color="{dk}"/><stop offset=".22" stop-color="{md}"/><stop offset=".5" stop-color="{lt}"/><stop offset=".78" stop-color="{md}"/><stop offset="1" stop-color="{dk}"/>'
        base = f'gradientUnits="userSpaceOnUse" x1="-44" y1="0" x2="44" y2="0" spreadMethod="repeat"'
        anim = '' if STATIC else '<animateTransform attributeName="gradientTransform" type="translate" from="0 0" to="88 0" dur="4.5s" repeatCount="indefinite"/>'
        s.d(f'<linearGradient id="mg_{t}" {base}>{stops}{anim}</linearGradient><linearGradient id="ms_{t}" {base}>{stops}</linearGradient>')
    s.d('<linearGradient id="cone" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="%s" stop-opacity=".26"/><stop offset="1" stop-color="%s" stop-opacity=".02"/></linearGradient>' % (BUTTER, BUTTER))
    s.css(".pbf{transform-box:fill-box;transform-origin:0 50%}")
    s.anim("@keyframes fl{0%,100%{transform:translateY(0)}50%{transform:translateY(-9px)}}@keyframes spot{0%,100%{opacity:.75}50%{opacity:1}}"
           "@keyframes pbg{from{transform:scaleX(0)}to{transform:scaleX(1)}}@keyframes shd{0%,100%{transform:scale(1)}50%{transform:scale(.82)}}"
           ".fl{animation:fl 4s ease-in-out infinite}.spot{animation:spot 5s ease-in-out infinite}.pbf{animation:pbg 1.3s cubic-bezier(.2,.8,.2,1) both}"
           ".shd{transform-box:fill-box;transform-origin:center;animation:shd 4s ease-in-out infinite}")
    slot = (W - 80) / 7
    for i, (key, label, b, sv, g) in enumerate(TROPHIES):
        v = vals[key]
        tier = "gold" if v >= g else "silver" if v >= sv else "bronze" if v >= b else "none"
        nxt = {"none": (b, "bronze"), "bronze": (sv, "silver"), "silver": (g, "gold"), "gold": (None, None)}[tier]
        sx = 40 + slot * (i + .5)
        by, py = 376, 402
        s.add(f'<g class="spot" style="animation-delay:-{i * .7}s"><polygon points="{sx - 14:.1f},96 {sx + 14:.1f},96 {sx + 86:.1f},{py} {sx - 86:.1f},{py}" fill="url(#cone)"/></g>'
              f'<rect x="{sx - 22:.1f}" y="84" width="44" height="14" rx="5" fill="#2B2E34"/><ellipse cx="{sx:.1f}" cy="98" rx="14" ry="4" fill="{BUTTER}" fill-opacity=".9"/>')
        # pedestal
        top = [(sx, py - 15), (sx + 56, py), (sx, py + 15), (sx - 56, py)]
        s.add(f'<polygon points="{sx - 56:.1f},{py} {sx:.1f},{py + 15} {sx:.1f},{py + 55} {sx - 56:.1f},{py + 40}" fill="#25272C"/>'
              f'<polygon points="{sx + 56:.1f},{py} {sx:.1f},{py + 15} {sx:.1f},{py + 55} {sx + 56:.1f},{py + 40}" fill="#1A1C1F"/>'
              f'<polygon points="{" ".join(f"{a:.1f},{b_:.1f}" for a, b_ in top)}" fill="#3A3D44"/>'
              f'<ellipse cx="{sx:.1f}" cy="{py}" rx="36" ry="10" fill="{TIER_COL[tier]}" fill-opacity=".22"/>'
              f'<ellipse class="shd" style="animation-delay:-{i * .6}s" cx="{sx:.1f}" cy="{py}" rx="30" ry="8" fill="#000" fill-opacity=".45"/>')
        # trophy (cylindrical gradient slides like a turntable)
        use_a = f'<use xlink:href="#tro" fill="url(#mg_{tier})" stroke="url(#mg_{tier})"/>'
        use_s = f'<use xlink:href="#tro" fill="url(#ms_{tier})" stroke="url(#ms_{tier})"/>'
        tname = {"gold": "GOLD", "silver": "SILVER", "bronze": "BRONZE", "none": "LOCKED"}[tier]
        dk = METALS[tier][0]
        eng = (s.T(1, -108.8 + 1.2, tname, "b8", 12, METALS[tier][2], "middle", ls=1.5, op=.7) + s.T(0, -108.8, tname, "b8", 12, dk, "middle", ls=1.5))
        s.add(f'<g transform="translate({sx:.1f} {by})"><g class="fl" style="animation-delay:-{i * .55}s">{s.motion(use_a, use_s)}{eng}</g></g>')
        # labels + progress
        s.add(s.T(sx, 488, fmt(v), "b8", 28, TEXT, "middle") + s.T(sx, 512, label, "m", 11.5, MUTED, "middle", ls=1.3))
        ratio = 1 if nxt[0] is None else min(1, v / nxt[0])
        col = TIER_COL[nxt[1]] if nxt[1] else TIER_COL["gold"]
        s.add(f'<rect x="{sx - 56:.1f}" y="528" width="112" height="6" rx="3" fill="{BORDER}"/>'
              f'<rect class="pbf" style="animation-delay:{.5 + i * .12}s" x="{sx - 56:.1f}" y="528" width="{112 * ratio:.1f}" height="6" rx="3" fill="{col}"/>')
        cap = "max rank reached" if nxt[0] is None else f"{nxt[1]} at {fmt(nxt[0])}"
        s.add(s.T(sx, 556, cap, "m", 11, MUTED, "middle"))
    write("08-trophies.svg", s)


# =========================================================================== CARD 9 · ACHIEVEMENTS
GLYPHS = [
    ("shark", '<path d="M3 17c4.5 0 7.5-3.5 8.5-9.5.4-2.2.4-3.6.4-4.5 2.2 2 4.2 5 5.2 8 .6 1.8 1.8 3.8 3.9 6z"/><path d="M2 21c2.7 0 2.7-1.4 5.3-1.4s2.7 1.4 5.4 1.4 2.7-1.4 5.3-1.4 2.7 1.4 5 1.4"/>'),
    ("quick", '<path d="M13.5 2L5 13.5h6L10 22l9-12h-6.2z"/>'),
    ("yolo", '<path d="M5 19L19 5"/><path d="M10 5h9v9"/><circle cx="6" cy="18" r="1.4"/>'),
    ("galaxy", '<path d="M12 5.5a4 4 0 0 0-7 3 4 4 0 0 0 1 6.5 4 4 0 0 0 6 3.5"/><path d="M12 5.5a4 4 0 0 1 7 3 4 4 0 0 1-1 6.5 4 4 0 0 1-6 3.5"/><path d="M12 5.5v13"/>'),
    ("pair", '<circle cx="9" cy="12" r="5.2"/><circle cx="15" cy="12" r="5.2"/>'),
    ("star", '<path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/>'),
    ("arctic", '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9"/><path d="M9.5 4.5L12 7l2.5-2.5M9.5 19.5L12 17l2.5 2.5"/>'),
    ("mars", '<circle cx="12" cy="12" r="5.2"/><path d="M2.5 15.5C5 8.5 19 5.5 21.5 8.5c1.5 2.2-3 5.5-9.5 7"/>'),
    ("heart", '<path d="M12 20.5s-8-5-8-11.2A4.6 4.6 0 0 1 12 6.6a4.6 4.6 0 0 1 8 2.7c0 6.2-8 11.2-8 11.2z"/>'),
    ("sponsor", '<path d="M12 20.5s-8-5-8-11.2A4.6 4.6 0 0 1 12 6.6a4.6 4.6 0 0 1 8 2.7c0 6.2-8 11.2-8 11.2z"/>'),
    ("sourcerer", '<path d="M12 2.5l2 6.5 6.5 2-6.5 2-2 6.5-2-6.5-6.5-2 6.5-2z"/>'),
    ("developer", '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.8 5l-3.6 14"/>'),
    ("highlight", '<path d="M4 20h16M7 20V10l5-6 5 6v10"/><circle cx="12" cy="13" r="2"/>'),
]

def glyph_for(name):
    n = name.lower()
    for k, g in GLYPHS:
        if k in n:
            return g
    return '<circle cx="12" cy="12" r="8"/><path d="M12 8v8M8 12h8"/>'

def hexpts(cx, cy, r):
    return " ".join(f"{cx + r * math.cos(math.radians(-90 + 60 * k)):.1f},{cy + r * math.sin(math.radians(-90 + 60 * k)):.1f}" for k in range(6))

def card_ach(D):
    ach = [dict(a, locked=False) for a in D["achievements"][:8]]
    got = {a["name"].lower() for a in ach}
    for nm in ("Pull Shark", "YOLO", "Galaxy Brain", "Starstruck", "Pair Extraordinaire", "Arctic Code Vault Contributor", "Public Sponsor"):
        if len(ach) >= 6:
            break
        if nm.lower() not in got:
            ach.append({"name": nm, "tier": 1, "locked": True})
    n = len(ach)
    unlocked = sum(1 for a in ach if not a["locked"])
    W, H = 1280, 320
    s = Svg(W, H, "GitHub achievements", sample=D["ach_sample"])
    s.add(s.title_block("GitHub Achievements", f"{unlocked} unlocked · {n - unlocked} to earn" if n > unlocked else f"{unlocked} unlocked", y=54, x=36))
    s.css(".fb2{transform-box:fill-box;transform-origin:center}")
    s.anim("@keyframes sin{from{opacity:0;transform:rotate(-200deg) scale(.2)}to{opacity:1;transform:none}}"
           "@keyframes flip{0%,82%{transform:scaleX(1)}89%{transform:scaleX(0)}96%,100%{transform:scaleX(1)}}"
           ".spn{animation:sin 1.1s cubic-bezier(.2,1.2,.3,1) both}.flp{animation:flip 9s ease-in-out infinite}")
    slot = min(190, (W - 80) / max(n, 1))
    x0 = (W - slot * n) / 2 + slot / 2
    cols = [TANG, BUTTER, SAGE, BLUSH]
    for i, a in enumerate(ach):
        cx, cy = x0 + i * slot, 160
        col = MUTED if a["locked"] else cols[i % 4]
        gid = f"hg{i}"
        s.d(f'<linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{shade(col, .25)}"/><stop offset="1" stop-color="{shade(col, -.35)}"/></linearGradient>')
        badge = (f'<polygon points="{hexpts(cx, cy, 58)}" fill="url(#{gid})" stroke-linejoin="round"/>'
                 f'<polygon points="{hexpts(cx, cy, 49)}" fill="#17191D" stroke="{col}" stroke-opacity=".5" stroke-linejoin="round"/>'
                 f'<g transform="translate({cx - 21:.1f} {cy - 21:.1f}) scale(1.75)" fill="none" stroke="{col}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{glyph_for(a["name"])}</g>')
        if a["tier"] > 1:
            tx = f"x{a['tier']}"; cw = s.tw(tx, "b8", 14) + 16
            badge += (f'<rect x="{cx + 24:.1f}" y="{cy + 26:.1f}" width="{cw:.1f}" height="24" rx="12" fill="{col}" stroke="#17191D" stroke-width="3"/>'
                      + s.T(cx + 24 + cw / 2, cy + 43, tx, "b8", 14, INK, "middle"))
        if a["locked"]:
            s.add(f'<g opacity=".32">{badge}</g>')
        else:
            s.add(f'<g class="fb2 flp" style="animation-delay:-{i * 1.2:.1f}s"><g class="fb2 spn" style="animation-delay:{.12 * i:.2f}s">{badge}</g></g>')
        lines = wrap(a["name"], "b7", 15, slot - 20)[:2]
        for li, l in enumerate(lines):
            s.add(s.T(cx, 252 + li * 20, l, "b7", 15, MUTED if a["locked"] else TEXT, "middle", op=.7 if a["locked"] else None))
    write("09-achievements.svg", s)


# =========================================================================== CARD 10 · COMPETITIVE PROGRAMMING
SOLID = [TANG, BLUSH, SAGE, BUTTER]
SHINE_CSS = ("@keyframes shn{0%,55%{transform:translateX(-200px)}100%{transform:translateX(520px)}}@keyframes flt{0%,100%{transform:translateY(0)}50%{transform:translateY(-5px)}}"
             "@keyframes pbg{from{transform:scaleX(0)}to{transform:scaleX(1)}}@keyframes chp{from{opacity:0;transform:scale(.4)}to{opacity:1;transform:scale(1)}}"
             ".shn{animation:shn 6s ease-in-out infinite}.flt{animation:flt 4.5s ease-in-out infinite}.pbf{animation:pbg 1.4s cubic-bezier(.2,.8,.2,1) both}.chp{animation:chp .6s cubic-bezier(.2,1.4,.4,1) both}")

def solid_frame(s, col, W, H, r=24):
    s.d(f'<clipPath id="cc"><rect x="0" y="6" width="{W}" height="{H - 14}" rx="{r}"/></clipPath>',
        '<linearGradient id="shg" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".42"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>')
    s.css(".fbx{transform-box:fill-box;transform-origin:0 50%}.fbc{transform-box:fill-box;transform-origin:center}")
    s.anim(SHINE_CSS)
    return f'<rect x="0" y="6" width="{W}" height="{H - 14}" rx="{r}" fill="{col}"/>'

def shine(W, H):
    return f'<g clip-path="url(#cc)"><g class="shn"><rect x="-80" y="-10" width="70" height="{H + 20}" fill="url(#shg)" transform="skewX(-20)"/></g></g>'

def card_cp(i, p):
    W, H = 310, 296
    col = SOLID[i % 4]
    s = Svg(W, H, f"{p['name']} · competitive programming", frame=False)
    body = solid_frame(s, col, W, H)
    ic = ICONS[p["slug"]]
    body += f'<g clip-path="url(#cc)">{icon(p["slug"], W - 66, H - 100, 190, INK, "fill-opacity=\".12\"")}</g>'
    body += s.T(24, 44, "// competitive", "m", 11.5, INK, ls=1.2, op=.65)
    body += s.T(24, 88, p["name"], "b8", 30 if s.tw(p["name"], "b8", 30) < 262 else 25, INK)
    body += s.T(24, 176, fmt(p["solved"]), "b8", 76, INK)
    body += s.T(26, 207, p["label"], "m", 13, INK, op=.75)
    if p.get("extra") and "TODO" not in p["extra"]:
        body += s.T(26, 229, p["extra"], "b7", 15, INK, op=.85)
    ratio = min(1, p["solved"] / max(p["goal"], 1))
    body += f'<rect x="24" y="244" width="262" height="9" rx="4.5" fill="{INK}" fill-opacity=".16"/><rect class="fbx pbf" x="24" y="244" width="{262 * ratio:.1f}" height="9" rx="4.5" fill="{INK}"/>'
    body += s.T(24, 276, f"{fmt(p['solved'])} / {fmt(p['goal'])} goal", "m", 11, INK, op=.7)
    if p.get("sample"):
        body += s.T(W - 22, 276, "SAMPLE", "m", 10, INK, "end", ls=1.2, op=.65)
    s.add(f'<g class="flt" style="animation-delay:-{i * 1.1}s">{body}{shine(W, H)}</g>')
    write(f"10-cp-{p['key']}.svg", s)


# =========================================================================== CARD 11 · PROJECTS
def card_project(i, pr):
    W, H = 630, 250
    col = SOLID[i % 4]
    s = Svg(W, H, f"{pr['repo']} · project", frame=False)
    body = solid_frame(s, col, W, H)
    book = '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5"/>'
    body += f'<g transform="translate(26 30) scale(1.0)" fill="none" stroke="{INK}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{book}</g>'
    body += s.T(62, 52, pr["repo"], "b8", 25, INK)
    nw = s.tw(pr["repo"], "b8", 25)
    cw = s.tw("Public", "m", 11.5) + 20
    body += f'<rect x="{62 + nw + 14:.1f}" y="35" width="{cw:.1f}" height="22" rx="11" fill="none" stroke="{INK}" stroke-opacity=".6"/>' + s.T(62 + nw + 14 + cw / 2, 50, "Public", "m", 11.5, INK, "middle", op=.8)
    for li, l in enumerate(wrap(pr["desc"], "b5", 17, W - 80)[:2]):
        body += s.T(28, 100 + li * 26, l, "b5", 17, INK, op=.92)
    body += f'<line x1="28" y1="168" x2="{W - 28}" y2="168" stroke="{INK}" stroke-opacity=".18"/>'
    lw = s.tw(pr["lang"], "b7", 14) + 38
    body += (f'<rect x="28" y="188" width="{lw:.1f}" height="32" rx="16" fill="{INK}" fill-opacity=".1"/><circle cx="46" cy="204" r="6" fill="{INK}"/>' + s.T(60, 209, pr["lang"], "b7", 14, INK))
    for k, slug in enumerate(pr["tech"][:5]):
        cx = W - 28 - 18 - k * 44
        body += (f'<g class="fbc chp" style="animation-delay:{.3 + k * .1:.1f}s"><circle cx="{cx}" cy="204" r="18" fill="{INK}"/>{icon(slug, cx, 204, 20, col)}</g>')
    s.add(f'<g class="flt" style="animation-delay:-{i * 1.3}s">{body}{shine(W, H)}</g>')
    write(f"11-project-{i + 1}.svg", s)


# =========================================================================== CARD 12 · BUTTONS + FOOTER
ICONS["linkedin"] = {"title": "LinkedIn", "hex": "#4D9BE6",
    "path": "M3 1h18a2 2 0 0 1 2 2v18a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2zM7 5.6a1.9 1.9 0 1 0 0 3.8 1.9 1.9 0 0 0 0-3.8zM5.4 10.4v7.9h3.2v-7.9zM10.6 10.4v7.9h3.2v-4.1c0-1 .4-1.8 1.4-1.8s1.4.7 1.4 1.8v4.1h3.2v-4.4c0-2.4-1-3.9-3.4-3.9-1.3 0-2.3.5-2.8 1.3v-1z"}

def card_button(i, ln):
    W, H = 172, 58
    s = Svg(W, H, f"{ln['label']} link", frame=False)
    ic = ICONS[ln["slug"]]
    col = lift_brand(ic["hex"])
    lw = s.tw(ln["label"], "b7", 15.5)
    tot = 22 + 9 + lw
    x = (W - tot) / 2
    P = W - 36
    s.d(f'<linearGradient id="ug" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="{P}" y2="0" spreadMethod="repeat"><stop offset="0" stop-color="{TANG}"/><stop offset=".35" stop-color="{BUTTER}"/><stop offset=".7" stop-color="{SAGE}"/><stop offset="1" stop-color="{TANG}"/></linearGradient>',
        '<filter id="gl" x="-10%" y="-300%" width="120%" height="700%"><feGaussianBlur stdDeviation="3.2"/></filter>',
        f'<clipPath id="uc"><rect x="18" y="{H - 13}" width="{W - 36}" height="8" /></clipPath><clipPath id="uc2"><rect x="18" y="{H - 9}" width="{W - 36}" height="3" rx="1.5"/></clipPath>')
    s.anim(f"@keyframes ug{{to{{transform:translateX(-{P}px)}}}}.ug{{animation:ug 3.2s linear infinite}}")
    bar = f'<g class="ug"><rect x="18" y="{H - 9}" width="{2 * P}" height="3" fill="url(#ug)"/></g>'
    s.add(f'<rect x=".5" y=".5" width="{W - 1}" height="{H - 1}" rx="14" fill="#15171A" stroke="{BORDER}"/>'
          f'<g clip-path="url(#uc)" filter="url(#gl)" opacity=".9">{bar}</g><g clip-path="url(#uc2)">{bar}</g>'
          + icon(ln["slug"], x + 11, 25, 22, col) + s.T(x + 31, 31, ln["label"], "b7", 15.5, TEXT))
    write(f"12-btn-{ln['label'].lower()}.svg", s)

def card_footer():
    W, H = 1280, 96
    s = Svg(W, H, CFG["footer"])
    txt = CFG["footer"]
    size = 23
    adv = FONTS.w("M", "m", size)
    pre = "$ "
    total = (len(pre) + len(txt)) * adv
    x0 = (W - total) / 2
    tx = x0 + len(pre) * adv
    n = len(txt)
    LOOP = 12
    s.add(s.T(x0, 57, pre, "m", size, TANG) + s.T(tx, 57, txt, "m", size, TEXT))
    st = f"animation-timing-function:steps({n},end)"
    s.anim(keyframes("fcv", [(0, f"transform:scaleX(1);{st}"), (46, "transform:scaleX(0)"), (84, f"transform:scaleX(0);{st}"), (94, "transform:scaleX(1)"), (100, "transform:scaleX(1)")])
           + keyframes("fcu", [(0, f"transform:translateX(0);{st}"), (46, f"transform:translateX({n * adv:.1f}px)"), (84, f"transform:translateX({n * adv:.1f}px);{st}"), (94, "transform:translateX(0)"), (100, "transform:translateX(0)")])
           + f".fcv{{transform-origin:{tx + n * adv + 2:.1f}px 0;animation:fcv {LOOP}s linear infinite both}}.fcu{{animation:fcu {LOOP}s linear infinite both}}"
           + "@keyframes blink{0%,49%{opacity:1}50%,100%{opacity:0}}.blink{animation:blink 1s steps(1) infinite}")
    s.add(f'<rect class="fcv" x="{tx - 1:.1f}" y="30" width="{n * adv + 4:.1f}" height="38" fill="{BG}" style="transform:scaleX(0)"/>'
          f'<g class="fcu" style="transform:translateX({n * adv:.1f}px)"><rect class="blink" x="{tx + 1:.1f}" y="35" width="{adv * .8:.1f}" height="29" fill="{TANG}"/></g>')
    write("12-footer.svg", s)


def bust_readme():
    """Append ?v=<content hash> to every card URL in README.md so GitHub's image proxy and the browser
    cache can never serve a stale card (a changed card = a new URL)."""
    import hashlib
    readme = HERE.parent / "README.md"
    if not readme.exists() or OUT != HERE / "cards":
        return
    txt = readme.read_text(encoding="utf-8")
    def sub(m):
        f = OUT / Path(m.group(1)).name
        h = hashlib.sha1(f.read_bytes()).hexdigest()[:8] if f.exists() else "0"
        return f"{m.group(1)}?v={h}"
    new = re.sub(r"(profile/cards/[\w.-]+\.svg)(?:\?v=\w+)?", sub, txt)
    if new != txt:
        readme.write_text(new, encoding="utf-8")
        print("  README.md image URLs cache-busted")


# =========================================================================== MAIN
def main():
    print(f"STATIC={'1' if STATIC else '0'}  user={USER}")
    D = load_data()
    print("writing cards:")
    card_header(D); card_about(D); card_stack(D); card_stats(D); card_langs(D); card_streak(D)
    card_tetris(D); card_activity(D); card_trophies(D); card_ach(D)
    for i, p in enumerate(CFG["platforms"][:4]):
        card_cp(i, p)
    for i, pr in enumerate(CFG["projects"][:4]):
        card_project(i, pr)
    for i, ln in enumerate(CFG["links"][:7]):
        card_button(i, ln)
    card_footer()
    bust_readme()
    if D["sample"]:
        print("NOTE: sample data was used (no GITHUB_TOKEN / API failure). Cards are labelled SAMPLE DATA.")

if __name__ == "__main__":
    main()
