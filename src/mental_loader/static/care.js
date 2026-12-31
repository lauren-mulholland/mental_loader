// Care records are private to the signed-in account and independent of chat selection.
let careBoard = null;
let careProfile = null;
let careLoading = false;
let careReviewPoll;
const routineFilters = new Map();
const routineLabels = {
  vaccination: 'Vaccinations', dental: 'Dental', vet: 'Vet checks', parasite: 'Parasite prevention',
  gp: 'Health checks', vision: 'Eye care', hearing: 'Hearing', screening: 'Screening', other: 'Other',
};

function routineCategories(kind) {
  return kind === 'pet' ? ['vet', 'vaccination', 'dental', 'parasite', 'other']
    : ['gp', 'vaccination', 'dental', 'vision', 'hearing', 'screening', 'other'];
}

function syncCareAddAction() {
  $('#care-add').hidden = currentView !== 'care' || !careBoard?.profiles.length
    || Boolean($('#care-content form'));
}

function focusCareAddAction() {
  ($('#care-add').hidden ? $('.care-first-add') : $('#care-add'))?.focus();
}

function clearCare() {
  clearTimeout(careReviewPoll);
  careBoard = careProfile = null;
  routineFilters.clear();
  careLoading = false;
  $('#care-workspace').hidden = true;
  syncCareAddAction();
  $('#care-content').replaceChildren();
  $('#care-status').textContent = '';
  $('#care-dialog').close();
  $('#care-dialog-title').textContent = '';
  $('#care-dialog-content').replaceChildren();
}

async function loadCare(focus = '', synchronize = false) {
  const actor = me;
  if (!actor?.user_id) {
    $('#care-status').textContent = 'Sign in with a personal account to use Care.';
    return;
  }
  if (careLoading) return;
  careLoading = true;
  $('#care-status').textContent = 'Loading care profiles…';
  try {
    const board = await api('/api/care');
    if (actor !== me || currentView !== 'care') return;
    renderCare(board);
    if (synchronize) await loadPlanner();
    if (focus) $(focus)?.focus({preventScroll: true});
  } catch (error) {
    if (actor === me) $('#care-status').textContent = error.message;
  } finally {
    if (actor === me) careLoading = false;
  }
}

async function refreshCareBoard() {
  if (currentView !== 'care' || !me?.user_id || !careBoard || careLoading || $('#care-dialog').open) return;
  const actor = me;
  const previous = careBoard;
  const board = await api('/api/care');
  if (actor !== me || currentView !== 'care' || previous !== careBoard || careLoading || $('#care-dialog').open) return;
  if (JSON.stringify(previous) !== JSON.stringify(board)) renderCare(board);
}

function pollCareReviews() {
  clearTimeout(careReviewPoll);
  if (!careBoard?.profiles.some(profile => profile.ai_suggestions?.status === 'reviewing')) return;
  careReviewPoll = setTimeout(async () => {
    if (currentView !== 'care' || !me?.user_id) return;
    try {
      await refreshCareBoard();
    } catch {
      // The next poll can recover a transient connection error.
    } finally {
      pollCareReviews();
    }
  }, 2500);
}

