// Planner keeps calendar dates, task deadlines and reminder delivery schedules separate.
const plannerSections = {
  events: 'Events', care: 'Health', home: 'Home admin', meals: 'Meals',
  shopping: 'Shopping', stock: 'Stock & supplies',
};
const plannerRepeats = {once: 'Once', daily: 'Daily', weekly: 'Weekly', monthly: 'Monthly'};
let plannerData = null;
let plannerLegacy = [];
let plannerTab = 'calendar';
let plannerList = '';
let plannerPrivateChat = false;
let plannerDialogTask = null;
let plannerRenderKey = '';

function invalidatePlanner() {
  plannerData = null;
  plannerLegacy = [];
  plannerPrivateChat = false;
  plannerDialogTask = null;
  plannerList = '';
  plannerRenderKey = '';
  $('#planner-dialog').close();
  $('#planner-dialog-body').replaceChildren();
  $('#planner-lists').replaceChildren();
  $('#category-planner').replaceChildren();
}

function clearPlanner() {
  invalidatePlanner();
  plannerTab = 'calendar';
  for (const section of ['meals', 'shopping', 'stock']) {
    delete $('#category-planner').dataset[section + 'View'];
  }
}

function readPlanner(data, legacy, privateChat = plannerPrivateChat) {
  plannerData = data;
  plannerPrivateChat = privateChat;
  plannerLegacy = legacy.map(task => ({
    ...task, legacy: true,
    section: task.personal ? 'care' : 'events', list_name: task.personal ? 'Health' : 'Events',
    due_on: task.holiday_occurrence ? inHouseholdDay(task.due_at) : null,
    checklist: [], reminders: task.notified_at ? [] : [{
      id: task.id, next_at: task.due_at, repeat: 'once', legacy: true,
    }],
  }));
}

function plannerVisibility(record) {
  if (record.personal || (record.section === 'care' && record.private)) return 'Only me';
  return record.private ? 'Chat participants' : 'Household';
}

function plannerCalendarEvents() {
  return plannerData?.events || [];
}

function plannerCalendarHolidays() {
  return plannerData?.holidays || [];
}

function plannerTask(id) {
  return plannerData?.tasks.find(task => task.id === id) || plannerLegacy.find(task => task.id === id);
}

function allPlannerTasks() {
  return [...(plannerData?.tasks || []), ...plannerLegacy];
}

function plannerListChoices(section = '', owner = conversation, allowPrivate = true) {
  if (!plannerData) return [];
  const lists = plannerData.lists.filter(list => (!section || list.section === section) &&
    (list.conversation_id === owner || (allowPrivate && list.section === 'care' && list.private)));
  for (const [key, name] of Object.entries(plannerSections)) {
    if ((section && key !== section) || (key === 'care' && !me.user_id) ||
        lists.some(list => list.section === key && list.is_default)) continue;
    lists.push({id: key, name, section: key, defaults: plannerData.defaults[key], is_default: true});
  }
  return lists;
}

function plannerPersonChoices() {
  return [['', 'Choose a person'], ...(eventBoard?.people || []).map(person => [person.id, person.name])];
}

function plannerLocal(timestamp) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: me.timezone, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).formatToParts(new Date(timestamp));
  const values = Object.fromEntries(parts.map(({type, value}) => [type, value]));
  return `${values.year}-${values.month}-${values.day}T${values.hour}:${values.minute}`;
}

function plannerWhen(value, includeYear = false) {
  return new Date(value).toLocaleString([], {
    timeZone: me.timezone, day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
    ...(includeYear ? {year: 'numeric'} : {}),
  });
}

function plannerShift(day, amount, unit = 'days') {
  const date = new Date(day + 'T12:00:00Z');
  if (unit === 'months') {
    const original = date.getUTCDate();
    date.setUTCDate(1);
    date.setUTCMonth(date.getUTCMonth() + amount);
    const last = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate();
    date.setUTCDate(Math.min(original, last));
  } else date.setUTCDate(date.getUTCDate() + amount * (unit === 'weeks' ? 7 : 1));
  return date.toISOString().slice(0, 10);
}

function plannerDialog(title, body, taskId = null) {
  plannerDialogTask = taskId;
  $('#planner-dialog-title').textContent = title;
  $('#planner-dialog-body').replaceChildren(body);
  if (!$('#planner-dialog').open) $('#planner-dialog').showModal();
}

async function loadPlanner() {
  const owner = me;
  const selected = conversation;
  const [data, legacy] = await Promise.all([api('/api/planner'), api('/api/tasks')]);
  if (owner !== me || selected !== conversation) return;
  readPlanner(data, legacy);
  renderPlanner();
  renderCalendar();
  renderOccasionSteps();
}

async function plannerMutation(path, method, data, feedback, callback) {
  try {
    const result = await api(path, {method, body: JSON.stringify(data)});
    await loadPlanner().catch(error => notice(error.message));
    callback?.(result);
  } catch (error) {
    if (feedback) feedback.textContent = error.message;
    else notice(error.message);
  }
}

function plannerForm(submitLabel, submit) {
  const form = element('form', '', 'record-form planner-form');
  const feedback = element('p', '', 'fine');
  feedback.setAttribute('role', 'status');
  const save = element('button', submitLabel);
  save.type = 'submit';
  form.onsubmit = async event => {
    event.preventDefault();
    feedback.textContent = '';
    save.disabled = true;
    try { await submit(feedback); }
    finally { save.disabled = false; }
  };
  return {form, finish: () => form.append(save, feedback)};
}

function plannerField(host, text, type, value = '', choices = []) {
  const label = element('label', text);
  const input = element(type === 'select' ? 'select' : 'input');
  input.setAttribute('aria-label', text);
  if (type === 'select') input.append(...choices.map(([key, title]) => new Option(title, key)));
  else input.type = type;
  if (type === 'checkbox') {
    label.className = 'planner-check';
    input.checked = value;
    label.prepend(input);
  } else {
    input.value = value ?? '';
    label.append(input);
  }
  host.append(label);
  return input;
}

