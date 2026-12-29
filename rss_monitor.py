"""Build a stable RSS feed from publicly visible Facebook posts.

Reads the current diagnostic collector, preserves prior posts, and only publishes
permalink-backed posts whose text was expanded. No credentials or paid APIs.
"""
import json
import os
from collections import Counter
import re
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path
from textwrap import shorten
from urllib.parse import urlsplit, urlunsplit, parse_qs
from xml.etree import ElementTree as ET

import check_facebook
import telegram_collector

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "results" / "facebook_browser_test.json"
STATE = ROOT / "state" / "posts.json"
FEED = ROOT / "docs" / "feed.xml"
FEED_TEST = ROOT / "docs" / "feed-test.xml"
TELEGRAM_FEED = ROOT / "docs" / "telegram.xml"
MAX_STORED = 2000
MAX_FEED = 300
CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"
DC_NS = "http://purl.org/dc/elements/1.1/"
MEDIA_NS = "http://search.yahoo.com/mrss/"
ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("content", CONTENT_NS)
ET.register_namespace("dc", DC_NS)
ET.register_namespace("media", MEDIA_NS)
ET.register_namespace("atom", ATOM_NS)


def canonical_post_url(links):
    for kind in ("posts", "permalink", "other"):
        for link in links:
            parsed = urlsplit(link)
            if parsed.hostname not in ("www.facebook.com", "facebook.com", "m.facebook.com"):
                continue
            path = parsed.path.rstrip("/")
            query = parse_qs(parsed.query)
            if kind == "posts" and "/posts/" in path:
                return urlunsplit(("https", "www.facebook.com", path, "", ""))
            if kind == "permalink" and "story_fbid" in query:
                params = ["story_fbid=" + query["story_fbid"][0]]
                if "id" in query:
                    params.append("id=" + query["id"][0])
                return "https://www.facebook.com/permalink.php?" + "&".join(params)
            if kind == "other":
                if "/videos/" in path or "/reel/" in path:
                    return urlunsplit(("https", "www.facebook.com", path, "", ""))
                if path == "/photo" and query.get("fbid"):
                    return "https://www.facebook.com/photo/?fbid=" + query["fbid"][0]
                if path == "/watch" and query.get("v"):
                    return "https://www.facebook.com/watch/?v=" + query["v"][0]
    return None


def clean_text(raw, name, *, article_text=True):
    raw = str(raw or "").replace("\u00a0", " ").replace("\u202f", " ")
    lines = [line.strip() for line in raw.splitlines()]
    if not article_text:
        if lines and lines[-1].casefold() == "see less":
            lines.pop()
        return "\n".join(lines).strip()

    relative = r"(?:(?:about\s+)?(?:a|an|one|\d+)\s+(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago|just now|yesterday|\d+[smhdwy])"
    absolute = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+\w+\s+\d{1,2},?\s+\d{4}\s+at\s+.+"
    # Signed-out headers also look like "2h, 2 hours ago, view post".
    header = re.compile(
        rf"(?:{relative}(?:\s*,\s*{relative})?(?:\s*,\s*view post)?|{absolute}"
        rf"|AI (?:content|info)|view post|follow|following|public|shared with public)",
        re.I)
    check_in = bool(lines and lines[0].startswith(name + " is at "))
    while lines and (
        not lines[0] or lines[0] in (name, "·") or header.fullmatch(lines[0])
        or lines[0].startswith((name + " - ", name + " is at "))
    ):
        lines.pop(0)
    if check_in and lines and re.fullmatch(r"[^,]+, [^,.!?]+", lines[0]):
        if len(lines) > 1:
            lines.pop(0)

    for index, line in enumerate(lines):
        if (line.casefold() == "this content isn't available right now"
                or line.casefold().startswith("all reactions:")):
            lines = lines[:index]
            break
    lines = [line for line in lines
             if not line.casefold().startswith("accounts with a verified badge")]
    controls = {"see less", "like", "comment", "share"}
    while lines and not lines[-1]:
        lines.pop()
    had_controls = False
    while lines and (lines[-1].casefold() in controls
                     or re.fullmatch(r"(?:view|see) (?:\d+ |more |all )?comments?", lines[-1], re.I)):
        had_controls |= lines.pop().casefold() != "see less"
    if had_controls and lines and re.fullmatch(r"\d+(?:[.,]\d+)?[KM]?", lines[-1], re.I):
        lines.pop()
    while lines and (not lines[-1] or lines[-1] in (name, "·") or header.fullmatch(lines[-1])):
        lines.pop()
    # Profile/cover picture changes are not posts worth an RSS item.
    junk = re.compile(
        r"updated (?:his|her|their) (?:profile|cover) picture\.?|"
        r"added a new photo\.?|is feeling \w+\.?", re.I)
    rest = [line for line in lines if not junk.fullmatch(line)]
    if len(rest) < len(lines) and sum(len(line.split()) for line in rest) <= 6:
        return ""
    return "\n".join(lines).strip()


