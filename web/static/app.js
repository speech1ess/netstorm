// --- 1. ГЛОБАЛЬНОЕ СОСТОЯНИЕ (STATE) ---
let globalMenu = [];
let currentTab = 'tests';
let pendingPayload = null;
let isHandlingPause = false;
let customModalCallback = null;
let lastIsRunning = false;
let lastRuntimeTimer = null;
let serverClockOffsetSec = 0;

function formatTimerDuration(sec) {
    const s = Math.max(0, Math.floor(sec));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    const pad = n => String(n).padStart(2, '0');
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(r)}` : `${pad(m)}:${pad(r)}`;
}

function setRunBadgeContent(statusBadge, badgeClasses, dotClasses, text, title) {
    if (statusBadge.className !== badgeClasses) {
        statusBadge.className = badgeClasses;
    }
    if (statusBadge.title !== title) {
        statusBadge.title = title;
    }

    let dotEl = statusBadge.querySelector('[data-role="dot"]');
    let labelEl = statusBadge.querySelector('[data-role="label"]');

    if (!dotEl || !labelEl) {
        statusBadge.innerHTML =
            '<span data-role="dot" style="pointer-events:none"></span>' +
            '<span data-role="label" style="pointer-events:none"></span>';
        dotEl = statusBadge.querySelector('[data-role="dot"]');
        labelEl = statusBadge.querySelector('[data-role="label"]');
    }

    const fullDotCls = `w-2 h-2 rounded-full ${dotClasses}`;
    if (dotEl.className !== fullDotCls) {
        dotEl.className = fullDotCls;
    }
    if (labelEl.textContent !== text) {
        labelEl.textContent = text;
    }
}

function renderRunStatusBadge() {
    const statusBadge = document.getElementById('run-status');
    const killBtn = document.getElementById('kill-btn');
    if (!statusBadge || !killBtn) return;

    if (!lastIsRunning) {
        setRunBadgeContent(
            statusBadge,
            "text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-zinc-800 text-zinc-500 border border-zinc-700 hidden md:flex items-center gap-2 cursor-pointer",
            "bg-zinc-500",
            "IDLE",
            "Система свободна"
        );
        killBtn.classList.add('hidden');
        killBtn.classList.remove('flex');
        return;
    }

    killBtn.classList.remove('hidden');
    killBtn.classList.add('flex');

    const t = lastRuntimeTimer;
    const nowSec = Date.now() / 1000 + serverClockOffsetSec;

    if (!t) {
        setRunBadgeContent(
            statusBadge,
            "text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-red-900/20 text-red-400 border border-red-900/50 hidden md:flex items-center gap-2 cursor-pointer shadow-[0_0_10px_rgba(239,68,68,0.2)]",
            "bg-red-500 animate-pulse shadow-[0_0_8px_rgba(239,68,68,1)]",
            "RUNNING",
            "Выполняется тест"
        );
        return;
    }

    const phase = t.phase || 'running';
    const elapsed = t.started_at ? Math.max(0, nowSec - t.started_at) : 0;
    const phaseLeft = (t.phase_end_at != null) ? Math.max(0, t.phase_end_at - nowSec) : null;
    const totalLeft = (t.total_end_at != null) ? Math.max(0, t.total_end_at - nowSec) : null;

    let badgeCls = "bg-red-900/20 text-red-400 border-red-900/50 shadow-[0_0_10px_rgba(239,68,68,0.2)]";
    let dotCls = "bg-red-500 animate-pulse shadow-[0_0_8px_rgba(239,68,68,1)]";
    let text = "RUNNING";

    if (phase === 'paused') {
        badgeCls = "bg-yellow-900/25 text-yellow-300 border-yellow-700/60";
        dotCls = "bg-yellow-400 animate-pulse";
        text = `PAUSED · ${formatTimerDuration(elapsed)}`;
    } else if (phase === 'finalizing') {
        badgeCls = "bg-indigo-900/30 text-indigo-300 border-indigo-700/60";
        dotCls = "bg-indigo-400 animate-pulse";
        text = "REPORT...";
    } else if (phase === 'cooldown') {
        badgeCls = "bg-amber-900/25 text-amber-300 border-amber-700/60";
        dotCls = "bg-amber-400 animate-pulse";
        const cdStr = phaseLeft != null ? formatTimerDuration(phaseLeft) : formatTimerDuration(elapsed);
        const totSuffix = (totalLeft != null && totalLeft > (phaseLeft || 0) + 2)
            ? ` (${t.total_is_est ? '~' : ''}${formatTimerDuration(totalLeft)})`
            : '';
        text = `COOLDOWN · ${cdStr}${totSuffix}`;
    } else {
        const parts = ['RUNNING'];
        if (t.step_idx && t.step_total && t.step_total > 1) {
            const approxTotal = (t.mode === 'binary') ? `~${t.step_total}` : `${t.step_total}`;
            parts.push(`${t.step_idx}/${approxTotal}`);
        }
        if (phaseLeft != null) {
            let timePart = formatTimerDuration(phaseLeft);
            if (totalLeft != null && totalLeft > phaseLeft + 3) {
                timePart += ` (${t.total_is_est ? '~' : ''}${formatTimerDuration(totalLeft)})`;
            }
            parts.push(timePart);
        } else {
            parts.push(formatTimerDuration(elapsed));
        }
        text = parts.join(' · ');
    }

    const tipLines = [
        t.label || t.scenario_id || 'Active Test',
        `Phase: ${phase.toUpperCase()}` + (t.step_label ? ` (${t.step_label})` : ''),
        `Elapsed: ${formatTimerDuration(elapsed)}`,
    ];
    if (totalLeft != null) {
        const etaDate = new Date(Date.now() + totalLeft * 1000);
        const etaStr = etaDate.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        tipLines.push(`ETA: ${t.total_is_est ? '~' : ''}${etaStr}`);
    }

    setRunBadgeContent(
        statusBadge,
        `text-[10px] font-bold uppercase tracking-wider tabular-nums px-3 py-1.5 rounded border hidden md:flex items-center gap-2 cursor-pointer ${badgeCls}`,
        dotCls,
        text,
        tipLines.join('\n')
    );
}

// --- 2. API ВЫЗОВЫ (NETWORK) ---
async function loadConfigSelector() {
    try {
        const response = await fetch('/api/configs');
        const data = await response.json();
        const selectElement = document.getElementById('pmi-select');
        selectElement.innerHTML = ''; 

        data.available_configs.forEach(configName => {
            const option = document.createElement('option');
            option.value = configName;
            option.textContent = configName;
            if (configName === data.active_config) option.selected = true;
            selectElement.appendChild(option);
        });
        selectElement.onchange = (e) => switchPMI(e.target.value);
        renderPmiMeta(data.program_meta, data.active_config);
    } catch (error) { console.error("Ошибка загрузки конфигов:", error); }
}

let currentPmiMeta = null;

function renderPmiDutBanner(meta, showBanner) {
    const banner = document.getElementById('pmi-dut-banner');
    const nameEl = document.getElementById('dut-banner-name');
    const modesEl = document.getElementById('dut-banner-modes');
    if (!banner || !nameEl || !modesEl) return;

    const dutName = meta?.dut_name || meta?.dut_label || '';
    const modes = Array.isArray(meta?.dut_modes) ? meta.dut_modes : [];

    if (!showBanner || !dutName) {
        banner.classList.add('hidden');
        return;
    }

    nameEl.textContent = dutName;
    nameEl.title = meta?.dut_label || dutName;
    modesEl.innerHTML = modes.map(m =>
        `<span class="text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded bg-sky-950/70 text-sky-300 border border-sky-800/60">${escHtml(m)}</span>`
    ).join('');
    banner.classList.remove('hidden');
}

function renderPmiMeta(meta, activeConfig) {
    currentPmiMeta = meta || null;
    const descEl = document.getElementById('pmi-description');
    const dutEl = document.getElementById('pmi-badge-dut');
    if (descEl) {
        const desc = meta?.description || '';
        descEl.textContent = desc;
        descEl.title = desc;
    }
    if (dutEl) {
        const dutName = meta?.dut_name || meta?.dut_label || '';
        const modes = Array.isArray(meta?.dut_modes) ? meta.dut_modes : [];
        const modesStr = modes.length ? ` · ${modes.join(', ')}` : '';
        const swCalib = meta?.sw_iep_calibration;
        const vrfNote = meta?.sw_iep_vlan500_vrf ? `vlan500=${meta.sw_iep_vlan500_vrf}` : '';
        const tsNote = meta?.sw_iep_state_at ? ` · снято ${String(meta.sw_iep_state_at).replace('T', ' ').slice(0, 19)}` : '';
        const cfgIsCalib = /calibr|калибр|bypass|байпас|loopback|петл/i.test(`${dutName} ${meta?.dut_label || ''} ${modes.join(' ')}`);

        const resetStyle = () => {
            dutEl.style.backgroundColor = '';
            dutEl.style.borderColor = '';
            dutEl.style.color = '';
        };

        if (dutName || modes.length) {
            dutEl.textContent = `🎯 ${dutName || 'DUT'}${modesStr}`;
            if (swCalib === true && !cfgIsCalib) {
                dutEl.style.backgroundColor = 'rgba(127, 29, 29, 0.85)';
                dutEl.style.borderColor = '#ef4444';
                dutEl.style.color = '#fecaca';
                dutEl.title = `РАССИНХРОН: стенд в режиме калибровки (${vrfNote}), а в ПМИ выбран боевой DUT "${dutName}". Переключите режим в шапке или смените ПМИ${tsNote}`;
            } else if (swCalib === true) {
                dutEl.style.backgroundColor = 'rgba(120, 53, 15, 0.85)';
                dutEl.style.borderColor = '#f59e0b';
                dutEl.style.color = '#fde68a';
                dutEl.title = `Стенд в режиме калибровки (${vrfNote})${tsNote}`;
            } else if (swCalib === false && cfgIsCalib) {
                dutEl.style.backgroundColor = 'rgba(120, 53, 15, 0.85)';
                dutEl.style.borderColor = '#f59e0b';
                dutEl.style.color = '#fde68a';
                dutEl.title = `РАССИНХРОН: в ПМИ указана калибровка, но стенд переключён на боевой DUT (${vrfNote})${tsNote}`;
            } else {
                resetStyle();
                dutEl.title = `${meta?.dut_label || `${dutName}${modesStr}`}${vrfNote ? ` · ${vrfNote}` : ''}${tsNote}`;
            }
            dutEl.classList.remove('hidden');
            dutEl.classList.add('inline-flex');
        } else {
            resetStyle();
            dutEl.classList.add('hidden');
            dutEl.classList.remove('inline-flex');
        }
    }
    if (typeof renderNetopsModeButton === 'function') {
        renderNetopsModeButton(meta);
    }
    renderPmiDutBanner(currentPmiMeta, currentTab === 'tests');
    updateNextJobBadge(activeConfig);
}

function countScenarioTests(node) {
    if (!node || typeof node !== 'object') return 0;
    if (node.module === 'runners.scenario_runner') return 1;
    const children = Array.isArray(node.children) ? node.children : [];
    if (!children.length) return 0;

    // Если у узла есть прямые дети-запуски (Default, Custom, Low и т.д.) — сам узел это один сценарий/тест
    const hasDirectRunner = children.some(c => c && c.module === 'runners.scenario_runner');
    if (hasDirectRunner) return 1;

    return children.reduce((sum, ch) => sum + countScenarioTests(ch), 0);
}

function countLeafScenarios(node) {
    if (!node || typeof node !== 'object') return 0;
    const children = Array.isArray(node.children) ? node.children : [];
    if (!children.length) {
        return node.module === 'runners.scenario_runner' ? 1 : 0;
    }
    // Сценарий (например, SYN1_UDP_STEP) имеет прямых детей-запусков (Default, Custom, Low...)
    if (children.some(c => c && c.module === 'runners.scenario_runner')) {
        return 1;
    }
    return children.reduce((sum, ch) => sum + countLeafScenarios(ch), 0);
}

function findPmiGroups(nodes) {
    const queue = Array.isArray(nodes) ? [...nodes] : [];
    while (queue.length > 0) {
        const cur = queue.shift();
        if (!cur || typeof cur !== 'object') continue;
        if (String(cur.label || '').includes('PMI Scenarios') && Array.isArray(cur.children)) {
            return cur.children;
        }
        if (Array.isArray(cur.children)) {
            queue.push(...cur.children);
        }
    }
    return [];
}

function updatePmiCountsBadge() {
    const countsEl = document.getElementById('pmi-badge-counts');
    if (!countsEl) return;

    const groups = findPmiGroups(globalMenu);
    const groupsCount = groups.length;
    const testsCount = groups.reduce((sum, g) => sum + countLeafScenarios(g), 0);

    if (groupsCount > 0 || testsCount > 0) {
        countsEl.textContent = `📋 ${groupsCount} гр. · ${testsCount} тестов`;
        countsEl.classList.remove('hidden');
        countsEl.classList.add('inline-flex');
    } else {
        countsEl.classList.add('hidden');
        countsEl.classList.remove('inline-flex');
    }
}

async function updateNextJobBadge(activeConfig) {
    const btn = document.getElementById('pmi-badge-nextjob');
    if (!btn) return;
    try {
        const r = await fetch('/api/scheduler/jobs');
        if (!r.ok) throw new Error();
        const data = await r.json();
        const jobs = Array.isArray(data) ? data : (data.jobs || []);
        const pending = jobs
            .filter(j => {
                const st = String(j.status || '').toUpperCase();
                if (st !== 'PENDING') return false;
                if (!activeConfig) return true;
                return (
                    j.program === activeConfig ||
                    j.config_file === activeConfig ||
                    j.pmi_config === activeConfig
                );
            })
            .sort((a, b) => String(a.scheduled_at || a.run_at || '').localeCompare(String(b.scheduled_at || b.run_at || '')));
        if (pending.length > 0) {
            const next = pending[0];
            const ts = String(next.scheduled_at || next.run_at || '');
            const shortTime = ts.length >= 16 ? ts.slice(11, 16) : ts;
            btn.textContent = `⏰ ${shortTime}`;
            btn.title = `Ближайшая задача: ${ts} (${next.id || ''}) — нажмите, чтобы открыть Планировщик`;
            btn.classList.remove('hidden');
            btn.classList.add('inline-flex');
        } else {
            btn.classList.add('hidden');
            btn.classList.remove('inline-flex');
        }
    } catch (e) {
        btn.classList.add('hidden');
        btn.classList.remove('inline-flex');
    }
}

async function switchPMI(filename) {
    if (!filename) return;
    try {
        const response = await fetch('/api/configs/active', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: filename })
        });
        if (response.ok) {
            const resData = await response.json();
            renderPmiMeta(resData.program_meta, resData.active_config || filename);
            await loadMainMenu();
            ConfigTab.syncWithMain();
        }
    } catch (error) { console.error("Ошибка переключения ПМИ:", error); }
}

async function loadMainMenu() {
    try {
        const r = await fetch('/api/menu');
        const menu = await r.json();
        if (menu.length === 0) return;

        const cleanMenuStr = JSON.stringify(menu).replace(/🦖 /g, '');
        globalMenu = JSON.parse(cleanMenuStr);
        switchTab(currentTab);
        const curCfg = document.getElementById('pmi-select')?.value || '';
        updateNextJobBadge(curCfg);
    } catch (e) { console.error("Ошибка загрузки меню:", e); }
}

async function updateStatus() {
    try {
        const r = await fetch('/api/status');
        const d = await r.json();
        document.getElementById('st-line').innerText = d.res;

        if (typeof d.server_now === 'number') {
            serverClockOffsetSec = d.server_now - Date.now() / 1000;
        }
        lastIsRunning = Boolean(d.is_running);
        lastRuntimeTimer = d.timer || null;
        renderRunStatusBadge();
    } catch(e) {}
}

// --- 3. UI И РЕНДЕРИНГ (DOM MANIPULATION) ---
function switchTab(tabId) {
    currentTab = tabId;
    const dutBanner = document.getElementById('pmi-dut-banner');
    if (dutBanner && tabId !== 'tests') dutBanner.classList.add('hidden');
    document.querySelectorAll('.tab-btn').forEach(btn => {
        btn.classList.remove('opacity-100', 'text-white', 'border-b-2', 'border-green-500');
        btn.classList.add('opacity-60');
    });
    const activeBtn = document.getElementById('tab-' + tabId);
    if (activeBtn) {
        activeBtn.classList.remove('opacity-60');
        activeBtn.classList.add('opacity-100', 'text-white', 'border-b-2', 'border-green-500');
    }

    const actionBar = document.getElementById('action-bar');
    if (actionBar) actionBar.classList.toggle('hidden', tabId !== 'tests');

    const grid = document.getElementById('grid');
    const configsContainer = document.getElementById('configs-container');
    const diagContainer = document.getElementById('diag-container');
    const schedulerContainer = document.getElementById('scheduler-container');
    const networkContainer = document.getElementById('network-container');

    if (grid) grid.classList.add('hidden');
    if (configsContainer) configsContainer.classList.add('hidden');
    if (diagContainer) diagContainer.classList.add('hidden');
    if (schedulerContainer) schedulerContainer.classList.add('hidden');
    if (networkContainer) networkContainer.classList.add('hidden');

    if (tabId === 'network') {
        if (networkContainer) {
            networkContainer.classList.remove('hidden');
            if (typeof NetworkTab !== 'undefined') NetworkTab.init();
        }
        return;
    }

    if (tabId === 'scheduler') {
        if (schedulerContainer) {
            schedulerContainer.classList.remove('hidden');
            if (typeof SchedulerTab !== 'undefined') SchedulerTab.init();
        }
        return;
    }
    
    if (tabId === 'configs') {
        if (configsContainer) {
            configsContainer.classList.remove('hidden');
            ConfigTab.loadContent(); 
            const configManager = globalMenu.find(m => (m.label || '').toUpperCase().includes('CONFIG'));
            if (configManager && configManager.children) {
                const targetArea = document.getElementById('dynamic-target-setup');
                const netArea = document.getElementById('dynamic-network-setup');
                if (netArea) netArea.innerHTML = ''; 
                if (targetArea) targetArea.innerHTML = renderTree(configManager.children, false, currentTab, 0);
            }
        }
        return; 
    } 

    if (tabId === 'diag') {
        if (diagContainer) {
            diagContainer.classList.remove('hidden');
            if(typeof DiagTab !== 'undefined') DiagTab.init(); 
            
            const diagManager = globalMenu.find(m => (m.label || '').toUpperCase().includes('DIAGNOSTIC'));
            if (diagManager && diagManager.children) {
                const targetArea = document.getElementById('diag-menu-buttons');
                if (targetArea) {
                    targetArea.innerHTML = `
                        <div class="bg-[#0a0a0a] border border-zinc-800/80 rounded-lg p-5 shadow-md flex flex-col w-full h-full">
                            <h3 class="text-white text-[14px] font-bold mb-4 border-b border-zinc-800 pb-3 uppercase tracking-wider">
                                ⚡ Действия
                            </h3>
                            <div class="flex flex-col gap-3">
                                ${renderTree(diagManager.children, false, currentTab, 0)}
                            </div>
                        </div>
                    `;
                    targetArea.className = "flex flex-col h-full";
                }
            }
        }
        return; 
    }

    if (grid) grid.classList.remove('hidden');
    let sectionToRender = [];
    
    if (tabId === 'tests') {
        updatePmiCountsBadge();
        renderPmiDutBanner(currentPmiMeta, true);
        sectionToRender = globalMenu.filter(m => {
            const lbl = (m.label || '').toUpperCase();
            return !lbl.includes('EXPLORER') && !lbl.includes('PROFILE') && 
                   !lbl.includes('DIAGNOSTIC') && !lbl.includes('CONFIG') && 
                   !lbl.includes('LOG') && !lbl.includes('STATUS');
        });
        updatePmiCountsBadge(sectionToRender);
    } 
    else if (tabId === 'profiles') {
        sectionToRender = globalMenu.filter(m => {
            const lbl = (m.label || '').toUpperCase();
            return lbl.includes('EXPLORER') || lbl.includes('PROFILE');
        });
    }
    else if (tabId === 'logs') {
        sectionToRender = globalMenu.filter(m => {
            const lbl = (m.label || '').toUpperCase();
            return lbl.includes('LOG') || lbl.includes('REPORT') || lbl.includes('STORAGE');
        });
    }

    if (tabId === 'profiles') {
        let profilesData = sectionToRender;
        while (profilesData.length === 1 && profilesData[0].children) {
            profilesData = profilesData[0].children;
        }
        if (grid) grid.innerHTML = renderTree(profilesData, true, currentTab);
    } else {
        if (grid) grid.innerHTML = renderTree(sectionToRender, tabId === 'tests', currentTab);
    }
}

// --- 4. ОБРАБОТЧИКИ СОБЫТИЙ И ЗАПУСК (HANDLERS) ---

function executeNode(btnElement) {
    const payload = JSON.parse(btnElement.getAttribute('data-payload'));
    const promptMsg = btnElement.getAttribute('data-prompt');
    if (promptMsg) payload.confirm_msg = promptMsg; 
    processPayload(payload);
}

function executeDropdown(selectId) {
    const payload = JSON.parse(document.getElementById(selectId).value);
    processPayload(payload);
}

function buildFieldHtml(actorIndex, fieldKey, fieldLabel, defaultValue) {
    const inputId = `mod_a${actorIndex}_${fieldKey}`;
    const val = (defaultValue !== undefined && defaultValue !== null) ? defaultValue : '';
    // Добавлены стили фокуса, центрирование и аккуратный плейсхолдер
    return `
    <div class="flex items-center justify-between mt-2 group">
        <span class="text-gray-300 text-[11px] group-hover:text-white transition-colors cursor-help">${fieldLabel}</span>
        <input type="text" id="${inputId}" data-actor="${actorIndex}" data-key="${fieldKey}" value="${val}" 
            class="w-24 bg-[#050505] border border-zinc-700 text-green-400 font-bold rounded px-2 py-1.5 text-[11px] outline-none focus:border-green-500 focus:shadow-[0_0_10px_rgba(34,197,94,0.15)] transition text-center placeholder-zinc-700" 
            placeholder="auto">
    </div>`;
}

// 🚀 ФУНКЦИЯ РЕНДЕРА МОДАЛКИ (Исправленная версия)
function processPayload(payload) {
    // 🔥 [DEBUG] Входящий PAYLOAD:
    // console.log("Входящий PAYLOAD:", JSON.parse(JSON.stringify(payload)));

    if (payload.preset === 'custom' || payload.label.includes('Custom')) {
        pendingPayload = payload;
        
        const actualScenId = payload.scen_id || (payload.args ? payload.args[0] : null);
        let prettyLabel = payload.label; 
        
        if (actualScenId && globalMenu.length > 0) {
            const findParentLabel = (nodes) => {
                for (const node of nodes) {
                    if (node.children) {
                        if (node.children.some(c => c.scen_id === actualScenId || (c.args && c.args[0] === actualScenId))) return node.label;
                        const found = findParentLabel(node.children);
                        if (found) return found;
                    }
                }
                return null;
            };
            const foundLabel = findParentLabel(globalMenu);
            if (foundLabel) prettyLabel = foundLabel.includes(': ') ? foundLabel.split(': ').slice(1).join(': ') : foundLabel;
        }

        document.getElementById('modal-title').innerHTML = `⚙️ Настройка параметров:<span class="text-green-500 text-[12px] tracking-normal leading-tight ml-2 truncate" title="${prettyLabel}">${prettyLabel}</span>`;
        const container = document.getElementById('dynamic-modal-fields');
        container.innerHTML = ''; 
        
        const reportCb = document.getElementById('mod-report');
        if (reportCb) reportCb.checked = false;

        // 🧠 Сборка схемы и глубокое слияние для NDR (Бинарный поиск)
        const schema = payload.custom_schema || {};
        const targetActors = schema.actors || [];

        const baseSeries = payload.series || schema.series || {};
        const overrideSeries = payload.overrides?.series || {};
        const mergedSeries = { ...baseSeries, ...overrideSeries };

        // 🎯 Агрессивный детект NDR / Бинарного поиска
        const isBinarySearch = 
            mergedSeries.type === 'binary_search' || 
            payload.type === 'binary_search' || 
            (payload.label && payload.label.toLowerCase().includes('binary search'));

        let html = `
        <div class="bg-zinc-900/50 p-3 rounded border border-zinc-800 mb-4 shadow-sm">
            <label class="block text-zinc-400 text-[10px] font-bold uppercase tracking-widest mb-1">Общие параметры</label>
            ${buildFieldHtml('global', 'duration', 'Duration (сек)', payload.overrides?.duration ?? payload.duration ?? schema.duration)}
        `;

        if (isBinarySearch) {
            html += `</div>`; 
            
            const bsMin = mergedSeries.min ?? '';
            const bsMax = mergedSeries.max ?? '';
            const bsPrec = mergedSeries.precision ?? '';
            const bsInterval = payload.overrides?.interval ?? payload.interval ?? schema.interval ?? 30;

            html += `
            <div class="bg-zinc-900/50 p-3 rounded border border-zinc-800 mb-4 shadow-sm border-l-2 border-l-orange-500">
                <label class="block text-orange-400 text-[10px] font-bold uppercase tracking-widest mb-3 flex items-center gap-2">
                    🔍 Бинарный поиск (Limits)
                </label>
                <div class="grid grid-cols-2 gap-x-4 gap-y-1 mb-2">
                    ${buildFieldHtml('series', 'min', 'Min Rate', bsMin)}
                    ${buildFieldHtml('series', 'max', 'Max Rate', bsMax)}
                    ${buildFieldHtml('series', 'precision', 'Precision', bsPrec)}
                    ${buildFieldHtml('global', 'interval', 'Interval (сек)', bsInterval)}
                </div>`;

            if (mergedSeries.metric !== undefined || mergedSeries.threshold !== undefined) {
                html += `
                <div class="mt-3 pt-3 border-t border-zinc-800/50 grid grid-cols-2 gap-4">
                    ${mergedSeries.metric !== undefined ? buildFieldHtml('series', 'metric', 'Target Metric', mergedSeries.metric) : ''}
                    ${mergedSeries.threshold !== undefined ? buildFieldHtml('series', 'threshold', 'Threshold', mergedSeries.threshold) : ''}
                </div>`;
            }

            html += `</div>`;
        } else if (payload.is_series || schema.repeats !== undefined) {
            if (schema.repeats !== undefined && schema.repeats !== "") html += buildFieldHtml('global', 'repeats', 'Repeats (Кол-во шагов)', schema.repeats);
            if (schema.interval !== undefined && schema.interval !== "") html += buildFieldHtml('global', 'interval', 'Interval (Пауза, сек)', schema.interval);
            html += `</div>`;
        } else {
            html += `</div>`;
        }

        if (targetActors.length > 0) {
            targetActors.forEach((actor, i) => {
                const isTRex = actor.tool === 'trex';
                const title = isTRex ? '⚡ L3/L4 (TRex)' : '🌐 L7 (JMeter)';
                const color = isTRex ? 'text-blue-400' : 'text-purple-400';
                const profileName = actor.profile || 'default';

                html += `
                <div class="bg-zinc-900/50 p-3 rounded border border-zinc-800 mb-4 shadow-sm hover:border-zinc-700 transition-colors">
                    <label class="block text-zinc-400 text-[10px] font-bold uppercase tracking-widest mb-2 flex items-center justify-between">
                        <span><span class="${color}">${title}</span></span>
                        <span class="text-zinc-500 normal-case font-mono tracking-normal text-[9px] truncate max-w-[150px]" title="${profileName}">${profileName}</span>
                    </label>`;

                if (isTRex) {
                    if (!isBinarySearch) {
                        let multVal = actor.overridemult;
                        if (typeof multVal === 'object' && multVal !== null) {
                            html += buildFieldHtml(i, 'mult_start', 'Multiplier (Start)', multVal.start);
                            html += buildFieldHtml(i, 'mult_step', 'Multiplier (Step)', multVal.step);
                        } else {
                            html += buildFieldHtml(i, 'overridemult', 'Multiplier', multVal);
                        }
                    } else {
                        html += `<div class="text-[10px] text-zinc-500 italic mt-2 mb-2 border-l-2 border-zinc-700 pl-2">Множитель контролируется алгоритмом поиска.</div>`;
                    }

                    if (actor.tunables) {
                        html += `<div class="mt-3 pt-2 border-t border-zinc-800/50">
                                    <span class="text-zinc-500 text-[9px] uppercase tracking-wider block mb-1">Tunables</span>`;
                        for (const [tKey, tVal] of Object.entries(actor.tunables)) {
                            if (typeof tVal === 'number' || (typeof tVal === 'string' && !tVal.includes('.'))) {
                                html += buildFieldHtml(i, `tunable_${tKey}`, tKey, tVal);
                            }
                        }
                        html += `</div>`;
                    }
                } else {
                    html += buildFieldHtml(i, 'threads', 'Threads', actor.threads);
                    html += buildFieldHtml(i, 'override_tput', 'Target RPS', actor.override_tput);
                }
                html += `</div>`;
            });
        } else {
            html += `<div class="text-zinc-500 text-[11px] italic mt-4 text-center p-4 border border-zinc-800/50 rounded border-dashed">Настройки акторов не найдены в схеме</div>`;
        }
        
        container.innerHTML = html;
        document.getElementById('custom-modal').classList.remove('hidden');
        return; // Здесь завершается логика кастомного пресета
    } 

    // 🛡️ Никаких проверок на Malware здесь больше нет!
    // Если есть системное сообщение из YAML - показываем его
    if (payload.confirm_msg) {
        if (!confirm(`⚠️ ИНСТРУКЦИЯ ПЕРЕД ЗАПУСКОМ:\n\n${payload.confirm_msg}\nНажмите ОК для продолжения.`)) return;
        executeFinal(payload, null);
        return;
    }

    // Дефолтный алерт для прямых запусков
    if (!payload.preset?.includes('custom')) {
        if (!confirm(`🚀 Выполнить: ${payload.label}\n\nНажмите ОК для продолжения.`)) return;
    }

    // Отправляем команду в оркестратор. Дальше рулит Python!
    executeFinal(payload, null);
}

function openCustomModalForScheduler(payload, existingOverrides, onSave) {
    processPayload(payload);
    customModalCallback = onSave;

    const submitBtn = document.querySelector('#custom-modal button[onclick="submitCustomModal()"]');
    if (submitBtn) submitBtn.innerHTML = '💾 Применить';

    const reportWrap = document.getElementById('mod-report')?.closest('div');
    if (reportWrap) reportWrap.classList.add('hidden');

    if (existingOverrides && pendingPayload?.custom_schema) {
        const inputs = document.querySelectorAll('#dynamic-modal-fields input[data-actor]');
        inputs.forEach(input => {
            const aIdx = input.getAttribute('data-actor');
            const fKey = input.getAttribute('data-key');
            let val;
            if (aIdx === 'global') {
                val = existingOverrides[fKey];
            } else if (aIdx === 'series') {
                val = existingOverrides.series?.[fKey];
            } else {
                const schemaActor = pendingPayload.custom_schema.actors?.[aIdx];
                const aKey = schemaActor?.profile || schemaActor?.tool || 'baseline';
                const aCfg = existingOverrides.actors?.[aKey];
                if (aCfg) {
                    if (fKey.startsWith('tunable_')) val = aCfg.tunables?.[fKey.replace('tunable_', '')];
                    else if (fKey === 'mult_start' || fKey === 'mult_step') val = aCfg.overridemult?.[fKey.replace('mult_', '')];
                    else val = aCfg[fKey];
                }
            }
            if (val !== undefined && val !== null) input.value = val;
        });
    }
}

// 🚀 ФУНКЦИЯ СБОРКИ (из кастомного модального окна)
function submitCustomModal() {
    if (!pendingPayload || !pendingPayload.custom_schema) {
        closeCustomModal();
        return;
    }
    
    let payloadToRun = typeof structuredClone === "function" 
        ? structuredClone(pendingPayload) 
        : JSON.parse(JSON.stringify(pendingPayload)); 
        
    const wantsReport = document.getElementById('mod-report')?.checked || false;
    let customOverrides = { actors: {} };
    
    const inputs = document.querySelectorAll('#dynamic-modal-fields input[data-actor]');
    
    inputs.forEach(input => {
        const aIdx = input.getAttribute('data-actor');
        const fKey = input.getAttribute('data-key');
        const rawVal = input.value.trim();
        
        if (rawVal === '') return; 
        const numVal = !isNaN(rawVal) && rawVal !== '' ? Number(rawVal) : rawVal;

        if (aIdx === 'global') {
            customOverrides[fKey] = numVal;
            return;
        }

        if (aIdx === 'series') {
            if (!customOverrides.series) customOverrides.series = { type: 'binary_search' };
            customOverrides.series[fKey] = numVal;
            return;
        }

        const schemaActor = payloadToRun.custom_schema.actors[aIdx];
        if (!schemaActor) return;
        
        const aKey = schemaActor.profile || schemaActor.tool || 'baseline';
        if (!customOverrides.actors[aKey]) customOverrides.actors[aKey] = {};

        if (fKey.startsWith('tunable_')) {
            const tKey = fKey.replace('tunable_', '');
            if (!customOverrides.actors[aKey].tunables) customOverrides.actors[aKey].tunables = {};
            customOverrides.actors[aKey].tunables[tKey] = numVal;
        } else if (fKey === 'mult_start' || fKey === 'mult_step') {
            if (!customOverrides.actors[aKey].overridemult) customOverrides.actors[aKey].overridemult = {};
            const subKey = fKey.replace('mult_', '');
            customOverrides.actors[aKey].overridemult[subKey] = numVal;
        } else {
            customOverrides.actors[aKey][fKey] = numVal;
        }
    });

    const onSaveCallback = customModalCallback;
    closeCustomModal();

    const jsonString = JSON.stringify(customOverrides).replace(/'/g, "'\\''");

    let argsArr = [];
    argsArr.push(`--custom-payload '${jsonString}'`);
    if (wantsReport || onSaveCallback) argsArr.push("--report");

    if (typeof onSaveCallback === 'function') {
        onSaveCallback(customOverrides, argsArr.join(' '));
        return;
    }

    // Отправляем собранные лимиты на запуск. Вопросы про Malware задаст Python через паузу.
    executeFinal(payloadToRun, argsArr.join(' '));
}

function closeCustomModal() {
    document.getElementById('custom-modal').classList.add('hidden');
    pendingPayload = null;
    customModalCallback = null;
    const submitBtn = document.querySelector('#custom-modal button[onclick="submitCustomModal()"]');
    if (submitBtn) submitBtn.innerHTML = '🚀 Запуск';
    const reportWrap = document.getElementById('mod-report')?.closest('div');
    if (reportWrap) reportWrap.classList.remove('hidden');
}

// ⌨️ ЛОВИМ НАЖАТИЕ ESCAPE ДЛЯ ЗАКРЫТИЯ МОДАЛКИ
document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' || event.key === 'Esc') {
        const modal = document.getElementById('custom-modal');
        // Проверяем, существует ли модалка и открыта ли она (нет класса hidden)
        if (modal && !modal.classList.contains('hidden')) {
            closeCustomModal();
        }
    }
});

// 🚀 4. Боевой запуск (executeFinal)
async function executeFinal(payload, customArgs) {
    Terminal.show();
    
    const isTestScenario = payload.module === 'runners.scenario_runner';
    const isProfileExplorer = payload.module === 'tools.profile_explorer';

    if (isTestScenario || isProfileExplorer) {
        Terminal.setLogType('session');
        Terminal.printHTML(`\n<span class="text-yellow-500 font-bold">--- 🚀 [TEST INITIATED] Переключение на канал боевых логов... ---</span>\n\n`);

        let fetchOptions = { method: 'POST' };
        let reqBody = {};
        
        if (customArgs) {
            reqBody.custom_args = customArgs;
        }
        
        // 🟢 ПЕРЕИСПОЛЬЗУЕМ ЛОГИКУ БЭКЕНДА: передаем флаг через options.inject_ips
        if (payload.wants_malware) {
            reqBody.options = { inject_ips: true };
        }

        // Упаковываем тело запроса только если есть аргументы или опции
        if (Object.keys(reqBody).length > 0) {
            fetchOptions.headers = { 'Content-Type': 'application/json' };
            fetchOptions.body = JSON.stringify(reqBody);
        }

        let scId = "unknown";
        let preset = "default";

        if (isTestScenario && payload.args && payload.args.length >= 1) {
            scId = payload.args[0]; 
            preset = payload.args[1] || "default"; 
        } else if (isProfileExplorer && payload.args && payload.args.length >= 2) {
            scId = "adhoc_" + payload.args[0];
            preset = "default";
        }
        fetch(`/api/run/${scId}/${preset}`, fetchOptions);
    } else {
        Terminal.setLogType('web');
        Terminal.printHTML(`\n<span class="text-purple-400">[SYSTEM] Выполняю: ${payload.label}...</span>`);

        try {
            if (customArgs) payload.custom_args = customArgs; 
            
            // Защита для статических скриптов
            if (payload.wants_malware) {
                if (!payload.options) payload.options = {};
                payload.options.inject_ips = true;
            }

            const response = await fetch('/api/execute', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(payload)
            });
            const result = await response.json();
            const statusColor = result.status === 'success' ? 'text-green-400' : 'text-red-500';
            
            Terminal.printHTML(`\n<span class="${statusColor}">[RESULT] ${result.output}</span>\n`);
        } catch(e) {
            Terminal.printHTML(`\n<span class="text-red-500">[FATAL] Ошибка: ${e.message}</span>\n`);
        }
    }
}

async function activateKillSwitch() {
    if(confirm("🛑 ВНИМАНИЕ!\nЭто немедленно убьет все запущенные тесты.\nПРОДОЛЖИТЬ?")) {
        Terminal.show();
        try {
            await fetch('/api/kill', { method: 'POST' });
            updateStatus();
        } catch(e) {}
    }
}

// --- 5. ИНИЦИАЛИЗАЦИЯ И ТАЙМЕРЫ (BOOTSTRAP) ---
window.addEventListener('DOMContentLoaded', () => {
    const configsEl = document.getElementById('configs-container');
    if(configsEl) {
        configsEl.innerHTML = buildViewerTemplate({
            leftColumnId: 'dynamic-target-setup',
            leftColumnExtraHtml: '<div id="dynamic-network-setup"></div>',
            iconColor: 'text-yellow-500', icon: '📄', title: 'Просмотр файлов конфигураций',
            pathId: 'configFilePath', defaultPath: '/opt/pmi/config/test_program.yaml',
            selectId: 'configViewerSelect', onSelectChange: 'loadConfigContent()',
            textColor: 'text-green-400', accentColor: 'green', contentId: 'configContentBox'
        });
    }

    const diagEl = document.getElementById('diag-container');
    if(diagEl) {
        diagEl.innerHTML = buildViewerTemplate({
            leftColumnId: 'diag-menu-buttons', 
            iconColor: 'text-zinc-300', icon: '📄', title: 'Просмотр файлов диагностики',
            pathId: 'diagFilePath', defaultPath: '/opt/pmi/logs/latest/...',
            selectId: 'diagViewerSelect', onSelectChange: 'loadDiagContent()',
            textColor: 'text-zinc-300', accentColor: 'blue', contentId: 'diagContentBox',
            scrollContainerId: 'diagScrollContainer',
            toolbarHtml: `
                <div class="relative hidden md:block w-[150px] xl:w-[180px]">
                    <span class="absolute left-2 top-1/2 -translate-y-1/2 text-zinc-600 text-[10px]">🔍</span>
                    <input type="text" id="diagSearchInput" placeholder="Фильтр лога..." oninput="filterDiagLog(this.value)" class="w-full bg-[#151515] border border-zinc-700 text-gray-300 rounded pl-7 pr-2 py-1.5 text-[11px] outline-none focus:border-zinc-500 font-mono">
                </div>
                <button onclick="initDiagViewer()" class="text-zinc-400 hover:text-white bg-[#151515] border border-zinc-700 hover:border-zinc-500 px-2.5 py-1.5 rounded transition flex items-center justify-center" title="Обновить список">🔄</button>
                <button onclick="downloadCurrentDiag()" class="text-blue-400 hover:text-white bg-blue-900/20 border border-blue-800 hover:bg-blue-600 px-2.5 py-1.5 rounded transition flex items-center justify-center" title="Скачать лог">⬇️</button>
            `
        });
    }

    loadConfigSelector(); 
    loadMainMenu();
    updateStatus(); 
    
    ConfigTab.init(); 
    Terminal.init();  
    
    // 🟢 Внедряем модалку паузы из ui_templates.js в DOM
    if (typeof buildPauseModalTemplate === 'function') {
        document.body.insertAdjacentHTML('beforeend', buildPauseModalTemplate());
    }

    setInterval(updateStatus, 2000);
    setInterval(checkPauseState, 2000);
    setInterval(() => { if (lastIsRunning) renderRunStatusBadge(); }, 1000);
});

// --- 6. УПРАВЛЕНИЕ ПАУЗАМИ И ОВЕРЛЕЯМИ (ORCHESTRATOR SYNC) ---

let isResuming = false; // 🟢 Транзитное состояние: блокировка на время ответа бэкенда

async function checkPauseState() {
    // 🛡️ State Machine: игнорируем поллинг, если модалка открыта ИЛИ мы ждем обновления стейта на бэке
    if (isHandlingPause || isResuming) return; 
    
    try {
        const r = await fetch('/api/session/state');
        const d = await r.json();
        
        if (d.status === 'pause') {
            isHandlingPause = true;
            
            // Вставляем текст промпта
            const promptEl = document.getElementById('pause-prompt-text');
            if (promptEl) promptEl.innerText = d.prompt;
            
            // Управляем видимостью галочки IPS
            const ipsContainer = document.getElementById('pause-ips-container');
            const ipsCheckbox = document.getElementById('pause-ips-checkbox');
            
            if (ipsContainer && ipsCheckbox) {
                if (d.show_ips_toggle) {
                    ipsContainer.classList.remove('hidden');
                    ipsCheckbox.checked = false; // Сбрасываем стейт с прошлого раза
                } else {
                    ipsContainer.classList.add('hidden');
                    ipsCheckbox.checked = false;
                }
            }
            
            // Показываем модалку
            const modalEl = document.getElementById('pause-modal');
            if (modalEl) modalEl.classList.remove('hidden');
        }
    } catch(e) {}
}

async function stopPausedSession() {
    const modalEl = document.getElementById('pause-modal');
    if (modalEl) modalEl.classList.add('hidden');
    isResuming = true;
    isHandlingPause = false;
    try {
        await fetch('/api/session/resume', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ options: { abort: true } })
        });
        setTimeout(() => { isResuming = false; }, 1500);
    } catch (e) {
        console.error("Ошибка при отправке команды остановки серии:", e);
        isResuming = false;
    }
}

async function resumePausedSession() {
    const ipsCheckbox = document.getElementById('pause-ips-checkbox');
    const wantsIps = ipsCheckbox ? ipsCheckbox.checked : false;

    // 1. Оптимистичный UI: Прячем модалку мгновенно, чтобы не заставлять юзера ждать
    const modalEl = document.getElementById('pause-modal');
    if (modalEl) modalEl.classList.add('hidden');

    // 2. Блокируем гонку состояний
    isResuming = true;       // Жесткий лок для checkPauseState
    isHandlingPause = false; // Снимаем лок окна, так как оно уже закрыто

    try {
        await fetch('/api/session/resume', { 
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                options: { inject_ips: wantsIps }
            })
        });

        // 🛡️ ХАК/DEBOUNCE: Даем файловой системе бэкенда время на удаление/обновление .session_state.json.
        // Ждем 1.5 секунды, прежде чем снова разрешить поллинг статусов.
        setTimeout(() => {
            isResuming = false;
        }, 1500);

    } catch(e) {
        console.error("Ошибка при отправке команды продолжения:", e);
        isResuming = false; // В случае ошибки снимаем жесткий лок сразу
    }
}


// ============================================================
// NetOps Mode Switcher (header button: CALIBRATION / DUT)
// ============================================================
const NETOPS_API_PREFIX = "/api/network";
const CONFIGS_API_URL = "/api/configs";
let netopsProfilesCache = [];
let netopsModeBusy = false;
let netopsPollTimer = null;

function renderNetopsModeButton(meta, busyLabel = null) {
    const menu = document.getElementById('netops-mode-menu');
    const btn = document.getElementById('netops-mode-btn');
    const lbl = document.getElementById('netops-mode-label');
    if (!menu || !btn || !lbl) return;

    menu.classList.remove('hidden');
    const swCalib = meta?.sw_iep_calibration ?? meta?.calibration;
    const vrfNote = meta?.sw_iep_vlan500_vrf || meta?.vlan500_vrf || '';
    const tsRaw = meta?.sw_iep_state_at || meta?.state_at || '';
    const tsNote = tsRaw ? ` · снято ${String(tsRaw).replace('T', ' ').slice(0, 19)}` : '';

    if (busyLabel) {
        lbl.textContent = busyLabel;
        btn.style.backgroundColor = 'rgba(120, 53, 15, 0.85)';
        btn.style.borderColor = '#f59e0b';
        btn.style.color = '#fde68a';
        btn.title = 'Выполняется операция на коммутаторе...';
        return;
    }

    if (swCalib === true) {
        lbl.textContent = '⚡ CALIBRATION';
        btn.style.backgroundColor = 'rgba(120, 53, 15, 0.85)';
        btn.style.borderColor = '#f59e0b';
        btn.style.color = '#fde68a';
        btn.title = `Режим калибровки (байпас, ${vrfNote || 'VRF-INT-IEP'})${tsNote}. Нажмите для переключения.`;
    } else if (swCalib === false) {
        lbl.textContent = '🔀 DUT';
        btn.style.backgroundColor = 'rgba(6, 78, 59, 0.45)';
        btn.style.borderColor = '#10b981';
        btn.style.color = '#6ee7b7';
        btn.title = `Боевой режим DUT (${vrfNote || 'VRF-EXT-IEP'})${tsNote}. Нажмите для переключения.`;
    } else {
        lbl.textContent = '🔀 РЕЖИМ';
        btn.style.backgroundColor = '';
        btn.style.borderColor = '';
        btn.style.color = '';
        btn.title = 'Статус коммутации неизвестен — нажмите для опроса или переключения';
    }
}

function _netopsEsc(v) {
    return String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function renderNetopsModeOptions(profiles, swCalib) {
    const box = document.getElementById('netops-mode-options');
    if (!box) return;
    if (!Array.isArray(profiles) || !profiles.length) {
        box.innerHTML = '<div class="px-3 py-2 text-[11px] text-zinc-500">Профили не найдены</div>';
        return;
    }
    box.innerHTML = profiles.map(p => {
        const icon = p.mode === 'bypass' ? '⚡' : '🔀';
        const isCurrent = (p.mode === 'bypass' && swCalib === true);
        if (p.draft) {
            return `<div class="px-3 py-1.5 text-[11px] text-zinc-600 cursor-not-allowed flex flex-col">
                <div class="flex items-center justify-between"><span>${icon} ${_netopsEsc(p.name)}</span><span class="text-[9px] uppercase border border-zinc-700 px-1 rounded">draft</span></div>
                ${p.description ? `<span class="text-[10px] text-zinc-600 truncate">${_netopsEsc(p.description)}</span>` : ''}
            </div>`;
        }
        return `<button type="button" onclick="switchNetopsProfile('${_netopsEsc(p.name)}')" class="w-full text-left px-3 py-1.5 hover:bg-zinc-800 transition flex flex-col ${isCurrent ? 'bg-amber-950/40' : ''}">
            <div class="flex items-center justify-between text-[11px] font-bold ${p.mode === 'bypass' ? 'text-amber-300' : 'text-emerald-300'}">
                <span>${icon} ${_netopsEsc(p.name)}</span>
                ${isCurrent ? '<span class="text-[9px] uppercase text-amber-400">активен</span>' : ''}
            </div>
            ${p.description ? `<span class="text-[10px] text-zinc-400 truncate mt-0.5" title="${_netopsEsc(p.description)}">${_netopsEsc(p.description)}</span>` : ''}
        </button>`;
    }).join('');
}

async function refreshPmiMetaOnly() {
    try {
        const r = await fetch(CONFIGS_API_URL);
        if (!r.ok) return;
        const d = await r.json();
        renderPmiMeta(d.program_meta, d.active_config);
    } catch (e) {
        console.warn('refreshPmiMetaOnly failed', e);
    }
}

async function loadNetopsProfiles() {
    try {
        const r = await fetch(`${NETOPS_API_PREFIX}/profiles`);
        if (!r.ok) return;
        const d = await r.json();
        netopsProfilesCache = d.profiles || [];
        renderNetopsModeOptions(netopsProfilesCache, d.calibration);
        if (d.busy) {
            netopsModeBusy = true;
            renderNetopsModeButton(d, `⏳ ${String(d.active_target || 'SWITCH').toUpperCase()}...`);
            startNetopsSwitchPoll();
        } else {
            netopsModeBusy = false;
            renderNetopsModeButton(currentPmiMeta || d);
        }
    } catch (e) {
        console.warn('loadNetopsProfiles failed', e);
    }
}

function startNetopsSwitchPoll() {
    if (netopsPollTimer) clearInterval(netopsPollTimer);
    netopsPollTimer = setInterval(async () => {
        try {
            const r = await fetch(`${NETOPS_API_PREFIX}/profile/status`);
            if (!r.ok) return;
            const st = await r.json();
            if (!st.running) {
                clearInterval(netopsPollTimer);
                netopsPollTimer = null;
                netopsModeBusy = false;
                await refreshPmiMetaOnly();
                await loadNetopsProfiles();
                if (typeof loadNetworkState === 'function' && typeof currentTab !== 'undefined' && currentTab === 'network') {
                    loadNetworkState();
                }
                if (st.ok === false) {
                    alert(`Ошибка переключения профиля (${st.target}): ${st.error || 'unknown'}\n\n${st.output_tail || ''}`);
                }
            }
        } catch (e) {
            console.warn('poll netops profile status failed', e);
        }
    }, 2000);
}

async function switchNetopsProfile(profileName) {
    const menu = document.getElementById('netops-mode-menu');
    if (menu) menu.removeAttribute('open');
    if (netopsModeBusy) return;

    const killBtn = document.getElementById('kill-btn');
    if (killBtn && !killBtn.classList.contains('hidden')) {
        alert('Идёт активный тест — остановите его перед переключением режима стенда.');
        return;
    }

    const prof = netopsProfilesCache.find(p => p.name === profileName);
    const desc = prof?.description ? `\n${prof.description}` : '';
    if (!confirm(`Переключить стенд в профиль "${profileName}"?${desc}`)) return;

    netopsModeBusy = true;
    renderNetopsModeButton(currentPmiMeta, `⏳ ${profileName.toUpperCase()}...`);
    try {
        const r = await fetch(`${NETOPS_API_PREFIX}/profile`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ profile: profileName }),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
            netopsModeBusy = false;
            renderNetopsModeButton(currentPmiMeta);
            alert(d.detail || d.message || `Ошибка запуска переключения (HTTP ${r.status})`);
            return;
        }
        startNetopsSwitchPoll();
    } catch (e) {
        netopsModeBusy = false;
        renderNetopsModeButton(currentPmiMeta);
        alert(`Сетевая ошибка при переключении: ${e}`);
    }
}

async function refreshNetopsModeFromHeader() {
    const menu = document.getElementById('netops-mode-menu');
    if (menu) menu.removeAttribute('open');
    if (netopsModeBusy) return;
    netopsModeBusy = true;
    renderNetopsModeButton(currentPmiMeta, '⏳ ОПРОС...');
    try {
        const r = await fetch(`${NETOPS_API_PREFIX}/refresh`, { method: 'POST' });
        const d = await r.json().catch(() => ({}));
        if (!r.ok || d.ok === false) {
            netopsModeBusy = false;
            renderNetopsModeButton(currentPmiMeta);
            alert(d.message || 'Не удалось запустить опрос коммутаторов.');
            return;
        }
        const poll = setInterval(async () => {
            try {
                const sr = await fetch(`${NETOPS_API_PREFIX}/refresh/status`);
                const st = await sr.json();
                if (!st.running) {
                    clearInterval(poll);
                    netopsModeBusy = false;
                    await refreshPmiMetaOnly();
                    await loadNetopsProfiles();
                }
            } catch (_) {}
        }, 2000);
    } catch (e) {
        netopsModeBusy = false;
        renderNetopsModeButton(currentPmiMeta);
    }
}

document.addEventListener('click', (e) => {
    const menu = document.getElementById('netops-mode-menu');
    if (menu && menu.hasAttribute('open') && !menu.contains(e.target)) {
        menu.removeAttribute('open');
    }
});

const _initNetopsMenu = () => {
    loadNetopsProfiles();
    const m = document.getElementById('netops-mode-menu');
    if (m && !m.dataset.bound) {
        m.dataset.bound = '1';
        m.addEventListener('toggle', () => { if (m.open) loadNetopsProfiles(); });
    }
};
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _initNetopsMenu);
} else {
    _initNetopsMenu();
}
