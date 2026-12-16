"""Browser acceptance checks for the jury flow and the visitor/staff handoff."""

import os
import re
import unittest

from test import PASSWORD, ROOT, local_server, test_store, unique

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, 'Install playwright for browser checks.')
class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store = cls.enterClassContext(test_store())
        cls.server = cls.enterClassContext(local_server(store))
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        engine = cls.enterClassContext(sync_playwright())
        channel = os.getenv('HUMANOS_BROWSER_CHANNEL') or None
        cls.browser = engine.chromium.launch(channel=channel)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.errors = []

    def visit(self, width=1280, path='/'):
        context = self.browser.new_context(viewport={'width': width, 'height': 850})
        self.addCleanup(context.close)
        page = context.new_page()
        page.on('pageerror', self.errors.append)
        page.goto(self.base + path)
        return page

    def snapshot(self, page, name):
        if os.getenv('HUMANOS_QA_SCREENSHOTS'):
            page.screenshot(path=ROOT / '.qa' / f'final-{name}.png', full_page=True, animations='disabled')

    def assert_no_overflow(self, page):
        widths = page.evaluate("""() => ({
            viewport: innerWidth,
            document: document.documentElement.scrollWidth,
            tableOverflow: [...document.querySelectorAll('.tablewrap')].filter(el =>
                el.getClientRects().length && el.scrollWidth > el.clientWidth + 1
            ).length
        })""")
        self.assertLessEqual(widths['document'], widths['viewport'] + 1, widths)
        if widths['viewport'] <= 700:
            self.assertEqual(widths['tableOverflow'], 0, widths)

    def assert_contrast(self, locator):
        pair = locator.evaluate("""element => {
            const color = getComputedStyle(element).color;
            while (element) {
                const background = getComputedStyle(element).backgroundColor;
                if (background.startsWith('rgb(')) return [color, background];
                element = element.parentElement;
            }
            return [color, 'rgb(255, 255, 255)'];
        }""")
        result = []
        for color in pair:
            channels = [int(value) / 255 for value in re.findall(r'\d+', color)[:3]]
            linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
            result.append(sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722))))
        self.assertGreaterEqual((max(result) + 0.05) / (min(result) + 0.05), 4.5, pair)

    @staticmethod
    def register(page, login, name):
        page.get_by_label('Вымышленное имя').fill(name)
        page.get_by_label('Логин').fill(login)
        page.get_by_label('Пароль', exact=True).fill(PASSWORD)
        for label in ('Даю согласие', 'Принимаю пользовательское', 'Принимаю правила'):
            page.get_by_label(label, exact=False).check()
        page.get_by_role('button', name='Зарегистрироваться').click()
        expect(page.get_by_role('heading', name=f'Кабинет · {name}')).to_be_visible()

    @staticmethod
    def sign_in(page, login):
        page.get_by_label('Логин').fill(login)
        page.get_by_label('Пароль', exact=True).fill(PASSWORD)
        page.get_by_role('button', name='Войти', exact=True).click()

    @staticmethod
    def tab(page, name):
        page.locator('#view').get_by_role('button', name=name, exact=True).click()

    @staticmethod
    def confirm(page):
        page.get_by_role('dialog').get_by_role('button', name='Подтвердить').click()

    def test_referral_input_and_escaped_visitor_name(self):
        page = self.visit(path='/?ref=%3Cem%3ETEAM%3C%2Fem%3E')
        self.assertNotIn('<em>TEAM</em>', page.locator('body').inner_text())
        self.assertEqual(page.locator('em').filter(has_text=re.compile(r'^TEAM$')).count(), 0)
        page.get_by_role('button', name='Регистрация', exact=True).click()
        expect(page.locator('#invite')).to_have_value('')
        self.register(page, 'demo-' + unique(), 'Команда <em>Синтез</em>')
        self.assertEqual(page.locator('#view em').count(), 0)
        self.assertEqual(self.errors, [])

    def test_notification_tab_does_not_shift_while_loading(self):
        for width, demo in ((1366, True), (390, True), (390, False)):
            with self.subTest(width=width, demo=demo):
                page = self.visit(width)
                if demo:
                    page.get_by_role('button', name='Попробовать демо').click()
                    expect(page.get_by_role('heading', name='Кабинет · Михаил')).to_be_visible()
                else:
                    page.get_by_role('button', name='Регистрация', exact=True).click()
                    self.register(page, 'demo-' + unique(), 'Проверка уведомлений')
                    expect(page.get_by_role('status')).to_contain_text('Аккаунт создан')
                page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
                anchor = page.locator('#guide' if demo else '#view h1')
                nav = page.locator('#view nav')
                anchor_y, nav_y = anchor.bounding_box()['y'], nav.bounding_box()['y']
                pending = []
                page.route('**/api/state', pending.append)
                with page.expect_request(lambda request: request.url.endswith('/api/state')):
                    self.tab(page, 'Уведомления')

                expect(page.get_by_role('heading', name='Прогресс', exact=True)).to_be_visible()
                self.assertAlmostEqual(anchor.bounding_box()['y'], anchor_y, delta=1)
                self.assertAlmostEqual(nav.bounding_box()['y'], nav_y, delta=1)
                expect(page.locator('#view')).to_have_attribute('aria-busy', 'true')

                pending.pop().continue_()
                expect(page.get_by_role('heading', name='Уведомления', exact=True)).to_be_visible()
                expect(page.get_by_text('Новых событий пока нет.', exact=True)).to_be_visible()
                expect(page.locator('#view')).not_to_have_attribute('aria-busy', 'true')
                expect(nav.get_by_role('button', name='Уведомления')).to_be_focused()
                self.assertAlmostEqual(anchor.bounding_box()['y'], anchor_y, delta=1)
                self.assertAlmostEqual(nav.bounding_box()['y'], nav_y, delta=1)
                self.assertEqual(self.errors, [])

    def test_brand_themes_and_screens(self):
        output = ROOT / '.qa' / 'brand-screens'
        output.mkdir(exist_ok=True)
        for width in (390, 1366):
            page = self.visit(width)
            page.emulate_media(color_scheme='light')
            expect(page.locator('html')).to_have_attribute('data-theme', 'light')
            page.screenshot(path=output / f'landing-light-{width}.png', full_page=True)
            page.emulate_media(color_scheme='dark')
            expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
            page.screenshot(path=output / f'landing-dark-{width}.png', full_page=True)
            theme = page.get_by_label('Тема оформления')
            theme.select_option('light')
            page.reload()
            expect(page.locator('html')).to_have_attribute('data-theme', 'light')
            self.assert_no_overflow(page)
            if width == 1366:
                page.locator('#auth-panel').screenshot(path=output / 'login.png')
                page.get_by_role('button', name='Показать пароль').click()
                expect(page.locator('#auth-password')).to_have_attribute('type', 'text')
                page.get_by_role('button', name='Скрыть пароль').click()
                page.get_by_role('button', name='Регистрация', exact=True).click()
                page.locator('#auth-panel').screenshot(path=output / 'registration.png')
            page.get_by_role('button', name='Попробовать демо').click()
            expect(page.get_by_role('heading', name='Кабинет · Михаил')).to_be_visible()
            page.locator('#guide').screenshot(path=output / f'demo-{width}.png')
            for role, name in (('guest', 'Посетитель'), ('staff', 'Сотрудник'), ('admin', 'Администратор')):
                tools = page.locator('#guide-tools')
                if not tools.get_attribute('open'):
                    tools.locator('summary').click()
                tools.get_by_role('button', name=name, exact=True).click()
                expect(tools.get_by_role('button', name=name, exact=True)).to_have_attribute('aria-pressed', 'true')
                tools.locator('summary').click()
                for mode in ('light', 'dark'):
                    theme.select_option(mode)
                    self.assert_no_overflow(page)
                    page.locator('#view').screenshot(path=output / f'{role}-{mode}-{width}.png')
                    if role == 'guest':
                        qr = page.get_by_alt_text('QR-код карты посетителя')
                        qr.screenshot(path=output / f'qr-{mode}-{width}.png')
                        decoded = qr.evaluate("""async img => {
                            await img.decode();
                            const canvas = document.createElement('canvas');
                            canvas.width = canvas.height = 300;
                            const ctx = canvas.getContext('2d');
                            ctx.drawImage(img, 0, 0, 300, 300);
                            const frame = ctx.getImageData(0, 0, 300, 300);
                            return jsQR(frame.data, 300, 300)?.data;
                        }""")
                        self.assertTrue(decoded.startswith('HOS5:'))
        self.assertEqual(self.errors, [])

    def test_jury_walkthrough_desktop_and_mobile(self):
        actions = (
            'Перейти к приглашению', 'Пригласить Максима', 'Перейти на ресепшен', 'Отметить приход',
            'Завершить визит', 'Показать журнал Михаила', 'Завершить визит Анны', 'Перейти к оплате',
            'Оплатить 500 Б', 'Открыть аналитику',
        )
        rewards = {4: ('начислено +100 Б', 'начислено +200 Б'), 6: ('начислено +500 Б',), 8: ('списано −500 Б',)}
        for width in (320, 360, 390, 430, 768, 1024, 1366, 1920):
            with self.subTest(width=width):
                page = self.visit(width)
                expect(page.get_by_role('heading', name='Вход в кабинет')).to_be_visible()
                expect(page.get_by_text('Спорт без', exact=False)).to_be_visible()
                expect(page.get_by_label('Логин')).to_have_value('')
                expect(page.get_by_label('Пароль', exact=True)).to_have_value('')
                self.assert_no_overflow(page)
                self.assert_contrast(page.locator('.landing .copy p'))
                self.assert_contrast(page.get_by_role('button', name='Попробовать демо'))
                if width != 320:
                    self.snapshot(page, f'entry-{width}')
                page.get_by_role('button', name='Попробовать демо').click()
                guide = page.get_by_role('region', name='Интерактивная демонстрация')
                expect(page.get_by_role('heading', name='Кабинет · Михаил')).to_be_visible()
                box = guide.bounding_box()
                self.assertLess(box['height'], 180 if width > 700 else 295)
                self.assertLess(page.locator('#view h1').bounding_box()['y'], 470)
                self.assert_contrast(page.get_by_label('Ваш реферальный код'))
                self.assert_contrast(guide.locator('.guide-step .quiet'))
                if width != 320:
                    self.snapshot(page, f'demo-first-{width}')
                for index, name in enumerate(actions):
                    if index == 3:
                        page.reload()
                    expect(guide.get_by_text(f'Шаг {index + 1} из 10', exact=True)).to_be_visible()
                    expect(guide.get_by_role('progressbar')).to_have_attribute('value', str(index))
                    self.assert_no_overflow(page)
                    guide.get_by_role('button', name=name).click()
                    if index in rewards:
                        for reward in rewards[index]:
                            expect(page.get_by_role('status')).to_contain_text(reward)
                        self.assert_contrast(page.get_by_role('status'))
                        page.get_by_role('button', name='Закрыть уведомление').click()
                    if index == 7:
                        event = page.get_by_role('row').filter(has_text='За 10 ч посещений')
                        description = event.get_by_text('Завершение визита', exact=True)
                        expect(description).to_be_visible()
                        expect(event.locator('code')).to_be_hidden()
                        description.click()
                        expect(event.get_by_text('Номер события', exact=True)).to_be_visible()
                        expect(event.locator('code')).to_have_text(re.compile(r'^[a-f0-9]{24}$'))
                        description.click()
                        expect(event.locator('code')).to_be_hidden()
                expect(guide.get_by_text('10 из 10 выполнено', exact=True)).to_be_visible()
                expect(page.get_by_role('heading', name='Управление центром')).to_be_visible()
                expect(page.get_by_text('Приглашённые с визитом')).to_be_visible()
                expect(page.locator('.visit-chart li')).to_have_count(7)
                expect(page.locator('.bonus-chart')).to_contain_text('+800 Б')
                expect(page.locator('.bonus-chart')).to_contain_text('−500 Б')
                expect(page.locator('.conversion')).to_contain_text('1 из 1')
                page.get_by_label('Период').select_option('14')
                expect(page.locator('.visit-chart li')).to_have_count(14)
                self.assert_no_overflow(page)
                if width != 320:
                    self.snapshot(page, f'demo-admin-{width}')
                if width == 390:
                    guide.get_by_text('Роли и перезапуск', exact=True).click()
                    guide.get_by_role('button', name='Сотрудник', exact=True).click()
                    expect(page.get_by_role('heading', name='Ресепшен')).to_be_visible()
                    guide.get_by_role('button', name='Посетитель', exact=True).click()
                    guide.get_by_label('Кабинет посетителя').select_option('2')
                    expect(page.get_by_role('heading', name='Кабинет · Михаил')).to_be_visible()
                    expect(guide.get_by_role('button', name='Посетитель')).to_have_attribute('aria-pressed', 'true')
                guide.get_by_role('button', name='Пройти заново').click()
                self.confirm(page)
                expect(guide.get_by_text('Шаг 1 из 10', exact=True)).to_be_visible()
                self.assertEqual(self.errors, [])

    def test_qr_referral_link_staff_visit_and_payment(self):
        inviter = self.visit(390)
        inviter.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        inviter.get_by_role('button', name='Регистрация', exact=True).click()
        expect(inviter.get_by_role('checkbox')).to_have_count(3)
        for checkbox in inviter.get_by_role('checkbox').all():
            expect(checkbox).not_to_be_checked()
        self.register(inviter, 'demo-' + unique(), 'Пригласивший')

        personal_code = inviter.get_by_label('Ваш реферальный код').input_value()
        self.assertRegex(personal_code, '^[A-Z0-9]{6}$')
        inviter.get_by_role('button', name='Копировать код').click()
        expect(inviter.get_by_role('status')).to_have_text('Код скопирован.')
        self.assertEqual(inviter.evaluate('navigator.clipboard.readText()'), personal_code)
        inviter.get_by_role('button', name='Копировать ссылку').click()
        expect(inviter.get_by_role('status')).to_have_text('Ссылка скопирована.')
        referral = inviter.evaluate('navigator.clipboard.readText()')
        self.assertEqual(referral, self.base + '/?ref=' + personal_code)
        expect(inviter.get_by_label('Реферальная ссылка')).to_have_value(referral)
        self.assert_no_overflow(inviter)
        friend = self.visit(320, path=referral.removeprefix(self.base).lower())
        expect(friend.get_by_label('Код приглашения', exact=False)).to_have_value(personal_code)
        expect(friend.get_by_text('Код подставлен из ссылки.')).to_be_visible()
        expect(friend.get_by_label('Логин')).to_have_value('')
        expect(friend.get_by_label('Пароль', exact=True)).to_have_value('')
        self.register(friend, 'demo-' + unique(), 'Приглашённый')
        card = friend.get_by_alt_text('QR-код карты посетителя')
        text = card.evaluate("""async img => {
            await img.decode();
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 300;
            const ctx = canvas.getContext('2d');
            ctx.drawImage(img, 0, 0, 300, 300);
            const image = ctx.getImageData(0, 0, 300, 300);
            return jsQR(image.data, image.width, image.height).data;
        }""")
        self.assertRegex(text, r'^HOS5:[A-Za-z0-9_-]{32}$')
        friend.get_by_text('Показать код для сотрудника').click()
        expect(friend.get_by_text(text, exact=True)).to_be_visible()

        staff = self.visit(390)
        self.sign_in(staff, 'staff')
        staff.get_by_role('button', name='Считать QR').click()
        scanner = staff.get_by_role('dialog', name='Карта посетителя')
        scanner.get_by_role('button', name='Закрыть', exact=True).click()
        staff.get_by_role('button', name='Считать QR').click()
        scanner.get_by_label('Код с карты').fill(text)
        scanner.get_by_role('button', name='Найти посетителя').click()
        expect(staff.get_by_role('heading', name='Приглашённый')).to_be_visible()
        staff.get_by_role('button', name='Отметить приход').click()
        staff.get_by_role('button', name='Завершить визит').click()
        expect(staff.get_by_role('status')).to_contain_text('начислено +100 Б')
        expect(staff.get_by_role('status')).to_contain_text('начислено +200 Б')
        staff.get_by_role('button', name='Закрыть уведомление').click()
        self.tab(inviter, 'Уведомления')
        expect(inviter.get_by_text('Начислены бонусы', exact=True)).to_be_visible()
        expect(inviter.locator('.notification-list')).to_contain_text('+200 Б')
        self.tab(friend, 'Уведомления')
        expect(friend.locator('.notification-list')).to_contain_text('+100 Б')
        self.tab(friend, 'Оплата')
        service = friend.locator('form.service').filter(has_text='Консольная зона')
        service.get_by_role('button', name='Запросить оплату').click()
        expect(friend.get_by_role('status')).to_contain_text('Заявка отправлена')
        self.assert_no_overflow(friend)
        staff.reload()
        staff.get_by_role('row').filter(has_text='Приглашённый').get_by_role('button', name='Открыть').click()
        staff.get_by_role('button', name='Подтвердить', exact=True).click()
        self.confirm(staff)
        expect(staff.get_by_role('status')).to_contain_text('списано −100 Б')
        expect(staff.get_by_role('status')).to_contain_text('баланс 0 Б')
        self.tab(friend, 'Уведомления')
        expect(friend.locator('.notification-list')).to_contain_text('Списаны бонусы')
        friend.get_by_role('button', name='Обновить', exact=True).click()
        expect(friend.locator('.notification-list')).to_contain_text('−100 Б')
        self.assert_contrast(friend.get_by_text('−100 Б', exact=True))
        self.tab(friend, 'Бонусы')
        expect(friend.get_by_role('heading', name='Бонусные операции')).to_be_visible()
        expect(friend.get_by_text('Оплата услуги', exact=True)).to_be_visible()
        expect(friend.get_by_text('Первый визит по приглашению', exact=True)).to_be_visible()
        self.assert_no_overflow(friend)
        friend.get_by_role('button', name='Выйти', exact=True).click()
        expect(friend.get_by_label('Логин')).to_have_value('')
        expect(friend.get_by_label('Пароль', exact=True)).to_have_value('')
        self.assertEqual(self.errors, [])

    def test_admin_correction_and_safe_announcement(self):
        visitor = self.visit()
        visitor.get_by_role('button', name='Регистрация', exact=True).click()
        self.register(visitor, 'demo-' + unique(), 'Аудит проверки')

        admin = self.visit(390)
        self.sign_in(admin, 'admin')
        self.tab(admin, 'Посетители')
        admin.get_by_label('Имя, логин или номер').fill('нет такого посетителя')
        expect(admin.get_by_text('По вашему запросу ничего не найдено.')).to_be_visible()
        admin.get_by_label('Имя, логин или номер').fill('Аудит проверки')
        admin.get_by_role('row').filter(has_text='Аудит проверки').get_by_role('button', name='Открыть').click()
        admin.get_by_label('Сумма со знаком').fill('120')
        admin.get_by_label('Основание', exact=True).fill('Проверка UI')
        admin.get_by_role('button', name='Сохранить', exact=True).click()
        self.confirm(admin)
        expect(admin.get_by_role('status')).to_contain_text('начислено +120 Б')
        admin.get_by_role('button', name='Закрыть уведомление').click()
        self.tab(admin, 'Аудит')
        expect(admin.get_by_role('cell', name='+120 Б · Проверка UI')).to_be_visible()
        self.assert_no_overflow(admin)
        self.tab(admin, 'Обзор')
        expect(admin.locator('.bonus-chart')).to_contain_text('+120 Б')

        self.tab(admin, 'Объявления')
        admin.get_by_label('Сообщение для гостей').fill('<b>Объявление стенда</b>')
        admin.get_by_role('button', name='Опубликовать', exact=True).click()
        expect(admin.get_by_role('cell', name='<b>Объявление стенда</b>')).to_be_visible()
        self.tab(visitor, 'Уведомления')
        expect(visitor.get_by_text('<b>Объявление стенда</b>', exact=True)).to_be_visible()
        expect(visitor.locator('b').filter(has_text='Объявление стенда')).to_have_count(0)
        admin.get_by_role('row').filter(has_text='Объявление стенда').get_by_role('button', name='Архивировать').click()
        self.confirm(admin)
        expect(admin.get_by_role('cell', name='В архиве')).to_be_visible()
        visitor.get_by_role('button', name='Обновить', exact=True).click()
        expect(visitor.get_by_text('<b>Объявление стенда</b>', exact=True)).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_admin_tabs_staff_management_and_review(self):
        visitor = self.visit()
        visitor.get_by_role('button', name='Регистрация', exact=True).click()
        self.register(visitor, 'demo-' + unique(), 'Посетитель с отзывом')
        self.tab(visitor, 'Уведомления')
        draft = 'Проверка решения по отзыву в браузере.'
        visitor.get_by_label('Ваш отзыв').fill(draft)
        visitor.get_by_role('button', name='Обновить', exact=True).click()
        expect(visitor.get_by_role('status')).to_be_hidden()
        expect(visitor.get_by_label('Ваш отзыв')).to_have_value(draft)
        visitor.get_by_role('button', name='Отправить на проверку').click()
        expect(visitor.get_by_text('На проверке', exact=True).first).to_be_visible()

        admin = self.visit(320)
        self.sign_in(admin, 'admin')
        for label, heading in {'Визиты': 'Посещения', 'Бонусы': 'Журнал бонусов', 'Оплата': 'Заявки на оплату',
                               'Приглашения': 'Реферальная программа', 'Правила': 'Посещения'}.items():
            self.tab(admin, label)
            expect(admin.get_by_role('heading', name=heading, exact=True)).to_be_visible()
            self.assert_no_overflow(admin)
        admin.get_by_label('Бонусов за время').fill('510')
        admin.get_by_role('button', name='Сохранить правила').click()
        expect(admin.get_by_role('status')).to_have_text('Изменения сохранены.')
        expect(admin.get_by_label('Бонусов за время')).to_have_value('510')
        admin.get_by_label('Бонусов за время').fill('500')
        admin.get_by_role('button', name='Сохранить правила').click()
        expect(admin.get_by_label('Бонусов за время')).to_have_value('500')
        self.tab(admin, 'Отзывы')
        admin.get_by_role('button', name='Одобрить', exact=True).click()
        expect(admin.get_by_text('Одобрен', exact=True)).to_be_visible()
        expect(admin.get_by_role('status')).to_contain_text('начислено +100 Б')
        admin.get_by_role('button', name='Закрыть уведомление').click()
        visitor.get_by_role('button', name='Обновить', exact=True).click()
        expect(visitor.locator('.notification-list')).to_contain_text('+100 Б')

        second = self.visit()
        second.get_by_role('button', name='Регистрация', exact=True).click()
        self.register(second, 'demo-' + unique(), 'Второй проверяемый отзыв')
        self.tab(second, 'Уведомления')
        second.get_by_label('Ваш отзыв').fill('Отзыв, который будет отклонён с причиной.')
        second.get_by_role('button', name='Отправить на проверку').click()
        expect(second.get_by_text('На проверке', exact=True).first).to_be_visible()
        admin.reload()
        self.tab(admin, 'Отзывы')
        admin.get_by_label('Причина отклонения').fill('Тестовое основание модерации')
        admin.get_by_role('button', name='Отклонить', exact=True).click()
        expect(admin.get_by_text('Отклонён', exact=True)).to_be_visible()
        second.get_by_role('button', name='Обновить', exact=True).click()
        expect(second.get_by_text('Тестовое основание модерации', exact=False)).to_be_visible()

        self.tab(admin, 'Сотрудники')
        login = 'staff-' + unique()
        staff_form = admin.locator('form[data-form="staff-create"]')
        staff_form.get_by_label('Имя', exact=True).fill('Сотрудник проверки')
        staff_form.get_by_label('Логин', exact=True).fill(login)
        staff_form.get_by_label('Временный пароль').fill(PASSWORD)
        staff_form.get_by_role('button', name='Создать', exact=True).click()
        row = admin.get_by_role('row').filter(has_text=login)
        expect(row.get_by_text('Включён')).to_be_visible()
        staff = self.visit()
        self.sign_in(staff, login)
        expect(staff.get_by_role('heading', name='Ресепшен')).to_be_visible()
        row.get_by_role('button', name='Приостановить', exact=True).click()
        self.confirm(admin)
        expect(row.get_by_text('Приостановлен')).to_be_visible()
        staff.reload()
        expect(staff.get_by_role('heading', name='Вход в кабинет')).to_be_visible()
        row.get_by_role('button', name='Включить', exact=True).click()
        self.confirm(admin)
        expect(row.get_by_text('Включён')).to_be_visible()
        self.tab(admin, 'Посетители')
        member = admin.get_by_role('row').filter(has_text='Посетитель с отзывом')
        member.get_by_role('button', name='Открыть').click()
        admin.get_by_role('button', name='Приостановить доступ', exact=True).click()
        self.confirm(admin)
        expect(member.get_by_text('Приостановлен')).to_be_visible()
        self.assert_no_overflow(admin)
        self.assertEqual(self.errors, [])


if __name__ == '__main__':
    unittest.main()