async function changeCare(button, path, method, body, onSuccess, feedback) {
  const actor = me;
  button.disabled = true;
  feedback.textContent = '';
  try {
    const options = {method};
    if (body) options.body = JSON.stringify(body);
    const board = await api(path, options);
    if (actor !== me) return;
    onSuccess(board);
  } catch (error) {
    if (actor === me) feedback.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function careDate(day) {
  return dateLabel(day, {day: 'numeric', month: 'short', year: 'numeric'});
}

function careRow(title, subtitle, child) {
  const item = element('li', '', 'care-row');
  const content = element('div', '');
  content.append(element('strong', title));
  if (subtitle) content.append(element('p', subtitle, 'fine'));
  item.append(content);
  if (child) item.append(child);
  return item;
}

function careSection(title, rows, empty) {
  const section = element('section', '');
  section.append(element('h3', title));
  if (rows.length) {
    const list = element('ul', '', 'care-rows');
    list.append(...rows);
    section.append(list);
  } else section.append(element('p', empty, 'fine'));
  return section;
}

function routineMonth(month) {
  return dateLabel(month + '-01', {month: 'short', year: 'numeric'});
}

function routineRow(record, action) {
  const category = routineLabels[record.category];
  const completed = record.completed_on ? careDate(record.completed_on) : record.completed_month
    ? routineMonth(record.completed_month) + ' (approx.)'
    : 'Date unknown';
  const row = careRow(record.service || category, [record.service && category, completed].filter(Boolean).join(' · '), action);
  if (record.follow_up_completed) {
    row.firstElementChild.append(element('p', 'Follow-up completed', 'fine'));
  } else if (record.follow_up || record.appointment_id) {
    const followUp = record.follow_up;
    const date = followUp?.due_on ? careDate(followUp.due_on) :
      followUp?.due_month ? 'around ' + routineMonth(followUp.due_month) : '';
    const label = record.appointment_id ? 'Appointment booked' :
      followUp.kind === 'dose' ? 'Next dose' : followUp.kind === 'book' ? 'Follow-up due' : 'Check with provider';
    row.firstElementChild.append(element('p', [label, record.appointment_id ? '' : date].filter(Boolean).join(' · '), 'fine'));
  }
  return row;
}

function routineHistorySection(profile) {
  const section = element('section');
  const heading = element('div', '', 'care-heading');
  heading.append(element('h3', 'Care history'));
  section.append(heading);
  const records = profile.routine_care;
  if (!records.length) {
    section.append(element('p', 'No completed care recorded yet.', 'fine'));
    return section;
  }
  const label = element('label', 'Category', 'routine-filter');
  const filter = element('select');
  const categories = new Set([...routineCategories(profile.kind), ...records.map(record => record.category)]);
  filter.append(new Option('All categories', ''), ...Array.from(categories, key => new Option(routineLabels[key], key)));
  filter.value = routineFilters.get(profile.id) || '';
  label.append(filter);
  const results = element('div');
  results.setAttribute('aria-live', 'polite');
  const update = () => {
    const visible = records.filter(record => !filter.value || record.category === filter.value);
    if (!visible.length) {
      results.replaceChildren(element('p', 'No recorded care in this category.', 'fine'));
      return;
    }
    const list = element('ul', '', 'care-rows');
    list.append(...visible.map(record => {
      const appointment = profile.appointments?.find(event => event.id === record.appointment_id);
      let action;
      if (appointment) action = actionButton('View appointment', () => openCareAppointment(profile, appointment), 'quiet');
      else if (record.follow_up && !record.follow_up_completed) {
        action = actionButton('View follow-up', () => openCareTask(profile, record), 'quiet');
      } else if (!record.follow_up_completed) {
        action = actionButton(record.category === 'parasite' ? 'Schedule next dose' : 'Set follow-up',
          () => editCareFollowUp(profile, record), 'quiet');
      }
      const actions = element('div', '', 'care-actions');
      if (action) actions.append(action);
      const edit = actionButton('Edit', () => editRoutineCare(profile, {record}), 'quiet');
      edit.dataset.careHistoryEdit = record.id;
      actions.append(edit);
      return routineRow(record, actions);
    }));
    results.replaceChildren(list);
  };
  filter.onchange = () => {
    routineFilters.set(profile.id, filter.value);
    update();
  };
  update();
  section.append(label, results);
  return section;
}

function routineSuggestionAction(profile, suggestion) {
  const entry = profile.routine_care.find(record => record.id === suggestion.routine_record_id);
  if (entry && !entry.follow_up && !entry.appointment_id) {
    return actionButton(entry.category === 'parasite' ? 'Schedule next dose' : 'Set follow-up',
      () => editCareFollowUp(profile, entry), 'quiet');
  }
  if (suggestion.category) {
    return actionButton('Already done', () => editRoutineCare(profile, {suggestion}), 'quiet');
  }
  return null;
}

function routineEvidence(profile, suggestion) {
  const recent = profile.routine_care.find(record => record.id === suggestion.recent_care);
  return recent ? 'Previously logged · ' + (recent.service || routineLabels[recent.category]) : '';
}

function editRoutineCare(profile, {suggestion, completes, appointment, record, dose = false, onDraft} = {}) {
  const form = $('#routine-care-template').content.firstElementChild.cloneNode(true);
  const fields = form.elements;
  const id = record?.id || crypto.randomUUID();
  const today = inHouseholdDay();
  const allowed = routineCategories(profile.kind);
  fields.category.replaceChildren(...allowed.map(key => new Option(routineLabels[key], key)));
  if (suggestion) {
    fields.category.value = suggestion.category;
    fields.service.value = suggestion.service || '';
  }
  if (record) {
    fields.category.value = record.category;
    fields.service.value = record.service;
    fields.precision.value = record.completed_on ? 'date' : record.completed_month ? 'month' : 'unknown';
    fields.completed_on.value = record.completed_on || '';
    fields.completed_month.value = record.completed_month || '';
    form.querySelector('button[type="submit"]').textContent = 'Save changes';
    if (record.follow_up || record.appointment_id) {
      form.querySelector('.care-actions').before(element('p',
        'Manage the linked schedule from View follow-up or View appointment.', 'fine'));
    }
    form.querySelector('.care-actions').append(actionButton('Delete entry', () =>
      confirmRoutineDelete(profile, record), 'quiet care-delete-entry'));
  }
  if (completes || appointment) {
    fields.category.value = completes?.category || appointment.category;
    fields.category.disabled = true;
    fields.service.value = completes?.service || appointment?.title || '';
    fields.precision.value = 'date';
    fields.completed_on.value = appointment && appointment.day <= today ? appointment.day : today;
  }
  const saveNext = element('button', dose ? 'Save and schedule next dose' : 'Save and set follow-up', 'quiet');
  saveNext.type = 'submit';
  if (!onDraft && !record) form.querySelector('.care-actions').append(saveNext);
  if (dose) {
    form.querySelector('button[type="submit"]').textContent = 'Save dose';
    fields.completed_on.closest('label').firstChild.textContent = 'Given on';
  }
  fields.completed_on.max = today;
  fields.completed_month.min = '0001-01';
  fields.completed_month.max = today.slice(0, 7);
  const update = () => {
    for (const [precision, field] of [['month', fields.completed_month], ['date', fields.completed_on]]) {
      const use = fields.precision.value === precision;
      field.closest('label').hidden = !use;
      field.required = use;
      field.disabled = !use;
    }
    const other = fields.category.value === 'other';
    fields.service.required = other;
    form.querySelector('[data-service-label]').textContent = other ? 'What was done?' : 'What was done? (optional)';
  };
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  update();
  const dialog = $('#care-dialog');
  form.querySelector('[data-cancel]').onclick = () => dialog.close();
  fields.service.oninput = () => fields.service.setCustomValidity('');
  form.onsubmit = event => {
    event.preventDefault();
    const service = fields.service.value.trim();
    if (fields.service.required && !service) {
      fields.service.setCustomValidity('Enter what care was completed.');
      fields.service.reportValidity();
      return;
    }
    const entry = {id, category: fields.category.value, service,
      completed_on: fields.completed_on.disabled ? null : fields.completed_on.value,
      completed_month: fields.completed_month.disabled ? null : fields.completed_month.value,
      suggestion_id: suggestion?.category === fields.category.value ? suggestion.id : null,
      completes_record_id: completes?.id || null, completes_appointment_id: appointment?.id || null};
    if (record) {
      const {category, completed_on, completed_month} = entry;
      changeCare(event.submitter, routinePath(profile, record), 'PUT', {
        category, service, completed_on, completed_month, expected_revision: record.revision || 0,
      }, board => {
        if (routineFilters.get(profile.id)) routineFilters.set(profile.id, category);
        finishRoutineChange(board, 'Care entry updated.', record.id);
      }, form.querySelector('[data-feedback]'));
      return;
    }
    if (onDraft) {
      onDraft(entry);
      dialog.close();
      return;
    }
    const path = '/api/care/profiles/' + profile.id + '/routine';
    changeCare(event.submitter, path, 'POST', entry, board => {
        if (routineFilters.get(profile.id)) routineFilters.set(profile.id, entry.category);
        dialog.close();
        renderCare(board, dose ? 'Dose logged.' : 'Care recorded.');
        const updated = board.profiles.find(item => item.id === profile.id);
        if (event.submitter === saveNext) {
          editCareFollowUp(updated, updated.routine_care.find(item => item.id === id));
        } else $('#care-log-routine')?.focus();
        void loadPlanner().catch(error => notice(error.message));
      }, form.querySelector('[data-feedback]'));
  };
  careDialog(record ? 'Edit care entry' : dose ? 'Log dose' : 'Log completed care', form);
  (record ? fields.service : fields.category.disabled ? fields.completed_on : fields.category).focus();
}

function routinePath(profile, record) {
  return careProfilePath(profile) + '/routine/' + record.id;
}

function finishRoutineChange(board, message, recordId = '') {
  $('#care-dialog').close();
  renderCare(board, message);
  const focus = recordId && $('[data-care-history-edit="' + recordId + '"]');
  (focus || $('#care-log-routine'))?.focus({preventScroll: true});
  void loadPlanner().catch(error => notice(error.message));
}

function confirmRoutineDelete(profile, record) {
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'status');
  const confirm = actionButton('Delete entry', () =>
    changeCare(confirm, routinePath(profile, record) + '?revision=' + (record.revision || 0), 'DELETE', null,
      board => finishRoutineChange(board, 'Care entry deleted.'), feedback), 'care-delete-entry');
  const keep = actionButton('Keep entry', () => editRoutineCare(profile, {record}), 'quiet');
  const actions = element('div', '', 'care-actions');
  actions.append(keep, confirm);
  const effects = [];
  if (record.follow_up && !record.appointment_id && !record.follow_up_completed) {
    effects.push(element('p', 'Any open follow-up task and its reminders will be cancelled.'));
  }
  if (record.appointment_id) effects.push(element('p', 'The booked appointment stays in your diary.'));
  careDialog('Delete care entry?', element('p', (record.service || routineLabels[record.category]) +
    ' will be removed from Care history.'), ...effects, actions, feedback);
  keep.focus();
}

function careProfilePath(profile) {
  return '/api/care/profiles/' + profile.id;
}

async function saveCareWork(path, body, feedback, message, focus = '#care-log-routine') {
  const actor = me;
  try {
    const board = await api(path, {method: 'PUT', body: JSON.stringify(body)});
    if (actor !== me || currentView !== 'care') return;
    $('#care-dialog').close();
    renderCare(board, message);
    await loadPlanner().catch(error => notice(error.message));
    $(focus)?.focus({preventScroll: true});
  } catch (error) {
    if (actor === me) feedback.textContent = error.message;
  }
}

function careBookingReminder(host, mode = '3', date = '') {
  const group = element('fieldset', '', 'routine-booking-reminder');
  group.append(element('legend', 'Booking reminder'));
  const reminder = plannerField(group, 'When should Care remind you to book?', 'select', mode, [
    ['2', '2 weeks before care is due'], ['3', '3 weeks before care is due'],
    ['4', '4 weeks before care is due'], ['date', 'Choose a reminder date'], ['none', 'No reminder'],
  ]);
  const custom = plannerField(group, 'Reminder date', 'date', date);
  const preview = element('p', '', 'fine');
  preview.setAttribute('aria-live', 'polite');
  group.append(preview);
  host.append(group);
  let selectedDay = '';
  const update = (due, approximate = false) => {
    for (const option of reminder.options) option.disabled = approximate && /^[234]$/.test(option.value);
    if (reminder.selectedOptions[0]?.disabled) reminder.value = 'none';
    custom.closest('label').hidden = custom.disabled = reminder.value !== 'date';
    custom.required = !custom.disabled;
    const local = plannerLocal(new Date());
    const earliest = plannerShift(local.slice(0, 10), local.slice(11) >= '09:00' ? 1 : 0);
    custom.min = earliest;
    const lead = due && /^[234]$/.test(reminder.value) ? plannerShift(due, -Number(reminder.value), 'weeks') : '';
    selectedDay = lead ? (lead < earliest ? earliest : lead) : custom.disabled ? '' : custom.value;
    preview.textContent = selectedDay ? 'Remind me to book on ' + careDate(selectedDay) + ' at 9 am' +
      (lead && lead < earliest ? ' · next available time' : '') : reminder.value === 'none' ?
      (approximate ? 'Choose a reminder date if you’d like a notification for this estimated month.' : 'No booking notification.') :
      custom.disabled ? 'Choose the follow-up due date to see your reminder date.' : 'Choose your notification date.';
  };
  return {
    update,
    day: () => selectedDay,
    request: () => ({
      reminder: reminder.value === 'date' ? 'date' : reminder.value === 'none' ? 'none' : 'lead',
      reminder_weeks: Number(reminder.value) || 3,
      reminder_on: custom.disabled ? null : custom.value || null,
    }),
  };
}

function editCareBookingReminder(record, task, current) {
  const existing = current || task.reminders[0];
  const {form, finish} = plannerForm('Save reminder', async feedback => {
    const date = booking.day();
    if (!date && !current) {
      $('#care-dialog').close();
      return;
    }
    const path = reminderPath(task, existing);
    await plannerMutation(date ? path : path + '/action',
      date && existing ? 'PUT' : 'POST',
      date ? {first_at: date + 'T09:00:00', repeat: 'once'} : {action: 'stop'},
      feedback, () => {
        $('#care-dialog').close();
        notice(date ? 'Booking reminder updated.' : 'Booking reminder turned off.');
      });
  });
  const priorDate = current?.first_at.slice(0, 10);
  const previousLead = priorDate && task.due_on && [2, 3, 4].find(weeks =>
    priorDate === plannerShift(task.due_on, -weeks, 'weeks'));
  form.append(element('p', task.due_on ? 'Care due ' + careDate(task.due_on) :
    record.follow_up.due_month ? 'Care due around ' + routineMonth(record.follow_up.due_month) : 'Care date unknown', 'fine'));
  const booking = careBookingReminder(form, previousLead ? String(previousLead) :
    current || !task.due_on ? 'date' : '3', priorDate);
  const update = () => booking.update(task.due_on, !task.due_on);
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  update();
  finish();
  careDialog('Booking reminder', form);
}

function careFollowUpForm(profile, record) {
  const dose = record.category === 'parasite';
  const {form, finish} = plannerForm(dose ? 'Save dose task' : 'Create booking task', feedback =>
    saveCareWork(careProfilePath(profile) + '/routine/' + record.id + '/follow-up', {
      kind: dose ? 'dose' : 'book',
      due_on: date.disabled ? null : date.value,
      interval: amount.disabled ? null : amount.valueAsNumber,
      interval_unit: unit.value,
      ...(booking?.request() || doseReminder()),
    }, feedback, dose ? 'Dose added to Tasks.' : 'Booking task added to Tasks.'));
  const intervalLabel = 'After the last ' + (dose ? 'dose' : 'visit');
  const mode = plannerField(form, dose ? 'When is the next dose due?' : 'When is the follow-up due?',
    'select', 'date', [['date', 'On a specific date'],
      ...(record.completed_on || record.completed_month ? [['interval', intervalLabel]] : [])]);
  const date = plannerField(form, dose ? 'Date to give it' : 'Follow-up due date', 'date');
  date.min = record.completed_on || (record.completed_month ? record.completed_month + '-01' : '');
  const interval = element('div', '', 'care-pair');
  const amount = plannerField(interval, 'Amount', 'number', '1');
  amount.min = 1;
  amount.max = 120;
  amount.step = 1;
  const unit = plannerField(interval, 'Unit', 'select', 'months',
    record.completed_on ? [['days', 'Days'], ['weeks', 'Weeks'], ['months', 'Months']] : [['months', 'Months']]);
  const duePreview = element('p', '', 'fine');
  duePreview.setAttribute('aria-live', 'polite');
  form.append(interval, duePreview);

  const booking = dose ? null : careBookingReminder(form);
  let exactDue = '';
  const doseHost = element('div', '', 'planner-form-fields');
  const doseTiming = dose ? plannerDueSchedule(doseHost, () => exactDue) : null;
  if (dose) form.append(doseHost);
  const doseReminder = () => {
    const {onDue, earlier, time} = doseTiming.settings();
    return {
      reminder: earlier ? 'date' : onDue ? 'due' : 'none',
      reminder_on: earlier || null, remind_on_due: onDue, reminder_time: time,
    };
  };
  const update = () => {
    const relative = mode.value === 'interval';
    date.closest('label').hidden = date.disabled = relative;
    date.required = !relative;
    interval.hidden = amount.disabled = unit.disabled = !relative;
    amount.required = relative;
    const approximate = relative && !record.completed_on;
    const anchor = record.completed_on || record.completed_month + '-01';
    const due = relative ? amount.validity.valid && amount.value ? plannerShift(anchor, amount.valueAsNumber, unit.value) : '' : date.value;
    duePreview.textContent = relative && due ? (dose ? 'Next dose ' : 'Care due ') +
      (approximate ? 'around ' + routineMonth(due.slice(0, 7)) : careDate(due)) : '';
    booking?.update(due, approximate);
    exactDue = approximate ? '' : due;
    if (doseTiming) {
      doseHost.hidden = !exactDue || exactDue < inHouseholdDay();
      doseTiming.update(!doseHost.hidden);
    }
  };
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  update();
  finish();
  return form;
}

function careAppointmentForm(profile, {record, suggestion, appointment} = {}) {
  const id = appointment?.id || crypto.randomUUID();
  const {form, finish} = plannerForm(appointment ? 'Save appointment' : 'Add appointment to Planner', feedback =>
    saveCareWork(careProfilePath(profile) + '/appointments', {
      id, day: day.value, time: time.value || null, location: location.value,
      record_id: record?.id || null, suggestion_id: suggestion?.id || null,
    }, feedback, appointment ? 'Appointment updated in Planner.' : 'Appointment added to Planner.'));
  const day = plannerField(form, 'Appointment date', 'date', appointment?.day);
  day.required = true;
  const today = inHouseholdDay();
  day.min = appointment || record?.follow_up ? today :
    record?.completed_on || (record?.completed_month ? record.completed_month + '-01' : '');
  const time = plannerField(form, 'Start time · optional', 'time', appointment?.time?.slice(0, 5));
  const location = plannerField(form, 'Clinic or location · optional', 'text', appointment?.location);
  location.maxLength = 240;
  form.append(element('p', 'Private appointment in Planner and ' + profile.name + '’s Care page.', 'fine'));
  finish();
  return form;
}

function editCareFollowUp(profile, record, booked = false) {
  const title = record.service || routineLabels[record.category];
  const context = element('p', title + (record.completed_on ? ' · ' + careDate(record.completed_on) : ''), 'fine');
  if (record.category === 'parasite') {
    careDialog('Schedule next dose', context, careFollowUpForm(profile, record));
    return;
  }
  const choices = element('fieldset', '', 'routine-booking-options');
  choices.append(element('legend', 'What’s the plan?'));
  const booking = careFollowUpForm(profile, record);
  const appointment = careAppointmentForm(profile, {record});
  for (const [isBooked, title] of [[false, 'I need to book it'], [true, 'It’s already booked']]) {
    const label = element('label');
    const option = element('input');
    option.type = 'radio';
    option.name = 'care-booking-status';
    option.checked = isBooked === booked;
    option.onchange = () => {
      booking.hidden = isBooked;
      appointment.hidden = !isBooked;
    };
    label.append(option, document.createTextNode(title));
    choices.append(label);
  }
  booking.hidden = booked;
  appointment.hidden = !booked;
  careDialog('Set follow-up', context, choices, booking, appointment);
  choices.querySelector(':checked')?.focus();
}

function appointmentSummary(event) {
  return [careDate(event.day), event.time && event.time.slice(0, 5), event.location].filter(Boolean).join(' · ');
}

function openCareAppointment(profile, appointment) {
  const actions = element('div', '', 'care-actions');
  if (!appointment.completed_on) {
    actions.append(actionButton('Reschedule', () =>
      careDialog('Reschedule appointment', careAppointmentForm(profile, {appointment})), 'quiet'));
    if (appointment.day <= inHouseholdDay()) actions.append(actionButton('Log completed care', () =>
      editRoutineCare(profile, {appointment})));
  }
  actions.append(actionButton('Open diary', () => {
    $('#care-dialog').close();
    plannerTab = 'calendar';
    calendarDay = appointment.day;
    calendarMonth = appointment.day.slice(0, 7);
    setView('planner', true);
  }, 'quiet'));
  careDialog(appointment.title, element('p', appointmentSummary(appointment)),
    element('p', appointment.completed_on ? 'Care logged · Only me' : 'Only me', 'fine'), actions);
}

function careAppointmentsSection(profiles, laterOpen, showNames) {
  const section = element('section', '', 'care-appointments');
  const header = element('div', '', 'care-heading');
  header.append(element('h3', 'Appointments'), actionButton('Open diary', () => {
    plannerTab = 'calendar';
    setView('planner', true);
  }, 'quiet'));
  section.append(header);
  const events = profiles.flatMap(profile => (profile.appointments || [])
    .filter(event => !event.completed_on).map(event => ({...event, profile})))
    .sort((a, b) => (a.day + (a.time || '')).localeCompare(b.day + (b.time || '')));

  const today = inHouseholdDay();
  const horizon = plannerShift(today, 7);
  const groups = [
    ['Past and today', events.filter(event => event.day <= today)],
    ['Next 7 days', events.filter(event => event.day > today && event.day <= horizon)],
  ];
  const rows = list => list.map(event => careRow(event.title,
    [showNames && event.profile.name, appointmentSummary(event)].filter(Boolean).join(' · '),
    actionButton('Open', () => openCareAppointment(event.profile, event), 'quiet')));
  for (const [title, events] of groups) {
    if (events.length) section.append(careSection(title, rows(events), ''));
  }
  const later = events.filter(event => event.day > horizon);
  if (later.length) {
    const details = element('details', '', 'planner-task-disclosure');
    details.open = laterOpen;
    details.append(element('summary', 'Later · ' + later.length));
    const list = element('ul', '', 'care-rows');
    list.append(...rows(later));
    details.append(list);
    section.append(details);
  }
  if (!events.length) section.append(element('p', 'No appointments booked.', 'fine'));
  return section;
}

function openCareTask(profile, record, task = plannerTask(record.follow_up.task_id), logDose = false) {
  if (logDose) {
    editRoutineCare(profile, {completes: record, dose: true});
    return;
  }
  const plan = record.follow_up;
  const actions = element('div', '', 'care-actions');
  const event = profile.appointments?.find(item => item.id === record.appointment_id);
  if (event) {
    openCareAppointment(profile, event);
    return;
  }
  const reminder = task && plannerAlerts([task])[0]?.reminder;
  if (task && !record.follow_up_completed) {
    if (plan.kind === 'dose') actions.append(actionButton('Log dose', () =>
      editRoutineCare(profile, {completes: record, dose: true})));
    else actions.append(actionButton('Mark booked', () =>
      careDialog('Mark booked', careAppointmentForm(profile, {record}))));
  }
  if (task?.status === 'open') {
    actions.append(actionButton(reminder ? 'Edit reminder' : 'Add reminder', () => {
      if (plan.kind === 'book') editCareBookingReminder(record, task, reminder);
      else {
        $('#care-dialog').close();
        openPlannerReminder(task, reminder);
      }
    }, 'quiet'));
    actions.append(actionButton('Task details', () => {
      $('#care-dialog').close();
      openPlannerTask(task.id);
    }, 'quiet'));
  }
  const day = task?.due_on || plan.due_on;
  const dueLabel = plan.kind === 'dose' ? 'Give on ' : 'Care due ';
  const due = day ? dueLabel + careDate(day) : plan.due_month ? 'Around ' + routineMonth(plan.due_month) : 'No date set';
  careDialog(task?.title || record.service || routineLabels[record.category], element('p', due),
    ...(reminder ? [element('p', (plan.kind === 'book' ? 'Remind me to book on ' : 'Reminder · ') +
      plannerWhen(reminder.next_at, true), 'fine')] : []), actions);
}

function openCarePlannerTask(task, action = '') {
  const profile = careBoard?.profiles.find(item => item.id === task.profile_id);
  const record = profile?.routine_care.find(item => item.id === task.care_record_id);
  if (!record?.follow_up) return false;
  if (action === 'book') {
    careDialog('Mark booked', element('p', profile.name + ' · ' + task.title, 'fine'),
      careAppointmentForm(profile, {record}));
  } else openCareTask(profile, record, task, action === 'dose');
  return true;
}

function chooseCareProfile(title, callback) {
  if (!careBoard?.profiles.length) return;
  if (careBoard.profiles.length === 1) {
    callback(careBoard.profiles[0]);
    return;
  }
  const body = element('div', '', 'record-form care-fields');
  const field = plannerField(body, 'Profile', 'select', '', [
    ['', 'Choose a profile'], ...careBoard.profiles.map(profile => [profile.id, profile.name]),
  ]);
  const next = actionButton('Continue', () => {
    const profile = careBoard.profiles.find(item => item.id === field.value);
    if (profile) callback(profile);
  }, '');
  next.disabled = true;
  field.onchange = () => { next.disabled = !field.value; };
  body.append(next);
  careDialog(title, body);
}

function careAISettings(profile) {
  const ai = profile.ai_suggestions;
  const details = element('div', '', 'record-form');
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'status');
  const buttons = element('div', '', 'care-actions');
  const save = (button, enabled) => changeCare(
    button, careProfilePath(profile) + '/ai-suggestions', 'PUT', {enabled}, board => {
      $('#care-dialog').close();
      renderCare(board);
      $('#care-ai-settings')?.focus({preventScroll: true});
    }, feedback);
  if (ai.provider) {
    details.append(
      element('p', 'By enabling AI suggestions for this profile, you agree to let Care send relevant information to ' +
        ai.provider + ' for automatic reviews. This can include health details from care history, conditions, medications, tests and follow-ups. ' +
        'The profile name and full date of birth fields stay in Care.'),
      element('p', 'AI suggestions can be incomplete or wrong. Confirm care and timing with your healthcare provider or vet. ' +
        'You can turn off future reviews in AI settings.'),
    );
    if (!ai.enabled || ai.status === 'unavailable') {
      const enable = actionButton('Enable AI suggestions', () => save(enable, true));
      buttons.append(enable);
    }
  } else {
    details.append(element('p', 'A model connection for Care suggestions is unavailable.'));
  }
  if (ai.enabled) {
    const stop = actionButton('Turn off AI suggestions', () => save(stop, false), 'quiet');
    buttons.append(stop);
  }
  careDialog('AI suggestions for this profile', details, buttons, feedback);
}

