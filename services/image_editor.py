import base64
import io
import json
import random
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import httpx
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from services.meta_scorer import PROVIDER_PRESETS, _extract_json_block, _resolve_model_for_provider


TREND_IMAGE_STYLES: Dict[str, Dict[str, Any]] = {
    "tet_luxury": {
        "label": "🧧 Tết Đỏ Sang Chảnh",
        "en_style": "Vietnamese Tet Lunar New Year luxury fashion editorial photography, warm golden sunlight, subtle red blossom and traditional architecture bokeh background, high-end studio quality, clean negative space at top and bottom",
        "frame_style": "tet_gold",
        "adj": {"brightness": 106, "contrast": 114, "saturate": 118, "warmth": 16, "sharpness": 35, "vignette": 18},
        "accent_bg": "#DC2626",
        "accent_color": "#FEF08A",
    },
    "korean_winter": {
        "label": "❄️ Lookbook Hàn Quốc",
        "en_style": "Korean minimalist fashion lookbook photography, soft natural daylight, airy cream and warm beige aesthetic cafe street background, crisp fabric texture, Vogue Korea editorial, clean negative space",
        "frame_style": "lookbook_border",
        "adj": {"brightness": 110, "contrast": 98, "saturate": 94, "warmth": -6, "sharpness": 30, "vignette": 10},
        "accent_bg": "#0F172A",
        "accent_color": "#FFFFFF",
    },
    "flash_sale_ads": {
        "label": "🔥 Flash Sale Meta Ads",
        "en_style": "High-converting Vietnamese fashion e-commerce commercial studio photo, bright clean studio backdrop, sharp focus on outfit details and fabric quality, vibrant appetizing colors, clean top and bottom space for ads overlay",
        "frame_style": "flash_bar",
        "adj": {"brightness": 112, "contrast": 118, "saturate": 126, "warmth": 6, "sharpness": 45, "vignette": 12},
        "accent_bg": "#EF4444",
        "accent_color": "#FFFFFF",
    },
    "studio_minimal": {
        "label": "🖤 Studio Sang Trọng",
        "en_style": "Luxury minimalist fashion campaign photography, dramatic softbox studio lighting, neutral stone grey seamless backdrop, sharp tailoring and fabric sheen, high-fashion Vietnamese model",
        "frame_style": "lookbook_border",
        "adj": {"brightness": 98, "contrast": 122, "saturate": 90, "warmth": 4, "sharpness": 45, "vignette": 26},
        "accent_bg": "#111827",
        "accent_color": "#FDE68A",
    },
    "kids_cute": {
        "label": "👶 Đồ Trẻ Em Tươi Sáng",
        "en_style": "Adorable Vietnamese kids fashion commercial photography, bright cheerful pastel studio lighting, cute happy Vietnamese child wearing cozy stylish outfit, crisp fabric texture, warm joyful atmosphere",
        "frame_style": "kids_soft",
        "adj": {"brightness": 114, "contrast": 108, "saturate": 116, "warmth": 10, "sharpness": 30, "vignette": 6},
        "accent_bg": "#F59E0B",
        "accent_color": "#0F172A",
    },
    "streetwear_viral": {
        "label": "⚡ Streetwear / TikTok Viral",
        "en_style": "Trendy Vietnamese Gen-Z streetwear fashion lookbook, dynamic urban Saigon/Hanoi golden hour street background, crisp outfit silhouette, modern viral TikTok fashion aesthetic",
        "frame_style": "flash_bar",
        "adj": {"brightness": 106, "contrast": 118, "saturate": 114, "warmth": 8, "sharpness": 40, "vignette": 20},
        "accent_bg": "#2563EB",
        "accent_color": "#FFFFFF",
    },
}

