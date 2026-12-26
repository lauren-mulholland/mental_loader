// Direct events controls share the browser session and operation results with chat.
const eventActions = {
  gift: 'Gift', call: 'Call or message', card: 'Birthday card', meal: 'Plan a meal',
  flowers: 'Flowers', experience: 'An experience', delivery: 'Post or deliver', cake: 'Cake or treats',
};
const calendarMarkers = {event: '●', due: '◇', reminder: '◈'};
const calendarLabels = {event: 'Event', due: 'Task due', reminder: 'Task reminder'};
let eventBoard = null;
let eventTasks = [];
let eventBirthdays = [];
let calendarMonth = null;
let calendarDay = null;
let focusedBirthday = null;
let calendarSignature = '';
let agenda = false;
let peopleDraft = null;
let plannerOccasionReturn = null;
let headsUpBirthday = null;
const previewRequests = new Map();
const dismissedPreviews = new Set();

function scopedBody(fields = {}) {
  return JSON.stringify({conversation_id: conversation, ...fields});
}

function element(tag, content, className) {
  return textElement(tag, content, className);
}

function actionButton(label, callback, className = 'quiet') {
  const button = element('button', label, className);
  button.type = 'button';
  button.onclick = callback;
  return button;
}

function inHouseholdDay(timestamp = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: me?.timezone || 'UTC', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date(timestamp));
  const values = Object.fromEntries(parts.map(part => [part.type, part.value]));
  return [values.year, values.month, values.day].join('-');
}

function dateLabel(day, options) {
  return new Date(day + 'T12:00:00Z').toLocaleDateString([], {...options, timeZone: 'UTC'});
}

function calendarEntries() {
  const birthdays = eventBirthdays.filter(row =>
    row.gift_status !== 'cancelled'
  ).map(row => ({
    day: row.occasion_date,
    title: /\bbirthday$/i.test(row.recipient) ? row.recipient : row.recipient + '’s birthday',
    birthday: row.id,
    scope: row.conversation_id,
    source: row.calendar_id ? 'Google Calendar' : 'Added manually',
  }));
  const holidays = plannerCalendarHolidays().map(row => ({
    day: row.date, title: row.title, holiday: row.id, scope: row.conversation_id,
    source: 'Australian observance',
  }));
  const appointments = upcomingAppointments().map(appointment => ({
    day: appointment.day,
    title: appointment.title,
    appointment,
    source: appointmentTime(appointment) + ' · ' + (appointment.calendar_name || 'Google Calendar') + ' · Only me',
  }));
  const tasks = allPlannerTasks().filter(task => task.status === 'open').flatMap(task => {
    const entry = {title: task.title, plannerTask: task};
    if (task.due_on) {
      return [{...entry, day: task.due_on, kind: 'due', source: calendarLabels.due}];
    }
    const next = plannerAlerts([task])[0]?.reminder.next_at;
    if (!next) return [];
    const time = new Date(next).toLocaleTimeString([], {
      timeZone: me.timezone, hour: 'numeric', minute: '2-digit',
    });
    return [{...entry, day: inHouseholdDay(next), kind: 'reminder', source: 'Next reminder at ' + time}];
  });
  const manual = plannerCalendarEvents().map(event => ({
    day: event.day, title: event.title, manualEvent: event,
    source: [event.time?.slice(0, 5) || 'All day', plannerVisibility(event)].join(' · '),
  }));
  return [...birthdays, ...holidays, ...appointments, ...manual, ...tasks]
    .sort((a, b) => a.day.localeCompare(b.day));
}

function completeEventTask(button, taskId) {
  button.disabled = true;
  return api('/api/tasks/' + taskId + '/complete', {method: 'POST'})
    .then(refresh)
    .catch(error => notice(error.message))
    .finally(() => { button.disabled = false; });
}

function focusBirthday(id, reveal = false) {
  const card = document.getElementById('birthday-' + id);
  if (!card) return;
  focusedBirthday = id;
  focusedHoliday = null;
  $('#occasion-panel').hidden = false;
  renderSelectedHoliday();
  $('#occasion-picker').value = id;
  for (const item of $('#birthdays').querySelectorAll('.birthday-card')) {
    item.hidden = item !== card;
  }
  renderOccasionSteps();
  if (reveal) {
    if (currentView !== 'events') setView('events');
    revealSection($('#occasion-heading'));
  }
}

async function openCalendarOccasion(item, fromPlanner = true) {
  const origin = fromPlanner ? {
    month: calendarMonth, day: calendarDay, agenda, tab: plannerTab, list: plannerList,
    conversation, scroll: window.scrollY, item: item.holiday || item.birthday, task: item.task,
  } : null;
  try {
    if (item.scope && item.scope !== conversation) {
      await loadConversations(item.scope);
      await refresh();
      if (conversation !== item.scope) { notice('This occasion is no longer available.'); return; }
    }
    plannerOccasionReturn = origin;
    if (item.holiday) focusHoliday(item.holiday, true);
    else if (document.getElementById('birthday-' + item.birthday)) focusBirthday(item.birthday, true);
    else notice('This birthday plan is no longer available.');
    renderOccasionNavigation();
  } catch (error) { notice(error.message); }
}

function renderOccasionNavigation() {
  $('#occasion-back-planner').hidden = !plannerOccasionReturn;
  $('#occasion-back-people').hidden = Boolean(plannerOccasionReturn || focusedHoliday);
}

