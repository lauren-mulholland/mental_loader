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
    source: appointmentTime(appointment) + ' · Google Calendar · Only me',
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

async function openCalendarOccasion(item) {
  try {
    if (item.scope && item.scope !== conversation) {
      await loadConversations(item.scope);
      await refresh();
      if (conversation !== item.scope) { notice('This occasion is no longer available.'); return; }
    }
    if (item.holiday) focusHoliday(item.holiday, true);
    else focusBirthday(item.birthday, true);
  } catch (error) { notice(error.message); }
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
      text.append(actionButton(item.title, () => openPlannerTask(item.plannerTask.id), 'calendar-entry-link'));
    } else if (item.manualEvent) {
      text.append(actionButton(item.title, () => openPlannerEvent(item.manualEvent), 'calendar-entry-link'));
    } else if (item.appointment) {
      text.append(actionButton(item.title, () => openAppointment(item.appointment), 'calendar-entry-link'));
    } else if (showSource && (item.holiday || item.birthday)) {
      text.append(actionButton(item.title, () => openCalendarOccasion(item), 'calendar-entry-link'));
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

let birthdayReview = null;

function updateBirthdaySelectionCount() {
  const picked = $('#birthday-sync-people').querySelectorAll('input:checked').length;
  $('#birthday-selection-count').textContent = picked + ' selected';
}

async function openBirthdayPicker() {
  const scope = conversation;
  const button = $('#birthday-sync-toggle');
  button.disabled = true;
  $('#calendar-sources').open = true;
  $('#birthday-sync-picker').hidden = false;
  revealSection($('#birthday-sync-heading'));
  $('#birthday-selection-error').textContent = 'Reading birthday names and dates…';
  $('#birthday-save-selection').disabled = true;
  $('#birthday-sync-people').querySelectorAll('label').forEach(label => label.remove());
  birthdayReview = null;
  try {
    const review = await api('/api/events/sync/people', {method: 'POST', body: scopedBody()});
    if (scope !== conversation || $('#birthday-sync-picker').hidden) return;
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
    $('#birthday-save-selection').disabled = false;
  } catch (error) {
    if (scope === conversation) $('#birthday-selection-error').textContent = error.message;
  } finally { button.disabled = false; }
}

function renderSync(data, privateChat) {
  const owner = me?.role === 'owner' && !privateChat && data.can_manage !== false;
  const descriptions = {
    off: privateChat ? 'Calendar sync is available in shared chats.' :
      'Connect Google Calendar in Settings, then choose whose birthdays to sync.',
    review: 'Choose whose birthdays to sync before weekly refreshes begin.',
    waiting: 'Your selection is saved. Waiting to resync.',
    syncing: 'Checking Google Calendar…',
    synced: data.last_success ? 'Last synced ' + new Date(data.last_success).toLocaleString() : 'Synced',
    unavailable: 'Calendar unavailable. Check your Google connection in Settings.',
  };
  const status = data.paused ? 'Weekly sync paused.' : descriptions[data.state] || descriptions.off;
  $('#calendar-sources-summary').textContent = owner && data.new_count
    ? 'Manage calendar sources · ' + data.new_count + ' new' : 'Manage calendar sources';
  $('#birthday-sync-status').textContent = status +
    (data.enabled ? ' · ' + (data.selected_count || 0) + ' selected · Weekly resync' : '');
  const toggle = $('#birthday-sync-toggle');
  toggle.hidden = !owner;
  toggle.textContent = data.new_count ? 'Review ' + data.new_count + ' new' :
    data.enabled ? 'Edit synced people' : data.paused ? 'Resume weekly sync' : 'Choose birthdays';
  toggle.onclick = openBirthdayPicker;
  $('#birthday-sync-now').hidden = !owner || !data.enabled;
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
    ['nudge_days', 'Birthday heads-up days before', 90],
  ]) {
    const label = element('label', title);
    const input = document.createElement('input');
    input.type = 'number';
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
  details.append(element('summary', (labels.join(' · ') || 'Heads-up only') + ' · Edit plan'));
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

function renderPeopleStep() {
  const draft = peopleDraft;
  const fields = $('#people-fields');
  fields.replaceChildren();
  $('#people-progress').textContent = 'Step ' + draft.step + ' of 3';
  $('#people-heading').textContent = ['Your usual birthday plan', 'Personalise by person', 'Review your defaults'][draft.step - 1];
  $('#people-step-copy').textContent = [
    'Choose what you usually do. Cards are optional.',
    'People can inherit your usual plan or have their own choices.',
    'Birthdays you edited individually keep their plans.',
  ][draft.step - 1];
  $('#people-back').hidden = draft.step === 1;
  $('#people-update-label').hidden = draft.step !== 3;
  $('#people-next').textContent = ['Personalise by person →', 'Review defaults →', 'Save defaults'][draft.step - 1];
  if (draft.step === 1) {
    addPlanFields(fields, draft.defaults);
    return;
  }
  if (!draft.people.length) fields.append(element('p', 'People appear as birthdays sync. You can also add a person when saving a gift idea.', 'fine'));
  for (const person of draft.people) {
    const block = element('div', '', 'person-default');
    block.append(element('strong', person.name));
    if (draft.step === 2) {
      const inherit = document.createElement('input');
      inherit.type = 'checkbox';
      inherit.checked = !draft.overrides[person.id];
      const label = element('label', '');
      label.append(inherit, document.createTextNode('Use my usual defaults'));
      inherit.onchange = () => {
        draft.overrides[person.id] = inherit.checked ? null : structuredClone(draft.defaults);
        renderPeopleStep();
      };
      block.append(label);
      if (!inherit.checked) addPlanFields(block, draft.overrides[person.id]);
    } else {
      const settings = draft.overrides[person.id] || draft.defaults;
      block.append(element('p', (draft.overrides[person.id] ? 'Personal defaults · ' : 'Usual defaults · ') +
        (settings.actions.map(key => eventActions[key]).join(', ') || 'Heads-up only') +
        (settings.actions.includes('gift') ? ' · AUD ' + settings.budget : ''), 'fine'));
    }
    fields.append(block);
  }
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
  clearHolidayState();
  calendarSignature = '';
  $('#occasion-panel').hidden = true;
  $('#calendar-sources').open = $('#planning-settings').open = false;
  $('#calendar-sources-summary').textContent = 'Manage calendar sources';
  $('#occasion-picker').replaceChildren();
  $('#occasion-picker').hidden = true;
  $('#occasion-picker-label').hidden = true;
  renderOccasionSteps();
  $('#people-panel').hidden = true;
  $('#gift-idea-panel').hidden = true;
  $('#gift-idea-form').reset();
  $('#calendar-grid').replaceChildren();
  $('#calendar-day').replaceChildren();
  birthdayReview = null;
  $('#birthday-sync-picker').hidden = true;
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

function refreshPeopleDraft(board) {
  if (!peopleDraft || !board || peopleDraft.revision === board.revision) return;
  const previous = eventBoard;
  const people = new Map(board.people.map(person => [person.id, person]));
  // Keep the optimistic lock if someone else changed choices this draft could overwrite.
  if (peopleDraft.revision === previous.revision &&
      JSON.stringify(previous.defaults) === JSON.stringify(board.defaults) &&
      previous.people.every(person => people.has(person.id) &&
        JSON.stringify(person.override) === JSON.stringify(people.get(person.id).override))) {
    peopleDraft.revision = board.revision;
  }
  const known = new Set(peopleDraft.people.map(person => person.id));
  const added = board.people.filter(person => !known.has(person.id));
  if (!added.length) return;
  for (const person of added) {
    peopleDraft.people.push(person);
    peopleDraft.overrides[person.id] = structuredClone(person.override);
  }
  if (!$('#people-panel').hidden && peopleDraft.step > 1) renderPeopleStep();
}

function renderEventData(board, tasks, birthdays, previews, sync, privateChat) {
  refreshPeopleDraft(board);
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
    if (focusedBirthday) focusBirthday(focusedBirthday, true);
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
  $('#birthday-close-picker').onclick = () => {
    birthdayReview = null;
    $('#birthday-sync-picker').hidden = true;
    $('#birthday-sync-toggle').focus();
  };
  $('#birthday-save-selection').onclick = async event => {
    if (!birthdayReview) return;
    const target = conversation;
    const button = event.currentTarget;
    button.disabled = true;
    const selected = [...$('#birthday-sync-people').querySelectorAll('input:checked')]
      .map(input => Number(input.value));
    try {
      await api('/api/events/sync', {method: 'PUT', body: scopedBody({
        enabled: true, review_id: birthdayReview.review_id, selected,
      })});
      if (target !== conversation) return;
      birthdayReview = null;
      $('#birthday-sync-picker').hidden = true;
      await refresh();
      if (target === conversation) await resync();
    } catch (error) {
      if (target === conversation) notice(error.message);
    } finally { button.disabled = false; }
  };
  $('#birthday-pause-sync').onclick = async () => {
    const target = conversation;
    try {
      await api('/api/events/sync', {method: 'PUT', body: scopedBody({enabled: false})});
      if (target !== conversation) return;
      $('#birthday-sync-picker').hidden = true;
      await refresh();
    } catch (error) { notice(error.message); }
  };
  $('#assistant-calendar-open').onclick = () => {
    setView('events');
    return openBirthdayPicker();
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
    peopleDraft ||= {
      ...structuredClone(eventBoard), step: 1,
      overrides: Object.fromEntries(eventBoard.people.map(person => [person.id, structuredClone(person.override)])),
    };
    $('#people-panel').hidden = false;
    renderPeopleStep();
    revealSection($('#people-heading'));
  };
  $('#people-back').onclick = () => {
    peopleDraft.step--;
    renderPeopleStep();
    revealSection($('#people-heading'));
  };
  const closePeople = () => {
    $('#people-panel').hidden = true;
    $('#people-setup').focus();
  };
  $('#people-close').onclick = closePeople;
  $('#people-form').onsubmit = async event => {
    event.preventDefault();
    if (peopleDraft.step < 3) {
      peopleDraft.step++;
      renderPeopleStep();
      revealSection($('#people-heading'));
      return;
    }
    const button = $('#people-next');
    button.disabled = true;
    try {
      const {defaults, overrides, revision} = peopleDraft;
      await api('/api/events/people', {method: 'PUT', body: scopedBody({
        defaults, overrides, revision, update_upcoming: event.currentTarget.elements.upcoming.checked,
      })});
      peopleDraft = null;
      closePeople();
      await refresh();
      notice('People defaults saved.');
    } catch (error) {
      if (error.status === 409) {
        peopleDraft = null;
        closePeople();
        await refresh().catch(() => {});
      }
      notice(error.message);
    } finally { button.disabled = false; }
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
