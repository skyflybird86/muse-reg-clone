/* Muse 注册通道前端 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const base = '/';

  const SLOT_LABEL = { idle: '空闲', email: '填邮箱', processing: '处理中', waiting_otp: '等验证码' };

  // ── 站点配置（后端注入）──────────────────────────────────
  const CFG = {
    handle: 'panguncleTAI',
    requiredTweetId: '',
    postUrl: ''
  };

  // ── 本地状态 ────────────────────────────────────────────
  const LS_TOKEN = 'muse_token_v1';
  const LS_TASK = 'muse_task_v1';

  let token = localStorage.getItem(LS_TOKEN) || '';
  if (!token) {
    token = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));
    localStorage.setItem(LS_TOKEN, token);
  }

  let linkDone = false;
  let followDone = false;
  let followOpenedAt = 0;
  let slotId = 0;
  let expiresAt = 0;
  let wlToken = '';
  let xAuthed = false;
  let queueTimer = null;
  let noticeTimer = null;

  function saveTask() {
    try { localStorage.setItem(LS_TASK, JSON.stringify({ link: linkDone, follow: followDone })); } catch (e) {}
  }
  function loadTask() {
    try {
      const t = JSON.parse(localStorage.getItem(LS_TASK) || 'null');
      if (t) { linkDone = !!t.link; followDone = !!t.follow; }
    } catch (e) {}
  }

  // ── API ─────────────────────────────────────────────────
  async function api(path, opts) {
    let r, txt;
    try {
      r = await fetch(base + path, Object.assign({ cache: 'no-store' }, opts || {}));
    } catch (e) {
      throw new Error('网络异常或请求超时，请稍后重试');
    }
    try {
      txt = await r.text();
    } catch (e) {
      throw new Error('网络异常或请求超时，请稍后重试');
    }
    try {
      return JSON.parse(txt);
    } catch (e) {
      if (r.status >= 500) throw new Error('服务器暂时不可用（' + r.status + '），请稍后重试');
      throw new Error('返回异常（' + r.status + '），请稍后重试');
    }
  }

  const postJSON = (path, body) =>
    api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  // ── 消息 ────────────────────────────────────────────────
  function showMsg(text, kind) {
    const el = $('msgBox');
    if (!text) { el.hidden = true; return; }
    el.hidden = false;
    el.className = 'msg ' + (kind || 'info');
    el.textContent = text;
  }
  function wlShowMsg(text, kind) {
    const el = $('wlMsg');
    if (!text) { el.hidden = true; return; }
    el.hidden = false;
    el.className = 'msg ' + (kind || 'info');
    el.textContent = text;
  }

  // ── 步骤切换 ────────────────────────────────────────────
  function showStep(name) {
    $('stepTask').hidden = name !== 'task';
    $('stepFollow').hidden = name !== 'follow';
    $('stepEmail').hidden = name !== 'email';
    $('stepOtp').hidden = name !== 'otp';
    $('stepResult').hidden = name !== 'result';

    $('stepNow').textContent = name === 'task' ? 1 : (name === 'follow' ? 2 : 3);
    let done = 0;
    if (linkDone) done++;
    if (followDone) done++;
    if (name === 'otp' || name === 'result') done++;
    $('stepDone').textContent = done;

    $('p1').className = 'step' + (linkDone || name !== 'task' ? ' done' : ' on');
    $('p2').className = 'step' + (followDone ? ' done' : (name === 'email' || name === 'otp' || name === 'result' ? ' on' : ''));
    $('p3').className = 'step' + (name === 'otp' || name === 'result' ? ' on' : '');
  }

  // ── 通道状态 ────────────────────────────────────────────
  function renderSlots(state) {
    $('statFree').textContent = state.free;
    $('statTotal').textContent = state.total;
    $('statSuccess').textContent = state.success || 0;
    $('sideFree').textContent = state.free;
    $('sideTotal').textContent = state.total;
    const slots = state.slots || [];
    $('slots').innerHTML = slots.map((s) => {
      const cls = s.status || 'idle';
      return '<div class="slot ' + cls + '"><b>' + s.id + '</b><span>' + (SLOT_LABEL[cls] || cls) + '</span></div>';
    }).join('');
  }

  async function refreshState() {
    try {
      const st = await api('api/state');
      if (st && st.slots) renderSlots(st);
    } catch (e) {}
  }

  // ── 通道占用 ────────────────────────────────────────────
  async function claimSlot() {
    const r = await postJSON('api/slot/claim', { token });
    if (!r.ok) {
      if (r.queued) { showQueued(r); startQueuePoll(); return false; }
      showMsg(r.error || '通道已满，请稍后再试', 'warn');
      return false;
    }
    stopQueuePoll();
    slotId = r.slot;
    expiresAt = Date.now() + (r.expires_in || 120) * 1000;
    if (r.status === 'waiting_otp' && r.email) {
      $('sentTo').textContent = r.email;
      $('email').value = r.email;
      showStep('otp');
    }
    return true;
  }

  function showQueued(r) {
    showMsg(
      '当前通道已满，你正在排队：第 ' + (r.position || 1) + ' 位（空闲 ' + (r.free || 0) + '/' + (r.total || 0) + '），排到会自动发送验证码',
      'info'
    );
    try {
      if (window.Notification && Notification.permission === 'default') Notification.requestPermission();
    } catch (e) {}
  }

  function stopQueuePoll() { if (queueTimer) { clearInterval(queueTimer); queueTimer = null; } }

  function startQueuePoll() {
    if (queueTimer) return;
    queueTimer = setInterval(async () => {
      try {
        const r = await postJSON('api/slot/claim', { token });
        if (r.ok) {
          stopQueuePoll();
          slotId = r.slot;
          expiresAt = Date.now() + (r.expires_in || 120) * 1000;
          await autoSendAfterQueue();
        } else if (r.queued) {
          showQueued(r);
        }
      } catch (e) {}
    }, 2000);
  }

  async function releaseSlot() {
    try { await postJSON('api/cancel', { token }); } catch (e) {}
  }

  function notifyUser(text) {
    try {
      if (window.Notification && Notification.permission === 'granted') new Notification('Muse 注册', { body: text });
    } catch (e) {}
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) {
        const ctx = new AC();
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        o.connect(g); g.connect(ctx.destination);
        o.frequency.value = 880; g.gain.value = 0.18;
        o.start();
        setTimeout(() => { try { o.stop(); ctx.close(); } catch (e) {} }, 350);
      }
    } catch (e) {}
    try {
      const orig = document.title;
      let on = false;
      const t = setInterval(() => { document.title = (on = !on) ? '【验证码已发送】' : orig; }, 800);
      const restore = () => { clearInterval(t); document.title = orig; window.removeEventListener('focus', restore); };
      setTimeout(restore, 15000);
      window.addEventListener('focus', restore);
    } catch (e) {}
  }

  async function autoSendAfterQueue() {
    const email = $('email').value.trim();
    if (!email) {
      showMsg('已排到通道 #' + slotId + '，请填写邮箱后点击「发送验证码」', 'ok');
      return;
    }
    showMsg('已排到通道 #' + slotId + '，正在自动发送验证码…', 'info');
    try {
      const r = await postJSON('api/send', { token, email });
      if (!r.ok) { showMsg(r.error || '发送失败', 'error'); return; }
      $('sentTo').textContent = email;
      $('otp').value = '';
      expiresAt = Date.now() + (r.expires_in || 300) * 1000;
      showStep('otp');
      showMsg('已排到通道并自动发送验证码至 ' + email + '，请查收邮件（含垃圾箱）并尽快填写', 'ok');
      notifyUser('验证码已发送至 ' + email);
      $('otp').focus();
    } catch (e) { showMsg(String(e), 'error'); }
  }

  // ── 步骤 1：帖子链接（服务端校验）───────────────────────
  $('taskBtn').addEventListener('click', async () => {
    const raw = $('taskLink').value.trim();
    if (!raw) { showMsg('请粘贴帖子链接', 'error'); $('taskLink').focus(); return; }
    $('taskBtn').disabled = true;
    try {
      const r = await postJSON('api/task/verify', { token, link: raw });
      if (!r.ok) { showMsg(r.error || '验证失败', 'error'); $('taskLink').focus(); return; }
      linkDone = true;
      saveTask();
      showMsg('', 'info');
      showStep('follow');
    } catch (e) {
      showMsg(String(e), 'error');
    } finally {
      $('taskBtn').disabled = false;
    }
  });

  // ── 步骤 2：关注（与原站一致：点击 + 停留 N 秒）─────────
  $('followXBtn').addEventListener('click', () => {
    followOpenedAt = Date.now();
  });

  $('followDoneBtn').addEventListener('click', async () => {
    if (!followOpenedAt) {
      showMsg('请先点击「去关注 ' + CFG.display + '」，在 X 上关注后再回来', 'warn');
      return;
    }
    const waited = (Date.now() - followOpenedAt) / 1000;
    $('followDoneBtn').disabled = true;
    try {
      const r = await postJSON('api/follow/confirm', { token, waited: Math.round(waited) });
      if (!r.ok) {
        showMsg(r.error || '关注验证未通过', 'warn');
        return;
      }
      followDone = true;
      saveTask();
      showMsg('验证通过，请填写邮箱', 'ok');
      showStep('email');
      claimSlot().then((ok) => { if (ok) showMsg('已分配通道 #' + slotId, 'info'); });
    } catch (e) {
      showMsg(String(e), 'error');
    } finally {
      $('followDoneBtn').disabled = false;
    }
  });

  // ── 步骤 3：发码 ────────────────────────────────────────
  $('sendBtn').addEventListener('click', async () => {
    const email = $('email').value.trim();
    if (!email) { showMsg('请输入邮箱地址', 'error'); return; }
    if (!window.confirm('确认向 ' + email + ' 发送验证码吗？')) return;
    $('sendBtn').disabled = true;
    showMsg('正在发送验证码…', 'info');
    try {
      if (!slotId) {
        const ok = await claimSlot();
        if (!ok) { $('sendBtn').disabled = false; return; }
      }
      const r = await postJSON('api/send', { token, email });
      if (!r.ok) {
        // 上游/本地通道已满 → 进入排队轮询
        if (r.queued) {
          showQueued(r);
          startQueuePoll();
          $('sendBtn').disabled = false;
          return;
        }
        showMsg(r.error || '发送失败', 'error');
        $('sendBtn').disabled = false;
        if (/通道未分配|通道已失效/.test(r.error || '')) {
          slotId = 0; expiresAt = 0;
          const ok2 = await claimSlot();
          if (ok2) showMsg('通道已重新分配 #' + slotId + '，请再次点击发送验证码', 'warn');
        }
        return;
      }
      $('sentTo').textContent = email;
      $('otp').value = '';
      expiresAt = Date.now() + (r.expires_in || 300) * 1000;
      showStep('otp');
      showMsg('验证码已发送，请查看邮箱（含垃圾箱）', 'ok');
      $('otp').focus();
    } catch (e) {
      showMsg(String(e), 'error');
    }
    $('sendBtn').disabled = false;
    refreshState();
  });

  // ── 验码 ────────────────────────────────────────────────
  $('verifyBtn').addEventListener('click', async () => {
    const code = $('otp').value.trim();
    if (!/^\d{6}$/.test(code)) { showMsg('请输入 6 位验证码', 'error'); return; }
    $('verifyBtn').disabled = true;
    showMsg('正在提交验证码并注册激活…', 'info');
    try {
      const r = await postJSON('api/verify', { token, code });
      if (!r.ok) {
        showMsg(r.error || '验证失败', 'error');
        $('verifyBtn').disabled = false;
        if (r.expires_in > 0) expiresAt = Date.now() + r.expires_in * 1000;
        if (/通道已失效|重新发送验证码/.test(r.error || '')) {
          slotId = 0; expiresAt = 0;
          showStep('email');
          const ok2 = await claimSlot();
          if (ok2) showMsg('通道已重新分配 #' + slotId + '，请重新发送验证码', 'warn');
        }
        refreshState();
        return;
      }
      showResult(r);
    } catch (e) {
      showMsg(String(e), 'error');
    }
    $('verifyBtn').disabled = false;
    refreshState();
  });

  function showResult(r) {
    slotId = 0; expiresAt = 0;
    const st = r.status || '';
    const label =
      st === 'success' ? '注册并激活成功' :
      st === 'waitlist' ? '进入等候名单' :
      st === 'card' ? '需要绑卡/验证' :
      st === 'incomplete' ? '未完成激活' : '失败';
    $('resultTitle').textContent = label;

    if (st === 'waitlist') {
      $('resultMsg').innerHTML =
        '已注册并进入 Muse 等候名单。<br>请先在手机 App 登录这个账号，然后到本页下方「等候区激活」用同一个邮箱完成激活。';
      if (r.email) $('wlEmail').value = r.email;
    } else {
      $('resultMsg').textContent = r.message || '';
    }

    let rows = '';
    if (r.email) rows += row('账号', r.email);
    if (r.account_id) rows += row('ID', r.account_id);
    if (r.invite_result && r.invite_result.code) rows += row('自己的邀请码', r.invite_result.code);
    $('resultRows').innerHTML = rows;

    $('shareBtn').hidden = st !== 'success';
    showStep('result');
    showMsg(
      st === 'success' ? '注册并激活成功' :
      st === 'waitlist' ? '已进入等候名单：请先在 App 登录，再到下方「等候区激活」激活' :
      (r.message || ''),
      st === 'success' ? 'ok' : (st === 'waitlist' || st === 'card' ? 'warn' : 'error')
    );
  }
  function row(k, v) {
    return '<div class="result-row"><span>' + k + '</span><code>' + esc(v) + '</code></div>';
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  // ── 重发 / 返回 ─────────────────────────────────────────
  $('resendBtn').addEventListener('click', async () => {
    const email = $('email').value.trim();
    if (!email) { showStep('email'); return; }
    if (!window.confirm('确认重新发送验证码到 ' + email + ' 吗？')) return;
    $('resendBtn').disabled = true;
    showMsg('正在重新发送验证码…', 'info');
    try {
      await releaseSlot();
      slotId = 0; expiresAt = 0;
      const ok = await claimSlot();
      if (!ok) { $('resendBtn').disabled = false; return; }
      const r = await postJSON('api/send', { token, email });
      if (!r.ok) { showMsg(r.error || '发送失败', 'error'); $('resendBtn').disabled = false; return; }
      $('sentTo').textContent = email;
      $('otp').value = '';
      expiresAt = Date.now() + (r.expires_in || 300) * 1000;
      showMsg('验证码已重新发送至 ' + email, 'ok');
    } catch (e) { showMsg(String(e), 'error'); }
    $('resendBtn').disabled = false;
    refreshState();
  });

  $('otpBackBtn').addEventListener('click', async () => {
    showMsg('', 'info');
    await releaseSlot();
    slotId = 0; expiresAt = 0;
    showStep('email');
    const ok = await claimSlot();
    if (ok) showMsg('已分配通道 #' + slotId, 'info');
    refreshState();
  });

  // ── 分享 ────────────────────────────────────────────────
  const SHARE_TEXTS = window.__SHARE_TEXTS__ || [];
  let lastShareIdx = -1;
  try { lastShareIdx = parseInt(localStorage.getItem('muse_share_idx_v1') || '-1', 10); } catch (e) {}
  function pickShareText() {
    const n = SHARE_TEXTS.length;
    if (!n) return 'muse 全自动注册成功！';
    let idx = Math.floor(Math.random() * n);
    if (n > 1 && idx === lastShareIdx) {
      idx = (idx + 1 + Math.floor(Math.random() * (n - 1))) % n;
    }
    lastShareIdx = idx;
    try { localStorage.setItem('muse_share_idx_v1', String(idx)); } catch (e) {}
    return SHARE_TEXTS[idx];
  }

  $('shareBtn').addEventListener('click', () => {
    const url = CFG.postUrl || ('https://x.com/' + CFG.handle);
    const full = 'https://x.com/intent/post?text=' + encodeURIComponent(pickShareText()) +
      '&url=' + encodeURIComponent(url);
    window.open(full, '_blank', 'noopener,noreferrer');
  });

  $('againBtn').addEventListener('click', async () => {
    $('email').value = '';
    $('otp').value = '';
    showMsg('', 'info');
    showStep('email');
    const ok = await claimSlot();
    if (ok) showMsg('已分配通道 #' + slotId, 'info');
    refreshState();
  });

  // ── 等候区激活 ──────────────────────────────────────────
  $('wlLinkBtn').addEventListener('click', async () => {
    const raw = $('wlTaskLink').value.trim();
    if (!raw) { wlShowMsg('请粘贴帖子链接', 'error'); $('wlTaskLink').focus(); return; }
    const r = await postJSON('api/task/verify', { token: 'wl_' + token, link: raw });
    if (!r.ok) { wlShowMsg(r.error || '验证失败', 'error'); $('wlTaskLink').focus(); return; }
    wlShowMsg('', 'info');
    $('wlStep1').hidden = true;
    $('wlStep2').hidden = false;
    $('wlStepNow').textContent = 2;
    $('wlStepDone').textContent = 1;
    $('wlp1').className = 'step done';
    $('wlp2').className = 'step on';
    $('wlEmail').focus();
  });

  $('wlSendBtn').addEventListener('click', async () => {
    const email = $('wlEmail').value.trim();
    if (!/^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/.test(email)) {
      wlShowMsg('请输入正确的邮箱地址', 'error'); $('wlEmail').focus(); return;
    }
    if (!window.confirm('确认向 ' + email + ' 发送等候区激活验证码吗？')) return;
    $('wlSendBtn').disabled = true;
    wlShowMsg('正在发送验证码，请稍候…', 'info');
    try {
      const r = await postJSON('api/waitlist/send', { email });
      if (!r.ok) { wlShowMsg(r.error || '发送失败', 'error'); $('wlSendBtn').disabled = false; return; }
      wlToken = r.token || '';
      $('wlOtpBox').hidden = false;
      $('wlOtp').value = '';
      $('wlOtp').focus();
      wlShowMsg('验证码已发送，请查收最新一封邮件', 'ok');
    } catch (e) {
      wlShowMsg(String(e), 'error');
    }
    $('wlSendBtn').disabled = false;
  });

  $('wlVerifyBtn').addEventListener('click', async () => {
    const code = $('wlOtp').value.trim();
    if (!/^\d{6}$/.test(code)) { wlShowMsg('请输入 6 位数字验证码', 'error'); return; }
    if (!wlToken) { wlShowMsg('请先发送验证码', 'error'); return; }
    $('wlVerifyBtn').disabled = true;
    wlShowMsg('正在激活等候区账号，请稍候…', 'info');
    try {
      const r = await postJSON('api/waitlist/verify', { token: wlToken, code });
      if (!r.ok) { wlShowMsg(r.error || '激活失败', 'error'); $('wlVerifyBtn').disabled = false; return; }
      wlToken = '';
      $('wlOtpBox').hidden = true;
      $('wlResultBox').hidden = false;
      $('wlResultBox').textContent = '激活成功！自有邀请码：' + (r.own_code || '—');
      $('wlStepDone').textContent = 2;
      $('wlp2').className = 'step done';
      wlShowMsg('等候区激活成功', 'ok');
    } catch (e) {
      wlShowMsg(String(e), 'error');
    }
    $('wlVerifyBtn').disabled = false;
  });

  // ── 邀请码回传 ──────────────────────────────────────────
  $('inviteSubmit').addEventListener('click', async () => {
    const el = $('inviteMsg');
    const code = $('inviteInput').value.trim().toUpperCase();
    if (!code) {
      el.hidden = false; el.className = 'msg error'; el.textContent = '请填写邀请码';
      return;
    }
    try {
      const r = await postJSON('api/invite/submit', { code });
      el.hidden = false;
      el.className = 'msg ' + (r.ok ? 'ok' : 'error');
      el.textContent = r.ok ? '已收到，感谢回传！' : (r.error || '提交失败');
      if (r.ok) $('inviteInput').value = '';
    } catch (e) {
      el.hidden = false; el.className = 'msg error'; el.textContent = String(e);
    }
  });

  // ── 公告 ────────────────────────────────────────────────
  async function loadNotice() {
    try {
      const n = await api('api/notice');
      if (!n || !n.ok) return;
      const bar = $('noticeBar'), tx = $('noticeText'), lk = $('noticeLink');
      if (!n.text) { bar.hidden = true; }
      else {
        tx.textContent = n.text;
        if (n.link) { lk.href = n.link; lk.textContent = n.link_text || n.link; lk.hidden = false; }
        else { lk.hidden = true; }
        bar.hidden = false;
      }
      const row = $('adRow'), aL = $('adLeft'), aR = $('adRight');
      let any = false;
      if (n.ad_left_text) {
        aL.textContent = n.ad_left_text;
        aL.href = n.ad_left_link || '#';
        aL.hidden = false;
        any = true;
      } else { aL.hidden = true; aL.textContent = ''; }
      if (n.ad_right_text) {
        aR.textContent = n.ad_right_text;
        aR.href = n.ad_right_link || '#';
        aR.hidden = false;
        any = true;
      } else { aR.hidden = true; aR.textContent = ''; }
      row.hidden = !any;
    } catch (e) {}
  }

  // ── 倒计时 ──────────────────────────────────────────────
  setInterval(() => {
    if (expiresAt > 0) {
      const left = Math.max(0, Math.round((expiresAt - Date.now()) / 1000));
      $('timer').textContent = left + ' 秒';
      if (left === 0) { expiresAt = 0; slotId = 0; }
    } else {
      $('timer').textContent = '0 秒';
    }
  }, 1000);

  setInterval(refreshState, 2000);
  loadNotice();
  noticeTimer = setInterval(loadNotice, 15000);

  window.addEventListener('beforeunload', () => {
    try { navigator.sendBeacon('/api/cancel', new Blob([JSON.stringify({ token })], { type: 'application/json' })); } catch (e) {}
  });

  // ── 初始化 ──────────────────────────────────────────────
  async function loadConfig() {
    try {
      const c = await api('api/config');
      if (!c || !c.ok) return;
      CFG.handle = c.handle || CFG.handle;
      CFG.display = c.x_display || ('@' + CFG.handle);
      CFG.requiredTweetId = c.required_tweet_id || '';
      CFG.postUrl = c.post_url || CFG.postUrl;

      // 把账号写进页面各处，避免前后端不一致
      const setTxt = (id, v) => { const el = $(id); if (el) el.textContent = v; };
      setTxt('siteName', c.site_name || 'Muse 注册');
      setTxt('xHandleInline', CFG.display);
      setTxt('xHandleTop', CFG.display);
      setTxt('xHandleFollow', CFG.display);
      setTxt('followTitle', '关注 ' + CFG.display);
      setTxt('footX', '关注 ' + CFG.display);
      $('xFollowTop').href = 'https://x.com/' + CFG.handle;
      $('followXBtn').href = 'https://x.com/' + CFG.handle;
      $('followTaskBtn').href = CFG.postUrl || ('https://x.com/' + CFG.handle);

      if (Array.isArray(c.share_texts) && c.share_texts.length) {
        SHARE_TEXTS.length = 0;
        Array.prototype.push.apply(SHARE_TEXTS, c.share_texts);
      }
    } catch (e) {}
  }

  async function init() {
    await loadConfig();
    loadTask();
    await refreshState();
    if (!linkDone) { showStep('task'); return; }
    if (!followDone) { showStep('follow'); return; }
    showStep('email');
    const ok = await claimSlot();
    if (ok && $('stepOtp').hidden) showMsg('已分配通道 #' + slotId, 'info');
  }
  init();

  // 暴露给外部（注入配置）
  window.__museCfg = CFG;
})();
