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
  $('#appointment-source').hidden = $('#appointment-follow-ups').hidden = true;
  $('#appointment-calendar-form').hidden = true;
  $('#appointment-calendar-choice').replaceChildren();
  $('#appointment-source-feedback').textContent = '';
  $('#appointment-source-status').textContent = '';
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
  body.append(element('p', 'Google Calendar · Only me', 'fine'));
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
      eventId: event.id, eventDay: event.day, due: event.day});
  }));
  showAppointmentDialog(event.title, details);
}

function upcomingAppointments() {
  return appointmentState?.events || [];
}

function renderAppointmentState(data = appointmentState) {
  appointmentState = data;
  const calendar = data?.calendar;
  $('#appointment-source').hidden = !me?.user_id;
  $('#appointment-sync').hidden = $('#appointment-stop').hidden = !calendar;
  $('#appointment-choose').hidden = !appointmentConnected;
  $('#appointment-reconnect').hidden = appointmentConnected && !appointmentNeedsConsent;
  $('#appointment-reconnect').textContent = appointmentNeedsConsent
    ? 'Reconnect Google Calendar' : 'Connect Google Calendar';
  $('#appointment-reconnect').disabled = !me?.google_available;
  if (!appointmentConnected) $('#appointment-calendar-form').hidden = true;
  $('#appointment-choose').textContent = calendar ? 'Change calendar' : 'Choose calendar';
  let status = appointmentConnected ? 'Choose the Google calendar you use for appointments.'
    : 'Connect Google Calendar to see your appointments here.';
  if (calendar) {
    status = calendar.name + ' · Read-only · Only me';
    if (data.sync_failed) status += ' · Couldn’t sync. Try again.';
    else if (data.synced_at) {
      status += ' · Last synced ' + new Date(data.synced_at).toLocaleString([], {
        timeZone: me.timezone, dateStyle: 'medium', timeStyle: 'short',
      });
    }
  }
  if ($('#appointment-source-status').textContent !== status) {
    $('#appointment-source-status').textContent = status;
  }
  renderFollowUps();
  if (me && eventBoard) {
    renderCalendar();
  }
}

async function loadAppointments() {
  if (!me?.user_id || !['events', 'planner'].includes(currentView) || appointmentBusy) return;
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
  feedback.textContent = '';
  try {
    const data = await api(path, options);
    if (version !== appointmentRequest) return;
    success(data);
  } catch (error) {
    if (version !== appointmentRequest) return;
    feedback.textContent = error.message;
    if (path.endsWith('/calendars') && error.status === 409) {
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
  panel.hidden = !appointmentState?.calendar;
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
    const subtitle = item.kind === 'booking' ? 'Google Calendar' : item.event.title;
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
  $('#appointment-reconnect').onclick = beginGoogleConnection;
  const form = $('#appointment-calendar-form');
  const choices = $('#appointment-calendar-choice');
  $('#appointment-choose').onclick = event => {
    updateAppointmentSource(event.currentTarget, '/api/appointments/calendars', {}, calendars => {
      choices.replaceChildren(new Option('Choose a calendar', ''));
      for (const calendar of calendars) choices.add(new Option(calendar.name, calendar.id));
      choices.value = appointmentState?.calendar?.id || '';
      form.hidden = false;
      choices.focus();
    });
  };
  form.onsubmit = event => {
    event.preventDefault();
    updateAppointmentSource(event.submitter, '/api/appointments/calendar', {
      method: 'PUT', body: JSON.stringify({calendar_id: choices.value}),
    }, data => {
      renderAppointmentState(data);
      form.hidden = true;
      $('#appointment-choose').focus();
    });
  };
  $('#appointment-sync').onclick = event => {
    updateAppointmentSource(event.currentTarget, '/api/appointments/refresh?force=true',
      {method: 'POST'}, renderAppointmentState);
  };
  $('#appointment-stop').onclick = () => {
    const body = element('div', '', 'appointment-details');
    const feedback = element('p', '', 'fine');
    feedback.setAttribute('role', 'status');
    const confirm = actionButton('Stop sync', () => {
      updateAppointmentSource(confirm, '/api/appointments/calendar', {method: 'DELETE'}, data => {
        renderAppointmentState(data);
        form.hidden = true;
        $('#appointment-dialog').close();
        $('#appointment-choose').focus();
      }, feedback);
    }, '');
    body.append(element('p', 'Imported appointments and suggestions will be removed. Your saved reminders will stay.'), confirm, feedback);
    showAppointmentDialog('Stop appointment sync?', body);
  };
  $('#follow-ups-more').onclick = () => {
    showAllFollowUps = !showAllFollowUps;
    renderFollowUps();
  };
}