TREND_GEN_SYSTEM_PROMPT = """Bạn là Giám đốc Nghệ thuật (Art Director) Thời trang & Chuyên gia Thiết kế Ảnh Quảng cáo Meta Ads / TikTok tại Việt Nam.

Nhiệm vụ: Từ tên sản phẩm/trend thời trang tiếng Việt, phong cách ảnh xu hướng, giá bán & ghi chú của shop, hãy trả về kế hoạch tạo ảnh xu hướng cực kỳ thu hút:
1. `prompt_en`: Mô tả nhiếp ảnh bằng TIẾNG ANH cực chi tiết để AI vẽ ra 1 bức ảnh thời trang đẹp như chụp tạp chí/studio cho thị trường Việt Nam.
   - QUAN TRỌNG: Phải nêu rõ `"Vietnamese fashion model"` (hoặc `"flatlay product studio photography"` nếu là đồ lót/phụ kiện nhạy cảm), ánh sáng đẹp, độ nét cao, nền sạch, **VÀ ghi rõ `"no text, no watermark, no letters, clean composition"`** để ảnh AI không bị dính chữ lỗi (vì chữ tiếng Việt chuẩn sẽ được chèn sắc nét bằng lớp Canva).
2. `analysis`: 2 câu tiếng Việt ngắn gọn giải thích vì sao phong cách ảnh này bắt đúng trend & dễ dừng ngón tay trên Facebook/TikTok.
3. `layers`: Đúng 2 đến 3 lớp chữ Canva tiếng Việt (ngắn gọn, sắc nét, đặt ở vùng trên `y_pct: 12-16` hoặc dưới `y_pct: 84-90` để không che sản phẩm ở giữa):
   - Layer 1 (`kind: "text"`): Tiêu đề Hook viết HOA ngắn gọn <= 6 từ (VD: `"ÁO DÀI TẾT CÁCH TÂN"`).
   - Layer 2 (`kind: "badge"`): Nhãn Giá / Ưu đãi nổi bật (VD: `"🔥 CHỈ 490K · FREESHIP"` hoặc `"🔥 HOT TREND 2027"`).
   - Layer 3 (`kind: "badge"`, tùy chọn): Nút CTA nhỏ góc dưới (VD: `"💬 INBOX TƯ VẤN SIZE"`).
4. `caption_tip`: 1 câu gợi ý caption ngắn đăng kèm bức ảnh này.

CHỈ TRẢ VỀ 1 OBJECT JSON HỢP LỆ DUY NHẤT:
{
  "prompt_en": "Detailed photorealistic fashion photography prompt in English, no text, no watermark, no letters",
  "analysis": "2 câu tiếng Việt giải thích sức hút của ảnh xu hướng này",
  "caption_tip": "1 câu caption ngắn gợi ý đăng kèm ảnh",
  "layers": [
    {"kind": "text", "text": "TIÊU ĐỀ HOOK", "x_pct": 50, "y_pct": 12, "font_size": 44, "color": "#FFFFFF", "bg_color": "#0F172A", "bold": true, "rotation": 0},
    {"kind": "badge", "text": "🔥 HOT TREND", "x_pct": 74, "y_pct": 86, "font_size": 28, "color": "#FFFFFF", "bg_color": "#EF4444", "bold": true, "rotation": -3}
  ]
}"""


