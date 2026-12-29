// Care records are private to the signed-in account and independent of chat selection.
let careBoard = null;
let careProfile = null;
let careLoading = false;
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
  careBoard = careProfile = null;
  routineFilters.clear();
  careLoading = false;
  $('#care-workspace').hidden = true;
  syncCareAddAction();
  $('#care-profiles').replaceChildren();
  $('#care-content').replaceChildren();
  $('#care-status').textContent = '';
  $('#care-dialog').close();
  $('#care-dialog-title').textContent = '';
  $('#care-dialog-content').replaceChildren();
}

async function loadCare(focus = '') {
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
    if (focus) $(focus)?.focus({preventScroll: true});
  } catch (error) {
    if (actor === me) $('#care-status').textContent = error.message;
  } finally {
    if (actor === me) careLoading = false;
  }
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

function routineInterval(day, month, months) {
  if (!months || (!day && !month)) return {day: '', month: ''};
  const target = new Date((day || month + '-01') + 'T00:00:00Z');
  if (Number.isNaN(target.valueOf())) return {day: '', month: ''};
  const visitDay = target.getUTCDate();
  target.setUTCDate(1);
  target.setUTCMonth(target.getUTCMonth() + months + 1);
  target.setUTCDate(0);
  target.setUTCDate(Math.min(visitDay, target.getUTCDate()));
  const value = target.toISOString();
  return day ? {day: value.slice(0, 10), month: ''} : {day: '', month: value.slice(0, 7)};
}

function routineRow(record, action) {
  const category = routineLabels[record.category];
  const completed = record.completed_on ? careDate(record.completed_on) : record.completed_month
    ? routineMonth(record.completed_month) + ' (approx.)'
    : 'Date unknown';
  const row = careRow(record.service || category, [record.service && category, completed].filter(Boolean).join(' · '), action);
  if (record.next_kind) {
    let followUp;
    if (record.next_kind === 'interval') {
      const months = record.follow_up_months;
      const target = routineInterval(record.completed_on, record.completed_month, months);
      followUp = ['Provider advised ' + months + (months === 1 ? ' month' : ' months'),
        target.day ? careDate(target.day) : target.month ? 'around ' + routineMonth(target.month) : 'Visit date unknown'];
    } else {
      followUp = [record.next_kind === 'provider' ? 'Provider’s next date' : 'Check with provider', careDate(record.next_on)];
    }
    if (record.reminder_status === 'open') followUp.push('Private reminder set');
    row.firstElementChild.append(element('p', followUp.join(' · '), 'fine'));
  }
  return row;
}

