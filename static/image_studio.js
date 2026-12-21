/* ================= CANVA + AI IMAGE STUDIO ================= */
const imgStudio = {
  baseImage: null,
  originalFile: null,
  aspectRatio: 'original',
  rotation: 0,
  flipH: false,
  showOriginal: false,
  adj: { brightness: 100, contrast: 100, saturate: 100, warmth: 0, sharpness: 0, vignette: 0 },
  layers: [],
  selectedLayerId: null,
  history: [],
  dragging: false,
  dragOffsetX: 0,
  dragOffsetY: 0,
  recognition: null,
  isRecording: false,
};

const IMG_PRESETS = {
  original: { brightness: 100, contrast: 100, saturate: 100, warmth: 0, sharpness: 0, vignette: 0 },
  studio:   { brightness: 112, contrast: 114, saturate: 108, warmth: 4, sharpness: 45, vignette: 10 },
  korean:   { brightness: 110, contrast: 96,  saturate: 92,  warmth: -10, sharpness: 25, vignette: 8 },
  winter:   { brightness: 108, contrast: 112, saturate: 112, warmth: 18, sharpness: 35, vignette: 20 },
  vibrant:  { brightness: 110, contrast: 118, saturate: 132, warmth: 8, sharpness: 40, vignette: 12 },
  luxury:   { brightness: 96,  contrast: 124, saturate: 88,  warmth: 6, sharpness: 45, vignette: 35 },
  bw:       { brightness: 105, contrast: 122, saturate: 0,   warmth: 0, sharpness: 35, vignette: 25 },
};

function switchImgMode(mode) {
  document.getElementById('imgModeBtnAI')?.classList.toggle('active', mode === 'ai');
  document.getElementById('imgModeBtnManual')?.classList.toggle('active', mode === 'manual');
  document.getElementById('imgPanelAI')?.classList.toggle('active', mode === 'ai');
  document.getElementById('imgPanelManual')?.classList.toggle('active', mode === 'manual');
}

function imgStudioPushHistory() {
  const snap = {
    aspectRatio: imgStudio.aspectRatio,
    rotation: imgStudio.rotation,
    flipH: imgStudio.flipH,
    adj: { ...imgStudio.adj },
    layers: imgStudio.layers.map(l => ({ ...l })),
  };
  imgStudio.history.push(snap);
  if (imgStudio.history.length > 25) imgStudio.history.shift();
}

function imgStudioUndo() {
  if (!imgStudio.history.length) return showToast('Không còn bước nào để hoàn tác.');
  const prev = imgStudio.history.pop();
  imgStudio.aspectRatio = prev.aspectRatio;
  imgStudio.rotation = prev.rotation;
  imgStudio.flipH = prev.flipH;
  imgStudio.adj = { ...prev.adj };
  imgStudio.layers = prev.layers.map(l => ({ ...l }));
  imgStudio.selectedLayerId = null;
  document.getElementById('imgAspectRatio').value = prev.aspectRatio;
  imgStudioSyncSlidersUI();
  imgStudioSyncInspector();
  imgStudioRender();
  showToast('↩️ Đã hoàn tác.');
}

function imgStudioResetAll() {
  if (!imgStudio.baseImage) return;
  imgStudioPushHistory();
  imgStudio.aspectRatio = 'original';
  imgStudio.rotation = 0;
  imgStudio.flipH = false;
  imgStudio.adj = { ...IMG_PRESETS.original };
  imgStudio.layers = [];
  imgStudio.selectedLayerId = null;
  document.getElementById('imgAspectRatio').value = 'original';
  document.getElementById('aiImagePlanBox').classList.add('hidden');
  imgStudioSyncSlidersUI();
  imgStudioSyncInspector();
  imgStudioRender();
  showToast('♻️ Đã đặt lại ảnh gốc.');
}