function plannerSchedule(host, selected, due) {
  const first = plannerField(host, 'First reminder · ' + me.timezone, 'datetime-local', selected?.first_at || '');
  const repeat = plannerField(host, 'Repeat while the task is open', 'select', selected?.repeat || 'once', Object.entries(plannerRepeats));
  const end = plannerField(host, 'Stop repeating after · optional', 'date', selected?.end_on);
  const onDue = plannerField(host, 'Also remind me on the task due date', 'checkbox', selected?.on_due || false);
  const sync = enabled => {
    first.disabled = repeat.disabled = !enabled;
    first.required = enabled;
    end.disabled = end.parentElement.hidden = !enabled || repeat.value === 'once';
    end.min = first.value.slice(0, 10);
    onDue.disabled = onDue.parentElement.hidden = end.disabled || !due();
  };
  repeat.addEventListener('change', () => sync(true));
  first.addEventListener('change', () => sync(true));
  sync(true);
  return {first, repeat, end, onDue, sync, value: () => ({
    first_at: first.value, repeat: repeat.value, end_on: end.disabled ? null : end.value || null,
    on_due: !onDue.disabled && onDue.checked,
  })};
}

function plannerDueSchedule(host, due, selected = null) {
  const today = inHouseholdDay();
  const savedDay = selected?.first_at.slice(0, 10);
  const anchored = !selected || selected.on_due || savedDay === due();
  const hasEarlier = savedDay && !selected.due_only && savedDay < due() &&
    selected.first_at.slice(0, 16) > plannerLocal(new Date());
  const onDue = plannerField(host, 'Remind me on the due date', 'checkbox', anchored);
  const earlier = plannerField(host, 'Remind me before the due date', 'checkbox', Boolean(hasEarlier));
  const earlyDay = plannerField(host, 'Earlier reminder date', 'date', earlier.checked ? savedDay : '');
  const time = plannerField(host, 'Remind me at', 'time', selected?.first_at.slice(11, 16) || '09:00');
  let timeChosen = Boolean(selected);
  time.addEventListener('input', () => { timeChosen = true; });
  const preview = element('p', '', 'fine');
  preview.setAttribute('aria-live', 'polite');
  host.append(preview);

  const settings = () => ({
    onDue: !onDue.disabled && onDue.checked,
    earlier: !earlyDay.disabled ? earlyDay.value : '',
    time: time.value,
  });
  const update = (enabled = true) => {
    const day = due();
    const available = enabled && Boolean(day) && day >= today;
    onDue.disabled = !available;
    earlier.disabled = !available || day <= today;
    earlyDay.disabled = earlyDay.parentElement.hidden = earlier.disabled || !earlier.checked;
    earlyDay.required = !earlyDay.disabled;
    earlyDay.min = today;
    earlyDay.max = day ? plannerShift(day, -1) : '';
    if (!timeChosen) {
      const next = plannerLocal(new Date(Date.now() + 60000));
      const nextTime = next.slice(11, 16);
      time.value = day === today && next.slice(0, 10) === today && nextTime > '09:00' ? nextTime : '09:00';
    }
    const choices = settings();
    time.disabled = !available || (!choices.onDue && (earlier.disabled || !earlier.checked));
    time.required = !time.disabled;
    const dates = [choices.earlier, choices.onDue ? day : ''].filter(Boolean);
    preview.textContent = !enabled ? '' : !day ? 'Set a task due date to schedule a reminder.' :
      time.disabled ? 'No reminders scheduled.' : dates.length && time.value ?
        dates.map(value => dateLabel(value, {day: 'numeric', month: 'short', year: 'numeric'}) + ' at ' + time.value).join(' · ') :
        'Choose a date and time for the reminder.';
  };
  host.addEventListener('input', () => update());
  host.addEventListener('change', () => update());
  return {update, settings, value: () => {
    const {onDue, earlier: day, time: clock} = settings();
    if (!onDue && !day) return null;
    return {
      first_at: (day || due()) + 'T' + clock, repeat: 'once', on_due: onDue,
      due_only: onDue && !day,
    };
  }};
}

function useDueReminderEditor(task, reminder) {
  if (task.legacy || !task.due_on || task.due_on < inHouseholdDay()) return false;
  return !reminder || reminder.due_only ||
    (reminder.repeat === 'once' && reminder.first_at.slice(0, 10) <= task.due_on);
}

function openPlannerDueReminder(task, reminder) {
  const request = reminder ? null : crypto.randomUUID();
  const path = reminderPath(task, reminder);
  const {form, finish} = plannerForm('Save reminder', feedback => {
    const schedule = timing.value();
    if (!schedule && !reminder) {
      $('#planner-dialog').close();
      openPlannerTask(task.id);
      return;
    }
    return plannerMutation(schedule ? path : path + '/action', schedule && reminder ? 'PUT' : 'POST',
      schedule ? {...schedule, id: request} : {action: 'stop'}, feedback, () => {
        $('#planner-dialog').close();
        openPlannerTask(task.id);
      });
  });
  form.append(element('p', task.title + ' · Due ' + dateLabel(task.due_on, {
    day: 'numeric', month: 'short', year: 'numeric',
  }), 'fine'));
  const timing = plannerDueSchedule(form, () => task.due_on, reminder);
  timing.update();
  finish();
  form.append(actionButton('Custom schedule', () => openPlannerReminder(task, reminder, true), 'quiet'));
  plannerDialog(reminder ? 'Edit reminder' : 'Add reminder', form);
}

