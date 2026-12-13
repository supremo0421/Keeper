"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="local-token"]').content;
const names = {all:"전체 사진",recommended:"추천 후보",ready:"바로 사용 후보",retouch:"가벼운 보정 후보",unusable:"사용불가 후보",similar:"유사 사진",pending:"미분류",selected:"선정",hold:"보류",excluded:"제외",errors:"분석 오류"};
const comparing = new Map();
const state = {filter:"all",page:1,group:null,detail:[],groupPage:1,root:null,request:0};
let metrics = {};
let toastTimer;
let statusTimer;
let searchTimer;
let reviewWrite = Promise.resolve();
let reviewedWrite = Promise.resolve();

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, action, className) {
  const node = el("button", text, className);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function message(text, long = false) {
  clearTimeout(toastTimer);
  $("toast").textContent = text;
  $("toast").hidden = false;
  if (!long) toastTimer = setTimeout(() => {$("toast").hidden = true;}, 6000);
}

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json","X-Local-Token":token}, body:JSON.stringify(body)
  };
  const response = await fetch("/api/" + path, opts);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Error(data.error || "요청을 처리하지 못했습니다.");
  return data;
}

function safe(action) {
  return async (...args) => {
    try { await action(...args); }
    catch (error) { message(error.message); }
  };
}

function compareCount() {
  $("compare").disabled = comparing.size < 2;
  $("compare-count").textContent = comparing.size;
}

function setFilter(filter) {
  state.filter = filter;
  $("all-review-options").hidden = filter !== "all";
  state.page = 1;
  state.group = null;
  document.querySelectorAll("[data-filter]").forEach(node => {
    node.setAttribute("aria-pressed", node.dataset.filter === filter);
  });
}

async function refreshStatus() {
  const data = await api("status");
  metrics = data.metrics;
  state.root = data.root;
  setReview(data.review);
  const select = $("libraries");
  select.replaceChildren();
  if (!data.roots.length) select.add(new Option("분석한 폴더 없음", ""));
  for (const root of data.roots) {
    const label = root.split(/[\\/]/).filter(Boolean).at(-1) || root;
    const option = new Option(label, root);
    option.title = root;
    select.add(option);
  }
  select.value = data.root || "";
  select.disabled = data.job.state === "running";
  $("ai").disabled = !data.ai;
  if (!state.aiInitialized) {
    $("ai").checked = data.ai;
    state.aiInitialized = true;
  }
  $("ai-state").textContent = data.ai ? "" : "(선택 모델 설치 필요)";
  $("export").disabled = !data.counts.selected || data.job.state === "running";
  $("train").disabled = data.job.state === "running" || (data.votes["1"] || 0) < 2 || (data.votes["-1"] || 0) < 2;
  $("taste").textContent = "선호 " + (data.votes["1"] || 0) + "장 · 비선호 " + (data.votes["-1"] || 0) +
    "장" + (data.model ? " · 모델 학습됨" : " · 각각 2장부터 학습");
  for (const node of document.querySelectorAll("[data-filter]")) {
    const key = node.dataset.filter;
    const count = key === "all" ? Object.entries(data.counts).filter(([k]) => !["errors","ready","retouch","unusable"].includes(k))
      .reduce((sum, [,v]) => sum + v, 0) : data.counts[key];
    node.querySelector("b").textContent = count ?? "";
  }
  $("collection").textContent = data.root ? (select.selectedOptions[0]?.textContent || data.root) : "라이브러리";
  $("subtitle").title = data.root || "";
  $("subtitle").textContent = data.root || "폴더를 지정해 사진 분석을 시작하세요.";
  if (!state.exportInitialized) {
    $("export-directory").value = data.export_directory || "";
    state.exportInitialized = true;
  }
  $("recent-folders").replaceChildren(...data.roots.map(path => new Option(path, path)));
  const job = data.job;
  $("cancel-job").hidden = job.state !== "running";
  $("cancel-job").disabled = Boolean(job.cancelling);
  $("cancel-job").textContent = job.cancelling ? "중단 중…" : "작업 중단";
  $("open-export").hidden = !job.destination;
  if (job.destination && state.lastExport !== job.destination) {
    state.lastExport = job.destination;
    message(job.phase + " · " + job.destination, true);
  }
  $("progress-box").hidden = job.state === "idle";
  $("progress-text").textContent = job.phase ? job.phase +
    (job.total === undefined ? "" : " · " + job.done + "/" + job.total + "장" + (job.kind === "export" ? "" : " · 새 평가 " + job.analyzed +
      " · 재사용 " + job.reused + " · 오류 " + job.errors)) +
    (job.device ? " · " + job.device.toUpperCase() : "") +
    (job.gpu_peak_mib ? " · VRAM " + job.gpu_peak_mib + " MiB" : "") +
    (job.seconds === undefined ? "" : " · " + job.seconds + "초") : "";
  $("progress").value = job.state === "completed" ? 100 : job.total ? job.done * 100 / job.total : 0;
  $("progress").hidden = job.state !== "running";
  $("scan").querySelector('button[type="submit"],button.primary').disabled = job.state === "running";
  clearTimeout(statusTimer);
  if (job.state === "running") {
    statusTimer = setTimeout(safe(async () => {
      const end = await refreshStatus();
      if (end !== "running") await loadPhotos();
    }), 450);
  }
  return job.state;
}

