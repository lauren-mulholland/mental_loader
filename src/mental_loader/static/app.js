const $ = (selector) => document.querySelector(selector);
let conversation = null;
let me = null;
let birthdayDraft = null;
let birthdayAiAvailable = false;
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
const codexSignIn = location.pathname === '/connect-codex';
$('#codex-sign-in-note').hidden = !codexSignIn;
let codexConsent = null;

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
  closeMobileMenus();
  showMobileConversationScope(false);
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
  showMobileConversationScope(rows.find((row) => row.id === next).visibility === 'private');
  $('#conversations').replaceChildren();
  rows.forEach((row, index) => {
    const kind = row.visibility === 'private' ? 'Private chat' : 'Household chat';
    const button = textElement('button', `${kind} ${rows.length - index} · ${new Date(row.created_at).toLocaleDateString()}`);
    button.classList.toggle('active', row.id === conversation);
    button.setAttribute('aria-pressed', String(row.id === conversation));
    button.onclick = async () => {
      clearConversationError();
      try {
        await loadConversations(row.id);
        if ($('#mobile-conversations').open) {
          $('#mobile-conversations').close();
          // The private-chat trigger disappears when returning to a household chat.
          if (document.activeElement === document.body) $('#mobile-nav [aria-current]')?.focus();
        }
        await refresh();
      } catch (error) { reportConversationError(error); }
    };
    $('#conversations').append(button);
  });
  replaceWorkspaceUrl(currentView);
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
  birthdayAiAvailable = data.ai_available;
  renderEventData(board, tasks, birthdays, previews, sync, isPrivate);
  renderPlanner();
  void refreshCareBoard().catch(() => {});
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
  if (codexSignIn) {
    await showCodexConsent();
    return;
  }
  $('#switch-household').hidden = accountState.households.length < 2;
  $('#household-settings-name').textContent = me.household;
  $('#household-owner-controls').hidden = me.role !== 'owner';
  $('#household-name').textContent = me.household;
  $('#mobile-household').textContent = me.household;
  $('#mobile-switch-household-name').textContent = me.household;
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
  if (!document.hidden) {
    if (currentView === 'settings' && me?.user_id) void loadCodexConnection();
    refresh().catch((error) => notice(error.message));
  }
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

async function showCodexConsent() {
  $('#codex-consent-heading').textContent = 'Review connection request';
  showHouseholdPanel('codex-consent-panel');
  $('#codex-consent-form').hidden = true;
  $('#codex-consent-account').hidden = true;
  $('#codex-consent-exit').hidden = true;
  authFeedback('#codex-consent-feedback');
  try {
    codexConsent = await api('/api/codex/authorization');
    const muse = codexConsent.agent === 'Muse';
    $('#codex-consent-heading').textContent = muse
      ? 'Allow Muse access?' : 'Allow this MCP client access?';
    $('#codex-public-permissions').hidden = muse;
    $('#codex-muse-permissions').hidden = !muse;
    if (muse) {
      const scopes = codexConsent.requested_scopes;
      for (const label of document.querySelectorAll('[data-agent-permission]')) {
        const input = label.querySelector('input');
        const requested = scopes.includes(input.value) || (
          input.value === 'planner' && scopes.includes('planner_manage')
        );
        label.hidden = !requested;
        input.disabled = !requested;
        input.checked = requested && input.value === 'planner';
      }
      $('#codex-planner-description').textContent = scopes.includes('planner_manage')
        ? 'Read and manage calendar events, tasks, and reminders.'
        : 'Read and add calendar events, including private appointments.';
    }
    $('#codex-consent-replacement').textContent = muse
      ? 'Connecting Muse will replace your current MCP connection.'
      : 'Allowing access will replace your current MCP connection.';
    $('#codex-consent-replacement').hidden = !codexConsent.replaces_connection;
    $('#codex-consent-user').textContent = codexConsent.user;
    $('#codex-consent-household').textContent = codexConsent.household;
    $('#codex-consent-account').hidden = false;
    $('#codex-consent-care').checked = false;
    $('#codex-consent-care-option').hidden = !codexConsent.care_available;
    $('#codex-consent-meals').checked = false;
    $('#codex-consent-meals-option').hidden = muse || !codexConsent.meals_available;
    for (const input of document.querySelectorAll('[data-codex-pantry-scope]')) {
      input.checked = false;
      input.disabled = muse || !codexConsent[`${input.dataset.codexPantryScope}_available`];
      input.closest('label').hidden = input.disabled;
    }
    $('#codex-consent-form').hidden = false;
    updateAgentConsent();
  } catch (error) {
    authFeedback('#codex-consent-feedback', error.message);
    $('#codex-consent-exit').hidden = false;
  }
}

