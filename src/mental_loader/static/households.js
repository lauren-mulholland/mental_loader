let accountState = null;
let pendingHouseholdInvite = new URLSearchParams(location.hash.slice(1)).get('invite');
let householdRequest = null;
let sharedInvitationId = null;

function showHouseholdPanel(panel) {
  closeMobileMenus();
  $('#workspace').hidden = true;
  $('#login-screen').hidden = false;
  showAuthPanel(panel, true);
}

function updateSignedOutInvitation() {
  $('#invite-sign-in-note').hidden = !pendingHouseholdInvite;
}

function clearHouseholdState() {
  accountState = null;
  householdRequest = null;
  sharedInvitationId = null;
  $('#household-member-list').replaceChildren();
  $('#household-invite-list').replaceChildren();
  $('#household-picker-options').replaceChildren();
  $('#household-new-invite').hidden = true;
  $('#household-share-url').value = '';
  $('#signup-recovery-code').value = '';
  $('#join-household-form').reset();
  $('#create-household-form').reset();
  $('#signup-form').reset();
  $('#invite-household-form').reset();
  updateSignedOutInvitation();
}

function returnFromHouseholdPanel() {
  pendingHouseholdInvite = null;
  if (location.hash) history.replaceState(null, '', location.pathname + location.search);
  if (accountState?.active_household_id) location.reload();
  else if (accountState?.households.length) showHouseholdPicker();
  else showHouseholdPanel('get-started-panel');
}

function showHouseholdPicker() {
  const list = $('#household-picker-options');
  list.replaceChildren();
  authFeedback('#household-picker-feedback');
  for (const household of accountState.households) {
    const button = textElement('button', household.name, 'secondary');
    button.type = 'button';
    button.onclick = async () => {
      for (const choice of list.children) choice.disabled = true;
      try {
        await api('/api/account/household', {
          method: 'POST', body: JSON.stringify({ household_id: household.id }),
        });
        location.replace(codexSignIn ? '/connect-codex' : '/');
      } catch (error) {
        authFeedback('#household-picker-feedback', error.message);
        for (const choice of list.children) choice.disabled = false;
      }
    };
    list.append(button);
  }
  showHouseholdPanel('household-picker-panel');
}

function invitationToken(url) {
  try {
    const link = new URL(url);
    return link.origin === location.origin
      ? new URLSearchParams(link.hash.slice(1)).get('invite')
      : null;
  } catch {
    return null;
  }
}

async function showInvitation(token) {
  try {
    if (!/^[A-Za-z0-9_-]{43}$/.test(token || '')) throw new Error('Enter a Mental Loader invitation link.');
    pendingHouseholdInvite = token;
    const preview = await api('/api/invitations/preview', {
      method: 'POST', body: JSON.stringify({ token }),
    });
    $('#accept-invite-title').textContent = `Join ${preview.household}?`;
    $('#accept-invite-email').textContent = accountState.email ? `Signed in as ${accountState.email}` : '';
    authFeedback('#accept-invite-feedback');
    showHouseholdPanel('accept-invite-panel');
  } catch (error) {
    if (error.status === 401) return;
    showHouseholdPanel('join-household-panel');
    authFeedback('#join-household-feedback', error.message);
  }
}

async function loadHouseholdSettings() {
  if (!me || me.role !== 'owner') return;
  const householdId = me.household_id;
  try {
    const [members, invitations] = await Promise.all([
      api('/api/members'), api('/api/household/invitations'),
    ]);
    if (me?.household_id !== householdId) return;
    $('#household-member-list').replaceChildren(...members.map((member) => {
      const row = document.createElement('li');
      row.append(textElement('strong', member.name), textElement('span', member.role === 'owner' ? 'Owner' : 'Member'));
      return row;
    }));
    $('#household-invite-list').replaceChildren(...invitations.map((invite) => {
      const row = document.createElement('li');
      const status = invite.status.charAt(0).toUpperCase() + invite.status.slice(1);
      const date = new Date(invite.expires_at).toLocaleDateString();
      row.append(textElement('strong', invite.email), textElement('span',
        invite.status === 'pending' ? `${status} · expires ${date}` : status));
      if (invite.status === 'pending') {
        const revoke = textElement('button', 'Revoke invitation', 'quiet');
        revoke.type = 'button';
        revoke.setAttribute('aria-label', `Revoke invitation for ${invite.email}`);
        revoke.onclick = async () => {
          revoke.disabled = true;
          try {
            await api(`/api/household/invitations/${invite.id}`, { method: 'DELETE' });
            if (sharedInvitationId === invite.id) {
              $('#household-new-invite').hidden = true;
              $('#household-share-url').value = '';
              sharedInvitationId = null;
            }
            $('#household-invite-feedback').textContent = 'Invitation revoked.';
            await loadHouseholdSettings();
          } catch (error) { notice(error.message); }
          finally { revoke.disabled = false; }
        };
        row.append(revoke);
      }
      return row;
    }));
  } catch (error) { notice(error.message); }
}