def post_title(item):
    first_line = item["text"].splitlines()[0]
    sentence = re.split(r"(?<=[.!?…])\s+", first_line, maxsplit=1)[0]
    if 24 <= len(sentence) <= 100:
        return sentence
    if len(first_line) <= 100:
        return first_line
    title = shorten(first_line, width=100, placeholder="…")
    return title if title != "…" else first_line[:99] + "…"


def post_html(item):
    text = item["text"]
    telegram = item.get("source_type") == "telegram"
    paragraphs = re.split(r"\n[ \t]*\n", text) if telegram else text.splitlines()
    html = "".join(
        "<p>" + escape(paragraph.strip()).replace("\n", "<br/>") + "</p>"
        for paragraph in paragraphs if paragraph.strip()
    )

    videos = [u for u in (item.get("videos") or []) if str(u).startswith("https://")]
    images = [u for u in (item.get("images") or []) if str(u).startswith("https://")]
    for index, video_url in enumerate(videos):
        poster = (' poster="' + escape(images[index], quote=True) + '"'
                  if index < len(images) else "")
        html += ('<p><video controls preload="metadata" src="' +
                 escape(video_url, quote=True) + '"' + poster +
                 ' style="max-width:100%"></video></p>')
    if videos:
        # Some readers (Feedly app) render the video as a dead black box.
        # Always give a plain clickable way to the original post.
        html += ('<p><a href="' + escape(item["url"], quote=True) +
                 '">Смотреть видео в Telegram</a></p>')
    for image_url in images[len(videos):] if videos else images:
        html += ('<p><img src="' + escape(image_url, quote=True) +
                 '" alt="" style="max-width:100%"/></p>')
    if telegram and item.get("media") and not images and not videos:
        html += '<p><a href="' + escape(item["url"], quote=True) + '">Открыть медиа в Telegram</a></p>'
    return html


def feed_date(item):
    return item.get("published_at") or item["first_seen"]


def enabled_sources():
    facebook = json.loads((ROOT / "pages.json").read_text(encoding="utf-8"))
    telegram = json.loads((ROOT / "telegram.json").read_text(encoding="utf-8"))
    facebook_names = {page["name"] for page in facebook["pages"] if page.get("enabled", True)}
    telegram_names = {
        channel["username"].strip().lstrip("@").casefold()
        for channel in telegram["telegram"] if channel.get("enabled", True)
    }
    return facebook_names, telegram_names


LOGIN_FAILURE_LIMIT = 3