function careSuggestions(board, profiles, profile, expanded) {
  const rows = profiles.flatMap(owner => owner.suggestions.map(item => {
    const actions = element('div', '', 'care-actions');
    actions.append(actionButton('Review', () => reviewCareSuggestion(owner, item), 'quiet'));
    const routine = item.ai ? null : routineSuggestionAction(owner, item);
    if (routine) actions.append(routine);
    const due = item.due_on ? careDate(item.due_on) : item.due_month ? 'Around ' + routineMonth(item.due_month) : '';
    const source = item.match ? 'Possible calendar match · ' + careDate(item.match.day) :
      routineEvidence(owner, item) || item.source;
    return careRow(item.title, [!profile && owner.name, source, !item.match && due].filter(Boolean).join(' · '), actions);
  }));
  const needsBasics = profile && profile.kind !== 'pet' &&
    ((!profile.birth_date && profile.age === null) || !profile.country);
  const ai = profile?.ai_suggestions;
  const empty = board.enabled && needsBasics && !ai?.enabled
    ? 'Add an age or date of birth and country to check the relevant guidance.'
    : 'No suggestions to review.';
  const section = careSection('Suggestions', rows, empty);
  const reviewStatuses = profiles.filter(owner => owner.ai_suggestions?.enabled)
    .map(owner => owner.ai_suggestions.status);
  const reviewing = reviewStatuses.includes('reviewing');
  const reviewComplete = reviewStatuses.length > 0 && reviewStatuses.every(status => status === 'ready');
  const hasAISuggestions = profiles.some(owner => owner.suggestions.some(item => item.ai));
  const canReview = profiles.some(owner => owner.ai_suggestions?.enabled &&
    owner.ai_suggestions.status !== 'unavailable');
  const refresh = actionButton('Refresh', () => {
    if (!canReview) {
      void loadCare('#care-refresh', true);
      return;
    }
    const path = profile ? careProfilePath(profile) + '/ai-review' : '/api/care/ai-review';
    void changeCare(refresh, path, 'POST', null, updated => {
      renderCare(updated);
      $('#care-refresh')?.focus({preventScroll: true});
      void loadPlanner().catch(() => {});
    }, $('#care-status'));
  }, 'quiet');
  refresh.id = 'care-refresh';
  if (profile && reviewing) refresh.disabled = true;
  let statusText = '';
  if (reviewing) statusText = 'Reviewing the latest Care information…';
  else if (reviewStatuses.includes('failed')) {
    statusText = 'Couldn’t refresh AI suggestions. Use Refresh to try again.';
  } else if (reviewStatuses.includes('unavailable')) {
    statusText = 'AI suggestions need a model connection. Check AI settings.';
  } else if (reviewComplete) {
    statusText = hasAISuggestions ? 'AI review complete.'
      : 'AI review complete. No new suggestions based on your Care records.';
  } else if (profile) statusText = 'AI suggestions are off.';
  if (!rows.length && reviewStatuses.length) section.lastChild.remove();
  const status = element('p', statusText, 'fine');
  status.setAttribute('role', 'status');
  const header = element('div', '', 'care-heading');
  if (profile) {
    const heading = section.firstElementChild;
    const actions = element('div', '', 'care-actions');
    if (ai?.enabled) actions.append(refresh);
    else {
      const enable = actionButton('Enable AI suggestions', () => careAISettings(profile));
      enable.id = 'care-ai-settings';
      actions.append(enable, refresh);
    }
    header.append(heading, actions);
    if (statusText) section.prepend(status);
    section.prepend(header);
    return section;
  }
  section.firstElementChild.remove();
  const disclosure = element('details', '', 'care-family-suggestions');
  disclosure.open = expanded;
  const summary = rows.length ? 'Suggestions · ' + rows.length
    : reviewComplete ? 'Suggestions · Nothing new from AI' : 'Suggestions';
  disclosure.append(element('summary', summary),
    refresh, ...(statusText ? [status] : []), ...section.children);
  section.append(disclosure);
  return section;
}

