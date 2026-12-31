import json
import re
import threading
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from services.meta_scorer import PROVIDER_PRESETS, _extract_json_block, _resolve_model_for_provider


VN_TZ = timezone(timedelta(hours=7))
REFRESH_INTERVAL_SECONDS = 3 * 3600  # 3 hours real-time refresh

KW_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "all": {
        "key": "all",
        "label": "🔥 Tất cả thời trang",
        "short_label": "Tất cả",
        "discover_queries": [
            "site:tiktok.com/discover quần áo OR váy OR áo khoác",
            "site:tiktok.com/discover phối đồ OR outfit thời trang",
            "site:tiktok.com/discover thời trang nữ OR trẻ em OR nam",
        ],
        "tag_queries": [
            "site:tiktok.com/tag thoitrang OR phoido OR quanao",
            "site:tiktok.com/tag aokhoac OR quanni OR aodai",
        ],
        "autocomplete_seeds": [
            "phối đồ tiktok ",
            "quần áo hot tiktok ",
            "áo khoác tiktok ",
        ],
    },
    "women": {
        "key": "women",
        "label": "👗 Thời trang nữ",
        "short_label": "Thời trang nữ",
        "discover_queries": [
            "site:tiktok.com/discover thời trang nữ OR phối đồ nữ",
            "site:tiktok.com/discover váy OR chân váy OR đầm nữ",
            "site:tiktok.com/discover áo khoác nữ OR đồ bộ nữ OR áo ngực",
        ],
        "tag_queries": [
            "site:tiktok.com/tag thoitrangnu OR phoidonu OR vayxinh",
            "site:tiktok.com/tag aokhoacnu OR dobonu OR chanvay",
        ],
        "autocomplete_seeds": [
            "phối đồ nữ tiktok ",
            "váy nữ hot tiktok ",
            "áo khoác nữ tiktok ",
        ],
    },
    "kids": {
        "key": "kids",
        "label": "👶 Thời trang trẻ em",
        "short_label": "Trẻ em",
        "discover_queries": [
            "site:tiktok.com/discover quần áo trẻ em OR đồ em bé",
            "site:tiktok.com/discover đồ bộ trẻ em OR set đồ cho bé",
            "site:tiktok.com/discover áo dài cho bé OR quần áo bé gái OR bé trai",
        ],
        "tag_queries": [
            "site:tiktok.com/tag quanaotreem OR thoitrangtreem OR dochobe",
            "site:tiktok.com/tag dobotreem OR quanaobegai OR quanaobetrai",
        ],
        "autocomplete_seeds": [
            "quần áo trẻ em tiktok ",
            "đồ bộ cho bé tiktok ",
            "đồ tết cho bé tiktok ",
        ],
    },
    "men": {
        "key": "men",
        "label": "👔 Thời trang nam",
        "short_label": "Thời trang nam",
        "discover_queries": [
            "site:tiktok.com/discover phối đồ nam OR outfit nam",
            "site:tiktok.com/discover áo khoác nam OR quần jean nam OR quần nỉ nam",
            "site:tiktok.com/discover thời trang nam OR streetwear nam",
        ],
        "tag_queries": [
            "site:tiktok.com/tag thoitrangnam OR phoidonam OR outfitnam",
            "site:tiktok.com/tag aokhoacnam OR quannam OR aothunnam",
        ],
        "autocomplete_seeds": [
            "phối đồ nam tiktok ",
            "áo khoác nam tiktok ",
            "quần nam hot tiktok ",
        ],
    },
    "seasonal": {
        "key": "seasonal",
        "label": "🗓️ Theo mùa / Dịp lễ",
        "short_label": "Theo mùa / Dịp lễ",
        "discover_queries": [],  # Dynamically chosen by VN month!
        "tag_queries": [],
        "autocomplete_seeds": [],
    },
}

_KW_CACHE_LOCK = threading.Lock()
_KW_IN_FLIGHT: Dict[str, threading.Lock] = {k: threading.Lock() for k in KW_CATEGORIES}
_KW_REFRESHER_STARTED = False


