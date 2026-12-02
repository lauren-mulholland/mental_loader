(() => {
  // These records belong to the local mockups. Open the files from one local origin to share them.
  const key = 'mental-loader-planner-mock-v1';
  const today = '2026-12-08';
  const zone = 'Australia/Sydney';
  const repeats = {once: 'Once', daily: 'Daily', weekly: 'Weekly', monthly: 'Monthly'};
  const startingState = {
    lists: [
      {id: 'events', name: 'Events', section: 'Events', anchor: 'due', offset: 2, unit: 'days', time: '09:00', repeat: 'once'},
      {id: 'home', name: 'Home admin', section: 'Home admin', anchor: 'due', offset: 2, unit: 'days', time: '09:00', repeat: 'weekly'},
      {id: 'care', name: 'Health', section: 'Care', anchor: 'added', offset: 1, unit: 'months', time: '09:00', repeat: 'monthly'},
    ],
    people: [
      {id: 'karen', name: 'Karen', birthday: '1980-12-12', notes: 'Likes gardening. Allow extra time for postage.', budget: '50', message: true, gift: true, lead: 21, time: '09:00'},
      {id: 'sam', name: 'Sam', imported: true, birthday: '1991-12-13', notes: 'Gift idea: gardening book', message: true, gift: false, lead: 14, time: '09:00'},
      {id: 'alex', name: 'Alex', birthday: '', notes: '', message: false, gift: false, lead: 14, time: '09:00'},
    ],
    tasks: [
      {id: 'gift', title: 'Buy Christmas gifts', list: 'events', due: '2026-12-21', event: 'ch', status: 'open',
        reminders: [{id: 'gift-alert', date: '2026-12-01', time: '09:00', repeat: 'weekly', end: '2026-12-21', onDue: true}],
        checklist: [{id: 'k', person: 'karen', done: false}, {id: 's', person: 'sam', done: true}, {id: 'a', person: 'alex', done: false}]},
      {id: 'message-karen', title: 'Message Karen for her birthday', list: 'events', due: '2026-12-12', event: 'birthday-karen', person: 'karen', status: 'open',
        reminders: [{id: 'karen-alert', date: '2026-12-12', time: '09:00', repeat: 'once'}], checklist: []},
      {id: 'skin-check', title: 'Get a skin check', list: 'care', profile: 'me', due: '', status: 'open',
        reminders: [{id: 'skin-alert', date: '2026-12-10', time: '09:00', repeat: 'monthly'}], checklist: []},
      {id: 'book-dentist', title: 'Book Alex’s dental check-up', list: 'care', person: 'alex', due: '', status: 'open',
        reminders: [{id: 'dentist-alert', date: '2026-12-09', time: '09:00', repeat: 'once'}], checklist: []},
      {id: 'filter', title: 'Replace the kitchen water filter', list: 'home', due: '2026-12-18', status: 'open',
        reminders: [{id: 'filter-alert', date: '2026-12-16', time: '09:00', repeat: 'weekly'}], checklist: []},
    ],
    settings: {holidays: ['ch', 'ny'], birthdays: ['sam'], weeklySync: true, appointmentCalendar: 'Family appointments'},
  };
  function load() {
    try { return JSON.parse(localStorage.getItem(key)) || structuredClone(startingState); }
    catch { return structuredClone(startingState); }
  }
  const state = load();
  function save() {
    try { localStorage.setItem(key, JSON.stringify(state)); } catch {}
    window.dispatchEvent(new Event('planner:change'));
  }
  window.addEventListener('storage', event => {
    if (event.key !== key) return;
    Object.assign(state, load());
    window.dispatchEvent(new Event('planner:change'));
  });

  const findList = id => state.lists.find(list => list.id === id);
  const findPerson = id => state.people.find(person => person.id === id);
  const findTask = id => state.tasks.find(task => task.id === id);
  const id = () => globalThis.crypto?.randomUUID?.() || String(Date.now()) + '-' + Math.random();
  const dateOnly = date => date.toISOString().slice(0, 10);
  function shift(day, count, unit = 'days') {
    const date = new Date(day + 'T12:00:00Z');
    if (unit === 'months') {
      const original = date.getUTCDate();
      date.setUTCDate(1);
      date.setUTCMonth(date.getUTCMonth() + count);
      const last = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate();
      date.setUTCDate(Math.min(original, last));
    } else date.setUTCDate(date.getUTCDate() + count * (unit === 'weeks' ? 7 : 1));
    return dateOnly(date);
  }
  const prettyDate = date => new Intl.DateTimeFormat('en-AU', {day: 'numeric', month: 'short', timeZone: 'UTC'})
    .format(new Date(date.slice(0, 10) + 'T12:00:00Z'));
  const stamp = (date, time) => date + 'T' + time;
  const prettyStamp = when => prettyDate(when) + ' · ' + new Date(when).toLocaleTimeString('en-AU', {hour: 'numeric', minute: '2-digit'});
  const privacy = task => findList(task.list)?.section === 'Care' ? 'Only me' : 'Household';
  const named = person => findPerson(person)?.name || state.settings.careNames?.[person] ||
    {me: 'Me', mia: 'Mia', pepper: 'Pepper'}[person] || person || '';

  function upcoming(task, reminder) {
    if (task.status !== 'open' || reminder.stopped) return '';
    if (reminder.snoozed) return reminder.snoozed;
    const first = stamp(reminder.date, reminder.time);
    const delivered = reminder.delivered || '';
    const onDue = reminder.onDue && task.due && stamp(task.due, reminder.time);
    if (reminder.repeat === 'once') return first > delivered ? first : '';
    const unit = {daily: 'days', weekly: 'weeks', monthly: 'months'}[reminder.repeat];
    const cutoff = stamp(today, '00:00');
    let next = first;
    for (let i = 0; next < cutoff || next <= delivered; i++) {
      next = stamp(shift(reminder.date, i + 1, unit), reminder.time);
    }
    if (reminder.end && next.slice(0, 10) > reminder.end) next = '';
    if (onDue && onDue >= cutoff && onDue > delivered && (!next || onDue < next)) return onDue;
    return next;
  }
  function alerts(tasks = state.tasks) {
    return tasks.flatMap(task => task.reminders.map(reminder => ({task, reminder, when: upcoming(task, reminder)})))
      .filter(item => item.when).sort((a, b) => a.when.localeCompare(b.when));
  }

  function el(tag, content = '', className = '') {
    const item = document.createElement(tag);
    if (content) item.textContent = content;
    if (className) item.className = className;
    return item;
  }
  function button(label, action, primary = false) {
    const item = el('button', label, primary ? 'plan-primary' : '');
    item.type = 'button';
    item.onclick = action;
    return item;
  }
  function link(label, href) {
    const item = el('a', label, 'plan-button');
    item.href = href;
    return item;
  }
  function field(form, label, name, type, value = '', options = []) {
    const wrapper = el('label', label);
    const input = el(type === 'select' || type === 'textarea' ? type : 'input');
    if (type === 'select') input.append(...options.map(([id, text]) => new Option(text, id)));
    else if (type !== 'textarea') input.type = type;
    input.name = name;
    input.setAttribute('aria-label', label);
    input.value = value;
    if (type === 'checkbox') {
      wrapper.classList.add('plan-check');
      input.checked = Boolean(value);
      wrapper.prepend(input);
    } else wrapper.append(input);
    form.append(wrapper);
    return input;
  }
  function formFor(submit) {
    const form = el('form', '', 'plan-stack');
    form.onsubmit = event => { event.preventDefault(); submit(new FormData(form)); };
    return form;
  }
  function submit(form, label) {
    const action = el('button', label, 'plan-primary');
    action.type = 'submit';
    form.append(action);
  }
  function modal(title, content) {
    const theme = el('div', '', 'plan-ui');
    const dialog = el('dialog', '', 'plan-stack');
    const head = el('div', '', 'plan-head');
    const heading = el('h2', title, 'plan-dialog-title');
    heading.id = 'plan-heading-' + id();
    dialog.setAttribute('aria-labelledby', heading.id);
    head.append(heading, button('Close', () => dialog.close()));
    dialog.append(head, content);
    theme.append(dialog);
    document.body.append(theme);
    dialog.addEventListener('close', () => theme.remove(), {once: true});
    dialog.showModal();
    return dialog;
  }
  function listChoices(section) {
    return state.lists.filter(list => !section || list.section === section).map(list => [list.id, list.name]);
  }
  const peopleChoices = () => [['', 'Anyone'], ...state.people.map(person => [person.id, person.name])];

  function editList(existing, {section = '', onSave = () => {}} = {}) {
    const list = existing || {name: '', section: section || 'Home admin', anchor: 'none', offset: 2, unit: 'days', time: '09:00', repeat: 'once'};
    const form = formFor(data => {
      const result = {...list, ...Object.fromEntries(data), id: list.id || id(), offset: Number(data.get('offset'))};
      if (existing) Object.assign(existing, result);
      else state.lists.push(result);
      dialog.close();
      save();
      onSave(result);
    });
    field(form, 'List name', 'name', 'text', list.name).required = true;
    if (!existing && !section) field(form, 'Section', 'section', 'select', list.section,
      ['Events', 'Care', 'Home admin', 'Meals', 'Shopping', 'Stock & supplies'].map(name => [name, name]));
    const anchor = field(form, 'Default first reminder', 'anchor', 'select', list.anchor,
      [['none', 'No reminder'], ['due', 'Before the task is due'], ['added', 'After the task is added']]);
    const fields = el('div', '', 'plan-stack');
    const offset = field(fields, 'Amount', 'offset', 'number', list.offset);
    offset.min = 0;
    offset.max = 365;
    field(fields, 'Unit', 'unit', 'select', list.unit, [['days', 'Days'], ['weeks', 'Weeks'], ['months', 'Months']]);
    field(fields, 'Time of day', 'time', 'time', list.time).required = true;
    field(fields, 'Repeat while the task is open', 'repeat', 'select', list.repeat, Object.entries(repeats));
    form.append(fields);
    const sync = () => {
      fields.hidden = anchor.value === 'none';
      fields.querySelectorAll('input, select').forEach(input => { input.disabled = fields.hidden; });
    };
    anchor.onchange = sync;
    sync();
    form.append(el('p', 'Defaults apply to new tasks in this list. You can change the schedule on each task.', 'plan-muted'));
    submit(form, 'Save list');
    const dialog = modal(existing ? 'List reminder defaults' : 'New list', form);
  }

  function inherited(list, due) {
    if (list.anchor === 'none') return null;
    const date = list.anchor === 'due'
      ? (due ? shift(due, -list.offset, list.unit) : '')
      : shift(today, list.offset, list.unit);
    return {date, time: list.time, repeat: list.repeat};
  }

  function scheduleFields(container, schedule, dueValue = () => '') {
    const date = field(container, 'First reminder date', 'date', 'date', schedule.date);
    date.required = true;
    const time = field(container, 'Time · ' + zone, 'time', 'time', schedule.time);
    time.required = true;
    const repeat = field(container, 'Repeat while the task is open', 'repeat', 'select', schedule.repeat, Object.entries(repeats));
    const settings = el('div', '', 'plan-stack');
    const end = field(settings, 'Stop repeating after · optional', 'end', 'date', schedule.end || '');
    const onDue = field(settings, 'Also remind me on the task due date', 'on-due', 'checkbox', schedule.onDue || false);
    container.append(settings);
    const sync = (visible = true) => {
      settings.hidden = !visible || repeat.value === 'once';
      onDue.parentElement.hidden = !dueValue();
      onDue.disabled = settings.hidden || !dueValue();
      end.disabled = settings.hidden;
      end.min = date.value;
    };
    const scheduleValues = () => ({
      date: date.value, time: time.value, repeat: repeat.value,
      end: end.disabled ? '' : end.value, onDue: !onDue.disabled && onDue.checked,
    });
    repeat.addEventListener('change', () => sync());
    date.addEventListener('change', () => sync());
    sync();
    return {date, time, repeat, end, onDue, sync, scheduleValues};
  }

  function editTask(options = {}) {
    const {existing, event, person, parent, onSave = () => {}} = options;
    const profile = options.profile || existing?.profile;
    const section = options.section || (existing && findList(existing.list).section);
    const proposed = options.list || existing?.list || (section && listChoices(section)[0]?.[0]) || 'home';
    let when;
    const form = formFor(data => {
      const isNew = !existing;
      const task = existing || {id: id(), checklist: [], reminders: [], status: 'open', profile, event, parent, recheck: options.recheck};
      Object.assign(task, {title: data.get('title').trim(), list: data.get('list'), due: data.get('due'),
        person: data.get('person') || ''});
      if (isNew && !when.date.disabled) {
        task.reminders.push({id: id(), ...when.scheduleValues()});
      }
      if (profile && options.profileLabel) {
        state.settings.careNames ||= {};
        state.settings.careNames[profile] = options.profileLabel;
      }
      if (isNew) state.tasks.push(task);
      dialog.close();
      save();
      onSave(task);
    });
    const title = field(form, 'Task', 'title', 'text', existing?.title || options.title || '');
    title.required = true;
    title.maxLength = 120;
    const list = field(form, 'List', 'list', 'select', proposed, listChoices(section));
    const recipient = field(form, 'Who it’s for', 'person', 'select', existing?.person || person || '', peopleChoices());
    if (profile) {
      recipient.parentElement.hidden = true;
      form.append(el('p', 'Care profile · ' + (options.profileLabel || named(profile)) + ' · Only me', 'plan-muted'));
    }
    if (options.recheck) form.append(el('p', 'Vet recheck month · ' + options.recheck, 'plan-muted'));
    const due = field(form, 'Task due date · optional', 'due', 'date', existing?.due || options.due || '');
    const reminderMode = !existing ? field(form, 'Reminder', 'reminder-mode', 'select', options.schedule ? 'custom' : 'default',
      [['default', 'Use list default'], ['custom', 'Custom schedule'], ['none', 'No reminder']]) : null;
    if (reminderMode) {
      const fields = el('div', '', 'plan-stack plan-detail');
      const help = el('p', '', 'plan-muted');
      fields.append(help);
      when = scheduleFields(fields, options.schedule || {date: today, time: '09:00', repeat: 'once'}, () => due.value);
      form.append(fields);
      const sync = () => {
        const defaults = inherited(findList(list.value), due.value);
        const automatic = reminderMode.value === 'default';
        fields.hidden = reminderMode.value === 'none' || (automatic && !defaults);
        for (const input of [when.date, when.time, when.repeat]) input.disabled = fields.hidden;
        if (automatic && defaults) {
          Object.assign(when.date, {value: defaults.date});
          when.time.value = defaults.time;
          when.repeat.value = defaults.repeat;
        }
        when.sync(!fields.hidden);
        help.textContent = automatic
          ? (defaults?.date ? 'From the ' + findList(list.value).name + ' list.' : 'Choose a first reminder date or add a task due date.')
          : (options.scheduleLabel || 'This schedule applies to this task.');
      };
      list.onchange = due.onchange = reminderMode.onchange = sync;
      when.date.oninput = when.time.oninput = when.repeat.onchange = when.end.oninput = when.onDue.onchange = () => {
        reminderMode.value = 'custom';
        sync();
      };
      sync();
    }
    submit(form, 'Save task');
    const dialog = modal(existing ? 'Edit task' : 'Add task', form);
  }

  function editReminder(task, existing) {
    const schedule = existing || {date: today, time: '09:00', repeat: 'once'};
    const form = formFor(() => {
      const values = fields.scheduleValues();
      if (existing) Object.assign(existing, values, {snoozed: '', delivered: '', stopped: false});
      else task.reminders.push({...values, id: id()});
      dialog.close();
      save();
    });
    form.append(el('p', task.title, 'plan-muted'));
    const fields = scheduleFields(form, schedule, () => task.due);
    submit(form, 'Save reminder');
    const dialog = modal(existing ? 'Edit reminder' : 'Add reminder', form);
  }

  function addReminder(tasks, options = {}) {
    if (!tasks.length) return editTask({...options, onSave: task => { if (!task.reminders.length) editReminder(task); }});
    const form = formFor(data => {
      dialog.close();
      editReminder(findTask(data.get('task')));
    });
    field(form, 'Task to remind you about', 'task', 'select', tasks[0].id, tasks.map(task => [task.id, task.title]));
    submit(form, 'Set schedule');
    form.append(button('Create a task instead', () => { dialog.close(); editTask(options); }));
    const dialog = modal('Add reminder', form);
  }

  function snooze(task, reminder, when) {
    const oneHour = new Date(when + ':00Z');
    oneHour.setUTCHours(oneHour.getUTCHours() + 1);
    const form = formFor(() => {
      reminder.snoozed = choice.value === 'custom' ? exact.value
        : choice.value === 'hour' ? oneHour.toISOString().slice(0, 16)
        : stamp(shift(when.slice(0, 10), 1), reminder.time);
      dialog.close();
      save();
    });
    form.append(el('p', 'Current reminder · ' + prettyStamp(when), 'plan-muted'));
    const choice = field(form, 'Snooze for', 'choice', 'select', 'day', [['hour', '1 hour'], ['day', 'Until the next day'], ['custom', 'Choose date and time']]);
    const exact = field(form, 'Snooze until · ' + zone, 'exact', 'datetime-local', stamp(shift(when.slice(0, 10), 1), reminder.time));
    exact.min = when;
    exact.required = true;
    const sync = () => {
      exact.disabled = exact.parentElement.hidden = choice.value !== 'custom';
    };
    choice.onchange = sync;
    sync();
    form.append(el('p', 'The task’s due date stays ' + (task.due ? prettyDate(task.due) + '.' : 'unset.'), 'plan-muted'));
    submit(form, 'Snooze reminder');
    const dialog = modal('Snooze reminder', form);
  }

  function finish(task, status) {
    task.status = status;
    if (task.parent && status === 'done') {
      const step = findTask(task.parent)?.checklist.find(item => item.task === task.id);
      if (step) step.done = true;
    }
    save();
  }

  function showTask(task) {
    let dialog;
    const content = el('div', '', 'plan-stack');
    const paint = () => {
      const status = task.status === 'open' ? 'Open' : task.status === 'done' ? 'Done' : 'Cancelled';
      const pieces = [findList(task.list).name, privacy(task), task.due && 'Due ' + prettyDate(task.due),
        task.person && named(task.person), task.profile && named(task.profile), task.recheck && 'Recheck ' + task.recheck, status].filter(Boolean);
      const actions = el('div', '', 'plan-actions');
      if (task.status === 'open') {
        actions.append(button('Mark done', () => { finish(task, 'done'); }, true),
          button('Cancel task', () => {
            const review = el('div', '', 'plan-stack');
            review.append(el('p', 'Cancel “' + task.title + '” and stop its future reminders?'),
              button('Confirm cancellation', () => { confirm.close(); finish(task, 'cancelled'); }, true));
            const confirm = modal('Cancel task', review);
          }),
          button('Edit task', () => editTask({existing: task, onSave: () => {
            dialog.querySelector('h2').textContent = task.title;
            paint();
          }})));
      }
      content.replaceChildren(el('p', pieces.join(' · '), 'plan-muted'), actions);
      if (task.parent) {
        const parent = findTask(task.parent);
        if (parent) content.append(button('Open parent task · ' + parent.title, () => { dialog.close(); showTask(parent); }));
      }
      if (task.checklist.length || task.status === 'open') {
        const checklist = el('section', '', 'plan-stack plan-row');
        checklist.append(el('h3', 'Checklist'));
        for (const step of task.checklist) {
          const row = el('div', '', 'plan-actions');
          const check = field(row, step.title || named(step.person), 'step', 'checkbox', step.done);
          check.disabled = task.status !== 'open' || Boolean(step.task);
          check.onchange = () => {
            step.done = check.checked;
            save();
            hint.textContent = task.checklist.every(item => item.done) ? 'Checklist complete. Mark the task done when you’re ready.' : '';
          };
          if (step.task) {
            row.append(button('Open linked task', () => { dialog.close(); showTask(findTask(step.task)); }));
          } else if (task.status === 'open' && !step.done) {
            row.append(button('Give its own deadline', () => editTask({
              list: task.list, title: step.title || ('Buy a gift for ' + named(step.person)),
              person: step.person, event: task.event, parent: task.id,
              onSave: child => { step.task = child.id; save(); paint(); },
            })));
          }
          checklist.append(row);
        }
        const hint = el('p', '', 'plan-muted');
        hint.setAttribute('role', 'status');
        checklist.append(hint);
        if (task.status === 'open') checklist.append(button('Add checklist item', () => {
          const form = formFor(data => {
            task.checklist.push({id: id(), title: data.get('title').trim(), person: data.get('person'), done: false});
            add.close();
            save();
            paint();
          });
          field(form, 'Checklist item', 'title', 'text').required = true;
          field(form, 'Who it’s for', 'person', 'select', '', peopleChoices());
          submit(form, 'Add item');
          const add = modal('Add checklist item', form);
        }));
        content.append(checklist);
      }
      const reminders = el('section', '', 'plan-stack plan-row');
      reminders.append(el('h3', 'Reminders'));
      const scheduled = alerts([task]);
      for (const entry of scheduled) reminders.append(reminderRow(entry, {onChange: paint, includeTask: false}));
      if (!scheduled.length) reminders.append(el('p', 'No upcoming reminders.', 'plan-muted'));
      if (task.status === 'open') reminders.append(button('Add reminder', () => editReminder(task)));
      content.append(reminders);
    };
    const refresh = () => { if (dialog.open) paint(); };
    paint();
    dialog = modal(task.title, content);
    window.addEventListener('planner:change', refresh);
    dialog.addEventListener('close', () => window.removeEventListener('planner:change', refresh), {once: true});
  }

  function reminderRow({task, reminder, when}, {onChange = () => {}, includeTask = true} = {}) {
    const row = el('div', '', 'plan-row plan-stack');
    if (includeTask) row.append(el('strong', task.title));
    row.append(el('p', [prettyStamp(when), reminder.snoozed ? 'Snoozed' : repeats[reminder.repeat],
      includeTask && privacy(task)].filter(Boolean).join(' · '), 'plan-muted'));
    const actions = el('div', '', 'plan-actions');
    if (includeTask) actions.append(button('Open task', () => showTask(task)));
    actions.append(button('Snooze', () => snooze(task, reminder, when)),
      button('Edit reminder', () => editReminder(task, reminder)),
      button('Stop reminder', () => { reminder.stopped = true; save(); onChange(); }));
    if (when.slice(0, 10) <= today) actions.append(button('Dismiss alert', () => {
      reminder.delivered = when;
      reminder.snoozed = '';
      save();
      onChange();
    }));
    row.append(actions);
    return row;
  }

  function taskRow(task) {
    const row = el('div', '', 'plan-row plan-head');
    const copy = el('div');
    const next = alerts([task])[0];
    const left = task.checklist.filter(item => !item.done && findTask(item.task)?.status !== 'done').length;
    copy.append(el('strong', task.title), el('p', [findList(task.list).name, privacy(task),
      task.person && named(task.person), task.profile && named(task.profile), task.due && 'Due ' + prettyDate(task.due),
      task.checklist.length && left + ' checklist items left',
      next && 'Next reminder ' + prettyStamp(next.when)].filter(Boolean).join(' · '), 'plan-muted'));
    row.append(copy, button('Open task', () => showTask(task)));
    return row;
  }

  function workPanel(host, {section, profile, profileLabel, title = 'Tasks and reminders'} = {}) {
    host.classList.add('plan-ui');
    let view = 'tasks';
    let filter = '';
    const render = () => {
      const listIds = state.lists.filter(list => list.section === section).map(list => list.id);
      const tasks = state.tasks.filter(task => listIds.includes(task.list) && (!filter || task.list === filter) &&
        (!profile || task.profile === profile) && task.status === 'open');
      const panel = el('section', '', 'plan-panel plan-stack');
      const head = el('div', '', 'plan-head');
      head.append(el('h2', title), button('Add task', () => editTask({list: filter || undefined, section, profile, profileLabel}), true));
      const actions = el('div', '', 'plan-actions');
      for (const name of ['tasks', 'reminders']) {
        const control = button(name === 'tasks' ? 'Tasks' : 'Reminders', () => {
          view = name;
          render();
          host.querySelector('[aria-pressed="true"]').focus();
        });
        control.setAttribute('aria-pressed', String(name === view));
        actions.append(control);
      }
      if (listIds.length > 1) {
        const picker = field(actions, 'List', 'list-filter', 'select', filter, [['', 'All lists'], ...listChoices(section)]);
        picker.onchange = () => { filter = picker.value; render(); host.querySelector('select').focus(); };
      }
      if (filter || listIds.length === 1) actions.append(button('List defaults', () => editList(findList(filter || listIds[0]))));
      actions.append(button('New list', () => editList(null, {section, onSave: list => { filter = list.id; render(); }})));
      actions.append(link('Open Planner', 'appointment-follow-ups.html?view=' + view));
      panel.append(head, actions);
      const rows = view === 'tasks' ? tasks.map(taskRow) : alerts(tasks).map(item => reminderRow(item));
      panel.append(...(rows.length ? rows : [el('p', 'No open ' + view + ' for this view.', 'plan-muted')]));
      host.replaceChildren(panel);
    };
    const refresh = () => {
      if (host.isConnected) render();
      else window.removeEventListener('planner:change', refresh);
    };
    render();
    window.addEventListener('planner:change', refresh);
  }

  Object.assign(window, {PlannerMock: {state, today, zone, repeats, findList, findPerson, findTask, privacy, named, prettyDate,
    prettyStamp, dateOnly, shift, alerts, el, button, link, field, formFor, submit, modal, save, editList, editTask, addReminder, finish,
    showTask, reminderRow, taskRow, listChoices, workPanel}});
})();
