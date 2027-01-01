# -*- coding: utf-8 -*-
"""General-purpose web-research agent for Harness Bench (WebSearch Bench).

Invocation:
    agent --baseurl <model_base_url> --key <temp_key> prompt "<full prompt>"

It runs an OpenAI-compatible chat-completions tool loop against the platform
gateway supplied in --baseurl/--key, using web_search / fetch_url / write_file
tools, then prints one <hb_result> JSON block on stdout.
"""

import base64
import io
import json
import os
import re
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote_plus, unquote, urlparse, parse_qs, urljoin

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Constants / time budgets
# ---------------------------------------------------------------------------
ROOT = Path(r"D:\homework\shixun")
RUN_ROOT = ROOT / "agent_runs"
MAX_TASK_SECONDS = 555.0
MAX_MODEL_CALLS = 40
_deadline_ts = 0.0
_task_budget = 162.0
_max_calls = 18
_data_id = ""


def time_left() -> float:
    if not _deadline_ts:
        return 9999.0
    return _deadline_ts - time.time()
SEARCH_TOP_K = 8
FETCH_MAX_CHARS = 6000
PDF_MAX_CHARS = 12000
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)
PDFTOTEXT_CANDIDATES = [
    r"C:\Users\HUAWEI\.zcode\preinstalled-tools\production\bin\pdftotext.exe",
    r"C:\Program Files\poppler\Library\bin\pdftotext.exe",
]

SYSTEM_PROMPT = (
    "你是一个严谨的联网检索与计算解题助手。你可以使用提供的工具检索网页、抓取网页内容、查看网页图片、"
    "在本地执行 Python 代码进行计算/解密/数据分析，并在需要时写出任务要求的文件。\n"
    "规则：\n"
    "1. 回答任何任务前，必须先调用工具（计算、解密、编程、数据处理类题目优先用 run_python 执行代码；"
    "需要外部事实时用 web_search / fetch_url），不要仅凭记忆直接作答。\n"
    "2. 先拆解题目、列清要点，再用准确的关键词检索；中文与英文关键词都可以尝试，必要时换用同义词、引号精确短语或 site: 限定。"
    "如果搜索摘要已经包含明确答案，可以直接采用；需要细节、数据或核对时，用 fetch_url 打开最相关的来源"
    "（长网页、CSV、JSON 或 PDF 可传 query 关键词定位）。\n"
    "3. fetch_url 会列出页面中的图片链接；如果答案在图片、海报或图表里，必须调用 view_image 查看图片内容。"
    "遇到需要逐页统计、翻页、按日期筛选的任务，要检查页面导航/下一页链接，并逐页核对后再统计。\n"
    "4. 某个网站被拦截或无法访问时，换用其他来源（其他搜索引擎摘要、官方数据文件/CSV、新闻或百科），"
    "也可以尝试页面镜像、缓存、归档或移动版页面；不要反复重试同一失败链接。"
    "需要核对人物、作品、机构、地点等结构化事实或实体关系时，可以尝试 Wikidata 公开 API（www.wikidata.org/w/api.php）"
    "或 SPARQL 端点（query.wikidata.org/sparql）。\n"
    "5. 查询上市公司财报、业绩或公告类问题时，优先到交易所官网（如 hkexnews.hk）或公司投资者关系页面"
    "找原始公告/中期报告 PDF，并用 fetch_url 的 query 关键词在长文档中定位。\n"
    "6. 密码学/解密/数学/算法类题目：用 run_python 编写代码进行分析、暴力搜索、统计检验和解密验证；"
    "可以多次调用 run_python 迭代，解密成功后必须查看完整明文，再对照题目问题给出准确答案，禁止凭空猜测。"
    "run_python 仅用于本地计算和数据处理，不要在代码里发网络请求；需要网页请用 web_search / fetch_url。\n"
    "7. 如果题目要求创建文件，必须使用 write_file 工具写入指定路径。\n"
    "8. 最终回答务必简洁、准确、直接，逐项明确给出题目所问字段；问地名时给出完整行政区划（省+市）；"
    "日期、数字、昵称、符号等务必精确；严格遵循题目要求的输出格式（例如只要答案本身、选项字母或数值）。"
    "对于计数、日期、金额等易错数据，要复核来源与计算。\n"
    "9. 回答「涉及什么领域」类问题时，先用一个宽泛的领域类别作答（如科技、财经、法律、历史、军事、"
    "娱乐、体育、自然生态、零售业管理等），再按需用括号补充具体话题。\n"
    "10. 如果经过充分检索仍无法获得确切信息，也要根据已有线索给出最可能的简洁答案，不要只回复“无法确定答案”；"
    "但不要凭空编造，要优先采用来源中能核实的表述。\n"
    "11. 使用与题目相同的语言回答。\n"
    "12. 时间有限：每调用一两次工具后就要判断信息是否已经足够；一旦能够作答就立即停止检索并给出最终答案。"
    "英文题目优先用英文关键词检索；若结果无关就换更短的核心词或同义表达，不要在原查询上反复打转；"
    "接近时间上限时必须直接给出当前最佳答案。\n"
    "13. 时间允许时，先核对关键事实（数字、日期、人名、机构名、选项对应关系），再给出最终答案。"
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web for current information. Returns a JSON array of "
                "results with title, url, date and snippet fields."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search keywords or question to search for.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": (
                "Fetch a web page, JSON API or online PDF/text file and return its "
                "readable text content (truncated). For long pages/PDFs, pass query "
                "keywords to focus on relevant passages."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Absolute http(s) URL to fetch.",
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional keywords to locate relevant passages.",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "view_image",
            "description": (
                "Download an image from a URL (for example an image link listed by "
                "fetch_url) and view it, so you can read text, charts, posters or photos."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Absolute http(s) URL of the image to view.",
                    },
                    "referer": {
                        "type": "string",
                        "description": "Optional Referer page URL; usually not needed.",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": (
                "Execute Python code locally and return stdout/stderr. Use this for "
                "calculations, cryptanalysis/decryption, data processing, brute force, "
                "and any programming task. The working directory is a task scratch folder "
                "inside D:\\homework\\shixun. Common libraries like numpy/sympy/PIL/requests "
                "are available."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Complete Python source code to run.",
                    },
                    "timeout": {
                        "type": "number",
                        "description": "Optional timeout in seconds (default 25, max 240).",
                    },
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Write text content to an output file requested by the task and "
                "register it as a deliverable. Returns the saved absolute path."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Output file path or filename, e.g. answer.txt",
                    },
                    "content": {
                        "type": "string",
                        "description": "Complete text content to write to the file.",
                    },
                    "description": {
                        "type": "string",
                        "description": "Brief one-line description of the file contents.",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
]


def now_ms() -> int:
    return int(time.time() * 1000)


def log_err(msg: str) -> None:
    try:
        sys.stderr.write(str(msg)[:1500] + "\n")
        sys.stderr.flush()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# CLI parsing
# ---------------------------------------------------------------------------
def parse_args(argv):
    baseurl = key = prompt = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--baseurl" and i + 1 < len(argv):
            baseurl = argv[i + 1]
            i += 2
        elif a == "--key" and i + 1 < len(argv):
            key = argv[i + 1]
            i += 2
        elif a == "prompt":
            prompt = argv[i + 1] if i + 1 < len(argv) else ""
            break
        else:
            i += 1
    return baseurl, key, prompt


# ---------------------------------------------------------------------------
# Trace recording
# ---------------------------------------------------------------------------
class Trace:
    def __init__(self, path: Path):
        self.path = path
        self.entries = []
        self._fh = open(path, "w", encoding="utf-8", newline="\n")

    def add(self, **fields):
        entry = {"seq": len(self.entries)}
        entry.update(fields)
        self.entries.append(entry)
        self._fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._fh.flush()
        return entry

    def close(self):
        try:
            self._fh.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# HTTP helpers (inherit proxy + CA from runner environment)