def _now_vn() -> datetime:
    return datetime.now(VN_TZ)


def _strip_accents(text: str) -> str:
    s = (text or "").lower().replace("đ", "d")
    s = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def _norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", _strip_accents(text)).strip()


def _seasonal_kw_queries(now_vn: datetime) -> Tuple[str, List[str], List[str], List[str]]:
    m = now_vn.month
    d = now_vn.day
    if m == 12 or (m == 1 and d <= 28):
        note = f"Tháng {m}/{now_vn.year} — Cao điểm tìm kiếm Đồ Mùa Đông & Đồ Tết trên TikTok VN"
        disc = [
            "site:tiktok.com/discover áo dài tết OR phối đồ tết",
            "site:tiktok.com/discover áo khoác mùa đông OR quần nỉ lót lông",
            "site:tiktok.com/discover đồ đi chơi tết OR váy đỏ tết",
        ]
        tags = [
            "site:tiktok.com/tag aodaitet OR phoidotet OR dotet",
            "site:tiktok.com/tag quanaomuadong OR quannilotlong OR aophao",
        ]
        auto = ["phối đồ tết tiktok ", "áo dài tết tiktok ", "quần áo mùa đông tiktok "]
    elif m in {2, 3, 4}:
        note = f"Tháng {m}/{now_vn.year} — Tìm kiếm Thời trang Đầu Xuân & Du lịch Lễ trên TikTok VN"
        disc = [
            "site:tiktok.com/discover phối đồ mùa xuân OR đi du lịch",
            "site:tiktok.com/discover váy hoa nhí OR áo cardigan mỏng",
            "site:tiktok.com/discover sơ mi kiểu OR đồ đi chơi lễ",
        ]
        tags = [
            "site:tiktok.com/tag phoidomuaxuan OR vaydulich OR cardigan",
            "site:tiktok.com/tag thoitrangxuanhe OR somikieu",
        ]
        auto = ["phối đồ đi du lịch tiktok ", "váy mùa xuân tiktok ", "cardigan tiktok "]
    elif m in {5, 6, 7, 8}:
        note = f"Tháng {m}/{now_vn.year} — Tìm kiếm Đồ Mùa Hè, Đi Biển & Chống Nắng trên TikTok VN"
        disc = [
            "site:tiktok.com/discover phối đồ đi biển OR váy maxi",
            "site:tiktok.com/discover áo chống nắng OR đồ bộ mùa hè",
            "site:tiktok.com/discover quần short OR áo thun mát",
        ]
        tags = [
            "site:tiktok.com/tag phoidodibien OR vaydibien OR aochongnang",
            "site:tiktok.com/tag thoitrangmuahe OR dobomuahe",
        ]
        auto = ["phối đồ đi biển tiktok ", "váy đi biển tiktok ", "áo chống nắng tiktok "]
    else:
        note = f"Tháng {m}/{now_vn.year} — Tìm kiếm Thời trang Thu Đông & Giao Mùa trên TikTok VN"
        disc = [
            "site:tiktok.com/discover phối đồ thu đông OR áo len mỏng",
            "site:tiktok.com/discover áo khoác blazer OR hoodie thu đông",
            "site:tiktok.com/discover set đồ thu đông OR quần ống rộng",
        ]
        tags = [
            "site:tiktok.com/tag thoitrangthudong OR phoidothudong OR hoodie",
            "site:tiktok.com/tag aoblazer OR aolenmong",
        ]
        auto = ["phối đồ thu đông tiktok ", "set đồ thu đông tiktok ", "áo khoác thu đông tiktok "]
    return note, disc, tags, auto


def _clean_discover_title(raw_title: str, slug_url: str) -> str:
    """Extract the clean Vietnamese TikTok search keyword from a TikTok Discover title or URL slug."""
    t = (raw_title or "").strip()
    t = re.sub(r"\s*[\|\-–—]\s*TikTok.*$", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"^Khám phá\s+", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"\s+trên TikTok$", "", t, flags=re.IGNORECASE).strip()
    if len(t) < 3 or len(t) > 75:
        m = re.search(r"/discover/([^/?#]+)", slug_url or "")
        if m:
            slug = urllib.parse.unquote(m.group(1)).replace("-", " ").strip()
            if 3 <= len(slug) <= 75:
                t = slug
    return t


