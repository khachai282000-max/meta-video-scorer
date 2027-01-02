import base64
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
try:
    import json_repair
except ImportError:
    json_repair = None


PROVIDER_PRESETS: Dict[str, Dict[str, str]] = {
    "github_meta": {
        "name": "∞ Meta AI (Llama 4 Maverick/Scout) qua GitHub Models — Miễn phí",
        "base_url": "https://models.github.ai/inference",
        "default_model": "meta/Llama-4-Maverick-17B-128E-Instruct-FP8",
        "whisper_model": "",
    },
    "nvidia_meta": {
        "name": "∞ Meta AI (Llama 4 Maverick/Scout) qua NVIDIA NIM — Miễn phí dùng thử",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "default_model": "meta/llama-4-maverick-17b-128e-instruct",
        "whisper_model": "",
    },
    "gemini": {
        "name": "✨ Google Gemini (Miễn phí — Xem trực tiếp video gốc .mp4 cả hình & tiếng)",
        "base_url": "https://generativelanguage.googleapis.com",
        "default_model": "gemini-3.5-flash-lite",
        "whisper_model": "",
    },
    "groq": {
        "name": "⚡ Groq Vision AI + Whisper (Miễn phí & Siêu nhanh — Đã tối ưu 50% token)",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "qwen/qwen3.8-27b",
        "whisper_model": "whisper-large-v3-turbo",
    },
    "meta": {
        "name": "∞ Meta Llama API chính chủ (api.llama.com)",
        "base_url": "https://api.llama.com/compat/v1",
        "default_model": "Llama-4-Scout-17B-16E-Instruct-FP8",
        "whisper_model": "",
    },
    "openrouter": {
        "name": "∞ Meta AI (Llama 4) qua OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "meta-llama/llama-4-scout",
        "whisper_model": "",
    },
    "custom": {
        "name": "Custom OpenAI-compatible Endpoint",
        "base_url": "",
        "default_model": "meta/Llama-4-Maverick-17B-128E-Instruct-FP8",
        "whisper_model": "",
    },
}


