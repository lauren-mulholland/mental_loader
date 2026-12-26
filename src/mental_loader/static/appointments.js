// Appointment data belongs to the signed-in account, independently of the selected chat.
let appointmentState = null;
let appointmentRequest = 0;
let appointmentBusy = false;
let appointmentConnected = false;
let appointmentNeedsConsent = false;
let showAllFollowUps = false;
let followUpSignature = '';

function clearAppointments() {
  appointmentRequest++;
  appointmentState = null;
  appointmentBusy = appointmentConnected = showAllFollowUps = false;
  appointmentNeedsConsent = false;
  followUpSignature = '';
  $('#appointment-setup').hidden = $('#appointment-manage').hidden = true;
  $('#appointment-follow-ups').hidden = true;
  $('#appointment-sources').close();
  $('#appointment-calendar-options').replaceChildren();
  $('#appointment-source-feedback').textContent = '';
  $('#follow-ups-list').replaceChildren();
  $('#appointment-dialog').close();
  $('#appointment-dialog-title').textContent = '';
  $('#appointment-dialog-content').replaceChildren();
}

function appointmentTime(event) {
  if (event.all_day) return 'All day';
  return new Date(event.starts_at).toLocaleTimeString([], {
    timeZone: me.timezone, hour: 'numeric', minute: '2-digit',
  });
}

function appointmentDetails(event) {
  const body = element('div', '', 'appointment-details');
  body.append(element('p', dateLabel(event.day, {weekday: 'long', day: 'numeric', month: 'long'})
    + ' · ' + appointmentTime(event)));
  if (event.location) body.append(element('p', event.location));
  body.append(element('p', (event.calendar_name || 'Google Calendar') + ' · Only me', 'fine'));
  return body;
}

function showAppointmentDialog(title, body) {
  $('#appointment-dialog-title').textContent = title;
  $('#appointment-dialog-content').replaceChildren(body);
  if (!$('#appointment-dialog').open) $('#appointment-dialog').showModal();
}

function openAppointment(event) {
  const details = appointmentDetails(event);
  details.append(actionButton('Add linked task', () => {
    $('#appointment-dialog').close();
    openPlannerTaskEditor({section: 'care', private: true, eventKind: 'appointment',
      eventId: event.link_id || event.id, eventDay: event.day, due: event.day});
  }));
  showAppointmentDialog(event.title, details);
}

function upcomingAppointments() {
  return appointmentState?.events || [];
}

function selectedAppointmentCalendars() {
  return appointmentState?.calendars || [];
}

function nextAppointments() {
  const today = inHouseholdDay();
  const now = Date.now();
  return upcomingAppointments().filter(event =>
    event.all_day ? event.day >= today : new Date(event.starts_at).getTime() >= now);
}

function appointmentSyncTime(value) {
  return new Date(value).toLocaleString([], {
    timeZone: me.timezone, dateStyle: 'medium', timeStyle: 'short',
  });
}