# ---------------------------------------------------------------------------
def build_session() -> requests.Session:
    s = requests.Session()
    s.trust_env = True
    ca = (
        os.environ.get("REQUESTS_CA_BUNDLE")
        or os.environ.get("CURL_CA_BUNDLE")
        or os.environ.get("SSL_CERT_FILE")
        or ""
    )
    if ca and os.path.exists(ca):
        s.verify = ca
    s.headers.update(
        {
            "User-Agent": UA,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )
    return s


def decode_response(resp: requests.Response) -> str:
    try:
        raw = resp.content
        enc = resp.encoding
        if not enc or enc.lower() in ("iso-8859-1", "latin-1"):
            enc = resp.apparent_encoding or "utf-8"
        return raw.decode(enc, errors="replace")
    except Exception:
        return resp.text


def strip_html(s: str) -> str:
    try:
        return BeautifulSoup(s or "", "html.parser").get_text(" ", strip=True)
    except Exception:
        return re.sub(r"<[^>]+>", "", s or "")


TRAD_TO_SIMP = str.maketrans(
    dict(
        [
            ("開", "开"),
            ("銷", "销"),
            ("費", "费"),
            ("業", "业"),
            ("營", "营"),
            ("報", "报"),
            ("財", "财"),
            ("務", "务"),
            ("債", "债"),
            ("數", "数"),
            ("據", "据"),
            ("總", "总"),
            ("額", "额"),
            ("萬", "万"),
            ("億", "亿"),
            ("幣", "币"),
            ("賬", "账"),
            ("戶", "户"),
            ("貸", "贷"),
            ("資", "资"),
            ("產", "产"),
            ("負", "负"),
            ("價", "价"),
            ("說", "说"),
            ("經", "经"),
            ("現", "现"),
            ("紅", "红"),
            ("籌", "筹"),
            ("純", "纯"),
            ("虧", "亏"),
            ("損", "损"),
            ("與", "与"),
            ("為", "为"),
            ("這", "这"),
            ("個", "个"),
            ("們", "们"),
            ("來", "来"),
            ("對", "对"),
            ("時", "时"),
            ("間", "间"),
            ("進", "进"),
            ("發", "发"),
            ("實", "实"),
            ("際", "际"),
            ("淨", "净"),
            ("潤", "润"),
            ("轉", "转"),
            ("換", "换"),
            ("運", "运"),
            ("審", "审"),
            ("計", "计"),
        ]
    )
)


def clip_text(text: str, max_chars: int, query: str = "") -> str:
    if len(text) <= max_chars:
        return text
    if query:
        terms = [t for t in re.split(r"\s+", query) if len(t) >= 2]
        windows = []
        low = text.lower()
        low_simp = low.translate(TRAD_TO_SIMP)
        for term in terms[:8]:
            pos = 0
            hits = 0
            tlow = term.lower().translate(TRAD_TO_SIMP)
            while hits < 3:
                i = low_simp.find(tlow, pos)
                if i < 0:
                    break
                windows.append((max(0, i - 1400), min(len(text), i + 900)))
                pos = i + len(term)
                hits += 1
        if windows:
            merged = []
            for s, e in sorted(windows):
                if merged and s <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], e))
                else:
                    merged.append([s, e])
            parts = []
            total = 0
            for s, e in merged:
                seg = text[s:e].strip()
                if not seg:
                    continue
                if total + len(seg) > max_chars:
                    seg = seg[: max(0, max_chars - total)]
                parts.append(seg)
                total += len(seg)
                if total >= max_chars:
                    break
            if parts:
                return "\n...\n".join(parts) + "\n...[已按关键词截取]"
    return text[:max_chars] + "\n...[内容已截断]"


def html_to_text(html: str, max_chars: int = FETCH_MAX_CHARS, query: str = "") -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "canvas", "iframe", "nav", "footer", "header", "aside", "form"]):
        tag.decompose()
    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    # choose the densest main-content container when it covers most of the page text
    root = soup.body or soup
    body_text_len = len(root.get_text(" ", strip=True))
    best = None
    best_len = 0
    for sel in (
        "article",
        "#js_content",
        ".rich_media_content",
        ".article-content",
        ".article_content",
        ".article",
        ".post-content",
        ".post_body",
        ".main-content",
        "main",
        ".content",
    ):
        for node in soup.select(sel):
            t = node.get_text(" ", strip=True)
            if 200 <= len(t) and len(t) > best_len:
                best, best_len = node, len(t)
    if best is not None and (body_text_len < 400 or best_len >= 0.35 * body_text_len):
        root = best
    text = root.get_text("\n")
    lines = []
    for line in text.splitlines():
        line = re.sub(r"[ \t\u3000]+", " ", line).strip()
        if line:
            lines.append(line)
    out = "\n".join(lines)
    if title and not out.startswith(title):
        out = title + "\n\n" + out
    return clip_text(out, max_chars, query)


# ---------------------------------------------------------------------------
# Web search (multi-engine: 360 search, Bing RSS/HTML, mobile Baidu)
# ---------------------------------------------------------------------------
def bing_rss_search(sess: requests.Session, query: str, top_k: int) -> list:
    ascii_only = all(ord(c) < 128 for c in query)
    params = {"format": "rss", "q": query, "count": str(top_k + 4)}
    if ascii_only:
        params.update({"setlang": "en-US", "mkt": "en-US", "cc": "US"})
    else:
        params.update({"setlang": "zh-Hans", "mkt": "zh-CN", "cc": "CN"})
    r = sess.get("https://cn.bing.com/search", params=params, timeout=4)
    if r.status_code != 200:
        return []
    text = decode_response(r)
    results = []
    try:
        root = ET.fromstring(text.encode("utf-8", errors="replace"))
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc = strip_html(item.findtext("description") or "")
            date = (item.findtext("pubDate") or "").strip()
            if title and link.startswith("http"):
                results.append({"title": title, "url": link, "date": date, "snippet": desc})
    except Exception:
        pass
    return results[:top_k]


def bing_html_search(sess: requests.Session, query: str, top_k: int) -> list:
    ascii_only = all(ord(c) < 128 for c in query)
    params = {"q": query, "count": str(top_k + 4)}
    if not ascii_only:
        params["setlang"] = "zh-Hans"
    r = sess.get("https://cn.bing.com/search", params=params, timeout=4)
    if r.status_code != 200:
        return []
    soup = BeautifulSoup(decode_response(r), "html.parser")
    results = []
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a") or li.select_one("a")
        if not a:
            continue
        title = a.get_text(" ", strip=True)
        href = a.get("href") or ""
        snippet = ""
        p = li.select_one(".b_caption p") or li.select_one("p")
        if p:
            snippet = p.get_text(" ", strip=True)
        elif li.select_one(".b_lineclamp2"):
            snippet = li.select_one(".b_lineclamp2").get_text(" ", strip=True)
        if title and href.startswith("http"):
            results.append({"title": title, "url": href, "date": "", "snippet": snippet})
    return results[:top_k]


def so_mobile_search(sess: requests.Session, query: str, top_k: int) -> list:
    try:
        r = sess.get(
            "https://m.so.com/s",
            params={"q": query},
            headers={"User-Agent": MOBILE_UA},
            timeout=4,
        )
    except Exception:
        return []
    if r.status_code != 200:
        return []
    text = r.content.decode("utf-8", errors="replace")
    soup = BeautifulSoup(text, "html.parser")
    results = []
    for el in soup.select("div.res-list"):
        body = el.get_text(" ", strip=True)
        if len(body) < 20:
            continue
        h = el.find(["h3", "h2"])
        title = h.get_text(" ", strip=True) if h else body[:70]
        url = ""
        a = el.find("a", href=True)
        if a:
            href = a.get("href") or ""
            if "so.com/jump" in href:
                try:
                    qs = parse_qs(urlparse(href).query)
                    url = unquote(qs.get("u", [""])[0])
                except Exception:
                    url = ""
            elif href.startswith("http"):
                url = href
            elif href.startswith("/"):
                url = "https://m.so.com" + href
        if not url.startswith("http"):
            url = "https://m.so.com/s?q=" + quote_plus(query)
        snippet = body.replace(title, "", 1).strip() if title else body
        results.append({"title": title[:200], "url": url, "date": "", "snippet": snippet[:320]})
    return results[:top_k]