function bindHouseholds() {
  updateSignedOutInvitation();
  window.addEventListener('hashchange', () => {
    const token = new URLSearchParams(location.hash.slice(1)).get('invite');
    if (!token) return;
    pendingHouseholdInvite = token;
    updateSignedOutInvitation();
    if (accountState?.personal) void showInvitation(token);
  });
  $('#open-signup').onclick = () => {
    authFeedback('#signup-feedback');
    showAuthPanel('signup-panel', true);
  };
  $('#close-signup').onclick = () => {
    $('#signup-form').reset();
    showAuthPanel('sign-in-panel', true);
  };
  $('#show-signup-password').onclick = (event) => {
    const password = $('#signup-password');
    const visible = password.type === 'password';
    password.type = visible ? 'text' : 'password';
    event.currentTarget.textContent = visible ? 'Hide' : 'Show';
    event.currentTarget.setAttribute('aria-pressed', String(visible));
  };
  $('#signup-form').onsubmit = async (event) => {
    event.preventDefault();
    event.submitter.disabled = true;
    authFeedback('#signup-feedback');
    try {
      const data = await api('/api/signup', {
        method: 'POST', body: JSON.stringify({
          name: $('#signup-name').value,
          email: $('#signup-email').value.trim(),
          password: $('#signup-password').value,
        }),
      });
      $('#signup-form').reset();
      $('#signup-recovery-code').value = data.recovery_code;
      showAuthPanel('signup-recovery-panel', true);
    } catch (error) { authFeedback('#signup-feedback', error.message); }
    finally { event.submitter.disabled = false; }
  };
  $('#continue-signup').onclick = async () => {
    $('#signup-recovery-code').value = '';
    try { await enter(); }
    catch (error) { notice(error.message); }
  };

  for (const button of document.querySelectorAll('[data-household-open]')) {
    button.onclick = () => {
      const panel = button.dataset.householdOpen;
      if (panel === 'household-picker-panel') {
        showHouseholdPicker();
        return;
      }
      if (panel === 'create-household-panel' && !$('#new-household-timezone').value) {
        $('#new-household-timezone').value = Intl.DateTimeFormat().resolvedOptions().timeZone;
      }
      authFeedback('#create-household-feedback');
      authFeedback('#join-household-feedback');
      showHouseholdPanel(panel);
    };
  }
  const timezoneOptions = Intl.supportedValuesOf?.('timeZone') || ['Australia/Sydney', 'UTC'];
  $('#household-timezones').replaceChildren(...timezoneOptions.map((zone) => {
    const option = document.createElement('option');
    option.value = zone;
    return option;
  }));
  for (const button of document.querySelectorAll('[data-household-back]')) {
    button.onclick = returnFromHouseholdPanel;
  }
  for (const button of document.querySelectorAll('[data-account-signout]')) {
    button.onclick = logout;
  }

  $('#create-household-form').onsubmit = async (event) => {
    event.preventDefault();
    event.submitter.disabled = true;
    authFeedback('#create-household-feedback');
    const name = $('#new-household-name').value.trim();
    const timezone = $('#new-household-timezone').value.trim();
    if (!householdRequest || householdRequest.name !== name || householdRequest.timezone !== timezone) {
      householdRequest = { name, timezone, request_id: crypto.randomUUID() };
    }
    try {
      await api('/api/households', { method: 'POST', body: JSON.stringify(householdRequest) });
      location.replace('/');
    } catch (error) {
      authFeedback('#create-household-feedback', error.status === 422 ? 'Enter a household name and valid time zone.' : error.message);
    } finally { event.submitter.disabled = false; }
  };

  $('#join-household-form').onsubmit = async (event) => {
    event.preventDefault();
    event.submitter.disabled = true;
    authFeedback('#join-household-feedback');
    try { await showInvitation(invitationToken($('#join-household-url').value.trim())); }
    finally { event.submitter.disabled = false; }
  };
  $('#accept-invite').onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    authFeedback('#accept-invite-feedback');
    try {
      await api('/api/invitations/accept', {
        method: 'POST', body: JSON.stringify({ token: pendingHouseholdInvite }),
      });
      location.replace('/');
    } catch (error) { authFeedback('#accept-invite-feedback', error.message); }
    finally { button.disabled = false; }
  };

  $('#invite-household-form').onsubmit = async (event) => {
    event.preventDefault();
    event.submitter.disabled = true;
    const feedback = $('#household-invite-feedback');
    feedback.textContent = '';
    try {
      const invite = await api('/api/household/invitations', {
        method: 'POST', body: JSON.stringify({ email: $('#invite-household-email').value.trim() }),
      });
      sharedInvitationId = invite.id;
      $('#household-share-url').value = invite.url;
      $('#household-new-invite').hidden = false;
      $('#invite-household-form').reset();
      await loadHouseholdSettings();
    } catch (error) { feedback.textContent = error.message; }
    finally { event.submitter.disabled = false; }
  };
  $('#copy-household-invite').onclick = async () => {
    const input = $('#household-share-url');
    const feedback = $('#household-invite-feedback');
    try {
      await navigator.clipboard.writeText(input.value);
      feedback.textContent = 'Invite link copied.';
    } catch {
      input.select();
      feedback.textContent = 'Copy the selected invitation link.';
    }
  };
}