SYSTEM_PROMPT = """Bạn là Chuyên gia Chấm điểm & Thẩm định Video theo Chuẩn Thuật toán Phân phối Meta (Facebook Reels, Instagram Reels & Meta Ads), vận hành trên nền tảng Meta AI (Llama 4).

Nhiệm vụ của bạn:
Xem kỹ toàn bộ các khung hình (có in mốc thời gian ở góc trên trái mỗi ảnh), đọc lời thoại đã tách, caption và thông số kỹ thuật của video để đánh giá khách quan xem video này:
1. Có đủ điều kiện **vượt qua vòng test đầu tiên của Meta** (giữ chân 3 giây đầu, tỷ lệ xem hết, tín hiệu tương tác, không bị bóp reach) hay không.
2. **Có nên chạy quảng cáo Meta Ads** hay không (xét cả sức hút chuyển đổi lẫn rủi ro vi phạm chính sách Meta Ads).
3. Khớp với chủ đề / ngách sản phẩm người dùng đang tìm không (nếu có cung cấp từ khóa tìm kiếm).

Nguyên tắc chấm điểm nghiêm ngặt (tổng 100 điểm):
1. **Hook 3 giây đầu (tối đa 25 điểm):** Khả năng dừng ngón tay (Thumb-stop). Khung hình 00:00–00:03 có sắc nét, trực diện sản phẩm/vấn đề, gây tò mò hay bị mở đầu chậm/màn hình trống/logo dài?
2. **Nhịp dựng & Giữ chân người xem (tối đa 20 điểm):** Chuyển cảnh có đa dạng, nhịp nhanh gọn, giữ chân đến cuối video hay bị nhàm/lặp 1 góc quay?
3. **Chuẩn kỹ thuật Reels & Watermark (tối đa 15 điểm):** Tỷ lệ khung dọc 9:16, độ nét, ánh sáng, bố cục chữ có nằm trong vùng an toàn (không bị nút Like/Caption che). **ĐẶC BIỆT SOI KỸ WATERMARK:** Chỉ đánh `has_watermark: true` nếu thấy logo nền tảng đối thủ (logo TikTok, Douyin, CapCut, Kuaishou hoặc chữ ID nền tảng khác chạy trên màn hình). Chữ tên shop, giá bán hoặc số điện thoại do người bán tự chèn KHÔNG phải watermark nền tảng khác (`has_watermark: false`).
4. **Âm thanh, Lời thoại & Xem không tiếng (tối đa 15 điểm):** Có phụ đề/chữ trên màn hình dễ đọc cho người lướt tắt tiếng không? Lời thoại có rõ ràng, thu hút, đánh trúng nhu cầu mua hàng không?
5. **An toàn Chính sách Meta Ads (tối đa 15 điểm):** Có dấu hiệu vi phạm chính sách quảng cáo Meta không (cam kết quá đà 100%, body-shaming, nhạy cảm, lộ logo thương hiệu lớn dễ dính bản quyền hàng giả/nhái, hình ảnh trước-sau gây hiểu lầm)?
6. **Sức hút Chuyển đổi / CTA & Caption (tối đa 10 điểm):** Có làm nổi bật chất liệu, form dáng, công dụng sản phẩm (ví dụ quần áo mùa đông: độ dày, giữ ấm, lên dáng; quần áo trẻ em: độ mềm mại, an toàn, dễ thương), có lời kêu gọi hành động (CTA) và caption hợp lý không?

Quy tắc xếp loại thực chiến:
- `"ĐẠT CHUẨN"`: `overall_score >= 70` VÀ đúng chủ đề (`relevance_match: true`) VÀ không dính watermark nền tảng khác (`has_watermark: false`) VÀ không vi phạm chính sách nghiêm trọng. (Lưu ý: Nếu video dọc 9:16 rõ nét, đúng sản phẩm cần tìm, trình bày sản phẩm tốt, đạt >= 70 điểm thì đánh `"ĐẠT CHUẨN"` ngay cả khi chưa gắn phụ đề hoặc chưa có CTA rõ — chỉ ghi gợi ý bổ sung vào mục `improvements`).
- `"CẦN CHỈNH SỬA"`: `overall_score` từ `55` đến `69` (hoặc điểm >= 70 nhưng dính watermark nền tảng khác cần xóa / khung ngang cần crop 9:16).
- `"KHÔNG ĐẠT"`: `overall_score < 55` HOẶC vi phạm chính sách nặng / video lạc đề không đúng sản phẩm cần tìm.

CHỈ TRẢ VỀ 1 OBJECT JSON HỢP LỆ DUY NHẤT (tiếng Việt súc tích, thực chiến, ngắn gọn để tối ưu tốc độ: mỗi comment <= 15 từ, tối đa 3 timeline_notes, tối đa 3 strengths, tối đa 3 improvements, caption gợi ý <= 2 dòng, KHÔNG dùng dấu ngoặc kép thừa bên trong chuỗi):
{
  "overall_score": 0,
  "verdict": "ĐẠT CHUẨN | CẦN CHỈNH SỬA | KHÔNG ĐẠT",
  "pass_meta_test_loop": true,
  "meta_test_loop_reason": "Nhận định thẳng 1-2 câu về khả năng qua vòng test đầu tiên của Meta.",
  "ads_recommendation": "NÊN CHẠY ADS | TEST NGÂN SÁCH NHỎ | KHÔNG NÊN CHẠY ADS",
  "ads_reason": "1 câu ngắn gọn lý do nên/không nên chạy Ads.",
  "relevance_match": true,
  "has_watermark": false,
  "watermark_detail": "Không thấy watermark / hoặc vị trí logo",
  "criteria_scores": [
    {"name": "Hook 3 giây đầu (Thumb-stop)", "score": 0, "max_score": 25, "comment": "Ngắn gọn <= 15 từ"},
    {"name": "Nhịp dựng & Giữ chân (Retention)", "score": 0, "max_score": 20, "comment": "Ngắn gọn <= 15 từ"},
    {"name": "Chuẩn Reels & Watermark", "score": 0, "max_score": 15, "comment": "Ngắn gọn <= 15 từ"},
    {"name": "Âm thanh, Lời thoại & Xem không tiếng", "score": 0, "max_score": 15, "comment": "Ngắn gọn <= 15 từ"},
    {"name": "An toàn Chính sách Meta Ads", "score": 0, "max_score": 15, "comment": "Ngắn gọn <= 15 từ"},
    {"name": "Sức hút Chuyển đổi / CTA & Caption", "score": 0, "max_score": 10, "comment": "Ngắn gọn <= 15 từ"}
  ],
  "timeline_notes": [
    {"timestamp": "00:00-00:03", "severity": "good | warn | bad", "note": "Ngắn gọn <= 15 từ"}
  ],
  "policy_risks": [],
  "strengths": ["Điểm mạnh 1", "Điểm mạnh 2"],
  "improvements": ["Cách sửa 1", "Cách sửa 2"],
  "hook_overlay_text": "1 câu chữ ngắn <= 8 từ để chèn 3 giây đầu video",
  "pinned_comment": "1 câu bình luận ghim dưới bài để kéo inbox/comment",
  "suggested_caption": "Caption đăng Facebook Reels ngắn gọn 2-3 dòng thu hút + CTA + 4 hashtag",
  "transcript": "Tóm tắt lời thoại chính nghe được trong video (nếu có)",
  "has_tiktok_shop_leak": false,
  "tiktok_shop_leak_detail": "Không thấy nhắc giỏ hàng góc trái TikTok hay lộ tên shop đối thủ / hoặc nêu rõ mốc giây bị dính",
  "conversion_diagnosis": {
    "conversion_score": 0,
    "ready_for_shopee_ads": false,
    "deal_hook_suggestion": "Câu chữ Deal/Giá ngắn <= 8 từ nên dán lên 3s đầu để kích thích bấm mua Shopee",
    "cta_fix": "Câu CTA chuẩn để kéo bấm link Shopee hoặc Inbox chốt đơn",
    "edits_before_ads": ["Việc cần cắt/sửa trước khi chạy Ads (nếu có)"],
    "campaign_tip": "Gợi ý 1 câu cách cài đặt camp Meta Ads tối ưu (VD: chạy Shopee CPAS Doanh số / Tin nhắn kèm mã giảm giá, tắt Audience Network)"
  }
}"""


