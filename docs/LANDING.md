# Лендинг FRAGFLOW AI (GitHub Pages)

Статичная одностраничная витрина проекта: что делает FRAGFLOW AI, как работает пайплайн, что умеет Telegram Mini App, как начать и — отдельным блоком — честный список ограничений. Лежит в `site/`, собирается без сборщика, внешних шрифтов, CDN и аналитики.

## Файлы

```text
site/
  index.html     # вся страница: hero, пайплайн, Mini App, шаги, «Честно о возможностях», FAQ, CTA
  styles.css     # тёмная тема в цветах Mini App (#2ea6ff → #7a5cff), адаптив, prefers-reduced-motion
  app.js         # только мобильное меню и тень шапки; без внешних зависимостей
  favicon.svg    # иконка FF (как у Mini App)
  .nojekyll      # отключить Jekyll на GitHub Pages
.github/workflows/
  pages.yml      # деплой site/ на GitHub Pages через официальные actions
tests/unit/
  test_landing.py  # проверки: файлы на месте, нет внешних скриптов/стилей/шрифтов, ссылки и якоря живые, workflow корректный
```

Лендинг — иллюстрация, а не скриншоты: макет телефона и панели Mini App нарисованы HTML/CSS/SVG и подписаны «Иллюстрация, а не скриншот готового ролика». Обещания на странице соответствуют реальному состоянию проекта: ссылка ведёт на `https://t.me/fragflow_ai_bot`, про kill/headshot прямо сказано, что распознавания нет, стили `clean`/`aggressive`/`smooth` и Speed Ramp/GPU-эффекты указаны как ещё не реализованные.

## Локальный просмотр

```powershell
python -m http.server 8090 --bind 127.0.0.1 --directory site
# открыть http://127.0.0.1:8090/
```

Или просто открыть `site/index.html` в браузере — внешние ресурсы не нужны.

## Проверка

```powershell
python -m pytest -q tests/unit/test_landing.py
```

Тест проверяет: наличие всех файлов `site/`, `lang="ru"`, `<title>` и meta-описания, отсутствие внешних `src`/`href` кроме ссылок на бота (CDN и трекеры не подключены), существование всех локальных файлов и якорей, наличие ссылки на бота, отсутствие заявлений про распознавание kill/headshot (упоминание только в форме «распознавания нет»), корректность шагов workflow (`configure-pages`, `upload-pages-artifact` с `path: site`, `deploy-pages`, права `pages: write` и `id-token: write`).

Скриншоты и проверка вёрстки в headless Chrome (desktop 1440×900 и mobile 390×844, переполнение по горизонтали, мобильное меню, FAQ, ошибки JS) выполнялись вручную при разработке; в автотесты не входят, т.к. требуют браузер.

## Публикация на GitHub Pages

Workflow `.github/workflows/pages.yml` запускается при push в `main` (если изменились `site/**` или сам workflow) и вручную через **Actions → Deploy landing to GitHub Pages → Run workflow**. Он использует официальные actions: `actions/checkout@v4`, `actions/configure-pages@v5`, `actions/upload-pages-artifact@v3` (`path: site`), `actions/deploy-pages@v4`; права — `contents: read`, `pages: write`, `id-token: write`; concurrency — `pages`.

Порядок действий (нужен аккаунт GitHub и git):

1. Создайте **публичный** репозиторий на GitHub (на бесплатном тарифе GitHub Pages доступен для публичных репозиториев).
2. В корне проекта подключите remote, закоммитьте и отправьте ветку `main`:
   ```powershell
   git init -b main
   git add .
   git status                 # убедитесь, что .env, storage_data/, output/, tmp/, assets/test_media/ не попали в индекс
   git commit -m "FRAGFLOW AI: движок, бот, Mini App и лендинг"
   git remote add origin https://github.com/<username>/<repo>.git
   git push -u origin main
   ```
3. В репозитории: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
4. Дождитесь завершения workflow (Actions → Deploy landing to GitHub Pages). Адрес страницы появится в логе job `deploy` и в Settings → Pages: `https://<username>.github.io/<repo>/`.
5. Если нужно обновить только лендинг — правьте `site/` и пушьте в `main`; workflow перезапустится сам.

Важно:
- `.env` (токен бота), `storage_data/`, `output/`, `tmp/`, `assets/test_media/` уже перечислены в `.gitignore` — не добавляйте их в репозиторий.
- Если нужен репозиторий **только с лендингом**: скопируйте `site/*` и `.github/` в новый репозиторий, поменяйте в `pages.yml` `path: site` на `path: .` (или оставьте папку `site/` как есть). Ссылки на странице относительные, так что она будет работать и в подпапке `https://<username>.github.io/<repo>/`, и в корне `https://<username>.github.io/`.
- Свой домен подключается в Settings → Pages → Custom domain; для этого нужна ветка/Pages-конфигурация и DNS-записи у регистратора.
- Альтернатива без GitHub Actions: **Settings → Pages → Source: Deploy from a branch → `main` / `/docs`** — но тогда лендинг должен лежать в `docs/`, а не в `site/`.

## Статус публикации

На момент подготовки лендинга на машине разработки **не было git, GitHub CLI и учётных данных GitHub**, а проект не являлся git-репозиторием, поэтому страница **не опубликована** — готовы файлы `site/` и workflow, публикация выполняется шагами выше. После публикации ссылку на страницу можно добавить в описание бота (`@BotFather` → Edit Bot → Edit Description) и в `README.md`.