function requestedAgentPermissions() {
  return [...document.querySelectorAll('[data-agent-permission] input:enabled')];
}

function updateAgentConsent() {
  const inputs = requestedAgentPermissions();
  $('#codex-select-scopes').textContent = inputs.every(input => input.checked)
    ? 'Clear selection' : 'Select all';
  $('#codex-allow-access').disabled = codexConsent?.agent === 'Muse' && !inputs.some(input => input.checked);
}

$('#codex-muse-permissions').onchange = updateAgentConsent;
$('#codex-select-scopes').onclick = () => {
  const inputs = requestedAgentPermissions();
  const select = !inputs.every(input => input.checked);
  inputs.forEach(input => { input.checked = select; });
  updateAgentConsent();
};

$('#codex-consent-form').onsubmit = async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const allow = event.submitter?.value === 'allow';
  for (const button of form.querySelectorAll('button')) button.disabled = true;
  authFeedback('#codex-consent-feedback');
  try {
    const permissions = {care: allow && $('#codex-consent-care').checked};
    if (allow && $('#codex-consent-meals').checked) permissions.meals = true;
    if (allow && codexConsent.agent !== 'Muse') {
      for (const input of form.querySelectorAll('[data-codex-pantry-scope]:enabled:checked')) {
        permissions[input.dataset.codexPantryScope] = true;
      }
    }
    if (allow && codexConsent.agent === 'Muse') {
      const selected = requestedAgentPermissions().filter(input => input.checked).map(input => input.value);
      permissions.scopes = codexConsent.requested_scopes.filter(scope => (
        selected.includes(scope === 'planner_manage' ? 'planner' : scope)
      ));
    }
    const result = await api('/api/codex/authorization', {
      method: 'POST',
      body: JSON.stringify({
        request_id: codexConsent.request_id, allow, ...permissions,
      }),
    });
    location.replace(result.return_to);
  } catch (error) {
    if (error.status === 409) await showCodexConsent();
    authFeedback('#codex-consent-feedback', error.message);
  } finally {
    for (const button of form.querySelectorAll('button')) button.disabled = false;
    updateAgentConsent();
  }
};

async function loadCodexConnection() {
  const account = me;
  try {
    const data = await api('/api/codex/connection');
    if (account !== me) return;
    $('#codex-server-url').value = data.url;
    $('#codex-settings-setup').hidden = data.connected;
    $('#codex-settings-connected').hidden = !data.connected;
    $('#codex-connection-name').textContent = data.agent ? `${data.agent} connected` : 'Connected';
    $('#codex-disconnect-heading').textContent = data.agent
      ? `Disconnect ${data.agent}?` : 'Disconnect agent?';
    const labels = [];
    if (data.scopes.includes('planner_manage')) labels.push('Planner');
    else if (data.scopes.includes('planner')) labels.push('Planner events');
    for (const scope of ['events', 'care', 'meals', 'assistant', 'settings']) {
      if (data.scopes.includes(scope)) labels.push(scope.charAt(0).toUpperCase() + scope.slice(1));
    }
    if (data.scopes.includes('pantry')) labels.push('Pantry read');
    if (data.scopes.includes('pantry_write')) labels.push('Pantry write');
    $('#codex-connection-access').textContent = labels.length
      ? `Access to ${new Intl.ListFormat('en').format(labels)}.` : '';
  } catch (error) {
    if (account === me) $('#codex-settings-feedback').textContent = error.message;
  }
}

$('#copy-codex-url').onclick = async () => {
  const input = $('#codex-server-url');
  try {
    await navigator.clipboard.writeText(input.value);
    $('#codex-settings-feedback').textContent = 'URL copied.';
  } catch {
    input.focus();
    input.select();
    $('#codex-settings-feedback').textContent = 'URL selected. Copy it from the field.';
  }
};

$('#codex-disconnect').onclick = () => {
  authFeedback('#codex-disconnect-feedback');
  $('#codex-disconnect-dialog').showModal();
};