function showCalendarEntries(list, entries, showSource = true) {
  list.replaceChildren();
  if (!entries.length) {
    list.append(element('p', showSource ? 'Nothing scheduled on this date.' : 'No open steps.', 'fine'));
  }
  for (const item of entries) {
    const row = element('div', '', 'calendar-entry');
    if (item.task) {
      const done = actionButton('✓', () => completeEventTask(done, item.task));
      done.setAttribute('aria-label', 'Complete ' + item.title);
      row.append(done);
    }
    if (showSource) row.append(calendarSymbol(item.kind || 'event'));
    const text = element('div', '', 'calendar-entry-copy');
    if (item.plannerTask) {
      const link = actionButton(item.title, () => openPlannerTask(item.plannerTask.id), 'calendar-entry-link');
      link.dataset.plannerTask = item.plannerTask.id;
      text.append(link);
    } else if (item.manualEvent) {
      text.append(actionButton(item.title, () => openPlannerEvent(item.manualEvent), 'calendar-entry-link'));
    } else if (item.appointment) {
      text.append(actionButton(item.title, () => openAppointment(item.appointment), 'calendar-entry-link'));
    } else if (showSource && (item.holiday || item.birthday)) {
      const link = actionButton(item.title, () => openCalendarOccasion(item), 'calendar-entry-link');
      link.dataset.occasion = item.holiday || item.birthday;
      text.append(link);
    } else text.append(element('span', item.title));
    if (showSource) text.append(element('small', item.source, 'fine'));
    else if (item.day) text.append(element('small', dateLabel(item.day, {day: 'numeric', month: 'short'}), 'fine'));
    row.append(text);
    list.append(row);
  }
}

function renderOccasionSteps() {
  const host = $('#occasion-steps');
  const legacy = eventTasks.filter(task => task.status === 'open' && task.conversation_id === conversation).map(task => ({
    task: task.id, title: task.title, day: inHouseholdDay(task.due_at),
    birthday: task.birthday_id, holiday: task.holiday_occurrence,
  }));
  const tasks = allPlannerTasks().filter(task => !task.legacy && task.status === 'open' &&
    task.conversation_id === conversation).map(task => ({
    plannerTask: task, title: task.title, day: task.due_on,
    birthday: task.event_kind === 'birthday' ? task.event_id : null,
    holiday: task.event_kind === 'holiday' ? task.event_id : null,
  }));
  const items = [...tasks, ...legacy]
    .filter(item => focusedHoliday ? item.holiday === focusedHoliday : focusedBirthday && item.birthday === focusedBirthday);
  const signature = JSON.stringify([focusedBirthday, focusedHoliday, items]);
  if (host.dataset.signature === signature) return;
  host.dataset.signature = signature;
  host.replaceChildren();
  if (!focusedBirthday && !focusedHoliday) return;
  host.append(element('h3', 'Steps from this plan'));
  const steps = element('div', '');
  showCalendarEntries(steps, items, false);
  host.append(steps);
  const holiday = eventBoard?.holidays?.occurrences.find(item => item.id === focusedHoliday);
  const birthday = eventBirthdays.find(item => item.id === focusedBirthday);
  if (holiday || birthday) host.append(actionButton('Add linked task', () => openPlannerTaskEditor({
    section: 'events', eventKind: holiday ? 'holiday' : 'birthday',
    eventId: holiday?.id || birthday.id, person: holiday ? null : birthday.person_id,
    eventDay: holiday?.date || birthday.occasion_date,
  })));
}

function calendarSymbol(type) {
  const marker = element('span', calendarMarkers[type], 'planner-symbol');
  marker.setAttribute('aria-hidden', 'true');
  return marker;
}

function renderCalendar() {
  if (!me) return;
  calendarMonth ||= inHouseholdDay().slice(0, 7);
  const firstDay = calendarMonth + '-01';
  const today = inHouseholdDay();
  const activeDay = calendarDay || (today.startsWith(calendarMonth) ? today : firstDay);
  const first = new Date(firstDay + 'T12:00:00Z');
  const grid = $('#calendar-grid');
  const selected = $('#calendar-day');
  const entries = calendarEntries();
  const signature = JSON.stringify([calendarMonth, activeDay, today, agenda, entries]);
  if (signature === calendarSignature) return;
  calendarSignature = signature;
  $('#calendar-month').textContent = dateLabel(firstDay, {month: 'long', year: 'numeric'});
  $('#calendar-view').setAttribute('aria-pressed', String(agenda));
  $('#calendar-month-view').setAttribute('aria-pressed', String(!agenda));
  grid.hidden = agenda;
  grid.replaceChildren();
  if (agenda) {
    const monthEntries = entries.filter(item => item.day.startsWith(calendarMonth));
    selected.replaceChildren();
    if (!monthEntries.length) selected.append(element('p', 'Nothing planned this month.', 'fine'));
    for (const day of new Set(monthEntries.map(item => item.day))) {
      const group = element('div', '', 'agenda-group');
      showCalendarEntries(group, monthEntries.filter(item => item.day === day));
      group.prepend(element('strong', dateLabel(day, {weekday: 'short', day: 'numeric', month: 'short'})));
      selected.append(group);
    }
    return;
  }
  ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].forEach(label =>
    grid.append(element('span', label, 'weekday'))
  );
  const start = (first.getUTCDay() + 6) % 7;
  const length = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate();
  const cells = Math.ceil((start + length) / 7) * 7;
  for (let index = 0; index < cells; index++) {
    const date = new Date(first);
    date.setUTCDate(index - start + 1);
    const day = date.toISOString().slice(0, 10);
    const dayEvents = entries.filter(item => item.day === day);
    const button = actionButton('', () => {
      calendarDay = day;
      renderCalendar();
      grid.querySelector('[aria-pressed="true"]')?.focus();
    }, 'calendar-cell');
    button.append(element('span', String(date.getUTCDate()), 'calendar-date-number'));
    button.classList.toggle('other-month', !day.startsWith(calendarMonth));
    if (day === today) button.setAttribute('aria-current', 'date');
    button.setAttribute('aria-pressed', String(day === activeDay));
    button.setAttribute('aria-label', dateLabel(day, {month: 'long', day: 'numeric'}) +
      (dayEvents.length ? ', ' + dayEvents.map(item => calendarLabels[item.kind || 'event'] + ': ' + item.title).join(', ') : ''));
    if (dayEvents.length) {
      const markers = element('span', '', 'planner-day-markers');
      markers.setAttribute('aria-hidden', 'true');
      for (const type of Object.keys(calendarMarkers)) {
        const group = dayEvents.filter(item => (item.kind || 'event') === type);
        if (!group.length) continue;
        const label = group[0].title + (group.length > 1 ? ' +' + (group.length - 1) : '');
        const line = element('span', '', 'planner-day-item');
        line.append(calendarSymbol(type), element('span', label, 'planner-day-label'));
        markers.append(line);
      }
      button.append(markers);
    }
    grid.append(button);
  }
  showCalendarEntries(selected, entries.filter(item => item.day === activeDay));
  selected.prepend(element('strong', dateLabel(activeDay, {weekday: 'long', day: 'numeric', month: 'long'})));
}

