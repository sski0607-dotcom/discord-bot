/* 🪙 골드 팔기 계산기 — 게임 '골드 교환소 › 골드 팔기' 규칙으로 가격·10만당 시세·수수료를 계산한다.
 *
 * 교환소 규칙 (게임 화면 기준)
 *   - 50만 골드부터 10만 단위로 등록
 *   - 수수료 5% — 등록할 때 골드로 내고, 취소해도 돌려받지 않음
 *   - 3일 동안 판매, 동시에 5개까지
 *   - 팔리면 정한 가격(💎)을 그대로 받음
 *
 * 서버를 부르지 않는 순수 계산기라 입력값은 이 브라우저(localStorage)에만 남는다.
 * 계산 함수는 GoldCalc 로 내보내 tests/test_gold_calc.py 가 node 로 검증한다.
 */
(function (root) {
  'use strict';

  var UNIT = 100000;          // 10만 골드 — 시세 기준 단위
  var MIN_GOLD = 500000;      // 50만부터 등록
  var FEE_RATE = 0.05;        // 수수료 5%
  var MAX_LISTINGS = 5;       // 동시에 판매 가능한 개수
  var STORE_KEY = 'goldCalc.v1';

  // ------------------------------------------------------------ 계산
  function toInt(value) {
    var n = Number(String(value == null ? '' : value).replace(/[,\s]/g, ''));
    return isFinite(n) ? n : NaN;
  }

  // 골드 수(원 단위)를 교환소 규칙으로 검사한다.
  function checkGold(gold) {
    if (!isFinite(gold) || gold <= 0) return '팔 골드를 적어 주세요.';
    if (gold < MIN_GOLD) return '50만 골드부터 등록할 수 있어요.';
    if (gold % UNIT !== 0) return '10만 단위로만 등록할 수 있어요.';
    return '';
  }

  function feeOf(gold) { return Math.round(gold * FEE_RATE); }

  // 판매 한 건: 골드·가격 → 10만당 시세, 수수료, 실제로 빠지는 골드, 수수료 포함 시세
  function sale(gold, price) {
    var units = gold / UNIT;
    var fee = feeOf(gold);
    var cost = gold + fee;
    return {
      gold: gold,
      price: price,
      units: units,
      fee: fee,
      cost: cost,
      perUnit: units > 0 ? price / units : NaN,              // 게임 화면의 '10만당'
      perUnitWithFee: cost > 0 ? price / (cost / UNIT) : NaN // 수수료까지 친 실제 10만당
    };
  }

  // 원하는 10만당 시세 → 그 골드에 매길 가격(💎, 올림)
  function priceForRate(gold, rate) {
    if (!(gold > 0) || !(rate > 0)) return NaN;
    return Math.ceil(Math.round(rate * (gold / UNIT) * 1000) / 1000);
  }

  // 수수료까지 치고 원하는 10만당을 받으려면 매길 가격
  function priceForNetRate(gold, rate) {
    if (!(gold > 0) || !(rate > 0)) return NaN;
    return Math.ceil(Math.round(rate * ((gold + feeOf(gold)) / UNIT) * 1000) / 1000);
  }

  // 가진 골드로 한 번에 올릴 수 있는 최대 골드 (수수료 포함해서 모자라지 않게)
  function maxListable(myGold) {
    if (!(myGold > 0)) return 0;
    var units = Math.floor(myGold / (UNIT * (1 + FEE_RATE)));
    // 반올림 수수료 때문에 넘치면 한 칸 줄인다
    while (units > 0 && units * UNIT + feeOf(units * UNIT) > myGold) units -= 1;
    var gold = units * UNIT;
    return gold >= MIN_GOLD ? gold : 0;
  }

  // ------------------------------------------------------------ 표시
  function fmt(n) {
    if (!isFinite(n)) return '-';
    return Math.round(n).toLocaleString('ko-KR');
  }

  function fmt1(n) {
    if (!isFinite(n)) return '-';
    return (Math.round(n * 10) / 10).toFixed(1);
  }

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
    UNIT: UNIT, MIN_GOLD: MIN_GOLD, FEE_RATE: FEE_RATE, MAX_LISTINGS: MAX_LISTINGS,
    toInt: toInt, checkGold: checkGold, feeOf: feeOf, sale: sale,
    priceForRate: priceForRate, priceForNetRate: priceForNetRate, maxListable: maxListable,
    fmt: fmt, fmt1: fmt1, goldText: goldText
  };
  root.GoldCalc = GoldCalc;
  if (typeof module !== 'undefined' && module.exports) module.exports = GoldCalc;

  // ------------------------------------------------------------ 화면
  if (typeof document === 'undefined') return;

  function $(id) { return document.getElementById(id); }

  function load() {
    try { return JSON.parse(root.localStorage.getItem(STORE_KEY) || '{}') || {}; } catch (e) { return {}; }
  }

  function save(data) {
    try { root.localStorage.setItem(STORE_KEY, JSON.stringify(data)); } catch (e) { /* 저장 못 해도 계산은 된다 */ }
  }

  function setText(id, text) { var el = $(id); if (el) el.textContent = text; }

  function goldFromMan(id) {
    var man = toInt($(id).value);
    return isFinite(man) ? Math.round(man * 10000) : NaN;
  }

  function render() {
    var gold = goldFromMan('gc-gold');
    var price = toInt($('gc-price').value);
    var my = toInt($('gc-my').value);
    var err = checkGold(gold);
    if (!err && !(price > 0)) err = '판매 가격(💎)을 적어 주세요.';

    var box = $('gc-result');
    box.classList.toggle('is-error', !!err);
    setText('gc-error', err);
    $('gc-error').classList.toggle('hidden', !err);

    var s = sale(gold, price);
    var ok = !err;
    setText('gc-per', ok ? fmt1(s.perUnit) : '-');
    setText('gc-per-net', ok ? fmt1(s.perUnitWithFee) : '-');
    setText('gc-fee', checkGold(gold) ? '-' : goldText(s.fee) + ' 골드');
    setText('gc-cost', checkGold(gold) ? '-' : goldText(s.cost) + ' 골드');
    setText('gc-get', ok ? '💎 ' + fmt(price) : '-');

    // 내 골드가 있으면 등록 뒤 남는 골드 / 모자란 골드
    var left = $('gc-left');
    if (isFinite(my) && my > 0 && !checkGold(gold)) {
      var remain = my - s.cost;
      left.textContent = remain >= 0
        ? '등록하고 나면 ' + fmt(remain) + ' 골드가 남아요.'
        : fmt(-remain) + ' 골드가 모자라요 (수수료 포함 ' + fmt(s.cost) + ' 필요).';
      left.classList.toggle('bad', remain < 0);
      left.classList.remove('hidden');
    } else {
      left.classList.add('hidden');
    }

    // 최대 등록
    var maxGold = maxListable(my);
    if (isFinite(my) && my > 0) {
      setText('gc-max', maxGold ? goldText(maxGold) + ' 골드' : '50만도 못 올려요');
      setText('gc-max-detail', maxGold
        ? '수수료 ' + goldText(feeOf(maxGold)) + ' · 남는 골드 ' + fmt(my - maxGold - feeOf(maxGold))
        : '수수료 5% 포함 ' + fmt(MIN_GOLD + feeOf(MIN_GOLD)) + ' 골드가 있어야 해요.');
      $('gc-max-use').disabled = !maxGold;
      $('gc-max-use').dataset.man = maxGold ? String(maxGold / 10000) : '';
    } else {
      setText('gc-max', '-');
      setText('gc-max-detail', '내 골드를 적으면 수수료까지 쳐서 최대 얼마를 올릴 수 있는지 알려 줘요.');
      $('gc-max-use').disabled = true;
    }

    var wanted = Number($('gc-rate').value);
    renderTable(wanted > 0 ? wanted : (ok ? s.perUnit : NaN));

    save({ gold: $('gc-gold').value, price: $('gc-price').value, my: $('gc-my').value, rate: $('gc-rate').value });
  }

  // 시세(10만당)로 50만~500만 가격표
  function renderTable(rate) {
    var body = $('gc-table-body');
    while (body.firstChild) body.removeChild(body.firstChild);
    setText('gc-table-rate', rate > 0 ? '10만당 💎' + fmt1(rate) + ' 기준' : '시세를 정하면 채워져요');
    [50, 100, 150, 200, 300, 500].forEach(function (man) {
      var g = man * 10000;
      var tr = document.createElement('tr');
      [goldText(g), rate > 0 ? '💎 ' + fmt(priceForRate(g, rate)) : '-', rate > 0 ? '💎 ' + fmt(priceForNetRate(g, rate)) : '-', goldText(feeOf(g))]
        .forEach(function (text) {
          var td = document.createElement('td');
          td.textContent = text;
          tr.appendChild(td);
        });
      tr.addEventListener('click', function () {
        $('gc-gold').value = String(man);
        if (rate > 0) $('gc-price').value = String(priceForRate(g, rate));
        render();
      });
      body.appendChild(tr);
    });
  }

  function applyRate(net) {
    var gold = goldFromMan('gc-gold');
    var rate = Number($('gc-rate').value);
    if (checkGold(gold) || !(rate > 0)) { render(); return; }
    $('gc-price').value = String(net ? priceForNetRate(gold, rate) : priceForRate(gold, rate));
    render();
  }

  function init() {
    if (!$('panel-gold')) return;
    var saved = load();
    $('gc-gold').value = saved.gold || '300';
    $('gc-price').value = saved.price || '4000';
    $('gc-my').value = saved.my || '';
    $('gc-rate').value = saved.rate || '';

    ['gc-gold', 'gc-price', 'gc-my'].forEach(function (id) { $(id).addEventListener('input', render); });
    $('gc-rate').addEventListener('input', function () { render(); });
    $('gc-rate-apply').addEventListener('click', function () { applyRate(false); });
    $('gc-rate-apply-net').addEventListener('click', function () { applyRate(true); });
    $('gc-step-down').addEventListener('click', function () { step(-10); });
    $('gc-step-up').addEventListener('click', function () { step(10); });
    $('gc-max-use').addEventListener('click', function () {
      var man = $('gc-max-use').dataset.man;
      if (man) { $('gc-gold').value = man; render(); }
    });
    render();
  }

  function step(deltaMan) {
    var man = toInt($('gc-gold').value);
    if (!isFinite(man)) man = 50;
    man = Math.max(50, Math.round((man + deltaMan) / 10) * 10);
    $('gc-gold').value = String(man);
    render();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof window !== 'undefined' ? window : this);
