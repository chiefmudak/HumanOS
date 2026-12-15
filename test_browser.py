"""Browser acceptance checks for the jury flow and the visitor/staff handoff."""

import os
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

        def error(exc):
            self.errors.append(exc)

        page.on('pageerror', error)
        page.goto(self.base + path)
        return page

    def snapshot(self, page, name):
        if os.getenv('HUMANOS_QA_SCREENSHOTS'):
            page.screenshot(path=ROOT / '.qa' / f'{name}.png', full_page=True, animations='disabled')

    def test_jury_walkthrough_desktop_and_mobile(self):
        for width in (1366, 390, 320):
            with self.subTest(width=width):
                page = self.visit(width)
                expect(page.get_by_role('heading', name='Вход в кабинет')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                if width != 320:
                    self.snapshot(page, f'entry-{width}')
                page.get_by_role('button', name='Попробовать демо').click()
                guide = page.get_by_role('region', name='Интерактивная демонстрация')
                actions = (
                    'Перейти к приглашению', 'Пригласить Максима', 'Перейти на ресепшен', 'Отметить приход',
                    'Завершить визит', 'Показать журнал Михаила', 'Завершить визит Анны', 'Перейти к оплате',
                    'Оплатить 500 Б', 'Открыть аналитику',
                )
                for index, name in enumerate(actions):
                    expect(guide.get_by_text(f'Шаг {index + 1} из 10', exact=True)).to_be_visible()
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                    guide.get_by_role('button', name=name).click()
                expect(guide.get_by_text('10 из 10 выполнено', exact=True)).to_be_visible()
                expect(page.get_by_role('heading', name='Управление центром')).to_be_visible()
                expect(page.get_by_text('Реферальные визиты')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                if width != 320:
                    self.snapshot(page, f'demo-admin-{width}')
                page.get_by_role('button', name='Пройти заново').click()
                page.get_by_role('dialog', name='Начать демо заново?').get_by_role('button', name='Подтвердить').click()
                expect(guide.get_by_text('Шаг 1 из 10', exact=True)).to_be_visible()
                self.assertEqual(self.errors, [])

    @staticmethod
    def register(page, login, name):
        page.get_by_label('Вымышленное имя').fill(name)
        page.get_by_label('Логин').fill(login)
        page.get_by_label('Пароль').fill(PASSWORD)
        for label in ('Даю согласие', 'Принимаю пользовательское', 'Принимаю правила'):
            page.get_by_label(label, exact=False).check()
        page.get_by_role('button', name='Зарегистрироваться').click()
        expect(page.get_by_role('heading', name=f'Кабинет · {name}')).to_be_visible()

    @staticmethod
    def sign_in(page, login):
        page.get_by_label('Логин').fill(login)
        page.get_by_label('Пароль').fill(PASSWORD)
        page.get_by_role('button', name='Войти', exact=True).click()

    def test_qr_referral_link_and_staff_visit(self):
        inviter = self.visit()
        inviter.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        inviter.get_by_role('button', name='Регистрация', exact=True).click()
        expect(inviter.get_by_role('checkbox')).to_have_count(3)
        for checkbox in inviter.get_by_role('checkbox').all():
            expect(checkbox).not_to_be_checked()
        self.register(inviter, 'demo-' + unique(), 'Пригласивший')

        inviter.get_by_role('button', name='Копировать ссылку').click()
        expect(inviter.get_by_role('status')).to_have_text('Ссылка скопирована.')
        referral = inviter.evaluate('navigator.clipboard.readText()')
        self.assertIn(self.base + '/?ref=', referral)
        friend = self.visit(path=referral.removeprefix(self.base))
        expect(friend.get_by_label('Код приглашения', exact=False)).to_have_value(referral.split('=')[-1])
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

        staff = self.visit()
        self.sign_in(staff, 'staff')
        staff.get_by_role('button', name='Считать QR').click()
        scanner = staff.get_by_role('dialog', name='Карта посетителя')
        scanner.get_by_label('Код с карты').fill(text)
        scanner.get_by_role('button', name='Найти посетителя').click()
        expect(staff.get_by_role('heading', name='Приглашённый')).to_be_visible()
        staff.get_by_role('button', name='Отметить приход').click()
        staff.get_by_role('button', name='Завершить визит').click()
        expect(staff.get_by_role('status')).to_contain_text('Визит завершён')
        inviter.reload()
        expect(inviter.get_by_text('Награда начислена', exact=True)).to_be_visible()
        friend.reload()
        expect(friend.locator('.balance')).to_contain_text('100')
        expect(inviter.locator('.balance')).to_contain_text('200')
        self.assertEqual(self.errors, [])

    def test_admin_correction_and_safe_announcement(self):
        visitor = self.visit()
        visitor.get_by_role('button', name='Регистрация', exact=True).click()
        self.register(visitor, 'demo-' + unique(), 'Аудит проверки')

        admin = self.visit()
        self.sign_in(admin, 'admin')
        admin.get_by_role('button', name='Посетители').click()
        admin.get_by_label('Имя, логин или номер').fill('Аудит проверки')
        admin.get_by_role('row').filter(has_text='Аудит проверки').get_by_role('button', name='Открыть').click()
        admin.get_by_label('Сумма со знаком').fill('120')
        admin.get_by_label('Основание', exact=True).fill('Проверка UI')
        admin.get_by_role('button', name='Сохранить', exact=True).click()
        admin.get_by_role('dialog').get_by_role('button', name='Подтвердить').click()
        expect(admin.get_by_role('status')).to_have_text('Изменения сохранены.')
        admin.get_by_role('button', name='Аудит', exact=True).click()
        expect(admin.get_by_role('cell', name='+120 Б · Проверка UI')).to_be_visible()

        admin.get_by_role('button', name='Объявления', exact=True).click()
        admin.get_by_label('Сообщение для гостей').fill('<b>Объявление стенда</b>')
        admin.get_by_role('button', name='Опубликовать', exact=True).click()
        expect(admin.get_by_role('cell', name='<b>Объявление стенда</b>')).to_be_visible()
        visitor.reload()
        visitor.get_by_role('button', name='Уведомления').click()
        expect(visitor.get_by_text('<b>Объявление стенда</b>', exact=True)).to_be_visible()
        expect(visitor.locator('b').filter(has_text='Объявление стенда')).to_have_count(0)
        self.assertEqual(self.errors, [])


if __name__ == '__main__':
    unittest.main()