SHOPEE_ADS_STRICT_ADDON = """

=== CHẾ ĐỘ SIẾT CHẶT CHUYỂN ĐỔI RA ĐƠN / KÉO SHOPEE (BẮT BUỘC ÁP DỤNG) ===
Người dùng sẽ lấy video này đi ĐỐT TIỀN CHẠY QUẢNG CÁO META ADS ĐỂ RA ĐƠN / KÉO KHÁCH SANG SHOPEE.
Hãy chấm CỰC KỲ KHẮT KHE theo tiêu chuẩn Media Buyer thực chiến (không chấm dễ tính kiểu giải trí/Reels tự nhiên):

1. **SOI GẮT DẤU VẾT TIKTOK SHOP & TÊN SHOP ĐỐI THỦ (`has_tiktok_shop_leak`):**
   - Nghe kỹ lời thoại và soi chữ trên màn hình: Nếu video có nói hoặc hiện chữ *"giỏ hàng góc trái"*, *"góc trái màu vàng"*, *"TikTok Shop"*, *"ấn vào giỏ hàng"*, *"mua trong giỏ"*, HOẶC lộ rõ tên/ID shop đối thủ trên màn hình -> BẮT BUỘC đặt `has_tiktok_shop_leak: true`, ghi rõ mốc giây bị dính vào `tiktok_shop_leak_detail`, và KHÔNG ĐƯỢC đánh `"ĐẠT CHUẨN"` (chuyển thành `"CẦN CHỈNH SỬA"` + chỉ rõ đoạn cần cắt/tắt tiếng/che chữ trong `edits_before_ads`)!
2. **ĐIỂM CHUYỂN ĐỔI RA ĐƠN (`conversion_score` 0–100):**
   - Video chỉ quay đi qua đi lại / nhảy nhạc / khoe dáng chung chung mà KHÔNG chứng minh chất liệu vải, KHÔNG có góc cận form dáng/size thực tế (chiều cao/cân nặng), KHÔNG có lý do/deal hấp dẫn khiến khách phải bấm mua NGAY -> `conversion_score <= 58` và `overall_score <= 68` (`CẦN CHỈNH SỬA` hoặc `KHÔNG ĐẠT`)!
   - Video chỉ đạt `"ĐẠT CHUẨN"` + `"NÊN CHẠY ADS"` khi: `overall_score >= 76` VÀ `conversion_score >= 72` VÀ `has_tiktok_shop_leak: false` VÀ `has_watermark: false` VÀ `relevance_match: true` VÀ `policy_risks: []` (sạch tuyệt đối chính sách Meta Ads: không hở hang gợi dục, không lộ logo hàng hiệu dễ dính bản quyền, không cam kết quá đà).
3. **CHẨN ĐOÁN CHUYỂN ĐỔI SHOPEE (`conversion_diagnosis`):**
   - BẮT BUỘC điền đầy đủ, cực kỳ thực chiến: `deal_hook_suggestion` (câu chữ Deal/Giá dán 3 giây đầu), `cta_fix` (câu kêu gọi bấm link Shopee/Inbox), `edits_before_ads` (1–3 thao tác cần cắt/che/đổi nhạc trước khi lên camp), và `campaign_tip` (nhắc rõ nên chạy Shopee CPAS Doanh số hoặc Tin nhắn + voucher Shopee thay vì Traffic thường, tắt Audience Network)."""


def transcribe_audio_groq(
    audio_path: Path,
    api_key: str,
    base_url: str = "https://api.groq.com/openai/v1",
    whisper_model: str = "whisper-large-v3-turbo",
) -> str:
    """Transcribe audio MP3 via Groq Whisper API. Returns transcript text or empty string."""
    if not audio_path or not audio_path.exists() or not api_key:
        return ""
    url = f"{base_url.rstrip('/')}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        with open(audio_path, "rb") as f:
            files = {"file": (audio_path.name, f, "audio/mpeg")}
            data = {
                "model": whisper_model,
                "response_format": "json",
            }
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(url, headers=headers, files=files, data=data)
                if resp.status_code == 200:
                    payload = resp.json()
                    return (payload.get("text") or "").strip()
    except Exception:
        return ""
    return ""


def _repair_truncated_json(raw: str) -> str:
    """Close unclosed strings/arrays/objects and strip dangling tokens if LLM output was truncated."""
    s = raw.strip()
    start = s.find("{")
    if start == -1:
        return s
    s = s[start:]

    # Track open brackets and string state
    in_str = False
    escape = False
    stack: List[str] = []
    for ch in s:
        if escape:
            escape = False
            continue
        if ch == "\\" and in_str:
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch in "{[":
                stack.append(ch)
            elif ch == "}" and stack and stack[-1] == "{":
                stack.pop()
            elif ch == "]" and stack and stack[-1] == "[":
                stack.pop()

    if in_str:
        # Remove trailing backslash if dangling
        if s.endswith("\\"):
            s = s[:-1]
        s += '"'

    # Remove dangling comma, colon, or incomplete key at end
    s = re.sub(r',\s*"[^"]*"\s*:\s*$', "", s)
    s = re.sub(r",\s*$", "", s)
    s = re.sub(r":\s*$", ": null", s)

    # Close remaining open structures in reverse order
    closing = {"{": "}", "[": "]"}
    for opener in reversed(stack):
        s += closing[opener]

    # Clean any trailing commas before ] or }
    s = re.sub(r",\s*([}\]])", r"\1", s)
    return s