function openPlannerTaskEditor(options = {}) {
  if (!plannerData) return;
  const {existing, profile, parent, step, onSave} = options;
  const owner = existing?.conversation_id || parent?.conversation_id || options.conversation || conversation;
  const section = existing?.section || profile && 'care' || parent?.section || options.section || '';
  const choices = plannerListChoices(section, owner, !existing || existing.section === 'care');
  if (options.private && section !== 'care') {
    const privateChoices = choices.filter(list => list.private && list.conversation_id === owner);
    choices.splice(0, choices.length, ...privateChoices, {id: section, name: plannerSections[section],
      section, defaults: plannerData.defaults[section]});
  }
  const listId = existing?.list_id || parent?.list_id || options.list ||
    choices.find(item => item.is_default && item.section === (section || 'home'))?.id || choices[0]?.id;
  if (existing || parent) {
    const sameChat = choices.filter(list => list.conversation_id === owner ||
      (list.id === listId && list.is_default));
    choices.splice(0, choices.length, ...sameChat);
  }
  const id = existing?.id || crypto.randomUUID();
  const {form, finish} = plannerForm('Save task', feedback => {
    const selected = choices.find(item => item.id === list.value);
    if (!selected) { feedback.textContent = 'Choose a list.'; return; }
    const dueOn = due.value || null;
    const dueReminder = mode?.value === 'due' ? dueTiming.value() : null;
    const reminderMode = mode?.value === 'due' ? (dueReminder ? 'custom' : 'none') : mode?.value || 'none';
    const value = {
      id, conversation_id: owner, title: title.value, section: selected.section,
      list_id: selected.id.length === 36 ? selected.id : null, due_on: dueOn,
      person_id: person.disabled ? null : person.value || null, revision: existing?.revision || 0,
      profile_id: profile?.id || existing?.profile_id || parent?.profile_id || null,
      parent_id: parent?.id || null, step_id: step?.id || null,
      event_kind: existing?.event_kind || options.eventKind || parent?.event_kind || null,
      event_id: existing?.event_id || options.eventId || parent?.event_id || null,
      event_day: existing?.event_day || options.eventDay || parent?.event_day || null,
      private: options.private || false,
      reminder_mode: reminderMode,
      schedule: mode?.value === 'custom' ? schedule.value() : dueReminder,
      reminder_date: mode?.value === 'default' && !dueOn ? schedule.first.value.slice(0, 10) || null : null,
      care_suggestion_id: options.careSuggestion || null,
      appointment_suggestion_id: options.appointmentSuggestion || null,
      recheck_month: options.recheckMonth || null,
    };
    return plannerMutation('/api/planner/tasks', 'PUT', value, feedback, task => {
      $('#planner-dialog').close();
      notice(existing ? 'Task updated.' : 'Task added.');
      onSave?.(task);
      if (existing || parent) openPlannerTask(existing?.id || parent.id);
    });
  });
  const title = plannerField(form, 'Task', 'text', existing?.title || options.title || step?.title || '');
  title.required = true;
  title.maxLength = 240;
  const list = plannerField(form, 'List', 'select', listId, choices.map(item => [item.id, item.name]));
  const person = plannerField(form, 'Who it’s for', 'select', existing?.person_id || options.person || step?.person_id, plannerPersonChoices());
  const due = plannerField(form, 'Task due date · optional', 'date', existing?.due_on || options.due);
  if (profile) form.append(element('p', profile.name + ' · Only me', 'fine'));
  if (options.recheckMonth) form.append(element('p', 'Vet recheck month · ' + options.recheckMonth, 'fine'));
  let suggestReminderMode = !options.schedule;
  const mode = existing ? null : plannerField(form, 'Reminder', 'select', options.schedule ? 'custom' : 'default',
    [['due', 'Due date reminders'], ['default', 'Use list default'], ['custom', 'Custom schedule'], ['none', 'No reminder']]);
  const scheduleHost = element('div', '', 'planner-form-fields');
  const help = element('p', '', 'fine');
  scheduleHost.append(help);
  const schedule = mode && plannerSchedule(scheduleHost, options.schedule, () => due.value);
  const dueHost = element('div', '', 'planner-form-fields');
  const dueTiming = mode && plannerDueSchedule(dueHost, () => due.value);
  if (mode) form.append(dueHost, scheduleHost);
  const sync = () => {
    const selected = choices.find(item => item.id === list.value);
    person.disabled = person.parentElement.hidden = !!(selected?.section === 'care' || options.private ||
      existing?.private || parent?.private || selected?.conversation_id && selected.conversation_id !== conversation);
    if (!mode) return;
    const hasDue = Boolean(due.value && due.value >= inHouseholdDay());
    mode.options[0].disabled = !hasDue;
    if (suggestReminderMode || (!hasDue && mode.value === 'due')) {
      mode.value = hasDue ? 'due' : due.value ? 'none' : 'default';
    }
    dueHost.hidden = mode.value !== 'due';
    dueTiming.update(!dueHost.hidden);
    const defaults = selected?.defaults;
    const automatic = mode.value === 'default';
    const visible = mode.value === 'custom' || automatic && defaults?.anchor !== 'none';
    scheduleHost.hidden = !visible;
    if (automatic && defaults && visible) {
      const day = defaults.anchor === 'added' ?
        plannerShift(inHouseholdDay(), defaults.offset, defaults.unit) :
        due.value ? plannerShift(due.value, -defaults.offset, defaults.unit) : '';
      schedule.first.value = day ? day + 'T' + defaults.time.slice(0, 5) : '';
      schedule.repeat.value = defaults.repeat;
      help.textContent = day ? 'From the ' + selected.name + ' list.' : 'Choose a first reminder date or add a task due date.';
    } else help.textContent = options.scheduleLabel || 'This schedule applies to this task.';
    schedule.sync(visible);
  };
  list.onchange = due.onchange = sync;
  if (mode) {
    mode.onchange = () => { suggestReminderMode = false; sync(); };
    for (const input of [schedule.first, schedule.repeat, schedule.end, schedule.onDue]) {
      input.addEventListener('input', () => {
        suggestReminderMode = false;
        if (mode.value === 'default') mode.value = 'custom';
        sync();
      });
    }
  }
  sync();
  finish();
  plannerDialog(existing ? 'Edit task' : 'Add task', form);
}

