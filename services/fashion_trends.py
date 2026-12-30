import json
import re
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from services.meta_scorer import PROVIDER_PRESETS, _extract_json_block, _resolve_model_for_provider


VN_TZ = timezone(timedelta(hours=7))
REFRESH_INTERVAL_SECONDS = 3 * 3600  # 3 hours real-time refresh

TREND_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "all": {
        "key": "all",
        "label": "🔥 Tất cả thời trang",
        "short_label": "Tất cả",
        "desc": "Tổng hợp Top xu hướng thời trang bán chạy & viral nhất Việt Nam hôm nay (Nữ, Trẻ em, Nam, Theo mùa)",
        "serper_queries": [
            ("search", "site:tiktok.com/@ xu hướng thời trang bán chạy", "qdr:w"),
            ("videos", "thời trang lên xu hướng bán chạy tiktok", "qdr:w"),
            ("search", "xu hướng thời trang việt nam nổi bật", "qdr:w"),
        ],
        "rss_queries": [
            "xu hướng thời trang Việt Nam",
            "thời trang bán chạy TikTok Shop",
        ],
    },
    "women": {
        "key": "women",
        "label": "👗 Thời trang nữ",
        "short_label": "Thời trang nữ",
        "desc": "Váy đầm, áo khoác nữ, đồ bộ mặc nhà, thời trang công sở, đồ lót nữ đang lên xu hướng",
        "serper_queries": [
            ("search", "site:tiktok.com/@ thời trang nữ mẫu mới xu hướng", "qdr:w"),
            ("videos", "váy áo khoác đồ bộ nữ hot trend tiktok", "qdr:w"),
            ("search", "site:tiktok.com/@ đồ lót áo ngực nữ bán chạy", "qdr:m"),
        ],
        "rss_queries": [
            "xu hướng thời trang nữ Việt Nam",
            "áo khoác váy nữ hot trend",
        ],
    },
    "kids": {
        "key": "kids",
        "label": "👶 Thời trang trẻ em",
        "short_label": "Trẻ em",
        "desc": "Đồ bộ bé trai/bé gái, áo phao trẻ em, set đồ đi học, đi chơi, thu đông cho bé",
        "serper_queries": [
            ("search", "site:tiktok.com/@ quần áo trẻ em mẫu mới bán chạy", "qdr:w"),
            ("videos", "đồ bộ trẻ em áo khoác cho bé hot tiktok", "qdr:w"),
            ("search", "site:tiktok.com/@ set đồ cho bé xu hướng", "qdr:m"),
        ],
        "rss_queries": [
            "thời trang trẻ em xu hướng",
            "quần áo trẻ em bán chạy",
        ],
    },
    "men": {
        "key": "men",
        "label": "👔 Thời trang nam",
        "short_label": "Thời trang nam",
        "desc": "Áo khoác nam, quần nỉ, quần jean/kaki, áo thun, phối đồ streetwear & công sở nam",
        "serper_queries": [
            ("search", "site:tiktok.com/@ thời trang nam phối đồ xu hướng", "qdr:w"),
            ("videos", "áo khoác quần nỉ nam hot trend tiktok", "qdr:w"),
            ("search", "site:tiktok.com/@ outfit nam bán chạy streetwear", "qdr:m"),
        ],
        "rss_queries": [
            "xu hướng thời trang nam Việt Nam",
            "phối đồ nam hot trend",
        ],
    },
    "seasonal": {
        "key": "seasonal",
        "label": "🗓️ Theo mùa / Dịp lễ",
        "short_label": "Theo mùa / Dịp lễ",
        "desc": "Sản phẩm theo đúng thời tiết & dịp lễ sắp tới tại Việt Nam (Mùa đông, Tết, Lễ hội, Đi biển...)",
        "serper_queries": [],  # Dynamically built from current VN month!
        "rss_queries": [],
    },
}


_CACHE_LOCK = threading.Lock()
_IN_FLIGHT_LOCKS: Dict[str, threading.Lock] = {k: threading.Lock() for k in TREND_CATEGORIES}
_REFRESHER_STARTED = False


def _now_vn() -> datetime:
    return datetime.now(VN_TZ)