function shiftCalendar(months) {
  const month = new Date((calendarMonth || inHouseholdDay().slice(0, 7)) + '-01T12:00:00Z');
  month.setUTCMonth(month.getUTCMonth() + months);
  calendarMonth = month.toISOString().slice(0, 7);
  calendarDay = null;
  renderCalendar();
}

function openBirthdayEditor() {
  const editor = $('#birthday-editor');
  editor.hidden = false;
  editor.open = true;
  revealSection($('#birthday-editor summary'));
}

function updateHeadsUpFields() {
  const form = $('#birthday-heads-up');
  const enabled = form.elements.advance.checked;
  $('#birthday-heads-up-days').hidden = !enabled;
  form.elements.days.disabled = !enabled;
}

async function renderBirthdayHeadsUp(retry = false) {
  const form = $('#birthday-heads-up');
  const row = eventBirthdays.find(item => item.id === focusedBirthday && item.conversation_id === conversation);
  const visible = !$('#occasion-panel').hidden && !focusedHoliday &&
    me?.user_id && row && row.gift_status !== 'cancelled';
  form.hidden = !visible;
  if (!visible) {
    headsUpBirthday = null;
    return;
  }
  if (row.id === headsUpBirthday && !retry) return;
  headsUpBirthday = row.id;
  $('#birthday-notification-preview').hidden = $('#birthday-heads-up-preview').hidden = true;
  const save = form.querySelector('[type="submit"]');
  const status = $('#birthday-heads-up-status');
  save.disabled = form.elements.advance.disabled = true;
  form.elements.advance.checked = false;
  updateHeadsUpFields();
  status.textContent = 'Loading your notification setting…';
  try {
    const data = await api('/api/events/birthdays/' + row.id + '/heads-up');
    if (headsUpBirthday !== row.id) return;
    form.elements.advance.checked = data.days_before !== null;
    $('#birthday-heads-up-preview').hidden = data.days_before === null;
    const previous = row.plan?.nudge_days;
    form.elements.days.value = data.days_before ?? (previous >= 1 ? previous : 14);
    updateHeadsUpFields();
    save.disabled = form.elements.advance.disabled = false;
    status.textContent = data.days_before === null && previous > 0 && previous !== 14 ?
      'Your previous timing is available if you turn this on.' : '';
  } catch (error) {
    if (headsUpBirthday === row.id) {
      status.replaceChildren(document.createTextNode(error.message + ' '),
        actionButton('Try again', () => renderBirthdayHeadsUp(true)));
    }
  }
}

let birthdayReview = null;
let birthdayImport = null;
let importedBirthdayDay = null;
let birthdaySyncStatus = null;

function showBirthdayImport(step) {
  for (const [name, id] of Object.entries({
    defaults: '#birthday-import-defaults', people: '#birthday-sync-picker', review: '#birthday-import-review',
  })) $(id).hidden = step !== name;
  if (step) {
    revealSection($(step === 'people' ? '#birthday-sync-heading' : '#birthday-import-' + step + '-heading'));
  }
}

function startBirthdayImport() {
  if (!eventBoard || $('#birthday-sync-toggle').hidden) return;
  birthdayReview = null;
  birthdayImport = {
    scope: conversation, defaults: structuredClone(eventBoard.defaults),
    expected: structuredClone(eventBoard.defaults),
  };
  $('#people-panel').hidden = true;
  const fields = $('#birthday-import-fields');
  fields.replaceChildren();
  addPlanFields(fields, birthdayImport.defaults);
  showBirthdayImport('defaults');
}

function closeBirthdayImport(focus = true) {
  birthdayImport = birthdayReview = null;
  showBirthdayImport(null);
  if (focus) $('#birthday-sync-toggle').focus();
}

function updateBirthdaySelectionCount() {
  const picked = $('#birthday-sync-people').querySelectorAll('input:checked').length;
  $('#birthday-selection-count').textContent = picked + ' selected';
}

