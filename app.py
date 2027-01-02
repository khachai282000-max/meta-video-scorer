import hashlib
import hmac
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from services.auth_store import AuthStore
from services.fashion_trends import (
    TREND_CATEGORIES,
    get_fashion_trends,
    start_trends_background_refresher,
)
from services.tiktok_keywords import (
    get_top_tiktok_keywords,
    lookup_product_tiktok_keywords,
    start_keywords_background_refresher,
)
from services.image_editor import analyze_and_plan_image_edit, generate_trend_image
from services.meta_scorer import (
    PROVIDER_PRESETS,
    build_technical_only_report,
    generate_meta_post_content,
    score_video_with_meta_ai,
    transcribe_audio_groq,
)
from services.video_processor import (
    extract_audio_mp3,
    extract_frames_and_storyboards,
    probe_video,
)
from services.video_search import download_video, search_videos


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DOWNLOADS_DIR = BASE_DIR / "downloads"
STATIC_DIR = BASE_DIR / "static"

DATA_DIR.mkdir(parents=True, exist_ok=True)
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = DATA_DIR / "config.json"
HISTORY_FILE = DATA_DIR / "history.json"
SEEN_VIDEOS_FILE = DATA_DIR / "seen_videos.json"
SEEN_LOCK = threading.Lock()