function careProfileDetails(profile, host) {
  const conditions = profile.conditions.map(item => careRow(item.name, [
    item.instructions, item.review_day && 'Review ' + careDate(item.review_day),
  ].filter(Boolean).join(' · ')));
  const medications = profile.medications.map(item => {
    const renewal = item.plan.repeats_remaining === 0;
    const followUp = profile.medication_tasks[item.id];
    const linked = followUp.task_id;
    const action = actionButton(linked ? 'View task' : renewal ? 'Add renewal task' : 'Add refill task',
      () => linked ? openPlannerTask(linked) : openCareFollowUpTask(profile, {
        title: followUp.title, due: item.plan.supply_end, suggestionId: followUp.suggestion_id,
        focus: '[data-care-medication="' + item.id + '"]',
      }), 'quiet');
    action.dataset.careMedication = item.id;
    if (linked) action.dataset.refillTask = linked;
    const row = careRow(item.name, [
      item.instructions,
      item.plan.supply_end && 'Supply runs out ' + careDate(item.plan.supply_end),
      item.plan.repeats_remaining !== null && item.plan.repeats_remaining + ' repeats left',
    ].filter(Boolean).join(' · '), action);
    if (linked) row.firstElementChild.append(element('p', renewal ? 'Renewal task added' : 'Refill task added',
      'fine care-medication-task-status'));
    return row;
  });
  const empty = status => ({none: 'None recorded.', unknown: 'Not sure yet.'}[status] || 'No details added.');
  host.append(routineHistorySection(profile),
    careSection('Conditions', conditions, empty(profile.condition_status)),
    careSection('Medications', medications, empty(profile.medication_status)));
}

