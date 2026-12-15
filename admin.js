'use strict';

const ADMIN_TABS = {
  overview: 'Обзор', people: 'Посетители', visits: 'Визиты', ledger: 'Бонусы',
  payments: 'Оплата', referrals: 'Приглашения', reviews: 'Отзывы', rules: 'Правила',
  notices: 'Объявления', staff: 'Сотрудники', audit: 'Аудит',
};

function filters(id, options, placeholder = 'Поиск по таблице') {
  return `<div class="filters"><label>${esc(placeholder)}
    <input type="search" data-filter="${id}"></label>
    ${options ? `<label>Фильтр <select data-tag-filter="${id}"><option value="">Все записи</option>
       ${Object.entries(options).map(([key, label]) => `<option value="${key}">${esc(label)}</option>`).join('')}
    </select></label>` : ''}</div>`;
}

const noMatch = id => `<p class="empty" data-filter-empty="${id}" hidden>По вашему запросу ничего не найдено.</p>`;
const panel = (title, content) => `<section class="panel"><div class="section-head"><h2>${esc(title)}</h2></div>${content}</section>`;

function adminOverview(data) {
  const complete = data.visits.filter(visit => visit.finish !== null);
  const added = data.ledger.reduce((sum, item) => sum + Math.max(0, item.amount), 0);
  const spent = data.ledger.reduce((sum, item) => sum - Math.min(0, item.amount), 0);
  const seconds = complete.reduce((sum, visit) => sum + Math.max(0, visit.finish - visit.start), 0);
  const lines = Array.from({length: 7}, (_, index) => {
    const day = new Date();
    day.setHours(0, 0, 0, 0);
    day.setDate(day.getDate() - 6 + index);
    const next = new Date(day);
    next.setDate(next.getDate() + 1);
    const count = data.visits.filter(visit => visit.start >= day.getTime() / 1000 && visit.start < next.getTime() / 1000).length;
    return {day: day.toLocaleDateString('ru-RU', {weekday: 'short'}), count};
  });
  const max = Math.max(1, ...lines.map(item => item.count));
  return `<div class="metric-grid">
    ${metric('Посетители', n(data.guests.length))}${metric('Сейчас в центре', n(data.visits.length - complete.length))}
    ${metric('Завершено визитов', n(complete.length))}${metric('Время посещений', duration(seconds))}
  </div><div class="metric-grid">
    ${metric('Начислено', bonus(added))}${metric('Списано', bonus(spent))}
    ${metric('Реферальные визиты', n(data.invitations.filter(item => item.visited).length))}
    ${metric('Повторные гости', n(data.guests.filter(item => item.completed >= 2).length))}
  </div><div class="subgrid">
    ${panel('Посещения за 7 дней', `<ul class="chart-list">${lines.map(item => `<li><span>${item.day}</span>
      <progress max="${max}" value="${item.count}" aria-label="${item.day}"></progress><strong>${item.count}</strong></li>`).join('')}</ul>`)}
    ${panel('Последние бонусные операции', ledgerTable(data.ledger.slice(0, 4), true))}
  </div>`;
}

function adminPeople(data) {
  const guest = findGuest(view.guest) || data.guests[0];
  const roster = table(['Имя', 'Логин', 'Баланс', 'Визиты', 'Отметка', ''], data.guests.map(person => ({
    tag: person.enabled ? 'enabled' : 'disabled',
    cells: [`${esc(person.name)} <span class="quiet">№ ${person.id}</span>`, esc(person.login || '—'),
      bonus(person.balance), n(person.completed), person.enabled ? 'Доступен' : 'Приостановлен',
      button('Открыть', 'select-guest', {guest: person.id}, 'secondary small')],
  })), 'Посетителей пока нет.', 'admin-people');
  const list = panel('Реестр посетителей', filters('admin-people', {enabled: 'Доступен', disabled: 'Приостановлен'},
    'Имя, логин или номер') + roster + noMatch('admin-people'));
  if (!guest) return list;
  const details = `<div class="stack">
    <p>Баланс <strong>${bonus(guest.balance)}</strong> · в центре ${duration(guest.seconds)}</p>
    <p class="quiet">Редакция документов ${esc(guest.version || '—')}<br>
      Согласие ${date(guest.consent)} · соглашение ${date(guest.terms)} · правила ${date(guest.rules)}</p>
    <div>${guest.login ? button(guest.enabled ? 'Приостановить доступ' : 'Включить доступ',
      'member-status', {guest: guest.id, enabled: guest.enabled ? 0 : 1}) : ''}</div>
    <div><h3>Корректировка бонусов</h3>
      <form class="form-grid spaced" data-form="adjust">
        <input type="hidden" name="guest" value="${guest.id}">
        <label>Сумма со знаком <input name="amount" type="number" min="-100000" max="100000" placeholder="Например, 100" required></label>
        <label>Основание <input name="reason" maxlength="200" required></label>
        <div><button class="button primary" type="submit">Сохранить</button></div>
      </form></div>
    <div><h3>История баланса</h3>${ledgerTable(data.ledger.filter(item => item.guest === guest.id))}</div>
    </div>`;
  return list + panel(guest.name, details);
}

