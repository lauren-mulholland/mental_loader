const $ = (selector) => document.querySelector(selector);
let conversation = null;
let me = null;
let birthdayDraft = null;
let poll = null;
let pendingRequest = null;
let refreshing = null;
let refreshAgain = false;
let activeRuns = false;
const ACTIVE_POLL_MS = 2500;
const IDLE_POLL_MS = 30000;
let lastMessageSignature = '';
let noticeTimer;
const drafts = new Map();

function notice(message) {
  $('#notice').textContent = message;
  $('#notice').hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $('#notice').hidden = true; }, 7000);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: 'same-origin',
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(me ? { 'X-Mental-Loader-Household': me.household_id } : {}),
      ...options.headers,
    },
  });
  if (response.headers.get('X-Mental-Loader-Reload') === '1') {
    location.replace('/');
    throw new Error('The active household changed in another tab.');
  }
  if (response.status === 401 && !['/api/login', '/api/login/options', '/api/account/recover'].includes(path)) {
    signedOut();
    throw new Error('Please sign in to your household.');
  }
  if (!response.ok) {
    let message = `Request failed (${response.status}).`;
    try { const data = await response.json(); if (typeof data.detail === 'string') message = data.detail; } catch {}
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function signedOut() {
  clearTimeout(poll);
  poll = null;
  conversation = null;
  pendingRequest = null;
  activeRuns = false;
  refreshAgain = false;
  lastMessageSignature = '';
  $('#message-input').value = '';
  drafts.clear();
  clearEventState();
  clearAppointments();
  clearCare();
  assistantOpen = false;
  me = null;
  $('#new-private-chat').disabled = true;
  clearPlanner();
  clearHouseholdState();
  setView('planner');
  $('#messages').replaceChildren();
  $('#birthdays').replaceChildren();
  resetBirthday();
  $('#workspace').hidden = true;
  $('#participants-panel').hidden = true;
  $('#participants-list').replaceChildren();
  $('#account-panel').hidden = true;
  $('#login-screen').hidden = false;
  $('#password-setup-form').reset();
  $('#rotate-form').reset();
  $('#password-setup').open = false;
  $('#legacy-rotate').open = false;
  setLoginMode(false);
  showAuthPanel('sign-in-panel');
}

function textElement(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function revealSection(target, focus = target) {
  target.scrollIntoView({block: 'start'});
  focus.focus({preventScroll: true});
}

async function loadConversations(preferred) {
  const rows = await api('/api/conversations');
  if (!rows.length) {
    const row = await api('/api/conversations', { method: 'POST' });
    return loadConversations(row.id);
  }
  const next = rows.some((row) => row.id === preferred) ? preferred : rows[0].id;
  if (next !== conversation) {
    invalidatePlanner();
    clearEventState();
    resetBirthday();
    $('#birthdays').replaceChildren();
    if (conversation) drafts.set(conversation, $('#message-input').value);
    $('#message-input').value = drafts.get(next) || '';
    $('#messages').replaceChildren();
    $('#participants-panel').open = false;
    $('#participants-panel').hidden = true;
    $('#participants-list').replaceChildren();
    $('#participant-select').replaceChildren();
  }
  conversation = next;
  $('#conversations').replaceChildren();
  rows.forEach((row, index) => {
    const kind = row.visibility === 'private' ? 'Private chat' : 'Household chat';
    const button = textElement('button', `${kind} ${rows.length - index} · ${new Date(row.created_at).toLocaleDateString()}`);
    button.classList.toggle('active', row.id === conversation);
    button.onclick = () => loadConversations(row.id).then(refresh).catch((error) => notice(error.message));
    $('#conversations').append(button);
  });
  history.replaceState(null, '', `/?conversation=${encodeURIComponent(conversation)}&view=${currentView}`);
  lastMessageSignature = '';
}

async function refresh() {
  clearTimeout(poll);
  poll = null;
  if (!conversation || document.hidden || $('#workspace').hidden) return;
  // Actions and conversation switches during a fetch must get a fresh read afterwards.
  if (refreshing) { refreshAgain = true; return refreshing; }
  refreshing = refreshLoop();
  return refreshing;
}

async function refreshLoop() {
  try {
    do {
      refreshAgain = false;
      await refreshOnce();
    } while (refreshAgain && conversation && !document.hidden && !$('#workspace').hidden);
  } finally {
    refreshing = null;
    if (conversation && !document.hidden && !$('#workspace').hidden) {
      poll = setTimeout(() => refresh().catch((error) => notice(error.message)),
        activeRuns ? ACTIVE_POLL_MS : IDLE_POLL_MS);
    }
  }
}

async function refreshOnce() {
  const selectedConversation = conversation;
  // Wait for both reads even if one fails, so retries cannot overlap a slow sibling.
  const results = await Promise.allSettled([
    api(`/api/conversations/${selectedConversation}/messages`), api('/api/tasks'), api('/api/birthdays'),
    api(`/api/events/${selectedConversation}`), api(`/api/events/${selectedConversation}/previews`),
    api(`/api/events/${selectedConversation}/sync`), api('/api/planner'),
  ]);
  const failure = results.find((result) => result.status === 'rejected');
  if (failure) {
    if (conversation !== selectedConversation || $('#workspace').hidden) return;
    if (failure.reason.status === 404) {
      $('#messages').replaceChildren();
      $('#birthdays').replaceChildren();
      resetBirthday();
      $('#participants-panel').hidden = true;
      await loadConversations();
      refreshAgain = true;
      notice('This chat is no longer available to your account.');
      return;
    }
    throw failure.reason;
  }
  const [data, tasks, birthdays, board, previews, sync, planner] = results.map((result) => result.value);
  if (conversation !== selectedConversation || $('#workspace').hidden) return;
  const isPrivate = data.visibility === 'private';
  readPlanner(planner, tasks, isPrivate);
  renderEventData(board, tasks, birthdays, previews, sync, isPrivate);
  renderPlanner();
  void loadAppointments();
  $('#record-scope').textContent = `${isPrivate ? 'Private chat · only participants' : 'Household chat'} · ${me.timezone}`;
  $('#chat-heading').textContent = isPrivate ? 'Private chat' : 'Household chat';
  $('#chat-visibility').textContent = isPrivate ? 'Only chat participants' : 'Shared with your household';
  $('#chat-guidance').textContent = isPrivate && !data.ai_available
    ? 'Only participants can see this chat and its reminders. Use /remind; AI is unavailable in private chats.'
    : isPrivate ? 'Only participants can see this chat. AI uses this chat’s separate Hermes runtime.'
    : '/remind works in code without credits. Natural chat uses Hermes when enabled.';
  $('#try-ideas').hidden = $('#try-bulk').hidden = !data.ai_available;
  document.querySelectorAll('[data-birthday-assistant]').forEach(button => {
    button.hidden = !data.ai_available;
  });
  $('#participants-panel').hidden = !data.can_manage_participants;
  const signature = JSON.stringify(data.messages);
  if (signature !== lastMessageSignature) {
    lastMessageSignature = signature;
    const messages = $('#messages');
    const wasNearBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 100;
    messages.replaceChildren();
    if (!data.messages.length) {
      const welcome = textElement('div', '', 'welcome');
      welcome.append(textElement('div', '✧', 'welcome-symbol'),
        textElement('h2', 'What’s on your mind?'),
        textElement('p', 'Start small. Save one reminder, close the page, and come back to find it here.'));
      messages.append(welcome);
    }
    data.messages.forEach((message) => {
      const bubble = textElement('div', '', `message ${message.role}`);
      bubble.append(textElement('span', message.role === 'user' ? 'You' : 'Mental Loader', 'message-label'),
        document.createTextNode(message.content));
      messages.append(bubble);
    });
    if (wasNearBottom) messages.scrollTop = messages.scrollHeight;
  }
  activeRuns = data.active_runs.length > 0;
  $('#run-status').textContent = activeRuns ? 'Working… You can close this page and return later.' : '';
}

async function enter() {
  accountState = await api('/api/account/session');
  if (pendingHouseholdInvite && accountState.personal) {
    await showInvitation(pendingHouseholdInvite);
    return;
  }
  if (!accountState.active_household_id) {
    if (accountState.households.length) showHouseholdPicker();
    else showHouseholdPanel('get-started-panel');
    return;
  }
  me = await api('/api/me');
  $('#switch-household').hidden = accountState.households.length < 2;
  $('#household-settings-name').textContent = me.household;
  $('#household-owner-controls').hidden = me.role !== 'owner';
  $('#household-name').textContent = me.household;
  $('#ai-badge').textContent = me.ai_enabled ? 'Hermes enabled · request limit' : 'Hermes off · No model spend';
  $('#push-status').textContent = me.push_configured ? 'Ready to connect this device.' : 'Generate VAPID keys to enable push.';
  $('#login-screen').hidden = true;
  $('#workspace').hidden = false;
  $('#password-setup').hidden = me.password_enabled;
  $('#legacy-rotate').hidden = me.password_enabled;
  $('#credential-result').hidden = true;
  $('#new-credentials').value = '';
  setView(currentView);
  if (me.user_id) await loadConnections();
  $('#new-private-chat').disabled = !me.user_id;
  const calendarOrigin = calendarReturn?.household === me.household_id ? calendarReturn : null;
  const calendarStatus = calendarReturnStatus;
  calendarReturnStatus = null;
  if (calendarStatus) setView(calendarOrigin?.view || 'planner');
  await loadConversations(calendarOrigin?.conversation || new URLSearchParams(location.search).get('conversation'));
  await refresh();
  if (calendarStatus === 'connected' && appointmentConnected) {
    if (currentView === 'events' && calendarOrigin?.conversation === conversation
        && !$('#birthday-sync-toggle').hidden) startBirthdayImport();
    else if (currentView === 'settings') {
      revealSection($('#settings-google-heading'));
    } else if (currentView === 'planner') {
      setView('planner');
      await openCalendarSources(true);
    }
  }
  if (calendarStatus === 'cancelled') notice('Google Calendar connection was cancelled.');
  if (plannerNotification) {
    const notification = plannerNotification;
    plannerNotification = null;
    try {
      const target = await api('/api/planner/notifications/' + encodeURIComponent(notification));
      openPlannerTask(target.id);
    } catch (error) { notice(error.message); }
  }
  if (birthdayNotification) {
    const id = birthdayNotification;
    birthdayNotification = null;
    const birthday = eventBirthdays.find(item => item.id === id && item.gift_status !== 'cancelled');
    if (birthday) await openCalendarOccasion({birthday: id, scope: birthday.conversation_id}, false);
    else notice('This birthday plan is no longer available.');
  }
  $('#send').disabled = false;
}

document.addEventListener('visibilitychange', () => {
  clearTimeout(poll);
  poll = null;
  if (!document.hidden) refresh().catch((error) => notice(error.message));
});

function authFeedback(id, message = '') {
  const target = $(id);
  target.textContent = message;
  target.hidden = !message;
}

function showAuthPanel(id, focus = false) {
  for (const panel of document.querySelectorAll('.login-card > section')) {
    panel.hidden = panel.id !== id;
  }
  if (id !== 'credential-result') $('#new-credentials').value = '';
  authFeedback('#login-feedback');
  authFeedback('#recovery-feedback');
  if (focus) $(`#${id} h1`).focus();
}

function clearHouseholdChoices() {
  $('#household-select').replaceChildren();
  $('#household-select').hidden = true;
  $('#household-select-label').hidden = true;
}

function setPasswordVisibility(visible) {
  $('#login-password').type = visible ? 'text' : 'password';
  $('#show-password').textContent = visible ? 'Hide' : 'Show';
  $('#show-password').setAttribute('aria-pressed', String(visible));
}

function setLoginMode(useCode) {
  $('#password-fields').hidden = useCode;
  $('#login-email').disabled = useCode;
  $('#login-password').disabled = useCode;
  $('#access-code-fields').hidden = !useCode;
  $('#access-code').disabled = !useCode;
  $('#use-access-code').textContent = useCode ? 'Use email and password' : 'Use an access code';
  $('#forgot-password').textContent = useCode ? 'Recover account' : 'Forgot password?';
  $('#login-password').value = '';
  $('#access-code').value = '';
  setPasswordVisibility(false);
  authFeedback('#login-feedback');
  clearHouseholdChoices();
}

$('#show-password').onclick = () => setPasswordVisibility($('#login-password').type === 'password');
$('#use-access-code').onclick = () => {
  setLoginMode($('#access-code-fields').hidden);
  $($('#access-code-fields').hidden ? '#login-email' : '#access-code').focus();
};
$('#forgot-password').onclick = () => {
  const useCode = !$('#access-code-fields').hidden;
  $('#recovery-form').reset();
  $('#recovery-title').textContent = useCode ? 'Recover account' : 'Reset password';
  $('#reset-submit').textContent = useCode ? 'Recover account' : 'Set new password';
  $('#reset-email-field').hidden = useCode;
  $('#reset-password-field').hidden = useCode;
  $('#reset-email').disabled = useCode;
  $('#reset-password').disabled = useCode;
  $('#reset-email').value = useCode ? '' : $('#login-email').value;
  $('#login-password').value = '';
  $('#access-code').value = '';
  clearHouseholdChoices();
  showAuthPanel('recovery-panel', true);
};
$('#cancel-recovery').onclick = () => {
  $('#recovery-form').reset();
  showAuthPanel('sign-in-panel', true);
};
$('#return-to-sign-in').onclick = () => showAuthPanel('sign-in-panel', true);

for (const selector of ['#login-email', '#login-password', '#access-code']) {
  $(selector).addEventListener('input', clearHouseholdChoices);
}

$('#login-form').onsubmit = async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  authFeedback('#login-feedback');
  try {
    const credentials = $('#access-code-fields').hidden
      ? { email: $('#login-email').value.trim(), password: $('#login-password').value }
      : { access_code: $('#access-code').value.trim() };
    const choices = await api('/api/login/options', {
      method: 'POST', body: JSON.stringify(credentials),
    });
    const selected = $('#household-select').value;
    if (!pendingHouseholdInvite && choices.length > 1 && !choices.some((row) => row.id === selected)) {
      const placeholder = textElement('option', 'Choose a household');
      placeholder.value = '';
      $('#household-select').replaceChildren(placeholder);
      for (const row of choices) {
        const option = textElement('option', row.name);
        option.value = row.id;
        $('#household-select').append(option);
      }
      $('#household-select-label').hidden = false;
      $('#household-select').hidden = false;
      $('#household-select').focus();
      return;
    }
    // Stop any previous device delivery, including after an earlier session expired.
    const registration = await navigator.serviceWorker?.getRegistration();
    const subscription = await registration?.pushManager?.getSubscription();
    if (subscription) await subscription.unsubscribe();
    await api('/api/login', { method: 'POST', body: JSON.stringify({
      ...credentials, household_id: (choices.length === 1 || pendingHouseholdInvite)
        ? choices[0]?.id : selected || undefined,
    }) });
    setLoginMode(false);
    await enter();
  } catch (error) { authFeedback('#login-feedback', error.message); }
  finally { button.disabled = false; }
};

$('#message-form').onsubmit = async (event) => {
  event.preventDefault();
  const content = $('#message-input').value.trim();
  if (!content || !conversation) return;
  $('#send').disabled = true;
  const target = conversation;
  // Keep the same identity across a failed network request so retries do not duplicate work.
  if (!pendingRequest || pendingRequest.content !== content || pendingRequest.conversation !== conversation) {
    pendingRequest = { request_id: crypto.randomUUID(), content, conversation };
  }
  try {
    const attempt = pendingRequest;
    await api(`/api/conversations/${target}/messages`, {
      method: 'POST', body: JSON.stringify({ content, request_id: pendingRequest.request_id }),
    });
    if (pendingRequest === attempt) pendingRequest = null;
    drafts.delete(target);
    if (conversation === target && $('#message-input').value.trim() === content) {
      $('#message-input').value = '';
    }
    await refresh();
  } catch (error) { notice(`${error.message} Your draft is still here.`); }
  finally { $('#send').disabled = false; }
};

$('#new-chat').onclick = async () => {
  try {
    const row = await api('/api/conversations', { method: 'POST' });
    setView('assistant');
    await loadConversations(row.id);
    await refresh();
  } catch (error) { notice(error.message); }
};
$('#new-private-chat').onclick = async () => {
  try {
    const row = await api('/api/conversations', {
      method: 'POST', body: JSON.stringify({ visibility: 'private' }),
    });
    setView('assistant');
    await loadConversations(row.id);
    await refresh();
  } catch (error) { notice(error.message); }
};

async function loadParticipants() {
  const selected = conversation;
  const [participants, eligible] = await Promise.all([
    api(`/api/conversations/${selected}/participants`),
    api(`/api/conversations/${selected}/eligible-participants`),
  ]);
  if (conversation !== selected || $('#workspace').hidden) return;
  $('#participants-list').replaceChildren();
  participants.forEach((person) => {
    const item = textElement('li', `${person.name}${person.owner ? ' (creator)' : ''} `);
    if (!person.owner) {
      const remove = textElement('button', 'Remove', 'quiet');
      remove.setAttribute('aria-label', `Remove ${person.name} from chat`);
      remove.onclick = async () => {
        remove.disabled = true;
        try {
          await api(`/api/conversations/${selected}/participants/${person.user_id}`, { method: 'DELETE' });
          await loadParticipants();
        } catch (error) { notice(error.message); remove.disabled = false; }
      };
      item.append(remove);
    }
    $('#participants-list').append(item);
  });
  const choices = eligible.filter((person) => !participants.some((p) => p.user_id === person.user_id));
  $('#participant-select').replaceChildren();
  choices.forEach((person) => {
    const option = textElement('option', person.name);
    option.value = person.user_id;
    $('#participant-select').append(option);
  });
  if (!choices.length) {
    $('#participant-select').append(textElement('option', 'No other members available'));
  }
  $('#participant-select').disabled = !choices.length;
  $('#add-participant').disabled = !choices.length;
}
$('#participants-panel').ontoggle = () => {
  if ($('#participants-panel').open) loadParticipants().catch((error) => notice(error.message));
};
$('#participant-form').onsubmit = async (event) => {
  event.preventDefault();
  const user_id = $('#participant-select').value;
  if (!conversation || !user_id) return;
  $('#add-participant').disabled = true;
  try {
    await api(`/api/conversations/${conversation}/participants`, {
      method: 'POST', body: JSON.stringify({ user_id }),
    });
    await loadParticipants();
  } catch (error) { notice(error.message); $('#add-participant').disabled = false; }
};

async function loadConnections() {
  const data = await api('/api/integrations');
  const connected = data.connected.includes('google-calendar');
  appointmentConnected = connected;
  if (!connected) clearAppointments();
  renderAppointmentState();
  if (currentView === 'settings' && connected) void loadAppointments();
  $('#connect-calendar').disabled = !me.google_available;
  $('#connect-calendar').hidden = connected;
  $('#disconnect-calendar-panel').hidden = !connected;
  if (!connected) $('#disconnect-calendar-panel').open = false;
}

const calendarReturnKey = 'mental-loader-google-calendar-return';
let calendarReturnStatus = new URLSearchParams(location.search).get('google_calendar');

function readCalendarReturn() {
  if (!calendarReturnStatus) return null;
  try {
    const saved = JSON.parse(sessionStorage.getItem(calendarReturnKey) || 'null');
    sessionStorage.removeItem(calendarReturnKey);
    return saved;
  } catch {
    return null;
  }
}

const calendarReturn = readCalendarReturn();

async function beginGoogleConnection(view = 'planner') {
  try {
    const data = await api('/api/integrations/google/connect', { method: 'POST' });
    const url = new URL(data.authorization_url);
    if (url.protocol !== 'https:' || url.hostname !== 'accounts.google.com') throw new Error('Invalid authorization destination.');
    try {
      sessionStorage.setItem(calendarReturnKey, JSON.stringify({view, conversation, household: me.household_id}));
    } catch {
      // Planner is the fallback if this browser blocks session storage.
    }
    location.assign(url.href);
  } catch (error) { notice(error.message); }
}
$('#connect-calendar').onclick = () => beginGoogleConnection('settings');
$('#disconnect-calendar').onclick = async () => {
  try {
    await api('/api/integrations/google', { method: 'DELETE' });
    await loadConnections();
    await refresh();
    revealSection($('#settings-google-heading'));
  } catch (error) { notice(error.message); }
};
function showCredentials(data, email = '') {
  signedOut();
  if (data.access_code) setLoginMode(true);
  if (email) $('#login-email').value = email;
  showAuthPanel('credential-result', true);
  const access = data.access_code ? `Personal code:\n${data.access_code}\n\n` : '';
  $('#new-credentials').value = `${access}Recovery code:\n${data.recovery_code}`;
}
$('#recovery-form').onsubmit = async (event) => {
  event.preventDefault();
  event.submitter.disabled = true;
  authFeedback('#recovery-feedback');
  try {
    const body = { recovery_code: $('#recovery-code').value.trim() };
    if (!$('#reset-email').disabled) {
      body.email = $('#reset-email').value.trim();
      body.password = $('#reset-password').value;
    }
    const data = await api('/api/account/recover', { method: 'POST', body: JSON.stringify(body) });
    $('#recovery-form').reset();
    showCredentials(data, body.email);
  } catch (error) { authFeedback('#recovery-feedback', error.message); }
  finally { event.submitter.disabled = false; }
};
$('#password-setup-form').onsubmit = async (event) => {
  event.preventDefault();
  event.submitter.disabled = true;
  try {
    const email = $('#setup-email').value.trim();
    const data = await api('/api/account/password', { method: 'POST', body: JSON.stringify({
      email,
      password: $('#setup-password').value,
      access_code: $('#setup-code').value.trim(),
    }) });
    showCredentials(data, email);
  } catch (error) { notice(error.message); }
  finally { event.submitter.disabled = false; }
};
$('#rotate-form').onsubmit = async (event) => {
  event.preventDefault();
  event.submitter.disabled = true;
  try {
    const data = await api('/api/account/rotate', {
      method: 'POST', body: JSON.stringify({ access_code: $('#current-code').value.trim() }),
    });
    $('#current-code').value = '';
    showCredentials(data);
  } catch (error) { notice(error.message); }
  finally { event.submitter.disabled = false; }
};
function draftAssistant(text) {
  const input = $('#message-input');
  if (!input.value.trim()) input.value = text;
  else notice('Your draft is still here. Finish it or clear it to use this shortcut.');
  openAssistant($('#message-input'));
}
$('#try-reminder').onclick = () => draftAssistant('/remind 1m ');
$('#try-ideas').onclick = () => draftAssistant('Save a gift idea for ');
$('#try-bulk').onclick = () => draftAssistant('Preview changing the usual gift budget for these people: ');


async function logout() {
  try {
    await api('/api/logout', { method: 'POST' });
    signedOut();
    const registration = await navigator.serviceWorker?.getRegistration();
    const subscription = await registration?.pushManager?.getSubscription();
    if (subscription) await subscription.unsubscribe();
  } catch (error) { notice(error.message); }
}
$('#logout').onclick = logout;

$('#notifications').onclick = async () => {
  try {
    if (!window.isSecureContext) throw new Error('Push needs HTTPS on your phone (localhost works on a laptop).');
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
      throw new Error('Push is unavailable. On iPhone, add this app to the Home Screen and open it there.');
    }
    if (!me.push_configured) throw new Error('Run the local init command and configure VAPID_PUBLIC_KEY first.');
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') throw new Error('Notifications were not allowed. Check your browser settings.');
    const registration = await navigator.serviceWorker.ready;
    const raw = me.vapid_public_key.replace(/-/g, '+').replace(/_/g, '/');
    const key = Uint8Array.from(atob(raw + '='.repeat((4 - raw.length % 4) % 4)), (c) => c.charCodeAt(0));
    const subscription = await registration.pushManager.getSubscription() || await registration.pushManager.subscribe({
      userVisibleOnly: true, applicationServerKey: key,
    });
    await api('/api/push-subscriptions', { method: 'POST', body: JSON.stringify(subscription.toJSON()) });
    $('#push-status').textContent = 'This device is connected. Try a 1-minute reminder, then close the app.';
    notice('Notifications enabled.');
  } catch (error) { notice(error.message); }
};

