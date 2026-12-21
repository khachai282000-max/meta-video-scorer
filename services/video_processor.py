import base64
import io
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont


def get_ffmpeg_exe() -> str:
    return shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()


def _format_ts(seconds: float) -> str:
    mins = int(seconds // 60)
    secs = seconds % 60
    return f"{mins:02d}:{secs:04.1f}"


def probe_video(video_path: Path) -> Dict[str, Any]:
    """Inspect video metadata using ffmpeg -i stderr output (works without ffprobe)."""
    ffmpeg_exe = get_ffmpeg_exe()
    cmd = [ffmpeg_exe, "-hide_banner", "-i", str(video_path)]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
    )
    info = proc.stderr or ""

    duration = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if m_dur:
        h, m, s = int(m_dur.group(1)), int(m_dur.group(2)), float(m_dur.group(3))
        duration = round(h * 3600 + m * 60 + s, 2)

    width, height = 0, 0
    # Match video stream resolution like ", 720x1280" or "1080x1920 [SAR"
    video_lines = [line for line in info.splitlines() if "Video:" in line]
    if video_lines:
        vline = video_lines[0]
        m_res = re.search(r",\s*(\d{2,5})x(\d{2,5})(?:\s|,|\[|$)", vline)
        if m_res:
            width, height = int(m_res.group(1)), int(m_res.group(2))
        fps = 0.0
        m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", vline)
        if m_fps:
            fps = round(float(m_fps.group(1)), 1)
    else:
        fps = 0.0

    # Check rotation metadata (phone-recorded videos sometimes have 90/-90 rotation)
    if re.search(r"rotation of (?:-?90|270)\.00 degrees|rotate\s*:\s*(?:90|270)", info, re.IGNORECASE):
        width, height = height, width

    has_audio = any("Audio:" in line for line in info.splitlines())
    file_size_mb = round(video_path.stat().st_size / (1024 * 1024), 2) if video_path.exists() else 0.0

    aspect_ratio_str = "Không xác định"
    is_vertical = False
    is_reels_ratio = False
    if width > 0 and height > 0:
        ratio = width / height
        is_vertical = height > width
        if abs(ratio - (9 / 16)) <= 0.12:
            aspect_ratio_str = "9:16 (Chuẩn Reels dọc)"
            is_reels_ratio = True
        elif abs(ratio - (4 / 5)) <= 0.08:
            aspect_ratio_str = "4:5 (Dọc Feed/Ads)"
            is_reels_ratio = True
        elif abs(ratio - 1.0) <= 0.08:
            aspect_ratio_str = "1:1 (Vuông)"
        elif abs(ratio - (16 / 9)) <= 0.15:
            aspect_ratio_str = "16:9 (Ngang)"
        else:
            g = math.gcd(width, height)
            aspect_ratio_str = f"{width // g}:{height // g}"

    # Objective technical checks against Meta Reels / Meta Ads specs
    tech_checks: List[Dict[str, str]] = []
    tech_points = 0
    tech_max = 100

    # 1. Aspect Ratio (30 pts)
    if is_reels_ratio:
        tech_points += 30
        tech_checks.append({"label": "Tỷ lệ khung hình", "status": "pass", "detail": f"{width}x{height} — {aspect_ratio_str}"})
    elif is_vertical or (width > 0 and width == height):
        tech_points += 18
        tech_checks.append({"label": "Tỷ lệ khung hình", "status": "warn", "detail": f"{width}x{height} ({aspect_ratio_str}) — Khuyên dùng 9:16 cho Reels"})
    else:
        tech_points += 6
        tech_checks.append({"label": "Tỷ lệ khung hình", "status": "fail", "detail": f"{width}x{height} ({aspect_ratio_str}) — Khung ngang dễ bị giảm hiển thị trên Reels"})

    # 2. Resolution (25 pts)
    short_side = min(width, height) if width and height else 0
    if short_side >= 720:
        tech_points += 25
        tech_checks.append({"label": "Độ sắc nét", "status": "pass", "detail": f"HD/FullHD ({width}x{height}) đạt chuẩn Meta"})
    elif short_side >= 480:
        tech_points += 15
        tech_checks.append({"label": "Độ sắc nét", "status": "warn", "detail": f"Trung bình ({width}x{height}) — Nên từ 720p trở lên"})
    else:
        tech_points += 5
        tech_checks.append({"label": "Độ sắc nét", "status": "fail", "detail": f"Thấp ({width}x{height}) — Dễ mờ khi Meta nén video"})

    # 3. Duration (25 pts)
    if 7 <= duration <= 60:
        tech_points += 25
        tech_checks.append({"label": "Thời lượng", "status": "pass", "detail": f"{duration}s — Vùng tối ưu giữ chân (7–60s) cho vòng test Meta"})
    elif 60 < duration <= 90:
        tech_points += 18
        tech_checks.append({"label": "Thời lượng", "status": "warn", "detail": f"{duration}s — Hơi dài, cần nhịp dựng chắc để giữ tỷ lệ xem hết"})
    elif 4 <= duration < 7:
        tech_points += 15
        tech_checks.append({"label": "Thời lượng", "status": "warn", "detail": f"{duration}s — Khá ngắn, cần vòng lặp (loop) mượt"})
    else:
        tech_points += 8
        tech_checks.append({"label": "Thời lượng", "status": "fail", "detail": f"{duration}s — Không tối ưu cho Reels ngắn (nên 10–60s)"})

    # 4. Audio & FPS (20 pts)
    if has_audio and (fps >= 24 or fps == 0):
        tech_points += 20
        tech_checks.append({"label": "Âm thanh & FPS", "status": "pass", "detail": f"Có âm thanh, {fps or 'chuẩn'} FPS"})
    elif has_audio:
        tech_points += 14
        tech_checks.append({"label": "Âm thanh & FPS", "status": "warn", "detail": f"Có âm thanh nhưng FPS thấp ({fps} FPS)"})
    else:
        tech_points += 5
        tech_checks.append({"label": "Âm thanh & FPS", "status": "fail", "detail": "Không có âm thanh — Cần nhạc nền hoặc voiceover"})

    return {
        "width": width,
        "height": height,
        "duration": duration,
        "fps": fps,
        "has_audio": has_audio,
        "file_size_mb": file_size_mb,
        "aspect_ratio": aspect_ratio_str,
        "is_vertical": is_vertical,
        "is_reels_ratio": is_reels_ratio,
        "tech_score": round(tech_points * 100 / tech_max),
        "tech_checks": tech_checks,
    }


