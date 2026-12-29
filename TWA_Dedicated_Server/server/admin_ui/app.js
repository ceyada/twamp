/* Total War: Arena — Master Control Center v2 (Zero-CDN Frontend) */
(() => {
  const S = {
    key: sessionStorage.getItem('twa_admin_key') || '',
    tab: 'dashboard',
    playerFilter: 'all',
    currentPlayer: null,
    econ: null,
    shop: null,
    srv: null,
    catalogStats: null,
    maps: [],
    selectedPlugin: null,
    selectedModFile: null,
    autoLogTimer: null,
  };

  const TAB_META = {
    dashboard: ['Дашборд сервера', 'Живая телеметрия, онлайн-игроки, активные бои и объявления'],
    players: ['Аккаунты и игроки', 'Редактирование балансов (+/- и =), уровня 1–500, полководцев, отрядов, баны и удаление'],
    economy: ['Экономика Тиров I–X', 'Множитель цен, стартовый капитал, награды за бой и таблица цен по тирам (hot-overlay)'],
    shop: ['Магазин, VIP и Промокоды', 'Витрина FEATURED, VIP-пакеты, наборы, донат-товары /shop и промокоды'],
    mods: ['Моды и Новый Контент', 'Загрузка .pack, PFH4/PFH5-инспектор, PFH5 Mod Builder, пул карт и новости'],
    plugins: ['Плагины и Скрипты', 'Серверные Python-плагины с hot-reload и клиентский UI-скрипт twa_mod.lua'],
    config: ['Настройки сервера', 'Параметры сети, матчмейкинга, платёжных шлюзов и экспертный JSON-редактор'],
    logs: ['Логи и Аудит', 'Живой поток server.log и журнал всех действий администраторов'],
    system: ['Система и Бэкапы', 'Онлайн-резервное копирование SQLite (arena.db) и системная диагностика'],
  };

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmtN = (n) => Number(n || 0).toLocaleString('ru-RU');
  const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleString('ru-RU') : '—';
  const fmtSize = (b) => b >= 1048576 ? (b / 1048576).toFixed(2) + ' МБ' : (b >= 1024 ? (b / 1024).toFixed(1) + ' КБ' : b + ' Б');
  const fmtUptime = (s) => {
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    return (d ? `${d}д ` : '') + `${h}ч ${m}м`;
  };

  function toast(msg, kind = 'ok') {
    const el = $('toast');
    el.textContent = (window.TWA_I18N ? window.TWA_I18N.tr(String(msg)) : msg);
    el.className = 'toast ' + kind;
    el.style.display = 'block';
    clearTimeout(window._twaToast);
    window._twaToast = setTimeout(() => { el.style.display = 'none'; }, 3600);
  }

  async function api(url, opts = {}) {
    const headers = Object.assign({ 'X-Admin-Key': S.key }, opts.headers || {});
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    const r = await fetch(url, { ...opts, headers });
    const data = await r.json().catch(() => ({ status: 'error', message: `HTTP ${r.status}` }));
    if (!r.ok || data.status === 'error') {
      if (r.status === 401) {
        sessionStorage.removeItem('twa_admin_key');
        S.key = '';
      }
      throw new Error(data.message || `HTTP ${r.status}`);
    }
    return data;
  }

  /* ---------- Auth ---------- */
  async function tryLogin(keyVal) {
    S.key = (keyVal || '').trim();
    $('loginError').textContent = '';
    try {
      const dash = await api('/api/admin2/dashboard');
      sessionStorage.setItem('twa_admin_key', S.key);
      $('loginScreen').classList.add('hidden');
      $('appShell').classList.remove('hidden');
      renderDashboard(dash);
      await loadTabData(S.tab);
    } catch (e) {
      $('loginError').textContent = e.message || 'Неверный ключ администратора';
    }
  }

  $('loginBtn').addEventListener('click', () => tryLogin($('loginKey').value));
  $('loginKey').addEventListener('keydown', (e) => { if (e.key === 'Enter') tryLogin($('loginKey').value); });
  $('logoutBtn').addEventListener('click', () => {
    sessionStorage.removeItem('twa_admin_key');
    S.key = '';
    $('appShell').classList.add('hidden');
    $('loginScreen').classList.remove('hidden');
  });
  $('refreshBtn').addEventListener('click', () => refreshAll());

  /* ---------- Navigation ---------- */
  window.switchTab = async function (tabName) {
    S.tab = tabName;
    document.querySelectorAll('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.tab === tabName));
    document.querySelectorAll('.tab-pane').forEach((p) => p.classList.toggle('active', p.id === `tab-${tabName}`));
    const [t, sub] = TAB_META[tabName] || [tabName, ''];
    $('pageTitle').textContent = t;
    $('pageSub').textContent = sub;
    await loadTabData(tabName);
  };

  document.querySelectorAll('.nav-item').forEach((b) => {
    b.addEventListener('click', () => window.switchTab(b.dataset.tab));
  });

  window.refreshAll = async function () {
    try {
      await loadTabData(S.tab);
      toast('Данные обновлены');
    } catch (e) {
      toast(e.message, 'err');
    }
  };

  async function loadTabData(tab) {
    if (tab === 'dashboard') {
      renderDashboard(await api('/api/admin2/dashboard'));
    } else if (tab === 'players') {
      await window.loadPlayers();
    } else if (tab === 'economy') {
      await loadEconomy();
    } else if (tab === 'shop') {
      await loadShopAndPromos();
    } else if (tab === 'mods') {
      await loadModsAndContent();
    } else if (tab === 'plugins') {
      await loadPlugins();
      await loadClientLua();
    } else if (tab === 'config') {
      await loadEconomy();
      renderServerConfigTab();
    } else if (tab === 'logs') {
      await window.loadLogs();
      await loadAudit();
    } else if (tab === 'system') {
      const [dash, mnt, upd] = await Promise.all([
        api('/api/admin2/dashboard'),
        api('/api/admin2/maintenance'),
        api('/api/admin2/updates'),
      ]);
      renderSystemTab(dash);
      renderMaintenanceCard(mnt);
      renderUpdatesCard(upd);
    }
  }

  /* ---------- 1. DASHBOARD ---------- */
  function renderDashboard(d) {
    $('sbServerName').textContent = d.server_name;
    $('topUptime').textContent = `Uptime: ${fmtUptime(d.uptime_sec)}`;
    $('topRam').textContent = `RAM: ${d.system.ram_mb || '—'} МБ`;
    const sum = d.summary || {};
    const rev = Object.entries(sum.revenue_by_currency || {}).map(([c, v]) => `${v} ${c}`).join(' • ') || '0 RUB';

    $('kpiGrid').innerHTML = [
      ['Онлайн сейчас', d.online_count, `В очереди: ${d.queue?.players || 0}`, 'ok'],
      ['Всего аккаунтов', fmtN(sum.total_players), `Забанено: ${sum.banned_players || 0}`, ''],
      ['Активные бои', (d.active_battles || []).length, `Лобби: ${(d.custom_lobbies || []).length} • Голос: ${d.voice_rooms}`, 'blue'],
      ['Активный VIP', fmtN(sum.active_vips), `Всего боёв: ${fmtN(sum.total_battles)}`, 'gold'],
      ['Моды .pack', `${d.mods_enabled_count} / ${d.mods_total}`, d.client_lua_enabled ? 'Client Lua: ВКЛ' : 'Client Lua: выкл', ''],
      ['Плагины (Python)', `${d.plugins_active_count} / ${d.plugins_total}`, 'Hot-reload активен', 'gold'],
      ['Доход (Донаты)', rev, `Оплат: ${sum.paid_donations_count || 0} • Промо: ${sum.promo_redemptions || 0}`, 'gold'],
      ['База данных', `${d.system.db_size_kb} КБ`, `Python ${d.system.python}`, ''],
    ].map(([l, v, s, cls]) => `<div class="kpi ${cls}"><div class="k-lbl">${esc(l)}</div><div class="k-val">${esc(v)}</div><div class="k-sub">${esc(s)}</div></div>`).join('');

    $('dashOnlineCnt').textContent = d.online_count;
    $('dashOnlineList').innerHTML = (d.online_players || []).length
      ? d.online_players.map((p) => `
        <div class="list-item">
          <div><span class="dot live"></span> <b>${esc(p.display_name)}</b> <span class="muted sm">(@${esc(p.username)} • #${esc(p.user_id)})</span></div>
          <div class="btn-row">
            <button class="btn xs ghost" onclick="openPlayerModal('${esc(p.user_id)}')">Редактировать</button>
            <button class="btn xs danger-ghost" onclick="quickKick('${esc(p.user_id)}')">Кик</button>
          </div>
        </div>`).join('')
      : '<div class="muted sm">Сейчас нет игроков в сети (XMPP).</div>';

    $('dashBattles').innerHTML = (d.active_battles || []).length
      ? d.active_battles.map((b) => `<div class="list-item"><div><b>Бой #${esc(b.battle_id)}</b> — <code>${esc(b.map_name)}</code></div><span class="pill pill-blue">${esc(b.players)} игр.</span></div>`).join('')
      : '<div class="muted sm">Активных боёв сейчас нет.</div>';

    $('dashLobbies').innerHTML = (d.custom_lobbies || []).length
      ? d.custom_lobbies.map((l) => `<div class="list-item"><div><b>${esc(l.name)}</b> (#${esc(l.game_id)}) — <code>${esc(l.map)}</code></div><span class="pill pill-gold">${esc(l.players)} игр.</span></div>`).join('')
      : '<div class="muted sm">Приватных лобби сейчас нет.</div>';
  }

  window.sendBroadcast = async function () {
    const text = $('bcText').value.trim();
    const sender = $('bcSender').value.trim() || 'SERVER';
    const also_save_news = $('bcNews').checked;
    if (!text) return toast('Введите текст объявления', 'err');
    try {
      const r = await api('/api/admin2/broadcast', { method: 'POST', body: { sender, text, also_save_news } });
      $('bcText').value = '';
      toast(`Объявление отправлено! Доставлено сессиям: ${r.delivered}`);
    } catch (e) { toast(e.message, 'err'); }
  };

  window.quickKick = async function (uid) {
    try {
      await api(`/api/admin2/players/${uid}/kick`, { method: 'POST', body: { reason: 'Отключён администратором' } });
      toast(`Игрок #${uid} отключён`);
      await loadTabData(S.tab);
    } catch (e) { toast(e.message, 'err'); }
  };

  /* ---------- 2. PLAYERS & INSPECTOR ---------- */
  document.querySelectorAll('#plFilters .seg').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('#plFilters .seg').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      S.playerFilter = btn.dataset.f;
      window.loadPlayers();
    });
  });

  window.loadPlayers = async function () {
    const q = encodeURIComponent($('plSearch').value.trim());
    const d = await api(`/api/admin2/players?q=${q}&filter=${S.playerFilter}`);
    const tb = $('playersTableBody');
    if (!d.players.length) {
      tb.innerHTML = '<tr><td colspan="8" class="muted" style="text-align:center;padding:24px">Аккаунты не найдены</td></tr>';
      return;
    }
    tb.innerHTML = d.players.map((p) => {
      const st = p.is_banned
        ? `<span class="pill pill-err" title="${esc(p.ban_reason)}">BANNED</span>`
        : (p.online ? '<span class="pill pill-ok">ONLINE</span>' : '<span class="pill pill-off">OFFLINE</span>');
      const roleB = p.role && p.role !== 'player' ? `<span class="pill pill-blue">${esc(p.role)}</span>` : '';
      const vipB = p.vip_active ? `<span class="pill pill-gold">${p.vip_remaining_hours}ч</span>` : '<span class="muted">—</span>';
      return `<tr>
        <td><code>#${esc(p.user_id)}</code></td>
        <td><b>${esc(p.display_name)}</b> ${roleB}<div class="muted sm">@${esc(p.username)}</div></td>
        <td>${st}</td>
        <td><b>${p.player_level}</b></td>
        <td><span style="color:var(--gold2)">${fmtN(p.gold)} G</span> • ${fmtN(p.silver)} S • <span style="color:var(--blue)">${fmtN(p.free_xp)} XP</span></td>
        <td>${vipB}</td>
        <td>${p.owned_commanders} полк. • ${p.owned_units} отр.<div class="muted sm">Боёв: ${p.battles} (${p.wins}W) • MMR ${p.mmr}</div></td>
        <td style="text-align:right">
          <div class="btn-row" style="justify-content:flex-end">
            <button class="btn xs primary" onclick="openPlayerModal('${esc(p.user_id)}')">Управлять</button>
            ${p.is_banned
              ? `<button class="btn xs ok-btn" onclick="quickUnban('${esc(p.user_id)}')">Разбан</button>`
              : `<button class="btn xs danger-ghost" onclick="quickBan('${esc(p.user_id)}','${esc(p.username)}')">Бан</button>`}
          </div>
        </td>
      </tr>`;
    }).join('');
  };

  window.quickBan = async function (uid, uname) {
    const reason = prompt(`Причина бана для ${uname} (#${uid}):`, 'Нарушение правил сервера');
    if (reason === null) return;
    try {
      await api(`/api/admin2/players/${uid}/ban`, { method: 'POST', body: { reason, duration_hours: 0 } });
      toast(`Игрок ${uname} забанен`);
      await window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.quickUnban = async function (uid) {
    try {
      await api(`/api/admin2/players/${uid}/unban`, { method: 'POST' });
      toast(`Игрок #${uid} разбанен`);
      await window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.openCreatePlayerModal = function () { $('createPlayerModal').classList.remove('hidden'); };
  window.closeModal = function (id) { $(id).classList.add('hidden'); };

  window.submitCreatePlayer = async function () {
    try {
      const r = await api('/api/admin2/players/create', {
        method: 'POST',
        body: {
          username: $('cpUser').value.trim(),
          password: $('cpPass').value,
          display_name: $('cpNick').value.trim(),
          role: $('cpRole').value,
          gold: $('cpGold').value,
          silver: $('cpSil').value,
          free_xp: $('cpFxp').value,
          vip_days: $('cpVip').value,
        },
      });
      window.closeModal('createPlayerModal');
      ['cpUser', 'cpPass', 'cpNick', 'cpGold', 'cpSil', 'cpFxp', 'cpVip'].forEach((i) => { $(i).value = ''; });
      toast(`Аккаунт ${r.player.username} (#${r.player.user_id}) создан!`);
      await window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  /* Player Inspector Modal */
  document.querySelectorAll('#pmTabs .subtab').forEach((b) => {
    b.addEventListener('click', () => {
      document.querySelectorAll('#pmTabs .subtab').forEach((x) => x.classList.remove('active'));
      document.querySelectorAll('.pm-pane').forEach((p) => p.classList.remove('active'));
      b.classList.add('active');
      $(`pm-${b.dataset.pm}`).classList.add('active');
    });
  });

  window.openPlayerModal = async function (uid) {
    try {
      const d = await api(`/api/admin2/players/${uid}`);
      renderPlayerModal(d.player);
      $('playerModal').classList.remove('hidden');
    } catch (e) { toast(e.message, 'err'); }
  };

  function renderPlayerModal(p) {
    S.currentPlayer = p;
    $('pmTitle').textContent = `${p.display_name} (@${p.username} • #${p.user_id})`;
    $('pmBadges').innerHTML = [
      p.online ? '<span class="pill pill-ok">ONLINE</span>' : '<span class="pill pill-off">OFFLINE</span>',
      p.is_banned ? `<span class="pill pill-err">BANNED: ${esc(p.ban_reason)}</span>` : '',
      `<span class="pill pill-blue">Роль: ${esc(p.role)}</span>`,
      `<span class="pill pill-gold">Уровень ${p.player_level}</span>`,
      `<span class="muted sm">Записей профиля: ${p.total_records} • Создан: ${fmtTime(p.created_at)}</span>`,
    ].join('');

    // Tab 1: General
    $('pmNick').value = p.display_name || '';
    $('pmRole').value = p.role || 'player';
    $('pmNotes').value = p.admin_notes || '';
    $('pmNewPass').value = '';
    $('pmBanReason').value = p.ban_reason || '';
    $('pmBanStatus').innerHTML = p.is_banned
      ? `<div class="err-box">Забанен${p.ban_until ? ' до ' + fmtTime(p.ban_until) : ' навсегда'}: ${esc(p.ban_reason)}</div>`
      : '<span class="pill pill-ok">Аккаунт активен (бана нет)</span>';

    // Tab 2: Resources & Level
    const b = p.balances || {};
    $('pmBalCards').innerHTML = [
      ['Золото', fmtN(b.gold), 'gold'],
      ['Серебро', fmtN(b.silver), ''],
      ['Своб. опыт', fmtN(b.free_xp), 'blue'],
      ['VIP статус', b.vip_active ? `${b.vip_remaining_hours} ч.` : 'Нет', b.vip_active ? 'ok' : ''],
      ['Уровень', p.player_level, 'gold'],
    ].map(([l, v, c]) => `<div class="kpi ${c}"><div class="k-lbl">${l}</div><div class="k-val" style="font-size:20px">${v}</div></div>`).join('');

    $('pmDG').value = 0; $('pmDS').value = 0; $('pmDF').value = 0; $('pmDV').value = 0;
    $('pmSG').value = b.gold; $('pmSS').value = b.silver; $('pmSF').value = b.free_xp; $('pmSV').value = '';
    $('pmLevel').value = p.player_level;

    // Tab 3: Commanders
    $('pmCmdBody').innerHTML = (p.commanders || []).map((c) => `<tr>
      <td><b>${esc(c.key)}</b></td>
      <td><code>${esc(c.faction)}</code></td>
      <td>${c.owned ? '<span class="pill pill-ok">Открыт</span>' : '<span class="pill pill-off">Закрыт</span>'}</td>
      <td><input type="number" min="1" max="10" value="${c.tier || 1}" id="cm_t_${c.key}" style="width:68px"></td>
      <td><input type="number" min="0" value="${c.talent_points}" id="cm_tp_${c.key}" style="width:74px"></td>
      <td><input type="number" min="0" value="${c.commander_xp}" id="cm_xp_${c.key}" style="width:94px"></td>
      <td style="text-align:right">
        <div class="btn-row" style="justify-content:flex-end">
          <button class="btn xs primary" onclick="pmCmdAct('${esc(c.key)}','update')">${c.owned ? 'Применить' : 'Выдать'}</button>
          ${c.owned && c.key !== 'rom_germanicus' ? `<button class="btn xs danger-ghost" onclick="pmCmdAct('${esc(c.key)}','revoke')">Убрать</button>` : ''}
        </div>
      </td>
    </tr>`).join('');

    // Tab 4: Units faction filter
    const facs = [...new Set((p.units || []).map((u) => u.faction))].sort();
    const sel = $('pmUnitFaction');
    const prevFac = sel.value;
    sel.innerHTML = '<option value="all">Все фракции</option>' + facs.map((f) => `<option value="${esc(f)}">${esc(f)}</option>`).join('');
    if (facs.includes(prevFac)) sel.value = prevFac;
    window.renderPmUnits();

    // Tab 5: Stats & History
    const st = p.stats || {};
    $('pmStBat').value = st.battles; $('pmStWin').value = st.wins; $('pmStLoss').value = st.losses;
    $('pmStKills').value = st.total_kills; $('pmStScore').value = st.total_score; $('pmStMmr').value = st.mmr;
    $('pmHistBody').innerHTML = (p.recent_donations || []).length
      ? p.recent_donations.map((d) => {
          const parts = [];
          if (d.gold) parts.push(`${d.gold > 0 ? '+' : ''}${fmtN(d.gold)} G`);
          if (d.silver) parts.push(`${d.silver > 0 ? '+' : ''}${fmtN(d.silver)} S`);
          if (d.free_xp) parts.push(`${d.free_xp > 0 ? '+' : ''}${fmtN(d.free_xp)} FXP`);
          if (d.vip_days) parts.push(`${d.vip_days > 0 ? '+' : ''}${d.vip_days}d VIP`);
          return `<tr><td>${fmtTime(d.created_at)}</td><td><code>${esc(d.provider)}</code></td><td>${parts.join(', ') || '—'}</td><td class="muted">${esc(d.note)}</td></tr>`;
        }).join('')
      : '<tr><td colspan="4" class="muted">История пуста</td></tr>';
  }

  window.nudge = function (id, delta) { $(id).value = Number($(id).value || 0) + delta; };

  window.pmSaveGeneral = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      const r = await api(`/api/admin2/players/${uid}/update`, {
        method: 'POST',
        body: { display_name: $('pmNick').value, role: $('pmRole').value, admin_notes: $('pmNotes').value },
      });
      renderPlayerModal(r.player);
      toast('Параметры аккаунта сохранены');
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmResetPassword = async function () {
    const uid = S.currentPlayer.user_id;
    const password = $('pmNewPass').value;
    try {
      await api(`/api/admin2/players/${uid}/password`, { method: 'POST', body: { password } });
      $('pmNewPass').value = '';
      toast('Пароль успешно изменён (старые сессии сброшены)');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmBan = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      await api(`/api/admin2/players/${uid}/ban`, {
        method: 'POST',
        body: { reason: $('pmBanReason').value, duration_hours: Number($('pmBanHours').value || 0) },
      });
      toast('Игрок заблокирован и отключён от сервера');
      await window.openPlayerModal(uid);
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmUnban = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      await api(`/api/admin2/players/${uid}/unban`, { method: 'POST' });
      toast('Бан снят');
      await window.openPlayerModal(uid);
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmKick = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      const r = await api(`/api/admin2/players/${uid}/kick`, { method: 'POST', body: { reason: 'Отключён администратором' } });
      toast(`Кик выполнен (сессий XMPP: ${r.kicked_sessions}, токенов: ${r.revoked_tokens})`);
      await window.openPlayerModal(uid);
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmProfileAction = async function (action) {
    const uid = S.currentPlayer.user_id;
    if (action === 'reset' && !confirm('ВНИМАНИЕ! Полностью сбросить прогресс, отряды и ресурсы игрока к стартовым?')) return;
    try {
      const r = await api(`/api/admin2/players/${uid}/profile_action`, { method: 'POST', body: { action } });
      renderPlayerModal(r.player);
      toast(action === 'reset' ? 'Профиль сброшен к стартовому' : 'Профиль проверен и восстановлен');
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmDeleteAccount = async function () {
    const p = S.currentPlayer;
    if (!confirm(`УДАЛИТЬ аккаунт ${p.username} (#${p.user_id}) НАВСЕГДА? Это действие необратимо!`)) return;
    try {
      await api(`/api/admin2/players/${p.user_id}`, { method: 'DELETE' });
      window.closeModal('playerModal');
      toast(`Аккаунт ${p.username} удалён навсегда`);
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmApplyDelta = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      const r = await api(`/api/admin2/players/${uid}/update`, {
        method: 'POST',
        body: {
          delta_gold: Number($('pmDG').value || 0),
          delta_silver: Number($('pmDS').value || 0),
          delta_free_xp: Number($('pmDF').value || 0),
          delta_vip_days: Number($('pmDV').value || 0),
          note: $('pmDNote').value,
        },
      });
      renderPlayerModal(r.player);
      toast('Ресурсы обновлены (+/-)');
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmApplyExact = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      const r = await api(`/api/admin2/players/${uid}/update`, {
        method: 'POST',
        body: {
          set_gold: $('pmSG').value,
          set_silver: $('pmSS').value,
          set_free_xp: $('pmSF').value,
          set_vip_days: $('pmSV').value,
          player_level: $('pmLevel').value,
        },
      });
      renderPlayerModal(r.player);
      toast('Точные значения и уровень сохранены');
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmClearVip = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      const r = await api(`/api/admin2/players/${uid}/update`, { method: 'POST', body: { clear_vip: true } });
      renderPlayerModal(r.player);
      toast('VIP-статус снят');
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmCmdAct = async function (ckey, action) {
    const uid = S.currentPlayer.user_id;
    try {
      const body = { commander_key: ckey, action };
      if (action !== 'revoke') {
        body.tier = Number($(`cm_t_${ckey}`).value || 1);
        body.talent_points = Number($(`cm_tp_${ckey}`).value || 0);
        body.commander_xp = Number($(`cm_xp_${ckey}`).value || 0);
      }
      const r = await api(`/api/admin2/players/${uid}/commander`, { method: 'POST', body });
      renderPlayerModal(r.player);
      toast(`Полководец ${ckey} обновлён`);
    } catch (e) { toast(e.message, 'err'); }
  };

  window.renderPmUnits = function () {
    if (!S.currentPlayer) return;
    const q = ($('pmUnitSearch').value || '').trim().toLowerCase();
    const fac = $('pmUnitFaction').value;
    const own = $('pmUnitOwn').value;
    const rows = (S.currentPlayer.units || []).filter((u) => {
      if (fac !== 'all' && u.faction !== fac) return false;
      if (own === 'owned' && !u.owned) return false;
      if (own === 'locked' && u.owned) return false;
      if (q && !u.key.toLowerCase().includes(q)) return false;
      return true;
    }).slice(0, 150);

    $('pmUnitBody').innerHTML = rows.map((u) => `<tr>
      <td><b>${esc(u.key)}</b> ${u.is_premium ? '<span class="pill pill-gold">PREM</span>' : ''}</td>
      <td><code>${esc(u.faction)}</code></td>
      <td>Тир ${u.tier}</td>
      <td>${u.owned ? '<span class="pill pill-ok">Открыт</span>' : '<span class="pill pill-off">Закрыт</span>'}</td>
      <td><input type="number" min="0" value="${u.unit_xp}" id="ux_${u.key}" style="width:92px"></td>
      <td style="text-align:right">
        <div class="btn-row" style="justify-content:flex-end">
          <button class="btn xs primary" onclick="pmUnitAct('${esc(u.key)}','grant')">${u.owned ? 'Задать XP' : 'Открыть'}</button>
          ${u.owned ? `<button class="btn xs danger-ghost" onclick="pmUnitAct('${esc(u.key)}','revoke')">Убрать</button>` : ''}
        </div>
      </td>
    </tr>`).join('');
  };

  window.pmUnitAct = async function (ukey, action) {
    const uid = S.currentPlayer.user_id;
    try {
      const body = { unit_key: ukey, action };
      if (action !== 'revoke') body.unit_xp = Number($(`ux_${ukey}`).value || 0);
      const r = await api(`/api/admin2/players/${uid}/unit`, { method: 'POST', body });
      renderPlayerModal(r.player);
      toast(`Отряд ${ukey} обновлён`);
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmBulkUnits = async function (action) {
    const uid = S.currentPlayer.user_id;
    const fac = $('pmUnitFaction').value;
    if (action === 'grant_faction' && fac === 'all') return toast('Выберите конкретную фракцию в фильтре слева', 'err');
    if (action === 'grant_all' && !confirm('Открыть ВСЕ 317 отрядов этому игроку?')) return;
    try {
      const r = await api(`/api/admin2/players/${uid}/unit`, { method: 'POST', body: { action, faction: fac } });
      renderPlayerModal(r.player);
      toast('Отряды успешно выданы');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.pmSaveStats = async function () {
    const uid = S.currentPlayer.user_id;
    try {
      const r = await api(`/api/admin2/players/${uid}/update`, {
        method: 'POST',
        body: {
          stats: {
            battles: Number($('pmStBat').value || 0),
            wins: Number($('pmStWin').value || 0),
            losses: Number($('pmStLoss').value || 0),
            total_kills: Number($('pmStKills').value || 0),
            total_score: Number($('pmStScore').value || 0),
            mmr: Number($('pmStMmr').value || 1000),
          },
        },
      });
      renderPlayerModal(r.player);
      toast('Статистика и MMR сохранены');
      window.loadPlayers();
    } catch (e) { toast(e.message, 'err'); }
  };

  /* ---------- 3. ECONOMY STUDIO ---------- */
  window.syncMult = function (v) {
    $('ecMultRange').value = v;
    $('ecMultNum').value = v;
  };

  async function loadEconomy() {
    const d = await api('/api/admin2/economy');
    S.econ = d.economy_config || {};
    S.shop = d.shop_config || {};
    S.srv = d.server_config || {};
    S.catalogStats = d.catalog_stats || {};

    $('btnRebuildWad').disabled = !d.wad_available;
    $('btnRebuildWad').title = d.wad_available ? 'Пересобрать базовые JSON из wad.pack' : 'wad.pack не найден рядом — hot-overlay работает без него';

    window.syncMult(S.econ.price_multiplier ?? 1.0);
    $('ecPremRep').value = S.econ.premium_unit_replenish_factor ?? 0.25;
    $('ecVipMult').value = S.srv.vip_reward_multiplier ?? 1.5;

    const st = S.srv.starter_economy || {};
    $('stGold').value = Math.round((st.gold_cents || 0) / 100);
    $('stSilver').value = Math.round((st.silver_cents || 0) / 100);
    $('stFxp').value = Math.round((st.free_xp_cents || 0) / 100);
    $('stVip').value = st.vip_days ?? 7;

    const br = S.srv.battle_rewards || {};
    $('brWinSil').value = Math.round((br.win_silver_cents || 0) / 100);
    $('brLossSil').value = Math.round((br.loss_silver_cents || 0) / 100);
    $('brWinUxp').value = Math.round((br.win_unit_xp_cents || 0) / 100);
    $('brLossUxp').value = Math.round((br.loss_unit_xp_cents || 0) / 100);
    $('brWinCxp').value = Math.round((br.win_commander_xp_cents || 0) / 100);
    $('brLossCxp').value = Math.round((br.loss_commander_xp_cents || 0) / 100);
    $('brWinFxp').value = Math.round((br.win_free_xp_cents || 0) / 100);
    $('brLossFxp').value = Math.round((br.loss_free_xp_cents || 0) / 100);

    const cols = [
      'unit_unlock_xp_by_tier',
      'unit_silver_cost_by_tier',
      'unit_replenish_full_silver_by_tier',
      'equipment_xp_by_tier',
      'equipment_silver_by_tier',
      'commander_tier_xp_by_tier',
      'consumable_silver_by_tier',
      'consumable_gold_by_tier',
    ];
    const romans = ['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X'];
    $('economyMatrixBody').innerHTML = Array.from({ length: 10 }, (_, idx) => {
      const t = String(idx + 1);
      return `<tr><td><b>Тир ${romans[idx + 1]}</b></td>${cols.map((c) => `<td><input type="number" min="0" data-ec="${c}" data-t="${t}" value="${(S.econ[c] || {})[t] ?? 0}"></td>`).join('')}</tr>`;
    }).join('');
  }

  window.saveEconomyAll = async function () {
    const econ = Object.assign({}, S.econ);
    econ.price_multiplier = Number($('ecMultNum').value || 1.0);
    econ.premium_unit_replenish_factor = Number($('ecPremRep').value || 0.25);
    document.querySelectorAll('#economyMatrixBody input[data-ec]').forEach((inp) => {
      const c = inp.dataset.ec, t = inp.dataset.t;
      if (!econ[c]) econ[c] = {};
      econ[c][t] = Math.max(0, Number(inp.value || 0));
    });

    const srvPatch = {
      vip_reward_multiplier: Number($('ecVipMult').value || 1.5),
      starter_economy: {
        gold_cents: Math.max(0, Number($('stGold').value || 0)) * 100,
        silver_cents: Math.max(0, Number($('stSilver').value || 0)) * 100,
        free_xp_cents: Math.max(0, Number($('stFxp').value || 0)) * 100,
        vip_days: Math.max(0, Number($('stVip').value || 0)),
      },
      battle_rewards: {
        win_silver_cents: Math.max(0, Number($('brWinSil').value || 0)) * 100,
        loss_silver_cents: Math.max(0, Number($('brLossSil').value || 0)) * 100,
        win_unit_xp_cents: Math.max(0, Number($('brWinUxp').value || 0)) * 100,
        loss_unit_xp_cents: Math.max(0, Number($('brLossUxp').value || 0)) * 100,
        win_commander_xp_cents: Math.max(0, Number($('brWinCxp').value || 0)) * 100,
        loss_commander_xp_cents: Math.max(0, Number($('brLossCxp').value || 0)) * 100,
        win_free_xp_cents: Math.max(0, Number($('brWinFxp').value || 0)) * 100,
        loss_free_xp_cents: Math.max(0, Number($('brLossFxp').value || 0)) * 100,
      },
    };
    try {
      await api('/api/admin2/economy/save', { method: 'POST', body: { economy_config: econ, server_config: srvPatch } });
      S.econ = econ;
      toast('Экономика сохранена и применена на лету!');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.rebuildFromWad = async function () {
    if (!confirm('Запустить полную пересборку каталога из wad.pack? Это займёт ~10 секунд.')) return;
    toast('Пересборка из wad.pack...');
    try {
      await api('/api/admin2/economy/rebuild_wad', { method: 'POST' });
      toast('Базовый каталог успешно пересобран из wad.pack!');
    } catch (e) { toast(e.message, 'err'); }
  };

  /* ---------- 4. SHOP, VIP & PROMOS ---------- */
  async function loadShopAndPromos() {
    await loadEconomy();
    const sc = S.shop || {};
    const conv = sc.conversion_rates || {};
    $('shSilRate').value = conv.silver_per_1_gold ?? 500;
    $('shFxpRate').value = conv.free_xp_per_1_gold ?? 25;

    const ckeys = S.catalogStats?.commander_keys || [];
    const show = sc.featured_showcase || {};
    $('shPromoCmd').innerHTML = ckeys.map((k) => `<option value="${esc(k)}" ${k === show.promotion_commander ? 'selected' : ''}>${esc(k)}</option>`).join('');
    $('shFeatCmds').value = (show.featured_commanders || []).join(', ');
    $('shTopCmds').value = (show.top_seller_commanders || []).join(', ');

    renderVipRows(sc.vip_packages || []);
    renderBundleRows(sc.shop_bundles || []);
    renderDonProdRows(sc.donation_products || []);

    const [pr, dn] = await Promise.all([api('/api/admin/promos'), api('/api/admin/donations')]);
    $('promosV2Body').innerHTML = (pr.promos || []).map((p) => {
      const rw = [p.gold ? `${p.gold}G` : '', p.silver ? `${fmtN(p.silver)}S` : '', p.free_xp ? `${fmtN(p.free_xp)}FXP` : '', p.vip_days ? `${p.vip_days}d VIP` : ''].filter(Boolean).join(' + ');
      return `<tr><td><code>${esc(p.code)}</code></td><td>${rw}</td><td>${p.used_count}/${p.max_uses || '∞'}</td><td><button class="btn xs danger-ghost" onclick="delPromoV2('${esc(p.code)}')">✕</button></td></tr>`;
    }).join('') || '<tr><td colspan="4" class="muted">Нет промокодов</td></tr>';

    $('donationsV2Body').innerHTML = (dn.donations || []).slice(0, 40).map((d) => {
      const rw = [d.gold ? `${d.gold}G` : '', d.silver ? `${fmtN(d.silver)}S` : '', d.free_xp ? `${fmtN(d.free_xp)}FXP` : '', d.vip_days ? `${d.vip_days}d VIP` : ''].filter(Boolean).join(', ');
      return `<tr><td class="sm">${fmtTime(d.created_at)}</td><td>${esc(d.username)}</td><td><code>${esc(d.provider)}</code></td><td class="sm">${rw}</td><td>${d.amount_money > 0 ? `${d.amount_money} ${esc(d.currency)}` : '—'}</td></tr>`;
    }).join('') || '<tr><td colspan="5" class="muted">Транзакций пока нет</td></tr>';
  }

  function renderVipRows(list) {
    $('vipPkgBody').innerHTML = list.map((v, i) => `<tr>
      <td><input value="${esc(v.name || '')}" data-vk="name" data-i="${i}" style="min-width:175px"></td>
      <td><input type="number" value="${v.vip_days || 1}" data-vk="vip_days" data-i="${i}" style="width:70px"></td>
      <td><input type="number" value="${v.gold_cost || 250}" data-vk="gold_cost" data-i="${i}" style="width:90px"></td>
      <td><button class="btn xs danger-ghost" onclick="this.closest('tr').remove()">✕</button></td>
    </tr>`).join('');
  }
  window.addVipRow = function () {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td><input value="premium_account_custom" data-vk="name"></td><td><input type="number" value="7" data-vk="vip_days" style="width:70px"></td><td><input type="number" value="1000" data-vk="gold_cost" style="width:90px"></td><td><button class="btn xs danger-ghost" onclick="this.closest('tr').remove()">✕</button></td>`;
    $('vipPkgBody').appendChild(tr);
  };

  function renderBundleRows(list) {
    $('bundlePkgBody').innerHTML = list.map((b) => `<tr>
      <td><input value="${esc(b.name || '')}" data-bk="name" style="min-width:175px"><input type="hidden" value="${esc(b.loc_key || 'package_booster_bundle')}" data-bk="loc_key"></td>
      <td><input type="number" value="${b.gold_cost || 500}" data-bk="gold_cost" style="width:74px"></td>
      <td><input type="number" value="${b.vip_days || 0}" data-bk="vip_days" style="width:58px"></td>
      <td><input type="number" value="${b.silver || 0}" data-bk="silver" style="width:92px"></td>
      <td><input type="number" value="${b.free_xp || 0}" data-bk="free_xp" style="width:82px"></td>
      <td><button class="btn xs danger-ghost" onclick="this.closest('tr').remove()">✕</button></td>
    </tr>`).join('');
  }
  window.addBundleRow = function () {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td><input value="shop_bundle_custom_${Date.now()%1000}" data-bk="name"><input type="hidden" value="package_booster_bundle" data-bk="loc_key"></td><td><input type="number" value="1000" data-bk="gold_cost" style="width:74px"></td><td><input type="number" value="3" data-bk="vip_days" style="width:58px"></td><td><input type="number" value="250000" data-bk="silver" style="width:92px"></td><td><input type="number" value="10000" data-bk="free_xp" style="width:82px"></td><td><button class="btn xs danger-ghost" onclick="this.closest('tr').remove()">✕</button></td>`;
    $('bundlePkgBody').appendChild(tr);
  };

  function renderDonProdRows(list) {
    $('donProdBody').innerHTML = list.map((p) => `<tr>
      <td><input value="${esc(p.product_id || '')}" data-dk="product_id" style="width:110px"></td>
      <td><input value="${esc(p.title || '')}" data-dk="title"></td>
      <td><input type="number" value="${p.price || 100}" data-dk="price" style="width:80px"></td>
      <td><input type="number" value="${p.gold || 0}" data-dk="gold" style="width:80px"></td>
      <td><input type="number" value="${p.vip_days || 0}" data-dk="vip_days" style="width:62px"></td>
      <td><input type="number" value="${p.silver || 0}" data-dk="silver" style="width:90px"></td>
      <td><input value="${esc(p.badge || '')}" data-dk="badge" style="width:80px"></td>
      <td><button class="btn xs danger-ghost" onclick="this.closest('tr').remove()">✕</button></td>
    </tr>`).join('');
  }
  window.addDonProdRow = function () {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td><input value="pack_custom" data-dk="product_id" style="width:110px"></td><td><input value="Новый набор" data-dk="title"></td><td><input type="number" value="490" data-dk="price" style="width:80px"></td><td><input type="number" value="2500" data-dk="gold" style="width:80px"></td><td><input type="number" value="7" data-dk="vip_days" style="width:62px"></td><td><input type="number" value="0" data-dk="silver" style="width:90px"></td><td><input value="NEW" data-dk="badge" style="width:80px"></td><td><button class="btn xs danger-ghost" onclick="this.closest('tr').remove()">✕</button></td>`;
    $('donProdBody').appendChild(tr);
  };

  window.saveShopVisual = async function () {
    const sc = Object.assign({}, S.shop);
    sc.conversion_rates = {
      silver_per_1_gold: Math.max(1, Number($('shSilRate').value || 500)),
      free_xp_per_1_gold: Math.max(1, Number($('shFxpRate').value || 25)),
    };
    sc.featured_showcase = {
      promotion_commander: $('shPromoCmd').value,
      featured_commanders: $('shFeatCmds').value.split(',').map((x) => x.trim()).filter(Boolean),
      top_seller_commanders: $('shTopCmds').value.split(',').map((x) => x.trim()).filter(Boolean),
    };
    sc.vip_packages = [...$('vipPkgBody').querySelectorAll('tr')].map((tr) => {
      const name = tr.querySelector('[data-vk="name"]').value.trim();
      return {
        name,
        po_id: `purchase_${name}`,
        vip_days: Math.max(1, Number(tr.querySelector('[data-vk="vip_days"]').value || 1)),
        gold_cost: Math.max(0, Number(tr.querySelector('[data-vk="gold_cost"]').value || 0)),
      };
    }).filter((x) => x.name);
    sc.shop_bundles = [...$('bundlePkgBody').querySelectorAll('tr')].map((tr) => {
      const name = tr.querySelector('[data-bk="name"]').value.trim();
      return {
        name,
        po_id: `purchase_${name}`,
        loc_key: tr.querySelector('[data-bk="loc_key"]').value || 'package_booster_bundle',
        gold_cost: Math.max(0, Number(tr.querySelector('[data-bk="gold_cost"]').value || 0)),
        vip_days: Math.max(0, Number(tr.querySelector('[data-bk="vip_days"]').value || 0)),
        silver: Math.max(0, Number(tr.querySelector('[data-bk="silver"]').value || 0)),
        free_xp: Math.max(0, Number(tr.querySelector('[data-bk="free_xp"]').value || 0)),
      };
    }).filter((x) => x.name);
    sc.donation_products = [...$('donProdBody').querySelectorAll('tr')].map((tr) => ({
      product_id: tr.querySelector('[data-dk="product_id"]').value.trim(),
      title: tr.querySelector('[data-dk="title"]').value.trim(),
      price: Number(tr.querySelector('[data-dk="price"]').value || 0),
      currency: S.srv?.monetization?.store_currency || 'RUB',
      gold: Number(tr.querySelector('[data-dk="gold"]').value || 0),
      vip_days: Number(tr.querySelector('[data-dk="vip_days"]').value || 0),
      silver: Number(tr.querySelector('[data-dk="silver"]').value || 0),
      free_xp: 0,
      badge: tr.querySelector('[data-dk="badge"]').value.trim(),
    })).filter((x) => x.product_id);

    try {
      await api('/api/admin2/economy/save', { method: 'POST', body: { shop_config: sc } });
      S.shop = sc;
      toast('Магазин и курсы обмена сохранены и применены мгновенно!');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.createPromoV2 = async function () {
    try {
      await api('/api/admin/promos', {
        method: 'POST',
        body: {
          code: $('p2Code').value,
          gold: Number($('p2Gold').value || 0),
          silver: Number($('p2Sil').value || 0),
          free_xp: Number($('p2Fxp').value || 0),
          vip_days: Number($('p2Vip').value || 0),
          max_uses: Number($('p2Max').value || 0),
          description: $('p2Desc').value,
        },
      });
      $('p2Code').value = '';
      toast('Промокод создан');
      await loadShopAndPromos();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.delPromoV2 = async function (code) {
    try {
      await api(`/api/admin/promos/${encodeURIComponent(code)}`, { method: 'DELETE' });
      toast(`Промокод ${code} удалён`);
      await loadShopAndPromos();
    } catch (e) { toast(e.message, 'err'); }
  };

  /* ---------- 5. MODS & CONTENT STUDIO ---------- */
  const dz = $('modDropZone'), fi = $('modFileInput');
  dz.addEventListener('click', () => fi.click());
  dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('drag'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('drag'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault(); dz.classList.remove('drag');
    if (e.dataTransfer.files[0]) selectModFile(e.dataTransfer.files[0]);
  });
  fi.addEventListener('change', () => { if (fi.files[0]) selectModFile(fi.files[0]); });

  function selectModFile(f) {
    S.selectedModFile = f;
    $('modDropLabel').innerHTML = `Выбран файл: <b>${esc(f.name)}</b> (${fmtSize(f.size)})`;
  }

  window.uploadModPack = async function () {
    if (!S.selectedModFile) return toast('Сначала выберите .pack файл', 'err');
    const fd = new FormData();
    fd.append('file', S.selectedModFile);
    fd.append('version', $('modUpVer').value.trim() || '1.0');
    fd.append('description', $('modUpDesc').value.trim());
    fd.append('required', $('modUpReq').checked ? '1' : '0');
    try {
      const r = await api('/api/admin2/mods/upload', { method: 'POST', body: fd });
      S.selectedModFile = null;
      $('modDropLabel').innerHTML = 'Перетащите файл <b>.pack</b> сюда или нажмите для выбора';
      toast(`Мод ${r.mod.filename} загружен!`);
      await loadModsAndContent();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.addBuilderFileRow = function (pathVal = 'script\\custom_server_info.lua', contentVal = '-- Custom mod file packed by TWA Control Center v2\n') {
    const wrap = $('bldFilesWrap');
    const div = document.createElement('div');
    div.className = 'subcard mt-8 bld-row';
    div.innerHTML = `
      <div class="row-between">
        <input class="bld-path" value="${esc(pathVal)}" placeholder="Путь внутри .pack (напр. script\\my_mod.lua)">
        <button class="btn xs danger-ghost" onclick="this.closest('.bld-row').remove()">✕</button>
      </div>
      <textarea class="bld-content code-editor mt-6" style="min-height:80px">${esc(contentVal)}</textarea>`;
    wrap.appendChild(div);
  };

  window.buildCustomPack = async function () {
    const files = [...document.querySelectorAll('.bld-row')].map((r) => ({
      path: r.querySelector('.bld-path').value.trim(),
      content: r.querySelector('.bld-content').value,
    })).filter((f) => f.path);
    try {
      const r = await api('/api/admin2/mods/build', {
        method: 'POST',
        body: {
          filename: $('bldName').value.trim() || 'server_custom_mod.pack',
          version: $('bldVer').value.trim() || '1.0',
          description: $('bldDesc').value.trim(),
          required: true,
          files,
        },
      });
      toast(`PFH5 мод ${r.mod.filename} собран (${r.mod.files_count} файлов)!`);
      await loadModsAndContent();
    } catch (e) { toast(e.message, 'err'); }
  };

  async function loadModsAndContent() {
    const [md, mp, nw] = await Promise.all([api('/api/admin2/mods'), api('/api/admin2/maps'), api('/api/admin2/news')]);
    $('modsGlobalEnabled').checked = !!md.mods_enabled;
    $('modsCountBadge').textContent = md.mods.length;
    $('modsDirLabel').textContent = md.mods_dir;
    if (!$('bldFilesWrap').children.length) window.addBuilderFileRow();

    $('modsTableBody').innerHTML = md.mods.length
      ? md.mods.map((m) => `<tr>
          <td><b>${esc(m.filename)}</b> ${m.required ? '<span class="pill pill-gold">REQ</span>' : ''}</td>
          <td>${m.enabled ? '<span class="pill pill-ok">Активен</span>' : '<span class="pill pill-off">Выключен</span>'}</td>
          <td>${esc(m.version)}</td>
          <td>${fmtSize(m.size)}</td>
          <td><code title="${esc(m.sha256)}">${esc(m.sha256.slice(0, 12))}…</code></td>
          <td class="muted sm">${esc(m.description)}</td>
          <td style="text-align:right">
            <div class="btn-row" style="justify-content:flex-end">
              <button class="btn xs ghost" onclick="toggleModEnabled('${esc(m.filename)}', ${!m.enabled})">${m.enabled ? 'Выкл' : 'Вкл'}</button>
              <button class="btn xs ghost" onclick="inspectModPack('${esc(m.filename)}')">Содержимое</button>
              <a class="btn xs ghost" href="/api/mods/download/${encodeURIComponent(m.filename)}" target="_blank">↓</a>
              <button class="btn xs danger-ghost" onclick="deleteModPack('${esc(m.filename)}')">✕</button>
            </div>
          </td>
        </tr>`).join('')
      : '<tr><td colspan="7" class="muted" style="text-align:center;padding:20px">Модов .pack пока нет — загрузите файл или соберите новый в PFH5 Builder</td></tr>';

    // Maps Pool
    S.maps = mp.maps || [];
    $('defaultMapSelect').innerHTML = S.maps.map((m) => `<option value="${esc(m.key)}" ${m.key === mp.default_map ? 'selected' : ''}>${esc(m.key)}</option>`).join('');
    $('mapsGrid').innerHTML = S.maps.map((m) => `
      <label class="map-chip ${m.enabled ? '' : 'off'}">
        <input type="checkbox" data-map="${esc(m.key)}" ${m.enabled ? 'checked' : ''} onchange="this.closest('label').classList.toggle('off', !this.checked)">
        <span>${esc(m.key)}</span>
      </label>`).join('');

    // News
    $('newsList').innerHTML = (nw.news || []).length
      ? nw.news.map((n) => `
        <div class="list-item">
          <div>
            <div>${n.pinned ? '<span class="pill pill-gold">PIN</span> ' : ''}<b>${esc(n.title)}</b> <span class="muted sm">• ${fmtTime(n.created_at)}</span></div>
            <div class="muted sm mt-4">${esc(n.content)}</div>
          </div>
          <button class="btn xs danger-ghost" onclick="delNewsItem(${n.id})">✕</button>
        </div>`).join('')
      : '<div class="muted sm">Пользовательских новостей нет (в игре отображается стандартный MOTD).</div>';
  }

  window.toggleModsGlobal = async function (val) {
    try {
      await api('/api/admin2/economy/save', { method: 'POST', body: { server_config: { mods_enabled: val } } });
      toast(val ? 'Раздача модов включена' : 'Раздача модов отключена');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.toggleModEnabled = async function (fname, enabled) {
    try {
      await api(`/api/admin2/mods/${encodeURIComponent(fname)}/meta`, { method: 'POST', body: { enabled } });
      toast(`Мод ${fname}: ${enabled ? 'включён' : 'выключен'}`);
      await loadModsAndContent();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.inspectModPack = async function (fname) {
    try {
      const r = await api(`/api/admin2/mods/${encodeURIComponent(fname)}/inspect`);
      const p = r.pack;
      $('pkTitle').textContent = `Архив: ${p.filename}`;
      $('pkMeta').textContent = `${p.magic} (${p.pack_type}) • ${p.encrypted ? 'Encrypted' : 'Plain'} • Файлов: ${p.total_files} • Размер: ${fmtSize(p.size)}`;
      $('pkBody').innerHTML = (p.files || []).map((f) => `<tr><td><code>${esc(f.path)}</code></td><td style="text-align:right">${fmtSize(f.size)}</td></tr>`).join('')
        || '<tr><td colspan="2" class="muted">Архив пуст</td></tr>';
      $('packModal').classList.remove('hidden');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.deleteModPack = async function (fname) {
    if (!confirm(`Удалить мод ${fname} с сервера?`)) return;
    try {
      await api(`/api/admin2/mods/${encodeURIComponent(fname)}`, { method: 'DELETE' });
      toast(`Мод ${fname} удалён`);
      await loadModsAndContent();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.saveMapsPool = async function () {
    const disabled_maps = [...$('mapsGrid').querySelectorAll('input[data-map]')].filter((c) => !c.checked).map((c) => c.dataset.map);
    const default_map = $('defaultMapSelect').value;
    try {
      await api('/api/admin2/maps', { method: 'POST', body: { disabled_maps, default_map } });
      toast('Пул боевых карт обновлён на лету!');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.createNewsItem = async function () {
    try {
      await api('/api/admin2/news', {
        method: 'POST',
        body: { title: $('nwTitle').value, content: $('nwContent').value, url: $('nwUrl').value, pinned: $('nwPinned').checked },
      });
      $('nwTitle').value = ''; $('nwContent').value = ''; $('nwUrl').value = ''; $('nwPinned').checked = false;
      toast('Новость опубликована');
      await loadModsAndContent();
    } catch (e) { toast(e.message, 'err'); }
  };

  window.delNewsItem = async function (id) {
    try {
      await api(`/api/admin2/news/${id}`, { method: 'DELETE' });
      toast('Новость удалена');
      await loadModsAndContent();
    } catch (e) { toast(e.message, 'err'); }
  };

  /* ---------- 6. PLUGINS & LUA SCRIPTS ---------- */
  window.switchPluginSub = function (sub, btn) {
    document.querySelectorAll('#tab-plugins .subtab').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('#tab-plugins .subpane').forEach((p) => p.classList.remove('active'));
    btn.classList.add('active');
    $(`sub-${sub}`).classList.add('active');
  };

  async function loadPlugins() {
    const d = await api('/api/admin2/plugins');
    $('plgCount').textContent = d.plugins.length;
    $('plgConsole').textContent = (d.console || []).join('\n') || '(консоль плагинов пока пуста)';
    $('pluginsList').innerHTML = d.plugins.map((p) => `
      <div class="plg-row ${S.selectedPlugin === p.id ? 'active' : ''}" onclick="selectPlugin('${esc(p.id)}')">
        <div class="row-between">
          <b>${esc(p.id)}.py</b>
          <span class="pill ${p.active ? 'pill-ok' : (p.last_error ? 'pill-err' : 'pill-off')}">${p.active ? 'ACTIVE' : (p.last_error ? 'ERROR' : 'OFF')}</span>
        </div>
        <div class="muted sm mt-4">${esc(p.meta?.description || p.meta?.name || '')}</div>
        <div class="row-between mt-6">
          <span class="muted sm">Хуки: ${esc((p.hooks || []).join(', ') || '—')}</span>
          <button class="btn xs ghost" onclick="event.stopPropagation();togglePluginQuick('${esc(p.id)}', ${!p.enabled})">${p.enabled ? 'Выкл' : 'Вкл'}</button>
        </div>
      </div>`).join('');
    if (!S.selectedPlugin && d.plugins.length) await window.selectPlugin(d.plugins[0].id);
  }

  window.selectPlugin = async function (name) {
    S.selectedPlugin = name;
    try {
      const d = await api(`/api/admin2/plugins/${encodeURIComponent(name)}`);
      const p = d.plugin;
      $('plgNameInp').value = p.id;
      $('plgEnabledChk').checked = !!p.enabled;
      $('plgCodeArea').value = p.code || '';
      if (p.last_error) {
        $('plgErrBox').textContent = p.last_error;
        $('plgErrBox').classList.remove('hidden');
      } else {
        $('plgErrBox').classList.add('hidden');
      }
      document.querySelectorAll('.plg-row').forEach((r) => r.classList.toggle('active', r.textContent.includes(`${name}.py`)));
    } catch (e) { toast(e.message, 'err'); }
  };

  window.togglePluginQuick = async function (name, enabled) {
    try {
      await api(`/api/admin2/plugins/${encodeURIComponent(name)}/toggle`, { method: 'POST', body: { enabled } });
      toast(`Плагин ${name}: ${enabled ? 'включён' : 'выключен'}`);
      await loadPlugins();
      if (S.selectedPlugin === name) await window.selectPlugin(name);
    } catch (e) { toast(e.message, 'err'); }
  };

  window.newPluginTemplate = function (kind) {
    S.selectedPlugin = null;
    $('plgErrBox').classList.add('hidden');
    $('plgEnabledChk').checked = true;
    if (kind === 'chat') {
      $('plgNameInp').value = 'custom_chat_cmd';
      $('plgCodeArea').value = `PLUGIN_META = {\n    "name": "Custom Chat Command",\n    "version": "1.0",\n    "author": "Admin",\n    "description": "Пример собственной чат-команды /roll",\n}\n\nimport random\n\ndef on_chat_message(ctx, user_id, username, room_jid, text):\n    if text.strip().lower() == "/roll":\n        n = random.randint(1, 100)\n        return f"{username} выбросил случайное число: {n} (1-100)"\n`;
    } else if (kind === 'event') {
      $('plgNameInp').value = 'happy_hour_gold';
      $('plgCodeArea').value = `PLUGIN_META = {\n    "name": "Happy Hour Gold Bonus",\n    "version": "1.0",\n    "author": "Admin",\n    "description": "Выдаёт +50 Золота за каждую победу в бою",\n}\n\ndef on_battle_reward(ctx, user_id, battle_info, rewards):\n    if battle_info.get("won"):\n        ctx.grant(int(user_id), gold=50, note="Бонус +50 Золота за победу")\n        ctx.log(f"uid={user_id} получил +50 Gold за победу!")\n        return {"gold": 50}\n    return {}\n`;
    } else {
      $('plgNameInp').value = 'my_plugin';
      $('plgCodeArea').value = `PLUGIN_META = {\n    "name": "My Server Plugin",\n    "version": "1.0",\n    "author": "Admin",\n    "description": "Описание нового плагина",\n}\n\ndef on_load(ctx):\n    ctx.log("Плагин успешно загружен!")\n`;
    }
  };

  window.saveCurrentPlugin = async function () {
    const name = $('plgNameInp').value.trim();
    try {
      const r = await api('/api/admin2/plugins/save', {
        method: 'POST',
        body: { name, code: $('plgCodeArea').value, enabled: $('plgEnabledChk').checked },
      });
      S.selectedPlugin = r.plugin.id;
      toast(`Плагин ${r.plugin.id}.py сохранён и перезагружен!`);
      await loadPlugins();
      await window.selectPlugin(r.plugin.id);
    } catch (e) { toast(e.message, 'err'); }
  };

  window.reloadCurrentPlugin = async function () {
    const name = $('plgNameInp').value.trim();
    if (!name) return;
    try {
      await api(`/api/admin2/plugins/${encodeURIComponent(name)}/reload`, { method: 'POST' });
      toast(`Плагин ${name} перезагружен`);
      await loadPlugins();
      await window.selectPlugin(name);
    } catch (e) { toast(e.message, 'err'); }
  };

  window.deleteCurrentPlugin = async function () {
    const name = $('plgNameInp').value.trim();
    if (!name || !confirm(`Удалить плагин ${name}.py?`)) return;
    try {
      await api(`/api/admin2/plugins/${encodeURIComponent(name)}`, { method: 'DELETE' });
      S.selectedPlugin = null;
      $('plgNameInp').value = ''; $('plgCodeArea').value = '';
      toast(`Плагин ${name}.py удалён`);
      await loadPlugins();
    } catch (e) { toast(e.message, 'err'); }
  };

  async function loadClientLua() {
    const d = await api('/api/admin2/client_lua');
    $('luaEnabledChk').checked = !!d.client_lua.enabled;
    $('luaCodeArea').value = d.client_lua.code || '';
  }

  window.saveClientLua = async function () {
    try {
      await api('/api/admin2/client_lua', {
        method: 'POST',
        body: { code: $('luaCodeArea').value, enabled: $('luaEnabledChk').checked },
      });
      toast('Клиентский скрипт twa_mod.lua сохранён!');
    } catch (e) { toast(e.message, 'err'); }
  };

  /* ---------- 7. SERVER CONFIG ---------- */
  function renderServerConfigTab() {
    const c = S.srv || {}, m = c.monetization || {};
    $('cfgName').value = c.server_name || '';
    $('cfgRegion').value = c.region || 'global';
    $('cfgPubHost').value = c.public_host || 'auto';
    $('cfgMotd').value = c.motd || '';
    $('cfgPvpSize').value = c.pvp_team_size ?? 10;
    $('cfgPvpWait').value = c.pvp_min_humans_timeout_sec ?? 12;
    $('cfgPveSize').value = c.pve_team_size ?? 10;
    $('cfgTick').value = c.tick_interval_ms ?? 100;
    $('cfgCurrency').value = m.store_currency || 'RUB';
    $('cfgCheckout').value = m.external_checkout_url || '';
    $('cfgWebhook').value = m.webhook_secret || '';
    $('cfgFkId').value = m.freekassa_merchant_id || '';
    $('cfgFkSec').value = m.freekassa_secret2 || '';
    $('cfgSrvPass').value = c.server_password || '';
    $('cfgBeaconMarker').value = c.beacon_marker || 'twamp-server-beacon-v1';
    $('cfgBeaconEnabled').checked = c.beacon_enabled !== false;
    window.switchRawCfg();
  }

  window.saveServerVisual = async function () {
    const patch = {
      server_name: $('cfgName').value.trim(),
      region: $('cfgRegion').value.trim(),
      public_host: $('cfgPubHost').value.trim(),
      motd: $('cfgMotd').value.trim(),
      pvp_team_size: Number($('cfgPvpSize').value || 10),
      pvp_min_humans_timeout_sec: Number($('cfgPvpWait').value || 12),
      pve_team_size: Number($('cfgPveSize').value || 10),
      tick_interval_ms: Number($('cfgTick').value || 100),
      server_password: $('cfgSrvPass').value,
      beacon_marker: $('cfgBeaconMarker').value.trim() || 'twamp-server-beacon-v1',
      beacon_enabled: $('cfgBeaconEnabled').checked,
      monetization: {
        store_currency: $('cfgCurrency').value.trim() || 'RUB',
        external_checkout_url: $('cfgCheckout').value.trim(),
        webhook_secret: $('cfgWebhook').value.trim(),
        freekassa_merchant_id: $('cfgFkId').value.trim(),
        freekassa_secret2: $('cfgFkSec').value.trim(),
      },
    };
    try {
      await api('/api/admin2/economy/save', { method: 'POST', body: { server_config: patch } });
      await loadEconomy();
      renderServerConfigTab();
      toast('Настройки сервера сохранены!');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.switchRawCfg = function () {
    const k = $('rawCfgPicker').value;
    const obj = k === 'server_config' ? S.srv : (k === 'shop_config' ? S.shop : S.econ);
    $('rawCfgArea').value = JSON.stringify(obj || {}, null, 2);
  };

  window.saveRawCfg = async function () {
    const k = $('rawCfgPicker').value;
    try {
      const parsed = JSON.parse($('rawCfgArea').value);
      await api('/api/admin2/economy/save', { method: 'POST', body: { [k]: parsed } });
      await loadEconomy();
      toast(`${k}.json сохранён и применён!`);
    } catch (e) { toast('Ошибка JSON: ' + e.message, 'err'); }
  };

  /* ---------- 8. LOGS & AUDIT ---------- */
  window.loadLogs = async function () {
    const lvl = $('logLvl').value;
    const q = encodeURIComponent($('logSearch').value.trim());
    const d = await api(`/api/admin2/logs?lines=300&level=${lvl}&q=${q}`);
    const box = $('serverLogBox');
    box.textContent = (d.lines || []).join('\n') || '(лог пуст)';
    box.scrollTop = box.scrollHeight;
  };

  window.toggleAutoLogs = function (on) {
    clearInterval(S.autoLogTimer);
    if (on) S.autoLogTimer = setInterval(() => { if (S.tab === 'logs') window.loadLogs(); }, 4000);
  };

  async function loadAudit() {
    const d = await api('/api/admin2/audit');
    $('auditBody').innerHTML = (d.audit || []).map((a) => `<tr>
      <td class="sm">${fmtTime(a.created_at)}</td>
      <td><code>${esc(a.action)}</code></td>
      <td><b>${esc(a.target)}</b></td>
      <td class="muted sm">${esc(a.ip)}</td>
      <td class="muted sm">${esc(JSON.stringify(a.details || {})).slice(0, 140)}</td>
    </tr>`).join('') || '<tr><td colspan="5" class="muted">Журнал аудита пока пуст</td></tr>';
  }

  /* ---------- 9. SYSTEM & BACKUPS ---------- */
  function renderSystemTab(d) {
    $('topUptime').textContent = `Uptime: ${fmtUptime(d.uptime_sec)}`;
    $('topRam').textContent = `RAM: ${d.system.ram_mb || '—'} МБ`;
    const sy = d.system || {};
    const bc = d.beacon || {};
    const bcTxt = bc.enabled
      ? `Вкл (${bc.announced_nodes || 0} DHT узлов • LAN: ${bc.lan_active ? 'ВКЛ' : 'выкл'})`
      : 'Выключен';
    const rows = [
      ['Название сервера', d.server_name],
      ['Режим доступа', d.password_protected ? '🔒 Защищён паролем' : '🔓 Открытый (публичный)'],
      ['Интернет-маяк P2P DHT', bcTxt],
      ['Аптайм', fmtUptime(d.uptime_sec)],
      ['ОС / Платформа', sy.os],
      ['Python', sy.python],
      ['Память процесса (RSS)', `${sy.ram_mb} МБ`],
      ['Размер SQLite (arena.db)', `${sy.db_size_kb} КБ`],
      ['Наличие wad.pack рядом', sy.wad_available ? 'Да (доступна пересборка)' : 'Нет (работает runtime hot-overlay)'],
      ['Активные плагины', `${d.plugins_active_count} из ${d.plugins_total}`],
      ['Моды .pack', `${d.mods_enabled_count} из ${d.mods_total}`],
    ];
    $('sysInfoBox').innerHTML = rows.map(([k, v]) => `<div class="kv"><span class="muted">${esc(k)}</span><b>${esc(v)}</b></div>`).join('');
  }

  function renderMaintenanceCard(d) {
    const m = (d && d.maintenance) || {};
    const st = (d && d.storage) || {};
    const cnt = st.counts || {};
    $('mntEnabled').checked = m.auto_cleanup_enabled !== false;
    $('mntInterval').value = m.cleanup_interval_minutes ?? 60;
    $('mntLogMb').value = m.log_max_mb ?? 10;
    $('mntLogBackups').value = m.log_backup_count ?? 3;
    $('mntBrDays').value = m.battle_results_retention_days ?? 14;
    $('mntRepDays').value = m.replays_retention_days ?? 30;
    $('mntRepMax').value = m.replays_max_per_player ?? 50;
    $('mntSesDays').value = m.sessions_retention_days ?? 30;
    $('mntSesMax').value = m.sessions_max_per_player ?? 5;
    $('mntAudDays').value = m.audit_log_retention_days ?? 90;

    const sRows = [
      ['База данных (arena.db)', `${st.db_kb ?? 0} КБ`],
      ['Логи сервера (server.log)', `${st.log_kb ?? 0} КБ (${st.log_files ?? 0} файл.)`],
      ['Хранилище профилей (s3_storage)', `${st.s3_kb ?? 0} КБ (${st.s3_files ?? 0} файл.)`],
      ['Результаты боёв (SQLite)', fmtN(cnt.battle_results || 0)],
      ['История реплеев (SQLite)', fmtN(cnt.replays || 0)],
      ['Сессии входа (SQLite)', fmtN(cnt.sessions || 0)],
      ['Записи аудита / IP-баны', `${fmtN(cnt.admin_audit_log || 0)} / ${fmtN(cnt.ip_bruteforce || 0)}`],
    ];
    $('mntStatsBox').innerHTML = sRows
      .map(([k, v]) => `<div class="kv"><span class="muted">${esc(k)}</span><b>${esc(v)}</b></div>`)
      .join('');

    const lr = st.last_cleanup;
    if (lr && lr.ran_at) {
      const dl = lr.deleted || {};
      $('mntLastRunBox').textContent =
        `Последняя очистка: ${fmtTime(lr.ran_at)} • удалено записей: ${lr.total_deleted || 0} ` +
        `(сессии: ${dl.sessions || 0}, реплеи: ${dl.replays || 0}, бои: ${dl.battle_results || 0}, аудит: ${dl.admin_audit_log || 0}, IP: ${dl.ip_bruteforce || 0})` +
        (lr.vacuumed ? ' • VACUUM выполнен' : '');
    } else {
      $('mntLastRunBox').textContent = 'Автоочистка ещё не запускалась в этой сессии.';
    }
  }

  window.saveMaintenanceSettings = async function () {
    const body = {
      auto_cleanup_enabled: $('mntEnabled').checked,
      cleanup_interval_minutes: Number($('mntInterval').value || 60),
      log_max_mb: Number($('mntLogMb').value || 10),
      log_backup_count: Number($('mntLogBackups').value || 0),
      battle_results_retention_days: Number($('mntBrDays').value || 0),
      replays_retention_days: Number($('mntRepDays').value || 0),
      replays_max_per_player: Number($('mntRepMax').value || 0),
      sessions_retention_days: Number($('mntSesDays').value || 0),
      sessions_max_per_player: Number($('mntSesMax').value || 0),
      audit_log_retention_days: Number($('mntAudDays').value || 0),
    };
    try {
      const r = await api('/api/admin2/maintenance', { method: 'POST', body });
      renderMaintenanceCard(r);
      toast('Настройки хранения и автоочистки сохранены!');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.runMaintenanceNow = async function (vacuum) {
    try {
      const r = await api('/api/admin2/maintenance/run', { method: 'POST', body: { vacuum: !!vacuum } });
      renderMaintenanceCard({ maintenance: (await api('/api/admin2/maintenance')).maintenance, storage: r.storage });
      const n = (r.report && r.report.total_deleted) || 0;
      toast(`Очистка завершена! Удалено записей: ${n}`);
    } catch (e) { toast(e.message, 'err'); }
  };

  function renderUpdatesCard(u) {
    if (!u) return;
    const cfg = u.config || {};
    $('updRepo').value = cfg.repo || 'ceyada/twamp';
    $('updInterval').value = cfg.check_interval_minutes ?? 60;
    $('updAutoCheck').checked = cfg.auto_check_enabled !== false;
    $('updAutoInstall').checked = !!cfg.auto_install_enabled;
    $('updWaitBattles').checked = cfg.wait_for_empty_battles !== false;

    const badge = $('updBadge');
    const latest = u.latest || null;
    if (u.update_available && latest) {
      badge.textContent = `Доступно ${latest.tag}`;
      badge.className = 'badge warn';
      $('btnApplyUpdate').className = 'btn primary';
    } else if (u.last_error) {
      badge.textContent = u.last_error;
      badge.className = 'badge err';
      $('btnApplyUpdate').className = 'btn ghost';
    } else {
      badge.textContent = `${u.current_version || 'v1.7.0'} (актуально)`;
      badge.className = 'badge ok';
      $('btnApplyUpdate').className = 'btn ghost';
    }

    const rows = [
      ['Текущая версия сервера', u.current_version || '—'],
      ['Последний релиз GitHub', latest ? `${latest.tag} (${latest.published_at ? latest.published_at.slice(0, 10) : ''})` : 'Ещё не проверялось'],
      ['Режим обновления', u.install_mode === 'git' ? `Git (${u.git_root || 'repo'})` : 'Архив GitHub (tarball)'],
      ['Последняя проверка', u.last_check_at ? fmtTime(u.last_check_at) : '—'],
    ];
    $('updInfoBox').innerHTML = rows.map(([k, v]) => `<div class="kv"><span class="muted">${esc(k)}</span><b>${esc(v)}</b></div>`).join('');
    $('updNotesBox').textContent = latest && latest.body ? latest.body.slice(0, 600) : (u.last_error || '');
  }

  window.saveUpdatesSettings = async function () {
    const body = {
      repo: ($('updRepo').value || 'ceyada/twamp').trim(),
      check_interval_minutes: Number($('updInterval').value || 60),
      auto_check_enabled: $('updAutoCheck').checked,
      auto_install_enabled: $('updAutoInstall').checked,
      wait_for_empty_battles: $('updWaitBattles').checked,
    };
    try {
      const r = await api('/api/admin2/updates/config', { method: 'POST', body });
      renderUpdatesCard(r);
      toast('Настройки обновлений GitHub сохранены!');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.checkUpdatesNow = async function () {
    try {
      const r = await api('/api/admin2/updates/check', { method: 'POST', body: {} });
      renderUpdatesCard(r);
      if (r.update_available && r.latest) {
        toast(`Найдено обновление: ${r.latest.tag}!`);
      } else if (r.last_error) {
        toast(`Ошибка проверки: ${r.last_error}`, 'err');
      } else {
        toast('Установлена актуальная версия сервера.');
      }
    } catch (e) { toast(e.message, 'err'); }
  };

  window.applyUpdateNow = async function () {
    if (!confirm('Загрузить и установить последнее обновление с GitHub и перезапустить сервер?')) return;
    try {
      const r = await api('/api/admin2/updates/apply', { method: 'POST', body: { force: false } });
      renderUpdatesCard(r);
      toast(r.message || 'Обновление применено!');
    } catch (e) { toast(e.message, 'err'); }
  };

  window.downloadDbBackup = async function () {
    try {
      const r = await fetch('/api/admin2/backup/db', { headers: { 'X-Admin-Key': S.key } });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const blob = await r.blob();
      const cd = r.headers.get('Content-Disposition') || '';
      const m = cd.match(/filename="([^"]+)"/);
      const fname = m ? m[1] : 'arena_backup.db';
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = fname;
      a.click();
      URL.revokeObjectURL(a.href);
      toast(`Бэкап ${fname} скачан!`);
    } catch (e) { toast(e.message, 'err'); }
  };

  // Auto-login if session key already present
  if (S.key) {
    tryLogin(S.key);
  }
})();