if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => notice('Service worker unavailable. Chat still works.'));


function resetBirthday() {
  birthdayDraft = null;
  $('#birthday-feedback').textContent = '';
  $('#birthday-form').reset();
  $('#birthday-form').elements.birth_date.required = true;
  $('#birthday-form').elements.occasion_date.disabled = false;
  $('#birthday-form').elements.occasion_date.required = false;
  $('#birthday-occasion-label').hidden = true;
  $('#birthday-form').elements.recipient.readOnly = false;
  $('#birthday-person-label').hidden = false;
  $('#birthday-legacy-fields').hidden = true;
}
function renderBirthdays(rows) {
  const list = $('#birthdays');
  const visible = rows.filter(row => row.conversation_id === conversation);
  const picker = $('#occasion-picker');
  if (!visible.some(row => row.id === focusedBirthday)) {
    const today = me ? inHouseholdDay() : '';
    const upcoming = visible.find(row => row.gift_status !== 'cancelled' && row.occasion_date >= today);
    focusedBirthday = (upcoming || visible[0])?.id || null;
  }
  const signature = JSON.stringify(visible);
  if (list.dataset.signature === signature && list.childNodes.length) return;
  const expanded = new Set([...list.querySelectorAll('details[open]')].map(item => item.id));
  list.dataset.signature = signature;
  list.replaceChildren();
  picker.replaceChildren(...visible.map(row => new Option(
    row.recipient + ' · ' + dateLabel(row.occasion_date, {
      day: 'numeric', month: 'short', ...(!row.calendar_id || row.birth_date ? {year: 'numeric'} : {}),
    }), row.id
  )));
  picker.value = focusedBirthday || '';
  picker.hidden = $('#occasion-picker-label').hidden = visible.length < 2;
  if (!visible.length) list.append(textElement('p', 'Birthdays appear here after syncing. You can also add one manually.', 'empty'));
  visible.forEach((row) => {
    const card = textElement('div', '', 'birthday-card');
    card.id = 'birthday-' + row.id;
    card.hidden = row.id !== focusedBirthday;
    card.append(birthdayPlanControl(row));
    card.querySelector('details').id = 'birthday-plan-' + row.id;
    card.querySelector('details').open = expanded.has('birthday-plan-' + row.id);
    card.append(textElement('strong', row.recipient),
      textElement('p', dateLabel(row.occasion_date, {weekday: 'long', day: 'numeric', month: 'long'}) +
        ' · ' + (row.calendar_id ? 'Google Calendar' : 'Added manually') + ' · ' + row.gift_status),
      textElement('p', row.plan?.custom ? 'Custom plan for this birthday' :
        row.plan ? 'Based on this person’s defaults' : 'Saved birthday plan', 'fine'),
      textElement('p', row.budget === null ? 'Budget not set' : `${row.currency} ${row.budget}`));
    if (row.age_at_occasion !== null && row.age_at_occasion !== undefined) {
      card.append(textElement('p', `Age at celebration: ${row.age_at_occasion}${row.milestone ? ' · Milestone birthday' : ''}`, 'fine'));
    }
    card.append(card.firstChild);
    const edit = textElement('button', 'Edit', 'quiet');
    edit.onclick = () => {
      birthdayDraft = row;
      const form = $('#birthday-form');
      ['recipient', 'birth_date', 'occasion_date', 'preferences', 'budget', 'currency', 'lead_days', 'gift_status'].forEach((key) => { form.elements[key].value = row[key] ?? ''; });
      $('#birthday-occasion-label').hidden = row.calendar_id ? !row.birth_date : Boolean(row.birth_date);
      form.elements.birth_date.required = Boolean(row.birth_date);
      form.elements.occasion_date.disabled = !!row.calendar_id;
      form.elements.recipient.readOnly = Boolean(row.calendar_id || row.person_id);
      $('#birthday-person-label').hidden = true;
      $('#birthday-legacy-fields').hidden = Boolean(row.plan);
      openBirthdayEditor();
    };
    const ideas = actionButton('Gift ideas', () => {
      openGiftIdeas(row.person_id || '');
    });
    const suggestions = actionButton('Ask for suggestions', () => {
      draftAssistant(`Suggest three gifts for birthday ${row.id} using saved ideas and the gift budget.`);
    });
    suggestions.dataset.birthdayAssistant = '';
    card.append(edit, ideas, suggestions);
    $('#birthdays').append(card);
  });
}
$('#birthday-new').onclick = resetBirthday;
$('#birthday-form').onsubmit = async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = event.submitter;
  button.disabled = true;
  $('#birthday-feedback').textContent = 'Saving…';
  if (!birthdayDraft) birthdayDraft = {id: crypto.randomUUID(), conversation_id: conversation, newRecord: true};
  const attempt = birthdayDraft;
  const body = { conversation_id: birthdayDraft.conversation_id };
  ['recipient', 'preferences', 'currency', 'gift_status'].forEach((key) => { body[key] = form.elements[key].value; });
  if (form.elements.birth_date.value) body.birth_date = form.elements.birth_date.value;
  if (form.elements.occasion_date.value) body.occasion_date = form.elements.occasion_date.value;
  body.lead_days = Number(form.elements.lead_days.value);
  body.budget = form.elements.budget.value || null;
  try {
    if (attempt.newRecord) body.person_id = form.elements.person.value || null;
    const endpoint = attempt.newRecord ? '/api/events/birthdays/' : '/api/birthdays/';
    const saved = await api(endpoint + attempt.id, {method: 'PUT', body: JSON.stringify(body)});
    if (birthdayDraft !== attempt) return;
    focusedBirthday = attempt.id;
    focusedHoliday = null;
    calendarDay = saved.occasion_date;
    calendarMonth = calendarDay.slice(0, 7);
    resetBirthday();
    $('#birthday-editor').open = false;
    $('#occasion-panel').hidden = false;
    await refresh();
    notice('Birthday saved.');
  } catch (error) { $('#birthday-feedback').textContent = `${error.message} Your draft is still here.`; }
  finally { button.disabled = false; }
};

