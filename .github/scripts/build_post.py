#!/usr/bin/env python3
"""
Build a single Indieformer post page from Beehiiv post metadata + HTML content.

Pure library — no API calls. Consumed by build_notes.py which fetches data
from the Beehiiv API and feeds it in. Also runnable standalone for testing:
    python3 .github/scripts/build_post.py POST_CONTENT_FILE.html

The page chrome (nav, footer, color tokens, fonts) is kept in lock-step with
notes/index.html so editorial styling decisions only happen in one place.
"""
import os
import re
import json
import html as html_lib
from datetime import datetime, timezone


# ─────────────────────────────────────────────────────────────────────────────
# Sanitization — strip everything Beehiiv-flavoured that shouldn't ship
# ─────────────────────────────────────────────────────────────────────────────

# Sign-off boundary markers — first match wins. We strip from the start of the
# enclosing element (paragraph or preceding <hr>) onward.
SIGNOFF_MARKERS = [
    # Frontline sign-off — keep the "The Indieformer Team" line as closer,
    # strip everything that follows.
    {"pattern": r'id="the-indieformer-team"', "mode": "after_p"},
    # Indievelopment / Showcase sign-off
    {"pattern": r'>\s*Come find us\s*—', "mode": "from_preceding_hr_or_p"},
    # Frontline alt phrasing (older posts)
    {"pattern": r'>\s*Thanks for reading\s*—', "mode": "from_preceding_p"},
    # Footer guides line (catches stragglers)
    {"pattern": r"We[’']ve also put together a few free guides", "mode": "from_preceding_p"},
]

# Always strip the Beehiiv "Powered by beehiiv" footer block.
BEEHIIV_FOOTER_RE = re.compile(
    r"<div class=['\"]beehiiv__footer['\"]>.*?</div>", re.DOTALL
)


_DIV_TAG_RE = re.compile(r"<(/?)div\b[^>]*>", re.IGNORECASE)


def _extract_wrapped(content: str, open_pattern: str) -> str | None:
    """Find the open tag matching `open_pattern` and return everything inside
    its balanced-div close. Returns None if the open tag isn't found."""
    m = re.search(open_pattern, content)
    if not m:
        return None
    inner_start = m.end()
    depth = 1
    for tag in _DIV_TAG_RE.finditer(content, inner_start):
        if tag.group(1) == "/":
            depth -= 1
            if depth == 0:
                return content[inner_start:tag.start()].strip()
        else:
            depth += 1
    # didn't balance — return what we have
    return content[inner_start:].strip()


def _strip_beehiiv_wrappers(content: str) -> str:
    """Extract just the article body. Beehiiv returns content in two shapes:

    1. RSS feed-style: wrapped in <div class='beehiiv'><div class='beehiiv__body'>…
       (this is what the public RSS feed publishes and was what earlier
       versions of this script were calibrated against)
    2. Current API standalone web page (content.free.web): a full HTML
       document with <div class='rendered-post'> containing
       <div id='web-header'> (duplicated title/subtitle/byline/share-
       buttons/hero — all of which we already render natively) and
       <div class='content-blocks'>…ACTUAL ARTICLE…</div>.

    We probe for content-blocks first (current API). Falls back to
    beehiiv__body (RSS), then to raw content."""
    for pattern in (
        # Current API: <div id='content-blocks'> inside <div class='rendered-post'>
        r"<div\b[^>]*\bid=['\"]content-blocks['\"][^>]*>",
        # RSS feed shape: <div class='beehiiv'><div class='beehiiv__body'>
        r"<div\b[^>]*\bclass=['\"][^'\"]*\bbeehiiv__body\b[^'\"]*['\"][^>]*>",
    ):
        inner = _extract_wrapped(content, pattern)
        if inner is not None:
            return inner
    return content.strip()


def _strip_leading_eyebrow_and_title(body: str) -> str:
    """
    Remove the in-body <h6 class="heading">EYEBROW</h6> and the first
    <h1>/<h2 class="heading">TITLE</h1> that follows it. These are rendered
    natively in the page header instead.
    """
    body = re.sub(r'^\s*<h6\s+class="heading"[^>]*>.*?</h6>\s*', '', body, count=1, flags=re.DOTALL)
    body = re.sub(r'^\s*<h[12]\s+class="heading"[^>]*>.*?</h[12]>\s*', '', body, count=1, flags=re.DOTALL)
    return body


