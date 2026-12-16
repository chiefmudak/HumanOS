# HumanOS для iPhone

Это устанавливаемое приложение iOS на SwiftUI и WebKit. В приложении открывается опубликованный HumanOS 5.3, включая вход, роли и деморежим. Для работы нужен интернет. Учётные данные сервера в проекте отсутствуют.

## Бесплатная установка на свой iPhone

1. На Mac откройте `HumanOS.xcodeproj` в Xcode.
2. Добавьте свой Apple Account в настройках Xcode. В настройках цели HumanOS, в разделе Signing & Capabilities, выберите свою Personal Team. Если идентификатор занят, замените Bundle Identifier на уникальный.
3. Подключите iPhone, подтвердите доверие к Mac и при запросе включите режим разработчика. Выберите iPhone в Xcode и нажмите Run.
4. Бесплатный профиль Personal Team действует семь дней. Для продления снова соберите и установите приложение через Xcode.

Проект рассчитан на iOS 16 и новее. Для подписи и установки требуются Mac с Xcode и доступ к iPhone.
## Установка с Windows после облачной сборки

GitHub Actions собирает неподписанный `HumanOS.ipa` в отдельной ветке. Перед запуском проверьте остаток включённой квоты Actions и ограничение платного использования. Рабочий деплой Render использует собственную ветку.

1. В GitHub Actions откройте успешную сборку **Build HumanOS iPhone IPA**, скачайте артефакт **HumanOS-iPhone** и распакуйте ZIP.
2. Установите AltServer для Windows по [официальной инструкции AltStore](https://faq.altstore.io/altstore-classic/how-to-install-altstore-windows). Подключите iPhone и установите AltStore Classic. Данные Apple Account вводите в AltServer на своём компьютере.
3. Откройте `HumanOS.ipa` через AltStore на iPhone. AltStore подпишет приложение вашей учётной записью. Бесплатную подпись нужно обновлять каждые семь дней через AltServer.