async function openBirthdayPicker() {
  const draft = birthdayImport;
  if (!draft) return;
  showBirthdayImport('people');
  if (birthdayReview || draft.loading) return;
  draft.loading = true;
  $('#birthday-selection-error').textContent = 'Reading birthday names and dates…';
  $('#birthday-review-selection').disabled = true;
  $('#birthday-sync-people').querySelectorAll('label').forEach(label => label.remove());
  updateBirthdaySelectionCount();
  try {
    const review = await api('/api/events/sync/people', {method: 'POST', body: scopedBody()});
    if (draft !== birthdayImport || draft.scope !== conversation) return;
    birthdayReview = review;
    const list = $('#birthday-sync-people');
    review.people.forEach((person, index) => {
      const label = element('label', '', 'sync-person');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.value = String(index);
      checkbox.checked = person.selected;
      checkbox.onchange = updateBirthdaySelectionCount;
      const description = element('span', person.name);
      if (person.date) description.append(element('small',
        dateLabel(person.date, {day: 'numeric', month: 'long'}) + (person.new ? ' · New' : ''), 'fine'));
      label.append(checkbox, description);
      list.append(label);
    });
    updateBirthdaySelectionCount();
    $('#birthday-selection-error').textContent = review.people.length ? '' : 'No upcoming birthdays were found.';
    $('#birthday-review-selection').disabled = false;
  } catch (error) {
    if (draft === birthdayImport) $('#birthday-selection-error').textContent = error.message;
  } finally { draft.loading = false; }
}

function birthdayDefaultSummary(plan) {
  const actions = plan.actions.map(key => eventActions[key]).join(', ') || 'No birthday tasks';
  return plan.actions.includes('gift') ? actions + ' · AUD ' + plan.budget + ' · ' +
    plan.lead_days + ' days for gift prep' : actions;
}

function reviewBirthdayImport() {
  if (!birthdayReview || !birthdayImport) return;
  const selected = [...$('#birthday-sync-people').querySelectorAll('input:checked')]
    .map(input => Number(input.value));
  birthdayImport.selected = selected;
  const people = birthdayReview.people;
  const picked = selected.map(index => people[index]);
  const additions = picked.filter(person => !person.selected);
  const removed = people.filter((person, index) => person.selected && !selected.includes(index));
  const host = $('#birthday-import-summary');
  host.replaceChildren();
  for (const [label, detail] of [
    ['Share with this household chat', picked.map(person => person.name).join(', ') || 'No birthdays selected'],
    ...(removed.length ? [['Remove from this chat', removed.map(person => person.name).join(', ')]] : []),
    ['Plan for new birthdays', birthdayDefaultSummary(birthdayImport.defaults)],
    ['Private advance notifications', 'Off for newly imported people'],
    ['Refresh', 'Weekly. New people need your approval.'],
  ]) host.append(element('dt', label), element('dd', detail));
  const save = $('#birthday-save-selection');
  save.textContent = additions.length ? 'Import ' + additions.length + (additions.length === 1 ? ' birthday' : ' birthdays') :
    'Save selection';
  $('#birthday-import-error').textContent = '';
  showBirthdayImport('review');
}

function renderBirthdaySourceLinks() {
  const data = birthdaySyncStatus;
  const status = !data ? 'Checking birthdays…' :
    data.privateChat ? 'Choose a household chat to manage birthdays' :
    data.paused ? 'Weekly refresh paused' :
    data.enabled && !data.connected ? 'Calendar connection needs attention' :
    data.state === 'unavailable' ? 'Couldn’t refresh birthdays' :
    data.new_count ? data.new_count + (data.new_count === 1 ? ' new birthday to review' : ' new birthdays to review') :
    data.enabled && data.last_success ? data.selected_count + ' synced · Weekly refresh' :
    data.enabled ? 'Waiting for first sync' :
    appointmentConnected ? 'Ready to review' : 'Google Calendar connection needed';
  $('#planner-birthday-status').textContent = status;
  $('#settings-birthday-status').textContent = status;
}

async function openBirthdaySource() {
  try {
    if (birthdaySyncStatus?.privateChat) {
      const chats = await api('/api/conversations');
      const shared = chats.find(row => row.visibility === 'household');
      if (shared) {
        await loadConversations(shared.id);
        await refresh();
      }
    }
    plannerOccasionReturn = null;
    renderOccasionNavigation();
    setView('events');
    revealSection($('#birthday-source-heading'));
  } catch (error) { notice(error.message); }
}

function renderSync(data, privateChat) {
  birthdaySyncStatus = {...data, privateChat};
  renderBirthdaySourceLinks();
  const owner = me?.role === 'owner' && !privateChat && data.can_manage !== false;
  const descriptions = {
    off: privateChat ? 'Calendar sync is available in shared chats.' :
      'Review birthdays privately, then choose which names and dates to share with this chat.',
    review: 'Choose whose birthdays to sync before weekly refreshes begin.',
    waiting: 'Your selection is saved. Waiting to resync.',
    syncing: 'Checking Google Calendar…',
    synced: data.last_success ? 'Last synced ' + new Date(data.last_success).toLocaleString() : 'Synced',
    unavailable: 'Calendar unavailable. Check your Google connection in Settings.',
  };
  const status = data.paused ? 'Weekly refresh paused.' :
    data.enabled && !data.connected ? 'The Google Calendar connection needs attention.' :
    descriptions[data.state] || descriptions.off;
  $('#birthday-sync-status').textContent = status +
    (data.enabled ? ' · ' + (data.selected_count || 0) + ' selected · Weekly resync' : '');
  const toggle = $('#birthday-sync-toggle');
  toggle.hidden = !owner || (!appointmentConnected && !me.google_available);
  toggle.textContent = !appointmentConnected ? 'Connect Google Calendar' : data.paused ? 'Review and resume' : 'Review birthday import';
  toggle.onclick = () => appointmentConnected ? startBirthdayImport() : beginGoogleConnection('events');
  $('#birthday-sync-now').hidden = !owner || !data.enabled || !appointmentConnected;
  $('#birthday-pause-sync').hidden = !owner || !data.enabled;
  $('#assistant-calendar-review').hidden = !owner || !data.new_count;
  $('#assistant-calendar-copy').textContent = data.new_count === 1 ?
    'I found one new birthday in Google Calendar. Would you like to include it?' :
    'I found ' + (data.new_count || 0) + ' new birthdays in Google Calendar. Would you like to include any?';
  const assistant = $('#assistant-toggle');
  if (data.new_count) assistant.textContent = '✧ Assistant · New birthdays';
  else if (assistant.textContent.includes('New birthdays')) {
    assistant.textContent = $('#assistant-previews').childElementCount ? '✧ Assistant · Review ready' : '✧ Assistant';
  }
}