function renderCare(board, message = '') {
  careBoard = board;
  $('#care-workspace').hidden = false;
  $('#care-status').textContent = message;
  const host = $('#care-content');
  const formerPlanner = $('#care-planner');
  const formerFilter = formerPlanner?.dataset.profile;
  const plannerView = formerPlanner?.dataset.careView;
  const openTaskGroups = [...host.querySelectorAll('#care-planner details[open][data-task-group]')]
    .map(group => group.dataset.taskGroup);
  const appointmentsOpen = Boolean(host.querySelector('.care-appointments details[open]'));
  const suggestionsOpen = Boolean(host.querySelector('.care-family-suggestions[open]'));
  host.replaceChildren();
  syncCareAddAction();
  if (!board.profiles.length) {
    careProfile = null;
    host.append(
      element('h2', 'Who would you like to keep track of?'),
      element('p', 'Add yourself, a family member, or a pet. You can start with just a name.', 'muted'),
      actionButton('Add profile', () => editCareProfile(), 'care-first-add'),
    );
    return;
  }

  const profile = board.profiles.find(item => item.id === careProfile);
  careProfile = profile?.id || null;
  const profiles = profile ? [profile] : board.profiles;
  const filterKey = careProfile || '';
  const header = element('div', '', 'care-heading');
  const details = element('div');
  details.append(element('h2', profile?.name || 'Family care'));
  const demographics = profile && [profile.age !== null ? profile.age + ' years' : '',
    profile.birth_date ? 'Born ' + careDate(profile.birth_date) : '',
    profile.region_name, profile.country_name].filter(Boolean);
  if (demographics?.length) details.append(element('p', demographics.join(' · '), 'fine'));
  const profileActions = element('div', '', 'care-actions care-profile-actions');
  const filter = plannerField(profileActions, 'Profile', 'select', filterKey, [
    ['', 'All profiles'], ...board.profiles.map(item => [item.id, item.name]),
  ]);
  filter.id = 'care-profile-filter';
  filter.onchange = () => {
    careProfile = filter.value || null;
    renderCare(careBoard);
    $('#care-profile-filter').focus({preventScroll: true});
  };
  if (profile) profileActions.append(actionButton('Edit profile', () => editCareProfile(profile), 'quiet'));
  if (profile?.ai_suggestions?.enabled) {
    const settings = actionButton('AI settings', () => careAISettings(profile), 'quiet');
    settings.id = 'care-ai-settings';
    profileActions.append(settings);
  }
  const log = actionButton('Log care', () => {
    if (profile) editRoutineCare(profile);
    else chooseCareProfile('Log care', owner => editRoutineCare(owner));
  }, '');
  log.id = 'care-log-routine';
  profileActions.append(log);
  header.append(details, profileActions);

  const coverage = element('div', '', 'care-coverage');
  const copy = element('div');
  copy.append(
    element('h3', board.enabled ? 'Built-in preventive checks are on' : 'Built-in preventive checks are off'),
    element('p', 'Applies to profiles without AI suggestions enabled.', 'fine'),
  );
  const toggle = actionButton(board.enabled ? 'Pause' : 'Enable checks', () => {
    changeCare(toggle, '/api/care/settings', 'PUT', {enabled: !board.enabled}, updated => {
      renderCare(updated, updated.enabled ? 'Preventive checks enabled.' : 'Preventive checks paused.');
      $('#care-coverage-toggle').focus();
    }, $('#care-status'));
  });
  toggle.id = 'care-coverage-toggle';
  coverage.append(copy, toggle);

  const plannerHost = element('div');
  plannerHost.id = 'care-planner';
  plannerHost.dataset.profile = filterKey;
  if (plannerView) plannerHost.dataset.careView = plannerView;
  if (formerFilter === filterKey) plannerHost.dataset.openTaskGroups = JSON.stringify(openTaskGroups);
  const work = element('div', '', 'care-work-grid');
  const agenda = element('div', '', 'care-agenda');
  agenda.append(careAppointmentsSection(profiles, formerFilter === filterKey && appointmentsOpen, !profile),
    careSuggestions(board, profiles, profile, suggestionsOpen));
  work.append(plannerHost, agenda);
  host.append(header, work);
  if (profile) careProfileDetails(profile, host);
  const reminders = profiles.flatMap(owner => owner.reminders.map(item =>
    careRow(item.title, [!profile && owner.name, careDate(item.day)].filter(Boolean).join(' · '),
      actionButton('Mark handled', () => reviewCareSuggestion(owner, item, true), 'quiet'))));
  if (reminders.length) host.append(careSection('Reminders set', reminders, ''));
  host.append(coverage);
  renderCarePlanner();
  pollCareReviews();
}