def _strip_signoff(body: str) -> str:
    """Find the first sign-off marker and strip everything from there to end."""
    for marker in SIGNOFF_MARKERS:
        m = re.search(marker["pattern"], body)
        if not m:
            continue
        idx = m.start()
        mode = marker["mode"]
        if mode == "after_p":
            # Find the start of the marker's enclosing element AND keep through its </p>
            # then strip everything after.
            p_end = body.find("</p>", idx) + 4
            return body[:p_end].rstrip()
        if mode == "from_preceding_hr_or_p":
            # Walk back from idx to find the immediately preceding <hr ... or <p ...
            # whichever is closer, and strip from there. Prefer collecting any
            # consecutive <hr class="content_break"> sequence too.
            p_start = body.rfind("<p", 0, idx)
            # walk back over trailing <hr class="content_break"> just before p_start
            cut = p_start
            while True:
                m2 = re.search(r'<hr\s+class="content_break"[^>]*>\s*$', body[:cut])
                if not m2:
                    break
                cut = m2.start()
            return body[:cut].rstrip()
        if mode == "from_preceding_p":
            p_start = body.rfind("<p", 0, idx)
            return body[:p_start].rstrip()
    return body


def _strip_utm(body: str) -> str:
    """Drop utm_* query params from every href in the body."""
    def repl(m):
        url = m.group(1)
        if "?" in url:
            base, qs = url.split("?", 1)
            kept = "&".join(p for p in qs.split("&") if not p.startswith("utm_"))
            url = base + ("?" + kept if kept else "")
        return f'href="{url}"'

    return re.sub(r'href="([^"]+)"', repl, body)


WAYPOINT_RE = re.compile(r"waypoint\.indieformer\.com", re.IGNORECASE)


_CUSTOM_HTML_OPEN_RE = re.compile(
    r"<div\b[^>]*\bclass=['\"][^'\"]*\bcustom_html\b[^'\"]*['\"][^>]*>",
    re.IGNORECASE,
)

_TABLE_TAG_RE = re.compile(r"<(/?)table\b[^>]*>", re.IGNORECASE)
_TABLE_OPEN_RE = re.compile(r"<table\b[^>]*>", re.IGNORECASE)


def _strip_blocks_containing(
    body: str,
    patterns: list,
    open_re,
    tag_re,
    close_tag_len: int,
) -> str:
    """Generic walker: find each block opened by `open_re`, balance with
    `tag_re`, and drop any whose inner content matches any pattern."""
    pattern_res = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in patterns]
    out_parts = []
    pos = 0
    while True:
        opener = open_re.search(body, pos)
        if not opener:
            out_parts.append(body[pos:])
            break
        end_pos = None
        depth = 1
        for tag in tag_re.finditer(body, opener.end()):
            if tag.group(1) == "/":
                depth -= 1
                if depth == 0:
                    end_pos = tag.end()
                    break
            else:
                depth += 1
        if end_pos is None:
            out_parts.append(body[pos:])
            break
        inner = body[opener.end():end_pos - close_tag_len]
        if any(pr.search(inner) for pr in pattern_res):
            out_parts.append(body[pos:opener.start()])
        else:
            out_parts.append(body[pos:end_pos])
        pos = end_pos
    return "".join(out_parts)


def _strip_custom_html_blocks_containing(body: str, patterns: list) -> str:
    """Walk the body, find every <div class='custom_html'> block, and drop
    any whose inner content matches any of the given regex patterns. Used
    for Beehiiv polls and Waypoint promo widgets — they're always rendered
    in custom_html containers we can identify reliably."""
    pattern_res = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in patterns]

    out_parts = []
    pos = 0
    while True:
        opener = _CUSTOM_HTML_OPEN_RE.search(body, pos)
        if not opener:
            out_parts.append(body[pos:])
            break

        # Find matching </div> via depth-tracking
        end_pos = None
        depth = 1
        for tag in _DIV_TAG_RE.finditer(body, opener.end()):
            if tag.group(1) == "/":
                depth -= 1
                if depth == 0:
                    end_pos = tag.end()
                    break
            else:
                depth += 1
        if end_pos is None:
            # unbalanced — bail safely
            out_parts.append(body[pos:])
            break

        inner = body[opener.end():end_pos - 6]  # exclude the closing </div>
        if any(pr.search(inner) for pr in pattern_res):
            # Drop this block entirely
            out_parts.append(body[pos:opener.start()])
        else:
            # Keep this block
            out_parts.append(body[pos:end_pos])
        pos = end_pos

    return "".join(out_parts)