function setReview(review) {
  state.review = review;
  $("review-position").hidden = !review;
  $("review-name").textContent = review?.name || "";
  const previous = $("gallery").querySelector(".last-reviewed");
  if (previous) {
    previous.classList.remove("last-reviewed");
    previous.querySelector(".last-reviewed-tag")?.remove();
  }
  if (!review) return;
  const gallery = $("gallery");
  const photoCard = gallery.querySelector('[data-photo-id="' + review.id + '"]');
  const groupCard = state.filter === "all" && $("group-similar").checked && review.group_id != null
    ? gallery.querySelector('[data-group-id="' + review.group_id + '"]') : null;
  const card = photoCard || groupCard;
  if (card) {
    card.classList.add("last-reviewed");
    const badge = el("span", photoCard ? "마지막으로 본 사진" : "마지막으로 본 그룹", "tag last-reviewed-tag");
    badge.title = review.name;
    card.querySelector(".labels").prepend(badge);
  }
}

function reviewPhoto(item, groupPhotos) {
  showDetails([item], undefined, undefined, undefined, groupPhotos);
  const position = {id:item.id, root:state.root, filter:state.filter,
    sort:$("sort").value, q:$("search").value};
  setReview({...position, name:item.name, group_id:item.group_id});
  reviewWrite = reviewWrite.then(async () => {
    await api("review-position", position);
  }).catch(error => message(error.message));
}

$("review-resume").addEventListener("click", safe(async () => {
  const review = state.review;
  if (!review) return;
  setFilter(Object.hasOwn(names, review.filter) ? review.filter : "all");
  $("sort").value = ["name","base","preference","rating"].includes(review.sort) ? review.sort : "rating";
  $("search").value = review.q || "";
  let items = await loadPhotos(review.id);
  if (!items) {
    setFilter("all");
    $("search").value = "";
    $("group-similar").checked = $("hide-reviewed").checked = false;
    items = await loadPhotos(review.id);
  }
  const item = items?.find(photo => photo.id === review.id);
  if (item) {
    $("gallery").querySelector('[data-photo-id="' + item.id + '"]').scrollIntoView({block:"center"});
    showDetails([item]);
  } else {
    message("마지막으로 본 사진을 찾을 수 없습니다.");
  }
}));

function card(item) {
  const article = el("article", undefined, "card" + (item.error ? " error-card" : ""));
  if (item.error) {
    article.append(el("strong", item.name), el("p", item.error));
    return article;
  }
  article.dataset.photoId = item.id;
  if (item.group_id != null) article.dataset.groupId = item.group_id;
  const open = button("", () => reviewPhoto(item), "photo-open");
  open.setAttribute("aria-label", item.name + " 상세");
  const image = el("img");
  image.src = "/image/" + item.id + "/thumb";
  image.alt = item.name;
  image.loading = "lazy";
  open.append(image);
  const pick = el("label", undefined, "pick-label");
  const input = el("input", undefined, "pick-compare");
  input.type = "checkbox";
  input.checked = comparing.has(item.id);
  input.setAttribute("aria-label", item.name + " 비교 선택");
  input.addEventListener("change", () => {
    if (input.checked && comparing.size < 3) comparing.set(item.id, item);
    else if (input.checked) {input.checked = false; message("한 번에 최대 3장까지 비교할 수 있습니다.");}
    else comparing.delete(item.id);
    compareCount();
  });
  pick.append(input);
  const meta = el("div", undefined, "photo-meta");
  const title = el("strong", item.name);
  title.title = item.name;
  const rating = el("span", item.rating?.toFixed(1) ?? "—", "rating");
  rating.title = "종합 점수 / 100";
  const labels = el("div", undefined, "labels");
  if (item.group_count > 1) {
    labels.append(button("유사 " + item.group_count + "장", safe(() => openGroup(item.group_id, 1)), "tag"));
    if (item.recommended) labels.append(el("span", "추천", "tag good"));
    if (item.reviewed_group_count) labels.append(el("span", "확인 " + item.reviewed_group_count + "/" + item.group_count, "tag"));
  }
  if (item.usage && state.filter === item.usage.type) {
    labels.append(el("span", item.usage.reason, item.usage.type === "unusable" ? "tag caution" : "tag good"));
  }
  if (item.reviewed) labels.append(el("span", "본 사진", "tag active"));
  if (item.exact_count > 1) labels.append(el("span", "동일 " + item.exact_count + "장", "tag"));
  if (item.decision !== "pending") labels.append(el("span", names[item.decision], "tag active"));
  meta.append(title, rating, labels);
  article.append(open, pick, meta);
  return article;
}