function renderCarePlanner() {
  if (!careBoard?.profiles.length) return;
  const profile = careBoard.profiles.find(item => item.id === careProfile);
  plannerWorkPanel($('#care-planner'), {section: 'care', profile});
}

function openCareFollowUpTask(profile, {title, due, suggestionId, focus}) {
  openPlannerTaskEditor({profile, section: 'care', title, due, careSuggestion: suggestionId,
    onSave: task => void loadCare(focus || '[data-planner-task="' + task.id + '"]')});
}

function careDialog(title, ...content) {
  const dialog = $('#care-dialog');
  $('#care-dialog-title').textContent = title;
  $('#care-dialog-content').replaceChildren(...content);
  if (!dialog.open) dialog.showModal();
  const editor = [...dialog.querySelectorAll('input:not(:disabled), select:not(:disabled), button')]
    .find(control => control.offsetParent && control.closest('form, .routine-booking-options'));
  editor?.focus();
}

function reviewCareSuggestion(profile, suggestion, accepted = false) {
  const notes = element('p', accepted ? 'Record whether you’ve taken care of this.' : suggestion.reason);
  const source = element('p', '', 'fine');
  if (suggestion.source_url) {
    const link = element('a', suggestion.source);
    link.href = suggestion.source_url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    source.append(link);
  } else source.textContent = suggestion.source || '';
  const evidence = suggestion.match
    ? element('p', 'Possible booking: ' + suggestion.match.title + ' · ' + careDate(suggestion.match.day), 'fine')
    : element('p', '', 'fine');
  const recent = element('p', routineEvidence(profile, suggestion), 'fine');
  recent.hidden = !recent.textContent;
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'status');
  const actions = element('div', '', 'care-actions');
  const path = '/api/care/profiles/' + profile.id + '/suggestions/' + suggestion.id;
  const decide = (button, action, fields = {}) => {
    changeCare(button, path, 'POST', {action, ...fields}, board => {
      $('#care-dialog').close();
      renderCare(board, {
        remind: 'Private reminder added to Events.',
        handled: 'Marked as handled.',
        dismiss: 'Suggestion dismissed.',
      }[action]);
      $('#care-content button')?.focus();
      if (action === 'remind') void refresh().catch(error => notice(error.message));
    }, feedback);
  };
  const chooseDate = action => {
    const body = element('div', '', 'record-form care-decision');
    const reminder = action === 'remind';
    const label = element('label', reminder ? 'Remind me on' : 'Date care was completed, if known');
    const day = document.createElement('input');
    day.type = 'date';
    if (reminder) {
      day.required = true;
      day.min = inHouseholdDay();
      if (suggestion.due_on >= day.min) day.value = suggestion.due_on;
    } else day.max = inHouseholdDay();
    label.append(day);
    const save = actionButton(reminder ? 'Save reminder' : 'Mark handled', () => {
      if (!day.reportValidity()) return;
      decide(save, action, {[reminder ? 'reminder_day' : 'completed_on']: day.value || null});
    }, '');
    body.append(label);
    if (reminder) body.append(element('p', '9 am in your household timezone · Only me', 'fine'));
    body.append(save);
    actions.replaceChildren(body);
    day.focus();
  };
  if (!accepted) {
    actions.append(
      actionButton('Add private task', () => {
        $('#care-dialog').close();
        const followUp = profile.medication_tasks[suggestion.medication_id];
        openCareFollowUpTask(profile, {title: followUp?.title || suggestion.title,
          due: suggestion.due_on, suggestionId: suggestion.id});
      }, ''),
      routineSuggestionAction(profile, suggestion) || actionButton('Already handled', () => chooseDate('handled')),
    );
    if (suggestion.can_book) actions.append(actionButton('Already booked', () => {
      const record = profile.routine_care.find(entry => entry.id === suggestion.routine_record_id);
      careDialog('Record booked appointment', careAppointmentForm(profile, record ? {record} : {suggestion}));
    }, 'quiet'));
    const dismiss = actionButton('Dismiss', () => decide(dismiss, 'dismiss'));
    actions.append(dismiss);
  }
  careDialog(suggestion.title, notes, source, evidence, recent, actions, feedback);
  if (accepted) chooseDate('handled');
}

