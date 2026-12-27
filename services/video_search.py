import os
import random
import re
import threading
import time
import unicodedata
import uuid
import html
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Dict, List, Optional, Any, Set

import httpx
import yt_dlp
import imageio_ffmpeg

_TIKWM_LOCK = threading.Lock()
_TIKWM_LAST_TS = 0.0


def _strip_accents(text: str) -> str:
    s = (text or "").lower().replace("đ", "d")
    s = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def _shorten_vietnamese_query(query: str) -> str:
    """Create a broader core Vietnamese query for later auto-rescan rounds when exact phrase runs low."""
    q = re.sub(r"\s+", " ", (query or "").strip())
    words = q.split(" ")
    if len(words) <= 2:
        return q
    filler_phrases = [
        r"\bcho\s+nữ\b", r"\bcho\s+nam\b", r"\bcho\s+bé\b", r"\bcho\s+be\b",
        r"\bmẫu\s+mới\b", r"\bgiá\s+rẻ\b", r"\bcao\s+cấp\b", r"\bsiêu\s+đẹp\b",
        r"\bthời\s+trang\b",
    ]
    shortened = q
    for pat in filler_phrases:
        cand = re.sub(pat, "", shortened, flags=re.IGNORECASE)
        cand = re.sub(r"\s+", " ", cand).strip()
        if len(cand.split(" ")) >= 2:
            shortened = cand
    # Also drop leading generic words like "set", "bộ", "mẫu" if >= 3 words remain
    s_words = shortened.split(" ")
    if len(s_words) >= 3 and _strip_accents(s_words[0]) in {"set", "bo", "mau", "video", "tim"}:
        shortened = " ".join(s_words[1:])
    if shortened.lower() == q.lower() and len(words) >= 4:
        shortened = " ".join(words[:3])
    return shortened.strip() or q


def get_ffmpeg_exe() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|\r\n\t]+', "_", name or "video")
    return cleaned[:60].strip(" _") or "video"


def _extract_tiktok_links_from_items(
    items: List[Dict[str, str]],
    query: str,
    excluded: Set[str],
    seen: Set[str],
    limit: int,
) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for it in items:
        href = (it.get("url") or it.get("link") or it.get("href") or "").strip()
        m = re.search(r'(https?://(?:www\.|m\.)?tiktok\.com/@[A-Za-z0-9._-]+/video/(\d+))', href)
        if not m:
            continue
        clean_url = m.group(1).replace("://m.tiktok.com/", "://www.tiktok.com/")
        vid_id = m.group(2)
        if vid_id in excluded or clean_url in excluded or clean_url in seen:
            continue
        seen.add(clean_url)
        out.append({
            "url": clean_url,
            "id": vid_id,
            "title": (it.get("title") or f"TikTok ({query})").replace(" | TikTok", "").strip(),
            "snippet": (it.get("snippet") or it.get("content") or it.get("body") or "").strip(),
        })
        if len(out) >= limit:
            break
    return out


