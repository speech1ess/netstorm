// --- 1. ГЛОБАЛЬНОЕ СОСТОЯНИЕ (STATE) ---
let globalMenu = [];
let currentTab = 'tests';
let pendingPayload = null;
let isHandlingPause = false;
let customModalCallback = null;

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
    } catch (error) { console.error("Ошибка загрузки конфигов:", error); }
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
    } catch (e) { console.error("Ошибка загрузки меню:", e); }
}

async function updateStatus() {
    try {
        const r = await fetch('/api/status');
        const d = await r.json();
        document.getElementById('st-line').innerText = d.res;
        
        const statusBadge = document.getElementById('run-status');
        const killBtn = document.getElementById('kill-btn');
        
        if (d.is_running) {
            statusBadge.className = "text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-red-900/20 text-red-400 border border-red-900/50 hidden md:flex items-center gap-2 cursor-pointer shadow-[0_0_10px_rgba(239,68,68,0.2)]";
            statusBadge.innerHTML = '<span class="w-2 h-2 rounded-full bg-red-500 animate-pulse shadow-[0_0_8px_rgba(239,68,68,1)]"></span> RUNNING';
            killBtn.classList.remove('hidden');
            killBtn.classList.add('flex');
        } else {
            statusBadge.className = "text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-zinc-800 text-zinc-500 border border-zinc-700 hidden md:flex items-center gap-2 cursor-pointer";
            statusBadge.innerHTML = '<span class="w-2 h-2 rounded-full bg-zinc-500"></span> IDLE';
            killBtn.classList.add('hidden');
            killBtn.classList.remove('flex');
        }
    } catch(e) {}
}

// --- 3. UI И РЕНДЕРИНГ (DOM MANIPULATION) ---
function switchTab(tabId) {
    currentTab = tabId;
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

    if (grid) grid.classList.add('hidden');
    if (configsContainer) configsContainer.classList.add('hidden');
    if (diagContainer) diagContainer.classList.add('hidden');
    if (schedulerContainer) schedulerContainer.classList.add('hidden');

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
        sectionToRender = globalMenu.filter(m => {
            const lbl = (m.label || '').toUpperCase();
            return !lbl.includes('EXPLORER') && !lbl.includes('PROFILE') && 
                   !lbl.includes('DIAGNOSTIC') && !lbl.includes('CONFIG') && 
                   !lbl.includes('LOG') && !lbl.includes('STATUS');
        });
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
async function runAllScenarios() {
    if (!confirm("🚀 Вы уверены, что хотите запустить ВСЕ сценарии текущего конфига в пакетном режиме?")) return;
    try {
        await fetch('/api/execute', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                label: "Batch Run All Scenarios",
                type: "python",
                module: "runners.scenario_runner",
                function: "run_all_batch",
                args: []
            })
        });
        Terminal.show();
        Terminal.printHTML("Starting Batch Execution...");
    } catch (error) {}
}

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