def _season_context_vn(now_vn: datetime) -> Tuple[str, List[Tuple[str, str, str]], List[str]]:
    """Return current Vietnamese fashion season context + seasonal queries based on real-time VN month."""
    m = now_vn.month
    d = now_vn.day
    if m == 12 or (m == 1 and d <= 28):
        ctx = f"Tháng {m}/{now_vn.year} — Cao điểm MÙA ĐÔNG (giữ ấm, áo phao, quần nỉ lót lông, áo len, áo giữ nhiệt) và cao điểm sắm ĐỒ TẾT (áo dài cách tân, váy đỏ, set đi chơi Tết)."
        serper_q = [
            ("search", "site:tiktok.com/@ quần áo mùa đông giữ ấm bán chạy", "qdr:w"),
            ("videos", "áo dài tết đồ đi chơi tết hot trend tiktok", "qdr:w"),
            ("search", "site:tiktok.com/@ áo khoác phao quần nỉ lót lông", "qdr:w"),
        ]
        rss_q = ["thời trang mùa đông bán chạy", "áo dài Tết xu hướng"]
    elif m in {2, 3, 4}:
        ctx = f"Tháng {m}/{now_vn.year} — Thời trang ĐẦU XUÂN / GIAO MÙA & Du lịch lễ 30/4 (áo cardigan mỏng, váy hoa nhí, sơ mi kiểu, đồ đi chơi du lịch)."
        serper_q = [
            ("search", "site:tiktok.com/@ thời trang mùa xuân du lịch mẫu mới", "qdr:w"),
            ("videos", "váy đi du lịch phối đồ mùa xuân tiktok", "qdr:w"),
            ("search", "site:tiktok.com/@ áo sơ mi kiểu cardigan mỏng bán chạy", "qdr:m"),
        ]
        rss_q = ["thời trang mùa xuân Việt Nam", "váy đi du lịch hot trend"]
    elif m in {5, 6, 7, 8}:
        ctx = f"Tháng {m}/{now_vn.year} — Cao điểm MÙA HÈ & ĐI BIỂN (áo chống nắng UV, váy maxi đi biển, đồ bộ lanh/cotton mát, quần short, áo thun mát)."
        serper_q = [
            ("search", "site:tiktok.com/@ thời trang mùa hè đi biển chống nắng", "qdr:w"),
            ("videos", "váy đi biển áo chống nắng hot trend tiktok", "qdr:w"),
            ("search", "site:tiktok.com/@ đồ bộ mùa hè cotton bán chạy", "qdr:m"),
        ]
        rss_q = ["thời trang mùa hè đi biển Việt Nam", "áo chống nắng xu hướng"]
    else:  # Sep, Oct, Nov
        ctx = f"Tháng {m}/{now_vn.year} — Thời trang THU ĐÔNG & GIAO MÙA (áo len mỏng, cardigan, blazer, hoodie, quần ống rộng, set thu đông cho bé & nữ)."
        serper_q = [
            ("search", "site:tiktok.com/@ thời trang thu đông mẫu mới xu hướng", "qdr:w"),
            ("videos", "set đồ thu đông blazer hoodie hot trend tiktok", "qdr:w"),
            ("search", "site:tiktok.com/@ áo khoác thu đông bán chạy", "qdr:m"),
        ]
        rss_q = ["thời trang thu đông Việt Nam", "áo khoác thu đông hot trend"]
    return ctx, serper_q, rss_q


