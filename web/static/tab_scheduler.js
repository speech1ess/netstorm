// ==========================================
// ФАЙЛ: web/static/tab_scheduler.js
// Логика вкладки «Планировщик» (работает поверх partials/tab_scheduler.html)
// Подключена к FastAPI + SQLite (/api/scheduler/*).
// ==========================================

const SchedulerTab = (() => {
    const HOUR_HEIGHT = 44; // px на 1 час в недельном виде
    const POLL_INTERVAL_MS = 5000;

    const DAY_NAMES = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
    const MONTH_NAMES = ['Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'];
    const MONTH_SHORT = ['Янв','Фев','Мар','Апр','Май','Июн','Июл','Авг','Сен','Окт','Ноя','Дек'];

    let initialized = false;
    let pollTimer = null;

    const state = {
        viewMode: 'week',          // 'week' | 'month'
        anchorDate: new Date(),
        enginePaused: false,
        workerAlive: false,
        workerHeartbeat: null,
        jobs: [],
        availableConfigs: [],
        activeConfig: '',
        ipsScenarios: new Set(),
        selectedJobId: null,       // выбранный блок -> Инспектор
        editingJobId: null,        // редактирование -> Конструктор
        selectedTests: []          // [{ scen_id, label, preset, preset_label, inject_ips, est_min, custom_overrides?, custom_args?, custom_summary? }]
    };

    // --- DOM И УТИЛИТЫ ---
    const $ = (id) => document.getElementById(id);
    const esc = (s) => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
    const jsArg = (s) => esc(String(s ?? '').replace(/\\/g, '\\\\').replace(/'/g, "\\'"));
    const pad2 = (n) => String(n).padStart(2, '0');
    const fmtDate = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
    const parseDateStr = (str) => { const [y, m, d] = (str || '').split('-').map(Number); return new Date(y || 2026, (m || 1) - 1, d || 1); };
    const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
    const getMonday = (d) => addDays(d, d.getDay() === 0 ? -6 : 1 - d.getDay());

    function fmtDur(totalMin) {
        const m = Math.max(1, Math.round(totalMin));
        const h = Math.floor(m / 60), rem = m % 60;
        return h === 0 ? `${rem}м` : (rem > 0 ? `${h}ч ${rem}м` : `${h}ч`);
    }

    function formatCustomSummary(ov) {
        if (!ov || typeof ov !== 'object') return '';
        const parts = [];
        if (ov.duration !== undefined) parts.push(`dur:${ov.duration}s`);
        if (ov.repeats !== undefined) parts.push(`x${ov.repeats}`);
        if (ov.series && (ov.series.min !== undefined || ov.series.max !== undefined)) {
            parts.push(`[${ov.series.min ?? '?'}-${ov.series.max ?? '?'}]`);
        }
        if (ov.actors && typeof ov.actors === 'object') {
            for (const cfg of Object.values(ov.actors)) {
                if (!cfg || typeof cfg !== 'object') continue;
                if (cfg.overridemult !== undefined) {
                    const m = cfg.overridemult;
                    parts.push(typeof m === 'object' ? `mult:${m.start ?? '?'}+${m.step ?? '?'}` : `mult:${m}`);
                }
                if (cfg.override_tput !== undefined) parts.push(`rps:${cfg.override_tput}`);
                if (cfg.threads !== undefined) parts.push(`thr:${cfg.threads}`);
            }
        }
        return parts.join(' · ');
    }

    function calcEstMin(steps, cooldownSec) {
        if (!steps || !steps.length) return 0;
        const testsMin = steps.reduce((acc, s) => acc + (Number(s.est_min) || 10), 0);
        const pausesMin = Math.max(0, steps.length - 1) * ((Number(cooldownSec) || 0) / 60);
        return Math.max(5, Math.round(testsMin + pausesMin));
    }

    function getJobWindow(job) {
        const d = parseDateStr(job.date);
        const [h, m] = (job.time || '00:00').split(':').map(Number);
        const startMs = new Date(d.getFullYear(), d.getMonth(), d.getDate(), h || 0, m || 0).getTime();
        const estMin = job.estimated_min || calcEstMin(job.steps, job.cooldown_sec);
        return { startMs, endMs: startMs + estMin * 60000, estMin };
    }

    function getDaySegments(dateStr) {
        const d = parseDateStr(dateStr);
        const dayStartMs = new Date(d.getFullYear(), d.getMonth(), d.getDate(), 0, 0).getTime();
        const dayEndMs = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1, 0, 0).getTime();
        const segs = [];

        for (const job of state.jobs) {
            const w = getJobWindow(job);
            if (w.startMs < dayEndMs && w.endMs > dayStartMs) {
                const segStartMs = Math.max(w.startMs, dayStartMs);
                const segEndMs = Math.min(w.endMs, dayEndMs);
                const startMin = Math.round((segStartMs - dayStartMs) / 60000);
                const durMin = Math.max(1, Math.round((segEndMs - segStartMs) / 60000));
                const sDate = new Date(segStartMs);
                const eDate = new Date(segEndMs);

                segs.push({
                    job,
                    startMin,
                    durMin,
                    totalEstMin: w.estMin,
                    startLabel: `${pad2(sDate.getHours())}:${pad2(sDate.getMinutes())}`,
                    endLabel: segEndMs === dayEndMs ? '24:00' : `${pad2(eDate.getHours())}:${pad2(eDate.getMinutes())}`,
                    isStart: segStartMs === w.startMs,
                    continuesNext: segEndMs < w.endMs
                });
            }
        }
        return segs.sort((a, b) => a.startMin - b.startMin);
    }

    function findOverlap(dateStr, timeStr, estMin, ignoreId = null) {
        if (!dateStr || !timeStr || estMin <= 0) return null;
        const d = parseDateStr(dateStr);
        const [h, m] = timeStr.split(':').map(Number);
        const s1 = new Date(d.getFullYear(), d.getMonth(), d.getDate(), h || 0, m || 0).getTime();
        const e1 = s1 + estMin * 60000;
        for (const job of state.jobs) {
            if (job.id === ignoreId || job.status === 'CANCELLED') continue;
            const w = getJobWindow(job);
            if (s1 < w.endMs && w.startMs < e1) return job;
        }
        return null;
    }

    function getStatusStyle(status) {
        const map = {
            RUNNING:   { bg: 'bg-amber-900/40', border: 'border-amber-400',   text: 'text-amber-300', dot: 'bg-amber-400 animate-pulse', badge: 'RUNNING' },
            DONE:      { bg: 'bg-green-900/35', border: 'border-green-500',   text: 'text-green-300', dot: 'bg-green-500',               badge: 'DONE' },
            FAILED:    { bg: 'bg-red-900/40',   border: 'border-red-500',     text: 'text-red-300',   dot: 'bg-red-500',                 badge: 'FAILED' },
            CANCELLED: { bg: 'bg-zinc-900/70',  border: 'border-zinc-700',    text: 'text-zinc-500',  dot: 'bg-zinc-600',                badge: 'CANCELLED' },
            PENDING:   { bg: 'bg-blue-950/60',  border: 'border-blue-500/80', text: 'text-blue-200',  dot: 'bg-blue-400',                badge: 'PENDING' }
        };
        return map[status] || map.PENDING;
    }

    // --- API КЛИЕНТ (/api/scheduler/*) ---
    async function apiRequest(url, options = {}) {
        const resp = await fetch(url, {
            headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
            ...options
        });
        let data = {};
        try { data = await resp.json(); } catch {}
        if (!resp.ok) {
            throw new Error(data.detail || data.message || `HTTP ${resp.status}`);
        }
        return data;
    }

    async function loadState() {
        try {
            const d = await apiRequest('/api/scheduler/state');
            state.jobs = Array.isArray(d.jobs) ? d.jobs : [];
            if (d.engine) {
                state.enginePaused = !!d.engine.paused;
                state.workerAlive = !!d.engine.worker_alive;
                state.workerHeartbeat = d.engine.worker_heartbeat || null;
            }
            return true;
        } catch (e) {
            console.error('[SchedulerTab] Failed to load state:', e);
            return false;
        }
    }

    async function loadLog() {
        const el = $('sched-log-content');
        if (!el) return;
        try {
            const d = await apiRequest('/api/scheduler/log?lines=200');
            el.textContent = d.content || '# Лог пуст.';
            el.scrollTop = el.scrollHeight;
        } catch (e) {
            el.textContent = `# Ошибка загрузки лога: ${e.message}`;
        }
    }

    async function loadIpsScenarios(program) {
        if (!program) { state.ipsScenarios = new Set(); return; }
        try {
            const d = await apiRequest(`/api/scheduler/ips-scenarios?program=${encodeURIComponent(program)}`);
            state.ipsScenarios = new Set(Array.isArray(d.scen_ids) ? d.scen_ids : []);
        } catch (e) {
            console.warn('[SchedulerTab] Failed to load IPS scenarios:', e);
            state.ipsScenarios = new Set();
        }
    }

    // --- ИЗВЛЕЧЕНИЕ РЕАЛЬНЫХ СЦЕНАРИЕВ ИЗ globalMenu ---
    function extractScenarios() {
        const res = [];
        if (typeof globalMenu === 'undefined' || !Array.isArray(globalMenu)) return res;

        const roots = globalMenu.filter(m => {
            const lbl = (m.label || '').toUpperCase();
            return !lbl.includes('EXPLORER') && !lbl.includes('PROFILE') && !lbl.includes('DIAGNOSTIC') &&
                   !lbl.includes('CONFIG') && !lbl.includes('LOG') && !lbl.includes('STATUS');
        });

        function walk(nodes, groupName) {
            if (!Array.isArray(nodes)) return;
            for (const node of nodes) {
                if (!node || node.type === 'exit') continue;
                if (node.type === 'folder' && Array.isArray(node.children)) {
                    const isCard = node.children.length > 0 && node.children.every(c => c.type === 'python' || c.type === 'command');
                    if (isCard) {
                        const presets = node.children.filter(c => c.module === 'runners.scenario_runner');
                        if (presets.length) {
                            const first = presets.find(p => p.preset !== 'custom' && !(p.label || '').includes('Custom')) || presets[0];
                            const scenId = first.scen_id || (Array.isArray(first.args) ? first.args[0] : null) || node.label;
                            let title = node.label || scenId;
                            const colonIdx = title.indexOf(':');
                            if (colonIdx !== -1) title = title.substring(colonIdx + 1).trim();
                            const estSec = first.duration || first.custom_schema?.duration || (first.is_series ? 1200 : 300);
                            res.push({
                                scen_id: scenId,
                                label: title,
                                group: groupName || 'Сценарии',
                                is_series: node.children.some(c => c.is_series),
                                est_min: Math.max(2, Math.round(Number(estSec) / 60)),
                                supports_ips: state.ipsScenarios.has(scenId) || /\bastf_pcap_emixer\.py\b/.test(JSON.stringify(node)),
                                presets: presets.map(p => {
                                    const isCustom = p.preset === 'custom' || (p.label || '').includes('Custom');
                                    return {
                                        id: isCustom ? 'custom' : ((Array.isArray(p.args) && p.args[1]) ? p.args[1] : (p.preset || 'default')),
                                        label: isCustom ? '⚙️ Custom' : (p.preset_name || p.label || 'Default')
                                            .replace('Default (As defined)', 'Default')
                                            .replace(/^►\s*|^🚀\s*|^⚙️\s*/, ''),
                                        is_custom: isCustom,
                                        raw_payload: p
                                    };
                                })
                            });
                        }
                    } else {
                        const nextGroup = (node.label && !node.label.includes('Test & Scenarios') && !node.label.includes('PMI Scenarios'))
                            ? node.label.replace('📁 ', '') : groupName;
                        walk(node.children, nextGroup);
                    }
                } else if (node.type === 'python' && node.module === 'runners.scenario_runner' && Array.isArray(node.args) && node.args.length) {
                    const scenId = node.args[0], presetId = node.args[1] || 'default';
                    const estSec = node.duration || (node.is_series ? 1200 : 300);
                    res.push({
                        scen_id: scenId, label: node.label || scenId, group: groupName || 'Сценарии',
                        is_series: !!node.is_series, est_min: Math.max(2, Math.round(Number(estSec) / 60)),
                        supports_ips: state.ipsScenarios.has(scenId) || /\bastf_pcap_emixer\.py\b/.test(JSON.stringify(node)),
                        presets: [{ id: presetId, label: presetId, is_custom: false, raw_payload: node }]
                    });
                }
            }
        }
        walk(roots, '');
        return res;
    }

    async function loadPrograms() {
        try {
            const d = await (await fetch('/api/configs')).json();
            state.availableConfigs = d.available_configs || [];
            state.activeConfig = d.active_config || state.availableConfigs[0] || '';
        } catch {
            state.availableConfigs = ['test_program_ngfw_iep.yaml'];
            state.activeConfig = 'test_program_ngfw_iep.yaml';
        }
        const sel = $('sched-input-program');
        if (!sel) return;
        const prev = sel.value;
        sel.innerHTML = state.availableConfigs.map(cfg => `<option value="${esc(cfg)}">${esc(cfg)}</option>`).join('');
        sel.value = state.availableConfigs.includes(prev) ? prev : state.activeConfig;
        await loadIpsScenarios(state.activeConfig);
        updateProgramMismatch();
    }

    // --- ИНИЦИАЛИЗАЦИЯ И ФОНОВЫЙ ПОЛЛИНГ ---
    async function init() {
        if (!$('scheduler-container')) return;
        if (!initialized) {
            initialized = true;
            if ($('sched-input-date')) $('sched-input-date').value = fmtDate(new Date());
            await Promise.all([loadPrograms(), loadState()]);
            renderAll(true);
            startPolling();
        } else {
            await Promise.all([loadPrograms(), loadState()]);
            renderAll(false);
        }
    }

    function startPolling() {
        if (pollTimer) return;
        pollTimer = setInterval(async () => {
            const root = $('scheduler-container');
            if (!root || root.classList.contains('hidden')) return;
            const ok = await loadState();
            if (!ok) return;
            updateToolbar();
            renderCalendar(false);
            // В инспекторе обновляем статусы шагов в реальном времени, а форму редактора не перетираем
            if (state.selectedJobId) {
                const job = state.jobs.find(j => j.id === state.selectedJobId);
                if (job) fillInspector(job);
            } else {
                updateFormSummary();
            }
            const drawer = $('sched-log-drawer');
            if (drawer && !drawer.classList.contains('hidden')) {
                loadLog();
            }
        }, POLL_INTERVAL_MS);
    }

    function renderAll(scrollToNow = false) {
        updateToolbar();
        renderCalendar(scrollToNow);
        renderRightPanel();
        const drawer = $('sched-log-drawer');
        if (drawer && !drawer.classList.contains('hidden')) {
            loadLog();
        }
    }

    // --- 1. ТУЛБАР ---
    function updateToolbar() {
        const badge = $('sched-engine-badge');
        const toggleBtn = $('sched-engine-toggle');
        if (badge && toggleBtn) {
            const runningCount = state.jobs.filter(j => j.status === 'RUNNING').length;
            const pendingCount = state.jobs.filter(j => j.status === 'PENDING').length;
            const offlineTag = state.workerAlive ? '' : ' <span class="text-red-400 font-normal">(daemon offline)</span>';

            if (state.enginePaused) {
                badge.className = 'text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-amber-900/30 text-amber-400 border border-amber-700 flex items-center gap-2';
                badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-amber-400"></span> PAUSED${offlineTag}`;
                toggleBtn.textContent = '▶ Возобновить';
            } else if (runningCount > 0) {
                badge.className = 'text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-amber-900/30 text-amber-300 border border-amber-500 flex items-center gap-2';
                badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-amber-400 animate-pulse"></span> RUNNING (${runningCount})`;
                toggleBtn.textContent = '⏸ Пауза очереди';
            } else if (pendingCount > 0) {
                badge.className = 'text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-blue-950/60 text-blue-300 border border-blue-700 flex items-center gap-2';
                badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-blue-400"></span> PENDING (${pendingCount})${offlineTag}`;
                toggleBtn.textContent = '⏸ Пауза очереди';
            } else {
                badge.className = 'text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-zinc-800/80 text-zinc-400 border border-zinc-700 flex items-center gap-2';
                badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-zinc-500"></span> IDLE${offlineTag}`;
                toggleBtn.textContent = '⏸ Пауза очереди';
            }
        }

        const mon = getMonday(state.anchorDate), sun = addDays(mon, 6);
        const periodEl = $('sched-period-label');
        if (periodEl) {
            periodEl.textContent = state.viewMode === 'month'
                ? `${MONTH_NAMES[state.anchorDate.getMonth()]} ${state.anchorDate.getFullYear()}`
                : `${pad2(mon.getDate())} ${MONTH_SHORT[mon.getMonth()]} — ${pad2(sun.getDate())} ${MONTH_SHORT[sun.getMonth()]} ${sun.getFullYear()}`;
        }

        const wkBtn = $('sched-view-week'), moBtn = $('sched-view-month');
        if (wkBtn && moBtn) {
            wkBtn.className = `px-3 py-1.5 transition ${state.viewMode === 'week' ? 'bg-green-900/40 text-green-400' : 'text-zinc-400 hover:text-white'}`;
            moBtn.className = `px-3 py-1.5 border-l border-zinc-700 transition ${state.viewMode === 'month' ? 'bg-green-900/40 text-green-400' : 'text-zinc-400 hover:text-white'}`;
        }

        const cdEl = $('sched-countdown');
        if (cdEl) cdEl.textContent = '⏱ ' + getCountdown();
    }

    function getCountdown() {
        const now = Date.now();
        let next = null;
        for (const j of state.jobs) {
            if (j.status !== 'PENDING') continue;
            const w = getJobWindow(j);
            if (!next || w.startMs < next.startMs) next = { startMs: w.startMs, job: j };
        }
        if (!next) return 'Нет запланированных запусков';
        if (next.startMs <= now) return `Ожидает запуска (${next.job.date} ${next.job.time})`;
        const diffMin = Math.max(1, Math.round((next.startMs - now) / 60000));
        if (diffMin < 60) return `Следующий через ${diffMin}м (${next.job.time})`;
        const h = Math.floor(diffMin / 60), m = diffMin % 60;
        return h < 24 ? `Следующий через ${h}ч ${m}м (${next.job.time})` : `Следующий через ${Math.floor(h / 24)}д ${h % 24}ч (${next.job.date} ${next.job.time})`;
    }

    // --- 2. КАЛЕНДАРЬ (НЕДЕЛЯ / МЕСЯЦ) ---
    function renderCalendar(scrollToNow = false) {
        const container = $('sched-cal-grid');
        if (!container) return;
        const prevScroll = $('sched-week-scroll')?.scrollTop;
        container.innerHTML = state.viewMode === 'week' ? buildWeekHtml() : buildMonthHtml();

        if (state.viewMode === 'week') {
            const scroller = $('sched-week-scroll');
            if (!scroller) return;
            if (scrollToNow || prevScroll === undefined) {
                scroller.scrollTop = Math.max(0, Math.min(18, new Date().getHours() - 2)) * HOUR_HEIGHT;
            } else {
                scroller.scrollTop = prevScroll;
            }
        }
    }

    function buildWeekHtml() {
        const mon = getMonday(state.anchorDate);
        const days = Array.from({ length: 7 }, (_, i) => addDays(mon, i));
        const todayStr = fmtDate(new Date());
        const now = new Date();
        const nowTop = (now.getHours() * 60 + now.getMinutes()) / 60 * HOUR_HEIGHT;
        const formDate = $('sched-input-date')?.value || '';
        const formTime = $('sched-input-time')?.value || '';

        const headerCols = days.map((d, idx) => {
            const ds = fmtDate(d), isToday = ds === todayStr, isSel = !state.selectedJobId && formDate === ds;
            return `
            <div class="py-2.5 px-2 text-center border-l border-zinc-800 ${isToday ? 'bg-green-950/30' : isSel ? 'bg-zinc-900/80' : ''}">
                <div class="text-[10px] uppercase tracking-widest ${isToday ? 'text-green-400 font-bold' : 'text-zinc-500'}">${DAY_NAMES[idx]}</div>
                <div class="text-[14px] font-bold mt-0.5 ${isToday ? 'text-white' : 'text-zinc-300'}">${pad2(d.getDate())} <span class="text-[10px] font-normal text-zinc-500">${MONTH_SHORT[d.getMonth()]}</span></div>
            </div>`;
        }).join('');

        const hoursAxis = Array.from({ length: 24 }, (_, h) =>
            `<div style="height:${HOUR_HEIGHT}px" class="pr-2 text-right text-[10px] text-zinc-600 border-b border-zinc-900/80 pt-0.5 select-none">${pad2(h)}:00</div>`
        ).join('');

        const dayCols = days.map(d => {
            const ds = fmtDate(d), isToday = ds === todayStr;
            const daySegs = getDaySegments(ds);

            const slots = Array.from({ length: 24 }, (_, h) => {
                const tStr = `${pad2(h)}:00`;
                const isSelSlot = !state.selectedJobId && formDate === ds && formTime.startsWith(`${pad2(h)}:`);
                const nightBg = (h >= 22 || h < 7) ? 'bg-zinc-950/60' : '';
                return `<div onclick="SchedulerTab.pickSlot('${ds}','${tStr}')" style="height:${HOUR_HEIGHT}px" title="Запланировать на ${ds} ${tStr}"
                             class="border-b border-zinc-900/90 hover:bg-green-900/20 cursor-pointer transition-colors ${nightBg} ${isSelSlot ? 'bg-green-900/30 ring-1 ring-inset ring-green-500/70' : ''}"></div>`;
            }).join('');

            const blocks = daySegs.map(seg => {
                const job = seg.job;
                const topPx = (seg.startMin / 60) * HOUR_HEIGHT;
                const maxAvailPx = ((24 * 60 - seg.startMin) / 60) * HOUR_HEIGHT;
                const heightPx = Math.min(maxAvailPx, Math.max(26, (seg.durMin / 60) * HOUR_HEIGHT));
                const st = getStatusStyle(job.status);
                const isSel = state.selectedJobId === job.id;
                const titleText = job.dut_label || job.program.replace(/^test_program_|\.yaml$/g, '');
                const stepCodes = (job.steps || []).map(s => s.scen_id).join(', ');
                const tooltip = `${job.date} ${job.time} (${fmtDur(seg.totalEstMin)})\nСлот: ${seg.startLabel}–${seg.endLabel}\n${titleText}\nТесты: ${stepCodes}`;

                const roundCls = (seg.isStart && !seg.continuesNext)
                    ? 'rounded'
                    : (seg.isStart && seg.continuesNext)
                        ? 'rounded-t border-b border-dashed border-white/25'
                        : (!seg.isStart && seg.continuesNext)
                            ? 'border-y border-dashed border-white/25'
                            : 'rounded-b border-t border-dashed border-white/25';

                const headerText = seg.isStart
                    ? `${seg.startLabel} (${fmtDur(seg.totalEstMin)})${seg.continuesNext ? ' ↓' : ''}`
                    : `↳ ${seg.startLabel}–${seg.endLabel}${seg.continuesNext ? ' ↓' : ''}`;

                return `
                <div onclick="event.stopPropagation(); SchedulerTab.selectJob('${jsArg(job.id)}')"
                     title="${esc(tooltip)}"
                     style="top:${topPx}px; height:${heightPx}px;"
                     class="absolute left-1 right-1 z-10 ${roundCls} border-l-4 ${st.bg} ${st.border} ${isSel ? 'ring-2 ring-white shadow-lg z-20' : 'hover:brightness-125'} px-1.5 py-0.5 cursor-pointer overflow-hidden transition">
                    <div class="flex items-center justify-between gap-1 text-[9px] font-bold ${st.text} leading-tight">
                        <span class="truncate">${esc(headerText)}</span>
                        <span class="w-1.5 h-1.5 rounded-full shrink-0 ${st.dot}"></span>
                    </div>
                    ${heightPx >= 32 ? `<div class="text-[10px] text-white font-bold truncate leading-tight">${esc(titleText)}</div>` : ''}
                    ${heightPx >= 42 ? `<div class="text-[9px] text-green-300/90 font-mono truncate leading-tight">${esc(stepCodes)}</div>` : ''}
                </div>`;
            }).join('');

            const nowLine = isToday ? `<div style="top:${nowTop}px" class="absolute left-0 right-0 border-t-2 border-red-500/80 z-20 pointer-events-none"><span class="w-2 h-2 rounded-full bg-red-500 inline-block -mt-1 -ml-1"></span></div>` : '';
            return `<div class="relative border-l border-zinc-800">${slots}${blocks}${nowLine}</div>`;
        }).join('');

        return `
        <div class="grid grid-cols-[54px_repeat(7,minmax(0,1fr))] border-b border-zinc-800 bg-[#0e0e0e]">
            <div class="py-2.5 text-center text-[9px] text-zinc-600 uppercase flex items-center justify-center">TIME</div>
            ${headerCols}
        </div>
        <div id="sched-week-scroll" class="overflow-y-auto" style="max-height: 620px;">
            <div class="grid grid-cols-[54px_repeat(7,minmax(0,1fr))]">
                <div class="bg-[#080808]">${hoursAxis}</div>
                ${dayCols}
            </div>
        </div>`;
    }

    function buildMonthHtml() {
        const year = state.anchorDate.getFullYear(), month = state.anchorDate.getMonth();
        const startGrid = getMonday(new Date(year, month, 1));
        const todayStr = fmtDate(new Date());
        const formDate = $('sched-input-date')?.value || '';
        const formTime = $('sched-input-time')?.value || '23:00';

        const headers = DAY_NAMES.map(n =>
            `<div class="py-2 text-center text-[10px] font-bold uppercase tracking-widest text-zinc-500 border-l first:border-l-0 border-zinc-800">${n}</div>`
        ).join('');

        const cells = Array.from({ length: 42 }, (_, i) => {
            const d = addDays(startGrid, i), ds = fmtDate(d);
            const inMonth = d.getMonth() === month, isToday = ds === todayStr;
            const isSelDay = !state.selectedJobId && formDate === ds;
            const daySegs = getDaySegments(ds);

            const chips = daySegs.slice(0, 3).map(seg => {
                const job = seg.job;
                const st = getStatusStyle(job.status), isSel = state.selectedJobId === job.id;
                const stepCodes = (job.steps || []).map(s => s.scen_id).join(', ');
                const timePrefix = seg.isStart ? job.time : `↳ ${seg.startLabel}–${seg.endLabel}`;
                return `<div onclick="event.stopPropagation(); SchedulerTab.selectJob('${jsArg(job.id)}')"
                             title="${esc(job.date + ' ' + job.time + ' · ' + stepCodes)}"
                             class="text-[9px] px-1.5 py-0.5 rounded border-l-2 ${st.bg} ${st.border} ${st.text} truncate cursor-pointer ${isSel ? 'ring-1 ring-white' : 'hover:brightness-125'}">
                            <b>${esc(timePrefix)}</b> · ${esc(stepCodes || (job.steps.length + 'т'))}
                        </div>`;
            }).join('');

            return `
            <div onclick="SchedulerTab.pickSlot('${ds}','${esc(formTime)}')"
                 class="min-h-[102px] p-1.5 border-t border-l first:border-l-0 border-zinc-800 cursor-pointer transition ${inMonth ? 'bg-[#0a0a0a] hover:bg-zinc-900/70' : 'bg-[#050505] opacity-40'} ${isSelDay ? 'ring-1 ring-inset ring-green-500/80 bg-green-950/20' : ''}">
                <div class="flex justify-between items-center mb-1">
                    <span class="text-[11px] font-bold ${isToday ? 'bg-green-500 text-black px-1.5 rounded' : 'text-zinc-400'}">${d.getDate()}</span>
                    ${daySegs.length ? `<span class="text-[9px] text-zinc-600">${daySegs.length}</span>` : ''}
                </div>
                <div class="flex flex-col gap-1">${chips}${daySegs.length > 3 ? `<div class="text-[9px] text-zinc-500 pl-1">+ ещё ${daySegs.length - 3}</div>` : ''}</div>
            </div>`;
        }).join('');

        return `<div class="grid grid-cols-7 bg-[#0e0e0e]">${headers}</div><div class="grid grid-cols-7">${cells}</div>`;
    }

    // --- 3. ПРАВАЯ ПАНЕЛЬ (ПЕРЕКЛЮЧЕНИЕ РЕДАКТОР / ИНСПЕКТОР) ---
    function renderRightPanel() {
        const job = state.selectedJobId ? state.jobs.find(j => j.id === state.selectedJobId) : null;
        if (job) {
            $('sched-editor-card')?.classList.add('hidden');
            $('sched-inspector-card')?.classList.remove('hidden');
            fillInspector(job);
        } else {
            state.selectedJobId = null;
            $('sched-inspector-card')?.classList.add('hidden');
            $('sched-editor-card')?.classList.remove('hidden');
            updateEditorChrome();
            renderTestChecklist();
            updateFormSummary();
        }
    }

    function updateEditorChrome() {
        const isEdit = !!state.editingJobId;
        if ($('sched-editor-title')) $('sched-editor-title').textContent = isEdit ? 'Редактирование задачи' : 'Новая задача';
        if ($('sched-save-btn')) $('sched-save-btn').textContent = isEdit ? '💾 Обновить задачу' : '💾 Сохранить в расписание';
        $('sched-cancel-edit-btn')?.classList.toggle('hidden', !isEdit);
        updateProgramMismatch();
    }

    function updateProgramMismatch() {
        const selProg = $('sched-input-program')?.value || '';
        const mismatch = !!(selProg && state.activeConfig && selProg !== state.activeConfig);
        $('sched-program-mismatch')?.classList.toggle('hidden', !mismatch);
    }

    function renderTestChecklist() {
        const listEl = $('sched-test-list');
        if (!listEl) return;

        const scenarios = extractScenarios();
        const q = ($('sched-test-search')?.value || '').trim().toLowerCase();
        const filtered = q
            ? scenarios.filter(s => s.label.toLowerCase().includes(q) || s.scen_id.toLowerCase().includes(q) || s.group.toLowerCase().includes(q))
            : scenarios;
        const pickedMap = new Map(state.selectedTests.map(t => [t.scen_id, t]));

        if (!filtered.length) {
            listEl.innerHTML = `<div class="text-zinc-500 text-[11px] italic text-center py-6">Сценарии не найдены</div>`;
            return;
        }

        listEl.innerHTML = filtered.map(sc => {
            const picked = pickedMap.get(sc.scen_id), checked = !!picked;
            const pOpts = sc.presets.map(p => `<option value="${esc(p.id)}" ${picked && picked.preset === p.id ? 'selected' : ''}>${esc(p.label)}</option>`).join('');
            return `
            <div class="p-2 rounded border transition ${checked ? 'bg-green-950/20 border-green-800/80' : 'bg-[#0c0c0c] border-zinc-800/80 hover:border-zinc-700'}">
                <div class="flex items-start gap-2">
                    <input type="checkbox" ${checked ? 'checked' : ''} onchange="SchedulerTab.toggleTest('${jsArg(sc.scen_id)}')" class="mt-0.5 w-3.5 h-3.5 accent-green-500 cursor-pointer shrink-0">
                    <div class="flex-grow min-w-0 cursor-pointer" onclick="SchedulerTab.toggleTest('${jsArg(sc.scen_id)}')">
                        <div class="text-[11px] ${checked ? 'text-white font-bold' : 'text-zinc-300'} leading-snug break-words">${esc(sc.label)}</div>
                        <div class="text-[9px] text-zinc-500 mt-0.5 flex items-center gap-2"><span>~${picked ? picked.est_min : sc.est_min}м</span>${sc.is_series ? '<span class="text-amber-500 uppercase font-bold">Серия</span>' : ''}</div>
                    </div>
                    ${checked ? `<div class="flex items-center gap-1 shrink-0">
                        <button onclick="SchedulerTab.moveTest('${jsArg(sc.scen_id)}',-1)" class="px-1 text-[10px] text-zinc-400 hover:text-white bg-zinc-900 border border-zinc-700 rounded" title="Выше">↑</button>
                        <button onclick="SchedulerTab.moveTest('${jsArg(sc.scen_id)}',1)" class="px-1 text-[10px] text-zinc-400 hover:text-white bg-zinc-900 border border-zinc-700 rounded" title="Ниже">↓</button>
                    </div>` : ''}
                </div>
                ${checked ? `
                <div class="mt-2 pt-2 border-t border-zinc-800/70 flex flex-col gap-1.5 pl-5">
                    <div class="flex items-center gap-2">
                        <select onchange="SchedulerTab.setTestPreset('${jsArg(sc.scen_id)}',this.value)" class="flex-grow bg-[#050505] border border-zinc-700 text-zinc-200 text-[10px] rounded px-2 py-1 outline-none focus:border-green-500">${pOpts}</select>
                        ${picked.preset === 'custom' ? `<button onclick="SchedulerTab.openStepCustomModal('${jsArg(sc.scen_id)}')" class="px-2 py-1 rounded bg-amber-900/30 border border-amber-600/80 text-amber-300 hover:bg-amber-500 hover:text-black text-[10px] font-bold transition shrink-0" title="Настроить параметры нагрузки">⚙️</button>` : ''}
                        ${sc.supports_ips ? `
                        <label class="flex items-center gap-1 text-[10px] text-red-400 cursor-pointer whitespace-nowrap select-none" title="Malware Overlay (IPS)">
                            <input type="checkbox" ${picked.inject_ips ? 'checked' : ''} onchange="SchedulerTab.toggleTestIps('${jsArg(sc.scen_id)}')" class="accent-red-500 cursor-pointer"> ☣️ IPS
                        </label>` : ''}
                    </div>
                    ${picked.preset === 'custom' ? `<div class="text-[9px] ${picked.custom_summary ? 'text-amber-300/90 font-mono' : 'text-zinc-500 italic'} truncate">${esc(picked.custom_summary || 'Нажмите ⚙️ чтобы задать нагрузку')}</div>` : ''}
                </div>` : ''}
            </div>`;
        }).join('');
    }

    function updateFormSummary() {
        const countEl = $('sched-selected-count');
        if (countEl) countEl.textContent = String(state.selectedTests.length);

        const orderEl = $('sched-order-preview');
        if (orderEl) {
            if (state.selectedTests.length) {
                orderEl.classList.remove('hidden');
                orderEl.innerHTML =
                    `<div class="text-[9px] uppercase tracking-widest text-zinc-500 mb-1">Очередь пакета (${state.selectedTests.length}):</div>` +
                    state.selectedTests.map((t, i) =>
                        `<div class="truncate"><span class="text-green-500">${i + 1}.</span> ${esc(t.scen_id)} <span class="text-zinc-500">(${esc(t.preset_label)})</span>${t.custom_summary ? ` <span class="text-amber-300/90">[${esc(t.custom_summary)}]</span>` : ''}${t.inject_ips ? ' <span class="text-red-400">☣️</span>' : ''}</div>`
                    ).join('');
            } else {
                orderEl.classList.add('hidden');
                orderEl.innerHTML = '';
            }
        }

        const cooldown = Number($('sched-input-cooldown')?.value || 0);
        const estMin = calcEstMin(state.selectedTests, cooldown);
        if ($('sched-est-duration')) $('sched-est-duration').textContent = estMin > 0 ? `~${fmtDur(estMin)}` : '—';

        const warnEl = $('sched-overlap-warn');
        if (warnEl) {
            const overlap = findOverlap($('sched-input-date')?.value, $('sched-input-time')?.value, estMin, state.editingJobId);
            if (overlap) {
                warnEl.classList.remove('hidden');
                warnEl.innerHTML = `⚠️ Пересечение с задачей на <b>${esc(overlap.date)} ${esc(overlap.time)}</b> (TRex занят).`;
            } else {
                warnEl.classList.add('hidden');
            }
        }
    }

    function fillInspector(job) {
        const st = getStatusStyle(job.status);
        const estMin = job.estimated_min || calcEstMin(job.steps, job.cooldown_sec);

        const badge = $('sched-insp-status');
        if (badge) {
            badge.className = `text-[10px] font-bold uppercase px-2 py-0.5 rounded border ${st.bg} ${st.border} ${st.text}`;
            badge.textContent = st.badge;
        }
        if ($('sched-insp-datetime')) $('sched-insp-datetime').textContent = `${job.date} ${job.time}`;
        if ($('sched-insp-program')) $('sched-insp-program').textContent = job.program;
        if ($('sched-insp-dut')) $('sched-insp-dut').textContent = job.dut_label || 'По умолчанию из YAML';
        if ($('sched-insp-dur')) $('sched-insp-dur').textContent = `~${fmtDur(estMin)}`;
        if ($('sched-insp-policy')) $('sched-insp-policy').textContent = `${job.cooldown_sec}с · ${job.stop_on_fail ? 'Стоп при сбое' : 'Продолжать'}`;
        if ($('sched-insp-steps-count')) $('sched-insp-steps-count').textContent = String(job.steps.length);

        const stepsEl = $('sched-insp-steps');
        if (stepsEl) {
            const jobErrHtml = job.error_msg
                ? `<div class="p-2 rounded bg-red-950/40 border border-red-800/80 text-[10px] text-red-300 font-mono break-words">❌ ${esc(job.error_msg)}</div>`
                : '';

            stepsEl.innerHTML = jobErrHtml + job.steps.map((s, idx) => {
                const sst = getStatusStyle(s.status || job.status);
                return `
                <div class="p-2.5 rounded bg-[#0c0c0c] border border-zinc-800 flex items-start justify-between gap-2">
                    <div class="min-w-0">
                        <div class="text-[11px] text-white font-bold break-words"><span class="text-zinc-500">#${idx + 1}</span> ${esc(s.label || s.scen_id)}</div>
                        <div class="text-[10px] text-zinc-500 mt-0.5">Preset: <span class="text-zinc-300">${esc(s.preset_label || s.preset)}</span> · ~${s.est_min || 10}м${s.inject_ips ? ' · <span class="text-red-400 font-bold">☣️ IPS</span>' : ''}</div>
                        ${s.custom_summary ? `<div class="text-[9px] text-amber-300/90 font-mono mt-0.5 break-all">${esc(s.custom_summary)}</div>` : ''}
                        ${s.error_msg ? `<div class="text-[9px] text-red-400 font-mono mt-0.5 break-words">⚠️ ${esc(s.error_msg)}</div>` : ''}
                    </div>
                    <div class="flex flex-col items-end gap-1 shrink-0">
                        <span class="text-[9px] font-bold uppercase px-1.5 py-0.5 rounded border ${sst.bg} ${sst.border} ${sst.text}">${esc(sst.badge)}</span>
                        ${s.report_url ? `<a href="${esc(s.report_url)}" target="_blank" class="text-[10px] text-blue-400 hover:underline">📊 Отчёт ↗</a>` : ''}
                    </div>
                </div>`;
            }).join('');
        }
    }

    // --- 4. ОБРАБОТЧИКИ СОБЫТИЙ ---
    function setView(mode) { state.viewMode = mode; updateToolbar(); renderCalendar(mode === 'week'); }
    function shiftPeriod(dir) {
        state.anchorDate = state.viewMode === 'week'
            ? addDays(state.anchorDate, dir * 7)
            : new Date(state.anchorDate.getFullYear(), state.anchorDate.getMonth() + dir, 1);
        updateToolbar();
        renderCalendar(false);
    }
    function goToday() { state.anchorDate = new Date(); updateToolbar(); renderCalendar(true); }

    async function toggleEngine() {
        try {
            const d = await apiRequest('/api/scheduler/engine', {
                method: 'POST',
                body: JSON.stringify({ paused: !state.enginePaused })
            });
            if (d.engine) {
                state.enginePaused = !!d.engine.paused;
                state.workerAlive = !!d.engine.worker_alive;
            }
            updateToolbar();
        } catch (e) {
            alert(`Ошибка переключения очереди: ${e.message}`);
        }
    }

    function toggleLogDrawer() {
        const drawer = $('sched-log-drawer');
        const btn = $('sched-log-btn');
        if (!drawer) return;
        const isHidden = drawer.classList.toggle('hidden');
        if (btn) {
            btn.classList.toggle('text-blue-400', !isHidden);
            btn.classList.toggle('border-blue-600', !isHidden);
        }
        if (!isHidden) loadLog();
    }

    function pickSlot(dateStr, timeStr) {
        state.selectedJobId = null;
        if ($('sched-input-date')) $('sched-input-date').value = dateStr;
        if ($('sched-input-time')) $('sched-input-time').value = timeStr;
        renderCalendar(false);
        renderRightPanel();
    }

    function onFormChanged() {
        renderCalendar(false);
        updateFormSummary();
    }

    function onProgramChanged() { updateProgramMismatch(); }

    async function syncProgramToMain() {
        const prog = $('sched-input-program')?.value;
        if (!prog || typeof switchPMI !== 'function') return;
        await switchPMI(prog);
        if ($('pmi-select')) $('pmi-select').value = prog;
        state.activeConfig = prog;
        state.selectedTests = [];
        await loadIpsScenarios(prog);
        updateProgramMismatch();
        renderTestChecklist();
        updateFormSummary();
    }

    function openNewForm() {
        state.selectedJobId = null;
        state.editingJobId = null;
        state.selectedTests = [];
        if ($('sched-input-date') && !$('sched-input-date').value) $('sched-input-date').value = fmtDate(new Date());
        if ($('sched-input-program')) $('sched-input-program').value = state.activeConfig || state.availableConfigs[0] || '';
        if ($('sched-input-dut')) $('sched-input-dut').value = '';
        if ($('sched-input-cooldown')) $('sched-input-cooldown').value = '60';
        if ($('sched-input-stop-fail')) $('sched-input-stop-fail').checked = true;
        renderAll(false);
    }

    function toggleTest(scenId) {
        const idx = state.selectedTests.findIndex(t => t.scen_id === scenId);
        if (idx !== -1) {
            state.selectedTests.splice(idx, 1);
        } else {
            const sc = extractScenarios().find(s => s.scen_id === scenId);
            if (!sc) return;
            const p = sc.presets.find(x => !x.is_custom) || sc.presets[0] || { id: 'default', label: 'Default' };
            state.selectedTests.push({ scen_id: sc.scen_id, label: sc.label, preset: p.id, preset_label: p.label, inject_ips: false, est_min: sc.est_min });
        }
        renderTestChecklist();
        updateFormSummary();
    }

    function setTestPreset(scenId, presetId) {
        const t = state.selectedTests.find(x => x.scen_id === scenId);
        const sc = extractScenarios().find(s => s.scen_id === scenId);
        if (!t || !sc) return;
        const p = sc.presets.find(x => x.id === presetId);
        t.preset = presetId;
        t.preset_label = p ? p.label : presetId;
        if (presetId !== 'custom') {
            delete t.custom_overrides;
            delete t.custom_args;
            delete t.custom_summary;
            t.est_min = sc.est_min;
        }
        renderTestChecklist();
        updateFormSummary();
        if (presetId === 'custom') openStepCustomModal(scenId);
    }

    function openStepCustomModal(scenId) {
        const t = state.selectedTests.find(x => x.scen_id === scenId);
        const sc = extractScenarios().find(s => s.scen_id === scenId);
        const customPreset = sc?.presets.find(p => p.is_custom);
        if (!t || !customPreset?.raw_payload || typeof openCustomModalForScheduler !== 'function') return;

        openCustomModalForScheduler(customPreset.raw_payload, t.custom_overrides, (overrides, customArgs) => {
            t.custom_overrides = overrides;
            t.custom_args = customArgs;
            t.custom_summary = formatCustomSummary(overrides);
            if (overrides.duration && Number(overrides.duration) > 0) {
                const reps = Number(overrides.repeats) > 1 ? Number(overrides.repeats) : 1;
                const pause = Number(overrides.interval) > 0 ? Number(overrides.interval) : 0;
                t.est_min = Math.max(2, Math.round((Number(overrides.duration) * reps + pause * (reps - 1)) / 60));
            }
            renderTestChecklist();
            updateFormSummary();
        });
    }

    function toggleTestIps(scenId) {
        const t = state.selectedTests.find(x => x.scen_id === scenId);
        if (t) { t.inject_ips = !t.inject_ips; updateFormSummary(); }
    }

    function moveTest(scenId, delta) {
        const idx = state.selectedTests.findIndex(t => t.scen_id === scenId), next = idx + delta;
        if (idx === -1 || next < 0 || next >= state.selectedTests.length) return;
        const [item] = state.selectedTests.splice(idx, 1);
        state.selectedTests.splice(next, 0, item);
        updateFormSummary();
    }

    function selectAllTests() {
        state.selectedTests = extractScenarios().map(sc => {
            const p = sc.presets.find(x => !x.is_custom) || sc.presets[0] || { id: 'default', label: 'Default' };
            return { scen_id: sc.scen_id, label: sc.label, preset: p.id, preset_label: p.label, inject_ips: false, est_min: sc.est_min };
        });
        renderTestChecklist();
        updateFormSummary();
    }

    function clearTests() {
        state.selectedTests = [];
        renderTestChecklist();
        updateFormSummary();
    }

    async function saveJob() {
        const date = $('sched-input-date')?.value || '';
        const time = $('sched-input-time')?.value || '';
        const program = $('sched-input-program')?.value || state.activeConfig;
        const dutLabel = ($('sched-input-dut')?.value || '').trim();
        const cooldownSec = Number($('sched-input-cooldown')?.value || 0);
        const stopOnFail = !!$('sched-input-stop-fail')?.checked;

        if (!date || !time) { alert('Укажите дату и время старта.'); return; }
        if (!state.selectedTests.length) { alert('Выберите хотя бы один сценарий.'); return; }

        const emptyCustom = state.selectedTests.find(t => t.preset === 'custom' && !t.custom_args);
        if (emptyCustom && !confirm(`⚠️ Для сценария ${emptyCustom.scen_id} выбран Custom, но параметры нагрузки не заданы.\nСохранить с дефолтными параметрами?`)) return;

        const estMin = calcEstMin(state.selectedTests, cooldownSec);
        const overlap = findOverlap(date, time, estMin, state.editingJobId);
        if (overlap && !confirm(`⚠️ Пересечение с задачей на ${overlap.date} ${overlap.time}.\nВсё равно сохранить?`)) return;

        const payload = {
            date, time, program, dut_label: dutLabel,
            cooldown_sec: cooldownSec, stop_on_fail: stopOnFail,
            estimated_min: estMin,
            steps: state.selectedTests.map(t => ({
                scen_id: t.scen_id,
                label: t.label,
                preset: t.preset,
                preset_label: t.preset_label || t.preset,
                inject_ips: !!t.inject_ips,
                est_min: t.est_min || 10,
                ...(t.custom_overrides ? {
                    custom_overrides: t.custom_overrides,
                    custom_args: t.custom_args,
                    custom_summary: t.custom_summary
                } : {})
            }))
        };

        try {
            const url = state.editingJobId ? `/api/scheduler/jobs/${encodeURIComponent(state.editingJobId)}` : '/api/scheduler/jobs';
            const method = state.editingJobId ? 'PUT' : 'POST';
            const res = await apiRequest(url, { method, body: JSON.stringify(payload) });
            await loadState();
            state.editingJobId = null;
            state.selectedJobId = res.job?.id || null;
            renderAll(false);
        } catch (e) {
            alert(`Ошибка сохранения задачи: ${e.message}`);
        }
    }

    function selectJob(id) {
        state.selectedJobId = id;
        state.editingJobId = null;
        renderCalendar(false);
        renderRightPanel();
    }

    function editSelectedJob() {
        const job = state.jobs.find(j => j.id === state.selectedJobId);
        if (!job) return;
        if (job.status === 'RUNNING') {
            alert('Нельзя редактировать задачу, которая выполняется прямо сейчас.');
            return;
        }
        state.selectedJobId = null;
        state.editingJobId = job.id;
        if ($('sched-input-date')) $('sched-input-date').value = job.date;
        if ($('sched-input-time')) $('sched-input-time').value = job.time;
        if ($('sched-input-program')) $('sched-input-program').value = job.program;
        if ($('sched-input-dut')) $('sched-input-dut').value = job.dut_label || '';
        if ($('sched-input-cooldown')) $('sched-input-cooldown').value = String(job.cooldown_sec ?? 60);
        if ($('sched-input-stop-fail')) $('sched-input-stop-fail').checked = !!job.stop_on_fail;
        state.selectedTests = job.steps.map(s => ({
            scen_id: s.scen_id, label: s.label, preset: s.preset,
            preset_label: s.preset_label || s.preset, inject_ips: !!s.inject_ips, est_min: s.est_min || 10,
            ...(s.custom_overrides ? { custom_overrides: s.custom_overrides, custom_args: s.custom_args, custom_summary: s.custom_summary } : {})
        }));
        renderAll(false);
    }

    async function duplicateSelectedJob() {
        if (!state.selectedJobId) return;
        try {
            const res = await apiRequest(`/api/scheduler/jobs/${encodeURIComponent(state.selectedJobId)}/duplicate`, {
                method: 'POST',
                body: JSON.stringify({ days_offset: 1 })
            });
            await loadState();
            state.selectedJobId = res.job?.id || state.selectedJobId;
            renderAll(false);
        } catch (e) {
            alert(`Ошибка дублирования: ${e.message}`);
        }
    }

    async function deleteSelectedJob() {
        const job = state.jobs.find(j => j.id === state.selectedJobId);
        if (!job) return;
        if (job.status === 'RUNNING') {
            alert('Нельзя удалить выполняющуюся задачу. Остановите тест кнопкой KILL или дождитесь завершения.');
            return;
        }
        if (!confirm('Удалить задачу из расписания?')) return;
        try {
            await apiRequest(`/api/scheduler/jobs/${encodeURIComponent(job.id)}`, { method: 'DELETE' });
            await loadState();
            state.selectedJobId = null;
            renderAll(false);
        } catch (e) {
            alert(`Ошибка удаления: ${e.message}`);
        }
    }

    return {
        init, setView, shiftPeriod, goToday, toggleEngine, toggleLogDrawer,
        pickSlot, onFormChanged, onProgramChanged, syncProgramToMain, openNewForm,
        renderTestChecklist, toggleTest, setTestPreset, openStepCustomModal,
        toggleTestIps, moveTest, selectAllTests, clearTests, saveJob, selectJob,
        editSelectedJob, duplicateSelectedJob, deleteSelectedJob
    };
})();