const byId = (id) => document.getElementById(id);
const player = byId("recording-audio");
const fileInput = byId("wav-file");
const feedback = byId("upload-feedback");
const recentList = byId("history-list");

const time = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});
const dateTime = new Intl.DateTimeFormat("zh-CN", {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});
const outcomes = {
  detected: "已识别并保存录音",
  no_match: "已收到音频，未识别到达标鸟鸣",
  error: "处理失败，请查看 Mac 服务日志",
};

let currentDetection = null;
let status = null;
let followingLatest = true;
let renderedHistory = "";
let statusGeneration = 0;
const visibleName = (bird) => bird.chinese_name || bird.common_name;
const bilingualName = (bird) => bird.chinese_name ? `${bird.chinese_name} · ${bird.common_name}` : bird.common_name;
const percent = (score) => `${(score * 100).toFixed(1)}%`;
const speciesProfiles = new Map();

function getSpeciesProfile(bird) {
  const name = bird.scientific_name;
  if (!speciesProfiles.has(name)) {
    const profile = fetch(`/api/species/${encodeURIComponent(name)}`)
      .then((response) => {
        if (!response.ok) throw new Error("Profile unavailable");
        return response.json();
      })
      .catch(() => {
        speciesProfiles.delete(name);
        return {};
      });
    speciesProfiles.set(name, profile);
  }
  return speciesProfiles.get(name);
}

function photoURL(bird) {
  return `/api/species/${encodeURIComponent(bird.scientific_name)}/photo`;
}

function showSpeciesPhoto(bird, photo, url) {
  const figure = byId("bird-figure");
  const image = byId("bird-photo");
  const credit = byId("bird-credit");
  image.alt = visibleName(bird);
  image.onerror = () => { figure.hidden = true; };
  image.src = url;
  credit.textContent = photo.cropped ? `${photo.credit} · 已裁切` : photo.credit;
  credit.href = photo.source_url;
  figure.hidden = false;
}

async function renderSpeciesDetails(bird) {
  const figure = byId("bird-figure");
  const description = byId("bird-description");
  figure.hidden = true;
  description.hidden = true;
  const profile = await getSpeciesProfile(bird);
  if (currentDetection?.bird.scientific_name !== bird.scientific_name) return;

  if (profile.photo) {
    showSpeciesPhoto(bird, profile.photo, photoURL(bird));
  }
  if (profile.summary) {
    const summary = byId("bird-summary");
    summary.textContent = profile.summary;
    summary.lang = profile.summary_language;
    byId("bird-summary-source").href = profile.summary_url;
    description.hidden = false;
  }

  const base = `/api/species/${encodeURIComponent(bird.scientific_name)}`;
  try {
    const response = await fetch(`${base}/featured`);
    if (!response.ok) return;
    const photo = await response.json();
    if (photo.source_url && currentDetection?.bird.scientific_name === bird.scientific_name) {
      showSpeciesPhoto(bird, photo, `${base}/featured.jpg`);
    }
  } catch {
    // The original photo can still be displayed when a featured photo is unavailable.
  }
}

function drawWave(canvas, samples, color, guide) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext("2d");
  context.scale(scale, scale);
  context.fillStyle = guide;
  context.fillRect(0, height / 2, width, 1);
  if (!samples?.length) return;

  const step = width / samples.length;
  const stroke = Math.min(step * .58, 5);
  context.fillStyle = color;
  samples.forEach((sample, index) => {
    const amplitude = Math.max(2, sample * (height - 12));
    context.fillRect(step * (index + .5) - stroke / 2, (height - amplitude) / 2, stroke, amplitude);
  });
}

function drawWaves() {
  drawWave(byId("recording-wave"), currentDetection?.clip.waveform, "#b1da9a", "#577568");
  drawWave(byId("input-wave"), status?.last_clip?.waveform, "#478668", "#dae2d6");
}

function selectDetection(detection) {
  if (!detection || detection.id === currentDetection?.id) return;
  const speciesChanged = detection.bird.scientific_name !== currentDetection?.bird.scientific_name;
  currentDetection = detection;
  const { bird, clip } = detection;
  byId("result-empty").hidden = true;
  byId("result-content").hidden = false;
  const primaryName = byId("bird-name");
  primaryName.textContent = visibleName(bird);
  primaryName.lang = bird.chinese_name ? "zh-CN" : "en";
  const englishName = byId("bird-english");
  englishName.textContent = bird.common_name;
  englishName.hidden = !bird.chinese_name;
  byId("bird-scientific").textContent = bird.scientific_name;
  byId("bird-confidence").textContent = percent(bird.confidence);
  byId("recording-meta").textContent =
    `${dateTime.format(new Date(clip.received_at))} · ${clip.device} · ${clip.duration.toFixed(1)} 秒`;
  player.src = `/api/recordings/${detection.id}.wav`;
  drawWaves();
  if (speciesChanged || byId("bird-figure").hidden) renderSpeciesDetails(bird);
}