def _strip_waypoint(body: str) -> str:
    """Remove every Waypoint reference. Waypoint is the deprecated curator
    tracker; under the new publisher identity, no mention of it should
    leak through. Strips:
      1. Any <div class='custom_html'> block containing the word Waypoint
         (catches the 'Browse on Waypoint' button promo and the Waypoint
         CTA cards).
      2. Any <p> containing the word Waypoint (catches preamble text like
         'Every game above came from Waypoint…' even when the URL has
         been removed upstream).
      3. Any standalone <button> with Waypoint in its text.
      4. Any <a href> pointing at waypoint.indieformer.com — link removed
         entirely (not just unwrapped — the surrounding text usually only
         exists to label the link)."""
    out = body

    # 1. Strip custom_html blocks that mention Waypoint at all
    out = _strip_custom_html_blocks_containing(out, [r'\bWaypoint\b'])

    # 2. Paragraphs containing 'Waypoint' as a word
    out = re.sub(
        r'<p\b[^>]*>(?:(?!</p>).)*?\bWaypoint\b.*?</p>',
        '',
        out,
        flags=re.IGNORECASE | re.DOTALL,
    )

    # 3. Standalone buttons (in case any escape the custom_html sweep)
    out = re.sub(
        r'<button\b[^>]*>(?:(?!</button>).)*?\bWaypoint\b.*?</button>',
        '',
        out,
        flags=re.IGNORECASE | re.DOTALL,
    )

    # 4. Any leftover <a href="…waypoint.indieformer.com…">…</a>: remove entirely
    out = re.sub(
        r'<a[^>]+href="[^"]*waypoint\.indieformer\.com[^"]*"[^>]*>.*?</a>',
        '',
        out,
        flags=re.DOTALL,
    )

    return out


def _strip_polls(body: str) -> str:
    """Remove every Beehiiv poll widget. Beehiiv emits polls in two layouts:
    1. Custom-html div container (older posts / inline votes)
    2. Email-style <table> with 'HOW DID THIS ISSUE HIT YOU?' headings
       (wrap-up posts — Showcase / Indievelopment endings)
    Both contain at least one <a href> pointing at beehiiv.com/polls/.
    We sweep both wrapper types."""
    patterns = [r'beehiiv\.com/polls/']
    body = _strip_custom_html_blocks_containing(body, patterns)
    body = _strip_blocks_containing(
        body, patterns, _TABLE_OPEN_RE, _TABLE_TAG_RE, close_tag_len=8
    )
    return body


