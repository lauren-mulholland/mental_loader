// Holiday selections and contact lists are scoped to the current chat.
const holidayActivities = {gift: 'Buy gifts', host: 'Host a gathering', book: 'Make a reservation', visit: 'Visit or attend'};
const holidayTimingLabels = {gift: 'gifts', host: 'hosting', book: 'reservations', visit: 'visits'};
const holidayTaskTitles = {host: 'Organise hosting', book: 'Make a reservation', visit: 'Confirm visit plans'};
let focusedHoliday = null;
let holidayDraft = null;

function clearHolidayState() {
  focusedHoliday = holidayDraft = null;
  $('#holiday-preferences').hidden = true;
  $('#holiday-options').replaceChildren();
  $('#holiday-fields').replaceChildren();
  $('#holiday-summary').textContent = '';
  renderSelectedHoliday();
}

function renderHolidaySummary() {
  const holidays = eventBoard?.holidays;
  const names = holidays?.catalog.filter(item => Array.isArray(holidays.plans[item.id]))
    .map(item => item.title) || [];
  $('#holiday-summary').textContent = names.length ? names.join(', ') :
    'Choose an occasion and how you prepare for it.';
  $('#open-holiday-preferences').disabled = !holidays;
  if (focusedHoliday && !holidays?.occurrences.some(item => item.id === focusedHoliday)) {
    focusedHoliday = null;
  }
  renderSelectedHoliday();
}

function focusHoliday(id) {
  focusedHoliday = id;
  showEventsScreen('occasion', '#occasion-heading');
  renderSelectedHoliday();
  renderOccasionSteps();
}

