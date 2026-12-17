'use strict';

const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));
const nf = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 1});
const dateFormatter = new Intl.DateTimeFormat('ru-RU', {dateStyle: 'short', timeStyle: 'short'});
const n = value => nf.format(value);
const bonus = value => `${n(value)} Б`;
const rubles = value => `${n(value)} ₽`;
const duration = seconds => seconds >= 3600 ? `${n(seconds / 3600)} ч` : `${n(Math.round(seconds / 60))} мин`;
const date = value => value ? `<time datetime="${new Date(value * 1000).toISOString()}">${dateFormatter.format(value * 1000)}</time>` : '—';
const findGuest = id => view.data.guests.find(guest => guest.id === id);
const guestName = id => esc(findGuest(id)?.name || `Гость №${id}`);

const view = {data: null, busy: false, auth: 'login', memberTab: 'overview', adminTab: 'overview', adminDays: 7, guest: 0};
const ROLES = {guest: 'Посетитель', staff: 'Сотрудник', admin: 'Администратор'};
const demoSteps = [
  ['Личный кабинет Михаила', 'На карте видны QR-код, баланс и прогресс до следующей награды.', 'Перейти к приглашению'],
  ['Друг по реферальному коду', 'Создадим Максима с кодом Михаила. Бонусы появятся после первого завершённого визита.', 'Пригласить Максима'],
  ['Кабинет сотрудника', 'Максим появился в реестре. Перейдём на ресепшен и откроем его карточку.', 'Перейти на ресепшен'],
  ['Начало первого визита', 'Сотрудник отмечает приход. Визит становится активным.', 'Отметить приход'],
  ['Завершение визита', 'Сотрудник отмечает уход. Сервер рассчитает длительность и проверит право на награды.', 'Завершить визит'],
  ['Награды обоим участникам', 'Михаил получил +200 Б, Максим +100 Б. Посмотрите, как изменились их балансы.', 'Показать журнал Михаила'],
  ['Десять часов в центре', 'У Анны накопилось девять часов. Добавим один час в ускоренном времени демо.', 'Завершить визит Анны'],
  ['Анна получила 500 бонусов', 'В журнале Анны есть начисление за время. Теперь она может оплатить игровую зону.', 'Перейти к оплате'],
  ['Оплата игровой зоны', 'Отправим заявку Анны на 500 Б и подтвердим её в роли сотрудника.', 'Оплатить 500 Б'],
  ['Аналитика центра', 'Оплата прошла. В кабинете администратора видны визиты, награды и списание.', 'Открыть аналитику'],
];

function button(label, action, attrs = {}, kind = 'secondary') {
  const values = Object.entries(attrs).map(([key, value]) => ` data-${key}="${esc(value)}"`).join('');
  return `<button type="button" class="button ${kind}" data-do="${action}"${values}>${esc(label)}</button>`;
}

function heading(title, description = '', eyebrow = '') {
  return `<div class="page-title">${eyebrow ? `<p class="eyebrow">${esc(eyebrow)}</p>` : ''}
    <h1>${esc(title)}</h1>${description ? `<p class="quiet">${esc(description)}</p>` : ''}</div>`;
}

function metric(label, value) {
  return `<div class="metric"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`;
}

function table(columns, rows, empty, id = '') {
  if (!rows.length) return `<p class="empty">${esc(empty)}</p>`;
  return `<div class="tablewrap" tabindex="0" role="region" aria-label="${esc(columns.filter(Boolean).join(', '))}">
    <table role="table" ${id ? `id="${id}"` : ''}>
      <thead role="rowgroup"><tr role="row">${columns.map(label =>
        `<th role="columnheader" scope="col">${label ? esc(label) : '<span class="sr-only">Действия</span>'}</th>`
      ).join('')}</tr></thead>
      <tbody role="rowgroup">${rows.map(row => `<tr role="row"${row.tag ? ` data-tag="${esc(row.tag)}"` : ''}>${
        (row.cells || row).map((cell, index) => columns[index]
          ? `<td role="cell"><span class="cell-label" aria-hidden="true">${esc(columns[index])}</span><div class="cell-value">${cell}</div></td>`
          : `<td role="cell" class="cell-action">${cell}</td>`).join('')
      }</tr>`).join('')}</tbody>
    </table>
  </div>`;
}

function tabs(labels, selected, action, name) {
  return `<nav class="tabs" aria-label="${esc(name)}">${Object.entries(labels).map(([key, label]) =>
    `<button type="button" data-do="${action}" data-view="${key}" aria-pressed="${key === selected}">${esc(label)}</button>`
  ).join('')}</nav>`;
}

function notify(message, type = '', {floating = !$('workspace').hidden || type === 'reward'} = {}) {
  const status = $('status');
  const feedback = $('feedback');
  const reward = type === 'reward';
  status.textContent = message;
  status.className = reward ? 'success' : type;
  $('dismiss-feedback').hidden = !floating;
  feedback.classList.toggle('floating', floating);
  feedback.hidden = !message;
  if (type === 'error' && !floating && !document.querySelector('dialog[open]') && status.getBoundingClientRect().bottom < 0) {
    status.scrollIntoView({block: 'nearest'});
  }
}

