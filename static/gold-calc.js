/* 🪙 골드 팔기 계산기 — 골드(만) · 10만당 다이아 · 다이아, 세 칸 중 두 칸을 적으면 나머지 한 칸을 계산한다.
 *
 *   다이아 = 골드 / 10만 × 10만당 다이아
 *
 * 교환소 규칙 (게임 화면 기준): 50만부터 10만 단위 · 수수료 5%(골드로 내고 돌려받지 않음) · 3일 판매 · 동시에 5개.
 * 서버를 부르지 않는 순수 계산기라 입력값은 이 브라우저(localStorage)에만 남는다.
 * 계산 함수는 GoldCalc 로 내보내 tests/test_gold_calc.py 가 node 로 검증한다.
 */
(function (root) {
  'use strict';

  var UNIT = 100000;          // 10만 골드 — 시세 기준 단위
  var MIN_GOLD = 500000;      // 50만부터 등록
  var FEE_RATE = 0.05;        // 수수료 5%
  var STORE_KEY = 'goldCalc.v2';
  var FIELDS = ['gold', 'rate', 'dia'];

  // ------------------------------------------------------------ 계산
  function toNum(value) {
    var s = String(value == null ? '' : value).replace(/[,\s]/g, '');
    if (s === '') return NaN;
    var n = Number(s);
    return isFinite(n) ? n : NaN;
  }

  function feeOf(gold) { return Math.round(gold * FEE_RATE); }

  function round1(n) { return Math.round(n * 10) / 10; }

  // gold 는 골드(원 단위). 아는 두 값으로 모르는 값 하나를 구한다.
  function solve(target, v) {
    if (target === 'dia') {
      if (!(v.gold > 0) || !(v.rate > 0)) return NaN;
      return Math.round(v.gold / UNIT * v.rate);
    }
    if (target === 'gold') {
      if (!(v.dia > 0) || !(v.rate > 0)) return NaN;
      return v.dia / v.rate * UNIT;
    }
    if (target === 'rate') {
      if (!(v.gold > 0) || !(v.dia > 0)) return NaN;
      return v.dia / (v.gold / UNIT);
    }
    return NaN;
  }

  // 가장 최근에 직접 적은 두 칸을 빼고 남은 칸이 계산 대상
  function pickTarget(history, filled) {
    var given = [];
    for (var i = history.length - 1; i >= 0 && given.length < 2; i -= 1) {
      if (filled[history[i]] && given.indexOf(history[i]) === -1) given.push(history[i]);
    }
    if (given.length < 2) return '';
    for (var j = 0; j < FIELDS.length; j += 1) if (given.indexOf(FIELDS[j]) === -1) return FIELDS[j];
    return '';
  }

  // 교환소 규칙에 맞는 위·아래 10만 단위 골드
  function unitBounds(gold) {
    var down = Math.floor(gold / UNIT) * UNIT;
    var up = Math.ceil(gold / UNIT) * UNIT;
    return { down: Math.max(down, MIN_GOLD), up: Math.max(up, MIN_GOLD) };
  }

  function checkGold(gold) {
    if (!(gold > 0)) return '';
    if (gold < MIN_GOLD) return '50만 골드부터 올릴 수 있어요.';
    if (Math.round(gold) % UNIT !== 0) return '10만 단위로만 올릴 수 있어요.';
    return '';
  }

  // ------------------------------------------------------------ 표시
  function fmt(n) { return isFinite(n) ? Math.round(n).toLocaleString('ko-KR') : '-'; }

  // 1,500,000 → '150만', 1,575,000 → '157만 5,000'
  function goldText(n) {
    if (!isFinite(n)) return '-';
    n = Math.round(n);
    var man = Math.floor(n / 10000);
    var rest = n % 10000;
    if (man && rest) return man.toLocaleString('ko-KR') + '만 ' + rest.toLocaleString('ko-KR');
    if (man) return man.toLocaleString('ko-KR') + '만';
    return rest.toLocaleString('ko-KR');
  }

  var GoldCalc = {
    UNIT: UNIT, MIN_GOLD: MIN_GOLD, FEE_RATE: FEE_RATE,
    toNum: toNum, feeOf: feeOf, round1: round1, solve: solve, pickTarget: pickTarget,
    unitBounds: unitBounds, checkGold: checkGold, fmt: fmt, goldText: goldText
  };
  root.GoldCalc = GoldCalc;
  if (typeof module !== 'undefined' && module.exports) module.exports = GoldCalc;

  // ------------------------------------------------------------ 화면
  if (typeof document === 'undefined') return;

  var IDS = { gold: 'gc-gold', rate: 'gc-rate', dia: 'gc-dia' };
  var history = [];
  var computed = '';

  function $(id) { return document.getElementById(id); }
  function input(key) { return $(IDS[key]); }

  function values() {
    var man = toNum(input('gold').value);
    return { gold: isFinite(man) ? man * 10000 : NaN, rate: toNum(input('rate').value), dia: toNum(input('dia').value) };
  }

  function save() {
    try {
      root.localStorage.setItem(STORE_KEY, JSON.stringify({
        gold: input('gold').value, rate: input('rate').value, dia: input('dia').value, history: history
      }));
    } catch (e) { /* 저장 못 해도 계산은 된다 */ }
  }

  function load() {
    try { return JSON.parse(root.localStorage.getItem(STORE_KEY) || '{}') || {}; } catch (e) { return {}; }
  }

  function setComputed(key, value) {
    FIELDS.forEach(function (k) { input(k).classList.toggle('computed', k === key); });
    computed = key;
    if (!key) return;
    var text = '';
    if (isFinite(value)) {
      if (key === 'gold') text = String(round1(value / 10000));
      else if (key === 'rate') text = String(round1(value));
      else text = String(Math.round(value));
    }
    input(key).value = text;
  }

  function note() {
    var v = values();
    var box = $('gc-note');
    while (box.firstChild) box.removeChild(box.firstChild);
    function line(html) { var p = document.createElement('div'); p.innerHTML = html; box.appendChild(p); }

    if (!(v.gold > 0)) {
      line('예) 골드 <b>100</b> + 10만당 <b>120</b> → 다이아 <b>1,200</b> · 10만당 <b>130</b> + 다이아 <b>2,000</b> → 골드 <b>153.8만</b>');
      return;
    }
    var err = checkGold(v.gold);
    if (err) {
      line('<span class="bad">' + err + '</span>');
      if (v.rate > 0 && v.gold >= MIN_GOLD * 0.5) {
        var b = unitBounds(v.gold);
        var opts = [b.down];
        if (b.up !== b.down) opts.push(b.up);
        line('교환소에 올릴 수 있는 가까운 값: ' + opts.map(function (g) {
          return '<b>' + goldText(g) + '</b> → 💎' + fmt(solve('dia', { gold: g, rate: v.rate }));
        }).join(' · '));
      }
    }
    var fee = feeOf(v.gold);
    line('수수료 5% <b>' + goldText(fee) + '</b> 골드 · 실제로 빠지는 골드 <b>' + fmt(v.gold + fee) + '</b>');
  }

  function recalc() {
    var filled = {};
    FIELDS.forEach(function (k) { filled[k] = k !== computed && input(k).value.trim() !== ''; });
    var target = pickTarget(history, filled);
    var prev = computed;
    if (target) setComputed(target, solve(target, values()));
    else {
      if (prev) input(prev).value = '';  // 두 칸이 안 되면 계산했던 값은 지운다
      setComputed('', NaN);
    }
    note();
    save();
  }

  function onInput(key) {
    // 계산된 칸을 직접 고치면 그 칸도 '적은 칸' 이 된다
    if (computed === key) computed = '';
    history = history.filter(function (k) { return k !== key; });
    history.push(key);
    recalc();
  }

  function init() {
    if (!$('panel-gold')) return;
    var saved = load();
    FIELDS.forEach(function (k) {
      input(k).value = saved[k] || '';
      input(k).addEventListener('input', function () { onInput(k); });
    });
    history = Array.isArray(saved.history) ? saved.history.filter(function (k) { return FIELDS.indexOf(k) !== -1; }) : [];
    $('gc-clear').addEventListener('click', function () {
      FIELDS.forEach(function (k) { input(k).value = ''; });
      history = [];
      computed = '';
      recalc();
    });
    recalc();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof window !== 'undefined' ? window : this);