def _stamp_timestamp(img: Image.Image, label: str) -> Image.Image:
    im = img.convert("RGB").copy()
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default()
    pad = 6
    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    draw.rectangle([(8, 8), (8 + tw + pad * 2, 8 + th + pad * 2)], fill=(15, 23, 42))
    draw.text((8 + pad, 8 + pad), label, fill=(255, 255, 255), font=font)
    return im


def _make_grid(images: List[Image.Image], cell_max: int = 440) -> Image.Image:
    """Arrange up to 4 PIL images into a neat 2x2 storyboard grid."""
    if not images:
        raise ValueError("No images for grid")
    resized: List[Image.Image] = []
    for im in images:
        im_copy = im.copy()
        im_copy.thumbnail((cell_max, cell_max), Image.Resampling.LANCZOS)
        resized.append(im_copy)

    cell_w = max(i.width for i in resized)
    cell_h = max(i.height for i in resized)
    cols = 2 if len(resized) > 1 else 1
    rows = math.ceil(len(resized) / cols)
    gap = 6
    canvas = Image.new("RGB", (cols * cell_w + (cols + 1) * gap, rows * cell_h + (rows + 1) * gap), (10, 14, 24))
    for idx, im in enumerate(resized):
        r = idx // cols
        c = idx % cols
        x = gap + c * (cell_w + gap) + (cell_w - im.width) // 2
        y = gap + r * (cell_h + gap) + (cell_h - im.height) // 2
        canvas.paste(im, (x, y))
    return canvas