function signedBonus(amount) {
  return `${amount < 0 ? '−' : '+'}${bonus(Math.abs(amount))}`;
}

function bonusFeedback(action, payload, previous, current) {
  if (!previous) return '';
  const leads = {
    finish: 'Визит завершён.', pay: 'Оплата подтверждена.', adjust: 'Баланс скорректирован.',
    'review-decision': 'Отзыв проверен.',
  };
  let lead = leads[action] || '';
  if (action === 'demo-next') {
    lead = {4: 'Визит Максима завершён.', 6: 'Анна накопила 10 часов.', 8: 'Оплата подтверждена.'}[payload.step];
    if (!lead || current.demo.step !== payload.step + 1 || previous.demo?.step !== payload.step) return '';
    const before = new Map(previous.demo.people.map(person => [person.id, person.balance]));
    const changes = current.demo.people.map(person => [person, person.balance - (before.get(person.id) ?? 0)])
      .filter(([, amount]) => amount !== 0);
    return changes.length ? `${lead} ${describeBonusChanges(changes)}` : '';
  }

  const sameGuest = action === 'state' && current.session.role === 'guest' && previous.session.role === 'guest' &&
    previous.session.guest === current.session.guest && previous.session.demo === current.session.demo;
  if (!lead && !sameGuest) return '';
  const known = new Set(previous.ledger.map(item => item.id));
  const matches = {
    finish: item => item.event === payload.visit,
    pay: item => item.id === `pay:${payload.key}`,
    adjust: item => item.id.startsWith('adjust:') && item.guest === Number(payload.guest),
    'review-decision': item => item.id === `review:${payload.guest}`,
    state: () => true,
  };
  const people = new Map(current.guests.map(person => [person.id, person]));
  const totals = new Map();
  for (const item of current.ledger) {
    if (!item.amount || known.has(item.id) || !people.has(item.guest) || !matches[action](item)) continue;
    const key = `${item.guest}:${Math.sign(item.amount)}`;
    const total = totals.get(key) || [people.get(item.guest), 0];
    total[1] += item.amount;
    totals.set(key, total);
  }
  return totals.size ? [lead, describeBonusChanges([...totals.values()])].filter(Boolean).join(' ') : '';
}

function describeBonusChanges(changes) {
  return changes.map(([person, amount]) =>
    `${person.name} · ${amount > 0 ? 'начислено' : 'списано'} ${signedBonus(amount)} · баланс ${bonus(person.balance)}.`
  ).join(' ');
}

async function api(action, payload = {}, {silent = false} = {}) {
  if (view.busy) return null;
  const previous = view.data;
  view.busy = true;
  const trigger = document.activeElement;
  if (trigger instanceof HTMLButtonElement) trigger.disabled = true;
  if (!silent) notify('Выполняем запрос…');
  try {
    const response = await fetch('/api/' + action, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-HumanOS-Request': '1'},
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      if (response.status === 401 && action !== 'login') openEntry();
      throw new Error(data.error || 'Запрос не выполнен.');
    }
    if (action === 'scan') {
      closeScanner();
      view.guest = data.guest;
      render();
      notify('Посетитель найден по карте.', 'success');
      return data;
    }
    if (data.logout) {
      openEntry();
      notify('Вы вышли из аккаунта.', 'success');
      return data;
    }
    if (['login', 'register', 'demo', 'demo-reset'].includes(action)) {
      view.adminTab = 'overview';
      view.adminDays = 7;
      view.memberTab = 'overview';
      view.guest = 0;
      if (action === 'demo-reset' && $('guide-tools')) $('guide-tools').open = false;
      $('auth-password').value = '';
      $('recovery-password').value = '';
    }
    if (action === 'demo-next') {
      view.guest = data.session.guest;
      view.memberTab = data.demo.step === 6 || data.demo.step === 8 ? 'ledger' : 'overview';
      view.adminTab = 'overview';
    }
    if (action === 'role') {
      view.guest = data.session.guest;
      view.memberTab = 'overview';
    }
    const recoveryCode = data.recovery_code;
    delete data.recovery_code;
    view.data = data;
    render();
    const messages = {
      'member-reset-password': 'Код сброса создан.',
      login: 'Вы вошли в кабинет.', register: 'Аккаунт создан. Карта и код приглашения готовы.',
      start: 'Визит активен. Время прихода сохранено.', finish: 'Визит завершён. Бонусы рассчитаны.',
      request: 'Заявка отправлена сотруднику.', pay: 'Оплата подтверждена.',
      review: 'Отзыв отправлен на проверку.', 'demo-reset': 'Создана новая демонстрационная сессия.',
    };
    const reward = bonusFeedback(action, payload, previous, data);
    if (reward) notify(reward, 'reward');
    else notify(silent || ['demo-next', 'demo', 'role'].includes(action) ? '' : messages[action] || 'Изменения сохранены.',
      'success');
    if (recoveryCode) showRecoveryCode(recoveryCode);
    if (action === 'demo-next') {
      if (data.demo.step === demoSteps.length) {
        const title = document.querySelector('#view h1');
        title.tabIndex = -1;
        title.focus();
      } else {
        $('guide').querySelector('[data-do="demo-next"]')?.focus({preventScroll: true});
      }
    }
    return data;
  } catch (error) {
    if (action === 'scan') {
      $('camera-note').textContent = error.message || 'Код не распознан.';
      $('camera-note').classList.add('debit');
    }
    if (!silent) notify(error.message === 'Failed to fetch' ? 'Не удалось связаться с сервером.' : error.message, 'error');
    return null;
  } finally {
    view.busy = false;
    if (trigger instanceof HTMLButtonElement) trigger.disabled = false;
  }
}