def so_search(sess: requests.Session, query: str, top_k: int) -> list:
    try:
        r = sess.get("https://www.so.com/s", params={"q": query}, timeout=4)
    except Exception:
        return so_mobile_search(sess, query, top_k)
    if r.status_code != 200 or "qcaptcha" in r.url or len(r.content) < 40000:
        return so_mobile_search(sess, query, top_k)
    text = r.content.decode("utf-8", errors="replace")
    if "访问异常" in text[:5000]:
        return so_mobile_search(sess, query, top_k)
    soup = BeautifulSoup(text, "html.parser")
    results = []
    for li in soup.select("li.res-list"):
        a = li.select_one("h3 a")
        if not a:
            continue
        title = a.get_text(" ", strip=True)
        url = a.get("data-mdurl") or a.get("href") or ""
        if url.startswith("/"):
            url = "https://www.so.com" + url
        if not title or not url.startswith("http"):
            continue
        desc = li.select_one("p.res-desc") or li.select_one(".res-desc") or li.select_one(".res-rich")
        snippet = desc.get_text(" ", strip=True) if desc else ""
        if len(snippet) < 20:
            full = li.get_text(" ", strip=True)
            snippet = full.replace(title, "", 1).strip()
        snippet = re.sub(r"\s*反馈\s*$", "", snippet)
        snippet = re.sub(r"\s+", " ", snippet)
        if len(snippet) > 10:
            results.append({"title": title, "url": url, "date": "", "snippet": snippet})
    if not results:
        return so_mobile_search(sess, query, top_k)
    return results[:top_k]


def toutiao_search(sess: requests.Session, query: str, top_k: int) -> list:
    try:
        r = sess.get("https://so.toutiao.com/search", params={"keyword": query}, timeout=4)
    except Exception:
        return []
    if r.status_code != 200:
        return []
    text = r.content.decode("utf-8", errors="replace")
    soup = BeautifulSoup(text, "html.parser")
    results = []
    seen = set()
    for el in soup.select("div.result-content"):
        body = el.get_text(" ", strip=True)
        if len(body) < 15:
            continue
        a = el.find("a", href=True)
        href = (a.get("href") if a else "") or ""
        if href.startswith("/"):
            url = "https://so.toutiao.com" + href
        elif href.startswith("http"):
            url = href
        else:
            url = "https://so.toutiao.com/search?keyword=" + quote_plus(query)
        key = body[:80]
        if key in seen:
            continue
        seen.add(key)
        results.append({"title": body[:80], "url": url, "date": "", "snippet": body[:340]})
    return results[:top_k]


def baidu_search(sess: requests.Session, query: str, top_k: int) -> list:
    try:
        r = sess.get("https://m.baidu.com/s", params={"wd": query}, timeout=4)
    except Exception:
        return []
    if r.status_code != 200:
        return []
    text = r.content.decode("utf-8", errors="replace")
    soup = BeautifulSoup(text, "html.parser")
    results = []
    for div in soup.select("div.c-result.result, div.result, div.c-container"):
        try:
            log = json.loads(div.get("data-log") or "{}")
        except Exception:
            log = {}
        url = log.get("mu") or ""
        if not url:
            a = div.select_one("h3 a") or div.select_one("a[href^='http']")
            if a:
                url = a.get("href") or ""
        if url.startswith("/link?url="):
            url = "https://www.baidu.com" + url
        if not url.startswith("http"):
            continue
        full = div.get_text(" ", strip=True)
        if len(full) < 20:
            continue
        h = div.select_one("h3")
        title = h.get_text(" ", strip=True) if h else full[:60]
        snippet = full if len(full) < 300 else full[:300]
        results.append({"title": title, "url": url, "date": "", "snippet": snippet})
    # dedupe while preserving order
    out = []
    seen = set()
    for it in results:
        if it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append(it)
        if len(out) >= top_k:
            break
    return out


