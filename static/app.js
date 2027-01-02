let currentJobId = null;
let pollTimer = null;
let currentResults = [];
let currentFilter = 'ALL';
let currentJobMeta = null;
let settingsCache = null;
let selectedUploadFile = null;
let currentUser = null;
let adminPollTimer = null;
let currentTrendCategory = 'all';
let trendCacheByCat = {};
let trendAutoTimer = null;
let currentKwCategory = 'all';
let currentKwIntent = 'ALL';
let kwCacheByCat = {};

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.add('hidden'), 3200);
}

function switchTab(tabName) {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === tabName));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === `tab-${tabName}`));
  if (tabName === 'trends') {
    loadFashionTrends(currentTrendCategory, false);
  } else if (tabName === 'keywords') {
    loadTiktokKeywords(currentKwCategory, false);
  }
}

function quickRun(keyword) {
  document.getElementById('searchQuery').value = keyword;
  startSearchJob();
}

async function loadSettings() {
  try {
    const res = await fetch('/api/settings');
    const data = await res.json();
    settingsCache = data;
    const statusBtn = document.getElementById('apiStatusBtn');
    const statusText = document.getElementById('apiStatusText');
    const banner = document.getElementById('noKeyBanner');

    if (statusBtn && statusText) {
      if (data.has_api_key) {
        statusBtn.className = 'status-pill status-ok';
        statusText.textContent = 'Hệ thống đã sẵn sàng';
      } else {
        statusBtn.className = 'status-pill status-warn';
        statusText.textContent = currentUser?.role === 'admin' ? 'Chưa có API Key' : 'Chờ Admin cấu hình';
      }
    }
    if (banner) {
      banner.classList.toggle('hidden', data.has_api_key || currentUser?.role !== 'admin');
    }

    document.getElementById('cfgProvider').value = data.provider || 'groq';
    document.getElementById('cfgModelId').value = data.model_id || '';
    document.getElementById('cfgCustomBaseUrl').value = data.custom_base_url || '';
    document.getElementById('cfgEnableWhisper').checked = data.enable_whisper !== false;
    document.getElementById('cfgKeyHint').textContent = data.has_api_key
      ? `(Đang lưu: ${data.api_key_masked} — để trống nếu giữ nguyên)`
      : '(Chưa nhập)';
    const th = document.getElementById('cfgTavilyHint');
    if (th) th.textContent = data.has_tavily_key ? `(Đã lưu: ${data.tavily_key_masked})` : '(Chưa nhập)';
    const sh = document.getElementById('cfgSerperHint');
    if (sh) sh.textContent = data.has_serper_key ? `(Đã lưu: ${data.serper_key_masked})` : '(Chưa nhập)';
    onProviderChange(false);
  } catch (e) {
    console.error(e);
  }
}

function onProviderChange(updateModelDefault = true) {
  const prov = document.getElementById('cfgProvider').value;
  document.getElementById('customBaseUrlWrap').classList.toggle('hidden', prov !== 'custom');
  document.getElementById('guideGithubMeta')?.classList.toggle('hidden', prov !== 'github_meta');
  document.getElementById('guideNvidiaMeta')?.classList.toggle('hidden', prov !== 'nvidia_meta');
  document.getElementById('guideGemini')?.classList.toggle('hidden', prov !== 'gemini');
  document.getElementById('guideGroq')?.classList.toggle('hidden', ['github_meta', 'nvidia_meta', 'gemini'].includes(prov));
  if (updateModelDefault && settingsCache?.presets?.[prov]) {
    document.getElementById('cfgModelId').value = settingsCache.presets[prov].default_model || '';
  }
  const savedMap = settingsCache?.saved_providers || {};
  const masked = savedMap[prov];
  document.getElementById('cfgKeyHint').textContent = masked
    ? `(Đã lưu sẵn key: ${masked} — để trống nếu giữ nguyên)`
    : '(Chưa nhập key cho nhà cung cấp này)';
}

function openSettingsModal() {
  document.getElementById('cfgApiKey').value = '';
  const tk = document.getElementById('cfgTavilyKey'); if (tk) tk.value = '';
  const sk = document.getElementById('cfgSerperKey'); if (sk) sk.value = '';
  loadSettings();
  document.getElementById('settingsModal').classList.remove('hidden');
}

function closeSettingsModal() {
  document.getElementById('settingsModal').classList.add('hidden');
}

async function saveSettings() {
  const payload = {
    provider: document.getElementById('cfgProvider').value,
    api_key: document.getElementById('cfgApiKey').value.trim(),
    model_id: document.getElementById('cfgModelId').value.trim(),
    custom_base_url: document.getElementById('cfgCustomBaseUrl').value.trim(),
    enable_whisper: document.getElementById('cfgEnableWhisper').checked,
    tavily_api_key: (document.getElementById('cfgTavilyKey')?.value || '').trim(),
    serper_api_key: (document.getElementById('cfgSerperKey')?.value || '').trim(),
  };
  const res = await fetch('/api/settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    await loadSettings();
    closeSettingsModal();
    showToast('✅ Đã lưu cài đặt Meta AI!');
  } else {
    showToast('❌ Không lưu được cài đặt.');
  }
}

function handleFileSelect(input) {
  if (input.files && input.files[0]) {
    selectedUploadFile = input.files[0];
    document.getElementById('uploadFileName').textContent = `Đã chọn: ${selectedUploadFile.name} (${(selectedUploadFile.size / 1024 / 1024).toFixed(1)} MB)`;
  }
}

// Drag & drop support + Auth Bootstrap
window.addEventListener('DOMContentLoaded', () => {
  checkAuthSession();
  const dz = document.getElementById('uploadZone');
  if (dz) {
    ['dragenter', 'dragover'].forEach(evt =>
      dz.addEventListener(evt, e => { e.preventDefault(); dz.classList.add('dragover'); })
    );
    ['dragleave', 'drop'].forEach(evt =>
      dz.addEventListener(evt, e => { e.preventDefault(); dz.classList.remove('dragover'); })
    );
    dz.addEventListener('drop', e => {
      const f = e.dataTransfer?.files?.[0];
      if (f) {
        selectedUploadFile = f;
        document.getElementById('uploadFileName').textContent = `Đã chọn: ${f.name} (${(f.size / 1024 / 1024).toFixed(1)} MB)`;
      }
    });
  }
});

function onHuntModeChange() {
  const isHunt = document.getElementById('searchHuntMode')?.value === 'true';
  const wrap = document.getElementById('maxScanWrap');
  const lbl = document.getElementById('searchCountLabel');
  if (wrap) wrap.classList.toggle('hidden', !isHunt);
  if (lbl) lbl.textContent = isHunt ? 'Mục tiêu video ĐẠT CHUẨN' : 'Số lượng video muốn chấm';
}

async function startSearchJob() {
  const query = document.getElementById('searchQuery').value.trim();
  if (!query) {
    showToast('⚠️ Hãy nhập chủ đề cần tìm (VD: quần áo mùa đông)');
    document.getElementById('searchQuery').focus();
    return;
  }
  const huntUntilPass = document.getElementById('searchHuntMode').value === 'true';
  const payload = {
    query,
    source: document.getElementById('searchSource').value,
    count: parseInt(document.getElementById('searchCount').value, 10),
    max_duration: parseInt(document.getElementById('searchMaxDur').value, 10),
    trending_only: document.getElementById('searchTrending').value === 'true',
    min_views: parseInt(document.getElementById('searchMinViews').value, 10) || 0,
    hunt_until_pass: huntUntilPass,
    max_scan: parseInt(document.getElementById('searchMaxScan').value, 10) || 15,
    skip_seen: document.getElementById('searchSkipSeen')?.value !== 'false',
    goal: document.getElementById('searchGoal').value,
    direct_urls: [],
  };
  const label = huntUntilPass
    ? `🎯 Đang săn bằng được ${payload.count} video ĐẠT CHUẨN: "${query}"`
    : `Đang tìm & chấm video: "${query}"`;
  await launchSearchApi(payload, label, huntUntilPass);
}

async function startLinksJob() {
  const raw = document.getElementById('directLinksInput').value.trim();
  const urls = raw.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  if (!urls.length) {
    showToast('⚠️ Hãy dán ít nhất 1 đường link video.');
    return;
  }
  const payload = {
    query: document.getElementById('linksTopic').value.trim(),
    source: 'direct',
    count: urls.length,
    max_duration: 300,
    hunt_until_pass: false,
    goal: document.getElementById('linksGoal').value,
    direct_urls: urls,
  };
  await launchSearchApi(payload, `Đang tải & chấm ${urls.length} link video`, false);
}