function imgStudioSyncSlidersUI() {
  const a = imgStudio.adj;
  document.getElementById('slBright').value = a.brightness;
  document.getElementById('valBright').textContent = `${a.brightness}%`;
  document.getElementById('slContrast').value = a.contrast;
  document.getElementById('valContrast').textContent = `${a.contrast}%`;
  document.getElementById('slSaturate').value = a.saturate;
  document.getElementById('valSaturate').textContent = `${a.saturate}%`;
  document.getElementById('slWarmth').value = a.warmth;
  document.getElementById('valWarmth').textContent = a.warmth > 0 ? `+${a.warmth}` : `${a.warmth}`;
  document.getElementById('slSharp').value = a.sharpness;
  document.getElementById('valSharp').textContent = `${a.sharpness}`;
  document.getElementById('slVignette').value = a.vignette;
  document.getElementById('valVignette').textContent = `${a.vignette}`;
}

function imgStudioSliderChange() {
  imgStudio.adj.brightness = parseInt(document.getElementById('slBright').value, 10);
  imgStudio.adj.contrast = parseInt(document.getElementById('slContrast').value, 10);
  imgStudio.adj.saturate = parseInt(document.getElementById('slSaturate').value, 10);
  imgStudio.adj.warmth = parseInt(document.getElementById('slWarmth').value, 10);
  imgStudio.adj.sharpness = parseInt(document.getElementById('slSharp').value, 10);
  imgStudio.adj.vignette = parseInt(document.getElementById('slVignette').value, 10);
  imgStudioSyncSlidersUI();
  imgStudioRender();
}

function imgStudioApplyPreset(name) {
  if (!imgStudio.baseImage) return showToast('⚠️ Hãy chọn ảnh trước!');
  const p = IMG_PRESETS[name];
  if (!p) return;
  imgStudioPushHistory();
  imgStudio.adj = { ...p };
  imgStudioSyncSlidersUI();
  imgStudioRender();
}

function imgStudioSetAspect(ar) {
  if (!imgStudio.baseImage) return;
  imgStudioPushHistory();
  imgStudio.aspectRatio = ar;
  imgStudioRender();
}

function imgStudioRotate() {
  if (!imgStudio.baseImage) return;
  imgStudioPushHistory();
  imgStudio.rotation = (imgStudio.rotation + 90) % 360;
  imgStudioRender();
}

function imgStudioFlipH() {
  if (!imgStudio.baseImage) return;
  imgStudioPushHistory();
  imgStudio.flipH = !imgStudio.flipH;
  imgStudioRender();
}

function imgStudioShowOriginal(flag) {
  if (!imgStudio.baseImage) return;
  imgStudio.showOriginal = flag;
  imgStudioRender();
}

function imgStudioLoadImageBlob(file) {
  imgStudio.originalFile = file;
  const reader = new FileReader();
  reader.onload = e => {
    const img = new Image();
    img.onload = () => {
      imgStudio.baseImage = img;
      imgStudio.aspectRatio = 'original';
      imgStudio.rotation = 0;
      imgStudio.flipH = false;
      imgStudio.adj = { ...IMG_PRESETS.original };
      imgStudio.layers = [];
      imgStudio.selectedLayerId = null;
      imgStudio.history = [];
      document.getElementById('imgAspectRatio').value = 'original';
      document.getElementById('imgEmptyHint').classList.add('hidden');
      document.getElementById('imgStudioCanvas').classList.remove('hidden');
      document.getElementById('imgDropZone').classList.add('has-image');
      document.getElementById('aiImagePlanBox').classList.add('hidden');
      imgStudioSyncSlidersUI();
      imgStudioSyncInspector();
      imgStudioRender();
      showToast('✅ Đã nạp ảnh vào Studio! Bạn có thể chỉnh thủ công hoặc nói/nhập yêu cầu AI.');
    };
    img.src = e.target.result;
  };
  reader.readAsDataURL(file);
}

function imgStudioLoadFile(input) {
  const file = input.files?.[0];
  input.value = '';
  if (file) imgStudioLoadImageBlob(file);
}

function _computeCanvasDimensions() {
  const img = imgStudio.baseImage;
  const rotated = imgStudio.rotation % 180 !== 0;
  const srcW = rotated ? img.height : img.width;
  const srcH = rotated ? img.width : img.height;
  const maxDim = 1080;

  let targetRatio = srcW / srcH;
  if (imgStudio.aspectRatio === '1:1') targetRatio = 1;
  else if (imgStudio.aspectRatio === '4:5') targetRatio = 4 / 5;
  else if (imgStudio.aspectRatio === '9:16') targetRatio = 9 / 16;
  else if (imgStudio.aspectRatio === '16:9') targetRatio = 16 / 9;

  let cw, ch;
  if (targetRatio >= 1) {
    cw = maxDim;
    ch = Math.round(maxDim / targetRatio);
  } else {
    ch = maxDim;
    cw = Math.round(maxDim * targetRatio);
  }
  return { cw, ch, srcW, srcH };
}