def update_source_health(pages_config, observations, now, productive_names=()):
    """Disable Facebook sources Facebook keeps refusing anonymously.

    A source that hits the login wall LOGIN_FAILURE_LIMIT builds in a row
    and has never produced a post is switched off instead of staying
    enabled and silently dead. A source with posts already in the feed
    is never auto-disabled: Facebook blocks are often temporary and the
    next build may collect again. The counter lives in pages.json so it
    survives between builds; a successful collection resets it.
    Returns (changed, auto_disabled).
    """
    by_name = {page.get("name"): page for page in observations}
    changed = False
    auto_disabled = []
    for entry in pages_config.get("pages", []):
        if not entry.get("enabled", True):
            continue
        observation = by_name.get(entry.get("name"))
        if observation is None:
            continue
        if observation.get("error") == "FACEBOOK_LOGIN_REQUIRED":
            failures = int(entry.get("login_failures") or 0) + 1
            entry["login_failures"] = failures
            changed = True
            if failures >= LOGIN_FAILURE_LIMIT and entry.get("name") not in productive_names:
                entry["enabled"] = False
                entry["auto_disabled"] = True
                entry["auto_disabled_at"] = now
                auto_disabled.append(entry.get("name"))
        elif not observation.get("error"):
            if entry.get("login_failures") or entry.get("auto_disabled"):
                entry["login_failures"] = 0
                entry.pop("auto_disabled", None)
                entry.pop("auto_disabled_at", None)
                changed = True
    return changed, auto_disabled


def load_existing():
    if not STATE.exists():
        return {}
    data = json.loads(STATE.read_text(encoding="utf-8"))
    return {item["url"]: item for item in data if isinstance(item, dict) and item.get("url")}


def source_slug(kind, source):
    """File-safe slug for a per-source feed, from its address."""
    if kind == "telegram":
        raw = source.strip().lstrip("@")
    else:
        parsed = urlsplit(source)
        raw = parsed.path.strip("/").split("/")[0] if parsed.path.strip("/") else "profile"
        if raw == "profile.php":
            raw = "profile-" + (parse_qs(parsed.query).get("id", [""])[0])
    slug = re.sub(r"[^a-z0-9]+", "-", raw.casefold()).strip("-")
    return slug or "source"


def source_icon_svg(name, slug):
    """Initials icon so each author or channel looks distinct in readers."""
    words = [word for word in re.split(r"\s+", name.strip()) if word]
    initials = "".join(word[0] for word in words[:2]).upper() or "?"
    hue = sum(slug.encode("utf-8")) % 360
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">'
        f'<rect width="256" height="256" rx="48" fill="hsl({hue},45%,38%)"/>'
        f'<text x="128" y="158" font-family="system-ui,sans-serif" font-size="104" '
        f'font-weight="700" fill="#ffffff" text-anchor="middle">{escape(initials)}</text></svg>\n'
    )


def build_feed(items, *, title, site_url, feed_url, description, icon_url,
               author_prefix=False):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    info = {
        "title": title,
        "link": site_url,
        "description": description,
        "language": "uk" if "Telegram" in title else "en",
    }
    for name, value in info.items():
        ET.SubElement(channel, name).text = value
    ET.SubElement(channel, "{" + ATOM_NS + "}link", href=feed_url,
                  rel="self", type="application/rss+xml")
    image = ET.SubElement(channel, "image")
    ET.SubElement(image, "url").text = icon_url
    ET.SubElement(image, "title").text = title
    ET.SubElement(image, "link").text = site_url
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))
    for item in sorted(items, key=feed_date, reverse=True)[:MAX_FEED]:
        node = ET.SubElement(channel, "item")
        title_text = post_title(item)
        if author_prefix:
            title_text = f"{item['source']}: {title_text}"
        ET.SubElement(node, "title").text = title_text
        ET.SubElement(node, "{" + DC_NS + "}creator").text = item["source"]
        ET.SubElement(node, "link").text = item["url"]
        ET.SubElement(node, "guid", isPermaLink="true").text = item["url"]
        ET.SubElement(node, "pubDate").text = format_datetime(datetime.fromisoformat(feed_date(item)))
        html = post_html(item)
        ET.SubElement(node, "description").text = html
        ET.SubElement(node, "{" + CONTENT_NS + "}encoded").text = html
        videos = [u for u in (item.get("videos") or []) if str(u).startswith("https://")]
        images = [u for u in (item.get("images") or []) if str(u).startswith("https://")]
        if videos:
            ET.SubElement(node, "enclosure", url=videos[0], type="video/mp4", length="0")
            ET.SubElement(node, "{" + MEDIA_NS + "}content", url=videos[0], medium="video")
        elif images:
            ET.SubElement(node, "enclosure", url=images[0], type="image/jpeg", length="0")
            ET.SubElement(node, "{" + MEDIA_NS + "}content", url=images[0], medium="image")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)