function openPlannerList(list, section, onSave) {
  const listID = list?.id || crypto.randomUUID();
  const {form, finish} = plannerForm('Save list', feedback => plannerMutation('/api/planner/lists', 'PUT', {
    id: listID.length === 36 ? listID : null, conversation_id: list?.conversation_id || conversation,
    name: name.value, section: category.value, defaults: {
      anchor: anchor.value, offset: Number(offset.value), unit: unit.value, time: time.value, repeat: repeat.value,
    },
  }, feedback, result => {
    $('#planner-dialog').close();
    onSave?.(result);
    renderPlanner();
    notice('List saved.');
  }));
  const name = plannerField(form, 'List name', 'text', list?.name || '');
  name.required = true;
  name.maxLength = 100;
  const category = plannerField(form, 'Section', 'select', list?.section || section || 'home', Object.entries(plannerSections));
  category.disabled = Boolean(list || section);
  if (!me.user_id) category.querySelector('[value="care"]').disabled = true;
  const values = list?.defaults || {anchor: 'none', offset: 2, unit: 'days', time: '09:00', repeat: 'once'};
  const anchor = plannerField(form, 'Default first reminder', 'select', values.anchor,
    [['none', 'No reminder'], ['due', 'Before the task is due'], ['added', 'After the task is added']]);
  const timing = element('div', '', 'planner-form-fields');
  const offset = plannerField(timing, 'Amount', 'number', values.offset);
  offset.min = 0;
  offset.max = 365;
  const unit = plannerField(timing, 'Unit', 'select', values.unit, [['days', 'Days'], ['weeks', 'Weeks'], ['months', 'Months']]);
  const time = plannerField(timing, 'Time of day', 'time', values.time.slice(0, 5));
  time.required = true;
  const repeat = plannerField(timing, 'Repeat while the task is open', 'select', values.repeat, Object.entries(plannerRepeats));
  anchor.onchange = () => {
    timing.hidden = anchor.value === 'none';
    for (const field of [offset, time, unit, repeat]) field.disabled = timing.hidden;
  };
  anchor.onchange();
  form.append(timing, element('p', 'Defaults apply to new tasks. You can change the schedule on each task.', 'fine'));
  finish();
  plannerDialog(list ? 'List reminder defaults' : 'New list', form);
}

function reminderPath(task, reminder) {
  if (task.legacy) return `/api/planner/legacy/${task.id}/reminder`;
  const root = `/api/planner/tasks/${task.id}/reminders`;
  return reminder ? root + '/' + reminder.id : root;
}

function openPlannerReminder(task, reminder, custom = false) {
  if (!custom && useDueReminderEditor(task, reminder)) {
    openPlannerDueReminder(task, reminder);
    return;
  }
  const action = task.legacy ? 'snooze' : null;
  const request = reminder ? null : crypto.randomUUID();
  const path = reminderPath(task, reminder);
  const {form, finish} = plannerForm('Save reminder', feedback => plannerMutation(path,
    reminder && !action ? 'PUT' : 'POST', action ? {action, until: schedule.first.value} : {...schedule.value(), id: request},
    feedback, () => {
      $('#planner-dialog').close();
      openPlannerTask(task.id);
    }));
  form.append(element('p', task.title, 'fine'));
  const fallback = {first_at: plannerLocal(new Date(Date.now() + 3600000))};
  const schedule = plannerSchedule(form, (action && reminder) ? {first_at: plannerLocal(reminder.next_at)} : reminder || fallback, () => task.due_on);
  if (action) schedule.repeat.parentElement.hidden = true;
  finish();
  if (custom && useDueReminderEditor(task, reminder)) {
    form.append(actionButton('Due date reminders', () => openPlannerDueReminder(task, reminder), 'quiet'));
  }
  plannerDialog(reminder ? 'Edit reminder' : 'Add reminder', form);
}

function openPlannerSnooze(task, reminder) {
  const path = reminderPath(task, reminder) + (task.legacy ? '' : '/action');
  const scheduled = new Date(Math.max(Date.now(), Date.parse(reminder.next_at)));
  const local = plannerLocal(scheduled);
  const {form, finish} = plannerForm('Snooze reminder', feedback => {
    const until = choice.value === 'custom' ? date.value : choice.value === 'hour'
      ? new Date(scheduled.getTime() + 3600000).toISOString()
      : plannerShift(local.slice(0, 10), 1) + 'T' + local.slice(11);
    return plannerMutation(path, 'POST', {action: 'snooze', until}, feedback, () => {
      $('#planner-dialog').close();
      notice('Reminder snoozed.');
    });
  });
  form.append(element('p', task.title + ' · ' + plannerWhen(reminder.next_at), 'fine'));
  const choice = plannerField(form, 'Snooze for', 'select', 'day', [['hour', '1 hour'], ['day', 'Until tomorrow'], ['custom', 'Choose date and time']]);
  const date = plannerField(form, 'Snooze until · ' + me.timezone, 'datetime-local', plannerLocal(reminder.next_at));
  date.required = true;
  date.min = plannerLocal(new Date(scheduled.getTime() + 60000));
  date.value = plannerShift(local.slice(0, 10), 1) + 'T' + local.slice(11);
  choice.onchange = () => { date.parentElement.hidden = date.disabled = choice.value !== 'custom'; };
  choice.onchange();
  finish();
  plannerDialog('Snooze reminder', form);
}

function plannerAlerts(tasks) {
  return tasks.filter(task => task.status === 'open').flatMap(task =>
    task.reminders.filter(reminder => reminder.next_at).map(reminder => ({task, reminder}))
  ).sort((a, b) => a.reminder.next_at.localeCompare(b.reminder.next_at));
}

function plannerGiftBudget(task) {
  if (!task.birthday_id) return '';
  const birthday = eventBirthdays.find(item => item.task_id === task.id);
  return birthday?.budget != null ? 'Gift budget ' + birthday.currency + ' ' + birthday.budget : '';
}

function plannerTaskLabel(task) {
  if (task.holiday_title && task.holiday_date) {
    const day = dateLabel(task.holiday_date, {day: 'numeric', month: 'short', year: 'numeric'});
    return {title: task.title, occasion: `${task.holiday_title} ${day}`};
  }
  // Legacy birthday actions stored the occasion date as a generated title suffix.
  const suffix = task.birthday_id && task.title.match(/ \((\d{4}-\d{2}-\d{2}|\d{1,2} [A-Za-z]{3})\)$/);
  if (!suffix) return {title: task.title};
  const day = suffix[1];
  const occasion = day.includes('-')
    ? dateLabel(day, {day: 'numeric', month: 'short', year: 'numeric'})
    : day;
  return {title: task.title.slice(0, suffix.index), occasion: 'Birthday ' + occasion};
}

function plannerReminderTiming(task, reminder) {
  return [plannerWhen(reminder.next_at), reminder.snoozed ? 'Snoozed' :
    reminder.due_only ? 'On due date' : plannerRepeats[reminder.repeat],
    plannerVisibility(task)];
}