IMAGE_AI_SYSTEM_PROMPT = """Bạn là Chuyên gia Chỉnh sửa Ảnh & Thiết kế Đồ họa Quảng cáo (phong cách Canva chuyên nghiệp) tại Việt Nam.

Nhiệm vụ của bạn:
1. Nhìn kỹ bức ảnh gốc người dùng tải lên (ánh sáng, màu sắc, bố cục, vị trí chủ thể/sản phẩm và các vùng trống an toàn để đặt chữ không che mặt người/sản phẩm).
2. Phân tích chính xác **yêu cầu tiếng Việt** mà người dùng vừa nói hoặc nhập.
3. Lập **kế hoạch chỉnh sửa chi tiết** bằng tiếng Việt thân thiện, dễ hiểu, đồng thời xuất ra **bộ thông số chỉnh ảnh chuẩn xác** để trình chỉnh sửa Canva thực thi ngay lập tức!

Quy tắc thông số chỉnh màu & xử lý ảnh:
- `brightness`: từ `60` đến `150` (`100` là gốc; ảnh tối nên tăng `110-125`).
- `contrast`: từ `70` đến `150` (`100` là gốc; ảnh nhợt tăng `110-128`).
- `saturate`: từ `0` đến `180` (`100` là gốc; `0` là trắng đen; bán hàng rực rỡ `115-135`).
- `warmth`: từ `-40` đến `40` (`0` là gốc; dương = ấm áp mùa đông/vàng nắng; âm = lạnh/trong trẻo Hàn Quốc).
- `sharpness`: từ `0` đến `100` (`0` là gốc; `25-55` làm ảnh sắc nét như studio).
- `vignette`: từ `0` đến `70` (`0` là không tối viền; `15-35` làm nổi chủ thể giữa khung).
- `aspect_ratio`: `"original"` | `"1:1"` | `"4:5"` | `"9:16"` | `"16:9"` (chỉ đổi nếu người dùng yêu cầu khổ cụ thể như vuông/Reels/Ads/banner, không thì giữ `"original"`).
- `preset_name`: tên ngắn bộ phong cách đã áp dụng (VD: "Studio Sáng Nét", "Ấm Áp Mùa Đông", "Hàn Quốc Trong Trẻo"...).

Quy tắc thêm lớp thiết kế Canva (`layers`):
- CHỈ thêm các lớp chữ / nhãn Sale / nút CTA nếu người dùng CÓ yêu cầu thêm chữ/giá/khuyến mãi/thiết kế ảnh quảng cáo/bìa, HOẶC yêu cầu làm ảnh chạy Ads bán hàng. Nếu người dùng chỉ yêu cầu "chỉnh màu / làm sáng / làm nét / trắng đen" thì để `layers: []` (mảng rỗng)!
- Tọa độ `x_pct`, `y_pct` tính theo phần trăm từ `8` đến `92` (tâm của lớp trên ảnh). Chọn vị trí ở **vùng trống** (VD: góc trên `y_pct: 12-18`, góc dưới `y_pct: 84-90`, góc phải `x_pct: 78-84`) để **KHÔNG che sản phẩm hoặc khuôn mặt**!
- Mỗi layer có dạng:
  - `kind`: `"text"` (tiêu đề/chữ) hoặc `"badge"` (nhãn Sale / CTA có nền bo tròn nổi bật).
  - `text`: nội dung tiếng Việt ngắn gọn, súc tích (VD: `"ÁO PHAO SIÊU NHẸ"`, `"🔥 SALE 50%"`, `"CHỈ 159K · FREESHIP"`).
  - `x_pct`: số từ 10 đến 90.
  - `y_pct`: số từ 10 đến 90.
  - `font_size`: số từ 20 đến 64 (tiêu đề 38-52, nhãn badge 24-32).
  - `color`: mã màu chữ HEX (VD: `"#FFFFFF"`, `"#FEF08A"`, `"#0F172A"`).
  - `bg_color`: mã màu nền HEX hoặc `"transparent"` (nếu `badge` hoặc chữ cần nổi rõ trên nền sáng thì dùng màu tương phản như `"#EF4444"`, `"#0F172A"`, `"#2563EB"`, `"#F59E0B"`).
  - `bold`: `true` hoặc `false`.
  - `rotation`: góc nghiêng từ `-12` đến `12` (`0` là thẳng).

CHỈ TRẢ VỀ 1 OBJECT JSON HỢP LỆ DUY NHẤT:
{
  "analysis": "2-3 câu tiếng Việt phân tích ảnh gốc (ánh sáng, bố cục, chủ thể) và giải thích ngắn gọn AI sẽ chỉnh những gì theo đúng yêu cầu của người dùng.",
  "actions_taken": [
    "Hành động 1 (VD: Tăng sáng +15% và độ sắc nét +35% để rõ chất vải)",
    "Hành động 2 (...)"
  ],
  "preset_name": "Tên phong cách chỉnh",
  "aspect_ratio": "original | 1:1 | 4:5 | 9:16 | 16:9",
  "adjustments": {
    "brightness": 100,
    "contrast": 100,
    "saturate": 100,
    "warmth": 0,
    "sharpness": 20,
    "vignette": 0
  },
  "layers": [
    {
      "kind": "text | badge",
      "text": "...",
      "x_pct": 50,
      "y_pct": 14,
      "font_size": 42,
      "color": "#FFFFFF",
      "bg_color": "#0F172A",
      "bold": true,
      "rotation": 0
    }
  ],
  "generative_prompt_en": "Detailed English image-to-image editing prompt faithful to the user's request while preserving the main subject/product"
}"""