def _search_tiktok_via_serper(
    query: str,
    api_key: str,
    limit: int,
    excluded: Set[str],
    seen: Set[str],
    round_num: int = 1,
) -> List[Dict[str, str]]:
    """Ultra-fast (0.3s) Google Search + Google Videos API via Serper.dev with direct TikTok /@ & inurl:video queries."""
    if not api_key:
        return []
    found: List[Dict[str, str]] = []
    core_q = _shorten_vietnamese_query(query)
    # IMPORTANT: Do NOT send `num: 20` with `site:` queries — Serper rejects it with HTTP 400!
    # Mixing `site:tiktok.com/@`, `/videos site:tiktok.com`, and `inurl:tiktok.com inurl:video` yields 10-18 direct TikTok URLs per round!
    if round_num <= 1:
        if excluded:
            requests_plan = [
                ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query}", "gl": "vn", "hl": "vi", "page": 2}),
                ("https://google.serper.dev/videos", {"q": f"site:tiktok.com {query}", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/search", {"q": f"inurl:tiktok.com inurl:video {query}", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/videos", {"q": f"{query} review tiktok", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query} review", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/videos", {"q": f"{query} tiktok", "gl": "vn", "hl": "vi", "page": 2}),
            ]
        else:
            requests_plan = [
                ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query}", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/videos", {"q": f"site:tiktok.com {query}", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/search", {"q": f"inurl:tiktok.com inurl:video {query}", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/videos", {"q": f"{query} tiktok", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/search", {"q": f"site:tiktok.com {query}", "gl": "vn", "hl": "vi", "page": 1}),
                ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query}", "gl": "vn", "hl": "vi", "page": 2}),
            ]
    elif round_num == 2:
        requests_plan = [
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query}", "gl": "vn", "hl": "vi", "page": 3}),
            ("https://google.serper.dev/search", {"q": f"inurl:tiktok.com inurl:video {query}", "gl": "vn", "hl": "vi", "page": 2}),
            ("https://google.serper.dev/videos", {"q": f"site:tiktok.com {query}", "gl": "vn", "hl": "vi", "page": 2}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query} mẫu mới", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query} shop", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/videos", {"q": f"{query} mẫu mới tiktok", "gl": "vn", "hl": "vi", "page": 1}),
        ]
    elif round_num == 3:
        requests_plan = [
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q}", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/videos", {"q": f"site:tiktok.com {core_q}", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"inurl:tiktok.com inurl:video {core_q}", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q}", "gl": "vn", "hl": "vi", "page": 2}),
            ("https://google.serper.dev/videos", {"q": f"{core_q} review tiktok", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query} xuhuong", "gl": "vn", "hl": "vi", "page": 1}),
        ]
    elif round_num == 4:
        requests_plan = [
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q} phối đồ", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q} unbox", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q} bán chạy", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"inurl:tiktok.com inurl:video {core_q}", "gl": "vn", "hl": "vi", "page": 2}),
            ("https://google.serper.dev/videos", {"q": f"{core_q} xuhuong tiktok", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {query}", "gl": "vn", "hl": "vi", "page": 4}),
        ]
    else:
        requests_plan = [
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q}", "gl": "vn", "hl": "vi", "page": 3}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q}", "gl": "vn", "hl": "vi", "page": 4}),
            ("https://google.serper.dev/search", {"q": f"inurl:tiktok.com inurl:video {core_q}", "gl": "vn", "hl": "vi", "page": 3}),
            ("https://google.serper.dev/search", {"q": f"site:tiktok.com/@ {core_q} đẹp", "gl": "vn", "hl": "vi", "page": 1}),
            ("https://google.serper.dev/videos", {"q": f"{core_q} tiktok", "gl": "vn", "hl": "vi", "page": 2}),
            ("https://google.serper.dev/videos", {"q": f"site:tiktok.com {core_q}", "gl": "vn", "hl": "vi", "page": 2}),
        ]

    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    with httpx.Client(timeout=12.0) as client:
        for endpoint, payload in requests_plan:
            try:
                resp = client.post(endpoint, headers=headers, json=payload)
                if resp.status_code != 200:
                    continue
                body = resp.json()
                raw_items = body.get("videos") or body.get("organic") or []
                batch = _extract_tiktok_links_from_items(raw_items, query, excluded, seen, limit - len(found))
                found.extend(batch)
                if len(found) >= limit:
                    break
            except Exception:
                continue
    return found


def _search_tiktok_via_tavily(
    query: str,
    api_key: str,
    limit: int,
    excluded: Set[str],
    seen: Set[str],
    round_num: int = 1,
) -> List[Dict[str, str]]:
    """Monthly-renewing free search API via Tavily (1,000 free/month forever) with multi-round expansion!"""
    if not api_key:
        return []
    found: List[Dict[str, str]] = []
    core_q = _shorten_vietnamese_query(query)
    round_variants = {
        1: [f'"{query}" tiktok video', f"{query} review mẫu mới tiktok"],
        2: [f"{query} shop bán chạy tiktok", f"{query} xuhuong tiktok video"],
        3: [f"{core_q} review tiktok video", f"{core_q} mẫu mới tiktok"],
        4: [f"{core_q} phối đồ outfit tiktok", f"{core_q} unbox feedback tiktok"],
        5: [f"{core_q} đẹp tiktok video", f"{core_q} shop tiktok"],
    }
    q_variants = round_variants.get(round_num, round_variants[5])
    min_rel = 0.25 if round_num >= 3 else 0.34

    with httpx.Client(timeout=15.0) as client:
        for q_str in q_variants[:2]:
            try:
                resp = client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": api_key.strip(),
                        "query": q_str,
                        "include_domains": ["tiktok.com"],
                        "max_results": 20,
                        "search_depth": "basic",
                    },
                )
                if resp.status_code != 200:
                    continue
                items = resp.json().get("results") or []
                batch = _extract_tiktok_links_from_items(items, query, excluded, seen, limit - len(found))
                # Keep only items whose title/snippet actually relates to the query or core query
                on_topic = [
                    b for b in batch
                    if max(
                        _compute_relevance(f"{b['title']} {b['snippet']}", query),
                        _compute_relevance(f"{b['title']} {b['snippet']}", core_q),
                    ) >= min_rel
                ]
                found.extend(on_topic)
                if len(found) >= limit:
                    break
            except Exception:
                continue
    return found