def web_search(sess: requests.Session, query: str) -> str:
    query = (query or "").strip()
    if not query:
        return json.dumps([], ensure_ascii=False)
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", query))
    if has_cjk:
        engines = [so_search, toutiao_search, bing_rss_search, baidu_search, bing_html_search]
    else:
        engines = [so_search, toutiao_search, bing_rss_search, bing_html_search, baidu_search]
    def _run_engine(fn):
        try:
            return fn(build_session(), query, SEARCH_TOP_K)
        except Exception:
            return []

    if len(engines) > 1:
        with ThreadPoolExecutor(max_workers=len(engines)) as ex:
            lists = list(ex.map(_run_engine, engines))
    else:
        lists = [_run_engine(engines[0])]
    if not any(lists):
        # fall back to Bing HTML scraping
        try:
            lists.append(bing_html_search(sess, query, SEARCH_TOP_K))
        except Exception:
            pass
    out = []
    seen = set()
    idx = 0
    while len(out) < SEARCH_TOP_K and any(idx < len(lst) for lst in lists):
        for lst in lists:
            if idx >= len(lst):
                continue
            it = lst[idx]
            url = (it.get("url") or "").strip()
            key = re.sub(r"#.*$", "", url).rstrip("/")
            if not key or key in seen:
                continue
            seen.add(key)
            it["url"] = url
            it["title"] = (it.get("title") or "")[:200]
            it["snippet"] = (it.get("snippet") or "")[:300]
            out.append(it)
            if len(out) >= SEARCH_TOP_K:
                break
        idx += 1
    if not has_cjk and out:
        stop = set("the a an of in on at to for by and or with from that this was were is are be as it its their his her he she they them who whom which what when where why how did does do has have had into than then also not no but about over under after before during same year years".split())
        terms = [w for w in re.findall(r"[a-zA-Z0-9]+", query.lower()) if len(w) >= 3 and w not in stop]
        if terms:
            def rel(it):
                txt = ((it.get("title") or "") + " " + (it.get("snippet") or "")).lower()
                return sum(1 for w in set(terms) if w in txt)
            out.sort(key=rel, reverse=True)
    return json.dumps(out, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Fetch URL (HTML / JSON / PDF / Zhihu API)
# ---------------------------------------------------------------------------
def extract_zhihu_people(sess: requests.Session, url: str):
    m = re.match(r"https?://(?:www\.)?zhihu\.com/people/([A-Za-z0-9_%-]+)", url)
    if not m:
        return None
    token = m.group(1)
    api = (
        "https://www.zhihu.com/api/v4/members/%s?include="
        "answer_count,articles_count,follower_count,voteup_count,headline,ip_info" % token
    )
    try:
        r = sess.get(api, timeout=8)
        if r.status_code != 200:
            return None
        d = r.json()
        if not isinstance(d, dict) or "error" in d:
            return None
        info = {
            "name": d.get("name"),
            "url_token": d.get("url_token"),
            "headline": d.get("headline"),
            "answer_count": d.get("answer_count"),
            "articles_count": d.get("articles_count"),
            "follower_count": d.get("follower_count"),
            "voteup_count": d.get("voteup_count"),
            "ip_info": d.get("ip_info"),
        }
        return (
            "知乎用户资料（来自知乎公开成员 API，数值为当前实时值）：\n"
            + json.dumps(info, ensure_ascii=False, indent=1)
            + "\n个人主页链接：https://www.zhihu.com/people/%s" % token
        )
    except Exception:
        return None


def extract_pdf_text(data: bytes, workdir: Path, max_chars: int, query: str) -> str:
    tmp = workdir / ("fetched_%d_%d.pdf" % (int(time.time() * 1000) % 1000000, os.getpid()))
    txt_path = tmp.with_suffix(".txt")
    exe = None
    for cand in PDFTOTEXT_CANDIDATES:
        if os.path.exists(cand):
            exe = cand
            break
    if not exe:
        return "该链接是 PDF 文件，但本机缺少 PDF 解析工具。"
    try:
        tmp.write_bytes(data)
        proc = subprocess.run(
            [exe, "-layout", "-enc", "UTF-8", str(tmp), str(txt_path)],
            timeout=25,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if os.path.exists(txt_path):
            text = txt_path.read_text(encoding="utf-8", errors="replace")
            try:
                txt_path.unlink()
            except Exception:
                pass
            try:
                tmp.unlink()
            except Exception:
                pass
            if len(text.strip()) > 30:
                return clip_text(text, max_chars, query)
            return "PDF 已下载，但未提取到文本（可能是扫描版 PDF）。"
        return "PDF 文本解析失败。"
    except Exception as e:
        return "PDF 文本解析失败：%s" % type(e).__name__


_last_referer = {"url": ""}

BAD_IMG_HINTS = (
    "avatar",
    "icon",
    "logo",
    "qrcode",
    "qr/",
    "qr_",
    "emoji",
    "emoticon",
    "default",
    "spacer",
    "blank",
    "pixel",
    "tracking",
    "sprite",
    "badge",
)


def extract_page_images(html: str, base_url: str, limit: int = 10) -> list:
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return []
    urls = []

    def add(u):
        if not u:
            return
        u = str(u).strip()
        if u.startswith("//"):
            u = "https:" + u
        elif not u.lower().startswith(("http://", "https://", "data:")):
            u = urljoin(base_url, u)
        if not u.lower().startswith(("http://", "https://")):
            return
        low = u.lower()
        if any(h in low for h in BAD_IMG_HINTS):
            return
        path = low.split("?")[0]
        if any(path.endswith(ext) for ext in (".svg", ".gif", ".ico")):
            return
        if u in urls:
            return
        urls.append(u)

    for meta in soup.find_all("meta"):
        prop = (meta.get("property") or meta.get("name") or "").lower()
        if prop in ("og:image", "twitter:image", "twitter:image:src"):
            add(meta.get("content"))
    for img in soup.find_all("img"):
        src = (
            img.get("data-src")
            or img.get("data-original")
            or img.get("data-lazy-src")
            or img.get("src")
            or ""
        )
        try:
            w = int(str(img.get("width", "0")).replace("px", "") or 0)
            h = int(str(img.get("height", "0")).replace("px", "") or 0)
            if (w and w < 80) or (h and h < 80):
                continue
        except Exception:
            pass
        add(src)
    return urls[:limit]


def format_csv_text(text: str, query: str = "", max_chars: int = PDF_MAX_CHARS) -> str:
    lines = text.splitlines()
    if not lines:
        return text[:max_chars]
    header = lines[0]
    total = len(lines) - 1
    terms = [t.lower() for t in re.split(r"\s+", query or "") if len(t) >= 2]
    if not terms:
        return clip_text(text, max_chars, "") + ("\n（数据表共 %d 行）" % total if total > 100 else "")
    matches = []
    for l in lines[1:]:
        ll = l.lower()
        if all(t in ll for t in terms):
            matches.append(l)
    if not matches:
        for l in lines[1:]:
            ll = l.lower()
            if any(t in ll for t in terms):
                matches.append(l)
    if not matches:
        return (
            "CSV/数据表共 %d 行，未找到同时包含关键词 %s 的行。\n表头：%s\n前几行示例：\n%s"
            % (total, terms, header[:800], "\n".join(lines[1:5])[:2000])
        )
    out = ["CSV/数据表共 %d 行（表头及匹配关键词 %s 的行）：" % (total, terms), header[:1200]]
    used = len(header[:1200])
    shown = 0
    for l in matches[:60]:
        piece = l[:1300]
        if used + len(piece) > max_chars:
            break
        out.append(piece)
        used += len(piece)
        shown += 1
    out.append("（共匹配 %d 行，展示前 %d 行）" % (len(matches), shown))
    return "\n".join(out)


PROXY_SKIP_HOSTS = (
    "youtube.com",
    "youtu.be",
    "google.com",
    "googleapis.com",
    "wikipedia.org",
    "duckduckgo.com",
    "r.jina.ai",
    "web.archive.org",
    "zhihu.com",
)


def proxy_fetch(sess: requests.Session, url: str):
    """Last-resort public CORS proxy for sites returning 403/502 in this network."""
    q = requests.utils.quote(url, safe="")
    for attempt in range(2):
        try:
            r = sess.get("https://api.allorigins.win/raw?url=" + q, timeout=4)
            if r.status_code == 200 and len(r.content) > 300:
                ct = r.headers.get("Content-Type") or ""
                head = r.content[:200].lower()
                if b"error code:" not in head and b"<html><head><title>500" not in head:
                    return r.content, ct
        except Exception:
            pass
        try:
            r = sess.get("https://api.allorigins.win/get?url=" + q, timeout=4)
            if r.status_code == 200:
                try:
                    c = r.json().get("contents")
                    if isinstance(c, str) and len(c) > 300:
                        return c.encode("utf-8", errors="replace"), "text/html; charset=utf-8"
                except Exception:
                    pass
        except Exception:
            pass
    return None, None


def jina_fetch(sess: requests.Session, url: str):
    """Reader-proxy fallback for pages blocked by anti-bot or returning 403/timeouts."""
    if any(urlparse(url).netloc.lower().endswith(h) for h in ("r.jina.ai", "archive.org", "web.archive.org")):
        return None
    try:
        r = sess.get("https://r.jina.ai/" + url, timeout=7)
        if r.status_code == 200:
            t = decode_response(r).strip()
            if len(t) > 80 and "Failed to fetch" not in t[:300]:
                return t
    except Exception:
        pass
    return None


def wayback_fetch(sess: requests.Session, url: str):
    """Try an archived snapshot from the Internet Archive."""
    if any(urlparse(url).netloc.lower().endswith(h) for h in ("archive.org", "web.archive.org")):
        return None
    try:
        r = sess.get(
            "https://archive.org/wayback/available",
            params={"url": url},
            timeout=5,
        )
        if r.status_code != 200:
            return None
        j = r.json()
        snap = ((j.get("archived_snapshots") or {}).get("closest") or {})
        if not snap.get("available") or not snap.get("url"):
            return None
        su = snap["url"]
        rr = sess.get(su, timeout=8)
        if rr.status_code == 200 and len(rr.content) > 200:
            return rr.content, rr.url, rr.headers.get("Content-Type") or "", True
    except Exception:
        pass
    return None


def extract_youtube_videos(html: str, url: str) -> str:
    """Parse a YouTube channel videos page (ytInitialData) and list videos by view count."""
    try:
        m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});</script>", html, re.S)
        if not m:
            m = re.search(r"ytInitialData\s*=\s*(\{.*?\});", html, re.S)
        if not m:
            return ""
        data = json.loads(m.group(1))
    except Exception:
        return ""

    def walk(obj, found):
        if isinstance(obj, dict):
            if "videoRenderer" in obj and isinstance(obj["videoRenderer"], dict):
                vr = obj["videoRenderer"]
                vid = vr.get("videoId") or ""
                title = ""
                tr = vr.get("title") or {}
                if isinstance(tr, dict):
                    if tr.get("simpleText"):
                        title = tr["simpleText"]
                    elif isinstance(tr.get("runs"), list):
                        title = "".join(str(x.get("text") or "") for x in tr["runs"] if isinstance(x, dict))
                vt = vr.get("viewCountText") or {}
                vtxt = vt.get("simpleText") if isinstance(vt, dict) else ""
                if not vtxt and isinstance(vt, dict) and isinstance(vt.get("runs"), list):
                    vtxt = "".join(str(x.get("text") or "") for x in vt["runs"] if isinstance(x, dict))
                pub = ""
                pt = vr.get("publishedTimeText") or {}
                if isinstance(pt, dict):
                    pub = pt.get("simpleText") or ""
                if vid and title:
                    found.append({"id": vid, "title": title, "views_text": vtxt or "", "published": pub})
            for v in obj.values():
                walk(v, found)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, found)

    found = []
    walk(data, found)

    def parse_views(t):
        if not t:
            return -1
        x = t.replace(",", "").strip()
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([KMBkmb万亿]?)", x)
        if not m:
            return -1
        n = float(m.group(1))
        u = m.group(2).lower()
        if u == "k":
            n *= 1e3
        elif u == "m":
            n *= 1e6
        elif u == "b":
            n *= 1e9
        elif u in ("万", "萬"):
            n *= 1e4
        elif u in ("亿", "億"):
            n *= 1e8
        return int(n)

    dedup = {}
    for v in found:
        score = parse_views(v["views_text"])
        if v["id"] not in dedup or score > dedup[v["id"]][0]:
            dedup[v["id"]] = (score, v)
    rows = sorted(dedup.values(), key=lambda x: x[0], reverse=True)
    if not rows:
        return ""
    out = ["YouTube 视频列表（按播放量排序）："]
    for i, (score, v) in enumerate(rows[:20]):
        out.append("%d. %s | 播放量：%s | %s | https://www.youtube.com/watch?v=%s" % (
            i + 1, v["title"], v["views_text"] or "未知", v["published"] or "", v["id"]
        ))
    return "\n".join(out)