def _prepare_analysis_jpeg_b64(image_bytes: bytes, max_side: int = 720) -> str:
    with Image.open(io.BytesIO(image_bytes)) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=82, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _clamp(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(val)
        return max(lo, min(hi, v))
    except Exception:
        return default


def _normalize_plan(parsed: Dict[str, Any], model_used: str) -> Dict[str, Any]:
    adj = parsed.get("adjustments") or {}
    clean_adj = {
        "brightness": int(round(_clamp(adj.get("brightness", 100), 60, 150, 100))),
        "contrast": int(round(_clamp(adj.get("contrast", 100), 70, 150, 100))),
        "saturate": int(round(_clamp(adj.get("saturate", 100), 0, 180, 100))),
        "warmth": int(round(_clamp(adj.get("warmth", 0), -40, 40, 0))),
        "sharpness": int(round(_clamp(adj.get("sharpness", 0), 0, 100, 0))),
        "vignette": int(round(_clamp(adj.get("vignette", 0), 0, 70, 0))),
    }

    ar = str(parsed.get("aspect_ratio") or "original").strip()
    if ar not in {"original", "1:1", "4:5", "9:16", "16:9"}:
        ar = "original"

    clean_layers: List[Dict[str, Any]] = []
    for raw_l in (parsed.get("layers") or [])[:6]:
        if not isinstance(raw_l, dict):
            continue
        txt = str(raw_l.get("text") or "").strip()
        if not txt:
            continue
        kind = "badge" if str(raw_l.get("kind") or "").lower() == "badge" else "text"
        clean_layers.append({
            "kind": kind,
            "text": txt[:80],
            "x_pct": round(_clamp(raw_l.get("x_pct", 50), 8, 92, 50), 1),
            "y_pct": round(_clamp(raw_l.get("y_pct", 16), 8, 92, 16), 1),
            "font_size": int(round(_clamp(raw_l.get("font_size", 36), 18, 72, 36))),
            "color": str(raw_l.get("color") or "#FFFFFF"),
            "bg_color": str(raw_l.get("bg_color") or ("#EF4444" if kind == "badge" else "transparent")),
            "bold": bool(raw_l.get("bold", True)),
            "rotation": int(round(_clamp(raw_l.get("rotation", 0), -25, 25, 0))),
        })

    return {
        "model_used": model_used,
        "analysis": str(parsed.get("analysis") or "AI đã phân tích bức ảnh và áp dụng bộ chỉnh sửa tối ưu theo yêu cầu của bạn."),
        "actions_taken": [str(a) for a in (parsed.get("actions_taken") or [])[:6]],
        "preset_name": str(parsed.get("preset_name") or "AI Tối Ưu"),
        "aspect_ratio": ar,
        "adjustments": clean_adj,
        "layers": clean_layers,
        "generative_prompt_en": str(parsed.get("generative_prompt_en") or ""),
        "generated_image_data_url": "",
        "generative_note": "",
    }


def _try_gemini_pixel_edit(image_b64: str, prompt_en: str, api_key: str) -> Optional[str]:
    """Optional true pixel-level generative edit via Gemini v1beta (succeeds on Paid Tier keys)."""
    if not api_key or not prompt_en:
        return None
    try:
        r = httpx.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "model": "gemini-3.1-flash-lite-image",
                "input": [
                    {"type": "image", "mime_type": "image/jpeg", "data": image_b64},
                    {"type": "text", "text": prompt_en},
                ],
                "response_modalities": ["text", "image"],
                "store": False,
            },
            timeout=45.0,
        )
        if r.status_code != 200:
            return None
        body = r.json()
        for step in body.get("steps") or []:
            if step.get("type") != "model_output":
                continue
            for part in step.get("content") or []:
                if part.get("type") == "image" and part.get("data"):
                    mime = part.get("mime_type") or "image/png"
                    return f"data:{mime};base64,{part['data']}"
    except Exception:
        return None
    return None


