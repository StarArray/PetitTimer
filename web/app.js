/* 种星时间 · 前端逻辑 */
(() => {
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  window.scrollTo(0, 0);

  // 窗口控件叠加（WCO）：左侧黄到顶；按钮区底色实时取紧邻其左缘的页面像素颜色，实现随滚动无缝隐形融合
  try {
    const wco = navigator.windowControlsOverlay;
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    const heroImg = document.querySelector('.bg-hero img');
    let imgCanvas = null;
    let lastHex = '';

    const parseColor = (str) => {
      const m = (str || '').match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,\/]\s*([\d.]+))?/);
      if (!m) return null;
      return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
    };
    const getHeroCtx = () => {
      if (!heroImg || !heroImg.complete || !heroImg.naturalWidth) return null;
      if (!imgCanvas || imgCanvas.width !== heroImg.naturalWidth) {
        imgCanvas = document.createElement('canvas');
        imgCanvas.width = heroImg.naturalWidth;
        imgCanvas.height = heroImg.naturalHeight;
        imgCanvas.getContext('2d', { willReadFrequently: true }).drawImage(heroImg, 0, 0);
      }
      return imgCanvas.getContext('2d', { willReadFrequently: true });
    };
    const sampleAt = (x, y) => {
      const wrap = document.querySelector('.bg-hero');
      const bodyBg = parseColor(getComputedStyle(document.body).backgroundColor);
      let out = bodyBg ? [bodyBg[0], bodyBg[1], bodyBg[2]] : [225, 220, 197];

      // 椭圆插画带 pointer-events:none，不在 elementsFromPoint 结果里，单独按椭圆几何与图片像素叠在 body 之上
      if (wrap && heroImg) {
        const wr = wrap.getBoundingClientRect();
        const dx = (x - (wr.left + wr.width / 2)) / (wr.width / 2);
        const dy = (y - (wr.top + wr.height / 2)) / (wr.height / 2);
        if (dx * dx + dy * dy <= 1) {
          const ctx = getHeroCtx();
          const ir = heroImg.getBoundingClientRect();
          const ix = Math.floor((x - ir.left) / ir.width * imgCanvas.width);
          const iy = Math.floor((y - ir.top) / ir.height * imgCanvas.height);
          if (ctx && ix >= 0 && ix < imgCanvas.width && iy >= 0 && iy < imgCanvas.height) {
            const px = ctx.getImageData(ix, iy, 1, 1).data;
            if (px[3] > 0) {
              out = [
                Math.round(px[0] * (px[3] / 255) + out[0] * (1 - px[3] / 255)),
                Math.round(px[1] * (px[3] / 255) + out[1] * (1 - px[3] / 255)),
                Math.round(px[2] * (px[3] / 255) + out[2] * (1 - px[3] / 255)),
              ];
            }
          }
        }
      }

      // 再叠上采样点处正文卡片层（z-index 高于 .bg-hero 且 pointer-events 有效）
      const stack = document.elementsFromPoint(x, y).slice().reverse();
      for (const el of stack) {
        if (el === document.body || el === document.documentElement) continue;
        if (el.classList && el.classList.contains('window-drag-strip')) continue;
        const bg = parseColor(getComputedStyle(el).backgroundColor);
        if (bg && bg[3] > 0) {
          out = [
            Math.round(bg[0] * bg[3] + out[0] * (1 - bg[3])),
            Math.round(bg[1] * bg[3] + out[1] * (1 - bg[3])),
            Math.round(bg[2] * bg[3] + out[2] * (1 - bg[3])),
          ];
        }
      }
      return out;
    };
    const sampleTopRightColor = () => {
      const rect = wco.getTitlebarAreaRect ? wco.getTitlebarAreaRect() : null;
      const th = rect && rect.height ? rect.height : 31;
      let btnLeft = rect ? (rect.right || rect.width || (window.innerWidth - 175)) : (window.innerWidth - 175);
      btnLeft = Math.max(0, Math.min(Math.round(btnLeft), window.innerWidth - 135));
      const x = Math.max(0, btnLeft - 5);
      const ys = [Math.max(2, Math.round(th * 0.2)), Math.round(th * 0.5), Math.min(Math.round(th - 2), Math.round(th * 0.8))];
      const sum = [0, 0, 0];
      for (const y of ys) {
        const c = sampleAt(x, y);
        sum[0] += c[0]; sum[1] += c[1]; sum[2] += c[2];
      }
      const avg = sum.map((v) => Math.round(v / ys.length));
      return '#' + avg.map((v) => Math.max(0, Math.min(255, v)).toString(16).padStart(2, '0')).join('').toUpperCase();
    };
    const syncWcoColor = () => {
      if (!wco.visible || !metaTheme) return;
      const hex = sampleTopRightColor();
      if (hex !== lastHex) {
        lastHex = hex;
        metaTheme.setAttribute('content', hex);
      }
    };
    if (wco) {
      let rafId = 0;
      const scheduleSync = () => {
        if (rafId) return;
        rafId = requestAnimationFrame(() => {
          rafId = 0;
          applyWcoState();
          syncWcoColor();
        });
      };
      const applyWcoState = () => {
        document.body.classList.toggle('wco', !!wco.visible);
      };
      applyWcoState();
      setTimeout(syncWcoColor, 300);
      if (wco.addEventListener) wco.addEventListener('geometrychange', scheduleSync);
      window.addEventListener('scroll', scheduleSync, { passive: true });
      window.addEventListener('resize', scheduleSync, { passive: true });
      if (heroImg) heroImg.addEventListener('load', scheduleSync);
    }
  } catch (_) {}
  const $ = (id) => document.getElementById(id);
  const state = {
    data: null,
    fetchedPerf: performance.now(),
    range: 7,
    sessionFilter: 'recent',
    serviceStopped: false,
    goalDirty: false,
  };

  const pad = (n) => String(n).padStart(2, '0');
  function fmtHMS(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    return `${pad(Math.floor(sec / 3600))}:${pad(Math.floor((sec % 3600) / 60))}:${pad(sec % 60)}`;
  }
  function fmtShort(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    if (h > 0) return `${h}小时${m}分`;
    if (m > 0) return `${m}分${s}秒`;
    return `${s}秒`;
  }
  function fmtCompact(sec) {
    sec = Math.max(0, sec || 0);
    if (sec / 3600 >= 1) return `${(sec / 3600).toFixed(1)}h`;
    const m = Math.round(sec / 60);
    return m > 0 ? `${m}m` : '';
  }
  // 把“分钟数”转成简洁的小时文本（避免出现 0.16666666666666666 这类长小数）
  function fmtGoalHours(min) {
    const h = Math.round((Number(min) / 60) * 100) / 100;
    return String(h);
  }
  function weekdayOf(dateStr) {
    const d = new Date(dateStr + 'T00:00:00');
    return ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()];
  }
  function shortDateLabel(dateStr) {
    const [, m, d] = dateStr.split('-').map(Number);
    return `${m}月${d}日 ${weekdayOf(dateStr)}`;
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  // ---------- 提示气泡 ----------
  const tip = $('tooltip');
  function showTip(text, x, y) {
    tip.textContent = text;
    tip.hidden = false;
    const rect = tip.getBoundingClientRect();
    let left = x + 14, top = y + 14;
    if (left + rect.width > window.innerWidth - 12) left = x - rect.width - 14;
    if (top + rect.height > window.innerHeight - 12) top = y - rect.height - 14;
    tip.style.left = `${Math.max(8, left)}px`;
    tip.style.top = `${Math.max(8, top)}px`;
  }
  document.addEventListener('pointerover', (e) => {
    const el = e.target.closest('[data-tip]');
    if (el) showTip(el.dataset.tip, e.clientX, e.clientY);
  });
  document.addEventListener('pointermove', (e) => {
    if (!tip.hidden && e.target.closest('[data-tip]')) showTip(e.target.closest('[data-tip]').dataset.tip, e.clientX, e.clientY);
  });
  document.addEventListener('pointerout', (e) => {
    if (e.target.closest('[data-tip]')) tip.hidden = true;
  });
  document.addEventListener('focusin', (e) => {
    const el = e.target.closest('[data-tip]');
    if (el) {
      const r = el.getBoundingClientRect();
      showTip(el.dataset.tip, r.left + r.width / 2, r.bottom);
    }
  });
  document.addEventListener('focusout', () => { tip.hidden = true; });

  // ---------- 移动端抽屉导航 + 滚动高亮 ----------
  function closeNav() {
    document.body.classList.remove('nav-open');
    $('menuBtn').setAttribute('aria-expanded', 'false');
    $('navBackdrop').hidden = true;
  }
  $('menuBtn').addEventListener('click', () => {
    const open = !document.body.classList.contains('nav-open');
    document.body.classList.toggle('nav-open', open);
    $('menuBtn').setAttribute('aria-expanded', String(open));
    $('navBackdrop').hidden = !open;
  });
  $('navBackdrop').addEventListener('click', closeNav);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeNav(); });

  const navItems = Array.from(document.querySelectorAll('.nav__item'));
  navItems.forEach((a) => {
    a.addEventListener('click', () => {
      navItems.forEach((x) => x.removeAttribute('aria-current'));
      a.setAttribute('aria-current', 'page');
      closeNav();
    });
  });
  function updateScrollSpy() {
    const ids = ['sec-today', 'sec-rhythm', 'sec-calendar', 'sec-sessions', 'sec-settings'];
    let current = ids[0];
    for (const id of ids) {
      const el = $(id);
      if (el && el.getBoundingClientRect().top <= 160) current = id;
    }
    if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 60) {
      current = 'sec-settings';
    }
    navItems.forEach((a) => {
      if (a.dataset.target === current) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
  }
  window.addEventListener('scroll', updateScrollSpy, { passive: true });

  // ---------- 各模块渲染 ----------
  function renderChips(elId, segments) {
    const el = $(elId);
    if (!segments || !segments.length) {
      el.innerHTML = '<span class="seg-chip">今天还没玩</span>';
      return;
    }
    el.innerHTML = segments.map((s) => {
      const cross = s.fromPrevDay || s.toNextDay;
      const label = `${s.startText.slice(0, 5)}–${s.endText.slice(0, 5)}${s.toNextDay ? '↗' : s.fromPrevDay ? '↘' : ''}`;
      const tipText = `${s.startText} 至 ${s.endText} · ${s.short}${cross ? '（含跨零点切分）' : ''}`;
      return `<span class="seg-chip${cross ? ' cross' : ''}" tabindex="0" data-tip="${esc(tipText)}">${label}</span>`;
    }).join('');
  }

  function renderClock() {
    if (!state.data || state.serviceStopped) return;
    const d = state.data;
    const drift = d.gameRunning ? (performance.now() - state.fetchedPerf) / 1000 : 0;
    $('todayTime').textContent = fmtHMS(d.today.seconds + drift);
    const goalSec = d.settings.dailyGoalMinutes * 60;
    if (goalSec > 0) {
      const pct = Math.round(((d.today.seconds + drift) / goalSec) * 100);
      $('goalPercent').textContent = `${pct}%`;
      $('goalFill').style.width = `${Math.min(100, pct)}%`;
      $('goalBar').setAttribute('aria-valuenow', String(Math.min(100, pct)));
    }
    if (d.gameRunning) {
      $('todayLiveTag').hidden = false;
      $('todayLiveTag').textContent = `正在游玩 · 本局 ${fmtHMS(d.currentSessionSeconds + drift)}`;
    } else {
      $('todayLiveTag').hidden = true;
    }
  }

  function renderAll() {
    const d = state.data;
    if (!d || state.serviceStopped) return;
    state.fetchedPerf = performance.now();

    $('topSummary').textContent = d.gameRunning
      ? `正在游玩星布谷地 · 今天已玩 ${fmtShort(d.today.seconds)}`
      : `公测以来累计 ${d.totals.allShort} · 共启动 ${d.totals.sessionCount} 次`;

    // 今天
    $('todayDateLabel').textContent = shortDateLabel(d.today.date);
    $('todaySub').textContent = `${d.today.short} · 约合 ${d.today.hours} 小时`;
    $('todayCount').textContent = d.today.sessionCount;
    $('todayFirstStart').textContent = d.today.firstStart || '—';
    $('todayLastEnd').textContent = d.today.lastEnd || '—';
    renderChips('todayChips', d.today.segments);

    const goalMin = d.settings.dailyGoalMinutes;
    $('goalLabel').textContent = `每日目标 ${fmtGoalHours(goalMin)} 小时（按自然日计算）`;
    const diff = d.today.seconds - goalMin * 60;
    $('goalHint').textContent = diff >= 0
      ? `已超过今日目标 ${fmtShort(diff)}，记得看看星空、休息一下眼睛。`
      : `距离今日目标还差 ${fmtShort(-diff)}。`;

    // 昨天
    $('yesterdayDateLabel').textContent = shortDateLabel(d.yesterday.date);
    $('yesterdayTime').textContent = fmtHMS(d.yesterday.seconds);
    $('yesterdayMeta').textContent = `首局 ${d.yesterday.firstStart || '—'} · 末退 ${d.yesterday.lastEnd || '—'}`;
    $('yesterdayCount').textContent = d.yesterday.sessionCount;
    renderChips('yesterdayChips', d.yesterday.segments);

    // 跨零点提示
    const yDiff = d.yesterday.bySessionStartSeconds - d.yesterday.seconds;
    const tDiff = d.today.bySessionStartSeconds - d.today.seconds;
    const mn = $('midnightNote');
    if (Math.abs(yDiff) >= 60 || Math.abs(tDiff) >= 60) {
      mn.hidden = false;
      mn.innerHTML = `<strong>跨零点提示</strong>：有对局跨过了凌晨 0 点。若按“开局当天”算整段，则昨天为 <strong>${fmtShort(d.yesterday.bySessionStartSeconds)}</strong>、今天为 <strong>${fmtShort(d.today.bySessionStartSeconds)}</strong>。`;
    } else {
      mn.hidden = true;
    }

    // 前天
    $('beforeDateLabel').textContent = shortDateLabel(d.dayBefore.date);
    $('beforeTime').textContent = fmtHMS(d.dayBefore.seconds);
    $('beforeMeta').textContent = `首局 ${d.dayBefore.firstStart || '—'} · 末退 ${d.dayBefore.lastEnd || '—'}`;
    $('beforeCount').textContent = d.dayBefore.sessionCount;
    renderChips('beforeChips', d.dayBefore.segments);

    renderChart();
    renderTotals();
    renderTimelines();
    renderHeatmap();
    renderSessions();

    // 正在编辑或刚输入了未保存的值时，不让 5 秒轮询把它覆盖掉
    if (!state.goalDirty && document.activeElement !== $('goalInput')) {
      $('goalInput').value = fmtGoalHours(d.settings.dailyGoalMinutes);
    }
    if (document.activeElement !== $('mergeSelect')) $('mergeSelect').value = String(d.settings.mergeGapSeconds || 0);

    renderClock();
  }

  // 纯函数：按每格可用宽度计算需要完整显示的日期标签索引，避免省略号截断与重叠
  function computeXAxisTicks(count, cellWidth, labelMinPx = 30) {
    if (count <= 0) return [];
    const step = Math.max(1, Math.ceil(labelMinPx / Math.max(1, cellWidth)));
    const show = new Array(count).fill(false);
    show[count - 1] = true;
    let anchor = count - 1;
    if (count >= 2 && cellWidth >= 22) {
      show[count - 2] = true;
      anchor = count - 2;
    }
    for (let i = anchor - step; i >= 0; i -= step) {
      show[i] = true;
    }
    return show;
  }

  function renderChart() {
    const d = state.data;
    const items = d.last30.slice(-state.range);
    const goalSec = d.settings.dailyGoalMinutes * 60;
    const maxSec = Math.max(goalSec * 1.12, ...items.map((i) => i.seconds), 3600);
    const chartH = 250, plotH = chartH - 34;
    $('barChart').style.gridTemplateColumns = `repeat(${items.length}, minmax(0, 1fr))`;
    $('barChart').style.gap = items.length > 7 ? '4px' : '10px';

    let html = items.map((it) => {
      const px = it.seconds > 0 ? Math.max(5, Math.round((it.seconds / maxSec) * plotH)) : 4;
      const cls = it.isToday ? 'is-today' : (it.isYesterday ? 'is-yesterday' : '');
      const tipText = `${it.date} ${weekdayOf(it.date)}：${it.short}（${it.sessionCount} 段）`;
      return `<div class="bar-item ${cls}" data-tip="${esc(tipText)}" tabindex="0" aria-label="${esc(tipText)}">
        <span class="bar-val">${it.seconds > 0 ? fmtCompact(it.seconds) : '0'}</span>
        <div class="bar-rect" style="height:${px}px;${it.seconds === 0 ? 'opacity:.22' : ''}"></div>
      </div>`;
    }).join('');
    $('barChart').innerHTML = html;

    // 每日目标线：按柱子的实际渲染基线和实际柱高定位，避免容器/标签布局导致比例错位
    $('barChart').querySelectorAll('.goal-line-hint').forEach((el) => el.remove());
    const maxItem = items.reduce((a, it) => (it.seconds > a.seconds ? it : a), { seconds: 0 });
    const barEls = Array.from($('barChart').querySelectorAll('.bar-rect'));
    if (goalSec > 0 && maxItem.seconds > 0 && barEls.length) {
      const chartRect = $('barChart').getBoundingClientRect();
      const rects = barEls.map((el) => el.getBoundingClientRect());
      const baseline = Math.max(...rects.map((r) => r.bottom));
      const maxBarPx = rects[items.indexOf(maxItem)].height;
      const lineH = maxBarPx * (goalSec / maxItem.seconds);
      const lineEl = document.createElement('div');
      lineEl.className = 'goal-line-hint';
      lineEl.style.top = `${Math.round(baseline - lineH - chartRect.top)}px`;
      lineEl.title = `每日目标 ${fmtGoalHours(d.settings.dailyGoalMinutes)} 小时`;
      $('barChart').appendChild(lineEl);
    }

    let xAxis = document.querySelector('.bar-xaxis');
    if (!xAxis) {
      xAxis = document.createElement('div');
      xAxis.className = 'bar-xaxis';
      $('barChart').insertAdjacentElement('afterend', xAxis);
    }
    xAxis.style.gridTemplateColumns = `repeat(${items.length}, minmax(0, 1fr))`;
    xAxis.style.gap = items.length > 7 ? '4px' : '10px';
    const xStyle = getComputedStyle(xAxis);
    const innerW = xAxis.clientWidth - parseFloat(xStyle.paddingLeft || 0) - parseFloat(xStyle.paddingRight || 0);
    const gapPx = items.length > 7 ? 4 : 10;
    const cellW = (innerW - Math.max(0, items.length - 1) * gapPx) / Math.max(1, items.length);
    const labelMinPx = state.range > 14 ? 36 : 30;
    const showFlags = computeXAxisTicks(items.length, cellW, labelMinPx);
    xAxis.classList.toggle('compact', state.range > 14);
    xAxis.innerHTML = items.map((it, i) => {
      const show = showFlags[i];
      return `<div class="x-label ${it.isToday ? 'is-today' : ''}" title="${it.date}">${show ? it.label : ''}</div>`;
    }).join('');
  }

  function renderTotals() {
    const t = state.data.totals;
    $('totalAll').textContent = t.allShort;
    const [, m, day] = t.firstDate.split('-').map(Number);
    $('totalSince').textContent = `自 ${m}月${day}日 首次记录起 · 精确到秒`;
    $('totalDays').textContent = `${t.activeDays} 天`;
    $('totalSessions').textContent = `${t.sessionCount} 次`;
    $('totalAvg').textContent = t.avgActiveShort;
    $('totalLongest').textContent = t.longestShort;
    $('totalLongest').setAttribute('data-tip', `单日最高：${t.longestDate}（${t.longestShort}）`);
  }

  function renderTimelines() {
    const d = state.data;
    const rows = [
      { label: '今天', info: d.today, cls: 'today' },
      { label: '昨天', info: d.yesterday, cls: '' },
      { label: '前天', info: d.dayBefore, cls: '' },
    ];
    const day0 = (info) => new Date(info.date + 'T00:00:00').getTime() / 1000;
    let html = '';
    rows.forEach((r, idx) => {
      const base = day0(r.info);
      const segs = r.info.segments.map((s) => {
        const left = Math.max(0, (s.start - base) / 864);
        const width = Math.min(100 - left, (s.duration / 86400) * 100);
        const partial = s.fromPrevDay || s.toNextDay;
        const tipText = `${r.label} ${s.startText} – ${s.endText} · 当日部分 ${s.short}${partial ? '（跨零点延续段）' : ''}`;
        return `<div class="tl-seg ${r.cls} ${partial ? 'partial' : ''}" style="left:${left.toFixed(3)}%;width:${width.toFixed(3)}%" data-tip="${esc(tipText)}" tabindex="0" aria-label="${esc(tipText)}"></div>`;
      }).join('');
      html += `<div class="tl-row">
        <div class="tl-label"><strong>${r.label}</strong> <span>${r.info.short}</span></div>
        <div>
          <div class="tl-track">${segs}</div>
          ${idx === rows.length - 1 ? `<div class="tl-ticks">${[0, 3, 6, 9, 12, 15, 18, 21, 24].map((h) => `<span>${pad(h)}:00</span>`).join('')}</div>` : ''}
        </div>
      </div>`;
    });
    $('dayTimelines').innerHTML = html;
  }

  function renderHeatmap() {
    const list = state.data.heatmap || [];
    if (!list.length) return;
    const first = new Date(list[0].date + 'T00:00:00');
    const offset = (first.getDay() + 6) % 7;
    const cells = [];
    for (let i = 0; i < offset; i++) cells.push('<div class="heat-cell empty"></div>');
    const todayIso = state.data.today.date;
    list.forEach((it) => {
      const h = it.seconds / 3600;
      const lvl = it.seconds === 0 ? 0 : (h < 1 ? 1 : (h < 3 ? 2 : (h < 6 ? 3 : 4)));
      const [, m, d] = it.date.split('-').map(Number);
      const tipText = `${m}月${d}日 ${weekdayOf(it.date)}：${it.seconds > 0 ? fmtShort(it.seconds) : '未游玩'}`;
      cells.push(`<div class="heat-cell l${lvl} ${it.date === todayIso ? 'today-cell' : ''}" style="background:var(--h${lvl})" data-tip="${esc(tipText)}">${d}</div>`);
    });
    $('heatmap').innerHTML = cells.join('');
  }

  function renderSessions() {
    const d = state.data;
    let list = d.recentSessions || [];
    if (state.sessionFilter !== 'recent') {
      const targetDate = d[state.sessionFilter]?.date;
      list = list.filter((s) => s.date === targetDate);
    } else {
      list = list.slice(0, 20);
    }
    if (!list.length) {
      $('sessionsBody').innerHTML = '<tr><td colspan="5" class="empty-cell">该筛选条件下暂无记录</td></tr>';
      return;
    }
    $('sessionsBody').innerHTML = list.map((s) => {
      const tags = [];
      if (s.open) tags.push('<span class="tag live">进行中</span>');
      if (s.crossMidnight) tags.push('<span class="tag cross">跨零点</span>');
      if (s.estimated) tags.push('<span class="tag warn">结束按最后活动估算</span>');
      if (!tags.length) tags.push('<span class="tag">正常退出</span>');
      const [datePart, timePart] = s.start.split(' ');
      const endPart = s.end === '进行中' ? s.end : s.end.split(' ')[1];
      return `<tr>
        <td>${esc(datePart.slice(5))}</td>
        <td>${esc(timePart)}</td>
        <td>${esc(endPart)}</td>
        <td><strong>${esc(s.short)}</strong></td>
        <td>${tags.join('')}</td>
      </tr>`;
    }).join('');
  }

  async function fetchStats(force = false) {
    if (state.serviceStopped) return;
    try {
      const res = await fetch(force ? '/api/stats?refresh=1' : '/api/stats', { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.data = await res.json();
      $('errorBanner').hidden = true;
      renderAll();
    } catch (err) {
      if (state.serviceStopped) return;
      const banner = $('errorBanner');
      banner.hidden = false;
      banner.textContent = `暂时连不上本地统计服务（${err.message}）。请双击桌面「种星时间」图标重新拉起，本页会自动重连。`;
    }
  }

  // ---------- 事件绑定 ----------
  document.querySelectorAll('[data-range]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.range = Number(btn.dataset.range);
      document.querySelectorAll('[data-range]').forEach((b) => b.classList.toggle('active', b === btn));
      renderChart();
    });
  });
  document.querySelectorAll('[data-filter]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.sessionFilter = btn.dataset.filter;
      document.querySelectorAll('[data-filter]').forEach((b) => b.classList.toggle('active', b === btn));
      renderSessions();
    });
  });

  $('btnRefresh').addEventListener('click', async () => {
    const btn = $('btnRefresh');
    btn.textContent = '同步中…';
    btn.disabled = true;
    await fetchStats(true);
    btn.textContent = '已同步 ✓';
    setTimeout(() => { btn.textContent = '刷新数据'; btn.disabled = false; }, 1200);
  });

  const goalInput = $('goalInput');
  const goalMsg = $('goalMsg');
  let goalMsgTimer = 0;
  function showGoalMsg(text, type = 'ok') {
    goalMsg.textContent = text;
    goalMsg.classList.toggle('error', type === 'error');
    clearTimeout(goalMsgTimer);
    if (text) {
      goalMsgTimer = setTimeout(() => {
        goalMsg.textContent = '';
        goalMsg.classList.remove('error');
      }, 3500);
    }
  }
  async function saveGoal() {
    const raw = String(goalInput.value ?? '').trim();
    const h = parseFloat(raw);
    if (!raw || !Number.isFinite(h) || h < 0.5 || h > 24) {
      goalInput.setAttribute('aria-invalid', 'true');
      showGoalMsg('请输入 0.5–24 之间的小时数，例如 1.5 表示 1 小时 30 分', 'error');
      goalInput.focus();
      goalInput.select && goalInput.select();
      return;
    }
    goalInput.removeAttribute('aria-invalid');
    const btn = $('btnSaveGoal');
    btn.disabled = true;
    try {
      const res = await fetch('/api/settings', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dailyGoalMinutes: Math.round(h * 60) }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const out = await res.json();
      if (!out || !out.ok) throw new Error('服务端未确认保存');
      state.goalDirty = false;
      showGoalMsg('已保存', 'ok');
      await fetchStats(true);
      btn.textContent = '已保存 ✓';
      setTimeout(() => { btn.textContent = '保存'; }, 1200);
    } catch (err) {
      showGoalMsg(`保存失败：${err.message}，请重试`, 'error');
    } finally {
      btn.disabled = false;
    }
  }
  $('btnSaveGoal').addEventListener('click', saveGoal);
  goalInput.addEventListener('input', () => {
    state.goalDirty = true;
    goalInput.removeAttribute('aria-invalid');
    if (goalMsg.classList.contains('error')) {
      goalMsg.textContent = '';
      goalMsg.classList.remove('error');
    }
  });
  goalInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      saveGoal();
    }
  });

  $('mergeSelect').addEventListener('change', async () => {
    await fetch('/api/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mergeGapSeconds: Number($('mergeSelect').value) }),
    });
    await fetchStats(true);
  });

  fetchStats().finally(() => {
    // 首次数据渲染后兜底回到顶部，避免浏览器恢复旧会话的滚动位置
    setTimeout(() => window.scrollTo({ top: 0, behavior: 'instant' }), 60);
    setTimeout(() => window.scrollTo(0, 0), 350);
  });
  setInterval(() => fetchStats(false), 5000);
  setInterval(renderClock, 1000);
  let resizeTimer = null;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (state.data) renderChart(); }, 120);
  });
})();