def _search_tiktok_urls_via_web(
    query: str,
    limit: int = 12,
    trending_only: bool = True,
    exclude_ids: Optional[Set[str]] = None,
    serper_api_key: str = "",
    tavily_api_key: str = "",
    round_num: int = 1,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, str]]:
    """Discover fresh public TikTok /video/ URLs using Serper -> Tavily -> free ddgs waterfall across rounds."""
    excluded = exclude_ids or set()
    found: List[Dict[str, str]] = []
    seen: Set[str] = set()
    core_q = _shorten_vietnamese_query(query)
    round_tag = f" (Vòng {round_num})" if round_num > 1 else ""

    # 1. Serper.dev (fastest, 0.3s, 2,500 free)
    if serper_api_key.strip():
        if progress_cb:
            progress_cb(f"⚡ Đang săn link TikTok siêu tốc qua Serper Google API{round_tag}...")
        found.extend(_search_tiktok_via_serper(query, serper_api_key, limit, excluded, seen, round_num=round_num))
        if len(found) >= limit:
            return found[:limit]

    # 2. Tavily (1,000 free/month renewing forever!)
    if tavily_api_key.strip() and len(found) < limit:
        if progress_cb:
            progress_cb(f"🔍 Đang săn link TikTok qua Tavily API{round_tag}...")
        found.extend(_search_tiktok_via_tavily(query, tavily_api_key, limit - len(found), excluded, seen, round_num=round_num))
        if len(found) >= limit:
            return found[:limit]

    # 3. Free keyless ddgs fallback (only when Serper+Tavily returned fewer than 6 links, to keep each round blazing fast!)
    if (serper_api_key.strip() or tavily_api_key.strip()) and len(found) >= min(limit, 6):
        return found[:limit]
    from ddgs import DDGS
    started = time.monotonic()
    q_use = core_q if round_num >= 3 else query

    angles = [
        f'site:tiktok.com {q_use} review video',
        f'site:tiktok.com {q_use} xuhuong video',
        f'site:tiktok.com {q_use} mẫu mới shop video',
        f'site:tiktok.com {q_use} video',
    ]
    if excluded or round_num > 1:
        extra = [
            f'site:tiktok.com {q_use} phối đồ outfit video',
            f'site:tiktok.com {q_use} unbox feedback video',
            f'site:tiktok.com {q_use} bán chạy video',
        ]
        random.shuffle(extra)
        angles = extra[:2] + angles[:2]

    attempts = [(q_expr, "google") for q_expr in angles] + [
        (f'site:tiktok.com {q_use} video', "duckduckgo"),
        (f'site:tiktok.com {q_use} video', "bing"),
    ]

    for sq, backend in attempts:
        if time.monotonic() - started > 14.0 and found:
            break
        if time.monotonic() - started > 18.0:
            break
        try:
            with DDGS(timeout=8) as ddgs:
                items = list(
                    ddgs.text(
                        sq,
                        region="vn-vi",
                        max_results=max(limit * 2, 14),
                        backend=backend,
                    )
                )
            batch = _extract_tiktok_links_from_items(items, query, excluded, seen, limit - len(found))
            found.extend(batch)
            if len(found) >= limit:
                return found[:limit]
        except Exception:
            continue
    return found[:limit]


