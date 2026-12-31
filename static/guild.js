/* ☀️ 길드 센터 — 상점 · 예약 / 휴가 / 통화 순위 / 경고 / 대여 장부 / 관리진 PIN */
(function () {
  'use strict';

  var WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토'];
  var TYPES = { craft: '대장장이', goods: '물품 판매', bank: '은행', miner: '여명 의뢰', gather: '채집물 의뢰', hunt: '수렵 의뢰' };
  // 여명을 맡기는 의뢰 상점 — 화면은 같고 부르는 말만 다르다(guild_web.py 의 ORDER_KINDS 와 짝).
  // free 면 품목 목록이 없어도 되고, 의뢰자가 원하는 것을 직접 적을 수 있다.
  var ORDER_KINDS = {
    miner: {
      icon: '⛏️', label: '여명 의뢰', thing: '광물', things: '광물·나무', work: '채광', workLong: '채광·벌목',
      worker: '광부', workerSubject: '광부가', gather: '캐거나 베어 줄',
      itemExample: '예: 사파이어, 원목', noticeExample: '예: 루비·크리스탈은 당일, 나무는 하루 걸려요. (선택)', free: false
    },
    gather: {
      icon: '🌿', label: '채집물 의뢰', thing: '채집물', things: '채집물', work: '채집', workLong: '채집',
      worker: '채집꾼', workerSubject: '채집꾼이', gather: '모아 줄',
      itemExample: '예: 버섯, 약초', noticeExample: '예: 채집은 보통 하루 걸려요. (선택)', free: true
    },
    hunt: {
      icon: '🏹', label: '수렵 의뢰', thing: '수렵물', things: '수렵물', work: '수렵', workLong: '수렵',
      worker: '사냥꾼', workerSubject: '사냥꾼이', gather: '사냥해 줄',
      itemExample: '예: 가죽, 고기', noticeExample: '예: 수렵은 주말에 몰아서 해요. (선택)', free: true
    }
  };
  function isOrderShop(shop) { return !!(shop && ORDER_KINDS.hasOwnProperty(shop.type)); }
  function orderKind(shop) { return isOrderShop(shop) ? ORDER_KINDS[shop.type] : ORDER_KINDS.miner; }
  // ⛏️ 광부 상점을 만들 때 기본으로 체크되는 광물·나무
  var DEFAULT_MINE_ORES = ['루비', '크리스탈', '토파즈', '나무'];
  var CATEGORIES = ['요리', '물약', '기타'];
  // 🛒 장바구니 — 물품 한 종류의 최대 수량은 개별 예약과 같게 99개
  var CART_MAX_QTY = 99;
  var CART_MAX_ITEMS = 30;  // 한 번에 담을 수 있는 물품 종류 — 서버(normalize_cart_items)와 같은 상한

  // 사이트 이름 — 디스코드 서버 이름과 별개로 항상 이 브랜드를 쓴다.
  var SITE_BRAND = '月影 · 影月';
  var SITE_TAGLINE = '두 개의 길드, 하나의 밤';

  var state = {
    session: null,
    shops: [],
    detail: null,
    ownerPin: null,
    ownerShopId: null,
    adminPin: null,
    ledgerFilter: 'all',
    tax: null,
    taxFilter: 'all',
    taxSearch: '',
    taxDraft: null,
    voiceSort: 'week',
    snapshot: null,
    suggestions: [],
    suggestionSummary: {},
    members: [],
    week: null,
    draft: null,
    craft: { date: '', sel: null },
    cart: { shopId: null, items: [] },
    cal: null,
    modalOk: null
  };

  function $(id) { return document.getElementById(id); }

  function el(tag, props, children) {
    var node = document.createElement(tag);
    if (props) {
      Object.keys(props).forEach(function (key) {
        var value = props[key];
        if (value === null || value === undefined || value === false) return;
        if (key === 'class') node.className = value;
        else if (key === 'text') node.textContent = value;
        else if (key === 'dataset') Object.keys(value).forEach(function (k) { node.dataset[k] = value[k]; });
        else if (key.indexOf('on') === 0 && typeof value === 'function') node.addEventListener(key.slice(2), value);
        else node.setAttribute(key, value);
      });
    }
    (children || []).forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    });
    return node;
  }

  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }

  // 🧩 요약 줄 조각 — '한도 3,000원' 처럼 한 항목은 중간에서 쪼개지지 않고(nowrap),
  //    줄바꿈은 항목과 항목 사이에서만 일어나도록 span 으로 감싼다.
  function metaChunks(items) {
    var kept = (items || []).filter(function (item) { return !!item; });
    var nodes = [];
    kept.forEach(function (text, index) {
      var last = index === kept.length - 1;
      nodes.push(el('span', { class: 'meta-chunk', text: last ? text : text + ' ·' }));
      if (!last) nodes.push(document.createTextNode(' '));
    });
    return nodes;
  }

  // 💬 안내 문구 — 연한 회색 글씨로 묻히지 않도록 라벨 + 진한 본문 박스로 보여 준다.
  function noticeBox(label, text, extraClass) {
    return el('div', { class: 'notice-box' + (extraClass ? ' ' + extraClass : '') }, [
      el('span', { class: 'notice-label', text: label }),
      el('p', { class: 'notice-text', text: text })
    ]);
  }

  // 📢 상점 공지 — 손님 화면 맨 위에 그대로 보여 준다. 비어 있으면 박스 자체를 그리지 않는다.
  function shopNoticeBox(notice) {
    var text = String(notice === null || notice === undefined ? '' : notice).trim();
    if (!text) return null;
    return noticeBox('📢 상점 공지', text, 'shop-notice');
  }

  // 은행 안내는 여러 줄로 적을 수 있다 — textarea 로 받는다.
  function noticeInput(placeholder, value, maxLength) {
    var input = el('textarea', {
      class: 'notice-input',
      placeholder: placeholder || '',
      rows: '3',
      maxlength: String(maxLength || 500)
    });
    input.value = value || '';
    return input;
  }

  function pad(n) { return n < 10 ? '0' + n : String(n); }

  function todayStr() {
    var d = new Date();
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  }

  function dateLabel(value) {
    if (!value) return '';
    var parts = String(value).split('-');
    if (parts.length !== 3) return value;
    var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    if (isNaN(d.getTime())) return value;
    return (d.getMonth() + 1) + '월 ' + d.getDate() + '일 (' + WEEKDAYS[d.getDay()] + ')';
  }

  function chipDate(value) {
    var parts = String(value || '').split('-');
    if (parts.length !== 3) return value || '';
    var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    if (isNaN(d.getTime())) return value || '';
    return Number(parts[1]) + '/' + parts[2] + '(' + WEEKDAYS[d.getDay()] + ')';
  }

  function minutesOf(value) {
    var parts = String(value || '').split(':');
    if (parts.length !== 2) return 0;
    return Number(parts[0]) * 60 + Number(parts[1]);
  }

  function fmtMinutes(total) {
    total = Number(total) || 0;
    return pad(Math.floor(total / 60)) + ':' + pad(total % 60);
  }

  function durationLabel(minutes) {
    minutes = Number(minutes) || 0;
    var hours = Math.floor(minutes / 60);
    var rest = minutes % 60;
    if (hours && rest) return hours + '시간 ' + rest + '분';
    if (hours) return hours + '시간';
    return rest + '분';
  }

  function reservationMinutes(reservation) {
    var minutes = Number(reservation && reservation.minutes);
    if (minutes > 0) return minutes;
    var hours = Number(reservation && reservation.hours);
    return Math.max(1, hours || 1) * 60;
  }

  // ------------------------------------------------------------- 🏦 은행(대출) 도우미
  // 금액은 화면·저장 모두 '원' 단위 정수. 입력은 '1,000,000' · '100만' 둘 다 받는다.
  function groupDigits(text) {
    return String(text).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function wonText(amount) {
    var n = Math.round(Number(amount) || 0);
    return groupDigits(String(n)) + '원';
  }

  function wonDetail(amount) {
    var n = Math.round(Number(amount) || 0);
    var text = wonText(n);
    if (n > 0 && n % 10000 === 0) text += ' (' + groupDigits(String(n / 10000)) + '만원)';
    return text;
  }

  function parseAmountText(text) {
    var raw = String(text == null ? '' : text).replace(/,/g, '').replace(/\s+/g, '').replace(/원/g, '');
    if (!raw) return NaN;
    var man = raw.match(/^(\d+(?:\.\d+)?)만$/);
    if (man) raw = man[1];
    if (!/^\d+(?:\.\d+)?$/.test(raw)) return NaN;
    var value = Number(raw) * (man ? 10000 : 1);
    if (!isFinite(value) || Math.round(value) !== value) return NaN;
    return Math.round(value);
  }

  function rateText(rate) {
    var n = Number(rate);
    if (!isFinite(n)) n = 0;
    return n.toFixed(2).replace(/0+$/, '').replace(/\.$/, '') + '%';
  }

  function bankTerms(grace, rate) {
    grace = Number(grace);
    if (!isFinite(grace)) grace = 0;
    return (grace > 0 ? '무이자 ' + grace + '일' : '무이자 없음') + ' · 이후 하루 ' + rateText(rate);
  }

  function dayDiff(start, end) {
    var a = String(start || '').split('-');
    var b = String(end || '').split('-');
    if (a.length !== 3 || b.length !== 3) return 0;
    var first = Date.UTC(Number(a[0]), Number(a[1]) - 1, Number(a[2]));
    var last = Date.UTC(Number(b[0]), Number(b[1]) - 1, Number(b[2]));
    if (!isFinite(first) || !isFinite(last)) return 0;
    return Math.max(0, Math.round((last - first) / 86400000));
  }

  // 대출 날짜·무이자 기간·하루 이자율로 경과 일수 · 이자 · 총 상환액 (단리)
  function bankCalc(loan, today) {
    var amount = Math.round(Number(loan && loan.amount) || 0);
    var grace = Number(loan && loan.grace_days);
    if (!isFinite(grace)) grace = 3;
    var rate = Number(loan && loan.daily_rate);
    if (!isFinite(rate)) rate = 1;
    var days = dayDiff(loan && loan.date, today || todayStr());
    var over = Math.max(0, days - grace);
    var bps = Math.round(rate * 100);
    var interest = over > 0 ? Math.round(amount * bps * over / 10000) : 0;
    var left = Math.max(0, grace - days);
    var label;
    if (days <= grace) {
      label = (days === 0 ? '대출 당일' : days + '일째') + ' · 무이자'
        + (left ? ' (' + left + '일 남음)' : ' (마지막 날)');
    } else {
      label = days + '일째 · 이자 ' + over + '일 적용';
    }
    return { days: days, overDays: over, graceLeft: left, interest: interest, total: amount + interest, label: label };
  }

  // 서버가 계산한 값이 오늘 기준이면 그대로 쓰고, 자정을 넘겨 날짜가 바뀌었으면 다시 계산한다.
  function loanNumbers(loan, detail) {
    if (loan.status && loan.status !== 'active') {
      return {
        days: Number(loan.days) || 0, overDays: Number(loan.over_days) || 0, graceLeft: 0,
        interest: Number(loan.interest) || 0, total: Number(loan.total) || 0, label: ''
      };
    }
    if (loan.label && detail && detail.today && String(detail.today) === todayStr()) {
      return {
        days: Number(loan.days) || 0, overDays: Number(loan.over_days) || 0,
        graceLeft: Number(loan.grace_left) || 0, interest: Number(loan.interest) || 0,
        total: Number(loan.total) || 0, label: loan.label
      };
    }
    return bankCalc(loan, todayStr());
  }

  var toastTimer = null;
  function toast(message, isError) {
    var node = $('toast');
    node.textContent = message;
    node.className = 'toast' + (isError ? ' error' : '');
    node.classList.remove('hidden');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { node.classList.add('hidden'); }, isError ? 5200 : 3200);
  }

  // ------------------------------------------------------------- api
  function api(path, options) {
    options = options || {};
    var headers = { 'Accept': 'application/json' };
    var body;
    if (options.body) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(options.body);
    }
    if (state.session && state.session.csrf) headers['X-CSRF-Token'] = state.session.csrf;
    return fetch(path, {
      method: options.method || 'GET',
      headers: headers,
      credentials: 'same-origin',
      body: body
    }).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) {
        if (!res.ok) {
          var error = new Error((data && data.error) || ('요청에 실패했습니다. (' + res.status + ')'));
          error.status = res.status;
          error.data = data;
          throw error;
        }
        return data;
      });
    });
  }

  function post(path, body) {
    return api(path, { method: 'POST', body: body });
  }

  function handleError(error) {
    toast((error && error.message) || '작업에 실패했습니다.', true);
  }

  // ------------------------------------------------------------- 화면 공통
  var modalOkHandler = null;

  function openModal(title, build, okLabel, onOk) {
    $('modal-title').textContent = title;
    var body = $('modal-body');
    clear(body);
    build(body);
    $('modal-ok').textContent = okLabel || '확인';
    $('modal-ok').disabled = false;
    modalOkHandler = onOk;
    $('modal').classList.remove('hidden');
    var first = body.querySelector('input:not([type=radio]), select, textarea');
    if (first) first.focus();
  }

  function closeModal() {
    modalOkHandler = null;
    $('modal').classList.add('hidden');
    clear($('modal-body'));
  }

  function field(label, control, hint) {
    return el('label', { class: 'field' }, [
      el('span', { class: 'field-label', text: label }),
      control,
      hint ? el('span', { class: 'hint', text: hint }) : null
    ]);
  }

  function textInput(placeholder, value, maxLength) {
    return el('input', { type: 'text', placeholder: placeholder || '', value: value || '', maxlength: maxLength || 200 });
  }

  function numberInput(placeholder, value, min, max) {
    return el('input', { type: 'number', placeholder: placeholder || '', value: value === undefined ? '' : value, min: String(min), max: String(max) });
  }

  function pinInput(placeholder, digits) {
    var input = el('input', {
      type: 'password', inputmode: 'numeric', autocomplete: 'new-password',
      pattern: '\\d{' + (digits || 4) + ',' + (digits || 4) + '}',
      maxlength: String(digits || 20), placeholder: placeholder || '숫자 PIN'
    });
    input.addEventListener('input', function () { input.value = input.value.replace(/[^0-9]/g, ''); });
    return input;
  }

  function select(options) {
    var node = el('select');
    (options || []).forEach(function (opt) {
      node.appendChild(el('option', { value: opt.value, text: opt.label }));
    });
    return node;
  }

  function valueOf(container, selector) {
    var node = container.querySelector(selector);
    return node ? String(node.value || '').trim() : '';
  }

  // ------------------------------------------------------------- 디스코드 길드원 목록
  function loadMembers() {
    if (state.members && state.members.length) return Promise.resolve(state.members);
    return api('/guild/api/members').then(function (data) {
      state.members = (data && data.members) || [];
      return state.members;
    }).catch(function () {
      state.members = [];
      return state.members;
    });
  }

  function memberById(id, list) {
    var key = String(id || '');
    var found = (list || state.members || []).filter(function (m) { return String(m.id) === key; })[0];
    return found || null;
  }

  // 길드원 표시 이름에서 '예약자 닉네임'으로 쓸 짧은 이름을 만든다.
  //   '[대장장이] 새벽 / saebyoek_' → '새벽'  (서버 닉네임은 20자까지라 역할·마크닉은 뻐다)
  function shortMemberName(member) {
    var raw = String((member && (member.display_name || member.username)) || '').trim();
    var parts = raw.replace(/\[[^\]]*\]/g, ' ').split('/').map(function (part) {
      return part.replace(/\s+/g, ' ').trim();
    }).filter(function (part) { return !!part; });
    var name = parts[0] || String((member && member.username) || raw).replace(/\s+/g, ' ').trim();
    return name.slice(0, 20);
  }

  // 🔔 디스코드 닉네임 검색 + 길드원 선택
  //    opts(모두 선택): searchLabel · selectLabel · emptyLabel · placeholder · hint · onPick · members
  function discordPicker(current, opts) {
    opts = opts || {};
    var wrap = el('div', { class: 'discord-picker' });
    var search = el('input', {
      type: 'text', autocomplete: 'off', maxlength: '40',
      placeholder: opts.placeholder || '디스코드 닉네임 검색 (예: 달빛)'
    });
    var picker = el('select', { class: 'discord-select' });
    var hint = el('p', { class: 'hint' });

    // 테스트·미리보기에서는 opts.members 로 목록을 직접 넣을 수 있다.
    function pool() { return opts.members || state.members || []; }

    function matched() {
      var q = String(search.value || '').trim().toLowerCase();
      return pool().filter(function (m) {
        if (!q) return true;
        return String(m.display_name || '').toLowerCase().indexOf(q) !== -1
          || String(m.username || '').toLowerCase().indexOf(q) !== -1;
      });
    }

    function fill() {
      var keep = String(picker.value || (current && current.id) || '');
      clear(picker);
      picker.appendChild(el('option', { value: '', text: opts.emptyLabel || '— 연결 안 함 —' }));
      var list = matched();
      list.forEach(function (m) {
        var label = (m.display_name || m.username || m.id) + (m.username ? ' (@' + m.username + ')' : '');
        picker.appendChild(el('option', { value: String(m.id), text: label }));
      });
      var has = list.some(function (m) { return String(m.id) === keep; });
      if (keep && has) picker.value = keep;
      var total = pool().length;
      if (!total) {
        hint.textContent = '길드원 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.';
      } else if (!list.length) {
        hint.textContent = '검색 결과가 없습니다. 닉네임을 다시 확인해 주세요.';
      } else if (opts.hint) {
        hint.textContent = opts.hint;
      } else {
        hint.textContent = '길드원 ' + list.length + '명 중에서 고를 수 있어요.';
      }
    }

    search.addEventListener('input', fill);
    picker.addEventListener('change', function () {
      if (typeof opts.onPick === 'function') opts.onPick(memberById(picker.value, pool()), String(picker.value || ''));
    });
    wrap.appendChild(field(opts.searchLabel || '디스코드 닉네임 검색', search));
    wrap.appendChild(field(opts.selectLabel || '길드원 선택', picker));
    wrap.appendChild(hint);
    wrap.appendChild(el('button', {
      class: 'btn ghost small', type: 'button', text: '↻ 길드원 목록 다시 불러오기',
      onclick: function (event) {
        var btn = event.currentTarget;
        btn.disabled = true;
        state.members = [];
        loadMembers().then(function () { btn.disabled = false; fill(); });
      }
    }));
    fill();

    return {
      node: wrap,
      refresh: fill,
      value: function () { return String(picker.value || ''); },
      name: function () {
        var found = memberById(picker.value, pool());
        return found ? String(found.display_name || found.username || '') : '';
      }
    };
  }

  function linkDiscord(shop, discordId, discordName, button) {
    if (button) button.disabled = true;
    shopAction(shop, 'shop_link_discord', {
      owner_discord_id: discordId,
      owner_discord_name: discordName || ''
    }, button);
  }

  function unlinkDiscord(shop, button) {
    if (!window.confirm('디스코드 DM 알림 연결을 해제할까요?\n해제하면 예약·취소 알림 DM이 오지 않습니다.')) return;
    if (button) button.disabled = true;
    shopAction(shop, 'shop_link_discord', { owner_discord_id: '', owner_discord_name: '' }, button);
  }

  function sendSummaryDm(shop, button) {
    if (button) button.disabled = true;
    shopAction(shop, 'shop_send_summary_dm', {}, button);
  }

  // ------------------------------------------------------------- ❓ 이용 가이드
  function openGuide() {
    var guide = $('guide');
    if (!guide) return;
    guide.classList.remove('hidden');
    var closeBtn = $('guide-close');
    if (closeBtn) closeBtn.focus();
  }

  function closeGuide() {
    var guide = $('guide');
    if (guide) guide.classList.add('hidden');
  }

  function guideHelpButton(label) {
    return el('button', {
      class: 'btn ghost small guide-link', type: 'button',
      text: label || '❓ 방법 보기',
      onclick: openGuide
    });
  }

  // ------------------------------------------------------------- session
  function refreshSession() {
    return api('/guild/api/session').then(function (data) {
      state.session = data;
      renderSession();
      return data;
    });
  }

  // 🔄 재배포·봇 재시작 중(session.ready === false, 또는 기동 직후 DB 복원 중)에는
  //    공지 자리에 '업데이트 중' 안내를 띄우고, 준비가 끝나면 새로고침 없이
  //    원래 공지와 상점 목록을 스스로 되살린다.
  var UPDATE_NOTICE_TEXT = '🔄 사이트 업데이트 중입니다. 잠시만 기다려 주세요! (30초~1분 뒤 자동으로 복구됩니다)';
  var SESSION_POLL_MS = 4500;
  var sessionPollTimer = null;

  function isUpdatingSession(session) {
    if (!session) return false;
    return session.ready === false || session.restoring === true;
  }

  function scheduleSessionPoll() {
    if (sessionPollTimer) return;  // 타이머는 언제나 하나만 — 중복 예약하지 않는다
    sessionPollTimer = setTimeout(function () {
      sessionPollTimer = null;
      pollSession();
    }, SESSION_POLL_MS);
  }

  function stopSessionPoll() {
    if (!sessionPollTimer) return;
    clearTimeout(sessionPollTimer);
    sessionPollTimer = null;
  }

  function pollSession() {
    var wasUpdating = isUpdatingSession(state.session);
    refreshSession().then(function (data) {
      if (isUpdatingSession(data)) return;  // renderSession 이 다음 차례를 예약한다
      if (wasUpdating) restoreAfterUpdate();
    }).catch(function () {
      scheduleSessionPoll();  // 재시작 중 잠깐 끊겨도 다음 차례에 다시 확인한다
    });
  }

  function restoreAfterUpdate() {
    if (!(state.members && state.members.length)) loadMembers();
    if (state.detail) refreshDetail(); else loadShops();
    reloadSnapshot();
    toast('✅ 업데이트가 끝났습니다. 화면을 새로 불러왔어요.');
  }

  function renderSession() {
    var session = state.session || {};
    var settings = session.settings || {};
    var titleEl = $('guild-title');
    var nameEl = $('guild-name');
    if (titleEl) titleEl.textContent = SITE_BRAND;
    if (nameEl) nameEl.textContent = SITE_TAGLINE;
    document.title = SITE_BRAND + ' | ' + SITE_TAGLINE;

    // 업데이트 중 안내는 공지 자리(#notice) 하나로만 보여 준다 — 따로 뜨던 경고줄은 숨긴다.
    var updating = isUpdatingSession(session);
    var warning = $('ready-warning');
    if (warning) warning.classList.add('hidden');

    var notice = $('notice');
    if (updating) {
      notice.textContent = UPDATE_NOTICE_TEXT;
      notice.classList.remove('hidden');
      notice.classList.add('updating');
    } else {
      notice.classList.remove('updating');
      if (settings.notice) {
        notice.textContent = settings.notice;
        notice.classList.remove('hidden');
      } else {
        notice.classList.add('hidden');
      }
    }
    if (updating) scheduleSessionPoll(); else stopSessionPoll();

    var adminBtn = $('admin-btn');
    adminBtn.textContent = state.adminPin ? '🔓 관리진' : '🔑 관리진';
    $('tab-admin').classList.toggle('hidden', !state.adminPin);
    if (!state.adminPin) {
      var active = document.querySelector('.tab.active');
      if (active && active.dataset.tab === 'admin') switchTab('shops');
    }
    $('set-notice').value = settings.notice || '';
    $('notice-meta').textContent = settings.updated_at
      ? ('마지막 변경 ' + settings.updated_at + (settings.updated_by ? ' · ' + settings.updated_by : ''))
      : '';
    var admin = session.admin || {};
    var sourceText = {
      GUILD_ADMIN_PIN: '관리진 PIN은 서버 환경변수 GUILD_ADMIN_PIN 값입니다.',
      SITE: '관리진 PIN은 이 사이트에서 정한 PIN입니다. 잊으면 서버에서 지워 다시 정할 수 있습니다.',
      MINIAPP_API_TOKEN: '관리진 PIN은 서버 환경변수 MINIAPP_API_TOKEN 값입니다. 한 번 열고 아래에서 원하는 숫자 PIN으로 바꿔 두세요.'
    }[admin.source] || '관리진 PIN이 아직 없습니다. 아래에서 처음 PIN을 정할 수 있습니다.';
    $('admin-pin-hint').textContent = sourceText;
    $('admin-pin-card').classList.toggle('hidden', !state.adminPin);
  }

  // ------------------------------------------------------------- tabs
  function switchTab(name) {
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (tab) {
      tab.classList.toggle('active', tab.dataset.tab === name);
    });
    ['shops', 'calendar', 'gold', 'vacation', 'voice', 'warnings', 'ledger', 'tax', 'suggestions', 'admin'].forEach(function (key) {
      var panel = $('panel-' + key);
      if (panel) panel.classList.toggle('hidden', key !== name);
    });
    if (name === 'vacation' || name === 'voice' || name === 'warnings' || name === 'ledger') reloadSnapshot();
    if (name === 'suggestions') loadSuggestions();
    if (name === 'tax' && !state.taxDraft) loadTax();
    if (name === 'calendar') loadCalendar();
    // 📅 달력은 칸이 많아 화면을 넓게 쓴다 — 다른 탭은 원래 폭 그대로.
    if (document.body && document.body.classList) document.body.classList.toggle('cal-wide', name === 'calendar');
    if (name === 'shops' && !state.detail) loadShops();
  }

  function bindTabs() {
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (tab) {
      tab.addEventListener('click', function () { switchTab(tab.dataset.tab); });
    });
  }

  // ------------------------------------------------------------- 상점 목록
  function loadShops() {
    return api('/guild/api/shops').then(function (data) {
      state.shops = data.shops || [];
      if (!state.detail) renderShopList();
    }).catch(handleError);
  }

  function renderShopList() {
    var wrap = $('shop-list');
    clear(wrap);
    $('shop-detail').classList.add('hidden');
    $('shop-list').classList.remove('hidden');
    $('shop-create').classList.remove('hidden');

    if (!state.shops.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '아직 열린 상점이 없습니다.' }),
        el('p', { class: 'hint', text: '“+ 상점 만들기”로 첫 상점을 열어 보세요.' }),
        guideHelpButton('❓ 방법 보기')
      ]));
      return;
    }

    state.shops.forEach(function (shop) {
      wrap.appendChild(el('div', { class: 'shop-card' + (shop.closed ? ' is-closed' : '') + (shop.pinned ? ' is-pinned' : '') }, [
        el('div', { class: 'shop-card-top' }, [
          el('span', { class: 'type-badge ' + shop.type, text: TYPES[shop.type] || shop.type }),
          el('div', { class: 'shop-card-flags' }, [
            shop.notice ? el('span', { class: 'pin-badge notice-badge', text: '📢 공지' }) : null,
            shop.pinned ? el('span', { class: 'pin-badge', text: '📌 고정' }) : null,
            shop.closed ? el('span', { class: 'status canceled', text: '휴점' }) : null
          ])
        ]),
        el('h3', { class: 'shop-name', text: shop.name }),
        el('p', { class: 'shop-owner', text: '주인 ' + (shop.owner || '-') }),
        el('p', { class: 'shop-meta' }, metaChunks(shopMetaItems(shop))),
        el('button', {
          class: 'btn primary wide', type: 'button', text: '입장하기',
          onclick: function () { openShop(shop.id); }
        })
      ]));
    });
  }

  // 🧾 상점 카드 요약 항목 — 은행은 '남은 잔액'까지 금액과 붙여 한 덩어리로 보여 준다.
  function shopMetaItems(shop) {
    var bank = shop.bank || {};
    var mine = shop.mine || {};
    if (shop.type === 'bank') {
      return [
        '한도 ' + wonText(bank.limit),
        '대출 중 ' + wonText(bank.borrowed),
        '남은 잔액 ' + wonText(bank.remaining),
        '대출 ' + (Number(bank.active_loans) || 0) + '건'
      ];
    }
    if (isOrderShop(shop)) {
      var kind = orderKind(shop);
      return [
        kind.free && !Number(mine.ores)
          ? '원하는 ' + kind.things + ' 직접 적기'
          : '받는 ' + kind.things + ' ' + (Number(mine.ores) || 0) + '종',
        '진행 의뢰 ' + (Number(mine.active_orders) || 0) + '건'
      ];
    }
    if (shop.type === 'craft') {
      return [
        '열린 제작 시간 ' + shop.open_slots + '개',
        '예약 ' + shop.active_reservations + '건'
      ];
    }
    return [
      '등록 물품 ' + shop.items + '개',
      '예약 ' + shop.active_reservations + '건'
    ];
  }

  function openShop(id) {
    return api('/guild/api/shop?id=' + encodeURIComponent(id)).then(function (data) {
      var changedShop = !state.detail || Number(state.detail.shop.id) !== Number(id);
      state.detail = data;
      if (changedShop) {
        state.craft = { date: '', sel: null };
        // 다른 상점으로 옮기면 장바구니는 비운다 — 담은 품목은 그 상점 기준이다.
        cartReset();
      }
      if (!state.ownerPin || state.ownerShopId !== Number(id)) {
        state.ownerPin = null;
        state.ownerShopId = null;
      }
      renderShopDetail();
    }).catch(handleError);
  }

  function backToShopList() {
    state.detail = null;
    state.ownerPin = null;
    state.ownerShopId = null;
    state.craft = { date: '', sel: null };
    cartReset();
    renderShopList();
    loadShops();
  }

  function isOwnerMode(shopId) {
    return !!(state.ownerPin && state.ownerShopId === Number(shopId));
  }

  function refreshDetail() {
    if (!state.detail) return Promise.resolve();
    var id = state.detail.shop.id;
    if (isOwnerMode(id)) {
      return post('/guild/api/shop/unlock', { shop_id: id, pin: state.ownerPin })
        .then(function (data) { state.detail = data.detail; renderShopDetail(); })
        .catch(function () { state.ownerPin = null; state.ownerShopId = null; return openShop(id); });
    }
    return openShop(id);
  }

  // ------------------------------------------------------------- 상점 상세
  function renderShopDetail() {
    var detail = state.detail;
    if (!detail) { renderShopList(); return; }
    var shop = detail.shop;
    var owner = isOwnerMode(shop.id);
    $('shop-list').classList.add('hidden');
    $('shop-create').classList.add('hidden');
    var wrap = $('shop-detail');
    wrap.classList.remove('hidden');
    clear(wrap);

    wrap.appendChild(el('button', {
      class: 'btn ghost small back-btn', type: 'button', text: '← 상점 목록',
      onclick: backToShopList
    }));

    wrap.appendChild(el('div', { class: 'shop-head card' }, [
      el('div', { class: 'shop-head-main' }, [
        el('div', { class: 'chips' }, [
          el('span', { class: 'type-badge ' + shop.type, text: TYPES[shop.type] || shop.type }),
          shop.closed ? el('span', { class: 'status canceled', text: '휴점' }) : el('span', { class: 'status active', text: '영업 중' }),
          shop.pinned ? el('span', { class: 'pin-badge', text: '📌 고정' }) : null,
          owner ? el('span', { class: 'badge blacksmith', text: '주인 모드' }) : null
        ]),
        el('h2', { class: 'shop-title', text: shop.name }),
        el('p', { class: 'shop-sub', text: '주인 ' + (shop.owner || '-') + ' · ' + (shop.type === 'bank'
          ? '대출 ' + (Number((detail.bank || {}).active_loans) || 0) + '건'
          : (isOrderShop(shop)
            ? '진행 의뢰 ' + (Number((detail.mine || {}).active_orders) || 0) + '건'
            : '예약 ' + detail.reservations.filter(function (r) { return r.status === 'active'; }).length + '건')) })
      ]),
      el('div', { class: 'shop-head-tools' }, [
        state.adminPin
          ? el('button', {
              class: 'btn small' + (shop.pinned ? ' ghost' : ''),
              type: 'button',
              text: shop.pinned ? '📌 고정 해제' : '📌 상단 고정',
              onclick: function (event) { toggleShopPin(shop, event.currentTarget); }
            })
          : null,
        !owner && state.adminPin
          ? el('button', { class: 'btn ghost small', type: 'button', text: '📢 공지 수정', onclick: function () { openAdminNoticeModal(shop); } })
          : null,
        owner
          ? el('button', { class: 'btn ghost small', type: 'button', text: '🔒 주인 모드 잠그기', onclick: function () { state.ownerPin = null; state.ownerShopId = null; openShop(shop.id); } })
          : el('button', { class: 'btn small', type: 'button', text: '🔓 주인 모드', onclick: function () { openUnlockModal(shop); } }),
        !owner && state.adminPin
          ? el('button', { class: 'btn danger small', type: 'button', text: '상점 삭제 (관리진)', onclick: function () { openDeleteModal(shop, 'admin'); } })
          : null
      ])
    ]));

    // 📢 상점 공지 — 상태·설명 아래, 물품·시간대 목록 위. 고치는 칸은 주인 도구 안에 둔다.
    var noticeNode = shopNoticeBox(shop.notice);
    if (noticeNode) wrap.appendChild(noticeNode);

    if (owner && (shop.type === 'craft' || shop.type === 'goods')) wrap.appendChild(renderOwnerReservationBoard(shop, detail));
    if (owner) wrap.appendChild(renderOwnerTools(shop, detail));
    if (owner && shop.type === 'craft') wrap.appendChild(renderWeekPlanner(shop, detail));
    if (shop.type === 'craft') wrap.appendChild(renderCraftBoard(shop, detail, owner));
    else if (shop.type === 'goods') wrap.appendChild(renderGoodsBoard(shop, detail, owner));
    else if (isOrderShop(shop)) wrap.appendChild(renderMinerBoard(shop, detail, owner));
    else wrap.appendChild(renderBankBoard(shop, detail, owner));
    if (shop.type === 'craft' || shop.type === 'goods') wrap.appendChild(renderReservations(shop, detail, owner));
  }

  // ---------------------------------------------------- 📋 내 상점 예약 목록 한눈에 보기
  function renderOwnerReservationBoard(shop, detail) {
    var active = (detail.reservations || []).filter(function (r) { return r.status === 'active'; });
    active.sort(function (a, b) {
      var aGoods = a.kind === 'goods';
      var bGoods = b.kind === 'goods';
      if (aGoods !== bGoods) return aGoods ? 1 : -1;
      if (aGoods) return Number(b.id) - Number(a.id);
      var ka = String(a.date || '') + ' ' + String(a.start || '');
      var kb = String(b.date || '') + ' ' + String(b.start || '');
      if (ka !== kb) return ka < kb ? -1 : 1;
      return Number(a.id) - Number(b.id);
    });

    var card = el('div', { class: 'card owner-res-board' }, [
      el('div', { class: 'owner-head' }, [
        el('h3', { text: '📋 내 상점 예약 목록 한눈에 보기' }),
        el('span', { class: 'count-badge', text: active.length + '건' })
      ]),
      el('p', { class: 'hint', text: '지금 진행 중인 예약을 날짜·시간 순서대로 모았어요. 줄에서 바로 완료·취소할 수 있습니다.' })
    ]);

    if (!active.length) {
      card.appendChild(el('div', { class: 'empty', text: '현재 들어온 예약이 없습니다.' }));
      return card;
    }

    var list = el('div', { class: 'owner-res-list' });
    active.forEach(function (r) {
      var isGoods = r.kind === 'goods';
      var when = isGoods
        ? ((r.item_name || '물품') + ' × ' + r.qty + '개')
        : (dateLabel(r.date) + ' ' + r.start + '~' + r.end + ' (' + (r.duration || durationLabel(reservationMinutes(r))) + ')');
      list.appendChild(el('div', { class: 'owner-res-row' }, [
        el('div', { class: 'owner-res-main' }, [
          el('div', { class: 'owner-res-top' }, [
            el('b', { class: 'owner-res-name', text: r.user_name || '-' }),
            el('span', { class: 'type-badge ' + (isGoods ? 'goods' : 'craft'), text: isGoods ? '물품' : '제작' }),
            el('span', { class: 'status active', text: '대기' })
          ]),
          el('div', { class: 'owner-res-when', text: when }),
          r.memo ? el('div', { class: 'memo', text: r.memo }) : null
        ]),
        el('div', { class: 'actions' }, [
          el('button', {
            class: 'btn success small', type: 'button', text: '완료',
            onclick: function (event) { shopAction(shop, 'reservation_done', { reservation_id: r.id }, event.currentTarget); }
          }),
          el('button', {
            class: 'btn ghost small', type: 'button', text: '취소',
            onclick: function (event) { ownerCancelReservation(shop, r, event.currentTarget); }
          })
        ])
      ]));
    });
    card.appendChild(list);
    return card;
  }

  function ownerCancelReservation(shop, reservation, button) {
    var when = reservation.kind === 'goods'
      ? ((reservation.item_name || '물품') + ' × ' + reservation.qty + '개')
      : (dateLabel(reservation.date) + ' ' + reservation.start + '~' + reservation.end);
    if (!window.confirm('이 예약을 취소할까요?\n' + (reservation.user_name || '-') + ' · ' + when)) return;
    if (button) button.disabled = true;
    shopAction(shop, 'reservation_cancel', { reservation_id: reservation.id }, button);
  }

  // 🕒 주인 모드 — 예약자 화면과 같은 날짜 탭 + 30분 칸으로 하루치 제작 시간 열기
  var OWNER_DAY_TABS = 14;

  function ownerCraftDays(draft) {
    var now = new Date();
    var days = [];
    for (var i = 0; i < OWNER_DAY_TABS; i += 1) {
      days.push(isoDate(new Date(now.getFullYear(), now.getMonth(), now.getDate() + i)));
    }
    var chosen = draft && draft.date ? String(draft.date) : '';
    if (chosen && days.indexOf(chosen) === -1) days.push(chosen);
    return days.sort();
  }

  function renderOwnerCraftOpenForm(shop, detail, draft) {
    var today = todayStr();
    var slots = detail.slots || [];
    var days = ownerCraftDays(draft);
    var tabNodes = {};
    var tabMetaNodes = {};
    var tabPickNodes = {};

    function openCountOf(day) {
      return slots.filter(function (slot) {
        return String(slot.date) === day && !slot.closed;
      }).length;
    }
    function tabMeta(day) {
      var opened = openCountOf(day);
      return opened ? '열린 ' + opened + '개' : '아직 없음';
    }
    // 그 날짜에 고른 칸 수 — 날짜 탭에 '선택 2칸'으로 함께 보여 준다.
    function pickedCount(day) {
      var list = draft.blocksByDate && draft.blocksByDate[day];
      return list ? list.length : 0;
    }

    var tabs = el('div', { class: 'date-tabs owner-date-tabs', role: 'tablist', 'aria-label': '제작 시간을 열 날짜' });
    var farInput = el('input', { type: 'date', id: 'slot-date', min: today });
    farInput.value = draft.date || today;
    var picker = null;

    // 날짜 탭의 활성 상태·열린 개수·고른 칸 수를 한 번에 맞춘다.
    function syncTabs() {
      days.forEach(function (each) {
        var on = each === draft.date;
        if (!tabNodes[each]) return;
        tabNodes[each].classList.toggle('active', on);
        tabNodes[each].setAttribute('aria-selected', on ? 'true' : 'false');
        if (tabMetaNodes[each]) {
          tabMetaNodes[each].textContent = (each === today ? '오늘 · ' : '') + tabMeta(each);
        }
        var count = pickedCount(each);
        var badge = tabPickNodes[each];
        if (badge) {
          badge.textContent = count ? '선택 ' + count + '칸' : '';
          badge.classList.toggle('hidden', !count);
        }
        tabNodes[each].classList.toggle('has-pick', !!count);
      });
    }

    function selectDay(day, rebuild) {
      if (!day) return;
      // 날짜를 바꿔도 다른 날에 고른 칸은 그대로 둔다 — 돌아오면 그대로 파란 선택으로 보인다.
      draft.date = day;
      if (farInput) farInput.value = day;
      if (rebuild) { renderShopDetail(); return; }
      syncTabs();
      if (picker) picker.setBlocks(draftBlocks(draft, day));
    }

    days.forEach(function (day) {
      var metaNode = el('span', { class: 'date-tab-meta', text: (day === today ? '오늘 · ' : '') + tabMeta(day) });
      var pickNode = el('span', { class: 'date-tab-pick' + (pickedCount(day) ? '' : ' hidden'), text: pickedCount(day) ? '선택 ' + pickedCount(day) + '칸' : '' });
      var node = el('button', {
        class: 'date-tab' + (day === draft.date ? ' active' : '') + (pickedCount(day) ? ' has-pick' : ''), type: 'button', role: 'tab',
        'aria-selected': day === draft.date ? 'true' : 'false', title: dateLabel(day)
      }, [
        el('span', { class: 'date-tab-label', text: chipDate(day) }),
        metaNode,
        pickNode
      ]);
      node.addEventListener('click', function () { selectDay(day, false); });
      tabNodes[day] = node;
      tabMetaNodes[day] = metaNode;
      tabPickNodes[day] = pickNode;
      tabs.appendChild(node);
    });

    farInput.addEventListener('change', function () {
      var value = farInput.value;
      if (!value) return;
      if (value < today) {
        toast('지난 날짜에는 시간을 열 수 없습니다.', true);
        farInput.value = draft.date || today;
        return;
      }
      selectDay(value, true);
    });
    var far = el('details', { class: 'owner-date-more' }, [
      el('summary', { text: '2주 뒤 날짜 고르기' }),
      field('날짜', farInput, '달력에서 직접 골라도 예약자 화면과 같은 30분 칸으로 열 수 있어요.')
    ]);

    var noteInput = textInput('예: 강화·제작 위주 (선택)', '', 200);
    noteInput.value = draft.note || '';
    noteInput.addEventListener('input', function () { draft.note = noteInput.value; });

    picker = renderBlockPicker({
      detail: detail,
      blocks: draftBlocks(draft, draft.date),
      dates: function () { return draft.date ? [draft.date] : []; },
      onChange: syncTabs
    });

    var form = el('form', { class: 'owner-slot-open' }, [
      el('div', { class: 'owner-slot-head' }, [
        el('h4', { text: '🕒 제작 시간 열기' }),
        el('p', {
          class: 'hint',
          text: '예약자 화면과 같은 날짜 탭·30분 칸이에요. 날짜를 고르고 열 칸을 누른 뒤 아래 버튼을 누르면 됩니다. 날짜 탭을 옮겨 다른 날 칸도 고르면 고른 날짜의 시간이 한 번에 열려요. 이미 열린 칸은 \'열림\'으로 보여요.'
        })
      ]),
      tabs,
      far,
      picker.node,
      el('div', { class: 'block-summary owner-slot-summary' }, [
        el('div', { class: 'block-summary-fields' }, [
          field('코멘트 (선택)', noteInput)
        ]),
        el('div', { class: 'actions' }, [
          el('button', { class: 'btn primary', type: 'submit', text: '제작 시간 열기' })
        ])
      ])
    ]);

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      if (picker) picker.paint();
      // 날짜 탭을 옮겨도 남아 있는 선택까지 — 고른 모든 날짜의 칸을 한꺼번에 연다.
      var picked = Object.keys(draft.blocksByDate || {}).filter(function (day) {
        return (draft.blocksByDate[day] || []).length > 0;
      }).sort();
      if (!picked.length) { toast('먼저 30분 칸을 하나 이상 골라 주세요.', true); return; }
      // 이미 열린 칸은 고른 목록에서 덜어 낸다(그 사이 다른 곳에서 열렸을 수 있다).
      picked.forEach(function (day) {
        var opened = openCellMap(detail, [day]);
        draft.blocksByDate[day] = (draft.blocksByDate[day] || []).filter(function (begin) {
          return opened[begin] !== 'open';
        });
      });
      picked = picked.filter(function (day) { return draft.blocksByDate[day].length; });
      if (!picked.length) { toast('고른 칸이 이미 모두 열려 있어요. 다른 칸을 골라 주세요.', true); return; }
      for (var i = 0; i < picked.length; i += 1) {
        var problem = blockSelectionProblem(draft.blocksByDate[picked[i]]);
        if (problem) {
          // 어느 날짜가 문제인지 먼저 알려 주고, 그 날짜 탭으로 데려간다.
          selectDay(picked[i], false);
          toast(dateLabel(picked[i]) + ' — ' + problem, true);
          return;
        }
      }
      var calls = planBlocksOpenCalls(draft.blocksByDate, 14);
      var button = event.target.querySelector('button[type=submit]');
      button.disabled = true;
      draft.note = noteInput.value;
      var note = draft.note;
      var messages = [];
      var chain = Promise.resolve();
      calls.forEach(function (call) {
        chain = chain.then(function () {
          return post('/guild/api/shop/action', {
            shop_id: shop.id, pin: state.ownerPin, action: 'slot_blocks_open',
            dates: call.dates, blocks: call.blocks, note: note
          }).then(function (data) {
            if (data && data.detail) state.detail = data.detail;
            if (data && data.message) messages.push(data.message);
            return data;
          });
        });
      });
      chain.then(function () {
        draft.blocksByDate = {};
        toast(messages.join(' ') || '제작 시간을 열었습니다.');
        return refreshDetail();
      }).then(function () {
        return loadShops();
      }).catch(function (error) {
        var reason = (error && error.message) || '제작 시간을 열지 못했습니다.';
        toast(messages.length ? '일부 날짜만 열었습니다. ' + reason : reason, true);
        return refreshDetail();
      }).then(function () { button.disabled = false; });
    });

    return form;
  }

  // ---------------------------------------------------- 📢 상점별 공지사항
  // 손님 화면: 상세 맨 위에 📢 상점 공지 박스 / 주인 모드: 바로 고치는 카드 / 관리진: 공지 수정 모달
  function saveShopNotice(shop, text, button, viaAdmin) {
    if (button) button.disabled = true;
    var payload = { notice: String(text === null || text === undefined ? '' : text) };
    if (viaAdmin) payload.admin_pin = state.adminPin;
    else payload.pin = state.ownerPin;
    return post('/guild/api/shops/' + encodeURIComponent(shop.id) + '/notice', payload)
      .then(function (data) {
        toast(data.message || '상점 공지를 저장했습니다.');
        if (data.detail) {
          state.detail = data.detail;
          renderShopDetail();
        } else {
          return refreshDetail();
        }
        return loadShops();
      })
      .catch(function (error) {
        if (button) button.disabled = false;
        if (error && error.status === 403) {
          if (viaAdmin) { state.adminPin = null; renderSession(); }
          else { state.ownerPin = null; state.ownerShopId = null; openShop(shop.id); }
        }
        handleError(error);
        throw error;
      });
  }

  // 📢 주인 모드 — 여러 줄로 적어 저장하거나 지운다. 저장하면 화면·토스트가 바로 바뀐다.
  function renderShopNoticeEditor(shop) {
    var current = String(shop.notice || '');
    var input = noticeInput('예: 이번 주 토요일은 휴점합니다. 재고가 들어오면 다시 열어요.', current, 500);
    var card = el('div', { class: 'shop-notice-editor' }, [
      el('div', { class: 'owner-head' }, [
        el('h4', { text: '📢 상점 공지' }),
        el('span', { class: 'hint', text: current.trim() ? '손님 화면에 보이는 중' : '아직 공지 없음' })
      ]),
      el('p', { class: 'hint', text: '휴점·가격 변경·재고 도착처럼 지금 꼭 알려야 할 소식을 적어 두세요. 엔터로 줄을 나누면 그대로 보이고, 비우고 저장하면 공지가 지워집니다. (500자)' })
    ]);
    card.appendChild(input);
    var actions = el('div', { class: 'form-actions shop-notice-actions' });
    var save = el('button', { class: 'btn primary small', type: 'button', text: '공지 저장' });
    save.addEventListener('click', function () { saveShopNotice(shop, input.value, save, false).catch(function () {}); });
    actions.appendChild(save);
    if (current.trim()) {
      var clearBtn = el('button', { class: 'btn ghost small', type: 'button', text: '공지 지우기' });
      clearBtn.addEventListener('click', function () { saveShopNotice(shop, '', clearBtn, false).catch(function () {}); });
      actions.appendChild(clearBtn);
    }
    card.appendChild(actions);
    return card;
  }

  // 📢 관리진 — 남의 상점 공지도 관리진 PIN 으로 고친다.
  function openAdminNoticeModal(shop) {
    if (!state.adminPin) { openAdminModal(); return; }
    var current = String(shop.notice || '');
    var input = noticeInput('이 상점 손님 화면 맨 위에 보여 줄 공지', current, 500);
    openModal('📢 상점 공지 — ' + shop.name, function (body) {
      body.appendChild(el('p', { class: 'hint', text: '관리진으로 이 상점의 공지를 고칩니다. 비우고 저장하면 공지가 지워집니다.' }));
      body.appendChild(input);
      if (current.trim()) {
        var clearBtn = el('button', { class: 'btn ghost small modal-inline-btn', type: 'button', text: '공지 지우기' });
        clearBtn.addEventListener('click', function () {
          saveShopNotice(shop, '', clearBtn, true).then(closeModal).catch(function () {});
        });
        body.appendChild(clearBtn);
      }
    }, '공지 저장', function (button) {
      saveShopNotice(shop, input.value, button, true).then(closeModal).catch(function () {});
    });
  }

  function renderOwnerTools(shop, detail) {
    var card = el('div', { class: 'card owner-tools' }, [
      el('div', { class: 'owner-head' }, [
        el('h3', { text: '주인 도구' }),
        el('div', { class: 'owner-actions' }, [
          el('button', {
            class: 'btn small ' + (shop.closed ? 'success' : 'ghost'), type: 'button',
            text: shop.closed ? '상점 다시 열기' : '상점 닫기 (새 예약 중지)',
            onclick: function (event) { shopToggle(shop, !shop.closed, event.currentTarget); }
          }),
          el('button', {
            class: 'btn danger small', type: 'button', text: '상점 삭제',
            onclick: function () { openDeleteModal(shop, 'owner'); }
          })
        ])
      ])
    ]);

    if (shop.type === 'craft') {
      card.appendChild(renderOwnerCraftOpenForm(shop, detail, draftFor(shop)));
    } else if (shop.type === 'bank') {
      card.appendChild(renderBankSettingsForm(shop, detail));
    } else if (isOrderShop(shop)) {
      card.appendChild(renderMineSettingsForm(shop, detail));
    } else {
      var itemForm = el('form', { class: 'form-grid compact' }, [
        field('물품 이름', textInput('예: 달빛 회복 물약', '', 40)),
        field('분류', select(CATEGORIES.map(function (c) { return { value: c, label: c }; }))),
        field('가격 / 설명', textInput('예: 3,000골드', '', 100)),
        field('수량', numberInput('예: 5', '', 1, 999)),
        field('상세 설명', textInput('재료·효과 등 (선택)', '', 500))
      ]);
      itemForm.appendChild(el('div', { class: 'wide form-actions' }, [
        el('button', { class: 'btn primary', type: 'submit', text: '물품 등록' })
      ]));
      itemForm.addEventListener('submit', function (event) {
        event.preventDefault();
        var button = event.target.querySelector('button[type=submit]');
        var inputs = event.target.querySelectorAll('input[type=text]');
        var selectEl = event.target.querySelector('select');
        var stockEl = event.target.querySelector('input[type=number]');
        button.disabled = true;
        shopAction(shop, 'item_add', {
          name: inputs[0].value,
          category: selectEl.value,
          price: inputs[1].value,
          stock: stockEl.value,
          desc: inputs[2].value
        }).then(function () { button.disabled = false; });
      });
      card.appendChild(itemForm);
    }
    card.appendChild(renderShopNoticeEditor(shop));
    card.appendChild(renderDiscordCard(shop));
    return card;
  }

  // 🔔 상점 주인 디스코드 DM 연결 카드 (주인 모드)
  function renderDiscordCard(shop) {
    var linkedId = String(shop.owner_discord_id || '');
    var linkedName = String(shop.owner_discord_name || '');
    var card = el('div', { class: 'discord-link-block' }, [
      el('div', { class: 'owner-head' }, [
        el('h4', { text: '🔔 디스코드 DM 알림' }),
        linkedId
          ? el('span', { class: 'discord-badge', text: '🔔 디코 DM 연결됨: @' + (linkedName || '길드원') })
          : el('span', { class: 'discord-badge off', text: '연결 안 됨' })
      ]),
      el('p', { class: 'hint', text: linkedId
        ? '새 예약·취소 때마다 이 디스코드로 DM이 옵니다. 서버가 다시 켜져도 그대로 유지돼요.'
        : '본인 디스코드를 한 번만 연결하면 예약·취소 때마다 쨈미나이 봇이 DM으로 알려 줘요. 디스코드 서버 개인정보 설정에서 ‘서버 멤버가 보내는 개인 메시지’가 켜져 있어야 받을 수 있어요.' })
    ]);

    var pickerHolder = el('div', { class: 'discord-change' + (linkedId ? ' hidden' : '') });
    var picker = discordPicker(linkedId ? { id: linkedId } : null);
    pickerHolder.appendChild(picker.node);
    pickerHolder.appendChild(el('div', { class: 'form-actions' }, [
      el('button', {
        class: 'btn primary small', type: 'button',
        text: linkedId ? '선택한 길드원으로 변경' : '🔔 디스코드 알림 연결',
        onclick: function (event) {
          var id = picker.value();
          if (!id) { toast('연결할 길드원을 목록에서 골라 주세요.', true); return; }
          linkDiscord(shop, id, picker.name(), event.currentTarget);
        }
      })
    ]));
    card.appendChild(pickerHolder);

    if (linkedId) {
      card.appendChild(el('div', { class: 'form-actions' }, [
        el('button', {
          class: 'btn small', type: 'button', text: '📨 현재 예약 내역 DM으로 받기',
          onclick: function (event) { sendSummaryDm(shop, event.currentTarget); }
        }),
        el('button', {
          class: 'btn ghost small', type: 'button', text: '연결 변경',
          onclick: function () { pickerHolder.classList.toggle('hidden'); }
        }),
        el('button', {
          class: 'btn danger small', type: 'button', text: '연결 해제',
          onclick: function (event) { unlinkDiscord(shop, event.currentTarget); }
        })
      ]));
    }
    return card;
  }

  // ------------------------------------ 🏦 은행(대출) 상점
  function bankStat(label, value, kind) {
    return el('div', { class: 'bank-stat' + (kind ? ' ' + kind : '') }, [
      el('span', { class: 'bank-stat-label', text: label }),
      el('b', { class: 'bank-stat-value', text: value })
    ]);
  }

  function renderBankSummary(bank) {
    var limit = Number(bank.limit) || 0;
    var borrowed = Number(bank.borrowed) || 0;
    var remaining = bank.remaining === undefined ? Math.max(0, limit - borrowed) : Number(bank.remaining) || 0;
    var ratio = limit > 0 ? Math.min(100, Math.round((borrowed / limit) * 100)) : 0;
    var card = el('div', { class: 'card bank-summary' }, [
      el('div', { class: 'bank-stats' }, [
        bankStat('총 한도', wonText(limit)),
        bankStat('대출 중', wonText(borrowed)),
        bankStat('남은 대출 가능', wonText(remaining), 'remaining')
      ]),
      el('progress', { class: 'bank-progress', max: '100', value: String(ratio) }),
      el('p', { class: 'bank-terms', text: '📈 ' + bankTerms(bank.grace_days, bank.daily_rate) })
    ]);
    card.appendChild(el('p', {
      class: 'hint bank-example',
      text: '무이자 기간이 지나면 넘긴 날마다 원금의 ' + rateText(bank.daily_rate) + '씩 단리로 이자가 붙어요. '
        + '예: 100만원을 5일째(무이자 3일)에 갚으면 이자 2만원 → 총 102만원.'
    }));
    return card;
  }

  // 주인 모드 — 총 한도 · 무이자 기간 · 하루 이자율 · 안내 코멘트
  function renderBankSettingsForm(shop, detail) {
    var bank = (detail && detail.bank) || shop.bank || {};
    var limitInput = textInput('예: 1000000 또는 100만', '', 20);
    limitInput.value = bank.limit === undefined || bank.limit === null ? '' : String(bank.limit);
    var preview = el('span', { class: 'hint bank-amount-preview' });
    function syncPreview() {
      var amount = parseAmountText(limitInput.value);
      preview.textContent = isNaN(amount) ? '원 단위 숫자로 적어 주세요. 예: 1000000 (= 100만원)' : '= ' + wonDetail(amount);
    }
    limitInput.addEventListener('input', syncPreview);
    syncPreview();

    var graceInput = numberInput('예: 3', bank.grace_days === undefined ? 3 : bank.grace_days, 0, 365);
    var rateInput = numberInput('예: 1', bank.daily_rate === undefined ? 1 : bank.daily_rate, 0, 100);
    rateInput.setAttribute('step', '0.01');
    var commentInput = noticeInput('예: 무기 강화 자금 대출 — 줄바꿈으로 나눠 적어도 됩니다. (선택)', bank.comment || '', 500);
    var noticeField = field('은행 안내 (선택)', commentInput, '방문자 화면에 그대로 보입니다. 줄바꿈도 그대로 보여요. (500자까지)');
    noticeField.classList.add('wide');

    var limitField = field('총 대출 한도 (원)', limitInput);
    limitField.appendChild(preview);
    var form = el('form', { class: 'form-grid compact bank-settings' }, [
      limitField,
      field('무이자 기간 (일)', graceInput, '기본 3일 · 0일이면 대출 당일부터 이자가 붙어요.'),
      field('이후 하루 이자율 (%)', rateInput, '예: 1 또는 0.5 — 무이자 기간이 지나면 넘긴 날마다 단리로 계산합니다.'),
      noticeField,
      el('div', { class: 'wide form-actions' }, [
        el('span', { class: 'hint bank-now' }, metaChunks([
          '지금: 한도 ' + wonText(bank.limit),
          '대출 중 ' + wonText(bank.borrowed),
          '남은 잔액 ' + wonText(bank.remaining),
          bankTerms(bank.grace_days, bank.daily_rate)
        ])),
        el('button', { class: 'btn primary', type: 'submit', text: '대출 조건 저장' })
      ])
    ]);
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var amount = parseAmountText(limitInput.value);
      if (isNaN(amount) || amount < 0) {
        toast('총 대출 한도를 숫자로 적어 주세요. 예: 1000000 또는 100만', true);
        return;
      }
      var submit = event.target.querySelector('button[type=submit]');
      submit.disabled = true;
      shopAction(shop, 'bank_settings', {
        bank_limit: amount,
        bank_grace_days: graceInput.value,
        bank_daily_rate: rateInput.value,
        bank_comment: commentInput.value
      }, submit).then(function () { submit.disabled = false; });
    });
    return form;
  }

  // 방문자·주인 모두 보는 은행 화면 — 한도 현황 · 대출 신청 · 대출 내역
  function renderBankBoard(shop, detail, owner) {
    var bank = detail.bank || {};
    var wrap = el('div', { class: 'shop-board bank-board' });
    wrap.appendChild(el('div', { class: 'section-label', text: '🏦 대출 현황' }));
    wrap.appendChild(renderBankSummary(bank));
    if (bank.comment) wrap.appendChild(noticeBox('💬 은행 안내', bank.comment, 'bank-notice'));

    var loans = bank.loans || [];
    var active = loans.filter(function (loan) { return (loan.status || 'active') === 'active'; });

    if (!shop.closed) wrap.appendChild(renderLoanForm(shop, bank));
    else wrap.appendChild(el('p', { class: 'hint', text: '지금은 은행이 휴점 중이라 새 대출을 받을 수 없어요.' }));

    wrap.appendChild(el('div', {
      class: 'section-label',
      text: owner ? '대출 내역 (최근 60건)' : '대출 중인 내역 (' + active.length + '건)'
    }));
    if (!loans.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '아직 대출 내역이 없습니다.' }),
        el('p', { class: 'hint', text: '닉네임과 빌릴 금액을 적으면 바로 대출이 잡히고, 이자는 날마다 자동으로 계산됩니다.' })
      ]));
      return wrap;
    }
    var list = el('div', { class: 'bank-loans' });
    loans.forEach(function (loan) { list.appendChild(renderLoanCard(shop, loan, detail, owner)); });
    wrap.appendChild(list);
    return wrap;
  }

  // 💳 '원금 8,300,000원' 처럼 라벨과 금액을 한 덩어리로 묶어 줄바꿈이 그 사이에서 일어나지 않게 한다.
  function bankMoneyPair(label, value, valueClass) {
    return el('span', { class: 'bank-money-pair' }, [
      el('span', { class: 'bank-money-label', text: label }),
      el('b', { class: valueClass || '', text: value })
    ]);
  }

  function renderLoanCard(shop, loan, detail, owner) {
    var status = loan.status || 'active';
    var numbers = loanNumbers(loan, detail);
    var statusLabel = status === 'active' ? '대출 중' : (status === 'repaid' ? '상환 완료' : '취소됨');
    var statusClass = status === 'active' ? 'active' : (status === 'repaid' ? 'done' : 'canceled');

    var money = el('div', { class: 'bank-loan-money' }, [
      bankMoneyPair('원금', wonText(loan.amount), null)
    ]);
    if (status === 'active') {
      money.appendChild(el('span', { class: 'bank-money-sep', text: '·' }));
      money.appendChild(bankMoneyPair('현재 이자', wonText(numbers.interest), 'bank-interest'));
      money.appendChild(el('span', { class: 'bank-money-sep', text: '·' }));
      money.appendChild(bankMoneyPair('총 상환액', wonText(numbers.total), 'bank-total'));
    } else if (status === 'repaid') {
      money.appendChild(el('span', { class: 'bank-money-sep', text: '·' }));
      money.appendChild(bankMoneyPair('이자', wonText(numbers.interest), 'bank-interest'));
      money.appendChild(el('span', { class: 'bank-money-sep', text: '·' }));
      money.appendChild(bankMoneyPair('상환액', wonText(Number(loan.paid) || numbers.total), 'bank-total'));
    } else {
      money.appendChild(el('span', { class: 'bank-money-sep', text: '·' }));
      money.appendChild(el('span', { class: 'bank-money-label', text: '취소됨 (이자 없음)' }));
    }

    var meta = [
      (loan.date || '') + ' 대출',
      numbers.label || '',
      bankTerms(loan.grace_days, loan.daily_rate)
    ].filter(Boolean).join(' · ');
    if (status !== 'active' && loan.closed_at) {
      meta += ' · 정리 ' + loan.closed_at + (loan.closed_by === 'guest' ? ' (신청자 취소)' : '');
    }

    var actions = el('div', { class: 'actions' });
    if (status === 'active' && owner) {
      actions.appendChild(el('button', {
        class: 'btn success small', type: 'button', text: '상환 완료',
        onclick: function (event) { ownerRepayLoan(shop, loan, numbers, event.currentTarget); }
      }));
      actions.appendChild(el('button', {
        class: 'btn ghost small', type: 'button', text: '취소',
        onclick: function (event) { ownerCancelLoan(shop, loan, event.currentTarget); }
      }));
    }
    if (status === 'active' && !owner && loan.can_cancel) {
      actions.appendChild(el('button', {
        class: 'btn ghost small', type: 'button', text: '신청 취소',
        onclick: function () { openLoanCancelModal(shop, loan); }
      }));
    }

    return el('div', { class: 'bank-loan' + (status === 'active' ? '' : ' is-closed') }, [
      el('div', { class: 'bank-loan-top' }, [
        el('b', { class: 'bank-loan-name', text: loan.user_name || '-' }),
        el('span', { class: 'status ' + statusClass, text: statusLabel })
      ]),
      money,
      el('div', { class: 'bank-loan-meta', text: meta }),
      loan.memo ? el('div', { class: 'memo', text: loan.memo }) : null,
      actions.children.length ? actions : null
    ]);
  }

  function renderLoanForm(shop, bank) {
    var remaining = bank.remaining === undefined
      ? Math.max(0, (Number(bank.limit) || 0) - (Number(bank.borrowed) || 0))
      : Number(bank.remaining) || 0;
    var amountInput = textInput('예: 500000 또는 50만', '', 20);
    amountInput.setAttribute('inputmode', 'numeric');
    var nameInput = textInput('게임/디스코드 닉네임', '', 20);
    var memoInput = textInput('예: 무기 강화 (선택)', '', 200);
    var pinField = pinInput('4자리 숫자', 4);
    var preview = el('p', { class: 'hint bank-amount-preview' });
    function syncPreview() {
      var amount = parseAmountText(amountInput.value);
      if (isNaN(amount)) {
        preview.textContent = '남은 대출 가능 금액 ' + wonText(remaining) + ' · 예: 500000 또는 50만';
        preview.classList.remove('over');
        return;
      }
      preview.textContent = '= ' + wonDetail(amount)
        + (amount > remaining ? ' · 남은 한도(' + wonText(remaining) + ')를 넘습니다' : '');
      preview.classList.toggle('over', amount > remaining);
    }
    amountInput.addEventListener('input', syncPreview);
    syncPreview();

    var amountField = field('빌릴 금액 (원)', amountInput, '원 단위 정수입니다. "500000" 또는 "50만"처럼 적어도 됩니다.');
    amountField.appendChild(preview);
    var form = el('form', { class: 'form-grid compact bank-loan-form' }, [
      amountField,
      field('닉네임', nameInput, '대출 내역에 이 닉네임으로 표시됩니다.'),
      field('메모', memoInput),
      field('취소용 PIN (4자리)', pinField, '무이자 기간 안에서 신청을 취소할 때 씁니다.'),
      el('div', { class: 'wide form-actions' }, [
        el('button', { class: 'btn primary', type: 'submit', text: '대출 신청하기' })
      ])
    ]);
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var amount = parseAmountText(amountInput.value);
      if (isNaN(amount) || amount < 1) {
        toast('빌릴 금액을 숫자로 적어 주세요. 예: 500000 또는 50만', true);
        return;
      }
      if (amount > remaining) {
        toast('남은 대출 가능 금액(' + wonText(remaining) + ')보다 많이 빌릴 수 없어요.', true);
        return;
      }
      var submit = event.target.querySelector('button[type=submit]');
      submit.disabled = true;
      post('/guild/api/bank/loan', {
        shop_id: shop.id,
        amount: amount,
        user_name: nameInput.value,
        memo: memoInput.value,
        cancel_pin: pinField.value
      }).then(function (data) {
        toast(data.message || '대출 신청을 접수했습니다.');
        return refreshDetail();
      }).then(loadShops).catch(function (error) { submit.disabled = false; handleError(error); });
    });
    return form;
  }

  function openLoanCancelModal(shop, loan) {
    openModal('대출 신청 취소', function (body) {
      body.appendChild(el('p', {
        class: 'slot-summary',
        text: (loan.user_name || '-') + ' 님의 ' + wonText(loan.amount) + ' 대출 신청을 취소합니다. 신청할 때 정한 4자리 PIN을 입력해 주세요.'
      }));
      body.appendChild(field('취소용 PIN', pinInput('4자리 숫자', 4)));
    }, '신청 취소', function (button) {
      var pin = $('modal-body').querySelector('input[type=password]').value;
      button.disabled = true;
      post('/guild/api/bank/cancel', { id: loan.id, pin: pin }).then(function (data) {
        closeModal();
        toast(data.message || '대출 신청을 취소했습니다.');
        return refreshDetail();
      }).then(loadShops).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function ownerRepayLoan(shop, loan, numbers, button) {
    var label = (loan.user_name || '-') + ' · 원금 ' + wonText(loan.amount)
      + (numbers.interest ? ' + 이자 ' + wonText(numbers.interest) : '')
      + ' = ' + wonText(numbers.total);
    if (!window.confirm('이 대출을 상환 완료 처리할까요?\n' + label + (numbers.label ? '\n(' + numbers.label + ')' : ''))) return;
    shopAction(shop, 'loan_repay', { loan_id: loan.id }, button);
  }

  function ownerCancelLoan(shop, loan, button) {
    var label = (loan.user_name || '-') + ' · ' + wonText(loan.amount);
    if (!window.confirm('이 대출을 취소 처리할까요?\n' + label + '\n\n한도에서 빠지고 \'취소됨\'으로 기록됩니다.')) return;
    shopAction(shop, 'loan_cancel', { loan_id: loan.id }, button);
  }

  // ------------------------------------ ⛏️ 광부(광물·나무 채광·벌목 의뢰) 상점
  // 🪵 나무·원목·목재 계열 이름에는 나무 아이콘, 나머지 광물에는 보석 아이콘
  var WOOD_NAME_WORDS = ['나무', '원목', '목재', '통나무', '장작'];
  function oreIcon(name, kind) {
    if (kind && kind.free) return kind.icon;
    var label = String(name || '');
    for (var i = 0; i < WOOD_NAME_WORDS.length; i++) {
      if (label.indexOf(WOOD_NAME_WORDS[i]) !== -1) return '🪵';
    }
    return '💎';
  }

  function mineStat(label, value, kind) {
    return el('div', { class: 'mine-stat' + (kind ? ' ' + kind : '') }, [
      el('span', { class: 'mine-stat-label', text: label }),
      el('b', { class: 'mine-stat-value', text: value })
    ]);
  }

  function renderMineSummary(mine, kind) {
    var ores = mine.ores || [];
    var orders = mine.orders || [];
    var receiving = ores.filter(function (ore) { return ore.active; });
    var active = orders.filter(function (order) { return order.status === 'active'; });
    return el('div', { class: 'card mine-summary' }, [
      el('div', { class: 'mine-stats' }, [
        mineStat('받는 ' + kind.things, kind.free && !ores.length ? '직접 적기' : receiving.length + '종', 'remaining'),
        mineStat('진행 중 의뢰', active.length + '건'),
        mineStat('완료된 의뢰', orders.filter(function (order) { return order.status === 'done'; }).length + '건')
      ]),
      el('p', {
        class: 'hint mine-example',
        text: '원하는 ' + kind.things + '에 맡길 여명 개수를 적어 의뢰하면, ' + kind.workerSubject + ' ' + kind.workLong + '을 마치고 '
          + kind.icon + ' ' + kind.work + ' 완료로 표시해 줍니다. '
          + '경매장 시가로 바로 사고 싶으면 🛒 바로 구매를 골라 수량만 적으면 돼요.'
      })
    ]);
  }

  function renderMineOreCard(shop, ore, owner) {
    var kind = orderKind(shop);
    var tools = el('div', { class: 'mine-ore-tools' });
    if (owner) {
      tools.appendChild(el('button', {
        class: 'btn ghost small', type: 'button', text: '수정',
        onclick: function () { openMineOreModal(shop, ore); }
      }));
      tools.appendChild(el('button', {
        class: 'btn small ' + (ore.active ? 'ghost' : 'success'), type: 'button',
        text: ore.active ? '받기 중단' : '다시 받기',
        onclick: function (event) {
          shopAction(shop, 'mine_ore_update', { ore_id: ore.id, active: !ore.active }, event.currentTarget);
        }
      }));
    }
    return el('div', { class: 'mine-ore' + (ore.active ? '' : ' is-paused') }, [
      el('div', { class: 'mine-ore-top' }, [
        el('b', { class: 'mine-ore-name', text: oreIcon(ore.name, kind) + ' ' + (ore.name || kind.thing) }),
        el('span', {
          class: 'status ' + (ore.active ? 'active' : 'canceled'),
          text: ore.active ? '받는 중' : '받기 중단'
        })
      ]),
      // 가격·조건은 더 이상 받지 않는다 — 예전에 적어 둔 값이 있을 때만 그대로 보여 준다.
      ore.price ? el('p', { class: 'mine-ore-price', text: ore.price }) : null,
      owner ? tools : null
    ]);
  }

  // 여명 의뢰(dawn) / 바로 구매(buy) — 목록·카드·DM 이 같은 말로 구분되게 맞춘다.
  function mineModeOf(order) {
    return order && order.mode === 'buy' ? 'buy' : 'dawn';
  }

  function mineModeBadge(order, kind) {
    var buy = mineModeOf(order) === 'buy';
    return el('span', {
      class: 'mine-order-mode ' + (buy ? 'buy' : 'dawn'),
      text: buy ? '🛒 구매 · 시가' : kind.icon + ' ' + kind.label
    });
  }

  function mineOrderWhat(order, kind) {
    if (mineModeOf(order) === 'buy') {
      return '🛒 ' + (order.ore_name || kind.thing) + ' · ' + order.qty + '개 구매 (경매장 시가)';
    }
    return kind.icon + ' ' + (order.ore_name || kind.thing) + ' · 여명 ' + order.qty + '개';
  }

  function renderMineOrderCard(shop, order, owner) {
    var kind = orderKind(shop);
    var doneText = kind.icon + ' ' + kind.work + ' 완료';
    var status = order.status || 'active';
    var buy = mineModeOf(order) === 'buy';
    var statusLabel = status === 'active' ? '대기 중'
      : (status === 'done' ? (buy ? '✅ 구매 완료' : doneText) : '취소됨');
    var statusClass = status === 'active' ? 'active' : (status === 'done' ? 'done' : 'canceled');
    var meta = (order.created_at || '') + ' 접수';
    if (status !== 'active' && order.closed_at) {
      meta += ' · ' + order.closed_at + (status === 'done' ? ' ' + kind.work + ' 완료' : ' 취소');
    }
    var actions = el('div', { class: 'actions' });
    if (status === 'active' && owner) {
      actions.appendChild(el('button', {
        class: 'btn success small', type: 'button',
        text: buy ? '🛒 구매 완료' : doneText,
        onclick: function (event) {
          shopAction(shop, 'mine_order_done', { order_id: order.id }, event.currentTarget);
        }
      }));
      actions.appendChild(el('button', {
        class: 'btn ghost small', type: 'button', text: '취소',
        onclick: function (event) {
          if (!window.confirm((buy ? '이 바로 구매 신청을 취소할까요?\n' : '이 ' + kind.work + ' 의뢰를 취소할까요?\n')
            + (order.user_name || '-') + ' · ' + (order.ore_name || kind.thing) + ' · '
            + (buy ? order.qty + '개 구매 (경매장 시가)' : '여명 ' + order.qty + '개'))) return;
          shopAction(shop, 'mine_order_cancel', { order_id: order.id }, event.currentTarget);
        }
      }));
    }
    if (status === 'active' && !owner) {
      actions.appendChild(el('button', {
        class: 'btn ghost small', type: 'button', text: buy ? '구매 취소' : '의뢰 취소',
        onclick: function () { openMineOrderCancelModal(shop, order); }
      }));
    }
    return el('div', { class: 'mine-order' + (status === 'active' ? '' : ' is-closed') }, [
      el('div', { class: 'mine-order-top' }, [
        el('b', { class: 'mine-order-name', text: order.user_name || '-' }),
        el('div', { class: 'mine-order-tags' }, [
          mineModeBadge(order, kind),
          el('span', { class: 'status ' + statusClass, text: statusLabel })
        ])
      ]),
      el('div', { class: 'mine-order-what', text: mineOrderWhat(order, kind) }),
      el('div', { class: 'mine-order-meta', text: meta }),
      order.memo ? el('div', { class: 'memo', text: order.memo }) : null,
      actions.children.length ? actions : null
    ]);
  }

  // 신청 방식 — 기존 '여명 의뢰' 와 '경매장 시가로 바로 구매' 를 한 상점에서 같이 받는다.
  function mineModeItems(kind) {
    return [
      { value: 'dawn', label: kind.icon + ' ' + kind.label },
      { value: 'buy', label: '🛒 바로 구매 (경매장 시가)' }
    ];
  }
  var CUSTOM_ORE = 'custom';  // 품목 선택의 '직접 적기'

  function renderMineOrderForm(shop, mine) {
    var kind = orderKind(shop);
    var ores = (mine.ores || []).filter(function (ore) { return ore.active; });
    if (!ores.length && !kind.free) {
      return el('p', { class: 'hint', text: '지금은 받는 ' + kind.things + '가 없어요. ' + kind.workerSubject + ' 다시 받으면 의뢰할 수 있습니다.' });
    }
    var mode = 'dawn';
    var oreOptions = ores.map(function (ore) {
      return { value: String(ore.id), label: ore.name + (ore.price ? ' — ' + ore.price : '') };
    });
    if (kind.free) oreOptions.push({ value: CUSTOM_ORE, label: '✏️ 직접 적기' });
    var oreSelect = select(oreOptions);
    // 채집물·수렵 의뢰 — 목록에 없는 것도 직접 적어 부탁한다. 목록이 비어 있으면 이 칸만 보인다.
    var customInput = kind.free ? textInput(kind.itemExample, '', 20) : null;
    var customField = kind.free
      ? field('원하는 ' + kind.thing, customInput, '부탁할 ' + kind.thing + ' 이름을 적어 주세요. (20자까지)') : null;
    function isCustomOre() { return kind.free && (!ores.length || oreSelect.value === CUSTOM_ORE); }
    function syncCustomField() { if (customField) customField.classList.toggle('hidden', !isCustomOre()); }
    if (customField) {
      customField.classList.add('mine-order-custom');
      oreSelect.addEventListener('change', syncCustomField);
      syncCustomField();
    }
    var qtyInput = numberInput('예: 5', 1, 1, 9999);
    var nameInput = textInput('게임/디스코드 닉네임', '', 20);
    var memoInput = textInput('예: 금요일까지 부탁해요 (선택)', '', 200);
    var pinField = pinInput('4자리 숫자', 4);

    var qtyLabel = el('span', { class: 'field-label', text: '맡길 여명 (개)' });
    var qtyHint = el('span', {
      class: 'hint',
      text: '이 ' + kind.things + '에 사용할 여명 개수를 적어 주세요. (1~9999)'
    });
    var qtyField = el('label', { class: 'field mine-order-qty' }, [qtyLabel, qtyInput, qtyHint]);

    var nameLabel = el('span', { class: 'field-label', text: '의뢰자 닉네임' });
    var nameField = el('label', { class: 'field mine-order-name-field' }, [
      nameLabel, nameInput,
      el('span', { class: 'hint', text: '의뢰 목록에 이 닉네임으로 보입니다.' })
    ]);

    var buyNotice = el('p', {
      class: 'hint mine-buy-notice hidden',
      text: '가격은 경매장 시가 기준이에요. ' + kind.workerSubject + ' 시가에 맞춰 정산합니다.'
    });

    var chips = {};
    var toggle = el('div', { class: 'mine-mode-toggle', role: 'group', 'aria-label': '신청 방식' });
    mineModeItems(kind).forEach(function (item) {
      var chip = el('button', {
        type: 'button',
        class: 'mine-mode-chip' + (item.value === 'dawn' ? ' is-on' : ''),
        text: item.label,
        'aria-pressed': item.value === 'dawn' ? 'true' : 'false'
      });
      chip.addEventListener('click', function () { setMode(item.value); });
      chips[item.value] = chip;
      toggle.appendChild(chip);
    });

    var submitButton = el('button', { class: 'btn primary', type: 'submit', text: kind.icon + ' ' + kind.work + ' 의뢰 신청' });

    function setMode(next) {
      mode = next === 'buy' ? 'buy' : 'dawn';
      var buy = mode === 'buy';
      Object.keys(chips).forEach(function (key) {
        chips[key].classList.toggle('is-on', key === mode);
        chips[key].setAttribute('aria-pressed', key === mode ? 'true' : 'false');
      });
      qtyLabel.textContent = buy ? '구매 수량 (개)' : '맡길 여명 (개)';
      qtyHint.textContent = buy
        ? '경매장 시가로 바로 사 갈 수량을 적어 주세요. (1~9999)'
        : '이 ' + kind.things + '에 사용할 여명 개수를 적어 주세요. (1~9999)';
      nameLabel.textContent = buy ? '구매자 닉네임' : '의뢰자 닉네임';
      buyNotice.classList.toggle('hidden', !buy);
      submitButton.textContent = buy ? '🛒 바로 구매 신청' : kind.icon + ' ' + kind.work + ' 의뢰 신청';
    }

    var form = el('form', { class: 'form-grid compact mine-order-form' }, [
      el('div', { class: 'wide' }, [toggle, buyNotice]),
      ores.length
        ? field(kind.things, oreSelect, kind.free
          ? '목록에 없으면 직접 적기를 골라 주세요.'
          : kind.workerSubject + ' 지금 받는 ' + kind.things + '만 고를 수 있어요.')
        : null,
      customField,
      qtyField,
      nameField,
      field('메모', memoInput, '희망 기한 등을 적어 주세요.'),
      field('취소용 PIN (4자리)', pinField, '의뢰를 취소할 때 씁니다. 기억해 주세요.'),
      el('div', { class: 'wide form-actions' }, [submitButton])
    ]);
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var buy = mode === 'buy';
      var qty = Number(qtyInput.value);
      if (!qty || qty < 1 || qty > 9999) {
        toast(buy ? '구매 수량은 1~9999개로 적어 주세요.' : '여명 수량은 1~9999개로 적어 주세요.', true);
        return;
      }
      var custom = isCustomOre();
      var customName = custom ? String(customInput.value || '').trim() : '';
      if (custom && !customName) { toast('원하는 ' + kind.thing + ' 이름을 적어 주세요.', true); return; }
      var submit = event.target.querySelector('button[type=submit]');
      submit.disabled = true;
      post('/guild/api/mine/order', {
        shop_id: shop.id,
        mode: mode,
        ore_id: custom ? '' : oreSelect.value,
        ore_name: customName,
        qty: qty,
        user_name: nameInput.value,
        memo: memoInput.value,
        cancel_pin: pinField.value
      }).then(function (data) {
        toast(data.message || (buy ? '바로 구매 신청을 접수했습니다.' : kind.work + ' 의뢰를 접수했습니다.'));
        return refreshDetail();
      }).then(loadShops).catch(function (error) { submit.disabled = false; handleError(error); });
    });
    return form;
  }

  // 주인 모드 — 광부 안내 · 광물·나무 추가
  function renderMineSettingsForm(shop, detail) {
    var kind = orderKind(shop);
    var mine = (detail && detail.mine) || shop.mine || {};
    var commentInput = noticeInput(kind.noticeExample, mine.comment || '', 500);
    var commentField = field(kind.worker + ' 안내 (선택)', commentInput, '방문자 화면에 안내 박스로 그대로 보입니다. 줄바꿈도 그대로 보여요. (500자까지)');
    commentField.classList.add('wide');
    var form = el('form', { class: 'form-grid compact mine-settings' }, [
      commentField,
      el('div', { class: 'wide form-actions' }, [
        el('button', { class: 'btn primary', type: 'submit', text: kind.worker + ' 안내 저장' })
      ])
    ]);
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var submit = event.target.querySelector('button[type=submit]');
      submit.disabled = true;
      shopAction(shop, 'mine_settings', { mine_comment: commentInput.value }, submit)
        .then(function () { submit.disabled = false; });
    });

    // 광물·나무는 이름만 정한다 — 무엇을 캐거나 베어 줄지만 등록하면 된다.
    var addName = textInput(kind.itemExample, '', 20);
    var addForm = el('form', { class: 'form-grid compact mine-ore-add' }, [
      field(kind.things + ' 이름', addName, kind.free
        ? '자주 받는 ' + kind.things + '을 넣어 두면 의뢰할 때 고를 수 있어요. 안 넣어도 의뢰는 받을 수 있습니다.'
        : kind.gather + ' ' + kind.things + ' 이름만 적으면 됩니다.'),
      el('div', { class: 'form-actions' }, [
        el('button', { class: 'btn', type: 'submit', text: '＋ ' + kind.things + ' 추가' })
      ])
    ]);
    addForm.addEventListener('submit', function (event) {
      event.preventDefault();
      var name = String(addName.value || '').trim();
      if (!name) { toast('추가할 ' + kind.things + ' 이름을 적어 주세요.', true); return; }
      var submit = event.target.querySelector('button[type=submit]');
      submit.disabled = true;
      shopAction(shop, 'mine_ore_add', { name: name }, submit)
        .then(function () { submit.disabled = false; });
    });
    return el('div', { class: 'mine-owner-forms' }, [form, addForm]);
  }

  // 방문자·주인 모두 보는 광부 화면 — 받는 광물·나무 · 채광 의뢰 · 들어온 의뢰
  function renderMinerBoard(shop, detail, owner) {
    var kind = orderKind(shop);
    var mine = detail.mine || {};
    var ores = mine.ores || [];
    var orders = mine.orders || [];
    var wrap = el('div', { class: 'shop-board miner-board' });

    // 💬 광부 안내 — 연한 회색으로 묻히지 않게 라벨 있는 박스로 크게 보여 준다.
    if (mine.comment) wrap.appendChild(noticeBox('💬 ' + kind.worker + ' 안내', mine.comment, 'mine-notice'));

    wrap.appendChild(el('div', { class: 'section-label', text: kind.icon + ' 받는 ' + kind.things }));
    wrap.appendChild(renderMineSummary(mine, kind));
    if (!ores.length && !kind.free) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '아직 받는 광물·나무가 없습니다.' + (owner ? ' 위에서 광물·나무를 추가해 보세요.' : ' 광부가 광물·나무를 열면 의뢰할 수 있어요.') }),
        owner ? null : el('p', { class: 'hint', text: '광부라면 오른쪽 위 🔓 주인 모드를 열어 광물·나무와 안내를 정할 수 있어요.' }),
        guideHelpButton('❓ 방법 보기')
      ]));
      return wrap;
    }
    var oreGrid = el('div', { class: 'mine-ores' });
    ores.forEach(function (ore) { oreGrid.appendChild(renderMineOreCard(shop, ore, owner)); });
    if (ores.length) wrap.appendChild(oreGrid);

    wrap.appendChild(el('div', { class: 'section-label', text: kind.icon + ' ' + kind.work + ' 의뢰 신청 · 🛒 바로 구매' }));
    if (shop.closed) {
      wrap.appendChild(el('p', { class: 'hint', text: '지금은 ' + kind.label + ' 상점이 휴점 중이라 새 ' + kind.work + ' 의뢰·바로 구매를 받지 않아요.' }));
    } else {
      wrap.appendChild(renderMineOrderForm(shop, mine));
    }

    var active = orders.filter(function (order) { return order.status === 'active'; });
    var buyActive = mine.orders && mine.orders.length
      ? mine.orders.filter(function (order) { return mineModeOf(order) === 'buy' && order.status === 'active'; }).length
      : 0;
    wrap.appendChild(el('div', {
      class: 'section-label',
      text: owner
        ? '들어온 ' + kind.work + ' 의뢰 · 바로 구매 (최근 60건)'
        : '진행 중인 의뢰 (' + active.length + '건)' + (buyActive ? ' · 그중 바로 구매 ' + buyActive + '건' : '')
    }));
    if (!orders.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '아직 ' + kind.work + ' 의뢰가 없습니다.' }),
        el('p', { class: 'hint', text: '닉네임과 ' + kind.things + ', 맡길 여명 개수를 적으면 바로 의뢰가 접수되고, 바로 구매는 수량만 적으면 됩니다.' })
      ]));
      return wrap;
    }
    var list = el('div', { class: 'mine-orders' });
    orders.forEach(function (order) { list.appendChild(renderMineOrderCard(shop, order, owner)); });
    wrap.appendChild(list);
    return wrap;
  }

  function openMineOreModal(shop, ore) {
    var kind = orderKind(shop);
    var nameInput, activeInput;
    openModal(kind.things + ' 수정 — ' + (ore.name || kind.thing), function (body) {
      nameInput = textInput(kind.itemExample, ore.name, 20);
      activeInput = el('input', { type: 'checkbox', class: 'mine-ore-check' });
      activeInput.checked = !!ore.active;
      body.appendChild(field(kind.things + ' 이름', nameInput));
      body.appendChild(field('받기 상태', el('label', { class: 'mine-ore-pick' }, [
        activeInput, el('span', { text: '이 ' + kind.things + ' 받기' })
      ]), '체크를 끄면 받기 중단됩니다.'));
    }, '저장', function (button) {
      var name = String(nameInput.value || '').trim();
      if (!name) { toast(kind.things + ' 이름을 적어 주세요.', true); return; }
      shopAction(shop, 'mine_ore_update', {
        ore_id: ore.id, name: name, active: activeInput.checked
      }, button).then(function () { closeModal(); });
    });
  }

  function openMineOrderCancelModal(shop, order) {
    var kind = orderKind(shop);
    var buy = mineModeOf(order) === 'buy';
    var what = buy
      ? (order.ore_name || kind.thing) + ' · ' + order.qty + '개 바로 구매(경매장 시가)'
      : (order.ore_name || kind.thing) + ' · 여명 ' + order.qty + '개 의뢰';
    openModal(buy ? '바로 구매 취소' : kind.work + ' 의뢰 취소', function (body) {
      body.appendChild(el('p', {
        class: 'slot-summary',
        text: (order.user_name || '-') + ' 님의 ' + what
          + '를 취소합니다. 신청할 때 정한 4자리 PIN을 입력해 주세요.'
      }));
      body.appendChild(field('취소용 PIN', pinInput('4자리 숫자', 4)));
    }, buy ? '구매 취소' : '의뢰 취소', function (button) {
      var pin = $('modal-body').querySelector('input[type=password]').value;
      button.disabled = true;
      post('/guild/api/mine/cancel', { id: order.id, pin: pin }).then(function (data) {
        closeModal();
        toast(data.message || (buy ? '바로 구매 신청을 취소했습니다.' : kind.work + ' 의뢰를 취소했습니다.'));
        return refreshDetail();
      }).then(loadShops).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  // ------------------------------------ 🕒 30분 칸 켜고 끄기 (주인 모드)
  var BLOCK_MINUTES = 30;
  var DAY_MINUTES = 24 * 60;

  // 켠 30분 칸(분)들을 연속 구간 [{start, end}] 으로 묶는다.
  // 960·990·1080·1110 → 16:00~17:00, 18:00~19:00 (17:00~18:00 은 비워 둠)
  function mergeBlockSpans(starts) {
    var spans = [];
    (starts || []).slice().sort(function (a, b) { return Number(a) - Number(b); }).forEach(function (value) {
      var begin = Number(value);
      if (isNaN(begin) || begin < 0 || begin >= DAY_MINUTES) return;
      var last = spans[spans.length - 1];
      if (last && last.end === begin) { last.end = begin + BLOCK_MINUTES; return; }
      if (last && last.start === begin) return;
      spans.push({ start: begin, end: begin + BLOCK_MINUTES });
    });
    return spans;
  }

  // 고른 날짜들에 이미 열려 있는 30분 칸 — {분: 'open' | 'closed'}
  function openCellMap(detail, dates) {
    var map = {};
    var wanted = dates || [];
    (detail.slots || []).forEach(function (slot) {
      if (wanted.indexOf(String(slot.date)) === -1) return;
      var end = minutesOf(slot.end);
      for (var begin = minutesOf(slot.start); begin < end; begin += BLOCK_MINUTES) {
        map[begin] = slot.closed ? 'closed' : 'open';
      }
    });
    return map;
  }

  var DAWN_END = 6 * 60;

  // 고른 30분 칸이 열 수 있는 모양인지 — 문제가 있으면 그 이유를, 없으면 '' 을 돌려준다.
  // (30분 한 칸은 한 시간을 못 채우고, 한 구간은 12시간까지만 열 수 있다.)
  function blockSelectionProblem(blocks) {
    var spans = mergeBlockSpans(blocks || []);
    if (!spans.length) return '먼저 30분 칸을 하나 이상 골라 주세요.';
    var short = spans.filter(function (span) { return span.end - span.start < 60; });
    if (short.length) {
      return short.map(function (span) { return fmtMinutes(span.start); }).join(', ')
        + ' 칸은 30분 한 칸이라 열 수 없어요. 옆 칸까지 함께 골라 주세요.';
    }
    if (spans.some(function (span) { return span.end - span.start > 12 * 60; })) {
      return '한 구간은 12시간까지 열 수 있어요. 칸을 나눠 주세요.';
    }
    return '';
  }

  // 날짜별로 고른 칸 묶음을 실제 요청 목록으로 바꾼다.
  // - 칸이 같은 날짜들은 한 번에(요청당 최대 14일), 칸이 다르면 칸 묶음마다 따로 부른다.
  // 예) { '2026-12-08': [960, 990], '2026-12-09': [1200, 1230] }
  //     → [{dates: ['2026-12-08'], blocks: ['16:00', '16:30']},
  //        {dates: ['2026-12-09'], blocks: ['20:00', '20:30']}]
  function planBlocksOpenCalls(blocksByDate, maxDays) {
    var limit = Number(maxDays) || 14;
    var picked = Object.keys(blocksByDate || {}).filter(function (day) {
      return (blocksByDate[day] || []).length > 0;
    }).sort();
    var order = [];
    var daysOf = {};
    picked.forEach(function (day) {
      var key = blocksByDate[day].slice().sort(function (a, b) { return Number(a) - Number(b); })
        .map(function (begin) { return fmtMinutes(begin); }).join(',');
      if (!daysOf[key]) { daysOf[key] = []; order.push(key); }
      daysOf[key].push(day);
    });
    var calls = [];
    order.forEach(function (key) {
      var days = daysOf[key];
      var blocks = key.split(',');
      for (var at = 0; at < days.length; at += limit) {
        calls.push({ dates: days.slice(at, at + limit), blocks: blocks.slice(), key: key });
      }
    });
    return calls;
  }

  // 주인 모드·주간 일괄 열기가 함께 쓰는 30분 칸 — 예약자 화면(.time-blocks/.time-block)과 같은 모양.
  function renderBlockPicker(config) {
    var blocks = config.blocks;
    var detail = config.detail;
    var datesOf = config.dates || function () { return []; };
    var onChange = typeof config.onChange === 'function' ? config.onChange : null;
    var cells = [];
    var lockMap = {};
    var dawnTouched = false;
    var summary = el('p', { class: 'block-picker-summary' });
    var warn = el('p', { class: 'block-picker-warn hidden' });
    var mainGrid = el('div', { class: 'time-blocks picker-blocks', role: 'group', 'aria-label': '30분 단위 시간 칸' });
    var dawnGrid = el('div', { class: 'time-blocks picker-blocks dawn-blocks hidden', role: 'group', 'aria-label': '새벽 30분 단위 시간 칸' });
    var dawnToggle = el('button', {
      class: 'btn ghost small dawn-toggle', type: 'button', 'aria-expanded': 'false',
      text: '🌙 새벽 00:00~06:00 펼치기 (12칸)'
    });
    dawnToggle.addEventListener('click', function () {
      setDawn(dawnGrid.classList.contains('hidden'));
    });

    // 새벽 칸은 기본으로 접어 두고, 이미 새벽에 연 시간이 있으면 펼쳐서 보여 준다.
    function setDawn(open) {
      dawnTouched = true;
      dawnGrid.classList.toggle('hidden', !open);
      dawnToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      dawnToggle.textContent = open
        ? '🌙 새벽 00:00~06:00 접기'
        : '🌙 새벽 00:00~06:00 펼치기 (12칸)';
    }

    function makeCell(begin) {
      var meta = el('span', { class: 'time-block-meta' });
      var cell = el('button', {
        class: 'time-block' + (begin % 60 ? ' half' : ''), type: 'button',
        'aria-pressed': 'false', 'aria-label': fmtMinutes(begin)
      }, [
        el('span', { class: 'time-block-time', text: fmtMinutes(begin) }),
        meta
      ]);
      cell.addEventListener('click', function () { toggleCell(begin); });
      cells.push({ begin: begin, node: cell, meta: meta });
      return cell;
    }

    for (var begin = 0; begin < DAY_MINUTES; begin += BLOCK_MINUTES) {
      (begin < DAWN_END ? dawnGrid : mainGrid).appendChild(makeCell(begin));
    }

    function toggleCell(begin) {
      if (lockMap[begin] === 'open') return;
      var at = blocks.indexOf(begin);
      if (at === -1) blocks.push(begin); else blocks.splice(at, 1);
      paint();
    }

    function problem() {
      return blockSelectionProblem(blocks);
    }

    function drawSummary() {
      var spans = mergeBlockSpans(blocks);
      if (!spans.length) {
        summary.textContent = '아직 고른 칸이 없어요. 16:00 과 16:30 을 이어서 고르면 16:00~17:00 한 시간이 열립니다.';
        warn.classList.add('hidden');
        return;
      }
      var text = spans.map(function (span) {
        return fmtMinutes(span.start) + '~' + fmtMinutes(span.end);
      }).join(' · ');
      var minutes = spans.reduce(function (sum, span) { return sum + (span.end - span.start); }, 0);
      summary.textContent = '선택한 시간: ' + text + ' · 총 ' + durationLabel(minutes)
        + ' (' + blocks.length + '칸 · ' + spans.length + '구간)';
      var problemText = problem();
      if (problemText) {
        warn.textContent = '⚠️ ' + problemText;
        warn.classList.remove('hidden');
      } else {
        warn.classList.add('hidden');
      }
    }

    function paint() {
      lockMap = openCellMap(detail, datesOf());
      for (var i = blocks.length - 1; i >= 0; i -= 1) {
        if (lockMap[blocks[i]] === 'open') blocks.splice(i, 1);
      }
      cells.forEach(function (cell) {
        var locked = lockMap[cell.begin];
        var on = blocks.indexOf(cell.begin) !== -1 && locked !== 'open';
        var cls = 'time-block' + (cell.begin % 60 ? ' half' : '');
        var label;
        if (locked === 'open') { cls += ' opened'; label = '열림'; }
        else if (locked === 'closed') { cls += ' was-closed' + (on ? ' selected' : ''); label = on ? '다시 열기' : '마감'; }
        else if (on) { cls += ' selected'; label = '선택됨'; }
        else { cls += ' free'; label = '눌러 열기'; }
        cell.node.className = cls;
        cell.node.setAttribute('aria-pressed', on ? 'true' : 'false');
        cell.node.disabled = locked === 'open';
        cell.meta.textContent = label;
        cell.node.title = fmtMinutes(cell.begin) + '~' + fmtMinutes(cell.begin + BLOCK_MINUTES)
          + (locked === 'open' ? ' · 이미 열린 시간'
            : locked === 'closed' ? ' · 전에 마감한 시간 (다시 열 수 있어요)'
              : (on ? ' · 고른 칸' : ' · 눌러서 열 시간으로 고르기'));
      });
      if (!dawnTouched) {
        var dawnUsed = false;
        cells.forEach(function (cell) {
          if (cell.begin < DAWN_END && (lockMap[cell.begin] === 'open' || blocks.indexOf(cell.begin) !== -1)) dawnUsed = true;
        });
        setDawn(dawnUsed);
      }
      drawSummary();
      if (onChange) onChange();
    }

    function pickRange(fromHour, toHour) {
      // 지름길 버튼 — 그 시간대 칸만 새로 고른다 (이미 열린 칸은 그대로 둠).
      blocks.length = 0;
      var map = openCellMap(detail, datesOf());
      for (var start = fromHour * 60; start < toHour * 60; start += BLOCK_MINUTES) {
        if (map[start] !== 'open') blocks.push(start);
      }
      paint();
    }

    var tools = el('div', { class: 'block-picker-tools' }, [
      el('button', { class: 'btn ghost small', type: 'button', text: '18~20시', onclick: function () { pickRange(18, 20); } }),
      el('button', { class: 'btn ghost small', type: 'button', text: '20~22시', onclick: function () { pickRange(20, 22); } }),
      el('button', { class: 'btn ghost small', type: 'button', text: '21~24시', onclick: function () { pickRange(21, 24); } }),
      el('button', { class: 'btn ghost small', type: 'button', text: '초기화', onclick: function () { blocks.length = 0; paint(); } })
    ]);

    var node = el('div', { class: 'block-picker' }, [
      el('div', { class: 'block-picker-head' }, [
        el('span', { class: 'block-picker-title', text: '🕒 30분 칸을 눌러 열 시간 고르기' }),
        tools
      ]),
      mainGrid,
      dawnToggle,
      dawnGrid,
      summary,
      warn
    ]);

    paint();

    return {
      node: node,
      paint: paint,
      problem: problem,
      syncLocks: paint,
      setBlocks: function (next) {
        // 날짜 탭을 바꿀 때 그 날짜가 고른 칸 배열로 간다(배열 자체가 보관된 선택이라 비우지 않는다).
        blocks = next || [];
        paint();
      },
      count: function () { return blocks.length; },
      times: function () {
        return blocks.slice().sort(function (a, b) { return a - b; }).map(fmtMinutes);
      }
    };
  }

  // ---------------------------------------------------- 📅 주간 스케줄 한 번에 열기
  var MON_DAYS = ['월', '화', '수', '목', '금', '토', '일'];

  function isoDate(day) {
    return day.getFullYear() + '-' + pad(day.getMonth() + 1) + '-' + pad(day.getDate());
  }

  function mondayOf(base) {
    var day = new Date(base.getFullYear(), base.getMonth(), base.getDate());
    day.setDate(day.getDate() - ((day.getDay() + 6) % 7));
    return day;
  }

  function weekOf(offset) {
    var monday = mondayOf(new Date());
    var days = [];
    for (var i = 0; i < 7; i += 1) {
      days.push(new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + offset * 7 + i));
    }
    return days;
  }

  function shortRange(days) {
    var first = days[0];
    var last = days[6];
    return (first.getMonth() + 1) + '/' + pad(first.getDate()) + '(' + MON_DAYS[0] + ') ~ '
      + (last.getMonth() + 1) + '/' + pad(last.getDate()) + '(' + MON_DAYS[6] + ')';
  }

  function plannerFor(shop) {
    if (!state.week || state.week.shopId !== Number(shop.id)) {
      state.week = { shopId: Number(shop.id), offset: 0, selected: [], blocks: [], note: '' };
    }
    if (!state.week.blocks) state.week.blocks = [];
    return state.week;
  }

  // 주인 도구의 날짜 하나 시간 열기 — 고른 날짜·날짜별 칸·메모를 다시 그려도 유지한다.
  // 칸은 날짜별로 따로 보관한다 — 날짜 탭을 옮겨도 먼저 고른 날의 칸이 사라지지 않는다.
  function draftFor(shop) {
    if (!state.draft || state.draft.shopId !== Number(shop.id)) {
      state.draft = { shopId: Number(shop.id), date: todayStr(), blocksByDate: {}, note: '' };
    }
    if (!state.draft.blocksByDate) state.draft.blocksByDate = {};
    if (!state.draft.date || state.draft.date < todayStr()) state.draft.date = todayStr();
    // 지난 날짜에 골라 둔 칸은 버린다(그 날은 이미 지나 열 수 없다).
    Object.keys(state.draft.blocksByDate).forEach(function (day) {
      if (day < todayStr()) delete state.draft.blocksByDate[day];
    });
    return state.draft;
  }

  function draftBlocks(draft, day) {
    if (!draft.blocksByDate) draft.blocksByDate = {};
    if (!draft.blocksByDate[day]) draft.blocksByDate[day] = [];
    return draft.blocksByDate[day];
  }

  function openSlotsIn(detail, days) {
    var from = isoDate(days[0]);
    var to = isoDate(days[6]);
    return (detail.slots || []).filter(function (slot) {
      return !slot.closed && slot.date >= from && slot.date <= to;
    });
  }

  function renderWeekPlanner(shop, detail) {
    var planner = plannerFor(shop);
    var today = todayStr();
    var days = weekOf(planner.offset);
    var dates = days.map(isoDate);
    var weekSlots = openSlotsIn(detail, days);
    planner.selected = planner.selected.filter(function (date) {
      return dates.indexOf(date) !== -1 && date >= today;
    });

    var card = el('div', { class: 'card week-planner' }, [
      el('div', { class: 'week-head' }, [
        el('h3', { text: '📅 주간 스케줄 한 번에 열기' }),
        el('p', { class: 'week-hint', text: '요일을 고르고 30분 칸을 눌러 켜면 그 요일들에 같은 시간표가 한 번에 열립니다. 이미 겹치는 칸은 건너뛰고 알려 드려요.' })
      ])
    ]);

    var toggle = el('div', { class: 'week-toggle' });
    [[0, '이번 주'], [1, '다음 주']].forEach(function (pair) {
      var on = planner.offset === pair[0];
      toggle.appendChild(el('button', {
        type: 'button',
        class: 'week-toggle-btn' + (on ? ' active' : ''),
        'aria-pressed': on ? 'true' : 'false',
        text: pair[1],
        onclick: function () {
          if (planner.offset === pair[0]) return;
          planner.offset = pair[0];
          planner.selected = [];
          renderShopDetail();
        }
      }));
    });
    card.appendChild(toggle);
    card.appendChild(el('p', { class: 'week-range', text: shortRange(days) }));

    var chips = el('div', { class: 'week-days' });
    days.forEach(function (day, index) {
      var date = isoDate(day);
      var past = date < today;
      var on = planner.selected.indexOf(date) !== -1;
      var filled = weekSlots.filter(function (slot) { return slot.date === date; }).length;
      chips.appendChild(el('button', {
        type: 'button',
        class: 'day-chip' + (on ? ' active' : '') + (past ? ' past' : ''),
        disabled: past ? 'disabled' : null,
        title: dateLabel(date) + (past ? ' · 지난 날' : (filled ? ' · 이미 연 시간대 ' + filled + '개' : '')),
        'aria-pressed': on ? 'true' : 'false',
        onclick: function (event) {
          if (past) return;
          var at = planner.selected.indexOf(date);
          var node = event.currentTarget;
          if (at === -1) {
            planner.selected.push(date);
            node.classList.add('active');
            node.setAttribute('aria-pressed', 'true');
          } else {
            planner.selected.splice(at, 1);
            node.classList.remove('active');
            node.setAttribute('aria-pressed', 'false');
          }
          onDaysChanged();
        }
      }, [
        el('span', { class: 'day-name', text: MON_DAYS[index] }),
        el('span', { class: 'day-num', text: String(day.getDate()) }),
        filled ? el('span', { class: 'day-mark', title: '이미 연 시간대 있음' }) : null
      ]));
    });
    card.appendChild(chips);

    var summary = el('p', { class: 'week-summary' });
    card.appendChild(summary);
    function syncSummary() {
      if (!planner.selected.length) {
        summary.textContent = '요일을 눌러 열 날짜를 골라 주세요. 지난 날은 고를 수 없습니다.';
        return;
      }
      var picked = planner.selected.slice().sort().map(function (date) { return dateLabel(date); });
      summary.textContent = picked.length + '일 선택: ' + picked.join(', ');
    }
    syncSummary();

    var picker = renderBlockPicker({
      detail: detail,
      blocks: planner.blocks,
      dates: function () { return planner.selected.slice(); }
    });
    function onDaysChanged() {
      syncSummary();
      picker.syncLocks();
    }
    card.appendChild(el('div', { class: 'week-picker' }, [picker.node]));

    var form = el('form', { class: 'form-grid compact week-form' });
    var noteInput = textInput('선택 · 예: 주간 강화 제작', '', 200);
    noteInput.value = planner.note;
    noteInput.addEventListener('input', function () { planner.note = noteInput.value; });
    var noteField = field('메모 (선택)', noteInput);
    noteField.className = 'field wide';
    form.appendChild(noteField);
    form.appendChild(el('div', { class: 'wide' }, [
      el('button', { class: 'btn primary wide week-open-btn', type: 'submit', text: '🗓️ 선택한 요일·칸 한 번에 열기' })
    ]));
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      if (!planner.selected.length) {
        toast('먼저 열 요일을 골라 주세요.', true);
        return;
      }
      var problem = picker.problem();
      if (problem) { toast(problem, true); return; }
      planner.note = noteInput.value;
      shopAction(shop, 'slot_blocks_open', {
        dates: planner.selected.slice().sort(),
        blocks: picker.times(),
        note: noteInput.value
      }, form.querySelector('button[type=submit]'));
    });
    card.appendChild(form);

    var thisWeek = openSlotsIn(detail, weekOf(0));
    card.appendChild(el('div', { class: 'week-copy-block' }, [
      el('button', {
        class: 'btn ghost wide week-copy',
        type: 'button',
        text: '📋 이번 주 시간표 → 다음 주로 복사',
        disabled: thisWeek.length ? null : 'disabled',
        onclick: function (event) { shopAction(shop, 'slot_copy_week', {}, event.currentTarget); }
      }),
      el('p', { class: 'week-hint', text: thisWeek.length
        ? '이번 주에 열린 시간대 ' + thisWeek.length + '개를 같은 요일·시간으로 다음 주에 한 번에 엽니다.'
        : '이번 주에 열린 시간대가 없어 복사할 수 없습니다.' })
    ]));

    return card;
  }

  // ------------------------------------------- 📅 날짜 탭 + 30분 블록 시간표
  function craftDays(detail, owner) {
    var today = todayStr();
    var seen = {};
    var days = [];
    (detail.slots || []).forEach(function (slot) {
      var day = String(slot.date || '');
      if (!day || seen[day]) return;
      // 방문자에게는 오늘 이후 · 열린 시간대가 있는 날짜만.
      if (!owner && (day < today || slot.closed)) return;
      // 주인에게도 지난 날짜는 남은 예약이 있을 때만 보여 준다.
      if (owner && day < today && !Number(slot.active_count)) return;
      seen[day] = true;
      days.push(day);
    });
    days.sort();
    return days;
  }

  function ensureCraftDate(detail, owner) {
    var days = craftDays(detail, owner);
    if (!days.length) return '';
    if (state.craft.date && days.indexOf(state.craft.date) !== -1) return state.craft.date;
    var today = todayStr();
    var upcoming = days.filter(function (day) { return day >= today; });
    var pick = upcoming.length ? upcoming[0] : days[days.length - 1];
    state.craft.date = pick;
    return pick;
  }

  function renderCraftBoard(shop, detail, owner) {
    var wrap = el('div', { class: 'shop-board' });
    wrap.appendChild(el('div', { class: 'section-label', text: owner ? '제작 시간 · 예약 현황' : '제작 시간' }));
    var slots = detail.slots || [];
    if (!slots.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '아직 열린 제작 시간이 없습니다.' + (owner ? ' 위에서 시간을 열어 보세요.' : ' 주인이 시간을 열면 예약할 수 있어요.') }),
        owner ? null : el('p', { class: 'hint', text: '상점을 운영하는 분이라면 오른쪽 위 🔓 주인 모드를 열어 시간을 등록할 수 있어요.' }),
        guideHelpButton('❓ 방법 보기')
      ]));
      return wrap;
    }
    var days = craftDays(detail, owner);
    if (!days.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '예약할 수 있는 날짜가 아직 없습니다. 주인이 시간을 열면 날짜 탭이 생겨요.' }),
        guideHelpButton('❓ 방법 보기')
      ]));
      return wrap;
    }

    var selectedDay = ensureCraftDate(detail, owner);
    var tabs = el('div', { class: 'date-tabs', role: 'tablist', 'aria-label': '예약 날짜 선택' });
    days.forEach(function (day) {
      var daySlots = slots.filter(function (slot) { return String(slot.date) === day; });
      var openCount = daySlots.filter(function (slot) { return !slot.closed; }).length;
      var reservedCount = daySlots.reduce(function (sum, slot) {
        return sum + (slot.reservations || []).length;
      }, 0);
      var meta = !openCount ? '마감' : (reservedCount ? '예약 ' + reservedCount + '건' : '예약 가능');
      tabs.appendChild(el('button', {
        class: 'date-tab' + (day === selectedDay ? ' active' : ''),
        type: 'button',
        role: 'tab',
        'aria-selected': day === selectedDay ? 'true' : 'false',
        onclick: function () {
          if (state.craft.date === day) return;
          state.craft.date = day;
          state.craft.sel = null;
          renderShopDetail();
        }
      }, [
        el('span', { class: 'date-tab-label', text: chipDate(day) }),
        el('span', { class: 'date-tab-meta', text: meta })
      ]));
    });
    wrap.appendChild(tabs);

    var shown = slots.filter(function (slot) { return String(slot.date) === selectedDay; });
    shown.sort(function (a, b) {
      if (String(a.start) !== String(b.start)) return String(a.start) < String(b.start) ? -1 : 1;
      return Number(a.id) - Number(b.id);
    });
    shown.forEach(function (slot) { wrap.appendChild(renderSlotCard(shop, slot, owner)); });
    var hasFree = shown.some(function (slot) {
      return (slot.blocks || []).some(function (block) { return block.state === 'free'; });
    });
    if (!hasFree) {
      wrap.appendChild(el('p', { class: 'hint', text: '이 날짜에는 지금 예약할 수 있는 칸이 없어요. 위에서 다른 날짜 탭을 눌러 보세요.' }));
    }
    return wrap;
  }

  function renderSlotCard(shop, slot, owner) {
    var tools = [];
    if (owner && !slot.closed) {
      tools.push(el('button', {
        class: 'btn ghost small', type: 'button', text: '시간 닫기',
        onclick: function (event) { shopAction(shop, 'slot_close', { slot_id: slot.id }, event.currentTarget); }
      }));
    }
    if (owner && slot.closed && String(slot.date) >= todayStr()) {
      tools.push(el('button', {
        class: 'btn success small', type: 'button', text: '↩️ 다시 열기',
        title: '실수로 닫았다면 다시 열 수 있습니다.',
        onclick: function (event) { shopAction(shop, 'slot_reopen', { slot_id: slot.id }, event.currentTarget); }
      }));
    }
    var card = el('div', { class: 'slot' + (slot.closed ? ' closed' : '') }, [
      el('div', { class: 'slot-head' }, [
        el('div', {}, [
          el('div', { class: 'slot-date', text: dateLabel(slot.date) }),
          el('div', { class: 'slot-when', text: slot.start + ' ~ ' + slot.end + (slot.closed ? ' · 마감' : '') })
        ]),
        tools.length ? el('div', { class: 'slot-tools' }, tools) : null
      ])
    ]);
    if (slot.comment) card.appendChild(el('p', { class: 'slot-comment', text: slot.comment }));

    var blocks = slot.blocks || [];
    if (blocks.length && !slot.closed) {
      card.appendChild(el('p', { class: 'hint block-hint', text: '30분 단위로 칸을 눌러 예약하세요. 1시간은 2칸, 2시간은 4칸을 이어서 누르면 됩니다.' }));
      var grid = el('div', { class: 'time-blocks', role: 'group', 'aria-label': '30분 단위 예약 칸' });
      blocks.forEach(function (block) { grid.appendChild(renderTimeBlock(slot, block)); });
      card.appendChild(grid);
      if (selectionForSlot(slot)) card.appendChild(renderCraftSelection(shop, slot));
    }

    if ((slot.reservations || []).length) {
      card.appendChild(el('div', { class: 'section-label', text: '예약된 시간' }));
      slot.reservations.forEach(function (reservation) {
        card.appendChild(renderReservationLine(shop, reservation, owner));
      });
    }
    return card;
  }

  function selectionForSlot(slot) {
    var sel = state.craft.sel;
    if (!sel || Number(sel.slotId) !== Number(slot.id)) return null;
    return sel;
  }

  function isBlockSelected(slot, block) {
    var sel = selectionForSlot(slot);
    if (!sel) return false;
    var begin = minutesOf(block.start);
    var finish = begin + (Number(block.minutes) || 30);
    return begin >= sel.start && finish <= sel.end;
  }

  function renderTimeBlock(slot, block) {
    var selected = isBlockSelected(slot, block);
    var stateName = block.state || 'free';
    var meta = stateName === 'reserved' ? '예약완료'
      : stateName === 'past' ? '지난 시간'
        : stateName === 'closed' ? '마감'
          : (selected ? '선택됨' : '예약 가능');
    var node = el('button', {
      class: 'time-block ' + stateName + (selected ? ' selected' : ''),
      type: 'button',
      'aria-pressed': selected ? 'true' : 'false',
      'aria-disabled': (stateName === 'free') ? null : 'true',
      title: stateName === 'reserved' && block.user_name
        ? (block.user_name + '님 예약')
        : (block.start + '~' + block.end + ' · ' + meta)
    }, [
      el('span', { class: 'time-block-time', text: block.start }),
      el('span', { class: 'time-block-meta', text: meta })
    ]);
    node.addEventListener('click', function () { onBlockClick(slot, block); });
    return node;
  }

  function onBlockClick(slot, block) {
    if (block.state === 'reserved') {
      toast('이미 예약된 시간이에요. 예약 가능한 다른 칸을 골라 주세요.', true);
      return;
    }
    if (block.state === 'past' || block.state === 'closed') return;
    var begin = minutesOf(block.start);
    var finish = begin + (Number(block.minutes) || 30);
    var sel = selectionForSlot(slot);
    // 다른 시간대를 누르면 그 시간대에서 새로 선택한다.
    if (!sel) {
      state.craft.sel = { slotId: Number(slot.id), start: begin, end: finish };
      renderShopDetail();
      return;
    }
    var maxMinutes = Number(slot.max_minutes) || 120;
    if (begin >= sel.start && finish <= sel.end) {
      // 이미 선택된 칸을 누르면 그 칸만 남긴다 (범위 줄이기).
      state.craft.sel = { slotId: sel.slotId, start: begin, end: finish };
    } else if (begin === sel.end || finish === sel.start) {
      // 옆 칸을 누르면 이어서 확장.
      var nextStart = Math.min(sel.start, begin);
      var nextEnd = Math.max(sel.end, finish);
      if (nextEnd - nextStart > maxMinutes) {
        toast('한 번에 최대 ' + durationLabel(maxMinutes) + '까지 예약할 수 있어요.', true);
        return;
      }
      state.craft.sel = { slotId: sel.slotId, start: nextStart, end: nextEnd };
    } else {
      // 띄엄띄엄 누르면 연속된 범위로 맞추기 위해 새로 선택한다.
      state.craft.sel = { slotId: Number(slot.id), start: begin, end: finish };
      toast('연속된 시간만 예약할 수 있어서 ' + fmtMinutes(begin) + '부터 새로 선택했어요.');
    }
    renderShopDetail();
  }

  function renderCraftSelection(shop, slot) {
    var sel = state.craft.sel;
    var minutes = sel.end - sel.start;
    var panel = el('div', { class: 'block-summary' });
    panel.appendChild(el('div', { class: 'block-summary-head' }, [
      el('b', { class: 'block-summary-when', text: '선택한 시간: ' + fmtMinutes(sel.start) + ' ~ ' + fmtMinutes(sel.end) }),
      el('span', { class: 'block-summary-dur', text: '총 ' + durationLabel(minutes) })
    ]));
    var fields = el('div', { class: 'block-summary-fields' }, [
      field('예약자 닉네임', textInput('게임/디스코드 닉네임', '', 20), '예약 내역에 이 닉네임으로 표시됩니다.'),
      field('메모', textInput('예: 3강 무기 제작 (선택)', '', 200)),
      field('취소용 PIN (4자리)', pinInput('4자리 숫자', 4), '예약을 취소할 때 씁니다. 기억해 주세요.')
    ]);
    panel.appendChild(fields);
    // 🔔 예약자 디스코드 연결(선택) — 고르면 예약 5분 전에 봇이 DM 으로 알려 준다.
    var nicknameInput = fields.querySelector('input[type=text]');
    var pickedMember = null;
    var reserverPicker = discordPicker(null, {
      searchLabel: '🔔 디스코드로 5분 전 알림 받기 (선택) — 닉네임 검색',
      selectLabel: '길드원 선택',
      emptyLabel: '— 알림 받지 않음 —',
      hint: '고르면 예약 5분 전에 쨈미나이 봇이 디스코드 DM 으로 알려 드려요. (닉네임이 디스코드 이름과 같으면 골라지 않아도 찾아 드립니다)',
      onPick: function (member) {
        pickedMember = member || null;
        if (!member || !nicknameInput) return;
        if (!String(nicknameInput.value || '').trim()) nicknameInput.value = shortMemberName(member);
      }
    });
    panel.appendChild(reserverPicker.node);
    // 길드원 목록이 아직 안 왔으면 받아서 채운다(예약 폼을 바로 열어도 고를 수 있게).
    if (!(state.members && state.members.length)) {
      loadMembers().then(function () { reserverPicker.refresh(); });
    }
    var submit = el('button', { class: 'btn primary', type: 'button', text: '예약하기' });
    submit.addEventListener('click', function () {
      var inputs = fields.querySelectorAll('input[type=text]');
      var payload = {
        shop_id: shop.id,
        slot_id: slot.id,
        start: fmtMinutes(sel.start),
        end: fmtMinutes(sel.end),
        minutes: minutes,
        user_name: String(inputs[0].value || '').trim() || shortMemberName(pickedMember),
        memo: inputs[1].value,
        cancel_pin: fields.querySelector('input[type=password]').value,
        reserver_discord_id: reserverPicker.value(),
        reserver_discord_name: reserverPicker.name()
      };
      submit.disabled = true;
      post('/guild/api/reserve', payload).then(function (data) {
        state.craft.sel = null;
        toast(data.message || '예약이 완료되었습니다.');
        return refreshDetail();
      }).then(loadShops).catch(function (error) { submit.disabled = false; handleError(error); });
    });
    panel.appendChild(el('div', { class: 'actions' }, [
      submit,
      el('button', {
        class: 'btn ghost', type: 'button', text: '선택 취소',
        onclick: function () { state.craft.sel = null; renderShopDetail(); }
      })
    ]));
    return panel;
  }

  function renderReservationLine(shop, reservation, owner) {
    var label = reservation.start + '~' + reservation.end + ' · ' + reservation.user_name
      + (reservation.reserver_linked ? ' · 🔔 DM' : '')
      + ' (' + (reservation.duration || durationLabel(reservationMinutes(reservation))) + ')';
    var actions = el('div', { class: 'actions' });
    if (reservation.status === 'active') {
      actions.appendChild(el('button', {
        class: 'btn ghost small', type: 'button', text: '취소',
        onclick: function () { openCancelModal(shop, reservation); }
      }));
      if (owner) {
        actions.appendChild(el('button', {
          class: 'btn success small', type: 'button', text: '완료',
          onclick: function (event) { shopAction(shop, 'reservation_done', { reservation_id: reservation.id }, event.currentTarget); }
        }));
      }
    } else {
      actions.appendChild(el('span', { class: 'status ' + (reservation.status === 'done' ? 'done' : 'canceled'), text: reservation.status === 'done' ? '완료' : '취소됨' }));
    }
    return el('div', { class: 'res-line' }, [
      el('div', {}, [
        el('div', { class: 'who', text: label }),
        reservation.memo ? el('div', { class: 'memo', text: reservation.memo }) : null
      ]),
      actions
    ]);
  }

  // ------------------------------------------------------------- 🛒 장바구니 (물품 상점)
  // 담은 품목은 state.cart 에 이 상점 기준으로만 남긴다 — 다른 상점으로 가면 비운다.
  function cartOf(shop) {
    var id = Number(shop && shop.id);
    if (!state.cart || state.cart.shopId !== id) state.cart = { shopId: id, items: [] };
    return state.cart;
  }

  function cartReset() {
    state.cart = { shopId: null, items: [] };
  }

  function cartStockOf(detail, itemId) {
    var items = (detail && detail.items) || [];
    for (var i = 0; i < items.length; i += 1) {
      if (Number(items[i].id) === Number(itemId)) return items[i];
    }
    return null;
  }

  function cartQtyOf(cart, itemId) {
    var lines = (cart && cart.items) || [];
    for (var i = 0; i < lines.length; i += 1) {
      if (Number(lines[i].itemId) === Number(itemId)) return Number(lines[i].qty) || 0;
    }
    return 0;
  }

  // 지금 재고에 맞춰 장바구니를 다듬는다 — 재고가 줄었으면 초과분을 깎고, 품절·삭제된 물품은 뺀다.
  function pruneCart(detail) {
    var cart = cartOf(detail && detail.shop);
    var kept = [];
    (cart.items || []).forEach(function (line) {
      var item = cartStockOf(detail, line.itemId);
      if (!item || !item.active || Number(item.stock) <= 0) return;
      var ceiling = Math.max(1, Math.min(CART_MAX_QTY, Number(item.stock) || 0));
      var qty = Math.min(Math.max(1, Number(line.qty) || 1), ceiling);
      kept.push({ itemId: Number(item.id), qty: qty });
    });
    cart.items = kept;
    return cart;
  }

  // 상세의 물품 정보와 장바구니를 짝지어 [{item, qty}] 로 돌려준다(품절·삭제된 물품은 빠짐).
  function cartLines(detail) {
    var cart = pruneCart(detail);
    var lines = [];
    (cart.items || []).forEach(function (line) {
      var item = cartStockOf(detail, line.itemId);
      if (item) lines.push({ item: item, qty: Number(line.qty) || 0 });
    });
    return lines;
  }

  function addToCart(detail, item) {
    if (!item || !item.active || Number(item.stock) <= 0) return null;
    var cart = pruneCart(detail);
    // 이미 담은 물품이 아니면 종류 수 상한을 넘지 않는지 본다.
    if (cartQtyOf(cart, item.id) === 0 && (cart.items || []).length >= CART_MAX_ITEMS) return null;
    var ceiling = Math.max(1, Math.min(CART_MAX_QTY, Number(item.stock) || 0));
    var qty = Math.min(cartQtyOf(cart, item.id) + 1, ceiling);
    setCartQty(cart, item.id, qty, item);
    return cart;
  }

  function setCartQty(cart, itemId, qty, item) {
    var ceiling = item ? Math.max(1, Math.min(CART_MAX_QTY, Number(item.stock) || 0)) : CART_MAX_QTY;
    var next = Math.min(Math.max(0, Number(qty) || 0), ceiling);
    var lines = [];
    var found = false;
    (cart.items || []).forEach(function (line) {
      if (Number(line.itemId) !== Number(itemId)) { lines.push(line); return; }
      found = true;
      if (next > 0) lines.push({ itemId: Number(itemId), qty: next });
    });
    if (!found && next > 0) lines.push({ itemId: Number(itemId), qty: next });
    cart.items = lines;
    return cart;
  }

  function removeFromCart(cart, itemId) {
    cart.items = (cart.items || []).filter(function (line) {
      return Number(line.itemId) !== Number(itemId);
    });
    return cart;
  }

  function cartSummaryText(lines) {
    return (lines || []).map(function (line) {
      return line.item.name + ' × ' + line.qty + '개';
    }).join(' · ');
  }

  function renderCartPanel(shop, detail) {
    var lines = cartLines(detail);
    if (!lines.length) return null;
    var total = lines.reduce(function (sum, line) { return sum + line.qty; }, 0);
    var panel = el('div', { class: 'cart-panel' });
    panel.appendChild(el('div', { class: 'cart-head' }, [
      el('b', { class: 'cart-title', text: '🛒 장바구니' }),
      el('span', { class: 'cart-count', text: '물품 ' + lines.length + '종 · 모두 ' + total + '개' })
    ]));
    var list = el('div', { class: 'cart-lines' });
    lines.forEach(function (line) {
      var item = line.item;
      var qty = line.qty;
      var ceiling = Math.max(1, Math.min(CART_MAX_QTY, Number(item.stock) || 0));
      var sub = '남은 수량 ' + item.stock + '개';
      if (item.price) sub = item.price + ' · ' + sub;
      list.appendChild(el('div', { class: 'cart-line' }, [
        el('div', { class: 'cart-name' }, [
          el('span', { class: 'cart-item-name', text: item.name }),
          el('span', { class: 'cart-item-sub', text: sub })
        ]),
        el('div', { class: 'cart-qty' }, [
          el('button', {
            class: 'btn qty-btn', type: 'button', text: '-',
            'aria-label': item.name + ' 수량 줄이기',
            disabled: qty <= 1,
            onclick: function () {
              var cart = cartOf(shop);
              setCartQty(cart, item.id, qty - 1, item);
              renderShopDetail();
            }
          }),
          el('span', { class: 'cart-qty-num', text: String(qty) }),
          el('button', {
            class: 'btn qty-btn', type: 'button', text: '+',
            'aria-label': item.name + ' 수량 늘리기',
            disabled: qty >= ceiling,
            onclick: function () {
              var cart = cartOf(shop);
              setCartQty(cart, item.id, qty + 1, item);
              renderShopDetail();
            }
          })
        ]),
        el('button', {
          class: 'btn ghost small cart-remove', type: 'button', text: '✕',
          'aria-label': item.name + ' 빼기',
          onclick: function () {
            removeFromCart(cartOf(shop), item.id);
            renderShopDetail();
          }
        })
      ]));
    });
    panel.appendChild(list);
    panel.appendChild(el('div', { class: 'cart-actions' }, [
      el('button', {
        class: 'btn ghost small', type: 'button', text: '비우기',
        onclick: function () { cartReset(); renderShopDetail(); toast('장바구니를 비웠습니다.'); }
      }),
      el('button', {
        class: 'btn primary cart-submit', type: 'button',
        text: '🛒 ' + total + '개 한꺼번에 예약하기',
        onclick: function () { openCartReserveModal(shop, detail); }
      })
    ]));
    return panel;
  }

  // 🛒 한꺼번에 예약 — 모달 하나에서 닉네임·메모·PIN 을 한 번만 받는다.
  function openCartReserveModal(shop, detail) {
    var lines = cartLines(detail);
    if (!lines.length) {
      toast('장바구니가 비어 있습니다. 담을 물품을 골라 주세요.', true);
      renderShopDetail();
      return;
    }
    var total = lines.reduce(function (sum, line) { return sum + line.qty; }, 0);
    openModal('🛒 한꺼번에 예약 — ' + shop.name, function (body) {
      var summary = el('div', { class: 'cart-summary' });
      summary.appendChild(el('div', { class: 'cart-summary-head', text: '물품 ' + lines.length + '종 · 모두 ' + total + '개' }));
      var list = el('ul', { class: 'cart-summary-list' });
      lines.forEach(function (line) {
        var price = line.item.price ? ' (' + line.item.price + ')' : '';
        list.appendChild(el('li', { text: line.item.name + ' × ' + line.qty + '개' + price }));
      });
      summary.appendChild(list);
      body.appendChild(summary);
      body.appendChild(field('예약자 닉네임', textInput('게임/디스코드 닉네임', '', 20), '예약 내역에 이 닉네임으로 표시됩니다.'));
      body.appendChild(field('메모', textInput('예: 내일 저녁에 받을게요 (선택)', '', 200)));
      body.appendChild(field('취소용 PIN (4자리)', pinInput('4자리 숫자', 4), '담은 예약을 취소할 때 씁니다. 한 PIN 으로 예약마다 취소할 수 있어요.'));
    }, '🛒 예약하기', function (button) {
      var body = $('modal-body');
      var inputs = body.querySelectorAll('input[type=text]');
      var payload = {
        shop_id: shop.id,
        user_name: inputs[0].value,
        memo: inputs[1].value,
        cancel_pin: body.querySelector('input[type=password]').value,
        items: lines.map(function (line) { return { item_id: line.item.id, qty: line.qty }; })
      };
      button.disabled = true;
      post('/guild/api/reserve-batch', payload).then(function (data) {
        cartReset();
        closeModal();
        toast(data.message || '🛒 장바구니 예약이 완료되었습니다.');
        return refreshDetail();
      }).then(loadShops).catch(function (error) {
        button.disabled = false;
        handleError(error);
        // 재고·품절이 바뀌었으면 화면(과 장바구니)을 지금 상태로 맞춘다.
        if (error && (error.status === 404 || error.status === 409)) refreshDetail();
      });
    });
  }

  // 물품 카드가 '품절'로 보이는가 — 남은 수량이 0 이하이거나 주인이 감춰 둔(active=false) 물품도 품절로 친다.
  function goodsItemSoldOut(item) {
    return !item || !item.active || Number(item.stock || 0) <= 0;
  }

  // 판매 중인 물품을 위로, 품절을 아래로 — 같은 그룹 안의 순서는 서버가 준 그대로 둔다(안정 정렬).
  function sortGoodsItems(items) {
    var live = [];
    var soldOut = [];
    (items || []).forEach(function (item) {
      if (goodsItemSoldOut(item)) soldOut.push(item);
      else live.push(item);
    });
    return live.concat(soldOut);
  }

  function renderGoodsBoard(shop, detail, owner) {
    var wrap = el('div', { class: 'shop-board' });
    wrap.appendChild(el('div', { class: 'section-label', text: '판매 물품' }));
    // 휴점이 아니면 담은 물품이 있을 때 목록 위에 장바구니 패널을 보여 준다.
    if (!owner && !shop.closed) {
      var cartPanel = renderCartPanel(shop, detail);
      if (cartPanel) wrap.appendChild(cartPanel);
    }
    var items = sortGoodsItems(detail.items || []);
    if (!items.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '아직 등록된 물품이 없습니다.' + (owner ? ' 위에서 물품을 등록해 보세요.' : ' 주인이 물품을 등록하면 예약할 수 있어요.') }),
        owner ? null : el('p', { class: 'hint', text: '상점을 운영하는 분이라면 오른쪽 위 🔓 주인 모드를 열어 물품을 등록할 수 있어요.' }),
        guideHelpButton('❓ 방법 보기')
      ]));
      return wrap;
    }
    var grid = el('div', { class: 'grid-cards' });
    items.forEach(function (item) {
      var soldOut = goodsItemSoldOut(item);
      var tools = el('div', { class: 'item-tools' });
      if (owner) {
        tools.appendChild(el('button', {
          class: 'btn ghost small', type: 'button', text: '수정',
          onclick: function () { openItemEditModal(shop, item); }
        }));
        tools.appendChild(el('button', {
          class: 'btn ghost small', type: 'button', text: item.active ? '품절 처리' : '다시 판매',
          onclick: function (event) { shopAction(shop, 'item_update', { item_id: item.id, active: !item.active }, event.currentTarget); }
        }));
        tools.appendChild(el('button', {
          class: 'btn danger small', type: 'button', text: '삭제',
          onclick: function () { openItemDeleteModal(shop, item); }
        }));
      }
      if (!soldOut) {
        if (!owner && !shop.closed) {
          tools.appendChild(el('button', {
            class: 'btn cart small', type: 'button', text: '🛒 담기',
            'aria-label': item.name + ' 장바구니에 담기',
            onclick: function () {
              if (addToCart(detail, item) === null) {
                toast('장바구니에는 한 번에 ' + CART_MAX_ITEMS + '종까지 담을 수 있어요. 나눠서 예약해 주세요.', true);
                return;
              }
              renderShopDetail();
            }
          }));
        }
        tools.appendChild(el('button', {
          class: 'btn primary small', type: 'button', text: '예약하기',
          onclick: function () { openReserveGoods(shop, item); }
        }));
      }
      grid.appendChild(el('div', { class: 'item-card' + (soldOut ? ' sold-out' : '') }, [
        el('div', { class: 'item-top' }, [
          el('span', { class: 'cat-badge', text: item.category || '기타' }),
          el('span', { class: 'item-stock', text: soldOut ? '품절' : ('남은 수량 ' + item.stock + '개') })
        ]),
        el('h4', { class: 'item-name', text: item.name }),
        item.price ? el('p', { class: 'item-price', text: item.price }) : null,
        item.desc ? el('p', { class: 'item-desc', text: item.desc }) : null,
        tools
      ]));
    });
    wrap.appendChild(grid);
    return wrap;
  }

  function renderReservations(shop, detail, owner) {
    var wrap = el('div', { class: 'shop-board' });
    var list = (detail.reservations || []).filter(function (r) { return owner || r.status === 'active'; });
    wrap.appendChild(el('div', { class: 'section-label', text: owner ? '들어온 예약 (최근 60건)' : '예약 현황' }));
    if (!list.length) {
      wrap.appendChild(el('div', { class: 'empty', text: '아직 예약이 없습니다.' }));
      return wrap;
    }
    if (shop.type === 'goods') {
      var rows = el('div', { class: 'list' });
      list.forEach(function (r) {
        var actions = el('div', { class: 'actions' });
        if (r.status === 'active') {
          actions.appendChild(el('button', {
            class: 'btn ghost small', type: 'button', text: '취소',
            onclick: function () { openCancelModal(shop, { id: r.id, user_name: r.user_name, start: (r.item_name || '물품') + ' × ' + r.qty }); }
          }));
          if (owner) {
            actions.appendChild(el('button', {
              class: 'btn success small', type: 'button', text: '완료',
              onclick: function (event) { shopAction(shop, 'reservation_done', { reservation_id: r.id }, event.currentTarget); }
            }));
          }
        } else {
          actions.appendChild(el('span', { class: 'status ' + (r.status === 'done' ? 'done' : 'canceled'), text: r.status === 'done' ? '완료' : '취소됨' }));
        }
        rows.appendChild(el('div', { class: 'res-line' }, [
          el('div', {}, [
            el('div', { class: 'who', text: (r.item_name || '물품') + ' × ' + r.qty + ' · ' + r.user_name }),
            r.memo ? el('div', { class: 'memo', text: r.memo }) : null
          ]),
          actions
        ]));
      });
      wrap.appendChild(rows);
      return wrap;
    }
    wrap.appendChild(el('p', { class: 'hint', text: '취소는 예약할 때 정한 4자리 PIN으로 할 수 있습니다.' }));
    return wrap;
  }

  // ------------------------------------------------------------- 상점 만들기 / 주인 모드
  function openCreateModal() {
    loadMembers().then(function () {
      var nameInput = textInput('예: 쨈스대장간, 달빛 요리·물약 상점', '', 40);
      var ownerInput = textInput('게임/디스코드 닉네임', '', 20);
      var typeSelect = select([
        { value: 'craft', label: '⚒️ 대장장이 (시간 열어 예약 받기)' },
        { value: 'goods', label: '물품 판매 (요리 · 물약 · 기타)' },
        { value: 'bank', label: '🏦 은행 (대출 한도·이자 정산)' },
        { value: 'miner', label: '⛏️ 여명 의뢰 (광물·나무 채광·벌목 주문 받기)' },
        { value: 'gather', label: '🌿 채집물 의뢰 (채집물 모아 오는 주문 받기)' },
        { value: 'hunt', label: '🏹 수렵 의뢰 (사냥 주문 받기)' }
      ]);
      var pinField = pinInput('숫자 4~20자리', 20);
      var picker = null;

      // 🏦 은행을 골랐을 때만 보이는 대출 조건 입력
      var bankLimit = textInput('예: 1000000 또는 100만', '1000000', 20);
      bankLimit.setAttribute('inputmode', 'numeric');
      var bankPreview = el('p', { class: 'hint bank-amount-preview' });
      function syncBankPreview() {
        var amount = parseAmountText(bankLimit.value);
        bankPreview.textContent = isNaN(amount)
          ? '원 단위 숫자로 적어 주세요. 예: 1000000 (= 100만원)'
          : '= ' + wonDetail(amount) + ' · ' + bankTerms(bankGrace.value, bankRate.value);
      }
      var bankGrace = numberInput('예: 3', 3, 0, 365);
      var bankRate = numberInput('예: 1', 1, 0, 100);
      bankRate.setAttribute('step', '0.01');
      var bankComment = noticeInput('예: 무기 강화 자금 대출 — 줄바꿈으로 나눠 적어도 됩니다. (선택)', '', 500);
      bankLimit.addEventListener('input', syncBankPreview);
      bankGrace.addEventListener('input', syncBankPreview);
      bankRate.addEventListener('input', syncBankPreview);
      var bankFields = el('div', { class: 'bank-create-block hidden' }, [
        field('총 대출 한도 (원)', bankLimit, '원 단위 정수입니다. "1000000" 또는 "100만"처럼 적어도 됩니다.'),
        field('무이자 기간 (일)', bankGrace, '기본 3일 · 0일이면 대출한 날부터 이자가 붙어요.'),
        field('이후 하루 이자율 (%)', bankRate, '예: 1 또는 0.5 — 넘긴 날마다 단리로 계산합니다.'),
        field('은행 안내 (선택)', bankComment, '방문자 화면에 안내 박스로 그대로 보입니다. (500자까지)')
      ]);
      bankFields.insertBefore(bankPreview, bankFields.children[1] || null);
      function syncBankFields() {
        bankFields.classList.toggle('hidden', typeSelect.value !== 'bank');
        if (typeSelect.value === 'bank') syncBankPreview();
      }
      typeSelect.addEventListener('change', syncBankFields);

      // ⛏️ 광부를 골랐을 때만 보이는 받을 광물·나무 · 광부 안내 입력
      // 무엇을 캐거나 베어 줄지만 체크한다 — 광물·나무별 가격·조건 입력칸은 두지 않는다.
      var mineOreRows = DEFAULT_MINE_ORES.map(function (oreName) {
        var check = el('input', { type: 'checkbox', class: 'mine-ore-check' });
        check.checked = true;
        return {
          name: oreName,
          check: check,
          node: el('label', { class: 'mine-ore-pick' }, [check, el('span', { text: oreName })])
        };
      });
      var extraOres = textInput('다른 광물·나무 이름 — 쉼표로 여러 개 (예: 원목, 다이아)', '', 200);
      var mineComment = noticeInput('예: 루비·크리스탈은 당일, 나무는 하루 걸려요. (선택)', '', 500);
      var mineFields = el('div', { class: 'mine-create-block hidden' }, [
        el('p', { class: 'hint', text: '무엇을 캐거나 베어 줄까요? 받을 광물·나무만 체크하세요. 기본으로 루비 · 크리스탈 · 토파즈 · 나무가 체크되어 있어요.' }),
        el('div', { class: 'mine-ore-rows' }, mineOreRows.map(function (row) { return row.node; })),
        field('다른 광물·나무', extraOres, '쉼표로 여러 개 적을 수 있어요. (예: 원목, 다이아)'),
        field('광부 안내 (선택)', mineComment, '방문자 화면에 안내 박스로 그대로 보입니다. 줄바꿈도 그대로 보여요. (500자까지)')
      ]);
      // 🌿 채집물 · 🏹 수렵 의뢰 — 품목 목록은 선택이라 비워 두고 열어도 된다.
      var freeFields = {};
      ['gather', 'hunt'].forEach(function (type) {
        var kind = ORDER_KINDS[type];
        var items = textInput(kind.itemExample + ' (선택)', '', 200);
        var comment = noticeInput(kind.noticeExample, '', 500);
        freeFields[type] = {
          items: items,
          comment: comment,
          node: el('div', { class: 'mine-create-block hidden' }, [
            el('p', { class: 'hint', text: '의뢰자가 원하는 ' + kind.things + '을 직접 적고 맡길 여명 개수를 정해 의뢰합니다. 목록은 비워 둬도 돼요.' }),
            field('자주 받는 ' + kind.things + ' (선택)', items, '쉼표로 여러 개 적을 수 있어요. 적어 두면 의뢰할 때 고를 수 있습니다.'),
            field(kind.worker + ' 안내 (선택)', comment, '방문자 화면에 안내 박스로 그대로 보입니다. (500자까지)')
          ])
        };
      });
      function syncMineFields() {
        mineFields.classList.toggle('hidden', typeSelect.value !== 'miner');
        Object.keys(freeFields).forEach(function (type) {
          freeFields[type].node.classList.toggle('hidden', typeSelect.value !== type);
        });
      }
      typeSelect.addEventListener('change', syncMineFields);

      openModal('상점 만들기', function (body) {
        body.appendChild(field('상점 이름', nameInput));
        body.appendChild(field('주인 닉네임', ownerInput));
        body.appendChild(field('상점 유형', typeSelect));
        body.appendChild(bankFields);
        body.appendChild(mineFields);
        body.appendChild(freeFields.gather.node);
        body.appendChild(freeFields.hunt.node);
        body.appendChild(field('상점 비밀번호 (PIN)', pinField, '주인 모드를 열 때 씁니다. 해시로만 저장되고 화면에 보이지 않습니다.'));
        picker = discordPicker(null);
        body.appendChild(el('div', { class: 'discord-block' }, [
          el('p', { class: 'discord-block-title', text: '🔔 디스코드 DM 알림 (선택)' }),
          el('p', { class: 'hint', text: '본인 디스코드를 연결해 두면 예약·대출·의뢰·취소 때마다 쨈미나이 봇이 DM으로 알려 줘요. 지금 건너뛰어도 주인 모드에서 언제든 연결할 수 있습니다.' }),
          picker.node
        ]));
        syncBankFields();
        syncMineFields();
      }, '상점 열기', function (button) {
        var payload = {
          name: String(nameInput.value || ''),
          owner: String(ownerInput.value || ''),
          type: typeSelect.value,
          pin: String(pinField.value || ''),
          owner_discord_id: picker ? picker.value() : '',
          owner_discord_name: picker ? picker.name() : ''
        };
        if (payload.type === 'bank') {
          var amount = parseAmountText(bankLimit.value);
          if (isNaN(amount) || amount < 0) {
            toast('총 대출 한도를 숫자로 적어 주세요. 예: 1000000 또는 100만', true);
            return;
          }
          payload.bank_limit = amount;
          payload.bank_grace_days = bankGrace.value;
          payload.bank_daily_rate = bankRate.value;
          payload.bank_comment = bankComment.value;
        }
        if (payload.type === 'miner') {
          var mineOres = [];
          mineOreRows.forEach(function (row) {
            if (row.check.checked) mineOres.push({ name: row.name, active: true });
          });
          String(extraOres.value || '').split(/[,\n]+/).forEach(function (raw) {
            var oreName = String(raw || '').trim();
            if (oreName) mineOres.push({ name: oreName, price: '', active: true });
          });
          if (!mineOres.length) {
            toast('받을 광물·나무를 하나 이상 골라 주세요. (기본: 루비 · 크리스탈 · 토파즈 · 나무)', true);
            return;
          }
          payload.mine_ores = mineOres;
          payload.mine_comment = mineComment.value;
        }
        if (freeFields[payload.type]) {
          payload.mine_ores = String(freeFields[payload.type].items.value || '').split(/[,\n]+/)
            .map(function (name) { return name.trim(); })
            .filter(Boolean);
          payload.mine_comment = freeFields[payload.type].comment.value;
        }
        button.disabled = true;
        post('/guild/api/shop/create', payload).then(function (data) {
          closeModal();
          toast(data.message || '상점을 열었습니다.');
          state.ownerPin = payload.pin;
          state.ownerShopId = data.shop.id;
          state.detail = data.detail;
          renderShopDetail();
          loadShops();
        }).catch(function (error) { button.disabled = false; handleError(error); });
      });
    });
  }

  function openUnlockModal(shop) {
    openModal('주인 모드 · ' + shop.name, function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: '상점 비밀번호(PIN)를 입력하면 이 상점을 관리할 수 있습니다.' }));
      body.appendChild(field('상점 PIN', pinInput('숫자 PIN', 20)));
    }, '열기', function (button) {
      var pin = $('modal-body').querySelector('input[type=password]').value;
      button.disabled = true;
      post('/guild/api/shop/unlock', { shop_id: shop.id, pin: pin }).then(function (data) {
        state.ownerPin = pin;
        state.ownerShopId = Number(shop.id);
        state.detail = data.detail;
        closeModal();
        toast(data.message || '주인 모드를 열었습니다.');
        renderShopDetail();
      }).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  // ------------------------------------------------------------- 예약
  function openReserveGoods(shop, item) {
    openModal(item.name + ' 예약', function (body) {
      body.appendChild(el('div', { class: 'slot-summary', text: (item.category || '기타') + ' · ' + (item.price || '가격 미정') + ' · 남은 수량 ' + item.stock + '개' }));
      if (item.desc) body.appendChild(el('div', { class: 'slot-summary item-desc-modal', text: item.desc }));
      body.appendChild(field('수량', numberInput('1', 1, 1, Math.min(99, item.stock))));
      body.appendChild(field('예약자 닉네임', textInput('게임/디스코드 닉네임', '', 20), '예약 내역에 이 닉네임으로 표시됩니다.'));
      body.appendChild(field('메모', textInput('예: 내일 저녁에 받을게요 (선택)', '', 200)));
      body.appendChild(field('취소용 PIN (4자리)', pinInput('4자리 숫자', 4), '예약을 취소할 때 씁니다. 기억해 주세요.'));
    }, '예약하기', function (button) {
      var body = $('modal-body');
      var inputs = body.querySelectorAll('input[type=text]');
      var qty = body.querySelector('input[type=number]').value;
      var payload = {
        shop_id: shop.id,
        item_id: item.id,
        qty: qty,
        item_name: item.name,
        user_name: inputs[0].value,
        memo: inputs[1].value,
        cancel_pin: body.querySelector('input[type=password]').value
      };
      button.disabled = true;
      post('/guild/api/reserve', payload).then(function (data) {
        closeModal();
        toast(data.message || '예약이 완료되었습니다.');
        return refreshDetail();
      }).then(loadShops).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function openCancelModal(shop, reservation) {
    var label = shop.type === 'craft'
      ? (reservation.start + '~' + reservation.end + ' · ' + reservation.user_name)
      : (reservation.start + ' · ' + reservation.user_name);
    openModal('예약 취소', function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: label + ' 예약을 취소합니다. 예약할 때 정한 4자리 PIN을 입력해 주세요.' }));
      body.appendChild(field('취소용 PIN', pinInput('4자리 숫자', 4)));
    }, '예약 취소', function (button) {
      var pin = $('modal-body').querySelector('input[type=password]').value;
      button.disabled = true;
      post('/guild/api/cancel', { id: reservation.id, pin: pin }).then(function (data) {
        closeModal();
        toast(data.message || '예약을 취소했습니다.');
        return refreshDetail();
      }).then(loadShops).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  // ------------------------------------------------------------- 주인 도구
  // ✏️ 물품 수정 — 이름·분류·가격·남은 수량·상세 설명을 한 번에 고친다.
  function openItemEditModal(shop, item) {
    var nameInput, categorySelect, priceInput, stockInput, descInput;
    openModal('물품 수정 — ' + (item.name || '물품'), function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: '지금 남은 수량 ' + item.stock + '개 · 진행 중인 예약 ' + (item.reserved || 0) + '개' }));
      nameInput = textInput('예: 달빛 회복 물약', item.name, 40);
      categorySelect = select(CATEGORIES.map(function (c) { return { value: c, label: c }; }));
      categorySelect.value = CATEGORIES.indexOf(item.category) >= 0 ? item.category : '기타';
      priceInput = textInput('예: 3,000골드', item.price, 100);
      stockInput = numberInput('예: 5', item.stock, 0, 999);
      descInput = textInput('재료·효과 등 (선택)', item.desc, 500);
      body.appendChild(field('물품 이름', nameInput));
      body.appendChild(field('분류', categorySelect));
      body.appendChild(field('가격', priceInput));
      body.appendChild(field('남은 수량', stockInput, '예약된 수량은 이미 빠진 값입니다. 0이면 품절로 보입니다.'));
      body.appendChild(field('상세 설명', descInput));
    }, '저장', function (button) {
      var name = String(nameInput.value || '').trim();
      var stock = String(stockInput.value || '').trim();
      if (!name) { toast('물품 이름을 적어 주세요.', true); return; }
      if (stock === '') { toast('남은 수량을 적어 주세요. (0이면 품절)', true); return; }
      shopAction(shop, 'item_update', {
        item_id: item.id,
        name: name,
        category: categorySelect.value,
        price: priceInput.value,
        stock: stock,
        desc: descInput.value
      }, button).then(function () { closeModal(); });
    });
  }

  // 삭제 확인 — 되돌릴 수 없다는 걸 분명히 보여 준다.
  function openItemDeleteModal(shop, item) {
    openModal('물품 삭제', function (body) {
      body.appendChild(el('p', { class: 'slot-summary' }, [
        el('b', { text: item.name || '물품' }),
        ' 물품을 판매 목록에서 삭제합니다. 되돌릴 수 없습니다.'
      ]));
      if (Number(item.reserved || 0) > 0) {
        body.appendChild(el('p', { class: 'hint', text: '진행 중인 예약이 ' + item.reserved + '개 있어요. 예약을 먼저 완료·취소해야 삭제할 수 있습니다.' }));
      }
      body.appendChild(el('p', { class: 'hint', text: '이미 완료·취소된 예약 기록은 그대로 남습니다.' }));
    }, '삭제', function (button) {
      shopAction(shop, 'item_delete', { item_id: item.id }, button).then(function () { closeModal(); });
    });
  }

  function shopAction(shop, action, payload, button) {
    if (button) button.disabled = true;
    return post('/guild/api/shop/action', Object.assign({ shop_id: shop.id, pin: state.ownerPin, action: action }, payload || {}))
      .then(function (data) {
        toast(data.message || '처리했습니다.');
        if (data.detail) {
          state.detail = data.detail;
          renderShopDetail();
        } else {
          return refreshDetail();
        }
        return loadShops();
      })
      .catch(function (error) {
        if (error && error.status === 403) {
          state.ownerPin = null;
          state.ownerShopId = null;
          renderShopDetail();
        }
        handleError(error);
      })
      .then(function () { if (button) button.disabled = false; });
  }

  function toggleShopPin(shop, button) {
    if (!state.adminPin) { openAdminModal(); return; }
    var next = !shop.pinned;
    if (button) button.disabled = true;
    post('/guild/api/admin', { action: 'shop_pin', pin: state.adminPin, shop_id: shop.id, pinned: next })
      .then(function (data) {
        toast(data.message || (next ? '상점을 목록 맨 위에 고정했습니다.' : '상점 고정을 해제했습니다.'));
        if (data.shop && state.detail && Number(state.detail.shop.id) === Number(shop.id)) {
          state.detail.shop.pinned = !!data.shop.pinned;
        }
        return loadShops();
      })
      .then(function () { if (state.detail) renderShopDetail(); })
      .catch(function (error) {
        if (error && error.status === 403) { state.adminPin = null; renderSession(); }
        handleError(error);
      })
      .then(function () { if (button) button.disabled = false; });
  }

  function openDeleteModal(shop, mode) {
    openModal('상점 삭제', function (body) {
      body.appendChild(el('p', { class: 'slot-summary' }, [
        el('b', { text: shop.name }),
        ' 상점을 완전히 삭제합니다. 시간대·물품·예약 기록이 모두 사라지고 되돌릴 수 없습니다.'
      ]));
      body.appendChild(field('확인을 위해 상점 이름 입력', textInput('상점 이름을 그대로 입력', '', 40)));
    }, '상점 삭제', function (button) {
      var typed = String($('modal-body').querySelector('input[type=text]').value || '').trim();
      if (typed !== String(shop.name || '')) {
        toast('상점 이름이 일치하지 않습니다.', true);
        return;
      }
      button.disabled = true;
      var request = mode === 'admin'
        ? post('/guild/api/admin', { action: 'shop_delete', pin: state.adminPin, shop_id: shop.id })
        : post('/guild/api/shop/action', { shop_id: shop.id, pin: state.ownerPin, action: 'shop_delete' });
      request.then(function (data) {
        closeModal();
        toast(data.message || '상점을 삭제했습니다.');
        state.ownerPin = null;
        state.ownerShopId = null;
        backToShopList();
      }).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function shopToggle(shop, closed, button) {
    if (button) button.disabled = true;
    shopAction(shop, closed ? 'shop_close' : 'shop_reopen', {}).then(function () {
      if (button) button.disabled = false;
    });
  }

  function fmtDuration(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    var h = Math.floor(sec / 3600);
    var m = Math.floor((sec % 3600) / 60);
    if (h && m) return h + '시간 ' + m + '분';
    if (h) return h + '시간';
    return m + '분';
  }

  // ------------------------------------------------------------- 통화 순위 / 경고
  function renderVoice() {
    var wrap = $('voice-list');
    clear(wrap);
    var snapshot = state.snapshot;
    var meta = $('voice-meta');
    var voice = snapshot && snapshot.voice_ranking;
    if (!voice) {
      meta.textContent = '통화 기록을 불러오는 중입니다…';
      wrap.appendChild(el('div', { class: 'empty', text: '통화 기록을 불러오는 중입니다.' }));
      return;
    }
    meta.textContent = '마지막 동기화 ' + (voice.updated_at || snapshot.updated_at || '-')
      + ' · 통화 중 ' + (voice.active_count || 0) + '명 · ' + fmtDuration(voice.week_goal_sec || 0) + '/주';

    var key = state.voiceSort === 'today' ? 'today_sec' : 'week_sec';
    var members = (voice.members || []).slice().sort(function (a, b) {
      return (b[key] - a[key]) || (b.week_sec - a.week_sec) || String(a.name).localeCompare(String(b.name));
    });
    if (!members.length) {
      wrap.appendChild(el('div', { class: 'empty text', text: '아직 집계된 통화 기록이 없습니다.' }));
      return;
    }
    members.forEach(function (item, index) {
      var goal = Number(item.goal_sec || voice.week_goal_sec || 0);
      var pct = goal > 0 ? Math.min(100, Math.round((Number(item.week_sec || 0) / goal) * 100)) : 0;
      var badges = [];
      if (item.live || item.in_voice) badges.push(el('span', { class: 'status active', text: '통화 중' + (item.in_voice ? ' · ' + item.in_voice : '') }));
      if (item.is_exempt) badges.push(el('span', { class: 'badge blacksmith', text: '휴가 면제' }));
      if (item.late_joiner) badges.push(el('span', { class: 'badge blacksmith', text: '중도 가입 면제' }));
      if (item.achieved) badges.push(el('span', { class: 'status done', text: '목표 달성' }));

      wrap.appendChild(el('div', { class: 'voice-row' + (item.live || item.in_voice ? ' live' : '') + (index < 3 ? ' top-rank' : '') }, [
        el('div', { class: 'rank', text: String(index + 1) }),
        el('div', { class: 'voice-main' }, [
          el('div', { class: 'voice-top' }, [el('b', { class: 'voice-name', text: item.name || '-' })].concat(badges)),
          el('div', { class: 'voice-time' }, [
            el('b', { text: fmtDuration(item[key]) }),
            el('span', { class: 'muted-text', text: ' · 오늘 ' + fmtDuration(item.today_sec) + ' · 이번 주 ' + fmtDuration(item.week_sec) })
          ]),
          el('progress', {
            class: 'voice-progress',
            max: String(goal > 0 ? goal : 1),
            value: String(Math.max(0, Math.min(goal > 0 ? goal : 1, Number(item.week_sec || 0))))
          }),
          el('div', { class: 'voice-goal', text: '목표 ' + fmtDuration(goal) + (item.goal_reason ? ' · ' + item.goal_reason : '') + ' · ' + pct + '%' })
        ])
      ]));
    });
  }

  function renderWarnings() {
    var wrap = $('warning-list');
    clear(wrap);
    var snapshot = state.snapshot;
    var warnings = snapshot && snapshot.warnings;
    if (!warnings) {
      wrap.appendChild(el('div', { class: 'empty', text: '경고 내역을 불러오는 중입니다.' }));
      return;
    }
    var members = warnings.members || [];
    if (!members.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '경고를 받은 길드원이 없습니다.' }),
        el('p', { class: 'hint', text: '경고가 생기면 이곳에 누적 횟수와 최근 사유가 표시됩니다.' })
      ]));
      return;
    }
    wrap.appendChild(el('p', { class: 'hint', text: '경고 보유 ' + (warnings.count || members.length) + '명 · 누적 ' + (warnings.total || 0) + '회' }));
    members.forEach(function (item) {
      wrap.appendChild(el('div', { class: 'warn-row' }, [
        el('div', { class: 'warn-name' }, [
          el('b', { text: item.name || '-' }),
          el('span', { class: 'warn-count', text: '경고 ' + (item.count || 0) + '회' })
        ]),
        el('div', { class: 'warn-reason' }, [
          el('span', { text: item.latest_reason || '사유 없음' }),
          el('span', { class: 'muted-text', text: item.latest_date || '' })
        ])
      ]));
    });
  }

  function bindVoiceSort() {
    Array.prototype.forEach.call(document.querySelectorAll('#voice-sort .chip'), function (chip) {
      chip.addEventListener('click', function () {
        state.voiceSort = chip.dataset.sort;
        Array.prototype.forEach.call(document.querySelectorAll('#voice-sort .chip'), function (other) {
          other.classList.toggle('active', other === chip);
        });
        renderVoice();
      });
    });
  }

  // ------------------------------------------------------------- 휴가 / 장부
  function reloadSnapshot() {
    return api('/guild/api/snapshot').then(function (data) {
      state.snapshot = data;
      if (data.members && data.members.length) state.members = data.members;
      renderVacations();
      renderVoice();
      renderWarnings();
      renderLedger();
      if (data.suggestions) {
        state.suggestions = data.suggestions;
        state.suggestionSummary = data.suggestion_summary || {};
        renderSuggestions();
      }
      if (state.session) {
        state.session.settings = data.settings || state.session.settings;
        renderSession();
      }
    }).catch(function (error) {
      // 업데이트 중에는 공지가 이미 알려 주므로 오류 토스트를 겹쳐 띄우지 않는다.
      if (isUpdatingSession(state.session)) return;
      handleError(error);
    });
  }

  function renderVacations() {
    var wrap = $('vacation-list');
    clear(wrap);
    var snapshot = state.snapshot;
    if (!snapshot) {
      wrap.appendChild(el('div', { class: 'empty', text: '휴가 현황을 불러오는 중입니다.' }));
      return;
    }
    var vacations = snapshot.vacations || [];
    if (!vacations.length) {
      wrap.appendChild(el('div', { class: 'empty', text: '현재 휴가 중인 길드원이 없습니다.' }));
      return;
    }
    vacations.forEach(function (item) {
      var period = item.start ? item.start + ' ~ ' + item.until : '~ ' + item.until;
      wrap.appendChild(el('div', { class: 'leave-card' }, [
        el('div', { class: 'name', text: item.name }),
        el('div', { class: 'period', text: period }),
        item.reason ? el('div', { class: 'reason', text: item.reason }) : null,
        el('div', { class: 'left', text: item.days_left === 0 ? '오늘까지' : 'D-' + item.days_left })
      ]));
    });
  }

  function renderLedgerSync() {
    var bar = $('ledger-sync');
    var meta = $('ledger-sync-meta');
    var count = $('ledger-count');
    var snapshot = state.snapshot;
    if (!snapshot) {
      bar.classList.add('off');
      meta.textContent = '장부를 불러오는 중입니다…';
      count.textContent = '';
      return;
    }
    bar.classList.remove('off');
    meta.textContent = '마지막 동기화 ' + (snapshot.updated_at || '-');
    var summary = snapshot.ledger_summary || {};
    count.textContent = '미상환 ' + (summary.active || 0) + '건 · 완료 ' + (summary.done || 0) + '건';
  }

  function renderLedger() {
    renderLedgerSync();
    var wrap = $('ledger-list');
    clear(wrap);
    var snapshot = state.snapshot;
    if (!snapshot) {
      wrap.appendChild(el('div', { class: 'empty', text: '대여 장부를 불러오는 중입니다.' }));
      return;
    }
    var items = (snapshot.ledger || []).filter(function (item) {
      if (state.ledgerFilter === 'all') return true;
      return item.status === state.ledgerFilter;
    });
    if (!items.length) {
      wrap.appendChild(el('div', { class: 'empty', text: state.ledgerFilter === 'active' ? '미상환 장부가 없습니다.' : (state.ledgerFilter === 'done' ? '완료된 장부가 없습니다.' : '등록된 장부가 없습니다.') }));
      return;
    }
    items.forEach(function (item) {
      var isDone = item.status === 'done';
      var side = [
        el('span', { class: 'status ' + (isDone ? 'done' : 'active'), text: isDone ? '상환 완료' : '미상환' }),
        isDone && item.done_date ? el('span', { class: 'meta', text: item.done_date }) : null
      ];
      if (!isDone && state.adminPin) {
        side.push(el('button', {
          class: 'btn success small', type: 'button', text: '상환 완료',
          onclick: function (event) { ledgerDone(item, event.currentTarget); }
        }));
      }
      wrap.appendChild(el('div', { class: 'ledger-item' + (isDone ? ' is-done' : '') }, [
        el('div', { class: 'ledger-id', text: '#' + item.id }),
        el('div', { class: 'ledger-main' }, [
          el('div', { class: 'route' }, [el('b', { text: item.lender_name || '?' }), ' → ', el('b', { text: item.borrower_name || '?' })]),
          el('div', { class: 'meta', text: (item.item || '') + (item.date ? ' · ' + item.date : '') }),
          item.memo ? el('div', { class: 'memo', text: item.memo }) : null
        ]),
        el('div', { class: 'ledger-side' }, side)
      ]));
    });
  }

  function bindLedgerFilters() {
    Array.prototype.forEach.call(document.querySelectorAll('#ledger-filters .chip'), function (chip) {
      chip.addEventListener('click', function () {
        state.ledgerFilter = chip.dataset.filter;
        Array.prototype.forEach.call(document.querySelectorAll('#ledger-filters .chip'), function (other) {
          other.classList.toggle('active', other === chip);
        });
        renderLedger();
      });
    });
  }

  function ledgerDone(item, button) {
    var label = '#' + item.id + ' · ' + (item.item || '') + ' (' + (item.lender_name || '?') + ' → ' + (item.borrower_name || '?') + ')';
    if (!window.confirm('이 장부 내역을 상환 완료 처리할까요?\n' + label + '\n\n디스코드 #대여장부 DB에도 함께 기록됩니다.')) return;
    button.disabled = true;
    post('/guild/api/admin', { action: 'ledger_done', pin: state.adminPin, id: item.id }).then(function (data) {
      toast(data.message || '상환 완료 처리했습니다.');
      return reloadSnapshot();
    }).catch(function (error) {
      if (error && error.status === 403) {
        state.adminPin = null;
        renderSession();
      }
      handleError(error);
    }).then(function () { button.disabled = false; });
  }

  // ------------------------------------------------------------- 💰 마을 세금
  var TAX_STATUS = { none: '미제출', partial: '일부 제출', pending: '승인 대기', done: '완료', vacation: '휴가 · 면제' };

  function taxWeekLabel(week, current) {
    var p = String(week).split('-');
    var start = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    var end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + 6);
    var range = (start.getMonth() + 1) + '/' + start.getDate() + '(목) ~ ' + (end.getMonth() + 1) + '/' + end.getDate() + '(수)';
    return week === current ? '이번 주 (' + range + ')' : range;
  }

  function loadTax(week) {
    return api('/guild/api/tax' + (week ? '?week=' + encodeURIComponent(week) : '')).then(function (data) {
      state.tax = data;
      renderTax();
    }).catch(function (error) {
      if (!state.tax) {
        var wrap = $('tax-list');
        clear(wrap);
        wrap.appendChild(el('div', { class: 'empty', text: '세금 현황을 불러오지 못했습니다. 잠시 후 다시 열어 주세요.' }));
      }
      if (isUpdatingSession(state.session)) return;
      handleError(error);
    });
  }

  function taxNumber(value) { return Number(value || 0).toLocaleString('ko-KR'); }

  function taxBar(label, paid, goal, pending, unit) {
    var percent = goal > 0 ? Math.min(100, Math.floor(paid / goal * 100)) : 100;
    var waiting = goal > 0 ? Math.min(100 - percent, Math.floor(pending / goal * 100)) : 0;
    // 사이트 보안 정책(CSP)이 style 속성을 막으므로 폭은 DOM 으로 정한다.
    function fill(width, className) {
      var node = el('i', { class: className });
      node.style.width = width + '%';
      return node;
    }
    return el('div', { class: 'tax-row' }, [
      el('div', { class: 'tax-row-head' }, [
        el('span', { text: label }),
        el('span', { class: 'tax-value' }, [el('b', { text: taxNumber(paid) }), ' / ' + taxNumber(goal) + unit])
      ]),
      el('div', { class: 'tax-bar', role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(percent) }, [
        fill(percent, ''), waiting ? fill(waiting, 'waiting') : null
      ]),
      pending ? el('div', { class: 'tax-wait', text: '승인 대기 ' + taxNumber(pending) + unit }) : null
    ]);
  }

  function taxCard(item) {
    var exempt = item.status === 'vacation';
    return el('article', { class: 'tax-card is-' + item.status }, [
      el('div', { class: 'tax-card-head' }, [
        el('b', { class: 'tax-name' }, [item.name, item.merchant ? el('small', { class: 'tax-kind', text: '🧪 포션상인' }) : null]),
        el('span', { class: 'tax-status', text: TAX_STATUS[item.status] || item.status })
      ]),
      item.vacation ? el('div', { class: 'tax-vacation', text: '🏖️ 이 주 휴가 ' + item.vacation + '일' }) : null,
      item.merchant || exempt ? null : taxBar(item.half ? '세금 (반값)' : '세금', item.gold_paid, item.gold_goal, item.pending_gold, ' 골드'),
      exempt ? null : item.qty_goal ? taxBar(item.crop || '농작물', item.qty_paid, item.qty_goal, item.pending_qty, '개')
        : el('div', { class: 'tax-row-head' }, [el('span', { text: '작물' }), el('span', { text: '미정' })]),
      item.merchant || exempt ? null : el('div', { class: 'tax-row-head' }, [el('span', { text: '받을 최상급 포션' }), el('span', { text: (item.status === 'done' ? item.potion_sets + ' / ' + item.potion_goal + '셋' : '다 내면 ' + item.potion_goal + '셋') + (!item.potion_given ? '' : item.status === 'done' && item.potion_given >= item.potion_sets ? ' · 지급 완료' : ' · ' + item.potion_given + '셋 지급') })]),
      item.last_date ? el('div', { class: 'tax-date', text: '마지막 납부 ' + item.last_date }) : null
    ]);
  }

  function renderTax() {
    var data = state.tax;
    if (!data) return;
    var select = $('tax-week');
    clear(select);
    data.weeks.forEach(function (week) {
      select.appendChild(el('option', { value: week, text: taxWeekLabel(week, data.current_week) }));
    });
    select.value = data.week;

    var sum = data.summary;
    var summary = $('tax-summary');
    clear(summary);
    [
      ['낸 사람', sum.done + ' / ' + sum.total + '명', [sum.pending ? '승인 대기 ' + sum.pending + '명' : '', sum.vacation ? '휴가 면제 ' + sum.vacation + '명' : ''].filter(Boolean).join(' · ')],
      ['걷힌 세금', taxNumber(sum.gold_paid) + ' 골드', '목표 ' + taxNumber(sum.gold_goal)],
      ['걷힌 작물', taxNumber(sum.qty_paid) + '개', sum.qty_goal ? '목표 ' + taxNumber(sum.qty_goal) + '개' : '담당 작물 미정']
    ].forEach(function (row) {
      summary.appendChild(el('div', { class: 'tax-stat' }, [
        el('span', { class: 'label', text: row[0] }),
        el('strong', { text: row[1] }),
        el('span', { class: 'sub', text: row[2] })
      ]));
    });

    renderTaxEditor();

    var wrap = $('tax-list');
    clear(wrap);
    var query = state.taxSearch.trim().toLowerCase();
    var items = data.members.filter(function (item) {
      if (state.taxFilter === 'unpaid' && item.status !== 'none' && item.status !== 'partial') return false;
      if (state.taxFilter === 'pending' && !item.pending_gold && !item.pending_qty) return false;
      if (state.taxFilter === 'done' && item.status !== 'done') return false;
      return !query || (item.name + ' ' + item.crop).toLowerCase().indexOf(query) !== -1;
    });
    if (!items.length) {
      wrap.appendChild(el('div', { class: 'empty', text: data.members.length
        ? '조건에 맞는 마을원이 없습니다.'
        : '아직 세금 대상이 없습니다. 관리진이 디스코드 /설정의 세금 패널에서 대상 역할을 고르면 여기에 나옵니다.' }));
      return;
    }
    items.forEach(function (item) { wrap.appendChild(taxCard(item)); });
  }

  // ✏️ 관리진 전용 — 기본 목표와 사람별 반값·담당 작물 편집. 저장할 때 고친 사람만 보낸다.
  // 작물마다 맡을 사람 수. 넘거나 모자라도 저장은 되고, 편집 화면에 지금 인원만 보여 준다. 0 은 정원 없음.
  var TAX_CROP_QUOTA = { '포린': 5, '쥬란': 5, '오스': 3, '파루파': 3, '밸루나': 0 };
  var TAX_CROPS = Object.keys(TAX_CROP_QUOTA);

  function taxRowKey(row) { return [row.half, row.crop.trim(), row.qty.trim()].join('|'); }

  function openTaxEditor() {
    // 목표는 항상 이번 주부터 바뀌므로, 지난주를 보고 있었다면 이번 주를 불러와 편집한다.
    loadTax().then(function () {
      if (!state.tax || state.tax.week !== state.tax.current_week) return;
      state.taxDraft = {
        name: '모두',
        gold: String(state.tax.base_gold),
        merchantQty: String(state.tax.merchant_qty),
        rows: state.tax.members.filter(function (item) { return !item.merchant; }).map(function (item) {
          var row = { id: item.id, name: item.name, half: item.half, crop: item.crop, qty: item.crop ? String(item.crop_qty) : '' };
          row.before = taxRowKey(row);
          return row;
        }).sort(function (a, b) { return a.name.localeCompare(b.name); })
      };
      renderTaxEditor();
    });
  }

  function renderTaxEditor() {
    var box = $('tax-editor');
    if (!state.adminPin) state.taxDraft = null;
    var draft = state.taxDraft;
    $('tax-edit').classList.toggle('hidden', !state.adminPin || !!draft);
    box.classList.toggle('hidden', !draft);
    clear(box);
    if (!draft) return;

    function input(row, key, label, list) {
      return el('input', {
        type: 'text', value: row[key], list: list, 'aria-label': row.name + ' ' + label, placeholder: label, autocomplete: 'off',
        oninput: function (event) { row[key] = event.currentTarget.value; if (key === 'crop') renderQuota(); }
      });
    }

    var quota = el('div', { class: 'tax-quota' });
    function renderQuota() {
      clear(quota);
      TAX_CROPS.forEach(function (crop) {
        var count = draft.rows.filter(function (row) { return row.crop.trim() === crop; }).length;
        var goal = TAX_CROP_QUOTA[crop];
        quota.appendChild(el('span', { class: !goal ? '' : count > goal ? 'over' : count === goal ? 'full' : '', text: crop + ' ' + count + (goal ? ' / ' + goal : '') + '명' }));
      });
    }
    renderQuota();

    box.appendChild(el('h3', { text: '목표 · 작물 고치기' }));
    box.appendChild(el('p', { class: 'hint', text: '이번 주부터 적용되고 지난주 결과는 바뀌지 않습니다. 작물을 비우면 미정이고, 미정이면 골드만 내도 완료입니다. 수량을 비우면 48개입니다. 휴가로 줄어드는 몫은 자동으로 계산되니 원래 목표를 적어 주세요.' }));
    box.appendChild(el('label', { class: 'tax-base' }, ['기본 목표 골드', input(draft, 'gold', '기본 목표 골드')]));
    box.appendChild(el('label', { class: 'tax-base' }, ['포션상인 농작물 수량', input(draft, 'merchantQty', '포션상인 농작물 수량')]));
    box.appendChild(el('p', { class: 'hint', text: '🧪 포션상인은 골드 없이, 작물 종류와 상관없이 총 개수만 냅니다. 0 이면 집계에서 뺍니다. 대상은 디스코드 /설정의 세금 패널에서 고른 역할입니다.' }));

    box.appendChild(quota);

    var all = { name: '모두', crop: '', qty: '' };
    box.appendChild(el('div', { class: 'tax-edit-row tax-edit-all' }, [
      el('b', { text: '작물 한 번에 채우기' }),
      input(all, 'crop', '작물', 'tax-crops'), input(all, 'qty', '수량'),
      el('button', {
        class: 'btn small', type: 'button', text: '모두 적용',
        onclick: function () {
          draft.rows.forEach(function (row) {
            ['crop', 'qty'].forEach(function (key) { if (all[key].trim()) row[key] = all[key].trim(); });
          });
          renderTaxEditor();
        }
      })
    ]));

    draft.rows.forEach(function (row) {
      var rate = el('select', { 'aria-label': row.name + ' 세금', onchange: function (event) { row.half = event.currentTarget.value === 'half'; } }, [
        el('option', { value: 'full', text: '기본 세금' }), el('option', { value: 'half', text: '반값 세금' })
      ]);
      rate.value = row.half ? 'half' : 'full';
      box.appendChild(el('div', { class: 'tax-edit-row' }, [
        el('span', { class: 'tax-name', text: row.name }), input(row, 'crop', '작물 미정', 'tax-crops'), input(row, 'qty', '48'), rate
      ]));
    });
    box.appendChild(el('datalist', { id: 'tax-crops' }, TAX_CROPS.map(function (crop) { return el('option', { value: crop }); })));
    box.appendChild(el('div', { class: 'tax-edit-actions' }, [
      el('button', { class: 'btn ghost small', type: 'button', text: '취소', onclick: function () { state.taxDraft = null; renderTaxEditor(); } }),
      el('button', { class: 'btn primary small', type: 'button', text: '저장', onclick: function (event) { saveTaxRoster(event.currentTarget); } })
    ]));
  }

  function saveTaxRoster(button) {
    var draft = state.taxDraft;
    button.disabled = true;
    post('/guild/api/admin', {
      action: 'tax_roster', pin: state.adminPin, base_gold: draft.gold, merchant_qty: draft.merchantQty,
      members: draft.rows.filter(function (row) { return row.before !== taxRowKey(row); })
        .map(function (row) { return { id: row.id, half: row.half, crop: row.crop, qty: row.qty }; })
    }).then(function (data) {
      state.taxDraft = null;
      state.tax = data.tax;
      renderTax();
      toast(data.message);
    }).catch(function (error) {
      button.disabled = false;
      if (error && error.status === 403) {
        state.adminPin = null;
        renderSession();
      }
      handleError(error);
    });
  }

  function bindTax() {
    $('tax-edit').addEventListener('click', openTaxEditor);
    $('tax-week').addEventListener('change', function (event) { loadTax(event.currentTarget.value); });
    $('tax-search').addEventListener('input', function (event) {
      state.taxSearch = event.currentTarget.value;
      renderTax();
    });
    var chips = document.querySelectorAll('#tax-filters .chip');
    Array.prototype.forEach.call(chips, function (chip) {
      chip.addEventListener('click', function () {
        state.taxFilter = chip.dataset.filter;
        Array.prototype.forEach.call(chips, function (other) { other.classList.toggle('active', other === chip); });
        renderTax();
      });
    });
  }

  // ------------------------------------------------------------- 💬 공개 건의함
  // 모든 건의는 '익명'으로 올라가고, 상태·관리진 답변은 누구나 같이 본다.
  var SUGGESTION_STATUS = [
    { value: 'open', label: '접수됨' },
    { value: 'reviewing', label: '확인 중' },
    { value: 'done', label: '반영 완료' },
    { value: 'hold', label: '보류' }
  ];

  function suggestionStatusLabel(value) {
    var found = SUGGESTION_STATUS.filter(function (row) { return row.value === value; })[0];
    return found ? found.label : '접수됨';
  }

  function loadSuggestions() {
    return api('/guild/api/suggestions').then(function (data) {
      applySuggestionList(data);
    }).catch(function (error) {
      // 업데이트 중에는 공지가 이미 알려 주므로 오류 토스트를 겹쳐 띄우지 않는다.
      if (isUpdatingSession(state.session)) return;
      handleError(error);
    });
  }

  function applySuggestionList(data) {
    if (!data) return;
    state.suggestions = data.suggestions || [];
    state.suggestionSummary = data.summary || {};
    renderSuggestions();
  }

  function suggestionSummaryText(summary) {
    summary = summary || {};
    var total = Number(summary.total || 0);
    if (!total) return '';
    var parts = ['건의 ' + total + '건'];
    SUGGESTION_STATUS.forEach(function (row) {
      var count = Number(summary[row.value] || 0);
      if (count) parts.push(row.label + ' ' + count);
    });
    return parts.join(' · ');
  }

  function renderSuggestionSummary() {
    var node = $('suggestion-count');
    if (!node) return;
    node.textContent = suggestionSummaryText(state.suggestionSummary);
  }

  // 🛡️ 관리진 PIN 을 연 동안에만 카드 안에 바로 띄는 응대 도구
  function suggestionAdminControls(item) {
    var picker = select(SUGGESTION_STATUS.map(function (row) {
      return { value: row.value, label: row.label };
    }));
    picker.value = item.status || 'open';
    picker.classList.add('suggestion-status-select');
    var replyBox = el('textarea', {
      class: 'notice-input', rows: '3', maxlength: '500',
      placeholder: '관리진 답변 (비우면 답변 없음)'
    });
    replyBox.value = item.reply || '';
    return el('div', { class: 'suggestion-admin' }, [
      el('p', { class: 'suggestion-admin-label', text: '🛡️ 관리진 응대' }),
      el('label', { class: 'suggestion-admin-status' }, [
        el('span', { class: 'field-label', text: '상태' }), picker
      ]),
      replyBox,
      el('div', { class: 'form-actions' }, [
        el('button', {
          class: 'btn primary small', type: 'button', text: '답변 저장',
          onclick: function (event) { saveSuggestionAdmin(item, picker.value, replyBox.value, event.currentTarget); }
        }),
        el('button', {
          class: 'btn ghost small danger', type: 'button', text: '건의 삭제',
          onclick: function (event) { deleteSuggestionAdmin(item, event.currentTarget); }
        })
      ])
    ]);
  }

  function suggestionCard(item, adminMode) {
    var status = item.status || 'open';
    var card = el('div', { class: 'suggestion-card is-' + status }, [
      el('div', { class: 'suggestion-head' }, [
        el('span', { class: 'suggestion-status ' + status, text: item.status_label || suggestionStatusLabel(status) }),
        el('span', { class: 'suggestion-id', text: '#' + item.id }),
        el('span', { class: 'suggestion-meta', text: '익명 · ' + (item.created_at || '') })
      ]),
      el('p', { class: 'suggestion-body', text: item.content || '' })
    ]);
    if (item.reply) {
      card.appendChild(el('div', { class: 'suggestion-reply' }, [
        el('div', { class: 'suggestion-reply-head', text: '🛡️ 관리진 답변' + (item.reply_at ? ' · ' + item.reply_at : '') }),
        el('p', { class: 'suggestion-reply-text', text: item.reply })
      ]));
    }
    if (adminMode) card.appendChild(suggestionAdminControls(item));
    if (item.deletable) {
      card.appendChild(el('div', { class: 'suggestion-actions' }, [
        el('button', {
          class: 'btn ghost small', type: 'button', text: '삭제',
          onclick: function (event) { askSuggestionPin(item, event.currentTarget); }
        })
      ]));
    }
    return card;
  }

  function renderSuggestionList(wrap, items, adminMode) {
    clear(wrap);
    if (!items || !items.length) {
      wrap.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '아직 남겨진 건의가 없습니다.' }),
        el('p', { class: 'hint', text: '위 칸에 불편했던 점을 적어 첫 건의를 남겨 주세요. 관리진이 확인하고 답변을 답니다.' })
      ]));
      return;
    }
    items.forEach(function (item) { wrap.appendChild(suggestionCard(item, adminMode)); });
  }

  function renderSuggestions() {
    renderSuggestionSummary();
    var wrap = $('suggestion-list');
    if (!wrap) return;
    renderSuggestionList(wrap, state.suggestions || [], !!state.adminPin);
  }

  function submitSuggestion(event) {
    event.preventDefault();
    var contentBox = $('suggestion-content');
    var pinBox = $('suggestion-pin');
    var content = contentBox ? String(contentBox.value || '') : '';
    var pin = pinBox ? String(pinBox.value || '').replace(/[^0-9]/g, '') : '';
    if (!content.trim()) { toast('건의 내용을 적어 주세요.', true); return; }
    if (pin && pin.length !== 4) { toast('삭제용 PIN은 4자리 숫자로 적어 주세요.', true); return; }
    var button = event.target.querySelector('button[type=submit]');
    if (button) button.disabled = true;
    post('/guild/api/suggestion', { content: content, cancel_pin: pin }).then(function (data) {
      if (contentBox) contentBox.value = '';
      if (pinBox) pinBox.value = '';
      applySuggestionList(data);
      toast(data.message || '건의를 남겼습니다.');
    }).catch(function (error) {
      handleError(error);
    }).then(function () { if (button) button.disabled = false; });
  }

  function askSuggestionPin(item, button) {
    openModal('건의 삭제', function (body) {
      body.appendChild(el('p', {
        class: 'slot-summary',
        text: '#' + item.id + '번 건의를 삭제하려면 남길 때 적은 4자리 PIN을 입력해 주세요.'
      }));
      body.appendChild(field('삭제용 4자리 PIN', pinInput('숫자 4자리', 4)));
    }, '삭제', function (okButton) {
      var box = $('modal-body').querySelector('input[type=password]');
      var pin = box ? String(box.value || '').trim() : '';
      if (!/^\d{4}$/.test(pin)) { toast('삭제용 PIN은 4자리 숫자예요.', true); return; }
      okButton.disabled = true;
      post('/guild/api/suggestion/delete', { id: item.id, pin: pin }).then(function (data) {
        closeModal();
        applySuggestionList(data);
        toast(data.message || '건의를 삭제했습니다.');
      }).catch(function (error) { okButton.disabled = false; handleError(error); });
    });
  }

  function saveSuggestionAdmin(item, status, reply, button) {
    if (button) button.disabled = true;
    post('/guild/api/admin', {
      action: 'suggestion_update', pin: state.adminPin, id: item.id,
      status: status, reply: reply == null ? '' : reply
    }).then(function (data) {
      applySuggestionList(data);
      toast(data.message || '건의 상태·답변을 저장했습니다.');
    }).catch(function (error) {
      if (error && error.status === 403) { state.adminPin = null; renderSession(); }
      handleError(error);
    }).then(function () { if (button) button.disabled = false; });
  }

  function deleteSuggestionAdmin(item, button) {
    if (!window.confirm('#' + item.id + '번 건의를 삭제할까요?\n\n모두에게 보이던 건의가 목록에서 사라집니다.')) return;
    if (button) button.disabled = true;
    post('/guild/api/admin', { action: 'suggestion_delete', pin: state.adminPin, id: item.id }).then(function (data) {
      applySuggestionList(data);
      toast(data.message || '건의를 삭제했습니다.');
    }).catch(function (error) {
      if (error && error.status === 403) { state.adminPin = null; renderSession(); }
      handleError(error);
    }).then(function () { if (button) button.disabled = false; });
  }

  // ------------------------------------------------------------- 관리진
  function openAdminModal() {
    if (state.adminPin) { switchTab('admin'); return; }
    var admin = (state.session && state.session.admin) || {};
    if (admin.needs_setup) { openAdminSetupModal(); return; }
    openModal('관리진 PIN', function (body) {
      body.appendChild(el('p', {
        class: 'slot-summary',
        text: admin.source === 'MINIAPP_API_TOKEN'
          ? '관리진 PIN은 서버의 MINIAPP_API_TOKEN 값입니다. 한 번 열고 관리진 탭에서 숫자 PIN으로 바꿔 두면 편합니다.'
          : '관리진 PIN을 입력하면 공지 문구와 장부 상환 완료를 관리할 수 있습니다.'
      }));
      var input = el('input', { type: 'password', placeholder: '관리진 PIN', autocomplete: 'off' });
      body.appendChild(field('관리진 PIN', input));
    }, '열기', function (button) {
      var pin = $('modal-body').querySelector('input[type=password]').value;
      button.disabled = true;
      post('/guild/api/admin', { action: 'verify', pin: pin }).then(function () {
        state.adminPin = pin;
        closeModal();
        renderSession();
        renderLedger();
        renderSuggestions();
        renderCalendar();
        if (state.detail) renderShopDetail();
        switchTab('admin');
        toast('관리진 모드를 열었습니다.');
      }).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function openAdminSetupModal() {
    openModal('관리진 PIN 정하기', function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: '아직 관리진 PIN이 없습니다. 지금 숫자 PIN을 정하면 이 사이트의 관리진 기능이 열립니다.' }));
      body.appendChild(field('새 관리진 PIN (4~20자리)', pinInput('숫자 PIN', 20)));
    }, 'PIN 저장', function (button) {
      var pin = $('modal-body').querySelector('input[type=password]').value;
      button.disabled = true;
      post('/guild/api/admin', { action: 'set_pin', new_pin: pin }).then(function (data) {
        state.adminPin = pin;
        if (data.settings) state.session.settings = data.settings;
        if (data.admin) state.session.admin = data.admin;
        closeModal();
        renderSession();
        renderLedger();
        renderSuggestions();
        if (state.detail) renderShopDetail();
        switchTab('admin');
        toast(data.message || '관리진 PIN을 저장했습니다.');
      }).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function saveAdminPin(button) {
    var pin = $('new-admin-pin').value;
    if (!pin) { toast('새 PIN을 입력해 주세요.', true); return; }
    button.disabled = true;
    post('/guild/api/admin', { action: 'set_pin', pin: state.adminPin, new_pin: pin }).then(function (data) {
      state.adminPin = pin;
      $('new-admin-pin').value = '';
      if (data.settings) state.session.settings = data.settings;
      if (data.admin) state.session.admin = data.admin;
      renderSession();
      toast(data.message || '관리진 PIN을 바꿨습니다.');
    }).catch(function (error) { handleError(error); }).then(function () { button.disabled = false; });
  }

  function runDiagnose(button) {
    if (!state.adminPin) { openAdminModal(); return; }
    var node = $('diag-result');
    button.disabled = true;
    node.classList.remove('hidden');
    node.textContent = '확인 중…';
    post('/guild/api/admin', { action: 'diagnose', pin: state.adminPin }).then(function (data) {
      var info = data.diagnose || {};
      node.textContent = [
        '채널 ' + (info.channel_id || '-') + ' · 최근 메시지 ' + (info.messages || 0) + '개',
        '봇이 쓴 메시지 ' + (info.bot_messages || 0) + '개 · FORGE_LOG ' + (info.forge_logs || 0) + ' · LEDGER_LOG ' + (info.ledger_logs || 0),
        '메모리: 상점 ' + (info.shop_memory || 0) + ' · 장부 ' + (info.ledger_memory || 0) + ' · 휴가 ' + (info.exempt_memory || 0) + ' · 통화기록 ' + (info.voice_cache || 0) + '일',
        '최근 상점 로그: ' + ((info.forge_actions || []).join(', ') || '없음'),
        info.error ? ('오류: ' + info.error) : '오류 없음'
      ].join('\n');
    }).catch(function (error) {
      node.textContent = (error && error.message) || '진단에 실패했습니다.';
      if (error && error.status === 403) { state.adminPin = null; renderSession(); }
    }).then(function () { button.disabled = false; });
  }

  function openResyncModal() {
    if (!state.adminPin) { openAdminModal(); return; }
    openModal('DB 동기화 다시 실행', function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: '#DB 채널의 기록을 다시 읽어 상점·장부·휴가 상태를 새로 맞춥니다. 잠시 걸릴 수 있어요.' }));
    }, '실행', function (button) {
      var node = $('diag-result');
      button.disabled = true;
      post('/guild/api/admin', { action: 'resync', pin: state.adminPin }).then(function (data) {
        var r = data.resync || {};
        closeModal();
        node.classList.remove('hidden');
        node.textContent = r.ok
          ? ('동기화 완료 · 상점 ' + r.shops + ' · 시간대 ' + r.slots + ' · 물품 ' + r.items + ' · 예약 ' + r.reservations + ' · 장부 ' + r.ledger + ' · 휴가 ' + r.exempt)
          : ('동기화 실패: ' + (r.error || '알 수 없는 오류') + (r.trace ? '\n' + r.trace : ''));
        toast(r.ok ? 'DB 동기화를 다시 실행했습니다.' : '동기화에 실패했습니다.', !r.ok);
        return loadShops().then(reloadSnapshot);
      }).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function submitNotice(event) {
    event.preventDefault();
    if (!state.adminPin) { openAdminModal(); return; }
    var button = event.target.querySelector('button[type=submit]');
    button.disabled = true;
    post('/guild/api/admin', { action: 'notice', pin: state.adminPin, notice: $('set-notice').value }).then(function (data) {
      toast(data.message || '공지 문구를 저장했습니다.');
      if (data.settings) {
        state.session.settings = data.settings;
        renderSession();
      }
    }).catch(function (error) {
      if (error && error.status === 403) { state.adminPin = null; renderSession(); }
      handleError(error);
    }).then(function () { button.disabled = false; });
  }

  // ------------------------------------------------------------- 📅 길드 일정
  // 대장장이 상점 색 — 서버(forge_color_map)가 0~9 번호를 주고, 화면은 .fc-N 클래스로 칠한다.
  var FORGE_COLOR_COUNT = 10;
  var CAL_KIND_ICON = { scrim: '⚔️', party: '🎉', event: '🏰' };
  var CAL_KIND_LABEL = { scrim: '내전', party: '파티 모집', event: '길드 행사' };
  var CAL_CELL_MAX = 5;

  function calState() {
    if (!state.cal) state.cal = { month: '', data: null, selected: '', hidden: {} };
    return state.cal;
  }

  function addDays(value, days) {
    var parts = String(value).split('-');
    var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]) + days);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  }

  function shiftMonth(month, delta) {
    var parts = String(month).split('-');
    var d = new Date(Number(parts[0]), Number(parts[1]) - 1 + delta, 1);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1);
  }

  function daysBetween(a, b) {
    var pa = String(a).split('-');
    var pb = String(b).split('-');
    var da = Date.UTC(Number(pa[0]), Number(pa[1]) - 1, Number(pa[2]));
    var db = Date.UTC(Number(pb[0]), Number(pb[1]) - 1, Number(pb[2]));
    return Math.round((db - da) / 86400000);
  }

  function forgeColorClass(index) {
    return 'fc-' + ((Number(index) || 0) % FORGE_COLOR_COUNT);
  }

  function loadCalendar(month) {
    var cal = calState();
    var target = month || cal.month || '';
    return api('/guild/api/calendar' + (target ? '?month=' + encodeURIComponent(target) : '')).then(function (data) {
      applyCalendar(data);
    }).catch(function (error) {
      if (isUpdatingSession(state.session)) return;
      handleError(error);
    });
  }

  function applyCalendar(data) {
    if (!data) return;
    var cal = calState();
    cal.data = data;
    cal.month = data.month;
    var range = data.range || {};
    if (!cal.selected || cal.selected < range.start || cal.selected > range.end) {
      cal.selected = String(data.today || '').slice(0, 7) === data.month ? data.today : data.month + '-01';
    }
    renderCalendar();
  }

  function calVisible(key) {
    return !calState().hidden[key];
  }

  function calEventsOn(date) {
    var data = calState().data || {};
    return (data.events || []).filter(function (row) {
      return row.date === date && calVisible(row.kind);
    });
  }

  function calForgeOn(date) {
    var data = calState().data || {};
    return (data.forge || []).filter(function (row) {
      return row.date === date && calVisible('forge') && calVisible('shop:' + row.shop_id);
    });
  }

  function calVacationsOn(date) {
    var data = calState().data || {};
    if (!calVisible('vac')) return [];
    return (data.vacations || []).filter(function (row) {
      var start = row.start || data.today || '';
      return start <= date && date <= (row.until || '');
    });
  }

  function calTimeRange(row) {
    if (!row.start) return row.time_text || '시간 미정';
    return row.start + (row.end ? '~' + row.end : '');
  }

  function calHourLabel(value) {
    var text = String(value || '');
    return text.slice(3) === '00' ? String(Number(text.slice(0, 2))) + '시' : text;
  }

  function calendarLegend() {
    var cal = calState();
    var data = cal.data || {};
    var wrap = el('div', { class: 'cal-legend' });
    var allOn = !Object.keys(cal.hidden).some(function (key) { return cal.hidden[key]; });
    wrap.appendChild(el('button', {
      class: 'chip' + (allOn ? ' active' : ''), type: 'button', text: '전체',
      onclick: function () { cal.hidden = {}; renderCalendar(); }
    }));
    function toggle(key, label, dotClass) {
      wrap.appendChild(el('button', {
        class: 'chip cal-toggle' + (calVisible(key) ? '' : ' off'), type: 'button',
        dataset: { key: key },
        onclick: function () { cal.hidden[key] = !cal.hidden[key]; renderCalendar(); }
      }, [el('span', { class: 'cal-dot ' + dotClass }), label]));
    }
    toggle('scrim', '내전', 'k-scrim');
    toggle('party', '파티 모집', 'k-party');
    toggle('event', '길드 행사', 'k-event');
    toggle('vac', '🏖️ 휴가자', 'k-vac');
    if ((data.rules || []).length) toggle('fixed', '🔁 고정 일정', 'k-party');
    var shops = data.forge_shops || [];
    if (shops.length) {
      toggle('forge', '🔨 대장간 전체', 'k-forge');
      shops.forEach(function (shop) {
        if (shop.closed) return;
        toggle('shop:' + shop.id, shop.name, forgeColorClass(shop.color));
      });
    }
    return wrap;
  }

  function calendarCell(date, data) {
    var cal = calState();
    var inMonth = date.slice(0, 7) === data.month;
    var classes = ['cal-cell'];
    if (!inMonth) classes.push('out');
    if (date < data.today) classes.push('past');
    if (date === data.today) classes.push('today');
    if (date === cal.selected) classes.push('sel');
    var events = calEventsOn(date);
    var forge = calForgeOn(date);
    var vacs = calVacationsOn(date);
    var head = el('div', { class: 'cal-cell-head' }, [
      el('span', { class: 'cal-num', text: String(Number(date.slice(8))) }),
      vacs.length ? el('span', { class: 'cal-vac', title: '휴가 ' + vacs.length + '명', text: '🏖️' + vacs.length }) : null
    ]);
    var pills = [];
    // 🔁 고정(요일 반복) 일정은 칸을 다 차지하지 않게 제목별로 한 줄로 묶는다 — '🔁 카사카 15·21시'.
    var fixed = [];
    var fixedByTitle = {};
    events = events.filter(function (row) {
      if (!row.rule_id) return true;
      if (!calVisible('fixed')) return false;
      var key = row.kind + '|' + row.title;
      if (!fixedByTitle[key]) {
        fixedByTitle[key] = { kind: row.kind, title: row.title, hours: [], parties: 0 };
        fixed.push(fixedByTitle[key]);
      }
      fixedByTitle[key].hours.push(calHourLabel(row.start).replace('시', ''));
      fixedByTitle[key].parties += (row.parties || []).length;
      return false;
    });
    events.forEach(function (row) {
      pills.push(el('span', {
        class: 'cal-pill k-' + row.kind + (row.source === 'discord' ? ' from-discord' : ''),
        title: row.title,
        text: (row.start ? calHourLabel(row.start) + ' ' : '') + row.title + ((row.parties || []).length ? ' · ' + row.parties.length + '파티' : '')
      }));
    });
    forge.forEach(function (row) {
      pills.push(el('span', {
        class: 'cal-pill forge ' + forgeColorClass(row.color),
        title: row.shop_name + ' ' + row.start + '~' + row.end,
        // 시간을 먼저 쓰고 상점 이름은 뒤에 — 칸이 좁으면 이름이 말줄임되고, 색으로도 구분된다.
        text: '🔨 ' + calHourLabel(row.start) + '~' + calHourLabel(row.end) + ' ' + row.shop_name
      }));
    });
    fixed.forEach(function (group) {
      var hours = group.hours.join('·') + (/^\d+$/.test(group.hours[group.hours.length - 1]) ? '시' : '');
      pills.push(el('span', {
        class: 'cal-pill fixed k-' + group.kind,
        title: group.title + ' ' + hours,
        text: '🔁 ' + group.title + ' ' + hours + (group.parties ? ' · ' + group.parties + '파티' : '')
      }));
    });
    var cell = el('button', {
      class: classes.join(' '), type: 'button', dataset: { date: date },
      'aria-label': dateLabel(date),
      onclick: function () { cal.selected = date; renderCalendar(); }
    }, [head]);
    pills.slice(0, CAL_CELL_MAX).forEach(function (pill) { cell.appendChild(pill); });
    if (pills.length > CAL_CELL_MAX) {
      cell.appendChild(el('span', { class: 'cal-more', text: '+' + (pills.length - CAL_CELL_MAX) + '개 더' }));
    }
    return cell;
  }

  function calendarGrid(data) {
    var grid = el('div', { class: 'cal-grid' });
    ['월', '화', '수', '목', '금', '토', '일'].forEach(function (name, idx) {
      grid.appendChild(el('div', { class: 'cal-dow' + (idx === 5 ? ' sat' : idx === 6 ? ' sun' : ''), text: name }));
    });
    var range = data.range || {};
    var date = range.start;
    var guard = 0;
    while (date && date <= range.end && guard < 42) {
      grid.appendChild(calendarCell(date, data));
      date = addDays(date, 1);
      guard += 1;
    }
    return grid;
  }

  function calPeopleLine(row) {
    var wrap = el('div', { class: 'cal-people' });
    (row.joined || []).forEach(function (name) { wrap.appendChild(el('span', { text: name })); });
    (row.waiting || []).forEach(function (name) { wrap.appendChild(el('span', { class: 'wait', text: '대기 · ' + name })); });
    return wrap.childNodes.length ? wrap : null;
  }

  function calPartyList(row) {
    var wrap = el('div', { class: 'cal-parties' });
    var parties = row.parties || [];
    var data = calState().data || {};
    var open = row.date >= (data.today || '');
    if (!parties.length) {
      wrap.appendChild(el('p', { class: 'hint', text: '아직 열린 파티가 없어요. "+ 새 파티 열기"로 파티장이 되어 보세요.' }));
      return wrap;
    }
    parties.forEach(function (party) {
      var head = el('div', { class: 'cal-party-head' }, [
        el('b', { text: party.no + '파티' }),
        el('span', { class: 'cal-party-count' + (party.full ? ' full' : ''), text: party.count + ' / ' + row.party_size }),
        open && !party.full ? el('button', {
          class: 'btn small', type: 'button', text: '참가',
          onclick: function () { openCalJoinModal(row, false, party.no); }
        }) : (party.full ? el('span', { class: 'cal-party-full', text: '모집 완료' }) : null)
      ]);
      var names = el('div', { class: 'cal-people' });
      (party.members || []).forEach(function (name, idx) {
        names.appendChild(el('span', { class: idx === 0 ? 'leader' : '', text: (idx === 0 ? '👑 ' : '') + name }));
      });
      wrap.appendChild(el('div', { class: 'cal-party' + (party.full ? ' full' : '') }, [head, names]));
    });
    return wrap;
  }

  function calEventCard(row) {
    var joined = (row.joined || []).length;
    var cap = Number(row.capacity) || 0;
    var head = el('div', { class: 'cal-ecard-head' }, [
      el('span', { class: 'cal-ecard-title', text: (CAL_KIND_ICON[row.kind] || '📌') + ' ' + row.title }),
      row.source === 'discord'
        ? el('span', { class: 'badge-discord', text: '디스코드 모집' })
        : el('span', { class: 'badge-kind k-' + row.kind, text: CAL_KIND_LABEL[row.kind] || '' })
    ]);
    var meta = [calTimeRange(row)];
    if (row.place) meta.push(row.place);
    if (row.host) meta.push('모집: ' + row.host);
    if (row.repeat_label) meta.push('🔁 ' + row.repeat_label);
    else if (row.series) meta.push('매주 반복');
    var card = el('div', { class: 'cal-ecard k-' + row.kind }, [
      head,
      el('div', { class: 'cal-ecard-meta', text: meta.join(' · ') })
    ]);
    if (row.desc) card.appendChild(el('p', { class: 'cal-ecard-desc', text: row.desc }));
    var partyMode = Number(row.party_size) > 0 && row.source !== 'discord';
    var countText = partyMode
      ? '파티 ' + (row.parties || []).length + '개 · ' + joined + '명 (파티당 최대 ' + row.party_size + '명)'
      : (cap ? '참가 ' + joined + ' / ' + cap : '참가 ' + joined + '명');
    if ((row.waiting || []).length) countText += ' · 대기 ' + row.waiting.length;
    card.appendChild(el('div', { class: 'cal-count', text: countText }));
    if (partyMode) card.appendChild(calPartyList(row));
    if (cap && !partyMode) {
      var bar = el('div', { class: 'cal-bar' });
      var fill = el('i');
      // CSP(style-src 'self') 때문에 style 속성 대신 CSSOM 으로 폭을 정한다.
      fill.style.width = Math.min(100, Math.round(joined * 100 / cap)) + '%';
      bar.appendChild(fill);
      card.appendChild(bar);
    }
    var people = partyMode ? null : calPeopleLine(row);
    if (people) card.appendChild(people);
    var data = calState().data || {};
    var actions = el('div', { class: 'form-actions cal-actions' });
    if (row.source === 'discord') {
      actions.appendChild(el('span', { class: 'hint', text: row.closed ? '모집이 마감되었습니다.' : '참가는 디스코드 모집 글의 버튼으로 해 주세요.' }));
    } else if (row.date >= (data.today || '') && partyMode) {
      actions.appendChild(el('button', {
        class: 'btn primary small', type: 'button', text: '+ 새 파티 열기',
        onclick: function () { openCalJoinModal(row, false, 'new'); }
      }));
      if (joined) {
        actions.appendChild(el('button', {
          class: 'btn ghost small', type: 'button', text: '참가 취소',
          onclick: function () { openCalLeaveModal(row); }
        }));
      }
    } else if (row.date >= (data.today || '')) {
      actions.appendChild(el('button', {
        class: 'btn primary small', type: 'button', text: row.full ? '⏳ 대기 신청' : '🙋 참가',
        onclick: function () { openCalJoinModal(row, row.full); }
      }));
      if (!row.full) {
        actions.appendChild(el('button', {
          class: 'btn ghost small', type: 'button', text: '대기',
          onclick: function () { openCalJoinModal(row, true); }
        }));
      }
      if (joined || (row.waiting || []).length) {
        actions.appendChild(el('button', {
          class: 'btn ghost small', type: 'button', text: '참가 취소',
          onclick: function () { openCalLeaveModal(row); }
        }));
      }
    }
    if (state.adminPin && row.source !== 'discord') {
      actions.appendChild(el('button', {
        class: 'btn ghost small danger', type: 'button', text: '삭제',
        onclick: function () { openCalDeleteModal(row); }
      }));
    }
    if (actions.childNodes.length) card.appendChild(actions);
    return card;
  }

  function calForgeRow(row) {
    var left = Math.max(0, (Number(row.total_minutes) || 0) - (Number(row.booked_minutes) || 0));
    return el('button', {
      class: 'cal-forge-row', type: 'button',
      onclick: function () {
        switchTab('shops');
        openShop(row.shop_id).catch(handleError);
      }
    }, [
      el('span', { class: 'cal-dot ' + forgeColorClass(row.color) }),
      el('b', { text: row.shop_name }),
      el('span', { text: row.start + '~' + row.end }),
      el('span', { class: 'cal-forge-left', text: left ? '남은 ' + duration(left) : '예약 마감' })
    ]);
  }

  function duration(minutes) {
    var h = Math.floor(minutes / 60);
    var m = minutes % 60;
    return (h ? h + '시간' : '') + (h && m ? ' ' : '') + (m ? m + '분' : '');
  }

  function calendarSide(data) {
    var cal = calState();
    var date = cal.selected;
    var events = calEventsOn(date);
    var forge = calForgeOn(date);
    var vacs = calVacationsOn(date);
    var side = el('aside', { class: 'cal-side' });
    var day = el('div', { class: 'cal-card' });
    var summary = [];
    var diff = daysBetween(data.today, date);
    if (diff === 0) summary.push('오늘');
    else if (diff === 1) summary.push('내일');
    summary.push('일정 ' + events.length + '개');
    if (forge.length) summary.push('대장간 ' + forge.length + '곳');
    if (vacs.length) summary.push('휴가 ' + vacs.length + '명');
    day.appendChild(el('h3', { class: 'cal-side-title', text: dateLabel(date) }));
    day.appendChild(el('p', { class: 'cal-side-sub', text: summary.join(' · ') }));
    if (!events.length && !forge.length && !vacs.length) {
      day.appendChild(el('p', { class: 'hint', text: '이 날은 아직 일정이 없습니다.' }));
    }
    events.forEach(function (row) { day.appendChild(calEventCard(row)); });
    if (forge.length) {
      var box = el('div', { class: 'cal-forge-box' }, [el('p', { class: 'cal-box-label', text: '🔨 열린 대장간 (눌러서 예약)' })]);
      forge.forEach(function (row) { box.appendChild(calForgeRow(row)); });
      day.appendChild(box);
    }
    if (vacs.length) {
      day.appendChild(el('p', {
        class: 'cal-vac-line',
        text: '🏖️ 휴가: ' + vacs.map(function (row) { return row.name; }).join(', ')
      }));
    }
    side.appendChild(day);

    var upcoming = (data.upcoming || []).filter(function (row) { return calVisible(row.kind); });
    var up = el('div', { class: 'cal-card' }, [el('h3', { class: 'cal-side-title', text: '⏳ 다가오는 일정' })]);
    if (!upcoming.length) up.appendChild(el('p', { class: 'hint', text: '30일 안에 잡힌 일정이 없습니다.' }));
    var list = el('ul', { class: 'cal-up' });
    upcoming.forEach(function (row) {
      var dd = daysBetween(data.today, row.date);
      list.appendChild(el('li', {
        onclick: function () {
          cal.selected = row.date;
          if (row.date.slice(0, 7) !== cal.month) loadCalendar(row.date.slice(0, 7)); else renderCalendar();
        }
      }, [
        el('span', { class: 'cal-dday k-' + row.kind, text: dd === 0 ? 'D-DAY' : 'D-' + dd }),
        el('div', {}, [
          el('b', { text: row.title }),
          el('span', { class: 'cal-up-meta', text: chipDate(row.date) + ' ' + calTimeRange(row) + ((row.capacity ? ' · ' + (row.joined || []).length + '/' + row.capacity : '')) })
        ])
      ]));
    });
    up.appendChild(list);
    side.appendChild(up);

    var undated = data.undated_recruits || [];
    if (undated.length) {
      var box2 = el('div', { class: 'cal-card' }, [
        el('h3', { class: 'cal-side-title', text: '📣 날짜 미정 모집' }),
        el('p', { class: 'cal-side-sub', text: '디스코드 모집 글의 시간 칸에서 날짜를 읽지 못한 모집입니다.' })
      ]);
      undated.forEach(function (row) {
        box2.appendChild(el('div', { class: 'cal-undated' }, [
          el('b', { text: (CAL_KIND_ICON[row.kind] || '') + ' ' + row.title }),
          el('span', { text: (row.time_text || '시간 미정') + ' · ' + (row.joined || []).length + '/' + (row.capacity || '?') })
        ]));
      });
      side.appendChild(box2);
    }
    return side;
  }

  function renderCalendar() {
    var wrap = $('calendar-view');
    if (!wrap) return;
    var cal = calState();
    var data = cal.data;
    var addBtn = $('cal-add');
    if (addBtn) addBtn.classList.toggle('hidden', !state.adminPin);
    clear(wrap);
    if (!data) {
      wrap.appendChild(el('div', { class: 'empty' }, [el('p', { text: '불러오는 중…' })]));
      return;
    }
    var parts = String(data.month).split('-');
    var main = el('div', { class: 'cal-card cal-main' }, [
      el('div', { class: 'cal-top' }, [
        el('div', { class: 'cal-nav' }, [
          el('button', { class: 'btn ghost small', type: 'button', text: '◀', 'aria-label': '이전 달', onclick: function () { loadCalendar(shiftMonth(data.month, -1)); } }),
          el('button', { class: 'btn ghost small', type: 'button', text: '오늘', onclick: function () { cal.selected = ''; loadCalendar(String(data.today).slice(0, 7)); } }),
          el('button', { class: 'btn ghost small', type: 'button', text: '▶', 'aria-label': '다음 달', onclick: function () { loadCalendar(shiftMonth(data.month, 1)); } })
        ]),
        el('h3', { class: 'cal-month', text: parts[0] + '년 ' + Number(parts[1]) + '월' }),
        data.discord === false ? el('span', { class: 'cal-offline', text: '디스코드 연결 대기 중 · 휴가·모집은 잠시 뒤에 보여요' }) : null
      ]),
      calendarLegend(),
      calendarGrid(data)
    ]);
    wrap.appendChild(el('div', { class: 'cal-wrap' }, [main, calendarSide(data)]));
  }

  function openCalJoinModal(row, wait, party) {
    var newParty = party === 'new';
    var title = newParty ? '👑 새 파티 열기' : (party ? '🙋 ' + party + '파티 참가' : (wait ? '⏳ 대기 신청' : '🙋 참가 신청'));
    openModal(title, function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: row.title + ' · ' + dateLabel(row.date) + ' ' + calTimeRange(row) }));
      if (newParty) body.appendChild(el('p', { class: 'hint', text: '새 파티를 열면 내가 파티장이 돼요. 파티당 최대 ' + row.party_size + '명까지 들어올 수 있어요.' }));
      body.appendChild(field('닉네임', textInput('게임/디스코드 닉네임', '', 20)));
      body.appendChild(field('취소용 PIN (4자리)', pinInput('숫자 4자리', 4), '참가를 취소할 때 이 PIN이 필요해요.'));
    }, newParty ? '파티 열기' : (wait ? '대기 신청' : '참가하기'), function (button) {
      var body = $('modal-body');
      var name = valueOf(body, 'input[type=text]');
      var pin = valueOf(body, 'input[type=password]');
      if (!name) { toast('닉네임을 적어 주세요.', true); return; }
      if (!/^\d{4}$/.test(pin)) { toast('취소용 PIN은 4자리 숫자로 적어 주세요.', true); return; }
      button.disabled = true;
      var payload = { id: row.id, user_name: name, pin: pin, wait: !!wait, month: calState().month };
      if (party) payload.party = String(party);
      post('/guild/api/calendar/join', payload).then(function (data) {
        closeModal();
        if (data.calendar) applyCalendar(data.calendar);
        var ev = data.event || {};
        if (ev.leader) toast(ev.party + '파티를 열었습니다. 내가 파티장이에요.');
        else if (ev.party) toast(ev.party + '파티에 참가했습니다.');
        else toast(ev.wait ? '대기 명단에 올렸습니다. 자리가 나면 자동으로 참가로 바뀌어요.' : (data.message || '참가 신청했습니다.'));
      }).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function openCalLeaveModal(row) {
    openModal('참가 취소', function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: row.title + ' · ' + dateLabel(row.date) }));
      body.appendChild(field('닉네임', textInput('참가할 때 적은 닉네임', '', 20)));
      body.appendChild(field('취소용 PIN (4자리)', pinInput('숫자 4자리', 4)));
    }, '참가 취소', function (button) {
      var body = $('modal-body');
      var name = valueOf(body, 'input[type=text]');
      var pin = valueOf(body, 'input[type=password]');
      if (!name || !pin) { toast('닉네임과 PIN을 적어 주세요.', true); return; }
      button.disabled = true;
      post('/guild/api/calendar/leave', { id: row.id, user_name: name, pin: pin, month: calState().month }).then(function (data) {
        closeModal();
        if (data.calendar) applyCalendar(data.calendar);
        toast(data.message || '참가를 취소했습니다.');
      }).catch(function (error) { button.disabled = false; handleError(error); });
    });
  }

  function openCalRuleDeleteModal(row) {
    openModal('반복 일정 삭제', function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: row.title + ' · ' + dateLabel(row.date) + ' ' + row.start + ' (' + (row.repeat_label || '반복') + ')' }));
      body.appendChild(el('label', { class: 'check-line' }, [
        el('input', { type: 'radio', name: 'cal-del-scope', value: 'one', checked: 'checked' }), ' 이 날 이 시각만 빼기'
      ]));
      body.appendChild(el('label', { class: 'check-line' }, [
        el('input', { type: 'radio', name: 'cal-del-scope', value: 'all' }), ' 반복 일정 전체 지우기 (모든 요일·시각)'
      ]));
    }, '삭제', function (button) {
      var picked = $('modal-body').querySelector('input[name=cal-del-scope]:checked');
      var scope = picked ? picked.value : 'one';
      button.disabled = true;
      post('/guild/api/admin', { action: 'cal_rule_delete', pin: state.adminPin, id: row.id, scope: scope, month: calState().month }).then(function (data) {
        closeModal();
        if (data.calendar) applyCalendar(data.calendar);
        toast(data.message || '삭제했습니다.');
      }).catch(function (error) {
        button.disabled = false;
        if (error && error.status === 403) { state.adminPin = null; renderSession(); }
        handleError(error);
      });
    });
  }

  function openCalDeleteModal(row) {
    if (row.rule_id) { openCalRuleDeleteModal(row); return; }
    openModal('일정 삭제', function (body) {
      body.appendChild(el('p', { class: 'slot-summary', text: row.title + ' · ' + dateLabel(row.date) + ' 일정을 지웁니다.' }));
      if (row.series) {
        body.appendChild(el('label', { class: 'check-line' }, [
          el('input', { type: 'checkbox', id: 'cal-del-series' }),
          ' 이 날 이후 반복 일정도 함께 지우기'
        ]));
      }
    }, '삭제', function (button) {
      var series = !!($('cal-del-series') && $('cal-del-series').checked);
      button.disabled = true;
      post('/guild/api/admin', { action: 'cal_delete', pin: state.adminPin, id: row.id, series: series, month: calState().month }).then(function (data) {
        closeModal();
        if (data.calendar) applyCalendar(data.calendar);
        toast(data.message || '일정을 삭제했습니다.');
      }).catch(function (error) {
        button.disabled = false;
        if (error && error.status === 403) { state.adminPin = null; renderSession(); }
        handleError(error);
      });
    });
  }

  function calPickedWeekdays() {
    var out = [];
    Array.prototype.forEach.call(document.querySelectorAll('#cal-weekdays .cal-day.active'), function (chip) {
      out.push(Number(chip.dataset.day));
    });
    return out;
  }

  function syncCalRepeat() {
    var on = calPickedWeekdays().length > 0;
    var weeksField = $('cal-weeks-field');
    if (weeksField) weeksField.classList.toggle('hidden', !on);
    var dateLabel = $('cal-date') && $('cal-date').closest ? $('cal-date').closest('.field') : null;
    var label = dateLabel ? dateLabel.querySelector('.field-label') : null;
    if (label) label.textContent = on ? '시작 날짜' : '날짜';
  }

  function openCalCreateModal() {
    if (!state.adminPin) { openAdminModal(); return; }
    var cal = calState();
    var defaultDate = cal.selected && cal.data && cal.selected >= cal.data.today ? cal.selected : ((cal.data && cal.data.today) || todayStr());
    openModal('📅 일정 추가', function (body) {
      var kind = select([
        { value: 'event', label: '🏰 길드 행사' },
        { value: 'scrim', label: '⚔️ 내전' },
        { value: 'party', label: '🎉 파티 모집' }
      ]);
      kind.id = 'cal-kind';
      body.appendChild(field('종류', kind));
      var title = textInput('예: 연말 길드 보스전', '', 40);
      title.id = 'cal-title';
      body.appendChild(field('제목', title));
      var date = el('input', { type: 'date', id: 'cal-date', value: defaultDate });
      var start = el('input', { type: 'time', id: 'cal-start', value: '21:00' });
      var end = el('input', { type: 'time', id: 'cal-end', value: '' });
      body.appendChild(el('div', { class: 'form-row' }, [field('날짜', date), field('시작', start), field('끝 (선택)', end)]));
      // 🔁 요일 반복 — 요일을 하나라도 고르면 '매주 그 요일' 반복 일정이 된다(안 고르면 그 날 하루만).
      var dayWrap = el('div', { class: 'cal-weekdays', id: 'cal-weekdays' });
      ['월', '화', '수', '목', '금', '토', '일'].forEach(function (name, idx) {
        dayWrap.appendChild(el('button', {
          class: 'chip cal-day', type: 'button', text: name, dataset: { day: String(idx) },
          onclick: function (event) { event.currentTarget.classList.toggle('active'); syncCalRepeat(); }
        }));
      });
      body.appendChild(field('반복 요일 (선택)', dayWrap, '요일을 고르면 매주 그 요일마다 반복돼요. 안 고르면 위 날짜 하루만.'));
      var extra = el('div', { class: 'cal-extra-starts', id: 'cal-extra-starts' });
      var addStart = el('button', {
        class: 'btn ghost small', type: 'button', text: '+ 시작 시간 추가',
        onclick: function () {
          if (extra.querySelectorAll('input').length >= 3) { toast('하루 시작 시간은 4개까지예요.', true); return; }
          var input = el('input', { type: 'time', class: 'cal-start-extra', value: '' });
          var remove = el('button', { class: 'btn ghost small', type: 'button', text: '✕', 'aria-label': '이 시간 빼기' });
          var line = el('div', { class: 'cal-extra-line' }, [input, remove]);
          remove.addEventListener('click', function () { extra.removeChild(line); });
          extra.appendChild(line);
          input.focus();
        }
      });
      body.appendChild(field('같은 날 다른 시작 시간 (선택)', el('div', {}, [extra, addStart]), '예: 15:00 · 21:00 처럼 하루 두 번이면 시간을 하나 더 추가하세요.'));
      var weeks = select([
        { value: '0', label: '계속 (끝 없음)' },
        { value: '4', label: '4주 동안' },
        { value: '8', label: '8주 동안' },
        { value: '12', label: '12주 동안' },
        { value: '26', label: '26주 동안' }
      ]);
      weeks.id = 'cal-weeks';
      var capacity = numberInput('비우면 제한 없음', '', 1, 200);
      capacity.id = 'cal-capacity';
      var partySize = numberInput('예: 4', '', 2, 50);
      partySize.id = 'cal-party-size';
      kind.addEventListener('change', function () {
        if (kind.value === 'party' && !partySize.value) partySize.value = '4';
      });
      var weeksField = field('반복 기간', weeks);
      weeksField.id = 'cal-weeks-field';
      weeksField.classList.add('hidden');
      body.appendChild(el('div', { class: 'form-row' }, [weeksField, field('인원 제한', capacity)]));
      body.appendChild(field('파티당 인원 (선택)', partySize, '적으면 같은 시간에 파티장이 파티를 여러 개 열 수 있어요(파티마다 이 인원까지). 이때 인원 제한은 쓰지 않아요.'));
      var place = textInput('예: 길드 하우스 앞', '', 40);
      place.id = 'cal-place';
      body.appendChild(field('장소 · 집결지 (선택)', place));
      var desc = noticeInput('준비물·안내 (선택)', '', 500);
      desc.id = 'cal-desc';
      body.appendChild(field('설명', desc));
    }, '일정 만들기', function (button) {
      var weekdays = calPickedWeekdays();
      var starts = [$('cal-start').value];
      Array.prototype.forEach.call(document.querySelectorAll('.cal-start-extra'), function (input) {
        if (input.value) starts.push(input.value);
      });
      var payload = {
        action: weekdays.length ? 'cal_rule_create' : 'cal_create', pin: state.adminPin, month: calState().month,
        kind: $('cal-kind').value, title: $('cal-title').value, date: $('cal-date').value,
        start: $('cal-start').value, starts: starts, end: $('cal-end').value,
        weekdays: weekdays, weeks: $('cal-weeks').value,
        capacity: $('cal-capacity').value, party_size: $('cal-party-size').value,
        place: $('cal-place').value, desc: $('cal-desc').value
      };
      if (!weekdays.length && starts.length > 1) {
        toast('하루에 여러 시간은 반복 요일을 골랐을 때만 쓸 수 있어요. 요일을 고르거나 추가한 시간을 빼 주세요.', true);
        return;
      }
      if (!String(payload.title).trim()) { toast('제목을 적어 주세요.', true); return; }
      button.disabled = true;
      post('/guild/api/admin', payload).then(function (data) {
        closeModal();
        calState().selected = payload.date;
        if (data.calendar) applyCalendar(data.calendar);
        if (payload.date.slice(0, 7) !== calState().month) loadCalendar(payload.date.slice(0, 7));
        toast(data.message || '일정을 만들었습니다.');
      }).catch(function (error) {
        button.disabled = false;
        if (error && error.status === 403) { state.adminPin = null; renderSession(); }
        handleError(error);
      });
    });
  }

  // ------------------------------------------------------------- bind
  function bind() {
    bindTabs();
    bindLedgerFilters();
    bindTax();
    bindVoiceSort();
    $('shop-create').addEventListener('click', openCreateModal);
    $('cal-add').addEventListener('click', openCalCreateModal);
    $('admin-btn').addEventListener('click', openAdminModal);
    $('admin-lock').addEventListener('click', function () {
      state.adminPin = null;
      renderSession();
      renderLedger();
      renderSuggestions();
      renderCalendar();
      renderTaxEditor();
      if (state.detail) renderShopDetail();
      switchTab('shops');
      toast('관리진 모드를 잠갔습니다.');
    });
    $('notice-form').addEventListener('submit', submitNotice);
    $('suggestion-form').addEventListener('submit', submitSuggestion);
    $('suggestion-refresh').addEventListener('click', function (event) {
      var button = event.currentTarget;
      if (button.disabled) return;
      button.disabled = true;
      button.textContent = '새로고침 중…';
      loadSuggestions().then(function () {
        toast('건의함을 새로 불러왔습니다.');
      }).then(function () {
        button.disabled = false;
        button.textContent = '↻ 새로고침';
      });
    });
    $('admin-pin-save').addEventListener('click', function (event) { saveAdminPin(event.currentTarget); });
    $('admin-diagnose').addEventListener('click', function (event) { runDiagnose(event.currentTarget); });
    $('admin-resync').addEventListener('click', openResyncModal);
    $('guide-btn').addEventListener('click', openGuide);
    $('guide-btn-panel').addEventListener('click', openGuide);
    $('guide-close').addEventListener('click', closeGuide);
    $('guide-done').addEventListener('click', closeGuide);
    $('guide').addEventListener('click', function (event) {
      if (event.target === $('guide')) closeGuide();
    });
    $('modal-cancel').addEventListener('click', closeModal);
    $('modal-ok').addEventListener('click', function (event) {
      if (modalOkHandler) modalOkHandler(event.currentTarget);
    });
    $('modal').addEventListener('click', function (event) {
      if (event.target === $('modal')) closeModal();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !$('modal').classList.contains('hidden')) closeModal();
      if (event.key === 'Escape' && !$('guide').classList.contains('hidden')) closeGuide();
    });
    $('ledger-refresh').addEventListener('click', function (event) {
      var button = event.currentTarget;
      if (button.disabled) return;
      button.disabled = true;
      button.textContent = '새로고침 중…';
      reloadSnapshot().then(function () {
        toast('디스코드 #대여장부 DB에서 최신 장부를 다시 불러왔습니다.');
      }).then(function () {
        button.disabled = false;
        button.textContent = '↻ 새로고침';
      });
    });
    $('voice-refresh').addEventListener('click', function (event) {
      var button = event.currentTarget;
      if (button.disabled) return;
      button.disabled = true;
      button.textContent = '새로고침 중…';
      reloadSnapshot().then(function () {
        toast('디스코드 음성 기록에서 최신 통화 순위를 다시 불러왔습니다.');
      }).then(function () {
        button.disabled = false;
        button.textContent = '↻ 새로고침';
      });
    });
  }

  // 🧪 DOM 검증 테스트(tests/test_owner_block_ui_dom.py, tests/test_update_notice_ui_dom.py)가
  //    화면 조각을 직접 그려 볼 수 있게 열어 두는 문.
  if (typeof window !== 'undefined') {
    window.__guildUI = {
      refreshSession: refreshSession,
      discordPicker: discordPicker,
      renderBlockPicker: renderBlockPicker,
      shortMemberName: shortMemberName,
      renderReservationLine: renderReservationLine,
      blockSelectionProblem: blockSelectionProblem,
      planBlocksOpenCalls: planBlocksOpenCalls,
      renderOwnerCraftOpenForm: renderOwnerCraftOpenForm,
      ownerCraftDays: ownerCraftDays,
      renderMinerBoard: renderMinerBoard,
      renderMineOrderForm: renderMineOrderForm,
      renderMineOrderCard: renderMineOrderCard,
      mineModeOf: mineModeOf,
      shopMetaItems: shopMetaItems,
      metaChunks: metaChunks,
      shopNoticeBox: shopNoticeBox,
      renderShopNoticeEditor: renderShopNoticeEditor,
      saveShopNotice: saveShopNotice,
      cartReset: cartReset,
      cartLines: cartLines,
      addToCart: addToCart,
      setCartQty: setCartQty,
      removeFromCart: removeFromCart,
      cartSummaryText: cartSummaryText,
      renderCartPanel: renderCartPanel,
      renderGoodsBoard: renderGoodsBoard,
      suggestionCard: suggestionCard,
      renderSuggestionList: renderSuggestionList,
      renderSuggestionSummary: renderSuggestionSummary,
      suggestionSummaryText: suggestionSummaryText,
      suggestionStatusLabel: suggestionStatusLabel,
      applyCalendar: applyCalendar,
      renderCalendar: renderCalendar,
      calState: calState
    };
  }

  function boot() {
    bind();
    refreshSession()
      .then(function () { return Promise.all([loadShops(), reloadSnapshot(), loadMembers()]); })
      .catch(function (error) { handleError(error); });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
