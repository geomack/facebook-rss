"""Collect publicly available Telegram channel messages from t.me/s/ (no bot token)."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

CONFIG = Path("telegram.json")
RESULTS = Path("results/telegram_posts.json")
MAX_BYTES = 3_000_000

def fetch_html(url):
    request = Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "uk,en-US;q=0.9,en;q=0.8",
    })
    with urlopen(request, timeout=25) as resp:
        data = resp.read(MAX_BYTES)
        if resp.status != 200:
            raise RuntimeError("Unexpected HTTP status " + str(resp.status))
        return data.decode("utf-8", errors="replace")

def collect_channel(channel, initial_limit):
    username = channel["username"].strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        raise ValueError("Invalid public Telegram channel name")
    url = "https://t.me/s/" + username
    html = fetch_html(url)
    soup = BeautifulSoup(html, "html.parser")
    nodes = soup.select(".tgme_widget_message[data-post]")
    items = {}
    for node in nodes:
        post_id = node.get("data-post", "")
        if not re.fullmatch(re.escape(username) + r"/\d+", post_id, flags=re.I):
            continue
        # A reply/quote block also carries .tgme_widget_message_text
        # (js-message_reply_text) and comes first in the DOM; the post's
        # own text is js-message_text. Picking the first match published
        # the quoted post instead of the actual one.
        content_node = (node.select_one(".tgme_widget_message_text.js-message_text")
                        or node.select_one(".tgme_widget_message_caption"))
        content = ""
        if content_node is not None:
            for line_break in content_node.find_all("br"):
                line_break.replace_with("\n")
            content = content_node.get_text().strip()
        media_kinds = (
            (".tgme_widget_message_photo_wrap", "Фото"),
            (".tgme_widget_message_video_wrap, .tgme_widget_message_roundvideo_wrap, video", "Видео"),
            (".tgme_widget_message_sticker_wrap, .tgme_widget_message_sticker", "Стикер"),
            (".tgme_widget_message_voice_player, .tgme_widget_message_audio, audio", "Аудио"),
            (".tgme_widget_message_document_wrap, .tgme_widget_message_document", "Файл"),
            (".tgme_widget_message_poll", "Опрос"),
        )
        media = next((label for selector, label in media_kinds if node.select_one(selector)), None)
        images = []
        for wrap in node.select(".tgme_widget_message_photo_wrap, .tgme_widget_message_video_thumb"):
            match = re.search(r"url\(['\"]?([^'\")]+)", wrap.get("style", ""))
            if match and match.group(1) not in images:
                images.append(match.group(1))
        videos = []
        for video in node.select("video[src]"):
            src = video.get("src", "")
            if src.startswith("https://") and src not in videos:
                videos.append(src)
        if not content and not media:
            continue
        content = content or media
        date_node = node.select_one("time[datetime]")
        published = date_node.get("datetime") if date_node else None
        if published:
            try:
                published = datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
            except ValueError:
                published = None
        permalink = "https://t.me/" + post_id
        items[permalink] = {
            "url": permalink,
            "source": channel["name"],
            "source_type": "telegram",
            "title": channel["name"] + ": " + content.split("\n", 1)[0][:110],
            "text": content,
            "published_at": published,
            "media": media,
            "images": images[:10],
            "videos": videos[:4],
        }
    entries = sorted(items.values(), key=lambda x: int(x["url"].rsplit("/", 1)[-1]))
    if not nodes and not soup.select_one(".tgme_channel_info"):
        raise RuntimeError("No public Telegram channel preview")
    # Selected posts become new RSS items; the full readable list is a
    # refresh set so expiring video CDN tokens on already-published
    # items get renewed while the post is still on the channel page.
    return entries[-initial_limit:], {"url":url,"html_bytes":len(html),"messages_in_html":len(nodes),"readable_posts":len(items)}, entries

def main():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    limit = max(1, min(int(config.get("initial_posts_per_channel", 12)), 30))
    output = []
    for channel in config.get("telegram", []):
        if not channel.get("enabled", True):
            continue
        username = channel["username"].strip().lstrip("@").casefold()
        try:
            posts, metrics, refresh = collect_channel(channel, limit)
            print("TELEGRAM_SOURCE " + json.dumps({"name":channel["name"], **metrics, "selected":len(posts)}, ensure_ascii=False), flush=True)
            for post in posts[-3:]:
                print("TELEGRAM_SAMPLE " + post["url"] + " chars=" + str(len(post["text"])) + " title=" + post["title"][:140],flush=True)
            output.append({"name":channel["name"],"username":username,"posts":posts,"refresh":refresh,"metrics":metrics})
        except Exception as exc:
            print("TELEGRAM_ERROR {}: {}: {}".format(channel["name"], type(exc).__name__,exc),flush=True)
            output.append({"name":channel["name"],"username":username,"posts":[],"error":str(exc)})
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

if __name__ == "__main__":
    main()