def _compute_relevance(text: str, query: str) -> float:
    """Compute word-boundary & hashtag relevance (0.0 - 1.0) so English words like 'lot'/'long' never falsely match Vietnamese queries."""
    raw_text = text or ""
    raw_query = (query or "").strip()
    norm_text = _strip_accents(raw_text)
    compact_text = re.sub(r"[^a-z0-9]+", "", norm_text)
    norm_q = _strip_accents(raw_query).strip()
    tokens = [t for t in re.split(r"\s+", norm_q) if len(t) >= 2]
    if not tokens:
        return 1.0

    # Boost exact joined hashtag form (e.g. #quannilotlong, #aonguc, #quanaomuadong)
    joined_q = "".join(tokens)
    if len(joined_q) >= 4 and joined_q in compact_text:
        return 1.0

    # Check consecutive 2-word Vietnamese phrase or hashtag (e.g. "quan ni", "lot long", "#quanni")
    bigram_hit = False
    for i in range(len(tokens) - 1):
        bg_space = f"{tokens[i]} {tokens[i+1]}"
        bg_join = f"{tokens[i]}{tokens[i+1]}"
        if re.search(rf"\b{re.escape(bg_space)}\b", norm_text) or bg_join in compact_text:
            bigram_hit = True
            break

    # Whole-word matching prevents "ni" from matching "definitely" or "running"
    hits = sum(1 for t in tokens if re.search(rf"\b{re.escape(t)}\b", norm_text))
    score = hits / len(tokens)

    # If query has Vietnamese diacritics, reject purely English text unless it explicitly has a #hashtag or the main product word
    query_has_vi = _strip_accents(raw_query) != raw_query.lower()
    text_has_vi = _strip_accents(raw_text) != raw_text.lower()
    if query_has_vi and not text_has_vi:
        has_first_word = bool(re.search(rf"\b{re.escape(tokens[0])}\b", norm_text)) or (f"#{tokens[0]}" in norm_text)
        if not has_first_word:
            return 0.0
    if bigram_hit:
        score = max(score, 0.65)
    return score


def _probe_tiktok_viral_meta(item: Dict[str, str], query: str = "", core_query: str = "") -> Optional[Dict[str, Any]]:
    """Fast metadata-only lookup (download=False): skips TikTok Photo Slideshows & scores relevance+views."""
    url = item["url"]
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 10,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            return None

        # Only skip explicit TikTok Photo URLs (/photo/); do NOT drop ext=mp3/m4a here because
        # yt-dlp currently misses the video stream on newer 77xxxx TikTok MP4 videos (tikwm downloads them cleanly!).
        if "/photo/" in (info.get("webpage_url") or url).lower():
            return None

        views = int(info.get("view_count") or 0)
        likes = int(info.get("like_count") or 0)
        comments = int(info.get("comment_count") or 0)
        reposts = int(info.get("repost_count") or 0)
        duration = info.get("duration")
        title = info.get("title") or item.get("title") or "TikTok Video"
        desc = info.get("description") or item.get("snippet", "")
        combined_text = f"{title} {desc} {item.get('title', '')}"
        rel_exact = _compute_relevance(combined_text, query)
        rel_core = _compute_relevance(combined_text, core_query) * 0.9 if (core_query and core_query.lower() != query.lower()) else 0.0
        relevance = max(rel_exact, rel_core)
        low_title = title.lower()
        meme_penalty = 0.15 if ("#capcut" in low_title and relevance < 0.5) else 1.0

        engagement_bonus = (likes * 4) + (comments * 20) + (reposts * 30)
        raw_viral = max(views + engagement_bonus, 500)
        # Strictly demote completely off-topic videos (relevance == 0) below on-topic product videos!
        rel_weight = (0.01 if relevance < 0.3 else (0.6 + 1.4 * relevance))
        viral_score = raw_viral * rel_weight * meme_penalty

        vid_id = re.search(r'/video/(\d+)', url)
        return {
            "id": str(info.get("id") or (vid_id.group(1) if vid_id else uuid.uuid4().hex[:10])),
            "title": title,
            "url": url,
            "webpage_url": info.get("webpage_url") or url,
            "duration": duration,
            "view_count": views,
            "like_count": likes,
            "comment_count": comments,
            "relevance": round(relevance, 2),
            "viral_score": viral_score,
            "uploader": info.get("uploader") or info.get("creator") or "",
            "description": desc,
            "thumbnail": info.get("thumbnail") or "",
            "platform": "TikTok",
        }
    except Exception:
        return None


