const foodDays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
let foodDraftLink = new URLSearchParams(location.search).get('meal_plan');
let foodWeek = null;
let foodHousehold = null;
let foodViewRequest = 0;
let foodShopping = null;
let foodDialogVersion = 0;

function foodApi(path, method, value) {
  return api(path, {method, body: value === undefined ? undefined : JSON.stringify(value)});
}

function foodButton(label, action, className = 'secondary') {
  const button = element('button', label, className);
  button.type = 'button';
  button.onclick = action;
  return button;
}

function foodField(label, input) {
  const wrapper = element('label', label);
  wrapper.append(input);
  return wrapper;
}

function foodInput(type, value = '') {
  const input = element('input');
  input.type = type;
  input.value = value ?? '';
  return input;
}

function foodCheckbox(label, selected, value = '') {
  const input = foodInput('checkbox', value);
  input.checked = selected;
  const wrapper = element('label', undefined, 'food-checkbox');
  wrapper.append(input, document.createTextNode(label));
  return wrapper;
}

function foodRow(title, detail, ...actions) {
  const item = element('li', undefined, 'food-row');
  const heading = element('div', undefined, 'food-row-title');
  heading.append(element('strong', title));
  if (detail) heading.append(element('small', detail, 'muted'));
  item.append(heading);
  if (actions.length) {
    const area = element('div', undefined, 'food-actions');
    area.append(...actions);
    item.append(area);
  }
  return item;
}

function foodDate(value, options = {day: 'numeric', month: 'short'}) {
  return new Date(`${value}T12:00:00Z`).toLocaleDateString(undefined, {timeZone: 'UTC', ...options});
}