function openEntry() {
  setPasswordVisibility(false);
  view.data = null;
  $('entry').hidden = false;
  $('workspace').hidden = true;
  $('logout').hidden = true;
  $('auth-form').reset();
  $('invite-note').hidden = true;
  authTab('login');
  $('top-note').textContent = 'ДС «Янтарный» · конкурсный стенд';
}

function passwordToggleField() {
  return $(view.auth === 'recover' ? 'recovery-password' : 'auth-password');
}

function setPasswordVisibility(visible) {
  const field = passwordToggleField();
  field.type = visible ? 'text' : 'password';
  $('password-toggle').setAttribute('aria-controls', field.id);
  $('password-toggle').textContent = visible ? 'Скрыть пароль' : 'Показать пароль';
  $('password-toggle').setAttribute('aria-pressed', visible);
}

$('password-toggle').addEventListener('click', () => setPasswordVisibility(passwordToggleField().type === 'password'));

function authTab(mode) {
  view.auth = mode;
  setPasswordVisibility(false);
  const register = mode === 'register';
  const recover = mode === 'recover';
  $('auth-password-label').textContent = recover ? 'Код сброса' : 'Пароль';
  $('auth-password').type = recover ? 'text' : 'password';
  $('recovery-password').type = 'password';
  $('auth-password').value = '';
  $('recovery-field').hidden = !recover;
  $('recovery-password').disabled = !recover;
  $('recovery-password').required = recover;
  $('recovery-password').value = '';
  $('name-field').hidden = !register;
  $('registration-fields').hidden = !register;
  for (const id of ['auth-name', 'auth-consent', 'auth-terms', 'auth-rules']) $(id).required = register;
  $('auth-password').minLength = register ? 10 : 1;
  $('auth-password').autocomplete = register ? 'new-password' : recover ? 'one-time-code' : 'current-password';
  $('auth-title').textContent = register ? 'Создайте аккаунт' : recover ? 'Восстановление доступа' : 'Вход в кабинет';
  $('auth-submit').textContent = register ? 'Зарегистрироваться' : recover ? 'Сохранить пароль и войти' : 'Войти';
  $('auth-description').textContent = register ? 'Укажите вымышленное имя и придумайте логин с demo-.' :
    recover ? 'Введите логин, код от администратора и придумайте новый пароль.' :
      'Войдите под своим логином посетителя или сотрудника.';
  document.querySelectorAll('[data-do="auth-tab"]').forEach(tab => tab.setAttribute('aria-pressed', tab.dataset.view === mode));
  notify('');
}

function guide(data, toolsOpen) {
  const {step, people} = data.demo;
  const done = step === demoSteps.length;
  const [title, body, next] = done ? [
    'Все этапы пройдены', 'Начисления и оплата видны в журнале.',
  ] : demoSteps[step];
  return `<div class="demo-guide">
    <div class="guide-top"><p class="eyebrow">Демо для жюри</p><span class="chip active">${done ? '10 из 10 выполнено' : `Шаг ${step + 1} из 10`}</span></div>
    <progress max="10" value="${step}" aria-label="Выполнено шагов"></progress>
    <div class="guide-step">
      <div><h2>${title}</h2><p class="quiet">${body}</p></div>
      ${done ? button('Пройти заново', 'demo-reset', {}, 'secondary small') :
        button(next + ' →', 'demo-next', {step}, 'primary small')}
    </div>
    <div class="guide-footer">
      <dl class="guide-balances" aria-label="Балансы участников">${people.map(person =>
        `<div><dt>${esc(person.name)}</dt><dd>${bonus(person.balance)}</dd></div>`).join('')}</dl>
      <details class="guide-tools" id="guide-tools" ${toolsOpen ? 'open' : ''}>
        <summary>Роли и перезапуск</summary>
        <div class="guide-roles" role="group" aria-label="Демонстрационные роли">
          ${Object.entries(ROLES).map(([role, label]) =>
            `<button type="button" class="button secondary small" data-do="role" data-role="${role}"
              aria-pressed="${role === data.session.role}">${esc(label)}</button>`).join('')}
          ${data.session.role === 'guest' ? `<label for="demo-person">Кабинет посетителя
            <select id="demo-person">
              ${people.map(person => `<option value="${person.id}" ${person.id === data.session.guest ? 'selected' : ''}>${esc(person.name)}</option>`).join('')}
            </select></label>` : ''}
          ${done ? '' : button('Начать заново', 'demo-reset', {}, 'secondary small')}
        </div>
      </details>
    </div>
  </div>`;
}