function renderAppointmentState(data = appointmentState) {
  appointmentState = data;
  const calendars = selectedAppointmentCalendars();
  const selected = calendars.length > 0;
  const setup = $('#appointment-setup');
  setup.hidden = !me?.user_id || selected || (!me.google_available && !appointmentConnected);
  $('#appointment-manage').hidden = !me?.user_id;
  $('#appointment-setup-title').textContent = appointmentConnected
    ? 'Finish Google Calendar setup' : 'See your Google events here';
  $('#appointment-setup-copy').textContent = appointmentConnected
    ? 'Choose which calendars to show here.' : 'Connect Google Calendar to bring events into your Planner.';
  $('#appointment-start').textContent = appointmentConnected
    ? 'Choose calendars' : 'Connect Google Calendar';
  const failed = calendars.filter(calendar => calendar.sync_failed).length;
  $('#calendar-status').textContent = appointmentConnected ? 'Google connected · Read-only' :
    me?.google_available ? 'Google Calendar not connected.' : 'Google Calendar setup is unavailable.';
  $('#settings-private-calendar-status').textContent = (
    !appointmentConnected ? 'Google Calendar connection needed' :
      appointmentNeedsConsent ? 'Reconnect to choose calendars' :
      failed ? failed + (failed === 1 ? ' calendar needs attention' : ' calendars need attention') :
      !selected ? 'Ready to choose calendars' :
      calendars.every(calendar => !calendar.synced_at) ? 'Waiting for first sync' :
      calendars.length + (calendars.length === 1 ? ' calendar syncing' : ' calendars syncing')
  ) + ' · Only you';
  renderBirthdaySourceLinks();
  $('#appointment-open-agenda').hidden = !selected;
  $('#appointment-sync').hidden = $('#appointment-stop').hidden = !selected;
  $('#appointment-choose').hidden = !appointmentConnected || appointmentNeedsConsent;
  $('#appointment-reconnect').hidden = appointmentConnected && !appointmentNeedsConsent;
  $('#appointment-reconnect').textContent = appointmentNeedsConsent
    ? 'Reconnect Google Calendar' : 'Connect Google Calendar';
  $('#appointment-reconnect').disabled = !me?.google_available;
  $('#appointment-choose').textContent = selected ? 'Change calendars' : 'Choose calendars';
  const statuses = $('#appointment-calendar-statuses');
  statuses.hidden = !selected;
  const signature = JSON.stringify(calendars);
  if (statuses.dataset.signature !== signature) {
    statuses.dataset.signature = signature;
    statuses.replaceChildren(...calendars.map(calendar => {
      const item = element('li', '');
      const last = calendar.synced_at ? 'Last synced ' + appointmentSyncTime(calendar.synced_at) : '';
      const state = calendar.sync_failed ? ['Couldn’t sync', last].filter(Boolean).join(' · ')
        : last || 'Waiting for first sync';
      item.append(element('strong', calendar.name), element('span', state, 'fine'));
      return item;
    }));
  }
  renderFollowUps();
  if (me && eventBoard) renderCalendar();
}

function setCalendarSourcePanel(panel) {
  $('#appointment-calendar-form').hidden = panel !== 'picker';
  $('#appointment-stop-confirmation').hidden = panel !== 'stop';
  $('#appointment-source-actions').hidden = panel !== 'summary';
  $('#appointment-source-heading').textContent = panel === 'picker' ? 'Choose Google calendars'
    : panel === 'stop' ? 'Stop calendar sync?' : 'Calendar sources';
  $('#appointment-source-status').textContent = panel === 'picker'
    ? 'Read-only · Only you. Unchecking a calendar removes its events from Planner.'
    : 'Read-only · Only you. Checks for changes about every 30 minutes.';
}

async function chooseAppointmentCalendars() {
  const options = $('#appointment-calendar-options');
  await updateAppointmentSource($('#appointment-choose'), '/api/appointments/calendars', {}, (calendars, data) => {
    if (!$('#appointment-sources').open) return;
    renderAppointmentState(data);
    const selected = new Map(selectedAppointmentCalendars().map(calendar => [calendar.id, calendar]));
    const available = new Set(calendars.map(calendar => calendar.id));
    const missing = [...selected.values()].filter(calendar => !available.has(calendar.id));
    options.replaceChildren(...[...calendars, ...missing].map(calendar => {
      const label = element('label', '', 'sync-person');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.name = 'calendar';
      input.value = calendar.id;
      input.checked = selected.has(calendar.id);
      const missing = !available.has(calendar.id);
      const details = element('span', calendar.name, 'appointment-calendar-name');
      if (missing || calendar.primary) {
        details.append(element('small', missing ? 'Google access unavailable' : 'Primary calendar', 'fine'));
      }
      label.append(input, details);
      return label;
    }));
    setCalendarSourcePanel('picker');
    updateCalendarSave();
    const first = options.querySelector('input:enabled');
    if (first) first.focus();
    $('#appointment-source-feedback').textContent = calendars.length ? '' : 'No readable Google calendars were found.';
  });
}