function plannerReminderRow(task, reminder) {
  const row = element('div', '', 'planner-row');
  row.append(element('p', plannerReminderTiming(task, reminder).filter(Boolean).join(' · '), 'fine'));
  const actions = element('div', '', 'planner-actions');
  const path = reminderPath(task, reminder) + (task.legacy ? '' : '/action');
  actions.append(
    actionButton('Snooze', () => openPlannerSnooze(task, reminder)),
    actionButton('Edit reminder', () => openPlannerReminder(task, reminder)),
    actionButton('Stop reminder', () => plannerMutation(path, 'POST', {action: 'stop'}, null, () => {
      if (plannerDialogTask === task.id) openPlannerTask(task.id);
      notice('Reminder stopped.');
    })),
  );
  row.append(actions);
  return row;
}

function openPlannerChecklist(task) {
  const {form, finish} = plannerForm('Add item', feedback => plannerMutation(
    `/api/planner/tasks/${task.id}/checklist`, 'PUT',
    {id, title: title.value, person_id: person?.value || null}, feedback, () => openPlannerTask(task.id),
  ));
  const id = crypto.randomUUID();
  const title = plannerField(form, 'Checklist item', 'text');
  title.required = true;
  title.maxLength = 240;
  const person = !task.private && task.conversation_id === conversation
    ? plannerField(form, 'Who it’s for', 'select', '', plannerPersonChoices()) : null;
  finish();
  plannerDialog('Add checklist item', form);
}

function plannerTaskStatus(task, status) {
  const path = task.legacy ? '/api/planner/legacy/' : '/api/planner/tasks/';
  return plannerMutation(path + task.id + '/status', 'POST', {status}, null, () => {
    if (currentView === 'care' && task.profile_id) {
      const medication = $('#care-content [data-care-medication][data-refill-task="' + task.id + '"]');
      $('#planner-dialog').close();
      void loadCare(medication ? '[data-care-medication="' + medication.dataset.careMedication + '"]'
        : '#care-planner [aria-pressed="true"]');
    } else openPlannerTask(task.id);
  });
}

function openPlannerTask(id) {
  const task = plannerTask(id);
  if (!task) { notice('Task is no longer available.'); return; }
  const label = plannerTaskLabel(task);
  const open = task.status === 'open';
  const body = element('div', '', 'planner-form-fields');
  const taskDue = task.due_on && 'Due ' + dateLabel(task.due_on, {day: 'numeric', month: 'short', year: 'numeric'});
  body.append(element('p', [
    task.list_name, plannerVisibility(task), taskDue, label.occasion, plannerGiftBudget(task),
    task.recheck_month && 'Recheck ' + dateLabel(task.recheck_month + '-01', {month: 'long', year: 'numeric'}),
    {open: 'Open', done: 'Done', cancelled: 'Cancelled'}[task.status],
  ].filter(Boolean).join(' · '), 'fine'));
  if (task.holiday_guests?.length) {
    body.append(element('p', 'Guests: ' + task.holiday_guests.join(', '), 'fine'));
  }
  if (task.parent_id) body.append(actionButton('Open parent task', () => openPlannerTask(task.parent_id)));
  if (open) {
    const actions = element('div', '', 'planner-actions');
    actions.append(
      actionButton('Mark done', () => plannerTaskStatus(task, 'done'), ''),
      actionButton('Cancel task', () => {
        const confirm = element('div', '', 'planner-form-fields');
        confirm.append(element('p', 'Cancel “' + label.title + '” and stop its future reminders?'),
          actionButton('Confirm cancellation', () => plannerTaskStatus(task, 'cancelled'), ''));
        plannerDialog('Cancel task', confirm);
      }),
    );
    if (!task.legacy) actions.append(actionButton('Edit task', () => openPlannerTaskEditor({existing: task})));
    body.append(actions);
  }
  if (!task.legacy) {
    const checklist = element('section', '', 'planner-row');
    checklist.append(element('h3', 'Checklist'));
    for (const item of task.checklist) {
      const row = element('div', '', 'planner-actions');
      const check = plannerField(row, item.title, 'checkbox', item.done);
      check.disabled = !open || Boolean(item.task_id);
      check.onchange = () => {
        check.disabled = true;
        plannerMutation(`/api/planner/tasks/${id}/checklist`, 'PUT',
          {id: item.id, done: check.checked}, null, () => openPlannerTask(id)).finally(() => {
          check.disabled = false;
          if (check.isConnected) check.checked = item.done;
        });
      };
      if (item.task_id) row.append(actionButton('Open linked task', () => openPlannerTask(item.task_id)));
      else if (open && !item.done) row.append(actionButton('Give its own deadline', () =>
        openPlannerTaskEditor({parent: task, step: item})));
      checklist.append(row);
    }
    if (open && task.checklist.length && task.checklist.every(item => item.done)) {
      checklist.append(element('p', 'Checklist complete. Mark the task done when you’re ready.', 'fine'));
    }
    if (open) checklist.append(actionButton('Add checklist item', () => openPlannerChecklist(task)));
    body.append(checklist);
  }
  const reminders = element('section', '', 'planner-row');
  reminders.append(element('h3', 'Reminders'));
  const alerts = plannerAlerts([task]);
  for (const entry of alerts) reminders.append(plannerReminderRow(task, entry.reminder));
  if (!alerts.length) reminders.append(element('p', 'No upcoming reminders.', 'fine'));
  if (open && !task.legacy) {
    for (const reminder of task.reminders.filter(item => !item.next_at)) {
      const action = reminder.stopped ? 'Restart stopped reminder' : 'Schedule another reminder';
      reminders.append(actionButton(action, () => openPlannerReminder(task, reminder)));
    }
    reminders.append(actionButton('Add reminder', () => openPlannerReminder(task)));
  }
  if (open && task.legacy && !alerts.length) reminders.append(actionButton('Schedule another reminder',
    () => openPlannerReminder(task)));
  const birthday = task.legacy ? task.birthday_id : task.event_kind === 'birthday' ? task.event_id : null;
  if (birthday) {
    reminders.append(actionButton('Birthday plan', () => {
      $('#planner-dialog').close();
      const record = eventBirthdays.find(item => item.id === birthday);
      return openCalendarOccasion({birthday, scope: record?.conversation_id || task.conversation_id, task: id},
        currentView === 'planner');
    }));
  }
  const holiday = task.legacy ? task.holiday_occurrence : task.event_kind === 'holiday' ? task.event_id : null;
  if (holiday && plannerCalendarHolidays().some(item => item.id === holiday && item.conversation_id === task.conversation_id)) {
    reminders.append(actionButton('Holiday plan', () => {
      $('#planner-dialog').close();
      return openCalendarOccasion({holiday, scope: task.conversation_id, task: id}, currentView === 'planner');
    }));
  }
  if (task.legacy && task.title === 'Check your private care plan') reminders.append(actionButton('Open Care', () => {
    $('#planner-dialog').close();
    setView('care', true);
  }));
  body.append(reminders);
  plannerDialog(label.title, body, id);
}