def _classify_search_intent(keyword: str) -> Tuple[str, str]:
    """Deterministic Vietnamese search intent classification (buy / style / trend)."""
    n = _norm_key(keyword)
    style_markers = (
        "phoi do", "mac voi", "mac ao gi", "mac quan gi", "mac gi", "cach mac",
        "cach phoi", "outfit", "style", "mix ", "cho nguoi lun", "cho nguoi beo",
        "cho nguoi gay", "dang nguoi", "hoc sinh", "di choi", "di tiec", "du tiec",
    )
    if any(k in n for k in style_markers):
        return "style", "👗 Hỏi cách phối đồ"

    buy_markers = (
        "shop", "mua", "gia", "ban chay", "chuyen si", "order", "quang chau",
        "quan ", "ao ", "vay ", "dam ", "chan vay", "do bo", "set do", "do em be",
        "tre em", "be gai", "be trai", "lot long", "ao dai", "ao nguc", "do lot",
        "giay", "tui", "mu noi", "cardigan", "blazer", "hoodie", "jean", "kaki",
    )
    if any(k in n for k in buy_markers):
        return "buy", "🛒 Hỏi mua / Sản phẩm"

    return "trend", "🔥 Xu hướng / Review"


def _extract_view_badge_from_snippet(snippet: str) -> str:
    """Pull real view count string like '125.4M views' or '12,3M lượt xem' if present in TikTok tag/discover snippet."""
    if not snippet:
        return ""
    m = re.search(r"(\d+(?:[.,]\d+)?\s*[KMBT]\+?\s*(?:views?|lượt xem|posts?|bài đăng|videos?))", snippet, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m2 = re.search(r"(\d+(?:[.,]\d+)?\s*(?:triệu|tỷ|nghìn)\s*(?:lượt xem|video|bài đăng))", snippet, re.IGNORECASE)
    if m2:
        return m2.group(1).strip()
    return ""


def _serper_discover_batch(queries: List[str], serper_key: str, tbs: str = "qdr:m") -> List[Dict[str, Any]]:
    """Query official TikTok Discover pages (tiktok.com/discover/...) in parallel via Serper VN."""
    if not serper_key.strip() or not queries:
        return []
    headers = {"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"}

    def _one(q: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            with httpx.Client(timeout=9.0) as client:
                payload: Dict[str, Any] = {"q": q, "gl": "vn", "hl": "vi"}
                if tbs:
                    payload["tbs"] = tbs
                r = client.post("https://google.serper.dev/search", headers=headers, json=payload)
                if r.status_code != 200:
                    return []
                for it in r.json().get("organic") or []:
                    link = (it.get("link") or "").strip()
                    if "tiktok.com/discover/" not in link.lower():
                        continue
                    kw = _clean_discover_title(it.get("title") or "", link)
                    if not kw or len(kw) < 3:
                        continue
                    snippet = (it.get("snippet") or "").strip()
                    out.append({
                        "keyword": kw,
                        "source_type": "tiktok_discover",
                        "source_label": "🎵 TikTok Discover thật",
                        "proof_url": link,
                        "metric_hint": _extract_view_badge_from_snippet(snippet),
                        "snippet": snippet[:150],
                    })
        except Exception:
            pass
        return out

    merged: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for batch in ex.map(_one, queries[:4]):
            merged.extend(batch)
    return merged


def _serper_tags_batch(queries: List[str], serper_key: str) -> List[Dict[str, Any]]:
    """Query official TikTok Hashtag pages (tiktok.com/tag/...) in parallel via Serper VN."""
    if not serper_key.strip() or not queries:
        return []
    headers = {"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"}

    def _one(q: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            with httpx.Client(timeout=9.0) as client:
                r = client.post(
                    "https://google.serper.dev/search",
                    headers=headers,
                    json={"q": q, "gl": "vn", "hl": "vi"},
                )
                if r.status_code != 200:
                    return []
                for it in r.json().get("organic") or []:
                    link = (it.get("link") or "").strip()
                    m = re.search(r"tiktok\.com/tag/([^/?#]+)", link, re.IGNORECASE)
                    if not m:
                        continue
                    tag_slug = urllib.parse.unquote(m.group(1)).strip()
                    if not tag_slug or len(tag_slug) < 2:
                        continue
                    snippet = (it.get("snippet") or "").strip()
                    out.append({
                        "tag": f"#{tag_slug}",
                        "slug": tag_slug,
                        "proof_url": link,
                        "metric_hint": _extract_view_badge_from_snippet(snippet),
                        "snippet": snippet[:140],
                    })
        except Exception:
            pass
        return out

    merged: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for batch in ex.map(_one, queries[:3]):
            merged.extend(batch)
    return merged


def _serper_autocomplete_batch(seeds: List[str], serper_key: str) -> List[Dict[str, Any]]:
    """Fetch real Vietnamese search autocomplete suggestions via Serper Autocomplete VN."""
    if not serper_key.strip() or not seeds:
        return []
    headers = {"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"}

    def _one(seed: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            with httpx.Client(timeout=8.0) as client:
                r = client.post(
                    "https://google.serper.dev/autocomplete",
                    headers=headers,
                    json={"q": seed, "gl": "vn", "hl": "vi"},
                )
                if r.status_code != 200:
                    return []
                for it in (r.json().get("suggestions") or [])[:8]:
                    val = (it.get("value") or "").strip()
                    # Clean trailing 'tiktok' so it's a clean TikTok search keyword!
                    cleaned = re.sub(r"\btiktok\b", "", val, flags=re.IGNORECASE)
                    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|")
                    if len(cleaned) < 4 or cleaned.lower() in {"thời trang", "quần áo", "phối đồ"}:
                        continue
                    q_enc = urllib.parse.quote_plus(cleaned)
                    out.append({
                        "keyword": cleaned,
                        "source_type": "autocomplete",
                        "source_label": "🔍 Gợi ý tìm kiếm VN",
                        "proof_url": f"https://www.tiktok.com/search?q={q_enc}",
                        "metric_hint": "",
                        "snippet": f'Gợi ý tìm kiếm thực tế từ "{seed.strip()}"',
                    })
        except Exception:
            pass
        return out

    merged: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for batch in ex.map(_one, seeds[:3]):
            merged.extend(batch)
    return merged


def _mine_hashtags_from_trend_cache(data_dir: Path, category: str) -> List[Dict[str, Any]]:
    """Zero-API bonus: extract real #hashtags & real total views from already-verified TikTok videos in fashion_trends.json."""
    fp = data_dir / "fashion_trends.json"
    if not fp.exists():
        return []
    try:
        cache = json.loads(fp.read_text(encoding="utf-8"))
        entry = cache.get(category) or cache.get("all") or {}
        raw_vids = (entry.get("raw_audit") or {}).get("top_videos") or []
    except Exception:
        return []

    tag_stats: Dict[str, Dict[str, Any]] = {}
    generic_skip = {"fyp", "foryou", "foryoupage", "viral", "xuhuong", "xuhuongtiktok", "xhtiktok", "tiktok", "capcut", "trending"}
    for v in raw_vids:
        txt = f"{v.get('title', '')} {v.get('description', '')}"
        views = int(v.get("views") or 0)
        for m in re.finditer(r"#([0-9A-Za-zÀ-ỹ_]{3,32})", txt):
            slug = m.group(1).strip()
            low = _strip_accents(slug).lower()
            if low in generic_skip:
                continue
            if low not in tag_stats:
                tag_stats[low] = {
                    "tag": f"#{slug}",
                    "slug": slug,
                    "proof_url": f"https://www.tiktok.com/tag/{urllib.parse.quote(slug)}",
                    "views": 0,
                    "video_hits": 0,
                }
            tag_stats[low]["views"] += views
            tag_stats[low]["video_hits"] += 1

    ranked = sorted(tag_stats.values(), key=lambda x: (x["video_hits"], x["views"]), reverse=True)
    out: List[Dict[str, Any]] = []
    for t in ranked[:10]:
        v_cnt = t["views"]
        hint = f"{v_cnt:,} view từ {t['video_hits']} video thật" if v_cnt > 0 else f"{t['video_hits']} video thật"
        out.append({
            "tag": t["tag"],
            "slug": t["slug"],
            "proof_url": t["proof_url"],
            "metric_hint": hint,
            "snippet": "Trích trực tiếp từ video TikTok thật đã kiểm chứng",
        })
    return out


def _enrich_keywords_with_ai(
    keywords: List[Dict[str, Any]],
    context_label: str,
    cfg: Dict[str, Any],
) -> Dict[int, Dict[str, str]]:
    """
    Fast optional AI enrichment: adds a practical 1-line Vietnamese 'usage_tip' (Hook/Ads/SEO tip)
    and refined intent for each VERIFIED real keyword — NEVER alters or invents keywords!
    """
    if not keywords:
        return {}
    cur_prov = cfg.get("provider", "gemini")
    api_keys = cfg.get("api_keys") or {}
    order = [cur_prov] + [
        p for p in ("gemini", "groq", "github_meta", "nvidia_meta", "openrouter")
        if p != cur_prov and api_keys.get(p)
    ]

    lines = [f"{i+1}. {k['keyword']} [{k['source_label']}]" for i, k in enumerate(keywords[:18])]
    prompt = f"""Ngữ cảnh: {context_label}
Dưới đây là danh sách {len(lines)} TỪ KHÓA TÌM KIẾM THẬT trên TikTok Việt Nam:
{chr(10).join(lines)}

Với mỗi số thứ tự (1..{len(lines)}), hãy viết 1 gợi ý ứng dụng thực chiến cực ngắn (<= 16 từ tiếng Việt) để shop thời trang khai thác từ khóa này làm Hook 3 giây đầu / tiêu đề SEO TikTok / chạy Meta Ads.
KHÔNG đổi hay thêm từ khóa mới. CHỈ TRẢ VỀ 1 JSON OBJECT:
{{"tips": [{{"idx": 1, "intent": "buy | style | trend", "tip": "Gợi ý <= 16 từ"}}]}}"""

    for prov in order:
        key = (api_keys.get(prov) or "").strip()
        if not key:
            continue
        preset = PROVIDER_PRESETS.get(prov, PROVIDER_PRESETS["gemini"])
        chosen_model = _resolve_model_for_provider(
            prov,
            cfg.get("model_id", "") if prov == cur_prov else preset["default_model"],
        )
        try:
            if prov == "gemini":
                from google import genai

                client = genai.Client(api_key=key)
                interaction = client.interactions.create(
                    model=chosen_model,
                    input=prompt,
                    generation_config={"thinking_level": "minimal"},
                    store=False,
                )
                text_out = interaction.output_text or ""
            else:
                base_url = (cfg.get("custom_base_url", "").strip() if prov == "custom" else preset["base_url"]).rstrip("/")
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                payload: Dict[str, Any] = {
                    "model": chosen_model,
                    "temperature": 0.3,
                    "max_tokens": 900,
                    "messages": [{"role": "user", "content": prompt}],
                }
                if "qwen3" in chosen_model.lower():
                    payload["reasoning_effort"] = "none"
                if prov in {"groq", "openrouter"}:
                    payload["response_format"] = {"type": "json_object"}
                with httpx.Client(timeout=25.0) as client:
                    resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                    if resp.status_code != 200:
                        continue
                    text_out = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")

            parsed = _extract_json_block(text_out)
            tips_map: Dict[int, Dict[str, str]] = {}
            for row in parsed.get("tips") or []:
                if not isinstance(row, dict):
                    continue
                try:
                    idx_i = int(row.get("idx", 0))
                except Exception:
                    continue
                if idx_i > 0:
                    tips_map[idx_i] = {
                        "tip": str(row.get("tip") or "").strip(),
                        "intent": str(row.get("intent") or "").lower().strip(),
                    }
            if tips_map:
                return tips_map
        except Exception:
            continue
    return {}


def _build_keyword_report(
    discover_items: List[Dict[str, Any]],
    tag_items: List[Dict[str, Any]],
    auto_items: List[Dict[str, Any]],
    mined_tags: List[Dict[str, Any]],
    context_label: str,
    cfg: Dict[str, Any],
    max_keywords: int = 18,
) -> Dict[str, Any]:
    """Deduplicate, rank (TikTok Discover first -> Autocomplete), classify intent, and enrich with tactical tips."""
    combined: List[Dict[str, Any]] = []
    seen_norm = set()

    # 1. Official TikTok Discover keywords FIRST (highest authenticity — real TikTok /discover/<kw> pages!)
    for it in discover_items:
        nk = _norm_key(it["keyword"])
        if not nk or nk in seen_norm:
            continue
        seen_norm.add(nk)
        intent_key, intent_lbl = _classify_search_intent(it["keyword"])
        combined.append({
            **it,
            "intent": intent_key,
            "intent_label": intent_lbl,
            "usage_tip": "",
        })

    # 2. Supplement with real VN Search Autocomplete queries
    for it in auto_items:
        nk = _norm_key(it["keyword"])
        if not nk or nk in seen_norm:
            continue
        seen_norm.add(nk)
        intent_key, intent_lbl = _classify_search_intent(it["keyword"])
        combined.append({
            **it,
            "intent": intent_key,
            "intent_label": intent_lbl,
            "usage_tip": "",
        })

    combined = combined[:max_keywords]

    # Merge & deduplicate real hashtags (mined from real viral videos + official TikTok /tag/ pages)
    hashtags: List[Dict[str, Any]] = []
    seen_tags = set()
    for t in (mined_tags + tag_items):
        nt = _norm_key(t.get("slug") or t.get("tag", "").lstrip("#"))
        if not nt or nt in seen_tags:
            continue
        seen_tags.add(nt)
        hashtags.append(t)
        if len(hashtags) >= 14:
            break

    # Optional fast AI tactical tips (NEVER invents or modifies any keyword/URL!)
    intent_lbl_map = {
        "buy": "🛒 Hỏi mua / Sản phẩm",
        "style": "👗 Hỏi cách phối đồ",
        "trend": "🔥 Xu hướng / Review",
    }
    tips_map = _enrich_keywords_with_ai(combined, context_label, cfg)
    for idx, item in enumerate(combined, 1):
        item["rank"] = idx
        ai_row = tips_map.get(idx)
        if ai_row:
            if ai_row.get("tip"):
                item["usage_tip"] = ai_row["tip"]
            if ai_row.get("intent") in intent_lbl_map:
                item["intent"] = ai_row["intent"]
                item["intent_label"] = intent_lbl_map[ai_row["intent"]]
        if not item["usage_tip"]:
            if item["intent"] == "style":
                item["usage_tip"] = "Quay Reels hướng dẫn phối đồ theo đúng cụm từ này rồi gắn giỏ hàng / kêu gọi inbox."
            elif item["intent"] == "buy":
                item["usage_tip"] = "Đưa cụm từ vào 3 giây đầu video & tiêu đề để bắt đúng khách đang chủ động hỏi mua."
            else:
                item["usage_tip"] = "Chèn từ khóa vào chữ Hook mở đầu & hashtag để ăn đề xuất tìm kiếm TikTok/Reels."

    discover_cnt = sum(1 for k in combined if k["source_type"] == "tiktok_discover")
    auto_cnt = sum(1 for k in combined if k["source_type"] == "autocomplete")
    return {
        "keywords": combined,
        "hashtags": hashtags,
        "seo_hashtag_pack": " ".join(h["tag"] for h in hashtags[:10]),
        "audit_stats": {
            "total_keywords": len(combined),
            "discover_count": discover_cnt,
            "autocomplete_count": auto_cnt,
            "hashtags_count": len(hashtags),
        },
    }


def _kw_cache_file(data_dir: Path) -> Path:
    return data_dir / "tiktok_keywords.json"


def _load_kw_cache(data_dir: Path) -> Dict[str, Any]:
    fp = _kw_cache_file(data_dir)
    with _KW_CACHE_LOCK:
        if fp.exists():
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
    return {}


def _save_kw_cache(data_dir: Path, category: str, entry: Dict[str, Any]) -> None:
    fp = _kw_cache_file(data_dir)
    with _KW_CACHE_LOCK:
        data: Dict[str, Any] = {}
        if fp.exists():
            try:
                loaded = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        data[category] = entry
        fp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_kw_fresh(entry: Optional[Dict[str, Any]]) -> bool:
    if not entry or not entry.get("keywords"):
        return False
    updated_ts = float(entry.get("updated_ts") or 0)
    if updated_ts <= 0 or (time.time() - updated_ts) >= REFRESH_INTERVAL_SECONDS:
        return False
    try:
        if datetime.fromtimestamp(updated_ts, tz=VN_TZ).date() != _now_vn().date():
            return False
    except Exception:
        pass
    return True


def get_top_tiktok_keywords(
    data_dir: Path,
    cfg: Dict[str, Any],
    category: str = "all",
    force: bool = False,
) -> Dict[str, Any]:
    """Return cached (3h TTL) or freshly verified Top Searched TikTok Fashion Keywords for `category`."""
    cat = category if category in KW_CATEGORIES else "all"
    cache = _load_kw_cache(data_dir)
    existing = cache.get(cat)

    if not force and _is_kw_fresh(existing):
        out = dict(existing)
        out["from_cache"] = True
        out["next_update_in_minutes"] = max(1, int((float(out.get("next_update_ts", 0)) - time.time()) // 60))
        return out

    lock = _KW_IN_FLIGHT.setdefault(cat, threading.Lock())
    with lock:
        if not force:
            recheck = _load_kw_cache(data_dir).get(cat)
            if _is_kw_fresh(recheck):
                out = dict(recheck)
                out["from_cache"] = True
                out["next_update_in_minutes"] = max(1, int((float(out.get("next_update_ts", 0)) - time.time()) // 60))
                return out

        now_vn = _now_vn()
        cat_cfg = KW_CATEGORIES[cat]
        serper_key = cfg.get("serper_api_key", "")
        if not serper_key.strip():
            raise RuntimeError("Cần SERPER_API_KEY trong ⚙️ Cài đặt AI để quét từ khóa TikTok Discover thật.")

        if cat == "seasonal":
            season_note, disc_q, tag_q, auto_seeds = _seasonal_kw_queries(now_vn)
        else:
            season_note = f"{cat_cfg['label']} — Dữ liệu tìm kiếm thực tế tại Việt Nam ({now_vn.strftime('%d/%m/%Y')})"
            disc_q = list(cat_cfg["discover_queries"])
            tag_q = list(cat_cfg["tag_queries"])
            auto_seeds = list(cat_cfg["autocomplete_seeds"])

        with ThreadPoolExecutor(max_workers=3) as ex:
            f_disc = ex.submit(_serper_discover_batch, disc_q, serper_key, "qdr:m")
            f_tags = ex.submit(_serper_tags_batch, tag_q, serper_key)
            f_auto = ex.submit(_serper_autocomplete_batch, auto_seeds, serper_key)
            disc_items = f_disc.result() or []
            tag_items = f_tags.result() or []
            auto_items = f_auto.result() or []

        # If tbs=qdr:m returned few Discover items, top up without tbs date cap
        if len(disc_items) < 8:
            disc_items.extend(_serper_discover_batch(disc_q[:2], serper_key, ""))

        mined_tags = _mine_hashtags_from_trend_cache(data_dir, cat)
        built = _build_keyword_report(
            discover_items=disc_items,
            tag_items=tag_items,
            auto_items=auto_items,
            mined_tags=mined_tags,
            context_label=season_note,
            cfg=cfg,
            max_keywords=18,
        )
        next_vn = now_vn + timedelta(seconds=REFRESH_INTERVAL_SECONDS)
        result = {
            "category": cat,
            "category_label": cat_cfg["label"],
            "season_note": season_note,
            "updated_at": now_vn.isoformat(),
            "updated_ts": time.time(),
            "updated_vn": now_vn.strftime("%H:%M · %d/%m/%Y"),
            "next_update_ts": time.time() + REFRESH_INTERVAL_SECONDS,
            "next_update_vn": next_vn.strftime("%H:%M · %d/%m/%Y"),
            "next_update_in_minutes": int(REFRESH_INTERVAL_SECONDS // 60),
            "from_cache": False,
            **built,
        }
        _save_kw_cache(data_dir, cat, result)
        return result


def lookup_product_tiktok_keywords(seed_query: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """On-demand real TikTok keyword explorer for ANY product (e.g. 'áo ngực', 'quần nỉ', 'áo dài bé gái')."""
    q = re.sub(r"\s+", " ", (seed_query or "").strip())
    if not q:
        raise ValueError("Vui lòng nhập tên sản phẩm cần tra từ khóa TikTok.")
    serper_key = cfg.get("serper_api_key", "")
    if not serper_key.strip():
        raise RuntimeError("Cần SERPER_API_KEY trong ⚙️ Cài đặt AI để tra từ khóa TikTok Discover thật.")

    disc_q = [
        f"site:tiktok.com/discover {q}",
        f"site:tiktok.com/discover phối đồ {q}",
        f"site:tiktok.com/discover shop {q}",
    ]
    tag_q = [f"site:tiktok.com/tag {q}"]
    auto_seeds = [f"{q} tiktok ", f"{q} ", f"phối đồ {q} "]

    with ThreadPoolExecutor(max_workers=3) as ex:
        f_disc = ex.submit(_serper_discover_batch, disc_q, serper_key, "")
        f_tags = ex.submit(_serper_tags_batch, tag_q, serper_key)
        f_auto = ex.submit(_serper_autocomplete_batch, auto_seeds, serper_key)
        disc_items = f_disc.result() or []
        tag_items = f_tags.result() or []
        auto_items = f_auto.result() or []

    built = _build_keyword_report(
        discover_items=disc_items,
        tag_items=tag_items,
        auto_items=auto_items,
        mined_tags=[],
        context_label=f'Tra cứu từ khóa TikTok liên quan đến sản phẩm "{q}"',
        cfg=cfg,
        max_keywords=16,
    )
    now_vn = _now_vn()
    return {
        "query": q,
        "updated_vn": now_vn.strftime("%H:%M · %d/%m/%Y"),
        **built,
    }


def start_keywords_background_refresher(data_dir: Path, load_config_fn: Callable[[], Dict[str, Any]]) -> None:
    """Daemon thread keeping Top TikTok Fashion Keywords fresh every 3 hours (real-time)."""
    global _KW_REFRESHER_STARTED
    if _KW_REFRESHER_STARTED:
        return
    _KW_REFRESHER_STARTED = True

    def _loop():
        # Stagger 25s after server boot so fashion_trends finishes warming first
        time.sleep(25.0)
        while True:
            try:
                cfg = load_config_fn()
                if cfg.get("serper_api_key", "").strip():
                    cache = _load_kw_cache(data_dir)
                    for cat in ("all", "women", "kids", "men", "seasonal"):
                        if not _is_kw_fresh(cache.get(cat)):
                            try:
                                get_top_tiktok_keywords(data_dir=data_dir, cfg=cfg, category=cat, force=False)
                            except Exception:
                                pass
                            time.sleep(4.0)
            except Exception:
                pass
            time.sleep(900.0)

    t = threading.Thread(target=_loop, daemon=True, name="tiktok-keywords-3h-refresher")
    t.start()
