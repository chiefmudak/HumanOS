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

const reportingZone = 'Europe/Kaliningrad';
const reportDay = new Intl.DateTimeFormat('sv-SE', {
  timeZone: reportingZone, year: 'numeric', month: '2-digit', day: '2-digit',
});
const chartDay = new Intl.DateTimeFormat('ru-RU', {timeZone: reportingZone, day: 'numeric', month: 'short'});

function analyticsPeriod(data, days) {
  const end = Date.parse(reportDay.format(new Date()) + 'T12:00:00Z');
  const buckets = Array.from({length: days}, (_, index) => {
    const day = new Date(end - (days - index - 1) * 86_400_000);
    return {key: reportDay.format(day), label: chartDay.format(day), visits: 0};
  });
  const calendar = new Map(buckets.map(day => [day.key, day]));
  for (const visit of data.visits) {
    const day = calendar.get(reportDay.format(visit.start * 1000));
    if (day) day.visits += 1;
  }
  const bonuses = {added: 0, spent: 0, credits: 0, debits: 0};
  for (const item of data.ledger) {
    if (!calendar.has(reportDay.format(item.at * 1000))) continue;
    if (item.amount > 0) {
      bonuses.added += item.amount;
      bonuses.credits += 1;
    } else if (item.amount < 0) {
      bonuses.spent -= item.amount;
      bonuses.debits += 1;
    }
  }
  return {buckets, bonuses};
}

function visitChart(buckets) {
  const total = buckets.reduce((sum, day) => sum + day.visits, 0);
  if (!total) return '<p class="empty">В выбранный период посещений не было.</p>';
  const max = Math.max(...buckets.map(day => day.visits));
  return `<p class="quiet">Всего за период <strong>${n(total)}</strong></p>
    <ul class="visit-chart" aria-label="Начатые визиты по дням">${buckets.map(day => `<li>
      <time datetime="${day.key}">${day.label}</time>
      <meter min="0" max="${max}" value="${day.visits}" aria-label="Визиты за ${day.label}"></meter>
      <strong>${n(day.visits)}</strong></li>`).join('')}</ul>`;
}

function bonusChart(period) {
  const {added, spent, credits, debits} = period;
  if (!credits && !debits) return '<p class="empty">В выбранный период бонусных операций не было.</p>';
  const max = Math.max(added, spent);
  const rows = [
    {label: 'Начислено', amount: added, count: credits, tone: 'credit'},
    {label: 'Списано', amount: spent, count: debits, tone: 'debit'},
  ];
  return `<dl class="bonus-chart">${rows.map(row => `<div class="bonus-chart-row">
    <dt>${row.label}<span class="quiet">Операций ${n(row.count)}</span></dt>
    <dd><strong class="${row.tone}">${row.amount ? signedBonus(row.tone === 'credit' ? row.amount : -row.amount) : bonus(0)}</strong></dd>
    <dd class="bonus-meter"><meter class="${row.tone}" min="0" max="${max}" value="${row.amount}" aria-label="${row.label} бонусов"></meter></dd>
  </div>`).join('')}</dl>`;
}

function adminOverview(data) {
  const complete = data.visits.filter(visit => visit.finish !== null);
  const added = data.ledger.reduce((sum, item) => sum + Math.max(0, item.amount), 0);
  const spent = data.ledger.reduce((sum, item) => sum - Math.min(0, item.amount), 0);
  const seconds = complete.reduce((sum, visit) => sum + Math.max(0, visit.finish - visit.start), 0);
  const invited = data.invitations.length;
  const converted = data.invitations.filter(item => item.visited === 1).length;
  const period = analyticsPeriod(data, view.adminDays);
  const conversion = invited ? `<div class="conversion">
    <p>Первый визит завершили <strong>${n(converted)} из ${n(invited)}</strong> приглашённых</p>
    <meter min="0" max="${invited}" value="${converted}" aria-label="Приглашённые с завершённым визитом"></meter></div>` :
    '<p class="empty">Приглашений пока нет.</p>';
  return `<div class="metric-grid analytics-kpis" aria-label="Показатели за всё время">
    ${metric('Посетители', n(data.guests.length))}${metric('Сейчас в центре', n(data.visits.length - complete.length))}
    ${metric('Завершено визитов', n(complete.length))}${metric('Время посещений', duration(seconds))}
    ${metric('Начислено', bonus(added))}${metric('Списано', bonus(spent))}
    ${metric('Приглашённые с визитом', n(converted))}
    ${metric('Повторные гости', n(data.guests.filter(item => item.completed >= 2).length))}
  </div>
  <div class="analytics-head"><h2>Динамика</h2><label>Период
    <select id="analytics-period">
      ${[7, 14].map(days => `<option value="${days}" ${view.adminDays === days ? 'selected' : ''}>${days} дней</option>`).join('')}
    </select></label></div>
  <div class="subgrid analytics-charts">
    ${panel('Посещения по дням', visitChart(period.buckets))}
    <div class="stack">${panel('Движение бонусов', bonusChart(period.bonuses))}
      ${panel('Приглашения за всё время', conversion)}</div>
  </div>
  ${panel('Последние бонусные операции', ledgerTable(data.ledger.slice(0, 4), true))}`;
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
    ${guest.login && !data.session.demo ? `<details class="spaced">
      <summary>Сбросить пароль</summary>
      <form class="form-grid spaced" data-form="member-reset-password">
        <input type="hidden" name="guest" value="${guest.id}">
        <label>Новый пароль посетителя <input name="password" type="password" minlength="12" maxlength="128"
          autocomplete="new-password" required></label>
        <div><button class="button secondary" type="submit">Установить новый пароль</button></div>
      </form>
    </details>` : ''}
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
  return heading('Управление центром', '', 'Администратор') +
    `<div class="admin-layout">${tabs(ADMIN_TABS, view.adminTab, 'admin-tab', 'Разделы администратора')}
      <div class="stack">${sections[view.adminTab]()}</div></div>`;
}
