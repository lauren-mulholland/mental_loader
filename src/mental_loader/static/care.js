// Care records are private to the signed-in account and independent of chat selection.
let careBoard = null;
let careProfile = null;
let careLoading = false;

function clearCare() {
  careBoard = careProfile = null;
  careLoading = false;
  $('#care-workspace').hidden = true;
  $('#care-add').disabled = true;
  $('#care-profiles').replaceChildren();
  $('#care-content').replaceChildren();
  $('#care-status').textContent = '';
  $('#care-dialog').close();
  $('#care-dialog-title').textContent = '';
  $('#care-dialog-content').replaceChildren();
}

async function loadCare() {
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

function renderCare(board, message = '') {
  careBoard = board;
  $('#care-workspace').hidden = false;
  $('#care-add').disabled = false;
  $('#care-status').textContent = message;
  const host = $('#care-content');
  host.replaceChildren();
  const profile = board.profiles.find(item => item.id === careProfile) || board.profiles[0];
  careProfile = profile?.id || null;
  const types = {self: 'You', adult: 'Adult', child: 'Child', pet: 'Pet'};
  $('#care-profiles').replaceChildren(...board.profiles.map(item => {
    const button = actionButton(item.name, () => {
      careProfile = item.id;
      renderCare(careBoard);
      $('#care-profiles [aria-pressed="true"]').focus();
    }, 'care-person');
    button.setAttribute('aria-pressed', String(item.id === careProfile));
    button.append(element('small', item.species || types[item.kind], 'fine'));
    return button;
  }));
  if (!profile) {
    const roster = $('#care-profiles');
    roster.append(element('p', 'Your profiles will appear here.', 'fine'));
    host.append(
      element('h2', 'Who would you like to keep track of?'),
      element('p', 'Add yourself, a family member, or a pet. You can start with just a name.', 'muted'),
      actionButton('Add me', () => editCareProfile(), 'secondary'),
    );
    return;
  }
  const header = element('div', '', 'care-heading');
  const details = element('div', '');
  details.append(element('h2', profile.name));
  const demographics = [profile.age !== null ? profile.age + ' years' : '',
    profile.birth_date ? 'Born ' + careDate(profile.birth_date) : '', profile.region].filter(Boolean);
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

  const suggestions = profile.suggestions.map(item => careRow(
    item.title, item.match ? 'Possible calendar match · ' + careDate(item.match.day)
      : [item.source, item.due_on && careDate(item.due_on)].filter(Boolean).join(' · '),
    actionButton('Review', () => reviewCareSuggestion(profile, item), 'quiet'),
  ));
  const conditions = profile.conditions.map(item => careRow(item.name, [
    item.instructions, item.review_day && 'Review ' + careDate(item.review_day),
  ].filter(Boolean).join(' · ')));
  const medications = profile.medications.map(item => careRow(item.name, [
    item.instructions, item.refill_day && 'Refill ' + careDate(item.refill_day),
    item.review_day && 'Review ' + careDate(item.review_day),
  ].filter(Boolean).join(' · ')));
  const empty = status => ({none: 'None recorded.', unknown: 'Not sure yet.'}[status] || 'No details added.');
  const missingBasics = profile.kind !== 'pet' && !profile.birth_date && profile.age === null;
  const noCountry = profile.kind !== 'pet' && !profile.country;
  const emptySuggestions = board.enabled && (missingBasics || noCountry)
    ? 'Add an age or date of birth and country to check the relevant guidance.'
    : 'No suggestions to review.';
  host.append(header, coverage,
    careSection('Suggested follow-ups', suggestions, emptySuggestions),
    careSection('Conditions', conditions, empty(profile.condition_status)),
    careSection('Medications', medications, empty(profile.medication_status)));
  if (profile.reminders.length) {
    host.append(careSection('Reminders set', profile.reminders.map(
      item => careRow(item.title, careDate(item.day),
        actionButton('Mark handled', () => reviewCareSuggestion(profile, item, true), 'quiet')),
    )));
  }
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
      actionButton('Set reminder', () => chooseDate('remind'), ''),
      actionButton('Already handled', () => chooseDate('handled')),
    );
    const dismiss = actionButton('Dismiss', () => decide(dismiss, 'dismiss'));
    actions.append(dismiss);
  }
  careDialog(suggestion.title, notes, source, evidence, actions, feedback);
  if (accepted) chooseDate('handled');
}