def _extract_json_block(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    # Strip <think>...</think> reasoning blocks if present
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    # Strip markdown ```json ... ``` fences if present
    m = re.search(r"```(?:json)?\s*(\{.*)\s*```", raw, re.DOTALL)
    if m:
        candidate = m.group(1).strip()
    else:
        start = raw.find("{")
        candidate = raw[start:].strip() if start != -1 else raw

    # Attempt 1: direct parse
    try:
        return json.loads(candidate)
    except Exception:
        pass

    # Attempt 2: trim to last } (works if extra prose followed JSON)
    end = candidate.rfind("}")
    if end != -1:
        try:
            return json.loads(candidate[: end + 1])
        except Exception:
            pass

    # Attempt 3: json-repair library (fixes unescaped Vietnamese quotes, missing commas, truncated JSON)
    if json_repair is not None:
        try:
            repaired_obj = json_repair.loads(candidate)
            if isinstance(repaired_obj, dict) and repaired_obj:
                return repaired_obj
        except Exception:
            pass

    # Attempt 4: manual truncated JSON repair
    repaired = _repair_truncated_json(candidate)
    try:
        return json.loads(repaired)
    except Exception:
        # Attempt 5: step back to last complete comma before repairing
        last_comma = candidate.rfind(",")
        if last_comma > 20:
            repaired2 = _repair_truncated_json(candidate[:last_comma])
            return json.loads(repaired2)
        raise


def _normalize_score_result(
    data: Dict[str, Any],
    tech_info: Dict[str, Any],
    model_used: str,
    transcript: str,
    goal: str = "both",
) -> Dict[str, Any]:
    criteria = data.get("criteria_scores") or []
    if criteria and isinstance(criteria, list):
        calc_total = 0
        for c in criteria:
            try:
                calc_total += int(round(float(c.get("score", 0))))
            except Exception:
                pass
        overall = int(round(float(data.get("overall_score", calc_total))))
        # Keep overall close to sum of criteria if model mis-summed slightly
        if calc_total > 0 and abs(overall - calc_total) > 5:
            overall = min(100, max(0, calc_total))
    else:
        overall = int(round(float(data.get("overall_score", tech_info.get("tech_score", 50)))))

    overall = max(0, min(100, overall))

    has_wm = bool(data.get("has_watermark", False))
    rel_match = bool(data.get("relevance_match", True))
    policy_risks = data.get("policy_risks") or []
    has_tt_leak = bool(data.get("has_tiktok_shop_leak", False))
    tt_leak_detail = str(data.get("tiktok_shop_leak_detail") or "").strip()

    # Also auto-detect obvious TikTok Shop phrases in transcript for shopee_ads mode!
    eff_transcript = (transcript or str(data.get("transcript") or "")).strip()
    low_tr = eff_transcript.lower()
    if any(p in low_tr for p in ("giỏ hàng góc trái", "góc trái màu vàng", "góc trái màn hình", "tiktok shop", "bấm vào giỏ hàng")):
        has_tt_leak = True
        if not tt_leak_detail or "không" in tt_leak_detail.lower():
            tt_leak_detail = 'Phát hiện lời thoại nhắc "giỏ hàng góc trái / TikTok Shop" — cần cắt đoạn hoặc tắt tiếng gốc trước khi chạy Facebook kéo Shopee!'

    raw_conv = data.get("conversion_diagnosis") if isinstance(data.get("conversion_diagnosis"), dict) else {}
    try:
        conv_score = int(round(float(raw_conv.get("conversion_score", overall))))
    except Exception:
        conv_score = overall
    conv_score = max(0, min(100, conv_score))

    is_shopee_strict = (goal == "shopee_ads")
    pass_cutoff = 76 if is_shopee_strict else 70

    verdict = str(data.get("verdict") or "").upper().strip()
    if is_shopee_strict:
        # Strict conversion gate for Shopee / Meta Ads: >=76 overall, >=70 conversion, zero TikTok Shop leak, zero watermark, zero policy risk!
        if overall >= pass_cutoff and conv_score >= 70 and rel_match and not has_wm and not has_tt_leak and len(policy_risks) == 0:
            verdict = "ĐẠT CHUẨN"
        elif not rel_match or overall < 58 or conv_score < 52 or len(policy_risks) > 0:
            verdict = "KHÔNG ĐẠT"
        else:
            verdict = "CẦN CHỈNH SỬA"
    else:
        # Practical Meta standard: >=70, on-topic, no third-party watermark, no policy risk => ĐẠT CHUẨN!
        if overall >= pass_cutoff and rel_match and not has_wm and len(policy_risks) == 0:
            verdict = "ĐẠT CHUẨN"
        elif verdict not in {"ĐẠT CHUẨN", "CẦN CHỈNH SỬA", "KHÔNG ĐẠT"}:
            if overall >= pass_cutoff and rel_match:
                verdict = "CẦN CHỈNH SỬA"
            elif overall >= 55:
                verdict = "CẦN CHỈNH SỬA"
            else:
                verdict = "KHÔNG ĐẠT"
        elif not rel_match or overall < 55:
            verdict = "KHÔNG ĐẠT"

    ads_rec = str(data.get("ads_recommendation") or "").upper().strip()
    if is_shopee_strict:
        if verdict == "ĐẠT CHUẨN" and overall >= 76 and conv_score >= 72 and not has_tt_leak:
            ads_rec = "NÊN CHẠY ADS"
        elif verdict == "CẦN CHỈNH SỬA":
            ads_rec = "TEST NGÂN SÁCH NHỎ"
        else:
            ads_rec = "KHÔNG NÊN CHẠY ADS"
    elif ads_rec not in {"NÊN CHẠY ADS", "TEST NGÂN SÁCH NHỎ", "KHÔNG NÊN CHẠY ADS"}:
        if verdict == "ĐẠT CHUẨN" and overall >= 76:
            ads_rec = "NÊN CHẠY ADS"
        elif verdict != "KHÔNG ĐẠT":
            ads_rec = "TEST NGÂN SÁCH NHỎ"
        else:
            ads_rec = "KHÔNG NÊN CHẠY ADS"

    ready_shopee = bool(verdict == "ĐẠT CHUẨN" and not has_tt_leak and not has_wm and len(policy_risks) == 0 and conv_score >= 70)
    edits_before = [str(x).strip() for x in (raw_conv.get("edits_before_ads") or []) if str(x).strip()][:4]
    if has_tt_leak and not any("giỏ hàng" in e.lower() or "tiktok" in e.lower() for e in edits_before):
        edits_before.insert(0, "Cắt bỏ hoặc tắt tiếng đoạn nhắc 'giỏ hàng góc trái / TikTok Shop' và lồng voice/chữ kêu gọi bấm link Shopee.")

    conv_diag = {
        "conversion_score": conv_score,
        "ready_for_shopee_ads": ready_shopee,
        "deal_hook_suggestion": str(raw_conv.get("deal_hook_suggestion") or data.get("hook_overlay_text") or "").strip(),
        "cta_fix": str(raw_conv.get("cta_fix") or "").strip(),
        "edits_before_ads": edits_before,
        "campaign_tip": str(raw_conv.get("campaign_tip") or "").strip(),
    }

    return {
        "mode": "meta_llama_ai",
        "model_used": model_used,
        "goal_used": goal,
        "overall_score": overall,
        "verdict": verdict,
        "pass_meta_test_loop": bool(data.get("pass_meta_test_loop", overall >= pass_cutoff)),
        "meta_test_loop_reason": data.get("meta_test_loop_reason") or "",
        "ads_recommendation": ads_rec,
        "ads_reason": data.get("ads_reason") or "",
        "relevance_match": rel_match,
        "has_watermark": has_wm,
        "watermark_detail": data.get("watermark_detail") or "Chưa phát hiện watermark rõ ràng",
        "has_tiktok_shop_leak": has_tt_leak,
        "tiktok_shop_leak_detail": tt_leak_detail,
        "conversion_diagnosis": conv_diag,
        "criteria_scores": criteria,
        "timeline_notes": data.get("timeline_notes") or [],
        "policy_risks": policy_risks,
        "strengths": data.get("strengths") or [],
        "improvements": data.get("improvements") or [],
        "hook_overlay_text": data.get("hook_overlay_text") or "",
        "pinned_comment": data.get("pinned_comment") or "",
        "suggested_caption": data.get("suggested_caption") or "",
        "transcript": eff_transcript,
    }


def build_technical_only_report(tech_info: Dict[str, Any], reason: str = "") -> Dict[str, Any]:
    """Fallback report when user has not entered an API key yet."""
    score = int(tech_info.get("tech_score", 50))
    verdict = "CẦN CHỈNH SỬA" if score >= 55 else "KHÔNG ĐẠT"
    return {
        "mode": "tech_only",
        "model_used": "Kiểm tra kỹ thuật FFmpeg (Chưa gắn Meta AI API key)",
        "overall_score": score,
        "verdict": verdict,
        "pass_meta_test_loop": False,
        "meta_test_loop_reason": (
            reason
            or "Hệ thống mới kiểm tra được thông số kỹ thuật (tỷ lệ khung hình, độ nét, thời lượng, âm thanh). "
            "Hãy nhập API Key Meta Llama 4 (miễn phí trên Groq) trong phần Cài đặt để Meta AI xem trực tiếp nội dung video, soi Hook 3s, watermark và chấm điểm đầy đủ!"
        ),
        "ads_recommendation": "TEST NGÂN SÁCH NHỎ" if score >= 75 else "KHÔNG NÊN CHẠY ADS",
        "ads_reason": "Cần bật chấm điểm Meta Llama 4 Vision để kiểm tra chính sách quảng cáo và nội dung bán hàng.",
        "relevance_match": True,
        "has_watermark": False,
        "watermark_detail": "Cần Meta Llama 4 Vision để soi watermark trên khung hình.",
        "criteria_scores": [
            {
                "name": c["label"],
                "score": 25 if c["status"] == "pass" else (15 if c["status"] == "warn" else 5),
                "max_score": 25,
                "comment": c["detail"],
            }
            for c in tech_info.get("tech_checks", [])
        ],
        "timeline_notes": [],
        "policy_risks": [],
        "strengths": [c["detail"] for c in tech_info.get("tech_checks", []) if c["status"] == "pass"],
        "improvements": [
            "Nhập Groq API Key miễn phí (tại console.groq.com/keys) để kích hoạt Meta Llama 4 Vision chấm chi tiết từng giây.",
            *[c["detail"] for c in tech_info.get("tech_checks", []) if c["status"] != "pass"],
        ],
        "hook_overlay_text": "",
        "pinned_comment": "",
        "suggested_caption": "",
        "transcript": "",
    }


def _resolve_model_for_provider(provider: str, model_id: str) -> str:
    """Prevent cross-provider model mismatch (e.g. sending a Groq model ID to Gemini or vice versa)."""
    preset_default = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["groq"])["default_model"]
    mid = (model_id or "").strip()
    if not mid:
        return preset_default
    low = mid.lower()
    if provider == "gemini" and not (low.startswith("gemini-") or low.startswith("gemma-")):
        return preset_default
    if provider == "groq" and (low.startswith("gemini-") or "llama-4" in low):
        return preset_default
    if provider in {"github_meta", "nvidia_meta", "meta", "openrouter"} and (low.startswith("gemini-") or "qwen" in low):
        return preset_default
    return mid


