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
let eventsScreen = 'home';
let peopleReturn = null;
let addFromPerson = null;
let defaultsFromImport = false;
let bulkProposal = null;
let bulkImportedPeople = null;
let bulkReminderPerson = null;
const bulkTaskEdits = new Map();
let plannerOccasionReturn = null;
let headsUpBirthday = null;
let headsUpOriginalZone = '';
let headsUpPreviewTimer;
let headsUpPreviewRevision = 0;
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

const featuredBirthdayZones = {
  'Australia/Sydney': 'Sydney',
  'Europe/London': 'London',
  'America/Toronto': 'Toronto',
  'America/Vancouver': 'Vancouver',
  'America/Edmonton': 'Calgary / Edmonton',
  'America/Halifax': 'Halifax',
  'Pacific/Auckland': 'Auckland',
};

function birthdayZoneName(zone) {
  return zone ? (featuredBirthdayZones[zone] || zone.split('/').at(-1).replaceAll('_', ' ')) : 'Use my time zone';
}

function fillBirthdayZones(select, value, bulk = false) {
  const fallback = new Option('Use my time zone (' + birthdayZoneName(me?.timezone) + ')', '');
  select.replaceChildren(...(bulk ? [new Option('Keep current time zones', 'keep')] : []), fallback);
  for (const [zone, label] of Object.entries(featuredBirthdayZones)) select.add(new Option(label, zone));
  const other = element('optgroup');
  other.label = 'Other time zones';
  const zones = new Set(Intl.supportedValuesOf?.('timeZone') || []);
  if (value && value !== 'keep') zones.add(value);
  for (const zone of Object.keys(featuredBirthdayZones)) zones.delete(zone);
  for (const zone of [...zones].sort((a, b) => birthdayZoneName(a).localeCompare(birthdayZoneName(b)))) {
    other.append(new Option(birthdayZoneName(zone), zone));
  }
  if (other.children.length) select.append(other);
  select.value = value;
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

function showEventsScreen(screen, heading) {
  if (eventsScreen === 'occasion' && screen !== 'occasion') {
    headsUpBirthday = null;
    clearTimeout(headsUpPreviewTimer);
  }
  eventsScreen = screen;
  for (const panel of document.querySelectorAll('[data-events-screen]')) {
    panel.hidden = panel.dataset.eventsScreen !== screen;
  }
  const back = $('#events-back');
  back.hidden = screen === 'home' || (screen === 'occasion' && Boolean(plannerOccasionReturn));
  back.textContent = screen === 'defaults' && defaultsFromImport ? '‹ Back to import' :
    screen === 'occasion' && bulkReminderPerson ? '‹ Back to bulk edit' :
    screen === 'people' && peopleReturn?.birthday ? '‹ Back to birthday' :
    screen === 'add' && addFromPerson ? '‹ Back to People' : '‹ Back to Events';
  if (heading) {
    if (currentView !== 'events') setView('events');
    revealSection($(heading));
  }
}

function showEventsHome(focus = true) {
  plannerOccasionReturn = peopleReturn = addFromPerson = null;
  birthdayImport = birthdayReview = null;
  defaultsFromImport = false;
  bulkReminderPerson = null;
  showEventsScreen('home', focus ? '#birthday-source-heading' : null);
}

function showBirthdayInPlanner(day) {
  if (!day) return;
  calendarDay = day;
  calendarMonth = day.slice(0, 7);
  agenda = true;
  plannerTab = 'calendar';
  setView('planner');
  renderCalendar();
  revealSection($('#calendar-view'));
}

function focusBirthday(id) {
  if (!eventBirthdays.some(row => row.id === id && row.conversation_id === conversation)) return;
  focusedBirthday = id;
  focusedHoliday = null;
  showEventsScreen('occasion', '#occasion-heading');
  renderBirthdays(eventBirthdays);
  renderSelectedHoliday();
  renderOccasionSteps();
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
    if (item.holiday) focusHoliday(item.holiday);
    else if (eventBirthdays.some(row => row.id === item.birthday && row.conversation_id === conversation)) focusBirthday(item.birthday);
    else notice('This birthday plan is no longer available.');
    renderOccasionNavigation();
  } catch (error) { notice(error.message); }
}