def facebook_identity_key(source, text):
    """Stable identity of a Facebook post, independent of its permalink.

    Facebook hands out different pfbid permalink variants for the same
    post on different collections. Keying identity by URL alone made
    every rediscovery a new RSS item, so readers showed duplicates.
    The opening of the normalized text identifies the post instead.
    Short generic texts keep URL identity so daily greetings survive.
    """
    import unicodedata

    normalized = unicodedata.normalize("NFKC", str(text or ""))
    normalized = re.sub(r"\s+", " ", normalized).strip().casefold()
    if len(normalized) < 40:
        return None
    return (source, normalized[:240])


def deduplicate_facebook_posts(items):
    """Collapse repeated Facebook posts from the same source.

    Keep the EARLIEST copy: its permalink and first_seen date are what
    readers already downloaded, so the item stays the same item instead
    of reappearing as new. Telegram is excluded because album messages
    can legitimately share the same caption.
    """
    kept_by_key = {}
    removed = 0
    for item in items:
        if item.get("source_type") == "telegram":
            key = ("telegram", item.get("url"))
        else:
            identity = facebook_identity_key(item.get("source", ""), item.get("text", ""))
            key = ("facebook-text",) + identity if identity else ("facebook-url", item.get("url"))

        previous = kept_by_key.get(key)
        if previous is None:
            kept_by_key[key] = item
            continue

        previous_date = previous.get("first_seen", "")
        current_date = item.get("first_seen", "")
        if current_date < previous_date:
            # Earlier copy wins identity; keep the fuller text.
            if len(item.get("text", "")) < len(previous.get("text", "")):
                item = {**item, "text": previous["text"]}
            kept_by_key[key] = item
        elif len(item.get("text", "")) > len(previous.get("text", "")):
            previous["text"] = item["text"]
        removed += 1

    return list(kept_by_key.values()), removed