function foodShift(day, count) {
  const date = new Date(`${day}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

function foodWeekLabel(week) {
  return `${foodDate(week)} – ${foodDate(foodShift(week, 6), {day: 'numeric', month: 'short', year: 'numeric'})}`;
}

function foodTab(tab) {
  document.querySelectorAll('[data-food-tab]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.foodTab === tab));
  });
  document.querySelectorAll('[data-food-panel]').forEach(panel => {
    panel.hidden = panel.dataset.foodPanel !== tab;
  });
  $('#food-status').textContent = '';
}

async function loadFoodView(view, {check = true} = {}) {
  if (!me) return;
  const account = me.household_id;
  if (account !== foodHousehold) {
    foodHousehold = account;
    foodWeek = null;
    foodShopping = null;
    foodTab('plan');
  }
  const serial = ++foodViewRequest;
  const current = () => serial === foodViewRequest && currentView === view && me?.household_id === account;
  const status = $(view === 'shopping' ? '#food-shopping-status' : '#food-status');
  try {
    if (view === 'meals') {
      const [board, context] = await Promise.all([
        api('/api/meals' + (foodWeek ? `?week=${encodeURIComponent(foodWeek)}` : '')),
        api('/api/meals/context'),
      ]);
      if (!current()) return;
      renderFoodBoard(board);
      renderFoodContext(context);
      if (foodDraftLink) {
        const id = foodDraftLink;
        foodDraftLink = null;
        replaceWorkspaceUrl('meals');
        await showFoodReview(id);
      }
    } else {
      const board = await api('/api/shopping');
      if (!current()) return;
      renderFoodShopping(board);
      if (check && board.connected) {
        try {
          const checked = await foodApi('/api/shopping/check', 'POST');
          if (current()) renderFoodShopping(checked);
        } catch (error) {
          if (current()) status.textContent = error.message;
        }
      }
    }
  } catch (error) {
    if (current()) status.textContent = error.message;
  }
}

function renderFoodBoard(board) {
  foodWeek = board.week;
  $('#food-week-heading').textContent = foodWeekLabel(foodWeek);
  const plans = $('#food-plans');
  plans.replaceChildren();
  if (!board.plans.length) plans.append(element('p', 'No dinners saved for this week.', 'muted'));
  for (const plan of board.plans) {
    const list = element('ul', undefined, 'food-list');
    for (const meal of plan.meals) {
      const outcome = plan.outcomes[meal.day];
      const label = {
        planned: 'Made as planned', skipped: 'Skipped',
        other: outcome ? `Made ${outcome.actual}` : '',
      }[outcome?.kind] || 'Outcome unlogged';
      const date = foodDate(meal.day, {weekday: 'short', day: 'numeric', month: 'short'});
      list.append(foodRow(`${date} · ${meal.title}`, label,
        foodButton('View recipe', () => showFoodRecipe(plan.id, meal)),
        foodButton(outcome ? 'Edit outcome' : 'Log dinner', () => showFoodOutcome(plan, meal, board.today))));
    }
    plans.append(list);
  }
  const drafts = $('#food-drafts');
  drafts.replaceChildren();
  if (board.drafts.length) {
    drafts.append(element('h3', 'Plans ready for review'));
    const list = element('ul', undefined, 'food-list');
    for (const draft of board.drafts) {
      list.append(foodRow(foodWeekLabel(draft.week), 'Draft',
        foodButton('Review plan', () => showFoodReview(draft.id))));
    }
    drafts.append(list);
  }
}

function foodShoppingDay(day = 'Saturday', place = '') {
  const wrapper = element('div', undefined, 'food-trip-row');
  const select = element('select');
  select.name = 'day';
  for (const name of foodDays) select.add(new Option(name, name));
  select.value = day;
  const where = foodInput('text', place);
  where.name = 'place';
  where.maxLength = 160;
  where.placeholder = 'Market, fruit shop or delivery';
  const remove = foodButton('Remove', () => {
    wrapper.remove();
    $('#food-add-shopping-day').focus();
  }, 'quiet');
  remove.setAttribute('aria-label', 'Remove shopping day');
  wrapper.append(foodField('Day', select), foodField('Where (optional)', where), remove);
  $('#food-shopping-days').append(wrapper);
  return select;
}

function renderFoodContext(context) {
  const form = $('#food-preferences');
  const pref = context.preferences;
  for (const name of ['dietary_needs', 'go_to_meals', 'office_max_minutes']) {
    form.elements[name].value = pref[name] ?? '';
  }
  form.elements.usual_staples.value = pref.usual_staples.join('\n');
  $('#food-office-days').replaceChildren(...foodDays.map(day =>
    foodCheckbox(day, pref.office_days.includes(day), day)));
  $('#food-shopping-days').replaceChildren();
  for (const trip of pref.shopping_days) foodShoppingDay(trip.day, trip.place);
  $('#food-staples').textContent = pref.usual_staples.join(', ') || 'Add usual staples in Preferences.';
  const items = context.pantry.map(item => {
    const quantity = item.in_stock ? item.amount || 'Amount unknown' : 'Out of stock';
    const details = [quantity, item.category, item.jar_size_ml && `${item.jar_size_ml} mL jar`,
      item.running_low && 'Running low', item.has_backup && 'Have backups'];
    if (item.confirmed_at) {
      details.push(`Confirmed ${new Date(item.confirmed_at).toLocaleDateString()}`);
    }
    const update = foodButton('Update', () => showFoodPantry(item));
    update.setAttribute('aria-label', `Update ${item.name}`);
    return foodRow(item.name, details.filter(Boolean).join(' · '), update);
  });
  $('#food-pantry-list').replaceChildren(...(items.length ? items : [foodRow('No ingredients recorded yet.')]));
}

function foodDialog(title) {
  const dialog = $('#food-dialog');
  foodDialogVersion += 1;
  $('#food-dialog-title').textContent = title;
  $('#food-dialog-status').textContent = '';
  const body = $('#food-dialog-body');
  body.replaceChildren();
  if (!dialog.open) dialog.showModal();
  return body;
}

function foodSubmit(form, action, button) {
  form.onsubmit = async event => {
    event.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    const version = foodDialogVersion;
    try { await action(); }
    catch (error) {
      if (version === foodDialogVersion) $('#food-dialog-status').textContent = error.message;
    } finally { button.disabled = false; }
  };
}

function foodForm(body) {
  const form = element('form', undefined, 'food-form');
  body.append(form);
  return form;
}

function foodSubmitButton(label) {
  const button = element('button', label);
  button.type = 'submit';
  return button;
}

function showFoodPantry(item = null) {
  const form = foodForm(foodDialog(item ? 'Update ingredient' : 'Add ingredient'));
  const name = foodInput('text', item?.name);
  name.required = true;
  name.maxLength = 120;
  name.readOnly = Boolean(item);
  const amount = foodInput('text', item?.amount);
  amount.maxLength = 100;
  amount.placeholder = '250 g, ½ cup or 2 tins';
  const available = foodCheckbox('In stock', item?.in_stock ?? true);
  const inStock = available.querySelector('input');
  available.onchange = () => { amount.disabled = !inStock.checked; };
  available.onchange();
  const category = foodInput('text', item?.category);
  const jar = foodInput('number', item?.jar_size_ml);
  jar.min = '1';
  jar.step = '1';
  const jarFields = element('div', undefined, 'food-pantry-fields');
  jarFields.append(foodField('Category (optional)', category), foodField('Jar size (mL, optional)', jar));
  const flags = element('div', undefined, 'food-office-days');
  for (const [field, label] of [['running_low', 'Running low'], ['has_backup', 'Have backups']]) {
    const checkbox = foodCheckbox(label, item?.[field] ?? false);
    checkbox.querySelector('input').name = field;
    flags.append(checkbox);
  }
  const notes = element('textarea');
  notes.rows = 2;
  notes.value = item?.notes ?? '';
  const submit = foodSubmitButton('Confirm stock');
  form.append(foodField('Ingredient', name), available, foodField('Amount (optional)', amount),
    jarFields, flags, foodField('Notes (optional)', notes), submit);
  foodSubmit(form, async () => {
    const stock = {
      name: name.value.trim(), amount: amount.value.trim(), in_stock: inStock.checked,
      category: category.value.trim() || null, jar_size_ml: jar.value ? jar.valueAsNumber : null,
      notes: notes.value.trim() || null,
    };
    for (const field of ['running_low', 'has_backup']) {
      const checked = form.elements[field].checked;
      if (checked || item?.[field] != null) stock[field] = checked;
    }
    const data = await foodApi('/api/meals/pantry', 'PUT', stock);
    $('#food-dialog').close();
    renderFoodContext(data);
    const index = data.pantry.findIndex(entry => entry.name === stock.name);
    $('#food-pantry-list').children[index]?.querySelector('button').focus();
    $('#food-status').textContent = 'Pantry updated.';
  }, submit);
  (item ? (inStock.checked ? amount : inStock) : name).focus();
}

function showFoodOutcome(plan, meal, today) {
  const body = foodDialog('What did you make?');
  const outcome = plan.outcomes[meal.day];
  body.append(element('p', `Planned: ${meal.title}`, 'muted'));
  const form = foodForm(body);
  const kind = element('select');
  for (const [value, label] of Object.entries({
    planned: 'Made as planned', other: 'Made something else', skipped: 'Skipped the planned dinner',
    unlogged: 'Clear outcome',
  })) kind.add(new Option(label, value));
  kind.value = outcome?.kind ?? 'planned';
  const actual = foodInput('text', outcome?.actual);
  actual.maxLength = 200;
  const actualField = foodField('What you made', actual);
  const cooked = foodInput('date', outcome?.cooked_on ?? (meal.day < today ? meal.day : today));
  cooked.max = today;
  const cookedField = foodField('Date', cooked);
  kind.onchange = () => {
    actual.required = kind.value === 'other';
    actualField.hidden = !actual.required;
    cookedField.hidden = kind.value === 'unlogged';
  };
  kind.onchange();
  const submit = foodSubmitButton('Save outcome');
  form.append(foodField('What happened', kind), actualField, cookedField, submit);
  foodSubmit(form, async () => {
    await foodApi(`/api/meals/plans/${plan.id}/outcomes/${meal.day}`, 'PUT', {
      kind: kind.value, actual: actual.value.trim(), cooked_on: cooked.value || null,
    });
    $('#food-dialog').close();
    await loadFoodView('meals');
    $('#food-status').textContent = 'Dinner outcome saved.';
  }, submit);
  kind.focus();
}

async function showFoodRecipe(planId, meal) {
  const dialog = $('#food-recipe-dialog');
  const body = $('#food-recipe-body');
  const status = $('#food-recipe-status');
  $('#food-recipe-title').textContent = meal.title;
  body.replaceChildren();
  status.textContent = '';
  if (!dialog.open) dialog.showModal();
  if (meal.reference) {
    status.textContent = 'Loading recipe…';
    try {
      meal = await api(`/api/meals/plans/${planId}/recipes/${meal.day}`);
      if (!dialog.open) return;
      status.textContent = '';
    } catch (error) {
      status.textContent = error.message;
    }
  }
  let photoUrl = null;
  if (meal.photo) {
    const photo = element('img', undefined, 'food-recipe-photo');
    photoUrl = `/api/meals/plans/${meal.photo_plan_id || planId}/photos/${encodeURIComponent(meal.photo.name)}`;
    photo.src = photoUrl;
    photo.alt = meal.photo.alt;
    body.append(photo);
  }
  if (meal.source_url) {
    const source = element('a', 'Open original recipe');
    source.href = meal.source_url;
    source.target = '_blank';
    source.rel = 'noopener noreferrer';
    body.append(source);
  }
  const ingredients = meal.ingredients.map(item => [item.amount, item.name].filter(Boolean).join(' '));
  const list = element('ul');
  list.append(...ingredients.map(item => element('li', item)));
  body.append(element('h3', 'Ingredients'), list);
  if (meal.steps.length) {
    const steps = element('ol');
    steps.append(...meal.steps.map(step => element('li', step)));
    body.append(element('h3', 'Method'), steps);
  }
  const exporting = element('section', undefined, 'food-export');
  exporting.hidden = true;
  const copy = (label, content) => foodButton(label, async () => {
    try { await navigator.clipboard.writeText(content); status.textContent = 'Copied.'; }
    catch { status.textContent = 'Clipboard access is unavailable. Select the text to copy it.'; }
  });
  const instructions = element('a', 'AnyList import instructions');
  instructions.href = 'https://help.anylist.com/articles/recipe-copy-paste/';
  instructions.target = '_blank';
  instructions.rel = 'noopener noreferrer';
  exporting.append(
    element('p', 'Create a recipe in AnyList and paste the title, ingredients and method.'),
    copy('Copy title', meal.title), copy('Copy ingredients', ingredients.join('\n')),
  );
  if (meal.steps.length) exporting.append(copy('Copy method', meal.steps.join('\n')));
  if (photoUrl) {
    const download = element('a', 'Download photo');
    download.href = photoUrl;
    download.download = meal.photo.name;
    exporting.append(download);
  }
  exporting.append(instructions);
  body.append(foodButton('Save to AnyList', () => {
    exporting.hidden = false;
    exporting.querySelector('button').focus();
  }, ''), exporting);
}

function foodGroceryList(items, initial) {
  const list = element('ul', undefined, 'food-list');
  for (const item of items) {
    const row = element('li');
    const label = [item.name, item.amount].filter(Boolean).join(' · ');
    row.append(foodCheckbox(label, initial.has(item.key), item.key));
    if (item.note) row.append(element('small', item.note, 'muted'));
    list.append(row);
  }
  return list;
}

function foodSelected(list) {
  return [...list.querySelectorAll('input:checked')].map(input => input.value);
}

async function showFoodReview(id) {
  const body = foodDialog('Review dinner plan');
  const version = foodDialogVersion;
  try {
    const data = await api(`/api/meals/plans/${encodeURIComponent(id)}`);
    if (version !== foodDialogVersion || !$('#food-dialog').open) return;
    const title = $('#food-dialog-title');
    const date = element('p', foodWeekLabel(data.week), 'muted');
    const meals = element('ul', undefined, 'food-list');
    for (const meal of data.meals) {
      meals.append(foodRow(meal.title, foodDate(meal.day), foodButton('View recipe', () => showFoodRecipe(id, meal))));
    }
    body.append(date, meals);
    if (data.status !== 'draft') {
      foodWeek = data.week;
      body.append(element('p', 'This meal plan has been accepted.'));
      return;
    }
    const form = foodForm(body);
    form.hidden = true;
    const list = foodGroceryList(data.groceries, new Set(data.groceries.filter(item => item.selected).map(item => item.key)));
    const actions = element('div', undefined, 'food-actions');
    const back = foodButton('Back to plan', () => showGroceries(false));
    const acceptOnly = foodButton('Accept plan only', () => void accept(false, acceptOnly));
    const send = foodButton('Accept plan & send groceries', () => void accept(true, send), '');
    const review = foodButton('Review groceries', () => showGroceries(true), '');
    const accept = async (sending, button) => {
      for (const control of [send, acceptOnly, back]) control.disabled = true;
      try {
        await foodApi(`/api/meals/plans/${id}/accept`, 'POST', {
          selected: foodSelected(list), send: sending, review_id: data.review_id,
        });
        foodWeek = data.week;
        $('#food-dialog').close();
        setView('shopping', true);
        $('#food-shopping-status').textContent = 'Meal plan accepted.';
      } catch (error) {
        $('#food-dialog-status').textContent = error.message;
      } finally {
        for (const control of [send, acceptOnly, back]) control.disabled = false;
        updateSend();
        if ($('#food-dialog').open) button.focus();
      }
    };
    const updateSend = () => { send.disabled = !data.connected || !foodSelected(list).length; };
    const showGroceries = visible => {
      title.textContent = visible ? 'Review groceries' : 'Review dinner plan';
      meals.hidden = visible;
      review.hidden = visible;
      form.hidden = !visible;
      (visible ? list.querySelector('input') || acceptOnly : review).focus();
    };
    list.onchange = updateSend;
    actions.append(back, acceptOnly, send);
    form.append(list);
    if (!data.groceries.length) form.append(element('p', 'Your confirmed pantry covers these ingredients.', 'muted'));
    if (!data.connected) form.append(element('p', 'AnyList is not connected. You can accept the plan and keep the grocery review.', 'muted'));
    form.append(actions);
    body.append(review);
    updateSend();
  } catch (error) {
    if (version === foodDialogVersion) $('#food-dialog-status').textContent = error.message;
  }
}

function renderFoodShopping(board) {
  foodShopping = board;
  $('#food-anylist-status').textContent = board.list_name
    ? `AnyList destination · ${board.list_name}`
    : board.connected ? 'AnyList destination connected' : 'AnyList is not connected for this household.';
  $('#food-check-anylist').disabled = !board.connected;
  $('#food-last-check').textContent = board.checked_at
    ? `Last checked ${new Date(board.checked_at).toLocaleString()}`
    : 'AnyList hasn’t been checked yet.';
  const handoffs = $('#food-handoffs');
  handoffs.replaceChildren();
  if (!board.handoffs.length) {
    handoffs.append(element('p', 'Accept a meal plan to prepare grocery additions.', 'muted'));
  }
  for (const [index, plan] of board.handoffs.entries()) {
    handoffs.append(foodHandoff(plan, board.connected, index === 0));
  }
  const checkoffs = board.checkoffs.map(item => {
    const row = element('li');
    row.append(foodCheckbox(item.name, true, item.id));
    return row;
  });
  $('#food-checkoffs').replaceChildren(...checkoffs);
  $('#food-trip-form').hidden = !checkoffs.length;
  const purchases = board.purchases.map(item => foodRow(item.name,
    `${foodDate(item.bought_on, {day: 'numeric', month: 'short', year: 'numeric'})} · ${item.source}`,
    foodButton('Remove', buttonEvent => void foodShoppingAction(buttonEvent.currentTarget, async () =>
      foodApi(`/api/shopping/purchases/${item.id}`, 'DELETE')), 'quiet')));
  $('#food-purchases').replaceChildren(...(purchases.length ? purchases : [foodRow('No purchases logged yet.')]));
}

function foodHandoff(plan, connected, open) {
  const details = element('details', undefined, 'food-handoff');
  details.open = open;
  const pending = plan.groceries.filter(item => item.state === 'proposed');
  const confirmed = plan.groceries.filter(item => ['sent', 'already'].includes(item.state)).length;
  const outstanding = plan.groceries.filter(item => ['queued', 'sending', 'uncertain', 'conflict'].includes(item.state)).length;
  const summary = [foodWeekLabel(plan.week)];
  if (pending.length) summary.push('Review additions');
  if (confirmed) summary.push(`${confirmed} confirmed in AnyList`);
  if (outstanding) summary.push(`${outstanding} to verify`);
  details.append(element('summary', summary.join(' · ')));
  if (pending.length) {
    const list = foodGroceryList(pending, new Set(pending.filter(item => item.selected).map(item => item.key)));
    const send = foodButton('Send selected to AnyList', event => {
      const selected = foodSelected(list);
      if (selected.length) void foodSend(event.currentTarget, plan.id, selected);
    }, '');
    list.onchange = () => { send.disabled = !connected || !foodSelected(list).length; };
    list.onchange();
    details.append(list, send);
  }
  const sent = plan.groceries.filter(item => !['proposed', 'omitted'].includes(item.state));
  if (sent.length) {
    const list = element('ul', undefined, 'food-list');
    const states = {
      sent: 'Added', already: 'Already on the list', resolved: 'Reviewed in AnyList',
      queued: 'Waiting to send', sending: 'Waiting for confirmation', uncertain: 'Needs confirmation',
      conflict: 'Check in AnyList',
    };
    for (const item of sent) {
      const actions = [];
      if (['uncertain', 'conflict'].includes(item.state)) {
        actions.push(foodButton('Mark reviewed', event => void foodShoppingAction(event.currentTarget, async () => {
          await foodApi(`/api/shopping/plans/${plan.id}/resolve`, 'POST', {selected: [item.key]});
          return api('/api/shopping');
        })));
        if (connected && item.state === 'uncertain') {
          actions.push(foodButton('Resend if missing', event =>
            void foodSend(event.currentTarget, plan.id, [item.key], true)));
        }
      }
      list.append(foodRow([item.name, item.amount].filter(Boolean).join(' · '), item.note || states[item.state], ...actions));
    }
    details.append(list);
  }
  if (outstanding && connected) {
    details.append(foodButton('Check delivery and retry pending items', event =>
      void foodSend(event.currentTarget, plan.id, [])));
  }
  if (!pending.length && !sent.length) details.append(element('p', 'No additions needed.', 'muted'));
  return details;
}

async function foodShoppingAction(button, operation, message = '') {
  button.disabled = true;
  const account = me?.household_id;
  const status = $('#food-shopping-status');
  status.textContent = '';
  try {
    const board = await operation();
    if (account === me?.household_id && currentView === 'shopping') {
      renderFoodShopping(board);
      status.textContent = message;
    }
  } catch (error) {
    if (account === me?.household_id) status.textContent = error.message;
  } finally {
    if (button.isConnected) button.disabled = false;
    else if (currentView === 'shopping') $('#food-check-anylist').focus();
  }
}

function foodSend(button, planId, selected, retryMissing = false) {
  return foodShoppingAction(button, async () => {
    await foodApi(`/api/shopping/plans/${planId}/send`, 'POST', {
      selected, retry_missing: retryMissing,
    });
    return api('/api/shopping');
  });
}

function showFoodPurchase() {
  const body = foodDialog('Log a purchase');
  const form = foodForm(body);
  const name = foodInput('text');
  name.required = true;
  name.maxLength = 120;
  const date = foodInput('date');
  const submit = foodSubmitButton('Save purchase');
  form.append(foodField('Grocery item', name), foodField('Date bought (optional)', date), submit);
  foodSubmit(form, async () => {
    const board = await foodApi('/api/shopping/purchases', 'POST', {
      name: name.value.trim(), bought_on: date.value || null,
    });
    $('#food-dialog').close();
    renderFoodShopping(board);
    $('#food-shopping-status').textContent = 'Purchase logged.';
  }, submit);
  name.focus();
}

function bindFood() {
  document.querySelectorAll('[data-food-tab]').forEach(button => {
    button.onclick = () => foodTab(button.dataset.foodTab);
  });
  for (const [selector, delta] of [['#food-previous', -7], ['#food-next', 7]]) {
    $(selector).onclick = () => {
      if (!foodWeek) return;
      foodWeek = foodShift(foodWeek, delta);
      void loadFoodView('meals');
    };
  }
  $('#food-close-dialog').onclick = () => $('#food-dialog').close();
  $('#food-dialog').onclose = () => { foodDialogVersion += 1; };
  $('#food-add-pantry').onclick = () => showFoodPantry();
  $('#food-add-shopping-day').onclick = () => foodShoppingDay().focus();
  $('#food-preferences').onsubmit = async event => {
    event.preventDefault();
    const fields = event.currentTarget.elements;
    const button = event.submitter;
    const status = $('#food-status');
    button.disabled = true;
    try {
      const preferences = {
        dietary_needs: fields.dietary_needs.value.trim(),
        go_to_meals: fields.go_to_meals.value.trim(),
        office_max_minutes: fields.office_max_minutes.valueAsNumber || null,
        office_days: foodSelected($('#food-office-days')),
        usual_staples: fields.usual_staples.value.split('\n').map(item => item.trim()).filter(Boolean),
        shopping_days: [...$('#food-shopping-days').children].map(row => ({
          day: row.querySelector('select').value, place: row.querySelector('input').value.trim(),
        })),
      };
      renderFoodContext(await foodApi('/api/meals/preferences', 'PUT', preferences));
      status.textContent = 'Preferences saved.';
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  };
  $('#food-import-form').onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = event.submitter;
    button.disabled = true;
    try {
      const file = form.elements.markdown.files[0];
      if (file.size > 24_000) throw new Error('Choose a Markdown file smaller than 24 KB.');
      const body = {request_id: crypto.randomUUID(), markdown: await file.text()};
      const draft = await foodApi('/api/meals/drafts', 'POST', body);
      form.reset();
      await loadFoodView('meals');
      await showFoodReview(draft.plan_id);
    } catch (error) { $('#food-status').textContent = error.message; }
    finally { button.disabled = false; }
  };
  for (const selector of ['#food-meal-tasks', '#food-shopping-tasks']) {
    $(selector).onclick = () => {
      const panel = $('#category-planner');
      panel.hidden = !panel.hidden;
      $(selector).setAttribute('aria-expanded', String(!panel.hidden));
      if (!panel.hidden) renderPlanner();
    };
  }
  $('#food-check-anylist').onclick = event => void foodShoppingAction(event.currentTarget,
    () => foodApi('/api/shopping/check', 'POST'));
  $('#food-log-purchase').onclick = showFoodPurchase;
  $('#food-trip-form').onsubmit = event => {
    event.preventDefault();
    const selected = foodSelected($('#food-checkoffs'));
    const reviewed = foodShopping.checkoffs.map(item => item.id);
    void foodShoppingAction(event.submitter,
      () => foodApi('/api/shopping/trip', 'POST', {selected, reviewed}), 'Trip reviewed.');
  };
}