async function launchSearchApi(payload, titleLabel, defaultOnlyPass = false) {
  setBusy(true);
  try {
    const res = await fetch('/api/jobs/search', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Lỗi khởi tạo tác vụ');
    beginPolling(data.job_id, titleLabel, defaultOnlyPass);
  } catch (err) {
    setBusy(false);
    showToast(`❌ ${err.message}`);
  }
}

async function startUploadJob() {
  if (!selectedUploadFile) {
    showToast('⚠️ Hãy chọn file video từ máy tính trước.');
    return;
  }
  setBusy(true);
  const fd = new FormData();
  fd.append('file', selectedUploadFile);
  fd.append('query', document.getElementById('uploadTopic').value.trim());
  fd.append('goal', document.getElementById('uploadGoal').value);
  fd.append('custom_caption', document.getElementById('uploadCaption').value.trim());

  try {
    const res = await fetch('/api/jobs/upload', { method: 'POST', body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Lỗi tải video lên');
    beginPolling(data.job_id, `Đang chấm video: "${selectedUploadFile.name}"`);
  } catch (err) {
    setBusy(false);
    showToast(`❌ ${err.message}`);
  }
}

function setBusy(busy) {
  ['btnStartSearch', 'btnStartLinks', 'btnStartUpload'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = busy;
  });
}

function beginPolling(jobId, titleLabel, defaultOnlyPass = false) {
  currentJobId = jobId;
  currentResults = [];
  currentJobMeta = null;
  // In Hunt-Until-Pass mode, ONLY display ĐẠT CHUẨN videos by default (hide rejected videos!)
  currentFilter = defaultOnlyPass ? 'ĐẠT CHUẨN' : 'ALL';
  document.querySelectorAll('.filter-pill').forEach(p => p.classList.toggle('active', p.dataset.filter === currentFilter));
  clearInterval(pollTimer);

  const card = document.getElementById('progressCard');
  card.classList.remove('hidden');
  document.getElementById('progressTitle').textContent = titleLabel;
  document.getElementById('progressStep').textContent = 'Đang khởi chạy pipeline...';
  document.getElementById('progressCounter').textContent = '0 / ? video';
  document.getElementById('progressFill').style.width = '6%';
  document.getElementById('progressLogs').textContent = '';
  document.getElementById('progressSpinner').className = 'spinner';
  const stopBtn = document.getElementById('btnStopJob');
  if (stopBtn) { stopBtn.classList.remove('hidden'); stopBtn.disabled = false; stopBtn.textContent = '⏹️ Dừng quét'; }
  document.getElementById('resultsSection').classList.add('hidden');

  pollJob();
  pollTimer = setInterval(pollJob, 1500);
}

async function stopCurrentJob() {
  if (!currentJobId) return;
  const stopBtn = document.getElementById('btnStopJob');
  if (stopBtn) { stopBtn.disabled = true; stopBtn.textContent = '⏳ Đang dừng...'; }
  try {
    const res = await fetch(`/api/jobs/${currentJobId}/stop`, { method: 'POST' });
    if (res.ok) showToast('⏹️ Đang dừng quét và giữ lại các video đã tìm được...');
  } catch (e) {
    console.error(e);
  }
}

async function pollJob() {
  if (!currentJobId) return;
  try {
    const res = await fetch(`/api/jobs/${currentJobId}`);
    if (!res.ok) return;
    const job = await res.json();
    renderJobState(job);

    if (job.status === 'done' || job.status === 'failed') {
      clearInterval(pollTimer);
      setBusy(false);
      if (job.status === 'done') {
        showToast(`✅ Hoàn tất chấm ${job.results.length} video!`);
      } else {
        showToast(`❌ ${job.error || 'Tác vụ thất bại'}`);
      }
    }
  } catch (e) {
    console.error(e);
  }
}

function renderJobState(job) {
  const total = Math.max(job.total_videos || 1, 1);
  const done = job.processed_videos || 0;
  const passed = job.passed_videos || (job.results || []).filter(r => r.score?.verdict === 'ĐẠT CHUẨN').length;
  const targetPass = job.target_pass || 0;
  const pct = job.status === 'done'
    ? 100
    : (job.hunt_until_pass && targetPass > 0
        ? Math.min(96, Math.max(8, Math.round(Math.max(passed / targetPass, done / total) * 100)))
        : Math.min(96, Math.max(8, Math.round((done / total) * 100))));

  const roundTxt = (job.hunt_until_pass && job.current_round) ? `Vòng ${job.current_round}/${job.max_rounds || 5} · ` : '';
  document.getElementById('progressCounter').textContent = job.hunt_until_pass && targetPass > 0
    ? `${roundTxt}✅ ${passed}/${targetPass} ĐẠT · quét ${done}/${total}`
    : `${done} / ${total} video`;
  document.getElementById('progressFill').style.width = `${pct}%`;
  document.getElementById('progressStep').textContent =
    job.status === 'failed' ? `Lỗi: ${job.error}` : (job.current_step || 'Đang xử lý...');
  document.getElementById('progressLogs').textContent = (job.logs || []).join('\n');

  const stopBtn = document.getElementById('btnStopJob');
  if (stopBtn) {
    stopBtn.classList.toggle('hidden', job.status !== 'running');
  }

  const sp = document.getElementById('progressSpinner');
  if (job.status === 'done') sp.className = 'spinner done';
  else if (job.status === 'failed') sp.className = 'spinner error';
  else sp.className = 'spinner';

  currentJobMeta = job;
  if (job.results && job.results.length > 0) {
    currentResults = job.results;
    document.getElementById('resultsSection').classList.remove('hidden');
    document.getElementById('resultsHeading').textContent = job.hunt_until_pass
      ? `✅ Video ĐẠT CHUẨN Meta — "${job.query}"`
      : `Kết quả chấm điểm Meta AI — "${job.query}"`;
    document.getElementById('resultsSub').textContent = job.hunt_until_pass
      ? 'Chỉ hiển thị video ĐẠT CHUẨN (các video bị loại được ẩn gọn ở bộ lọc bên phải)'
      : 'Tự động sắp xếp từ điểm cao nhất đến thấp nhất';
    updateCountsAndRender();
  }
}

function setFilter(f) {
  currentFilter = f;
  document.querySelectorAll('.filter-pill').forEach(p => p.classList.toggle('active', p.dataset.filter === f));
  renderResultsList();
}

function updateCountsAndRender() {
  const cntPass = currentResults.filter(r => r.score.verdict === 'ĐẠT CHUẨN').length;
  const cntWarn = currentResults.filter(r => r.score.verdict === 'CẦN CHỈNH SỬA').length;
  const cntFail = currentResults.filter(r => r.score.verdict === 'KHÔNG ĐẠT').length;
  document.getElementById('cntAll').textContent = currentResults.length;
  document.getElementById('cntPass').textContent = cntPass;
  document.getElementById('cntWarn').textContent = cntWarn;
  document.getElementById('cntFail').textContent = cntFail;
  renderResultsList();
}

function getTone(verdict) {
  if (verdict === 'ĐẠT CHUẨN') return 'pass';
  if (verdict === 'CẦN CHỈNH SỬA') return 'warn';
  return 'fail';
}

function getAdsTone(ads) {
  if (ads === 'NÊN CHẠY ADS') return 'pass';
  if (ads === 'TEST NGÂN SÁCH NHỎ') return 'warn';
  return 'fail';
}

function switchCardSubTab(uid, tabKey, btnEl) {
  const card = document.getElementById(`card-${uid}`);
  if (!card) return;
  card.querySelectorAll('.sub-tab').forEach(b => b.classList.remove('active'));
  card.querySelectorAll('.sub-panel').forEach(p => p.classList.remove('active'));
  btnEl.classList.add('active');
  const panel = card.querySelector(`.sub-panel[data-panel="${tabKey}"]`);
  if (panel) panel.classList.add('active');
}

function copyText(text) {
  navigator.clipboard.writeText(text).then(() => showToast('📋 Đã copy vào bộ nhớ tạm!'));
}

function openLightbox(url) {
  document.getElementById('lightboxImg').src = url;
  document.getElementById('lightbox').classList.remove('hidden');
}

function fmtCompact(n) {
  if (!n && n !== 0) return '';
  const v = Number(n);
  if (v >= 1000000) return `${(v / 1000000).toFixed(1)}M`;
  if (v >= 1000) return `${(v / 1000).toFixed(1)}K`;
  return String(v);
}

function renderResultsList() {
  const list = document.getElementById('resultsList');
  const filtered = currentFilter === 'ALL'
    ? currentResults
    : currentResults.filter(r => r.score.verdict === currentFilter);

  if (!filtered.length) {
    if (currentFilter === 'ĐẠT CHUẨN') {
      const isRunning = currentJobMeta && currentJobMeta.status === 'running';
      const totalScanned = currentResults.length;
      if (isRunning) {
        list.innerHTML = `
          <div class="card empty-state">
            <div style="font-size:15px;font-weight:700;color:#93c5fd;">🎯 Đang tiếp tục săn video ĐẠT CHUẨN...</div>
            <div style="margin-top:6px;">Đã loại tự động <strong>${totalScanned}</strong> video chưa đạt chuẩn (đang ẩn). Video đạt chuẩn sẽ hiện ngay tại đây khi tìm thấy!</div>
          </div>`;
      } else {
        list.innerHTML = `
          <div class="card empty-state">
            <div style="font-size:16px;font-weight:700;color:#fca5a5;">❌ Chưa tìm thấy video nào ĐẠT CHUẨN Meta trong ${totalScanned} ứng viên vừa quét</div>
            <div style="margin-top:8px;color:#94a3b8;">Các video chưa đạt (dính watermark nền tảng khác, dưới 70 điểm hoặc lạc đề) đã được tự động ẩn đi để tránh làm nhiễu danh sách.</div>
            <div style="margin-top:14px;display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
              <button class="btn btn-primary btn-sm" onclick="retryBroaderHunt()">🔄 Săn kỹ tới cùng (tối đa 30 ứng viên)</button>
              <button class="btn btn-outline btn-sm" onclick="setFilter('ALL')">👁️ Xem lại ${totalScanned} video đã bị loại</button>
            </div>
          </div>`;
      }
      return;
    }
    list.innerHTML = `<div class="card empty-state">Không có video nào thuộc nhóm "${esc(currentFilter)}".</div>`;
    return;
  }

  list.innerHTML = filtered.map((item, idx) => {
    const sc = item.score;
    const tech = item.tech_info || {};
    const tone = getTone(sc.verdict);
    const adsTone = getAdsTone(sc.ads_recommendation);
    const vCount = Number(item.view_count || 0);
    const viralBadge = vCount >= 200000
      ? '<span class="badge badge-pass">🔥 SIÊU VIRAL</span>'
      : (vCount >= 30000 ? '<span class="badge badge-info">🔥 LÊN XU HƯỚNG</span>' : '');
    const statsParts = [];
    if (item.view_count) statsParts.push(`👁️ ${fmtCompact(item.view_count)} view`);
    if (item.like_count) statsParts.push(`❤️ ${fmtCompact(item.like_count)} tim`);
    if (item.comment_count) statsParts.push(`💬 ${fmtCompact(item.comment_count)} cmt`);
    const statsLine = statsParts.join(' · ');

    const criteriaHtml = (sc.criteria_scores || []).map(c => {
      const ratio = c.max_score ? Math.min(100, Math.round((c.score / c.max_score) * 100)) : 50;
      const barColor = ratio >= 75 ? '#10b981' : (ratio >= 55 ? '#f59e0b' : '#ef4444');
      return `
        <div class="crit-item">
          <div class="crit-head">
            <span>${esc(c.name)}</span>
            <span style="color:${barColor}">${esc(c.score)}/${esc(c.max_score)}</span>
          </div>
          <div class="crit-bar"><div class="crit-fill" style="width:${ratio}%;background:${barColor}"></div></div>
          <div class="crit-comment">${esc(c.comment)}</div>
        </div>
      `;
    }).join('');

    const timelineHtml = (sc.timeline_notes || []).length
      ? `<div class="timeline-list">${sc.timeline_notes.map(t => `
          <div class="timeline-row">
            <span class="ts-chip">${esc(t.timestamp)}</span>
            <span>${esc(t.note)}</span>
          </div>`).join('')}</div>`
      : '';

    const policyHtml = (sc.policy_risks || []).length
      ? `<div class="note-box mt-12" style="border-color:rgba(239,68,68,0.45)">
           <h4>🚨 Cảnh báo Chính sách Meta Ads</h4>
           <ul>${sc.policy_risks.map(r => `<li>${esc(r)}</li>`).join('')}</ul>
         </div>`
      : '';

    const framesHtml = (item.preview_frames || []).map(f => `
      <div class="frame-thumb" onclick="openLightbox('${esc(f.url)}')">
        <img src="${esc(f.url)}" loading="lazy" alt="Frame ${esc(f.timestamp)}" />
        <span>${esc(f.timestamp)}</span>
      </div>
    `).join('');

    const techChecksHtml = (tech.tech_checks || []).map(c =>
      `<span class="tag tag-${c.status}" title="${esc(c.detail)}">${c.status === 'pass' ? '✓' : (c.status === 'warn' ? '!' : '✕')} ${esc(c.label)}</span>`
    ).join('');

    return `
      <article class="video-card" id="card-${esc(item.uid)}">
        <div class="video-col">
          <div class="rank-badge">🏆 Hạng #${idx + 1} · ${esc(item.platform)} ${viralBadge}</div>
          <div class="video-player-wrap">
            ${item.video_url
              ? `<video controls playsinline preload="metadata" poster="${esc(item.thumbnail_url)}" src="${esc(item.video_url)}"></video>`
              : (item.embed_url
                  ? `<iframe src="${esc(item.embed_url.replace('youtube.com/embed/', 'youtube-nocookie.com/embed/'))}?rel=0&playsinline=1" style="width:100%;height:420px;border:0;border-radius:12px;" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe>`
                  : `<img src="${esc(item.thumbnail_url)}" style="width:100%;max-height:420px;object-fit:contain;" alt="Video" />`)}
          </div>
          ${statsLine ? `<div class="tech-tags"><span class="tag tag-pass">${statsLine}</span></div>` : ''}
          <div class="tech-tags">
            <span class="tag">📐 ${esc(tech.width)}×${esc(tech.height)}</span>
            <span class="tag">⏱️ ${esc(tech.duration)}s</span>
            <span class="tag">🔊 ${tech.has_audio ? 'Có tiếng' : 'Tắt tiếng'}</span>
            ${techChecksHtml}
          </div>
          <div class="video-links-row">
            ${item.video_url ? `<a class="btn btn-outline btn-sm" href="${esc(item.video_url)}" download>⬇️ Tải video gốc</a>` : ''}
            ${item.webpage_url ? `<a class="btn btn-outline btn-sm" href="${esc(item.webpage_url)}" target="_blank" rel="noopener">↗️ Mở nguồn gốc</a>` : ''}
          </div>
        </div>

        <div class="score-col">
          <div class="score-top">
            <div>
              <h3 class="video-title">${esc(item.title)}</h3>
              <div class="video-meta-line">
                ${item.uploader ? `Kênh: <strong>${esc(item.uploader)}</strong> · ` : ''}
                ${statsLine ? `${statsLine} · ` : ''}
                AI chấm: <code>${esc(sc.model_used)}</code>
              </div>
            </div>
            <div class="score-badges">
              <div class="verdict-stack">
                <span class="badge badge-${tone}">${tone === 'pass' ? '✅' : (tone === 'warn' ? '⚠️' : '❌')} ${esc(sc.verdict)}</span>
                <span class="badge badge-${adsTone}">📣 ${esc(sc.ads_recommendation)}</span>
                ${sc.has_watermark ? '<span class="badge badge-fail">🚫 Phát hiện Watermark</span>' : ''}
                ${sc.has_tiktok_shop_leak ? '<span class="badge badge-fail">🛒 Dính "giỏ hàng TikTok" / Shop khác</span>' : ''}
              </div>
              <div class="score-circle sc-${tone}">
                <span class="num">${esc(sc.overall_score)}</span>
                <span class="den">/100</span>
              </div>
            </div>
          </div>

          <div class="meta-callout ${tone}">
            <div class="meta-callout-title">
              <span>🎯 Đánh giá Vòng Test Đầu Tiên của Meta:</span>
              <span class="badge ${sc.pass_meta_test_loop ? 'badge-pass' : 'badge-warn'}">
                ${sc.pass_meta_test_loop ? 'Đủ điều kiện qua vòng test' : 'Rủi ro trượt vòng test'}
              </span>
            </div>
            <div>${esc(sc.meta_test_loop_reason)}</div>
            ${sc.ads_reason ? `<div style="margin-top:6px;color:#cbd5e1"><strong>Quảng cáo Meta Ads:</strong> ${esc(sc.ads_reason)}</div>` : ''}
          </div>

          ${(sc.conversion_diagnosis && (sc.goal_used === 'shopee_ads' || sc.has_tiktok_shop_leak || sc.conversion_diagnosis.campaign_tip || sc.conversion_diagnosis.cta_fix)) ? `
            <div class="conversion-box ${sc.has_tiktok_shop_leak ? 'leak' : (sc.conversion_diagnosis.ready_for_shopee_ads ? 'ready' : '')}">
              <div class="conversion-head">
                <span>🛒 Chẩn đoán Chuyển Đổi Ra Đơn / Kéo Shopee</span>
                <div style="display:flex;gap:6px;flex-wrap:wrap;">
                  <span class="badge ${sc.conversion_diagnosis.conversion_score >= 72 ? 'badge-pass' : (sc.conversion_diagnosis.conversion_score >= 58 ? 'badge-warn' : 'badge-fail')}">
                    Lực chốt đơn: ${esc(sc.conversion_diagnosis.conversion_score)}/100
                  </span>
                  <span class="badge ${sc.conversion_diagnosis.ready_for_shopee_ads ? 'badge-pass' : 'badge-warn'}">
                    ${sc.conversion_diagnosis.ready_for_shopee_ads ? '✅ Sẵn sàng lên camp' : '⚠️ Cần sửa trước khi chạy Ads'}
                  </span>
                </div>
              </div>
              ${sc.has_tiktok_shop_leak ? `<div style="color:#fca5a5;margin-bottom:6px;"><strong>🚨 Cảnh báo dính TikTok Shop / Shop đối thủ:</strong> ${esc(sc.tiktok_shop_leak_detail || 'Có nhắc giỏ hàng góc trái hoặc lộ tên shop khác!')}</div>` : ''}
              ${sc.conversion_diagnosis.deal_hook_suggestion ? `
                <div class="hook-row" style="margin-bottom:6px;">
                  <span><strong>⚡ Chữ Deal dán 3 giây đầu:</strong> ${esc(sc.conversion_diagnosis.deal_hook_suggestion)}</span>
                  <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(sc.conversion_diagnosis.deal_hook_suggestion)})'>📋 Copy</button>
                </div>` : ''}
              ${sc.conversion_diagnosis.cta_fix ? `
                <div class="hook-row" style="margin-bottom:6px;">
                  <span><strong>📣 CTA kéo Shopee chuẩn:</strong> ${esc(sc.conversion_diagnosis.cta_fix)}</span>
                  <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(sc.conversion_diagnosis.cta_fix)})'>📋 Copy</button>
                </div>` : ''}
              ${(sc.conversion_diagnosis.edits_before_ads || []).length ? `
                <div style="margin-top:5px;"><strong>✂️ Cần chỉnh trước khi đốt tiền Ads:</strong>
                  <ul>${sc.conversion_diagnosis.edits_before_ads.map(e => `<li>${esc(e)}</li>`).join('')}</ul>
                </div>` : ''}
              ${sc.conversion_diagnosis.campaign_tip ? `<div style="margin-top:6px;color:#93c5fd;"><strong>🎯 Gợi ý lên Camp:</strong> ${esc(sc.conversion_diagnosis.campaign_tip)}</div>` : ''}
            </div>` : ''}

          <div class="criteria-grid">${criteriaHtml}</div>

          <div class="sub-tabs">
            <button class="sub-tab active" onclick="switchCardSubTab('${esc(item.uid)}','notes',this)">📋 Phân tích &amp; Cách sửa</button>
            <button class="sub-tab" onclick="switchCardSubTab('${esc(item.uid)}','caption',this)">✍️ Content đăng luôn (Reels + Ads)</button>
            <button class="sub-tab" onclick="switchCardSubTab('${esc(item.uid)}','frames',this)">🎞️ Khung hình đã soi (${(item.preview_frames || []).length})</button>
          </div>

          <div class="sub-panel active" data-panel="notes">
            ${timelineHtml}
            <div class="two-col-notes">
              <div class="note-box">
                <h4>✅ Điểm mạnh</h4>
                <ul>${(sc.strengths || []).length ? sc.strengths.map(s => `<li>${esc(s)}</li>`).join('') : '<li>Chưa ghi nhận điểm nổi bật</li>'}</ul>
              </div>
              <div class="note-box">
                <h4>🛠️ Cần chỉnh sửa để tăng tỷ lệ qua vòng test</h4>
                <ul>${(sc.improvements || []).length ? sc.improvements.map(s => `<li>${esc(s)}</li>`).join('') : '<li>Video đã khá hoàn thiện</li>'}</ul>
              </div>
            </div>
            ${sc.watermark_detail ? `<div class="hint-text mt-12"><strong>Kiểm tra Watermark:</strong> ${esc(sc.watermark_detail)}</div>` : ''}
            ${policyHtml}
          </div>

          <div class="sub-panel" data-panel="frames">
            <div class="frames-strip">${framesHtml}</div>
            <div class="hint-text">Bấm vào từng khung hình để phóng to kiểm tra chữ/watermark.</div>
          </div>

          <div class="sub-panel" data-panel="caption">
            ${sc.hook_overlay_text ? `
              <div class="hook-row" style="margin-bottom:10px;">
                <span><strong>⚡ Chữ Hook 3s đầu:</strong> ${esc(sc.hook_overlay_text)}</span>
                <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(sc.hook_overlay_text)})'>📋 Copy</button>
              </div>` : ''}

            ${sc.suggested_caption ? `
              <div class="content-block" style="margin-bottom:10px;">
                <div class="content-block-head">
                  <span class="content-block-title">🎬 Caption đăng Reels gợi ý sẵn</span>
                  <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(sc.suggested_caption)})'>📋 Copy đăng ngay</button>
                </div>
                <div class="content-text">${esc(sc.suggested_caption)}</div>
              </div>` : ''}

            ${sc.pinned_comment ? `
              <div class="hook-row" style="margin-bottom:10px;">
                <span><strong>💬 Comment ghim:</strong> ${esc(sc.pinned_comment)}</span>
                <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(sc.pinned_comment)})'>📋 Copy</button>
              </div>` : ''}

            <div class="inline-content-form">
              <div style="font-weight:700;font-size:13.5px;margin-bottom:8px;color:#c7d2fe;">✨ Tạo trọn bộ Content đăng Meta (Bài Reels + Bài chạy Ads + 3 Hook + Comment ghim)</div>
              <div class="inline-form-grid">
                <input id="cprice-${esc(item.uid)}" type="text" class="input" placeholder="Giá / Ưu đãi (VD: 159K - Freeship)" />
                <input id="ccta-${esc(item.uid)}" type="text" class="input" placeholder="CTA (VD: Cmt cân nặng tư vấn size)" />
                <select id="cstyle-${esc(item.uid)}" class="input">
                  <option value="ads_convert">🔥 Chạy Meta Ads chốt đơn</option>
                  <option value="reels_viral">🎬 Đăng Reels lên xu hướng</option>
                  <option value="story_review">💬 Review chân thật</option>
                  <option value="short_trend">⚡ Ngắn gọn bắt trend</option>
                </select>
              </div>
              <button id="cbtn-${esc(item.uid)}" class="btn btn-primary btn-sm" onclick="generateCardContent('${esc(item.uid)}')">
                ✍️ Viết bộ Content đăng luôn từ video này
              </button>
              <div id="cout-${esc(item.uid)}"></div>
            </div>

            <div style="margin-top:12px;"><strong>🎙️ Lời thoại trong video:</strong></div>
            <div class="caption-box">${esc(sc.transcript || '(Không có lời thoại rõ ràng)')}</div>
          </div>
        </div>
      </article>
    `;
  }).join('');
}