function render() {
  const data = view.data;
  const draft = $('view').querySelector('[data-form="review"] textarea')?.value;
  $('entry').hidden = true;
  $('workspace').hidden = false;
  $('logout').hidden = false;
  $('top-note').textContent = (data.session.demo ? 'Демо · ' : '') + ROLES[data.session.role];
  $('guide').hidden = !data.session.demo;
  $('guide').innerHTML = data.session.demo ? guide(data, $('guide-tools')?.open) : '';
  $('view').innerHTML = data.session.role === 'admin' ? adminPage(data) :
    data.session.role === 'staff' ? staffPage(data) : memberPage(data);
  const review = $('view').querySelector('[data-form="review"] textarea');
  if (review && draft !== undefined) review.value = draft;
}

function visitTable(visits, includeGuest = false, filterId = '') {
  return table([...(includeGuest ? ['Посетитель'] : []), 'Приход', 'Уход', 'Длительность'], visits.map(visit => ({
    tag: visit.finish === null ? 'active' : 'done',
    cells: [...(includeGuest ? [guestName(visit.guest)] : []), date(visit.start),
      visit.finish === null ? '<span class="chip active">В центре</span>' : date(visit.finish),
      visit.finish === null ? '—' : duration(Math.max(0, visit.finish - visit.start))],
  })), 'Посещений пока нет.', filterId);
}

const ledgerEvents = new Map([
  ['hours', 'Завершение визита'],
  ['regular', 'Завершение визита'],
  ['ref', 'Первый визит по приглашению'],
  ['welcome', 'Первый визит по приглашению'],
  ['pay', 'Оплата услуги'],
  ['review', 'Отзыв о визите'],
  ['adjust', 'Ручная корректировка'],
]);

function ledgerEvent(item) {
  const [prefix, kind] = String(item.id ?? '').split(':', 2);
  const title = ledgerEvents.get(prefix === 'v5' ? kind : prefix) || 'Бонусная операция';
  return item.event ? `<details class="event-details">
    <summary>${title}</summary><div class="event-reference"><span>Номер события</span><code>${esc(item.event)}</code></div>
  </details>` : title;
}

function ledgerTable(ledger, includeGuest = false, filterId = '') {
  return table(['Дата', ...(includeGuest ? ['Посетитель'] : []), 'Бонусы', 'Основание', 'Событие'],
    ledger.map(item => ({
      tag: item.amount < 0 ? 'debit' : 'credit',
      cells: [date(item.at), ...(includeGuest ? [guestName(item.guest)] : []),
        `<strong class="${item.amount < 0 ? 'debit' : item.amount > 0 ? 'credit' : ''}">${item.amount ? signedBonus(item.amount) : bonus(0)}</strong>`,
        esc(item.reason), ledgerEvent(item)],
    })), 'Бонусных операций пока нет.', filterId);
}

function paymentTable(payments, byGuest = false) {
  return table([...(byGuest ? ['Посетитель'] : []), 'Услуга', 'Стоимость', 'Бонусами', 'К оплате в ₽', 'Статус'],
    payments.map(item => [...(byGuest ? [guestName(item.guest)] : []), esc(item.service), rubles(item.rubles),
      bonus(item.price), rubles(Math.max(0, item.rubles - item.price * item.rate)),
      item.status === 'paid' ? 'Подтверждена' : '<span class="chip active">Ожидает</span>']),
    'Заявок пока нет.');
}

function referralStatus(item) {
  return item.rewarded ? 'Награда начислена' : item.visited ? 'Визит завершён' : 'Ожидает первого визита';
}