def _normalize_youtube_watch_url(url: str) -> str:
    if not url:
        return ""
    m = re.search(r"(?:youtube\.com/shorts/|youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}"
    return ""


def _score_video_with_gemini(
    video_path: Optional[Path],
    vision_images: List[Dict[str, str]],
    tech_info: Dict[str, Any],
    user_text: str,
    api_key: str,
    model_id: str,
    transcript: str,
    youtube_url: str = "",
    goal: str = "both",
    sys_prompt: str = SYSTEM_PROMPT,
) -> Dict[str, Any]:
    """Call Google Gemini Interactions API (google-genai) with native MP4 OR direct YouTube URI!"""
    from google import genai

    chosen_model = _resolve_model_for_provider("gemini", model_id)
    client = genai.Client(api_key=api_key)

    input_blocks: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]

    used_native_video = False
    used_youtube_uri = False
    yt_watch = _normalize_youtube_watch_url(youtube_url)

    # 1. Prefer direct YouTube URI when no local video file is present (zero cloud IP block!)
    if yt_watch and (not video_path or not video_path.exists()):
        input_blocks.append({
            "type": "video",
            "uri": yt_watch,
        })
        used_youtube_uri = True
    # 2. Otherwise send local MP4 inline when under 18 MB
    elif video_path and video_path.exists():
        size_mb = video_path.stat().st_size / (1024 * 1024)
        ext = video_path.suffix.lower()
        mime_map = {
            ".mp4": "video/mp4",
            ".mov": "video/mov",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
            ".avi": "video/avi",
            ".m4v": "video/mp4",
        }
        mime_type = mime_map.get(ext, "video/mp4")
        if size_mb <= 18.0:
            video_b64 = base64.b64encode(video_path.read_bytes()).decode("ascii")
            input_blocks.append({
                "type": "video",
                "data": video_b64,
                "mime_type": mime_type,
            })
            used_native_video = True

    if not used_native_video and not used_youtube_uri:
        for img in vision_images[:3]:
            data_url = img["data_url"]
            b64_part = data_url.split(",", 1)[1] if "," in data_url else data_url
            input_blocks.append({"type": "text", "text": img["label"]})
            input_blocks.append({
                "type": "image",
                "data": b64_part,
                "mime_type": "image/jpeg",
            })

    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            interaction = client.interactions.create(
                model=chosen_model,
                system_instruction=sys_prompt,
                input=input_blocks,
                generation_config={"thinking_level": "minimal"},
                store=False,
            )
            text_out = interaction.output_text or ""
            if not text_out.strip():
                raise RuntimeError("Gemini không trả về nội dung văn bản.")
            parsed = _extract_json_block(text_out)
            if used_youtube_uri:
                label_model = f"{chosen_model} (YouTube trực tiếp)"
            elif used_native_video:
                label_model = f"{chosen_model} (Video gốc)"
            else:
                label_model = chosen_model
            return _normalize_score_result(parsed, tech_info, label_model, transcript, goal=goal)
        except Exception as exc:
            last_err = exc
            err_s = str(exc)
            if ("429" in err_s or "RESOURCE_EXHAUSTED" in err_s) and attempt < 2:
                time.sleep(15.0)
                continue
            break

    raise RuntimeError(f"Gemini API lỗi: {last_err}")