def _fetch_google_news_rss(queries: List[str], max_items: int = 8) -> List[Dict[str, str]]:
    """100% free, unlimited real-time Vietnamese fashion news signals via Google News RSS."""
    out: List[Dict[str, str]] = []
    seen_titles = set()
    with httpx.Client(timeout=8.0, follow_redirects=True) as client:
        for q in queries[:2]:
            try:
                url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q)}&hl=vi&gl=VN&ceid=VN:vi"
                r = client.get(url, headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code != 200:
                    continue
                root = ET.fromstring(r.text)
                for item in root.findall(".//item")[:6]:
                    title = (item.findtext("title") or "").strip()
                    pub = (item.findtext("pubDate") or "").strip()
                    if title and title not in seen_titles:
                        seen_titles.add(title)
                        out.append({"source": "Google News VN", "title": title, "snippet": pub, "url": ""})
                        if len(out) >= max_items:
                            return out
            except Exception:
                continue
    return out


def _collect_live_fashion_signals(
    category: str,
    serper_key: str = "",
    tavily_key: str = "",
) -> Tuple[List[Dict[str, str]], str]:
    """Gather real-time Vietnamese fashion signals from Serper (past 7 days) / Tavily / Google News RSS."""
    now_vn = _now_vn()
    season_ctx, season_serper, season_rss = _season_context_vn(now_vn)
    cat_cfg = TREND_CATEGORIES.get(category, TREND_CATEGORIES["all"])

    serper_queries = season_serper if category == "seasonal" else list(cat_cfg["serper_queries"])
    rss_queries = season_rss if category == "seasonal" else list(cat_cfg["rss_queries"])

    signals: List[Dict[str, str]] = []
    seen_urls = set()

    # 1. Serper Google Search & Videos filtered by recency (qdr:w / qdr:m) — fast ~0.4s per call!
    if serper_key.strip():
        headers = {"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"}
        with httpx.Client(timeout=10.0) as client:
            for ep, q_str, tbs in serper_queries[:3]:
                try:
                    payload: Dict[str, Any] = {"q": q_str, "gl": "vn", "hl": "vi", "tbs": tbs}
                    r = client.post(f"https://google.serper.dev/{ep}", headers=headers, json=payload)
                    if r.status_code != 200:
                        continue
                    body = r.json()
                    items = body.get("videos") or body.get("organic") or []
                    for it in items[:7]:
                        title = (it.get("title") or "").replace(" | TikTok", "").strip()
                        snippet = (it.get("snippet") or "").strip()
                        link = (it.get("link") or "").strip()
                        date_str = (it.get("date") or "").strip()
                        if not title:
                            continue
                        is_tt = bool(re.search(r"tiktok\.com/@[A-Za-z0-9._-]+/video/\d+", link))
                        clean_url = link if is_tt else ""
                        if clean_url and clean_url in seen_urls:
                            continue
                        if clean_url:
                            seen_urls.add(clean_url)
                        signals.append({
                            "source": "TikTok Trend VN" if is_tt else "Google VN",
                            "title": title[:110],
                            "snippet": f"{date_str} · {snippet[:140]}".strip(" ·"),
                            "url": clean_url,
                        })
                except Exception:
                    continue

    # 2. Tavily fallback if Serper returned too few signals
    if len(signals) < 5 and tavily_key.strip():
        q_tavily = f"{cat_cfg['short_label']} thời trang hot trend bán chạy TikTok Việt Nam {now_vn.year}"
        try:
            with httpx.Client(timeout=12.0) as client:
                r = client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": tavily_key.strip(),
                        "query": q_tavily,
                        "max_results": 10,
                        "search_depth": "basic",
                        "days": 14,
                    },
                )
                if r.status_code == 200:
                    for it in (r.json().get("results") or [])[:8]:
                        link = (it.get("url") or "").strip()
                        is_tt = bool(re.search(r"tiktok\.com/@[A-Za-z0-9._-]+/video/\d+", link))
                        signals.append({
                            "source": "TikTok Trend VN" if is_tt else "Web VN",
                            "title": (it.get("title") or "")[:110],
                            "snippet": (it.get("content") or "")[:140],
                            "url": link if is_tt else "",
                        })
        except Exception:
            pass

    # 3. Always enrich with 100% free Google News VN RSS (0 quota!)
    signals.extend(_fetch_google_news_rss(rss_queries, max_items=6))
    return signals[:24], season_ctx