function memberPage(data) {
  const guest = data.guests[0];
  const {member, session} = data;
  const rules = session.rules;
  const sections = {overview: 'Кабинет', visits: 'Визиты', ledger: 'Бонусы', payments: 'Оплата', inbox: 'Уведомления', profile: 'Профиль'};
  let content = '';
  if (view.memberTab === 'overview') {
    const up = Math.min(member.seconds, rules.hours * 3600);
    const card = `<section class="member-card">
      <div class="member-identity"><div><p class="eyebrow">Карта посетителя № ${guest.id}</p><h2>${esc(guest.name)}</h2>
      <span class="balance">${bonus(guest.balance)}</span><p class="quiet">${data.visits.some(visit => visit.finish === null) ? 'Сейчас в центре' : 'Активного визита нет'}</p><p class="quiet">1 Б = ${rubles(rules.bonus_rate)}</p></div>
      <img src="/api/card.svg" alt="QR-код карты посетителя" width="136" height="136"></div>
      <details><summary>Показать код для сотрудника</summary><code>${esc('HOS5:' + member.card)}</code></details>
    </section>`;
    const perks = `<section class="panel stack"><div><h2>Прогресс</h2><p class="quiet">Всего в центре ${duration(guest.seconds)} · ${n(guest.completed)} завершённых визитов</p></div>
      <div><p><strong>${duration(up)} из ${rules.hours} ч</strong> · ${bonus(rules.hours_reward)} за время</p>
      <progress value="${up}" max="${rules.hours * 3600}" aria-label="Время до награды"></progress></div>
      <div><p><strong>${Math.min(member.visits, rules.threshold)} из ${rules.threshold}</strong> · ${bonus(rules.regular)} за регулярность</p>
      <progress value="${Math.min(member.visits, rules.threshold)}" max="${rules.threshold}" aria-label="Визиты до награды"></progress></div>
    </section>`;
    const referral = `<section class="panel stack"><div><h2>Пригласить друга</h2>
      <p class="quiet">После первого завершённого визита вы получите ${bonus(rules.referral)}, друг получит ${bonus(rules.welcome)}.</p></div>
      <div class="referral-share">
        <div class="referral-field"><label for="referral-code">Ваш реферальный код</label>
          <div class="referral-control">
            <input id="referral-code" class="referral-code" type="text" value="${esc(member.code)}" readonly>
            ${button('Копировать код', 'copy-code')}
          </div>
        </div>
        ${session.demo ? '<p class="quiet referral-demo-note">Код действует в этой демосессии.</p>' : `
          <div class="referral-field"><label for="referral-link">Реферальная ссылка</label>
            <div class="referral-control">
              <input id="referral-link" class="referral-link" type="text" value="${esc(referralUrl(member.code))}" readonly>
              ${button('Копировать ссылку', 'copy-link')}
            </div>
          </div>`}
      </div>
      <div class="metric-grid">${metric('Приглашено', n(data.invitations.length))}
      ${metric('Посетили', n(data.invitations.filter(item => item.visited).length))}
      ${metric('Получено', bonus(data.referral_earned))}</div>
      ${table(['Друг', 'Статус'], data.invitations.map(item => [esc(item.name), referralStatus(item)]), 'Приглашённых пока нет.')}
    </section>`;
    content = `<div class="member-layout">${card}${perks}</div>${referral}`;
  }
  if (view.memberTab === 'visits') content = `<section class="panel"><div class="section-head"><h2>История посещений</h2></div>${visitTable(data.visits)}</section>`;
  if (view.memberTab === 'ledger') content = `<section class="panel"><div class="section-head"><h2>Бонусные операции</h2>
    <strong>Баланс ${bonus(guest.balance)}</strong></div>${ledgerTable(data.ledger)}</section>`;
  if (view.memberTab === 'payments') {
    const services = data.catalog.map(service => {
      const cap = Math.min(guest.balance, Math.floor(service.rubles * rules.max_percent / (100 * rules.bonus_rate)));
      return `<form class="panel service" data-form="payment" data-sku="${service.id}">
        <h3>${esc(service.name)}</h3><p class="quiet">Демоуслуга · ${rubles(service.rubles)}</p>
        ${cap ? `<label>Списать бонусов <input name="amount" type="number" min="1" max="${cap}" value="${cap}" required></label>
        <button class="button primary" type="submit">Запросить оплату</button>` : '<p class="empty">Бонусная оплата сейчас недоступна.</p>'}
      </form>`;
    }).join('');
    content = `<div class="subgrid">${services}</div><section class="panel"><div class="section-head"><h2>Заявки на оплату</h2></div>
      <p class="quiet">Списание происходит после подтверждения сотрудником.</p>${paymentTable(data.payments)}</section>`;
  }
  if (view.memberTab === 'inbox') {
    const review = data.reviews[0];
    const reviewStates = {pending: 'На проверке', approved: 'Одобрен', rejected: 'Отклонён'};
    const updates = [
      ...data.ledger.filter(item => item.amount !== 0).map(item => ({at: item.at, amount: item.amount,
        title: item.amount > 0 ? 'Начислены бонусы' : 'Списаны бонусы', line: item.reason})),
      ...data.notices.map(item => ({at: item.at, title: 'Объявление клуба', line: item.body})),
      ...(review ? [{at: review.decided_at || review.submitted_at, title: 'Отзыв', line: reviewStates[review.status]}] : []),
    ].sort((a, b) => (b.at || 0) - (a.at || 0));
    content = `<section class="panel"><div class="section-head"><h2>Уведомления</h2>
      ${button('Обновить', 'refresh-member', {}, 'secondary small')}</div>
      ${updates.length ? `<ul class="notification-list">${updates.map(item => `<li class="notification">
        <div><strong>${esc(item.title)}</strong><p class="quiet">${esc(item.line)}</p></div>
        <div class="notification-meta">${item.amount ? `<strong class="${item.amount > 0 ? 'credit' : 'debit'}">${signedBonus(item.amount)}</strong>` : ''}${date(item.at)}</div>
      </li>`).join('')}</ul>` : '<p class="empty">Новых событий пока нет.</p>'}</section>
      <section class="panel stack"><h2>Отзыв о визите</h2><p class="quiet">${bonus(rules.review_reward)} однократно после проверки.</p>
      ${review ? `<p><strong>${reviewStates[review.status]}</strong> ${esc(review.decision)}</p>` :
        '<form class="stack" data-form="review"><label>Ваш отзыв <textarea name="body" minlength="10" maxlength="1500" required></textarea></label><div><button class="button primary" type="submit">Отправить на проверку</button></div></form>'}
      </section>`;
  }
  if (view.memberTab === 'profile') content = `<section class="panel stack"><h2>Профиль посетителя</h2>
    <p>${esc(guest.name)} · карта № ${guest.id}</p><p><a href="/rules">Правила программы лояльности</a></p></section>`;
  return heading(`Кабинет · ${guest.name}`, '', 'Посетитель') + tabs(sections, view.memberTab, 'member-tab', 'Кабинет посетителя') + content;
}