function plannerTaskButton(task, title, ...details) {
  const button = actionButton('', () => {
    if (currentView === 'care' && task.care_record_id && openCarePlannerTask(task)) return;
    openPlannerTask(task.id);
  }, 'planner-task-button');
  button.dataset.plannerTask = task.id;
  const copy = element('span');
  copy.append(element('strong', title), ...details);
  const chevron = element('span', '›', 'planner-task-arrow');
  chevron.setAttribute('aria-hidden', 'true');
  button.append(copy, chevron);
  return button;
}

function plannerReminderButton(task, reminder) {
  const {title, occasion} = plannerTaskLabel(task);
  const owner = currentView === 'care' && careBoard?.profiles.find(item => item.id === task.profile_id)?.name;
  const timing = [owner, task.list_name, ...plannerReminderTiming(task, reminder),
    occasion, plannerGiftBudget(task)].filter(Boolean).join(' · ');
  return plannerTaskButton(task, title, element('span', timing, 'fine'));
}

function plannerTaskRow(task) {
  const {title, occasion} = plannerTaskLabel(task);
  const next = plannerAlerts([task])[0];
  const left = task.checklist.filter(item => !item.done).length;
  const person = task.conversation_id === conversation && eventBoard?.people.find(item => item.id === task.person_id);
  const timing = [
    task.list_name, plannerVisibility(task), person?.name, occasion, plannerGiftBudget(task),
    task.due_on && 'Due ' + dateLabel(task.due_on, {day: 'numeric', month: 'short'}),
    task.checklist.length && left + ' checklist items left',
    next && 'Next reminder ' + plannerWhen(next.reminder.next_at),
  ].filter(Boolean).join(' · ');
  return plannerTaskButton(task, title, element('span', timing, 'fine'));
}

function plannerTaskCard(task, today, next) {
  const {title, occasion} = plannerTaskLabel(task);
  const person = task.conversation_id === conversation && eventBoard?.people.find(item => item.id === task.person_id);
  const owner = currentView === 'care' && careBoard?.profiles.find(item => item.id === task.profile_id)?.name;
  const overdue = task.status === 'open' && task.due_on && task.due_on < today;
  const otherYear = day => day.slice(0, 4) !== today.slice(0, 4);
  const timing = [
    task.due_on && (overdue ? 'Overdue ' : task.care_follow_up_kind === 'book' ? 'Care due ' : 'Due ') + dateLabel(task.due_on, {
      day: 'numeric', month: 'short', ...(otherYear(task.due_on) ? {year: 'numeric'} : {}),
    }),
    !task.due_on && task.due_month && 'Around ' + dateLabel(task.due_month + '-01', {month: 'long', year: 'numeric'}),
    next && (task.care_follow_up_kind === 'book' ? 'Remind to book ' : 'Reminder ') +
      plannerWhen(next.next_at, otherYear(inHouseholdDay(next.next_at))),
  ].filter(Boolean).join(' · ');
  const details = [];
  if (timing) details.push(element('span', timing, 'fine planner-task-timing' + (overdue ? ' overdue' : '')));
  details.push(element('span', [
    owner || person?.name, task.list_name, plannerVisibility(task), occasion, plannerGiftBudget(task),
    task.checklist.length && task.checklist.filter(item => !item.done).length + ' checklist items left',
  ].filter(Boolean).join(' · '), 'fine'));
  const button = plannerTaskButton(task, title, ...details);
  button.classList.add('planner-task-card');
  if (currentView === 'care' && task.status === 'open' && ['dose', 'book'].includes(task.care_follow_up_kind)) {
    const row = element('div', '', 'care-quick-task');
    row.append(button, actionButton(task.care_follow_up_kind === 'dose' ? 'Log dose' : 'Mark booked',
      () => openCarePlannerTask(task, task.care_follow_up_kind), 'quiet'));
    return row;
  }
  return button;
}

function plannerTaskDisclosure(label, count, group, expanded) {
  const details = element('details', '', 'planner-task-disclosure');
  details.dataset.taskGroup = group;
  details.open = expanded.has(group);
  const summary = element('summary', label);
  summary.append(element('span', String(count), 'fine'));
  details.append(summary);
  return details;
}

function plannerDatedGroups(pane, entries, expanded, render, empty) {
  const today = inHouseholdDay();
  const soon = plannerShift(today, 7);
  const sections = [
    ['Today & overdue', entries.filter(({day}) => day && day <= today)],
    ['Next 7 days', entries.filter(({day}) => day > today && day <= soon)],
    ['No date', entries.filter(({day}) => !day)],
  ];
  const groups = element('div', '', 'planner-task-groups');
  for (const [label, items] of sections) {
    if (!items.length) continue;
    const section = element('section', '', 'planner-task-section');
    section.append(element('h3', label), ...items.map(render));
    groups.append(section);
  }
  if (!groups.children.length) {
    groups.append(element('p', entries.length ? 'Nothing due soon or without a date.' : empty, 'empty'));
  }
  const later = entries.filter(({day}) => day > soon);
  if (later.length) {
    const disclosure = plannerTaskDisclosure('Later', later.length, 'later', expanded);
    const months = new Map();
    for (const entry of later) {
      const month = entry.day.slice(0, 7);
      if (!months.has(month)) months.set(month, []);
      months.get(month).push(entry);
    }
    for (const [month, items] of months) {
      const label = dateLabel(month + '-01', {month: 'long', year: 'numeric'});
      const group = plannerTaskDisclosure(label, items.length, month, expanded);
      group.append(...items.map(render));
      disclosure.append(group);
    }
    groups.append(disclosure);
  }
  pane.append(groups);
  return groups;
}