function updateCalendarSave() {
  $('#appointment-save').disabled = !$('#appointment-calendar-options input:checked:enabled');
}

async function openCalendarSources(choose = false) {
  setCalendarSourcePanel('summary');
  $('#appointment-source-feedback').textContent = '';
  const dialog = $('#appointment-sources');
  if (!dialog.open) dialog.showModal();
  if (choose && appointmentConnected && !appointmentNeedsConsent) await chooseAppointmentCalendars();
}

function reportAppointmentSync(data) {
  const calendars = data.calendars;
  const failed = calendars.filter(calendar => calendar.sync_failed).length;
  const next = nextAppointments();
  const summary = next.length
    ? next.length + (next.length === 1 ? ' upcoming event' : ' upcoming events') +
      ' · First event ' + dateLabel(next[0].day, {day: 'numeric', month: 'short'})
    : 'No upcoming events on the selected calendars.';
  $('#appointment-source-feedback').textContent = failed === calendars.length
    ? 'Couldn’t sync the selected calendars. Try Sync now.'
    : failed ? failed + ' of ' + calendars.length + ' calendars couldn’t sync. ' + summary
    : 'Synced · ' + summary;
}

async function loadAppointments() {
  if (!appointmentConnected || !me?.user_id || !['events', 'planner', 'settings'].includes(currentView) || appointmentBusy) return;
  const version = ++appointmentRequest;
  appointmentBusy = true;
  try {
    const data = await api('/api/appointments');
    if (version !== appointmentRequest) return;
    renderAppointmentState(data);
    if (data.refresh_due) {
      const updated = await api('/api/appointments/refresh', {method: 'POST'});
      if (version === appointmentRequest) renderAppointmentState(updated);
    }
  } catch (error) {
    if (version === appointmentRequest) $('#appointment-source-feedback').textContent = error.message;
  } finally {
    if (version === appointmentRequest) appointmentBusy = false;
  }
}

async function updateAppointmentSource(button, path, options, success, feedback = $('#appointment-source-feedback')) {
  const version = ++appointmentRequest;
  appointmentBusy = true;
  button.disabled = true;
  const readingPicker = path === '/api/appointments/calendars' && !options.method;
  const syncing = path === '/api/appointments/refresh?force=true' || options.method === 'PUT';
  feedback.textContent = readingPicker ? 'Reading your Google calendars…'
    : syncing ? 'Syncing selected calendars…' : '';
  try {
    const results = await Promise.allSettled([
      api(path, options),
      readingPicker ? api('/api/appointments') : Promise.resolve(),
    ]);
    if (version !== appointmentRequest) return;
    const failed = results.find(result => result.status === 'rejected');
    if (failed) throw failed.reason;
    success(...results.map(result => result.value));
  } catch (error) {
    if (version !== appointmentRequest) return;
    feedback.textContent = error.message;
    if (readingPicker && error.status === 409) {
      appointmentNeedsConsent = true;
      renderAppointmentState();
    }
  } finally {
    button.disabled = false;
    if (version === appointmentRequest) appointmentBusy = false;
  }
}

function renderFollowUps() {
  const items = appointmentState?.suggestions || [];
  const panel = $('#appointment-follow-ups');
  panel.hidden = !selectedAppointmentCalendars().length;
  const signature = JSON.stringify([items, showAllFollowUps, appointmentState?.sync_failed]);
  if (signature === followUpSignature) return;
  followUpSignature = signature;
  const count = $('#follow-ups-count');
  count.textContent = items.length;
  count.setAttribute('aria-label', items.length + ' suggestions');
  const list = $('#follow-ups-list');
  list.replaceChildren();
  const more = $('#follow-ups-more');
  more.hidden = items.length < 2;
  more.textContent = showAllFollowUps ? 'Show fewer' : 'Review all';
  more.setAttribute('aria-expanded', String(showAllFollowUps));
  if (!items.length) {
    const message = appointmentState?.sync_failed
      ? 'Follow-ups will appear after the next successful sync.' : 'No suggestions to review.';
    list.append(element('li', message, 'fine'));
    return;
  }
  for (const item of showAllFollowUps ? items : items.slice(0, 1)) {
    const row = element('li', '');
    row.append(actionButton(item.title, () => reviewFollowUp(item), 'follow-up-link'));
    const subtitle = item.kind === 'booking' ? item.source : item.event.title;
    row.append(element('small', subtitle + ' · ' + dateLabel(item.event.day, {
      day: 'numeric', month: 'short',
    }), 'fine'));
    list.append(row);
  }
}

