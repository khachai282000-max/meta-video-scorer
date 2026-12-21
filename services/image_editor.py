import base64
import io
import json
import re
from typing import Any, Dict, List, Optional

import httpx
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from services.meta_scorer import PROVIDER_PRESETS, _extract_json_block, _resolve_model_for_provider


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