TRENDS_SYSTEM_PROMPT = """Bạn là Chuyên gia Nghiên cứu Xu hướng Thời trang & Quảng cáo TikTok/Facebook Ads tại Việt Nam.

Nhiệm vụ: Dựa vào ngày giờ hiện tại, bối cảnh thời tiết/mùa vụ Việt Nam và danh sách tín hiệu thực tế vừa quét từ TikTok & Google Việt Nam, hãy tổng hợp **TOP 6 TREND THỜI TRANG ĐÁNG BÁN & CHẠY ADS NHẤT NGAY LÚC NÀY** cho đúng phân mục được yêu cầu.

Quy tắc bắt buộc:
1. 100% tiếng Việt thực chiến, sát thị trường bán lẻ TikTok Shop & Facebook Reels Việt Nam.
2. `search_keyword` PHẢI là từ khóa ngắn gọn 2–5 từ tiếng Việt chuẩn để tìm thẳng ra hàng chục video bán hàng trên TikTok (VD: "quần nỉ lót lông", "áo dài cách tân", "set đồ thu đông cho bé", "áo khoác dạ nữ").
3. Nếu phân mục là "all" (Tất cả), hãy dàn trải đều đủ các ngách: Thời trang nữ (`women`), Trẻ em (`kids`), Thời trang nam (`men`), và Theo mùa/Dịp lễ (`seasonal`). Nếu là 1 ngách riêng (`women`, `kids`, `men`, `seasonal`), TẤT CẢ 6 trend phải thuộc đúng ngách đó!
4. Nếu trong danh sách tín hiệu có link `https://www.tiktok.com/@.../video/...` khớp với trend, hãy gắn vào `sample_url` (KHÔNG tự bịa link TikTok; nếu không có link khớp thì để chuỗi rỗng `""`).
5. KHÔNG dùng dấu ngoặc kép thừa bên trong chuỗi giá trị JSON.

CHỈ TRẢ VỀ 1 OBJECT JSON HỢP LỆ DUY NHẤT:
{
  "summary": "1-2 câu tóm tắt ngắn gọn bức tranh thị trường thời trang Việt Nam ngay lúc này",
  "trends": [
    {
      "rank": 1,
      "name": "Tên sản phẩm / trend nổi bật (ngắn gọn, hấp dẫn)",
      "search_keyword": "từ khóa 2-5 từ để quét TikTok",
      "category": "women | kids | men | seasonal",
      "category_label": "Thời trang nữ | Thời trang trẻ em | Thời trang nam | Theo mùa / Dịp lễ",
      "heat": "BÙNG NỔ | ĐANG LÊN | NGÁCH TIỀM NĂNG",
      "heat_score": 95,
      "why_trending": "1 câu giải thích vì sao đang bán chạy / lên xu hướng hôm nay",
      "target_audience": "Tệp khách mua chính (độ tuổi, giới tính, nhu cầu)",
      "price_range": "Tầm giá dễ chốt đơn (VD: 149K - 259K)",
      "hook_idea": "Ý tưởng quay 3 giây đầu (Hook) đang dễ lên xu hướng & ra đơn",
      "hashtags": "#hashtag1 #hashtag2 #hashtag3",
      "sample_url": ""
    }
  ]
}"""