function editCareProfile(previous) {
  const host = $('#care-content');
  const form = $('#care-profile-template').content.firstElementChild.cloneNode(true);
  const id = previous?.id || crypto.randomUUID();
  const textFields = ['name', 'kind', 'country', 'region', 'alias', 'species', 'lifestyle',
    'condition_status', 'medication_status'];
  for (const key of [...textFields, 'age', 'birth_date']) {
    form.elements[key].value = previous?.[key] ?? '';
  }
  form.elements.kind.value = previous?.kind ||
    (careBoard.profiles.some(profile => profile.kind === 'self') ? 'adult' : 'self');
  form.elements.birth_date.max = inHouseholdDay();
  const pets = form.querySelector('[data-pet-fields]');
  const updateType = () => {
    pets.hidden = form.elements.kind.value !== 'pet';
    form.elements.species.required = !pets.hidden;
  };
  form.elements.kind.onchange = updateType;
  updateType();

  const recordGroups = [['condition', 'conditions'], ['medication', 'medications']];
  for (const [kind, collection] of recordGroups) {
    const group = form.querySelector('[data-' + collection + ']');
    const add = form.querySelector('[data-add-' + kind + ']');
    const status = form.elements[kind + '_status'];
    const limit = () => { add.disabled = group.children.length >= 10; };
    const insert = (record = {}) => {
      const row = $('#care-entry-template').content.firstElementChild.cloneNode(true);
      row.dataset.id = record.id || crypto.randomUUID();
      row.querySelector('legend').textContent = kind === 'condition' ? 'Condition' : 'Medication';
      if (kind === 'condition') row.querySelector('[data-refill]').remove();
      else row.querySelector('[data-instructions]').firstChild.textContent = 'Prescribed instructions';
      for (const input of row.querySelectorAll('input')) input.value = record[input.dataset.field] || '';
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
      for (const input of group.querySelectorAll('input')) input.disabled = skip;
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
    data.age = form.elements.age.value === '' ? null : Number(form.elements.age.value);
    if (data.birth_date) data.age = null;
    for (const [kind, collection] of recordGroups) {
      const group = form.querySelector('[data-' + collection + ']');
      data[collection] = data[kind + '_status'] ? [] : Array.from(group.children, row => {
        const entry = {id: row.dataset.id};
        for (const input of row.querySelectorAll('input')) {
          entry[input.dataset.field] = input.type === 'date' ? input.value || null : input.value.trim();
        }
        return entry;
      });
    }
    changeCare(event.submitter, '/api/care/profiles/' + id, 'PUT', data, board => {
      careProfile = id;
      renderCare(board, 'Profile saved.');
      $('#care-content button')?.focus();
    }, feedback);
  };
  form.querySelector('[data-cancel]').onclick = () => {
    renderCare(careBoard);
    $('#care-add').focus();
  };
  const remove = form.querySelector('[data-delete]');
  remove.hidden = !previous;
  remove.onclick = () => {
    const message = element('p', 'This deletes the private profile and cancels its open Care reminders.');
    const error = element('p', '', 'fine');
    error.setAttribute('role', 'status');
    const confirm = actionButton('Delete profile', () => {
      changeCare(confirm, '/api/care/profiles/' + id, 'DELETE', null, board => {
        $('#care-dialog').close();
        renderCare(board, 'Profile deleted.');
        $('#care-add').focus();
      }, error);
    }, '');
    careDialog('Delete ' + previous.name + '?', message, confirm, error);
  };
  host.replaceChildren(title, form);
  form.elements.name.focus();
}

function bindCare() {
  $('#care-add').onclick = () => editCareProfile();
  $('#care-dialog-close').onclick = () => $('#care-dialog').close();
}