def score_video_with_meta_ai(
    vision_images: List[Dict[str, str]],
    tech_info: Dict[str, Any],
    video_meta: Dict[str, Any],
    query: str,
    goal: str,
    custom_caption: str,
    transcript: str,
    provider: str,
    api_key: str,
    model_id: str,
    custom_base_url: str = "",
    video_path: Optional[Path] = None,
    youtube_url: str = "",
) -> Dict[str, Any]:
    """Call Gemini (native video) or Groq/Meta/OpenRouter Vision API to score against Meta Reels & Ads standards."""
    if not api_key:
        return build_technical_only_report(tech_info)

    preset = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["groq"])
    chosen_model = _resolve_model_for_provider(provider, model_id)

    goal_map = {
        "both": "Cả 2: Vượt vòng test phân phối tự nhiên Meta Reels VÀ chạy quảng cáo Meta Ads bán hàng",
        "reels": "Tối ưu vượt vòng test phân phối tự nhiên (Organic Facebook/Instagram Reels)",
        "ads": "Tối ưu chạy quảng cáo Meta Ads ra đơn/nhắn tin và an toàn chính sách Ads",
        "shopee_ads": "SIẾT CHẶT CHUYỂN ĐỔI RA ĐƠN / KÉO SHOPEE (chỉ đạt khi thật sự có lực chốt đơn, không dính 'giỏ hàng góc trái / TikTok Shop', sạch chính sách Meta Ads)",
    }
    sys_prompt = (SYSTEM_PROMPT + SHOPEE_ADS_STRICT_ADDON) if goal == "shopee_ads" else SYSTEM_PROMPT

    caption_to_check = custom_caption.strip() or (video_meta.get("description") or "").strip()[:350] or "(Chưa có caption)"
    tech_summary = "\n".join(
        f"- {c['label']}: [{c['status'].upper()}] {c['detail']}"
        for c in tech_info.get("tech_checks", [])
    )

    media_note = (
        "Video gốc (.mp4) được đính kèm trực tiếp bên dưới. Hãy xem toàn bộ chuyển động hình ảnh, nghe giọng nói/nhạc nền, đọc chữ/watermark và ghi lại lời thoại chính vào trường `transcript`."
        if provider == "gemini"
        else "Ảnh đính kèm gồm: Ảnh 1 là 2 khung Hook 3 giây đầu, Ảnh 2 là Storyboard toàn bộ phần còn lại (có mốc giây góc trên trái). Hãy chấm thẳng thắn dựa trên cả hình ảnh lẫn lời thoại."
    )

    user_text = f"""Hãy phân tích và chấm điểm video sau theo chuẩn Meta (Facebook/Instagram Reels & Meta Ads):

- Chủ đề cần tìm: "{query or 'Không chỉ định'}"
- Mục tiêu: {goal_map.get(goal, goal_map['both'])}
- Tiêu đề: {video_meta.get('title') or '(Không có)'} | Nguồn: {video_meta.get('platform') or 'Upload'}
- Caption: {caption_to_check}
- Kỹ thuật FFmpeg: {tech_info.get('width')}x{tech_info.get('height')} ({tech_info.get('aspect_ratio')}), {tech_info.get('duration')}s, FPS {tech_info.get('fps')}, Âm thanh: {'Có' if tech_info.get('has_audio') else 'Không'}
{tech_summary}
- Lời thoại Whisper: {transcript if transcript else '(Chưa có — tự nghe trong video nếu hỗ trợ)'}

{media_note}"""

    if provider == "gemini":
        return _score_video_with_gemini(
            video_path=video_path,
            vision_images=vision_images,
            tech_info=tech_info,
            user_text=user_text,
            api_key=api_key,
            model_id=chosen_model,
            transcript=transcript,
            youtube_url=youtube_url,
            goal=goal,
            sys_prompt=sys_prompt,
        )

    base_url = (custom_base_url.strip() if provider == "custom" else preset["base_url"]).rstrip("/")
    if not base_url:
        raise ValueError("Chưa cấu hình Base URL cho nhà cung cấp API.")

    content_parts: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
    for img in vision_images[:3]:  # Strictly respect 3-image Vision limit (works on Qwen3.8 & Llama 4)
        content_parts.append({"type": "text", "text": img["label"]})
        content_parts.append({
            "type": "image_url",
            "image_url": {"url": img["data_url"]},
        })

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = "http://localhost:8765"
        headers["X-Title"] = "Meta AI Video Scorer"

    is_groq = provider == "groq"
    payload: Dict[str, Any] = {
        "model": chosen_model,
        "temperature": 0.15,
        "max_tokens": 950 if is_groq else 2200,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": content_parts},
        ],
    }
    # Disable verbose <think> tokens on Qwen3 models AND enforce clean JSON object!
    if "qwen3" in chosen_model.lower():
        payload["reasoning_effort"] = "none"
    if provider in {"groq", "openrouter"}:
        payload["response_format"] = {"type": "json_object"}

    url = f"{base_url}/chat/completions"
    with httpx.Client(timeout=120.0) as client:
        resp = None
        for attempt in range(4):
            resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 200:
                break
            # Automatic backoff on per-minute rate limits (429 OTPM/ITPM)
            if resp.status_code == 429 and attempt < 3:
                wait_s = 32.0
                retry_after = resp.headers.get("retry-after")
                if retry_after:
                    try:
                        wait_s = min(65.0, max(10.0, float(retry_after) + 2.0))
                    except Exception:
                        pass
                else:
                    m_wait = re.search(r"try again in (\d+(?:\.\d+)?)s", resp.text or "", re.IGNORECASE)
                    if m_wait:
                        wait_s = min(65.0, max(10.0, float(m_wait.group(1)) + 2.0))
                # If OTPM exceeded on expected tokens, also tighten max_tokens slightly
                if "OTPM" in (resp.text or "") and payload.get("max_tokens", 900) > 750:
                    payload["max_tokens"] = 750
                time.sleep(wait_s)
                continue
            # If payload too large (413), trim to 2 images and retry once
            if resp.status_code == 413 and attempt == 0 and len(vision_images) > 2:
                compact_parts: List[Dict[str, Any]] = [{"type": "text", "text": user_text}]
                for img in vision_images[:2]:
                    compact_parts.append({"type": "text", "text": img["label"]})
                    compact_parts.append({"type": "image_url", "image_url": {"url": img["data_url"]}})
                payload["messages"][1]["content"] = compact_parts
                continue
            # Retry once without response_format if provider rejects json_object with vision
            if resp.status_code == 400 and "response_format" in payload and attempt == 0:
                payload.pop("response_format", None)
                continue
            # GitHub Models compatibility: retry toggling 'meta/' prefix if 404 model_not_found
            if resp.status_code in {400, 404} and provider == "github_meta" and attempt == 0:
                cur_m = payload.get("model", "")
                if cur_m.startswith("meta/"):
                    payload["model"] = cur_m.replace("meta/", "", 1)
                else:
                    payload["model"] = f"meta/{cur_m}"
                continue
            break

        if resp is None or resp.status_code != 200:
            code = resp.status_code if resp is not None else 0
            detail = (resp.text[:380] if resp is not None else "No response")
            raise RuntimeError(f"API lỗi ({code}): {detail}")

        body = resp.json()
        choices = body.get("choices") or []
        if not choices:
            raise RuntimeError("API không trả về nội dung phản hồi.")
        text_out = choices[0].get("message", {}).get("content", "")
        parsed = _extract_json_block(text_out)
        return _normalize_score_result(parsed, tech_info, chosen_model, transcript, goal=goal)