const careLocationChoices = new Map();

function locationChoices(country = '') {
  if (!careLocationChoices.has(country)) {
    const path = '/api/care/locations' + (country ? '?country=' + encodeURIComponent(country) : '');
    careLocationChoices.set(country, api(path).catch(error => {
      careLocationChoices.delete(country);
      throw error;
    }));
  }
  return careLocationChoices.get(country);
}

function selectCareLocations(form, previous) {
  const country = form.elements.country;
  const region = form.elements.region;
  const label = form.querySelector('[data-region-label]');
  const guidance = form.querySelector('[data-guidance]');
  const retained = previous?.country || '';
  const retainOption = (field, value, display) => {
    if (value && !Array.from(field.options).some(option => option.value === value)) {
      field.add(new Option(display || value, value));
    }
    field.value = value;
  };
  retainOption(country, retained, previous?.country_name);
  retainOption(region, previous?.region || '', previous?.region_name);
  const chooseRegion = async (saved = '') => {
    const code = country.value;
    label.textContent = code === 'CA' ? 'Province or territory'
      : code === 'AU' ? 'State or territory' : 'State, province or territory';
    const guidanceMessage = code === 'AU'
      ? 'Care uses Australian guidance. Your state or territory is saved for future local guidance.'
      : code === 'NZ' ? 'Care uses the New Zealand national schedule for childhood immunisation.'
        : code === 'CA' ? 'You can save Canada as your preference. Canadian guidance is not yet available.'
        : code ? 'You can save this preference. Guidance for this country is not yet available.'
        : 'Choose which country’s guidance you want Care to use.';
    guidance.textContent = guidanceMessage;
    region.replaceChildren(new Option('Choose a region', ''));
    retainOption(region, saved, previous?.region_name);
    region.disabled = true;
    if (!code || code === 'other') return;
    try {
      const options = await locationChoices(code);
      if (country.value !== code || !form.isConnected) return;
      region.replaceChildren(new Option(options.length ? 'Choose a region' : 'No regions listed', ''));
      for (const option of options) region.add(new Option(option.name, option.code));
      const normalized = saved.toLowerCase();
      const match = options.find(option => [option.code, option.code.split('-', 2)[1], option.name]
        .some(value => value.toLowerCase() === normalized));
      retainOption(region, match?.code || saved, previous?.region_name);
      region.disabled = !options.length && !saved;
    } catch (error) {
      if (form.isConnected && country.value === code) guidance.textContent = error.message;
    }
  };
  country.onchange = () => { void chooseRegion(); };
  void chooseRegion(previous?.region || '');
  locationChoices().then(options => {
    if (!form.isConnected) return;
    const value = country.value;
    country.replaceChildren(new Option('Choose a country', ''));
    for (const option of options) country.add(new Option(option.name, option.code));
    retainOption(country, value, previous?.country_name);
  }).catch(error => {
    if (form.isConnected) guidance.textContent = error.message;
  });
}

function careDaysBetween(start, end) {
  return (Date.parse(end) - Date.parse(start)) / 86_400_000;
}

function legacyDaysPerRepeat(record) {
  if (!record.supply_length) return null;
  if (record.supply_unit === 'months') {
    const end = record.plan?.supply_end;
    return record.last_collection && end ? careDaysBetween(record.last_collection, end) : null;
  }
  return record.supply_length * (record.supply_unit === 'weeks' ? 7 : 1);
}

function bindMedication(row, record) {
  const field = name => row.querySelector('[data-field="' + name + '"]');
  const part = name => row.querySelector('[data-' + name + ']');
  const amount = input => input.validity.valid && input.value !== '' ? input.valueAsNumber : null;
  const today = inHouseholdDay();
  const perRepeat = field('days_per_repeat');
  const onHand = part('supply-days');
  const remaining = field('repeats_remaining');
  const log = part('log');
  const collection = part('collection');
  const collected = part('collected');
  const status = part('log-status');

  row.dataset.supplyEnd = record.plan?.supply_end || '';
  perRepeat.value = (Object.hasOwn(record, 'days_per_repeat') ? record.days_per_repeat
    : legacyDaysPerRepeat(record)) ?? '';
  onHand.max = careDaysBetween(today, '9999-12-31');
  onHand.value = row.dataset.supplyEnd ? Math.max(0, careDaysBetween(today, row.dataset.supplyEnd)) : '';
  remaining.value = record.plan?.repeats_remaining ?? '';

  function showCollection(show) {
    collection.hidden = !show;
    collected.disabled = !show;
    log.setAttribute('aria-expanded', String(show));
    collected.setCustomValidity('');
    if (show) {
      collected.value = '1';
      collected.focus();
    }
  }

  function updateEstimate() {
    const end = row.dataset.supplyEnd;
    const repeats = amount(remaining);
    part('supply-end').textContent = end === today ? 'Today' : end ? careDate(end) : 'Unknown';
    part('next-step').textContent = repeats === 0 ? 'Plan a prescription renewal' :
      !end ? 'Enter days left to estimate the next refill' :
      repeats === null ? 'Confirm how many repeats are left' : 'Plan the next refill';
    log.disabled = amount(perRepeat) === null || amount(onHand) === null || repeats === 0
      || !remaining.validity.valid;
    if (log.disabled && !collection.hidden) showCollection(false);
  }

  function setSupplyEnd() {
    const days = amount(onHand);
    row.dataset.supplyEnd = days === null ? '' : plannerShift(today, days);
  }

  for (const input of [perRepeat, onHand, remaining]) {
    input.addEventListener('input', () => {
      if (input === onHand) setSupplyEnd();
      status.textContent = '';
      collected.setCustomValidity('');
      updateEstimate();
    });
  }

  function recordCollection() {
    const count = amount(collected);
    const repeats = amount(remaining);
    const days = amount(onHand) + count * amount(perRepeat);
    if (count === null) {
      if (collected.value === '') collected.setCustomValidity('Enter how many repeats you collected.');
    } else if (repeats !== null && count > repeats) {
      collected.setCustomValidity('Enter a number no greater than the repeats you have left.');
    } else if (days > Number(onHand.max)) {
      collected.setCustomValidity('Check the quantity and days covered by one repeat.');
    }
    if (!collected.reportValidity()) return;

    onHand.value = days;
    if (repeats !== null) remaining.value = repeats - count;
    setSupplyEnd();
    showCollection(false);
    updateEstimate();
    status.textContent = count + (count === 1 ? ' repeat added' : ' repeats added') +
      ' to your current supply. Save profile to keep this change.';
    (log.disabled ? remaining : log).focus();
  }

  log.onclick = () => {
    status.textContent = '';
    showCollection(true);
  };
  part('cancel-collection').onclick = () => {
    showCollection(false);
    log.focus();
  };
  part('record-collection').onclick = recordCollection;
  collected.oninput = () => collected.setCustomValidity('');
  collected.onkeydown = event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      recordCollection();
    }
  };
  updateEstimate();
}

