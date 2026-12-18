// web/static/tab_network.js
const NetworkTab = (() => {
    let state = null;
    let initialized = false;
    let activeSwitch = 'sw-iep';
    let activeSubTab = 'ports';
    let quickFilter = 'all';
    let scopeFilter = 'all';
    let occFilter = 'all';
    let searchQuery = '';
    let selectedVlan = null;
    let standModesCache = [];
    let standModeBusy = false;
    let standPollTimer = null;
    let activeStandMode = null;

    const esc = (v) => String(v ?? '')
        .replace(/&/g, '&amp;').replace(/</g, '&lt;')
        .replace(/>/g, '&gt;').replace(/"/g, '&quot;');

    const OCC_STYLES = {
        in_use:           { tile: 'bg-green-900/50 border-green-500/70 text-green-200', badge: 'bg-green-900/30 text-green-400 border-green-700/70', label: 'in_use' },
        configured_down:  { tile: 'bg-amber-950/40 border-amber-700/60 text-amber-300', badge: 'bg-amber-900/20 text-amber-300 border-amber-700/60', label: 'cfg_down' },
        free_candidate:   { tile: 'bg-sky-950/50 border-sky-500/70 text-sky-200',       badge: 'bg-sky-900/30 text-sky-300 border-sky-700/70',       label: 'free' },
        admin_shutdown:   { tile: 'bg-zinc-900 border-zinc-700 text-zinc-500',          badge: 'bg-zinc-900 text-zinc-500 border-zinc-700',           label: 'shutdown' },
        untracked_active: { tile: 'bg-red-950/70 border-red-500 text-red-200 animate-pulse', badge: 'bg-red-900/40 text-red-300 border-red-600',      label: 'untracked!' },
    };

    const SCOPE_BADGES = {
        managed_active: 'bg-green-950/50 text-green-300 border-green-700/70',
        owned_hold:     'bg-zinc-900 text-zinc-300 border-zinc-700',
        shared_uplink:  'bg-violet-950/40 text-violet-300 border-violet-700/70',
    };

    async function init() {
        if (!initialized) initialized = true;
        await load();
    }

    async function load() {
        try {
            const resp = await fetch('/api/network/state');
            state = await resp.json();
            const swKeys = Object.keys(state.switches || {});
            if (activeSwitch !== 'all' && !swKeys.includes(activeSwitch)) {
                activeSwitch = swKeys[0] || 'all';
            }
            if (!selectedVlan && state.ipam && state.ipam.length) {
                selectedVlan = state.ipam[0].vlan;
            }
            populateVrfFilter();
            renderAll();
            loadStandModes();
        } catch (err) {
            console.error('NetworkTab load error:', err);
        }
    }

    async function refresh() {
        const btn = document.getElementById('net-refresh-btn');
        if (btn) { btn.disabled = true; btn.textContent = '⏳ Опрос свитчей...'; }
        try {
            const resp = await fetch('/api/network/refresh', { method: 'POST' });
            const res = await resp.json();
            if (!res.ok) {
                alert(res.message || 'Не удалось запустить сборщик');
                if (btn) { btn.disabled = false; btn.textContent = '🔄 Обновить с железа'; }
                return;
            }
            for (let i = 0; i < 30; i++) {
                await new Promise(r => setTimeout(r, 1500));
                const stResp = await fetch('/api/network/refresh/status');
                const st = await stResp.json();
                if (!st.running) break;
            }
            await load();
        } catch (e) {
            alert('Ошибка обновления: ' + e);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = '🔄 Обновить с железа'; }
        }
    }

    function onSearch(val) {
        searchQuery = (val || '').trim().toLowerCase();
        renderActivePanel();
    }

    function setSwitch(swKey) {
        activeSwitch = swKey;
        closeDrawer();
        renderSwitchSwitcher();
        renderFaceplate();
        renderActivePanel();
    }

    function setQuickFilter(qf) {
        quickFilter = qf;
        document.querySelectorAll('.net-kpi').forEach(el => {
            el.classList.remove('border-green-700/80', 'border-sky-500', 'border-amber-500');
            el.classList.add('border-zinc-800');
        });
        const card = document.getElementById('net-kpi-card-' + qf);
        if (card) {
            card.classList.remove('border-zinc-800');
            card.classList.add('border-green-700/80');
        }
        if (qf === 'alerts') {
            setSubTab('alerts');
        } else {
            if (activeSubTab !== 'ports') setSubTab('ports');
            else renderPortsTable();
        }
    }

    function setScopeFilter(val) { scopeFilter = val; renderPortsTable(); }
    function setOccFilter(val) { occFilter = val; renderPortsTable(); }

    function setSubTab(tab) {
        activeSubTab = tab;
        const tabs = ['ports', 'vlans', 'macs', 'routes', 'alerts'];
        tabs.forEach(t => {
            const btn = document.getElementById('net-subtab-' + t);
            const panel = document.getElementById('net-panel-' + t);
            if (btn) {
                btn.className = t === tab
                    ? 'net-subtab px-3 py-1.5 rounded text-[11px] font-bold uppercase tracking-wider bg-green-900/30 text-green-400 border border-green-700'
                    : 'net-subtab px-3 py-1.5 rounded text-[11px] font-bold uppercase tracking-wider bg-[#121212] text-zinc-400 border border-zinc-800 hover:text-white';
            }
            if (panel) panel.classList.toggle('hidden', t !== tab);
        });
        const pf = document.getElementById('net-ports-filters');
        if (pf) pf.classList.toggle('hidden', tab !== 'ports');
        renderActivePanel();
    }

    function renderAll() {
        if (!state) return;
        const mockBanner = document.getElementById('net-mock-banner');
        if (mockBanner) mockBanner.classList.toggle('hidden', !state.is_mock);

        const badge = document.getElementById('net-mode-badge');
        if (badge) {
            if (state.is_mock) {
                badge.className = 'text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-amber-900/20 text-amber-400 border border-amber-800 flex items-center gap-2';
                badge.innerHTML = '<span class="w-2 h-2 rounded-full bg-amber-400"></span> MOCK';
            } else {
                badge.className = 'text-[10px] font-bold uppercase tracking-widest px-3 py-1.5 rounded bg-green-900/20 text-green-400 border border-green-800 flex items-center gap-2';
                badge.innerHTML = '<span class="w-2 h-2 rounded-full bg-green-500 animate-pulse"></span> LIVE';
            }
        }

        const swBadges = document.getElementById('net-sw-badges');
        if (swBadges) {
            const srcs = (state.meta && state.meta.sources) || {};
            swBadges.innerHTML = Object.entries(srcs).map(([k, v]) => {
                const ok = v.status === 'ok';
                const cls = ok ? 'bg-green-950/40 text-green-400 border-green-800'
                    : (v.status === 'mock' ? 'bg-zinc-900 text-zinc-300 border-zinc-700' : 'bg-red-950/50 text-red-400 border-red-700');
                return `<span class="text-[10px] font-bold uppercase px-2 py-1 rounded border ${cls}" title="${esc(v.mgmt_ip || '')}">${esc(k)}: ${esc(v.status)}</span>`;
            }).join('');
        }

        const sm = document.getElementById('net-stand-mode');
        if (sm && !standModeBusy) {
            const curM = activeStandMode || (state.meta && state.meta.active_stand_mode) || '—';
            sm.textContent = 'LSS: ' + curM;
        }
        const upd = document.getElementById('net-updated-at');
        if (upd) upd.textContent = 'Снимок: ' + ((state.meta && state.meta.generated_at) || '—');

        const s = state.summary || {};
        document.getElementById('net-kpi-total').textContent = s.ports_total ?? '—';
        document.getElementById('net-kpi-up').textContent = s.ports_up ?? '—';
        document.getElementById('net-kpi-free').textContent = s.free_candidates ?? '—';
        document.getElementById('net-kpi-shut').textContent = s.ports_shutdown ?? '—';
        document.getElementById('net-kpi-alerts').textContent = s.alerts_count ?? '—';

        renderSwitchSwitcher();
        renderFaceplate();
        renderActivePanel();
    }

    function renderSwitchSwitcher() {
        const box = document.getElementById('net-sw-switcher');
        if (!box || !state) return;
        const keys = Object.keys(state.switches || {});
        const opts = [...keys, 'all'];
        box.innerHTML = opts.map((k, idx) => {
            const label = k === 'all' ? 'Все свитчи' : (state.switches[k].name || k);
            const active = activeSwitch === k;
            const border = idx > 0 ? 'border-l border-zinc-700' : '';
            const cls = active ? 'bg-green-900/40 text-green-400' : 'text-zinc-400 hover:text-white';
            return `<button onclick="NetworkTab.setSwitch('${esc(k)}')" class="px-3 py-1.5 transition ${border} ${cls}">${esc(label)}</button>`;
        }).join('');
    }

    function renderFaceplate() {
        const grid = document.getElementById('net-faceplate-grid');
        const title = document.getElementById('net-faceplate-title');
        if (!grid || !state) return;

        const swKeys = activeSwitch === 'all' ? Object.keys(state.switches || {}) : [activeSwitch];
        if (activeSwitch === 'all') {
            title.textContent = 'Оба коммутатора (клик по порту — подробности)';
        } else {
            const sw = state.switches[activeSwitch];
            title.textContent = sw ? `${sw.vendor} · ${sw.mgmt_ip} (клик по порту — подробности)` : '';
        }

        grid.innerHTML = swKeys.map(swKey => {
            const sw = state.switches[swKey];
            if (!sw) return '';
            const groups = sw.port_groups || ['ALL'];
            const sections = groups.map(grp => {
                const ports = (sw.ports || []).filter(p => grp === 'ALL' || p.group === grp);
                const tiles = ports.map(p => {
                    const st = OCC_STYLES[p.occupancy] || OCC_STYLES.admin_shutdown;
                    const tip = `${p.id} | ${p.occupancy} | ${p.description || 'без описания'} | VLAN: ${(p.vlans || []).join(',') || '—'}`;
                    const dot = p.scope === 'managed_active'
                        ? '<span class="w-1.5 h-1.5 rounded-full bg-green-400 absolute top-0.5 right-0.5" title="managed_active"></span>'
                        : (p.scope === 'shared_uplink'
                            ? '<span class="w-1.5 h-1.5 rounded-full bg-violet-400 absolute top-0.5 right-0.5" title="shared_uplink"></span>'
                            : '');
                    return `<button onclick="NetworkTab.selectPort('${esc(swKey)}','${esc(p.id)}')" title="${esc(tip)}"
                        class="relative h-8 min-w-[34px] px-1 rounded border text-[10px] font-bold flex items-center justify-center hover:brightness-125 transition ${st.tile}">
                        ${esc(p.num ?? p.id)}${dot}
                    </button>`;
                }).join('');
                return `<div>
                    <div class="text-[10px] uppercase tracking-wider text-zinc-500 mb-1.5">${esc(sw.name)} · ${esc(grp)} (${ports.length})</div>
                    <div class="flex flex-wrap gap-1">${tiles}</div>
                </div>`;
            }).join('');
            return `<div class="space-y-2.5">${sections}</div>`;
        }).join('<div class="border-t border-zinc-800/80 my-2"></div>');
    }

    function selectPort(swKey, portId) {
        const sw = state && state.switches && state.switches[swKey];
        const port = sw && (sw.ports || []).find(p => p.id === portId);
        if (!port) return;
        const drawer = document.getElementById('net-port-drawer');
        const title = document.getElementById('net-drawer-title');
        const body = document.getElementById('net-drawer-body');
        if (!drawer || !title || !body) return;

        title.textContent = `${sw.name} · ${port.name} (${port.speed_gbps}G)`;
        const peerStr = port.peer
            ? Object.entries(port.peer).map(([k, v]) => `<span class="text-zinc-500">${esc(k)}:</span> <span class="text-zinc-200">${esc(v)}</span>`).join(' · ')
            : '<span class="text-zinc-600">нет данных</span>';
        const trx = port.transceiver || {};
        const trxInfo = !trx.present
            ? '<span class="text-zinc-600">модуль не вставлен</span>'
            : [
                trx.type ? `<b>${esc(trx.type)}</b>` : '',
                trx.vendor ? esc(trx.vendor) : '',
                trx.part_number ? `(${esc(trx.part_number)})` : '',
                trx.distance ? esc(trx.distance) : '',
                trx.rx_power ? `Rx:${esc(trx.rx_power)}` : '',
                trx.tx_power ? `Tx:${esc(trx.tx_power)}` : '',
                trx.temp ? `T:${esc(trx.temp)}` : '',
                trx.los ? '<span class="text-red-400 font-bold">LOS!</span>' : '',
                trx.lss_cable ? `<span class="text-sky-300">LSS: ${esc(trx.lss_cable)}</span>` : ''
              ].filter(Boolean).join(' · ');
        const macsStr = (port.macs && port.macs.length)
            ? port.macs.map(m => `<code class="px-1.5 py-0.5 rounded bg-zinc-900 border border-zinc-700 text-green-300">${esc(m)}</code>`).join(' ')
            : '<span class="text-zinc-600">MAC не видны</span>';

        body.innerHTML = `
            <div class="space-y-1.5">
                <div><span class="text-zinc-500">Статус:</span> admin=<b>${esc(port.admin_state)}</b> / oper=<b class="${port.oper_state === 'up' ? 'text-green-400' : 'text-zinc-400'}">${esc(port.oper_state)}</b></div>
                <div><span class="text-zinc-500">Занятость:</span> <span class="text-white">${esc(port.occupancy)}</span></div>
                <div><span class="text-zinc-500">Метка:</span> <span class="text-white">${esc(port.scope)}</span></div>
                <div><span class="text-zinc-500">Описание:</span> <span class="text-zinc-200">${esc(port.description || '—')}</span></div>
            </div>
            <div class="space-y-1.5">
                <div><span class="text-zinc-500">Режим / LAG:</span> ${esc(port.mode)} ${port.lag ? '→ <b>' + esc(port.lag) + '</b>' : ''}</div>
                <div><span class="text-zinc-500">VLAN:</span> <span class="text-sky-300">${esc((port.vlans || []).join(', ') || '—')}</span></div>
                <div><span class="text-zinc-500">Сосед:</span> ${peerStr}</div>
                <div><span class="text-zinc-500">Трансивер:</span> ${trxInfo}</div>
                <div><span class="text-zinc-500">Ошибки (in/out):</span> ${port.in_errors || 0} / ${port.out_errors || 0}</div>
                <div><span class="text-zinc-500">Заметка:</span> <span class="text-amber-300">${esc(port.note || '—')}</span></div>
            </div>
            <div class="space-y-1.5">
                <div class="text-zinc-500">MAC-адреса на порту (${port.mac_count || 0}):</div>
                <div class="flex flex-wrap gap-1">${macsStr}</div>
                ${(port.drift && port.drift.length) ? `<div class="text-amber-400 mt-1">⚠ Дрифт: ${esc(port.drift.join(', '))}</div>` : ''}
            </div>`;
        drawer.classList.remove('hidden');
    }

    function closeDrawer() {
        const d = document.getElementById('net-port-drawer');
        if (d) d.classList.add('hidden');
    }

    function renderActivePanel() {
        if (activeSubTab === 'ports') renderPortsTable();
        else if (activeSubTab === 'vlans') renderVlans();
        else if (activeSubTab === 'macs') renderMacs();
        else if (activeSubTab === 'routes') renderRoutes();
        else if (activeSubTab === 'alerts') renderAlerts();
    }

    function renderPortsTable() {
        const tbody = document.getElementById('net-ports-tbody');
        const cnt = document.getElementById('net-ports-count');
        if (!tbody || !state) return;

        const swKeys = activeSwitch === 'all' ? Object.keys(state.switches || {}) : [activeSwitch];
        let rows = [];
        swKeys.forEach(swKey => {
            const sw = state.switches[swKey];
            (sw && sw.ports || []).forEach(p => rows.push({ swKey, swName: sw.name, ...p }));
        });

        rows = rows.filter(p => {
            if (quickFilter === 'up' && p.oper_state !== 'up') return false;
            if (quickFilter === 'free' && p.occupancy !== 'free_candidate') return false;
            if (quickFilter === 'shut' && p.occupancy !== 'admin_shutdown') return false;
            if (scopeFilter !== 'all' && p.scope !== scopeFilter) return false;
            if (occFilter !== 'all' && p.occupancy !== occFilter) return false;
            if (searchQuery) {
                const hay = [
                    p.swName, p.id, p.name, p.description, p.lag, p.scope, p.occupancy,
                    (p.vlans || []).join(' '), p.note, (p.macs || []).join(' '),
                    p.peer ? JSON.stringify(p.peer) : ''
                ].join(' ').toLowerCase();
                if (!hay.includes(searchQuery)) return false;
            }
            return true;
        });

        if (cnt) cnt.textContent = `Показано: ${rows.length}`;
        if (!rows.length) {
            tbody.innerHTML = '<tr><td colspan="10" class="p-6 text-center text-zinc-500">Порты по фильтру не найдены</td></tr>';
            return;
        }

        tbody.innerHTML = rows.map(p => {
            const occ = OCC_STYLES[p.occupancy] || OCC_STYLES.admin_shutdown;
            const scCls = SCOPE_BADGES[p.scope] || SCOPE_BADGES.owned_hold;
            const linkCls = p.oper_state === 'up' ? 'text-green-400 font-bold' : 'text-zinc-500';
            const trx = p.transceiver || {};
            const errSum = (p.in_errors || 0) + (p.out_errors || 0);
            const errBadge = errSum > 0 ? ` <span class="px-1 rounded bg-red-950 text-red-300 border border-red-700 text-[9px]">err:${errSum}</span>` : '';
            const trxBadge = !trx.present
                ? '<span class="text-zinc-600">—</span>'
                : `<span class="px-1.5 py-0.5 rounded border text-[10px] ${trx.health === 'warn' || trx.los ? 'bg-amber-950/50 border-amber-600 text-amber-300' : 'bg-zinc-900 border-zinc-700 text-zinc-200'}" title="${esc([trx.vendor, trx.part_number, trx.distance, trx.rx_power].filter(Boolean).join(' · '))}">${esc(trx.type || 'SFP')}${trx.los ? ' LOS' : ''}</span>`;
            let peerHtml = '<span class="text-zinc-600">—</span>';
            if (p.peer) {
                if (p.peer.chassis) {
                    const roleCls = p.peer.active_in_mode
                        ? 'bg-green-950/60 border-green-700 text-green-300'
                        : 'bg-zinc-900 border-zinc-700 text-zinc-400';
                    const roleTag = p.peer.role ? ` <span class="px-1.5 py-0.5 rounded border text-[9px] ${roleCls}">${esc(p.peer.role)}</span>` : '';
                    peerHtml = `<span class="text-white font-bold">LSS:${esc(p.peer.chassis)}</span> <span class="text-zinc-400 text-[10px]">${esc(p.peer.iface)}</span>${roleTag}`;
                } else {
                    peerHtml = `<span class="text-zinc-300">${esc(p.peer.sysname || '')}:${esc(p.peer.port || '')}</span>`;
                }
            }
            const modeTxt = [p.mode !== 'none' ? p.mode : '', p.lag || ''].filter(Boolean).join(' / ') || '—';
            const vlanTxt = (p.vlans || []).length ? p.vlans.map(v => `<span class="px-1.5 py-0.5 rounded bg-zinc-900 border border-zinc-700 text-sky-300 text-[10px]">${esc(v)}</span>`).join(' ') : '<span class="text-zinc-600">—</span>';
            return `<tr onclick="NetworkTab.selectPort('${esc(p.swKey)}','${esc(p.id)}')" class="hover:bg-zinc-900/60 cursor-pointer transition">
                <td class="p-2.5 whitespace-nowrap"><span class="text-zinc-500 text-[10px]">${esc(p.swName)}</span> <b class="text-white">${esc(p.id)}</b></td>
                <td class="p-2.5 whitespace-nowrap ${linkCls}">${esc(p.oper_state.toUpperCase())} <span class="text-zinc-500 font-normal text-[10px]">${p.speed_gbps}G</span>${errBadge}</td>
                <td class="p-2.5 whitespace-nowrap">${trxBadge}</td>
                <td class="p-2.5 whitespace-nowrap"><span class="px-2 py-0.5 rounded border text-[10px] ${occ.badge}">${esc(occ.label)}</span></td>
                <td class="p-2.5 whitespace-nowrap"><span class="px-2 py-0.5 rounded border text-[10px] ${scCls}">${esc(p.scope)}</span></td>
                <td class="p-2.5 whitespace-nowrap"><div class="text-zinc-400 text-[10px]">${esc(modeTxt)}</div><div class="mt-0.5 flex flex-wrap gap-1">${vlanTxt}</div></td>
                <td class="p-2.5 text-zinc-200 max-w-[240px] truncate" title="${esc(p.description)}">${esc(p.description || '—')}</td>
                <td class="p-2.5 whitespace-nowrap">${peerHtml}</td>
                <td class="p-2.5 whitespace-nowrap">${p.mac_count ? `<span class="px-1.5 py-0.5 rounded bg-green-950/50 border border-green-800 text-green-300 text-[10px]">${p.mac_count}</span>` : '<span class="text-zinc-600">0</span>'}</td>
                <td class="p-2.5 text-amber-300/90 max-w-[220px] truncate" title="${esc(p.note || '')}">${esc(p.note || '—')}</td>
            </tr>`;
        }).join('');
    }

    function renderVlans() {
        const listEl = document.getElementById('net-vlans-list');
        const detEl = document.getElementById('net-vlan-detail');
        if (!listEl || !detEl || !state) return;

        const items = (state.ipam || []).filter(v => {
            if (!searchQuery) return true;
            return JSON.stringify(v).toLowerCase().includes(searchQuery);
        });

        listEl.innerHTML = items.map(v => {
            const active = v.vlan === selectedVlan;
            const cls = active ? 'border-green-600 bg-green-950/20' : 'border-zinc-800 bg-[#0a0a0a] hover:border-zinc-600';
            const used = (v.allocations || []).length;
            const free = (v.free_ips || []).length;
            return `<button onclick="NetworkTab.selectVlan(${v.vlan})" class="text-left border rounded-lg p-3 transition ${cls}">
                <div class="flex justify-between items-center">
                    <span class="text-white font-bold text-[12px]">VLAN ${esc(v.vlan)} · ${esc(v.name)}</span>
                    <span class="text-[10px] px-2 py-0.5 rounded bg-zinc-900 border border-zinc-700 text-sky-300">${esc(v.vrf)}</span>
                </div>
                <div class="flex justify-between items-center mt-1.5 text-[11px]">
                    <span class="text-green-400 font-bold">${esc(v.subnet)}</span>
                    <span class="text-zinc-400 text-[10px]">занято: <b class="text-white">${used}</b> · свободно: <b class="text-sky-400">${free}</b></span>
                </div>
            </button>`;
        }).join('') || '<div class="text-zinc-500 text-[11px] p-4">VLAN не найдены</div>';

        const cur = items.find(v => v.vlan === selectedVlan) || items[0];
        if (!cur) { detEl.innerHTML = '<div class="text-zinc-500 text-[11px]">Выберите VLAN слева</div>'; return; }

        const allocRows = (cur.allocations || []).map(a => `
            <tr class="border-t border-zinc-900">
                <td class="py-1.5 pr-3 text-green-400 font-bold">${esc(a.ip)}</td>
                <td class="py-1.5 pr-3 text-zinc-200">${esc(a.role)}</td>
                <td class="py-1.5 pr-3 text-zinc-300">${esc(a.node)}</td>
                <td class="py-1.5 text-zinc-500 text-[10px]">${esc(a.source)}</td>
            </tr>`).join('') || '<tr><td colspan="4" class="py-3 text-zinc-600">Статические IP не заведены</td></tr>';

        const freeChips = (cur.free_ips || []).map(ip => `<span class="px-2 py-0.5 rounded bg-sky-950/40 border border-sky-700/60 text-sky-300 text-[11px]">${esc(ip)}</span>`).join(' ') || '<span class="text-zinc-600 text-[11px]">—</span>';
        const epChips = (cur.endpoints || []).map(e => `<span class="px-2 py-0.5 rounded bg-zinc-900 border border-zinc-700 text-zinc-300 text-[10px]">${esc(e)}</span>`).join(' ');

        detEl.innerHTML = `
            <div class="flex flex-wrap justify-between items-center border-b border-zinc-800 pb-2.5 mb-3">
                <div>
                    <div class="text-white font-bold text-[14px]">VLAN ${esc(cur.vlan)} — ${esc(cur.name)}</div>
                    <div class="text-zinc-400 text-[11px] mt-0.5">Подсеть: <b class="text-green-400">${esc(cur.subnet)}</b> · Шлюз: <b>${esc(cur.gateway)}</b> · VRF: <span class="text-sky-300">${esc(cur.vrf)}</span></div>
                </div>
            </div>
            <div class="text-[10px] uppercase tracking-wider text-zinc-500 mb-1.5">Занятые адреса</div>
            <table class="w-full text-left text-[11px] mb-4">
                <thead><tr class="text-[10px] uppercase text-zinc-500"><th class="pb-1">IP</th><th class="pb-1">Роль</th><th class="pb-1">Узел</th><th class="pb-1">Источник</th></tr></thead>
                <tbody>${allocRows}</tbody>
            </table>
            <div class="text-[10px] uppercase tracking-wider text-zinc-500 mb-1.5">Свободные IP в подсети</div>
            <div class="flex flex-wrap gap-1.5 mb-4">${freeChips}</div>
            <div class="text-[10px] uppercase tracking-wider text-zinc-500 mb-1.5">Порты с этим VLAN</div>
            <div class="flex flex-wrap gap-1.5">${epChips}</div>`;
    }

    function selectVlan(vlanId) { selectedVlan = vlanId; renderVlans(); }

    function renderMacs() {
        const tbody = document.getElementById('net-macs-tbody');
        const cnt = document.getElementById('net-macs-count');
        if (!tbody || !state) return;
        const rows = (state.mac_table || []).filter(m => {
            if (activeSwitch !== 'all' && m.switch !== activeSwitch) return false;
            if (!searchQuery) return true;
            return JSON.stringify(m).toLowerCase().includes(searchQuery);
        });
        if (cnt) cnt.textContent = `Записей: ${rows.length}`;
        tbody.innerHTML = rows.map(m => `<tr class="hover:bg-zinc-900/60">
            <td class="p-2.5 text-green-400 font-bold">${esc(m.mac)}</td>
            <td class="p-2.5 text-zinc-200">${esc(m.vendor || '—')}</td>
            <td class="p-2.5 text-zinc-400">${esc(m.switch)}</td>
            <td class="p-2.5 text-white font-bold">${esc(m.port)}</td>
            <td class="p-2.5 text-sky-300">${esc(m.vlan)}</td>
            <td class="p-2.5 text-zinc-500">${esc(m.type)}</td>
        </tr>`).join('') || '<tr><td colspan="6" class="p-6 text-center text-zinc-500">MAC-записи не найдены</td></tr>';
    }

    function populateVrfFilter() {
        const sel = document.getElementById('net-routes-vrf-filter');
        if (!sel || !state) return;
        const vrfs = new Set();
        Object.values(state.switches || {}).forEach(sw => (sw.routes || []).forEach(r => vrfs.add(r.vrf)));
        sel.innerHTML = '<option value="all">Все VRF</option>' + [...vrfs].sort().map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
    }

    function renderRoutes() {
        const tbody = document.getElementById('net-routes-tbody');
        const vrfVal = document.getElementById('net-routes-vrf-filter')?.value || 'all';
        if (!tbody || !state) return;
        const swKeys = activeSwitch === 'all' ? Object.keys(state.switches || {}) : [activeSwitch];
        let rows = [];
        swKeys.forEach(k => {
            const sw = state.switches[k];
            (sw && sw.routes || []).forEach(r => rows.push({ swName: sw.name, ...r }));
        });
        rows = rows.filter(r => {
            if (vrfVal !== 'all' && r.vrf !== vrfVal) return false;
            if (searchQuery && !JSON.stringify(r).toLowerCase().includes(searchQuery)) return false;
            return true;
        });
        tbody.innerHTML = rows.map(r => `<tr class="hover:bg-zinc-900/60">
            <td class="p-2.5 text-zinc-400">${esc(r.swName)}</td>
            <td class="p-2.5"><span class="px-2 py-0.5 rounded bg-zinc-900 border border-zinc-700 text-sky-300 text-[10px]">${esc(r.vrf)}</span></td>
            <td class="p-2.5 text-white font-bold">${esc(r.prefix)}</td>
            <td class="p-2.5 text-green-400">${esc(r.next_hop)}</td>
            <td class="p-2.5 text-zinc-300">${esc(r.description || '—')}</td>
        </tr>`).join('') || '<tr><td colspan="5" class="p-6 text-center text-zinc-500">Маршруты не найдены</td></tr>';
    }

    function renderAlerts() {
        const el = document.getElementById('net-alerts-list');
        if (!el || !state) return;
        const rows = (state.alerts || []).filter(a => {
            if (activeSwitch !== 'all' && a.switch !== activeSwitch) return false;
            if (searchQuery && !JSON.stringify(a).toLowerCase().includes(searchQuery)) return false;
            return true;
        });
        const sevCls = {
            crit: 'border-red-700/80 bg-red-950/30 text-red-300',
            warn: 'border-amber-700/80 bg-amber-950/25 text-amber-300',
            info: 'border-sky-800/70 bg-sky-950/20 text-sky-300',
        };
        el.innerHTML = rows.map(a => `<div class="border rounded-lg p-3.5 text-[11px] ${sevCls[a.severity] || sevCls.info}">
            <div class="flex flex-wrap items-center gap-2 mb-1">
                <span class="uppercase font-bold text-[10px] px-2 py-0.5 rounded bg-black/40 border border-current">${esc(a.severity)}</span>
                <b class="text-white">${esc(a.switch)}</b>
                <span class="text-zinc-300">${esc(a.object)}</span>
                <code class="text-[10px] opacity-80 ml-auto">${esc(a.code)}</code>
            </div>
            <div class="text-zinc-200">${esc(a.message)}</div>
        </div>`).join('') || '<div class="bg-[#0a0a0a] border border-zinc-800 rounded-lg p-6 text-center text-zinc-500 text-[11px]">Расхождений и алертов нет</div>';
    }

    function renderStandModeButton(modeName, busyLabel) {
        const btn = document.getElementById('net-stand-mode-btn');
        const lbl = document.getElementById('net-stand-mode');
        if (!btn || !lbl) return;
        if (busyLabel) {
            lbl.textContent = busyLabel;
            btn.className = 'list-none cursor-wait text-[10px] font-bold uppercase tracking-wider px-2.5 py-1.5 rounded bg-amber-950/70 text-amber-300 border border-amber-500 transition flex items-center gap-1.5 select-none';
            return;
        }
        const m = modeName || activeStandMode || '—';
        lbl.textContent = 'LSS: ' + m;
        const prof = standModesCache.find(x => x.name === m);
        const noJm = prof && !prof.jm_enabled;
        btn.className = noJm
            ? 'list-none cursor-pointer text-[10px] font-bold uppercase tracking-wider px-2.5 py-1.5 rounded bg-violet-950/60 text-violet-300 border border-violet-600/80 hover:border-violet-400 transition flex items-center gap-1.5 select-none'
            : 'list-none cursor-pointer text-[10px] font-bold uppercase tracking-wider px-2.5 py-1.5 rounded bg-zinc-900 text-sky-300 border border-sky-800/80 hover:border-sky-500 transition flex items-center gap-1.5 select-none';
    }

    function renderStandModeOptions(modes, currentMode) {
        const box = document.getElementById('net-stand-mode-options');
        if (!box) return;
        if (!Array.isArray(modes) || !modes.length) {
            box.innerHTML = '<div class="px-3 py-2 text-[11px] text-zinc-500">Профили lss.yml не найдены</div>';
            return;
        }
        box.innerHTML = modes.map(m => {
            const isCur = m.name === currentMode;
            const badge = m.jm_enabled
                ? '<span class="text-[9px] px-1.5 py-0.5 rounded bg-sky-950/60 text-sky-300 border border-sky-800/70">+JM</span>'
                : '<span class="text-[9px] px-1.5 py-0.5 rounded bg-violet-950/60 text-violet-300 border border-violet-800/70">NO JM</span>';
            return `<button type="button" onclick="NetworkTab.switchStandMode('${esc(m.name)}')" class="w-full text-left px-3 py-1.5 hover:bg-zinc-800 transition flex flex-col ${isCur ? 'bg-sky-950/35' : ''}">
                <div class="flex items-center justify-between gap-2 text-[11px] font-bold ${isCur ? 'text-sky-300' : 'text-zinc-200'}">
                    <span>⚡ ${esc(m.name)}</span>
                    <span class="flex items-center gap-1.5">${badge}${isCur ? '<span class="text-[9px] uppercase text-green-400">активен</span>' : ''}</span>
                </div>
                <span class="text-[10px] text-zinc-400 truncate mt-0.5">${esc(m.description || '')}</span>
            </button>`;
        }).join('');
    }

    async function loadStandModes() {
        try {
            const r = await fetch('/api/network/stand-modes');
            if (!r.ok) return;
            const d = await r.json();
            standModesCache = d.modes || [];
            activeStandMode = d.active_mode || activeStandMode;
            renderStandModeOptions(standModesCache, activeStandMode);
            if (d.busy) {
                standModeBusy = true;
                renderStandModeButton(activeStandMode, '⏳ ' + String(d.active_target || 'SWITCH').toUpperCase() + '...');
                startStandSwitchPoll();
            } else {
                standModeBusy = false;
                renderStandModeButton(activeStandMode);
            }
        } catch (e) {
            console.warn('loadStandModes failed:', e);
        }
    }

    function startStandSwitchPoll() {
        if (standPollTimer) clearInterval(standPollTimer);
        standPollTimer = setInterval(async () => {
            try {
                const r = await fetch('/api/network/stand-mode/status');
                if (!r.ok) return;
                const st = await r.json();
                if (!st.running) {
                    clearInterval(standPollTimer);
                    standPollTimer = null;
                    standModeBusy = false;
                    activeStandMode = st.active_mode || activeStandMode;
                    await load();
                    if (st.ok === false) {
                        alert(`Ошибка переключения режима LSS (${st.target}): ${st.error || 'unknown'}\n\n${st.output_tail || ''}`);
                    }
                }
            } catch (e) {
                console.warn('poll stand-mode status failed:', e);
            }
        }, 2000);
    }

    async function switchStandMode(modeName) {
        const menu = document.getElementById('net-stand-mode-menu');
        if (menu) menu.removeAttribute('open');
        if (standModeBusy) return;

        const killBtn = document.getElementById('kill-btn');
        if (killBtn && !killBtn.classList.contains('hidden')) {
            alert('Идёт активный тест — остановите его перед переключением режима генератора.');
            return;
        }

        const prof = standModesCache.find(x => x.name === modeName);
        if (modeName === activeStandMode) {
            if (!confirm(`Режим "${modeName}" уже активен. Переприменить конфигурацию LSS принудительно?`)) return;
        } else {
            const warn = (prof && !prof.jm_enabled)
                ? '\n\n⚠️ В этом режиме пара d1/d2 отдаётся TRex — JMeter и Nginx будут остановлены.'
                : '';
            const desc = prof?.description ? `\n${prof.description}` : '';
            if (!confirm(`Переключить генератор LSS в режим "${modeName}"?${desc}${warn}`)) return;
        }

        standModeBusy = true;
        renderStandModeButton(activeStandMode, '⏳ ' + modeName.toUpperCase() + '...');
        try {
            const r = await fetch('/api/network/stand-mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode: modeName }),
            });
            const d = await r.json().catch(() => ({}));
            if (!r.ok) {
                standModeBusy = false;
                renderStandModeButton(activeStandMode);
                alert(d.detail || d.message || `Ошибка переключения LSS (HTTP ${r.status})`);
                return;
            }
            startStandSwitchPoll();
        } catch (e) {
            standModeBusy = false;
            renderStandModeButton(activeStandMode);
            alert(`Сетевая ошибка при переключении LSS: ${e}`);
        }
    }

    return {
        init, load, refresh, onSearch,
        setSwitch, setQuickFilter, setScopeFilter, setOccFilter,
        setSubTab, selectPort, closeDrawer, selectVlan, renderRoutes,
        switchStandMode
    };
})();