$('#codex-disconnect-form').onsubmit = async (event) => {
  if (event.submitter?.value !== 'disconnect') return;
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    await api('/api/codex/connection', {method: 'DELETE'});
    $('#codex-disconnect-dialog').close();
    await loadCodexConnection();
    $('#codex-settings-feedback').textContent = 'Agent disconnected.';
    $('#copy-codex-url').focus();
  } catch (error) {
    authFeedback('#codex-disconnect-feedback', error.message);
  } finally {
    button.disabled = false;
  }
};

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

async function createConversation(isPrivate) {
  clearConversationError();
  try {
    const options = { method: 'POST' };
    if (isPrivate) options.body = JSON.stringify({ visibility: 'private' });
    const row = await api('/api/conversations', options);
    setView('assistant');
    await loadConversations(row.id);
    if ($('#mobile-conversations').open) {
      $('#mobile-conversations').close();
      revealSection($('#chat-heading'));
    }
    await refresh();
  } catch (error) { reportConversationError(error); }
}
$('#new-chat').onclick = () => createConversation(false);
$('#new-private-chat').onclick = () => createConversation(true);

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
$('#try-bulk').onclick = () => draftAssistant('Preview changing the birthday settings for these people: ');


async function logout() {
  try {
    await api('/api/logout', { method: 'POST' });
    signedOut();
    const registration = await navigator.serviceWorker?.getRegistration();
    const subscription = await registration?.pushManager?.getSubscription();
    if (subscription) await subscription.unsubscribe();
  } catch (error) { notice(error.message); }
}
$('#logout').onclick = () => {
  closeMobileMenus();
  return logout();
};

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
  $('#birthday-form').elements.recipient.readOnly = false;
}

function renderBirthdays(rows) {
  const list = $('#birthdays');
  const row = rows.find(item => item.id === focusedBirthday && item.conversation_id === conversation);
  const signature = JSON.stringify(row || null);
  if (list.dataset.signature === signature) return;
  list.dataset.signature = signature;
  list.replaceChildren();
  if (!row) {
    list.append(element('p', 'This birthday is no longer available.', 'fine'));
    return;
  }
  const date = dateLabel(row.occasion_date, {weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'});
  const title = /\bbirthday$/i.test(row.recipient) ? row.recipient : row.recipient + '’s birthday';
  const card = element('div', '', 'birthday-card');
  card.append(
    element('h3', title),
    element('p', date + ' · ' + (row.calendar_id ? 'Google Calendar' : 'Added manually'), 'fine'),
  );
  if (row.age_at_occasion != null) {
    card.append(element('p', 'Age at celebration: ' + row.age_at_occasion + (row.milestone ? ' · Milestone birthday' : ''), 'fine'));
  }
  if (row.plan) card.append(element('p', birthdayDefaultSummary(row.plan)));
  const form = element('form', '', 'record-form');
  const notes = element('label', 'Notes for this birthday');
  const textarea = element('textarea');
  textarea.maxLength = 1000;
  textarea.value = row.preferences || '';
  notes.append(textarea);
  const label = element('label', 'Gift progress');
  const progress = element('select');
  for (const [value, text] of Object.entries({
    planning: 'Planning', purchased: 'Purchased', ready: 'Gift ready', cancelled: 'Cancelled',
  })) progress.add(new Option(text, value));
  progress.value = row.gift_status;
  label.append(progress);
  const save = element('button', 'Save progress');
  save.type = 'submit';
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'status');
  form.append(notes, label, save, feedback);
  form.onsubmit = async event => {
    event.preventDefault();
    if (row.conversation_id !== conversation) return;
    save.disabled = true;
    try {
      await api('/api/events/birthdays/' + row.id + '/progress', {
        method: 'PUT', body: scopedBody({preferences: textarea.value, gift_status: progress.value}),
      });
      await refresh();
      notice('Birthday progress saved.');
    } catch (error) { feedback.textContent = error.message; }
    finally { save.disabled = false; }
  };
  card.append(form);
  const actions = element('div', '', 'events-actions');
  if (row.person_id) actions.append(
    actionButton('Change birthday settings', () => openEventsPeople(row.person_id, {birthday: row.id})),
    actionButton('Gift ideas', () => openEventsPeople(row.person_id, {birthday: row.id, ideas: true})),
  );
  const suggestions = actionButton('Ask for suggestions', () => {
    draftAssistant(`Suggest three gifts for birthday ${row.id} using saved ideas and the gift budget.`);
  });
  suggestions.dataset.birthdayAssistant = '';
  suggestions.hidden = !birthdayAiAvailable;
  actions.append(suggestions);
  card.append(actions);
  list.append(card);
}

$('#birthday-form').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = event.submitter;
  button.disabled = true;
  $('#birthday-feedback').textContent = 'Saving…';
  if (!birthdayDraft) birthdayDraft = {id: crypto.randomUUID(), conversation_id: conversation};
  const attempt = birthdayDraft;
  try {
    const saved = await api('/api/events/birthdays/' + attempt.id, {
      method: 'PUT', body: scopedBody({
        recipient: form.elements.recipient.value,
        birth_date: form.elements.birth_date.value,
        person_id: form.elements.person.value || null,
      }),
    });
    if (birthdayDraft !== attempt) return;
    resetBirthday();
    await refresh();
    showBirthdayInPlanner(saved.occasion_date);
    notice('Birthday added.');
  } catch (error) {
    if (birthdayDraft === attempt) $('#birthday-feedback').textContent = error.message;
  } finally { button.disabled = false; }
};