function adminRules(data) {
  const groups = [
    ['Посещения', {
      hours: ['Часов до награды', 1, 1000], hours_reward: ['Бонусов за время', 0, 100000],
      threshold: ['Визитов до награды', 1, 1000], regular: ['Бонусов за регулярность', 0, 100000],
    }],
    ['Приглашения и отзывы', {
      referral: ['Бонусов пригласившему', 0, 100000], welcome: ['Бонусов приглашённому', 0, 100000],
      review_reward: ['Бонусов за одобренный отзыв', 0, 100000],
    }],
    ['Оплата', {bonus_rate: ['Рублей за 1 бонус', 1, 100], max_percent: ['Доля оплаты бонусами, %', 0, 100]}],
  ];
  return `<form class="stack" data-form="rules">
    ${groups.map(([name, fields]) => panel(name, `<div class="form-grid">${Object.entries(fields).map(([key, [title, min, max]]) =>
      `<label>${title}<input type="number" name="${key}" min="${min}" max="${max}" value="${data.session.rules[key]}" required></label>`
    ).join('')}</div>`)).join('')}
    <p class="quiet">Новые правила применяются к следующим начислениям и заявкам на оплату.</p>
    <div><button class="button primary" type="submit">Сохранить правила</button></div></form>`;
}

function adminNotices(data) {
  const form = `<form class="form-grid" data-form="notice">
    <label class="full">Сообщение для гостей<textarea name="body" maxlength="500" required></textarea></label>
    <div><button class="button primary" type="submit">Опубликовать</button></div></form>`;
  const announcements = table(['Дата', 'Объявление', 'Состояние', ''], data.notices.map(item => [
    date(item.at), esc(item.body), item.archived ? 'В архиве' : 'Опубликовано',
    item.archived ? '' : button('Архивировать', 'notice-archive', {key: item.id}, 'secondary small'),
  ]), 'Объявлений пока нет.');
  return panel('Новое объявление', form) + panel('Объявления', announcements);
}

function adminStaff(data) {
  const roster = table(['Имя', 'Логин', 'Доступ', ''], data.staff.map(item => [
    esc(item.display_name || 'Сотрудник ресепшена'), esc(item.login), item.enabled ? 'Включён' : 'Приостановлен',
    data.session.demo ? '' : button(item.enabled ? 'Приостановить' : 'Включить',
      'staff-status', {login: item.login, enabled: item.enabled ? 0 : 1}, 'secondary small'),
  ]), 'Учётных записей сотрудников пока нет.');
  const form = data.session.demo ? '' : panel('Новая учётная запись сотрудника', `<form class="form-grid" data-form="staff-create">
    <label>Имя<input name="name" maxlength="100" required></label>
    <label>Логин<input name="login" maxlength="60" required autocomplete="off"></label>
    <label>Временный пароль<input name="password" type="password" minlength="12" maxlength="128" required autocomplete="new-password"></label>
    <div><button class="button primary" type="submit">Создать</button></div></form>`);
  return panel('Сотрудники', roster + '<p class="spaced"><a href="/staff-policy" target="_blank" rel="noopener">Регламент сотрудников</a></p>') + form;
}

function adminReviews(data) {
  const state = {approved: 'Одобрен', rejected: 'Отклонён', pending: 'На проверке'};
  const reviews = data.reviews.map(item => `<article class="row"><div class="stack"><div>
    <strong>${guestName(item.guest)}</strong> · ${date(item.submitted_at)} · <span class="chip">${state[item.status]}</span>
    <p class="spaced">${esc(item.body)}</p>${item.decision ? `<p class="quiet">${esc(item.decision)}</p>` : ''}</div>
    ${item.status === 'pending' ? `<form data-form="review-decision" class="form-grid">
      <input type="hidden" name="guest" value="${item.guest}">
      <label>Причина отклонения <input name="reason" maxlength="200"></label><div class="actions">
      <button type="submit" class="button primary small" value="approved">Одобрить</button>
      <button type="submit" class="button secondary small" value="rejected">Отклонить</button></div></form>` : ''}</div></article>`);
  return panel('Проверка отзывов', reviews.join('') || '<p class="empty">Отзывов пока нет.</p>');
}

function adminPage(data) {
  const sections = {
    overview: () => adminOverview(data), people: () => adminPeople(data),
    visits: () => panel('Посещения', filters('admin-visits', {active: 'В центре', done: 'Завершены'}) +
      visitTable(data.visits, true, 'admin-visits') + noMatch('admin-visits')),
    ledger: () => panel('Журнал бонусов', filters('admin-ledger', {credit: 'Начисление', debit: 'Списание'}) +
      ledgerTable(data.ledger, true, 'admin-ledger') + noMatch('admin-ledger')),
    payments: () => panel('Заявки на оплату', paymentTable(data.payments, true)),
    referrals: () => panel('Реферальная программа', table(['Пригласивший', 'Приглашённый', 'Статус'],
      data.invitations.map(item => [guestName(item.ref), esc(item.name), referralStatus(item)]), 'Приглашённых пока нет.')),
    reviews: () => adminReviews(data), rules: () => adminRules(data),
    notices: () => adminNotices(data), staff: () => adminStaff(data),
    audit: () => panel('Аудит действий', filters('admin-audit') + table(['Дата', 'Автор', 'Действие', 'Цель', 'Подробности'],
      data.audit.map(item => [date(item.at), esc(item.actor), esc(item.action), esc(item.target), esc(item.detail)]),
      'Административных действий пока нет.', 'admin-audit') + noMatch('admin-audit')),
  };
  return heading('Управление центром', '', 'Администратор') + tabs(ADMIN_TABS, view.adminTab, 'admin-tab', 'Разделы администратора') +
    sections[view.adminTab]();
}