async function saveFollowUp(item, button, feedback, fields) {
  const actor = me;
  button.disabled = true;
  feedback.textContent = '';
  try {
    const result = await api('/api/appointments/suggestions/' + item.id, {
      method: 'POST', body: JSON.stringify(fields),
    });
    if (actor !== me) return;
    // Supersede any cached response that started before the decision was saved.
    appointmentRequest++;
    appointmentBusy = false;
    $('#appointment-dialog').close();
    if (appointmentState) {
      renderAppointmentState({
        ...appointmentState,
        suggestions: appointmentState.suggestions.filter(suggestion => suggestion.id !== item.id),
        reminder_details: result.recheck_month ? {
          ...appointmentState.reminder_details, [result.task_id]: result.recheck_month,
        } : appointmentState.reminder_details,
      });
    }
    $('#follow-ups-heading').focus({preventScroll: true});
    const messages = {
      remind: 'Reminder added.', confirm: 'Booking confirmed. Task completed and reminders stopped.',
      handled: 'Marked as handled.', dismiss: 'Suggestion dismissed.',
    };
    notice(messages[fields.action]);
    await refresh();
  } catch (error) {
    if (actor === me) feedback.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function reviewFollowUp(item) {
  const body = appointmentDetails(item.event);
  const reason = element('p', item.reason);
  const source = element('p', 'Source: ' + item.source + ' · ' + item.event.title, 'fine');
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'status');
  const actions = element('div', '', 'events-actions');
  if (item.kind === 'booking') {
    const confirm = actionButton('Confirm booking match', () => {
      saveFollowUp(item, confirm, feedback, {action: 'confirm'});
    }, '');
    actions.append(confirm);
  } else {
    actions.append(actionButton('Record recheck date', () => editRecheck(item), ''));
    const handled = actionButton('Already handled', () => {
      saveFollowUp(item, handled, feedback, {action: 'handled'});
    });
    actions.append(handled);
  }
  const dismiss = actionButton('Dismiss suggestion', () => {
    saveFollowUp(item, dismiss, feedback, {action: 'dismiss'});
  });
  actions.append(dismiss);
  body.prepend(reason);
  body.append(source, actions, feedback);
  showAppointmentDialog(item.title, body);
}

function editRecheck(item) {
  const form = element('form', '', 'record-form');
  const label = (title, type) => {
    const wrapper = element('label', title);
    const input = document.createElement('input');
    input.required = true;
    input.type = type;
    wrapper.append(input);
    form.append(wrapper);
    return input;
  };
  const month = label('Recheck month recommended by the vet', 'month');
  if (month.type === 'text') {
    month.placeholder = 'YYYY-MM';
    month.pattern = '[0-9]{4}-(0[1-9]|1[0-2])';
  }
  const day = label('Remind me to book on', 'date');
  day.min = inHouseholdDay();
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'status');
  const save = element('button', 'Continue to task');
  save.type = 'submit';
  form.append(element('p', '9 am in your household timezone · Only me', 'fine'), save, feedback);
  form.onsubmit = event => {
    event.preventDefault();
    if (day.value.slice(0, 7) > month.value) {
      feedback.textContent = 'Choose a reminder date in or before the recheck month.';
      return;
    }
    $('#appointment-dialog').close();
    openPlannerTaskEditor({section: 'care', private: true, appointmentSuggestion: item.id,
      recheckMonth: month.value, title: ('Book vet recheck: ' + item.event.title).slice(0, 240),
      eventKind: 'appointment', eventId: item.event.id, eventDay: item.event.day,
      schedule: {first_at: day.value + 'T09:00', repeat: 'once'},
      onSave: () => {
        if (appointmentState) renderAppointmentState({...appointmentState,
          suggestions: appointmentState.suggestions.filter(suggestion => suggestion.id !== item.id)});
        void loadAppointments();
      }});

  };
  showAppointmentDialog('Book a vet recheck', form);
  month.focus();
}