app = FastAPI(title="Meta AI Video Finder & Scorer", version="1.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

AUTH_STORE = AuthStore(DATA_DIR)
PUBLIC_PATHS = {
    "/",
    "/favicon.ico",
    "/api/health",
    "/api/auth/me",
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/logout",
}


@app.middleware("http")
async def session_auth_guard(request: Request, call_next):
    """Protect all app APIs & media with signed session cookie and live user approval check."""
    path = request.url.path
    user = AUTH_STORE.verify_session(request.cookies.get("mvs_session", ""))
    request.state.user = user

    if path in PUBLIC_PATHS or path.startswith("/static/"):
        return await call_next(request)

    if not user:
        return JSONResponse({"detail": "Vui lòng đăng nhập tài khoản đã được duyệt."}, status_code=401)

    if path.startswith("/api/admin/") and user.get("role") != "admin":
        return JSONResponse({"detail": "Chỉ tài khoản Admin mới có quyền này."}, status_code=403)

    return await call_next(request)


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/media", StaticFiles(directory=str(DOWNLOADS_DIR)), name="media")

# In-memory job tracker
JOBS: Dict[str, Dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


def _load_config() -> Dict[str, Any]:
    env_keys = {
        "gemini": os.environ.get("GEMINI_API_KEY", "").strip(),
        "groq": os.environ.get("GROQ_API_KEY", "").strip(),
        "github_meta": os.environ.get("GITHUB_TOKEN", "").strip(),
        "nvidia_meta": os.environ.get("NVIDIA_API_KEY", "").strip(),
        "openrouter": os.environ.get("OPENROUTER_API_KEY", "").strip(),
        "meta": os.environ.get("META_LLAMA_API_KEY", "").strip(),
    }
    env_keys = {k: v for k, v in env_keys.items() if v}

    # Pick sensible default provider from env vars if running fresh on Cloud
    default_prov = os.environ.get("DEFAULT_PROVIDER", "").strip()
    if not default_prov:
        for cand in ("github_meta", "nvidia_meta", "gemini", "groq", "openrouter", "meta"):
            if cand in env_keys:
                default_prov = cand
                break
        else:
            default_prov = "gemini"

    default_cfg: Dict[str, Any] = {
        "provider": default_prov,
        "api_key": env_keys.get(default_prov, ""),
        "api_keys": dict(env_keys),
        "serper_api_key": os.environ.get("SERPER_API_KEY", "").strip(),
        "tavily_api_key": os.environ.get("TAVILY_API_KEY", "").strip(),
        "model_id": PROVIDER_PRESETS.get(default_prov, PROVIDER_PRESETS["gemini"])["default_model"],
        "custom_base_url": "",
        "enable_whisper": True,
    }
    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            default_cfg.update(saved)
        except Exception:
            pass
    # Merge env keys as fallback so Cloud Secrets always work without saving secrets in git
    if not default_cfg.get("serper_api_key") and os.environ.get("SERPER_API_KEY"):
        default_cfg["serper_api_key"] = os.environ.get("SERPER_API_KEY", "").strip()
    if not default_cfg.get("tavily_api_key") and os.environ.get("TAVILY_API_KEY"):
        default_cfg["tavily_api_key"] = os.environ.get("TAVILY_API_KEY", "").strip()
    api_keys = dict(env_keys)
    api_keys.update({k: v for k, v in (default_cfg.get("api_keys") or {}).items() if v})
    cur_prov = default_cfg.get("provider", default_prov)
    if default_cfg.get("api_key") and cur_prov not in api_keys:
        api_keys[cur_prov] = default_cfg["api_key"]
    default_cfg["api_keys"] = api_keys
    default_cfg["api_key"] = api_keys.get(cur_prov, default_cfg.get("api_key", ""))
    return default_cfg


def _save_config(cfg: Dict[str, Any]) -> None:
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_seen_video_ids() -> set:
    seen = set()
    with SEEN_LOCK:
        if SEEN_VIDEOS_FILE.exists():
            try:
                arr = json.loads(SEEN_VIDEOS_FILE.read_text(encoding="utf-8"))
                if isinstance(arr, list):
                    seen.update(str(x) for x in arr if x)
            except Exception:
                pass
    # Also include IDs/URLs from existing history.json
    for h in _load_history():
        for r in h.get("results") or []:
            if r.get("webpage_url"):
                seen.add(str(r["webpage_url"]))
                m_tt = re.search(r"/video/(\d+)", str(r["webpage_url"]))
                if m_tt:
                    seen.add(m_tt.group(1))
                m_yt = re.search(r"(?:v=|/shorts/)([A-Za-z0-9_-]{8,})", str(r["webpage_url"]))
                if m_yt:
                    seen.add(m_yt.group(1))
    return seen


def _remember_seen_videos(identifiers: List[str]) -> None:
    clean = [str(x).strip() for x in identifiers if x and str(x).strip()]
    if not clean:
        return
    with SEEN_LOCK:
        existing: List[str] = []
        if SEEN_VIDEOS_FILE.exists():
            try:
                existing = json.loads(SEEN_VIDEOS_FILE.read_text(encoding="utf-8"))
            except Exception:
                existing = []
        seen_set = set(existing)
        for item in clean:
            if item not in seen_set:
                existing.append(item)
                seen_set.add(item)
        # Keep most recent 1,500 seen IDs/URLs
        existing = existing[-1500:]
        SEEN_VIDEOS_FILE.write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")


def _clear_seen_videos() -> None:
    with SEEN_LOCK:
        SEEN_VIDEOS_FILE.write_text("[]", encoding="utf-8")


def _load_history() -> List[Dict[str, Any]]:
    if HISTORY_FILE.exists():
        try:
            return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def _append_history(job_summary: Dict[str, Any]) -> None:
    history = _load_history()
    # Replace if same job_id exists, otherwise prepend
    history = [h for h in history if h.get("job_id") != job_summary.get("job_id")]
    history.insert(0, job_summary)
    dropped = history[15:]
    history = history[:15]
    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    # Auto-clean oldest downloaded folders so free cloud storage stays lean
    for old in dropped:
        old_dir = DOWNLOADS_DIR / str(old.get("job_id") or "")
        if old_dir.exists() and old_dir.is_dir():
            shutil.rmtree(old_dir, ignore_errors=True)


def _to_media_url(path_str: str) -> str:
    try:
        rel = Path(path_str).resolve().relative_to(DOWNLOADS_DIR.resolve())
        return "/media/" + rel.as_posix()
    except Exception:
        return ""


def _update_job(job_id: str, **kwargs: Any) -> None:
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(kwargs)


def _append_log(job_id: str, msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id]["logs"].append(f"[{ts}] {msg}")
            JOBS[job_id]["current_step"] = msg


def _is_stop_requested(job_id: str) -> bool:
    with JOBS_LOCK:
        return bool(JOBS.get(job_id, {}).get("stop_requested"))


def _extract_youtube_id(url: str) -> str:
    m = re.search(r"(?:youtube\.com/shorts/|youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else ""


def _score_youtube_direct_with_gemini(
    job_id: str,
    cand: Dict[str, Any],
    query: str,
    goal: str,
    custom_caption: str,
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """Score a public YouTube Short directly via Gemini YouTube URI (immune to cloud IP blocks, 0s download!)."""
    yt_id = _extract_youtube_id(cand.get("url") or cand.get("webpage_url") or "")
    if not yt_id:
        raise RuntimeError("Không xác định được YouTube ID.")
    gemini_key = ((cfg.get("api_keys") or {}).get("gemini") or (cfg.get("api_key") if cfg.get("provider") == "gemini" else "")).strip()
    if not gemini_key:
        raise RuntimeError("Cần GEMINI_API_KEY để chấm trực tiếp link YouTube trên server Cloud.")

    watch_url = f"https://www.youtube.com/watch?v={yt_id}"
    embed_url = f"https://www.youtube.com/embed/{yt_id}"
    thumb_url = cand.get("thumbnail") or f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg"
    dur = float(cand.get("duration") or 0)
    is_short = "/shorts/" in (cand.get("url") or "") or (0 < dur <= 65)

    tech_info = {
        "width": 720 if is_short else 1280,
        "height": 1280 if is_short else 720,
        "duration": round(dur, 1),
        "fps": 30.0,
        "has_audio": True,
        "file_size_mb": 0.0,
        "aspect_ratio": "9:16 (Chuẩn Reels dọc)" if is_short else "16:9",
        "is_vertical": is_short,
        "is_reels_ratio": is_short,
        "tech_score": 90 if is_short else 72,
        "tech_checks": [
            {"label": "Nguồn YouTube trực tiếp", "status": "pass", "detail": "Gemini xem trực tiếp video & âm thanh gốc trên YouTube"},
            {"label": "Thời lượng", "status": "pass" if 6 <= dur <= 65 else "warn", "detail": f"{round(dur, 1)}s"},
        ],
    }

    _append_log(job_id, f'Đang gửi link YouTube trực tiếp vào Google Gemini chấm cả hình & tiếng: "{(cand.get("title") or "")[:45]}"...')
    score_result = score_video_with_meta_ai(
        vision_images=[],
        tech_info=tech_info,
        video_meta=cand,
        query=query,
        goal=goal,
        custom_caption=custom_caption,
        transcript="",
        provider="gemini",
        api_key=gemini_key,
        model_id=cfg.get("model_id") if cfg.get("provider") == "gemini" else PROVIDER_PRESETS["gemini"]["default_model"],
        video_path=None,
        youtube_url=watch_url,
    )

    uid = f"yt_{yt_id[:8]}_{uuid.uuid4().hex[:4]}"
    return {
        "uid": uid,
        "title": cand.get("title") or f"YouTube Video {yt_id}",
        "platform": cand.get("platform") or "YouTube Shorts",
        "webpage_url": cand.get("webpage_url") or watch_url,
        "uploader": cand.get("uploader") or "",
        "view_count": cand.get("view_count"),
        "like_count": cand.get("like_count"),
        "comment_count": cand.get("comment_count"),
        "description": cand.get("description") or "",
        "video_url": "",
        "embed_url": embed_url,
        "thumbnail_url": thumb_url,
        "preview_frames": [{"timestamp": "Thumbnail", "url": thumb_url}],
        "tech_info": tech_info,
        "score": score_result,
    }


def _process_and_score_single_video(
    job_id: str,
    video_file: Path,
    video_meta: Dict[str, Any],
    query: str,
    goal: str,
    custom_caption: str,
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    uid = video_meta.get("uid") or uuid.uuid4().hex[:10]
    frames_dir = video_file.parent / f"{uid}_frames"

    _append_log(job_id, f'Đang đo thông số kỹ thuật & tách khung hình: "{video_meta.get("title", "")[:45]}"...')
    tech_info = probe_video(video_file)
    frame_data = extract_frames_and_storyboards(
        video_path=video_file,
        frames_dir=frames_dir,
        duration=tech_info.get("duration", 0.0),
    )

    # Extract audio & transcribe via Groq Whisper whenever a Groq key is saved (even when Meta Llama 4 does scoring!)
    transcript = ""
    api_key = (cfg.get("api_key") or "").strip()
    provider = cfg.get("provider", "groq")
    groq_whisper_key = ((cfg.get("api_keys") or {}).get("groq") or (api_key if provider == "groq" else "")).strip()
    if tech_info.get("has_audio") and groq_whisper_key and provider != "gemini" and cfg.get("enable_whisper", True):
        _append_log(job_id, "Đang tách âm thanh & chuyển lời thoại tiếng Việt bằng Whisper...")
        audio_mp3 = frames_dir / "audio.mp3"
        extracted_audio = extract_audio_mp3(video_file, audio_mp3)
        if extracted_audio:
            transcript = transcribe_audio_groq(
                audio_path=extracted_audio,
                api_key=groq_whisper_key,
                base_url=PROVIDER_PRESETS["groq"]["base_url"],
                whisper_model=PROVIDER_PRESETS["groq"]["whisper_model"],
            )

    if api_key:
        provider_label = "Google Gemini (Video gốc .mp4)" if provider == "gemini" else f"Meta AI ({cfg.get('model_id')})"
        _append_log(job_id, f"Đang gửi vào {provider_label} chấm điểm chuẩn Meta Reels/Ads...")
        try:
            score_result = score_video_with_meta_ai(
                vision_images=frame_data["vision_images"],
                tech_info=tech_info,
                video_meta=video_meta,
                query=query,
                goal=goal,
                custom_caption=custom_caption,
                transcript=transcript,
                provider=provider,
                api_key=api_key,
                model_id=cfg.get("model_id", ""),
                custom_base_url=cfg.get("custom_base_url", ""),
                video_path=video_file,
            )
        except Exception as exc:
            _append_log(job_id, f"Lỗi gọi Meta AI API ({exc}) — chuyển sang báo cáo kỹ thuật.")
            score_result = build_technical_only_report(
                tech_info,
                reason=f"Gọi Meta AI API gặp lỗi: {exc}. Kiểm tra lại API Key hoặc model trong phần Cài đặt.",
            )
    else:
        score_result = build_technical_only_report(tech_info)

    preview_urls = [
        {"timestamp": f["timestamp"], "url": _to_media_url(f["path"])}
        for f in frame_data.get("preview_frames", [])
    ]

    return {
        "uid": uid,
        "title": video_meta.get("title") or video_file.stem,
        "platform": video_meta.get("platform") or "Upload",
        "webpage_url": video_meta.get("webpage_url") or "",
        "uploader": video_meta.get("uploader") or "",
        "view_count": video_meta.get("view_count"),
        "like_count": video_meta.get("like_count"),
        "comment_count": video_meta.get("comment_count"),
        "description": video_meta.get("description") or "",
        "video_url": _to_media_url(str(video_file)),
        "thumbnail_url": _to_media_url(frame_data.get("thumbnail_path", "")),
        "preview_frames": preview_urls,
        "tech_info": tech_info,
        "score": score_result,
    }


def _run_search_and_score_job(
    job_id: str,
    query: str,
    source: str,
    count: int,
    max_duration: int,
    trending_only: bool,
    min_views: int,
    hunt_until_pass: bool,
    max_scan: int,
    skip_seen: bool,
    goal: str,
    custom_caption: str,
    direct_urls: List[str],
) -> None:
    cfg = _load_config()
    job_dir = DOWNLOADS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    exclude_ids = _load_seen_video_ids() if (skip_seen and not direct_urls) else set()

    try:
        if direct_urls:
            hunt_until_pass = False

        target_pass = count if hunt_until_pass else 0
        max_rounds = 5 if hunt_until_pass else 1
        scan_budget = max_scan if hunt_until_pass else (len(direct_urls) if direct_urls else count)

        _update_job(
            job_id,
            total_videos=scan_budget,
            target_pass=target_pass,
            passed_videos=0,
            hunt_until_pass=hunt_until_pass,
            current_round=1,
            max_rounds=max_rounds,
        )

        results: List[Dict[str, Any]] = []
        passed_count = 0
        total_scanned = 0
        run_seen: set = set()
        empty_rounds = 0
        last_round = 1
        has_gemini = bool((cfg.get("api_keys") or {}).get("gemini") or (cfg.get("provider") == "gemini" and cfg.get("api_key")))
        on_cloud = bool(os.environ.get("PORT") or os.environ.get("RENDER") or os.environ.get("SPACE_ID"))
        verdict_rank = {"ĐẠT CHUẨN": 3, "CẦN CHỈNH SỬA": 2, "KHÔNG ĐẠT": 1}

        for round_num in range(1, max_rounds + 1):
            if _is_stop_requested(job_id):
                break
            if hunt_until_pass and passed_count >= target_pass:
                break
            if total_scanned >= scan_budget:
                break

            last_round = round_num
            _update_job(job_id, current_round=round_num)
            remaining_budget = scan_budget - total_scanned

            candidates: List[Dict[str, Any]] = []
            if direct_urls:
                _append_log(job_id, f"Chuẩn bị tải và chấm {len(direct_urls)} đường link video trực tiếp...")
                for idx, u in enumerate(direct_urls):
                    candidates.append({
                        "id": f"url_{idx+1}",
                        "title": f"Video #{idx+1}",
                        "url": u,
                        "webpage_url": u,
                        "platform": "Link trực tiếp",
                    })
            else:
                if round_num > 1:
                    _append_log(
                        job_id,
                        f"🔄 Vòng {round_num}/{max_rounds}: Chưa đủ {target_pass} video ĐẠT (hiện có {passed_count}/{target_pass}) — tự động quét mở rộng sang trang & từ khóa mới...",
                    )
                batch_needed = min(remaining_budget, max(8, (target_pass - passed_count) * 3)) if hunt_until_pass else count
                candidates = search_videos(
                    query=query,
                    source=source,
                    max_results=batch_needed,
                    max_duration=max_duration,
                    trending_only=trending_only,
                    min_views=min_views if round_num <= 2 else 0,
                    exclude_ids=exclude_ids,
                    serper_api_key=cfg.get("serper_api_key", ""),
                    tavily_api_key=cfg.get("tavily_api_key", ""),
                    round_num=round_num,
                    progress_cb=lambda m: _append_log(job_id, m),
                )
                # Only top up with YouTube Shorts backup when source == 'tiktok' (NEVER when 'tiktok_only'!)
                if hunt_until_pass and source == "tiktok" and len(candidates) < batch_needed:
                    extra_needed = batch_needed - len(candidates)
                    _append_log(job_id, f"Bổ sung thêm {extra_needed} ứng viên MỚI dự phòng từ YouTube Shorts...")
                    yt_backup = search_videos(
                        query=query,
                        source="youtube_shorts",
                        max_results=extra_needed,
                        max_duration=max_duration,
                        trending_only=trending_only,
                        min_views=0,
                        exclude_ids=exclude_ids,
                        round_num=round_num,
                    )
                    candidates.extend(yt_backup)

                # Deduplicate across all rounds in this job
                deduped: List[Dict[str, Any]] = []
                for c in candidates:
                    cid = str(c.get("id") or "")
                    curl = str(c.get("url") or c.get("webpage_url") or "")
                    key = cid or curl
                    if key and key not in run_seen and curl not in run_seen:
                        run_seen.add(key)
                        if curl:
                            run_seen.add(curl)
                        deduped.append(c)
                candidates = deduped[:remaining_budget]

            if not candidates:
                empty_rounds += 1
                if hunt_until_pass and round_num < max_rounds and empty_rounds < 2:
                    _append_log(
                        job_id,
                        f"🔄 Vòng {round_num} chưa gom thêm được ứng viên mới — tự động mở rộng từ khóa & quét tiếp sang Vòng {round_num + 1}...",
                    )
                    continue
                break

            empty_rounds = 0
            if round_num == 1:
                if hunt_until_pass:
                    _append_log(
                        job_id,
                        f"🎯 Chế độ Săn Đạt Chuẩn (tự quét lại tối đa {max_rounds} vòng): Vòng 1 gom được {len(candidates)} ứng viên. Sẽ chấm tới khi đủ {target_pass} video ✅ ĐẠT CHUẨN!",
                    )
                else:
                    _append_log(job_id, f"Tìm thấy {len(candidates)} video. Bắt đầu tải & chấm điểm từng video...")
            else:
                _append_log(job_id, f"🎯 Vòng {round_num}: Gom thêm được {len(candidates)} ứng viên MỚI! Tiếp tục chấm để săn đủ {target_pass} video ĐẠT...")

            for cand in candidates:
                if _is_stop_requested(job_id):
                    break
                if hunt_until_pass and passed_count >= target_pass:
                    break
                if total_scanned >= scan_budget:
                    break

                total_scanned += 1
                # Remember candidate immediately in both persistent seen-list & active exclude_ids so next round NEVER repeats it!
                for ident in (cand.get("id", ""), cand.get("url", ""), cand.get("webpage_url", "")):
                    if ident:
                        exclude_ids.add(str(ident))
                _remember_seen_videos([cand.get("id", ""), cand.get("url", ""), cand.get("webpage_url", "")])

                cand_url = cand.get("url") or ""
                is_yt = bool(_extract_youtube_id(cand_url))
                label_idx = f"V{round_num}·{total_scanned}/{scan_budget}" if hunt_until_pass else f"{total_scanned}/{scan_budget}"

                try:
                    # On Cloud (Render), YouTube blocks yt-dlp datacenter downloads -> go straight to Gemini Direct YouTube URI!
                    if is_yt and has_gemini and on_cloud:
                        item_result = _score_youtube_direct_with_gemini(
                            job_id=job_id,
                            cand=cand,
                            query=query,
                            goal=goal,
                            custom_caption=custom_caption,
                            cfg=cfg,
                        )
                    else:
                        _append_log(job_id, f"[{label_idx}] Đang tải video ({cand.get('platform', '')}): {cand.get('title', '')[:50]}")
                        try:
                            dl_meta = download_video(
                                url=cand_url,
                                output_dir=job_dir,
                                video_uid=f"v{total_scanned:02d}_{uuid.uuid4().hex[:6]}",
                            )
                        except Exception as dl_exc:
                            if is_yt and has_gemini:
                                _append_log(job_id, "YouTube chặn tải trực tiếp -> tự động chuyển sang Gemini xem thẳng link YouTube...")
                                item_result = _score_youtube_direct_with_gemini(
                                    job_id=job_id,
                                    cand=cand,
                                    query=query,
                                    goal=goal,
                                    custom_caption=custom_caption,
                                    cfg=cfg,
                                )
                            else:
                                raise dl_exc
                        else:
                            for k in ("view_count", "like_count", "comment_count"):
                                if not dl_meta.get(k) and cand.get(k):
                                    dl_meta[k] = cand[k]

                            item_result = _process_and_score_single_video(
                                job_id=job_id,
                                video_file=Path(dl_meta["file_path"]),
                                video_meta=dl_meta,
                                query=query,
                                goal=goal,
                                custom_caption=custom_caption,
                                cfg=cfg,
                            )

                    results.append(item_result)
                    verdict = item_result["score"].get("verdict")
                    sc_val = item_result["score"].get("overall_score", 0)
                    if verdict == "ĐẠT CHUẨN":
                        passed_count += 1
                        _append_log(
                            job_id,
                            f"✅ TÌM THẤY VIDEO ĐẠT CHUẨN ({sc_val}/100)! Đã đạt {passed_count}/{target_pass if hunt_until_pass else scan_budget}.",
                        )
                    elif hunt_until_pass:
                        _append_log(job_id, f"⏭️ Video đạt {sc_val}/100 ({verdict}) — tiếp tục săn video tiếp theo...")

                    results.sort(
                        key=lambda r: (
                            verdict_rank.get(r["score"].get("verdict", ""), 0),
                            1 if r["score"].get("mode") == "meta_llama_ai" else 0,
                            r["score"]["overall_score"],
                        ),
                        reverse=True,
                    )
                    _update_job(
                        job_id,
                        results=list(results),
                        processed_videos=total_scanned,
                        passed_videos=passed_count,
                    )

                    if hunt_until_pass and passed_count >= target_pass:
                        _append_log(
                            job_id,
                            f"🏆 Đã săn ĐỦ {passed_count}/{target_pass} video ĐẠT CHUẨN Meta sau {round_num} vòng ({total_scanned} ứng viên)! Dừng sớm để tiết kiệm token.",
                        )
                        break
                except Exception as exc:
                    _append_log(job_id, f"[{label_idx}] Bỏ qua video lỗi: {str(exc)[:140]}")
                    _update_job(job_id, processed_videos=total_scanned)

        if not results:
            err_msg = (
                "Không tìm được video TikTok mới nào sau nhiều vòng quét (chế độ Chỉ TikTok không chuyển sang YouTube). "
                "Hãy thử xóa bộ nhớ chống lặp (📜 Lịch sử -> 🧹 Xóa bộ nhớ chống lặp) hoặc đổi sang từ khóa ngắn gọn hơn!"
                if source == "tiktok_only"
                else "Không tải hoặc xử lý được video nào thành công. Hãy thử lại với từ khóa khác hoặc tải trực tiếp file video lên."
            )
            _update_job(job_id, status="failed", error=err_msg)
            return

        if _is_stop_requested(job_id):
            _append_log(
                job_id,
                f"⏹️ Đã dừng quét theo yêu cầu — giữ lại {passed_count} video ĐẠT CHUẨN (trong tổng {len(results)} video đã chấm qua {last_round} vòng).",
            )
        elif hunt_until_pass and passed_count < target_pass:
            _append_log(
                job_id,
                f"Hoàn tất {last_round} vòng quét ({total_scanned} ứng viên) — tìm được {passed_count}/{target_pass} video ĐẠT CHUẨN (đã xếp video điểm cao nhất lên đầu). Bạn có thể tăng 'Giới hạn quét tối đa' lên 20–30 để săn kỹ hơn.",
            )
        else:
            _append_log(
                job_id,
                f"Hoàn tất! Đã chấm {len(results)} video qua {last_round} vòng — {passed_count} video ✅ ĐẠT CHUẨN Meta.",
            )
        _update_job(job_id, status="done", completed_at=datetime.now().isoformat(), passed_videos=passed_count)

        with JOBS_LOCK:
            snapshot = dict(JOBS[job_id])
        _append_history(snapshot)

    except Exception as exc:
        _append_log(job_id, f"Lỗi hệ thống: {exc}")
        _update_job(job_id, status="failed", error=str(exc))


class SearchScoreRequest(BaseModel):
    query: str = ""
    source: str = "tiktok_only"
    count: int = 5
    max_duration: int = 90
    trending_only: bool = True
    min_views: int = 0
    hunt_until_pass: bool = True
    max_scan: int = 15
    skip_seen: bool = True
    goal: str = "both"
    custom_caption: str = ""
    direct_urls: List[str] = []


class SettingsUpdate(BaseModel):
    provider: str = "groq"
    api_key: str = ""
    model_id: str = ""
    custom_base_url: str = ""
    enable_whisper: bool = True
    serper_api_key: str = ""
    tavily_api_key: str = ""


class LoginRequest(BaseModel):
    username: str = ""
    password: str = ""


class RegisterRequest(BaseModel):
    username: str = ""
    password: str = ""
    full_name: str = ""
    contact: str = ""


class AdminCreateUserRequest(BaseModel):
    username: str = ""
    password: str = ""
    full_name: str = ""
    contact: str = ""


class AdminPasswordRequest(BaseModel):
    username: str = ""
    new_password: str = ""


class AdminImportUsersRequest(BaseModel):
    users_json: str = ""


class TrendRefreshRequest(BaseModel):
    category: str = "all"


class KeywordLookupRequest(BaseModel):
    query: str = ""


class TrendImageGenerateRequest(BaseModel):
    topic: str = ""
    style: str = "flash_sale_ads"
    aspect_ratio: str = "4:5"
    price_offer: str = ""
    shop_cta: str = ""
    extra_notes: str = ""
    use_gemini_paid: bool = False


@app.on_event("startup")
def _on_startup():
    start_trends_background_refresher(DATA_DIR, _load_config)
    start_keywords_background_refresher(DATA_DIR, _load_config)


@app.get("/api/health")
def health_check():
    return {"status": "ok", "version": "1.2.0"}


@app.get("/api/auth/me")
def auth_me(request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        return {"authenticated": False, "user": None, "pending_count": 0}
    pending = AUTH_STORE.pending_count() if user.get("role") == "admin" else 0
    return {"authenticated": True, "user": user, "pending_count": pending}


@app.post("/api/auth/login")
def auth_login(req: LoginRequest):
    user, err = AUTH_STORE.authenticate(req.username, req.password)
    if not user:
        raise HTTPException(status_code=401, detail=err)
    token = AUTH_STORE.sign_session(user["username"])
    resp = JSONResponse({
        "ok": True,
        "user": user,
        "pending_count": AUTH_STORE.pending_count() if user.get("role") == "admin" else 0,
    })
    resp.set_cookie("mvs_session", token, httponly=True, samesite="lax", max_age=86400 * 30)
    return resp


@app.post("/api/auth/register")
def auth_register(req: RegisterRequest):
    user, err = AUTH_STORE.register_user(
        username=req.username,
        password=req.password,
        full_name=req.full_name,
        contact=req.contact,
        auto_approve=False,
    )
    if not user:
        raise HTTPException(status_code=400, detail=err)
    return {
        "ok": True,
        "message": "✅ Đăng ký thành công! Tài khoản của bạn đã được gửi tới Admin chờ duyệt.",
        "user": user,
    }


@app.post("/api/auth/logout")
def auth_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("mvs_session")
    return resp


@app.get("/api/admin/users")
def admin_list_users():
    return {
        "users": AUTH_STORE.list_users(),
        "pending_count": AUTH_STORE.pending_count(),
    }


@app.post("/api/admin/users/{username}/approve")
def admin_approve_user(username: str):
    ok, err = AUTH_STORE.set_status(username, "approved")
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True, "pending_count": AUTH_STORE.pending_count()}


@app.post("/api/admin/users/{username}/block")
def admin_block_user(username: str):
    ok, err = AUTH_STORE.set_status(username, "blocked")
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True, "pending_count": AUTH_STORE.pending_count()}


@app.delete("/api/admin/users/{username}")
def admin_delete_user(username: str):
    ok, err = AUTH_STORE.delete_user(username)
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True, "pending_count": AUTH_STORE.pending_count()}


@app.post("/api/admin/users/create")
def admin_create_user(req: AdminCreateUserRequest):
    user, err = AUTH_STORE.register_user(
        username=req.username,
        password=req.password,
        full_name=req.full_name,
        contact=req.contact,
        auto_approve=True,
    )
    if not user:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True, "user": user}


@app.post("/api/admin/change-password")
def admin_change_password(req: AdminPasswordRequest, request: Request):
    target_user = (req.username or request.state.user.get("username", "")).strip()
    ok, err = AUTH_STORE.change_password(target_user, req.new_password)
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True}


@app.get("/api/admin/users/export")
def admin_export_users():
    raw = AUTH_STORE.export_raw()
    compact = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    return {"count": len(raw), "users": raw, "users_json": compact}


@app.post("/api/admin/users/import")
def admin_import_users(req: AdminImportUsersRequest):
    try:
        parsed = json.loads(req.users_json or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Chuỗi/File JSON sao lưu bị lỗi định dạng.")
    count, err = AUTH_STORE.import_raw(parsed)
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {"ok": True, "restored": count, "pending_count": AUTH_STORE.pending_count()}


@app.get("/")
def index():
    return FileResponse(
        str(STATIC_DIR / "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/settings")
def get_settings(request: Request):
    cfg = _load_config()
    cur_prov = cfg.get("provider", "groq")
    api_keys = cfg.get("api_keys") or {}
    raw_key = api_keys.get(cur_prov, "")
    is_admin = (getattr(request.state, "user", None) or {}).get("role") == "admin"
    masked_by_provider: Dict[str, str] = {}
    serper_masked = ""
    tavily_masked = ""
    if is_admin:
        for p_name, k_val in api_keys.items():
            if k_val:
                masked_by_provider[p_name] = (k_val[:6] + "..." + k_val[-4:]) if len(k_val) > 12 else "****"
        sk = cfg.get("serper_api_key", "")
        tk = cfg.get("tavily_api_key", "")
        if sk:
            serper_masked = (sk[:6] + "..." + sk[-4:]) if len(sk) > 12 else "****"
        if tk:
            tavily_masked = (tk[:6] + "..." + tk[-4:]) if len(tk) > 12 else "****"
    return {
        "provider": cur_prov,
        "has_api_key": bool(raw_key),
        "api_key_masked": masked_by_provider.get(cur_prov, ""),
        "saved_providers": masked_by_provider,
        "has_serper_key": bool(cfg.get("serper_api_key")),
        "serper_key_masked": serper_masked,
        "has_tavily_key": bool(cfg.get("tavily_api_key")),
        "tavily_key_masked": tavily_masked,
        "model_id": cfg.get("model_id", PROVIDER_PRESETS.get(cur_prov, PROVIDER_PRESETS["groq"])["default_model"]),
        "custom_base_url": cfg.get("custom_base_url", "") if is_admin else "",
        "enable_whisper": cfg.get("enable_whisper", True),
        "presets": PROVIDER_PRESETS,
    }


@app.post("/api/settings")
def update_settings(req: SettingsUpdate, request: Request):
    if (getattr(request.state, "user", None) or {}).get("role") != "admin":
        raise HTTPException(status_code=403, detail="Chỉ tài khoản Admin mới được thay đổi cài đặt API Key.")
    cfg = _load_config()
    api_keys = dict(cfg.get("api_keys") or {})
    cfg["provider"] = req.provider
    # Store API key per provider so switching between Gemini & Groq never erases the other key!
    if req.api_key == "__CLEAR__":
        api_keys.pop(req.provider, None)
    elif req.api_key.strip():
        api_keys[req.provider] = req.api_key.strip()
    cfg["api_keys"] = api_keys
    cfg["api_key"] = api_keys.get(req.provider, "")
    if req.serper_api_key == "__CLEAR__":
        cfg["serper_api_key"] = ""
    elif req.serper_api_key.strip():
        cfg["serper_api_key"] = req.serper_api_key.strip()
    if req.tavily_api_key == "__CLEAR__":
        cfg["tavily_api_key"] = ""
    elif req.tavily_api_key.strip():
        cfg["tavily_api_key"] = req.tavily_api_key.strip()
    preset = PROVIDER_PRESETS.get(req.provider, PROVIDER_PRESETS["groq"])
    cfg["model_id"] = req.model_id.strip() or preset["default_model"]
    cfg["custom_base_url"] = req.custom_base_url.strip()
    cfg["enable_whisper"] = req.enable_whisper
    _save_config(cfg)
    return {"ok": True, "has_api_key": bool(cfg.get("api_key"))}


@app.post("/api/jobs/search")
def start_search_job(req: SearchScoreRequest):
    direct_urls = [u.strip() for u in req.direct_urls if u.strip()]
    if not req.query.strip() and not direct_urls:
        raise HTTPException(status_code=400, detail="Vui lòng nhập từ khóa tìm video hoặc dán đường link video.")

    count = max(1, min(10, req.count))
    max_scan = max(count, min(30, req.max_scan))
    job_id = f"job_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:5]}"
    job_obj = {
        "job_id": job_id,
        "type": "direct_urls" if direct_urls else "search",
        "query": req.query.strip() or f"{len(direct_urls)} link video",
        "source": req.source,
        "goal": req.goal,
        "hunt_until_pass": req.hunt_until_pass and not direct_urls,
        "target_pass": count if (req.hunt_until_pass and not direct_urls) else 0,
        "passed_videos": 0,
        "current_round": 1,
        "max_rounds": 5 if (req.hunt_until_pass and not direct_urls) else 1,
        "stop_requested": False,
        "status": "running",
        "current_step": "Khởi tạo tác vụ...",
        "total_videos": len(direct_urls) if direct_urls else (max_scan if req.hunt_until_pass else count),
        "processed_videos": 0,
        "logs": [],
        "results": [],
        "error": "",
        "created_at": datetime.now().isoformat(),
    }
    with JOBS_LOCK:
        JOBS[job_id] = job_obj

    t = threading.Thread(
        target=_run_search_and_score_job,
        args=(
            job_id,
            req.query.strip(),
            req.source,
            count,
            req.max_duration,
            req.trending_only,
            req.min_views,
            req.hunt_until_pass,
            max_scan,
            req.skip_seen,
            req.goal,
            req.custom_caption.strip(),
            direct_urls,
        ),
        daemon=True,
    )
    t.start()
    return {"job_id": job_id}


@app.post("/api/jobs/upload")
async def upload_and_score(
    file: UploadFile = File(...),
    query: str = Form(""),
    goal: str = Form("both"),
    custom_caption: str = Form(""),
):
    ext = Path(file.filename or "video.mp4").suffix.lower()
    if ext not in {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi"}:
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ file video (.mp4, .mov, .webm, .mkv, .avi).")

    job_id = f"up_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:5]}"
    job_dir = DOWNLOADS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    uid = f"upload_{uuid.uuid4().hex[:6]}"
    saved_path = job_dir / f"{uid}{ext}"

    with open(saved_path, "wb") as out_f:
        shutil.copyfileobj(file.file, out_f)

    job_obj = {
        "job_id": job_id,
        "type": "upload",
        "query": query.strip() or (file.filename or "Video tải lên"),
        "source": "upload",
        "goal": goal,
        "status": "running",
        "current_step": "Đã nhận video tải lên, bắt đầu phân tích...",
        "total_videos": 1,
        "processed_videos": 0,
        "logs": [],
        "results": [],
        "error": "",
        "created_at": datetime.now().isoformat(),
    }
    with JOBS_LOCK:
        JOBS[job_id] = job_obj

    def _worker():
        cfg = _load_config()
        try:
            meta = {
                "uid": uid,
                "title": file.filename or "Video tải lên",
                "platform": "Upload từ máy",
                "webpage_url": "",
                "uploader": "Bạn",
                "description": custom_caption,
            }
            res = _process_and_score_single_video(
                job_id=job_id,
                video_file=saved_path,
                video_meta=meta,
                query=query.strip(),
                goal=goal,
                custom_caption=custom_caption.strip(),
                cfg=cfg,
            )
            _update_job(
                job_id,
                results=[res],
                processed_videos=1,
                status="done",
                current_step="Hoàn tất chấm điểm video!",
                completed_at=datetime.now().isoformat(),
            )
            with JOBS_LOCK:
                snapshot = dict(JOBS[job_id])
            _append_history(snapshot)
        except Exception as exc:
            _append_log(job_id, f"Lỗi phân tích video: {exc}")
            _update_job(job_id, status="failed", error=str(exc))

    threading.Thread(target=_worker, daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job_status(job_id: str):
    with JOBS_LOCK:
        if job_id in JOBS:
            return JOBS[job_id]
    # Also check saved history
    for item in _load_history():
        if item.get("job_id") == job_id:
            return item
    raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ này.")


@app.post("/api/jobs/{job_id}/stop")
def stop_job(job_id: str):
    with JOBS_LOCK:
        if job_id not in JOBS:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ đang chạy.")
        JOBS[job_id]["stop_requested"] = True
    _append_log(job_id, "⏹️ Đang dừng quét theo yêu cầu — hoàn tất video hiện tại và giữ kết quả đã tìm được...")
    return {"ok": True}


class ContentGenerateRequest(BaseModel):
    topic: str = ""
    title: str = ""
    transcript: str = ""
    strengths: List[str] = []
    price_offer: str = ""
    shop_cta: str = ""
    style: str = "ads_convert"


@app.post("/api/content/generate")
def generate_content_endpoint(req: ContentGenerateRequest):
    cfg = _load_config()
    cur_prov = cfg.get("provider", "gemini")
    api_keys = cfg.get("api_keys") or {}

    # Try active provider first; automatically fallback to another saved key if rate-limited!
    order = [cur_prov] + [
        p for p in ("github_meta", "nvidia_meta", "meta", "openrouter", "gemini", "groq")
        if p != cur_prov and api_keys.get(p)
    ]
    last_err = None
    for prov in order:
        key = (api_keys.get(prov) or "").strip()
        if not key:
            continue
        model_id = cfg.get("model_id", "") if prov == cur_prov else PROVIDER_PRESETS.get(prov, {}).get("default_model", "")
        try:
            return generate_meta_post_content(
                topic=req.topic,
                title=req.title,
                transcript=req.transcript,
                strengths=req.strengths,
                price_offer=req.price_offer,
                shop_cta=req.shop_cta,
                style=req.style,
                provider=prov,
                api_key=key,
                model_id=model_id,
                custom_base_url=cfg.get("custom_base_url", ""),
            )
        except Exception as exc:
            last_err = exc
            continue

    if last_err:
        raise HTTPException(status_code=502, detail=f"Không tạo được content: {last_err}")
    raise HTTPException(status_code=400, detail="Chưa có API Key trong phần Cài đặt Meta AI.")


@app.post("/api/image/ai-edit")
async def ai_edit_image_endpoint(
    file: UploadFile = File(...),
    instruction: str = Form(...),
    use_generative: str = Form("false"),
):
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Không đọc được file ảnh gửi lên.")
    if len(raw_bytes) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Ảnh quá lớn (tối đa 15MB).")
    if not instruction.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập hoặc nói yêu cầu chỉnh ảnh.")

    cfg = _load_config()
    cur_prov = cfg.get("provider", "gemini")
    api_keys = cfg.get("api_keys") or {}
    gemini_key = (api_keys.get("gemini") or "").strip()
    want_gen = use_generative.lower() in {"1", "true", "yes"}

    order = [cur_prov] + [
        p for p in ("gemini", "github_meta", "nvidia_meta", "groq", "openrouter")
        if p != cur_prov and api_keys.get(p)
    ]
    last_err = None
    for prov in order:
        key = (api_keys.get(prov) or "").strip()
        if not key:
            continue
        model_id = cfg.get("model_id", "") if prov == cur_prov else PROVIDER_PRESETS.get(prov, {}).get("default_model", "")
        try:
            return analyze_and_plan_image_edit(
                image_bytes=raw_bytes,
                user_request=instruction.strip(),
                use_generative=want_gen,
                provider=prov,
                api_key=key,
                model_id=model_id,
                custom_base_url=cfg.get("custom_base_url", ""),
                gemini_key_for_gen=gemini_key,
            )
        except Exception as exc:
            last_err = exc
            continue

    if last_err:
        raise HTTPException(status_code=502, detail=f"AI phân tích ảnh gặp lỗi: {last_err}")
    raise HTTPException(status_code=400, detail="Chưa có API Key AI trong phần Cài đặt.")


@app.post("/api/image/trend-generate")
def trend_generate_image_endpoint(req: TrendImageGenerateRequest):
    cfg = _load_config()
    try:
        return generate_trend_image(
            topic=req.topic,
            style=req.style,
            aspect_ratio=req.aspect_ratio,
            price_offer=req.price_offer,
            shop_cta=req.shop_cta,
            extra_notes=req.extra_notes,
            use_gemini_paid=req.use_gemini_paid,
            cfg=cfg,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Không tạo được ảnh xu hướng: {exc}")


@app.get("/api/trends")
def api_get_trends(category: str = "all", force: bool = False):
    cfg = _load_config()
    try:
        return get_fashion_trends(data_dir=DATA_DIR, cfg=cfg, category=category, force=force)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/trends/refresh")
def api_refresh_trends(req: TrendRefreshRequest):
    cfg = _load_config()
    try:
        return get_fashion_trends(data_dir=DATA_DIR, cfg=cfg, category=req.category or "all", force=True)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/keywords/tiktok")
def api_get_tiktok_keywords(category: str = "all", force: bool = False):
    cfg = _load_config()
    try:
        return get_top_tiktok_keywords(data_dir=DATA_DIR, cfg=cfg, category=category, force=force)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/keywords/tiktok/refresh")
def api_refresh_tiktok_keywords(req: TrendRefreshRequest):
    cfg = _load_config()
    try:
        return get_top_tiktok_keywords(data_dir=DATA_DIR, cfg=cfg, category=req.category or "all", force=True)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/keywords/tiktok/lookup")
def api_lookup_tiktok_keywords(req: KeywordLookupRequest):
    cfg = _load_config()
    try:
        return lookup_product_tiktok_keywords(seed_query=req.query, cfg=cfg)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/seen/count")
def get_seen_count():
    return {"count": len(_load_seen_video_ids())}


@app.post("/api/seen/clear")
def clear_seen_endpoint():
    _clear_seen_videos()
    return {"ok": True}


@app.get("/api/history")
def get_history():
    return _load_history()


@app.delete("/api/history/{job_id}")
def delete_history(job_id: str):
    history = [h for h in _load_history() if h.get("job_id") != job_id]
    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    job_dir = DOWNLOADS_DIR / job_id
    if job_dir.exists():
        shutil.rmtree(job_dir, ignore_errors=True)
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "7860" if os.environ.get("SPACE_ID") else "8765"))
    host = "0.0.0.0" if (os.environ.get("PORT") or os.environ.get("SPACE_ID")) else "127.0.0.1"
    uvicorn.run("app:app", host=host, port=port, reload=False)