async function openHistoryModal() {
  document.getElementById('historyModal').classList.remove('hidden');
  const box = document.getElementById('historyList');
  box.innerHTML = '<div class="empty-state">Đang tải lịch sử...</div>';
  try {
    const res = await fetch('/api/history');
    const items = await res.json();
    if (!items.length) {
      box.innerHTML = '<div class="empty-state">Chưa có lịch sử chấm điểm nào.</div>';
      return;
    }
    box.innerHTML = items.map(h => {
      const cnt = (h.results || []).length;
      const passed = (h.results || []).filter(r => r.score?.verdict === 'ĐẠT CHUẨN').length;
      const dt = h.created_at ? new Date(h.created_at).toLocaleString('vi-VN') : '';
      return `
        <div class="history-item">
          <div>
            <div class="history-title">🔍 ${esc(h.query)}</div>
            <div class="history-meta">${dt} · ${cnt} video (${passed} đạt chuẩn)</div>
          </div>
          <div style="display:flex;gap:8px;">
            <button class="btn btn-primary btn-sm" onclick="loadHistoryJob('${esc(h.job_id)}')">Xem kết quả</button>
            <button class="btn btn-ghost btn-sm" onclick="deleteHistoryJob('${esc(h.job_id)}')">🗑️</button>
          </div>
        </div>
      `;
    }).join('');
  } catch (e) {
    box.innerHTML = '<div class="empty-state">Lỗi tải lịch sử.</div>';
  }
}