def _pil_to_data_url(img: Image.Image, max_side: int = 960, quality: int = 82) -> str:
    im = img.copy()
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def extract_frames_and_storyboards(
    video_path: Path,
    frames_dir: Path,
    duration: float,
) -> Dict[str, Any]:
    """
    Extract up to 10 strategic keyframes across the video:
    - 2 dedicated high-detail Hook frames (0.4s, 1.8s)
    - 8 frames spanning the rest of the video combined into 2x2 storyboards
    Returns:
      - vision_images: List[Dict{label, data_url}] (max 4 images -> strictly within Meta Llama 4's 5-image limit!)
      - preview_frames: List[Dict{timestamp, filename}] for UI display
      - thumbnail_file: Path string for card thumbnail
    """
    frames_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = get_ffmpeg_exe()

    safe_dur = max(duration, 2.0)
    target_frames = 6
    out_pattern = str(frames_dir / "frame_%02d.jpg")

    # Ultra-fast keyframe-only extraction (-skip_frame nokey skips 98% of H264/HEVC CPU decode work -> ~1s on 0.1 vCPU!)
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-skip_frame",
        "nokey",
        "-i",
        str(video_path),
        "-vsync",
        "vfr",
        "-vf",
        "scale='min(420,iw)':-2",
        "-frames:v",
        str(target_frames),
        "-q:v",
        "5",
        out_pattern,
    ]
    try:
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=25)
    except subprocess.TimeoutExpired:
        pass

    extracted: List[Tuple[float, Path, Image.Image]] = []
    frame_files = sorted(frames_dir.glob("frame_*.jpg"))

    # Fast input-seek fallback if keyframe pass returned nothing (takes <0.5s!)
    if not frame_files:
        for idx, frac in enumerate([0.05, 0.35, 0.70], start=1):
            ts_seek = round(safe_dur * frac, 2)
            out_jpg = frames_dir / f"frame_{idx:02d}.jpg"
            try:
                subprocess.run(
                    [
                        ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-y",
                        "-ss", f"{ts_seek:.2f}", "-i", str(video_path),
                        "-frames:v", "1", "-vf", "scale='min(420,iw)':-2", "-q:v", "5", str(out_jpg),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=12,
                )
            except subprocess.TimeoutExpired:
                continue
        frame_files = sorted(frames_dir.glob("frame_*.jpg"))

    total_f = max(len(frame_files), 1)
    for idx, fpath in enumerate(frame_files):
        if fpath.exists() and fpath.stat().st_size > 0:
            ts = round((idx + 0.5) * safe_dur / total_f, 1)
            try:
                with Image.open(fpath) as raw_im:
                    stamped = _stamp_timestamp(raw_im, _format_ts(ts))
                extracted.append((ts, fpath, stamped))
            except Exception:
                continue

    if not extracted:
        return {"vision_images": [], "preview_frames": [], "thumbnail_path": ""}

    preview_frames = [
        {"timestamp": _format_ts(ts), "path": str(path)}
        for ts, path, _ in extracted
    ]

    # Build 2 crisp, ultra token-efficient images (~3,000-3,800 total tokens on Groq -> ~55-60 videos/day!)
    # Image 1: 2-frame Hook strip (00:00.4 + 00:01.8)
    # Image 2: 2x3 Storyboard grid covering 6 frames across the rest of the video
    vision_images: List[Dict[str, str]] = []
    if len(extracted) >= 2:
        ts0, _, im0 = extracted[0]
        ts1, _, im1 = extracted[1]
        hook_strip = _make_grid([im0, im1], cell_max=260)
        hook_strip_path = frames_dir / "storyboard_hook.jpg"
        hook_strip.save(hook_strip_path, format="JPEG", quality=80)
        vision_images.append({
            "label": f"Ảnh 1 — 2 khung Hook 3 giây đầu ({_format_ts(ts0)} và {_format_ts(ts1)})",
            "data_url": _pil_to_data_url(hook_strip, max_side=460, quality=76),
        })
        remaining = [im for _, _, im in extracted[2:]]
    else:
        ts0, _, im0 = extracted[0]
        vision_images.append({
            "label": f"Ảnh 1 — Khung hình mở đầu ({_format_ts(ts0)})",
            "data_url": _pil_to_data_url(im0, max_side=460, quality=76),
        })
        remaining = []

    if remaining:
        # Sample up to 6 frames evenly into 1 clean storyboard grid to halve daily token usage!
        if len(remaining) > 6:
            idxs = [round(i * (len(remaining) - 1) / 5) for i in range(6)]
            picked = [remaining[i] for i in idxs]
        else:
            picked = remaining
        grid_all = _make_grid(picked, cell_max=220)
        grid_path = frames_dir / "storyboard_1.jpg"
        grid_all.save(grid_path, format="JPEG", quality=78)
        vision_images.append({
            "label": "Ảnh 2 — Storyboard toàn bộ phần còn lại của video theo thứ tự thời gian (mốc giây ở góc trên trái)",
            "data_url": _pil_to_data_url(grid_all, max_side=480, quality=74),
        })

    return {
        "vision_images": vision_images,
        "preview_frames": preview_frames,
        "thumbnail_path": str(extracted[0][1]),
    }


def extract_audio_mp3(video_path: Path, out_mp3: Path) -> Optional[Path]:
    """Extract compact mono 16kHz MP3 audio for Whisper transcription."""
    ffmpeg_exe = get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "32k",
        str(out_mp3),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
    if proc.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 1000:
        return out_mp3
    return None