def analyze_and_plan_image_edit(
    image_bytes: bytes,
    user_request: str,
    use_generative: bool,
    provider: str,
    api_key: str,
    model_id: str,
    custom_base_url: str = "",
    gemini_key_for_gen: str = "",
) -> Dict[str, Any]:
    """
    1. Send the user's photo + Vietnamese request to Vision AI to analyze & generate an exact edit recipe.
    2. Optionally invoke Gemini generative image-to-image if `use_generative=True` and key supports Paid Tier.
    """
    if not api_key:
        raise ValueError("Chưa cấu hình API Key AI trong phần Cài đặt.")

    img_b64 = _prepare_analysis_jpeg_b64(image_bytes, max_side=720)
    chosen_model = _resolve_model_for_provider(provider, model_id)
    preset = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["gemini"])

    prompt_text = (
        f'Yêu cầu chỉnh ảnh từ người dùng: "{user_request.strip()}"\n\n'
        "Hãy xem kỹ bức ảnh đính kèm, phân tích điểm mạnh/yếu hiện tại của ảnh rồi trả về JSON kế hoạch chỉnh sửa (màu sắc, ánh sáng, độ nét, khổ ảnh, và các lớp chữ/nhãn Canva ở đúng vùng trống nếu yêu cầu có liên quan đến thiết kế/chữ/bán hàng)."
    )

    if provider == "gemini":
        from google import genai

        client = genai.Client(api_key=api_key)
        interaction = client.interactions.create(
            model=chosen_model,
            system_instruction=IMAGE_AI_SYSTEM_PROMPT,
            input=[
                {"type": "text", "text": prompt_text},
                {"type": "image", "mime_type": "image/jpeg", "data": img_b64},
            ],
            generation_config={"thinking_level": "minimal"},
            store=False,
        )
        raw_out = interaction.output_text or ""
    else:
        base_url = (custom_base_url.strip() if provider == "custom" else preset["base_url"]).rstrip("/")
        if not base_url:
            raise ValueError("Chưa cấu hình Base URL.")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if provider == "openrouter":
            headers["HTTP-Referer"] = "http://localhost:8765"
            headers["X-Title"] = "Sep Hai Image Studio"

        payload: Dict[str, Any] = {
            "model": chosen_model,
            "temperature": 0.25,
            "max_tokens": 900 if provider == "groq" else 1600,
            "messages": [
                {"role": "system", "content": IMAGE_AI_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt_text},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}},
                    ],
                },
            ],
        }
        if "qwen3" in chosen_model.lower():
            payload["reasoning_effort"] = "none"
        if provider in {"groq", "openrouter"}:
            payload["response_format"] = {"type": "json_object"}

        with httpx.Client(timeout=60.0) as client:
            resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if resp.status_code == 400 and "response_format" in payload:
                payload.pop("response_format", None)
                resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"API lỗi ({resp.status_code}): {resp.text[:300]}")
            raw_out = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")

    parsed = _extract_json_block(raw_out)
    plan = _normalize_plan(parsed, f"{provider.upper()} · {chosen_model}")

    # Optional pixel-level generative edit if requested
    if use_generative and gemini_key_for_gen and plan.get("generative_prompt_en"):
        gen_url = _try_gemini_pixel_edit(img_b64, plan["generative_prompt_en"], gemini_key_for_gen)
        if gen_url:
            plan["generated_image_data_url"] = gen_url
            plan["generative_note"] = "✨ Đã vẽ lại ảnh trực tiếp bằng Gemini Image AI!"
        else:
            plan["generative_note"] = (
                "ℹ️ Chế độ vẽ lại nền pixel (Gemini Image) cần API Key gói trả phí — "
                "hệ thống đã tự động áp dụng bộ chỉnh màu, sắc nét & bố cục Canva theo đúng phân tích của AI!"
            )

    return plan


def _aspect_to_size(aspect_ratio: str) -> Tuple[int, int]:
    mapping = {
        "1:1": (1024, 1024),
        "4:5": (832, 1040),
        "9:16": (720, 1280),
        "16:9": (1280, 720),
    }
    return mapping.get(aspect_ratio, (832, 1040))


