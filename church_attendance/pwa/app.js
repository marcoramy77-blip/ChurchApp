'use strict';
(function () {
  // ======================================================== أدوات
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const MONTHS = ['يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو', 'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر'];
  const CHURCH = 'كنيسة الشهيد العظيم مارجرجس';
  const waMsg = {
    absent: (n) => 'سلام ونعمة 🙏\nمعاك خادم من ' + CHURCH + '. افتقدنا ' + n + ' في الاجتماعات الأخيرة ونتمنى نشوفه قريب. ربنا يبارك حياتكم.',
    checkin: (n) => 'سلام ونعمة 🙏\nمعاك خادم من ' + CHURCH + '. حبينا نطمّن على ' + n + ' وعلى حضراتكم. ربنا يحفظكم.',
    birthday: (n) => 'كل سنة و ' + n + ' بخير 🎂🎉\nكل الخدام في ' + CHURCH + ' بيحبوه ومتمنيين له سنة مليانة بركة. ربنا يحفظه 🙏',
  };
  const ROLE_AMIN = 'أمين_خدمة';
  const ROLE_ADMIN = 'أدمن_أبونا';
  const root = $('#root');

  const LS = {
    get(k, d = null) { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { toast('مساحة التخزين على الموبايل ممتلئة'); } },
    del(k) { try { localStorage.removeItem(k); } catch (e) { /* ignore */ } },
  };
  const S = { token: LS.get('ch_token'), me: LS.get('ch_me'), online: navigator.onLine };

  let toastTimer;
  function toast(msg) {
    const t = $('#toast');
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 3400);
  }
  const todayISO = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); };
  const isViewer = () => !!(S.me && S.me.khadem && S.me.khadem.is_viewer);   // حساب قراءة فقط: بيشوف زي الأمين من غير تعديل
  const isAmin = () => !!(S.me && (S.me.is_superuser || isViewer() || (S.me.khadem && [ROLE_AMIN, ROLE_ADMIN].includes(S.me.khadem.role))));
  const isTop = () => !!(S.me && (S.me.is_superuser || (S.me.khadem && S.me.khadem.role === ROLE_ADMIN)));
  const fmtDate = (iso) => { if (!iso) return ''; const [y, m, d] = String(iso).slice(0, 10).split('-'); return d + '/' + m + '/' + y; };
  const isStandalone = () => window.matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  const withTimeout = (p, ms) => Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), ms))]);

  // ======================================================== الاتصال بالـ API
  async function api(path, { method = 'GET', json, form } = {}) {
    const headers = {};
    if (S.token) headers.Authorization = 'Token ' + S.token;
    let body;
    if (json !== undefined) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(json); }
    if (form) body = form;
    let res;
    try { res = await fetch(path, { method, headers, body }); } catch (e) {
      const err = new Error('مفيش اتصال بالإنترنت'); err.offline = true; throw err;
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* مفيش JSON */ }
    if (res.status === 401 && S.token) {
      forceLogout();
      const err = new Error('انتهت الجلسة، سجّل دخول تاني'); err.status = 401; throw err;
    }
    if (!res.ok) {
      const err = new Error((data && (data.error || data.detail)) || ('حصل خطأ (' + res.status + ')'));
      err.status = res.status; err.data = data; throw err;
    }
    return data;
  }

  // طلب بيتخزّن على الموبايل لمدة قصيرة: التنقل بين الصفحات ميكلفش السيرفر حاجة (مهم في الاستضافة المجانية)
  async function cachedApi(path, ttlMs) {
    const key = 'ch_c:' + path;
    const hit = LS.get(key);
    if (hit && Date.now() - hit.ts < ttlMs && hit.user === (S.me && S.me.user_id)) return hit.data;
    try {
      const data = await api(path);
      LS.set(key, { ts: Date.now(), user: S.me && S.me.user_id, data });
      return data;
    } catch (e) { if (hit) return hit.data; throw e; }
  }

  // ======================================================== الطابور (للشغل بدون نت)
  const Q = () => { const q = LS.get('ch_queue', {}); q.att = q.att || {}; q.eft = q.eft || {}; q.fin = q.fin || {}; q.pay = q.pay || {}; return q; };
  const saveQ = (q) => LS.set('ch_queue', q);
  const pending = () => { const q = Q(); return Object.keys(q.att).length + Object.keys(q.eft).length + Object.keys(q.fin).length + Object.keys(q.pay).length; };
  function queueAtt(rec) { const q = Q(); q.att[rec.makhdoum_id + '|' + rec.date + '|' + (rec.activity_id || 0)] = rec; saveQ(q); scheduleSync(); }
  function queueEft(rec) { const q = Q(); q.eft[rec.makhdoum_id + '|' + rec.week_start_date] = rec; saveQ(q); scheduleSync(); }
  function queuePay(rec) { const q = Q(); q.pay[rec.client_ref] = rec; saveQ(q); scheduleSync(); }
  function queueFin(rec) { const q = Q(); q.fin[(rec.activity_id || 0) + '|' + rec.date] = rec; saveQ(q); scheduleSync(); }
  function removeSent(type, entries) {
    const q = Q();
    entries.forEach(([k, v]) => { if (JSON.stringify(q[type][k]) === JSON.stringify(v)) delete q[type][k]; });
    saveQ(q);
  }

  let syncing = false;
  let syncTimer = null;
  function scheduleSync() { clearTimeout(syncTimer); syncTimer = setTimeout(() => syncNow(true), 900); updateSyncBox(); }

  async function pushType(type, url) {
    const entries = Object.entries(Q()[type]);
    let rejected = 0;
    for (let i = 0; i < entries.length; i += 300) {
      const chunk = entries.slice(i, i + 300);
      try {
        const r = await api(url, { method: 'POST', json: { records: chunk.map(([, v]) => v) } });
        rejected += (r.errors || []).length;
        removeSent(type, chunk);
      } catch (e) {
        if (e.status === 400 && e.data && Array.isArray(e.data.errors)) { rejected += e.data.errors.length; removeSent(type, chunk); } else { throw e; }
      }
    }
    return rejected;
  }
  async function pushFin() {
    for (const [k, v] of Object.entries(Q().fin)) {
      try { await api('/api/attendance/finalize/', { method: 'POST', json: v }); removeSent('fin', [[k, v]]); } catch (e) {
        if ([400, 403, 404].includes(e.status)) removeSent('fin', [[k, v]]); else throw e;
      }
    }
  }

  // دفعات الرحلات اللي اتسجلت من غير نت: كل دفعة ليها رقم مرجعي فمستحيل تتسجل مرتين حتى لو الإرسال اتكرر
  let payRejected = [];
  async function pushPay() {
    payRejected = [];
    for (const [k, v] of Object.entries(Q().pay)) {
      try {
        await api('/api/trips/' + v.trip_id + '/payments/', { method: 'POST', json: { makhdoum_id: v.makhdoum_id, amount: v.amount, note: v.note, client_ref: v.client_ref } });
        removeSent('pay', [[k, v]]);
      } catch (e) {
        if ([400, 403, 404].includes(e.status)) { payRejected.push(v.name + ' (' + v.amount + '): ' + e.message); removeSent('pay', [[k, v]]); } else throw e;
      }
    }
    return payRejected.length;
  }

  async function syncNow(silent) {
    if (syncing || !S.token || pending() === 0) { if (!silent && pending() === 0) toast('كل البيانات متزامنة ✅'); return; }
    syncing = true;
    updateSyncBox();
    let rejected = 0;
    let failed = null;
    try {
      rejected += await pushType('att', '/api/attendance/');
      await pushFin(); // بعد الحضور: عشان الباقي يتسجل غياب
      rejected += await pushType('eft', '/api/eftikad/');
      await pushPay();
    } catch (e) { failed = e; }
    syncing = false;
    updateSyncBox();
    if (failed) { if (!silent || !failed.offline) toast(failed.offline ? 'لسه مفيش نت. البيانات محفوظة على موبايلك وهتتبعت لوحدها.' : failed.message); return; }
    if (payRejected.length) toast('دفعة اترفضت ومتسجلتش: ' + payRejected.join(' | '));
    else if (rejected) toast(rejected + ' سجل اترفض لأنه مش من مخدومين مرحلتك');
    else if (!silent) toast('تمت المزامنة ✅');
  }

  function updateSyncBox() {
    const box = $('#syncbox');
    if (!box) return;
    const n = pending();
    if (n === 0) { box.innerHTML = '<div class="card center muted">✅ كل البيانات متزامنة مع السيرفر</div>'; return; }
    box.innerHTML = '<div class="card"><b>🔄 ' + n + ' سجل في انتظار الإرسال</b>' +
      '<div class="muted" style="margin:4px 0 10px">' + (S.online ? (syncing ? 'جاري الإرسال...' : 'هيتبعتوا تلقائياً') : 'هيتبعتوا أول ما النت يرجع') + '</div>' +
      '<button class="btn block" data-act="sync"' + (syncing ? ' disabled' : '') + '>مزامنة الآن</button></div>';
  }

  // ======================================================== البيانات الأساسية
  async function refreshBase(force) {
    // عشان منستهلكش من السيرفر: مبنحدّث البيانات الأساسية غير كل 15 دقيقة (أو لما نطلب بالقوة)
    if (!force && Date.now() - LS.get('ch_base_ts', 0) < 15 * 60 * 1000 && LS.get('ch_school')) return;
    const me = await api('/api/me/');
    S.me = me; LS.set('ch_me', me);
    LS.set('ch_school', await api('/api/makhdomeen/'));
    const act = {};
    for (const a of me.activities || []) { act[a.id] = await api('/api/makhdomeen/?activity_id=' + a.id); }
    LS.set('ch_act', act);
    LS.set('ch_base_ts', Date.now());
  }

  // ======================================================== الإشعارات (Push)
  const b64ToU8 = (b64) => {
    const raw = atob((b64 + '='.repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/'));
    return Uint8Array.from(raw, (c) => c.charCodeAt(0));
  };
  async function swReg() { return withTimeout(navigator.serviceWorker.ready, 2500); }
  async function pushStatus() {
    if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) return 'unsupported';
    if (Notification.permission === 'denied') return 'denied';
    try { const sub = await (await swReg()).pushManager.getSubscription(); return sub && Notification.permission === 'granted' ? 'on' : 'off'; } catch (e) { return 'unsupported'; }
  }
  let pushKeyInfo = null;   // رد السيرفر عن حالة الإشعارات (بيتحمّل مرة)
  async function getPushKey(force) {
    if (!pushKeyInfo || force) { try { pushKeyInfo = await api('/api/push/key/'); } catch (e) { pushKeyInfo = null; } }
    return pushKeyInfo;
  }
  function pushReason(reason) {
    if (reason === 'no_lib') return 'مكتبة الإشعارات (pywebpush) مش متسطبة على السيرفر. من Bash console شغّل: pip install pywebpush  ثم اضغط Reload من تاب Web.';
    if (reason === 'no_keys') return 'السيرفر معرفش يولّد مفاتيح الإشعارات (ملف .vapid_keys.json). اعمل Reload من تاب Web، ولو فضلت شغّل: python manage.py check_push';
    return 'الإشعارات لسه مش مفعلة على السيرفر.';
  }
  async function renderPushBox() {
    const box = $('#pushbox');
    if (!box) return;
    const st = await pushStatus();
    if (!box.isConnected) return;
    const ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
    if (st === 'unsupported') box.innerHTML = ios && !isStandalone() ? '<div class="banner">🔔 عشان توصلك إشعارات على الآيفون: ثبّت التطبيق على الشاشة الرئيسية الأول (iOS 16.4 أو أحدث) وافتحه منها.</div>' : '';
    else if (st === 'denied') box.innerHTML = '<div class="banner">🔕 الإشعارات متمنوعة للتطبيق. فعّلها من إعدادات الموبايل ثم افتح التطبيق تاني.</div>';
    else if (st === 'off') {
      const k = await getPushKey();
      if (!box.isConnected) return;
      if (k && !k.enabled) box.innerHTML = '<div class="banner">🔔 ' + esc(pushReason(k.reason)) + '</div>';
      else box.innerHTML = '<div class="card"><b>🔔 إشعارات التنبيهات</b><div class="muted" style="margin:4px 0 10px">فعّلها عشان يوصلك تنبيه أبونا وأمين الخدمة وتنبيهات نشاطك على الموبايل.</div><button class="btn block" data-act="push-on">تفعيل الإشعارات</button></div>';
    } else box.innerHTML = '<div class="card center muted">🔔 الإشعارات مفعلة على الجهاز ده <button class="btn ghost sm" data-act="push-test" style="margin-right:8px">جرّب</button><button class="btn ghost sm" data-act="push-off" style="margin-right:6px">إيقاف</button></div>';
  }
  async function enablePush() {
    try {
      if (!('Notification' in window) || !('serviceWorker' in navigator) || !('PushManager' in window)) { toast('الجهاز أو المتصفح ده مش بيدعم الإشعارات'); return; }
      // لازم نطلب الإذن مباشرة من الضغطة (الآيفون بيرفض لو فيه انتظار للنت قبلها)
      const perm = await Notification.requestPermission();
      if (perm !== 'granted') { toast('لازم تسمح بالإشعارات'); renderPushBox(); return; }
      const k = await getPushKey(true);
      if (!k) { toast('مفيش اتصال بالسيرفر'); return; }
      if (!k.enabled) { toast(pushReason(k.reason)); renderPushBox(); return; }
      const reg = await swReg();
      const key = b64ToU8(k.public_key);
      let sub = await reg.pushManager.getSubscription();
      if (sub && sub.options && sub.options.applicationServerKey) {   // لو مفتاح السيرفر اتغيّر نلغي الاشتراك القديم
        const old = new Uint8Array(sub.options.applicationServerKey);
        if (old.length !== key.length || old.some((v, i) => v !== key[i])) { await sub.unsubscribe(); sub = null; }
      }
      if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      await api('/api/push/subscribe/', { method: 'POST', json: sub.toJSON() });
      toast('تم تفعيل الإشعارات ✅');
    } catch (e) { toast(e.message === 'timeout' ? 'مقدرتش أفعّل الإشعارات على الجهاز ده' : (e.message || 'مقدرتش أفعّل الإشعارات')); }
    renderPushBox();
  }
  async function testPush() {
    try {
      await syncPushSubscription();
      const r = await api('/api/push/test/', { method: 'POST', json: {} });
      if (r.status !== 'ok') toast(pushReason(r.status));
      else if (!r.devices) toast('مفيش جهاز مسجّل لحسابك. اضغط إيقاف ثم فعّل الإشعارات تاني.');
      else if (r.sent) toast('اتبعت إشعار تجريبي ✅ لو مجاش خلال ثواني بلّغ المسؤول' + (r.failed ? ' (فشل ' + r.failed + ' جهاز)' : ''));
      else toast('فشل الإرسال: ' + (r.errors.join(' | ') || 'سبب غير معروف'));
    } catch (e) { toast(e.message); }
  }
  async function disablePush() {
    try {
      const sub = await (await swReg()).pushManager.getSubscription();
      if (sub) { try { await api('/api/push/unsubscribe/', { method: 'POST', json: { endpoint: sub.endpoint } }); } catch (e) { /* مش مهم */ } await sub.unsubscribe(); }
    } catch (e) { /* ignore */ }
    renderPushBox();
  }
  async function syncPushSubscription() { // بيربط الجهاز بالمستخدم الحالي (لو بدّل حساب على نفس الموبايل)
    try {
      if ((await pushStatus()) !== 'on') return;
      const sub = await (await swReg()).pushManager.getSubscription();
      await api('/api/push/subscribe/', { method: 'POST', json: sub.toJSON() });
    } catch (e) { /* ignore */ }
  }

  // ======================================================== تسجيل الدخول / الخروج
  function forceLogout() {
    S.token = null; S.me = null;
    ['ch_token', 'ch_me', 'ch_school', 'ch_act', 'ch_eft', 'ch_notes', 'ch_base_ts', 'ch_bdbanner', 'ch_pending', 'ch_notes_seen', 'ch_cur', 'ch_risk', 'ch_stage', 'ch_plans', 'ch_plans_ts', 'ch_trip_cache', 'ch_trips_list'].forEach(LS.del);
    try { Object.keys(localStorage).filter((k) => k.indexOf('ch_c:') === 0).forEach(LS.del); } catch (e) { /* ignore */ }
    renderLogin();
  }

  async function doLogout() {
    if (pending() > 0 && S.online) await syncNow(true);
    if (pending() > 0 && !confirm('فيه بيانات لسه ماتبعتتش وهتتمسح لو خرجت. تكمل؟')) return;
    LS.del('ch_queue');
    try {
      if ('serviceWorker' in navigator && 'PushManager' in window) {
        const sub = await (await swReg()).pushManager.getSubscription();
        if (sub) await api('/api/push/unsubscribe/', { method: 'POST', json: { endpoint: sub.endpoint } });
      }
    } catch (e) { /* مش مهم */ }
    try { await api('/api/logout/', { method: 'POST' }); } catch (e) { /* مش مهم */ }
    forceLogout();
  }

  async function doLogin() {
    const u = $('#lg_u').value.trim();
    const p = $('#lg_p').value;
    const err = $('#lg_err');
    const btn = $('[data-act=login]');
    err.textContent = '';
    if (!u || !p) { err.textContent = 'اكتب اسم المستخدم وكلمة السر.'; return; }
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span>';
    S.token = null;
    try {
      const data = await api('/api-token-auth/', { method: 'POST', json: { username: u, password: p } });
      S.token = data.token; LS.set('ch_token', S.token);
      delete data.token;
      S.me = data; LS.set('ch_me', data);
      location.hash = '#home';
      await render();
      refreshBase(true).then(() => { if (pageName() === 'home') render(); }).catch(() => {});
      syncPushSubscription();
    } catch (e) {
      err.textContent = e.offline ? 'محتاج إنترنت في أول تسجيل دخول.' :
        e.status === 400 ? 'اسم المستخدم أو كلمة السر غير صحيحة.' :
        e.status === 429 ? 'محاولات كتير. استنى دقيقة وجرّب تاني.' : e.message;
      btn.disabled = false; btn.textContent = 'دخول';
    }
  }

  // ======================================================== تثبيت التطبيق
  let deferredPrompt = null;
  window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); deferredPrompt = e; const b = $('#installbox'); if (b) b.hidden = false; });
  function installBanner() {
    if (isStandalone()) return '';
    if (/iphone|ipad|ipod/i.test(navigator.userAgent)) {
      return '<div class="banner">📲 لتثبيت التطبيق على الآيفون: افتح الرابط من <b>Safari</b> ← زر المشاركة ⬆️ ← <b>إضافة إلى الشاشة الرئيسية</b>.</div>';
    }
    return '<div class="banner" id="installbox"' + (deferredPrompt ? '' : ' hidden') + '>📲 ثبّت التطبيق على موبايلك <button class="btn sm" data-act="install" style="margin-right:8px">تثبيت</button></div>';
  }

  // ======================================================== الهيكل العام
  const TABS = [['home', '🏠', 'الرئيسية'], ['att', '✅', 'الغياب'], ['eft', '📞', 'الافتقاد'], ['prep', '📖', 'التحضير'], ['cur', '📚', 'المنهج']];
  const pageName = () => (location.hash || '#home').slice(1).split('?')[0];
  const pendingPreps = () => (isAmin() ? LS.get('ch_pending', 0) : 0);
  const riskPending = () => LS.get('ch_risk', 0);
  const tbadge = (id, n) => '<span class="tbadge" id="' + id + '"' + (n ? '' : ' hidden') + '>' + n + '</span>';
  const AMIN_ONLY = ['bday', 'stage', 'report', 'fin', 'kat', 'gifts', 'pdf', 'addkids'];

  function shell(page) {
    const me = S.me || {};
    const name = me.khadem ? me.khadem.full_name : (me.username || '');
    const pp = pendingPreps();
    return '<div class="app"><header class="top"><span class="bg">⛪</span>' +
      '<button class="logout" data-act="logout">خروج</button>' +
      '<h1><span class="x">✝</span>كنيسة الشهيد العظيم مارجرجس</h1>' +
      '<div class="sub"><span>' + esc(name) + '</span><span class="pill ' + (S.online ? 'on' : 'off') + '" id="netpill">' + (S.online ? 'متصل' : 'بدون نت') + '</span></div>' +
      '</header><main id="view"></main></div>' +
      '<nav class="tabs"><div class="in">' +
      TABS.map(([id, ic, label]) => '<a href="#' + id + '" class="' + (id === page ? 'sel' : '') + '"><span class="ic">' + ic + '</span>' + label +
        (id === 'prep' ? tbadge('tb-prep', pp) : '') + (id === 'eft' ? tbadge('tb-eft', riskPending()) : '') + '</a>').join('') +
      '</div></nav>';
  }
  function setRisk(n) {
    LS.set('ch_risk', n);
    const b = $('#tb-eft');
    if (b) { b.textContent = n; b.hidden = !n; }
    const t = $('#bd-risk');
    if (t) { t.textContent = n; t.hidden = !n; }
  }
  function setPending(n) {
    LS.set('ch_pending', n);
    const b = $('#tb-prep');
    if (b) { b.textContent = n; b.hidden = !n; }
  }

  function renderLogin() {
    root.innerHTML = '<div class="app login"><header class="top"><span class="bg">⛪</span>' +
      '<h1><span class="x">✝</span>كنيسة الشهيد العظيم مارجرجس</h1><div class="sub">تسجيل دخول الخدام</div></header>' +
      '<main><div class="card"><label class="f">اسم المستخدم</label>' +
      '<input type="text" id="lg_u" autocomplete="username" autocapitalize="none" autocorrect="off">' +
      '<label class="f">كلمة السر</label><input type="password" id="lg_p" autocomplete="current-password">' +
      '<div id="lg_err" style="color:var(--bad);font-weight:600;margin:10px 0;min-height:20px"></div>' +
      '<button class="btn block" data-act="login">دخول</button></div>' + installBanner() + '</main></div>';
  }

  const VIEWS = {};
  async function render() {
    closeScanner();
    if (!S.token) { renderLogin(); return; }
    let page = VIEWS[pageName()] ? pageName() : 'home';
    if (AMIN_ONLY.includes(page) && !isAmin()) page = 'home'; // شاشات الأمين وأبونا بس
    if (page === 'errors' && !isTop()) page = 'home';
    root.innerHTML = shell(page);
    const v = $('#view'); // بنمسك العنصر ده: لو اتنقلت لصفحة تانية الكتابة هتروح لعنصر قديم و مش هتبوّظ حاجة
    window.scrollTo(0, 0);
    try { await VIEWS[page](v); } catch (e) {
      if (!e.status && !e.offline) reportClientError(e, page);
      if (v.isConnected) v.innerHTML = '<div class="card empty">' + esc(e.message) + '</div>';
    }
  }

  // ======================================================== الرئيسية
  const unreadCount = (rows) => {
    const seen = LS.get('ch_notes_seen');
    const me = (S.me && S.me.username) || '';
    return rows.filter((n) => n.sender_name !== me && (!seen || Date.parse(n.created_at) > Date.parse(seen))).length;
  };

  VIEWS.home = async (v) => {
    const me = S.me || {};
    const acts = me.activities || [];
    const first = me.khadem ? me.khadem.full_name.split(' ')[0] : me.username;
    const pp = pendingPreps();
    v.innerHTML = installBanner() + (isViewer() ? '<div class="banner">👁️ حسابك للقراءة فقط: تقدر تشوف كل حاجة بس مش تعدّل.</div>' : '') +
      '<div class="card"><h2>👋 أهلاً ' + esc(first) + '</h2>' +
      '<div class="muted">' + esc(me.khadem ? me.khadem.role_label : (me.is_superuser ? 'سوبر أدمن' : '')) + (me.stage ? ' · ' + esc(me.stage.name) : '') + '</div>' +
      (acts.length ? '<div class="chips" style="margin-top:10px">' + acts.map((a) => '<span class="chip">' + esc(a.name) + '</span>').join('') + '</div>' : '') + '</div>' +
      '<a class="banner bd3" href="#prep" id="prepbanner"' + (pp ? '' : ' hidden') + '>📖 فيه ' + pp + ' تحضير في انتظار مراجعتك</a>' +
      '<a class="banner bd4" href="#eft" id="riskbanner"' + (riskPending() ? '' : ' hidden') + '>⚠️ ' + riskPending() + ' مخدوم محتاجين افتقاد (غابوا كتير)</a>' +
      (isAmin() ? '<a class="banner bd2" href="#bday" id="bdbanner" hidden></a>' : '') +
      '<input type="text" id="homesearch" placeholder="🔍 ابحث بالاسم أو الكود أو التليفون" style="margin-bottom:12px" autocomplete="off">' +
      '<a class="banner bd4" href="#kat" id="alertbanner" hidden></a><div class="banner" id="backupbanner" hidden></div><div id="plancard"></div>' +
      '<div id="pushbox"></div><div id="syncbox"></div>' +
      '<div class="grid">' +
      '<a class="tile" href="#att"><span class="ic">✅</span>تسجيل الغياب</a>' +
      '<a class="tile" href="#eft"><span class="ic">📞</span>الافتقاد<span class="badge" id="bd-risk"' + (riskPending() ? '' : ' hidden') + '>' + riskPending() + '</span></a>' +
      '<a class="tile" href="#prep"><span class="ic">📖</span>' + (isAmin() ? 'مراجعة التحضير' : 'التحضير') + '<span class="badge" id="bd-prep"' + (pp ? '' : ' hidden') + '>' + pp + '</span></a>' +
      '<a class="tile" href="#cur"><span class="ic">📚</span>المنهج</a>' +
      '<a class="tile" href="#tasks"><span class="ic">✅</span>مهامي<span class="badge" id="bd-tasks" hidden></span></a><a class="tile" href="#plans"><span class="ic">🗓️</span>خطة المنهج</a>' +
      '<a class="tile" href="#search"><span class="ic">🔍</span>بحث</a><a class="tile" href="#bulk"><span class="ic">📣</span>رسالة جماعية</a><a class="tile" href="#help"><span class="ic">❓</span>مساعدة</a>' +
      '<a class="tile" href="#trips"><span class="ic">🚌</span>الرحلات</a><a class="tile" href="#exams"><span class="ic">📝</span>الدرجات</a>' +
      (isAmin() ? '<a class="tile" href="#bday"><span class="ic">🎂</span>أعياد الميلاد</a>' : '') +
      '<a class="tile" href="#notes"><span class="ic">🔔</span>التنبيهات<span class="badge" id="bd-notes" hidden></span></a>' +
      (isAmin() ? '<a class="tile" href="#stage"><span class="ic">📊</span>مرحلتي</a><a class="tile" href="#report"><span class="ic">📈</span>التقارير</a><a class="tile" href="#fin"><span class="ic">💰</span>الخزنة</a><a class="tile" href="#kat"><span class="ic">🧑‍🏫</span>حضور الخدام</a><a class="tile" href="#gifts"><span class="ic">🎁</span>المواظبين</a><a class="tile" href="#pdf"><span class="ic">📄</span>تقارير PDF</a><a class="tile" href="#addkids"><span class="ic">➕</span>إضافة مخدومين</a>' : '') +
      (isTop() ? '<a class="tile" href="#errors"><span class="ic">🛠️</span>سجل الأخطاء</a>' : '') +
      '</div>';
    updateSyncBox();
    renderPushBox();

    const showBd = (r) => {
      const b = v.querySelector('#bdbanner');
      if (b && r && r.count) { b.hidden = false; b.textContent = '🎂 ' + r.count + ' عيد ميلاد في شهر ' + MONTHS[r.month - 1] + (r.records.some((x) => x.is_today) ? ' · فيه واحد النهارده 🎉' : ''); }
    };
    if (isAmin()) {
      const cached = LS.get('ch_bdbanner');
      if (cached && cached.day === todayISO() && Date.now() - cached.ts < 30 * 60 * 1000) { showBd(cached.data); } else {
        api('/api/birthdays/').then((r) => { LS.set('ch_bdbanner', { ts: Date.now(), day: todayISO(), data: r }); showBd(r); }).catch(() => { if (cached) showBd(cached.data); });
      }
    }
    cachedApi('/api/notifications/', 45000).then((rows) => {
      LS.set('ch_notes', rows);
      const n = unreadCount(rows);
      const b = v.querySelector('#bd-notes');
      if (b && n) { b.textContent = n; b.hidden = false; }
    }).catch(() => {});
    ensurePlans().then(() => {
      const cur = (LS.get('ch_plans', []) || []).find((p) => p.is_current);
      const box = v.querySelector('#plancard');
      if (box && cur) box.innerHTML = '<a class="banner bd3" href="#plans">📚 درس الأسبوع: <b>' + esc(cur.title) + '</b></a>';
    });
    cachedApi('/api/summary/', 45000).then((r) => {
      setRisk(r.at_risk_pending || 0);
      const tb = v.querySelector('#bd-tasks');
      if (tb && r.tasks_pending) { tb.textContent = r.tasks_pending; tb.hidden = false; }
      const ab = v.querySelector('#alertbanner');
      if (ab && r.khadem_alerts && r.khadem_alerts.length) { ab.hidden = false; ab.textContent = '🧑‍🏫 خدام غابوا مرتين ورا بعض: ' + r.khadem_alerts.map((k) => k.name).join('، '); }
      const bb = v.querySelector('#backupbanner');
      if (bb && S.me.is_superuser && (r.backup_days === null || r.backup_days > 7)) {
        bb.hidden = false;
        bb.innerHTML = '💾 ' + (r.backup_days === null ? 'مفيش نسخة احتياطية لحد دلوقتي.' : 'آخر نسخة احتياطية من ' + r.backup_days + ' يوم.') + ' <button class="btn sm" data-act="bk-download" style="margin-right:8px">⬇️ نزّل نسخة</button>';
      }
      const rb = v.querySelector('#riskbanner');
      if (rb) { rb.hidden = !r.at_risk_pending; rb.textContent = '⚠️ ' + r.at_risk_pending + ' مخدوم محتاجين افتقاد (غابوا كتير)'; }
      if (isAmin()) {
        setPending(r.pending_preps);
        const bn = v.querySelector('#prepbanner'); const bd = v.querySelector('#bd-prep');
        if (bn) { bn.hidden = !r.pending_preps; bn.textContent = '📖 فيه ' + r.pending_preps + ' تحضير في انتظار مراجعتك'; }
        if (bd) { bd.hidden = !r.pending_preps; bd.textContent = r.pending_preps; }
      }
    }).catch(() => {});
    if (S.online) refreshBase().catch(() => {});
  };

  // ======================================================== الغياب (QR + كتابة الكود + إنهاء الكشف)
  const A = { src: 'school', date: todayISO(), marks: {} };
  const attList = () => (A.src === 'school' ? LS.get('ch_school', []) : (LS.get('ch_act', {})[A.src] || []));

  async function loadMarks() {
    A.marks = {};
    try {
      const rows = await api('/api/attendance/?date=' + A.date + (A.src !== 'school' ? '&activity_id=' + A.src : ''));
      rows.forEach((r) => { A.marks[r.makhdoum] = r.status; });
    } catch (e) { /* أوفلاين: هنكمل بالمحفوظ على الموبايل */ }
    const q = Q();
    Object.values(q.att).forEach((r) => {
      if (r.date === A.date && String(r.activity_id || 'school') === String(A.src)) A.marks[r.makhdoum_id] = r.status;
    });
    if (q.fin[(A.src === 'school' ? 0 : A.src) + '|' + A.date]) { // الكشف اتقفل: الباقي غياب
      attList().forEach((m) => { if (!A.marks[m.id]) A.marks[m.id] = 'غياب'; });
    }
  }

  function attStats(list) {
    let p = 0, a = 0;
    list.forEach((m) => { if (A.marks[m.id] === 'حضور') p++; else if (A.marks[m.id] === 'غياب') a++; });
    return { p, a, u: list.length - p - a };
  }
  function statsHTML(list) {
    const s = attStats(list);
    return '<div class="stat p"><b>' + s.p + '</b>حضور</div><div class="stat a"><b>' + s.a + '</b>غياب</div><div class="stat u"><b>' + s.u + '</b>لم يُسجَّل</div>';
  }
  function drawAtt(box) {
    const list = attList();
    if (!list.length) {
      box.innerHTML = '<div class="card empty">' + (A.src === 'school'
        ? 'مفيش مخدومين في مرحلتك. اطلب من الإدارة تتأكد إنك متسجل على مرحلة.'
        : 'مفيش أعضاء في النشاط ده.') + '</div>';
      return;
    }
    box.innerHTML =
      '<div class="card"><h2>📷 تحضير بالكود</h2>' +
      '<button class="btn block" data-act="scan-open">📷 مسح QR</button>' +
      '<div class="codebox"><input type="text" id="codeinp" placeholder="أو اكتب كود المخدوم (مثال S101)" autocapitalize="characters" autocomplete="off">' +
      '<button class="btn ghost" data-act="code-go">تسجيل</button></div></div>' +
      '<div class="card"><div class="stats" id="attstats">' + statsHTML(list) + '</div>' +
      '<button class="btn ghost block sm" data-act="allpresent">الكل حاضر</button>' +
      list.map((m) => '<div class="row" data-row="' + m.id + '"><div class="nm"><b class="lnk" data-act="open-profile" data-id="' + m.id + '">' + esc(m.name) + '</b><span class="muted">' + esc(m.code) + '</span></div>' +
        '<div class="seg"><button class="p ' + (A.marks[m.id] === 'حضور' ? 'sel' : '') + '" data-act="mark" data-id="' + m.id + '" data-s="حضور">حضر</button>' +
        '<button class="a ' + (A.marks[m.id] === 'غياب' ? 'sel' : '') + '" data-act="mark" data-id="' + m.id + '" data-s="غياب">غاب</button></div></div>').join('') + '</div>' +
      '<div class="card"><button class="btn bad block" data-act="finalize">إنهاء الكشف وتسجيل الباقي غياب</button>' +
      '<p class="muted" style="margin:8px 0 0">لما تخلص، اللي ماتسجلوش حضور هيتسجلوا غياب تلقائياً.</p></div>';
  }
  function setMark(id, status) {
    A.marks[id] = status;
    queueAtt({ makhdoum_id: Number(id), date: A.date, status, activity_id: A.src === 'school' ? null : Number(A.src) });
    const row = $('[data-row="' + id + '"]');
    if (row) {
      row.querySelector('.p').classList.toggle('sel', status === 'حضور');
      row.querySelector('.a').classList.toggle('sel', status === 'غياب');
    }
    const st = $('#attstats');
    if (st) st.innerHTML = statsHTML(attList());
  }
  function codeFromText(text) {
    const t = String(text || '').trim();
    try { const c = new URL(t).searchParams.get('code'); if (c) return c.trim().toUpperCase().slice(0, 20); } catch (e) { /* مش رابط */ }
    return t.toUpperCase().slice(0, 20);
  }
  function markByCode(raw) {
    const code = codeFromText(raw);
    if (!code) return null;
    const m = attList().find((x) => String(x.code).toUpperCase() === code);
    if (!m) { toast('الكود ' + code + ' مش من مخدومين المرحلة/النشاط ده'); return null; }
    setMark(m.id, 'حضور');
    return m;
  }
  function finalizeAtt() {
    const list = attList();
    if (!list.length) return;
    const unmarked = list.filter((m) => !A.marks[m.id]);
    const msg = unmarked.length ? 'هيتسجل ' + unmarked.length + ' مخدوم غياب (اللي ماسجلتهمش). تكمل؟' : 'كل المخدومين متسجلين. تأكيد إنهاء الكشف؟';
    if (!confirm(msg)) return;
    queueFin({ date: A.date, activity_id: A.src === 'school' ? null : Number(A.src) });
    unmarked.forEach((m) => { A.marks[m.id] = 'غياب'; });
    drawAtt($('#attlist'));
    toast('تم إنهاء الكشف ✅');
  }

  VIEWS.att = async (v) => {
    const acts = (S.me && S.me.activities) || [];
    v.innerHTML = '<div class="card"><h2>✅ تسجيل الغياب</h2><label class="f">النوع</label>' +
      '<select data-chg="att-src"><option value="school">مدارس الأحد</option>' +
      acts.map((a) => '<option value="' + a.id + '">' + esc(a.name) + '</option>').join('') + '</select>' +
      '<label class="f">التاريخ</label><input type="date" data-chg="att-date" value="' + A.date + '" max="' + todayISO() + '"></div><div id="attlist"><div class="card empty">جاري التحميل...</div></div>';
    const select = v.querySelector('select');
    if (![...select.options].some((o) => o.value === String(A.src))) A.src = 'school';
    select.value = String(A.src);
    await loadMarks();
    drawAtt(v.querySelector('#attlist'));
  };

  // ---------------- ماسح QR
  const SCAN = { running: false, stream: null, timer: 0, det: null, jsqr: null, last: '', lastAt: 0, count: 0 };
  async function loadJsQR() {
    if (window.jsQR) return window.jsQR;
    for (const url of ['https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js', 'https://unpkg.com/jsqr@1.4.0/dist/jsQR.js']) {
      try {
        await new Promise((resolve, reject) => { const s = document.createElement('script'); s.src = url; s.onload = resolve; s.onerror = reject; document.head.appendChild(s); });
        if (window.jsQR) return window.jsQR;
      } catch (e) { /* جرّب اللي بعده */ }
    }
    return null;
  }
  function closeScanner() {
    SCAN.running = false;
    clearTimeout(SCAN.timer);
    if (SCAN.stream) { SCAN.stream.getTracks().forEach((t) => t.stop()); SCAN.stream = null; }
    const ov = $('#scanner');
    if (ov) ov.remove();
  }
  function onScanned(text) {
    const code = codeFromText(text);
    const now = Date.now();
    if (!code || (code === SCAN.last && now - SCAN.lastAt < 2500)) return;
    SCAN.last = code; SCAN.lastAt = now;
    const res = (SCAN.handler || studentScan)(code) || { ok: false, label: code };
    const msg = $('#scanmsg');
    if (res.ok) { SCAN.count += 1; if (msg) msg.textContent = '✅ ' + res.label + ' (' + SCAN.count + ')'; if (navigator.vibrate) navigator.vibrate(80); } else if (msg) { msg.textContent = '❌ ' + res.label; }
  }
  function studentScan(code) {
    const m = markByCode(code);
    return m ? { ok: true, label: m.name + ' حضر' } : { ok: false, label: 'الكود ' + code + ' مش من المخدومين دول' };
  }
  async function openScanner(handler) {
    SCAN.handler = handler || studentScan;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { toast('الكاميرا مش متاحة على المتصفح ده. اكتب الكود.'); return; }
    closeScanner();
    const ov = document.createElement('div');
    ov.className = 'scan'; ov.id = 'scanner';
    ov.innerHTML = '<video playsinline muted autoplay></video><div class="scanframe"></div><div class="scanbar"><div id="scanmsg">وجّه الكاميرا على كود QR الخاص بالمخدوم</div><button class="btn ghost">إغلاق</button></div>';
    document.body.appendChild(ov);
    ov.querySelector('button').onclick = closeScanner;
    SCAN.running = true; SCAN.count = 0; SCAN.last = '';
    const video = ov.querySelector('video');
    try { SCAN.stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false }); } catch (e) {
      closeScanner(); toast('مفيش صلاحية للكاميرا. اسمح بيها من إعدادات المتصفح أو اكتب الكود.'); return;
    }
    if (!SCAN.running) { closeScanner(); return; }
    video.srcObject = SCAN.stream;
    try { await video.play(); } catch (e) { /* ignore */ }
    SCAN.det = null;
    if ('BarcodeDetector' in window) { try { SCAN.det = new window.BarcodeDetector({ formats: ['qr_code'] }); } catch (e) { SCAN.det = null; } }
    if (!SCAN.det) {
      SCAN.jsqr = await loadJsQR();
      if (!SCAN.jsqr) { closeScanner(); toast('مش قادر أحمّل قارئ الـ QR (محتاج إنترنت أول مرة). اكتب الكود يدوي.'); return; }
    }
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const tick = async () => {
      if (!SCAN.running) return;
      let text = null;
      try {
        if (video.readyState >= 2 && video.videoWidth) {
          if (SCAN.det) { const r = await SCAN.det.detect(video); if (r.length) text = r[0].rawValue; } else {
            const k = Math.min(1, 480 / video.videoWidth);
            canvas.width = Math.round(video.videoWidth * k); canvas.height = Math.round(video.videoHeight * k);
            ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
            const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
            const r = SCAN.jsqr(img.data, img.width, img.height, { inversionAttempts: 'dontInvert' });
            if (r) text = r.data;
          }
        }
      } catch (e) { /* الإطار مش جاهز */ }
      if (text) onScanned(text);
      SCAN.timer = setTimeout(tick, 220);
    };
    tick();
  }

  // ======================================================== الافتقاد (كل خدام المرحلة بيشوفوا نفس القايمة)
  const E = { week: '', records: [] };
  function overlayEft() {
    const q = Q().eft;
    const mine = S.me && S.me.khadem ? S.me.khadem.full_name : '';
    E.records.forEach((r) => {
      const p = q[r.makhdoum_id + '|' + E.week];
      if (p) { r.is_done = p.is_done; r.eftikad_type = p.eftikad_type; r.done_by = p.is_done ? mine : null; }
    });
  }
  function eftRow(r) {
    const msg = r.at_risk ? waMsg.absent(r.name) : waMsg.checkin(r.name);
    return '<div class="row' + (r.at_risk ? ' risk' : '') + '" data-erow="' + r.makhdoum_id + '"><div class="nm"><b class="lnk" data-act="open-profile" data-id="' + r.makhdoum_id + '">' + esc(r.name) + '</b><span class="muted">' + esc(r.code) + (r.is_done && r.done_by ? ' · افتقده: ' + esc(r.done_by) : '') + '</span>' +
      (r.at_risk ? '<span class="riskline">⚠️ ' + esc((r.risk_reasons || []).join(' · ')) + '</span>' : '') + '</div>' +
      (r.parent_phone ? '<a class="btn ghost sm" href="tel:' + esc(r.parent_phone) + '" aria-label="اتصال بولي الأمر">📞</a><a class="btn ok sm" target="_blank" rel="noopener" href="' + esc(waLink(r.parent_phone, msg)) + '" aria-label="رسالة واتساب">💬</a>' : '') +
      '<select data-chg="eft-type" data-id="' + r.makhdoum_id + '"' + (r.is_done ? '' : ' disabled') + '>' +
      ['مكالمة', 'زيارة', 'سوشيال'].map((t) => '<option' + (r.eftikad_type === t ? ' selected' : '') + '>' + t + '</option>').join('') + '</select>' +
      '<button class="tog ' + (r.is_done ? 'on' : '') + '" data-act="eft-tog" data-id="' + r.makhdoum_id + '" aria-label="تم الافتقاد"></button></div>';
  }
  function eftProgress() {
    const done = E.records.filter((r) => r.is_done).length;
    const total = E.records.length;
    return '<b>تم افتقاد ' + done + ' من ' + total + '</b><div class="bar"><i style="width:' + (total ? Math.round(done * 100 / total) : 0) + '%"></i></div>';
  }
  VIEWS.eft = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    let data;
    try { data = await api('/api/eftikad/'); LS.set('ch_eft', data); } catch (e) { data = LS.get('ch_eft'); if (!data) throw e; }
    E.week = String(data.week_start_date).slice(0, 10);
    E.records = data.records;
    overlayEft();
    if (!E.records.length) { v.innerHTML = '<div class="card empty">مفيش مخدومين في مرحلتك للافتقاد.</div>'; return; }
    v.innerHTML = '<div class="card"><h2>📞 الافتقاد الأسبوعي</h2><div class="muted">أسبوع يبدأ ' + fmtDate(E.week) + ' · كل خدام المرحلة بيشوفوا نفس القايمة</div>' + (data.at_risk_count ? '<div class="riskline" style="margin:8px 0">⚠️ ' + data.at_risk_count + ' محتاجين افتقاد (غابوا مرتين ورا بعض أو 3 مرات في الشهر) وظاهرين فوق</div>' : '') + '<div id="eftprog" style="margin-top:8px">' + eftProgress() + '</div></div>' +
      '<div class="card">' + E.records.map(eftRow).join('') + '</div>';
  };
  function eftToggle(id) {
    const r = E.records.find((x) => String(x.makhdoum_id) === String(id));
    if (!r) return;
    r.is_done = !r.is_done;
    if (r.is_done && !r.eftikad_type) r.eftikad_type = 'مكالمة';
    r.done_by = r.is_done && S.me && S.me.khadem ? S.me.khadem.full_name : null;
    queueEft({ makhdoum_id: r.makhdoum_id, week_start_date: E.week, is_done: r.is_done, eftikad_type: r.is_done ? r.eftikad_type : null });
    const row = $('[data-erow="' + id + '"]');
    if (row) row.outerHTML = eftRow(r);
    const pr = $('#eftprog');
    if (pr) pr.innerHTML = eftProgress();
  }

  // ======================================================== التحضير
  const P = { tab: null, filter: null, stageName: '', khadem: '', all: [] };
  function resizeImage(file, max = 1600, quality = 0.8) {
    return new Promise((resolve) => {
      if (!file.type || !file.type.startsWith('image/')) { resolve(file); return; }
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        const k = Math.min(1, max / Math.max(img.width, img.height));
        const c = document.createElement('canvas');
        c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
        c.toBlob((b) => {
          URL.revokeObjectURL(url);
          resolve(b ? new File([b], (file.name.replace(/\.[^.]+$/, '') || 'prep') + '.jpg', { type: 'image/jpeg' }) : file);
        }, 'image/jpeg', quality);
      };
      img.onerror = () => { URL.revokeObjectURL(url); resolve(file); };
      img.src = url;
    });
  }
  const STATUS = { submitted: 'في انتظار المراجعة', approved: 'معتمد ✅', needs_revision: 'يحتاج تعديل' };
  const FILTERS = [['all', 'الكل'], ['submitted', 'في الانتظار'], ['needs_revision', 'يحتاج تعديل'], ['approved', 'معتمد']];

  function prepCard(p) {
    return '<div class="card"><div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start"><b>' + esc(p.title) + '</b>' +
      '<span class="st ' + esc(p.status) + '">' + esc(STATUS[p.status] || p.status) + '</span></div>' +
      '<div class="muted">👤 ' + esc(p.khadem_name) + ' · ' + esc(p.stage_name) + ' · ' + fmtDate(p.prep_date) + '</div>' +
      (p.content ? '<p style="white-space:pre-wrap;margin:8px 0 0">' + esc(p.content) + '</p>' : '') +
      (p.images && p.images.length ? '<div class="thumbs">' + p.images.map((i) => '<a href="' + esc(i.image) + '" target="_blank" rel="noopener"><img loading="lazy" src="' + esc(i.image) + '" alt=""></a>').join('') + '</div>' : '') +
      (p.review_note ? '<div class="note">📝 ملاحظة المراجع: ' + esc(p.review_note) + '</div>' : '') +
      // التصحيح لأمين الخدمة و أبونا بس. الخادم مفيش عنده الأزرار دي (و السيرفر برضه بيمنعه)
      (isAmin() && p.status !== 'approved' ? '<div style="display:flex;gap:8px;margin-top:10px"><button class="btn ok sm" data-act="rev" data-id="' + p.id + '" data-s="approved">اعتماد</button><button class="btn bad sm" data-act="rev" data-id="' + p.id + '" data-s="needs_revision">طلب تعديل</button></div>' : '') +
      '</div>';
  }

  async function ensurePlans() {
    if (Date.now() - LS.get('ch_plans_ts', 0) < 30 * 60 * 1000 && LS.get('ch_plans')) return;
    try { LS.set('ch_plans', await api('/api/plans/')); LS.set('ch_plans_ts', Date.now()); } catch (e) { /* أوفلاين */ }
  }
  function planLine() {
    const cur = (LS.get('ch_plans', []) || []).find((p) => p.is_current);
    return cur ? '<div class="banner bd3">📚 درس الأسبوع: <b>' + esc(cur.title) + '</b>' + (cur.details ? '<br>' + esc(cur.details) : '') + '</div>' : '';
  }
  function drawPrepList(body) {
    const list = body && body.querySelector('#preplist');
    if (!list) return;
    const all = P.all || [];
    const stages = [...new Set(all.map((p) => p.stage_name))].sort();
    const khadems = [...new Set(all.map((p) => p.khadem_name))].sort();
    const opt = (items, sel, allLabel) => '<option value="">' + allLabel + '</option>' + items.map((x) => '<option' + (x === sel ? ' selected' : '') + '>' + esc(x) + '</option>').join('');
    const filters = (isTop() && stages.length > 1 ? '<select data-chg="prep-stage" style="margin-bottom:8px">' + opt(stages, P.stageName, 'كل المراحل') + '</select>' : '') +
      (isAmin() && khadems.length > 1 ? '<select data-chg="prep-khadem">' + opt(khadems, P.khadem, 'كل الخدام') + '</select>' : '');
    const rows = all.filter((p) => (!P.stageName || p.stage_name === P.stageName) && (!P.khadem || p.khadem_name === P.khadem));
    list.innerHTML = (filters ? '<div class="card" style="padding:10px">' + filters + '</div>' : '') + (rows.length ? rows.map(prepCard).join('') : '<div class="card empty">لا توجد تحضيرات في القسم ده.</div>');
  }
  VIEWS.prep = async (v) => {
    if (P.tab === null) P.tab = isAmin() ? 'list' : 'new';
    if (P.filter === null) P.filter = isAmin() ? 'submitted' : 'all';
    const listLabel = isAmin() ? 'تحضيرات الخدام' : 'تحضيراتي';
    v.innerHTML = '<div class="seg2"><button data-act="prep-tab" data-t="new" class="' + (P.tab === 'new' ? 'sel' : '') + '">رفع تحضير</button>' +
      '<button data-act="prep-tab" data-t="list" class="' + (P.tab === 'list' ? 'sel' : '') + '">' + listLabel + '</button></div><div id="prepbody"></div>';
    const body = v.querySelector('#prepbody');
    if (P.tab === 'new') {
      await ensurePlans();
      body.innerHTML = '<div class="card"><h2>📖 تحضير جديد</h2>' + planLine() + '<label class="f">عنوان الدرس</label><input type="text" id="p_title" maxlength="200">' +
        '<label class="f">نص التحضير (اختياري)</label><textarea id="p_content"></textarea>' +
        '<label class="f">صور التحضير</label><input type="file" id="p_files" accept="image/*" multiple data-chg="prep-files">' +
        '<div class="muted" id="p_count" style="margin:6px 0 12px">لم يتم اختيار صور</div>' +
        '<button class="btn block" data-act="prep-send">رفع التحضير</button>' +
        '<p class="muted" style="margin-bottom:0">الرفع محتاج إنترنت. الصور بتتصغّر تلقائياً عشان تترفع بسرعة. التحضير بيروح لأمين الخدمة وأبونا يراجعوه. وتحضيراتك القديمة اللي اتراجعت بتتمسح تلقائياً أول ما ترفع تحضير جديد (عشان المساحة).</p></div>';
    } else {
      body.innerHTML = '<div class="fchips">' + FILTERS.map(([k, label]) => '<button data-act="prep-filter" data-f="' + k + '" class="' + (P.filter === k ? 'sel' : '') + '">' + label + '</button>').join('') + '</div><div id="preplist"><div class="card empty">جاري التحميل...</div></div>';
      P.all = await api('/api/lessons/' + (P.filter !== 'all' ? '?status=' + P.filter : ''));
      drawPrepList(body);
    }
  };

  async function prepSend() {
    const title = $('#p_title').value.trim();
    const content = $('#p_content').value.trim();
    const files = [...$('#p_files').files];
    if (!title) { toast('اكتب عنوان الدرس'); return; }
    if (!files.length && !content) { toast('ارفع صورة أو اكتب نص التحضير'); return; }
    if (!S.online) { toast('الرفع محتاج إنترنت'); return; }
    const btn = $('[data-act=prep-send]');
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span> جاري الرفع...';
    try {
      const fd = new FormData();
      fd.append('title', title); fd.append('content', content);
      for (const f of files) { fd.append('images', await resizeImage(f)); }
      await api('/api/lessons/', { method: 'POST', form: fd });
      toast('تم رفع التحضير ✅');
      P.tab = 'list'; P.filter = 'all';
      render();
    } catch (e) {
      toast(e.message);
      btn.disabled = false; btn.textContent = 'رفع التحضير';
    }
  }

  async function review(id, status) {
    let note = '';
    if (status === 'needs_revision') {
      note = (prompt('اكتب التعديل المطلوب:') || '').trim();
      if (!note) return;
    }
    try {
      await api('/api/lessons/' + id + '/review/', { method: 'POST', json: { status, note } });
      toast('تم'); LS.set('ch_pending', Math.max(0, LS.get('ch_pending', 0) - 1)); render();
    } catch (e) { toast(e.message); }
  }

  // ======================================================== المنهج (كتب PDF)
  VIEWS.cur = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    let rows;
    try { rows = await api('/api/curriculum/'); LS.set('ch_cur', rows); } catch (e) { rows = LS.get('ch_cur'); if (!rows) throw e; }
    if (!rows.length) { v.innerHTML = '<div class="card empty">لسه مفيش كتب منهج مرفوعة لمرحلتك.</div>'; return; }
    v.innerHTML = '<div class="card"><h2>📚 المنهج</h2><div class="muted">الكتب اللي بنشرح منها. اضغط "فتح" عشان يتفتح الـ PDF.</div></div>' +
      rows.map((b) => '<div class="card"><div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start"><b>' + esc(b.title) + '</b>' +
        '<span class="chip in">' + esc(b.stage_name) + '</span></div>' +
        (b.description ? '<p class="muted" style="white-space:pre-wrap;margin:6px 0 0">' + esc(b.description) + '</p>' : '') +
        '<div style="display:flex;gap:8px;align-items:center;margin-top:10px"><a class="btn sm" href="' + esc(b.url) + '" target="_blank" rel="noopener">📖 فتح</a>' +
        '<span class="muted">' + (b.size_mb ? b.size_mb + ' ميجا' : '') + '</span></div></div>').join('');
  };

  // ======================================================== أعياد الميلاد
  const B = { month: new Date().getMonth() + 1 };
  function waLink(phone, text) {
    let d = String(phone).replace(/[^\d+]/g, '');
    if (d.startsWith('+')) d = d.slice(1); else if (d.startsWith('00')) d = d.slice(2); else if (d.startsWith('0')) d = '20' + d.slice(1);
    return 'https://wa.me/' + d + (text ? '?text=' + encodeURIComponent(text) : '');
  }
  VIEWS.bday = async (v) => {
    v.innerHTML = '<div class="card"><h2>🎂 أعياد الميلاد</h2><select data-chg="bd-month">' +
      MONTHS.map((m, i) => '<option value="' + (i + 1) + '"' + (B.month === i + 1 ? ' selected' : '') + '>' + m + '</option>').join('') + '</select></div><div id="bdlist"><div class="card empty">جاري التحميل...</div></div>';
    let data;
    try { data = await api('/api/birthdays/?month=' + B.month); LS.set('ch_bd_' + B.month, data); } catch (e) { data = LS.get('ch_bd_' + B.month); if (!data) throw e; }
    const box = v.querySelector('#bdlist');
    if (!data.records.length) { box.innerHTML = '<div class="card empty">مفيش أعياد ميلاد مسجلة في الشهر ده.</div>'; return; }
    box.innerHTML = '<div class="card"><div class="muted">' + data.count + ' عيد ميلاد في شهر ' + MONTHS[B.month - 1] + '</div>' +
      data.records.map((r) => '<div class="bd ' + (r.is_today ? 'today' : '') + '"><div class="day">' + r.day + '</div><div class="nm"><b>' + esc(r.name) + (r.is_today ? ' 🎉' : '') + '</b>' +
        '<div class="muted">' + esc(r.stage_name) + ' · هيكمل ' + r.turning_age + ' سنة</div></div>' +
        (r.parent_phone ? '<a class="btn ghost sm" href="tel:' + esc(r.parent_phone) + '">📞</a><a class="btn ok sm" target="_blank" rel="noopener" href="' + esc(waLink(r.parent_phone, waMsg.birthday(r.name))) + '">واتساب</a>' : '') +
        '</div>').join('') + '</div>';
  };

  // ======================================================== التنبيهات
  VIEWS.notes = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    let rows;
    try { rows = await api('/api/notifications/'); LS.set('ch_notes', rows); } catch (e) { rows = LS.get('ch_notes'); if (!rows) throw e; }
    if (rows.length) LS.set('ch_notes_seen', rows[0].created_at); // الأحدث أول واحد
    const acts = (S.me && S.me.activities) || [];
    const canGeneral = isAmin();
    let form = '';
    if (canGeneral || acts.length) {
      form = '<div class="card"><h2>📢 تنبيه جديد</h2><label class="f">يوصل لـ</label><select id="n_target">' +
        (canGeneral ? '<option value="">' + (isTop() ? 'كل المراحل' : 'كل خدام مرحلتي') + '</option>' : '') +
        acts.map((a) => '<option value="' + a.id + '">خدام نشاط: ' + esc(a.name) + '</option>').join('') + '</select>' +
        '<label class="f">النص</label><textarea id="n_msg" maxlength="2000" placeholder="اكتب نص التنبيه أو موعد الاجتماع..."></textarea>' +
        '<button class="btn block" style="margin-top:10px" data-act="note-send">نشر</button></div>';
    }
    v.innerHTML = '<div id="pushbox"></div>' + form +
      '<div class="card"><h2>🔔 آخر التنبيهات</h2>' + (rows.length ? rows.map((n) => '<div class="row"><div class="nm">' +
        (n.activity_name ? '<span class="chip in">نشاط: ' + esc(n.activity_name) + '</span> ' : '') +
        '<div style="white-space:pre-wrap">' + esc(n.message) + '</div><span class="muted">' + esc(n.sender_name) + ' · ' + fmtDate(n.created_at) + '</span></div></div>').join('') : '<div class="empty">لا توجد تنبيهات.</div>') + '</div>';
    renderPushBox();
  };
  async function noteSend() {
    const msg = ($('#n_msg').value || '').trim();
    const target = $('#n_target').value;
    if (!msg) { toast('اكتب نص التنبيه'); return; }
    const btn = $('[data-act=note-send]');
    btn.disabled = true;
    try {
      const body = { message: msg };
      if (target) body.activity = Number(target);
      const r = await api('/api/notifications/', { method: 'POST', json: body });
      toast('تم النشر ✅' + (r.push && r.push.sent ? ' · وصل إشعار لـ ' + r.push.sent : ''));
      render();
    } catch (e) { toast(e.message); btn.disabled = false; }
  }

  // ======================================================== أدوات مشتركة للتقارير
  const pctClass = (p) => (p == null ? 'u' : p >= 85 ? 'p' : p >= 65 ? 'w' : 'a');
  const fmtPct = (p) => (p == null ? '—' : p + '%');
  const money = (n) => Number(n || 0).toLocaleString('en-US', { maximumFractionDigits: 2 });
  const monthName = (ym) => MONTHS[Number(String(ym).slice(5, 7)) - 1] + ' ' + String(ym).slice(0, 4);
  const uuid = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID() : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => { const r = (Math.random() * 16) | 0; return (c === 'x' ? r : (r & 3) | 8).toString(16); }));
  const stageOptions = (selected, withAll) => (withAll ? '<option value="">كل المراحل</option>' : '') +
    ((S.me && S.me.stages) || []).map((st) => '<option value="' + st.id + '"' + (String(selected) === String(st.id) ? ' selected' : '') + '>' + esc(st.name) + '</option>').join('');

  async function downloadFile(path, filename) {
    try {
      const res = await fetch(path, { headers: { Authorization: 'Token ' + S.token } });
      if (!res.ok) throw new Error('فشل التصدير');
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a');
      a.href = url; a.download = filename;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (e) { toast(e.offline || e instanceof TypeError ? 'محتاج إنترنت للتصدير' : e.message); }
  }
  async function shareText(title, text) {
    if (navigator.share) { try { await navigator.share({ title, text }); return; } catch (e) { if (e && e.name === 'AbortError') return; } }
    window.open('https://wa.me/?text=' + encodeURIComponent(text), '_blank', 'noopener');
  }

  // ======================================================== مرحلتي (ملخص للأمين وأبونا)
  function stageCard(st) {
    const ls = st.last_session;
    const ps = st.previous_session;
    let trend = '';
    if (ls && ps && ls.percent != null && ps.percent != null) {
      const d = ls.percent - ps.percent;
      trend = d === 0 ? '＝ زي الاجتماع اللي قبله' : (d > 0 ? '⬆️ +' + d + '% عن الاجتماع اللي قبله' : '⬇️ ' + d + '% عن الاجتماع اللي قبله');
    }
    const ef = st.eftikad;
    return '<div class="card"><h2>📊 ' + esc(st.stage.name) + '</h2><div class="muted">' + st.makhdoumin_count + ' مخدوم</div>' +
      '<div class="stats" style="margin-top:10px">' +
      (ls ? '<div class="stat ' + pctClass(ls.percent) + '"><b>' + fmtPct(ls.percent) + '</b>حضور آخر كشف (' + fmtDate(ls.date) + ')</div>' : '<div class="stat u"><b>—</b>مفيش كشف لسه</div>') +
      '<div class="stat u"><b>' + ef.done + '/' + ef.total + '</b>افتقاد الأسبوع</div></div>' +
      (trend ? '<div class="muted">' + trend + '</div>' : '') +
      '<div class="bar"><i style="width:' + (ef.total ? Math.round(ef.done * 100 / ef.total) : 0) + '%"></i></div>' +
      '<div class="sumrow"><span>📖 تحضيرات في انتظار المراجعة</span><a href="#prep"><b>' + st.preps_pending + '</b></a></div>' +
      (st.plan ? '<div class="muted">📚 درس الأسبوع: ' + esc(st.plan.title) + '</div>' : '') +
      (st.khadem_without_prep.length ? '<div class="note">⏳ لم يرفعوا تحضير هذا الأسبوع: ' + st.khadem_without_prep.map(esc).join('، ') + '</div>' : '') +
      (st.khadem_at_risk && st.khadem_at_risk.length ? '<div class="note">🧑‍🏫 خدام غابوا مرتين ورا بعض: ' + st.khadem_at_risk.map((k) => esc(k.name)).join('، ') + '</div>' : '') +
      '<div class="sumrow"><span>⚠️ محتاجين افتقاد</span><a href="#eft"><b>' + st.at_risk_count + '</b></a></div>' +
      (st.at_risk.length ? '<div class="muted">' + st.at_risk.map((r) => esc(r.name)).join('، ') + '</div>' : '') +
      (st.birthdays_this_week.length ? '<div class="sumrow"><span>🎂 أعياد ميلاد الأسبوع الجاي</span><a href="#bday"><b>' + st.birthdays_this_week.length + '</b></a></div><div class="muted">' +
        st.birthdays_this_week.map((b) => esc(b.name) + (b.in_days === 0 ? ' (النهارده)' : ' (بعد ' + b.in_days + ' يوم)')).join('، ') + '</div>' : '') +
      '</div>';
  }
  VIEWS.stage = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    let data;
    try { data = await api('/api/stage-summary/'); LS.set('ch_stage', data); } catch (e) { data = LS.get('ch_stage'); if (!data) throw e; }
    v.innerHTML = data.stages.length ? data.stages.map(stageCard).join('') : '<div class="card empty">أنت غير معيّن على مرحلة.</div>';
  };

  // ======================================================== تقرير الحضور الشهري
  const R = { month: todayISO().slice(0, 7), stage: '', last: null };
  function reportText(d) {
    const top = d.top_absent.map((r) => '- ' + r.name + ' (' + r.absent + ' غياب)').join('\n');
    return '📊 تقرير حضور ' + d.stage.name + ' — ' + monthName(d.month) + '\nمتوسط الحضور: ' + fmtPct(d.average_percent) + '\nعدد الاجتماعات: ' + d.sessions.length +
      (top ? '\nالأكثر غياباً:\n' + top : '');
  }
  VIEWS.report = async (v) => {
    v.innerHTML = '<div class="card"><h2>📈 تقرير الحضور</h2>' +
      (isTop() ? '<label class="f">المرحلة</label><select data-chg="rep-stage">' + stageOptions(R.stage) + '</select>' : '') +
      '<label class="f">الشهر</label><input type="month" data-chg="rep-month" value="' + R.month + '" max="' + todayISO().slice(0, 7) + '"></div><div id="repbody"><div class="card empty">جاري التحميل...</div></div>';
    const body = v.querySelector('#repbody');
    const d = await api('/api/reports/attendance/?month=' + R.month + (R.stage ? '&stage=' + R.stage : ''));
    R.last = d;
    if (isTop()) { R.stage = d.stage.id; const sel = v.querySelector('[data-chg=rep-stage]'); if (sel) sel.value = String(d.stage.id); }
    if (!d.sessions.length) { body.innerHTML = '<div class="card empty">مفيش كشوف حضور مسجلة لـ ' + esc(d.stage.name) + ' في ' + monthName(d.month) + '.</div>'; return; }
    body.innerHTML = '<div class="card"><div class="stats"><div class="stat ' + pctClass(d.average_percent) + '"><b>' + fmtPct(d.average_percent) + '</b>متوسط الحضور</div>' +
      '<div class="stat u"><b>' + d.sessions.length + '</b>اجتماع</div><div class="stat u"><b>' + d.makhdoumin_count + '</b>مخدوم</div></div>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn ghost sm" data-act="rep-csv">📥 تصدير Excel</button><button class="btn ghost sm" data-act="rep-share">📤 مشاركة الملخص</button></div></div>' +
      (d.top_absent.length ? '<div class="card"><h2>🔻 الأكثر غياباً</h2>' + d.top_absent.map((r) => '<div class="row"><div class="nm"><b>' + esc(r.name) + '</b><span class="muted">' + esc(r.code) + '</span></div><span class="st needs_revision">غاب ' + r.absent + ' من ' + r.sessions + '</span></div>').join('') + '</div>' : '') +
      '<div class="card"><h2>👥 كل المخدومين</h2>' + d.rows.map((r) => '<div class="row"><div class="nm"><b>' + esc(r.name) + '</b><span class="muted">' + esc(r.code) + ' · حضر ' + r.present + ' من ' + r.sessions + '</span></div><span class="st ' + (r.percent == null ? '' : r.percent >= 85 ? 'approved' : r.percent >= 65 ? 'submitted' : 'needs_revision') + '">' + fmtPct(r.percent) + '</span></div>').join('') + '</div>';
  };

  // ======================================================== الخزنة
  const F = { month: todayISO().slice(0, 7), stage: '', uuid: '' };
  VIEWS.fin = async (v) => {
    F.uuid = F.uuid || uuid();
    v.innerHTML = '<div class="card"><h2>💰 الخزنة</h2>' +
      (isTop() ? '<label class="f">المرحلة</label><select data-chg="fin-stage">' + stageOptions(F.stage, true) + '</select>' : '') +
      '<label class="f">الشهر</label><input type="month" data-chg="fin-month" value="' + F.month + '" max="' + todayISO().slice(0, 7) + '"></div><div id="finbody"><div class="card empty">جاري التحميل...</div></div>';
    const body = v.querySelector('#finbody');
    const d = await api('/api/finances/?month=' + F.month + (F.stage ? '&stage=' + F.stage : ''));
    body.innerHTML = '<div class="card"><div class="stats"><div class="stat p"><b>' + money(d.income) + '</b>إيراد الشهر</div><div class="stat a"><b>' + money(d.expense) + '</b>مصروف الشهر</div><div class="stat u"><b>' + money(d.net) + '</b>الصافي</div></div>' +
      '<div class="sumrow"><span>💼 الرصيد الإجمالي</span><b>' + money(d.balance) + ' ج.م</b></div>' +
      '<button class="btn ghost sm" data-act="fin-csv" style="margin-top:8px">📥 تصدير Excel للشهر</button></div>' +
      '<details class="card"><summary>＋ تسجيل معاملة جديدة</summary>' +
      (isTop() ? '<label class="f">المرحلة</label><select id="f_stage">' + stageOptions(F.stage || '') + '</select>' : '') +
      '<label class="f">النوع</label><select id="f_type"><option>إيراد</option><option>مصروف</option></select>' +
      '<label class="f">المبلغ (جنيه)</label><input type="text" id="f_amount" inputmode="decimal" placeholder="مثال: 150">' +
      '<label class="f">البيان</label><input type="text" id="f_desc" maxlength="250" placeholder="مثال: رحلة، عطا، شراء هدايا">' +
      '<label class="f">صورة الفاتورة (اختياري)</label><input type="file" id="f_receipt" accept="image/*">' +
      '<button class="btn block" style="margin-top:12px" data-act="fin-add">تسجيل</button></details>' +
      '<div class="card"><h2>🧾 معاملات ' + monthName(d.month) + '</h2>' + (d.records.length ? d.records.map((r) =>
        '<div class="row"><div class="nm"><b>' + esc(r.description) + '</b><span class="muted">' + fmtDate(r.date) + ' · ' + esc(r.created_by_name || '') + (isTop() ? ' · ' + esc(r.stage_name) : '') + '</span>' +
        (r.receipt_url ? '<div class="thumbs"><a href="' + esc(r.receipt_url) + '" target="_blank" rel="noopener"><img loading="lazy" src="' + esc(r.receipt_url) + '" alt="فاتورة"></a></div>' : '') + '</div>' +
        '<div style="text-align:left"><b style="color:' + (r.record_type === 'إيراد' ? 'var(--ok)' : 'var(--bad)') + '">' + (r.record_type === 'إيراد' ? '+' : '−') + money(r.amount) + '</b>' +
        (r.can_delete ? '<br><button class="btn ghost sm" data-act="fin-del" data-id="' + r.id + '">حذف</button>' : '') + '</div></div>').join('') : '<div class="empty">مفيش معاملات في الشهر ده.</div>') + '</div>';
  };
  async function finSend() {
    const amount = ($('#f_amount').value || '').replace(',', '.').trim();
    const desc = $('#f_desc').value.trim();
    if (!(Number(amount) > 0)) { toast('اكتب مبلغ صحيح'); return; }
    if (!desc) { toast('اكتب البيان'); return; }
    if (!S.online) { toast('تسجيل الخزنة محتاج إنترنت'); return; }
    const fd = new FormData();
    fd.append('record_type', $('#f_type').value); fd.append('amount', amount); fd.append('description', desc); fd.append('client_uuid', F.uuid);
    if (isTop()) { const st = $('#f_stage').value; if (!st) { toast('اختار المرحلة'); return; } fd.append('stage', st); }
    const btn = $('[data-act=fin-add]');
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span>';
    try {
      const file = $('#f_receipt').files[0];
      if (file) fd.append('receipt', await resizeImage(file));
      await api('/api/finances/', { method: 'POST', form: fd });
      F.uuid = ''; toast('تم التسجيل ✅'); render();
    } catch (e) { toast(e.message); btn.disabled = false; btn.textContent = 'تسجيل'; }
  }
  async function finDelete(id) {
    if (!confirm('تحذف المعاملة دي؟')) return;
    try { await api('/api/finances/' + id + '/', { method: 'DELETE' }); toast('اتحذفت'); render(); } catch (e) { toast(e.message); }
  }

  // ======================================================== أدوات إضافية
  const pad2 = (n) => String(n).padStart(2, '0');
  const isoLocal = (d) => d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  const addDays = (iso, n) => { const [y, m, d] = iso.split('-').map(Number); const dt = new Date(y, m - 1, d); dt.setDate(dt.getDate() + n); return isoLocal(dt); };
  function saveText(text, filename) {
    const url = URL.createObjectURL(new Blob(['\ufeff' + text], { type: 'text/csv;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }
  waMsg.trip = (n, trip) => 'سلام ونعمة 🙏\nمعاك خادم من ' + CHURCH + '. بخصوص رحلة "' + trip + '" ومشاركة ' + n + ' فيها. ربنا يبارك.';
  const symbol = (v) => (v === 'present' ? '<span class="okc">✓</span>' : v === 'absent' ? '<span class="noc">✗</span>' : v === 'na' ? '' : '<span class="mutc">–</span>');

  // ======================================================== حضور الخدام (أمين الخدمة وأبونا)
  const K = { tab: 'rec', src: 'school', date: todayISO(), stage: '', people: [], week: '' };
  const katPayload = (extra) => Object.assign({ date: K.date, activity_id: K.src === 'school' ? null : Number(K.src), stage: K.stage || undefined }, extra);
  const katQuery = () => '?date=' + K.date + (K.src !== 'school' ? '&activity_id=' + K.src : '') + (isTop() && K.stage ? '&stage=' + K.stage : '');

  function katDraw(box) {
    if (!box) return;
    if (!K.people.length) { box.innerHTML = '<div class="card empty">مفيش خدام متاحين هنا' + (isTop() && !K.stage ? ' (اختار المرحلة)' : '') + '.</div>'; return; }
    const p = K.people.filter((x) => x.is_present === true).length;
    const a = K.people.filter((x) => x.is_present === false).length;
    box.innerHTML = '<div class="card"><div class="stats"><div class="stat p"><b>' + p + '</b>حضر</div><div class="stat a"><b>' + a + '</b>غاب</div><div class="stat u"><b>' + (K.people.length - p - a) + '</b>لم يُسجَّل</div></div>' +
      '<button class="btn block" data-act="kat-scan">📷 مسح كارت QR الخادم</button>' +
      K.people.map((k) => '<div class="row"><div class="nm"><b>' + esc(k.name) + '</b><span class="muted">' + esc(k.code) + ' · ' + esc(k.role_label) + '</span></div>' +
        '<div class="seg"><button class="p ' + (k.is_present === true ? 'sel' : '') + '" data-act="kat-mark" data-id="' + k.id + '" data-s="1">حضر</button>' +
        '<button class="a ' + (k.is_present === false ? 'sel' : '') + '" data-act="kat-mark" data-id="' + k.id + '" data-s="0">غاب</button></div></div>').join('') + '</div>' +
      '<div class="card"><button class="btn bad block" data-act="kat-finalize">إنهاء الكشف وتسجيل الباقي غياب</button></div>';
  }
  async function katLoad(box) {
    const d = await api('/api/khadem-attendance/' + katQuery());
    K.people = d.people;
    katDraw(box);
  }
  async function katMark(id, present) {
    if (!S.online) { toast('تسجيل حضور الخدام محتاج إنترنت'); return false; }
    const person = K.people.find((x) => String(x.id) === String(id));
    const before = person ? person.is_present : null;
    if (person) person.is_present = present;
    katDraw($('#katlist'));
    try { await api('/api/khadem-attendance/', { method: 'POST', json: katPayload({ khadem_id: Number(id), is_present: present }) }); return true; } catch (e) {
      if (person) person.is_present = before;
      katDraw($('#katlist')); toast(e.message); return false;
    }
  }
  function katScan(code) {
    const k = K.people.find((x) => String(x.code).toUpperCase() === code);
    if (!k) return { ok: false, label: 'الكود ' + code + ' مش خادم متاح هنا' };
    katMark(k.id, true);
    return { ok: true, label: k.name + ' حضر' };
  }
  async function katFinalize() {
    const left = K.people.filter((x) => x.is_present == null).length;
    if (!confirm(left ? 'هيتسجل ' + left + ' خادم غياب. تكمل؟' : 'كل الخدام متسجلين. تأكيد إنهاء الكشف؟')) return;
    try { await api('/api/khadem-attendance/finalize/', { method: 'POST', json: katPayload({}) }); toast('تم إنهاء الكشف ✅'); await katLoad($('#katlist')); } catch (e) { toast(e.message); }
  }
  async function katRecord(body) {
    const acts = (S.me && S.me.activities) || [];
    body.innerHTML = '<div class="card"><h2>🧑‍🏫 حضور الخدام</h2>' +
      (isTop() ? '<label class="f">المرحلة</label><select data-chg="kat-stage">' + stageOptions(K.stage) + '</select>' : '') +
      '<label class="f">النوع</label><select data-chg="kat-src"><option value="school">مدارس الأحد</option>' + acts.map((a) => '<option value="' + a.id + '">' + esc(a.name) + '</option>').join('') + '</select>' +
      '<label class="f">التاريخ</label><input type="date" data-chg="kat-date" value="' + K.date + '" max="' + todayISO() + '"></div><div id="katlist"><div class="card empty">جاري التحميل...</div></div>';
    const sel = body.querySelector('[data-chg=kat-src]');
    if (![...sel.options].some((o) => o.value === String(K.src))) K.src = 'school';
    sel.value = String(K.src);
    if (isTop() && !K.stage && (S.me.stages || []).length) { K.stage = String(S.me.stages[0].id); body.querySelector('[data-chg=kat-stage]').value = K.stage; }
    await katLoad(body.querySelector('#katlist'));
  }
  async function katWeek(body) {
    const q = '?week=' + (K.week || '') + (isTop() && K.stage ? '&stage=' + K.stage : '');
    body.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    const d = await api('/api/reports/khadem-week/' + q);
    K.week = d.week_start;
    const head = '<th>الخادم</th><th>مدارس الأحد</th>' + d.activities.map((a) => '<th>' + esc(a.name) + '</th>').join('') + '<th>التحضير</th>';
    body.innerHTML = '<div class="card"><h2>🗓️ الجدول الأسبوعي — ' + esc(d.stage.name) + '</h2>' +
      (isTop() ? '<select data-chg="kat-stage">' + stageOptions(d.stage.id) + '</select>' : '') +
      '<div class="weeknav"><button class="btn ghost sm" data-act="kat-week" data-n="-7">‹ الأسبوع اللي فات</button><b>' + fmtDate(d.week_start) + ' ← ' + fmtDate(d.week_end) + '</b><button class="btn ghost sm" data-act="kat-week" data-n="7">الجاي ›</button></div>' +
      '<div class="tblwrap"><table class="tbl"><thead><tr>' + head + '</tr></thead><tbody>' +
      d.rows.map((r) => '<tr><td><b>' + esc(r.name) + '</b><div class="muted">' + esc(r.role_label) + '</div></td><td>' + symbol(r.school) + '</td>' +
        d.activities.map((a) => '<td>' + symbol(r.activities[String(a.id)]) + '</td>').join('') +
        '<td>' + (r.prep ? '<span class="okc">✓</span>' : '<span class="noc">✗</span>') + '</td></tr>').join('') + '</tbody></table></div>' +
      '<div class="muted" style="margin-top:8px">✓ حضر / رفع تحضير · ✗ غاب / ما رفعش · – لم يُسجَّل بعد</div>' +
      '<button class="btn ghost sm" data-act="kat-csv" style="margin-top:10px">📥 تصدير Excel</button></div>';
  }
  VIEWS.kat = async (v) => {
    v.innerHTML = '<div class="seg2"><button data-act="kat-tab" data-t="rec" class="' + (K.tab === 'rec' ? 'sel' : '') + '">تسجيل الحضور</button>' +
      '<button data-act="kat-tab" data-t="week" class="' + (K.tab === 'week' ? 'sel' : '') + '">الجدول الأسبوعي</button></div><div id="katbody"></div>';
    const body = v.querySelector('#katbody');
    if (K.tab === 'rec') await katRecord(body); else await katWeek(body);
  };

  // ======================================================== تبليغ الأخطاء للسيرفر + صفحة سجل الأخطاء (أبونا)
  const reported = new Set();
  function reportClientError(err, page) {
    try {
      const msg = String((err && err.message) || err || '').slice(0, 300);
      if (!S.token || !S.online || !msg || reported.size >= 8 || reported.has(msg) || /timeout|Failed to fetch|NetworkError|Load failed/i.test(msg)) return;
      reported.add(msg);
      fetch('/api/client-error/', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Token ' + S.token },
        body: JSON.stringify({ message: msg, stack: String((err && err.stack) || '').slice(0, 500), page: page || pageName() }) }).catch(() => {});
    } catch (e) { /* التبليغ نفسه مايعملش مشكلة */ }
  }
  window.addEventListener('error', (e) => reportClientError(e.error || e.message, pageName()));
  window.addEventListener('unhandledrejection', (e) => { if (!(e.reason && (e.reason.status || e.reason.offline))) reportClientError(e.reason, pageName()); });

  VIEWS.errors = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    const r = await api('/api/admin/errors/');
    v.innerHTML = '<div class="card"><h2>🛠️ سجل الأخطاء</h2><div class="muted">أخطاء السيرفر وأخطاء التطبيق على موبايلات الخدام (آخر ' + Math.round(Math.min(r.size, 60000) / 1000) + ' كيلو). لو في مشكلة ابعت السطور الأخيرة.</div>' +
      '<div style="display:flex;gap:8px;margin:10px 0"><button class="btn ghost sm" data-act="errors-reload">🔄 تحديث</button><button class="btn ghost sm" data-act="errors-copy">📋 نسخ</button><button class="btn bad sm" data-act="errors-clear">🗑️ مسح</button></div>' +
      '<pre id="errtext" dir="ltr" style="white-space:pre-wrap;word-break:break-word;font-size:11px;max-height:60vh;overflow:auto;background:#f8fafc;border-radius:10px;padding:10px;margin:0">' + (r.text ? esc(r.text.trim().split('\n').slice(-120).reverse().join('\n')) : '✅ مفيش أخطاء مسجلة.') + '</pre></div>';
  };

  // ======================================================== طباعة وحفظ PDF (كشوف و تقارير)
  // الكشف بيتفتح فوق التطبيق نفسه (من غير نافذة جديدة) عشان الطباعة تشتغل على الأندرويد والكمبيوتر،
  // و"حفظ PDF" بيعمل ملف PDF حقيقي جوه الموبايل (شغال على الآيفون كمان) وبيفتح قايمة المشاركة / الحفظ.
  function closePrint() {
    const ov = document.getElementById('printov');
    if (ov) ov.remove();
    document.body.classList.remove('printing');
  }
  function openPrint(title, inner) {
    closePrint();
    const ov = document.createElement('div');
    ov.id = 'printov';
    ov.innerHTML = '<div class="pbar"><button class="btn sm" data-pr="print">🖨️ طباعة</button><button class="btn ok sm" data-pr="pdf">📄 حفظ PDF</button>' +
      '<button class="btn ghost sm" data-pr="close">✖ إغلاق</button></div><div id="printdoc" dir="rtl">' + inner + '</div>';
    ov.addEventListener('click', async (e) => {
      const b = e.target.closest('[data-pr]');
      if (!b) return;
      if (b.dataset.pr === 'close') closePrint();
      else if (b.dataset.pr === 'print') { try { window.print(); } catch (err) { toast('الطباعة مش مدعومة هنا. استخدم "حفظ PDF".'); } }
      else if (b.dataset.pr === 'pdf') {
        const old = b.innerHTML;
        b.disabled = true; b.innerHTML = '<span class="spin"></span>';
        try { await savePdf(await docToPdf(ov.querySelector('#printdoc')), (title || 'كشف').replace(/[\\/:*?"<>|\s]+/g, '_') + '.pdf', title); } catch (err) { toast('مقدرتش أعمل الـ PDF: ' + (err.message || err)); }
        b.disabled = false; b.innerHTML = old;
      }
    });
    document.body.appendChild(ov);
    document.body.classList.add('printing');
    ov.scrollTop = 0;
  }

  // ---- بيحوّل محتوى الكشف (عناوين + جداول + نصوص) لصفحات PDF عن طريق الرسم على canvas
  async function docToPdf(doc) {
    try { await document.fonts.load('700 14px Cairo'); await document.fonts.load('400 14px Cairo'); } catch (e) { /* مش مشكلة: هنستخدم خط النظام */ }
    const SC = 2.2, PW = 595, PH = 842, M = 28, FONT = 'Cairo, Tahoma, Arial, sans-serif';
    const pages = [];
    let cv, ctx, y, empty = true;
    const newPage = () => {
      cv = document.createElement('canvas'); cv.width = Math.round(PW * SC); cv.height = Math.round(PH * SC);
      ctx = cv.getContext('2d'); ctx.scale(SC, SC);
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, PW, PH);
      ctx.direction = 'rtl'; ctx.textBaseline = 'top';
      pages.push(cv); y = M; empty = true;
    };
    const font = (size, bold) => { ctx.font = (bold ? '700 ' : '400 ') + size + 'px ' + FONT; };
    const breakWord = (word, maxW) => {
      const out = []; let cur = '';
      for (const ch of word) { if (cur && ctx.measureText(cur + ch).width > maxW) { out.push(cur); cur = ch; } else cur += ch; }
      if (cur) out.push(cur);
      return out;
    };
    const wrap = (text, maxW) => {
      const words = String(text).replace(/\s+/g, ' ').trim().split(' ').filter(Boolean);
      const lines = []; let line = '';
      for (const w of words) {
        const parts = ctx.measureText(w).width > maxW ? breakWord(w, maxW) : [w];
        for (const p of parts) {
          const t = line ? line + ' ' + p : p;
          if (!line || ctx.measureText(t).width <= maxW) line = t; else { lines.push(line); line = p; }
        }
      }
      if (line) lines.push(line);
      return lines.length ? lines : [''];
    };
    const need = (h) => { if (y + h > PH - M) newPage(); };
    const textBlock = (text, size, bold, color, gapAfter) => {
      font(size, bold);
      const lh = size * 1.55;
      const lines = wrap(text, PW - 2 * M);
      for (const ln of lines) {
        need(lh);
        ctx.fillStyle = color; ctx.textAlign = 'right'; ctx.fillText(ln, PW - M, y + (lh - size) / 2);
        y += lh; empty = false;
      }
      y += gapAfter || 0;
    };
    const heading = (el) => {
      const tag = el.tagName;
      if (tag === 'H1') { textBlock(el.textContent, 17, true, '#111', 4); return; }
      if (tag === 'H2') {
        need(34); y += 8;
        textBlock(el.textContent, 13, true, '#111', 1);
        ctx.strokeStyle = '#312e81'; ctx.lineWidth = 1.4; ctx.beginPath(); ctx.moveTo(M, y); ctx.lineTo(PW - M, y); ctx.stroke();
        y += 6; return;
      }
      textBlock(el.textContent, 12, true, '#111', 3);
    };
    const tick = (cx, cy, checked) => {
      ctx.strokeStyle = '#444'; ctx.lineWidth = 1; ctx.strokeRect(cx - 5, cy - 5, 10, 10);
      if (checked) { ctx.strokeStyle = '#059669'; ctx.lineWidth = 1.8; ctx.beginPath(); ctx.moveTo(cx - 3, cy); ctx.lineTo(cx - 0.5, cy + 3); ctx.lineTo(cx + 4, cy - 4); ctx.stroke(); }
    };
    const drawTable = (tbl) => {
      const rows = Array.from(tbl.rows).map((tr) => Array.from(tr.cells).map((c) => ({ t: c.textContent.replace(/\s+/g, ' ').trim(), c: c.classList.contains('c'), h: c.tagName === 'TH' })));
      if (!rows.length) return;
      const n = Math.max(...rows.map((r) => r.length));
      const PAD = 3.5, SIZE = 9.5, LH = SIZE * 1.5, TW = PW - 2 * M;
      const natural = Array(n).fill(0), minw = Array(n).fill(0);
      rows.forEach((r) => r.forEach((c, i) => {
        font(SIZE, c.h);
        const isBox = c.t === '☐' || c.t === '✅';
        natural[i] = Math.max(natural[i], (isBox ? 12 : Math.min(ctx.measureText(c.t).width, 260)) + 2 * PAD);
        const longest = isBox ? 12 : Math.max(0, ...c.t.split(' ').map((w) => ctx.measureText(w).width));
        minw[i] = Math.max(minw[i], Math.min(longest, 110) + 2 * PAD, 22);
      }));
      let widths = natural.slice();
      const sum = widths.reduce((a, b) => a + b, 0);
      if (sum > TW) {
        const flex = natural.map((w, i) => Math.max(0, w - minw[i]));
        const sumFlex = flex.reduce((a, b) => a + b, 0), over = sum - TW;
        widths = natural.map((w, i) => (sumFlex ? w - over * (flex[i] / sumFlex) : w));
        const s2 = widths.reduce((a, b) => a + b, 0);
        if (s2 > TW) widths = widths.map((w) => w * TW / s2);
      } else {
        widths = widths.map((w) => w * TW / sum);
      }
      const header = rows[0].every((c) => c.h) ? rows[0] : null;
      const layout = (r) => {
        let maxLines = 1;
        const cells = r.map((c, i) => { font(SIZE, c.h); const box = c.t === '☐' || c.t === '✅'; const lines = box ? [] : wrap(c.t, widths[i] - 2 * PAD); maxLines = Math.max(maxLines, lines.length); return { c, lines, box }; });
        return { cells, h: Math.max(maxLines * LH + 2 * PAD, 18) };
      };
      const drawRow = (lay) => {
        let right = PW - M;
        lay.cells.forEach((cell, i) => {
          const w = widths[i], left = right - w;
          if (cell.c.h) { ctx.fillStyle = '#e0e7ff'; ctx.fillRect(left, y, w, lay.h); }
          ctx.strokeStyle = '#888'; ctx.lineWidth = 0.6; ctx.strokeRect(left, y, w, lay.h);
          if (cell.box) tick((left + right) / 2, y + lay.h / 2, cell.c.t === '✅');
          else {
            font(SIZE, cell.c.h); ctx.fillStyle = '#111';
            ctx.textAlign = cell.c.c ? 'center' : 'right';
            const tx = ctx.textAlign === 'center' ? (left + right) / 2 : right - PAD;
            cell.lines.forEach((ln, k) => ctx.fillText(ln, tx, y + PAD + k * LH + (LH - SIZE) / 2));
          }
          right = left;
        });
        y += lay.h; empty = false;
      };
      const headLay = header ? layout(header) : null;
      rows.forEach((r, idx) => {
        if (header && idx === 0) { need(headLay.h * 2); drawRow(headLay); return; }
        const lay = layout(r);
        if (y + lay.h > PH - M) { newPage(); if (headLay) drawRow(headLay); }
        drawRow(lay);
      });
      y += 8;
    };
    const walk = (el) => {
      for (const n of el.children) {
        const tag = n.tagName;
        if (tag === 'TABLE') drawTable(n);
        else if (/^H[1-3]$/.test(tag)) heading(n);
        else if (n.querySelector('table,h1,h2,h3,div')) { walk(n); if (n.style.pageBreakAfter === 'always' && !empty) newPage(); }
        else if (n.textContent.trim()) {
          const small = n.classList.contains('g');
          textBlock(n.textContent, small ? 9.5 : 10.5, false, small ? '#555' : '#111', small ? 4 : 5);
        }
      }
    };
    newPage();
    walk(doc);
    if (empty && pages.length > 1) pages.pop();
    const jpegs = pages.map((p) => {
      const b64 = p.toDataURL('image/jpeg', 0.92).split(',')[1];
      const bin = atob(b64), bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return { bytes, w: p.width, h: p.height };
    });
    return jpegsToPdf(jpegs, PW, PH);
  }

  // ---- بيجمّع صور JPEG في ملف PDF (A4) من غير أي مكتبة
  function jpegsToPdf(pages, PW, PH) {
    const enc = new TextEncoder();
    const chunks = [];
    const offsets = [];
    let offset = 0;
    const push = (d) => { const b = typeof d === 'string' ? enc.encode(d) : d; chunks.push(b); offset += b.length; };
    const begin = (n) => { offsets[n] = offset; push(n + ' 0 obj\n'); };
    push('%PDF-1.4\n');
    begin(1); push('<< /Type /Catalog /Pages 2 0 R >>\nendobj\n');
    begin(2); push('<< /Type /Pages /Count ' + pages.length + ' /Kids [' + pages.map((_, i) => (3 + i * 3) + ' 0 R').join(' ') + '] >>\nendobj\n');
    pages.forEach((p, i) => {
      const pg = 3 + i * 3, ct = pg + 1, im = pg + 2;
      begin(pg); push('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ' + PW + ' ' + PH + '] /Resources << /XObject << /Im0 ' + im + ' 0 R >> >> /Contents ' + ct + ' 0 R >>\nendobj\n');
      const content = 'q ' + PW + ' 0 0 ' + PH + ' 0 0 cm /Im0 Do Q';
      begin(ct); push('<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream\nendobj\n');
      begin(im); push('<< /Type /XObject /Subtype /Image /Width ' + p.w + ' /Height ' + p.h + ' /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ' + p.bytes.length + ' >>\nstream\n');
      push(p.bytes); push('\nendstream\nendobj\n');
    });
    const total = 3 + pages.length * 3;
    const xref = offset;
    let table = 'xref\n0 ' + total + '\n0000000000 65535 f \n';
    for (let n = 1; n < total; n++) table += String(offsets[n]).padStart(10, '0') + ' 00000 n \n';
    push(table + 'trailer\n<< /Size ' + total + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n');
    return new Blob(chunks, { type: 'application/pdf' });
  }

  // ---- بيحفظ/يشارك ملف: قايمة المشاركة على الموبايل (حفظ في الملفات، طباعة، واتساب...) أو تنزيل مباشر
  async function savePdf(blob, filename, title) {
    const mobile = /android|iphone|ipad|ipod/i.test(navigator.userAgent);
    if (mobile && navigator.canShare && window.File) {
      try {
        const file = new File([blob], filename, { type: 'application/pdf' });
        if (navigator.canShare({ files: [file] })) { await navigator.share({ files: [file], title: title || filename }); return; }
      } catch (e) { if (e && e.name === 'AbortError') return; /* غير كده نكمل للتنزيل العادي */ }
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    toast('اتحفظ ملف ' + filename);
  }

  // ======================================================== الرحلات (طالعين، فرق، دفعات، عهدة، ركوب)
  const T = { id: null, data: null, assign: {}, teamCount: 1, detailTab: 'payments' };
  const teamNameOf = (d, id) => (d.teams.find((t) => t.id === id) || {}).name || 'بدون فريق';
  const boardBtn = (kind, id, dir, on, locked) => '<button class="tog ' + (on ? 'on' : '') + '"' + (locked ? ' disabled' : ' data-act="trip-board"') + ' data-kind="' + kind + '" data-id="' + id + '" data-dir="' + dir + '" aria-label="' + (dir === 'go' ? 'ذهاب' : 'عودة') + '"></button>';
  const myKhademId = () => (S.me && S.me.khadem ? S.me.khadem.id : null);

  // ---- بحث المخدومين بالاسم أو الكود (بيتجاهل الهمزات والتشكيل والأرقام العربي)
  const normAr = (s) => String(s == null ? '' : s).toLowerCase()
    .replace(/[\u064B-\u0652\u0670\u0640]/g, '')
    .replace(/[أإآٱ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه').replace(/ؤ/g, 'و').replace(/ئ/g, 'ي')
    .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 1632)).replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 1776))
    .replace(/\s+/g, ' ').trim();
  const KP = { pay: null, book: null };
  const kpSource = (kind) => ((T.data && T.data.kids) || []).filter((k) => kind !== 'book' || !k.booked);
  const kpFind = (kind, id) => kpSource(kind).find((k) => String(k.id) === String(id));
  function kpHtml(kind) {
    return '<div class="kp" data-kp="' + kind + '"><input type="text" class="kp-q" placeholder="🔍 اكتب الاسم أو الكود" autocomplete="off" autocapitalize="off" enterkeyhint="search">' +
      '<div class="kp-sel" hidden></div><div class="kp-list"></div></div>';
  }
  function kpDraw(box) {
    const kind = box.dataset.kp;
    const toks = normAr(box.querySelector('.kp-q').value).split(' ').filter(Boolean);
    const all = kpSource(kind);
    const hit = toks.length ? all.filter((k) => { const hay = normAr(k.name) + ' ' + normAr(k.code); return toks.every((t) => hay.includes(t)); }) : all;
    const shown = hit.slice(0, 40);
    box.querySelector('.kp-list').innerHTML = shown.length
      ? shown.map((k) => '<button type="button" class="kp-item" data-act="kp-pick" data-kind="' + kind + '" data-id="' + k.id + '"><b>' + esc(k.name) + '</b><span>' + esc(k.code) + '</span></button>').join('') +
        (hit.length > shown.length ? '<div class="muted center" style="padding:6px">فيه ' + (hit.length - shown.length) + ' كمان، اكتب أكتر عشان تضيّق البحث</div>' : '')
      : '<div class="empty">مفيش مخدوم بالاسم أو الكود ده</div>';
  }
  function kpPick(kind, id) {
    const box = document.querySelector('.kp[data-kp="' + kind + '"]');
    const k = kpFind(kind, id);
    if (!box || !k) return;
    KP[kind] = k.id;
    box.querySelector('.kp-q').hidden = true;
    box.querySelector('.kp-list').hidden = true;
    const sel = box.querySelector('.kp-sel');
    sel.hidden = false;
    sel.innerHTML = '<span>✅ <b>' + esc(k.name) + '</b> <span class="muted">(' + esc(k.code) + ')</span></span><button type="button" class="btn ghost sm" data-act="kp-clear" data-kind="' + kind + '">تغيير</button>';
  }
  function kpClear(kind) {
    const box = document.querySelector('.kp[data-kp="' + kind + '"]');
    KP[kind] = null;
    if (!box) return;
    const q = box.querySelector('.kp-q');
    q.hidden = false; q.value = '';
    box.querySelector('.kp-list').hidden = false;
    box.querySelector('.kp-sel').hidden = true;
    kpDraw(box);
    q.focus();
  }
  function kpEnter(input) { // Enter: لو في نتيجة واحدة (أو كود مطابق) اختارها
    const box = input.closest('.kp');
    const items = box.querySelectorAll('.kp-item');
    const q = normAr(input.value);
    const exact = Array.from(items).find((b) => normAr(b.querySelector('span').textContent) === q);
    const pick = exact || (items.length === 1 ? items[0] : null);
    if (pick) kpPick(box.dataset.kp, pick.dataset.id);
  }

  // ---- كشف الرحلة للطباعة (لأمين الخدمة وأبونا)
  function tripPrintHtml(d, blank) {
    const t = d.trip;
    const all = d.bookings || [];
    const box = (v) => (blank ? '☐' : (v ? '✅' : '☐'));
    const booked = all.filter((b) => b.status === 'booked');
    let html = '<h1>كشف رحلة: ' + esc(t.name) + '</h1><div class="g">' + esc(t.stage.name) + (t.trip_date ? ' — ' + fmtDate(t.trip_date) : '') + ' — سعر الفرد ' + money(t.price) + ' ج.م — عدد المحجوزين ' + booked.length + '</div>';
    const groups = d.teams.map((tm) => ({ id: tm.id, name: tm.name })).concat(booked.some((b) => !b.team_id) ? [{ id: null, name: 'لسه ماتوزعوش' }] : []);
    groups.forEach((g) => {
      const khadem = d.going_khadem.filter((k) => k.team_id === g.id);
      const kids = booked.filter((b) => b.team_id === g.id);
      html += '<h2>' + esc(g.name) + ' — ' + kids.length + ' مخدوم</h2>';
      if (khadem.length) html += '<table><tr><th>الخادم</th><th class="c">ذهاب</th><th class="c">عودة</th></tr>' + khadem.map((k) => '<tr><td><b>' + esc(k.name) + '</b></td><td class="c">' + box(k.boarded_go) + '</td><td class="c">' + box(k.boarded_back) + '</td></tr>').join('') + '</table>';
      if (kids.length) {
        html += '<table><tr><th class="c">م</th><th>المخدوم</th><th>الكود</th><th>تليفون ولي الأمر</th><th class="c">المدفوع</th><th class="c">المتبقي</th><th class="c">ذهاب</th><th class="c">عودة</th><th>ملاحظات</th></tr>' +
          kids.map((b, i) => '<tr><td class="c">' + (i + 1) + '</td><td><b>' + esc(b.name) + '</b></td><td>' + esc(b.code) + '</td><td>' + esc(b.parent_phone) + '</td><td class="c">' + money(b.paid) + '</td><td class="c">' + (b.remaining ? '<b>' + money(b.remaining) + '</b>' : '0') + '</td><td class="c">' + box(b.boarded_go) + '</td><td class="c">' + box(b.boarded_back) + '</td><td></td></tr>').join('') + '</table>';
      } else html += '<div class="g">لسه مفيش مخدومين في المجموعة دي.</div>';
    });
    const cancelled = all.filter((b) => b.status === 'cancelled');
    if (cancelled.length) html += '<h2>حجوزات ملغية</h2><div class="g">' + cancelled.map((b) => esc(b.name) + (b.refund_due ? ' (فلوس لازم تترد ' + money(b.refund_due) + ')' : '')).join('، ') + '</div>';
    const s = d.summary || {};
    html += '<h2>الملخص</h2><div>المطلوب ' + money(s.expected) + ' — المحصّل ' + money(s.collected) + ' — المتبقي ' + money(s.remaining) + (s.refund_due ? ' — لازم يترد ' + money(s.refund_due) : '') + ' ج.م</div>';
    return html;
  }

  // ---- كشف واحد لكل الطالعين (خدام + مخدومين) من غير تقسيم فرق، على ورقة A4
  function tripAllHtml(d, blank) {
    const t = d.trip;
    const box = (v) => (blank ? '☐' : (v ? '✅' : '☐'));
    const kids = (d.bookings || []).filter((b) => b.status === 'booked');
    const khadem = d.going_khadem.slice().sort((a, b) => a.name.localeCompare(b.name, 'ar'));
    let i = 0;
    const rows = khadem.map((k) => '<tr><td class="c">' + (++i) + '</td><td><b>' + esc(k.name) + '</b></td><td>خادم</td><td></td><td></td><td class="c">' + box(k.boarded_go) + '</td><td class="c">' + box(k.boarded_back) + '</td><td></td></tr>')
      .concat(kids.map((b) => '<tr><td class="c">' + (++i) + '</td><td><b>' + esc(b.name) + '</b></td><td>مخدوم</td><td>' + esc(b.code) + '</td><td>' + esc(b.parent_phone) + '</td><td class="c">' + box(b.boarded_go) + '</td><td class="c">' + box(b.boarded_back) + '</td><td>' + (b.remaining ? 'متبقي ' + money(b.remaining) : '') + '</td></tr>'));
    return '<h1>كشف الطالعين: ' + esc(t.name) + '</h1><div class="g">' + esc(t.stage.name) + (t.trip_date ? ' — ' + fmtDate(t.trip_date) : '') + ' — ' + khadem.length + ' خادم و ' + kids.length + ' مخدوم (الإجمالي ' + (khadem.length + kids.length) + ')</div>' +
      '<table><tr><th class="c">م</th><th>الاسم</th><th>النوع</th><th>الكود</th><th>تليفون ولي الأمر</th><th class="c">ذهاب</th><th class="c">عودة</th><th>ملاحظات</th></tr>' + (rows.join('') || '<tr><td colspan="8" class="c">لسه مفيش حد طالع</td></tr>') + '</table>';
  }

  // ---- التقرير المالي للرحلة (مين دفع، مين رد، الفلوس فين دلوقتي)
  function tripFinanceHtml(d) {
    const t = d.trip, s = d.summary || {};
    const all = d.bookings || [];
    let html = '<h1>التقرير المالي: ' + esc(t.name) + '</h1><div class="g">' + esc(t.stage.name) + (t.trip_date ? ' — ' + fmtDate(t.trip_date) : '') + ' — سعر الفرد ' + money(t.price) + ' ج.م — اتطبع ' + fmtDate(todayISO()) + '</div>';
    html += '<h2>الملخص</h2><table><tr><th>المطلوب</th><th>المحصّل (صافي)</th><th>المتبقي على المخدومين</th><th>لازم يترد</th><th>في عهدة الخدام</th></tr><tr><td class="c">' + money(s.expected) + '</td><td class="c">' + money(s.collected) + '</td><td class="c">' + money(s.remaining) + '</td><td class="c">' + money(s.refund_due || 0) + '</td><td class="c">' + money(s.in_custody) + '</td></tr></table>';
    html += '<h2>المحجوزين (' + (s.booked || 0) + ')</h2><table><tr><th class="c">م</th><th>المخدوم</th><th>الكود</th><th class="c">المطلوب</th><th class="c">المدفوع</th><th class="c">المتبقي</th><th>استلمها</th></tr>' +
      all.filter((b) => b.status === 'booked').map((b, i) => '<tr><td class="c">' + (i + 1) + '</td><td><b>' + esc(b.name) + '</b></td><td>' + esc(b.code) + '</td><td class="c">' + money(b.price) + '</td><td class="c">' + money(b.paid) + '</td><td class="c">' + money(b.remaining) + '</td><td>' + b.received_by.map((r) => esc(r.name) + ' ' + money(r.amount)).join('، ') + '</td></tr>').join('') + '</table>';
    const canc = all.filter((b) => b.status === 'cancelled' && (b.paid || b.refund_due));
    if (canc.length) html += '<h2>حجوزات ملغية</h2><table><tr><th>المخدوم</th><th class="c">دفع</th><th class="c">لسه لازم يترد</th><th>السبب</th></tr>' + canc.map((b) => '<tr><td>' + esc(b.name) + '</td><td class="c">' + money(b.paid) + '</td><td class="c">' + money(b.refund_due) + '</td><td>' + esc(b.cancel_reason) + '</td></tr>').join('') + '</table>';
    html += '<h2>عهدة الخدام</h2><table><tr><th>الخادم</th><th class="c">استلم</th><th class="c">استلم من خدام</th><th class="c">رد</th><th class="c">سلّم</th><th class="c">معاه</th></tr>' +
      (d.custody || []).map((c) => '<tr><td><b>' + esc(c.name) + '</b></td><td class="c">' + money(c.collected) + '</td><td class="c">' + money(c.taken) + '</td><td class="c">' + money(c.refunded) + '</td><td class="c">' + money(c.handed) + '</td><td class="c"><b>' + money(c.balance) + '</b></td></tr>').join('') + '</table>';
    if ((d.handovers || []).length) html += '<h2>التسليمات</h2><table><tr><th>من</th><th class="c">المبلغ</th><th>التاريخ</th></tr>' + d.handovers.map((h) => '<tr><td>' + esc(h.name) + '</td><td class="c">' + money(h.amount) + '</td><td>' + fmtDate(h.created_at) + '</td></tr>').join('') + '</table>';
    return html;
  }

  function tripKidRow(b, d, opts) {
    const rec = b.received_by.map((r) => esc(r.name) + ' ' + money(r.amount)).join(' · ');
    const msg = waMsg.owing(b.name, d.trip.name, b.remaining);
    return '<div class="row"><div class="nm"><b>' + esc(b.name) + '</b><span class="muted">' + esc(b.code) + ' · دفع ' + money(b.paid) + ' من ' + money(b.price) + (b.remaining ? ' · <b style="color:var(--bad)">متبقي ' + money(b.remaining) + '</b>' : ' · ✅ مكتمل') + '</span>' +
      (rec ? '<span class="muted">استلم: ' + rec + '</span>' : '') + (opts.team ? '<span class="muted">' + esc(teamNameOf(d, b.team_id)) + '</span>' : '') + '</div>' +
      (b.parent_phone ? '<a class="btn ghost sm" href="tel:' + esc(b.parent_phone) + '">📞</a>' + (b.remaining ? '<a class="btn ok sm" target="_blank" rel="noopener" href="' + esc(waLink(b.parent_phone, msg)) + '">💬</a>' : '') : '') +
      '<div class="seg3">' + boardBtn('kid', b.makhdoum_id, 'go', b.boarded_go) + boardBtn('kid', b.makhdoum_id, 'back', b.boarded_back) + '</div>' +
      '<button class="btn ghost sm" data-act="trip-cancel" data-id="' + b.makhdoum_id + '" data-name="' + esc(b.name) + '">إلغاء</button></div>';
  }

  // ---- عرض العهدة (عهدتي + عهدة الخدام)
  function custodyParts(c) {
    const p = ['استلم ' + money(c.collected)];
    if (c.taken) p.push('استلم من خدام ' + money(c.taken));
    if (c.refunded) p.push('رد لأولياء أمور ' + money(c.refunded));
    p.push('سلّم ' + money(c.handed));
    return p.join(' · ');
  }
  function myCustodyCard(c) {
    const neg = c.balance < 0;
    return '<div class="card"><h2>💼 عهدتي</h2><div class="stats"><div class="stat p"><b>' + money(c.collected) + '</b>استلمت</div>' +
      (c.taken ? '<div class="stat p"><b>' + money(c.taken) + '</b>من الخدام</div>' : '') +
      (c.refunded ? '<div class="stat u"><b>' + money(c.refunded) + '</b>رديت</div>' : '') +
      '<div class="stat u"><b>' + money(c.handed) + '</b>سلّمت</div>' +
      '<div class="stat ' + (neg ? 'w' : 'a') + '"><b>' + money(c.balance) + '</b>معايا</div></div>' +
      (neg ? '<div class="note">ℹ️ الرقم بالسالب معناه إنك رديت فلوس لأولياء أمور من غير ما تكون استلمت فلوس بنفس القيمة (اتدفعت من جيبك أو من عهدة خادم تاني). هيتعدّل لوحده لما الخدام اللي استلموا الفلوس يسلّموهالك.</div>' : '') + '</div>';
  }

  async function tripDetail(v) {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    let d;
    T.offline = false;
    try {
      d = await api('/api/trips/' + T.id + '/');
      LS.set('ch_trip_cache', { id: String(T.id), ts: Date.now(), user: S.me && S.me.user_id, data: d });
    } catch (e) {
      const c = LS.get('ch_trip_cache');
      if (!e.offline || !c || c.id !== String(T.id) || c.user !== (S.me && S.me.user_id)) throw e;
      d = c.data; T.offline = true;   // مفيش نت: بنعرض آخر نسخة محفوظة
    }
    T.data = d;
    const t = d.trip;
    v.innerHTML = '<div class="card"><button class="btn ghost sm" data-act="trip-back">› كل الرحلات</button><h2 style="margin-top:10px">🚌 ' + esc(t.name) + '</h2>' +
      '<div class="muted">' + (t.trip_date ? fmtDate(t.trip_date) + ' · ' : '') + esc(t.stage.name) + ' · سعر الفرد <b>' + money(t.price) + ' ج.م</b>' + (t.is_active ? '' : ' · مخفية عن الخدام') + '</div>' +
      (t.notes ? '<p style="white-space:pre-wrap;margin:8px 0 0">' + esc(t.notes) + '</p>' : '') + '</div>' +
      '<div class="seg2 tripTabs" id="trip-tabs"></div><div id="trip-detail-content"></div>';
    renderTripDetailTab($('#trip-detail-content'), d);
  }

  function tripTabs(d) {
    return d.can_manage
      ? [['payments', '💵', 'الدفعات والحجوزات'], ['teams', '👥', 'الفرق والتوزيع'], ['custody', '💼', 'عهدة الخدام'], ['boarding', '🚌', 'كشف الركوب'], ['summary', '📊', 'الملخص والتقارير']]
      : [['payments', '💵', 'الدفعات'], ['boarding', '🚌', 'كشف الركوب']];   // الخادم العادي: دفعاته وفريقه بس
  }

  function renderTripDetailTab(container, d) {
    if (!container) return;
    const tabs = tripTabs(d);
    if (!tabs.some((x) => x[0] === T.detailTab)) T.detailTab = 'payments';
    const bar = $('#trip-tabs');
    if (bar) bar.innerHTML = tabs.map(([id, ic, label]) => '<button data-act="trip-detail-tab" data-tab="' + id + '" class="' + (T.detailTab === id ? 'sel' : '') + '"><span class="ic">' + ic + '</span>' + label + '</button>').join('');
    KP.pay = KP.book = null;
    const t = d.trip;
    const all = d.bookings || [];               // الأمين وأبونا بس هم اللي بيجيلهم الحجوزات كاملة
    const booked = all.filter((b) => b.status === 'booked');
    const mine = d.teams.find((x) => x.id === d.my_team_id);
    const s = d.summary || {};
    const myKids = d.my_kids || [];
    let html = '';

    switch (T.detailTab) {
      case 'payments': {
        html += '<div class="card"><h2>💵 تسجيل دفعة</h2><label class="f">المخدوم (ابحث بالاسم أو الكود)</label>' + kpHtml('pay') +
          '<label class="f">المبلغ (جنيه)</label><input type="text" id="tp_amount" inputmode="decimal" placeholder="مثال: 100">' +
          '<label class="f">ملاحظة (اختياري)</label><input type="text" id="tp_note" maxlength="200">' +
          '<button class="btn block" style="margin-top:10px" data-act="trip-pay">تسجيل الدفعة</button>' +
          '<div class="muted" style="margin-top:6px">أول دفعة بتحجز المخدوم في الرحلة تلقائي. الدفعة بتتسجل باسمك.</div></div>';

        const queued = Object.values(Q().pay).filter((x) => String(x.trip_id) === String(T.id));
        if (queued.length) {
          html += '<div class="card"><h2>🕒 دفعات في انتظار الإرسال (' + queued.length + ')</h2><div class="muted">اتسجلت من غير نت وهتتبعت لوحدها أول ما النت يرجع.</div>' +
            queued.map((x) => '<div class="row"><div class="nm"><b>' + esc(x.name) + '</b><span class="muted">' + esc(x.note) + '</span></div><b>' + money(x.amount) + '</b><button class="btn ghost sm" data-act="pay-q-del" data-ref="' + esc(x.client_ref) + '">مسح</button></div>').join('') + '</div>';
        }

        html += myCustodyCard(d.my_custody || {});
        if (T.offline) html = '<div class="banner">📴 مفيش نت: ده آخر شكل اتحمّل على موبايلك. تقدر تسجل دفعات وهتتبعت لوحدها.</div>' + html;

        if (mine) {
          html += '<div class="card"><h2>👥 ' + esc(mine.name) + '</h2><div class="muted">معاك: ' + (mine.members.map((m) => esc(m.name)).join('، ') || '—') + ' · ' + myKids.length + ' مخدوم</div>' +
            '<div class="muted">الزرارين الأخضر: ذهاب ثم عودة</div>' + (myKids.length ? myKids.map((b) => tripKidRow(b, d, {})).join('') : '<div class="empty">لسه ماتوزعش مخدومين على فريقك.</div>') + '</div>';
        } else if (!d.can_manage) {
          html += '<div class="card empty">إنت مش طالع الرحلة دي (بس تقدر تسجل دفعات).</div>';
        }

        // الخادم العادي: الحجوزات اللي استلم فلوسها منه هو، يلغيها ويرد الفلوس لولي الأمر من عهدته
        if (!d.can_manage && (d.my_received || []).length) {
          html += '<details class="card" open><summary>💵 دفعات استلمتها (' + d.my_received.length + ')</summary><div class="muted">لو مخدوم دفعلك وعايز يلغي: إلغاء الحجز وبعدين رد الفلوس بتتخصم من عهدتك.</div>' +
            d.my_received.map((b) => '<div class="row"><div class="nm"><b>' + esc(b.name) + '</b><span class="muted">' + esc(b.code) + ' · استلمت منه ' + money(b.my_amount) + (b.status === 'cancelled' ? ' · 🚫 ملغي' : '') + '</span>' +
              (b.refund_due ? '<span class="noc">فلوس لازم تترد: ' + money(b.refund_due) + '</span>' : '') + '</div>' +
              (b.status === 'booked' ? '<button class="btn ghost sm" data-act="trip-cancel" data-id="' + b.makhdoum_id + '" data-name="' + esc(b.name) + '">إلغاء الحجز</button>' : '') +
              (b.refund_due ? '<button class="btn sm" data-act="trip-refund" data-id="' + b.makhdoum_id + '" data-amount="' + b.refund_due + '">تم الرد</button>' : '') + '</div>').join('') + '</details>';
        }

        if (d.can_manage) {
          html += '<details class="card"><summary>🧾 كل الحجوزات (' + booked.length + ')</summary>' +
            (booked.length ? booked.map((b) => tripKidRow(b, d, { team: true }) +
              (d.teams.length ? '<div class="row" style="border:0;padding-top:0"><span class="muted">نقل لفريق:</span><select data-chg="trip-move" data-id="' + b.makhdoum_id + '"><option value="">— بدون —</option>' + d.teams.map((tm) => '<option value="' + tm.id + '"' + (b.team_id === tm.id ? ' selected' : '') + '>' + esc(tm.name) + '</option>').join('') + '</select></div>' : '')).join('') : '<div class="empty">لسه مفيش حجوزات.</div>') +
            '<h3 style="margin:14px 0 4px">إضافة مخدوم يدوي (من غير دفع)</h3>' + kpHtml('book') +
            '<input type="text" id="tb_price" inputmode="decimal" placeholder="سعر خاص (اختياري)" style="margin-top:6px"><button class="btn ghost block" style="margin-top:8px" data-act="trip-addbooking">إضافة للرحلة</button></details>';

          const owing = (d.owing || []).slice().sort((a, b) => teamNameOf(d, a.team_id).localeCompare(teamNameOf(d, b.team_id), 'ar') || a.name.localeCompare(b.name, 'ar'));
          html += '<details class="card"' + (owing.length ? ' open' : '') + '><summary>⏳ عليهم فلوس (' + owing.length + ' · ' + money(owing.reduce((a, r) => a + r.remaining, 0)) + ' ج.م)</summary>' +
            (owing.length ? owing.map((b) => '<div class="row"><div class="nm"><b>' + esc(b.name) + '</b><span class="muted">' + esc(teamNameOf(d, b.team_id)) + ' · دفع ' + money(b.paid) + ' من ' + money(b.price) + '</span></div><b style="color:var(--bad)">' + money(b.remaining) + '</b>' +
              (b.parent_phone ? '<a class="btn ok sm" target="_blank" rel="noopener" href="' + esc(waLink(b.parent_phone, waMsg.owing(b.name, t.name, b.remaining))) + '">💬</a>' : '') + '</div>').join('') +
              '<button class="btn ghost sm" style="margin-top:8px" data-act="trip-share-owing">📤 مشاركة القايمة</button>' : '<div class="empty">كله دافع ✅</div>') + '</details>';

          const cancelled = all.filter((b) => b.status === 'cancelled');
          if (cancelled.length) {
            html += '<details class="card"><summary>🚫 حجوزات ملغية (' + cancelled.length + ')</summary>' + cancelled.map((b) => '<div class="row"><div class="nm"><b>' + esc(b.name) + '</b><span class="muted">' + esc(b.cancel_reason) + '</span>' +
              (b.refund_due ? '<span class="noc">فلوس لازم تترد: ' + money(b.refund_due) + '</span>' : '') + '</div>' + (b.refund_due ? '<button class="btn sm" data-act="trip-refund" data-id="' + b.makhdoum_id + '" data-amount="' + b.refund_due + '">تم الرد</button>' : '') + '</div>').join('') + '</details>';
          }
        }
        break;
      }

      case 'teams': {
        const choices = d.khadem_choices || [];
        T.teamCount = Math.max(T.teamCount, d.teams.length, 1);
        if (!Object.keys(T.assign).length) d.going_khadem.forEach((g) => { const idx = d.teams.findIndex((x) => x.id === g.team_id); if (idx >= 0) T.assign[g.khadem_id] = String(idx); });
        html += '<details class="card" open><summary>👫 الفرق والخدام اللي طالعين (' + d.going_khadem.length + ' خادم)</summary><div class="muted">اختار لكل خادم طالع فريقه (كل اتنين مثلاً في فريق). اللي مش طالع سيبه "مش طالع".</div>' +
          choices.map((k) => '<div class="row"><div class="nm"><b>' + esc(k.name) + '</b></div><select data-chg="trip-khteam" data-id="' + k.id + '"><option value="">مش طالع</option>' +
            Array.from({ length: T.teamCount }, (_, i) => '<option value="' + i + '"' + (T.assign[k.id] === String(i) ? ' selected' : '') + '>فريق ' + (i + 1) + '</option>').join('') + '</select></div>').join('') +
          '<div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap"><button class="btn ghost sm" data-act="trip-team-add">＋ فريق</button><button class="btn sm" data-act="trip-teams-save">حفظ الفرق</button>' +
          '<button class="btn ok sm" data-act="trip-distribute" data-reset="0">توزيع المحجوزين على الفرق</button><button class="btn ghost sm" data-act="trip-distribute" data-reset="1">إعادة توزيع الكل</button></div>' +
          (d.unassigned_count ? '<div class="note">⚠️ ' + d.unassigned_count + ' محجوز لسه ماتوزعوش على فريق</div>' : '') +
          d.teams.map((tm) => '<div class="sumrow"><span><b>' + esc(tm.name) + '</b> — ' + tm.members.map((m) => esc(m.name)).join(' + ') + '</span><b>' + tm.kids_count + ' مخدوم</b></div>').join('') + '</details>';
        break;
      }

      case 'custody': {
        const me = myKhademId();
        const rows = d.custody || [];
        html += '<details class="card" open><summary>💼 عهدة الخدام (' + money(s.in_custody || 0) + ' ج.م معاهم)</summary>' +
          (rows.length ? rows.map((c) => '<div class="row"><div class="nm"><b>' + esc(c.name) + '</b><span class="muted">' + custodyParts(c) + '</span>' +
            (c.balance < 0 ? '<span class="muted" style="color:var(--warn)">دفع من جيبه / من عهدة غيره، هيتعوّض لما حد يسلّمه</span>' : '') + '</div>' +
            '<b' + (c.balance < 0 ? ' style="color:var(--warn)"' : '') + '>' + money(c.balance) + '</b>' +
            (c.balance > 0 && c.khadem_id !== me ? '<button class="btn sm" data-act="trip-handover" data-id="' + c.khadem_id + '" data-name="' + esc(c.name) + '" data-balance="' + c.balance + '">استلمت منه</button>' : '') + '</div>').join('') : '<div class="empty">لسه مفيش فلوس اتسجلت.</div>') +
          ((d.handovers || []).length ? '<h3 style="margin:12px 0 4px">التسليمات</h3>' + d.handovers.map((h) => '<div class="sumrow"><span>' + esc(h.name) + ' · ' + fmtDate(h.created_at) + '</span><span><b>' + money(h.amount) + '</b> <button class="btn ghost sm" data-act="trip-handover-del" data-id="' + h.id + '">مسح</button></span></div>').join('') : '') + '</details>';
        break;
      }

      case 'boarding': {
        const me = myKhademId();
        // الأمين وأبونا: كل الخدام والمخدومين. الخادم العادي: فريقه بس (وزرار ركوبه هو بس)
        const khadem = d.can_manage ? d.going_khadem : d.going_khadem.filter((g) => d.my_team_id && g.team_id === d.my_team_id);
        if (!d.can_manage && !mine) { html += '<div class="card empty">إنت مش طالع الرحلة دي.</div>'; break; }
        html += '<details class="card" open><summary>🚌 ركوب الخدام</summary>' + (khadem.length ? khadem.map((g) => {
          const locked = !d.can_manage && g.khadem_id !== me;
          return '<div class="row"><div class="nm"><b>' + esc(g.name) + '</b><span class="muted">' + esc(teamNameOf(d, g.team_id)) + '</span></div><div class="seg3">' + boardBtn('khadem', g.khadem_id, 'go', g.boarded_go, locked) + boardBtn('khadem', g.khadem_id, 'back', g.boarded_back, locked) + '</div></div>';
        }).join('') : '<div class="empty">لسه مفيش خدام في الفرق.</div>') + '</details>';

        const groups = d.can_manage
          ? d.teams.map((tm) => ({ id: tm.id, name: tm.name })).concat(booked.some((b) => !b.team_id) ? [{ id: null, name: 'بدون فريق' }] : [])
          : [{ id: d.my_team_id, name: mine.name }];
        const source = d.can_manage ? booked : myKids;
        groups.forEach((g) => {
          const kids = d.can_manage ? source.filter((b) => b.team_id === g.id) : source;
          if (kids.length) {
            html += '<details class="card"' + (d.can_manage ? '' : ' open') + '><summary>👥 ' + esc(g.name) + ' — ' + kids.length + ' مخدوم</summary>' +
              kids.map((b) => '<div class="row"><div class="nm"><b>' + esc(b.name) + '</b><span class="muted">' + esc(b.code) + ' · دفع ' + money(b.paid) + ' من ' + money(b.price) + (b.remaining ? ' · <b style="color:var(--bad)">متبقي ' + money(b.remaining) + '</b>' : ' · ✅ مكتمل') + '</span></div>' +
                '<div class="seg3">' + boardBtn('kid', b.makhdoum_id, 'go', b.boarded_go) + boardBtn('kid', b.makhdoum_id, 'back', b.boarded_back) + '</div></div>').join('') + '</details>';
          } else if (!d.can_manage) html += '<div class="card empty">لسه ماتوزعش مخدومين على فريقك.</div>';
        });
        break;
      }

      case 'summary': {
        html += '<div class="card"><h2>📊 ملخص الرحلة</h2><div class="stats"><div class="stat p"><b>' + (s.booked || 0) + '</b>محجوز</div><div class="stat u"><b>' + money(s.collected || 0) + '</b>اتحصّل</div><div class="stat a"><b>' + money(s.remaining || 0) + '</b>متبقي</div></div>' +
          '<div class="muted">المطلوب ' + money(s.expected || 0) + ' · ملغي ' + (s.cancelled || 0) + (s.refund_due ? ' · لازم يترد ' + money(s.refund_due) : '') + ' · في عهدة الخدام ' + money(s.in_custody || 0) + '</div>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px"><button class="btn ghost sm" data-act="trip-print" data-blank="0">🖨️ كشف الفرق (طباعة / PDF)</button><button class="btn sm" data-act="trip-print-all" data-blank="0">🖨️ كشف كل الطالعين (A4)</button><button class="btn ghost sm" data-act="trip-print-all" data-blank="1">🖨️ كشف الطالعين فاضي</button><button class="btn ghost sm" data-act="trip-print" data-blank="1">🖨️ ورقة الفرق فاضية</button><button class="btn ghost sm" data-act="trip-finance">📊 تقرير مالي (PDF)</button><button class="btn ghost sm" data-act="trip-csv">📥 Excel</button>' +
          '<button class="btn ghost sm" data-act="trip-edit">✏️ تعديل</button><button class="btn bad sm" data-act="trip-del">🗑️ حذف</button></div></div>';
        break;
      }
    }

    container.innerHTML = html;
    container.querySelectorAll('.kp').forEach(kpDraw);
  }

  VIEWS.trips = async (v) => {
    if (T.id) { await tripDetail(v); return; }
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    let rows;
    try { rows = await api('/api/trips/'); LS.set('ch_trips_list', { user: S.me && S.me.user_id, rows }); } catch (e) {
      const c = LS.get('ch_trips_list');
      if (!e.offline || !c || c.user !== (S.me && S.me.user_id)) throw e;
      rows = c.rows;
    }
    let html = '<div class="card"><h2>🚌 الرحلات</h2><div class="muted">اضغط على رحلة لفتح تفاصيلها وإدارتها</div></div>';
    if (rows.length) {
      html += '<div class="grid">';
      rows.forEach((t) => {
        html += '<div class="card tile" style="text-align:right;cursor:pointer" data-act="trip-open" data-id="' + t.id + '">' +
          '<div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px"><b style="font-size:16px">' + esc(t.name) + '</b>' +
            (isTop() ? '<span class="chip in" style="font-size:11px;padding:2px 8px">' + esc(t.stage.name) + '</span>' : '') + '</div>' +
          '<div class="muted" style="font-size:13px;line-height:1.8">' + (t.trip_date ? '📅 ' + fmtDate(t.trip_date) + '<br>' : '') +
            '💰 سعر الفرد: <b>' + money(t.price) + ' ج.م</b><br>👥 ' + t.booked + ' محجوز' + (t.is_active ? '' : ' · 🔒 مخفية') +
            (t.going ? '<br><span class="chip" style="font-size:11px">✅ إنت طالع · ' + t.my_count + ' مخدوم</span>' : '') + '</div>' +
          '<div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--line);display:flex;gap:8px;justify-content:flex-end"><button class="btn ghost sm" data-act="trip-open" data-id="' + t.id + '">📂 فتح التفاصيل</button></div></div>';
      });
      html += '</div>';
    } else {
      html += '<div class="card empty">لسه مفيش رحلات.</div>';
    }
    if (isAmin()) {
      html += '<details class="card"><summary>➕ إنشاء رحلة جديدة</summary>' +
        (isTop() ? '<label class="f">المرحلة</label><select id="t_stage">' + stageOptions('') + '</select>' : '') +
        '<label class="f">اسم الرحلة</label><input type="text" id="t_name" maxlength="150" placeholder="مثال: رحلة الإسكندرية">' +
        '<label class="f">سعر الفرد (جنيه)</label><input type="text" id="t_price" inputmode="decimal" placeholder="مثال: 250">' +
        '<label class="f">التاريخ (اختياري)</label><input type="date" id="t_date"><label class="f">ملاحظات (اختياري)</label><textarea id="t_notes" maxlength="1000"></textarea>' +
        '<button class="btn block" style="margin-top:12px" data-act="trip-create">إنشاء الرحلة</button></details>';
    }
    v.innerHTML = html;
  };

  // بيعيد تحميل تفاصيل الرحلة (من السيرفر) ويرسم التبويب الحالي
  async function tripReload() {
    if (!T.id) { render(); return; }
    try {
      const d = await api('/api/trips/' + T.id + '/');
      T.data = d; T.offline = false;
      LS.set('ch_trip_cache', { id: String(T.id), ts: Date.now(), user: S.me && S.me.user_id, data: d });
      renderTripDetailTab($('#trip-detail-content'), d);
    } catch (e) { toast(e.message); }
  }
  async function tripPost(path, json, okMsg) {
    try { const r = await api('/api/trips/' + T.id + path, { method: 'POST', json }); if (okMsg) toast(okMsg); return r; } catch (e) { toast(e.message); return null; }
  }
  async function tripCreate() {
    const name = $('#t_name').value.trim();
    if (!name) { toast('اكتب اسم الرحلة'); return; }
    const body = { name, price: $('#t_price').value.trim().replace(',', '.'), trip_date: $('#t_date').value || null, notes: $('#t_notes').value.trim() };
    if (isTop()) body.stage = $('#t_stage').value;
    try { const r = await api('/api/trips/', { method: 'POST', json: body }); T.id = r.trip.id; T.assign = {}; T.detailTab = 'payments'; toast('تم إنشاء الرحلة ✅'); render(); } catch (e) { toast(e.message); }
  }
  const newRef = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID() : 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
  async function tripPay(btn) {
    const kid = KP.pay;
    const amount = ($('#tp_amount').value || '').replace(',', '.').trim();
    if (!kid) { toast('اختار المخدوم الأول (ابحث بالاسم أو الكود واضغط عليه)'); return; }
    if (!(Number(amount) > 0)) { toast('اكتب مبلغ صحيح'); return; }
    const k = kpFind('pay', kid);
    const rec = { client_ref: newRef(), trip_id: T.id, makhdoum_id: Number(kid), name: k ? k.name : '', amount, note: $('#tp_note').value.trim(), ts: Date.now() };
    if (btn) btn.disabled = true;
    try {
      const r = await api('/api/trips/' + T.id + '/payments/', { method: 'POST', json: { makhdoum_id: rec.makhdoum_id, amount, note: rec.note, client_ref: rec.client_ref } });
      toast('تم تسجيل الدفعة ✅ · المتبقي ' + money(r.remaining) + (r.booked_now ? ' · اتحجز في الرحلة' : ''));
      await tripReload();
    } catch (e) {
      if (e.offline) { queuePay(rec); toast('مفيش نت: الدفعة اتحفظت على موبايلك وهتتبعت لوحدها ✅'); renderTripDetailTab($('#trip-detail-content'), T.data); updateSyncBox(); }
      else toast(e.message);
    }
    if (btn) btn.disabled = false;
  }
  async function tripBoard(el) {
    const on = !el.classList.contains('on');
    el.classList.toggle('on', on);
    const r = await tripPost('/board/', { records: [{ type: el.dataset.kind, id: Number(el.dataset.id), direction: el.dataset.dir, value: on }] });
    if (!r) el.classList.toggle('on', !on);
  }
  async function tripTeamsSave() {
    const d = T.data;
    const groups = {};
    d.khadem_choices.forEach((k) => { const idx = T.assign[k.id]; if (idx !== undefined && idx !== '') (groups[idx] = groups[idx] || []).push(k.id); });
    const teams = Object.keys(groups).sort((a, b) => a - b).map((idx) => ({ id: (d.teams[Number(idx)] || {}).id, name: 'فريق ' + (Number(idx) + 1), khadem_ids: groups[idx] }));
    if (!teams.length) { toast('اختار خادمين على الأقل'); return; }
    if (await tripPost('/teams/', { teams }, 'تم حفظ الفرق ✅')) { T.assign = {}; await tripReload(); }
  }
  async function tripCancel(el) {
    const reason = (prompt('سبب إلغاء حجز ' + el.dataset.name + '؟') || '').trim();
    if (!reason) return;
    try {
      const r = await api('/api/trips/' + T.id + '/cancel/', { method: 'POST', json: { makhdoum_id: Number(el.dataset.id), reason } });
      if (r.refund_due && confirm('اتلغى حجز ' + el.dataset.name + '. ترد له ' + money(r.refund_due) + ' ج.م دلوقتي؟ (بتتخصم من عهدتك)')) {
        await tripPost('/refund/', { makhdoum_id: Number(el.dataset.id), amount: String(r.refund_due) }, 'تم الرد ✅ واتخصم من عهدتك');
      } else toast(r.refund_due ? 'اتلغى. لسه لازم تترد له ' + money(r.refund_due) + ' ج.م' : 'اتلغى الحجز');
      await tripReload();
    } catch (e) { toast(e.message); }
  }
  async function tripRefund(el) {
    const raw = prompt('المبلغ اللي اترد (لو كله سيبه زي ما هو):', el.dataset.amount);
    if (raw === null) return;
    if (await tripPost('/refund/', { makhdoum_id: Number(el.dataset.id), amount: raw.replace(',', '.') }, 'تم تسجيل الرد ✅')) await tripReload();
  }
  async function tripHandover(el) {
    const raw = prompt('استلمت كام من ' + el.dataset.name + '؟ (معاه ' + el.dataset.balance + ')', el.dataset.balance);
    if (raw === null) return;
    if (await tripPost('/handovers/', { khadem_id: Number(el.dataset.id), amount: raw.replace(',', '.') }, 'تم تسجيل الاستلام ✅ (اتضافت لعهدتك)')) await tripReload();
  }
  async function tripEdit() {
    const t = T.data.trip;
    const price = prompt('سعر الفرد (جنيه):', t.price);
    if (price === null) return;
    const name = prompt('اسم الرحلة:', t.name);
    if (name === null) return;
    try { await api('/api/trips/' + T.id + '/', { method: 'PATCH', json: { price: price.replace(',', '.'), name } }); toast('تم التعديل ✅'); await tripDetail($('#view')); } catch (e) { toast(e.message); }
  }
  async function tripDelete() {
    if (!confirm('تحذف الرحلة وكل حجوزاتها ودفعاتها؟ مش هينفع ترجعها.')) return;
    try { await api('/api/trips/' + T.id + '/', { method: 'DELETE' }); T.id = null; toast('اتحذفت'); render(); } catch (e) { toast(e.message); }
  }
  async function tripDeleteHandover(id) {
    if (!confirm('تمسح التسليم ده؟')) return;
    try { await api('/api/trips/' + T.id + '/handovers/' + id + '/', { method: 'DELETE' }); await tripReload(); } catch (e) { toast(e.message); }
  }

  waMsg.owing = (n, trip, rem) => 'سلام ونعمة 🙏\nمعاك خادم من ' + CHURCH + '. بخصوص رحلة "' + trip + '": المتبقي على ' + n + ' هو ' + money(rem) + ' جنيه. ينفع تسدّدوه قبل الرحلة؟ شكراً.';

  // ======================================================== ملف المخدوم
  const PR = { id: null, back: '#home' };
  const GENDER_AR = { M: 'ولد', F: 'بنت' };
  function openProfile(id) { PR.id = id; PR.back = location.hash || '#home'; location.hash = '#profile'; }
  VIEWS.profile = async (v) => {
    if (!PR.id) { location.hash = '#search'; return; }
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    const d = await api('/api/makhdomeen/' + PR.id + '/profile/');
    const i = d.info;
    const a = d.attendance;
    let html = '<div class="card"><button class="btn ghost sm" data-act="profile-back">› رجوع</button><h2 style="margin-top:10px">👤 ' + esc(i.name) + '</h2>' +
      '<div class="muted">' + esc(i.code) + ' · ' + esc(i.stage) + (i.gender ? ' · ' + GENDER_AR[i.gender] : '') + (i.age != null ? ' · ' + i.age + ' سنة' : '') + '</div>' +
      (i.birth_date ? '<div class="muted">ميلاده: ' + fmtDate(i.birth_date) + '</div>' : '') +
      (i.activities.length ? '<div class="chips" style="margin-top:8px">' + i.activities.map((n) => '<span class="chip">' + esc(n) + '</span>').join('') + '</div>' : '') +
      (i.parent_phone ? '<div style="display:flex;gap:8px;margin-top:10px"><a class="btn ghost sm" href="tel:' + esc(i.parent_phone) + '">📞 ' + esc(i.parent_phone) + '</a><a class="btn ok sm" target="_blank" rel="noopener" href="' + esc(waLink(i.parent_phone, waMsg.checkin(i.name))) + '">💬 واتساب</a></div>' : '<div class="muted">مفيش رقم ولي أمر.</div>') + '</div>';
    html += '<div class="card"><h2>📅 الحضور</h2><div class="stats"><div class="stat ' + pctClass(a.month_percent) + '"><b>' + fmtPct(a.month_percent) + '</b>حضور الشهر (' + a.month_present + '/' + a.month_sessions + ')</div></div>' +
      (a.risk.length ? '<div class="riskline">⚠️ ' + esc(a.risk.join(' · ')) + '</div>' : '') +
      '<div class="chips" style="margin-top:8px">' + (a.recent.length ? a.recent.map((r) => '<span class="chip ' + (r.status === 'حضور' ? '' : 'in') + '" style="' + (r.status === 'حضور' ? '' : 'background:var(--badbg);color:var(--bad);border-color:#fecaca') + '">' + fmtDate(r.date) + ' ' + (r.status === 'حضور' ? '✓' : '✗') + '</span>').join('') : '<span class="muted">مفيش كشوف لسه.</span>') + '</div>' +
      (a.activities.length ? '<div style="margin-top:8px">' + a.activities.map((x) => '<div class="sumrow"><span>' + esc(x.name) + '</span><b>' + x.present + '/' + x.total + '</b></div>').join('') + '</div>' : '') + '</div>';
    html += '<div class="card"><h2>📞 الافتقاد (آخر أسابيع)</h2>' + (d.eftikad.length ? d.eftikad.map((e) => '<div class="sumrow"><span>' + fmtDate(e.week_start) + ' · ' + esc(e.by) + '</span><b>' + (e.is_done ? '✓ ' + esc(e.type || '') : '—') + '</b></div>').join('') : '<div class="empty">لسه ماتفتقدش.</div>') + '</div>';
    html += '<div class="card"><h2>📝 الدرجات</h2>' + (d.exams.length ? d.exams.map((e) => '<div class="sumrow"><span>' + esc(e.title) + (e.passed ? ' <span class="st approved">صاعد</span>' : '') + '</span><b style="color:' + (e.low ? 'var(--bad)' : 'var(--ok)') + '">' + fmtScore(e.score) + ' / ' + fmtScore(e.max_score) + '</b></div>').join('') : '<div class="empty">مفيش درجات.</div>') + '</div>';
    if (d.trips.length) html += '<div class="card"><h2>🚌 الرحلات</h2>' + d.trips.map((t) => '<div class="sumrow"><span>' + esc(t.name) + (t.status === 'cancelled' ? ' (ملغي)' : '') + '</span><b>' + (t.status === 'booked' ? (t.remaining ? 'متبقي ' + money(t.remaining) : '✅ دافع') : '—') + '</b></div>').join('') + '</div>';
    html += '<div class="card"><h2>🔒 ملاحظات الخدام (مش بتظهر للأهل)</h2><textarea id="pn_text" maxlength="1000" placeholder="ظروفه، اهتماماته، متابعة محتاجة..."></textarea><button class="btn block" style="margin-top:8px" data-act="note-add">إضافة ملاحظة</button>' +
      d.notes.map((n) => '<div class="row"><div class="nm"><div style="white-space:pre-wrap">' + esc(n.text) + '</div><span class="muted">' + esc(n.author) + ' · ' + fmtDate(n.created_at) + '</span></div>' + (n.can_delete ? '<button class="btn ghost sm" data-act="note-del" data-id="' + n.id + '">مسح</button>' : '') + '</div>').join('') + '</div>';
    v.innerHTML = html;
  };

  // ======================================================== بحث شامل
  const SR = { q: '', results: [], timer: null };
  function drawSearch() {
    const box = $('#srbody');
    if (!box) return;
    if (SR.q.trim().length < 2) { box.innerHTML = '<div class="card empty">اكتب حرفين على الأقل.</div>'; return; }
    box.innerHTML = SR.results.length ? '<div class="card">' + SR.results.map((r) => '<div class="row"><div class="nm"><b>' + esc(r.name) + '</b><span class="muted">' + (r.type === 'khadem' ? 'خادم · ' : '') + esc(r.code) + (r.stage ? ' · ' + esc(r.stage) : '') + '</span></div>' +
      (r.phone ? '<a class="btn ghost sm" href="tel:' + esc(r.phone) + '">📞</a>' : '') + (r.type === 'makhdoum' ? '<button class="btn sm" data-act="open-profile" data-id="' + r.id + '">الملف</button>' : '') + '</div>').join('') + '</div>' : '<div class="card empty">مفيش نتايج.</div>';
  }
  async function runSearch() {
    try { SR.results = (await api('/api/search/?q=' + encodeURIComponent(SR.q.trim()))).results; } catch (e) { SR.results = []; if (!e.offline) toast(e.message); }
    drawSearch();
  }
  VIEWS.search = async (v) => {
    v.innerHTML = '<div class="card"><h2>🔍 بحث</h2><input type="text" id="sr_q" placeholder="اسم / كود / تليفون ولي الأمر" value="' + esc(SR.q) + '" autocomplete="off"></div><div id="srbody"></div>';
    drawSearch();
    if (SR.q.trim().length >= 2) runSearch();
    const input = v.querySelector('#sr_q');
    if (input) input.focus();
  };

  // ======================================================== مساعدة
  const HELP = [
    ['الخادم', [['تسجيل الغياب', 'الغياب ← اختار مدارس الأحد أو نشاط والتاريخ ← اضغط حضر/غاب، أو امسح QR المخدوم أو اكتب كوده. في الآخر اضغط "إنهاء الكشف" عشان اللي ماتسجلوش يتسجلوا غياب.'],
      ['الافتقاد', 'الافتقاد ← المحتاجين افتقاد (غابوا مرتين ورا بعض أو 3 مرات في الشهر) بيظهروا فوق. اتصل أو ابعت واتساب جاهز، وفعّل المفتاح لما تفتقده.'],
      ['التحضير', 'التحضير ← اكتب العنوان وارفع صور ← بيروح لأمين الخدمة وأبونا. تحضيراتك القديمة اللي اتراجعت بتتمسح لوحدها لما ترفع جديد.'],
      ['الرحلات', 'الرحلات ← افتح الرحلة ← سجّل أي دفعة بتستلمها (أول دفعة بتحجز المخدوم). تقدر تشوف فريقك ومخدوميك والمتبقي على كل واحد وتسجل مين ركب.'],
      ['الدرجات', 'الدرجات ← اختار الامتحان وارصد درجات مرحلتك. مسموح بكسور (20.5).'],
      ['المهام والإشعارات', 'مهامي ← علّم "تمت" لما تخلص. فعّل الإشعارات من الرئيسية عشان توصلك التنبيهات.'],
      ['البحث وملف المخدوم', 'بحث ← اكتب اسم أو كود أو تليفون ← الملف: حضوره ودرجاته وافتقاده وملاحظاتك الخاصة.']]],
    ['أمين الخدمة', [['حضور الخدام', 'حضور الخدام ← سجّل حضور الخدام (ضغطة أو مسح كارت QR) ← الجدول الأسبوعي بيوريك مين حضر وعمل تحضير، وفيه تصدير Excel.'],
      ['مراجعة التحضير', 'التحضير ← تحضيرات الخدام ← اعتماد أو طلب تعديل (مع ملاحظة).'],
      ['الرحلات', 'رحلة جديدة (الاسم والسعر) ← حدد الفرق (كل اتنين خدام) ← الخدام بيسجلوا الدفعات والمحجوزين يتوزعوا على الفرق بضغطة ← "عليهم فلوس" و"عهدة الخدام" و"طباعة الكشف".'],
      ['إضافة مخدومين', 'إضافة مخدومين ← اكتب حرف الدفعة والصق الأسماء (من Excel) ← معاينة ← تأكيد. الأكواد بتتكمّل لوحدها وفيه رابط طباعة الكروت.'],
      ['خطة المنهج والمهام', 'خطة المنهج: حدد درس كل أسبوع. المهام: وزّع مهام على الخدام وتابع مين خلّص.'],
      ['التقارير والخزنة والدرجات', 'التقارير (حضور شهري، المواظبين)، تقارير PDF (شهري/سنوي)، الخزنة، وإنشاء الامتحانات ودرجة الصعود.']]],
    ['أبونا', [['كل المراحل', 'بتختار المرحلة من القايمة في أي شاشة. مرحلتي بتوريك ملخص كل المراحل، وفيه تنبيهات غياب الخدام.'],
      ['النسخة الاحتياطية', 'لو ظهر تنبيه "آخر نسخة من ... يوم" نزّل نسخة (للسوبر أدمن) وخزّنها في مكان آمن.']]],
  ];
  VIEWS.help = async (v) => {
    const mineOnly = !isAmin();
    v.innerHTML = '<div class="card"><h2>❓ مساعدة</h2><div class="muted">دليل سريع لكل شاشة.</div></div>' +
      HELP.filter((g) => !(mineOnly && g[0] !== 'الخادم')).map((g) => '<details class="card"' + (g[0] === 'الخادم' ? ' open' : '') + '><summary>' + esc(g[0]) + '</summary>' +
        g[1].map((it) => '<div style="margin:10px 0"><b>' + esc(it[0]) + '</b><div class="muted" style="font-size:14px;color:#374151">' + esc(it[1]) + '</div></div>').join('') + '</details>').join('');
  };

  // ======================================================== رسالة واتساب جماعية
  const BW = { src: 'risk', trip: '', trips: [], list: [], msg: '', idx: 0, running: false };
  const BW_MSG = {
    risk: 'سلام ونعمة 🙏\nمعاك خادم من ' + CHURCH + '. افتقدنا {name} في الاجتماعات الأخيرة ونتمنى نشوفه قريب. ربنا يبارك حياتكم.',
    stage: 'سلام ونعمة 🙏\nتذكير من ' + CHURCH + ': ',
    owing: 'سلام ونعمة 🙏\nمعاك خادم من ' + CHURCH + '. بخصوص رحلة "{trip}": المتبقي على {name} هو {remaining} جنيه. ينفع تسدّدوه قبل الرحلة؟ شكراً.',
  };
  const bwText = (r) => BW.msg.split('{name}').join(r.name).split('{remaining}').join(money(r.remaining || 0)).split('{trip}').join(r.trip || '');
  async function bwLoad() {
    BW.running = false; BW.idx = 0;
    if (BW.src === 'risk') {
      const d = await api('/api/eftikad/');
      BW.list = d.records.filter((r) => r.at_risk && r.parent_phone).map((r) => ({ name: r.name, phone: r.parent_phone }));
    } else if (BW.src === 'stage') {
      BW.list = LS.get('ch_school', []).filter((m) => m.parent_phone).map((m) => ({ name: m.name, phone: m.parent_phone }));
    } else if (BW.trip) {
      const d = await api('/api/trips/' + BW.trip + '/');
      BW.list = (d.owing || []).filter((b) => b.parent_phone).map((b) => ({ name: b.name, phone: b.parent_phone, remaining: b.remaining, trip: d.trip.name }));
    } else BW.list = [];
    if (!BW.msg || Object.values(BW_MSG).includes(BW.msg)) BW.msg = BW_MSG[BW.src];
  }
  function bwDraw(box) {
    if (!box) return;
    if (BW.running) {
      const r = BW.list[BW.idx];
      if (!r) { box.innerHTML = '<div class="card center"><h2>✅ خلصت</h2><div class="muted">اتبعتت لـ ' + BW.list.length + '.</div><button class="btn block" style="margin-top:10px" data-act="bw-reset">رجوع</button></div>'; return; }
      box.innerHTML = '<div class="card"><div class="bar"><i style="width:' + Math.round(BW.idx * 100 / BW.list.length) + '%"></i></div><b>' + (BW.idx + 1) + ' من ' + BW.list.length + '</b><h2 style="margin-top:8px">' + esc(r.name) + '</h2><div class="muted">' + esc(r.phone) + '</div>' +
        '<p style="white-space:pre-wrap;background:#f9fafb;border-radius:10px;padding:10px">' + esc(bwText(r)) + '</p>' +
        '<a class="btn ok block" target="_blank" rel="noopener" href="' + esc(waLink(r.phone, bwText(r))) + '" data-act="bw-next-soon">💬 افتح واتساب</a>' +
        '<div style="display:flex;gap:8px;margin-top:8px"><button class="btn block" data-act="bw-next">التالي ›</button><button class="btn ghost" data-act="bw-reset">إنهاء</button></div></div>';
      return;
    }
    box.innerHTML = '<div class="card"><b>' + BW.list.length + ' ولي أمر</b> (اللي ليهم رقم) هيتبعتلهم.<label class="f">نص الرسالة (استخدم {name} للاسم' + (BW.src === 'owing' ? ' و{remaining} و{trip}' : '') + ')</label>' +
      '<textarea id="bw_msg" style="min-height:140px">' + esc(BW.msg) + '</textarea><button class="btn block" style="margin-top:10px" data-act="bw-start"' + (BW.list.length ? '' : ' disabled') + '>ابدأ الإرسال</button>' +
      '<div class="muted" style="margin-top:6px">هيفتح لك واتساب برسالة جاهزة لكل ولي أمر واحد ورا التاني، وإنت اللي بتضغط "إرسال".</div></div>';
  }
  VIEWS.bulk = async (v) => {
    v.innerHTML = '<div class="card"><h2>📣 رسالة واتساب جماعية</h2><label class="f">لمين؟</label><select data-chg="bw-src"><option value="risk"' + (BW.src === 'risk' ? ' selected' : '') + '>المحتاجين افتقاد</option>' +
      '<option value="stage"' + (BW.src === 'stage' ? ' selected' : '') + '>كل مخدومين مرحلتي</option>' + (isAmin() ? '<option value="owing"' + (BW.src === 'owing' ? ' selected' : '') + '>اللي عليهم فلوس رحلة</option>' : '') + '</select>' +
      (BW.src === 'owing' ? '<label class="f">الرحلة</label><select data-chg="bw-trip"><option value="">— اختار —</option>' + BW.trips.map((t) => '<option value="' + t.id + '"' + (String(BW.trip) === String(t.id) ? ' selected' : '') + '>' + esc(t.name) + '</option>').join('') + '</select>' : '') + '</div><div id="bwbody"><div class="card empty">جاري التحميل...</div></div>';
    if (BW.src === 'owing' && !BW.trips.length) BW.trips = await api('/api/trips/');
    await bwLoad();
    bwDraw(v.querySelector('#bwbody'));
  };

  // ======================================================== المهام
  VIEWS.tasks = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    const rows = await api('/api/tasks/');
    let roster = [];
    if (isAmin()) { try { roster = (await api('/api/khadem-attendance/?date=' + todayISO() + (isTop() && K.stage ? '&stage=' + K.stage : ''))).people; } catch (e) { roster = []; } }
    v.innerHTML = '<div class="card"><h2>✅ المهام</h2></div>' + (rows.length ? rows.map((t) => '<div class="card"><div style="display:flex;justify-content:space-between;gap:8px"><b>' + esc(t.title) + '</b>' + (t.overdue ? '<span class="st needs_revision">متأخرة</span>' : '') + '</div>' +
      (t.details ? '<p style="white-space:pre-wrap;margin:6px 0">' + esc(t.details) + '</p>' : '') + '<div class="muted">' + (t.due_date ? 'الموعد ' + fmtDate(t.due_date) + ' · ' : '') + esc(t.stage) + '</div>' +
      (t.mine ? '<div style="margin-top:10px"><button class="btn ' + (t.my_done ? 'ok' : 'ghost') + ' sm" data-act="task-done" data-id="' + t.id + '" data-done="' + (t.my_done ? '0' : '1') + '">' + (t.my_done ? '✅ تمت (اضغط للتراجع)' : 'علّم تمت') + '</button></div>' : '') +
      (t.assignees ? '<div style="margin-top:8px">' + t.assignees.map((a) => '<span class="chip ' + (a.done ? '' : 'in') + '">' + (a.done ? '✓ ' : '⏳ ') + esc(a.name) + '</span>').join(' ') + '</div><button class="btn ghost sm" style="margin-top:8px" data-act="task-del" data-id="' + t.id + '">🗑️ حذف</button>' : '') + '</div>').join('') : '<div class="card empty">مفيش مهام.</div>') +
      (isAmin() ? '<details class="card"><summary>＋ مهمة جديدة</summary><label class="f">المهمة</label><input type="text" id="tk_title" maxlength="200" placeholder="مثال: تجهيز هدايا الشهر">' +
        '<label class="f">تفاصيل (اختياري)</label><textarea id="tk_details" maxlength="1000"></textarea><label class="f">الموعد (اختياري)</label><input type="date" id="tk_due">' +
        '<label class="f">لمين؟ (سيب الكل فاضي = كل الخدام)</label>' + roster.map((k) => '<label style="display:block;margin:4px 0"><input type="checkbox" class="tk_k" value="' + k.id + '"> ' + esc(k.name) + '</label>').join('') +
        '<button class="btn block" style="margin-top:12px" data-act="task-create">إنشاء المهمة</button></details>' : '');
  };
  async function taskCreate() {
    const title = $('#tk_title').value.trim();
    if (!title) { toast('اكتب المهمة'); return; }
    const ids = [...document.querySelectorAll('.tk_k:checked')].map((c) => Number(c.value));
    try { await api('/api/tasks/', { method: 'POST', json: { title, details: $('#tk_details').value.trim(), due_date: $('#tk_due').value || null, khadem_ids: ids.length ? ids : 'all', stage: isTop() && K.stage ? K.stage : undefined } }); toast('تم إنشاء المهمة ✅'); render(); } catch (e) { toast(e.message); }
  }

  // ======================================================== خطة المنهج
  VIEWS.plans = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    const rows = await api('/api/plans/' + (isTop() && K.stage ? '?stage=' + K.stage : ''));
    let books = [];
    if (isAmin()) { try { books = await api('/api/curriculum/'); } catch (e) { books = []; } }
    v.innerHTML = '<div class="card"><h2>🗓️ خطة المنهج</h2><div class="muted">درس كل أسبوع. التحضير بيتربط بدرس الأسبوع تلقائي.</div></div>' +
      (rows.length ? rows.map((p) => '<div class="card" style="' + (p.is_current ? 'border:2px solid var(--ind6)' : '') + '"><div style="display:flex;justify-content:space-between;gap:8px"><b>' + esc(p.title) + '</b>' + (p.is_current ? '<span class="chip">الأسبوع ده</span>' : '') + '</div>' +
        '<div class="muted">' + fmtDate(p.week_start) + ' ← ' + fmtDate(p.week_end) + (isTop() ? ' · ' + esc(p.stage) : '') + (p.book ? ' · 📚 ' + esc(p.book) : '') + ' · تحضيرات: ' + p.preps_count + '</div>' +
        (p.details ? '<p style="white-space:pre-wrap;margin:6px 0 0">' + esc(p.details) + '</p>' : '') + (isAmin() ? '<button class="btn ghost sm" style="margin-top:8px" data-act="plan-del" data-id="' + p.id + '">🗑️ حذف</button>' : '') + '</div>').join('') : '<div class="card empty">لسه مفيش خطة.</div>') +
      (isAmin() ? '<details class="card"><summary>＋ درس أسبوع</summary>' + (isTop() ? '<label class="f">المرحلة</label><select id="pl_stage">' + stageOptions(K.stage || '') + '</select>' : '') +
        '<label class="f">أي يوم في الأسبوع</label><input type="date" id="pl_week" value="' + todayISO() + '"><label class="f">درس الأسبوع</label><input type="text" id="pl_title" maxlength="200">' +
        '<label class="f">تفاصيل (صفحات، ملاحظات)</label><textarea id="pl_details" maxlength="1000"></textarea>' +
        (books.length ? '<label class="f">من كتاب (اختياري)</label><select id="pl_book"><option value="">—</option>' + books.map((b) => '<option value="' + b.id + '">' + esc(b.title) + '</option>').join('') + '</select>' : '') +
        '<button class="btn block" style="margin-top:12px" data-act="plan-save">حفظ</button></details>' : '');
  };
  async function planSave() {
    const title = $('#pl_title').value.trim();
    if (!title) { toast('اكتب درس الأسبوع'); return; }
    const body = { title, week: $('#pl_week').value, details: $('#pl_details').value.trim(), curriculum_id: $('#pl_book') ? $('#pl_book').value || null : null };
    if (isTop()) body.stage = $('#pl_stage').value;
    try { await api('/api/plans/', { method: 'POST', json: body }); LS.del('ch_plans'); toast('تم الحفظ ✅'); render(); } catch (e) { toast(e.message); }
  }

  // ======================================================== تقارير PDF (شهري / سنوي)
  const PD = { scope: 'month', month: todayISO().slice(0, 7), year: (new Date().getMonth() >= 8 ? new Date().getFullYear() : new Date().getFullYear() - 1), stage: '' };
  function periodHtml(d, kh) {
    const a = d.attendance;
    let h = '<h1>تقرير ' + esc(d.label) + ' — ' + esc(d.stage.name) + '</h1><div class="g">' + esc(CHURCH) + ' · من ' + fmtDate(d.from) + ' إلى ' + fmtDate(d.to) + '</div>';
    h += '<h2>حضور المخدومين</h2><div>عدد الاجتماعات: <b>' + a.sessions + '</b> · متوسط الحضور: <b>' + fmtPct(a.average_percent) + '</b> · عدد المخدومين: ' + a.makhdoumin_count + '</div>';
    if (d.monthly.length) h += '<table><tr><th>الشهر</th><th class="c">اجتماعات</th><th class="c">متوسط الحضور</th></tr>' + d.monthly.map((m) => '<tr><td>' + esc(monthName(m.month)) + '</td><td class="c">' + m.sessions + '</td><td class="c">' + fmtPct(m.average_percent) + '</td></tr>').join('') + '</table>';
    if (a.top_absent.length) h += '<div class="g">الأكتر غياباً:</div><table><tr><th>الاسم</th><th class="c">غياب</th><th class="c">من</th></tr>' + a.top_absent.map((r) => '<tr><td>' + esc(r.name) + '</td><td class="c">' + r.absent + '</td><td class="c">' + r.sessions + '</td></tr>').join('') + '</table>';
    h += '<h2>المواظبين (حضروا ' + a.gift_min + ' أو أكتر)</h2>' + (a.gift_list.length ? '<div>' + a.gift_list.map((r) => esc(r.name)).join('، ') + '</div>' : '<div class="g">لا يوجد.</div>');
    h += '<h2>الافتقاد</h2><div>عدد الافتقادات: <b>' + d.eftikad.done + '</b> · عدد المخدومين اللي اتفتقدوا: <b>' + d.eftikad.kids_reached + '</b></div>';
    h += '<h2>التحضير</h2><div>معتمد: <b>' + d.preps.approved + '</b> · يحتاج تعديل: ' + d.preps.needs_revision + ' · في انتظار المراجعة: ' + d.preps.submitted + '</div>';
    h += '<h2>حضور الخدام</h2><div>نسبة الحضور: <b>' + fmtPct(d.khadem_attendance.percent) + '</b></div>';
    if (kh && kh.rows.length) h += '<table><tr><th>الخادم</th><th class="c">حضر</th><th class="c">غاب</th><th class="c">النسبة</th></tr>' + kh.rows.map((r) => '<tr><td>' + esc(r.name) + '</td><td class="c">' + r.present + '</td><td class="c">' + r.absent + '</td><td class="c">' + fmtPct(r.percent) + '</td></tr>').join('') + '</table>';
    h += '<h2>الخزنة</h2><div>إيراد: <b>' + money(d.finance.income) + '</b> · مصروف: <b>' + money(d.finance.expense) + '</b> · الصافي: <b>' + money(d.finance.net) + '</b> جنيه</div>';
    if (d.exams.length) h += '<h2>الامتحانات</h2><table><tr><th>الامتحان</th><th class="c">عدد</th><th class="c">المتوسط</th><th class="c">النهاية</th><th class="c">نسبة الصعود</th></tr>' + d.exams.map((e) => '<tr><td>' + esc(e.title) + '</td><td class="c">' + e.count + '</td><td class="c">' + e.average + '</td><td class="c">' + e.max_score + '</td><td class="c">' + (e.pass_rate == null ? '—' : e.pass_rate + '%') + '</td></tr>').join('') + '</table>';
    if (d.trips.length) h += '<h2>الرحلات</h2><table><tr><th>الرحلة</th><th>التاريخ</th><th class="c">المحجوزين</th><th class="c">المحصّل</th></tr>' + d.trips.map((t) => '<tr><td>' + esc(t.name) + '</td><td>' + fmtDate(t.date) + '</td><td class="c">' + t.booked + '</td><td class="c">' + money(t.collected) + '</td></tr>').join('') + '</table>';
    return h;
  }
  VIEWS.pdf = async (v) => {
    v.innerHTML = '<div class="card"><h2>📄 تقارير للطباعة / PDF</h2><div class="muted">بيفتح صفحة تقدر تطبعها أو تحفظها PDF من زرار الطباعة.</div>' +
      '<label class="f">النوع</label><select data-chg="pd-scope"><option value="month"' + (PD.scope === 'month' ? ' selected' : '') + '>شهري</option><option value="year"' + (PD.scope === 'year' ? ' selected' : '') + '>سنوي (السنة الكنسية من سبتمبر)</option></select>' +
      (PD.scope === 'month' ? '<label class="f">الشهر</label><input type="month" data-chg="pd-month" value="' + PD.month + '">' : '<label class="f">السنة تبدأ في سبتمبر</label><input type="number" data-chg="pd-year" value="' + PD.year + '" min="2020" max="2100">') +
      (isTop() ? '<label class="f">المرحلة</label><select data-chg="pd-stage"><option value="">كل المراحل</option>' + stageOptions(PD.stage) + '</select>' : '') +
      '<button class="btn block" style="margin-top:12px" data-act="pd-go">إنشاء التقرير</button></div>';
  };
  async function pdGo() {
    const btn = $('[data-act=pd-go]');
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span>';
    try {
      const stages = isTop() ? (PD.stage ? [{ id: PD.stage }] : S.me.stages) : [{ id: '' }];
      let html = '';
      for (const st of stages) {
        const q = '?scope=' + PD.scope + (PD.scope === 'month' ? '&month=' + PD.month : '&year=' + PD.year) + (st.id ? '&stage=' + st.id : '');
        const d = await api('/api/reports/period/' + q);
        let kh = null;
        if (PD.scope === 'month') { try { kh = await api('/api/reports/khadem-month/?month=' + PD.month + (st.id ? '&stage=' + st.id : '')); } catch (e) { kh = null; } }
        html += '<div style="page-break-after:always">' + periodHtml(d, kh) + '</div>';
      }
      openPrint('تقرير', html);
    } catch (e) { toast(e.message); }
    btn.disabled = false; btn.textContent = 'إنشاء التقرير';
  }

  // ======================================================== إضافة مخدومين (دفعة / واحد)
  const AK = { letter: '', gender: '', lines: '', stage: '', preview: null, result: null };
  VIEWS.addkids = async (v) => {
    const pv = AK.preview;
    v.innerHTML = '<div class="card"><h2>➕ إضافة مخدومين</h2><div class="muted">الصق الأسماء (اسم في كل سطر). ممكن تلصق من Excel بأعمدة: الاسم، النوع، تليفون ولي الأمر، تاريخ الميلاد. الكود بيتكمّل تلقائي من حرف الدفعة.</div>' +
      (isTop() ? '<label class="f">المرحلة</label><select id="ak_stage">' + stageOptions(AK.stage) + '</select>' : '') +
      '<label class="f">حرف الدفعة</label><input type="text" id="ak_letter" maxlength="5" value="' + esc(AK.letter) + '" placeholder="مثال: C" style="text-transform:uppercase">' +
      '<label class="f">النوع (لو كلهم نفس النوع)</label><select id="ak_gender"><option value="">حسب السطر / غير محدد</option><option value="M"' + (AK.gender === 'M' ? ' selected' : '') + '>ولد</option><option value="F"' + (AK.gender === 'F' ? ' selected' : '') + '>بنت</option></select>' +
      '<label class="f">الأسماء</label><textarea id="ak_lines" style="min-height:160px" placeholder="مينا جرجس&#10;مريم عادل&#9;بنت&#9;01012345678&#9;2015-03-20">' + esc(AK.lines) + '</textarea>' +
      '<button class="btn block" style="margin-top:10px" data-act="ak-preview">معاينة</button></div>' +
      (pv ? '<div class="card"><h2>المعاينة</h2><div class="muted">جديد ' + pv.summary.new + ' · مكرر ' + pv.summary.duplicates + (pv.summary.invalid ? ' · اسم ناقص ' + pv.summary.invalid : '') + '</div>' +
        pv.rows.map((r) => '<div class="row"><div class="nm"><b>' + esc(r.name) + '</b><span class="muted">' + (r.gender ? GENDER_AR[r.gender] : 'النوع غير محدد') + (r.phone ? ' · ' + esc(r.phone) : '') + (r.birth_date ? ' · ' + fmtDate(r.birth_date) : '') + '</span></div>' +
          (r.code ? '<span class="chip">' + esc(r.code) + '</span>' : '<span class="st needs_revision">' + (r.duplicate ? 'مكرر' : 'ناقص') + '</span>') + '</div>').join('') +
        (pv.summary.new ? '<button class="btn ok block" style="margin-top:10px" data-act="ak-confirm">تأكيد إضافة ' + pv.summary.new + ' مخدوم</button>' : '') + '</div>' : '') +
      (AK.result ? '<div class="card"><h2>✅ تمت الإضافة</h2><div>' + AK.result.created.length + ' مخدوم: ' + AK.result.created.map((c) => esc(c.code)).join('، ') + '</div>' +
        '<a class="btn block" style="margin-top:10px" target="_blank" rel="noopener" href="/dashboard/cards/?kind=makhdoum&ids=' + AK.result.ids.join(',') + '">🖨️ طباعة كروت QR للدفعة دي</a><div class="muted" style="margin-top:6px">الصفحة بتفتح في المتصفح وممكن تطلب تسجيل دخول الإدارة.</div></div>' : '');
  };
  function akPayload(extra) {
    AK.letter = $('#ak_letter').value.trim().toUpperCase(); AK.gender = $('#ak_gender').value; AK.lines = $('#ak_lines').value;
    if (isTop()) AK.stage = $('#ak_stage').value;
    return Object.assign({ letter: AK.letter, default_gender: AK.gender, lines: AK.lines, stage: AK.stage || undefined }, extra);
  }
  async function akPreview() {
    try { AK.preview = await api('/api/makhdoumin/bulk/', { method: 'POST', json: akPayload({ dry_run: true }) }); AK.result = null; render(); } catch (e) { toast(e.message); }
  }
  async function akConfirm() {
    if (!confirm('تأكيد إضافة ' + AK.preview.summary.new + ' مخدوم؟')) return;
    try {
      AK.result = await api('/api/makhdoumin/bulk/', { method: 'POST', json: akPayload({}) });
      AK.preview = null; AK.lines = ''; LS.del('ch_base_ts'); toast('تمت الإضافة ✅'); render();
    } catch (e) { toast(e.message); }
  }

  // ======================================================== المواظبين (هدايا الشهر)
  const G = { month: todayISO().slice(0, 7), stage: '', min: 4, last: null };
  function giftText(d) {
    return '🎁 المواظبين — ' + d.stage.name + ' — ' + monthName(d.month) + '\n(حضروا ' + d.gift_min + ' جمعات أو أكتر)\n' + d.gift_list.map((r, i) => (i + 1) + '. ' + r.name + ' (' + r.present + ')').join('\n');
  }
  VIEWS.gifts = async (v) => {
    v.innerHTML = '<div class="card"><h2>🎁 المواظبين</h2><div class="muted">المخدومين اللي حضروا العدد المطلوب من الجمعات في الشهر (للهدايا). بتتغير كل شهر.</div>' +
      (isTop() ? '<label class="f">المرحلة</label><select data-chg="gift-stage">' + stageOptions(G.stage) + '</select>' : '') +
      '<label class="f">الشهر</label><input type="month" data-chg="gift-month" value="' + G.month + '" max="' + todayISO().slice(0, 7) + '">' +
      '<label class="f">أقل عدد حضور</label><input type="number" inputmode="numeric" min="1" max="6" data-chg="gift-min" value="' + G.min + '"></div><div id="giftbody"><div class="card empty">جاري التحميل...</div></div>';
    const body = v.querySelector('#giftbody');
    const d = await api('/api/reports/attendance/?month=' + G.month + '&min=' + G.min + (G.stage ? '&stage=' + G.stage : ''));
    G.last = d;
    if (isTop()) { G.stage = d.stage.id; const sel = v.querySelector('[data-chg=gift-stage]'); if (sel) sel.value = String(d.stage.id); }
    body.innerHTML = '<div class="card"><div class="stats"><div class="stat p"><b>' + d.gift_list.length + '</b>مخدوم مواظب</div><div class="stat u"><b>' + d.sessions.length + '</b>اجتماع في الشهر</div></div>' +
      (d.gift_list.length ? '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px"><button class="btn ghost sm" data-act="gift-share">📤 مشاركة القايمة</button><button class="btn ghost sm" data-act="gift-csv">📥 تصدير Excel</button></div>' +
        d.gift_list.map((r, i) => '<div class="row"><div class="nm"><b>' + (i + 1) + '. ' + esc(r.name) + '</b><span class="muted">' + esc(r.code) + '</span></div><span class="st approved">حضر ' + r.present + '</span></div>').join('') :
        '<div class="empty">محدش حضر ' + d.gift_min + ' أو أكتر في الشهر ده لحد دلوقتي.</div>') + '</div>';
  };

  // ======================================================== الدرجات (كل الخدام لمرحلتهم، والامتحان من أمين الخدمة)
  const X = { id: '' };
  const fmtScore = (n) => (n == null ? '' : String(Math.round(n * 100) / 100));
  async function loadExam(box) {
    box.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    const d = await api('/api/exams/' + X.id + '/results/');
    const max = d.exam.max_score;
    const pass = d.exam.pass_score;
    const entered = d.rows.filter((r) => r.score != null);
    const avg = entered.length ? Math.round(entered.reduce((a, r) => a + r.score, 0) / entered.length * 10) / 10 : null;
    box.innerHTML = '<div class="card"><h2>' + esc(d.exam.title) + '</h2><div class="muted">الدرجة النهائية ' + fmtScore(max) + (pass != null ? ' · درجة الصعود ' + fmtScore(pass) : '') + ' · ' + esc(d.exam.stage.name) + '</div>' +
      '<div class="muted">تم رصد ' + entered.length + ' من ' + d.rows.length + (avg != null ? ' · المتوسط ' + avg : '') + '</div></div>' +
      '<div class="card">' + d.rows.map((r) => '<div class="row"><div class="nm"><b>' + esc(r.name) + '</b><span class="muted">' + esc(r.code) + (r.score != null && pass != null && r.score >= pass ? ' · صاعد ✅' : '') + '</span></div>' +
        '<input type="text" inputmode="decimal" class="scoreinp' + (r.score != null && r.score < max / 2 ? ' low' : '') + '" data-mid="' + r.makhdoum_id + '" data-orig="' + fmtScore(r.score) + '" value="' + fmtScore(r.score) + '" placeholder="—" style="width:84px;text-align:center"></div>').join('') +
      '<button class="btn block" style="margin-top:12px" data-act="exam-save">حفظ الدرجات</button><div class="muted" style="margin-top:6px">تقدر تكتب كسور (مثال 20.5). الدرجة اللي أقل من نص الدرجة النهائية بتظهر بالأحمر للأهل.</div></div>';
    box.dataset.max = max;
  }
  VIEWS.exams = async (v) => {
    v.innerHTML = '<div class="card empty">جاري التحميل...</div>';
    const exams = await api('/api/exams/');
    if (X.id && !exams.some((e) => String(e.id) === String(X.id))) X.id = '';
    v.innerHTML = '<div class="card"><h2>📝 الدرجات</h2>' + (exams.length ? '<label class="f">الامتحان</label><select data-chg="exam-pick"><option value="">— اختار الامتحان —</option>' +
        exams.map((e) => '<option value="' + e.id + '"' + (String(X.id) === String(e.id) ? ' selected' : '') + '>' + esc(e.title) + (isTop() ? ' — ' + esc(e.stage.name) : '') + ' (' + fmtScore(e.max_score) + ')</option>').join('') + '</select>' :
        '<div class="empty">' + (isAmin() ? 'لسه مفيش امتحانات. ضيف أول امتحان من تحت.' : 'لسه أمين الخدمة ما ضافش امتحانات.') + '</div>') + '</div>' +
      '<div id="exambody"></div>' +
      (isAmin() ? '<details class="card"' + (exams.length ? '' : ' open') + '><summary>＋ امتحان جديد</summary>' +
        (isTop() ? '<label class="f">المرحلة</label><select id="x_stage">' + stageOptions('') + '</select>' : '') +
        '<label class="f">اسم الامتحان</label><input type="text" id="x_title" maxlength="150" placeholder="مثال: كرازة دراسي">' +
        '<label class="f">الدرجة النهائية</label><input type="text" id="x_max" inputmode="decimal" value="100">' +
        '<label class="f">درجة الصعود (اختياري)</label><input type="text" id="x_pass" inputmode="decimal" placeholder="مثال: 50">' +
        '<button class="btn block" style="margin-top:12px" data-act="exam-create">إنشاء</button></details>' : '');
    if (X.id) await loadExam(v.querySelector('#exambody'));
  };
  async function examCreate() {
    const title = $('#x_title').value.trim();
    if (!title) { toast('اكتب اسم الامتحان'); return; }
    const body = { title, max_score: $('#x_max').value.trim() };
    const pass = $('#x_pass').value.trim();
    if (pass) body.pass_score = pass;
    if (isTop()) body.stage = $('#x_stage').value;
    try { const r = await api('/api/exams/', { method: 'POST', json: body }); X.id = r.id; toast('تم إنشاء الامتحان ✅'); render(); } catch (e) { toast(e.message); }
  }
  async function examSave() {
    const max = Number(($('#exambody') || {}).dataset ? $('#exambody').dataset.max : 0);
    const records = [];
    for (const i of document.querySelectorAll('.scoreinp')) {
      const raw = i.value.trim().replace(',', '.');
      if (raw === '' || raw === i.dataset.orig) continue;
      const n = Number(raw);
      if (Number.isNaN(n) || n < 0 || (max && n > max)) { toast('درجة غلط: ' + i.value + ' (من 0 لـ ' + fmtScore(max) + ')'); i.focus(); return; }
      records.push({ makhdoum_id: Number(i.dataset.mid), score: raw });
    }
    if (!records.length) { toast('مفيش درجات جديدة للحفظ'); return; }
    const btn = $('[data-act=exam-save]');
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span>';
    try {
      const r = await api('/api/exams/' + X.id + '/results/', { method: 'POST', json: { records } });
      toast('تم حفظ ' + r.saved + ' درجة' + (r.errors.length ? ' · ' + r.errors.length + ' فيهم خطأ' : ''));
    } catch (e) { toast((e.data && e.data.errors && e.data.errors[0] && e.data.errors[0].error) || e.message); }
    const box = $('#exambody');
    if (box) loadExam(box);
  }

  // ======================================================== الأحداث
  const ACTIONS = {
    login: doLogin,
    logout: doLogout,
    sync: () => syncNow(false),
    install: async () => { if (deferredPrompt) { deferredPrompt.prompt(); deferredPrompt = null; const b = $('#installbox'); if (b) b.hidden = true; } },
    mark: (el) => setMark(el.dataset.id, el.dataset.s),
    allpresent: () => { attList().forEach((m) => { if (!A.marks[m.id]) setMark(m.id, 'حضور'); }); },
    finalize: finalizeAtt,
    'scan-open': () => openScanner(studentScan),
    'code-go': () => {
      const inp = $('#codeinp');
      const m = markByCode(inp.value);
      if (m) { toast('✅ ' + m.name + ' حضر'); inp.value = ''; }
      inp.focus();
    },
    'eft-tog': (el) => eftToggle(el.dataset.id),
    'prep-tab': (el) => { P.tab = el.dataset.t; render(); },
    'prep-filter': (el) => { P.filter = el.dataset.f; render(); },
    'prep-send': prepSend,
    rev: (el) => review(el.dataset.id, el.dataset.s),
    'note-send': noteSend,
    'push-on': enablePush,
    'push-off': disablePush,
    'push-test': testPush,
    'errors-reload': () => render(),
    'errors-copy': async () => { try { await navigator.clipboard.writeText($('#errtext').textContent); toast('اتنسخ ✅'); } catch (e) { toast('مقدرتش أنسخ'); } },
    'errors-clear': async () => { if (!confirm('تمسح السجل؟')) return; try { await api('/api/admin/errors/', { method: 'DELETE' }); render(); } catch (e) { toast(e.message); } },
    'rep-csv': () => downloadFile('/api/reports/attendance.csv?month=' + R.month + (R.stage ? '&stage=' + R.stage : ''), 'attendance_' + R.month + '.csv'),
    'rep-share': () => { if (R.last) shareText('تقرير الحضور', reportText(R.last)); },
    'fin-add': finSend,
    'fin-del': (el) => finDelete(el.dataset.id),
    'fin-csv': () => downloadFile('/api/reports/finance.csv?month=' + F.month + (F.stage ? '&stage=' + F.stage : ''), 'finance_' + F.month + '.csv'),
    'exam-create': examCreate,
    'exam-save': examSave,
    'kat-tab': (el) => { K.tab = el.dataset.t; render(); },
    'kat-mark': (el) => katMark(el.dataset.id, el.dataset.s === '1'),
    'kat-scan': () => openScanner(katScan),
    'kat-finalize': katFinalize,
    'kat-week': (el) => { K.week = addDays(K.week, Number(el.dataset.n)); render(); },
    'kat-csv': () => downloadFile('/api/reports/khadem-week.csv?week=' + K.week + (isTop() && K.stage ? '&stage=' + K.stage : ''), 'khadem_week_' + K.week + '.csv'),
    'trip-open': (el) => { T.id = el.dataset.id; T.assign = {}; T.teamCount = 1; T.detailTab = 'payments'; render(); },
    'trip-back': () => { T.id = null; render(); },
    'trip-detail-tab': (el) => { T.detailTab = el.dataset.tab; renderTripDetailTab($('#trip-detail-content'), T.data); },
    'trip-print-all': (el) => openPrint('كشف الطالعين - ' + T.data.trip.name, tripAllHtml(T.data, el.dataset.blank === '1')),
    'trip-finance': () => openPrint('تقرير مالي - ' + T.data.trip.name, tripFinanceHtml(T.data)),
    'pay-q-del': (el) => { const q = Q(); delete q.pay[el.dataset.ref]; saveQ(q); toast('اتمسحت الدفعة من الانتظار'); renderTripDetailTab($('#trip-detail-content'), T.data); updateSyncBox(); },
    'kp-pick': (el) => kpPick(el.dataset.kind, el.dataset.id),
    'kp-clear': (el) => kpClear(el.dataset.kind),
    'trip-create': tripCreate,
    'trip-pay': (el) => tripPay(el),
    'trip-board': (el) => tripBoard(el),
    'trip-cancel': (el) => tripCancel(el),
    'trip-refund': (el) => tripRefund(el),
    'trip-team-add': () => { T.teamCount += 1; render(); },
    'trip-teams-save': tripTeamsSave,
    'trip-distribute': async (el) => { if (await tripPost('/distribute/', { reset: el.dataset.reset === '1' }, 'تم التوزيع ✅')) await tripReload(); },
    'trip-addbooking': async () => {
      const kid = KP.book;
      if (!kid) { toast('اختار المخدوم الأول (ابحث بالاسم أو الكود واضغط عليه)'); return; }
      const body = { makhdoum_id: Number(kid) };
      const pr = $('#tb_price').value.trim();
      if (pr) body.custom_price = pr.replace(',', '.');
      if (await tripPost('/bookings/', body, 'تمت الإضافة ✅')) await tripReload();
    },
    'trip-handover': (el) => tripHandover(el),
    'trip-handover-del': (el) => tripDeleteHandover(el.dataset.id),
    'trip-print': (el) => openPrint('كشف رحلة', tripPrintHtml(T.data, el.dataset.blank === '1')),
    'trip-csv': () => downloadFile('/api/trips/' + T.id + '/roster.csv', 'trip_' + T.id + '.csv'),
    'trip-edit': tripEdit,
    'trip-del': tripDelete,
    'trip-share-owing': () => { const d = T.data; shareText('عليهم فلوس', 'عليهم فلوس — ' + d.trip.name + '\n' + d.owing.map((b) => b.name + ': ' + money(b.remaining)).join('\n')); },
    'open-profile': (el) => openProfile(el.dataset.id),
    'profile-back': () => { location.hash = PR.back || '#home'; },
    'note-add': async () => {
      const text = $('#pn_text').value.trim();
      if (!text) { toast('اكتب الملاحظة'); return; }
      try { await api('/api/makhdomeen/' + PR.id + '/notes/', { method: 'POST', json: { text } }); render(); } catch (e) { toast(e.message); }
    },
    'note-del': async (el) => { if (!confirm('تمسح الملاحظة؟')) return; try { await api('/api/makhdomeen/' + PR.id + '/notes/' + el.dataset.id + '/', { method: 'DELETE' }); render(); } catch (e) { toast(e.message); } },
    'bw-start': () => { BW.msg = $('#bw_msg').value; BW.running = true; BW.idx = 0; bwDraw($('#bwbody')); },
    'bw-next': () => { BW.idx += 1; bwDraw($('#bwbody')); },
    'bw-reset': () => { BW.running = false; bwDraw($('#bwbody')); },
    'task-create': taskCreate,
    'task-done': async (el) => { try { await api('/api/tasks/' + el.dataset.id + '/', { method: 'POST', json: { done: el.dataset.done === '1' } }); render(); } catch (e) { toast(e.message); } },
    'task-del': async (el) => { if (!confirm('تحذف المهمة؟')) return; try { await api('/api/tasks/' + el.dataset.id + '/', { method: 'DELETE' }); render(); } catch (e) { toast(e.message); } },
    'plan-save': planSave,
    'plan-del': async (el) => { if (!confirm('تحذف الدرس؟')) return; try { await api('/api/plans/' + el.dataset.id + '/', { method: 'DELETE' }); LS.del('ch_plans'); render(); } catch (e) { toast(e.message); } },
    'pd-go': pdGo,
    'ak-preview': akPreview,
    'ak-confirm': akConfirm,
    'bk-download': () => downloadFile('/api/backup/download/', 'church_backup.sqlite3'),
    'gift-share': () => { if (G.last) shareText('المواظبين', giftText(G.last)); },
    'gift-csv': () => { if (G.last) saveText('الاسم,الكود,عدد الحضور\n' + G.last.gift_list.map((r) => '"' + r.name.replace(/"/g, '""') + '",' + r.code + ',' + r.present).join('\n'), 'gifts_' + G.month + '.csv'); },
  };
  root.addEventListener('click', (e) => {
    const el = e.target.closest('[data-act]');
    if (el && ACTIONS[el.dataset.act]) ACTIONS[el.dataset.act](el, e);
  });
  root.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    if (e.target.id === 'lg_u' || e.target.id === 'lg_p') doLogin();
    else if (e.target.id === 'codeinp') ACTIONS['code-go']();
    else if (e.target.classList && e.target.classList.contains('kp-q')) kpEnter(e.target);
    else if (e.target.id === 'homesearch' && e.target.value.trim().length >= 2) { SR.q = e.target.value; location.hash = '#search'; }
  });
  root.addEventListener('change', async (e) => {
    const el = e.target.closest('[data-chg]');
    if (!el) return;
    const kind = el.dataset.chg;
    if (kind === 'att-src' || kind === 'att-date') {
      if (kind === 'att-src') A.src = el.value; else A.date = el.value || todayISO();
      const box = $('#attlist');
      box.innerHTML = '<div class="card empty">جاري التحميل...</div>';
      await loadMarks();
      drawAtt(box);
    } else if (kind === 'eft-type') {
      const r = E.records.find((x) => String(x.makhdoum_id) === String(el.dataset.id));
      if (r) { r.eftikad_type = el.value; queueEft({ makhdoum_id: r.makhdoum_id, week_start_date: E.week, is_done: true, eftikad_type: el.value }); }
    } else if (kind === 'prep-files') {
      const n = el.files.length;
      $('#p_count').textContent = n ? 'تم اختيار ' + n + ' صورة' : 'لم يتم اختيار صور';
    } else if (kind === 'bd-month') {
      B.month = Number(el.value);
      render();
    } else if (kind === 'rep-month') {
      R.month = el.value || R.month; render();
    } else if (kind === 'rep-stage') {
      R.stage = el.value; render();
    } else if (kind === 'fin-month') {
      F.month = el.value || F.month; render();
    } else if (kind === 'fin-stage') {
      F.stage = el.value; render();
    } else if (kind === 'exam-pick') {
      X.id = el.value; render();
    } else if (kind === 'kat-stage') {
      K.stage = el.value; render();
    } else if (kind === 'kat-src') {
      K.src = el.value; await katLoad($('#katlist'));
    } else if (kind === 'kat-date') {
      K.date = el.value || todayISO(); await katLoad($('#katlist'));
    } else if (kind === 'trip-khteam') {
      T.assign[el.dataset.id] = el.value;
    } else if (kind === 'trip-move') {
      await tripPost('/assign/', { records: [{ makhdoum_id: Number(el.dataset.id), team_id: el.value ? Number(el.value) : null }] }, 'تم النقل');
    } else if (kind === 'bw-src') {
      BW.src = el.value; BW.msg = ''; BW.trip = ''; render();
    } else if (kind === 'bw-trip') {
      BW.trip = el.value; render();
    } else if (kind === 'pd-scope') {
      PD.scope = el.value; render();
    } else if (kind === 'pd-month') {
      PD.month = el.value || PD.month;
    } else if (kind === 'pd-year') {
      PD.year = Number(el.value) || PD.year;
    } else if (kind === 'pd-stage') {
      PD.stage = el.value;
    } else if (kind === 'gift-month') {
      G.month = el.value || G.month; render();
    } else if (kind === 'gift-stage') {
      G.stage = el.value; render();
    } else if (kind === 'gift-min') {
      G.min = Math.max(1, Math.min(6, Number(el.value) || 4)); render();
    } else if (kind === 'prep-stage') {
      P.stageName = el.value; drawPrepList($('#prepbody'));
    } else if (kind === 'prep-khadem') {
      P.khadem = el.value; drawPrepList($('#prepbody'));
    }
  });

  root.addEventListener('input', (e) => {
    if (e.target.id === 'sr_q') { SR.q = e.target.value; clearTimeout(SR.timer); SR.timer = setTimeout(runSearch, 300); }
    else if (e.target.classList && e.target.classList.contains('kp-q')) kpDraw(e.target.closest('.kp'));
  });

  // ======================================================== حالة الاتصال
  function setNet(on) {
    S.online = on;
    const p = $('#netpill');
    if (p) { p.className = 'pill ' + (on ? 'on' : 'off'); p.textContent = on ? 'متصل' : 'بدون نت'; }
    updateSyncBox();
    if (on) syncNow(true);
  }
  window.addEventListener('online', () => setNet(true));
  window.addEventListener('offline', () => setNet(false));
  window.addEventListener('hashchange', render);

  // ======================================================== تشغيل
  if ('serviceWorker' in navigator) { navigator.serviceWorker.register('/app/sw.js').catch(() => {}); }
  render().then(() => {
    if (S.token && navigator.onLine) { syncNow(true); syncPushSubscription(); }
  });
})();