function renderSelectedHoliday() {
  const panel = $('#holiday-plan');
  const settings = eventBoard?.holidays;
  const record = settings?.occurrences.find(item => item.id === focusedHoliday);
  const details = settings?.details[record?.holiday];
  $('#birthdays').hidden = Boolean(record);
  $('#occasion-heading').textContent = record ? 'Holiday plan' : 'Birthday plan';
  panel.hidden = !record;
  renderBirthdayHeadsUp();
  renderOccasionNavigation();
  const signature = JSON.stringify([record, details]);
  if (panel.dataset.signature === signature) return;
  panel.dataset.signature = signature;
  panel.replaceChildren();
  if (!record) return;
  panel.append(
    element('h3', record.title),
    element('p', dateLabel(record.date, {weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'}), 'fine'),
    element('p', record.actions.map(action => holidayActivities[action]).join(' · '), 'fine'),
  );
  if (record.actions.includes('gift') && details && !details.recipients.length) {
    panel.append(element('p', 'Choose who you buy for to add gift tasks.', 'fine'));
  }
  panel.append(actionButton('Edit holiday plan', () => openHolidayPreferences(record.holiday)));
}

function holidayDetails(draft) {
  return draft.details[draft.active] ||= {recipients: [], guests: [], timing: {}};
}

function holidayContacts() {
  return [...eventBoard.people].sort((a, b) => a.name.localeCompare(b.name));
}

function holidayCheckbox(text, checked, change) {
  const label = element('label', '', 'holiday-check');
  const input = element('input');
  input.type = 'checkbox';
  input.checked = checked;
  input.onchange = () => change(input.checked);
  label.append(input, document.createTextNode(text));
  return label;
}

function holidayContactPicker(draft, field) {
  const gift = field === 'recipients';
  const box = element('div', '', 'holiday-picker');
  const names = element('div', '', 'holiday-contact-names');
  const details = element('details');
  details.open = true;
  const summary = element('summary');
  const searchLabel = element('label', 'Search names', 'holiday-field');
  const search = element('input');
  search.type = 'search';
  searchLabel.append(search);
  const list = element('div');
  const contacts = holidayContacts();
  const empty = element('p', contacts.length ? 'No matching people.' : 'Add contacts in Events → People.', 'fine');
  const current = () => draft.details[draft.active]?.[field] || [];
  const renderSelection = () => {
    const selected = contacts.filter(person => current().includes(person.id));
    names.replaceChildren(...selected.map(person => element('span', person.name, 'pill')));
    summary.textContent = 'Choose people · ' + selected.length + ' selected';
  };
  for (const person of contacts) {
    list.append(holidayCheckbox(person.name, current().includes(person.id), checked => {
      const plan = holidayDetails(draft);
      const ids = new Set(plan[field]);
      if (checked) ids.add(person.id);
      else ids.delete(person.id);
      plan[field] = [...ids].sort();
      renderSelection();
      renderHolidayTasks(draft);
    }));
  }
  search.oninput = () => {
    const query = search.value.trim().toLocaleLowerCase();
    for (const label of list.children) {
      label.hidden = !label.textContent.toLocaleLowerCase().includes(query);
    }
    empty.hidden = [...list.children].some(label => !label.hidden);
  };
  empty.hidden = contacts.length > 0;
  searchLabel.hidden = !contacts.length;
  renderSelection();
  details.append(summary, searchLabel, list, empty);
  box.append(
    element('h4', gift ? 'Who do you buy gifts for?' : 'Who are you hosting?'),
    element('p', gift ? 'Each selected contact gets a gift task.' : 'Optional. Guests are listed on one hosting task.', 'fine'),
    names, details,
  );
  return box;
}

function holidayTimingEditor(draft, holiday, activity) {
  const box = element('details', '', 'holiday-timing');
  const heading = element('summary');
  const fields = element('div', '', 'holiday-timing-fields');
  const annualLabel = element('label', 'Days before the holiday each year', 'holiday-field');
  const specificLabel = element('label', 'Specific date for this occurrence (optional)', 'holiday-field');
  const annual = element('input');
  const specific = element('input');
  const saved = draft.details[holiday.id]?.timing[activity];
  const lead = draft.leadDays[activity];
  annual.type = 'number';
  annual.min = '0';
  annual.max = '365';
  annual.required = true;
  annual.value = saved?.lead_days ?? lead;
  specific.type = 'date';
  specific.min = draft.today;
  specific.max = holiday.next_date;
  if (saved?.override_for === holiday.next_date && saved.due_on >= draft.today) {
    specific.value = saved.due_on;
  }
  function updateSummary() {
    const when = specific.value ? dateLabel(specific.value, {day: 'numeric', month: 'short'}) + ' this time' :
      annual.valueAsNumber ? annual.value + ' days before' : 'On the holiday';
    heading.textContent = 'Timing for ' + holidayTimingLabels[activity] + ' · ' + when;
  }
  annual.oninput = specific.oninput = () => {
    if (!annual.validity.valid || !specific.validity.valid) return;
    holidayDetails(draft).timing[activity] = {
      lead_days: annual.valueAsNumber,
      override_for: specific.value ? holiday.next_date : null,
      due_on: specific.value || null,
    };
    updateSummary();
    renderHolidayTasks(draft);
  };
  for (const input of [annual, specific]) input.oninvalid = () => { box.open = true; };
  updateSummary();
  annualLabel.append(annual);
  specificLabel.append(specific);
  fields.append(annualLabel, specificLabel);
  box.append(heading, fields);
  return box;
}

function renderHolidayTasks(draft) {
  const holiday = draft.catalog.find(item => item.id === draft.active);
  const actions = draft.plans[holiday.id];
  const details = draft.details[holiday.id];
  const host = $('#holiday-task-preview');
  $('#holiday-preview').hidden = !actions;
  host.replaceChildren();
  if (!actions) return;
  const list = element('ul');
  for (const key of Object.keys(holidayActivities).filter(key => actions.includes(key))) {
    const timing = details?.timing[key];
    const day = timing?.override_for === holiday.next_date ? timing.due_on :
      plannerShift(holiday.next_date, -(timing?.lead_days ?? draft.leadDays[key]));
    const due = dateLabel(day < draft.today ? draft.today : day, {day: 'numeric', month: 'short'});
    const names = holidayContacts().filter(person => details?.[key === 'gift' ? 'recipients' : 'guests'].includes(person.id))
      .map(person => person.name);
    const titles = key === 'gift' ?
      (details ? names.map(name => 'Buy a gift for ' + name) : ['Arrange gifts']) : [holidayTaskTitles[key]];
    for (const title of titles) {
      const row = element('li', title);
      const guests = key === 'host' && names.length ? ' · Guests: ' + names.join(', ') : '';
      row.append(element('small', 'Due ' + due + guests, 'fine'));
      list.append(row);
    }
  }
  if (list.children.length) host.append(list);
  if (actions.includes('gift') && details && !details.recipients.length) {
    host.append(element('p', 'Choose who you buy for to add gift tasks.', 'fine'));
  } else if (!list.children.length) host.append(element('p', 'No tasks yet.', 'fine'));
}

function renderHolidayEditor(draft, focusField = false) {
  const fields = $('#holiday-fields');
  const holiday = draft.catalog.find(item => item.id === draft.active);
  const title = element('h3', holiday.title);
  title.tabIndex = -1;
  const date = element('p', dateLabel(holiday.next_date, {weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'}), 'fine');
  const celebrate = holidayCheckbox('I celebrate this', Boolean(draft.plans[holiday.id]), checked => {
    if (checked) draft.plans[holiday.id] = [];
    else delete draft.plans[holiday.id];
    renderHolidayFields();
  });
  const activities = element('fieldset', '', 'holiday-activities');
  function renderHolidayFields() {
    const actions = draft.plans[holiday.id];
    activities.hidden = !actions;
    activities.replaceChildren(element('legend', 'How do you prepare?'));
    for (const [key, label] of Object.entries(holidayActivities)) {
      const group = element('div', '', 'holiday-activity');
      const enabled = Boolean(actions?.includes(key));
      const controls = element('div');
      function renderControls(show) {
        controls.replaceChildren();
        if (!show) return;
        if (key === 'gift' || key === 'host') {
          controls.append(holidayContactPicker(draft, key === 'gift' ? 'recipients' : 'guests'));
        }
        controls.append(holidayTimingEditor(draft, holiday, key));
      }
      group.append(holidayCheckbox(label, enabled, checked => {
        const picked = new Set(draft.plans[holiday.id]);
        if (checked) picked.add(key);
        else picked.delete(key);
        draft.plans[holiday.id] = [...picked];
        if (key === 'gift') holidayDetails(draft);
        renderControls(checked);
        renderHolidayTasks(draft);
      }), controls);
      renderControls(enabled);
      activities.append(group);
    }
    renderHolidayTasks(draft);
  }
  fields.replaceChildren(title, date, celebrate, activities);
  renderHolidayFields();
  for (const button of $('#holiday-options').children) {
    if (button.dataset.holiday === holiday.id) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
  if (focusField) revealSection(title);
}

function renderHolidayOptions(draft, saved, focusField = false) {
  const choices = [...draft.catalog].sort((a, b) => a.next_date.localeCompare(b.next_date));
  $('#holiday-options').replaceChildren(...choices.map(holiday => {
    const button = actionButton(holiday.title, () => {
      draft.active = holiday.id;
      $('#holiday-feedback').textContent = '';
      renderHolidayEditor(draft, true);
    }, 'holiday-choice');
    button.dataset.holiday = holiday.id;
    button.append(element('small', saved.plans[holiday.id] ? 'Celebrated' : 'Set up'));
    return button;
  }));
  renderHolidayEditor(draft, focusField);
}

function resetHolidayDraft(settings, holidayId, fromOccasion) {
  const upcoming = [...settings.catalog].sort((a, b) => a.next_date.localeCompare(b.next_date));
  holidayDraft = {
    scope: conversation, revision: settings.revision, today: settings.today, catalog: settings.catalog,
    leadDays: settings.lead_days, plans: structuredClone(settings.plans), details: structuredClone(settings.details),
    active: holidayId || upcoming.find(holiday => settings.plans[holiday.id])?.id || upcoming[0].id,
    fromOccasion,
  };
  $('#holiday-feedback').textContent = '';
  renderHolidayOptions(holidayDraft, settings);
}

function openHolidayPreferences(holidayId) {
  const settings = eventBoard?.holidays;
  if (!settings) return;
  resetHolidayDraft(settings, holidayId, eventsScreen === 'occasion');
  showEventsScreen('holidays', '#holiday-preferences-heading');
}

function closeHolidayPreferences() {
  const fromOccasion = holidayDraft?.fromOccasion;
  holidayDraft = null;
  if (fromOccasion && focusedHoliday) focusHoliday(focusedHoliday);
  else showEventsHome();
}

async function submitHolidayPreferences(event) {
  event.preventDefault();
  const draft = holidayDraft;
  if (!draft || draft.scope !== conversation) return;
  const form = $('#holiday-form');
  const options = $('#holiday-options');
  const buttons = [...form.querySelectorAll('button'), ...options.querySelectorAll('button')];
  const fields = [...form.querySelectorAll('input')];
  for (const control of [...buttons, ...fields]) control.disabled = true;
  $('#holiday-feedback').textContent = 'Saving holiday plans…';
  try {
    const details = Object.fromEntries(Object.entries(draft.details).filter(([id]) => id in draft.plans));
    const saved = await api('/api/events/holidays', {method: 'PUT', body: scopedBody({
      revision: draft.revision, plans: draft.plans, details,
    })});
    if (draft !== holidayDraft || draft.scope !== conversation) return;
    await refresh();
    if (draft !== holidayDraft || draft.scope !== conversation) return;
    if (draft.fromOccasion) {
      closeHolidayPreferences();
      notice('Holiday plans saved.');
      return;
    }
    resetHolidayDraft(saved, draft.active, false);
    const pending = saved.catalog.filter(holiday => saved.plans[holiday.id]?.includes('gift') &&
      saved.details[holiday.id] && !saved.details[holiday.id].recipients.length);
    $('#holiday-feedback').textContent = pending.length ?
      'Holidays saved. Choose gift recipients for ' + pending.map(holiday => holiday.title).join(', ') + ' to add gift tasks.' :
      'Holidays saved. Your tasks are in Planner.';
  } catch (error) {
    if (draft === holidayDraft) $('#holiday-feedback').textContent = error.message;
  } finally {
    for (const control of [...buttons, ...fields]) control.disabled = false;
  }
}

function bindHolidays() {
  $('#open-holiday-preferences').onclick = () => openHolidayPreferences();
  $('#close-holiday-preferences').onclick = () => {
    const draft = holidayDraft;
    if (!draft || draft.fromOccasion) closeHolidayPreferences();
    else {
      resetHolidayDraft(eventBoard.holidays, draft.active, false);
      $('#holiday-feedback').textContent = 'Changes discarded.';
    }
  };
  $('#holiday-view-tasks').onclick = () => {
    plannerTab = 'tasks';
    plannerList = '';
    setView('planner', true);
  };
  $('#holiday-form').onsubmit = submitHolidayPreferences;
}