function staffPage(data) {
  const guest = findGuest(view.guest) || data.guests[0];
  const active = data.visits.filter(visit => visit.finish === null);
  const roster = table(['Посетитель', 'Баланс', 'Статус', ''],
    data.guests.map(person => [`${esc(person.name)} <span class="quiet">№ ${person.id}</span>`, bonus(person.balance),
      !person.enabled ? 'Приостановлен' : active.some(visit => visit.guest === person.id) ? '<span class="chip active">В центре</span>' : 'Вне центра',
      button('Открыть', 'select-guest', {guest: person.id}, 'secondary small')]), 'Посетителей пока нет.', 'staff-roster');
  let detail = '';
  if (guest) {
    const own = active.find(visit => visit.guest === guest.id);
    const pending = data.payments.filter(item => item.guest === guest.id && item.status === 'pending');
    const operations = own ? button('Завершить визит', 'finish', {visit: own.id}, 'primary') :
      (guest.enabled ? button('Отметить приход', 'start', {guest: guest.id}, 'primary') : '');
    detail = `<section class="panel stack"><div class="section-head"><h2>${esc(guest.name)}</h2><span class="chip">Карта № ${guest.id}</span></div>
      <div class="metric-grid">${metric('Баланс', bonus(guest.balance))}${metric('Время в центре', duration(guest.seconds))}</div>
      <div class="actions">${operations}
      ${own && data.session.demo ? button('Завершить +1 демочас', 'finish-hour', {visit: own.id}) : ''}</div>
      <div><h3>Заявки на оплату</h3>${pending.map(item => `<div class="row"><div><strong>${esc(item.service)}</strong>
        <p class="quiet">Списать ${bonus(item.price)} · остаток к оплате ${rubles(Math.max(0, item.rubles - item.price * item.rate))}</p></div>
        ${button('Подтвердить', 'pay', {key: item.id}, 'secondary small')}</div>`).join('') || '<p class="empty">Ожидающих заявок нет.</p>'}</div>
      <div><h3>Посещения</h3>${visitTable(data.visits.filter(visit => visit.guest === guest.id))}</div>
    </section>`;
  }
  return heading('Ресепшен', `Сейчас в центре ${n(active.length)}`, 'Сотрудник') +
    `<div class="subgrid"><section class="panel"><div class="section-head"><h2>Реестр</h2>${button('Считать QR', 'open-scan', {}, 'secondary small')}</div>
       <label class="spaced">Найти по имени или номеру <input type="search" data-filter="staff-roster"></label>${roster}</section>${detail}</div>`;
}

function referralUrl(code) {
  const url = new URL('/', location.origin);
  url.searchParams.set('ref', code);
  return url.href;
}

async function copyCode(link) {
  const field = $(link ? 'referral-link' : 'referral-code');
  try {
    await navigator.clipboard.writeText(field.value);
    notify(link ? 'Ссылка скопирована.' : 'Код скопирован.', 'success');
  } catch {
    field.focus();
    field.select();
    notify('Значение выделено. Скопируйте его вручную.');
  }
}

async function refreshDashboard(message) {
  const panel = $('view');
  panel.setAttribute('aria-busy', 'true');
  try {
    const updated = await api('state', {}, {silent: true});
    if (!updated && view.data) {
      render();
      notify(message, 'error', {floating: true});
    }
  } finally {
    panel.removeAttribute('aria-busy');
  }
}

let cameraStream;
let cameraLoop;
let scanGeneration = 0;

function stopCamera() {
  scanGeneration += 1;
  clearTimeout(cameraLoop);
  cameraStream?.getTracks().forEach(track => track.stop());
  cameraStream = null;
  $('camera').srcObject = null;
  $('camera').hidden = true;
}

function closeScanner() {
  stopCamera();
  if ($('scanner').open) $('scanner').close();
}