CONTENT_SYSTEM_PROMPT = """Bạn là Chuyên gia Viết Content Facebook Reels & Meta Ads thực chiến tại Việt Nam (phong cách chuẩn Meta AI — tự nhiên, dễ chuyển đổi, 100% sạch chính sách quảng cáo Meta).

Quy tắc bắt buộc khi viết Content đăng Meta:
1. Sạch chính sách Meta Ads tuyệt đối: KHÔNG dùng từ cam kết quá đà ("100% khỏi", "chắc chắn tuyệt đối", "rẻ nhất thị trường"), KHÔNG miệt thị ngoại hình ("béo ú", "lùn tịt", "xấu xí"), KHÔNG spam viết HOA toàn bài hay lặp icon quá mức gây bóp reach.
2. Dòng đầu tiên (Hook) phải ngắn gọn, đánh thẳng tâm lý khách hàng trong 1–2 giây đầu lướt Newsfeed/Reels.
3. Trình bày thoáng, dễ đọc trên điện thoại (ngắt dòng rõ ràng, emoji vừa phải chuyên nghiệp).
4. Viết tự nhiên như người thật bán hàng uy tín, phù hợp đúng sản phẩm và tệp khách Việt Nam.

CHỈ TRẢ VỀ 1 OBJECT JSON HỢP LỆ DUY NHẤT (không giải thích thừa):
{
  "reels_post": "Bài đăng Facebook/Instagram Reels đầy đủ (Hook + 2-3 ý điểm nổi bật + CTA kéo comment/share + hashtag), có ngắt dòng \\n sẵn để copy đăng ngay",
  "ads_post": "Bài chạy quảng cáo Meta Ads bán hàng đầy đủ theo cấu trúc Hook -> Nỗi đau/Lợi ích -> Chi tiết sản phẩm & Ưu đãi -> CTA chốt Inbox/Comment, ngắt dòng \\n sẵn để chạy Ads ngay",
  "hook_overlays": [
    "Câu chữ ngắn 5-8 từ chèn 3 giây đầu video (kiểu gây tò mò)",
    "Câu chữ ngắn 5-8 từ chèn 3 giây đầu video (kiểu nhấn ưu đãi/giá trị)",
    "Câu chữ ngắn 5-8 từ chèn 3 giây đầu video (kiểu đánh trúng nỗi đau)"
  ],
  "pinned_comment": "Mẫu bình luận ghim đầu tiên dưới video để kích thích khách để lại cân nặng/size hoặc nhắn tin",
  "hashtags": "#hashtag1 #hashtag2 #hashtag3 #hashtag4 #hashtag5",
  "policy_check": "Nhận xét 1 câu xác nhận bài viết sạch chính sách Meta Ads & tối ưu vòng test phân phối"
}"""