function closeHistoryModal() {
  document.getElementById('historyModal').classList.add('hidden');
}

function retryBroaderHunt() {
  const maxScanEl = document.getElementById('searchMaxScan');
  if (maxScanEl) maxScanEl.value = '30';
  const huntEl = document.getElementById('searchHuntMode');
  if (huntEl) huntEl.value = 'true';
  startSearchJob();
}

async function loadHistoryJob(jobId) {
  closeHistoryModal();
  const res = await fetch(`/api/jobs/${jobId}`);
  if (!res.ok) return showToast('❌ Không tìm thấy lịch sử này.');
  const job = await res.json();
  currentFilter = job.hunt_until_pass ? 'ĐẠT CHUẨN' : 'ALL';
  document.querySelectorAll('.filter-pill').forEach(p => p.classList.toggle('active', p.dataset.filter === currentFilter));
  document.getElementById('progressCard').classList.remove('hidden');
  renderJobState(job);
}

async function deleteHistoryJob(jobId) {
  await fetch(`/api/history/${jobId}`, { method: 'DELETE' });
  openHistoryModal();
  showToast('🗑️ Đã xóa mục lịch sử.');
}

async function clearSeenMemory() {
  const res = await fetch('/api/seen/clear', { method: 'POST' });
  if (res.ok) {
    showToast('🧹 Đã xóa bộ nhớ chống lặp — lần tìm tới sẽ quét mới lại từ đầu!');
  }
}


function renderContentPackHtml(data) {
  const hooksHtml = (data.hook_overlays || []).map((h, i) => `
    <div class="hook-row">
      <span><strong>Hook ${i + 1}:</strong> ${esc(h)}</span>
      <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(h)})'>📋 Copy</button>
    </div>
  `).join('');

  return `
    <div class="content-pack">
      <div class="hint-text">✅ ${esc(data.policy_check)} · <span class="muted">AI viết: ${esc(data.model_used)}</span></div>

      <div class="content-block">
        <div class="content-block-head">
          <span class="content-block-title">🎬 Phiên bản 1 — Đăng Facebook / Instagram Reels (Kéo tương tác vòng test)</span>
          <button class="btn btn-primary btn-sm" onclick='copyText(${JSON.stringify(data.reels_post)})'>📋 Copy đăng Reels</button>
        </div>
        <div class="content-text">${esc(data.reels_post)}</div>
      </div>

      <div class="content-block">
        <div class="content-block-head">
          <span class="content-block-title">📣 Phiên bản 2 — Chạy Meta Ads bán hàng (Sạch chính sách Ads)</span>
          <button class="btn btn-primary btn-sm" onclick='copyText(${JSON.stringify(data.ads_post)})'>📋 Copy chạy Ads</button>
        </div>
        <div class="content-text">${esc(data.ads_post)}</div>
      </div>

      ${hooksHtml ? `
        <div class="content-block">
          <div class="content-block-head">
            <span class="content-block-title">⚡ 3 gợi ý chữ Hook chèn 3 giây đầu video</span>
          </div>
          <div class="hook-chips">${hooksHtml}</div>
        </div>` : ''}

      ${data.pinned_comment ? `
        <div class="content-block">
          <div class="content-block-head">
            <span class="content-block-title">💬 Bình luận ghim đầu bài (Kéo Inbox / Comment)</span>
            <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(data.pinned_comment)})'>📋 Copy</button>
          </div>
          <div class="content-text">${esc(data.pinned_comment)}</div>
        </div>` : ''}

      ${data.hashtags ? `
        <div class="hook-row">
          <span><strong>#️⃣ Hashtag chuẩn ngách:</strong> ${esc(data.hashtags)}</span>
          <button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(data.hashtags)})'>📋 Copy</button>
        </div>` : ''}
    </div>
  `;
}

