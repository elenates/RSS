import os
import json
import re
import requests
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup

# Target URLs for web monitoring
# Keyword mode: notify only when a page mentions one of KEYWORDS
URLS = [
    "https://medlanky-stredni.scioskola.cz/aktuality",
    "https://www.gml.cz/kalendar",
    "https://www.mgbrno.cz/aktuality/",
    "https://www.gyrec.cz/"
]

# All-news mode: notify about EVERY new article on these listing pages,
# whatever its title (e.g. "ScioŠkola nanečisto" has no DOD keyword).
NEWS_FEEDS = [
    "https://trnita.scioskola.cz/aktuality/",
]

# Words that usually mean an open day or admissions info (case-insensitive).
# "DOD" must be uppercase and a separate word, so it doesn't match e.g. "dodatek".
KEYWORDS = re.compile(
    r"otevřených dveří|dny? otevřen|nanečisto|informační schůzk|"
    r"uchazeč|přijímací|zápis|open day|(?-i:\bDOD\b)",
    re.IGNORECASE,
)

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Fetch Telegram credentials from GitHub repository secrets
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
HISTORY_FILE = "history.json"

def load_history():
    """Loads previously found events from the local JSON file to prevent duplicates."""
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def save_history(history):
    """Saves updated event keys back to the history JSON file."""
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=4)

def send_telegram(message):
    """Sends a notification message to the specified Telegram chat/channel."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Error: Telegram credentials are not configured in GitHub Secrets!")
        return
        
    # Clean the tokens to remove any accidental spaces
    token = str(TELEGRAM_TOKEN).strip()
    chat_id = str(TELEGRAM_CHAT_ID).strip()
    
    # Split the request address parameters into parts to prevent GitHub masking bugs
    api_domain = "api.telegram.org"
    request_link = f"https://{api_domain}/bot{token}/sendMessage"
    
    payload = {
        "chat_id": chat_id, 
        "text": message, 
        "parse_mode": "Markdown"
    }
    
    try:
        # Execute the HTTP POST request to Telegram API using the new variable name
        response = requests.post(request_link, json=payload, timeout=10)
        print(f"Telegram response status code: {response.status_code}")
        
        if response.status_code != 200:
            print(f"Telegram API Error Details: {response.text}")
            
    except Exception as e:
        print(f"Failed to communicate with Telegram API: {e}")

def escape_md(text):
    """Escapes characters that break Telegram's legacy Markdown."""
    for ch in ("_", "*", "`", "["):
        text = text.replace(ch, "\\" + ch)
    return text

def extract_articles(html, feed_url):
    """Returns {article_url: title} for every article linked from a news listing page."""
    soup = BeautifulSoup(html, "html.parser")
    base = urljoin(feed_url, "/")
    prefix = urlparse(feed_url).path.rstrip("/") + "/"   # e.g. "/aktuality/"
    articles = {}
    for a in soup.find_all("a", href=True):
        link = urljoin(feed_url, a["href"]).split("#")[0].split("?")[0]
        if not link.startswith(base):
            continue
        rest = urlparse(link).path[len(prefix):] if urlparse(link).path.startswith(prefix) else ""
        slug = rest.strip("/")
        # Only direct child pages: /aktuality/<slug>/ (skip the listing itself and pagination)
        if not slug or "/" in slug or slug == "page" or slug.isdigit():
            continue
        link = urljoin(base, prefix + slug + "/")
        title = " ".join(a.get_text(" ", strip=True).split())
        # The same article is linked several times (image, heading, menu); keep the longest text
        if len(title) > len(articles.get(link, "")):
            articles[link] = title
        else:
            articles.setdefault(link, title)
    return articles

def check_news_feed(feed_url, history):
    """Sends a Telegram message for each article not seen before. Returns True if history changed."""
    print(f"Scanning news feed: {feed_url}")
    response = requests.get(feed_url, headers=HEADERS, timeout=15)
    if response.status_code != 200:
        print(f"Access error for {feed_url}: Status code {response.status_code}")
        return False

    articles = extract_articles(response.text, feed_url)
    print(f"Found {len(articles)} articles")
    if not articles:
        print("Warning: no articles found - the page layout may have changed!")
        return False

    feed_key = f"NEWS | {feed_url}"
    first_run = feed_key not in history
    changed = False
    if first_run:
        # Remember existing articles silently so the first run doesn't send the whole archive
        print("First run for this feed: saving current articles without notifying")
        history.append(feed_key)
        changed = True

    for link, title in articles.items():
        key = f"NEWS | {link}"
        if key in history:
            continue
        if not first_run:
            print(f"New article: {title}")
            msg = f"📰 *Новая статья на сайте школы!*\n\n📝 {escape_md(title or link)}\n\n🔗 [Открыть]({link})"
            send_telegram(msg)
        history.append(key)
        changed = True
    return changed

def main():
    new_history = list(load_history())
    has_updates = False

    for feed_url in NEWS_FEEDS:
        try:
            if check_news_feed(feed_url, new_history):
                has_updates = True
        except Exception as e:
            print(f"Error while parsing {feed_url}: {e}")

    for url in URLS:
        try:
            print(f"Scanning URL: {url}")
            response = requests.get(url, headers=HEADERS, timeout=15)
            
            if response.status_code != 200:
                print(f"Access error for {url}: Status code {response.status_code}")
                continue
                
            soup = BeautifulSoup(response.text, "html.parser")
            
            # Find every text fragment that contains one of the keywords
            found_items = soup.find_all(string=KEYWORDS)
            
            for item in found_items:
                clean_text = item.strip()
                if len(clean_text) < 10:
                    continue
                
                unique_key = f"{url} | {clean_text}"
                
                # Check against the actual original records
                if unique_key not in new_history:
                    print(f"New event discovered: {clean_text}")
                    msg = f"🔔 *Новость для поступающих!*\n\n📝 {escape_md(clean_text)}\n\n🔗 [Перейти на сайт]({url})"
                    send_telegram(msg)
                    new_history.append(unique_key)
                    has_updates = True
                    
        except Exception as e:
            print(f"Error while parsing {url}: {e}")

    if has_updates:
        save_history(new_history)
        print("History database updated successfully.")
    else:
        print("No new events matched the filtering criteria.")

if __name__ == "__main__":
    main()