def generate_meta_post_content(
    topic: str,
    title: str,
    transcript: str,
    strengths: List[str],
    price_offer: str,
    shop_cta: str,
    style: str,
    provider: str,
    api_key: str,
    model_id: str,
    custom_base_url: str = "",
) -> Dict[str, Any]:
    """Generate ready-to-post Meta Reels + Meta Ads content package using the configured AI provider."""
    if not api_key:
        raise ValueError("Chưa cấu hình API Key trong phần Cài đặt Meta AI.")

    style_map = {
        "ads_convert": "Chạy Meta Ads chốt đơn / kéo Inbox mạnh mẽ, tập trung lợi ích sản phẩm & ưu đãi",
        "reels_viral": "Đăng Facebook Reels tự nhiên lên xu hướng, kích thích bình luận, lưu và chia sẻ",
        "story_review": "Giọng chia sẻ / review chân thật như người dùng thật, không lộ mùi quảng cáo",
        "short_trend": "Ngắn gọn súc tích 3-4 dòng bắt trend, đánh nhanh vào mắt người lướt",
    }
    chosen_style = style_map.get(style, style_map["ads_convert"])
    preset = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["gemini"])
    chosen_model = _resolve_model_for_provider(provider, model_id)

    strengths_txt = "; ".join(strengths[:4]) if strengths else "(Tự khai thác theo sản phẩm)"
    user_prompt = f"""Hãy viết trọn bộ Content ĐĂNG ĐƯỢC NGAY lên Facebook Reels & Meta Ads cho video/sản phẩm sau:

- Sản phẩm / Chủ đề: {topic or title or 'Thời trang'}
- Tiêu đề video gốc: {title or '(Không có)'}
- Nội dung / Lời thoại trong video: {(transcript or '(Không có lời thoại)')[:600]}
- Điểm mạnh nổi bật từ video: {strengths_txt}
- Giá bán / Ưu đãi shop muốn nhấn: {price_offer.strip() or '(Chưa cung cấp — viết chỗ trống [GIÁ/ƯU ĐÃI] hoặc CTA nhắn tin báo giá)'}
- Kêu gọi hành động (CTA) mong muốn: {shop_cta.strip() or 'Comment hoặc Inbox để shop tư vấn chọn size chuẩn'}
- Phong cách viết ưu tiên: {chosen_style}

Trả về JSON chuẩn để người dùng bấm Copy là đăng ngay lên Facebook/Instagram Reels và lên camp Meta Ads!"""

    if provider == "gemini":
        from google import genai

        client = genai.Client(api_key=api_key)
        interaction = client.interactions.create(
            model=chosen_model,
            system_instruction=CONTENT_SYSTEM_PROMPT,
            input=user_prompt,
            generation_config={"thinking_level": "minimal"},
            store=False,
        )
        text_out = interaction.output_text or ""
        parsed = _extract_json_block(text_out)
    else:
        base_url = (custom_base_url.strip() if provider == "custom" else preset["base_url"]).rstrip("/")
        if not base_url:
            raise ValueError("Chưa cấu hình Base URL cho nhà cung cấp API.")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if provider == "openrouter":
            headers["HTTP-Referer"] = "http://localhost:8765"
            headers["X-Title"] = "Meta AI Video Scorer"

        payload: Dict[str, Any] = {
            "model": chosen_model,
            "temperature": 0.6,
            "max_tokens": 950 if provider == "groq" else 1800,
            "messages": [
                {"role": "system", "content": CONTENT_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        if "qwen3" in chosen_model.lower():
            payload["reasoning_effort"] = "none"
        if provider in {"groq", "openrouter"}:
            payload["response_format"] = {"type": "json_object"}

        with httpx.Client(timeout=60.0) as client:
            resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if resp.status_code in {400, 404} and provider == "github_meta":
                cur_m = payload.get("model", "")
                payload["model"] = cur_m.replace("meta/", "", 1) if cur_m.startswith("meta/") else f"meta/{cur_m}"
                resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if resp.status_code == 400 and "response_format" in payload:
                payload.pop("response_format", None)
                resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"API lỗi ({resp.status_code}): {resp.text[:300]}")
            text_out = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
            parsed = _extract_json_block(text_out)

    return {
        "model_used": f"{provider.upper()} · {chosen_model}",
        "reels_post": parsed.get("reels_post") or "",
        "ads_post": parsed.get("ads_post") or "",
        "hook_overlays": parsed.get("hook_overlays") or [],
        "pinned_comment": parsed.get("pinned_comment") or "",
        "hashtags": parsed.get("hashtags") or "",
        "policy_check": parsed.get("policy_check") or "Đã kiểm tra sạch từ cấm chính sách Meta Ads.",
    }