const viewCopy = {
  planner: ['', 'Planner', 'Calendar, tasks and reminders'],
  events: ['', 'Events', ''],
  care: ['', 'Care', 'Private · Only you can see these profiles'],
  assistant: ['A little help when you need it', 'Think it through together.', 'Ask for ideas, untangle a plan, or save a reminder.'],
  meals: ['', 'Meals', 'Meal plans, pantry and preferences'],
  shopping: ['', 'Shopping', 'AnyList handoffs and recent groceries'],
  stock: ['Know what’s on hand', 'A little more prepared.', 'Stock and supplies are coming next.'],
  settings: ['Your household, your way', 'Make yourself at home.', 'Your account, connections and notifications.'],
};
let currentView = 'planner';
let plannerNotification = new URLSearchParams(location.search).get('notification');
let birthdayNotification = new URLSearchParams(location.search).get('birthday');
let assistantOpen = false;
const mobileLayout = window.matchMedia('(max-width: 650px)');
const desktopCategoryButtons = [...document.querySelectorAll('#category-nav [data-view]')];
const mobileSecondaryViews = ['settings', 'meals', 'shopping', 'stock'];

function closeMobileMenus() {
  for (const sheet of document.querySelectorAll('.mobile-sheet[open]')) sheet.close();
}

function showMobileConversationScope(isPrivate) {
  $('#mobile-private-scope').hidden = !isPrivate;
  $('#mobile-household').hidden = isPrivate;
}

function clearConversationError() {
  $('#mobile-conversation-error').hidden = true;
}

function reportConversationError(error) {
  if (!$('#mobile-conversations').open) {
    notice(error.message);
    return;
  }
  const feedback = $('#mobile-conversation-error');
  feedback.textContent = error.message;
  feedback.hidden = false;
}

function syncMobileLayout() {
  if (mobileLayout.matches) {
    const navigation = $('#mobile-nav');
    for (const view of ['planner', 'events', 'care', 'assistant']) {
      navigation.insertBefore($(`#category-nav [data-view="${view}"]`), $('#mobile-more-button'));
    }
    for (const view of mobileSecondaryViews) {
      $('#mobile-secondary-nav').append($(`#category-nav [data-view="${view}"]`));
    }
    $('.mobile-account-actions').append($('#switch-household'), $('#logout'));
    $('.mobile-conversation-actions').append($('#conversations'), $('#new-chat'), $('#new-private-chat'));
  } else {
    const hadOpenSheet = Boolean($('.mobile-sheet[open]'));
    closeMobileMenus();
    $('#category-nav').append(...desktopCategoryButtons);
    $('#household-name').after($('#switch-household'));
    $('.sidebar-bottom').append($('#logout'));
    $('#desktop-chat-actions').append($('#new-chat'));
    $('#desktop-chat-actions').after($('#new-private-chat'), $('#conversations'));
    if (hadOpenSheet) $('#category-nav [aria-current]')?.focus();
  }
}

function openMobileConversations() {
  clearConversationError();
  $('#mobile-conversations').showModal();
}

