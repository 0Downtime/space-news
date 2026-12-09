#!/usr/bin/env python3
"""Build openmoon.gg's Today-in-space feed from NASA's own feeds.

Weekly job (GitHub Actions cron, no secrets): pull the official feeds, keep what
matters to someone who just won a run, prove every link is real (200 + the page's
own <title> must carry words from the headline — a redirect or a 404 never ships),
and write space-news.json for the game to read at https://0downtime.github.io/space-news/.

The game always falls back to a list shipped in its build, so this file being a
day stale is invisible, and this job failing changes nothing players see.
"""

import json
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape

FEEDS = [
    "https://www.nasa.gov/news-release/feed/",
    "https://science.nasa.gov/feed/",
]
WINDOW_DAYS = 7
MAX_ENTRIES = 6
UA = "openmoon-feed/1.0 (https://openmoon.gg; feed@giantleap.lootchest.com)"

# a finished runner cares about: things happening now in the sky or at the launch pad
KEEP = re.compile(
    r"\b(launch|rocket|spacecraft|astronaut|crew|mission|telescope|observatory|martian|mars|"
    r"moon|lunar|station|voyager|probe|satellite|comet|asteroid|meteor|eclipse|aurora|"
    r"spacewalk|docking|splashdown|return|flight|space plane|shuttle|europa|enceladus|"
    r"jupiter|saturn|webb|hubble|roman|artemis|dragon|starliner|starship|falcon)\b",
    re.I,
)
DROP = re.compile(r"\b(contract|contract award|funding|grant|hiring|job|careers?|internship|"
                  r"symposium|webinar|seminar|conference|deadline|nomination|director named|"
                  r"puzzler|quiz|contest|"
                  r"retire|statement on|hearing|budget|apod|image of the day)\b", re.I)

TRACKER = re.compile(r"[?&](utm_[a-z]+|mc_[a-z]+|igshid|fbclid|gclid)=")
WORD = re.compile(r"[a-z0-9][a-z0-9'-]+")
STOP = set("a an and are as at be but by for from has have in into is it its of on or that "
           "the their them they this to with was were will".split())


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "application/rss+xml, application/xml, text/html, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(700_000)
        return resp.geturl(), resp.status, body


def plain(html):
    return unescape(re.sub(r"<[^>]+>", " ", html)).strip()


def items_of(xml_bytes):
    """RSS <item> and Atom <entry> both, as dicts of title/link/published/description.

    Agency feeds are real-world XML: NASA's own feeds have unescaped entities and
    truncated CDATA that ElementTree refuses. Try the strict parse first, fall back
    to a tag-block scan — a slightly lossy item beats losing the whole feed.
    """
    text = xml_bytes.decode("utf-8", "replace")
    try:
        root = ET.fromstring(xml_bytes)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        out = []
        for node in list(root.iter("item")) + list(root.iter("{http://www.w3.org/2005/Atom}entry")):
            def text_of(tag):
                el = node.find("atom:" + tag, ns) if False else node.find(tag)
                if el is None:
                    el = node.find("atom:" + tag, ns)
                if el is None:
                    return ""
                return (el.text or el.get("href") or "").strip()
            link = text_of("link")
            if not link:
                el = node.find("atom:link", ns)
                link = el.get("href", "") if el is not None else ""
            out.append({"title": plain(text_of("title")), "link": link,
                        "published": text_of("pubDate") or text_of("published") or text_of("updated"),
                        "description": plain(text_of("description") or text_of("summary"))})
        if out:
            return out
    except ET.ParseError:
        pass

    def field(block, tag):
        m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", block, re.I | re.S)
        if not m:
            return ""
        v = m.group(1)
        v = re.sub(r"^\s*<!\[CDATA\[|\]\]>\s*$", "", v, flags=re.S)
        return unescape(v).strip()

    out = []
    for block in re.findall(r"<(?:item|entry)[\s>].*?</(?:item|entry)>", text, re.I | re.S):
        link = field(block, "link")
        if not link:
            m = re.search(r'<link[^>]*href="([^"]+)"', block, re.I)
            link = m.group(1) if m else ""
        out.append({"title": plain(field(block, "title")), "link": unescape(link),
                    "published": field(block, "pubDate") or field(block, "published") or field(block, "updated"),
                    "description": plain(field(block, "description") or field(block, "summary"))})
    return out


def content_words(text):
    return {w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 3}


def page_title(fetchable_url):
    try:
        _, _, body = fetch(fetchable_url)
    except Exception:  # noqa: BLE001 — any failure means this entry does not ship
        return None
    m = re.search(rb"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    return plain(m.group(1).decode("utf-8", "replace"))[:400] if m else ""


def build(now):
    cutoff = now - timedelta(days=WINDOW_DAYS)
    seen, entries = set(), []
    for feed in FEEDS:
        try:
            _, _, body = fetch(feed)
            items = items_of(body)
        except Exception as e:  # noqa: BLE001 — one dead feed must not kill the week
            print(f"WARN feed failed: {feed}: {e}", file=sys.stderr)
            continue
        for it in items:
            try:
                when = parsedate_to_datetime(it["published"]).astimezone(timezone.utc)
            except Exception:  # noqa: BLE001
                continue
            title = re.sub(r"\s+", " ", it["title"]).strip()
            link = TRACKER.sub("", it["link"]).split("#")[0]
            if not title or not link.startswith("https://") or when < cutoff:
                continue
            if not KEEP.search(title) or DROP.search(title) or link in seen:
                continue
            seen.add(link)
            final_url, status, page_title_text = None, None, None
            try:
                final_url, status, _ = fetch(link)
                page_title_text = page_title(link)
            except Exception as e:  # noqa: BLE001
                print(f"skip (link unreachable): {link}: {e}", file=sys.stderr)
                continue
            if status != 200 or page_title_text is None:
                print(f"skip (not 200): {link} [{status}]", file=sys.stderr)
                continue
            # the promise the card makes: the page's own title must carry the headline's
            # own rare words, so a redirect to a landing page or a soft error page fails
            if not content_words(title) & content_words(page_title_text):
                print(f"skip (title mismatch): {link} -> {page_title_text[:80]!r}", file=sys.stderr)
                continue
            desc = re.sub(r"\s+", " ", it["description"]).strip()
            sentence = re.split(r"(?<=[.!?])\s+", desc)[0] if desc else ""
            line = sentence if 20 < len(sentence) <= 150 and content_words(sentence) & content_words(title) else ""
            entries.append({"id": "feed-" + re.sub(r"[^a-z0-9]+", "-", link.lower()).strip("-")[:70],
                            "date": when.strftime("%Y-%m-%d"), "title": title[:100], "line": line,
                            "link": {"label": "Read it at NASA", "href": final_url,
                                     "expect": sorted(content_words(title))[:6]}})
    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries[:MAX_ENTRIES]


if __name__ == "__main__":
    now = datetime.now(timezone.utc)
    entries = build(now)
    if len(entries) < 2:
        # a thin week is normal; refuse to publish a near-empty feed so the game keeps
        # its shipped fallback (which carries last week's verified stories)
        print(f"REFUSE: only {len(entries)} verified entries this week — leaving the published feed alone")
        sys.exit(0)
    doc = {"updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "entries": entries}
    with open("space-news.json", "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"wrote space-news.json: {len(entries)} entries")
    for e in entries:
        print(" -", e["date"], e["title"][:60], "->", e["link"]["href"])