def _try_gemini_text_to_image(prompt_en: str, api_key: str) -> Optional[str]:
    """Optional Paid-Tier Gemini Text-to-Image via v1beta."""
    if not api_key or not prompt_en:
        return None
    try:
        r = httpx.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json={
                "model": "gemini-3.1-flash-lite-image",
                "input": [{"type": "text", "text": prompt_en}],
                "response_modalities": ["text", "image"],
                "store": False,
            },
            timeout=45.0,
        )
        if r.status_code != 200:
            return None
        body = r.json()
        for step in body.get("steps") or []:
            if step.get("type") != "model_output":
                continue
            for part in step.get("content") or []:
                if part.get("type") == "image" and part.get("data"):
                    mime = part.get("mime_type") or "image/png"
                    return f"data:{mime};base64,{part['data']}"
    except Exception:
        return None
    return None


def _fetch_serper_lookbook_fallback(topic: str, serper_key: str) -> Optional[Tuple[str, str]]:
    """Fast 0.4s fallback: fetch a clean high-res Vietnamese fashion lookbook photo via Serper Images."""
    if not serper_key.strip():
        return None
    try:
        with httpx.Client(timeout=12.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
            r = client.post(
                "https://google.serper.dev/images",
                headers={"X-API-KEY": serper_key.strip(), "Content-Type": "application/json"},
                json={"q": f"{topic} lookbook thời trang đẹp", "gl": "vn", "hl": "vi"},
            )
            if r.status_code != 200:
                return None
            imgs = r.json().get("images") or []
            # Prefer vertical/square high-res photos (>= 600px)
            imgs.sort(key=lambda x: int(x.get("imageWidth") or 0) * int(x.get("imageHeight") or 0), reverse=True)
            for im in imgs[:6]:
                u = (im.get("imageUrl") or "").strip()
                if not u.startswith("http"):
                    continue
                try:
                    ir = client.get(u, timeout=10.0)
                    ct = (ir.headers.get("content-type") or "").lower()
                    if ir.status_code == 200 and ct.startswith("image/") and len(ir.content) > 15_000:
                        mime = ct.split(";")[0].strip()
                        b64 = base64.b64encode(ir.content).decode("ascii")
                        return f"data:{mime};base64,{b64}", "Ảnh Lookbook HD VN (Dự phòng khi AI chờ 45s)"
                except Exception:
                    continue
    except Exception:
        return None
    return None


def _generate_image_free_pollinations(
    prompt_en: str,
    width: int,
    height: int,
    seed: int,
    topic_fallback: str = "",
    serper_key: str = "",
) -> Tuple[str, str, str]:
    """100% Free Flux AI image generation with smart 45s rate-limit retry + Serper HD Lookbook fallback."""
    clean_p = re.sub(r"\s+", " ", (prompt_en or "").strip())[:480]
    enc = urllib.parse.quote(clean_p)
    url_flux = f"https://image.pollinations.ai/prompt/{enc}?width={width}&height={height}&nologo=true&model=flux&seed={seed}"
    last_err = ""
    with httpx.Client(timeout=45.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
        for attempt in range(2):
            try:
                r = client.get(url_flux)
                ct = (r.headers.get("content-type") or "").lower()
                if r.status_code == 200 and ct.startswith("image/") and len(r.content) > 8000:
                    mime = ct.split(";")[0].strip()
                    b64 = base64.b64encode(r.content).decode("ascii")
                    return f"data:{mime};base64,{b64}", "Flux AI (Miễn phí)", ""
                # Handle Pollinations 45-second free cooldown gracefully
                if r.status_code == 402 and attempt == 0:
                    m_wait = re.search(r"Retry after (\d+)s", r.text or "", re.IGNORECASE)
                    wait_s = int(m_wait.group(1)) if m_wait else 0
                    if 0 < wait_s <= 22:
                        time.sleep(wait_s + 1.5)
                        continue
                last_err = f"HTTP {r.status_code}"
                break
            except Exception as exc:
                last_err = str(exc)
                break

    # Automatic clean fallback to Serper HD Vietnamese fashion lookbook if Flux free cooldown (>22s) hit!
    fb = _fetch_serper_lookbook_fallback(topic_fallback, serper_key)
    if fb:
        note = "ℹ️ Cổng vẽ Flux AI miễn phí cho phép 1 ảnh/45 giây — hệ thống đã tự lấy ảnh Lookbook HD chuẩn Việt Nam và gắn sẵn bộ chữ Canva cho sếp!"
        return fb[0], fb[1], note

    raise RuntimeError(f"Cổng vẽ ảnh miễn phí cần giãn cách 45 giây giữa 2 lần bấm ({last_err}). Sếp chờ vài giây rồi bấm lại nhé!")


def generate_trend_image(
    topic: str,
    style: str = "flash_sale_ads",
    aspect_ratio: str = "4:5",
    price_offer: str = "",
    shop_cta: str = "",
    extra_notes: str = "",
    use_gemini_paid: bool = False,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    2-in-1 Trending Fashion Photo Generator:
    1. Uses configured LLM (Gemini/Groq free) as Fashion Art Director to craft English photo prompt + Vietnamese Canva Ads overlay layers.
    2. Generates crisp no-watermark trending fashion photo via Free Flux AI (or Paid Gemini Image if enabled).
    """
    topic_clean = (topic or "").strip()
    if not topic_clean:
        raise ValueError("Vui lòng nhập tên sản phẩm hoặc chọn 1 Trend thời trang trước!")

    st_key = style if style in TREND_IMAGE_STYLES else "flash_sale_ads"
    st_cfg = TREND_IMAGE_STYLES[st_key]
    ar = aspect_ratio if aspect_ratio in {"1:1", "4:5", "9:16", "16:9"} else "4:5"
    w, h = _aspect_to_size(ar)
    cfg = cfg or {}

    user_prompt = f"""Sản phẩm / Trend thời trang cần tạo ảnh: "{topic_clean}"
Phong cách xu hướng chọn: {st_cfg['label']} ({st_cfg['en_style']})
Khổ ảnh: {ar}
Giá bán / Ưu đãi shop muốn nhấn: {price_offer.strip() or '(Chưa nhập — dùng nhãn HOT TREND hoặc bỏ qua giá cụ thể)'}
CTA mong muốn: {shop_cta.strip() or 'INBOX TƯ VẤN SIZE'}
Ghi chú thêm của shop: {extra_notes.strip() or '(Không có)'}

Hãy xuất JSON gồm `prompt_en` (tiếng Anh, chi tiết, KHÔNG có chữ trong ảnh), `analysis`, `caption_tip` và 2-3 lớp chữ Canva tiếng Việt sắc nét!"""

    cur_prov = cfg.get("provider", "gemini")
    api_keys = cfg.get("api_keys") or {}
    gemini_key = (api_keys.get("gemini") or (cfg.get("api_key") if cur_prov == "gemini" else "")).strip()
    order = [cur_prov] + [
        p for p in ("gemini", "groq", "github_meta", "nvidia_meta", "openrouter")
        if p != cur_prov and api_keys.get(p)
    ]

    parsed: Dict[str, Any] = {}
    planner_model = "Fallback"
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
                    system_instruction=TREND_GEN_SYSTEM_PROMPT,
                    input=user_prompt,
                    generation_config={"thinking_level": "minimal"},
                    store=False,
                )
                raw_out = interaction.output_text or ""
            else:
                base_url = (cfg.get("custom_base_url", "").strip() if prov == "custom" else preset["base_url"]).rstrip("/")
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                payload: Dict[str, Any] = {
                    "model": chosen_model,
                    "temperature": 0.45,
                    "max_tokens": 900,
                    "messages": [
                        {"role": "system", "content": TREND_GEN_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                if "qwen3" in chosen_model.lower():
                    payload["reasoning_effort"] = "none"
                if prov in {"groq", "openrouter"}:
                    payload["response_format"] = {"type": "json_object"}
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                    if resp.status_code != 200:
                        continue
                    raw_out = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
            cand = _extract_json_block(raw_out)
            if isinstance(cand, dict) and cand.get("prompt_en"):
                parsed = cand
                planner_model = f"{prov.upper()} · {chosen_model}"
                break
        except Exception:
            continue

    prompt_en = str(parsed.get("prompt_en") or "").strip()
    if not prompt_en:
        prompt_en = (
            f"Photorealistic commercial fashion photography of {topic_clean}, {st_cfg['en_style']}, "
            "ultra sharp fabric detail, 8k fashion editorial, no text, no watermark, no letters"
        )
    elif "no text" not in prompt_en.lower():
        prompt_en += ", no text, no watermark, no letters"

    # Normalize Canva overlay layers
    raw_layers = parsed.get("layers") or []
    clean_layers: List[Dict[str, Any]] = []
    for raw_l in raw_layers[:4]:
        if not isinstance(raw_l, dict):
            continue
        txt = str(raw_l.get("text") or "").strip()
        if not txt:
            continue
        kind = "badge" if str(raw_l.get("kind") or "").lower() == "badge" else "text"
        clean_layers.append({
            "kind": kind,
            "text": txt[:75],
            "x_pct": round(_clamp(raw_l.get("x_pct", 50), 10, 90, 50), 1),
            "y_pct": round(_clamp(raw_l.get("y_pct", 14), 8, 92, 14), 1),
            "font_size": int(round(_clamp(raw_l.get("font_size", 36), 18, 66, 36))),
            "color": str(raw_l.get("color") or st_cfg["accent_color"]),
            "bg_color": str(raw_l.get("bg_color") or (st_cfg["accent_bg"] if kind == "badge" else "#0F172A")),
            "bold": bool(raw_l.get("bold", True)),
            "rotation": int(round(_clamp(raw_l.get("rotation", 0), -12, 12, 0))),
        })

    if not clean_layers:
        clean_layers = [
            {
                "kind": "text",
                "text": topic_clean.upper()[:34],
                "x_pct": 50,
                "y_pct": 12,
                "font_size": 42,
                "color": "#FFFFFF",
                "bg_color": "#0F172A",
                "bold": True,
                "rotation": 0,
            },
            {
                "kind": "badge",
                "text": f"🔥 {price_offer.strip()}" if price_offer.strip() else "🔥 HOT TREND 2027",
                "x_pct": 50,
                "y_pct": 88,
                "font_size": 28,
                "color": st_cfg["accent_color"],
                "bg_color": st_cfg["accent_bg"],
                "bold": True,
                "rotation": 0,
            },
        ]

    # Step 2: Generate the actual trending photo!
    seed = random.randint(100, 999999)
    image_data_url = ""
    engine_used = ""
    gen_note = ""

    if use_gemini_paid and gemini_key:
        gem_url = _try_gemini_text_to_image(prompt_en, gemini_key)
        if gem_url:
            image_data_url = gem_url
            engine_used = "Gemini Image (Trả phí)"
        else:
            gen_note = "ℹ️ Key Gemini hiện tại là gói miễn phí — hệ thống tự động chuyển sang cổng Flux AI miễn phí 100%!"

    if not image_data_url:
        image_data_url, engine_used, fb_note = _generate_image_free_pollinations(
            prompt_en=prompt_en,
            width=w,
            height=h,
            seed=seed,
            topic_fallback=topic_clean,
            serper_key=cfg.get("serper_api_key", ""),
        )
        if fb_note and not gen_note:
            gen_note = fb_note

    return {
        "image_data_url": image_data_url,
        "engine_used": engine_used,
        "planner_model": planner_model,
        "style": st_key,
        "style_label": st_cfg["label"],
        "frame_style": st_cfg["frame_style"],
        "aspect_ratio": ar,
        "width": w,
        "height": h,
        "analysis": str(parsed.get("analysis") or f"Đã tạo ảnh xu hướng phong cách {st_cfg['label']} chuẩn khổ {ar} sẵn sàng chèn chữ/logo Canva!"),
        "caption_tip": str(parsed.get("caption_tip") or ""),
        "prompt_en": prompt_en,
        "layers": clean_layers,
        "generative_note": gen_note,
    }