$('#mobile-more-button').onclick = () => $('#mobile-more').showModal();
$('#mobile-private-scope').onclick = openMobileConversations;
$('#mobile-chat-picker').onclick = openMobileConversations;
for (const sheet of document.querySelectorAll('.mobile-sheet')) {
  sheet.addEventListener('click', (event) => {
    if (event.target !== sheet) return;
    const bounds = sheet.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right ||
        event.clientY < bounds.top || event.clientY > bounds.bottom) sheet.close();
  });
}
mobileLayout.addEventListener('change', syncMobileLayout);
if (mobileLayout.matches) syncMobileLayout();

function openAssistant(target = $('#chat-heading')) {
  if (currentView !== 'events') setView('assistant');
  else { assistantOpen = true; setView('events'); }
  revealSection(target);
}
function replaceWorkspaceUrl(view) {
  const params = new URLSearchParams({view});
  if (conversation) params.set('conversation', conversation);
  if (view === 'meals' && foodDraftLink) params.set('meal_plan', foodDraftLink);
  history.replaceState(null, '', `/?${params}`);
}

function setView(view, focus = false) {
  if (!viewCopy[view]) view = 'planner';
  currentView = view;
  if (conversation) replaceWorkspaceUrl(view);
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
  const more = $('#mobile-more-button');
  if (mobileSecondaryViews.includes(view)) more.setAttribute('aria-current', 'page');
  else more.removeAttribute('aria-current');
  $('#events-workspace').hidden = view !== 'events';
  $('#view-grid').classList.toggle('events-with-assistant', view === 'events' && assistantOpen);
  $('#assistant-toggle').hidden = view !== 'events';
  $('#ai-badge').hidden = ['events', 'care', 'planner', 'meals', 'shopping'].includes(view);
  syncCareAddAction();
  $('#care-panel').hidden = view !== 'care';
  $('#assistant-toggle').setAttribute('aria-expanded', String(view === 'events' && assistantOpen));
  $('#planner-workspace').hidden = view !== 'planner';
  $('#assistant-panel').hidden = view !== 'assistant' && !(view === 'events' && assistantOpen);
  $('#notification-panel').hidden = view !== 'settings';
  $('#account-panel').hidden = view !== 'settings' || !me?.user_id;
  $('#setup-panel').hidden = view !== 'settings';
  $('#household-settings').hidden = view !== 'settings' || !me?.user_id;
  if (view === 'settings' && me?.user_id) void loadCodexConnection();
  if (view === 'settings' && me?.role === 'owner') void loadHouseholdSettings();
  const future = view === 'stock';
  $('#meals-workspace').hidden = view !== 'meals';
  $('#shopping-workspace').hidden = view !== 'shopping';
  $('#future-panel').hidden = !future;
  $('#view-grid').hidden = future || ['care', 'planner', 'meals', 'shopping'].includes(view);
  $('#category-planner').hidden = !future;
  for (const id of ['food-meal-tasks', 'food-shopping-tasks']) $(`#${id}`).setAttribute('aria-expanded', 'false');
  if (conversation) renderPlanner();
  $('#record-scope').hidden = !['events', 'assistant'].includes(view);
  if (future) {
    $('#future-heading').textContent = title;
    $('#future-description').textContent = 'Record what you have and when you checked it. Remembered staples alone will never count as current stock.';
  }
  if (focus) $('#view-title').focus();
  if (view === 'care' && me) void loadCare();
  if (me && ['meals', 'shopping'].includes(view)) void loadFoodView(view);
  if (conversation) void loadAppointments();
}
desktopCategoryButtons.forEach((button) => {
  button.onclick = () => {
    closeMobileMenus();
    if (!mobileLayout.matches && button.dataset.view === 'assistant' && currentView === 'events') openAssistant();
    else {
      if (button.dataset.view === 'events') showEventsHome(false);
      setView(button.dataset.view, true);
    }
  };
});
$('#assistant-toggle').onclick = () => openAssistant();
$('#assistant-close').onclick = () => {
  assistantOpen = false;
  setView('events');
  $('#assistant-toggle').focus();
};
bindPlanner();
bindFood();
bindEvents();
bindAppointments();
bindCare();
bindHouseholds();
resetBirthday();
$('#future-assistant').onclick = () => setView('assistant', true);
setView(new URLSearchParams(location.search).get('view') || (new URLSearchParams(location.search).has('conversation') ? 'assistant' : 'planner'));
enter().catch((error) => { signedOut(); if (!error.message.includes('sign in')) notice(error.message); });