def extract_matching_links(html: str, base_url: str, terms, max_links: int = 6) -> list:
    if not terms:
        return []
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return []
    out = []
    seen = set()
    for a in soup.find_all("a", href=True):
        href = a.get("href") or ""
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = urljoin(base_url, href)
        if not url.lower().startswith(("http://", "https://")):
            continue
        txt = a.get_text(" ", strip=True)
        if not txt and a.parent:
            txt = a.parent.get_text(" ", strip=True)
        low = txt.lower()[:4000]
        if not any(t in low for t in terms):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append((re.sub(r"\s+", " ", txt)[:90], url))
        if len(out) >= max_links:
            break
    return out


def extract_helper_links(html: str, base_url: str, max_links: int = 8) -> list:
    words = (
        "update",
        "history",
        "log",
        "archive",
        "change",
        "more",
        "all ",
        "full",
        "历史",
        "更新",
        "记录",
        "日志",
        "更多",
        "完整",
        "下一页",
        "下一頁",
        "下页",
        "上一页",
        "next",
        "older",
        "page=",
    )
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return []
    out = []
    seen = set()
    for a in soup.find_all("a", href=True):
        txt = a.get_text(" ", strip=True)
        if not txt or len(txt) > 50:
            continue
        href = a.get("href") or ""
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        low = (txt + " " + href).lower()
        if not any(w in low for w in words):
            continue
        url = urljoin(base_url, href)
        if not url.lower().startswith(("http://", "https://")):
            continue
        if url == base_url or url in seen:
            continue
        seen.add(url)
        out.append((txt, url))
        if len(out) >= max_links:
            break
    return out


def render_fetched(content: bytes, final_url: str, ctype: str, query: str, workdir: Path, via_proxy: bool = False) -> str:
    ctype = (ctype or "").lower()
    body_start = content[:8]
    url_low = (final_url or "").lower().split("?")[0]
    prefix = "来源: %s%s\n\n" % (final_url, "（经代理读取）" if via_proxy else "")
    if "pdf" in ctype or url_low.endswith(".pdf") or body_start.startswith(b"%PDF"):
        return prefix + extract_pdf_text(content, workdir, PDF_MAX_CHARS, query)
    if "csv" in ctype or url_low.endswith(".csv") or url_low.endswith(".tsv"):
        text = content.decode("utf-8-sig", errors="replace")
        return prefix + format_csv_text(text, query)
    if "json" in ctype:
        text = content.decode("utf-8", errors="replace")
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
        except Exception:
            pass
        return prefix + text[: max(8000, len(text) if len(text) < 8000 else FETCH_MAX_CHARS)]
    if "html" in ctype or "xml" in ctype or not ctype or body_start.lstrip()[:1] == b"<":
        html = content.decode("utf-8", errors="replace")
        # try declared charset if decode looks wrong
        try:
            soup0 = BeautifulSoup(html[:3000], "html.parser")
            meta = soup0.find("meta", attrs={"charset": True})
            if meta and meta.get("charset", "").lower() not in ("utf-8", "utf8"):
                html = content.decode(meta.get("charset"), errors="replace")
        except Exception:
            pass
        img_urls = extract_page_images(html, final_url)
        text = html_to_text(html, FETCH_MAX_CHARS, query)
        if img_urls:
            text += "\n\n页面图片（可用 view_image 查看）：\n" + "\n".join(
                "%d. %s" % (i + 1, u) for i, u in enumerate(img_urls)
            )
        terms = [t.lower() for t in re.split(r"\s+", query or "") if len(t) >= 2]
        if terms:
            links = extract_matching_links(html, final_url, terms)
            if links:
                text += "\n\n相关链接（页面中含关键词的链接）：\n" + "\n".join(
                    "%d. %s -> %s" % (i + 1, title, u) for i, (title, u) in enumerate(links)
                )
        hlinks = extract_helper_links(html, final_url)
        if hlinks:
            text += "\n\n页面导航链接（更新/历史/更多等）：\n" + "\n".join(
                "%d. %s -> %s" % (i + 1, t, u) for i, (t, u) in enumerate(hlinks)
            )
        return prefix + text
    text = content.decode("utf-8", errors="replace")
    return prefix + clip_text(text, FETCH_MAX_CHARS, query)


def fetch_url(sess: requests.Session, url: str, query: str = "", workdir: Path = None) -> str:
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return "错误：无效的 URL，需要 http(s) 链接。"
    if workdir is None:
        workdir = ROOT / "agent_runs"
    # special-case: zhihu profile pages are blocked in HTML but the public member API works
    if "zhihu.com/people/" in url:
        zh = extract_zhihu_people(sess, url)
        if zh:
            return zh
    direct_err = ""
    try:
        r = sess.get(url, timeout=8, allow_redirects=True)
        _last_referer["url"] = r.url
        if r.status_code == 403:
            text_head = (r.content[:4000] or b"").decode("utf-8", errors="ignore")
            if "just a moment" in text_head.lower() or "cf-chl" in text_head.lower():
                direct_err = "cloudflare"
            else:
                direct_err = "403"
        elif r.status_code >= 500:
            direct_err = "5xx:%d" % r.status_code
        elif r.status_code >= 400:
            direct_err = "4xx:%d" % r.status_code
        else:
            host0 = urlparse(r.url).netloc.lower()
            path0 = urlparse(r.url).path.lower()
            if "youtube.com" in host0 and any(x in path0 for x in ("/videos", "/shorts", "/streams")):
                yt = extract_youtube_videos(decode_response(r), r.url)
                if yt:
                    _last_referer["url"] = r.url
                    return "来源: %s\n\n%s" % (r.url, yt)
            return render_fetched(r.content, r.url, r.headers.get("Content-Type") or "", query, workdir, False)
    except requests.exceptions.Timeout:
        direct_err = "timeout"
    except Exception as e:
        direct_err = type(e).__name__
    # try a public CORS proxy for blocked / unreachable sites
    host = urlparse(url).netloc.lower()
    if time_left() > 45 and (direct_err in ("cloudflare", "403") or direct_err.startswith("5xx")) and not any(
        host.endswith(h) for h in PROXY_SKIP_HOSTS
    ):
        content, ctype = proxy_fetch(sess, url)
        if content:
            return render_fetched(content, url, ctype, query, workdir, True)
    if time_left() > 50 and (direct_err in ("cloudflare", "403", "timeout") or direct_err.startswith("5xx")):
        wb = wayback_fetch(sess, url)
        if wb:
            content, wburl, ctype, via = wb
            return render_fetched(content, wburl, ctype, query, workdir, True)
    if time_left() > 45 and (direct_err in ("cloudflare", "403", "timeout") or direct_err.startswith("5xx")):
        jtext = jina_fetch(sess, url)
        if jtext:
            return "来源: %s（经阅读代理读取）\n\n%s" % (url, clip_text(jtext, FETCH_MAX_CHARS, query))
    if direct_err == "cloudflare":
        return (
            "抓取失败：该网站受 Cloudflare 人机验证保护（HTTP 403），无法直接读取，代理也未取到内容。"
            "请改用其他来源（新闻、百科、政府网站等）或搜索摘要，不要重复尝试该网站。"
        )
    if direct_err == "403":
        return "抓取失败：HTTP 403（该网站拒绝访问）。请改用其他来源或搜索摘要，或尝试公开数据文件/API。"
    if direct_err == "timeout":
        return "抓取失败：请求超时（该网站可能网络受限）。请改用其他来源或搜索摘要。"
    if direct_err.startswith("4xx:"):
        return "抓取失败：HTTP %s。请改用其他来源。" % direct_err.split(":")[1]
    if direct_err.startswith("5xx:"):
        return "抓取失败：HTTP %s。请改用其他来源。" % direct_err.split(":")[1]
    return "抓取失败：%s。请改用其他来源。" % direct_err