async function loadPhotos(locate) {
  const serial = ++state.request;
  const params = new URLSearchParams({filter:state.filter,page:state.page,sort:$("sort").value,q:$("search").value});
  const grouped = state.filter === "all" && $("group-similar").checked;
  if (grouped) params.set("grouped", "1");
  if (state.filter === "all" && $("hide-reviewed").checked) params.set("unseen", "1");
  if (locate !== undefined) params.set("locate", locate);
  const data = await api("photos?" + params);
  if (state.request !== serial || data.page === null) return;
  $("title").textContent = names[state.filter];
  $("gallery").replaceChildren(...data.items.map(card));
  setReview(state.review);
  const empty = data.items.length === 0;
  $("empty").hidden = !empty;
  $("empty-title").textContent = state.root ? "표시할 사진이 없습니다" : "사진 선별을 시작하세요";
  $("empty-description").textContent = state.root ? "검색어나 필터를 바꿔 보세요." : "테스트할 사진이 들어 있는 폴더를 지정하세요.";
  $("empty-scan").hidden = Boolean(state.root);
  const pages = Math.max(1, Math.ceil(data.total / data.size));
  state.page = data.page;
  state.galleryItems = data.items;
  state.galleryTotal = data.total;
  state.pageSize = data.size;
  updateReviewNavigation();
  $("pagination").hidden = pages <= 1;
  $("page").textContent = state.page + " / " + pages + " · " + data.total + (grouped ? "그룹" : "장");
  $("prev").disabled = state.page <= 1;
  $("next").disabled = $("last").disabled = state.page >= pages;
  $("page-number").max = pages;
  $("page-number").value = state.page;
  return data.items;
}

const activeHuds = new Set();
const reviewObservers = new Set();
const reviewViewports = new WeakMap();