def search_videos(
    query: str,
    source: str = "tiktok",
    max_results: int = 5,
    max_duration: int = 120,
    trending_only: bool = True,
    min_views: int = 0,
    exclude_ids: Optional[Set[str]] = None,
    serper_api_key: str = "",
    tavily_api_key: str = "",
    round_num: int = 1,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, Any]]:
    """
    Search for fresh videos matching `query` from selected source, automatically skipping `exclude_ids`.
    Supports `tiktok_only` (strict TikTok, no YouTube fallback) and multi-round auto-expansion (`round_num=1..5`).
    """
    query = query.strip()
    if not query:
        return []

    core_q = _shorten_vietnamese_query(query)
    excluded = set(exclude_ids or set())
    if progress_cb:
        mode_txt = "lên xu hướng (nhiều view nhất)" if trending_only else "nhanh"
        dedup_txt = f" (bỏ qua {len(excluded)} video đã chấm)" if excluded else ""
        r_txt = f" [Vòng {round_num}]" if round_num > 1 else ""
        progress_cb(f'Đang tìm video MỚI {mode_txt}{r_txt} cho chủ đề "{query}"{dedup_txt}...')

    results: List[Dict[str, Any]] = []

    if source in {"tiktok", "tiktok_only"}:
        pool_size = min(24, max(max_results * 2, 16)) if trending_only else min(18, max(max_results * 2, 12))
        if progress_cb:
            expand_note = f' (mở rộng sang "{core_q}")' if (round_num >= 3 and core_q.lower() != query.lower()) else ""
            progress_cb(f'Đang quét nguồn video TikTok mới cho từ khóa "{query}"{expand_note}...')
        tiktok_items = _search_tiktok_urls_via_web(
            query,
            limit=pool_size,
            trending_only=trending_only,
            exclude_ids=excluded,
            serper_api_key=serper_api_key,
            tavily_api_key=tavily_api_key,
            round_num=round_num,
            progress_cb=progress_cb,
        )

        if tiktok_items and trending_only:
            if progress_cb:
                progress_cb(f"Tìm thấy {len(tiktok_items)} ứng viên TikTok — đang lọc nhanh lượt xem & độ khớp chủ đề (0 tốn token AI)...")
            enriched: List[Dict[str, Any]] = []
            with ThreadPoolExecutor(max_workers=5) as ex:
                futures = [ex.submit(_probe_tiktok_viral_meta, it, query, core_q) for it in tiktok_items]
                for fut in as_completed(futures):
                    res = fut.result()
                    if res:
                        enriched.append(res)

            # Filter duration, drop #capcut templates, AND drop off-topic videos when we have on-topic matches!
            dur_ok = [
                r for r in enriched
                if (r.get("duration") is None or (4 <= float(r["duration"]) <= max_duration))
                and not ("#capcut" in (r.get("title") or "").lower() and r.get("relevance", 0) < 0.5)
            ]
            min_rel = 0.25 if round_num >= 3 else 0.34
            on_topic_only = [r for r in dur_ok if r.get("relevance", 0) >= min_rel]
            if on_topic_only:
                dur_ok = on_topic_only
            else:
                # Never fall back to completely off-topic videos (e.g. English memes with relevance < 0.2)!
                dur_ok = [r for r in dur_ok if r.get("relevance", 0) >= 0.2]
            if not dur_ok and source == "tiktok_only":
                return []

            # Strictly prioritize on-topic videos (relevance >= 0.3) above off-topic viral memes!
            dur_ok.sort(
                key=lambda x: (1 if x.get("relevance", 0) >= 0.3 else 0, x.get("viral_score", 0), x.get("view_count", 0)),
                reverse=True,
            )

            # Apply min_views filter if requested
            if min_views > 0:
                above_min = [r for r in dur_ok if (r.get("view_count") or 0) >= min_views]
                if above_min:
                    dur_ok = above_min
                    if progress_cb:
                        progress_cb(f"Lọc được {len(above_min)} video TikTok đạt từ {min_views:,}+ view — chọn top {min(max_results, len(above_min))} video cao nhất!")
                elif progress_cb:
                    progress_cb(f"Chưa có video nào vượt mốc {min_views:,} view trong nhóm ứng viên, lấy top video nhiều view nhất hiện có...")
            elif progress_cb and dur_ok:
                top_v = dur_ok[0].get("view_count") or 0
                progress_cb(f"Đã xếp hạng độ viral xong! Video top đầu đạt {top_v:,} lượt xem.")

            if dur_ok:
                return dur_ok[:max_results]

        # Non-trending or metadata-fallback path
        for item in tiktok_items[:max_results]:
            u = item["url"]
            vid_id = re.search(r'/video/(\d+)', u)
            author_m = re.search(r'tiktok\.com/(@[^/]+)/video/', u)
            results.append({
                "id": vid_id.group(1) if vid_id else uuid.uuid4().hex[:10],
                "title": item["title"] or f"TikTok Video ({query})",
                "url": u,
                "webpage_url": u,
                "duration": None,
                "view_count": None,
                "like_count": None,
                "comment_count": None,
                "uploader": author_m.group(1) if author_m else "",
                "description": item.get("snippet", ""),
                "thumbnail": "",
                "platform": "TikTok",
            })
        if results:
            return results[:max_results]
        if source == "tiktok_only":
            if progress_cb:
                progress_cb(
                    "⚠️ Không tìm được video TikTok mới nào (chế độ Chỉ TikTok không chuyển sang YouTube). "
                    "Hãy nạp key Tavily (1,000 lượt miễn phí/tháng) hoặc Serper (2,500 lượt miễn phí) trong ⚙️ Cài đặt AI!"
                )
            return []
        if progress_cb:
            progress_cb("Không tìm thấy đủ link TikTok trực tiếp, tự động chuyển sang tìm YouTube Shorts...")

    # YouTube Shorts / YouTube Short Videos via yt-dlp with native YouTube Short-Duration filter (sp=EgIYAQ==)
    fetch_count = max(max_results * 6, 28)
    yt_by_round = {
        1: [query, f"{query} review", f"{query} mẫu mới", f"{query} phối đồ"],
        2: [f"{query} shop", f"{query} xuhuong", f"{query} đẹp", f"{query} unbox"],
        3: [core_q, f"{core_q} review", f"{core_q} mẫu mới", f"{core_q} phối đồ"],
        4: [f"{core_q} bán chạy", f"{core_q} outfit", f"{core_q} xuhuong", f"{core_q} 2026"],
    }
    yt_variants = list(yt_by_round.get(round_num, yt_by_round[4]))
    if excluded and round_num == 1:
        tail = yt_variants[1:]
        random.shuffle(tail)
        yt_variants = [tail[0], query, *tail[1:]]

    if source == "youtube_all":
        search_urls = [
            f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(v)}&sp=EgIYAQ%3D%3D"
            for v in yt_variants[:2]
        ] + [f"ytsearch{fetch_count}:{query}"]
    else:
        search_urls = [
            f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(v)}&sp=EgIYAQ%3D%3D"
            for v in yt_variants[:3]
        ] + [f"ytsearch{fetch_count}:{query} #shorts"]

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
        "playlistend": fetch_count,
        "socket_timeout": 20,
    }

    entries: List[Dict[str, Any]] = []
    seen_ids = set(excluded)
    for s_url in search_urls:
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(s_url, download=False)
                if info and "entries" in info and info["entries"]:
                    for e in info["entries"]:
                        eid = str(e.get("id") or "") if e else ""
                        eurl = (e.get("url") or e.get("webpage_url") or "") if e else ""
                        if e and eid and eid not in seen_ids and eurl not in excluded:
                            seen_ids.add(eid)
                            entries.append(e)
        except Exception as exc:
            if progress_cb:
                progress_cb(f"Thử bộ lọc tìm kiếm tiếp theo ({str(exc)[:60]})...")
        valid_so_far = [
            e for e in entries
            if (e.get("duration") is None or (4 <= e.get("duration") <= max_duration))
        ]
        if len(valid_so_far) >= max_results * 3:
            break

    shorts_exact: List[Dict[str, Any]] = []
    preferred: List[Dict[str, Any]] = []
    secondary: List[Dict[str, Any]] = []

    for e in entries:
        vid_id = e.get("id") or uuid.uuid4().hex[:10]
        url = e.get("url") or e.get("webpage_url") or ""
        if url and not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid_id}"
        duration = e.get("duration")
        if duration is not None and duration > max_duration:
            continue
        if duration is not None and duration < 4:
            continue

        is_short_url = "/shorts/" in url
        item = {
            "id": str(vid_id),
            "title": e.get("title") or f"Video {vid_id}",
            "url": url,
            "webpage_url": url,
            "duration": duration,
            "view_count": int(e.get("view_count") or 0),
            "like_count": None,
            "comment_count": None,
            "uploader": e.get("uploader") or e.get("channel") or "",
            "description": e.get("description") or "",
            "thumbnail": (e.get("thumbnails") or [{}])[-1].get("url", "") if e.get("thumbnails") else e.get("thumbnail", ""),
            "platform": "YouTube Shorts" if (is_short_url or (duration is not None and duration <= 65)) else "YouTube",
        }
        if is_short_url:
            shorts_exact.append(item)
        elif duration is not None and duration <= 65:
            preferred.append(item)
        else:
            secondary.append(item)

    if trending_only:
        shorts_exact.sort(key=lambda x: x.get("view_count") or 0, reverse=True)
        preferred.sort(key=lambda x: x.get("view_count") or 0, reverse=True)
        secondary.sort(key=lambda x: x.get("view_count") or 0, reverse=True)

    combined = shorts_exact + preferred + secondary
    if min_views > 0:
        filtered = [c for c in combined if (c.get("view_count") or 0) >= min_views]
        if filtered:
            combined = filtered
    return combined[:max_results]