async function openScanner() {
  const dialog = $('scanner');
  const video = $('camera');
  const note = $('camera-note');
  note.className = 'quiet';
  note.textContent = 'Наведите камеру на QR-код или вставьте код с карты.';
  $('scan-form').reset();
  dialog.showModal();
  const generation = ++scanGeneration;
  if (!navigator.mediaDevices?.getUserMedia || typeof jsQR !== 'function') {
    note.textContent = 'Камера недоступна. Введите код с карты вручную.';
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: {ideal: 'environment'}}, audio: false});
    if (generation !== scanGeneration) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    cameraStream = stream;
    video.srcObject = stream;
    video.hidden = false;
    await video.play();
  } catch {
    if (generation === scanGeneration) {
      stopCamera();
      note.textContent = 'Камера недоступна. Введите код с карты вручную.';
    }
    return;
  }
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', {willReadFrequently: true});
  function detect() {
    if (!dialog.open || generation !== scanGeneration) return;
    if (video.readyState >= 2 && video.videoWidth) {
      const scale = Math.min(1, 640 / video.videoWidth);
      canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
      canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const image = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const code = jsQR(image.data, image.width, image.height, {inversionAttempts: 'dontInvert'})?.data;
      if (code && /^HOS5:[A-Za-z0-9_-]{32}$/.test(code)) {
        stopCamera();
        $('scan-form').elements.card.value = code;
        api('scan', {card: code});
        return;
      }
    }
    cameraLoop = setTimeout(detect, 160);
  }
  detect();
}
$('scanner').addEventListener('close', stopCamera);

const confirmation = document.createElement('dialog');
confirmation.setAttribute('aria-labelledby', 'confirm-title');
confirmation.innerHTML = `<form method="dialog" class="stack">
  <h2 id="confirm-title"></h2><p id="confirm-detail" class="quiet"></p>
  <div class="actions"><button type="submit" class="button secondary" value="cancel" autofocus>Отмена</button>
    <button type="submit" class="button primary" value="accept">Подтвердить</button></div></form>`;
document.body.append(confirmation);

function showRecoveryCode(code) {
  $('recovery-code').textContent = code;
  $('recovery-copy-status').textContent = '';
  $('recovery-dialog').showModal();
}

$('recovery-copy').addEventListener('click', async () => {
  const output = $('recovery-code');
  try {
    await navigator.clipboard.writeText(output.textContent);
    $('recovery-copy-status').textContent = 'Код скопирован.';
  } catch {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(output);
    selection.removeAllRanges();
    selection.addRange(range);
    $('recovery-copy-status').textContent = 'Код выделен. Скопируйте его вручную.';
  }
});
$('recovery-dialog').addEventListener('close', () => {
  $('recovery-code').textContent = '';
  $('recovery-copy-status').textContent = '';
});

function confirmAction(title, detail) {
  $('confirm-title').textContent = title;
  $('confirm-detail').textContent = detail;
  confirmation.returnValue = 'cancel';
  confirmation.showModal();
  return new Promise(resolve => confirmation.addEventListener('close', () =>
    resolve(confirmation.returnValue === 'accept'), {once: true}));
}

function filterTable(id) {
  const keyword = document.querySelector(`[data-filter="${id}"]`)?.value.trim().toLocaleLowerCase('ru') || '';
  const tag = document.querySelector(`[data-tag-filter="${id}"]`)?.value || '';
  const target = $(id);
  if (!target) return;
  let visible = 0;
  target.querySelectorAll('tbody tr').forEach(row => {
    const cells = [...row.querySelectorAll('.cell-value')].map(cell => cell.textContent).join(' ');
    row.hidden = !(cells.toLocaleLowerCase('ru').includes(keyword) && (!tag || row.dataset.tag === tag));
    if (!row.hidden) visible += 1;
  });
  const result = target.parentElement.nextElementSibling;
  if (result?.dataset.filterEmpty === id) result.hidden = visible !== 0;
}

document.addEventListener('input', event => {
  if (event.target.dataset.filter) filterTable(event.target.dataset.filter);
  if (event.target.id === 'invite') $('invite-note').hidden = true;
});
document.addEventListener('change', event => {
  if (event.target.dataset.tagFilter) filterTable(event.target.dataset.tagFilter);
  if (event.target.id === 'demo-person') api('role', {role: 'guest', guest: Number(event.target.value)});
  if (event.target.id === 'analytics-period') {
    view.adminDays = Number(event.target.value);
    render();
    $('analytics-period').focus();
  }
});

