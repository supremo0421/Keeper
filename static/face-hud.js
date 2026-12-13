/**
 * face-hud.js — 얼굴 인식 HUD 오버레이 (A · 홀로 브래킷 + 6B 엔드캡 아이 캡슐)
 *
 * 사용법:
 *   const hud = FaceHud.attach(imgElement, { accent: '#5EF2FF' });
 *   hud.update([
 *     {
 *       box:  { x: 1630, y: 875, w: 280, h: 330 },   // 원본 이미지 픽셀 기준
 *       eyes: [{ x: 1715, y: 1010 }, { x: 1795, y: 1010 }], // 없으면 생략
 *       score: 0.984,        // 0~1, 선택
 *       eyesOpen: true,      // 선택
 *       sharpness: 0.8       // 0~1, 선택 (5칸 막대)
 *     }
 *   ]);
 *   hud.setAccent('#FFC24B');
 *   hud.destroy();
 *
 * - 좌표는 모두 원본 이미지(naturalWidth/Height) 기준. 화면 크기·object-fit: contain/cover 자동 보정.
 * - img의 부모 요소가 오버레이의 기준이 되므로, 부모에 position: relative가 없으면 자동으로 붙입니다.
 * - 오버레이는 pointer-events: none이라 클릭을 가로채지 않습니다.
 */