function plannerTaskGroups(pane, open, closed, expanded) {
  const today = inHouseholdDay();
  const entries = open.map(task => {
    const next = plannerAlerts([task])[0]?.reminder;
    const reminderDay = next && inHouseholdDay(next.next_at);
    const due = task.due_on || (task.due_month ? task.due_month + '-01' : '');
    const day = [due, reminderDay].filter(Boolean).sort()[0] || '';
    return {task, next, day};
  }).sort((a, b) => a.day.localeCompare(b.day));
  const groups = plannerDatedGroups(pane, entries, expanded, ({task, next}) => plannerTaskCard(task, today, next),
    'No open tasks for this list.');
  if (closed.length) {
    const history = plannerTaskDisclosure('Completed and cancelled tasks', closed.length, 'history', expanded);
    history.append(...closed.map(task => plannerTaskCard(task, today)));
    groups.append(history);
  }
}

function plannerAddReminder(tasks, options, addTask = () => openPlannerTaskEditor(options)) {
  const open = tasks.filter(task => !task.legacy);
  if (!open.length) { addTask(); return; }
  const {form, finish} = plannerForm('Set schedule', () => openPlannerReminder(plannerTask(task.value)));
  const task = plannerField(form, 'Task to remind you about', 'select', open[0].id, open.map(item => [item.id, item.title]));
  finish();
  form.append(actionButton('Create a task instead', addTask));
  plannerDialog('Add reminder', form);
}

function plannerWorkPanel(host, {view = 'tasks', section = '', profile = null} = {}) {
  if (!host || !plannerData || !conversation) return;
  const contextual = Boolean(section);
  const viewKey = section + 'View';
  const selectedList = contextual ? '' : plannerList;
  const activeView = contextual ? host.dataset[viewKey] || view : view;
  const menu = contextual ? [] : plannerListChoices();
  if (!contextual) menu.push(...plannerData.lists.filter(list => !menu.some(choice => choice.id === list.id)));
  const list = menu.find(item => item.id === selectedList);
  const tasks = allPlannerTasks().filter(task => (!section || task.section === section) &&
    (!profile || task.profile_id === profile.id) &&
    (!contextual || task.section === 'care' || task.conversation_id === conversation) &&
    (!list || task.list_id === list.id || list.is_default && task.section === list.section && !task.list_id));
  const open = tasks.filter(task => task.status === 'open');
  const pane = element('section', '', 'task-panel planner-panel planner-work-panel');
  const grouped = (!contextual || section === 'care') && activeView === 'tasks';
  const heading = element('div', '', 'panel-heading');
  const options = {section: list?.section || section, list: list?.id, conversation: list?.conversation_id, profile};
  const addTask = () => {
    if (section !== 'care' || profile) {
      openPlannerTaskEditor(options);
      return;
    }
    $('#planner-dialog').close();
    chooseCareProfile('Add care task', owner => {
      $('#care-dialog').close();
      openPlannerTaskEditor({...options, profile: owner});
    });
  };
  const name = contextual ? (section === 'care' ? 'Care tasks and reminders' : 'Tasks and reminders') :
    (activeView === 'tasks' ? 'Tasks' : 'Reminders');
  heading.append(element('h2', name), actionButton(activeView === 'tasks' ? 'Add task' : 'Add reminder',
    () => activeView === 'tasks' ? addTask() : plannerAddReminder(open, options, addTask), ''));
  pane.append(heading);
  const actions = element('div', '', 'planner-actions planner-tools');
  if (contextual) {
    const tabs = element('div', '', 'planner-view-switch');
    tabs.setAttribute('role', 'group');
    tabs.setAttribute('aria-label', section === 'care' ? 'Care task view' : plannerSections[section] + ' task view');
    for (const [key, label] of [['tasks', 'Tasks'], ['reminders', 'Reminders']]) {
      const button = actionButton(label, () => {
        host.dataset[viewKey] = key;
        plannerWorkPanel(host, {section, profile});
        host.querySelector('[aria-pressed="true"]').focus();
      });
      button.setAttribute('aria-pressed', String(key === activeView));
      tabs.append(button);
    }
    actions.append(tabs);
  } else {
    const filter = plannerField(actions, 'List', 'select', list?.id || '', [
      ['', 'All lists'], ...menu.map(item => [item.id, item.name]),
    ]);
    filter.onchange = () => {
      plannerList = filter.value;
      plannerWorkPanel(host, {view});
      host.querySelector('select').focus();
    };
  }
  if (contextual || grouped) {
    const disclosure = element('details', '', 'planner-options');
    const toggle = element('summary', 'Options');
    const items = element('div', '', 'planner-options-items');
    const openList = target => {
      disclosure.open = false;
      toggle.focus();
      openPlannerList(target, section, result => {
        if (contextual) plannerWorkPanel(host, {view, section, profile});
        else {
          plannerList = result.id;
          renderPlanner();
        }
        host.querySelector('.planner-options summary')?.focus();
      });
    };
    if (activeView === 'tasks') {
      items.append(actionButton('New list', () => openList(null)));
      if (list) items.append(actionButton('List reminder defaults', () => openList(list)));
    }
    if (contextual) items.append(actionButton('Open Planner', () => {
      disclosure.open = false;
      plannerTab = activeView;
      plannerList = '';
      setView('planner', true);
    }));
    disclosure.append(toggle, items);
    actions.append(disclosure);
  }
  pane.append(actions);
  const closed = tasks.filter(task => task.status !== 'open');
  if (grouped || section === 'care') {
    const previous = host.dataset.openTaskGroups ? JSON.parse(host.dataset.openTaskGroups) : [];
    delete host.dataset.openTaskGroups;
    const expanded = new Set(host.dataset.taskList === selectedList || section === 'care'
      ? [...previous, ...[...host.querySelectorAll('details[open][data-task-group]')].map(item => item.dataset.taskGroup)]
      : []);
    host.dataset.taskList = selectedList;
    if (activeView === 'tasks') plannerTaskGroups(pane, open, closed, expanded);
    else {
      const entries = plannerAlerts(open).map(({task, reminder}) =>
        ({task, reminder, day: inHouseholdDay(reminder.next_at)}));
      plannerDatedGroups(pane, entries, expanded, ({task, reminder}) => plannerReminderButton(task, reminder),
        'No reminders scheduled.');
    }
    host.replaceChildren(pane);
    return;
  }
  const rows = activeView === 'tasks' ? open.map(plannerTaskRow) :
    plannerAlerts(open).map(({task, reminder}) => plannerReminderButton(task, reminder));
  pane.append(...(rows.length ? rows : [element('p', 'No open ' + activeView + ' for this view.', 'empty')]));
  if (activeView === 'tasks' && closed.length) {
    const history = element('details', '', 'planner-task-disclosure');
    history.append(element('summary', 'Completed and cancelled tasks'), ...closed.map(plannerTaskRow));
    pane.append(history);
  }
  host.replaceChildren(pane);
}