def process(observations):
    existing = load_existing()
    for saved in existing.values():
        if saved.get("source_type") == "telegram":
            continue
        if not saved.get("message_only"):
            saved["text"] = clean_text(saved.get("text", ""), saved.get("source", "Facebook"))
        if saved.get("images") and "\n" not in saved.get("text", "") \
                and len(saved.get("text", "").split()) <= 3:
            saved["text"] = "Фото"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # Identity index so a rediscovered post under a new permalink variant
    # merges into the item readers already have instead of duplicating.
    identity_index = {}
    for saved in existing.values():
        if saved.get("source_type") == "telegram":
            continue
        identity = facebook_identity_key(saved.get("source", ""), saved.get("text", ""))
        if identity and identity not in identity_index:
            identity_index[identity] = saved
    new, unavailable = 0, 0
    new_by_source, updated_by_source = Counter(), Counter()
    results = {"facebook": {}, "telegram": {}}
    for page in observations:
        source = page.get("name", "Facebook")
        results["facebook"][source] = {
            "found": page.get("articles_found", 0),
            "selected": len(page.get("posts", [])),
            "error": page.get("error"),
            "access_attempts": page.get("access_attempts", []),
        }
        if page.get("error"):
            print("SOURCE_ERROR: {}: {}".format(page.get("name"), page["error"]), flush=True)
            unavailable += 1
        for post in page.get("posts", []):
            if post.get("still_truncated"):
                continue
            link = canonical_post_url(post.get("post_links", []))
            if not link:
                continue
            message_only = bool(post.get("message_only"))
            content = clean_text(post.get("text"), source, article_text=not message_only)
            images = [u for u in (post.get("images") or []) if str(u).startswith("https://")][:10]
            if images and (not content or len(content.split()) <= 3):
                # Name-only leftovers of profile-picture updates and the
                # like: publish the photo itself, not a fake text post.
                if not content or "\n" not in content:
                    content = "Фото"
            if not content or (not message_only and content.lower() in ("like", "comment", "share")):
                continue
            identity = facebook_identity_key(source, content)
            known = existing.get(link) or (identity_index.get(identity) if identity else None)
            if known is None:
                item = {
                    "url": link,
                    "source": source,
                    "text": content,
                    "first_seen": now,
                    "message_only": message_only,
                    "images": images,
                }
                existing[link] = item
                if identity:
                    identity_index[identity] = item
                new += 1
                new_by_source["facebook", source] += 1
            elif message_only or not known.get("message_only"):
                # Same post again: keep its original URL and first_seen,
                # only take the fuller text if this copy has more.
                if len(content) > len(known.get("text", "")):
                    known["text"] = content
                    updated_by_source["facebook", source] += 1
                if images and images != known.get("images"):
                    known["images"] = images
                known["message_only"] = message_only
    telegram_candidates = 0
    telegram_new = 0
    tg_results = ROOT / "results" / "telegram_posts.json"
    if tg_results.exists():
        for channel in json.loads(tg_results.read_text(encoding="utf-8")):
            name = channel["name"]
            source_id = channel.get("username", name)
            results["telegram"][source_id] = {
                "found": channel.get("metrics", {}).get("messages_in_html", 0),
                "selected": len(channel.get("posts", [])),
                "error": "TELEGRAM_FETCH_FAILED" if channel.get("error") else None,
            }
            if channel.get("error"):
                unavailable += 1
                print("TELEGRAM_SOURCE_ERROR {}: {}".format(channel.get("name"),channel["error"]), flush=True)
                continue
            for item in channel.get("posts", []):
                telegram_candidates += 1
                url = item["url"]
                if url not in existing:
                    existing[url] = {
                        **item,
                        "first_seen": now,
                    }
                    telegram_new += 1
                    new_by_source["telegram", source_id] += 1
                else:
                    if any(item.get(field) != existing[url].get(field) for field in ("text", "media", "images", "videos")):
                        updated_by_source["telegram", source_id] += 1
                    existing[url].update(item)
            for item in channel.get("refresh", []):
                if item["url"] in existing:
                    existing[item["url"]].update(item)
    print(f"TELEGRAM_RSS: candidates={telegram_candidates} new={telegram_new}", flush=True)
    existing_items, duplicate_facebook_removed = deduplicate_facebook_posts(list(existing.values()))
    print(f"FACEBOOK_DUPLICATES_REMOVED: {duplicate_facebook_removed}", flush=True)
    kept = sorted(existing_items, key=lambda x: x["first_seen"], reverse=True)[:MAX_STORED]
    STATE.parent.mkdir(parents=True, exist_ok=True)
    FEED.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(kept, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pages_config = json.loads((ROOT / "pages.json").read_text(encoding="utf-8"))
    productive_names = {item.get("source") for item in kept
                        if item.get("source_type") != "telegram" and item.get("text")}
    health_changed, auto_disabled = update_source_health(
        pages_config, observations, now, productive_names)
    if health_changed:
        (ROOT / "pages.json").write_text(
            json.dumps(pages_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if auto_disabled:
        print(f"SOURCES_AUTO_DISABLED: {auto_disabled}", flush=True)
    facebook_names, telegram_names = enabled_sources()
    facebook_items, telegram_items = [], []
    for item in kept:
        if not item.get("text"):
            continue
        url = urlsplit(item["url"])
        if item.get("source_type") == "telegram" or url.hostname in ("t.me", "www.t.me", "telegram.me"):
            username = url.path.strip("/").split("/")[0].casefold()
            if username in telegram_names:
                telegram_items.append({**item, "source_type": "telegram"})
        elif item.get("source") in facebook_names:
            facebook_items.append(item)
    facebook_settings = {
        "site_url": "https://www.facebook.com/",
        "description": "Public Facebook page posts, collected when accessible",
        "icon_url": "https://geomack.github.io/facebook-rss/facebook-icon.svg",
    }
    telegram_settings = {
        "site_url": "https://t.me/",
        "description": "Public Telegram channel messages, collected when accessible",
        "icon_url": "https://geomack.github.io/facebook-rss/telegram-icon.svg",
    }
    FEED.write_bytes(build_feed(
        facebook_items, title="Facebook",
        feed_url="https://geomack.github.io/facebook-rss/feed.xml",
        author_prefix=True, **facebook_settings
    ))
    FEED_TEST.write_bytes(build_feed(
        facebook_items, title="Facebook",
        feed_url="https://geomack.github.io/facebook-rss/feed-test.xml",
        **facebook_settings
    ))
    TELEGRAM_FEED.write_bytes(build_feed(
        telegram_items, title="Telegram",
        feed_url="https://geomack.github.io/facebook-rss/telegram.xml",
        author_prefix=True, **telegram_settings
    ))
    for path in (FEED, FEED_TEST, TELEGRAM_FEED):
        ET.parse(path)
    sources = []
    for kind, file_name, collection, published in (
        ("facebook", "pages.json", "pages", facebook_items),
        ("telegram", "telegram.json", "telegram", telegram_items),
    ):
        config = json.loads((ROOT / file_name).read_text(encoding="utf-8"))
        for entry in config[collection]:
            source = entry["url"] if kind == "facebook" else entry["username"].strip().lstrip("@")
            key = entry["name"] if kind == "facebook" else source.casefold()
            matching = [
                item for item in sorted(published, key=feed_date, reverse=True)[:MAX_FEED]
                if (item["source"] == key if kind == "facebook"
                    else urlsplit(item["url"]).path.split("/")[1].casefold() == key)
            ]
            latest = matching[0] if matching else None
            row = results[kind].get(key, {})
            error = row.get("error")
            # Per-source feed with the author's own name and icon, so a
            # reader subscription is recognisable instead of "Facebook".
            slug = source_slug(kind, source)
            feed_file = f"feed-{slug}.xml"
            icon_file = f"icons/{slug}.svg"
            own_items = matching if entry.get("enabled", True) else []
            (ROOT / "docs" / "icons").mkdir(parents=True, exist_ok=True)
            (ROOT / "docs" / icon_file).write_text(
                source_icon_svg(entry["name"], slug), encoding="utf-8")
            (ROOT / "docs" / feed_file).write_bytes(build_feed(
                own_items, title=entry["name"],
                site_url=source if kind == "facebook" else f"https://t.me/{source}",
                feed_url=f"https://geomack.github.io/facebook-rss/{feed_file}",
                description=("Public Facebook page posts" if kind == "facebook"
                             else "Public Telegram channel messages"),
                icon_url=f"https://geomack.github.io/facebook-rss/{icon_file}",
            ))
            ET.parse(ROOT / "docs" / feed_file)
            sources.append({
                "feed": kind, "name": entry["name"], "source": source,
                "feed_file": feed_file,
                "enabled": entry.get("enabled", True), "checked": key in results[kind],
                "auto_disabled": bool(entry.get("auto_disabled")),
                "login_failures": int(entry.get("login_failures") or 0),
                "found": row.get("found", 0), "selected": row.get("selected", 0),
                "access_attempts": row.get("access_attempts", []),
                "new": new_by_source[kind, key], "updated": updated_by_source[kind, key],
                "in_feed": len(matching),
                "latest": {"url": latest["url"], "date": feed_date(latest),
                           "title": post_title(latest)} if latest else None,
                "error": (error if error in {"FACEBOOK_LOGIN_REQUIRED", "FACEBOOK_PAGE_UNAVAILABLE", "TELEGRAM_FETCH_FAILED"}
                          else "SOURCE_FETCH_FAILED" if error else None),
            })
    report = {"built_at": now, "run_id": os.getenv("GITHUB_RUN_ID"), "sources": sources}
    (ROOT / "docs" / "sources.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"RSS_DONE: facebook={len(facebook_items)} telegram={len(telegram_items)} "
          f"new_facebook={new} new_telegram={telegram_new} source_errors={unavailable}", flush=True)


def main():
    check_facebook.main()
    telegram_collector.main()
    if not SOURCE.exists():
        raise RuntimeError("Collector produced no results JSON")
    process(json.loads(SOURCE.read_text(encoding="utf-8")))


if __name__ == "__main__":
    main()