function photoViewer(item, savedView) {
  const viewer = el("div", undefined, "photo-viewer");
  const viewport = el("div", undefined, "photo-viewport");
  viewport.tabIndex = 0;
  viewport.setAttribute("role", "group");
  viewport.setAttribute("aria-label", item.name + " 미리보기 · +와 -로 확대·축소, 방향키로 이동, 0으로 화면 맞춤");
  viewport.title = "휠로 확대·축소 · 두 번 클릭으로 확대 또는 화면 맞춤";
  const image = el("img", undefined, "detail-media");
  const imageUrl = "/image/" + item.id + "/";
  image.alt = item.name;
  image.draggable = false;

  const controls = el("div", undefined, "zoom-controls");
  const value = el("output", "1.0×");
  const minus = button("−", () => zoom(scale / 1.25));
  const plus = button("+", () => zoom(scale * 1.25));
  const fit = button("화면 맞춤", () => zoom(1));
  minus.dataset.reviewZoom = "out";
  plus.dataset.reviewZoom = "in";
  fit.dataset.reviewZoom = "fit";
  minus.setAttribute("aria-label", "사진 축소");
  plus.setAttribute("aria-label", "사진 확대");
  const native = button("원본 100%", safe(async () => {
    native.disabled = true;
    native.textContent = "원본 읽는 중…";
    try {
      if (!nativeLoaded) {
        const full = new Image();
        await new Promise((resolve, reject) => {
          full.onload = resolve;
          full.onerror = () => reject(Error("원본을 불러오지 못했습니다. 파일 상태를 확인해 주세요."));
          full.src = imageUrl + "native";
        });
        if (!viewer.isConnected) return;
        nativeLoaded = true;
        image.src = full.src;
        await image.decode();
      }
      if (!viewer.isConnected) return;
      const fitScale = Math.min(viewport.clientWidth / image.naturalWidth, viewport.clientHeight / image.naturalHeight);
      maxScale = Math.max(6, 1 / fitScale);
      zoom(1 / fitScale);
      render();
    } finally {
      native.disabled = false;
      native.textContent = "원본 100%";
    }
  }));
  native.title = "원본 해상도 1픽셀을 화면 1픽셀로 표시합니다. RAW는 전체 디코딩하므로 시간이 걸릴 수 있습니다.";
  controls.append(minus, value, plus, fit, native);
  viewport.append(image);
  viewer.append(viewport, controls);

  let scale = 1;
  let x = 0;
  let y = 0;
  let drag = null;
  let loadingDetail = false;
  let nativeLoaded = false;
  let maxScale = 6;
  const clamp = (n, min, max) => Math.min(max, Math.max(min, n));

  function render() {
    const width = viewport.clientWidth;
    const height = viewport.clientHeight;
    if (image.naturalWidth && width && height) {
      const fitScale = Math.min(width / image.naturalWidth, height / image.naturalHeight);
      const boundsX = Math.max(0, (image.naturalWidth * fitScale * scale - width) / 2);
      const boundsY = Math.max(0, (image.naturalHeight * fitScale * scale - height) / 2);
      x = clamp(x, -boundsX, boundsX);
      y = clamp(y, -boundsY, boundsY);
    }
    image.style.transform = "translate(" + x + "px," + y + "px) scale(" + scale + ")";
    renderHud();
    viewport.classList.toggle("zoomed", scale > 1);
    value.textContent = scale.toFixed(1) + "×";
    minus.disabled = fit.disabled = scale <= 1;
    plus.disabled = scale >= maxScale;
  }

  let hud = null;
  let detectedFaces = [];
  let selectedFace = 0;
  let allFaces = false;
  const faceDetails = new Map();
  const evidencePath = "photos/" + item.id + "/evidence";
  const selectFace = safe(async (index, focus = true) => {
    selectedFace = index;
    renderHud();
    if (focus) viewport.focus({preventScroll:true});
    if (faceDetails.has(index)) return;
    const result = await api(evidencePath + "?face=" + index);
    faceDetails.set(index, result.detail);
    if (selectedFace === index && viewport.isConnected) renderHud();
  });
  if (item.data.faces > 0 || item.usage?.type === "ready") {
    const note = el("span", "평가 영역 불러오는 중", "evidence-legend");
    controls.append(note);
    api(evidencePath).then(result => {
      if (!viewport.isConnected) return;
      if (!result.faces.length) {
        note.textContent = "얼굴 위치 미검출";
        return;
      }
      detectedFaces = result.faces;
      hud = FaceHud.attach(image, { view: () => ({ x, y, scale }) });
      activeHuds.add(hud);
      const colors = [["시안","#5EF2FF"],["민트","#7CFFB2"],["앰버","#FFC24B"],["핑크","#FF6AD5"]];
      const palette = el("div", undefined, "fhud-palette");
      palette.setAttribute("aria-label", "얼굴 표시 색상");
      for (const [label, accent] of colors) {
        const swatch = button("", () => {
          hud.setAccent(accent);
          for (const member of palette.children) member.setAttribute("aria-pressed", member === swatch);
        });
        swatch.setAttribute("aria-label", label);
        swatch.setAttribute("aria-pressed", accent === colors[0][1]);
        swatch.style.backgroundColor = accent;
        palette.append(swatch);
      }
      const hudToggle = button("HUD ON", () => {
        state.hudVisible = state.hudVisible === false;
        const visible = state.hudVisible;
        viewport.classList.toggle("review-hud-hidden", !visible);
        hudToggle.setAttribute("aria-pressed", visible);
        hudToggle.textContent = visible ? "HUD ON" : "HUD OFF";
      });
      hudToggle.dataset.hudToggle = "";
      const visible = state.hudVisible !== false;
      viewport.classList.toggle("review-hud-hidden", !visible);
      hudToggle.setAttribute("aria-pressed", visible);
      hudToggle.textContent = visible ? "HUD ON" : "HUD OFF";
      const hudControls = el("div", undefined, "review-hud-controls");
      hudControls.append(hudToggle);
      if (detectedFaces.length > 1) {
        const toggle = button("전체 얼굴 보기", () => {
          allFaces = !allFaces;
          toggle.setAttribute("aria-pressed", allFaces);
          if (!allFaces) selectedFace = 0;
          renderHud();
        });
        toggle.dataset.allFaces = "";
        toggle.setAttribute("aria-pressed", "false");
        hudControls.append(toggle);
      }
      hudControls.append(palette);
      note.replaceWith(hudControls);
      selectFace(0, false);
    }).catch(() => { note.textContent = "평가 영역을 불러오지 못했습니다."; });
  }

  function renderHud() {
    if (!hud || !image.naturalWidth) return;
    const width = image.naturalWidth, height = image.naturalHeight;
    const faces = allFaces ? detectedFaces : detectedFaces.slice(0, 1);
    hud.update(faces.map((face, index) => {
      const [x, y, w, h] = face.box;
      const compact = index !== selectedFace;
      const detail = compact ? null : faceDetails.get(index);
      return {
        box: {x:x * width, y:y * height, w:w * width, h:h * height},
        eyes: detail?.eyes.map(([ex, ey]) => ({x:ex * width, y:ey * height})),
        eyesOpen: detail?.eyes_open,
        showEyeStatus: true,
        sharpness: detail?.focus == null ? null : detail.focus / 100,
        score: face.confidence,
        compact,
        onSelect: allFaces ? () => selectFace(index) : null
      };
    }));
  }

  function zoom(next, px = 0, py = 0) {
    const target = clamp(next, 1, maxScale);
    if (target === scale) return;
    x = target === 1 ? 0 : px + (x - px) * target / scale;
    y = target === 1 ? 0 : py + (y - py) * target / scale;
    scale = target;
    if (scale > 1 && !loadingDetail && !nativeLoaded) {
      loadingDetail = true;
      const larger = new Image();
      larger.onload = () => {
        if (!viewer.isConnected || nativeLoaded) return;
        image.src = larger.src;
      };
      larger.onerror = () => { loadingDetail = false; };
      larger.src = imageUrl + "detail";
    }
    render();
  }

  function zoomAt(event, factor) {
    const rect = viewport.getBoundingClientRect();
    zoom(scale * factor, event.clientX - rect.left - rect.width / 2,
      event.clientY - rect.top - rect.height / 2);
  }

  viewport.addEventListener("wheel", event => {
    if (event.ctrlKey || !event.deltaY) return;
    event.preventDefault();
    zoomAt(event, event.deltaY < 0 ? 1.2 : 1 / 1.2);
  }, {passive:false});
  viewport.addEventListener("dblclick", event => {
    if (scale > 1) zoom(1);
    else zoomAt(event, 2);
  });
  viewport.addEventListener("keydown", event => {
    const pan = {ArrowLeft:[48,0], ArrowRight:[-48,0], ArrowUp:[0,48], ArrowDown:[0,-48]};
    if (!state.comparison && !event.ctrlKey && !event.altKey && !event.metaKey && scale > 1 && pan[event.key]) {
      x += pan[event.key][0];
      y += pan[event.key][1];
      render();
    } else return;
    event.preventDefault();
  });
  viewport.addEventListener("pointerdown", event => {
    if (scale <= 1 || event.button !== 0 || drag) return;
    drag = {id:event.pointerId, x:event.clientX, y:event.clientY};
    viewport.setPointerCapture(event.pointerId);
    viewport.classList.add("dragging");
  });
  viewport.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    x += event.clientX - drag.x;
    y += event.clientY - drag.y;
    drag.x = event.clientX;
    drag.y = event.clientY;
    render();
  });
  viewport.addEventListener("lostpointercapture", () => {
    drag = null;
    viewport.classList.remove("dragging");
  });
  viewport.addEventListener("focus", render);
  const root = state.root;
  if (!item.reviewed) {
    let visible = false;
    const markReviewed = () => {
      if (!visible || !image.naturalWidth || !viewport.isConnected || !$("details").open) return;
      observer.disconnect();
      reviewObservers.delete(observer);
      item.reviewed = true;
      state.reviewChanged = true;
      reviewedWrite = reviewedWrite.then(() => api("reviewed-photo", {id:item.id, root}))
        .catch(error => {
          item.reviewed = false;
          message(error.message);
        });
    };
    const observer = new IntersectionObserver(entries => {
      visible = entries[0].intersectionRatio >= .35;
      markReviewed();
    }, {threshold:.35});
    reviewObservers.add(observer);
    observer.observe(viewport);
    image.addEventListener("load", markReviewed);
  }
  reviewViewports.set(viewport, () => ({ scale, x, y }));
  image.addEventListener("load", () => {
    if (savedView) {
      const restored = savedView;
      savedView = null;
      zoom(restored.scale);
      x = restored.x;
      y = restored.y;
    }
    render();
  });
  image.src = imageUrl + "preview";
  render();
  return viewer;
}