function editCareProfile(previous) {
  const host = $('#care-content');
  const form = $('#care-profile-template').content.firstElementChild.cloneNode(true);
  const id = previous?.id || crypto.randomUUID();
  const textFields = ['name', 'kind', 'country', 'region', 'alias', 'species', 'lifestyle',
    'condition_status', 'medication_status'];
  for (const key of [...textFields, 'birth_date']) {
    form.elements[key].value = previous?.[key] ?? '';
  }
  const previousKind = previous?.kind;
  form.elements.kind.value = previousKind === 'adult' || previousKind === 'child' ? 'family'
    : previousKind || (careBoard.profiles.some(profile => profile.kind === 'self') ? 'family' : 'self');
  const birthDate = form.elements.birth_date;
  const today = inHouseholdDay();
  birthDate.max = today;
  const [year, month, day] = today.split('-').map(Number);
  const ageFeedback = form.querySelector('#care-age-feedback');
  const draft = [];
  const recent = form.querySelector('[data-routine-draft]');
  const addRecent = recent.querySelector('[data-log-recent]');
  const draftRecords = recent.querySelector('[data-draft-records]');
  const showDraft = () => {
    draftRecords.replaceChildren(...draft.map((entry, index) => routineRow(entry,
      actionButton('Remove', () => {
        draft.splice(index, 1);
        showDraft();
        addRecent.focus();
      }, 'quiet'))));
    addRecent.disabled = draft.length >= 10;
  };
  recent.hidden = Boolean(previous);
  addRecent.onclick = () => editRoutineCare({kind: form.elements.kind.value}, {onDraft: entry => {
    draft.push(entry);
    showDraft();
  }});
  const updateAge = () => {
    const kind = form.elements.kind.value;
    ageFeedback.hidden = kind === 'pet';
    if (ageFeedback.hidden) return;
    if (!birthDate.value || !birthDate.validity.valid) {
      ageFeedback.textContent = 'Add a birth date for age-based suggestions.';
      return;
    }
    const [birthYear, birthMonth, birthDay] = birthDate.value.split('-').map(Number);
    const months = (year - birthYear) * 12 + month - birthMonth - Number(day < birthDay);
    const years = Math.floor(months / 12);
    const age = months < 24 ? `${months} ${months === 1 ? 'month' : 'months'} old` : `${years} years old`;
    ageFeedback.textContent = kind === 'family' ? `${years < 18 ? 'Child' : 'Adult'} · ${age}` : age;
  };
  const pets = form.querySelector('[data-pet-fields]');
  const updateType = () => {
    pets.hidden = form.elements.kind.value !== 'pet';
    form.elements.species.required = !pets.hidden;
    updateAge();
  };
  form.elements.kind.onchange = updateType;
  birthDate.oninput = updateAge;
  updateType();

  const recordGroups = [['condition', 'conditions'], ['medication', 'medications']];
  for (const [kind, collection] of recordGroups) {
    const group = form.querySelector('[data-' + collection + ']');
    const add = form.querySelector('[data-add-' + kind + ']');
    const status = form.elements[kind + '_status'];
    const limit = () => { add.disabled = group.children.length >= 10; };
    const insert = (record = {}) => {
      const template = kind === 'condition' ? '#care-entry-template' : '#care-medication-template';
      const row = $(template).content.firstElementChild.cloneNode(true);
      row.dataset.id = record.id || crypto.randomUUID();
      if (kind === 'condition') row.querySelector('legend').textContent = 'Condition';
      for (const input of row.querySelectorAll('[data-field]')) input.value = record[input.dataset.field] ?? '';
      if (kind === 'medication') bindMedication(row, record);
      row.querySelector('[data-remove]').onclick = () => {
        row.remove();
        limit();
        add.focus();
      };
      group.append(row);
      limit();
      return row;
    };
    previous?.[collection].forEach(insert);
    status.onchange = () => {
      // Keep entries in the form until Save in case this was an accidental choice.
      const skip = status.value !== '';
      group.hidden = add.hidden = skip;
      for (const row of group.children) row.disabled = skip;
    };
    status.onchange();
    add.onclick = () => insert().querySelector('input').focus();
  }
  const title = element('h2', previous ? 'Edit ' + previous.name : 'Add family profile');
  const feedback = form.querySelector('[data-feedback]');
  form.onsubmit = event => {
    event.preventDefault();
    const data = Object.fromEntries(textFields.map(key => [key, form.elements[key].value.trim()]));
    data.birth_date = form.elements.birth_date.value || null;
    if (previous) data.expected_revision = previous.revision;
    else data.routine_care = draft;
    for (const [kind, collection] of recordGroups) {
      const group = form.querySelector('[data-' + collection + ']');
      data[collection] = data[kind + '_status'] ? [] : Array.from(group.children, row => {
        const entry = {id: row.dataset.id};
        for (const input of row.querySelectorAll('[data-field]')) {
          if (input.disabled) continue;
          const value = input.value.trim();
          entry[input.dataset.field] = input.type === 'number' ? (value === '' ? null : Number(value))
            : input.type === 'date' ? value || null : value;
        }
        if (kind === 'medication') entry.supply_end_on = row.dataset.supplyEnd || null;
        return entry;
      });
    }
    changeCare(event.submitter, '/api/care/profiles/' + id, 'PUT', data, board => {
      careProfile = id;
      renderCare(board, 'Profile saved.');
      if (previous) $('#care-content .care-heading button')?.focus();
      else focusCareAddAction();
      if (draft.some(entry => entry.remind)) void refresh().catch(error => notice(error.message));
    }, feedback);
  };
  form.querySelector('[data-cancel]').onclick = () => {
    renderCare(careBoard);
    if (previous) $('#care-content .care-heading button')?.focus();
    else focusCareAddAction();
  };
  const remove = form.querySelector('[data-delete]');
  remove.hidden = !previous;
  remove.onclick = () => {
    const message = element('p', 'This deletes the private profile and cancels its open Care tasks and reminders.');
    const error = element('p', '', 'fine');
    error.setAttribute('role', 'status');
    const confirm = actionButton('Delete profile', () => {
      changeCare(confirm, '/api/care/profiles/' + id, 'DELETE', null, board => {
        $('#care-dialog').close();
        renderCare(board, 'Profile deleted.');
        void loadPlanner().catch(error => notice(error.message));
        focusCareAddAction();
      }, error);
    }, '');
    careDialog('Delete ' + previous.name + '?', message, confirm, error);
  };
  host.replaceChildren(title, form);
  syncCareAddAction();
  selectCareLocations(form, previous);
  form.elements.name.focus();
}

function bindCare() {
  $('#care-add').onclick = () => editCareProfile();
  $('#care-dialog-close').onclick = () => $('#care-dialog').close();
}