async function generateCardContent(uid) {
  const item = currentResults.find(r => r.uid === uid);
  if (!item) return;
  const btn = document.getElementById(`cbtn-${uid}`);
  const out = document.getElementById(`cout-${uid}`);
  btn.disabled = true;
  btn.textContent = '⏳ Đang viết bộ Content chuẩn Meta...';

  try {
    const payload = {
      topic: currentJobMeta?.query || item.title || '',
      title: item.title || '',
      transcript: item.score?.transcript || item.description || '',
      strengths: item.score?.strengths || [],
      price_offer: document.getElementById(`cprice-${uid}`)?.value?.trim() || '',
      shop_cta: document.getElementById(`ccta-${uid}`)?.value?.trim() || '',
      style: document.getElementById(`cstyle-${uid}`)?.value || 'ads_convert',
    };
    const res = await fetch('/api/content/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Lỗi tạo content');
    out.innerHTML = renderContentPackHtml(data);
    showToast('✅ Đã viết xong trọn bộ Content đăng Meta!');
  } catch (err) {
    showToast(`❌ ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '🔄 Viết lại bộ Content khác';
  }
}

async function generateStandaloneContent() {
  const topic = document.getElementById('csTopic').value.trim();
  if (!topic) {
    showToast('⚠️ Hãy nhập tên sản phẩm hoặc chủ đề trước!');
    document.getElementById('csTopic').focus();
    return;
  }
  const btn = document.getElementById('btnStandaloneContent');
  const out = document.getElementById('standaloneContentResult');
  btn.disabled = true;
  btn.textContent = '⏳ Đang viết bộ Content chuẩn Meta...';

  try {
    const payload = {
      topic,
      title: topic,
      transcript: document.getElementById('csNotes').value.trim(),
      strengths: [],
      price_offer: document.getElementById('csPrice').value.trim(),
      shop_cta: document.getElementById('csCta').value.trim(),
      style: document.getElementById('csStyle').value,
    };
    const res = await fetch('/api/content/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Lỗi tạo content');
    out.classList.remove('hidden');
    out.innerHTML = renderContentPackHtml(data);
    showToast('✅ Đã viết xong trọn bộ Content đăng Meta!');
  } catch (err) {
    showToast(`❌ ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '✨ Tạo trọn bộ Content đăng Meta ngay';
  }
}


/* ================= AUTH & ADMIN APPROVAL ================= */
function switchAuthMode(mode) {
  document.getElementById('authTabLogin').classList.toggle('active', mode === 'login');
  document.getElementById('authTabRegister').classList.toggle('active', mode === 'register');
  document.getElementById('authLoginForm').classList.toggle('hidden', mode !== 'login');
  document.getElementById('authRegisterForm').classList.toggle('hidden', mode !== 'register');
  document.getElementById('loginMsg').textContent = '';
  document.getElementById('regMsg').textContent = '';
}

function onApiStatusClick() {
  if (currentUser?.role === 'admin') openSettingsModal();
}

function applyAuthUI(user, pendingCount = 0) {
  currentUser = user;
  const authScreen = document.getElementById('authScreen');
  const appShell = document.getElementById('appShell');

  if (!user) {
    authScreen.classList.remove('hidden');
    appShell.classList.add('hidden');
    clearInterval(adminPollTimer);
    clearInterval(trendAutoTimer);
    return;
  }

  authScreen.classList.add('hidden');
  appShell.classList.remove('hidden');

  const isAdmin = user.role === 'admin';
  document.getElementById('userBadge').textContent = isAdmin
    ? `👑 ${user.username}`
    : `👤 ${user.full_name || user.username}`;
  document.getElementById('btnAdminPanel').classList.toggle('hidden', !isAdmin);
  document.getElementById('btnSettingsTop').classList.toggle('hidden', !isAdmin);
  updatePendingBadge(pendingCount);
  loadSettings();
  loadFashionTrends('all', false);

  clearInterval(adminPollTimer);
  if (isAdmin) {
    adminPollTimer = setInterval(refreshPendingCount, 20000);
  }
  clearInterval(trendAutoTimer);
  // Check every 15 minutes so 3-hour server updates reflect automatically in real time!
  trendAutoTimer = setInterval(() => loadFashionTrends(currentTrendCategory, false, true), 15 * 60 * 1000);
}

function updatePendingBadge(cnt) {
  const badge = document.getElementById('adminPendingBadge');
  if (!badge) return;
  if (cnt > 0) {
    badge.textContent = cnt;
    badge.classList.remove('hidden');
  } else {
    badge.classList.add('hidden');
  }
}

async function refreshPendingCount() {
  try {
    const res = await fetch('/api/auth/me');
    if (!res.ok) return;
    const data = await res.json();
    if (!data.authenticated) {
      applyAuthUI(null);
      return;
    }
    updatePendingBadge(data.pending_count || 0);
  } catch (e) {}
}

async function checkAuthSession() {
  try {
    const res = await fetch('/api/auth/me');
    const data = await res.json();
    if (data.authenticated && data.user) {
      applyAuthUI(data.user, data.pending_count || 0);
    } else {
      applyAuthUI(null);
    }
  } catch (e) {
    applyAuthUI(null);
  }
}

async function submitLogin() {
  const username = document.getElementById('loginUsername').value.trim();
  const password = document.getElementById('loginPassword').value;
  const msg = document.getElementById('loginMsg');
  const btn = document.getElementById('btnLogin');
  msg.className = 'auth-msg';
  msg.textContent = '';

  if (!username || !password) {
    msg.className = 'auth-msg err';
    msg.textContent = '⚠️ Vui lòng nhập tên đăng nhập và mật khẩu.';
    return;
  }

  btn.disabled = true;
  try {
    const res = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    const data = await res.json();
    if (!res.ok) {
      msg.className = 'auth-msg err';
      msg.textContent = data.detail || 'Đăng nhập thất bại.';
      return;
    }
    applyAuthUI(data.user, data.pending_count || 0);
    showToast(`👋 Xin chào ${data.user.full_name || data.user.username}!`);
  } catch (e) {
    msg.className = 'auth-msg err';
    msg.textContent = 'Không kết nối được máy chủ.';
  } finally {
    btn.disabled = false;
  }
}

async function submitRegister() {
  const full_name = document.getElementById('regFullName').value.trim();
  const username = document.getElementById('regUsername').value.trim();
  const contact = document.getElementById('regContact').value.trim();
  const password = document.getElementById('regPassword').value;
  const msg = document.getElementById('regMsg');
  const btn = document.getElementById('btnRegister');
  msg.className = 'auth-msg';
  msg.textContent = '';

  if (!full_name || !username || !password) {
    msg.className = 'auth-msg err';
    msg.textContent = '⚠️ Vui lòng điền Họ tên, Tên đăng nhập và Mật khẩu.';
    return;
  }

  btn.disabled = true;
  try {
    const res = await fetch('/api/auth/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ full_name, username, contact, password }),
    });
    const data = await res.json();
    if (!res.ok) {
      msg.className = 'auth-msg err';
      msg.textContent = `❌ ${data.detail || 'Đăng ký thất bại.'}`;
      return;
    }
    msg.className = 'auth-msg ok';
    msg.textContent = data.message;
    document.getElementById('regPassword').value = '';
  } catch (e) {
    msg.className = 'auth-msg err';
    msg.textContent = 'Không kết nối được máy chủ.';
  } finally {
    btn.disabled = false;
  }
}

async function logoutUser() {
  await fetch('/api/auth/logout', { method: 'POST' });
  applyAuthUI(null);
  showToast('👋 Đã đăng xuất.');
}

function openAdminModal() {
  document.getElementById('adminModal').classList.remove('hidden');
  loadAdminUsers();
}

function closeAdminModal() {
  document.getElementById('adminModal').classList.add('hidden');
}

async function loadAdminUsers() {
  const box = document.getElementById('adminUserList');
  box.innerHTML = '<div class="empty-state">Đang tải danh sách thành viên...</div>';
  try {
    const res = await fetch('/api/admin/users');
    if (!res.ok) {
      box.innerHTML = '<div class="empty-state">Không có quyền quản trị.</div>';
      return;
    }
    const data = await res.json();
    const users = data.users || [];
    updatePendingBadge(data.pending_count || 0);
    const approvedCnt = users.filter(u => u.status === 'approved').length;
    document.getElementById('adminSummary').innerHTML =
      `Tổng <strong>${users.length}</strong> tài khoản · <span style="color:#fcd34d"><strong>${data.pending_count}</strong> đang chờ duyệt</span> · <span style="color:#6ee7b7"><strong>${approvedCnt}</strong> đang hoạt động</span>`;

    box.innerHTML = users.map(u => {
      const isAdmin = u.role === 'admin';
      const stBadge = u.status === 'pending'
        ? '<span class="badge badge-warn">⏳ Chờ duyệt</span>'
        : (u.status === 'approved'
            ? '<span class="badge badge-pass">✅ Đã duyệt</span>'
            : '<span class="badge badge-fail">🚫 Đã khóa</span>');
      const roleBadge = isAdmin ? '<span class="badge badge-info">👑 ADMIN</span>' : '';
      const created = u.created_at ? new Date(u.created_at).toLocaleString('vi-VN') : '';

      let actions = '';
      if (!isAdmin) {
        if (u.status === 'pending') {
          actions = `
            <button class="btn btn-primary btn-sm" onclick="adminSetStatus('${esc(u.username)}','approve')">✅ Duyệt cho vào</button>
            <button class="btn btn-outline btn-sm" onclick="adminDeleteUser('${esc(u.username)}')">❌ Từ chối</button>`;
        } else if (u.status === 'approved') {
          actions = `
            <button class="btn btn-outline btn-sm" onclick="adminSetStatus('${esc(u.username)}','block')">🔒 Khóa</button>
            <button class="btn btn-ghost btn-sm" onclick="adminDeleteUser('${esc(u.username)}')">🗑️</button>`;
        } else {
          actions = `
            <button class="btn btn-primary btn-sm" onclick="adminSetStatus('${esc(u.username)}','approve')">🔓 Mở khóa</button>
            <button class="btn btn-ghost btn-sm" onclick="adminDeleteUser('${esc(u.username)}')">🗑️</button>`;
        }
      }

      return `
        <div class="user-row ${u.status === 'pending' ? 'pending' : ''}">
          <div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <strong>${esc(u.full_name || u.username)}</strong>
              <code style="color:#93c5fd">@${esc(u.username)}</code>
              ${roleBadge} ${stBadge}
            </div>
            <div class="history-meta">
              ${u.contact ? `📞 ${esc(u.contact)} · ` : ''}Đăng ký: ${created}
            </div>
          </div>
          <div class="user-row-actions">${actions}</div>
        </div>`;
    }).join('');
  } catch (e) {
    box.innerHTML = '<div class="empty-state">Lỗi tải danh sách thành viên.</div>';
  }
}

async function adminSetStatus(username, action) {
  const res = await fetch(`/api/admin/users/${encodeURIComponent(username)}/${action}`, { method: 'POST' });
  const data = await res.json();
  if (res.ok) {
    showToast(action === 'approve' ? `✅ Đã duyệt tài khoản @${username}!` : `🔒 Đã khóa tài khoản @${username}.`);
    loadAdminUsers();
  } else {
    showToast(`❌ ${data.detail || 'Thao tác thất bại'}`);
  }
}

async function adminDeleteUser(username) {
  if (!confirm(`Xóa tài khoản @${username}?`)) return;
  const res = await fetch(`/api/admin/users/${encodeURIComponent(username)}`, { method: 'DELETE' });
  if (res.ok) {
    showToast(`🗑️ Đã xóa tài khoản @${username}.`);
    loadAdminUsers();
  }
}

async function adminCreateUser() {
  const full_name = document.getElementById('admNewName').value.trim();
  const username = document.getElementById('admNewUser').value.trim();
  const contact = document.getElementById('admNewContact').value.trim();
  const password = document.getElementById('admNewPass').value;
  if (!username || !password) return showToast('⚠️ Nhập tên đăng nhập và mật khẩu!');
  const res = await fetch('/api/admin/users/create', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ full_name, username, contact, password }),
  });
  const data = await res.json();
  if (res.ok) {
    showToast(`✅ Đã tạo & kích hoạt @${username}!`);
    ['admNewName', 'admNewUser', 'admNewContact', 'admNewPass'].forEach(id => document.getElementById(id).value = '');
    loadAdminUsers();
  } else {
    showToast(`❌ ${data.detail || 'Không tạo được tài khoản'}`);
  }
}