function scoreGauge(label, value, minimum, tone = "") {
  const gauge = el("div", undefined, "review-gauge " + tone);
  const row = el("div", undefined, "review-gauge-label");
  row.append(el("span", label), el("strong", value == null ? "미평가" :
    value.toFixed(1) + (minimum == null ? "" : " / " + minimum)));
  const track = el("div", undefined, "review-track");
  const fill = el("i");
  fill.style.width = Math.max(0, Math.min(100, value ?? 0)) + "%";
  track.append(fill);
  if (minimum != null) {
    const marker = el("em");
    marker.style.left = minimum + "%";
    track.append(marker);
  }
  gauge.append(row, track);
  return gauge;
}

function evidencePanel(item) {
  const panel = el("section", undefined, "review-criteria");
  panel.append(el("h3", "판단 근거"));
  for (const [key, label, minimum] of [["sharpness","전체 선명도",78],["eyes","눈 상태·초점",72],
    ["visibility","얼굴 가시성",78],["light","전체 조명",80],["color","전체 색감",83],["composition","구도",72]]) {
    panel.append(scoreGauge(label, item.data.metrics[key], minimum, "passed"));
  }
  return panel;
}

async function renderReviewStrip(container, item) {
  if (item.group_count < 2) return;
  let photos = state.detailGroup;
  if (!photos) {
    const groupPath = "photos?group=" + item.group_id;
    const first = await api(groupPath);
    const pages = [];
    for (let page = 2; page <= Math.ceil(first.total / first.size); page++) {
      pages.push(api(groupPath + "&page=" + page));
    }
    photos = first.items.concat(...(await Promise.all(pages)).map(chunk => chunk.items));
  }
  if (!container.isConnected) return;
  state.detailGroup = photos;
  updateReviewNavigation();
  const strip = el("div", undefined, "review-strip");
  for (const member of photos) {
    const current = member.id === item.id;
    const tile = button("", () => reviewPhoto(member, photos), "review-thumb");
    tile.setAttribute("aria-label", member.name + " 상세 열기");
    if (current) tile.setAttribute("aria-current", "true");
    const image = el("img");
    image.src = "/image/" + member.id + "/thumb";
    image.loading = "lazy";
    image.alt = "";
    const caption = el("span", undefined, "review-thumb-caption");
    caption.append(el("span", member.name), el("strong", member.rating?.toFixed(1) || "—"));
    tile.append(image, caption);
    strip.append(tile);
  }
  container.append(el("h3", "같은 유사 그룹 · 점수순"), strip);
  const current = strip.querySelector("[aria-current]");
  if (current) strip.scrollLeft = Math.max(0, current.offsetLeft - strip.offsetLeft);
}