function addPlanFields(container, plan, onChange) {
  const fieldset = element('fieldset', '', 'plan-options');
  fieldset.append(element('legend', 'Birthday preparations', 'sr-only'));
  const more = element('details', '', 'more-actions');
  more.append(element('summary', 'More ways to celebrate'));
  const extras = element('div', '', 'plan-options');
  more.append(extras);
  const primary = ['gift', 'call', 'card', 'meal'];
  for (const [key, title] of Object.entries(eventActions)) {
    const label = element('label', '', 'plan-option');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = plan.actions.includes(key);
    input.onchange = () => {
      plan.actions = input.checked ? [...plan.actions, key] : plan.actions.filter(item => item !== key);
      onChange?.();
    };
    label.append(input, document.createTextNode(title));
    (primary.includes(key) ? fieldset : extras).append(label);
  }
  container.append(fieldset, more);
  const fields = element('div', '', 'plan-numbers');
  for (const [key, title, max] of [
    ['budget', 'Gift budget (AUD)', 100000],
    ['lead_days', 'Gift reminder days before', 90],
  ]) {
    const label = element('label', title);
    const input = document.createElement('input');
    input.type = 'number';
    input.inputMode = 'numeric';
    input.min = '0';
    input.max = String(max);
    input.required = true;
    input.value = plan[key];
    input.oninput = () => { if (input.checkValidity()) plan[key] = Number(input.value); };
    label.append(input);
    fields.append(label);
  }
  container.append(fields);
}

function birthdayPlanControl(row) {
  const details = element('details', '', 'birthday-plan');
  const labels = row.plan?.actions.map(key => eventActions[key]) || ['Gift'];
  details.append(element('summary', (labels.join(' · ') || 'No birthday tasks') + ' · Edit plan'));
  const draft = structuredClone(row.plan || {
    actions: ['gift'], budget: Math.min(100000, Math.round(Number(row.budget ?? 50))),
    lead_days: Math.min(90, row.lead_days), nudge_days: 14,
  });
  delete draft.custom;
  const form = element('form', '', 'record-form');
  addPlanFields(form, draft);
  const save = element('button', 'Save this birthday plan');
  save.type = 'submit';
  form.append(save);
  form.onsubmit = async event => {
    event.preventDefault();
    if (conversation !== row.conversation_id) return;
    save.disabled = true;
    try {
      await api('/api/events/birthday-plan', {method: 'PUT', body: scopedBody({...draft, birthday_id: row.id})});
      await refresh();
      notice('Birthday plan saved.');
    } catch (error) { notice(error.message); }
    finally { save.disabled = false; }
  };
  details.append(form);
  return details;
}

function populatePeopleSelect(select, fallback, existing = []) {
  const previous = select.value;
  select.replaceChildren(new Option(fallback, ''), ...existing.map(p => new Option(p.name, p.id)));
  select.value = [...select.options].some(item => item.value === previous) ? previous : '';
}

function openGiftIdeas(personId) {
  const person = $('#gift-idea-form').elements.person;
  if (personId !== undefined) person.value = personId;
  $('#planning-settings').open = true;
  $('#gift-idea-panel').hidden = false;
  renderSavedIdeas();
  revealSection($('#gift-idea-heading'), person);
}

function renderSavedIdeas() {
  const select = $('#gift-idea-form').elements.person;
  const person = eventBoard?.people.find(item => item.id === select.value);
  $('#new-idea-name').hidden = Boolean(person);
  const list = $('#saved-ideas');
  list.replaceChildren();
  for (const idea of person?.ideas || []) {
    const row = element('div', '', 'calendar-entry');
    row.append(element('span', idea.text), actionButton('Remove', async () => {
      try {
        await api('/api/events/gift-ideas', {
          method: 'DELETE', body: scopedBody({person_id: person.id, idea_id: idea.id}),
        });
        await refresh();
      } catch (error) { notice(error.message); }
    }));
    list.append(row);
  }
}

function renderAssistantPreviews(previews) {
  const target = $('#assistant-previews');
  const pending = previews.filter(item => !dismissedPreviews.has(item.preview_id));
  const signature = JSON.stringify(pending);
  if (target.dataset.signature === signature) return;
  target.dataset.signature = signature;
  target.replaceChildren();
  for (const proposal of pending) {
    const scope = conversation;
    const card = element('details', '', 'gift-preview');
    card.append(element('summary', 'Review ' + proposal.changes.length + ' proposed gift changes'));
    const scopeLabels = {defaults: 'Usual defaults', occasions: 'Upcoming birthdays', both: 'Defaults and upcoming birthdays'};
    card.append(element('p', scopeLabels[proposal.scope], 'fine'));
    for (const change of proposal.changes) {
      const differences = [];
      if (change.before.budget !== change.after.budget) {
        differences.push('AUD ' + change.before.budget + ' → ' + change.after.budget);
      }
      if (change.before.actions.includes('card') !== change.after.actions.includes('card')) {
        differences.push(change.after.actions.includes('card') ? 'Add a card' : 'Remove card');
      }
      card.append(element('p', change.name + (change.date ? ' · ' + change.date : ' · usual defaults') +
        ' · ' + (differences.join(', ') || 'No change'), 'fine'));
    }
    const apply = actionButton('Apply these changes', async () => {
      if (scope !== conversation) return;
      apply.disabled = true;
      const id = proposal.preview_id;
      if (!previewRequests.has(id)) previewRequests.set(id, crypto.randomUUID());
      try {
        const receipt = await api('/api/events/apply', {method: 'POST',
          body: scopedBody({preview_id: id, request_id: previewRequests.get(id)})});
        dismissedPreviews.add(id);
        if (scope !== conversation) return;
        const receiptBox = $('#assistant-receipt');
        const undo = actionButton('Undo', async () => {
          if (scope !== conversation) return;
          undo.disabled = true;
          try {
            await api('/api/events/undo', {method: 'POST', body: scopedBody({preview_id: id})});
            receiptBox.replaceChildren(element('p', 'Previous settings restored.', 'fine'));
            await refresh();
          } catch (error) { notice(error.message); }
          finally { undo.disabled = false; }
        });
        receiptBox.replaceChildren(element('p', 'Updated ' + receipt.updated + ' records.', 'fine'), undo);
        await refresh();
      } catch (error) { notice(error.message); }
      finally { apply.disabled = false; }
    }, 'secondary');
    card.append(apply, actionButton('Dismiss', () => {
      dismissedPreviews.add(proposal.preview_id);
      renderAssistantPreviews(previews);
    }));
    target.append(card);
  }
  $('#assistant-toggle').textContent = pending.length ? '✧ Assistant · Review ready' : '✧ Assistant';
}

