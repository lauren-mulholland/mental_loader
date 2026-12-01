// Holiday selections are conversation-scoped and saved through the application API.
const holidayActivities = {gift: 'Give gifts', host: 'Host a gathering', visit: 'Visit or attend'};
let focusedHoliday = null;
let holidayDraft = null;

function holidayEntries() {
  return (eventBoard?.holidays?.occurrences || []).map(row => ({
    day: row.date, title: row.title, holiday: row.id, source: 'Australian observance',
  }));
}

function clearHolidayState() {
  focusedHoliday = holidayDraft = null;
  $('#holiday-preferences').hidden = true;
  $('#holiday-options').replaceChildren();
  $('#holiday-summary').textContent = '';
  $('#open-holiday-preferences').setAttribute('aria-expanded', 'false');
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

function focusHoliday(id, reveal = false) {
  focusedHoliday = id;
  $('#occasion-panel').hidden = false;
  renderSelectedHoliday();
  renderOccasionSteps();
  if (reveal) revealSection($('#occasion-heading'));
}

function renderSelectedHoliday() {
  const panel = $('#holiday-plan');
  const record = eventBoard?.holidays?.occurrences.find(item => item.id === focusedHoliday);
  $('#birthdays').hidden = Boolean(record);
  $('#occasion-heading').textContent = record ? 'Holiday plan' : 'Birthday plan';
  const showPicker = !record && $('#occasion-picker').options.length > 1;
  $('#occasion-picker').hidden = $('#occasion-picker-label').hidden = !showPicker;
  panel.hidden = !record;
  const signature = JSON.stringify(record || null);
  if (panel.dataset.signature === signature) return;
  panel.dataset.signature = signature;
  panel.replaceChildren();
  if (!record) return;
  const edit = actionButton('Edit holiday plan', () => openHolidayPreferences(record.holiday));
  const back = actionButton('Back to birthdays', () => {
    focusedHoliday = null;
    renderSelectedHoliday();
    renderOccasionSteps();
    revealSection($('#occasion-heading'));
  });
  panel.append(
    element('h3', record.title),
    element('p', dateLabel(record.date, {weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'}), 'fine'),
    element('p', record.actions.map(action => holidayActivities[action]).join(' · '), 'fine'),
    edit, back,
  );
}

function holidayOption(holiday, draft) {
  const group = element('fieldset', '', 'holiday-option');
  group.append(element('legend', holiday.title));
  const label = element('label', '', 'holiday-check');
  const celebrate = document.createElement('input');
  celebrate.type = 'checkbox';
  celebrate.checked = Array.isArray(draft.plans[holiday.id]);
  celebrate.setAttribute('aria-label', 'Celebrate ' + holiday.title);
  label.append(celebrate, document.createTextNode('I celebrate this'));
  group.append(label);
  const actions = element('div', '', 'holiday-activities');
  actions.hidden = !celebrate.checked;
  for (const [key, text] of Object.entries(holidayActivities)) {
    const actionLabel = element('label', '', 'holiday-check');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = Boolean(draft.plans[holiday.id]?.includes(key));
    input.onchange = () => {
      const picked = new Set(draft.plans[holiday.id]);
      if (input.checked) picked.add(key);
      else picked.delete(key);
      draft.plans[holiday.id] = [...picked];
    };
    actionLabel.append(input, document.createTextNode(text));
    actions.append(actionLabel);
  }
  celebrate.onchange = () => {
    actions.hidden = !celebrate.checked;
    if (celebrate.checked) {
      draft.plans[holiday.id] = [];
    } else {
      delete draft.plans[holiday.id];
      actions.querySelectorAll('input').forEach(input => { input.checked = false; });
    }
  };
  group.append(actions);
  return group;
}

function openHolidayPreferences(holidayId) {
  const settings = eventBoard?.holidays;
  if (!settings) return;
  const plans = Object.fromEntries(Object.entries(settings.plans).map(([id, actions]) => [id, [...actions]]));
  holidayDraft = {scope: conversation, revision: settings.revision, plans};
  const fields = $('#holiday-options');
  const groups = settings.catalog.map(holiday => holidayOption(holiday, holidayDraft));
  fields.replaceChildren(...groups);
  $('#holiday-feedback').textContent = '';
  $('#planning-settings').open = true;
  $('#holiday-preferences').hidden = false;
  $('#open-holiday-preferences').setAttribute('aria-expanded', 'true');
  const index = settings.catalog.findIndex(holiday => holiday.id === holidayId);
  if (index === -1) revealSection($('#holiday-preferences-heading'));
  else revealSection(groups[index], groups[index].querySelector('input'));
}

function closeHolidayPreferences() {
  holidayDraft = null;
  $('#holiday-preferences').hidden = true;
  $('#open-holiday-preferences').setAttribute('aria-expanded', 'false');
  $('#open-holiday-preferences').focus();
}

async function submitHolidayPreferences(event) {
  event.preventDefault();
  const draft = holidayDraft;
  if (!draft || draft.scope !== conversation) return;
  event.submitter.disabled = true;
  $('#holiday-feedback').textContent = 'Saving holiday plans…';
  try {
    await api('/api/events/holidays', {method: 'PUT', body: scopedBody({
      revision: draft.revision, plans: draft.plans,
    })});
    if (draft !== holidayDraft || draft.scope !== conversation) return;
    closeHolidayPreferences();
    await refresh();
    notice('Holiday plans saved.');
  } catch (error) {
    if (draft === holidayDraft) $('#holiday-feedback').textContent = error.message;
  } finally {
    event.submitter.disabled = false;
  }
}

function bindHolidays() {
  $('#open-holiday-preferences').onclick = () => openHolidayPreferences();
  $('#close-holiday-preferences').onclick = closeHolidayPreferences;
  $('#holiday-form').onsubmit = submitHolidayPreferences;
}