function _applySharpen(ctx, w, h, amount) {
  if (amount <= 0) return;
  // Light unsharp-style 3x3 convolution kernel blended by strength
  const strength = (amount / 100) * 0.55;
  const imgData = ctx.getImageData(0, 0, w, h);
  const src = imgData.data;
  const out = new Uint8ClampedArray(src);
  const w4 = w * 4;
  for (let y = 1; y < h - 1; y++) {
    for (let x = 1; x < w - 1; x++) {
      const i = y * w4 + x * 4;
      for (let c = 0; c < 3; c++) {
        const center = src[i + c];
        const neighbors = (src[i - 4 + c] + src[i + 4 + c] + src[i - w4 + c] + src[i + w4 + c]) * 0.25;
        out[i + c] = Math.max(0, Math.min(255, center + (center - neighbors) * strength * 2.2));
      }
    }
  }
  imgData.data.set(out);
  ctx.putImageData(imgData, 0, 0);
}

function imgStudioRender(forExport = false) {
  const canvas = document.getElementById('imgStudioCanvas');
  if (!canvas || !imgStudio.baseImage) return;
  const { cw, ch, srcW, srcH } = _computeCanvasDimensions();
  canvas.width = cw;
  canvas.height = ch;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  ctx.clearRect(0, 0, cw, ch);

  // 1. Draw base image with cover crop + rotation + flip + CSS filters
  ctx.save();
  if (!imgStudio.showOriginal) {
    const a = imgStudio.adj;
    ctx.filter = `brightness(${a.brightness}%) contrast(${a.contrast}%) saturate(${a.saturate}%)`;
  }
  const scale = Math.max(cw / srcW, ch / srcH);
  const drawW = imgStudio.baseImage.width * scale;
  const drawH = imgStudio.baseImage.height * scale;

  ctx.translate(cw / 2, ch / 2);
  if (imgStudio.flipH) ctx.scale(-1, 1);
  ctx.rotate((imgStudio.rotation * Math.PI) / 180);
  ctx.drawImage(imgStudio.baseImage, -drawW / 2, -drawH / 2, drawW, drawH);
  ctx.restore();

  if (!imgStudio.showOriginal) {
    // 2. Warmth / Cool color grading overlay
    const wVal = imgStudio.adj.warmth;
    if (wVal !== 0) {
      ctx.save();
      ctx.globalCompositeOperation = 'soft-light';
      ctx.fillStyle = wVal > 0
        ? `rgba(255, 165, 60, ${Math.min(0.45, (wVal / 40) * 0.38)})`
        : `rgba(70, 160, 255, ${Math.min(0.45, (Math.abs(wVal) / 40) * 0.38)})`;
      ctx.fillRect(0, 0, cw, ch);
      ctx.restore();
    }

    // 3. Sharpening
    if (imgStudio.adj.sharpness > 5) {
      _applySharpen(ctx, cw, ch, imgStudio.adj.sharpness);
    }

    // 4. Vignette (focus on center subject)
    if (imgStudio.adj.vignette > 0) {
      ctx.save();
      const grad = ctx.createRadialGradient(cw / 2, ch / 2, Math.min(cw, ch) * 0.28, cw / 2, ch / 2, Math.max(cw, ch) * 0.72);
      grad.addColorStop(0, 'rgba(0,0,0,0)');
      grad.addColorStop(1, `rgba(0,0,0,${(imgStudio.adj.vignette / 100) * 0.95})`);
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, cw, ch);
      ctx.restore();
    }

    // 5. Render Canva layers (Text, Sale Badges, Logo)
    for (const ly of imgStudio.layers) {
      const lx = (ly.x_pct / 100) * cw;
      const lyY = (ly.y_pct / 100) * ch;
      ctx.save();
      ctx.translate(lx, lyY);
      ctx.rotate(((ly.rotation || 0) * Math.PI) / 180);

      if (ly.kind === 'logo' && ly.imgEl) {
        const lw = ly.logoWidth || 140;
        const lh = lw * (ly.imgEl.height / ly.imgEl.width);
        ctx.globalAlpha = (ly.opacity ?? 100) / 100;
        ctx.drawImage(ly.imgEl, -lw / 2, -lh / 2, lw, lh);
        ly._box = { w: lw, h: lh };
      } else {
        const fSize = Math.round((ly.font_size || 38) * (cw / 900));
        ctx.font = `${ly.bold !== false ? '800' : '600'} ${fSize}px 'Segoe UI', system-ui, sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        const metrics = ctx.measureText(ly.text || '');
        const padX = ly.kind === 'badge' ? fSize * 0.65 : fSize * 0.35;
        const padY = ly.kind === 'badge' ? fSize * 0.38 : fSize * 0.22;
        const bw = metrics.width + padX * 2;
        const bh = fSize + padY * 2;
        ly._box = { w: bw, h: bh };

        if (ly.bg_color && ly.bg_color !== 'transparent') {
          ctx.fillStyle = ly.bg_color;
          const r = ly.kind === 'badge' ? Math.min(22, bh / 2) : 10;
          ctx.beginPath();
          ctx.roundRect(-bw / 2, -bh / 2, bw, bh, r);
          ctx.fill();
        } else {
          // Subtle drop shadow for legibility when background is transparent
          ctx.shadowColor = 'rgba(0,0,0,0.75)';
          ctx.shadowBlur = 10;
          ctx.shadowOffsetY = 3;
        }
        ctx.fillStyle = ly.color || '#FFFFFF';
        ctx.fillText(ly.text || '', 0, 1);
      }

      // Draw selection dashed frame (only in editor, never in downloaded image!)
      if (!forExport && ly.id === imgStudio.selectedLayerId && ly._box) {
        ctx.shadowColor = 'transparent';
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 2.5;
        ctx.setLineDash([6, 4]);
        ctx.strokeRect(-ly._box.w / 2 - 5, -ly._box.h / 2 - 5, ly._box.w + 10, ly._box.h + 10);
      }
      ctx.restore();
    }
  }
}

function imgStudioAddText(defaultText = 'TIÊU ĐỀ NỔI BẬT') {
  if (!imgStudio.baseImage) return showToast('⚠️ Hãy chọn ảnh trước!');
  imgStudioPushHistory();
  const id = `ly_${Date.now()}_${Math.random().toString(36).slice(2, 5)}`;
  imgStudio.layers.push({
    id,
    kind: 'text',
    text: defaultText,
    x_pct: 50,
    y_pct: 16,
    font_size: 44,
    color: '#FFFFFF',
    bg_color: '#0F172A',
    bold: true,
    rotation: 0,
  });
  imgStudio.selectedLayerId = id;
  switchImgMode('manual');
  imgStudioSyncInspector();
  imgStudioRender();
}

function imgStudioAddBadge(text, bg, color) {
  if (!imgStudio.baseImage) return showToast('⚠️ Hãy chọn ảnh trước!');
  imgStudioPushHistory();
  const id = `ly_${Date.now()}_${Math.random().toString(36).slice(2, 5)}`;
  imgStudio.layers.push({
    id,
    kind: 'badge',
    text,
    x_pct: 76,
    y_pct: 15,
    font_size: 28,
    color,
    bg_color: bg,
    bold: true,
    rotation: -4,
  });
  imgStudio.selectedLayerId = id;
  switchImgMode('manual');
  imgStudioSyncInspector();
  imgStudioRender();
}

function imgStudioAddLogo(input) {
  const file = input.files?.[0];
  input.value = '';
  if (!file || !imgStudio.baseImage) return;
  const reader = new FileReader();
  reader.onload = e => {
    const img = new Image();
    img.onload = () => {
      imgStudioPushHistory();
      const id = `ly_${Date.now()}`;
      imgStudio.layers.push({
        id,
        kind: 'logo',
        imgEl: img,
        x_pct: 16,
        y_pct: 14,
        logoWidth: 150,
        opacity: 95,
        rotation: 0,
      });
      imgStudio.selectedLayerId = id;
      imgStudioSyncInspector();
      imgStudioRender();
    };
    img.src = e.target.result;
  };
  reader.readAsDataURL(file);
}

function imgStudioSyncInspector() {
  const box = document.getElementById('layerInspector');
  const ly = imgStudio.layers.find(l => l.id === imgStudio.selectedLayerId);
  if (!ly) {
    box.classList.add('hidden');
    return;
  }
  box.classList.remove('hidden');
  const isLogo = ly.kind === 'logo';
  document.getElementById('layerTextControls').classList.toggle('hidden', isLogo);
  document.getElementById('layerLogoControls').classList.toggle('hidden', !isLogo);

  if (isLogo) {
    document.getElementById('lyLogoScale').value = ly.logoWidth || 150;
    document.getElementById('lyLogoScaleVal').textContent = ly.logoWidth || 150;
    document.getElementById('lyLogoOpacity').value = ly.opacity ?? 100;
    document.getElementById('lyLogoOpacityVal').textContent = ly.opacity ?? 100;
  } else {
    document.getElementById('lyText').value = ly.text || '';
    document.getElementById('lySize').value = ly.font_size || 38;
    document.getElementById('lySizeVal').textContent = ly.font_size || 38;
    document.getElementById('lyRot').value = ly.rotation || 0;
    document.getElementById('lyRotVal').textContent = ly.rotation || 0;
    document.getElementById('lyColor').value = ly.color || '#ffffff';
    const isTrans = !ly.bg_color || ly.bg_color === 'transparent';
    document.getElementById('lyTransparentBg').checked = isTrans;
    if (!isTrans) document.getElementById('lyBg').value = ly.bg_color;
  }
}

function imgStudioUpdateSelectedLayer() {
  const ly = imgStudio.layers.find(l => l.id === imgStudio.selectedLayerId);
  if (!ly) return;
  if (ly.kind === 'logo') {
    ly.logoWidth = parseInt(document.getElementById('lyLogoScale').value, 10);
    ly.opacity = parseInt(document.getElementById('lyLogoOpacity').value, 10);
    document.getElementById('lyLogoScaleVal').textContent = ly.logoWidth;
    document.getElementById('lyLogoOpacityVal').textContent = ly.opacity;
  } else {
    ly.text = document.getElementById('lyText').value;
    ly.font_size = parseInt(document.getElementById('lySize').value, 10);
    ly.rotation = parseInt(document.getElementById('lyRot').value, 10);
    ly.color = document.getElementById('lyColor').value;
    const isTrans = document.getElementById('lyTransparentBg').checked;
    ly.bg_color = isTrans ? 'transparent' : document.getElementById('lyBg').value;
    document.getElementById('lySizeVal').textContent = ly.font_size;
    document.getElementById('lyRotVal').textContent = ly.rotation;
  }
  imgStudioRender();
}

function imgStudioDeleteSelectedLayer() {
  if (!imgStudio.selectedLayerId) return;
  imgStudioPushHistory();
  imgStudio.layers = imgStudio.layers.filter(l => l.id !== imgStudio.selectedLayerId);
  imgStudio.selectedLayerId = null;
  imgStudioSyncInspector();
  imgStudioRender();
}

function imgStudioDownload(fmt = 'png') {
  if (!imgStudio.baseImage) return showToast('⚠️ Chưa có ảnh để tải về!');
  imgStudioRender(true);
  const canvas = document.getElementById('imgStudioCanvas');
  const mime = fmt === 'jpeg' ? 'image/jpeg' : 'image/png';
  const ext = fmt === 'jpeg' ? 'jpg' : 'png';
  const url = canvas.toDataURL(mime, 0.94);
  const a = document.createElement('a');
  a.href = url;
  a.download = `sep-hai-edited-${Date.now()}.${ext}`;
  a.click();
  imgStudioRender(false);
  showToast(`⬇️ Đã tải ảnh .${ext.toUpperCase()} sắc nét về máy!`);
}

/* ================= VOICE INPUT & AI EDIT BY REQUEST ================= */
function imgStudioQuickPrompt(text) {
  document.getElementById('imgAiPrompt').value = text;
}

function imgStudioToggleVoice() {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const statusEl = document.getElementById('imgVoiceStatus');
  const btn = document.getElementById('btnImgVoice');
  if (!SpeechRec) {
    showToast('⚠️ Trình duyệt này chưa hỗ trợ Micro — hãy dùng Chrome/Edge hoặc gõ yêu cầu.');
    return;
  }
  if (imgStudio.isRecording && imgStudio.recognition) {
    imgStudio.recognition.stop();
    return;
  }
  const rec = new SpeechRec();
  rec.lang = 'vi-VN';
  rec.interimResults = true;
  rec.continuous = false;
  imgStudio.recognition = rec;
  imgStudio.isRecording = true;
  btn.classList.add('voice-recording');
  btn.textContent = '⏹️ Đang nghe... (Bấm để dừng)';
  statusEl.textContent = '🎙️ Hãy nói yêu cầu chỉnh ảnh bằng tiếng Việt...';

  rec.onresult = event => {
    let transcript = '';
    for (let i = 0; i < event.results.length; i++) {
      transcript += event.results[i][0].transcript;
    }
    document.getElementById('imgAiPrompt').value = transcript.trim();
  };
  rec.onerror = e => {
    statusEl.textContent = `❌ Lỗi micro (${e.error}) — kiểm tra quyền micro của trình duyệt.`;
  };
  rec.onend = () => {
    imgStudio.isRecording = false;
    btn.classList.remove('voice-recording');
    btn.textContent = '🎤 Bấm để Nói yêu cầu (Tiếng Việt)';
    if (document.getElementById('imgAiPrompt').value.trim()) {
      statusEl.textContent = '✅ Đã nhận giọng nói! Bấm "🚀 AI Phân tích & Tự chỉnh ảnh" để thực hiện.';
    } else {
      statusEl.textContent = '';
    }
  };
  rec.start();
}

async function imgStudioRunAI() {
  if (!imgStudio.baseImage || !imgStudio.originalFile) {
    return showToast('⚠️ Hãy chọn hoặc kéo thả ảnh cần chỉnh vào khung bên trái trước!');
  }
  const instruction = document.getElementById('imgAiPrompt').value.trim();
  if (!instruction) {
    return showToast('⚠️ Hãy nói hoặc gõ yêu cầu chỉnh ảnh cho AI!');
  }

  const btn = document.getElementById('btnImgAiRun');
  btn.disabled = true;
  btn.textContent = '🧠 AI đang phân tích ảnh & chỉnh sửa...';

  try {
    const fd = new FormData();
    fd.append('file', imgStudio.originalFile);
    fd.append('instruction', instruction);
    fd.append('use_generative', document.getElementById('imgUseGenerative')?.checked ? 'true' : 'false');

    const res = await fetch('/api/image/ai-edit', { method: 'POST', body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'AI chỉnh ảnh thất bại');

    imgStudioPushHistory();

    // If paid generative edit returned a brand-new pixel image, swap base image
    if (data.generated_image_data_url) {
      await new Promise(resolve => {
        const newIm = new Image();
        newIm.onload = () => { imgStudio.baseImage = newIm; resolve(); };
        newIm.onerror = resolve;
        newIm.src = data.generated_image_data_url;
      });
    }

    if (data.aspect_ratio && data.aspect_ratio !== 'original') {
      imgStudio.aspectRatio = data.aspect_ratio;
      document.getElementById('imgAspectRatio').value = data.aspect_ratio;
    }
    if (data.adjustments) {
      imgStudio.adj = { ...imgStudio.adj, ...data.adjustments };
      imgStudioSyncSlidersUI();
    }
    if (Array.isArray(data.layers) && data.layers.length > 0) {
      // Keep any user logo layers, replace/add AI text & badge layers
      const keptLogos = imgStudio.layers.filter(l => l.kind === 'logo');
      const aiLayers = data.layers.map((l, idx) => ({
        ...l,
        id: `ai_${Date.now()}_${idx}`,
      }));
      imgStudio.layers = [...keptLogos, ...aiLayers];
      imgStudio.selectedLayerId = aiLayers[0]?.id || null;
      imgStudioSyncInspector();
    }

    // Show AI Analysis panel
    const planBox = document.getElementById('aiImagePlanBox');
    planBox.classList.remove('hidden');
    document.getElementById('aiImagePresetBadge').textContent = `${data.preset_name || 'AI'} · ${data.model_used || ''}`;
    document.getElementById('aiImageAnalysisText').textContent = data.analysis || '';
    document.getElementById('aiImageActionsList').innerHTML = (data.actions_taken || [])
      .map(a => `<li>${esc(a)}</li>`)
      .join('');
    document.getElementById('aiImageGenNote').textContent = data.generative_note || '';

    imgStudioRender();
    showToast('✨ AI đã phân tích và chỉnh ảnh xong! Bạn có thể kéo sửa thêm hoặc tải về.');
  } catch (err) {
    showToast(`❌ ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '🚀 AI Phân tích & Tự chỉnh ảnh';
  }
}

/* ================= CANVAS POINTER DRAG & DROP ================= */
window.addEventListener('DOMContentLoaded', () => {
  const dropZone = document.getElementById('imgDropZone');
  if (dropZone) {
    ['dragenter', 'dragover'].forEach(ev =>
      dropZone.addEventListener(ev, e => { e.preventDefault(); dropZone.style.borderColor = '#3b82f6'; })
    );
    ['dragleave', 'drop'].forEach(ev =>
      dropZone.addEventListener(ev, e => { e.preventDefault(); dropZone.style.borderColor = ''; })
    );
    dropZone.addEventListener('drop', e => {
      const f = e.dataTransfer?.files?.[0];
      if (f && f.type.startsWith('image/')) imgStudioLoadImageBlob(f);
    });
  }

  const canvas = document.getElementById('imgStudioCanvas');
  if (!canvas) return;

  function getCanvasCoords(evt) {
    const rect = canvas.getBoundingClientRect();
    const clientX = evt.touches ? evt.touches[0].clientX : evt.clientX;
    const clientY = evt.touches ? evt.touches[0].clientY : evt.clientY;
    return {
      x: ((clientX - rect.left) / rect.width) * canvas.width,
      y: ((clientY - rect.top) / rect.height) * canvas.height,
    };
  }

  function onPointerDown(evt) {
    if (!imgStudio.baseImage) return;
    const { x, y } = getCanvasCoords(evt);
    // Hit test from top layer down
    let hit = null;
    for (let i = imgStudio.layers.length - 1; i >= 0; i--) {
      const ly = imgStudio.layers[i];
      const lx = (ly.x_pct / 100) * canvas.width;
      const lyY = (ly.y_pct / 100) * canvas.height;
      const bw = (ly._box?.w || 120) + 18;
      const bh = (ly._box?.h || 50) + 18;
      if (Math.abs(x - lx) <= bw / 2 && Math.abs(y - lyY) <= bh / 2) {
        hit = ly;
        break;
      }
    }
    if (hit) {
      evt.preventDefault();
      imgStudio.selectedLayerId = hit.id;
      imgStudio.dragging = true;
      imgStudio.dragOffsetX = x - (hit.x_pct / 100) * canvas.width;
      imgStudio.dragOffsetY = y - (hit.y_pct / 100) * canvas.height;
      switchImgMode('manual');
      imgStudioSyncInspector();
      imgStudioRender();
    } else {
      imgStudio.selectedLayerId = null;
      imgStudioSyncInspector();
      imgStudioRender();
    }
  }

  function onPointerMove(evt) {
    if (!imgStudio.dragging || !imgStudio.selectedLayerId) return;
    evt.preventDefault();
    const ly = imgStudio.layers.find(l => l.id === imgStudio.selectedLayerId);
    if (!ly) return;
    const { x, y } = getCanvasCoords(evt);
    ly.x_pct = Math.max(4, Math.min(96, ((x - imgStudio.dragOffsetX) / canvas.width) * 100));
    ly.y_pct = Math.max(4, Math.min(96, ((y - imgStudio.dragOffsetY) / canvas.height) * 100));
    imgStudioRender();
  }

  function onPointerUp() {
    imgStudio.dragging = false;
  }

  canvas.addEventListener('mousedown', onPointerDown);
  window.addEventListener('mousemove', onPointerMove);
  window.addEventListener('mouseup', onPointerUp);
  canvas.addEventListener('touchstart', onPointerDown, { passive: false });
  window.addEventListener('touchmove', onPointerMove, { passive: false });
  window.addEventListener('touchend', onPointerUp);
});