def _synthesize_trends_with_ai(
    category: str,
    signals: List[Dict[str, str]],
    season_ctx: str,
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    now_vn = _now_vn()
    cat_cfg = TREND_CATEGORIES.get(category, TREND_CATEGORIES["all"])

    signal_lines = []
    for i, s in enumerate(signals[:20], 1):
        u_part = f" | URL: {s['url']}" if s.get("url") else ""
        signal_lines.append(f"{i}. [{s['source']}] {s['title']} — {s['snippet']}{u_part}")
    signals_blob = "\n".join(signal_lines) if signal_lines else "(Chưa có tín hiệu web — hãy phân tích theo đúng mùa vụ thời trang Việt Nam hiện tại)"

    user_prompt = f"""Thời điểm hiện tại (giờ Việt Nam): {now_vn.strftime('%H:%M ngày %d/%m/%Y')}
Bối cảnh mùa vụ Việt Nam: {season_ctx}
Phân mục cần tổng hợp: {cat_cfg['label']} (key: "{category}") — {cat_cfg['desc']}

Tín hiệu thị trường thực tế vừa quét từ TikTok & Google Việt Nam:
{signals_blob}

Hãy tổng hợp đúng 6 trend thời trang nóng nhất, sát thực tế kinh doanh nhất ngay lúc này dưới dạng JSON!"""

    cur_prov = cfg.get("provider", "gemini")
    api_keys = cfg.get("api_keys") or {}
    order = [cur_prov] + [
        p for p in ("gemini", "groq", "github_meta", "nvidia_meta", "openrouter", "meta")
        if p != cur_prov and api_keys.get(p)
    ]

    last_err: Optional[Exception] = None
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
                    system_instruction=TRENDS_SYSTEM_PROMPT,
                    input=user_prompt,
                    generation_config={"thinking_level": "minimal"},
                    store=False,
                )
                text_out = interaction.output_text or ""
            else:
                base_url = (cfg.get("custom_base_url", "").strip() if prov == "custom" else preset["base_url"]).rstrip("/")
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                payload: Dict[str, Any] = {
                    "model": chosen_model,
                    "temperature": 0.4,
                    "max_tokens": 1300 if prov == "groq" else 2000,
                    "messages": [
                        {"role": "system", "content": TRENDS_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                if "qwen3" in chosen_model.lower():
                    payload["reasoning_effort"] = "none"
                if prov in {"groq", "openrouter"}:
                    payload["response_format"] = {"type": "json_object"}
                with httpx.Client(timeout=45.0) as client:
                    resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                    if resp.status_code != 200:
                        raise RuntimeError(f"API lỗi ({resp.status_code}): {resp.text[:220]}")
                    text_out = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")

            parsed = _extract_json_block(text_out)
            raw_trends = parsed.get("trends") or []
            if not isinstance(raw_trends, list) or not raw_trends:
                raise RuntimeError("AI không trả về danh sách trend hợp lệ.")

            # Validate sample URLs so only real TikTok URLs from collected signals are kept
            valid_signal_urls = {s["url"] for s in signals if s.get("url")}
            clean_trends: List[Dict[str, Any]] = []
            cat_label_map = {
                "women": "Thời trang nữ",
                "kids": "Thời trang trẻ em",
                "men": "Thời trang nam",
                "seasonal": "Theo mùa / Dịp lễ",
            }
            for idx, t in enumerate(raw_trends[:8], 1):
                if not isinstance(t, dict):
                    continue
                t_cat = str(t.get("category") or (category if category != "all" else "women")).lower().strip()
                if t_cat not in cat_label_map:
                    t_cat = category if category in cat_label_map else "women"
                s_url = str(t.get("sample_url") or "").strip()
                if s_url not in valid_signal_urls:
                    s_url = ""
                heat = str(t.get("heat") or "ĐANG LÊN").upper().strip()
                if heat not in {"BÙNG NỔ", "ĐANG LÊN", "NGÁCH TIỀM NĂNG"}:
                    heat = "ĐANG LÊN"
                try:
                    h_score = max(60, min(99, int(round(float(t.get("heat_score", 85))))))
                except Exception:
                    h_score = 85
                clean_trends.append({
                    "rank": idx,
                    "name": str(t.get("name") or "").strip(),
                    "search_keyword": str(t.get("search_keyword") or t.get("name") or "").strip(),
                    "category": t_cat,
                    "category_label": cat_label_map[t_cat],
                    "heat": heat,
                    "heat_score": h_score,
                    "why_trending": str(t.get("why_trending") or "").strip(),
                    "target_audience": str(t.get("target_audience") or "").strip(),
                    "price_range": str(t.get("price_range") or "").strip(),
                    "hook_idea": str(t.get("hook_idea") or "").strip(),
                    "hashtags": str(t.get("hashtags") or "").strip(),
                    "sample_url": s_url,
                })

            next_vn = now_vn + timedelta(seconds=REFRESH_INTERVAL_SECONDS)
            return {
                "category": category,
                "category_label": cat_cfg["label"],
                "updated_at": now_vn.isoformat(),
                "updated_ts": time.time(),
                "updated_vn": now_vn.strftime("%H:%M · %d/%m/%Y"),
                "next_update_ts": time.time() + REFRESH_INTERVAL_SECONDS,
                "next_update_vn": next_vn.strftime("%H:%M · %d/%m/%Y"),
                "season_note": season_ctx,
                "summary": str(parsed.get("summary") or "").strip(),
                "trends": clean_trends,
                "sources_count": len(signals),
                "model_used": f"{prov.upper()} · {chosen_model}",
            }
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(f"Không tổng hợp được Trend Thời Trang: {last_err or 'Chưa cấu hình API Key AI'}")


def _cache_file(data_dir: Path) -> Path:
    return data_dir / "fashion_trends.json"


def _load_cache(data_dir: Path) -> Dict[str, Any]:
    fp = _cache_file(data_dir)
    with _CACHE_LOCK:
        if fp.exists():
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
    return {}


def _save_cache_entry(data_dir: Path, category: str, entry: Dict[str, Any]) -> None:
    fp = _cache_file(data_dir)
    with _CACHE_LOCK:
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


def _is_fresh(entry: Optional[Dict[str, Any]]) -> bool:
    if not entry or not entry.get("trends"):
        return False
    updated_ts = float(entry.get("updated_ts") or 0)
    if updated_ts <= 0:
        return False
    # Fresh if within 3-hour window AND same VN calendar day
    age = time.time() - updated_ts
    if age >= REFRESH_INTERVAL_SECONDS:
        return False
    try:
        upd_day = datetime.fromtimestamp(updated_ts, tz=VN_TZ).date()
        if upd_day != _now_vn().date():
            return False
    except Exception:
        pass
    return True


def get_fashion_trends(
    data_dir: Path,
    cfg: Dict[str, Any],
    category: str = "all",
    force: bool = False,
) -> Dict[str, Any]:
    """Return cached (3h TTL) or freshly generated real-time fashion trends for `category`."""
    cat = category if category in TREND_CATEGORIES else "all"
    cache = _load_cache(data_dir)
    existing = cache.get(cat)

    if not force and _is_fresh(existing):
        out = dict(existing)
        out["from_cache"] = True
        out["next_update_in_minutes"] = max(1, int((float(out.get("next_update_ts", 0)) - time.time()) // 60))
        out["categories"] = [
            {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
            for c in TREND_CATEGORIES.values()
        ]
        return out

    # Serialize refresh per category so concurrent users never trigger duplicate API calls
    lock = _IN_FLIGHT_LOCKS.setdefault(cat, threading.Lock())
    with lock:
        # Re-check cache in case another request just finished refreshing it
        if not force:
            recheck = _load_cache(data_dir).get(cat)
            if _is_fresh(recheck):
                out = dict(recheck)
                out["from_cache"] = True
                out["next_update_in_minutes"] = max(1, int((float(out.get("next_update_ts", 0)) - time.time()) // 60))
                out["categories"] = [
                    {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
                    for c in TREND_CATEGORIES.values()
                ]
                return out

        try:
            signals, season_ctx = _collect_live_fashion_signals(
                category=cat,
                serper_key=cfg.get("serper_api_key", ""),
                tavily_key=cfg.get("tavily_api_key", ""),
            )
            fresh = _synthesize_trends_with_ai(
                category=cat,
                signals=signals,
                season_ctx=season_ctx,
                cfg=cfg,
            )
            _save_cache_entry(data_dir, cat, fresh)
            out = dict(fresh)
            out["from_cache"] = False
            out["next_update_in_minutes"] = int(REFRESH_INTERVAL_SECONDS // 60)
            out["categories"] = [
                {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
                for c in TREND_CATEGORIES.values()
            ]
            return out
        except Exception as exc:
            # Graceful fallback to last known cached report if transient error occurs
            if existing and existing.get("trends"):
                out = dict(existing)
                out["from_cache"] = True
                out["warning"] = f"Tạm dùng bản Trend gần nhất ({str(exc)[:100]})"
                out["next_update_in_minutes"] = 15
                out["categories"] = [
                    {"key": c["key"], "label": c["label"], "short_label": c["short_label"], "desc": c["desc"]}
                    for c in TREND_CATEGORIES.values()
                ]
                return out
            raise


def start_trends_background_refresher(data_dir: Path, load_config_fn: Callable[[], Dict[str, Any]]) -> None:
    """Lightweight daemon thread that automatically keeps 'all' fashion trends fresh every 3 hours (real-time)."""
    global _REFRESHER_STARTED
    if _REFRESHER_STARTED:
        return
    _REFRESHER_STARTED = True

    def _loop():
        # Brief delay at server boot so Render health check responds instantly first
        time.sleep(8.0)
        while True:
            try:
                cfg = load_config_fn()
                has_key = bool(cfg.get("api_key") or (cfg.get("api_keys") or {}))
                if has_key:
                    cache = _load_cache(data_dir)
                    # Refresh 'all' every 3 hours; also refresh any sub-category that users previously viewed!
                    cats_to_check = ["all"] + [k for k in cache.keys() if k in TREND_CATEGORIES and k != "all"]
                    for cat in cats_to_check:
                        if not _is_fresh(cache.get(cat)):
                            try:
                                get_fashion_trends(data_dir=data_dir, cfg=cfg, category=cat, force=False)
                            except Exception:
                                pass
                            time.sleep(3.0)
            except Exception:
                pass
            # Check every 15 minutes whether any 3-hour window has elapsed
            time.sleep(900.0)

    t = threading.Thread(target=_loop, daemon=True, name="fashion-trends-3h-refresher")
    t.start()