function routineHistorySection(profile) {
  const section = element('section');
  const heading = element('div', '', 'care-heading');
  const add = actionButton('Log care', () => editRoutineCare(profile));
  add.id = 'care-log-routine';
  heading.append(element('h3', 'Routine care'), add);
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
    list.append(...visible.map(record => routineRow(record, record.next_kind ? null :
      actionButton('Set follow-up', () => editRoutineCare(profile, {record}), 'quiet'))));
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
  if (entry && !entry.next_kind) {
    return actionButton('Set follow-up', () => editRoutineCare(profile, {record: entry}), 'quiet');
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

function editRoutineCare(profile, {suggestion, record, onDraft} = {}) {
  const form = $('#routine-care-template').content.firstElementChild.cloneNode(true);
  const fields = form.elements;
  const id = crypto.randomUUID();
  const today = inHouseholdDay();
  const allowed = routineCategories(profile.kind);
  const followUp = form.querySelector('.routine-follow-up');
  const reminder = form.querySelector('[data-routine-reminder]');
  fields.category.replaceChildren(...allowed.map(key => new Option(routineLabels[key], key)));
  if (suggestion) fields.category.value = suggestion.category;
  if (record) {
    form.querySelector('[data-routine-completion]').hidden = true;
    fields.next_kind.remove(0);
    followUp.open = true;
    followUp.querySelector('small').hidden = true;
  }
  fields.completed_on.max = today;
  fields.completed_month.min = '0001-01';
  fields.completed_month.max = today.slice(0, 7);
  const update = () => {
    for (const [precision, field] of [['month', fields.completed_month], ['date', fields.completed_on]]) {
      const use = !record && fields.precision.value === precision;
      field.closest('label').hidden = !use;
      field.required = use;
      field.disabled = !use;
    }
    const other = !record && fields.category.value === 'other';
    fields.service.required = other;
    form.querySelector('[data-service-label]').textContent = other ? 'What was done?' : 'What was done? (optional)';
    const hasInterval = fields.next_kind.value === 'interval';
    const hasDate = Boolean(fields.next_kind.value) && !hasInterval;
    fields.next_on.required = hasDate;
    fields.next_on.disabled = !hasDate;
    fields.follow_up_months.required = hasInterval;
    fields.follow_up_months.disabled = !hasInterval;
    form.querySelector('[data-next-date]').hidden = !hasDate;
    form.querySelector('[data-follow-up-months]').hidden = !hasInterval;
    const completed = record?.completed_on || (fields.precision.value === 'date' ? fields.completed_on.value : '');
    const month = record?.completed_month || (fields.precision.value === 'month' ? fields.completed_month.value : '');
    const reminderDay = plannerLocal(new Date()).slice(11) >= '09:00' ? plannerShift(today, 1) : today;
    const months = fields.follow_up_months.validity.valid ? fields.follow_up_months.valueAsNumber : null;
    const target = hasInterval ? routineInterval(completed, month, months) : {day: '', month: ''};
    const estimate = form.querySelector('[data-follow-up-estimate]');
    estimate.hidden = !hasInterval || !months;
    estimate.textContent = target.day ? 'Next date · ' + careDate(target.day) : target.month
      ? 'Around ' + routineMonth(target.month) : 'Add a visit date or month to estimate when the follow-up is due.';
    reminder.hidden = !hasDate && !(target.day && target.day >= reminderDay);
    fields.next_on.min = fields.remind.checked && hasDate && reminderDay > completed ? reminderDay : completed;
  };
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  form.addEventListener('invalid', event => {
    if (followUp.contains(event.target)) followUp.open = true;
  }, true);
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
    const timing = {
      next_on: fields.next_on.disabled ? null : fields.next_on.value,
      next_kind: fields.next_kind.value || null,
      follow_up_months: fields.follow_up_months.disabled ? null : fields.follow_up_months.valueAsNumber,
      remind: !reminder.hidden && fields.remind.checked,
    };
    const entry = {...timing, id, category: fields.category.value, service,
      completed_on: fields.completed_on.disabled ? null : fields.completed_on.value,
      completed_month: fields.completed_month.disabled ? null : fields.completed_month.value,
      suggestion_id: suggestion?.category === fields.category.value ? suggestion.id : null};
    if (onDraft) {
      onDraft(entry);
      dialog.close();
      return;
    }
    const path = '/api/care/profiles/' + profile.id + '/routine';
    changeCare(event.submitter, record ? path + '/' + record.id + '/next' : path,
      record ? 'PUT' : 'POST', record ? timing : entry, board => {
        if (routineFilters.get(profile.id) && !record) routineFilters.set(profile.id, entry.category);
        dialog.close();
        renderCare(board, record ? 'Follow-up saved.' : 'Care recorded.');
        $('#care-log-routine')?.focus();
        if (timing.remind) void refresh().catch(error => notice(error.message));
      }, form.querySelector('[data-feedback]'));
  };
  careDialog(record ? 'Set follow-up' : 'Log completed care', form);
  (record ? fields.next_kind : fields.category).focus();
}

function renderCare(board, message = '') {
  careBoard = board;
  $('#care-workspace').hidden = false;
  $('#care-status').textContent = message;
  const host = $('#care-content');
  const plannerView = $('#care-planner')?.dataset.careView;
  const previousProfile = $('#care-planner')?.dataset.profile;
  host.replaceChildren();
  syncCareAddAction();
  $('.care-roster').hidden = !board.profiles.length;
  const profile = board.profiles.find(item => item.id === careProfile) || board.profiles[0];
  careProfile = profile?.id || null;
  const ageGroups = {adult: 'Adult', child: 'Child'};
  $('#care-profiles').replaceChildren(...board.profiles.map(item => {
    const button = actionButton(item.name, () => {
      careProfile = item.id;
      renderCare(careBoard);
      $('#care-profiles [aria-pressed="true"]').focus();
    }, 'care-person');
    button.setAttribute('aria-pressed', String(item.id === careProfile));
    const label = item.kind === 'self' ? 'You'
      : item.kind === 'pet' ? (item.species || 'Pet')
      : (ageGroups[item.age_group] || 'Family member');
    button.append(element('small', label, 'fine'));
    return button;
  }));
  if (!profile) {
    host.append(
      element('h2', 'Who would you like to keep track of?'),
      element('p', 'Add yourself, a family member, or a pet. You can start with just a name.', 'muted'),
      actionButton('Add profile', () => editCareProfile(), 'care-first-add'),
    );
    return;
  }
  const header = element('div', '', 'care-heading');
  const details = element('div', '');
  details.append(element('h2', profile.name));
  const demographics = [profile.age !== null ? profile.age + ' years' : '',
    profile.birth_date ? 'Born ' + careDate(profile.birth_date) : '',
    profile.region_name, profile.country_name].filter(Boolean);
  if (demographics.length) details.append(element('p', demographics.join(' · '), 'fine'));
  header.append(details, actionButton('Edit profile', () => editCareProfile(profile), 'quiet'));

  const coverage = element('div', '', 'care-coverage');
  const copy = element('div', '');
  copy.append(
    element('h3', board.enabled ? 'All relevant checks on' : 'Preventive suggestions are off'),
    element('p', board.enabled ? 'Applies across family profiles.'
      : 'Use your private family profiles to check all applicable preventive guidance.', 'fine'),
  );
  const toggle = actionButton(board.enabled ? 'Pause' : 'Enable checks', () => {
    changeCare(toggle, '/api/care/settings', 'PUT', {enabled: !board.enabled},
      updated => {
        renderCare(updated, updated.enabled ? 'Preventive checks enabled.' : 'Preventive checks paused.');
        $('#care-coverage-toggle').focus();
      }, $('#care-status'));
  });
  toggle.id = 'care-coverage-toggle';
  coverage.append(copy, toggle);

  const suggestions = profile.suggestions.map(item => {
    const actions = element('div', '', 'care-actions');
    actions.append(actionButton('Review', () => reviewCareSuggestion(profile, item), 'quiet'));
    const routine = routineSuggestionAction(profile, item);
    if (routine) actions.append(routine);
    const due = item.due_on ? careDate(item.due_on) : item.due_month ? 'Around ' + routineMonth(item.due_month) : '';
    return careRow(item.title, item.match ? 'Possible calendar match · ' + careDate(item.match.day)
      : [routineEvidence(profile, item) || item.source, due].filter(Boolean).join(' · '), actions);
  });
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
  const missingBasics = profile.kind !== 'pet' && !profile.birth_date && profile.age === null;
  const noCountry = profile.kind !== 'pet' && !profile.country;
  const emptySuggestions = board.enabled && (missingBasics || noCountry)
    ? 'Add an age or date of birth and country to check the relevant guidance.'
    : 'No suggestions to review.';
  const plannerHost = element('div');
  plannerHost.id = 'care-planner';
  plannerHost.dataset.profile = profile.id;
  if (plannerView && previousProfile === profile.id) plannerHost.dataset.careView = plannerView;
  host.append(header, coverage,
    careSection('Suggested follow-ups', suggestions, emptySuggestions), routineHistorySection(profile), plannerHost,
    careSection('Conditions', conditions, empty(profile.condition_status)),
    careSection('Medications', medications, empty(profile.medication_status)));
  renderCarePlanner();
  if (profile.reminders.length) {
    host.append(careSection('Reminders set', profile.reminders.map(
      item => careRow(item.title, careDate(item.day),
        actionButton('Mark handled', () => reviewCareSuggestion(profile, item, true), 'quiet')),
    )));
  }
}

function renderCarePlanner() {
  const profile = careBoard?.profiles.find(item => item.id === careProfile);
  if (profile) plannerWorkPanel($('#care-planner'), {section: 'care', profile});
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