function renderPlanner() {
  if (!plannerData || !conversation || !me) return;
  $('#planner-calendar').hidden = plannerTab !== 'calendar';
  $('#planner-lists').hidden = plannerTab === 'calendar';
  document.querySelectorAll('[data-planner-tab]').forEach(button =>
    button.setAttribute('aria-pressed', String(button.dataset.plannerTab === plannerTab)));
  const key = JSON.stringify([conversation, currentView, plannerTab, plannerList, inHouseholdDay(), plannerData, plannerLegacy,
    eventBoard?.revision, eventBirthdays.map(item => [item.task_id, item.budget, item.currency])]);
  if (key === plannerRenderKey) return;
  plannerRenderKey = key;
  if (currentView === 'planner') {
    if (plannerTab === 'calendar') renderCalendar();
    else plannerWorkPanel($('#planner-lists'), {view: plannerTab});
  } else if (['meals', 'shopping', 'stock'].includes(currentView)) {
    plannerWorkPanel($('#category-planner'), {section: currentView});
  } else if (currentView === 'care' && typeof renderCarePlanner === 'function') {
    renderCarePlanner();
  }
}

function openPlannerEventEditor() {
  const id = crypto.randomUUID();
  const {form, finish} = plannerForm('Add event', feedback => plannerMutation('/api/planner/events', 'PUT', {
    id, conversation_id: conversation, title: title.value, kind: type.value, day: day.value,
    time: time.value || null, location: location.value, for_whom: forWhom.value,
    private: scope.value === 'private',
  }, feedback, () => {
    calendarDay = day.value;
    calendarMonth = day.value.slice(0, 7);
    $('#planner-dialog').close();
    renderCalendar();
    notice('Event added.');
  }));
  const title = plannerField(form, 'Event name', 'text');
  title.required = true;
  title.maxLength = 240;
  const type = plannerField(form, 'Type', 'select', 'family', [['family', 'Family event'], ['appointment', 'Appointment'], ['other', 'Other dated event']]);
  const day = plannerField(form, 'Date', 'date', calendarDay || inHouseholdDay());
  day.required = true;
  const time = plannerField(form, 'Time · optional', 'time');
  const forWhom = plannerField(form, 'Who it’s for · optional', 'text');
  forWhom.maxLength = 100;
  const location = plannerField(form, 'Location · optional', 'text');
  location.maxLength = 240;
  const scope = plannerField(form, 'Who can see this?', 'select', me.user_id ? 'private' : 'household',
    me.user_id ? [['private', 'Only me'], ['household', plannerPrivateChat ? 'Chat participants' : 'Household']] : [['household', 'Household']]);
  finish();
  plannerDialog('Add event', form);
}

function openPlannerEvent(event) {
  const body = element('div', '', 'planner-form-fields');
  body.append(element('p', [
    dateLabel(event.day, {weekday: 'long', day: 'numeric', month: 'long'}),
    event.time?.slice(0, 5) || 'All day', plannerVisibility(event),
  ].join(' · '), 'fine'));
  if (event.for_whom) body.append(element('p', event.for_whom));
  if (event.location) body.append(element('p', event.location));
  for (const task of plannerData.tasks.filter(item => item.event_kind === 'event' && item.event_id === event.id && item.status === 'open')) {
    body.append(actionButton('Open ' + task.title, () => openPlannerTask(task.id)));
  }
  body.append(actionButton('Add linked task', () => openPlannerTaskEditor({
    section: 'events', private: event.personal, eventKind: 'event', eventId: event.id, due: event.day,
    conversation: event.conversation_id,
  }), ''));
  plannerDialog(event.title, body);
}

function bindPlanner() {
  document.addEventListener('click', event => {
    for (const options of document.querySelectorAll('.planner-options[open]')) {
      if (!options.contains(event.target)) options.open = false;
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    const options = document.activeElement?.closest('.planner-options[open]');
    if (options) {
      options.open = false;
      options.querySelector('summary').focus();
    }
  });
  $('#planner-close').onclick = () => $('#planner-dialog').close();
  $('#planner-dialog').addEventListener('close', () => {
    if (!$('#planner-dialog').open) plannerDialogTask = null;
  });
  $('#planner-add-event').onclick = openPlannerEventEditor;
  $('#planner-add-person').onclick = () => {
    const id = crypto.randomUUID();
    const {form, finish} = plannerForm('Save person', async feedback => {
      try {
        await api('/api/events/people', {method: 'POST', body: scopedBody({person_id: id, name: name.value})});
        $('#planner-dialog').close();
        await refresh();
        openEventsPeople(id);
      } catch (error) { feedback.textContent = error.message; }
    });
    const name = plannerField(form, 'Name', 'text');
    name.required = true;
    name.maxLength = 100;
    finish();
    plannerDialog('Add person', form);
  };
  document.querySelectorAll('[data-planner-tab]').forEach(button => {
    button.onclick = () => {
      plannerTab = button.dataset.plannerTab;
      renderPlanner();
    };
  });
}