(function (global) {
  'use strict';

  function el(tag, cls, parent) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (parent) parent.appendChild(e);
    return e;
  }

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  // 화면에 실제로 그려진 이미지 영역 (object-fit 보정) — 부모 기준 좌표
  function contentRect(img) {
    const nw = img.naturalWidth, nh = img.naturalHeight;
    const cw = img.clientWidth, ch = img.clientHeight;
    const fit = getComputedStyle(img).objectFit;
    let w = cw, h = ch;
    if (nw && nh && (fit === 'contain' || fit === 'cover' || fit === 'scale-down')) {
      const r = fit === 'cover'
        ? Math.max(cw / nw, ch / nh)
        : Math.min(cw / nw, ch / nh, fit === 'scale-down' ? 1 : Infinity);
      w = nw * r; h = nh * r;
    }
    return {
      left: img.offsetLeft + (cw - w) / 2,
      top: img.offsetTop + (ch - h) / 2,
      width: w, height: h,
      scale: nw ? w / nw : 1,
      clipW: cw, clipH: ch
    };
  }

  function attach(img, opts) {
    opts = opts || {};

    const parent = img.parentElement;
    if (getComputedStyle(parent).position === 'static') parent.style.position = 'relative';

    const root = el('div', 'fhud', parent);
    if (opts.accent) root.style.setProperty('--a', opts.accent);
    let faces = [];

    function render() {
      const r = contentRect(img);
      // 오버레이는 img 요소 영역에 맞추고(cover 시 넘친 부분 잘림), 내부 좌표는 이미지 기준으로 오프셋
      root.style.left = img.offsetLeft + 'px';
      root.style.top = img.offsetTop + 'px';
      root.style.width = r.clipW + 'px';
      root.style.height = r.clipH + 'px';
      const view = opts.view?.() ?? { x: 0, y: 0, scale: 1 };
      const ox = (r.clipW - r.width * view.scale) / 2 + view.x;
      const oy = (r.clipH - r.height * view.scale) / 2 + view.y;
      const s = r.scale * view.scale;
      root.textContent = '';

      if (opts.status !== false) {
        const st = el('div', 'fhud-status', root);
        el('span', 'fhud-dot', st);
        st.insertAdjacentHTML('beforeend',
          `<span>FACE TRACK</span><span class="fhud-separator">·</span><b>${faces.length} DETECTED</b>` +
          (faces.some(f => f.eyes && f.eyes.length === 2) ? `<span class="fhud-separator">·</span><span>EYE AF</span>` : ''));
      }

      faces.forEach((f, i) => {
        const bx = ox + f.box.x * s, by = oy + f.box.y * s, bw = f.box.w * s, bh = f.box.h * s;

        // 얼굴 박스 + 모서리 브래킷 + 스캔 라인
        const interactive = typeof f.onSelect === 'function';
        const box = el(interactive ? 'button' : 'div', f.compact ? 'fhud-outline' : 'fhud-box', root);
        if (interactive) {
          box.type = 'button';
          box.classList.add('fhud-selectable');
          box.setAttribute('aria-label', '얼굴 ' + (i + 1) + ' 선택');
          box.setAttribute('aria-pressed', !f.compact);
          box.addEventListener('pointerdown', event => event.stopPropagation());
          box.addEventListener('click', f.onSelect);
        }
        Object.assign(box.style, { left: bx + 'px', top: by + 'px', width: bw + 'px', height: bh + 'px' });
        if (f.compact) return;
        box.style.setProperty('--bl', clamp(bw * 0.2, 8, 28) + 'px');
        ['tl', 'tr', 'bl', 'br'].forEach(c => el('div', 'fhud-c ' + c, box));
        if (opts.scan !== false) el('div', 'fhud-scan', box);

        // 6B 엔드캡 아이 캡슐 — 두 눈 간격·기울기에 맞춰 크기/회전
        if (f.eyes && f.eyes.length === 2) {
          const [a, b] = f.eyes[0].x <= f.eyes[1].x ? f.eyes : [f.eyes[1], f.eyes[0]];
          const ax = ox + a.x * s, ay = oy + a.y * s, cx2 = ox + b.x * s, cy2 = oy + b.y * s;
          const d = Math.hypot(cx2 - ax, cy2 - ay);
          const ang = Math.atan2(cy2 - ay, cx2 - ax) * 180 / Math.PI;
          const len = d * 1.85, h = clamp(d * 0.5, 8, 40), capW = h / 2;
          const stroke = clamp(d * 0.06, 1.25, 2.5);
          const tick = clamp(h * 0.3, 3, 8);
          const eye = el('div', 'fhud-eye', root);
          Object.assign(eye.style, {
            left: ((ax + cx2) / 2 - len / 2) + 'px', top: ((ay + cy2) / 2 - h / 2) + 'px',
            width: len + 'px', height: h + 'px', transform: `rotate(${ang}deg)`
          });
          eye.style.setProperty('--ew', stroke + 'px');
          el('div', 'fhud-eye-fill', eye);
          const l = el('div', 'fhud-eye-cap l', eye); l.style.width = capW + 'px';
          const rr = el('div', 'fhud-eye-cap r', eye); rr.style.width = capW + 'px';
          const t1 = el('div', 'fhud-eye-tick', eye); Object.assign(t1.style, { top: -tick + 'px', height: tick + 'px' });
          const t2 = el('div', 'fhud-eye-tick', eye); Object.assign(t2.style, { bottom: -tick + 'px', height: tick + 'px' });
        }

        // 정보 패널 + 지시선 (오른쪽 공간이 부족하면 왼쪽으로)
        if (opts.panel !== false && r.clipW >= 148 && bx + bw > 0 && bx < r.clipW && by + bh > 0 && by < r.clipH) {
          const PW = 132, toRight = bx + bw + 40 + PW <= r.clipW - 8;
          const sx = toRight ? bx + bw : bx;              // 지시선 시작(박스 위 모서리)
          const sy = by;
          const px = clamp(toRight ? sx + 40 : sx - 40 - PW, 8, Math.max(8, r.clipW - PW - 8));
          const py = clamp(sy - 34, 8, r.clipH - 70);
          const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
          svg.setAttribute('class', 'fhud-lead');
          svg.setAttribute('aria-hidden', 'true');
          Object.assign(svg.style, { left: '0', top: '0', width: '1px', height: '1px' });
          const ex = toRight ? px : px + PW, ey = py + 10, mx = toRight ? ex - 20 : ex + 20;
          svg.innerHTML =
            `<polyline points="${sx},${sy} ${mx},${ey} ${ex},${ey}" fill="none" stroke="var(--a)" stroke-width="1" opacity=".8"/>` +
            `<circle cx="${sx}" cy="${sy}" r="2" fill="var(--a)"/>`;
          root.appendChild(svg);

          const p = el('div', 'fhud-panel', root);
          Object.assign(p.style, { left: px + 'px', top: py + 'px' });
          const id = String(i + 1).padStart(2, '0');
          const score = f.score != null ? (f.score * 100).toFixed(1) : '--';
          let html = `<div class="fhud-row"><span class="fhud-face-label">FACE ${id}</span>` +
                     `<span class="fhud-score">${score}<span class="fhud-percentage">%</span></span></div>`;
          if (f.eyesOpen != null || f.showEyeStatus) {
            html += `<div class="fhud-row"><span>EYES</span><span class="v">${f.eyesOpen == null ? '미평가' : f.eyesOpen ? 'OPEN' : 'CLOSED'}</span></div>`;
          }
          if (f.sharpness != null) {
            const on = Math.round(clamp(f.sharpness, 0, 1) * 5);
            html += `<div class="fhud-row fhud-sharp"><span title="선택한 얼굴의 눈 주변 선명도">FOCUS</span><div class="fhud-bars">` +
                    [0, 1, 2, 3, 4].map(k => `<i class="${k < on ? 'on' : ''}"></i>`).join('') + `</div></div>`;
          }
          p.innerHTML = html;
        }
      });
    }

    const ro = new ResizeObserver(render);
    ro.observe(img);
    if (!img.complete) img.addEventListener('load', render, { once: true });

    return {
      update(list) { faces = Array.isArray(list) ? list : []; render(); },
      setAccent(c) { root.style.setProperty('--a', c); },
      render,
      destroy() { ro.disconnect(); root.remove(); }
    };
  }

  global.FaceHud = { attach };
})(typeof window !== 'undefined' ? window : this);