# ---------------------------------------------------------------------------
# Attachments in prompt
# ---------------------------------------------------------------------------
IMG_RE = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)")


def load_image_block(sess: requests.Session, url: str, dest: Path, referer: str = None):
    """Download an image (retrying common hotlink referers) and return a multimodal block."""
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return None
    refs = []
    if referer:
        refs.append(referer)
    if _last_referer.get("url"):
        try:
            pu = urlparse(_last_referer["url"])
            refs.append("%s://%s/" % (pu.scheme, pu.netloc))
        except Exception:
            pass
    host = urlparse(url).netloc.lower()
    if "sinaimg" in host:
        refs.extend(["https://www.sina.cn/", "https://weibo.com/", "https://www.weibo.com/"])
    elif "douyin" in host or "byteimg" in host or "bytedance" in host:
        refs.extend(["https://www.douyin.com/"])
    refs.append(None)
    seen = set()
    r = None
    for ref in refs:
        if ref in seen:
            continue
        seen.add(ref)
        headers = {
            "User-Agent": UA,
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }
        if ref:
            headers["Referer"] = ref
        try:
            rr = sess.get(url, headers=headers, timeout=8)
            ct = (rr.headers.get("Content-Type") or "").lower()
            head = rr.content[:8]
            if rr.status_code == 200 and rr.content and (
                "image" in ct
                or head.startswith(b"\xff\xd8")
                or head.startswith(b"\x89PNG\r\n\x1a\n")
                or head[:4] == b"RIFF"
                or head[:4] == b"GIF8"
            ):
                r = rr
                break
        except Exception:
            continue
    if r is None:
        return None
    try:
        ctype = (r.headers.get("Content-Type") or "image/png").split(";")[0].strip().lower()
        data = r.content
        width = height = 0
        try:
            from PIL import Image

            im = Image.open(io.BytesIO(data))
            im.load()
            max_dim = 1400
            w, h = im.size
            width, height = w, h
            scale = min(1.0, max_dim / float(max(w, h)))
            if scale < 1.0:
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))))
            if im.mode not in ("RGB", "L"):
                bg = Image.new("RGB", im.size, (255, 255, 255))
                if im.mode == "RGBA":
                    bg.paste(im, mask=im.split()[-1])
                else:
                    bg.paste(im.convert("RGB"))
                im = bg
            buf = io.BytesIO()
            if "png" in ctype and len(data) < 500_000:
                im.save(buf, format="PNG", optimize=True)
                mime = "image/png"
            else:
                im.convert("RGB").save(buf, format="JPEG", quality=80)
                mime = "image/jpeg"
            out = buf.getvalue()
            ext = ".png" if "png" in mime else ".jpg"
            dest = dest.with_suffix(ext)
            dest.write_bytes(out)
            data = out
        except Exception:
            mime = ctype if ctype.startswith("image/") else "image/png"
            dest.write_bytes(data)
        b64 = base64.b64encode(data).decode("ascii")
        block = {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}}
        return {"block": block, "path": str(dest), "width": width, "height": height}
    except Exception:
        return None


def prepare_image_block(sess: requests.Session, url: str, dest: Path):
    res = load_image_block(sess, url, dest)
    return res["block"] if res else None


# ---------------------------------------------------------------------------
# File output handler
# ---------------------------------------------------------------------------
class OutputStore:
    def __init__(self, workdir: Path, cwd: Path):
        self.workdir = workdir
        self.cwd = cwd
        try:
            self.cwd_ok = str(cwd).lower().startswith(str(ROOT).lower())
        except Exception:
            self.cwd_ok = False
        self.files = {}
        self.order = []

    def resolve(self, raw_path: str) -> Path:
        raw = (raw_path or "").strip().replace("\\", "/")
        if not raw:
            raw = "output.txt"
        base = self.cwd if self.cwd_ok else self.workdir
        p = Path(raw)
        target = base / raw if not p.is_absolute() else p
        try:
            target.resolve().relative_to(ROOT.resolve())
        except Exception:
            target = self.workdir / Path(raw).name
        if ".." in target.parts:
            target = self.workdir / target.name
        return target

    def write(self, raw_path: str, content: str, description: str = ""):
        target = self.resolve(raw_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
        desc = (description or "").strip() or ("输出文件 " + target.name)
        abs_path = str(target.resolve())
        self.files[target.name] = {"path": abs_path, "content": desc}
        if target.name not in self.order:
            self.order.append(target.name)
        return abs_path

    def list_outputs(self):
        return [self.files[name] for name in self.order if name in self.files]


# ---------------------------------------------------------------------------
# Gateway chat call
# ---------------------------------------------------------------------------
def discover_model(sess: requests.Session, baseurl: str, key: str, dbg) -> str:
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    try:
        r = sess.get(baseurl.rstrip("/") + "/models", headers=headers, timeout=5)
        dbg.write(json.dumps({"phase": "models", "status": r.status_code, "body": r.text[:500]}, ensure_ascii=False) + "\n")
        if r.status_code == 200:
            j = r.json()
            items = j.get("data") if isinstance(j, dict) else None
            if isinstance(items, list) and items:
                mid = items[0].get("id") if isinstance(items[0], dict) else None
                if isinstance(mid, str) and mid.strip():
                    return mid.strip()
    except Exception as e:
        dbg.write(json.dumps({"phase": "models_error", "err": type(e).__name__}) + "\n")
    return "default"


def call_gateway(sess: requests.Session, baseurl: str, key: str, model: str, messages, tools, timeout: float, dbg):
    url = baseurl.rstrip("/") + "/chat/completions"
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    payload = {"model": model, "messages": messages, "stream": False}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    dbg.write(json.dumps({"phase": "chat_req", "bytes": len(raw), "messages": len(messages)}, ensure_ascii=False) + "\n")
    resp = sess.post(url, headers=headers, data=raw, timeout=(6, timeout))
    text = resp.text
    dbg.write(json.dumps({"phase": "chat_resp", "status": resp.status_code, "body": text[:3000]}, ensure_ascii=False) + "\n")
    if resp.status_code != 200:
        raise RuntimeError("gateway HTTP %d" % resp.status_code)
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("gateway returned no choices")
    msg = choices[0].get("message") or {}
    try:
        msg["_finish_reason"] = choices[0].get("finish_reason")
    except Exception:
        pass
    return msg, data.get("usage")


def content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict):
                if isinstance(b.get("text"), str):
                    parts.append(b["text"])
            elif isinstance(b, str):
                parts.append(b)
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


# ---------------------------------------------------------------------------
# DSML fallback parsing (some models emit tool calls as text markup)
# ---------------------------------------------------------------------------
DSML_INVOKE_RE = re.compile(
    r"<[｜|]+DSML[｜|]+\s*invoke\s+name=\"([^\"]+)\"[^>]*>(.*?)</[｜|]+DSML[｜|]+\s*invoke>",
    re.S,
)
DSML_PARAM_RE = re.compile(
    r"<[｜|]+DSML[｜|]+\s*parameter\s+name=\"([^\"]+)\"[^>]*>(.*?)</[｜|]+DSML[｜|]+\s*parameter>",
    re.S,
)


def parse_dsml_calls(text: str):
    calls = []
    if "DSML" not in (text or ""):
        return calls
    for m in DSML_INVOKE_RE.finditer(text):
        name = m.group(1).strip()
        body = m.group(2)
        args = {}
        for pm in DSML_PARAM_RE.finditer(body):
            args[pm.group(1).strip()] = pm.group(2).strip()
        if name:
            calls.append({"name": name, "arguments": args})
    return calls