function bindAppointments() {
  $('#appointment-dialog-close').onclick = () => $('#appointment-dialog').close();
  $('#appointment-reconnect').onclick = () => beginGoogleConnection('planner');
  $('#appointment-start').onclick = () => appointmentConnected
    ? openCalendarSources(true) : beginGoogleConnection('planner');
  $('#appointment-manage').onclick = () => openCalendarSources();
  $('#manage-calendar').onclick = async () => {
    plannerTab = 'calendar';
    setView('planner');
    return openCalendarSources(!selectedAppointmentCalendars().length);
  };
  $('#planner-manage-birthdays').onclick = () => {
    $('#appointment-sources').close();
    return openBirthdaySource();
  };
  $('#settings-manage-birthdays').onclick = openBirthdaySource;
  $('#appointment-source-close').onclick = () => $('#appointment-sources').close();
  $('#appointment-choose').onclick = chooseAppointmentCalendars;
  $('#appointment-calendar-options').onchange = updateCalendarSave;
  $('#appointment-cancel').onclick = () => {
    setCalendarSourcePanel('summary');
    $('#appointment-choose').focus();
  };
  $('#appointment-calendar-form').onsubmit = async event => {
    event.preventDefault();
    const calendarIds = [...$('#appointment-calendar-options').querySelectorAll('input:checked:enabled')]
      .map(input => input.value);
    const fields = $('#appointment-calendar-choice');
    fields.disabled = true;
    await updateAppointmentSource(event.submitter, '/api/appointments/calendars', {
      method: 'PUT', body: JSON.stringify({calendar_ids: calendarIds}),
    }, data => {
      renderAppointmentState(data);
      setCalendarSourcePanel('summary');
      reportAppointmentSync(data);
      $('#appointment-open-agenda').focus();
    });
    fields.disabled = false;
    updateCalendarSave();
  };
  $('#appointment-sync').onclick = event => {
    updateAppointmentSource(event.currentTarget, '/api/appointments/refresh?force=true',
      {method: 'POST'}, data => {
        renderAppointmentState(data);
        reportAppointmentSync(data);
      });
  };
  $('#appointment-open-agenda').onclick = () => {
    $('#appointment-sources').close();
    plannerTab = 'calendar';
    setView('planner');
    const first = nextAppointments()[0];
    calendarDay = first?.day || inHouseholdDay();
    calendarMonth = calendarDay.slice(0, 7);
    agenda = true;
    renderCalendar();
    revealSection($('#calendar-view'));
  };
  $('#appointment-stop').onclick = () => {
    setCalendarSourcePanel('stop');
    $('#appointment-source-feedback').textContent = '';
    $('#appointment-keep-sync').focus();
  };
  $('#appointment-keep-sync').onclick = () => {
    setCalendarSourcePanel('summary');
    $('#appointment-stop').focus();
  };
  $('#appointment-confirm-stop').onclick = event => {
    updateAppointmentSource(event.currentTarget, '/api/appointments/calendar', {method: 'DELETE'}, data => {
      renderAppointmentState(data);
      $('#appointment-sources').close();
      $('#appointment-start').focus();
      notice('Google Calendar sync stopped.');
    });
  };
  $('#follow-ups-more').onclick = () => {
    showAllFollowUps = !showAllFollowUps;
    renderFollowUps();
  };
}