function detailCard(item, savedView) {
  const node = el("article", undefined, "detail-item");
  const data = item.data;
  const main = el("section", undefined, "review-main");
  main.append(photoViewer(item, savedView));
  if (item.group_count > 1 && state.detail.length === 1) {
    const strip = el("section", undefined, "review-group");
    main.append(strip);
    safe(() => renderReviewStrip(strip, item))();
  }

  const panel = el("section", undefined, "review-side");
  if (state.detail.length > 1) panel.append(el("h3", item.name, "review-file"));
  if (item.usage) {
    const verdict = el("div", undefined, "review-verdict " + item.usage.type);
    verdict.append(el("strong", names[item.usage.type]), el("span", item.usage.reason));
    panel.append(verdict);
  }
  const scores = el("div", undefined, "review-scores");
  const total = el("div", undefined, "review-total");
  total.append(el("span", "종합"), el("strong", item.rating?.toFixed(1) || "—"), el("small", " / 100"));
  const bars = el("div", undefined, "review-score-bars");
  bars.append(scoreGauge("기본", item.base), scoreGauge("취향", item.preference, null, "taste"));
  scores.append(total, bars);
  panel.append(scores);

  const decisions = el("div", undefined, "review-decisions");
  const actions = el("div", undefined, "review-actions");
  const votes = el("div", undefined, "review-votes");
  votes.setAttribute("aria-label", "취향 평가");
  const submit = body => safe(async () => {
    if (state.savingDecision) return;
    state.savingDecision = true;
    const index = reviewListPosition();
    const current = state.detail;
    const page = state.page;
    node.querySelectorAll(".review-decisions button,.review-actions button,.review-votes button")
      .forEach(control => { control.disabled = true; });
    try {
      await api("photos/" + item.id, body);
      Object.assign(item, body);
      if (state.reviewBack?.item.id === item.id) Object.assign(state.reviewBack.item, body);
      await refreshStatus();
      const items = await loadPhotos();
      if (items && $("details").open && state.detail === current && index >= 0 &&
          !items.some(photo => photo.id === item.id)) {
        const next = items[state.page < page ? items.length - 1 : Math.min(index, items.length - 1)];
        if (next) reviewPhoto(next);
        else $("details").close();
      }
    } finally {
      state.savingDecision = false;
      refreshControls();
    }
  });
  function refreshControls() {
    decisions.replaceChildren(...[["selected","P"],["hold","U"],["excluded","X"]].map(([key,shortcut]) => {
      const action = button(names[key], submit({decision:key}), key);
      action.dataset.decision = key;
      action.append(el("small", shortcut));
      action.setAttribute("aria-pressed", item.decision === key);
      return action;
    }));
    const pending = button("미분류", submit({decision:"pending"}));
    pending.setAttribute("aria-pressed", item.decision === "pending");
    actions.replaceChildren(pending);
    if (item.group_count > 1) actions.append(button("유사 사진 비교", safe(() => openGroup(item.group_id, 1, item))));
    votes.replaceChildren(...[[1,"선호"],[-1,"비선호"],[0,"평가 지우기"]].map(([vote,label]) => {
      const action = button(label, submit({vote}));
      action.setAttribute("aria-pressed", item.vote === vote);
      return action;
    }));
  }
  refreshControls();
  panel.append(decisions, actions, votes);
  if (item.usage?.type === "ready") panel.append(evidencePanel(item));

  const grid = el("div", undefined, "metrics");
  for (const [key, [label]] of Object.entries(metrics)) {
    const line = el("div", undefined, "metric");
    const value = data.metrics[key];
    const unavailable = key === "compression" && data.raw ? "해당 없음 (RAW)" : "미평가";
    line.append(el("span", label), el("strong", value == null ? unavailable : value.toFixed(1)));
    grid.append(line);
  }
  const method = data.aesthetic_mode === "siglip-v2.5" ?
    "SigLIP V2.5 " + data.aesthetic_raw.toFixed(2) + " / 10" : "기본 미적 추정";
  panel.append(el("h3", "세부 지표"), grid,
    el("p", data.width + "×" + data.height + " · " + data.face_note + " · " + method, "detail-note"));
  node.append(main, panel);
  return node;
}

function clearPhotoHuds() {
  for (const hud of activeHuds) hud.destroy();
  activeHuds.clear();
  for (const observer of reviewObservers) observer.disconnect();
  reviewObservers.clear();
}

$("details").addEventListener("close", () => {
  if (!$("details").open) {
    clearPhotoHuds();
    state.reviewBack = null;
    state.comparison = null;
    $("detail-content").replaceChildren();
    if (state.reviewChanged) {
      state.reviewChanged = false;
      safe(async () => { await reviewedWrite; await loadPhotos(); })();
    }
  }
});

function closeReview() {
  const previous = state.reviewBack;
  if (!previous) {
    $("details").close();
    return;
  }
  state.reviewBack = null;
  showDetails([previous.item], undefined, undefined, previous.view, previous.groupPhotos);
  $("details").scrollTop = previous.scroll;
  const compare = $("detail-content").querySelector(".review-actions button:last-child");
  compare?.focus({preventScroll:true});
}

$("review-back").addEventListener("click", closeReview);
$("review-close").addEventListener("click", closeReview);
$("details").addEventListener("cancel", event => {
  event.preventDefault();
  closeReview();
});