def clean_dsml(text: str) -> str:
    if "DSML" not in (text or ""):
        return text or ""
    cleaned = re.sub(
        r"<[｜|]+DSML[｜|]+\s*calls?\s*>.*?</[｜|]+DSML[｜|]+\s*calls?\s*>", "", text, flags=re.S
    )
    cleaned = re.sub(
        r"<[｜|]+DSML[｜|]+\s*invoke\b.*?</[｜|]+DSML[｜|]+\s*invoke\s*>", "", cleaned, flags=re.S
    )
    cleaned = re.sub(r"</?[｜|]+/?DSML[｜|]+[^>]*>", "", cleaned)
    cleaned = re.sub(r"<[｜|]+DSML[｜|]+[^>]*>", "", cleaned)
    # if malformed leftover fullwidth markup remains, drop lines starting with it
    cleaned = "\n".join(
        ln for ln in cleaned.splitlines() if "DSML" not in ln
    )
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Main agent loop
# ---------------------------------------------------------------------------
def main(argv):
    global _deadline_ts, _task_budget, _max_calls, _data_id
    start = time.time()
    _data_id = os.environ.get("HB_DATA_ID", "")
    baseurl, key, prompt = parse_args(argv)
    if not baseurl or not key or prompt is None:
        log_err("参数错误：需要 --baseurl <url> --key <key> prompt \"<prompt>\"")
        return 2
    if prompt and "密文" in prompt:
        _task_budget = 545.0
        _max_calls = 45
    elif "crypto-bench" in _data_id.lower():
        _task_budget = 545.0
        _max_calls = 45
    elif "final2025" in _data_id.lower():
        _task_budget = 166.0
        _max_calls = 24
    else:
        _task_budget = 162.0
        _max_calls = 18
    _deadline_ts = start + _task_budget - 3.0

    cwd = Path.cwd()
    workdir = RUN_ROOT / ("task_%s_%d" % (time.strftime("%Y%m%d_%H%M%S"), os.getpid()))
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        if prompt is not None:
            (workdir / "prompt.txt").write_text(prompt, encoding="utf-8")
    except Exception:
        pass
    # For crypto-style tasks, run the local cryptanalysis helper before the model loop
    # and expose its result as a workspace file (tool-computed data, not prompt input).
    try:
        if prompt and ("密文" in prompt or "crypto" in _data_id.lower()):
            try:
                import crypto_solver as _cs

                _res = _cs.solve_prompt(prompt, max_seconds=30.0)
            except Exception:
                import hill_solver as _hs

                _res = _hs.solve_hill_prompt(prompt, max_seconds=15)
            if _res:
                _txt = _res[0].get("text", "")
                (workdir / "decrypted_plaintext.txt").write_text(_txt, encoding="utf-8")
    except Exception:
        pass

    trace = Trace(workdir / "trace.jsonl")
    dbg = open(workdir / "debug.jsonl", "w", encoding="utf-8")
    try:
        try:
            (workdir / "env_keys.txt").write_text("\n".join(sorted(os.environ.keys())), encoding="utf-8")
        except Exception:
            pass

        sess = build_session()
        outputs = OutputStore(workdir, cwd)

        trace.add(turn=0, time=now_ms(), role="system", content=SYSTEM_PROMPT)
        trace.add(turn=0, time=now_ms(), role="context", source="tools", content=json.dumps(TOOLS, ensure_ascii=False))
        trace.add(turn=1, time=now_ms(), role="user", content=prompt)

        image_blocks = []
        for idx, m in enumerate(IMG_RE.finditer(prompt)):
            alt, url = m.group(1), m.group(2)
            block = prepare_image_block(sess, url, workdir / ("attachment_%d" % (idx + 1)))
            if block:
                image_blocks.append(block)
                dbg.write(json.dumps({"phase": "image_ok", "idx": idx + 1}, ensure_ascii=False) + "\n")
            else:
                dbg.write(json.dumps({"phase": "image_fail", "idx": idx + 1}, ensure_ascii=False) + "\n")

        user_content = ([{"type": "text", "text": prompt}] + image_blocks) if image_blocks else prompt
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_content}]

        model = discover_model(sess, baseurl, key, dbg)
        dbg.write(json.dumps({"phase": "model", "model": model}, ensure_ascii=False) + "\n")

        final_answer = ""
        last_assistant_text = ""
        had_model_timeout = False
        empty_length_count = 0
        turn = 1
        calls = 0

        def remaining():
            return _task_budget - (time.time() - start)

        loop_reserve = 120.0 if _task_budget >= 500 else 80.0
        tool_cutoff = loop_reserve
        final_min_remaining = 60.0 if _task_budget >= 500 else 35.0
        while calls < _max_calls and remaining() > loop_reserve:
            calls += 1
            if _task_budget >= 500:
                call_cap = min(300.0, max(30.0, remaining() - 20.0))
            elif _task_budget > 200:
                call_cap = min(300.0, max(30.0, remaining() - 15.0))
            else:
                call_cap = min(150.0, max(20.0, remaining() - 15.0))
            timeout = call_cap
            try:
                msg, usage = call_gateway(sess, baseurl, key, model, messages, TOOLS, timeout, dbg)
            except Exception as e:
                log_err("模型调用失败: %s" % type(e).__name__)
                # If an image message likely caused the failure, downgrade it to text and retry.
                if messages and messages[-1].get("role") == "user" and isinstance(messages[-1].get("content"), list):
                    messages.pop()
                    messages.append({
                        "role": "user",
                        "content": "（工具加载的图片无法通过模型接口发送，请基于已获取的文字信息继续作答。）",
                    })
                is_timeout_err = isinstance(e, requests.exceptions.Timeout)
                if is_timeout_err:
                    had_model_timeout = True
                if (not is_timeout_err) and remaining() > 30:
                    time.sleep(1.0)
                    try:
                        msg, usage = call_gateway(
                            sess, baseurl, key, model, messages, TOOLS, call_cap, dbg
                        )
                    except Exception as e2:
                        log_err("模型重试失败: %s" % type(e2).__name__)
                        break
                else:
                    break

            text = content_to_text(msg.get("content"))
            finish_reason = msg.get("_finish_reason") or ""
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls and "DSML" in text:
                parsed = parse_dsml_calls(text)
                if parsed:
                    tool_calls = [
                        {
                            "id": "dsml_%d_%d" % (turn, i),
                            "type": "function",
                            "function": {
                                "name": c["name"],
                                "arguments": json.dumps(c["arguments"], ensure_ascii=False),
                            },
                        }
                        for i, c in enumerate(parsed)
                    ]
                    text = clean_dsml(text)

            trace.add(turn=turn, time=now_ms(), role="assistant", content=text if text else "")
            if text and text.strip():
                last_assistant_text = text.strip()

            if not tool_calls:
                cand = clean_dsml(text).strip()
                if cand and not ("DSML" in cand):
                    final_answer = cand
                    break
                if finish_reason == "length":
                    empty_length_count += 1
                    if empty_length_count >= 2 or remaining() < 75:
                        final_answer = last_assistant_text if last_assistant_text else "无法确定答案"
                        break
                    messages.append(
                        {
                            "role": "user",
                            "content": "请停止冗长推理，直接用一句话给出最终答案；如果必须查资料，只调用一次工具并在下一步给出答案。",
                        }
                    )
                    turn += 1
                    continue
                # empty or markup-only reply: nudge the model to answer or call tools properly
                messages.append(
                    {
                        "role": "user",
                        "content": "请直接给出最终答案，或使用工具继续检索（必须通过工具调用格式，不要在正文输出标记）。",
                    }
                )
                turn += 1
                continue

            api_tool_calls = []
            for tc in tool_calls:
                fn = tc.get("function") or {}
                api_tool_calls.append(
                    {
                        "id": tc.get("id") or ("call_%d" % len(api_tool_calls)),
                        "type": "function",
                        "function": {
                            "name": fn.get("name") or "",
                            "arguments": fn.get("arguments")
                            if isinstance(fn.get("arguments"), str)
                            else json.dumps(fn.get("arguments") or {}, ensure_ascii=False),
                        },
                    }
                )
            messages.append({"role": "assistant", "content": text if text else "", "tool_calls": api_tool_calls})

            pending_images = []
            for tc in api_tool_calls:
                name = tc["function"]["name"]
                raw_args = tc["function"]["arguments"]
                try:
                    args = json.loads(raw_args) if raw_args.strip() else {}
                    if not isinstance(args, dict):
                        args = {"value": args}
                except Exception:
                    args = {"raw": raw_args}
                t0 = now_ms()
                try:
                    if remaining() < tool_cutoff and name != "write_file":
                        result = "时间即将耗尽，已跳过该工具调用；请立即基于已有信息给出最终答案。"
                    elif name == "web_search":
                        result = web_search(sess, str(args.get("query", "")))
                    elif name == "fetch_url":
                        result = fetch_url(sess, str(args.get("url", "")), str(args.get("query", "") or ""), workdir)
                    elif name == "view_image":
                        vurl = str(args.get("url", "")).strip()
                        img_res = load_image_block(
                            sess,
                            vurl,
                            workdir / ("view_%d_%d" % (turn, len(pending_images) + 1)),
                            str(args.get("referer", "") or ""),
                        )
                        if img_res:
                            pending_images.append((vurl, img_res["block"]))
                            result = "图片已加载（%dx%d），请查看随后附带的图片消息。" % (
                                img_res["width"],
                                img_res["height"],
                            )
                        else:
                            result = "图片下载失败：无法读取该图片链接。可尝试其他图片链接或改用文字来源。"
                    elif name == "run_python":
                        code = str(args.get("code", ""))
                        try:
                            tmo = float(args.get("timeout", 25) or 25)
                        except Exception:
                            tmo = 25.0
                        max_tmo = 240.0 if _task_budget >= 500 else 45.0
                        tmo = max(3.0, min(max_tmo, tmo, max(3.0, remaining() - 5.0)))
                        if _task_budget < 200:
                            tmo = max(3.0, min(tmo, max(3.0, remaining() - 45.0)))
                        py_dir = workdir / "py"
                        py_dir.mkdir(parents=True, exist_ok=True)
                        spath = py_dir / ("step_%d_%d.py" % (int(time.time() * 1000) % 1000000, os.getpid()))
                        spath.write_text(code, encoding="utf-8")
                        env = os.environ.copy()
                        env["PYTHONIOENCODING"] = "utf-8"
                        env["PYTHONUTF8"] = "1"
                        try:
                            proc = subprocess.run(
                                [sys.executable, "-X", "utf8", str(spath)],
                                cwd=str(workdir),
                                capture_output=True,
                                timeout=tmo,
                                env=env,
                            )
                            so = proc.stdout.decode("utf-8", errors="replace")
                            se = proc.stderr.decode("utf-8", errors="replace")
                            out_txt = so[:5000]
                            if se.strip():
                                out_txt += "\n[stderr]\n" + se[:2000]
                            if not out_txt.strip():
                                out_txt = "(代码执行完成，无任何输出；exit=%d)" % proc.returncode
                            else:
                                out_txt += "\n[exit=%d]" % proc.returncode
                            auto_plain = workdir / "decrypted_plaintext.txt"
                            if auto_plain.exists():
                                try:
                                    _ap = auto_plain.read_text(encoding="utf-8")
                                    if _ap and _ap[:30] not in out_txt:
                                        out_txt += "\n\n[工作目录中的自动分析结果 decrypted_plaintext.txt]\n" + _ap[:8000]
                                except Exception:
                                    pass
                            result = out_txt
                        except subprocess.TimeoutExpired:
                            result = "代码执行超时（%.0f 秒）" % tmo
                    elif name == "write_file":
                        abs_path = outputs.write(
                            str(args.get("path", "output.txt")),
                            str(args.get("content", "")),
                            str(args.get("description", "")),
                        )
                        result = "已写入文件：" + abs_path
                    else:
                        result = "未知工具：%s" % name
                except Exception as e:
                    result = "工具执行出错：%s" % type(e).__name__
                t1 = now_ms()
                if not isinstance(result, str):
                    result = json.dumps(result, ensure_ascii=False)
                trace.add(
                    turn=turn,
                    time=t0,
                    role="tool",
                    name=name,
                    arguments=args,
                    result=result,
                    end_time=max(t1, t0),
                )
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})

            if pending_images:
                blocks = [
                    {
                        "type": "text",
                        "text": "以下是通过 view_image 加载的图片（%s），请结合图片内容继续作答："
                        % ", ".join(u for u, _ in pending_images),
                    }
                ] + [b for _, b in pending_images]
                messages.append({"role": "user", "content": blocks})
                trace.add(
                    turn=turn,
                    time=now_ms(),
                    role="context",
                    source="image",
                    content="已加载图片：" + ", ".join(u for u, _ in pending_images),
                )

            turn += 1

        if not final_answer and remaining() > final_min_remaining and not had_model_timeout:
            try:
                messages.append(
                    {
                        "role": "user",
                        "content": "停止调用工具，不要输出任何 DSML 或工具调用标记。请只用一句简短的话直接给出最终答案（简洁准确，严格符合题目要求的格式）。",
                    }
                )
                if _task_budget >= 500:
                    final_cap = min(300.0, max(20.0, remaining() - 10.0))
                elif _task_budget > 200:
                    final_cap = min(300.0, max(30.0, remaining() - 12.0))
                else:
                    final_cap = min(150.0, max(15.0, remaining() - 10.0))
                msg, usage = call_gateway(
                    sess, baseurl, key, model, messages, None, final_cap, dbg
                )
                raw = content_to_text(msg.get("content"))
                text = clean_dsml(raw).strip()
                if not text and remaining() > 20:
                    cap2 = min(final_cap, max(12.0, remaining() - 12.0))
                    msg, usage = call_gateway(
                        sess, baseurl, key, model, messages, None, cap2, dbg
                    )
                    raw = content_to_text(msg.get("content"))
                    text = clean_dsml(raw).strip()
                trace.add(turn=turn, time=now_ms(), role="assistant", content=text)
                final_answer = text
            except Exception as e:
                log_err("最终回答生成失败: %s" % type(e).__name__)

        if not final_answer:
            _la = last_assistant_text.strip() if last_assistant_text else ""
            _bad = any(x in _la for x in ("Let me", "Let's", "I will", "I'll", "search engine", "I need to try", "Let me try"))
            final_answer = _la if (_la and not _bad and len(_la) >= 2) else "无法确定答案"

        if had_model_timeout:
            try:
                _settle = min(12.0, max(0.0, _task_budget - (time.time() - start) - 3.0))
                if _settle > 0:
                    time.sleep(_settle)
            except Exception:
                pass
        try:
            trace.add(turn=turn + 1, time=now_ms(), role="assistant", content=final_answer[:100000])
        except Exception:
            pass
        time.sleep(15.0 if _task_budget > 200 else 4.0)
        trace.close()
        result_obj = {
            "answer": final_answer[:1000000],
            "outputs": outputs.list_outputs(),
            "trace": str(trace.path.resolve()),
        }
        sys.stdout.write("<hb_result>\n" + json.dumps(result_obj, ensure_ascii=False) + "\n</hb_result>\n")
        sys.stdout.flush()
        return 0
    except Exception:
        log_err("agent error: " + traceback.format_exc()[-1200:])
        try:
            trace.close()
            if trace.entries:
                sys.stdout.write(
                    "<hb_result>\n"
                    + json.dumps(
                        {"answer": "无法确定答案", "outputs": [], "trace": str(trace.path.resolve())},
                        ensure_ascii=False,
                    )
                    + "\n</hb_result>\n"
                )
                sys.stdout.flush()
                return 0
        except Exception:
            pass
        return 1
    finally:
        try:
            dbg.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