document.addEventListener('click', async event => {
  const trigger = event.target.closest('[data-do]');
  if (!trigger || view.busy) return;
  const {do: action, role, step, key, visit, guest, enabled, login} = trigger.dataset;
  if (action === 'auth-tab') authTab(trigger.dataset.view);
  if (action === 'dismiss-feedback') {
    notify('');
    const target = $('guide').querySelector('[data-do="demo-next"], [data-do="demo-reset"]') ||
      $('view').querySelector('h1');
    if (target) {
      if (target.tagName === 'H1') target.tabIndex = -1;
      target.focus({preventScroll: true});
    }
  }
  if (action === 'demo' || action === 'logout') api(action);
  if (action === 'demo-reset' && await confirmAction('Начать демо заново?', 'Будет создана новая изолированная сессия.')) api(action);
  if (action === 'demo-next') api(action, {step: Number(step)});
  if (action === 'role') api(action, {role});
  if (action === 'copy-code' || action === 'copy-link') copyCode(action === 'copy-link');
  if (action === 'open-scan') openScanner();
  if (action === 'close-scan') closeScanner();
  if (action === 'member-tab') {
    view.memberTab = trigger.dataset.view;
    if (view.memberTab === 'inbox') await refreshDashboard('Не удалось обновить уведомления.');
    else render();
    $('view').querySelector('.tabs [aria-pressed=true]')?.focus({preventScroll: true});
  }
  if (action === 'refresh-member') {
    await refreshDashboard('Не удалось обновить уведомления.');
    $('view').querySelector('[data-do="refresh-member"]')?.focus({preventScroll: true});
  }
  if (action === 'admin-tab') {
    view.adminTab = trigger.dataset.view;
    if (view.adminTab === 'overview') await refreshDashboard('Не удалось обновить аналитику.');
    else render();
    $('view').querySelector('.tabs [aria-pressed=true]')?.focus({preventScroll: true});
  }
  if (action === 'select-guest') { view.guest = Number(guest); render(); }
  if (action === 'start') api(action, {guest: Number(guest)});
  if (action === 'finish' || action === 'finish-hour') api('finish', {visit, hour: action === 'finish-hour'});
  if (action === 'pay' && await confirmAction('Подтвердить оплату?', 'Бонусы будут списаны с баланса выбранного посетителя.')) api(action, {key});
  if (action === 'notice-archive' && await confirmAction('Скрыть объявление?', 'Оно останется в журнале администратора.')) api(action, {key});
  if (action === 'member-status' || action === 'staff-status') {
    const title = enabled === '1' ? 'Включить доступ?' : 'Приостановить доступ?';
    if (await confirmAction(title, 'Изменение применяется сразу.')) api(action, {guest: Number(guest), login, enabled: Number(enabled)});
  }
});

function operationKey(form, payload) {
  const fingerprint = JSON.stringify(payload);
  if (form.dataset.fingerprint !== fingerprint) {
    form.dataset.fingerprint = fingerprint;
    form.dataset.key = crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16)).join('-');
  }
  return form.dataset.key;
}

document.addEventListener('submit', async event => {
  const form = event.target;
  const action = form.dataset.form;
  if (!action && form.id !== 'auth-form' && form.id !== 'scan-form') return;
  event.preventDefault();
  if (view.busy) return;
  const payload = Object.fromEntries(new FormData(form));
  if (form.id === 'auth-form') {
    for (const field of ['consent', 'terms', 'rules']) payload[field] = Boolean(payload[field]);
    const success = await api(view.auth === 'recover' ? 'login' : view.auth, payload);
    if (success && location.search) history.replaceState(null, '', '/');
  } else if (form.id === 'scan-form') {
    await api('scan', payload);
  } else if (action === 'payment') {
    payload.service = form.dataset.sku;
    payload.key = operationKey(form, payload);
    await api('request', payload);
  } else if (action === 'member-reset-password') {
    if (await confirmAction('Создать код сброса?', 'Прежний пароль и сеансы посетителя перестанут действовать.')) {
      await api(action, payload);
    }
  } else if (action === 'adjust') {
    if (await confirmAction('Сохранить корректировку?', `Изменение баланса на ${payload.amount} Б попадёт в журнал аудита.`)) {
      payload.key = operationKey(form, payload);
      await api(action, payload);
    }
  } else {
    if (action === 'notice') payload.key = operationKey(form, payload);
    if (action === 'review-decision') payload.status = event.submitter?.value;
    if (['review', 'notice', 'rules', 'staff-create', 'review-decision'].includes(action)) await api(action, payload);
  }
});

document.addEventListener('DOMContentLoaded', async () => {
  const params = new URLSearchParams(location.search);
  const target = params.get('open');
  const invite = params.get('ref')?.trim();
  if (invite && /^[0-9A-Za-z]{6}$/.test(invite)) {
    openEntry();
    authTab('register');
    $('invite').value = invite.toUpperCase();
    $('invite-note').hidden = false;
    $('auth-panel').scrollIntoView({behavior: 'instant'});
    return;
  }
  notify('Загружаем HumanOS…');
  const state = await api('state', {}, {silent: true});
  if (!state) {
    openEntry();
    notify('');
  }
  if (target === 'demo') {
    // Remove the entry intent so reopening or refreshing preserves the demo's progress.
    params.delete('open');
    const query = params.toString();
    history.replaceState(null, '', location.pathname + (query ? '?' + query : '') + location.hash);
    if (!state || (!state.session.demo && await confirmAction('Открыть демо?', 'Текущий сеанс кабинета завершится.'))) {
      await api('demo');
    }
  } else if (target === 'cabinet' && !state) {
    $('auth-panel').scrollIntoView({block: 'start'});
    $('auth-form').elements.login.focus({preventScroll: true});
  }
});