function clearEventState() {
  $('#bulk-editor').open = false;
  $('#bulk-form').reset();
  $('#bulk-people').querySelectorAll('label').forEach(label => label.remove());
  delete $('#bulk-people').dataset.people;
  eventBoard = null;
  $('#events-people').replaceChildren();
  eventBirthdays = [];
  eventTasks = [];
  peopleDraft = null;
  calendarMonth = calendarDay = focusedBirthday = null;
  plannerOccasionReturn = headsUpBirthday = null;
  $('#birthday-heads-up').hidden = true;
  clearHolidayState();
  calendarSignature = '';
  $('#occasion-panel').hidden = true;
  $('#planning-settings').open = false;
  $('#occasion-picker').replaceChildren();
  $('#occasion-picker').hidden = true;
  $('#occasion-picker-label').hidden = true;
  renderOccasionSteps();
  $('#people-panel').hidden = true;
  $('#gift-idea-panel').hidden = true;
  $('#gift-idea-form').reset();
  $('#calendar-grid').replaceChildren();
  $('#calendar-day').replaceChildren();
  closeBirthdayImport(false);
  importedBirthdayDay = birthdaySyncStatus = null;
  $('#birthday-view-in-planner').hidden = true;
  $('#birthday-import-result').textContent = '';
  renderOccasionNavigation();
  renderBirthdaySourceLinks();
  $('#birthday-sync-people').querySelectorAll('label').forEach(label => label.remove());
  $('#birthday-selection-error').textContent = '';
  $('#birthday-selection-count').textContent = '';
  $('#assistant-calendar-review').hidden = true;
  $('#birthday-sync-status').textContent = '';
  $('#birthday-sync-toggle').hidden = $('#birthday-sync-now').hidden = $('#birthday-pause-sync').hidden = true;
  populatePeopleSelect($('#birthday-form').elements.person, 'New person');
  $('#assistant-receipt').replaceChildren();
  renderAssistantPreviews([]);
}

function renderEventData(board, tasks, birthdays, previews, sync, privateChat) {
  eventBoard = board;
  eventTasks = tasks;
  eventBirthdays = birthdays;
  renderBirthdays(birthdays);
  renderHolidaySummary();
  renderOccasionSteps();
  populatePeopleSelect($('#gift-idea-form').elements.person, 'New person', board?.people);
  populatePeopleSelect($('#birthday-form').elements.person, 'New person', board?.people);
  renderSavedIdeas();
  renderBulkPeople(board?.people || []);
  renderCalendar();
  renderAssistantPreviews(previews);
  renderSync(sync, privateChat);
  $('#birthday-defaults-summary').textContent = birthdayDefaultSummary(board.defaults);
}

function renderBulkPeople(people) {
  const host = $('#bulk-people');
  const signature = JSON.stringify(people.map(person => [person.id, person.name]));
  if (host.dataset.people === signature) return;
  host.dataset.people = signature;
  const selected = new Set([...host.querySelectorAll('input:checked')].map(input => input.value));
  host.querySelectorAll('label').forEach(label => label.remove());
  for (const person of people) {
    const label = element('label', '', 'planner-check');
    const input = element('input');
    input.type = 'checkbox';
    input.name = 'person_id';
    input.value = person.id;
    input.checked = selected.has(person.id);
    label.append(input, document.createTextNode(person.name));
    host.append(label);
  }
}