async function adminChangeOwnPassword() {
  const new_password = document.getElementById('admMyNewPass').value;
  if (new_password.length < 6) return showToast('⚠️ Mật khẩu mới phải từ 6 ký tự trở lên.');
  const res = await fetch('/api/admin/change-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: currentUser?.username || 'admin', new_password }),
  });
  const data = await res.json();
  if (res.ok) {
    document.getElementById('admMyNewPass').value = '';
    showToast('✅ Đã cập nhật mật khẩu Admin thành công!');
  } else {
    showToast(`❌ ${data.detail || 'Lỗi đổi mật khẩu'}`);
  }
}


async function adminDownloadBackup() {
  try {
    const res = await fetch('/api/admin/users/export');
    const data = await res.json();
    if (!res.ok) return showToast('❌ Không tải được bản sao lưu.');
    const blob = new Blob([JSON.stringify(data.users, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `sep-hai-users-backup-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
    showToast(`💾 Đã tải sao lưu ${data.count} tài khoản!`);
  } catch (e) {
    showToast('❌ Lỗi tải bản sao lưu.');
  }
}

async function adminCopySeedJson() {
  try {
    const res = await fetch('/api/admin/users/export');
    const data = await res.json();
    if (!res.ok) return showToast('❌ Không lấy được chuỗi sao lưu.');
    await navigator.clipboard.writeText(data.users_json || '');
    showToast(`📋 Đã copy SEED_USERS_JSON (${data.count} tài khoản) — dán vào Render Environment!`);
  } catch (e) {
    showToast('❌ Lỗi copy chuỗi sao lưu.');
  }
}

async function adminImportBackupFile(input) {
  const file = input.files?.[0];
  input.value = '';
  if (!file) return;
  try {
    const text = await file.text();
    const res = await fetch('/api/admin/users/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ users_json: text }),
    });
    const data = await res.json();
    if (!res.ok) return showToast(`❌ ${data.detail || 'Khôi phục thất bại.'}`);
    showToast(`✅ Đã khôi phục thành công ${data.restored} tài khoản!`);
    loadAdminUsers();
  } catch (e) {
    showToast('❌ Không đọc được file JSON sao lưu.');
  }
}


/* ================= REAL-TIME DAILY FASHION TRENDS (EVERY 3 HOURS) ================= */
function _heatBadgeHtml(heat, score) {
  const h = (heat || 'ĐANG LÊN').toUpperCase();
  let cls = 'trend-heat-rising';
  let icon = '📈';
  if (h.includes('BÙNG')) { cls = 'trend-heat-boom'; icon = '🔥'; }
  else if (h.includes('NGÁCH')) { cls = 'trend-heat-niche'; icon = '💡'; }
  return `<span class="badge ${cls}">${icon} ${esc(h)} · ${esc(score || 85)}°</span>`;
}

function selectTrendCategory(cat) {
  currentTrendCategory = cat;
  document.querySelectorAll('.trend-cat-btn').forEach(b => b.classList.toggle('active', b.dataset.tcat === cat));
  loadFashionTrends(cat, false);
}

async function refreshCurrentTrends() {
  const btn = document.getElementById('btnRefreshTrends');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ Đang quét Trend mới nhất...'; }
  try {
    await loadFashionTrends(currentTrendCategory, true);
    showToast('✅ Đã cập nhật Trend Thời Trang thời gian thực mới nhất!');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🔄 Cập nhật Trend ngay'; }
  }
}

async function loadFashionTrends(category = 'all', force = false, silent = false) {
  const grid = document.getElementById('trendCardsGrid');
  const miniGrid = document.getElementById('miniTrendsGrid');
  if (!silent && grid && category === currentTrendCategory && (!trendCacheByCat[category] || force)) {
    grid.innerHTML = '<div class="empty-state">⏳ Đang quét dữ liệu TikTok &amp; Google Việt Nam và tổng hợp Trend thời trang...</div>';
  }
  try {
    const url = force ? '/api/trends/refresh' : `/api/trends?category=${encodeURIComponent(category)}`;
    const res = await fetch(url, force
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ category }) }
      : undefined
    );
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Không tải được Trend Thời Trang');
    trendCacheByCat[category] = data;

    // Always update Tab 1 Mini Strip when 'all' loads
    if (category === 'all') {
      renderMiniTrendsStrip(data);
    }
    if (category === currentTrendCategory) {
      renderFullTrendsPanel(data);
    }
  } catch (err) {
    if (!silent) {
      if (category === 'all' && miniGrid) {
        miniGrid.innerHTML = `<div class="muted" style="font-size:12.5px;">⚠️ ${esc(err.message)}</div>`;
      }
      if (category === currentTrendCategory && grid) {
        grid.innerHTML = `<div class="empty-state">⚠️ ${esc(err.message)}</div>`;
      }
    }
  }
}

function renderMiniTrendsStrip(data) {
  const grid = document.getElementById('miniTrendsGrid');
  const timeEl = document.getElementById('miniTrendsTime');
  if (!grid) return;
  const audit = data.audit_stats || {};
  if (timeEl) {
    const vCnt = audit.verified_videos_count || 0;
    const vViews = audit.total_audited_views ? ` · 👁️ ${fmtCompact(audit.total_audited_views)} view thật` : '';
    timeEl.textContent = `Cập nhật ${data.updated_vn || ''} · ✅ ${vCnt} video thật${vViews}`;
  }
  const items = (data.trends || []).slice(0, 4);
  if (!items.length) {
    grid.innerHTML = '<div class="muted" style="font-size:12.5px;">Chưa có dữ liệu trend hôm nay.</div>';
    return;
  }
  grid.innerHTML = items.map(t => {
    const vm = t.verified_metrics || {};
    const statTag = vm.total_views > 0
      ? `👁️ ${fmtCompact(vm.total_views)} view thật (${vm.video_count} vid)`
      : `💰 ${esc(t.price_range || 'Phổ thông')}`;
    return `
      <div class="trend-mini-card" onclick='huntFromTrend(${JSON.stringify(t.search_keyword || t.name)})' title="Bấm để săn &amp; chấm 5 video TikTok đạt chuẩn ngay!">
        <div class="trend-mini-top">
          <span style="color:#93c5fd;font-weight:700;">#${t.rank} · ${esc(t.category_label)}</span>
          ${_heatBadgeHtml(t.heat, t.heat_score)}
        </div>
        <div class="trend-mini-name">${esc(t.name)}</div>
        <div class="trend-mini-meta">
          <span style="color:#6ee7b7;">${statTag}</span>
          <span style="color:#60a5fa;font-weight:700;">🚀 Săn video →</span>
        </div>
      </div>
    `;
  }).join('');
}

function renderFullTrendsPanel(data) {
  const metaEl = document.getElementById('trendMetaLine');
  const banner = document.getElementById('trendSeasonBanner');
  const seasonTitle = document.getElementById('trendSeasonTitle');
  const sourcesBadge = document.getElementById('trendSourcesBadge');
  const summaryText = document.getElementById('trendSummaryText');
  const auditChips = document.getElementById('trendAuditChips');
  const grid = document.getElementById('trendCardsGrid');
  const rawDrawer = document.getElementById('trendRawAuditDrawer');
  const rawSummary = document.getElementById('trendRawAuditSummary');
  const rawBody = document.getElementById('trendRawAuditBody');
  if (!grid) return;

  const audit = data.audit_stats || {};

  if (metaEl) {
    const mins = data.next_update_in_minutes || 180;
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    const countdown = h > 0 ? `${h}g ${m}p` : `${m} phút`;
    metaEl.innerHTML = `Cập nhật lúc <strong>${esc(data.updated_vn || '')}</strong> · Tự làm mới sau <strong>~${countdown}</strong> (${esc(data.next_update_vn || '')}) · AI phân tích: <code>${esc(data.model_used || '')}</code>`;
  }

  if (banner && (data.summary || data.season_note)) {
    banner.classList.remove('hidden');
    if (seasonTitle) seasonTitle.textContent = `🗓️ ${data.category_label || 'Trend Thời Trang'} — Dữ liệu đã kiểm chứng thật`;
    if (sourcesBadge) sourcesBadge.textContent = `✅ 100% số liệu quét trực tiếp`;
    if (summaryText) {
      summaryText.innerHTML = `<div>${esc(data.summary || '')}</div>${data.season_note ? `<div style="margin-top:4px;font-size:12px;color:#93c5fd;">${esc(data.season_note)}</div>` : ''}`;
    }
    if (auditChips) {
      auditChips.innerHTML = `
        <span class="badge badge-pass">🎬 ${audit.verified_videos_count || 0} video TikTok thật (7 ngày qua)</span>
        <span class="badge badge-pass">👁️ Tổng ${fmtCompact(audit.total_audited_views || 0)} lượt xem thật</span>
        <span class="badge badge-info">🛒 ${audit.shopping_items_count || 0} sản phẩm giá thật Shopee/VN</span>
        <span class="badge badge-info">📰 ${audit.news_items_count || 0} tin thời trang + ${audit.google_trends_count || 0} Google Trends VN</span>
      `;
    }
  }

  const items = data.trends || [];
  if (!items.length) {
    grid.innerHTML = '<div class="empty-state">Chưa có dữ liệu trend cho ngách này. Bấm "🔄 Cập nhật Trend ngay" để quét!</div>';
    return;
  }

  grid.innerHTML = items.map(t => {
    const vm = t.verified_metrics || {};
    const proofVids = t.proof_videos || [];
    const mPrices = t.market_prices || [];
    const sc15 = t.script_15s || {};

    const proofBarHtml = vm.video_count > 0
      ? `<div class="trend-proof-bar">
           <span>✅ Dữ liệu TikTok thật (${vm.video_count} video):</span>
           <span>👁️ ${fmtCompact(vm.total_views)} view</span>
           <span>❤️ ${fmtCompact(vm.total_likes)} tim</span>
           <span>💬 ${fmtCompact(vm.total_comments)} cmt</span>
           <span>📈 ER ${esc(vm.engagement_rate)}%</span>
         </div>`
      : `<div class="trend-proof-bar" style="border-color:rgba(245,158,11,.35);background:rgba(245,158,11,.08);color:#fde68a;">
           <span>📡 Dữ liệu từ Google Shopping &amp; Tin Thời Trang VN (${vm.price_samples || 0} mẫu giá thật)</span>
         </div>`;

    const proofVidsHtml = proofVids.length ? `
      <details class="trend-deep-section" open>
        <summary>🎬 Bằng chứng Video TikTok thật (${proofVids.length} video bấm xem kiểm chứng)</summary>
        <div class="trend-proof-list">
          ${proofVids.map(v => `
            <div class="trend-proof-row">
              <div style="min-width:0;">
                <div style="font-weight:700;color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(v.title)}</div>
                <div style="color:#94a3b8;font-size:11px;">
                  ${esc(v.uploader)} · 👁️ <strong style="color:#6ee7b7">${fmtCompact(v.views)}</strong> · ❤️ ${fmtCompact(v.likes)} · 💬 ${fmtCompact(v.comments)} · ER ${esc(v.engagement_rate)}% ${v.upload_date_vn ? `· 📅 ${esc(v.upload_date_vn)}` : ''}
                </div>
              </div>
              <a href="${esc(v.url)}" target="_blank" rel="noopener">Xem gốc ↗</a>
            </div>
          `).join('')}
        </div>
      </details>` : '';

    const marketPricesHtml = mPrices.length ? `
      <details class="trend-deep-section">
        <summary>🛒 Giá bán thật trên Shopee / Thị trường VN (${mPrices.length} mẫu đối chiếu)</summary>
        <div class="trend-proof-list">
          ${mPrices.map(p => `
            <div class="trend-proof-row">
              <div style="min-width:0;">
                <div style="color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(p.title)}</div>
                <div style="font-size:11px;color:#94a3b8;">${esc(p.source)} · <strong style="color:#fde68a">${esc(p.price)}</strong></div>
              </div>
              ${p.link ? `<a href="${esc(p.link)}" target="_blank" rel="noopener">Mở shop ↗</a>` : ''}
            </div>
          `).join('')}
        </div>
      </details>` : '';

    const scriptHtml = (sc15.hook_0_3s || sc15.demo_3_10s || sc15.cta_10_15s) ? `
      <details class="trend-deep-section">
        <summary>🎥 Kịch bản quay Reels / Ads 15 giây &amp; Target Meta Ads chi tiết</summary>
        ${sc15.hook_0_3s ? `<div class="script-step"><strong>⚡ 00:00–00:03 (Hook):</strong> ${esc(sc15.hook_0_3s)}</div>` : ''}
        ${sc15.demo_3_10s ? `<div class="script-step"><strong>👕 00:03–00:10 (Demo):</strong> ${esc(sc15.demo_3_10s)}</div>` : ''}
        ${sc15.cta_10_15s ? `<div class="script-step"><strong>💬 00:10–00:15 (CTA):</strong> ${esc(sc15.cta_10_15s)}</div>` : ''}
        ${t.meta_ads_targeting ? `<div style="margin-top:8px;"><strong>🎯 Target Meta Ads:</strong> ${esc(t.meta_ads_targeting)}</div>` : ''}
        ${t.competition_warning ? `<div style="margin-top:5px;color:#fca5a5;"><strong>⚠️ Cạnh tranh &amp; Chính sách Ads:</strong> ${esc(t.competition_warning)}</div>` : ''}
      </details>` : '';

    return `
      <article class="trend-card">
        <div class="trend-card-head">
          <div>
            <div style="font-size:11.5px;color:#93c5fd;font-weight:700;margin-bottom:3px;">
              TOP #${t.rank} · ${esc(t.category_label)}
            </div>
            <div class="trend-card-title">${esc(t.name)}</div>
          </div>
          ${_heatBadgeHtml(t.heat, t.heat_score)}
        </div>

        ${proofBarHtml}

        <div class="trend-info-list">
          <div><strong>🔥 Vì sao đang hot:</strong> ${esc(t.why_trending)}</div>
          ${t.buyer_insight ? `<div><strong>🧠 Tâm lý mua hàng:</strong> ${esc(t.buyer_insight)}</div>` : ''}
          <div><strong>🎯 Tệp khách:</strong> ${esc(t.target_audience)}</div>
          <div>
            <strong>💰 Giá thị trường:</strong> <span style="color:#6ee7b7;font-weight:700;">${esc(t.price_range)}</span>
            ${t.recommended_ads_price ? ` · <strong>Giá chạy Ads đẹp:</strong> <span style="color:#fde68a;font-weight:700;">${esc(t.recommended_ads_price)}</span>` : ''}
          </div>
        </div>

        ${proofVidsHtml}
        ${marketPricesHtml}
        ${scriptHtml}

        ${t.hashtags ? `<div style="font-size:11.5px;color:#94a3b8;">${esc(t.hashtags)}</div>` : ''}

        <div class="trend-actions">
          <button class="btn btn-primary btn-sm" onclick='huntFromTrend(${JSON.stringify(t.search_keyword || t.name)})'>
            🚀 Săn 5 video TikTok Đạt chuẩn
          </button>
          <button class="btn btn-outline btn-sm" onclick='writeContentFromTrend(${JSON.stringify(t.name)}, ${JSON.stringify(t.recommended_ads_price || t.price_range || "")}, ${JSON.stringify((t.why_trending || "") + ". " + (t.buyer_insight || "") + ". " + (sc15.hook_0_3s || ""))})'>
            ✍️ Viết Content Ads
          </button>
          <button class="btn btn-outline btn-sm" onclick='createImageFromTrend(${JSON.stringify(t.name)}, ${JSON.stringify(t.recommended_ads_price || t.price_range || "")}, ${JSON.stringify(t.category || "all")}, ${JSON.stringify(sc15.hook_0_3s || t.why_trending || "")})'>
            🎨 Tạo ảnh Trend này
          </button>
        </div>
      </article>
    `;
  }).join('');

  // Render full transparent Raw Audit Drawer
  const raw = data.raw_audit || {};
  const rawVids = raw.top_videos || [];
  const rawPrices = raw.top_prices || [];
  if (rawDrawer && rawBody && (rawVids.length || rawPrices.length)) {
    rawDrawer.classList.remove('hidden');
    if (rawSummary) {
      rawSummary.textContent = `🔬 Kiểm chứng 100% dữ liệu gốc đã quét (${rawVids.length} video TikTok đo thật + ${rawPrices.length} sản phẩm giá thật Shopee/VN)`;
    }
    rawBody.innerHTML = `
      <div class="audit-two-col">
        <div>
          <div style="font-weight:700;color:#6ee7b7;margin-bottom:6px;">🎬 Top Video TikTok thật đo trực tiếp (7 ngày qua)</div>
          <div class="trend-proof-list">
            ${rawVids.map((v, i) => `
              <div class="trend-proof-row">
                <div style="min-width:0;">
                  <div style="color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;"><strong>#${i + 1}</strong> ${esc(v.title)}</div>
                  <div style="font-size:11px;color:#94a3b8;">${esc(v.uploader)} · 👁️ ${fmtCompact(v.views)} · ❤️ ${fmtCompact(v.likes)} · 💬 ${fmtCompact(v.comments)} · 📅 ${esc(v.upload_date_vn || 'Mới')}</div>
                </div>
                <a href="${esc(v.url)}" target="_blank" rel="noopener">Mở ↗</a>
              </div>
            `).join('')}
          </div>
        </div>
        <div>
          <div style="font-weight:700;color:#fde68a;margin-bottom:6px;">🛒 Giá thị trường thật từ Shopee / Lazada / Shop VN</div>
          <div class="trend-proof-list">
            ${rawPrices.map((p, i) => `
              <div class="trend-proof-row">
                <div style="min-width:0;">
                  <div style="color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;"><strong>#${i + 1}</strong> ${esc(p.title)}</div>
                  <div style="font-size:11px;color:#94a3b8;">${esc(p.source)} · <strong style="color:#fde68a">${esc(p.price)}</strong></div>
                </div>
                ${p.link ? `<a href="${esc(p.link)}" target="_blank" rel="noopener">Xem ↗</a>` : ''}
              </div>
            `).join('')}
          </div>
        </div>
      </div>
    `;
  } else if (rawDrawer) {
    rawDrawer.classList.add('hidden');
  }
}

function huntFromTrend(keyword) {
  switchTab('search');
  const inp = document.getElementById('searchQuery');
  if (inp) {
    inp.value = keyword;
    inp.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
  showToast(`🎯 Bắt đầu săn 5 video TikTok Đạt chuẩn cho trend "${keyword}"!`);
  startSearchJob();
}

function writeContentFromTrend(name, priceRange, notes) {
  switchTab('content');
  const topicEl = document.getElementById('csTopic');
  const priceEl = document.getElementById('csPrice');
  const notesEl = document.getElementById('csNotes');
  if (topicEl) topicEl.value = name;
  if (priceEl) priceEl.value = priceRange;
  if (notesEl) notesEl.value = notes;
  showToast(`✍️ Đã điền sẵn trend "${name}" — bấm "Tạo trọn bộ Content" để viết ngay!`);
}

function createImageFromTrend(name, priceRange, category = 'all', notes = '') {
  switchTab('image');
  if (typeof switchImgMode === 'function') switchImgMode('trend');
  const topicEl = document.getElementById('trImgTopic');
  const priceEl = document.getElementById('trImgPrice');
  const notesEl = document.getElementById('trImgNotes');
  const styleEl = document.getElementById('trImgStyle');
  if (topicEl) topicEl.value = name;
  if (priceEl) priceEl.value = priceRange || '';
  if (notesEl) notesEl.value = (notes || '').slice(0, 140);
  if (styleEl) {
    const low = (name || '').toLowerCase();
    if (low.includes('tết') || low.includes('áo dài')) styleEl.value = 'tet_luxury';
    else if (category === 'kids' || low.includes('bé') || low.includes('trẻ em')) styleEl.value = 'kids_cute';
    else if (category === 'men' || low.includes('nam') || low.includes('street')) styleEl.value = 'streetwear_viral';
    else if (low.includes('tiệc') || low.includes('đầm') || low.includes('sang')) styleEl.value = 'studio_minimal';
    else if (low.includes('hàn') || low.includes('len') || low.includes('khoác')) styleEl.value = 'korean_winter';
    else styleEl.value = 'flash_sale_ads';
  }
  showToast(`🎨 Đã nạp Trend "${name}" sang Studio Ảnh! Tải ảnh thật gắn khung hoặc bấm 🪄 AI Vẽ Ảnh mới ngay!`);
}


/* ================= TOP TIKTOK SEARCH KEYWORDS & PRODUCT EXPLORER ================= */
function selectKwCategory(cat) {
  currentKwCategory = cat;
  document.querySelectorAll('.kw-cat-btn').forEach(b => b.classList.toggle('active', b.dataset.kcat === cat));
  loadTiktokKeywords(cat, false);
}

function setKwIntentFilter(intent) {
  currentKwIntent = intent;
  document.querySelectorAll('.kw-intent-pill').forEach(p => p.classList.toggle('active', p.dataset.intent === intent));
  const data = kwCacheByCat[currentKwCategory];
  if (data) renderKeywordsMain(data);
}

async function refreshCurrentKeywords() {
  const btn = document.getElementById('btnRefreshKw');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ Đang quét từ khóa mới...'; }
  try {
    await loadTiktokKeywords(currentKwCategory, true);
    showToast('✅ Đã cập nhật Top Từ Khóa TikTok mới nhất!');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🔄 Quét mới ngay'; }
  }
}

async function loadTiktokKeywords(category = 'all', force = false) {
  const box = document.getElementById('kwListContainer');
  if (box && (!kwCacheByCat[category] || force)) {
    box.innerHTML = '<div class="empty-state">⏳ Đang quét từ khóa tìm kiếm thật trên TikTok Discover &amp; Tag Việt Nam...</div>';
  }
  try {
    const url = force ? '/api/keywords/tiktok/refresh' : `/api/keywords/tiktok?category=${encodeURIComponent(category)}`;
    const res = await fetch(url, force
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ category }) }
      : undefined
    );
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Không tải được từ khóa TikTok');
    kwCacheByCat[category] = data;
    if (category === currentKwCategory) {
      renderKeywordsMain(data);
    }
  } catch (err) {
    if (box && category === currentKwCategory) {
      box.innerHTML = `<div class="empty-state">⚠️ ${esc(err.message)}</div>`;
    }
  }
}

function _renderKwRowsHtml(items) {
  if (!items.length) {
    return '<div class="empty-state">Không có từ khóa nào khớp bộ lọc này.</div>';
  }
  return items.map((k, idx) => {
    const rankNum = k.rank || (idx + 1);
    const srcBadge = k.source_type === 'tiktok_discover'
      ? '<span class="badge badge-pass">🎵 TikTok Discover thật</span>'
      : '<span class="badge badge-info">🔍 Gợi ý tìm kiếm VN</span>';
    const intentCls = k.intent === 'buy' ? 'badge-warn' : (k.intent === 'style' ? 'badge-info' : 'trend-heat-boom');
    const metricBadge = k.metric_hint ? `<span class="badge badge-pass">📊 ${esc(k.metric_hint)}</span>` : '';
    return `
      <div class="kw-row">
        <div class="kw-left">
          <div class="kw-rank ${rankNum <= 3 ? 'top3' : ''}">#${rankNum}</div>
          <div style="min-width:0;flex:1;">
            <div class="kw-title">${esc(k.keyword)}</div>
            <div class="kw-badges">
              ${srcBadge}
              <span class="badge ${intentCls}">${esc(k.intent_label)}</span>
              ${metricBadge}
            </div>
            ${k.usage_tip ? `<div class="kw-tip">💡 ${esc(k.usage_tip)}</div>` : ''}
          </div>
        </div>
        <div class="kw-actions">
          <button class="btn btn-primary btn-sm" onclick='huntFromTrend(${JSON.stringify(k.keyword)})'>🚀 Săn 5 video</button>
          <button class="btn btn-outline btn-sm" onclick='writeContentFromTrend(${JSON.stringify(k.keyword)}, "", ${JSON.stringify("Từ khóa khách đang tìm nhiều trên TikTok: " + k.keyword + ". " + (k.usage_tip || ""))})'>✍️ Content</button>
          <button class="btn btn-outline btn-sm" onclick='createImageFromTrend(${JSON.stringify(k.keyword)}, "", "all", ${JSON.stringify(k.usage_tip || "")})'>🎨 Ảnh</button>
          ${k.proof_url ? `<a class="btn btn-ghost btn-sm" href="${esc(k.proof_url)}" target="_blank" rel="noopener">↗️ Mở TikTok</a>` : ''}
        </div>
      </div>
    `;
  }).join('');
}

function renderKeywordsMain(data) {
  const metaEl = document.getElementById('kwMetaLine');
  const auditEl = document.getElementById('kwAuditBadges');
  const hashBox = document.getElementById('kwHashtagsBox');
  const hashList = document.getElementById('kwHashtagsList');
  const listEl = document.getElementById('kwListContainer');
  if (!listEl) return;

  if (metaEl) {
    const mins = data.next_update_in_minutes || 180;
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    const countdown = h > 0 ? `${h}g ${m}p` : `${m} phút`;
    metaEl.innerHTML = `Cập nhật lúc <strong>${esc(data.updated_vn || '')}</strong> · Tự làm mới mỗi 3 tiếng (sau ~<strong>${countdown}</strong>) · ${esc(data.season_note || '')}`;
  }

  const au = data.audit_stats || {};
  if (auditEl) {
    auditEl.innerHTML = `
      <span class="badge badge-pass">🎵 ${au.discover_count || 0} trang TikTok Discover thật</span>
      <span class="badge badge-info">🔍 ${au.autocomplete_count || 0} gợi ý tìm kiếm VN</span>
      <span class="badge badge-warn">#️⃣ ${au.hashtags_count || 0} hashtag thật</span>
    `;
  }

  const tags = data.hashtags || [];
  if (hashBox && hashList) {
    if (tags.length) {
      hashBox.classList.remove('hidden');
      hashList.innerHTML = tags.map(t => `
        <a class="kw-hashtag-chip" href="${esc(t.proof_url || '#')}" target="_blank" rel="noopener" title="${esc(t.snippet || '')}">
          <span>${esc(t.tag)}</span>
          ${t.metric_hint ? `<span style="color:#6ee7b7;font-size:10.5px;">· ${esc(t.metric_hint)}</span>` : ''}
        </a>
      `).join('');
    } else {
      hashBox.classList.add('hidden');
    }
  }

  const allKws = data.keywords || [];
  const filtered = currentKwIntent === 'ALL' ? allKws : allKws.filter(k => k.intent === currentKwIntent);
  listEl.innerHTML = _renderKwRowsHtml(filtered);
}

function copySeoHashtags() {
  const data = kwCacheByCat[currentKwCategory];
  const pack = data?.seo_hashtag_pack || '';
  if (!pack) return showToast('⚠️ Chưa có bộ hashtag để copy.');
  copyText(pack);
}

function quickLookupKw(seed) {
  const inp = document.getElementById('kwLookupInput');
  if (inp) inp.value = seed;
  lookupProductKeywords();
}

async function lookupProductKeywords() {
  const inp = document.getElementById('kwLookupInput');
  const q = (inp?.value || '').trim();
  if (!q) {
    showToast('⚠️ Hãy nhập tên sản phẩm cần tra từ khóa TikTok!');
    inp?.focus();
    return;
  }
  const btn = document.getElementById('btnLookupKw');
  const out = document.getElementById('kwLookupResult');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ Đang quét TikTok Discover...'; }
  if (out) {
    out.classList.remove('hidden');
    out.innerHTML = '<div class="empty-state">⏳ Đang quét các từ khóa khách VN tìm kiếm nhiều nhất trên TikTok cho "' + esc(q) + '"...</div>';
  }
  try {
    const res = await fetch('/api/keywords/tiktok/lookup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: q }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Không tra được từ khóa');
    const au = data.audit_stats || {};
    const tagsHtml = (data.hashtags || []).length
      ? `<div style="margin:8px 0;display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
           <strong style="font-size:12px;color:#fde68a;">Hashtag thật:</strong>
           ${data.hashtags.slice(0, 8).map(t => `<a class="kw-hashtag-chip" href="${esc(t.proof_url)}" target="_blank" rel="noopener">${esc(t.tag)}</a>`).join('')}
           ${data.seo_hashtag_pack ? `<button class="btn btn-outline btn-sm" onclick='copyText(${JSON.stringify(data.seo_hashtag_pack)})'>📋 Copy hashtag</button>` : ''}
         </div>`
      : '';
    out.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
        <div style="font-size:13.5px;font-weight:800;color:#6ee7b7;">
          ✅ Tìm thấy ${au.total_keywords || 0} từ khóa TikTok thật cho "${esc(data.query)}" (${au.discover_count || 0} TikTok Discover · ${au.autocomplete_count || 0} gợi ý tìm kiếm)
        </div>
        <button class="btn btn-ghost btn-sm" onclick="document.getElementById('kwLookupResult').classList.add('hidden')">✕ Thu gọn</button>
      </div>
      ${tagsHtml}
      <div class="kw-list">${_renderKwRowsHtml(data.keywords || [])}</div>
    `;
    showToast(`✅ Đã quét xong ${au.total_keywords || 0} từ khóa TikTok thật cho "${q}"!`);
  } catch (err) {
    if (out) out.innerHTML = `<div class="empty-state">⚠️ ${esc(err.message)}</div>`;
    showToast(`❌ ${err.message}`);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🔎 Tra từ khóa TikTok thật'; }
  }
}
