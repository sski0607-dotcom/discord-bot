/*黑夜 길드 센터 · 대장장이 예약 / 휴가 / 장부 / 관리진 설정*/
(function () {
  'use strict';

  var WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토'];
  var state = {
    session: null,
    forge: null,
    snapshot: null,
    blacksmith: 'all',
    ledgerFilter: 'all',
    booking: null,
    loading: false
  };
  var toastTimer = null;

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

  function toast(message, isError) {
    var node = $('toast');
    node.textContent = message;
    node.className = 'toast' + (isError ? ' error' : '');
    node.classList.remove('hidden');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { node.classList.add('hidden'); }, isError ? 5200 : 3200);
  }

  function api(path, options) {
    options = options || {};
    var headers = { 'Accept': 'application/json' };
    var body;
    if (options.body) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(options.body);
    }
    if (options.csrf) headers['X-CSRF-Token'] = options.csrf;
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

  function postAction(action, payload) {
    return api('/guild/api/action', {
      method: 'POST',
      csrf: state.session && state.session.csrf,
      body: Object.assign({ action: action }, payload || {})
    });
  }

  function handleError(error) {
    if (error && error.status === 401) {
      toast('로그인이 필요합니다.', true);
      setTimeout(function () { location.href = '/guild/login?next=' + encodeURIComponent('/guild'); }, 900);
      return;
    }
    toast((error && error.message) || '작업에 실패했습니다.', true);
  }

  function goLogin() {
    location.href = '/guild/login?next=' + encodeURIComponent('/guild');
  }

  // ------------------------------------------------------------- session
  function refreshSession() {
    return api('/guild/api/session').then(function (data) {
      state.session = data;
      renderSession();
      return data;
    }).catch(function (error) {
      setReady(false);
      toast('사이트 상태를 확인하지 못했습니다. 새로고침해 주세요.', true);
      throw error;
    });
  }

  function setReady(ready) {
    $('ready-warning').classList.toggle('hidden', ready !== false);
  }

  function renderSession() {
    var session = state.session || {};
    var user = session.user || null;
    var settings = session.settings || {};

    $('guild-name').textContent = session.guild_name || '라스트 트래블러 · 월영 · 영월';
    setReady(session.ready !== false);

    var badge = $('role-badge');
    badge.classList.add('hidden');
    badge.className = 'badge hidden';
    if (user) {
      if (user.role === 'admin') { badge.textContent = '관리진'; badge.className = 'badge admin'; }
      else if (user.role === 'blacksmith') { badge.textContent = '대장장이'; badge.className = 'badge blacksmith'; }
      else { badge.textContent = '길드원'; badge.className = 'badge'; }
    }

    $('user-name').textContent = user ? user.name : '';
    $('login-btn').classList.toggle('hidden', !!user);
    $('logout-btn').classList.toggle('hidden', !user);
    $('tab-admin').classList.toggle('hidden', !(user && user.is_admin));
    if (!(user && user.is_admin) && document.querySelector('.tab.active').dataset.tab === 'admin') {
      switchTab('forge');
    }

    var notice = $('notice');
    if (settings.notice) {
      notice.textContent = settings.notice;
      notice.classList.remove('hidden');
    } else {
      notice.classList.add('hidden');
    }

    var prompt = $('login-prompt');
    if (!user && !session.public_view) {
      prompt.classList.remove('hidden');
    } else {
      prompt.classList.add('hidden');
    }

    $('open-slot-card').classList.toggle('hidden', !(user && user.is_blacksmith));
    $('my-res-card').classList.toggle('hidden', !user);
  }

  // ------------------------------------------------------------- data
  function loadData() {
    var session = state.session || {};
    if (!session.logged_in && !session.public_view) {
      state.forge = null;
      state.snapshot = null;
      renderForge();
      renderVacations();
      renderLedger();
      return Promise.resolve();
    }
    if (state.loading) return Promise.resolve();
    state.loading = true;
    return Promise.all([
      api('/guild/api/forge').then(function (data) { state.forge = data; }).catch(function (error) { throw error; }),
      api('/guild/api/snapshot').then(function (data) { state.snapshot = data; }).catch(function (error) { throw error; })
    ]).then(function () {
      setReady(true);
      renderForge();
      renderVacations();
      renderLedger();
      renderAdmin();
    }).catch(function (error) {
      if (error && error.status === 503) setReady(false);
      handleError(error);
    }).then(function () {
      state.loading = false;
    });
  }

  function reloadForge() {
    return api('/guild/api/forge').then(function (data) {
      state.forge = data;
      renderForge();
    }).catch(handleError);
  }

  function reloadSnapshot() {
    return api('/guild/api/snapshot').then(function (data) {
      state.snapshot = data;
      renderVacations();
      renderLedger();
      renderAdmin();
    }).catch(handleError);
  }

  // ------------------------------------------------------------- tabs
  function switchTab(name) {
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (tab) {
      tab.classList.toggle('active', tab.dataset.tab === name);
    });
    ['forge', 'vacation', 'ledger', 'admin'].forEach(function (key) {
      var panel = $('panel-' + key);
      if (panel) panel.classList.toggle('hidden', key !== name);
    });
    if (name === 'vacation' || name === 'ledger') {
      if (canView()) reloadSnapshot();
      else { renderVacations(); renderLedger(); }
    }
    if (name === 'forge') {
      if (canView()) reloadForge();
      else renderForge();
    }
    if (name === 'admin') renderAdmin();
  }

  function bindTabs() {
    Array.prototype.forEach.call(document.querySelectorAll('.tab'), function (tab) {
      tab.addEventListener('click', function () { switchTab(tab.dataset.tab); });
    });
  }

  // ------------------------------------------------------------- forge
  function currentUser() {
    return (state.session && state.session.user) || null;
  }

  function blacksmithLabel(item) {
    return item.is_admin && item.name ? item.name + ' · 관리진' : item.name;
  }

  function canView() {
    var session = state.session || {};
    return !!(session.logged_in || session.public_view);
  }

  function renderForge() {
    var forge = state.forge;
    var user = currentUser();
    var chips = $('blacksmith-chips');
    clear(chips);
    var list = $('slot-list');
    clear(list);
    $('blacksmith-card').classList.toggle('hidden', !forge);

    if (!forge) {
      $('blacksmith-hint').textContent = '';
      if (canView()) {
        list.appendChild(el('div', { class: 'empty', text: '예약 정보를 불러오는 중입니다.' }));
      }
      renderMyReservations();
      return;
    }

    var blacksmiths = forge.blacksmiths || [];
    var allChip = el('button', {
      class: 'chip' + (state.blacksmith === 'all' ? ' active' : ''),
      type: 'button',
      text: '전체',
      onclick: function () { state.blacksmith = 'all'; renderForge(); }
    }, []);
    chips.appendChild(allChip);
    blacksmiths.forEach(function (item) {
      chips.appendChild(el('button', {
        class: 'chip' + (state.blacksmith === item.id ? ' active' : ''),
        type: 'button',
        text: blacksmithLabel(item),
        onclick: function () { state.blacksmith = item.id; renderForge(); }
      }, []));
    });
    if (!blacksmiths.length) {
      chips.appendChild(el('span', { class: 'hint', text: '아직 등록된 대장장이가 없습니다.' }));
    }

    var openCount = 0;
    var shown = (forge.slots || []).filter(function (slot) {
      if (state.blacksmith !== 'all' && String(slot.blacksmith_id) !== String(state.blacksmith)) return false;
      return true;
    });
    shown.forEach(function (slot) { if (!slot.closed) openCount += 1; });

    var maxHours = Number((forge.settings && forge.settings.max_hours) || 2);
    $('blacksmith-hint').textContent = openCount
      ? '열린 제작 시간 ' + openCount + '개 · 최대 ' + maxHours + '시간 예약'
      : '';

    if (!shown.length) {
      list.appendChild(el('div', { class: 'empty' }, [
        el('p', { text: '열려 있는 제작 시간이 없습니다.' }),
        user && user.is_blacksmith ? el('p', { class: 'hint', text: '위의 “제작 시간 열기”에서 시간을 열어 주세요.' }) : null
      ]));
    }

    shown.forEach(function (slot) { list.appendChild(renderSlot(slot, user, maxHours)); });
    renderMyReservations();
  }

  function renderSlot(slot, user, maxHours) {
    var head = el('div', { class: 'slot-head' }, [
      el('div', {}, [
        el('div', { class: 'slot-date', text: dateLabel(slot.date) }),
        el('div', { class: 'slot-when', text: slot.start + ' ~ ' + slot.end + ' · 대장장이 ' + slot.blacksmith_name }),
        slot.closed ? el('div', { class: 'slot-when', text: '마감된 시간대' }) : null
      ]),
      el('div', { class: 'slot-tools' }, [
        slot.can_manage && !slot.closed ? el('button', {
          class: 'btn ghost small', type: 'button', text: '시간 닫기',
          onclick: function (event) { closeSlot(slot, event.currentTarget); }
        }) : null
      ])
    ]);

    var card = el('div', { class: 'slot' + (slot.closed ? ' closed' : '') }, [head]);
    if (slot.comment) card.appendChild(el('p', { class: 'slot-comment', text: slot.comment }));

    var reservations = slot.reservations || [];
    if (reservations.length) {
      card.appendChild(el('div', { class: 'section-label', text: '예약된 시간' }));
      reservations.forEach(function (reservation) {
        card.appendChild(renderReservationLine(reservation, slot, user));
      });
    }

    if (!slot.closed) {
      var availability = slot.availability || {};
      var hasChip = false;
      [1, 2].forEach(function (hours) {
        if (hours > maxHours) return;
        var starts = availability[String(hours)] || [];
        if (!starts.length) return;
        hasChip = true;
        card.appendChild(el('div', { class: 'section-label', text: hours === 1 ? '1시간 예약 가능 시작 시각' : '2시간 예약 가능 시작 시각' }));
        var wrap = el('div', { class: 'chips' });
        starts.forEach(function (start) {
          wrap.appendChild(el('button', {
            class: 'chip time', type: 'button', text: start,
            onclick: function () {
              if (!user) { toast('로그인 후 예약할 수 있습니다.', true); return; }
              openBooking(slot, hours, start);
            }
          }));
        });
        card.appendChild(wrap);
      });
      if (!hasChip) {
        card.appendChild(el('p', { class: 'hint', text: slot.mine ? '아직 이 시간대에 예약이 없습니다.' : '예약 가능한 시간이 없습니다.' }));
      }
      if (!user) {
        card.appendChild(el('p', { class: 'hint', text: '시각을 누르면 로그인 후 예약할 수 있습니다.' }));
      }
    }
    return card;
  }

  function renderReservationLine(reservation, slot, user) {
    var end = reservation.end;
    var label = reservation.start + '~' + end + ' · ' + reservation.user_name + ' (' + reservation.hours + '시간)';
    var actions = el('div', { class: 'actions' });
    if (user) {
      if (slot.can_manage) {
        actions.appendChild(el('button', {
          class: 'btn success small', type: 'button', text: '완료',
          onclick: function (event) { doneReservation(reservation, event.currentTarget); }
        }));
      }
      if (slot.can_manage || reservation.mine) {
        actions.appendChild(el('button', {
          class: 'btn danger small', type: 'button', text: '취소',
          onclick: function (event) { cancelReservation(reservation, event.currentTarget); }
        }));
      }
    }
    var main = el('div', {}, [
      el('div', { class: 'who', text: label }),
      reservation.memo ? el('div', { class: 'memo', text: reservation.memo }) : null
    ]);
    return el('div', { class: 'res-line' + (reservation.mine ? ' mine' : '') }, [main, actions]);
  }

  function renderMyReservations() {
    var wrap = $('my-res-list');
    clear(wrap);
    var user = currentUser();
    if (!user) return;
    var forge = state.forge;
    var mine = (forge && forge.my_reservations) || [];
    if (!mine.length) {
      wrap.appendChild(el('div', { class: 'empty', text: '아직 예약한 제작이 없습니다.' }));
      return;
    }
    mine.forEach(function (reservation) {
      var label = dateLabel(reservation.date) + ' ' + reservation.start + '~' + reservation.end + ' · ' + reservation.blacksmith_name + ' 대장장이';
      var statusClass = reservation.status === 'active' ? 'active' : (reservation.status === 'done' ? 'done' : 'canceled');
      var statusText = reservation.status === 'active' ? '예약됨' : (reservation.status === 'done' ? '완료' : '취소됨');
      var actions = el('div', { class: 'actions' });
      if (reservation.status === 'active') {
        actions.appendChild(el('button', {
          class: 'btn danger small', type: 'button', text: '예약 취소',
          onclick: function (event) { cancelReservation(reservation, event.currentTarget); }
        }));
      }
      wrap.appendChild(el('div', { class: 'res-line' }, [
        el('div', {}, [
          el('div', { class: 'who', text: label }),
          reservation.memo ? el('div', { class: 'memo', text: reservation.memo }) : null
        ]),
        el('div', { class: 'actions' }, [
          el('span', { class: 'status ' + statusClass, text: statusText }),
          actions
        ])
      ]));
    });
  }

  // ------------------------------------------------------------- booking modal
  function openBooking(slot, hours, start) {
    state.booking = { slot: slot, hours: hours, start: start };
    $('modal-title').textContent = dateLabel(slot.date) + ' 예약';
    renderBookingBody();
    $('modal').classList.remove('hidden');
  }

  function closeBooking() {
    state.booking = null;
    $('modal').classList.add('hidden');
    clear($('modal-body'));
  }

  function renderBookingBody() {
    var booking = state.booking;
    if (!booking) return;
    var slot = booking.slot;
    var maxHours = Number((state.forge.settings && state.forge.settings.max_hours) || 2);
    var body = $('modal-body');
    clear(body);

    body.appendChild(el('div', { class: 'slot-summary', text: '대장장이 ' + slot.blacksmith_name + ' · ' + slot.start + ' ~ ' + slot.end }));
    if (slot.comment) body.appendChild(el('div', { class: 'slot-summary', text: slot.comment }));

    var hoursGroup = el('div', { class: 'radio-group' }, [
      el('label', {}, [el('input', { type: 'radio', name: 'booking-hours', value: '1' }), '1시간'])
    ]);
    if (maxHours >= 2) {
      hoursGroup.appendChild(el('label', {}, [el('input', { type: 'radio', name: 'booking-hours', value: '2' }), '2시간']));
    }
    Array.prototype.forEach.call(hoursGroup.querySelectorAll('input'), function (input) {
      input.checked = Number(input.value) === booking.hours;
      input.addEventListener('change', function () {
        booking.hours = Number(input.value);
        renderBookingBody();
      });
    });
    body.appendChild(hoursGroup);

    var starts = (slot.availability && slot.availability[String(booking.hours)]) || [];
    if (!starts.length) {
      body.appendChild(el('p', { class: 'hint', text: '선택한 이용 시간으로 예약 가능한 시작 시각이 없습니다. 다른 시간을 선택해 주세요.' }));
      $('modal-ok').disabled = true;
      return;
    }
    $('modal-ok').disabled = false;
    if (starts.indexOf(booking.start) === -1) booking.start = starts[0];
    var select = el('select', { id: 'booking-start' });
    starts.forEach(function (value) {
      select.appendChild(el('option', { value: value, text: value + ' ~ ' + addHours(value, booking.hours), selected: value === booking.start ? 'selected' : null }));
    });
    select.addEventListener('change', function () { booking.start = select.value; });
    body.appendChild(el('label', { class: 'slot-summary' }, ['시작 시각', select]));

    var memo = el('input', { type: 'text', id: 'booking-memo', maxlength: '200', placeholder: '제작 메모 (선택) · 예: 3강 무기 제작' });
    body.appendChild(memo);
  }

  function addHours(start, hours) {
    var parts = String(start).split(':');
    if (parts.length !== 2) return '';
    var total = Number(parts[0]) * 60 + Number(parts[1]) + hours * 60;
    var hh = Math.floor(total / 60);
    var mm = total % 60;
    return (hh < 10 ? '0' + hh : String(hh)) + ':' + (mm < 10 ? '0' + mm : String(mm));
  }

  function submitBooking(button) {
    var booking = state.booking;
    if (!booking) return;
    var memoInput = $('booking-memo');
    button.disabled = true;
    postAction('reserve', {
      slot_id: booking.slot.id,
      start: booking.start,
      hours: booking.hours,
      memo: memoInput ? memoInput.value : ''
    }).then(function (result) {
      closeBooking();
      toast(result.message || '예약이 완료되었습니다.');
      return reloadForge();
    }).catch(handleError).then(function () {
      button.disabled = false;
    });
  }

  function cancelReservation(reservation, button) {
    if (!window.confirm('예약을 취소할까요?')) return;
    button.disabled = true;
    postAction('reservation_cancel', { reservation_id: reservation.id }).then(function (result) {
      toast(result.message || '예약을 취소했습니다.');
      return reloadForge();
    }).catch(handleError).then(function () { button.disabled = false; });
  }

  function doneReservation(reservation, button) {
    if (!window.confirm('이 예약을 완료 처리할까요?')) return;
    button.disabled = true;
    postAction('reservation_done', { reservation_id: reservation.id }).then(function (result) {
      toast(result.message || '완료 처리했습니다.');
      return reloadForge();
    }).catch(handleError).then(function () { button.disabled = false; });
  }

  function closeSlot(slot, button) {
    if (!window.confirm('이 제작 시간을 닫을까요? 예약이 남아 있으면 닫을 수 없습니다.')) return;
    button.disabled = true;
    postAction('slot_close', { slot_id: slot.id }).then(function (result) {
      toast(result.message || '제작 시간을 닫았습니다.');
      return reloadForge();
    }).catch(handleError).then(function () { button.disabled = false; });
  }

  // ------------------------------------------------------------- slot form
  function fillTimeSelects() {
    var startSelect = $('slot-start');
    var endSelect = $('slot-end');
    for (var h = 0; h <= 23; h += 1) {
      startSelect.appendChild(el('option', { value: pad(h) + ':00', text: pad(h) + ':00' }));
    }
    for (var e = 1; e <= 24; e += 1) {
      endSelect.appendChild(el('option', { value: pad(e) + ':00', text: pad(e) + ':00' }));
    }
    startSelect.value = '20:00';
    endSelect.value = '22:00';
    startSelect.addEventListener('change', function () {
      if (endSelect.value <= startSelect.value) {
        var next = (Number(startSelect.value.slice(0, 2)) + 2);
        endSelect.value = pad(Math.min(next, 24)) + ':00';
      }
    });
    $('slot-date').min = todayStr();
    $('slot-date').value = todayStr();
  }

  function submitSlotForm(event) {
    event.preventDefault();
    var button = event.target.querySelector('button[type="submit"]');
    button.disabled = true;
    postAction('slot_open', {
      date: $('slot-date').value,
      start: $('slot-start').value,
      end: $('slot-end').value,
      comment: $('slot-comment').value
    }).then(function (result) {
      $('slot-comment').value = '';
      toast(result.message || '제작 시간을 열었습니다.');
      return reloadForge();
    }).catch(handleError).then(function () { button.disabled = false; });
  }

  // ------------------------------------------------------------- vacations
  function renderVacations() {
    var wrap = $('vacation-list');
    clear(wrap);
    var snapshot = state.snapshot;
    if (!snapshot) {
      wrap.appendChild(el('div', { class: 'empty', text: canView() ? '휴가 현황을 불러오는 중입니다.' : '길드원으로 로그인하면 휴가 현황을 볼 수 있습니다.' }));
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

  // ------------------------------------------------------------- ledger
  function renderLedgerSync() {
    var bar = $('ledger-sync');
    var meta = $('ledger-sync-meta');
    var count = $('ledger-count');
    var snapshot = state.snapshot;
    if (!snapshot) {
      bar.classList.toggle('off', canView());
      meta.textContent = canView() ? '장부를 불러오는 중입니다…' : '로그인하면 연동 상태가 표시됩니다.';
      count.textContent = '';
      return;
    }
    bar.classList.remove('off');
    meta.textContent = '마지막 동기화 ' + (snapshot.updated_at || '-');
    var ledger = snapshot.ledger || [];
    var summary = snapshot.ledger_summary || {};
    var active = typeof summary.active === 'number' ? summary.active : ledger.filter(function (item) { return item.status !== 'done'; }).length;
    var done = typeof summary.done === 'number' ? summary.done : ledger.length - active;
    count.textContent = '미상환 ' + active + '건 · 완료 ' + done + '건';
  }

  function renderLedger() {
    renderLedgerSync();
    var wrap = $('ledger-list');
    clear(wrap);
    var snapshot = state.snapshot;
    var user = currentUser();
    if (!snapshot) {
      wrap.appendChild(el('div', { class: 'empty', text: canView() ? '대여 장부를 불러오는 중입니다.' : '길드원으로 로그인하면 대여 장부를 볼 수 있습니다.' }));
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
      var statusClass = isDone ? 'done' : 'active';
      var statusText = isDone ? '상환 완료' : '미상환';
      wrap.appendChild(el('div', { class: 'ledger-item' + (isDone ? ' is-done' : '') }, [
        el('div', { class: 'ledger-id', text: '#' + item.id }),
        el('div', { class: 'ledger-main' }, [
          el('div', { class: 'route' }, [el('b', { text: item.lender_name || '?' }), ' → ', el('b', { text: item.borrower_name || '?' })]),
          el('div', { class: 'meta', text: (item.item || '') + (item.date ? ' · ' + item.date : '') }),
          item.memo ? el('div', { class: 'memo', text: item.memo }) : null
        ]),
        el('div', { class: 'ledger-side' }, [
          el('span', { class: 'status ' + statusClass, text: statusText }),
          isDone && item.done_date ? el('span', { class: 'meta', text: item.done_date }) : null,
          !isDone && user && user.is_admin ? el('button', {
            class: 'btn success small', type: 'button', text: '상환 완료',
            onclick: function (event) { ledgerDone(item, event.currentTarget); }
          }) : null
        ])
      ]));
    });
  }

  function ledgerDone(item, button) {
    var label = '#' + item.id + ' · ' + (item.item || '') + ' (' + (item.lender_name || '?') + ' → ' + (item.borrower_name || '?') + ')';
    if (!window.confirm('이 장부 내역을 상환 완료 처리할까요?\n' + label + '\n\n디스코드 #대여장부 DB에도 함께 기록됩니다.')) return;
    button.disabled = true;
    api('/guild/api/ledger/done', {
      method: 'POST',
      csrf: state.session && state.session.csrf,
      body: { id: item.id }
    }).then(function (result) {
      toast(result.message || '상환 완료 처리했습니다.');
      return reloadSnapshot();
    }).catch(handleError).then(function () { button.disabled = false; });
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

  // ------------------------------------------------------------- admin
  function renderAdmin() {
    var user = currentUser();
    if (user && user.is_admin) fillSettingsForm();
  }

  function fillSettingsForm() {
    var session = state.session || {};
    var settings = (state.snapshot && state.snapshot.settings) || session.settings;
    if (!settings) return;    $('set-role').value = settings.blacksmith_role || '대장장이';
    $('set-public').checked = !!settings.public_view;
    var radios = document.querySelectorAll('input[name="set-max-hours"]');
    Array.prototype.forEach.call(radios, function (radio) {
      radio.checked = Number(radio.value) === Number(settings.max_hours || 2);
    });
    $('set-notice').value = settings.notice || '';
    $('settings-meta').textContent = settings.updated_at ? ('마지막 변경 ' + settings.updated_at + (settings.updated_by ? ' · ' + settings.updated_by : '')) : '';
  }

  function submitSettings(event) {
    event.preventDefault();
    var button = event.target.querySelector('button[type="submit"]');
    var maxHours = 2;
    Array.prototype.forEach.call(document.querySelectorAll('input[name="set-max-hours"]'), function (radio) {
      if (radio.checked) maxHours = Number(radio.value);
    });
    button.disabled = true;
    postAction('settings_update', {
      blacksmith_role: $('set-role').value.trim(),
      public_view: $('set-public').checked,
      max_hours: maxHours,
      notice: $('set-notice').value
    }).then(function (result) {
      toast(result.message || '설정을 저장했습니다.');
      return refreshSession().then(loadData);
    }).catch(handleError).then(function () { button.disabled = false; });
  }

  // ------------------------------------------------------------- bind
  function bind() {
    bindTabs();
    bindLedgerFilters();
    $('ledger-refresh').addEventListener('click', function (event) {
      var button = event.currentTarget;
      if (button.disabled) return;
      button.disabled = true;
      button.textContent = '새로고침 중…';
      reloadSnapshot().then(function () {
        if (state.snapshot) toast('디스코드 #대여장부 DB에서 최신 장부를 다시 불러왔습니다.');
      }).then(function () {
        button.disabled = false;
        button.textContent = '🔄 새로고침';
      });
    });
    fillTimeSelects();
    $('slot-form').addEventListener('submit', submitSlotForm);
    $('settings-form').addEventListener('submit', submitSettings);
    $('modal-cancel').addEventListener('click', closeBooking);
    $('modal-ok').addEventListener('click', function (event) { submitBooking(event.currentTarget); });
    $('modal').addEventListener('click', function (event) {
      if (event.target === $('modal')) closeBooking();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !$('modal').classList.contains('hidden')) closeBooking();
    });
    $('login-btn').addEventListener('click', goLogin);
    document.querySelectorAll('.login-cta').forEach(function (button) {
      button.addEventListener('click', goLogin);
    });
    $('logout-btn').addEventListener('click', function () {
      api('/guild/logout', { method: 'POST', csrf: state.session && state.session.csrf }).then(function () {
        location.reload();
      }).catch(function (error) {
        if (error.status === 401) { location.reload(); return; }
        handleError(error);
      });
    });
  }

  function boot() {
    bind();
    refreshSession().then(loadData).catch(function () {});
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