function bindEvents() {
  bindHolidays();
  $('#birthday-editor').ontoggle = event => {
    const editor = event.currentTarget;
    editor.hidden = !editor.open;
  };
  $('#event-add-birthday').onclick = () => {
    if (birthdayDraft && !birthdayDraft.newRecord) resetBirthday();
    openBirthdayEditor();
  };
  $('#browse-birthday-plans').onclick = () => {
    if (focusedBirthday) openCalendarOccasion({birthday: focusedBirthday, scope: conversation}, false);
    else {
      $('#occasion-panel').hidden = false;
      revealSection($('#occasion-heading'));
    }
  };
  $('#calendar-prev').onclick = () => shiftCalendar(-1);
  $('#calendar-next').onclick = () => shiftCalendar(1);
  $('#calendar-view').onclick = () => { agenda = true; renderCalendar(); };
  $('#calendar-month-view').onclick = () => { agenda = false; renderCalendar(); };
  $('#calendar-today').onclick = () => {
    calendarDay = inHouseholdDay();
    calendarMonth = calendarDay.slice(0, 7);
    renderCalendar();
  };
  $('#occasion-picker').onchange = event => focusBirthday(event.target.value);
  $('#occasion-back-planner').onclick = async () => {
    const origin = plannerOccasionReturn;
    if (!origin) return;
    try {
      if (origin.conversation !== conversation) {
        await loadConversations(origin.conversation);
        await refresh();
      }
      plannerOccasionReturn = null;
      renderOccasionNavigation();
      calendarMonth = origin.month;
      calendarDay = origin.day;
      agenda = origin.agenda;
      plannerTab = origin.tab;
      plannerList = origin.list;
      setView('planner');
      renderCalendar();
      const target = origin.task ?
        document.querySelector('[data-planner-task="' + CSS.escape(origin.task) + '"]:not([hidden])') :
        document.querySelector('[data-occasion="' + CSS.escape(origin.item) + '"]');
      (target?.getClientRects().length ? target : $('.planner-tabs [aria-pressed="true"]'))
        ?.focus({preventScroll: true});
      window.scrollTo(0, origin.scroll);
    } catch (error) { notice(error.message); }
  };
  $('#occasion-back-people').onclick = () => {
    $('#occasion-panel').hidden = true;
    renderBirthdayHeadsUp();
    revealSection($('#events-people-title'));
  };
  const headsUpForm = $('#birthday-heads-up');
  headsUpForm.elements.advance.onchange = updateHeadsUpFields;
  headsUpForm.onsubmit = async event => {
    event.preventDefault();
    const id = headsUpBirthday;
    const save = event.submitter;
    if (!id) return;
    const days = headsUpForm.elements.advance.checked ? headsUpForm.elements.days.valueAsNumber : null;
    save.disabled = true;
    try {
      await api('/api/events/birthdays/' + id + '/heads-up', {
        method: 'PUT', body: JSON.stringify({days_before: days}),
      });
      if (id === headsUpBirthday) {
        $('#birthday-notification-preview').hidden = true;
        $('#birthday-heads-up-preview').hidden = days === null;
        $('#birthday-heads-up-status').textContent = days === null ? 'Advance notification off.' : 'Private notification saved.';
      }
    } catch (error) {
      if (id === headsUpBirthday) $('#birthday-heads-up-status').textContent = error.message;
    } finally {
      if (id === headsUpBirthday) save.disabled = false;
    }
  };
  $('#birthday-heads-up-settings').onclick = () => {
    setView('settings');
    revealSection($('#notifications'));
  };
  $('#birthday-heads-up-preview').onclick = () => {
    $('#birthday-notification-preview').hidden = false;
    revealSection($('#birthday-notification-preview-heading'));
  };
  $('#birthday-notification-preview-open').onclick = () => {
    $('#birthday-notification-preview').hidden = true;
    revealSection($('#occasion-heading'));
  };
  $('#birthday-notification-preview-close').onclick = () => {
    $('#birthday-notification-preview').hidden = true;
    $('#birthday-heads-up-preview').focus();
  };
  const resync = async () => {
    const result = await api('/api/events/sync', {method: 'POST', body: scopedBody()});
    await refresh();
    if (result.state === 'unavailable') notice('Could not read Google Calendar.');
    else if (result.state === 'synced') notice('Calendar resynced.');
  };
  $('#birthday-sync-now').onclick = async () => {
    const button = $('#birthday-sync-now');
    button.disabled = true;
    try { await resync(); }
    catch (error) { notice(error.message); }
    finally { button.disabled = false; }
  };
  for (const [id, checked] of [['#birthday-select-all', true], ['#birthday-deselect-all', false]]) {
    $(id).onclick = () => {
      $('#birthday-sync-people').querySelectorAll('input').forEach(input => { input.checked = checked; });
      updateBirthdaySelectionCount();
    };
  }
  $('#birthday-import-defaults-form').onsubmit = event => {
    event.preventDefault();
    return openBirthdayPicker();
  };
  $('#birthday-back-defaults').onclick = () => showBirthdayImport('defaults');
  $('#birthday-back-people').onclick = () => showBirthdayImport('people');
  $('#birthday-review-selection').onclick = reviewBirthdayImport;
  for (const button of document.querySelectorAll('[data-cancel-birthday-import]')) {
    button.onclick = () => closeBirthdayImport();
  }
  $('#birthday-save-selection').onclick = async event => {
    if (!birthdayReview || !birthdayImport) return;
    const target = conversation;
    const button = event.currentTarget;
    const {selected, defaults, expected} = birthdayImport;
    const previous = new Set(eventBirthdays.map(person => person.id));
    button.disabled = true;
    const actions = [...document.querySelectorAll('#birthday-import-review button')]
      .filter(control => control !== button);
    for (const control of actions) control.disabled = true;
    try {
      await api('/api/events/sync', {method: 'PUT', body: scopedBody({
        enabled: true, review_id: birthdayReview.review_id, selected, defaults, expected_defaults: expected,
      })});
      if (target !== conversation) return;
      closeBirthdayImport();
      $('#birthday-view-in-planner').hidden = true;
      $('#birthday-import-result').textContent = 'Selection saved. Refreshing Google birthdays…';
      const result = await api('/api/events/sync', {method: 'POST', body: scopedBody()});
      await refresh();
      if (target !== conversation) return;
      const synced = eventBirthdays.filter(person => person.conversation_id === target &&
        person.calendar_id && person.gift_status !== 'cancelled' && person.occasion_date >= inHouseholdDay());
      importedBirthdayDay = (synced.find(person => !previous.has(person.id)) || synced[0])?.occasion_date;
      $('#birthday-view-in-planner').hidden = !importedBirthdayDay || result.state !== 'synced' || !result.count;
      $('#birthday-import-result').textContent = result.state === 'synced' ?
        (result.count ? 'Birthdays are ready to view in Planner.' : 'Birthday selection saved.') :
        result.state === 'unavailable' ? 'Couldn’t refresh birthdays. Try Resync now.' : 'Birthday selection saved. Refresh in progress.';
    } catch (error) {
      if (target !== conversation) return;
      if (birthdayImport) $('#birthday-import-error').textContent = error.message;
      else $('#birthday-import-result').textContent = error.message;
      if (error.status === 409) await refresh().catch(() => {});
    } finally {
      button.disabled = false;
      for (const control of actions) control.disabled = false;
    }
  };
  $('#birthday-view-in-planner').onclick = () => {
    if (!importedBirthdayDay) return;
    calendarDay = importedBirthdayDay;
    calendarMonth = importedBirthdayDay.slice(0, 7);
    agenda = true;
    plannerTab = 'calendar';
    setView('planner');
    renderCalendar();
    revealSection($('#calendar-view'));
  };
  $('#birthday-pause-sync').onclick = async () => {
    const target = conversation;
    try {
      await api('/api/events/sync', {method: 'PUT', body: scopedBody({enabled: false})});
      if (target !== conversation) return;
      closeBirthdayImport(false);
      await refresh();
    } catch (error) { notice(error.message); }
  };
  $('#assistant-calendar-open').onclick = () => {
    setView('events');
    startBirthdayImport();
  };
  $('#bulk-form').onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = event.submitter;
    const budget = form.elements.budget.value;
    const cards = form.elements.cards.value;
    const people = new FormData(form).getAll('person_id');
    if (!budget && !cards) { notice('Choose a budget or card change.'); return; }
    button.disabled = true;
    try {
      await api('/api/events/preview', {method: 'POST', body: scopedBody({
        scope: form.elements.scope.value,
        ...(people.length ? {person_ids: people} : {}),
        ...(budget ? {budget: Number(budget)} : {}),
        ...(cards ? {cards: cards === 'yes'} : {}),
      })});
      $('#bulk-editor').open = false;
      openAssistant();
      await refresh();
      $('#assistant-previews summary')?.focus();
    } catch (error) { notice(error.message); }
    finally { button.disabled = false; }
  };
  $('#people-setup').onclick = () => {
    if (!eventBoard) return;
    closeBirthdayImport(false);
    peopleDraft = {
      defaults: structuredClone(eventBoard.defaults),
      original: JSON.stringify(eventBoard.defaults),
      scope: conversation,
    };
    $('#people-form').reset();
    $('#people-feedback').textContent = '';
    const fields = $('#people-fields');
    fields.replaceChildren();
    addPlanFields(fields, peopleDraft.defaults);
    $('#people-panel').hidden = false;
    revealSection($('#people-heading'));
  };
  const closePeople = () => {
    peopleDraft = null;
    $('#people-panel').hidden = true;
    $('#people-setup').focus();
  };
  $('#people-close').onclick = closePeople;
  $('#people-form').onsubmit = async event => {
    event.preventDefault();
    if (!peopleDraft || peopleDraft.scope !== conversation) return;
    const draft = peopleDraft;
    const feedback = $('#people-feedback');
    if (draft.original !== JSON.stringify(eventBoard.defaults)) {
      feedback.textContent = 'Birthday defaults changed. Close and reopen this form to review the latest defaults.';
      return;
    }
    const button = event.submitter;
    button.disabled = $('#people-close').disabled = true;
    feedback.textContent = '';
    try {
      await api('/api/events/people', {method: 'PUT', body: scopedBody({
        defaults: draft.defaults, overrides: {}, revision: eventBoard.revision,
        update_upcoming: event.currentTarget.elements.upcoming.checked,
      })});
      if (draft !== peopleDraft) return;
      closePeople();
      await refresh();
      notice('Birthday defaults saved.');
    } catch (error) {
      if (draft === peopleDraft) feedback.textContent = error.message;
      if (error.status === 409) await refresh().catch(() => {});
    } finally { button.disabled = $('#people-close').disabled = false; }
  };
  $('#birthday-form').elements.person.onchange = event => {
    const person = eventBoard?.people.find(item => item.id === event.target.value);
    const recipient = $('#birthday-form').elements.recipient;
    if (person) recipient.value = person.name;
    recipient.readOnly = Boolean(person);
  };
  $('#gift-idea-open').onclick = () => openGiftIdeas();
  $('#gift-idea-close').onclick = () => {
    $('#gift-idea-panel').hidden = true;
    $('#gift-idea-open').focus();
  };
  const form = $('#gift-idea-form');
  form.elements.person.onchange = renderSavedIdeas;
  let ideaDraft = null;
  form.onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    const {person, name, idea} = form.elements;
    if (!idea.value.trim() || (!person.value && !name.value.trim())) {
      notice('Enter a person and gift idea.');
      return;
    }
    const signature = JSON.stringify([conversation, person.value, name.value, idea.value]);
    if (ideaDraft?.signature !== signature) {
      ideaDraft = {signature, personId: person.value || crypto.randomUUID(), requestId: crypto.randomUUID()};
    }
    const scope = conversation;
    const attempt = ideaDraft;
    button.disabled = true;
    try {
      if (!person.value) await api('/api/events/people', {method: 'POST', body: scopedBody({
        name: name.value, person_id: attempt.personId,
      })});
      if (scope !== conversation) return;
      await api('/api/events/gift-ideas', {method: 'POST', body: scopedBody({
        person_id: attempt.personId, idea: idea.value, request_id: attempt.requestId,
      })});
      if (scope !== conversation) return;
      ideaDraft = null;
      idea.value = name.value = '';
      await refresh();
      person.value = attempt.personId;
      renderSavedIdeas();
      notice('Gift idea saved.');
    } catch (error) { notice(error.message); }
    finally { button.disabled = false; }
  };
}