const viewCopy = {
  planner: ['', 'Planner', 'Calendar, tasks and reminders'],
  events: ['', 'Events', 'People, occasions and calendar sources'],
  care: ['', 'Care', 'Private · Only you can see these profiles'],
  assistant: ['A little help when you need it', 'Think it through together.', 'Ask for ideas, untangle a plan, or save a reminder.'],
  meals: ['Around your table', 'What sounds good?', 'Meal planning is coming next.'],
  shopping: ['Ready for the week', 'One less forgotten thing.', 'A shared shopping list is coming next.'],
  stock: ['Know what’s on hand', 'A little more prepared.', 'Stock and supplies are coming next.'],
  settings: ['Your household, your way', 'Make yourself at home.', 'Your account, connections and notifications.'],
};
let currentView = 'planner';
let plannerNotification = new URLSearchParams(location.search).get('notification');
let birthdayNotification = new URLSearchParams(location.search).get('birthday');
let assistantOpen = false;
function openAssistant(target = $('#chat-heading')) {
  if (currentView !== 'events') setView('assistant');
  else { assistantOpen = true; setView('events'); }
  revealSection(target);
}
function setView(view, focus = false) {
  if (!viewCopy[view]) view = 'planner';
  currentView = view;
  if (conversation) history.replaceState(null, '', `/?conversation=${encodeURIComponent(conversation)}&view=${view}`);
  const [eyebrow, title, description] = viewCopy[view];
  $('#view-eyebrow').textContent = eyebrow;
  $('#view-eyebrow').hidden = !eyebrow;
  $('#view-title').textContent = title;
  $('#view-description').textContent = description;
  $('#view-description').hidden = !description;
  document.querySelectorAll('[data-view]').forEach((button) => {
    button.classList.toggle('active', button.dataset.view === view);
    if (button.dataset.view === view) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  $('#events-workspace').hidden = view !== 'events';
  $('#events-panel').hidden = view !== 'events';
  $('#view-grid').classList.toggle('events-with-assistant', view === 'events' && assistantOpen);
  $('#assistant-toggle').hidden = view !== 'events';
  $('#ai-badge').hidden = ['events', 'care', 'planner'].includes(view);
  $('#event-add-birthday').hidden = view !== 'events';
  syncCareAddAction();
  $('#care-panel').hidden = view !== 'care';
  $('#assistant-toggle').setAttribute('aria-expanded', String(view === 'events' && assistantOpen));
  $('#planner-workspace').hidden = view !== 'planner';
  $('#assistant-panel').hidden = view !== 'assistant' && !(view === 'events' && assistantOpen);
  $('#notification-panel').hidden = view !== 'settings';
  $('#account-panel').hidden = view !== 'settings' || !me?.user_id;
  $('#setup-panel').hidden = view !== 'settings';
  $('#household-settings').hidden = view !== 'settings' || !me?.user_id;
  if (view === 'settings' && me?.role === 'owner') void loadHouseholdSettings();
  const future = ['meals', 'shopping', 'stock'].includes(view);
  $('#future-panel').hidden = !future;
  $('#view-grid').hidden = future || view === 'care' || view === 'planner';
  $('#category-planner').hidden = !future;
  if (conversation) renderPlanner();
  $('#record-scope').hidden = !['events', 'assistant'].includes(view);
  if (future) {
    $('#future-heading').textContent = title;
    $('#future-description').textContent = {
      meals: 'Favourite meals, dietary needs and cooking time will help shape useful plans. Usual staples will stay separate from confirmed stock.',
      shopping: 'Add and complete items directly, with the assistant helping you work out what you need.',
      stock: 'Record what you have and when you checked it. Remembered staples alone will never count as current stock.',
    }[view];
  }
  if (focus) $('#view-title').focus();
  if (view === 'care' && me) void loadCare();
  if (conversation) void loadAppointments();
}
document.querySelectorAll('[data-view]').forEach((button) => {
  button.onclick = () => {
    if (button.dataset.view === 'assistant' && currentView === 'events') openAssistant();
    else setView(button.dataset.view, true);
  };
});
$('#assistant-toggle').onclick = () => openAssistant();
$('#assistant-close').onclick = () => {
  assistantOpen = false;
  setView('events');
  $('#assistant-toggle').focus();
};
bindPlanner();
bindEvents();
bindAppointments();
bindCare();
bindHouseholds();
resetBirthday();
$('#future-assistant').onclick = () => setView('assistant', true);
setView(new URLSearchParams(location.search).get('view') || (new URLSearchParams(location.search).has('conversation') ? 'assistant' : 'planner'));
enter().catch((error) => { signedOut(); if (!error.message.includes('sign in')) notice(error.message); });