_BEEHIIV_LINK_RE = re.compile(
    r'<a\b[^>]*\bhref="https?://(?!media\.)([^"/]*\.)?beehiiv\.com([^"]*)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL)
_BUTTON_BLOCK_RE = re.compile(
    r'<div\b[^>]*>\s*(<a\b[^>]*>\s*<button\b[^>]*>[^<]*</button>\s*</a>)\s*</div>', re.IGNORECASE)
_OWN_PUB_ID = "46dc4e51-4f9d-4b04-80e5-a5714a53bc93"


def _strip_beehiiv_links(body: str) -> str:
    """Nothing on the site links to beehiiv.

    One-click sign-up links only work inside an email, so ours become a link to
    the homepage form. Links to our own issues go to the copy under /notes/.
    Other beehiiv buttons are removed, and other text links keep their words."""
    def link(m):
        host, path, inner = (m.group(1) or "").lower(), m.group(2), m.group(3)
        if _OWN_PUB_ID in path:
            inner = re.sub(r"(<button\b[^>]*>)[^<]*", r"\1Get the next issue", inner)
            return f'<a href="/#hero">{inner}</a>'
        if host == "indieformer.":
            issue = re.match(r"/p/([\w-]+)", path)
            return f'<a href="/notes/{issue.group(1) + "/" if issue else ""}">{inner}</a>'
        return inner

    def button(m):
        a = _BEEHIIV_LINK_RE.fullmatch(m.group(1))
        ours = a and (_OWN_PUB_ID in a.group(2) or (a.group(1) or "").lower() == "indieformer.")
        return "" if a and not ours else m.group(0)

    return _BEEHIIV_LINK_RE.sub(link, _BUTTON_BLOCK_RE.sub(button, body))


def _lazy_load_images(body: str) -> str:
    """Add loading='lazy' + decoding='async' to every <img> in the body that
    doesn't already specify them. Body images are below the hero — lazy is
    safe and noticeably reduces initial paint cost on long Indievelopment
    posts that pack 30+ Steam thumbnails."""
    def repl(m):
        tag = m.group(0)
        if "loading=" not in tag:
            tag = tag[:-1] + ' loading="lazy"' + tag[-1]
        if "decoding=" not in tag:
            tag = tag[:-1] + ' decoding="async"' + tag[-1]
        return tag
    return re.sub(r'<img\b[^>]*>', repl, body)


def sanitize_body(content_html: str) -> str:
    """Run every cleanup pass on raw Beehiiv content HTML."""
    body = _strip_beehiiv_wrappers(content_html)
    body = BEEHIIV_FOOTER_RE.sub("", body)
    body = _strip_leading_eyebrow_and_title(body)
    body = _strip_signoff(body)
    body = _strip_utm(body)
    body = _strip_polls(body)        # strip Beehiiv poll widgets
    body = _strip_waypoint(body)     # strip Waypoint promos (must run after polls
                                     # so the Waypoint block-strip doesn't trip on
                                     # any shared parent container)
    body = _strip_beehiiv_links(body)   # after polls, which match on beehiiv URLs
    body = _lazy_load_images(body)
    # The 'line-height:1.6' rule is hoisted into the shared stylesheet — drop it.
    body = re.sub(
        r'<style>\s*p span\[style\*="font-size"\]\s*\{\s*line-height:\s*1\.6;?\s*\}\s*</style>',
        "", body)
    # Beehiiv re-emits the SAME <style> block (embed widgets etc.) once per
    # element — 20-40x/page. Keep the first copy of each unique block, drop
    # the identical repeats (declarative CSS, so collapsing is behaviour-safe).
    _seen = set()
    def _dedup_style(m):
        key = re.sub(r"\s+", " ", m.group(1)).strip()
        if key in _seen:
            return ""
        _seen.add(key)
        return m.group(0)
    body = re.sub(r"<style[^>]*>(.*?)</style>", _dedup_style, body, flags=re.DOTALL)
    # collapse runs of blank lines
    body = re.sub(r"\n\s*\n\s*\n+", "\n\n", body)
    return body.strip()


# ─────────────────────────────────────────────────────────────────────────────
# Page template
# ─────────────────────────────────────────────────────────────────────────────

CATEGORY_BACK = {
    "publog":   ("/notes/",          "All notes"),
    "frontline": ("/notes/frontline/", "All Frontline"),
    "archive":  ("/notes/archive/",  "All Archive"),
}

PAGE_CSS = """  :root {
    --emerald: #28E291; --coral: #F78154; --periwinkle: #9381FF;
    --shadow: #262730; --shadow-mid: #2F3040;
    --text-primary: #F0EEE8; --text-secondary: #C9C7B8; --text-tertiary: #8B8970;
    --border: rgba(255, 255, 255, 0.08); --border-mid: rgba(255, 255, 255, 0.16);
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { min-height: 100%; }
  body {
    position: relative;
    background: var(--shadow);
    background-image: radial-gradient(circle, rgba(255,255,255,0.045) 1px, transparent 1.4px);
    background-size: 26px 26px;
    font-family: 'Sora', Arial, sans-serif;
    color: var(--text-primary);
    -webkit-font-smoothing: antialiased;
    padding: 28px 20px;
    overflow-x: clip;
  }


  .site-nav { display: flex; align-items: center; justify-content: space-between; max-width: 1000px; margin: 0 auto; padding: 14px 56px; position: relative; z-index: 4; }
  a.brand { display: inline-flex; align-items: center; text-decoration: none; transition: opacity 0.2s ease; }
  a.brand img { display: block; height: 40px; width: 40px; }
  a.brand:hover { opacity: 0.82; }
  .primary-nav { display: flex; gap: 26px; align-items: center; }
  .primary-nav a { font-family: 'Sora'; font-size: 15px; font-weight: 500; color: var(--text-secondary); text-decoration: none; position: relative; transition: color 0.2s; }
  .primary-nav a:hover { color: var(--text-primary); }
  .primary-nav a.current { color: var(--text-primary); }
  .primary-nav a.current::after { content: ''; position: absolute; left: 0; right: 0; bottom: -7px; height: 2px; background: var(--emerald); border-radius: 2px; }

  /* ── Post header ───────────────────────────────────────── */
  .post-header { max-width: 720px; margin: 0 auto; padding: 32px 56px 18px; position: relative; z-index: 2; }
  .back-link { display: inline-block; margin-bottom: 22px; font-size: 14px; color: var(--text-tertiary); text-decoration: none; transition: color 0.2s; }
  .back-link:hover { color: var(--text-primary); }
  .post-meta {
    display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap;
    font-size: 13px; color: var(--text-tertiary);
    border-top: 1px solid var(--border); padding-top: 14px; margin-top: 20px;
  }
  .post-title { font-size: clamp(34px, 5vw, 50px); font-weight: 800; line-height: 1.08; letter-spacing: -0.025em; margin-bottom: 14px; }
  .post-subtitle { font-size: 18px; line-height: 1.55; color: var(--text-secondary); margin-bottom: 18px; }
  .post-hero {
    margin: 22px 0 6px;
    border-radius: 8px; overflow: hidden;
    border: 1px solid var(--border);
    background: var(--shadow-mid);
  }
  .post-hero img { display: block; width: 100%; height: auto; aspect-ratio: 1200 / 630; object-fit: cover; }

  /* ── Post body — scopes Beehiiv content to fit our design ── */
  .post-content {
    max-width: 720px; margin: 0 auto; padding: 24px 56px 8px;
    font-family: 'Sora', Arial, sans-serif; color: var(--text-primary);
    line-height: 1.7; font-size: 17px; position: relative; z-index: 2;
  }
  /* Beehiiv hardcodes 'DM Sans' as inline style on every paragraph & list
     item, which beats our class-level rule. Force Sora with !important
     across the elements Beehiiv touches. Embed-card text inherits Sora
     from the card's own inline style so we don't need to touch .custom_html. */
  .post-content .paragraph, .post-content p,
  .post-content li, .post-content ul, .post-content ol,
  .post-content figcaption, .post-content td, .post-content th {
    font-family: 'Sora', Arial, sans-serif !important;
  }
  .post-content .paragraph, .post-content p {
    margin: 0 0 1.1em; color: var(--text-secondary); line-height: 1.7;
  }
  .post-content .heading, .post-content h2, .post-content h3, .post-content h4, .post-content h5, .post-content h6 {
    font-family: 'Sora' !important; color: var(--text-primary); line-height: 1.25; letter-spacing: -0.01em; margin: 2em 0 0.6em;
  }
  .post-content h2, .post-content h2.heading { font-size: 28px; font-weight: 700; }
  .post-content h3, .post-content h3.heading { font-size: 22px; font-weight: 700; }
  .post-content h4, .post-content h4.heading { font-size: 18px; font-weight: 600; color: var(--periwinkle); }
  .post-content h6, .post-content h6.heading { font-size: 14px; font-weight: 700; }

  /* Only restyle Beehiiv's inline-text links — embed cards keep their own styles */
  .post-content .link { color: var(--coral) !important; text-decoration: underline; text-decoration-color: rgba(247, 129, 84, 0.35); text-decoration-thickness: 1px; text-underline-offset: 0.2em; transition: color 0.2s, text-decoration-color 0.2s; }
  .post-content .link:hover { color: var(--text-primary) !important; text-decoration-color: var(--text-primary); }
  .post-content em, .post-content i { color: var(--text-secondary); }

  /* Images */
  .post-content .image { margin: 28px 0; }
  .post-content .image__image, .post-content img { max-width: 100%; height: auto; display: block; border-radius: 6px; border: 1px solid var(--border); }
  .post-content .image__source { display: block; margin-top: 8px; font-size: 13px; color: var(--text-tertiary); font-style: italic; }
  .post-content .image__source_text p { margin: 0; color: var(--text-tertiary); font-style: italic; }

  /* Blockquote — only style inner element so nested wrappers don't double up */
  .post-content .blockquote { margin: 28px 0; padding: 0; border: none; background: none; }
  .post-content blockquote, .post-content .blockquote__quote {
    display: block; margin: 0; padding: 6px 0;
    color: var(--text-primary); font-family: 'Caveat', cursive;
    font-size: 24px; line-height: 1.4; font-style: normal;
  }

  /* Dividers — handle both <hr class="content_break"> and <div class="content_break"> */
  .post-content hr.content_break { border: none; border-top: 1px solid var(--border); height: 0; margin: 36px 0; }
  .post-content div.content_break { height: 1px; background: var(--border); margin: 36px 0; }

  /* Embed cards (link previews) */
  .post-content .embed { display: block; border: 1px solid var(--border-mid); border-radius: 10px; overflow: hidden; margin: 28px 0; background: var(--shadow-mid); transition: border-color 0.2s; }
  .post-content .embed:hover { border-color: var(--emerald); }
  .post-content .embed__image { display: block; }
  .post-content .embed__image img { border-radius: 0; border: none; }
  .post-content .embed__content { padding: 14px 18px; }
  .post-content .embed__title { font-weight: 700; margin-bottom: 4px; color: var(--text-primary); }
  .post-content .embed__description { font-size: 14px; color: var(--text-secondary); margin-bottom: 6px; line-height: 1.5; }
  .post-content .embed__url { font-size: 12px; color: var(--text-tertiary); }
  .post-content .embed__link { display: block; color: inherit !important; border: none; text-decoration: none; }

  /* Hide any Beehiiv footer leakage */
  .post-content .beehiiv__footer { display: none !important; }

  /* ── Footer ──────────────────────────────────────────────── */
  .site-footer {
    max-width: 1000px; margin: 60px auto 0; padding: 44px 56px 28px;
    border-top: 1px solid var(--border);
    display: grid; grid-template-columns: 1.5fr 1fr 1fr 1fr; gap: 40px;
    font-size: 14px; line-height: 1.65; color: var(--text-secondary);
    position: relative; z-index: 2;
  }
  .footer-col.brand-col { display: flex; flex-direction: column; gap: 14px; align-items: flex-start; }
  .footer-logo { flex: 0 0 auto; height: 32px; width: auto; display: block; }
  .footer-col.brand-col p { flex: 1; margin: 0; line-height: 1.65; color: var(--text-secondary); }
  .footer-label { font-family: 'Caveat'; font-size: 22px; color: var(--text-tertiary); margin-bottom: 6px; transform: rotate(-1deg); display: inline-block; }
  .footer-col ul { list-style: none; }
  .footer-col li { margin-bottom: 6px; }
  .footer-col a { color: var(--text-secondary); text-decoration: underline; text-decoration-color: transparent; text-decoration-thickness: 1px; text-underline-offset: 0.2em; transition: color 0.2s, text-decoration-color 0.2s; }
  .footer-col a:hover { color: var(--text-primary); text-decoration-color: var(--text-primary); }
  .footer-meta { grid-column: 1 / -1; border-top: 1px solid var(--border); margin-top: 22px; padding-top: 18px; font-size: 13px; color: var(--text-tertiary); }
  .footer-meta a { color: var(--text-tertiary); border-bottom: 1px solid transparent; text-decoration: none; }
  .footer-meta a:hover { color: var(--text-primary); border-bottom-color: var(--text-primary); }

  @keyframes fade { from { opacity: 0; } to { opacity: 1; } }

  @media (max-width: 820px) {
    body { padding: 20px 14px; }
    .post-header, .post-content { padding-left: 24px; padding-right: 24px; }
    .site-nav { padding: 10px 24px; flex-wrap: wrap; gap: 12px 18px; }
    .primary-nav { gap: 18px; }
    .primary-nav a { font-size: 14px; }
    .site-footer { grid-template-columns: 1fr; gap: 28px; padding: 36px 24px 24px; margin-top: 48px; }
    .post-content { font-size: 16px; }
  }

  .social-icons { display: flex; gap: 12px; align-items: center; margin-top: 2px; }
  .social-icons a {
    color: var(--text-tertiary) !important;
    border: none !important;
    border-bottom: none !important;
    text-decoration: none !important;
    display: inline-flex; align-items: center; justify-content: center;
    transition: color 0.2s ease, transform 0.2s ease;
  }
  .social-icons a:hover { color: var(--text-primary) !important; transform: translateY(-2px); }
  .social-icons svg { display: block; }

  /* hoisted from per-post Beehiiv content (it repeated this inline 20-40x/page) */
  p span[style*="font-size"] { line-height: 1.6; }

/* keyboard focus: the site set none, so the UA default was the only ring. */
:focus-visible{outline:3px solid #F0EEE8;outline-offset:2px;border-radius:3px}
/* respect a reduced-motion preference */
@media (prefers-reduced-motion: reduce){
  *,*::before,*::after{animation-duration:.01ms !important;animation-iteration-count:1 !important;transition-duration:.01ms !important;scroll-behavior:auto !important}
}
/* gate 34: the root box needs it too, not just body */
html{overflow-x:clip}
"""

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="referrer" content="strict-origin-when-cross-origin">
<title>{title_html_escaped} — Indieformer</title>

<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="icon" type="image/x-icon" href="/favicon.ico">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">

<!-- Warm up DNS+TLS for the origins every page hits — fonts + Beehiiv image CDN. -->
<link rel="preconnect" href="https://media.beehiiv.com" crossorigin>
<link rel="stylesheet" href="/fonts/fonts.css">

<meta name="description" content="{description}">
<link rel="canonical" href="{canonical_url}">
<meta name="robots" content="index, follow">
<script type="application/ld+json">{blogposting_jsonld}</script>
<script type="application/ld+json">{breadcrumb_jsonld}</script>

<meta property="og:type" content="article">
<meta property="og:site_name" content="Indieformer">
<meta property="og:title" content="{og_title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical_url}">
<meta property="og:image" content="{og_image}">
<meta property="article:published_time" content="{date_iso}">
<meta property="article:section" content="{tag_slug}">

<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{og_title}">
<meta name="twitter:description" content="{description}">
<meta name="twitter:image" content="{og_image}">

<link rel="stylesheet" href="/notes-post.css">
</head>
<body>

<header class="site-nav" data-shared-nav></header>

<section class="post-header">
  <a href="{back_url}" class="back-link">← {back_label}</a>
  <h1 class="post-title">{post_title_html_escaped}</h1>
  <p class="post-subtitle">{subtitle_html_escaped}</p>
  <figure class="post-hero">
    <img src="{og_image}" alt="{post_title_html_escaped}" loading="eager" width="1200" height="630">
  </figure>
  <div class="post-meta">
    <time datetime="{date_iso}">{date_human}</time>
  </div>
</section>

<article class="post-content">
{body}
</article>

<footer class="site-footer" data-shared-footer></footer>

<script src="/site-chrome.js" defer></script>
</body>
</html>
"""


# ─────────────────────────────────────────────────────────────────────────────
# Builder
# ─────────────────────────────────────────────────────────────────────────────

def parse_issue_label(title: str):
    """Given e.g. '#75 | Too niche, said everyone' return ('Too niche, said everyone', '#75').
    If no leading '#N |', the full title is the post title and the issue label is empty."""
    m = re.match(r"^\s*(#\d+)\s*\|\s*(.+?)\s*$", title)
    if m:
        return m.group(2).strip(), m.group(1).strip()
    return title.strip(), ""


def build_post_page(
    *,
    title: str,
    subtitle: str,
    slug: str,
    tag_slug: str,
    date_iso: str,
    og_image: str,
    content_html: str,
    category: str,          # 'publog' | 'frontline' | 'archive'
    out_root: str,
) -> str:
    """
    Write notes/<slug>/index.html. Returns the absolute path of the file written.
    """
    post_title, issue_label = parse_issue_label(title)

    # Human date
    try:
        dt = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
        date_human = dt.strftime("%-d %b %Y")
        date_iso_norm = dt.date().isoformat()
    except Exception:
        date_human = date_iso
        date_iso_norm = date_iso

    back_url, back_label = CATEGORY_BACK.get(category, CATEGORY_BACK["publog"])

    body = sanitize_body(content_html)

    canonical_url = f"https://indieformer.com/notes/{slug}/"
    description = subtitle.strip() or post_title
    og_title = f"{issue_label} | {post_title}" if issue_label else post_title
    title_for_tab = og_title

    blogposting_jsonld = json.dumps({
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": og_title,
        "description": description,
        "image": og_image,
        "datePublished": date_iso_norm,
        "url": canonical_url,
        "mainEntityOfPage": canonical_url,
        "author": {"@type": "Organization", "name": "Indieformer", "url": "https://indieformer.com/"},
        "publisher": {"@type": "Organization", "name": "Indieformer",
                      "logo": {"@type": "ImageObject", "url": "https://indieformer.com/logo.png"}},
    }, ensure_ascii=False)

    breadcrumb_jsonld = json.dumps({
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": "https://indieformer.com/"},
            {"@type": "ListItem", "position": 2, "name": "Notes", "item": "https://indieformer.com/notes/"},
            {"@type": "ListItem", "position": 3, "name": post_title, "item": canonical_url},
        ],
    }, ensure_ascii=False)

    page = PAGE_TEMPLATE.format(
        blogposting_jsonld=blogposting_jsonld,
        breadcrumb_jsonld=breadcrumb_jsonld,
        title_html_escaped=html_lib.escape(title_for_tab),
        post_title_html_escaped=html_lib.escape(post_title),
        subtitle_html_escaped=html_lib.escape(subtitle),
        description=html_lib.escape(description),
        canonical_url=canonical_url,
        og_title=html_lib.escape(og_title),
        og_image=og_image,
        date_iso=date_iso_norm,
        date_human=date_human,
        tag_slug=tag_slug,
        back_url=back_url,
        back_label=back_label,
        body=body,
        css=PAGE_CSS,
        year=datetime.now(timezone.utc).year,
    )

    # shared per-post stylesheet — identical for every post, written once,
    # cached by the browser across all notes pages (was ~10KB inline per page).
    with open(os.path.join(out_root, "notes-post.css"), "w", encoding="utf-8") as f:
        f.write(PAGE_CSS)

    out_dir = os.path.join(out_root, "notes", slug)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "index.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(page)
    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# Standalone test harness
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("usage: build_post.py CONTENT_HTML_FILE [--out OUT_ROOT]", file=sys.stderr)
        sys.exit(1)

    content_file = sys.argv[1]
    out_root = "."
    if "--out" in sys.argv:
        out_root = sys.argv[sys.argv.index("--out") + 1]

    raw = open(content_file).read()

    # Test fixture: post #76 — Indievelopment May 2026
    path = build_post_page(
        title="#76 | Indievelopment — May 2026",
        subtitle=(
            "Whether you are syncing your strikes to a multi-genre soundtrack or "
            "managing elemental synergies to break ancient curses, the focus is firmly "
            "on rewarding skill within beautifully realized, atmospheric worlds."
        ),
        slug="indievelopment0526",
        tag_slug="indievelopment",
        date_iso="2026-05-16T06:00:00Z",
        og_image=(
            "https://media.beehiiv.com/cdn-cgi/image/fit=scale-down,format=auto,"
            "onerror=redirect,quality=80/uploads/asset/file/4d351311-9b1d-4428-ae14-"
            "a9cc7acb64f5/indievelopment0526_Thumbnail.png"
        ),
        content_html=raw,
        category="archive",
        out_root=out_root,
    )
    print(f"wrote: {path}")