def _download_tiktok_via_tikwm(
    url: str,
    output_dir: Path,
    uid: str,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Download clean NO-WATERMARK TikTok .mp4 via TikWM public API (works on all 77xxxx TikTok videos where yt-dlp misses video stream)."""
    global _TIKWM_LAST_TS
    data: Dict[str, Any] = {}
    last_err = ""
    for attempt in range(3):
        with _TIKWM_LOCK:
            wait = 1.15 - (time.monotonic() - _TIKWM_LAST_TS)
            if wait > 0:
                time.sleep(wait)
            _TIKWM_LAST_TS = time.monotonic()
            try:
                with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                    resp = client.get(
                        "https://www.tikwm.com/api/",
                        params={"url": url, "hd": 1},
                        headers={"User-Agent": "Mozilla/5.0"},
                    )
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("code") == 0 and isinstance(payload.get("data"), dict):
                        data = payload["data"]
                        break
                    last_err = str(payload.get("msg") or f"code={payload.get('code')}")
                else:
                    last_err = f"HTTP {resp.status_code}"
            except Exception as exc:
                last_err = str(exc)
        time.sleep(1.5)

    if not data:
        raise RuntimeError(f"TikWM không phản hồi: {last_err}")

    # True TikTok Photo Mode / Slideshow check: has `images` array and no duration/video
    images = data.get("images") or []
    mp4_url = (data.get("play") or data.get("hdplay") or "").strip()
    if images and (not mp4_url or int(data.get("duration") or 0) == 0):
        raise RuntimeError(
            "Link này là bài đăng Ảnh lướt (TikTok Photo/Slideshow) chỉ có nhạc nền, không phải file video .mp4!"
        )
    if not mp4_url:
        raise RuntimeError("Không tìm thấy luồng video .mp4 từ link TikTok này.")

    if progress_cb:
        progress_cb(f"Đang tải video TikTok gốc không logo ({url[:55]})...")

    out_path = output_dir / f"{uid}.mp4"
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        with client.stream("GET", mp4_url, headers={"User-Agent": "Mozilla/5.0"}) as r:
            if r.status_code != 200:
                raise RuntimeError(f"Tải file .mp4 TikTok thất bại (HTTP {r.status_code})")
            total = 0
            with open(out_path, "wb") as f:
                for chunk in r.iter_bytes(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
                        total += len(chunk)
                        if total > 120 * 1024 * 1024:
                            raise RuntimeError("Video vượt quá giới hạn 120 MB.")

    if not out_path.exists() or out_path.stat().st_size < 10_000:
        raise RuntimeError("File video TikTok tải về bị rỗng hoặc quá nhỏ.")

    author = data.get("author") or {}
    uploader = author.get("unique_id") or author.get("nickname") or ""
    vid_id = str(data.get("id") or uid)
    return {
        "id": vid_id,
        "uid": uid,
        "title": (data.get("title") or "").strip() or _sanitize_filename(uid),
        "description": (data.get("title") or "").strip(),
        "uploader": f"@{uploader}" if uploader and not str(uploader).startswith("@") else str(uploader),
        "view_count": data.get("play_count"),
        "like_count": data.get("digg_count"),
        "comment_count": data.get("comment_count"),
        "webpage_url": url,
        "platform": "TikTok",
        "file_path": str(out_path),
    }


def download_video(
    url: str,
    output_dir: Path,
    video_uid: Optional[str] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Download a single video URL to `output_dir` as an MP4 file.
    For TikTok URLs, prefers clean no-watermark MP4 via TikWM API (fixing yt-dlp's missing video stream on newer TikTok IDs),
    with automatic fallback to yt-dlp + bundled ffmpeg.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    uid = video_uid or uuid.uuid4().hex[:10]

    # Fast, reliable, no-watermark TikTok MP4 path!
    if "tiktok.com" in (url or "").lower():
        try:
            return _download_tiktok_via_tikwm(url=url, output_dir=output_dir, uid=uid, progress_cb=progress_cb)
        except Exception as tk_exc:
            # Propagate genuine Photo/Slideshow error immediately without wasting time on yt-dlp
            if "Slideshow" in str(tk_exc) or "Ảnh lướt" in str(tk_exc):
                raise
            # Otherwise fall back to yt-dlp cleanly

    ffmpeg_path = get_ffmpeg_exe()
    outtmpl = str(output_dir / f"{uid}.%(ext)s")

    ydl_opts = {
        "format": (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
            "best[height<=720][ext=mp4]/"
            "bestvideo[height<=720]+bestaudio/"
            "best[ext=mp4]/best"
        ),
        "merge_output_format": "mp4",
        "outtmpl": outtmpl,
        "ffmpeg_location": ffmpeg_path,
        "extractor_args": {
            "youtube": {
                "player_client": ["android_vr", "ios", "mweb", "web"],
            }
        },
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "max_filesize": 120 * 1024 * 1024,  # 120 MB safety cap
        "socket_timeout": 25,
        "retries": 2,
    }

    if progress_cb:
        progress_cb(f"Đang tải video từ {url[:60]}...")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info:
            raise RuntimeError("Không lấy được thông tin video từ đường dẫn này.")

        # Detect TikTok Photo Mode / Slideshow (audio-only .mp3 with no video stream)
        formats = info.get("formats") or []
        has_video_stream = any(f.get("vcodec") and f.get("vcodec") != "none" for f in formats)
        if (info.get("ext") or "").lower() in {"mp3", "m4a", "aac", "ogg", "wav"} or (formats and not has_video_stream):
            raise RuntimeError(
                "Link này là bài đăng Ảnh lướt (TikTok Photo/Slideshow) chỉ có nhạc nền, không phải file video .mp4 — hãy chọn link video thật!"
            )

        # Locate resulting file
        expected_mp4 = output_dir / f"{uid}.mp4"
        file_path: Optional[Path] = None
        if expected_mp4.exists():
            file_path = expected_mp4
        else:
            matches = list(output_dir.glob(f"{uid}.*"))
            # Filter out temp/part files
            matches = [m for m in matches if m.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv", ".m4v"}]
            if matches:
                file_path = matches[0]

        if not file_path or not file_path.exists():
            raise RuntimeError("Tải video hoàn tất nhưng không tìm thấy file đầu ra.")

        extractor = (info.get("extractor_key") or info.get("extractor") or "").lower()
        platform = "Video"
        if "tiktok" in extractor or "tiktok.com" in url:
            platform = "TikTok"
        elif "youtube" in extractor or "youtu" in url:
            platform = "YouTube Shorts" if ("/shorts/" in url or (info.get("duration") or 999) <= 65) else "YouTube"
        elif "facebook" in extractor or "fb.watch" in url or "facebook.com" in url:
            platform = "Facebook"
        elif "instagram" in extractor or "instagram.com" in url:
            platform = "Instagram"

        return {
            "id": str(info.get("id") or uid),
            "uid": uid,
            "title": info.get("title") or _sanitize_filename(uid),
            "description": info.get("description") or "",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "view_count": info.get("view_count"),
            "like_count": info.get("like_count"),
            "comment_count": info.get("comment_count"),
            "webpage_url": info.get("webpage_url") or url,
            "platform": platform,
            "file_path": str(file_path),
        }