function showDetails(items, title, group, savedView, groupPhotos) {
  clearPhotoHuds();
  const content = $("detail-content");
  $("dialog-title").textContent = title || (items.length === 1 ? items[0].name : "선택한 사진 비교");
  content.classList.toggle("single", items.length === 1);
  state.detail = items;
  state.detailGroup = groupPhotos || null;
  state.preferDetailGroup = Boolean(groupPhotos);
  state.comparison = group || (items.length > 1 ? {page:1, total:items.length} : null);
  const cards = items.map(item => detailCard(item, savedView));
  content.replaceChildren(...cards);
  if (state.comparison) {
    cards.forEach((card, index) => {
      card.addEventListener("pointerdown", () => activateComparisonCard(index));
      card.addEventListener("focusin", () => activateComparisonCard(index));
    });
    const source = items.findIndex(item => item.id === state.reviewBack?.item.id);
    activateComparisonCard(source < 0 ? 0 : source);
  }
  $("review-back").textContent = state.reviewBack ? "← 사진으로" : "← 목록으로";
  $("review-eyebrow").textContent = items.length === 1 && items[0].group_count > 1 ?
    "사진 검토 · 유사 그룹 " + items[0].group_count + "장" : "사진 검토";
  updateReviewNavigation();
  $("details").scrollTop = 0;
  $("group-prev").hidden = !group || group.page <= 1;
  $("group-next").hidden = !group || group.page * 3 >= group.total;
  if (!$("details").open) $("details").showModal();
}

function activateComparisonCard(index) {
  state.comparisonIndex = index;
  Array.from($("detail-content").children).forEach((card, position) => {
    const current = position === index;
    card.classList.toggle("review-active", current);
    if (current) card.setAttribute("aria-current", "true");
    else card.removeAttribute("aria-current");
  });
  updateReviewNavigation();
}

function reviewListPosition() {
  if (state.detail.length !== 1) return -1;
  return (state.galleryItems || []).findIndex(item => item.id === state.detail[0].id);
}

function reviewGroupPosition() {
  if (state.detail.length !== 1 || !state.detailGroup ||
      (!state.preferDetailGroup && reviewListPosition() >= 0)) return -1;
  return state.detailGroup.findIndex(item => item.id === state.detail[0].id);
}

function updateReviewNavigation() {
  if (state.comparison) {
    const position = (state.comparison.page - 1) * 3 + state.comparisonIndex + 1;
    $("review-index").textContent = position + " / " + state.comparison.total;
    $("review-prev").disabled = position <= 1;
    $("review-next").disabled = position >= state.comparison.total;
    return;
  }
  const groupIndex = reviewGroupPosition();
  const index = reviewListPosition();
  const position = groupIndex >= 0 ? groupIndex + 1 :
    index < 0 ? 0 : (state.page - 1) * state.pageSize + index + 1;
  const total = groupIndex >= 0 ? state.detailGroup.length : state.galleryTotal;
  $("review-index").textContent = position ? position + " / " + total : "";
  $("review-prev").disabled = position <= 1;
  $("review-next").disabled = !position || position >= total;
}

async function moveReview(direction) {
  if (state.comparison) {
    const index = state.comparisonIndex + direction;
    const card = $("detail-content").children[index];
    if (card) {
      activateComparisonCard(index);
      card.querySelector(".photo-viewport").focus({preventScroll:true});
      card.scrollIntoView({block:"nearest", inline:"nearest"});
    } else {
      const groupButton = $("group-" + (direction < 0 ? "prev" : "next"));
      if (!groupButton.hidden) groupButton.click();
    }
    return;
  }
  const groupIndex = reviewGroupPosition();
  if (groupIndex >= 0) {
    const item = state.detailGroup[groupIndex + direction];
    if (item) reviewPhoto(item, state.detailGroup);
    return;
  }
  const index = reviewListPosition();
  if (index < 0 || $("review-" + (direction < 0 ? "prev" : "next")).disabled) return;
  let item = state.galleryItems[index + direction];
  if (!item) {
    state.page += direction;
    const photos = await loadPhotos();
    if (!$("details").open || !photos?.length) return;
    item = direction < 0 ? photos.at(-1) : photos[0];
  }
  reviewPhoto(item);
}

$("review-prev").addEventListener("click", safe(() => moveReview(-1)));
$("review-next").addEventListener("click", safe(() => moveReview(1)));
const reviewDecisions = new Map([["KeyP","selected"],["KeyU","hold"],["KeyX","excluded"]]);

function reviewZoomKey(event) {
  if (["Equal","NumpadAdd"].includes(event.code) || ["+","="].includes(event.key)) return "in";
  if (["Minus","NumpadSubtract"].includes(event.code) || event.key === "-") return "out";
  if (["Digit0","Numpad0","Home"].includes(event.code) || ["0","Home"].includes(event.key)) return "fit";
  return null;
}

document.addEventListener("keydown", event => {
  if (!$("details").open || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey ||
      event.target.closest?.("input, textarea, select, [contenteditable]")) return;

  const card = $("detail-content").children[state.comparison ? state.comparisonIndex : 0];
  const decision = reviewDecisions.get(event.code);
  const zoom = reviewZoomKey(event);
  let action;
  if (event.key === "Escape") {
    event.preventDefault();
    closeReview();
    return;
  }
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    const direction = event.key === "ArrowLeft" ? "prev" : "next";
    action = $("review-" + direction);
  } else if (card && decision && !event.repeat) {
    action = card.querySelector('[data-decision="' + decision + '"]');
  } else if (card && event.code === "KeyH" && !event.repeat) {
    action = card.querySelector("[data-hud-toggle]");
  } else if (zoom) {
    action = card?.querySelector('[data-review-zoom="' + zoom + '"]');
  }
  if (action) {
    event.preventDefault();
    action.click();
  }
});