function renderHistory() {
  const latest = status?.history[0];
  if (followingLatest && (player.paused || player.ended)) selectDetection(latest);
  const viewingOlder = currentDetection && latest && currentDetection.id !== latest.id;
  byId("result-title").textContent = viewingOlder ? "历史识别" : "最新识别";
  byId("follow").hidden = !viewingOlder;

  const history = status?.history || [];
  const historyKey = history.map(({ id }) => id).join(",");
  if (historyKey !== renderedHistory) {
    recentList.replaceChildren(...history.map((item) => {
      const row = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.id = item.id;
      const { bird } = item;
      const thumbnail = document.createElement("span");
      thumbnail.className = "history-thumbnail";
      getSpeciesProfile(bird).then((profile) => {
        if (!profile.photo || !thumbnail.isConnected) return;
        const image = document.createElement("img");
        image.alt = "";
        image.loading = "lazy";
        image.title = profile.photo.credit;
        image.src = photoURL(bird);
        image.onerror = () => image.remove();
        thumbnail.append(image);
      });
      const names = document.createElement("span");
      names.className = "history-names";
      const primary = document.createElement("span");
      primary.textContent = visibleName(bird);
      primary.lang = bird.chinese_name ? "zh-CN" : "en";
      names.append(primary);
      if (bird.chinese_name) {
        const english = document.createElement("span");
        english.className = "history-english";
        english.lang = "en";
        english.textContent = bird.common_name;
        names.append(english);
      }
      const stamp = document.createElement("time");
      stamp.dateTime = item.clip.received_at;
      stamp.textContent = time.format(new Date(stamp.dateTime));
      stamp.title = dateTime.format(new Date(stamp.dateTime));
      button.append(thumbnail, names, stamp);
      button.addEventListener("click", () => {
        followingLatest = item.id === status.history[0]?.id;
        selectDetection(item);
        renderHistory();
      });
      row.append(button);
      return row;
    }));
    renderedHistory = historyKey;
  }
  byId("history-empty").hidden = history.length > 0;
  for (const button of recentList.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.id === currentDetection?.id));
  }
}

function renderStatus(next) {
  const previousClip = status?.last_clip?.received_at;
  status = next;
  const indicator = byId("device-state");
  indicator.dataset.state = next.device_online ? "online" : "waiting";
  indicator.textContent = next.device_online ? "设备在线" : next.hardware_seen ? "设备离线" : "等待设备";
  indicator.title = next.device_id || "";

  const clip = next.last_clip;
  byId("input-detail").hidden = !clip;
  const belowThreshold = next.last_outcome === "no_match";
  byId("input-state").textContent = next.processing ? "正在识别…" :
    belowThreshold ? `没有候选达到 ${percent(next.min_conf)} 的识别阈值` :
      outcomes[next.last_outcome] || "等待接收音频";
  const candidate = byId("input-candidate");
  candidate.hidden = !belowThreshold || next.processing || !next.last_candidate;
  if (!candidate.hidden) {
    const bird = next.last_candidate;
    candidate.textContent = `候选 ${bilingualName(bird)} · ${percent(bird.confidence)}`;
  }
  if (clip && clip.received_at !== previousClip) {
    byId("input-source").textContent = clip.device;
    byId("input-format").textContent = `${clip.duration.toFixed(1)} 秒 · ${clip.sample_rate / 1000} kHz`;
    byId("input-peak").textContent = clip.peak_dbfs === null ? "静音" : `${clip.peak_dbfs} dBFS`;
    drawWaves();
  }
  renderHistory();
}

async function refreshStatus() {
  const generation = ++statusGeneration;
  try {
    const response = await fetch("/api/status", { cache: "no-store", signal: AbortSignal.timeout(5000) });
    if (!response.ok) throw new Error("Status unavailable");
    const next = await response.json();
    if (generation === statusGeneration) renderStatus(next);
  } catch {
    if (generation !== statusGeneration) return;
    byId("device-state").dataset.state = "error";
    byId("device-state").textContent = "服务连接中断";
    byId("device-state").title = "";
  }
}

async function poll() {
  await refreshStatus();
  window.setTimeout(poll, 1500);
}

function showFeedback(message, error = false) {
  feedback.textContent = message;
  feedback.dataset.error = String(error);
  feedback.hidden = false;
}

fileInput.addEventListener("change", async () => {
  const file = fileInput.files[0];
  if (!file) return;
  fileInput.disabled = true;
  showFeedback(`正在识别 ${file.name}…`);
  try {
    const response = await fetch("/api/upload", {
      method: "POST",
      headers: { "Content-Type": "audio/wav", "X-Test-Source": "browser" },
      body: file,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "上传失败");
    followingLatest = true;
    if (result.detection) {
      selectDetection(result.detection);
      showFeedback(`已识别为${bilingualName(result.detection.bird)}，录音可播放。`);
    } else {
      showFeedback(outcomes.no_match);
    }
    await refreshStatus();
  } catch (error) {
    showFeedback(error.message || "上传失败，请检查 Mac 服务是否在线。", true);
  } finally {
    fileInput.value = "";
    fileInput.disabled = false;
  }
});

byId("follow").addEventListener("click", () => {
  followingLatest = true;
  selectDetection(status?.history[0]);
  renderHistory();
});

window.addEventListener("resize", drawWaves);
drawWaves();
poll();