function renderOccasionNavigation() {
  $('#occasion-back-planner').hidden = !plannerOccasionReturn;
  $('#occasion-back-people').hidden = Boolean(plannerOccasionReturn || bulkReminderPerson || focusedHoliday ||
    !eventBirthdays.some(row => row.id === focusedBirthday && row.person_id));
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
  const holiday = eventBoard?.holidays?.occurrences.find(item => item.id === focusedHoliday);
  const birthday = eventBirthdays.find(item => item.id === focusedBirthday);
  const person = eventBoard?.people.find(item => item.id === birthday?.person_id);
  const signature = JSON.stringify([birthday?.id, holiday?.id, items, person?.effective, person?.reminder_time]);
  if (host.dataset.signature === signature) return;
  host.dataset.signature = signature;
  host.replaceChildren();
  if (!birthday && !holiday) return;
  host.append(element('h3', 'Steps from this plan'));
  const steps = element('div', '');
  showCalendarEntries(steps, items, false);
  host.append(steps);
  const linked = {
    section: 'events', eventKind: holiday ? 'holiday' : 'birthday',
    eventId: holiday?.id || birthday.id, person: holiday ? null : birthday.person_id,
    eventDay: holiday?.date || birthday.occasion_date,
  };
  host.append(actionButton('Add linked task', () => openPlannerTaskEditor(linked)));
  if (holiday || !person) return;
  const templates = element('details');
  templates.append(element('summary', 'More birthday actions'));
  for (const [action, label] of [['call', 'Plan birthday message'], ['gift', 'Plan birthday gift']]) {
    if (!person.effective.actions.includes(action)) continue;
    const isGift = action === 'gift';
    templates.append(actionButton(label, () => {
      const lead = isGift ? person.effective.lead_days : person.effective.reminder_days.call;
      const day = plannerShift(birthday.occasion_date, -lead);
      openPlannerTaskEditor({
        ...linked, due: birthday.occasion_date,
        title: isGift ? 'Buy a birthday gift for ' + person.name : 'Message ' + person.name + ' for their birthday',
        schedule: {first_at: day + 'T' + person.reminder_time, repeat: 'once'},
        scheduleLabel: 'From ' + person.name + '’s birthday settings.',
      });
    }));
  }
  if (templates.childElementCount > 1) host.append(templates);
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

function openBirthdayEditor(personId = '') {
  resetBirthday();
  addFromPerson = personId || null;
  const picker = $('#birthday-form').elements.person;
  picker.value = personId;
  picker.dispatchEvent(new Event('change'));
  showEventsScreen('add', '#birthday-editor-heading');
}

function updateHeadsUpFields() {
  const form = $('#birthday-heads-up');
  const before = form.elements.timing.value === 'before';
  $('#birthday-heads-up-days').hidden = !before;
  form.elements.days.disabled = !before;
}

function headsUpDays(form) {
  const timing = form.elements.timing.value;
  return timing === 'off' ? null : timing === 'on' ? 0 : form.elements.days.valueAsNumber;
}

function formatBirthdayDelivery(stamp, timezone) {
  const date = new Date(stamp);
  const day = new Intl.DateTimeFormat(undefined, {timeZone: timezone, day: 'numeric', month: 'short', year: 'numeric'}).format(date);
  const time = new Intl.DateTimeFormat(undefined, {timeZone: timezone, hour: 'numeric', minute: '2-digit'}).format(date);
  return day + ', ' + time + ' ' + birthdayZoneName(timezone);
}

function updateHeadsUpDelivery() {
  clearTimeout(headsUpPreviewTimer);
  const revision = ++headsUpPreviewRevision;
  const form = $('#birthday-heads-up');
  const host = $('#birthday-heads-up-delivery');
  const id = headsUpBirthday;
  const days = headsUpDays(form);
  host.replaceChildren();
  if (!id || days === null || !form.elements.days.validity.valid) return;
  const query = new URLSearchParams({preview_days: days});
  if (!form.elements.birthday_timezone.disabled) {
    query.set('preview_timezone', form.elements.birthday_timezone.value);
  }
  headsUpPreviewTimer = setTimeout(async () => {
    try {
      const data = await api('/api/events/birthdays/' + id + '/heads-up?' + query);
      if (revision !== headsUpPreviewRevision || headsUpBirthday !== id) return;
      if (!data.due_at) {
        host.textContent = 'No upcoming notification for this date.';
        return;
      }
      host.append(element('strong', 'Next notification'),
        element('span', formatBirthdayDelivery(data.due_at, me.timezone) + ' for you'));
      if (data.birthday_timezone && data.birthday_timezone !== me.timezone) {
        host.append(element('span', formatBirthdayDelivery(data.due_at, data.birthday_timezone) + ' for them'));
      }
    } catch (error) {
      if (revision === headsUpPreviewRevision && headsUpBirthday === id) host.textContent = error.message;
    }
  }, 200);
}

async function renderBirthdayHeadsUp(retry = false) {
  const form = $('#birthday-heads-up');
  const row = eventBirthdays.find(item => item.id === focusedBirthday && item.conversation_id === conversation);
  const visible = !$('#occasion-panel').hidden && !focusedHoliday &&
    me?.user_id && row && row.gift_status !== 'cancelled';
  form.hidden = !visible;
  if (!visible) {
    headsUpBirthday = null;
    updateHeadsUpDelivery();
    return;
  }
  if (row.id === headsUpBirthday && !retry) return;
  headsUpBirthday = row.id;
  $('#birthday-notification-preview').hidden = $('#birthday-heads-up-preview').hidden = true;
  const save = form.querySelector('[type="submit"]');
  const status = $('#birthday-heads-up-status');
  const person = eventBoard?.people.find(person => person.id === row.person_id);
  const zone = form.elements.birthday_timezone;
  $('#birthday-heads-up-timezone').hidden = !person;
  headsUpOriginalZone = person?.birthday_timezone || '';
  fillBirthdayZones(zone, headsUpOriginalZone);
  save.disabled = form.elements.timing.disabled = zone.disabled = true;
  form.elements.timing.value = 'off';
  updateHeadsUpFields();
  updateHeadsUpDelivery();
  status.textContent = 'Loading your notification setting…';
  try {
    const data = await api('/api/events/birthdays/' + row.id + '/heads-up');
    if (headsUpBirthday !== row.id) return;
    form.elements.timing.value = data.days_before === null ? 'off' : data.days_before === 0 ? 'on' : 'before';
    $('#birthday-heads-up-preview').hidden = data.days_before === null;
    form.elements.days.value = data.days_before || 14;
    updateHeadsUpFields();
    save.disabled = form.elements.timing.disabled = false;
    zone.disabled = !person;
    updateHeadsUpDelivery();
    status.textContent = '';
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
let importedBirthdayPeople = [];
let birthdaySyncStatus = null;

function showImportSelection() {
  showEventsScreen('import', '#birthday-sync-heading');
}

function startBirthdayImport() {
  if (!eventBoard || $('#birthday-sync-toggle').hidden || !appointmentConnected) return;
  birthdayReview = null;
  birthdayImport = {scope: conversation};
  return openBirthdayPicker();
}

function updateBirthdaySelectionCount() {
  const picked = $('#birthday-sync-people').querySelectorAll('input:checked').length;
  $('#birthday-selection-count').textContent = picked + ' selected';
}

async function openBirthdayPicker() {
  const draft = birthdayImport;
  if (!draft) return;
  showImportSelection();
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

function birthdayTiming(days) {
  return days === 0 ? 'On the birthday' : days === 1 ? '1 day before' : days + ' days before';
}

function birthdayDefaultSummary(plan) {
  const names = plan.actions.map(key => eventActions[key]).join(', ') || 'No birthday tasks';
  if (plan.actions.includes('gift')) return names + ' · AUD ' + plan.budget + ' · ' +
    birthdayTiming(plan.lead_days) + ' for gift prep';
  if (plan.actions.length === 1 && plan.reminder_days) {
    return names + ' · ' + birthdayTiming(plan.reminder_days[plan.actions[0]]);
  }
  return names;
}

function reviewBirthdayImport() {
  if (!birthdayReview || !birthdayImport) return;
  const selected = [...$('#birthday-sync-people').querySelectorAll('input:checked')]
    .map(input => Number(input.value));
  birthdayImport.selected = selected;
  birthdayImport.defaults = structuredClone(eventBoard.defaults);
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
    ...(additions.length ? [['Birthday time zone', 'New people use your time zone until you choose a city.']] : []),
    ['Refresh', 'Weekly. New people need your approval.'],
  ]) host.append(element('dt', label), element('dd', detail));
  const save = $('#birthday-save-selection');
  save.textContent = additions.length ? 'Import ' + additions.length + (additions.length === 1 ? ' birthday' : ' birthdays') :
    'Save selection';
  $('#birthday-import-error').textContent = '';
  showEventsScreen('import-review', '#birthday-import-review-heading');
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
    setView('events');
    showEventsHome();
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
  $('#birthday-manage-status').textContent = status;
  $('#birthday-sync-status').textContent = status +
    (data.enabled ? ' · ' + (data.selected_count || 0) + ' selected · Weekly resync' : '');
  const toggle = $('#birthday-sync-toggle');
  toggle.hidden = !owner || (!appointmentConnected && !me.google_available);
  toggle.textContent = !appointmentConnected ? 'Connect Google Calendar' : data.paused ? 'Review and resume' : 'Review birthday import';
  toggle.onclick = () => appointmentConnected ? startBirthdayImport() : beginGoogleConnection('events');
  $('#birthday-sync-now').hidden = !owner || !data.enabled || !appointmentConnected;
  $('#birthday-pause-sync').hidden = !owner || !data.enabled;
  $('#birthday-resume-sync').hidden = !owner || !appointmentConnected || !data.paused;
  $('#birthday-manage-sync').hidden = !owner || !(data.enabled || data.paused);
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

function birthdayNumberField(title, value, max, update) {
  const label = element('label', title);
  const input = element('input');
  input.type = 'number';
  input.inputMode = 'numeric';
  input.min = '0';
  input.max = String(max);
  input.required = true;
  input.value = value;
  input.oninput = () => { if (input.checkValidity()) update(input.valueAsNumber); };
  label.append(input);
  return {label, input};
}

function birthdayTimingField(task, days, update) {
  const timing = element('div', '', 'birthday-timing');
  const label = element('label', 'Remind me');
  const select = element('select');
  select.setAttribute('aria-label', task + ' reminder timing');
  const presets = [0, 1, 2, 3, 5, 7, 14, 21, 30];
  for (const day of presets) select.add(new Option(birthdayTiming(day), String(day)));
  select.add(new Option('Custom days…', 'custom'));
  select.value = presets.includes(days) ? String(days) : 'custom';
  label.append(select);
  const custom = birthdayNumberField('Days before the birthday', days, 90, update);
  custom.input.setAttribute('aria-label', task + ' custom days before the birthday');
  const toggleCustom = () => {
    const enabled = select.value === 'custom';
    custom.label.hidden = custom.input.disabled = !enabled;
  };
  select.onchange = () => {
    toggleCustom();
    if (select.value !== 'custom') {
      custom.input.value = select.value;
      update(Number(select.value));
    } else if (custom.input.checkValidity()) {
      update(custom.input.valueAsNumber);
    }
  };
  toggleCustom();
  timing.append(label, custom.label);
  return timing;
}

function addPlanFields(container, plan) {
  const tasks = element('fieldset', '', 'birthday-task-settings');
  tasks.append(element('legend', 'Birthday tasks'));
  for (const [key, title] of Object.entries(eventActions)) {
    const row = element('div', '', 'birthday-task-setting');
    const label = element('label', '', 'plan-option');
    const input = element('input');
    input.type = 'checkbox';
    input.checked = plan.actions.includes(key);
    label.append(input, document.createTextNode(title));
    const settings = element('fieldset', '', 'birthday-task-fields');
    const gift = key === 'gift';
    settings.append(birthdayTimingField(title, gift ? plan.lead_days : plan.reminder_days[key], days => {
      if (gift) plan.lead_days = days;
      else plan.reminder_days[key] = days;
    }));
    if (gift) settings.append(birthdayNumberField('Gift budget (AUD)', plan.budget, 100000,
      value => { plan.budget = value; }).label);
    const toggle = () => { settings.hidden = settings.disabled = !input.checked; };
    input.onchange = () => {
      plan.actions = input.checked ? [...plan.actions, key] : plan.actions.filter(item => item !== key);
      toggle();
    };
    toggle();
    row.append(label, settings);
    tasks.append(row);
  }
  container.append(tasks);
}

function populatePeopleSelect(select, fallback, existing = []) {
  const previous = select.value;
  const people = [...existing].sort((a, b) => a.name.localeCompare(b.name));
  select.replaceChildren(new Option(fallback, ''), ...people.map(person => new Option(person.name, person.id)));
  select.value = [...select.options].some(item => item.value === previous) ? previous : '';
}

function openEventsPeople(personId, origin = null) {
  peopleReturn = origin;
  if (personId !== undefined) $('#events-person').value = personId;
  renderEventsPerson();
  showEventsScreen('people', origin?.ideas && personId ? '#gift-idea-heading' : '#events-people-title');
}

function renderEventsPerson() {
  const person = eventBoard?.people.find(item => item.id === $('#events-person').value);
  const host = $('#events-people');
  const today = inHouseholdDay();
  const rows = eventBirthdays.filter(item => item.person_id === person?.id && item.conversation_id === conversation);
  const birthday = rows.find(item => item.occasion_date >= today && item.gift_status !== 'cancelled');
  $('#gift-idea-panel').hidden = !person;
  const dateRecord = birthday || rows.at(-1);
  const {ideas, ...settings} = person || {};
  const ideaForm = $('#gift-idea-form');
  if ((ideaForm.dataset.person || '') !== (person?.id || '')) {
    ideaForm.dataset.person = person?.id || '';
    ideaForm.reset();
  }
  renderSavedIdeas(person?.id, ideas);
  const signature = JSON.stringify([settings, dateRecord?.id, dateRecord?.occasion_date, dateRecord?.birth_date]);
  if (signature === host.dataset.signature) {
    const inherited = host.querySelector('[data-household-summary]');
    if (inherited) inherited.textContent = birthdayDefaultSummary(eventBoard.defaults);
    return;
  }
  host.dataset.signature = signature;
  host.replaceChildren();
  if (!person) {
    host.append(element('p', 'Choose a person to see their birthday settings and gift ideas.', 'fine'));
    return;
  }
  if (birthday) {
    host.append(
      element('p', 'Birthday · ' + dateLabel(birthday.occasion_date, {day: 'numeric', month: 'short'}), 'fine'),
      actionButton('View birthday in Planner', () => showBirthdayInPlanner(birthday.occasion_date)),
      actionButton('Birthday reminder', () => openCalendarOccasion({birthday: birthday.id}, false)),
    );
  } else if (!dateRecord) {
    host.append(actionButton('Add birthday', () => openBirthdayEditor(person.id)));
  }
  if (dateRecord) host.append(personBirthdayDate(dateRecord));

  const options = structuredClone(person.effective);
  const form = element('form', '', 'record-form');
  const sourceLabel = element('label', 'Birthday settings');
  const source = element('select');
  source.add(new Option('Use household defaults', 'household'));
  source.add(new Option('Custom settings', 'custom'));
  source.value = person.override ? 'custom' : 'household';
  sourceLabel.append(source);
  const summary = element('p', birthdayDefaultSummary(eventBoard.defaults), 'fine');
  summary.dataset.householdSummary = '';
  const custom = element('fieldset');
  addPlanFields(custom, options);
  const showCustom = () => {
    custom.hidden = custom.disabled = source.value !== 'custom';
    summary.hidden = source.value === 'custom';
  };
  source.onchange = showCustom;
  showCustom();
  const timeLabel = element('label', 'Time for manually planned birthday reminders · ' + me.timezone);
  const time = element('input');
  time.type = 'time';
  time.value = person.reminder_time;
  time.required = true;
  timeLabel.append(time);
  const advanced = element('details');
  advanced.append(element('summary', 'Reminder time'), timeLabel);
  const zoneLabel = element('label', 'Birthday time zone');
  const zone = element('select');
  fillBirthdayZones(zone, person.birthday_timezone || '');
  zoneLabel.append(zone);
  const save = element('button', 'Save birthday settings');
  save.type = 'submit';
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'alert');
  form.append(sourceLabel, summary, custom, zoneLabel, advanced, save, feedback);
  form.onsubmit = async event => {
    event.preventDefault();
    const current = eventBoard?.people.find(item => item.id === person.id);
    if (JSON.stringify(current?.effective) !== JSON.stringify(person.effective) ||
        JSON.stringify(current?.override) !== JSON.stringify(person.override) ||
        current?.reminder_time !== person.reminder_time ||
        current?.birthday_timezone !== person.birthday_timezone) {
      feedback.textContent = 'These settings changed. Review the latest settings before saving.';
      return;
    }
    const override = structuredClone(person.override || {});
    for (const key of ['budget', 'lead_days']) {
      if (options[key] !== person.effective[key]) {
        if (options[key] === eventBoard.defaults[key]) delete override[key];
        else override[key] = options[key];
      }
    }
    for (const key of Object.keys(eventActions)) {
      const enabled = options.actions.includes(key);
      if (enabled !== person.effective.actions.includes(key)) {
        override.actions ||= {};
        if (enabled === eventBoard.defaults.actions.includes(key)) delete override.actions[key];
        else override.actions[key] = enabled;
      }
      const days = options.reminder_days[key];
      if (key !== 'gift' && days !== person.effective.reminder_days[key]) {
        override.reminder_days ||= {};
        if (days === eventBoard.defaults.reminder_days[key]) delete override.reminder_days[key];
        else override.reminder_days[key] = days;
      }
    }
    save.disabled = true;
    try {
      await api('/api/events/people', {method: 'PUT', body: scopedBody({
        revision: eventBoard.revision, defaults: eventBoard.defaults,
        overrides: {[person.id]: source.value === 'household' ? null : override},
        reminder_times: {[person.id]: time.value},
        ...(zone.value !== (person.birthday_timezone || '') ?
          {birthday_timezones: {[person.id]: zone.value || null}} : {}),
      })});
      await refresh();
      delete host.dataset.signature;
      renderEventsPerson();
      notice('Birthday settings saved. Planner updated.');
    } catch (error) { feedback.textContent = error.message; }
    finally { save.disabled = false; }
  };
  host.append(form);
}

function personBirthdayDate(birthday) {
  const details = element('details');
  details.append(element('summary', 'Edit date of birth'));
  const form = element('form', '', 'record-form');
  const label = element('label', 'Date of birth');
  const date = element('input');
  date.type = 'date';
  date.required = true;
  date.max = inHouseholdDay();
  date.value = birthday.birth_date || '';
  label.append(date);
  const save = element('button', 'Save date of birth', 'secondary');
  save.type = 'submit';
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'alert');
  form.append(label);
  if (birthday.calendar_id) form.append(element('p', 'Google Calendar supplies the celebration date. Date of birth adds age information.', 'fine'));
  form.append(save, feedback);
  form.onsubmit = async event => {
    event.preventDefault();
    if (birthday.conversation_id !== conversation) return;
    save.disabled = true;
    try {
      await api('/api/events/birthdays/' + birthday.id + '/date', {
        method: 'PUT', body: scopedBody({birth_date: date.value}),
      });
      await refresh();
      notice('Date of birth saved.');
    } catch (error) { feedback.textContent = error.message; }
    finally { save.disabled = false; }
  };
  details.append(form);
  return details;
}

function renderSavedIdeas(personId, ideas = []) {
  const list = $('#saved-ideas');
  const signature = JSON.stringify([personId, ideas]);
  if (list.dataset.signature === signature) return;
  list.dataset.signature = signature;
  list.replaceChildren();
  for (const idea of ideas) {
    const row = element('div', '', 'calendar-entry');
    row.append(element('span', idea.text), actionButton('Remove', async () => {
      try {
        await api('/api/events/gift-ideas', {
          method: 'DELETE', body: scopedBody({person_id: personId, idea_id: idea.id}),
        });
        await refresh();
      } catch (error) { notice(error.message); }
    }));
    list.append(row);
  }
}

function renderBirthdayChanges(target, changes) {
  for (const change of changes) {
    const row = element('section', '', 'events-change');
    row.append(element('h3', change.name));
    if ('after_timezone' in change) {
      row.append(element('p', birthdayZoneName(change.before_timezone) + ' → ' +
        birthdayZoneName(change.after_timezone), 'fine'));
    }
    if (change.before.budget !== change.after.budget) {
      row.append(element('p', 'Gift budget · AUD ' + change.before.budget + ' → ' + change.after.budget, 'fine'));
    }
    for (const [key, name] of Object.entries(eventActions)) {
      const previous = change.before.actions.includes(key);
      const next = change.after.actions.includes(key);
      if (previous !== next) row.append(element('p', name + ' · ' +
        (previous ? 'Included → Skipped' : 'Skipped → Included'), 'fine'));
    }
    target.append(row);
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
    card.append(element('summary', 'Review ' + proposal.changes.length + ' people’s proposed birthday changes'));
    card.append(element('p', 'Applies to upcoming birthdays and future years.', 'fine'));
    renderBirthdayChanges(card, proposal.changes);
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
        receiptBox.replaceChildren(element('p', 'Updated birthday settings for ' + receipt.updated + ' people.', 'fine'), undo);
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
  resetBulkEditor();
  eventBoard = null;
  $('#events-person').replaceChildren();
  $('#events-people').replaceChildren();
  delete $('#events-people').dataset.signature;
  eventBirthdays = [];
  eventTasks = [];
  peopleDraft = null;
  calendarMonth = calendarDay = focusedBirthday = null;
  headsUpBirthday = null;
  $('#birthday-heads-up').hidden = true;
  clearHolidayState();
  calendarSignature = '';
  showEventsHome(false);
  renderOccasionSteps();
  $('#gift-idea-panel').hidden = true;
  $('#gift-idea-form').reset();
  delete $('#gift-idea-form').dataset.person;
  $('#calendar-grid').replaceChildren();
  $('#calendar-day').replaceChildren();
  importedBirthdayDay = birthdaySyncStatus = null;
  importedBirthdayPeople = [];
  bulkImportedPeople = null;
  $('#bulk-timezone-receipt').replaceChildren();
  resetBulkEditor();
  $('#birthday-view-in-planner').hidden = true;
  $('#birthday-import-result').textContent = '';
  renderOccasionNavigation();
  renderBirthdaySourceLinks();
  $('#birthday-sync-people').querySelectorAll('label').forEach(label => label.remove());
  $('#birthday-selection-error').textContent = '';
  $('#birthday-selection-count').textContent = '';
  $('#assistant-calendar-review').hidden = true;
  $('#birthday-sync-status').textContent = '';
  $('#birthday-sync-toggle').hidden = $('#birthday-manage-sync').hidden = true;
  populatePeopleSelect($('#birthday-form').elements.person, 'New person');
  $('#assistant-receipt').replaceChildren();
  $('#events-bulk-receipt').replaceChildren();
  renderAssistantPreviews([]);
}

function renderEventData(board, tasks, birthdays, previews, sync, privateChat) {
  eventBoard = board;
  eventTasks = tasks;
  eventBirthdays = birthdays;
  renderBirthdays(birthdays);
  renderHolidaySummary();
  renderOccasionSteps();
  populatePeopleSelect($('#events-person'), 'Select a person…', board.people);
  populatePeopleSelect($('#birthday-form').elements.person, 'New person', board.people);
  renderEventsPerson();
  renderBulkPeople(board.people);
  renderCalendar();
  renderAssistantPreviews(previews);
  renderSync(sync, privateChat);
  const summary = birthdayDefaultSummary(board.defaults);
  $('#birthday-defaults-summary').textContent = summary;
  $('#birthday-import-plan-summary').textContent = summary;
}

function selectedBulkPeople() {
  const selected = new Set(new FormData($('#bulk-form')).getAll('person_id'));
  return (eventBoard?.people || []).filter(person => selected.has(person.id));
}

function filterBulkPeople() {
  const query = $('#bulk-search').value.trim().toLocaleLowerCase();
  const rows = [...$('#bulk-people').querySelectorAll('[data-person-name]')];
  for (const row of rows) row.hidden = !row.dataset.personName.toLocaleLowerCase().includes(query);
  $('#bulk-search-empty').hidden = rows.some(row => !row.hidden);
}

function renderBulkPeople(people) {
  const host = $('#bulk-people');
  const shown = bulkImportedPeople ? people.filter(person => bulkImportedPeople.has(person.id)) : people;
  const birthdays = new Map();
  const today = inHouseholdDay();
  for (const birthday of eventBirthdays) {
    if (birthday.conversation_id !== conversation || birthday.gift_status === 'cancelled') continue;
    const current = birthdays.get(birthday.person_id);
    if (!current || (current.occasion_date < today && birthday.occasion_date > current.occasion_date) ||
        (birthday.occasion_date >= today && birthday.occasion_date < current.occasion_date)) {
      birthdays.set(birthday.person_id, birthday);
    }
  }
  const signature = JSON.stringify(shown.map(person =>
    [person.id, person.name, person.effective, person.birthday_timezone, birthdays.get(person.id)?.id]));
  if (host.dataset.people === signature) return;
  host.dataset.people = signature;
  const selected = new Set(new FormData($('#bulk-form')).getAll('person_id'));
  host.querySelectorAll('[data-person-name]').forEach(row => row.remove());
  for (const person of [...shown].sort((a, b) => a.name.localeCompare(b.name))) {
    const row = element('div', '', 'bulk-person');
    row.dataset.personName = person.name;
    const label = element('label', '', 'plan-option');
    const input = element('input');
    input.type = 'checkbox';
    input.name = 'person_id';
    input.value = person.id;
    input.setAttribute('aria-label', person.name);
    input.checked = selected.has(person.id);
    input.onchange = renderBulkTasks;
    const detail = element('span');
    detail.append(element('strong', person.name), element('small', person.birthday_timezone ?
      birthdayZoneName(person.birthday_timezone) : 'Uses your time zone'));
    label.append(input, detail);
    row.append(label);
    const birthday = birthdays.get(person.id);
    if (birthday && me?.user_id) {
      const reminder = actionButton('Reminder', () => {
        bulkReminderPerson = person.id;
        openCalendarOccasion({birthday: birthday.id}, false);
        revealSection($('#birthday-heads-up-heading'));
      });
      reminder.dataset.bulkReminder = person.id;
      reminder.setAttribute('aria-label', 'Reminder for ' + person.name);
      row.append(reminder);
    }
    host.append(row);
  }
  filterBulkPeople();
  renderBulkTasks();
}

function renderBulkTasks() {
  const people = selectedBulkPeople();
  const fieldset = $('#bulk-tasks');
  fieldset.disabled = !people.length;
  fieldset.replaceChildren();
  for (const [key, name] of Object.entries(eventActions)) {
    const current = new Set(people.map(person => person.effective.actions.includes(key)));
    const label = element('label', '', 'plan-option');
    const input = element('input');
    input.type = 'checkbox';
    input.setAttribute('aria-label', name);
    const hint = element('small', 'Varies by person');
    const sync = () => {
      input.indeterminate = !bulkTaskEdits.has(key) && current.size > 1;
      input.checked = bulkTaskEdits.get(key) ?? (current.size === 1 && current.has(true));
      hint.hidden = !input.indeterminate;
    };
    input.onchange = () => {
      if (current.size === 1 && current.has(input.checked)) bulkTaskEdits.delete(key);
      else bulkTaskEdits.set(key, input.checked);
      sync();
      updateBulkReviewButton();
    };
    label.append(input, element('span', name), hint);
    sync();
    fieldset.append(label);
  }
  updateBulkReviewButton();
}

function updateBulkReviewButton() {
  const people = selectedBulkPeople();
  const budget = $('#bulk-form').elements.budget.value;
  const zone = $('#bulk-form').elements.birthday_timezone.value;
  const changed = people.some(person =>
    (zone !== 'keep' && zone !== (person.birthday_timezone || '')) ||
    (budget !== '' && Number(budget) !== person.effective.budget) ||
    [...bulkTaskEdits].some(([action, enabled]) => person.effective.actions.includes(action) !== enabled),
  );
  $('#bulk-count').textContent = people.length + ' selected';
  $('#bulk-form button[type=submit]').disabled = !changed || people.length > 100;
  $('#bulk-error').textContent = people.length > 100 ? 'Select up to 100 people.' : '';
}

function resetBulkEditor() {
  bulkTaskEdits.clear();
  bulkProposal = null;
  $('#bulk-form').reset();
  for (const details of $('#bulk-form').querySelectorAll('details')) details.open = false;
  $('#bulk-people').querySelectorAll('[data-person-name]').forEach(row => row.remove());
  delete $('#bulk-people').dataset.people;
  $('#bulk-tasks').replaceChildren();
  $('#bulk-count').textContent = '0 selected';
  $('#bulk-error').textContent = '';
  $('#bulk-review-error').textContent = '';
  $('#bulk-form button[type=submit]').disabled = true;
}

function openBirthdayBulk(importedOnly = false) {
  bulkImportedPeople = importedOnly ? new Set(importedBirthdayPeople) : null;
  resetBulkEditor();
  $('#bulk-timezone-receipt').replaceChildren();
  $('#bulk-import-filter').hidden = $('#bulk-show-all').hidden = !importedOnly;
  fillBirthdayZones($('#bulk-form').elements.birthday_timezone, 'keep', true);
  $('#bulk-form details').open = true;
  renderBulkPeople(eventBoard?.people || []);
  showEventsScreen('bulk', '#bulk-heading');
}

function openHouseholdDefaults(fromImport = false) {
  if (!eventBoard) return;
  defaultsFromImport = fromImport;
  peopleDraft = {
    defaults: structuredClone(eventBoard.defaults),
    original: JSON.stringify(eventBoard.defaults),
    scope: conversation,
  };
  $('#people-feedback').textContent = '';
  const fields = $('#people-fields');
  fields.replaceChildren();
  addPlanFields(fields, peopleDraft.defaults);
  showEventsScreen('defaults', '#people-heading');
}

function bindEvents() {
  bindHolidays();
  $('#events-back').onclick = () => {
    if (eventsScreen === 'defaults' && defaultsFromImport && birthdayImport) showImportSelection();
    else if (eventsScreen === 'people' && peopleReturn?.birthday) focusBirthday(peopleReturn.birthday);
    else if (eventsScreen === 'occasion' && bulkReminderPerson) {
      const reminder = $('#bulk-people').querySelector('[data-bulk-reminder="' + bulkReminderPerson + '"]');
      bulkReminderPerson = null;
      showEventsScreen('bulk', '#bulk-heading');
      reminder?.focus();
    }
    else if (eventsScreen === 'add' && addFromPerson) openEventsPeople(addFromPerson);
    else if (eventsScreen === 'holidays') closeHolidayPreferences();
    else showEventsHome();
  };
  $('#event-add-birthday').onclick = () => openBirthdayEditor();
  $('#birthday-manage-sync').onclick = () => showEventsScreen('sync', '#birthday-manage-heading');
  $('#birthday-resume-sync').onclick = startBirthdayImport;
  $('#events-open-people').onclick = () => openEventsPeople();
  $('#events-person').onchange = renderEventsPerson;
  $('#planner-bulk-gifts').onclick = () => openBirthdayBulk();
  $('#birthday-import-timezones').onclick = () => openBirthdayBulk(true);
  $('#birthday-import-done').onclick = () => showEventsHome();
  $('#bulk-show-all').onclick = () => {
    bulkImportedPeople = null;
    $('#bulk-import-filter').hidden = $('#bulk-show-all').hidden = true;
    renderBulkPeople(eventBoard?.people || []);
    $('#bulk-search').focus();
  };
  $('#bulk-search').oninput = filterBulkPeople;
  $('#bulk-form').elements.budget.oninput = updateBulkReviewButton;
  $('#bulk-form').elements.birthday_timezone.onchange = updateBulkReviewButton;
  $('#calendar-prev').onclick = () => shiftCalendar(-1);
  $('#calendar-next').onclick = () => shiftCalendar(1);
  $('#calendar-view').onclick = () => { agenda = true; renderCalendar(); };
  $('#calendar-month-view').onclick = () => { agenda = false; renderCalendar(); };
  $('#calendar-today').onclick = () => {
    calendarDay = inHouseholdDay();
    calendarMonth = calendarDay.slice(0, 7);
    renderCalendar();
  };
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
    const birthday = eventBirthdays.find(row => row.id === focusedBirthday);
    openEventsPeople(birthday?.person_id);
  };
  const headsUpForm = $('#birthday-heads-up');
  headsUpForm.oninput = () => {
    updateHeadsUpFields();
    updateHeadsUpDelivery();
  };
  headsUpForm.onsubmit = async event => {
    event.preventDefault();
    const id = headsUpBirthday;
    const save = event.submitter;
    if (!id) return;
    const days = headsUpDays(headsUpForm);
    const zone = headsUpForm.elements.birthday_timezone;
    const city = zone.value;
    const updateZone = !zone.disabled && city !== headsUpOriginalZone;
    save.disabled = true;
    try {
      await api('/api/events/birthdays/' + id + '/heads-up', {
        method: 'PUT', body: JSON.stringify({
          days_before: days, ...(updateZone ? {birthday_timezone: city || null} : {}),
        }),
      });
      if (id === headsUpBirthday) {
        $('#birthday-notification-preview').hidden = true;
        $('#birthday-heads-up-preview').hidden = days === null;
        headsUpOriginalZone = city;
        const status = days === null ? 'Private notification off.' : 'Private notification saved.';
        $('#birthday-heads-up-status').textContent = updateZone ? 'Birthday time zone saved. ' + status : status;
      }
      if (updateZone) await refresh();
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
  $('#birthday-import-edit-defaults').onclick = () => openHouseholdDefaults(true);
  $('#birthday-back-people').onclick = () => showImportSelection();
  $('#birthday-review-selection').onclick = reviewBirthdayImport;
  $('#birthday-save-selection').onclick = async event => {
    if (!birthdayReview || !birthdayImport) return;
    const target = conversation;
    const button = event.currentTarget;
    const {selected, defaults} = birthdayImport;
    const previous = new Set(eventBirthdays.map(person => person.id));
    button.disabled = true;
    const actions = [...document.querySelectorAll('#birthday-import-review button')]
      .filter(control => control !== button);
    for (const control of actions) control.disabled = true;
    try {
      await api('/api/events/sync', {method: 'PUT', body: scopedBody({
        enabled: true, review_id: birthdayReview.review_id, selected, expected_defaults: defaults,
      })});
      if (target !== conversation) return;
      showEventsHome();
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
      importedBirthdayPeople = result.imported_person_ids || [];
      if (eventsScreen === 'home' && importedBirthdayPeople.length) {
        const count = importedBirthdayPeople.length;
        $('#birthday-import-done-heading').textContent = count + (count === 1 ? ' birthday imported' : ' birthdays imported');
        showEventsScreen('import-done', '#birthday-import-done-heading');
      }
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
  $('#birthday-view-in-planner').onclick = () => showBirthdayInPlanner(importedBirthdayDay);
  $('#birthday-pause-sync').onclick = async () => {
    const target = conversation;
    try {
      await api('/api/events/sync', {method: 'PUT', body: scopedBody({enabled: false})});
      if (target !== conversation) return;
      await refresh();
      notice('Weekly sync paused.');
    } catch (error) { notice(error.message); }
  };
  $('#assistant-calendar-open').onclick = () => {
    setView('events');
    startBirthdayImport();
  };
  $('#bulk-form').onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    const scope = conversation;
    $('#bulk-error').textContent = '';
    const budget = event.currentTarget.elements.budget.value;
    const zone = event.currentTarget.elements.birthday_timezone.value;
    const people = selectedBulkPeople();
    button.disabled = true;
    try {
      const proposal = await api('/api/events/preview', {method: 'POST', body: scopedBody({
        person_ids: people.map(person => person.id),
        ...(budget !== '' ? {budget: Number(budget)} : {}),
        actions: Object.fromEntries(bulkTaskEdits),
        ...(zone === 'keep' ? {} : {birthday_timezone: zone || null}),
      })});
      if (scope !== conversation || eventsScreen !== 'bulk') return;
      bulkProposal = {proposal, scope, request: crypto.randomUUID()};
      const target = $('#bulk-review-changes');
      target.replaceChildren();
      renderBirthdayChanges(target, proposal.changes);
      $('#bulk-apply').textContent = proposal.changes.some(change => 'after_timezone' in change) ?
        'Apply to ' + proposal.changes.length + (proposal.changes.length === 1 ? ' person' : ' people') : 'Apply changes';
      $('#bulk-review-error').textContent = '';
      showEventsScreen('bulk-review', '#bulk-review-heading');
    } catch (error) {
      if (scope === conversation) $('#bulk-error').textContent = error.message;
    } finally { button.disabled = false; }
  };
  $('#bulk-back').onclick = () => showEventsScreen('bulk', '#bulk-heading');
  $('#bulk-apply').onclick = async event => {
    const draft = bulkProposal;
    if (!draft || draft.scope !== conversation) return;
    const button = event.currentTarget;
    button.disabled = $('#bulk-back').disabled = true;
    try {
      const receipt = await api('/api/events/apply', {method: 'POST', body: scopedBody({
        preview_id: draft.proposal.preview_id, request_id: draft.request,
      })});
      if (draft.scope !== conversation) return;
      const changes = draft.proposal.changes;
      const timezoneOnly = changes.every(change => 'after_timezone' in change &&
        JSON.stringify(change.before_override) === JSON.stringify(change.after_override));
      resetBulkEditor();
      await refresh();
      if (draft.scope !== conversation) return;
      if (timezoneOnly) {
        $('#bulk-form details').open = true;
        showEventsScreen('bulk', '#bulk-heading');
      } else showEventsHome();
      const message = (timezoneOnly ? 'Time zone updated for ' : 'Birthday settings updated for ') + receipt.updated +
        (receipt.updated === 1 ? ' person.' : ' people.');
      const host = $(timezoneOnly ? '#bulk-timezone-receipt' : '#events-bulk-receipt');
      const undo = actionButton('Undo bulk changes', async () => {
        if (conversation !== draft.scope) return;
        undo.disabled = true;
        try {
          await api('/api/events/undo', {method: 'POST', body: scopedBody({preview_id: draft.proposal.preview_id})});
          await refresh();
          host.replaceChildren(element('p', 'Previous birthday settings restored.', 'fine'));
        } catch (error) { notice(error.message); }
        finally { undo.disabled = false; }
      });
      host.replaceChildren(element('p', message, 'fine'), undo);
      notice(message);
    } catch (error) {
      if (draft.scope === conversation) $('#bulk-review-error').textContent = error.message;
    } finally { button.disabled = $('#bulk-back').disabled = false; }
  };
  $('#people-setup').onclick = () => openHouseholdDefaults();
  $('#people-form').onsubmit = async event => {
    event.preventDefault();
    if (!peopleDraft || peopleDraft.scope !== conversation) return;
    const draft = peopleDraft;
    const feedback = $('#people-feedback');
    if (draft.original !== JSON.stringify(eventBoard.defaults)) {
      feedback.textContent = 'Birthday defaults changed. Reopen this form to review the latest defaults.';
      return;
    }
    const button = event.submitter;
    button.disabled = true;
    feedback.textContent = '';
    try {
      await api('/api/events/people', {method: 'PUT', body: scopedBody({
        defaults: draft.defaults, overrides: {}, revision: eventBoard.revision,
      })});
      if (draft !== peopleDraft || draft.scope !== conversation) return;
      await refresh();
      if (defaultsFromImport && birthdayImport) showImportSelection();
      else {
        showEventsHome(false);
        plannerTab = 'reminders';
        plannerList = '';
        setView('planner', true);
      }
      notice('Household defaults saved. Upcoming birthday tasks and reminders updated.');
    } catch (error) {
      if (draft === peopleDraft) feedback.textContent = error.message;
      if (error.status === 409) await refresh().catch(() => {});
    } finally { button.disabled = false; }
  };
  $('#birthday-form').elements.person.onchange = event => {
    const person = eventBoard?.people.find(item => item.id === event.target.value);
    const recipient = $('#birthday-form').elements.recipient;
    if (person) recipient.value = person.name;
    recipient.readOnly = Boolean(person);
  };
  let ideaDraft = null;
  $('#gift-idea-form').onsubmit = async event => {
    event.preventDefault();
    const button = event.submitter;
    const idea = event.currentTarget.elements.idea;
    const person = $('#events-person').value;
    if (!idea.value.trim() || !person) return;
    const signature = JSON.stringify([conversation, person, idea.value]);
    if (ideaDraft?.signature !== signature) ideaDraft = {signature, requestId: crypto.randomUUID()};
    const scope = conversation;
    button.disabled = true;
    try {
      await api('/api/events/gift-ideas', {method: 'POST', body: scopedBody({
        person_id: person, idea: idea.value, request_id: ideaDraft.requestId,
      })});
      if (scope !== conversation) return;
      ideaDraft = null;
      if ($('#events-person').value === person) idea.value = '';
      await refresh();
      notice('Gift idea saved.');
    } catch (error) { notice(error.message); }
    finally { button.disabled = false; }
  };
}