async function openGroup(id, page, sourceItem) {
  const viewport = sourceItem && $("detail-content").querySelector(".photo-viewport");
  const view = viewport && reviewViewports.get(viewport)?.();
  const scroll = $("details").scrollTop;
  const groupPhotos = sourceItem && reviewGroupPosition() >= 0 ? state.detailGroup : null;
  const current = state.detail;
  const sourcePage = Math.floor((page - 1) / 12) + 1;
  const data = await api("photos?group=" + id + "&page=" + sourcePage);
  const start = ((page - 1) % 12) * 3;
  const items = data.items.slice(start, start + 3);
  if (!items.length || (sourceItem && (!$("details").open || state.detail !== current))) return;
  if (sourceItem && !state.reviewBack) state.reviewBack = {item:sourceItem, view, scroll, groupPhotos};
  state.group = id;
  state.groupPage = page;
  const previousPage = state.comparison?.page;
  showDetails(items, "유사 사진 비교 · " + data.total + "장", {page,total:data.total});
  if (!sourceItem && previousPage && page !== previousPage) {
    activateComparisonCard(page < previousPage ? items.length - 1 : 0);
  }
}

function openScan() {
  $("scan").hidden = false;
  $("folder").value ||= state.root || "";
  $("folder").focus();
}

$("scan-toggle").addEventListener("click", () => {
  if ($("scan").hidden) openScan(); else $("scan").hidden = true;
});
$("empty-scan").addEventListener("click", openScan);
$("scan").addEventListener("submit", safe(async event => {
  event.preventDefault();
  await api("scan", {path:$("folder").value.trim(),ai:$("ai").checked});
  comparing.clear();
  compareCount();
  setFilter("all");
  $("search").value = "";
  $("scan").hidden = true;
  await refreshStatus();
}));
$("libraries").addEventListener("change", safe(async event => {
  await api("library", {root:event.target.value});
  comparing.clear();
  compareCount();
  setFilter("all");
  await refreshStatus();
  await loadPhotos();
}));
$("filters").addEventListener("click", safe(async event => {
  const button = event.target.closest("[data-filter]");
  if (button) {setFilter(button.dataset.filter); await loadPhotos();}
}));
$("sort").addEventListener("change", safe(async () => {state.page = 1; await loadPhotos();}));
for (const id of ["group-similar", "hide-reviewed"]) {
  $(id).addEventListener("change", safe(async () => { state.page = 1; await loadPhotos(); }));
}
$("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(safe(async () => {state.page = 1; await loadPhotos();}), 180);
});
async function goToPage(page) {
  const last = Number($("page-number").max);
  state.page = Math.min(last, Math.max(1, page));
  await loadPhotos();
  $("title").scrollIntoView({block:"center"});
}
$("prev").addEventListener("click", safe(() => goToPage(state.page - 1)));
$("next").addEventListener("click", safe(() => goToPage(state.page + 1)));
$("last").addEventListener("click", safe(() => goToPage(Number($("page-number").max))));
$("page-form").addEventListener("submit", safe(async event => {
  event.preventDefault();
  await goToPage($("page-number").valueAsNumber);
}));
$("compare").addEventListener("click", () => showDetails([...comparing.values()]));
$("group-prev").addEventListener("click", safe(() => openGroup(state.group, state.groupPage - 1)));
$("group-next").addEventListener("click", safe(() => openGroup(state.group, state.groupPage + 1)));
$("train").addEventListener("click", safe(async () => {
  $("train").disabled = true;
  try {
    await api("train", {});
    comparing.clear();
    compareCount();
    message("취향 모델을 다시 학습했습니다.");
    await loadPhotos();
  } finally {await refreshStatus();}
}));
$("export").addEventListener("click", safe(async () => {
  $("export").disabled = true;
  try {
    await api("export", {destination:$("export-directory").value.trim() || null});
  } finally {await refreshStatus();}
}));
for (const [buttonId, inputId] of [["folder-browse", "folder"], ["export-browse", "export-directory"]]) {
  $(buttonId).addEventListener("click", safe(async () => {
    $(buttonId).disabled = true;
    try {
      const result = await api("pick-folder", {initial:$(inputId).value || state.root || ""});
      if (result.path) $(inputId).value = result.path;
    } finally { $(buttonId).disabled = false; }
  }));
}
$("cancel-job").addEventListener("click", safe(async () => {
  await api("cancel", {});
  await refreshStatus();
}));
$("open-export").addEventListener("click", safe(() => api("open-export", {})));
$("shutdown").addEventListener("click", safe(async () => {
  if (!confirm("진행 중인 작업은 안전하게 중단하고 Keeper를 완전히 종료합니다.")) return;
  await api("shutdown", {});
  clearTimeout(statusTimer);
  document.querySelectorAll("button,input,select").forEach(node => {node.disabled = true;});
  message("종료 요청을 보냈습니다. 진행 중인 작업 정리 후 종료됩니다. 이 창을 닫아도 됩니다.", true);
}));
safe(async () => {await refreshStatus(); await loadPhotos();})();
