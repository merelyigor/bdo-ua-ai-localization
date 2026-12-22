# Автономний переклад моделями: адаптивні пачки, автоповтор і самовідновлення

| Field | Value |
| --- | --- |
| ID | P66 |
| Status | in-progress |
| Created | 2026-12-22 |
| Last updated | 2026-12-22 |
| Author | головна сесія власника |
| Source | Запит власника 2026-12-22: модель має перекладати сама, без ручної праці; аудит P65, `docs/DECISIONS.md` D-17, D-43, D-66, D-68, D-69 та `docs/ARCHITECTURE.md` |
| Format | dev-standard 2 |

## Goal

Один запуск «перекласти все» на активному патчі сам проходить нові й відкладені рядки через модельний конвеєр, дробить пачки після відмов і повторює тимчасові збої без ручного перезапуску. Людина не перекладає й не перезапускає збої вручну; вона лише вибирає модель, підтверджує PROD-запис і розбирає справді нерозв'язані дефекти після вичерпання модельних спроб.

## Definition of Done

- [x] `RunGoal.auto_recover` увімкнений для «перекласти все» на активному патчі; прогін сам дробить невдалі пачки, повторює придатні відкладені рядки й у тому самому раунді добирає залишок нових, доки не вичерпано ліміт раундів або немає придатного. Новий раунд відкривається після збою, який лишив auto-retryable `deferred` у пачках цієї сесії, або після retryable-збою fetch до створення `BatchRow`; чужі `deferred` і нетимчасові причини раунду не відкривають.
- [x] Відкладені рядки мають область `env + mode + identity_hash`; рядок, відкладений у DEV або іншому режимі, не блокує той самий рядок у PROD чи іншому режимі.
- [x] Після `ROW_FAILURES`, `WAITABLE`-відмови після вичерпання ліміту очікувань, `missing_item` і тимчасової API-помилки рядки лишаються в `deferred`, а наступний раунд отримує менший `rows_per_batch` (до 1 рядка) у тому самому середовищі, режимі й значенні `dry_run`.
- [x] Часткові відповіді моделі з `truncated`/`stream_incomplete`/`timeout` зберігають лише повністю провалідовані items; решта стає `missing_item` або `deferred`; жоден неповний item не потрапляє до запису.
- [x] Пошкодження на етапах термінології, QA, ремонту, судді чи назв не змушує повторно перекладати вже готові рядки: чекпоінт зберігається після кожного сталого кроку, а продовження починається з незавершеного кроку.
- [x] `ApiError` з тимчасовим кодом переводить рядки пачки в `deferred` і зупиняє сесію з машиночитаною причиною; `daily_row_quota_exceeded` не запускає нескінченний цикл і показує час наступного повтору, якщо API повернув `quota_resets_at`, інакше явну причину.
- [x] `/run` показує один структурований підсумок сесії по всіх пачках: етап, роль, провайдер і модель, розмір пачки, токени, спроби, код причини, залишок `deferred` і наступну автоматичну дію. У `/run` немає обрізання історії останніми 500 викликами.
- [x] `.bdo/web.log` містить JSON-записи `model failure`, `recovery round` і `session summary` з кореляційними полями, застосовними до запису: `session_id` і `batch_id` — де вони є, `role`/`provider`/`model`/`call_id` — у `model failure` і подіях кроків, `reason` — лише код причини; тексти рядків, хеші й секрети не логуються.
- [x] Якщо власник ухвалить нове рішення щодо модельної стійкості, після вичерпання спроб активної моделі прогін автоматично переходить до наступної моделі з явного списку дозволених `go/*-free`; без такого рішення Phase 6 пропускається, а D-43 лишається чинним.
- [x] `uv run bdo gate` повертає код 0; браузерна звірка на ізольованому DEV у `dry_run` пройдена за `docs/WEB.md` із 3–5 знімками в `.bdo/browser/` або в чаті, чистою консоллю й мережевими статусами без неочікуваних ≥ 400, перевіреними за вкладкою Chrome або штатною діагностикою застосунку (зокрема журналом сервера); якщо жодне з них статусів не показує, крок лишається відкритим (D-67).
- [x] Усі кроки мають статус `done` або `skipped`, а пояснення пропуску записане в `Notes`.
- [x] Фінальна перевірка пройдена (див. `Final verification`).

## Scope

- `src/bdo_translate/store/models.py`, `src/bdo_translate/store/repo.py`, `src/bdo_translate/store/db.py`: область `deferred`, міграція схеми й запити за `env + mode`.
- `src/bdo_translate/pipeline/recovery.py` (створити): єдина класифікація повторюваних причин, політика зменшення пачки й побудова плану відновлення.
- `src/bdo_translate/pipeline/runner.py`, `src/bdo_translate/web/app.py`: `RunGoal`, `auto_recover`, чекпоінти після кроків, автоматичний цикл раундів, безпечне продовження `dry_run`/DEV після старту, обробка `ApiError` і `WAITABLE`, зведений запис у журнал.
- `src/bdo_translate/pipeline/steps.py`, `src/bdo_translate/pipeline/commit.py`, `src/bdo_translate/pipeline/diagnostics.py` (створити): область `deferred`, діагностика сесії, збереження прогресу.
- `src/bdo_translate/pipeline/heal.py`, `src/bdo_translate/pipeline/judge.py`, `src/bdo_translate/pipeline/names.py`: ідемпотентний повтор пізніх кроків і `call_id` у типізованій відмові моделі.
- `src/bdo_translate/model/caller.py`, `src/bdo_translate/model/transport.py`, `src/bdo_translate/model/openai_compat.py`: порятунок валідних items із часткової відповіді, обмеження очікувань і класифікація 400 як `model_error`.
- `src/bdo_translate/pipeline/preflight.py`: перевірка моделі перед сесією й підкази для заблокованих моделей.
- `src/bdo_translate/logging_setup.py`, `src/bdo_translate/webctl.py`: кореляційні поля JSON-журналу й ротація `.bdo/web.log` перед новим запуском процесу.
- `src/bdo_translate/modes.py`, `config/modes.json`: ліміти відновлення й очікувань.
- `src/bdo_translate/web/screens/run.py`, `src/bdo_translate/web/screens/start.py`, `src/bdo_translate/web/static/app.js`, `src/bdo_translate/web/static/app.css`, `src/bdo_translate/web/templates/run.html`, `src/bdo_translate/web/templates/start.html`, `src/bdo_translate/web/labels.py`: стан автовідновлення й діагностика.
- `docs/OPERATIONS.md`, `docs/TROUBLESHOOTING.md`, `docs/ARCHITECTURE.md`, `docs/CHECKLIST.md`, `docs/WEB.md`, `docs/DECISIONS.md`, `README.md`, `plans/BACKLOG.md`.
- За рішенням власника: `config/roles.json`, `src/bdo_translate/model/roles.py`, `src/bdo_translate/model/caller.py`, `src/bdo_translate/web/screens/models.py`, `src/bdo_translate/web/templates/models.html` для явного fallback-ланцюжка.

## Non-goals

- Не додавати жодного шляху, де людина перекладає текст або вручну править базу `.bdo`.
- Не перетворювати `dry_run` на запис і не запускати PROD-запис без підстави D-66.
- Не змінювати механічні перевірки, `identity_hash`, `keep`, placeholders, PA-розмітку, `{BDO_NL}` і правила `validate`.
- Не робити автоматичне схвалення черги до людини, не скасовувати рішення судді й не обходити карантин.
- Не вмикати паралельні пачки (`max_parallel_batches > 1`), не додавати провайдерів чи залежностей і не використовувати Playwright MCP, npm-пакет Playwright або сторонні CDP-клієнти.
- Не змінювати P61–P63 (терміни й глосарій) і не закривати P65; P65 лишається окремим blocked-планом до власного підтвердження DEV-запису.
- Не запускати нескінченне очікування скидання денної квоти; після квоти планується явний час наступної дії й контрольований повтор.

## Constraints

- Модель виконує лише мовну роботу однієї ролі; код керує порядком, станами й записом.
- Активна модель у сесії фіксується в `goal_json`; зміна налаштувань під час прогону не впливає на вже запущену сесію.
- Автовідновлення працює лише в тому самому `env`, `mode` і `dry_run`, що й початкова сесія; перехід між DEV і PROD заборонений.
- Ручний мінімум пачки для власника лишається `min_rows_per_batch`; автоматичне дроблення може опускатися до 1 рядка тільки всередині recovery-раунду.
- Безкоштовні віддалені моделі лише `go/*-free`; платні моделі не викликаються без прямої вказівки власника.
- Сервер власника не зупиняють: `uv run bdo web stop`, `bdo app stop` і `kill` для нього заборонені. Для браузерної звірки використовують ізольований DEV із власними `BDO_ENV_FILE`, `DATA_DIR` і `BDO_WEB_PORT`.
- Автотестів немає (D-08). Кожен поведінковий крок приймається `uv run bdo gate` (код 0) і браузерною звіркою за `docs/WEB.md`.
- Коміт — лише за `docs/COMMITS.md`; версія зростає на один PATCH у кожному коміті; push, теги й переписування історії робить власник, якщо він не дав окремого прямого дозволу в чаті.

## Planning conventions

| Rule | Source | How it is applied |
| --- | --- | --- |
| Плани живуть у `plans/PNN-<slug>/`, реєстр генерує `plan.py` | `AGENTS.md`, `plans/README.md` | план створено `plan.py new`; статуси й реєстр змінює лише `plan.py` |
| Автономний режим | `AGENTS.md` (`<!-- dev-standard: autonomous -->`) | розбіжність плану з кодом у межах Scope виконавець вирішує сам і фіксує в `Notes` |
| Автотестів немає; gate доводить статику | `AGENTS.md`, D-08 | поведінкові кроки закриваються браузерною звіркою, а не вигаданими unit-тестами |
| Приймання лише штатним браузером Codex | `docs/DECISIONS.md` D-65, D-67, `docs/WEB.md` | використовувати `iab` або відкриту вкладку Chrome власника через `cua_repl`; Playwright MCP заборонений |
| Формат коміту й версії | `docs/COMMITS.md`, `AGENTS.md` | `git commit -F` з блоком `Файли:`; рівно +1 PATCH на коміт; `uv lock` після зміни версії |
| PROD-запис незворотний | `docs/DECISIONS.md` D-66 | автовідновлення не створює PROD-запис із `dry_run`; перед PROD-запуском перевіряти `start-env=PROD` і `start-confirm` |

## Context for the executor

- **Working directory:** корінь репозиторію (поточна робоча тека); усі команди запускати звідси.
- **Key files:**
  - `src/bdo_translate/pipeline/runner.py` — `RunGoal`, `Runner._run`, гілка `except ModelCallError`, `_defer_batch`, `_fail_session`, `_finish_session`, `_role_override`.
  - `src/bdo_translate/pipeline/steps.py` — `step_fetch`, `_RETRY_DEFER_REASONS`, `_select_deferred_rows`, `_select_retry_proposals`, `step_worker`, `_defer`.
  - `src/bdo_translate/pipeline/commit.py` — `_mark_deferred`, `_failure_is_deferred`, успішний запис і `remove_deferred`.
  - `src/bdo_translate/model/caller.py` — `_execute`, `check_reply`, `parse_json`, `CallOutcome`, цикл `WAITABLE` і `max_waits`.
  - `src/bdo_translate/model/transport.py` — `FailureReason`, `ROW_FAILURES`, `WAITABLE`, `LOOPS`.
  - `src/bdo_translate/store/models.py` — `Deferred` (зараз первинний ключ лише `identity_hash`), `BatchRow`, `RunCheckpoint`, `Call`.
  - `src/bdo_translate/store/repo.py` — `deferred_hashes`, `deferred_for_mode`, `add_deferred`, `remove_deferred`, `calls_for_session`, `row_attempt`.
  - `src/bdo_translate/store/db.py` — `SCHEMA_VERSION = 3` і `UPGRADES`.
  - `src/bdo_translate/web/screens/run.py` — `build`, `_can_retry_deferred`, `run_retry_deferred`, побудова карток із `recent_calls(500)`.
  - `src/bdo_translate/web/screens/start.py` — `run_start`, побудова `RunGoal`, `deferred_retry_counts`.
  - `src/bdo_translate/web/app.py` — старт застосунку, `repo.interrupt_running()` і безпечне продовження перерваних `dry_run`/DEV сесій.
  - `src/bdo_translate/web/templates/run.html` і `start.html`, `src/bdo_translate/web/static/app.js` — перемикач «перекласти все», блоки діагностики й повороту.
- **Already done:**
  - Ручний повтор відкладених, `include_deferred` у «перекласти все» і діагностика звичайної вибірки вже є в `pipeline/steps.py`, `web/screens/run.py` і `web/screens/start.py`; P65 лишається `blocked` лише через непідтверджений DEV-запис у Step 4.2.
  - `RunGoal.retry_deferred`, `RunGoal.include_deferred`, `_select_deferred_rows`, `FetchDiagnostic` і `fetch_diagnostics` уже реалізовані.
  - Відновлення після паузи та обмежене відновлення `interrupted` для `names_done`/`validated` вже є в `Runner.can_resume` і `Runner._resume`.
  - Каталог моделей, пошук, фільтри, `D-68` і `D-69` уже закомічені як `705def3` (версія `1.51.26`).
  - Блокування зміни моделі, ключів і адрес джерел під час активного прогону вже реалізоване в `web/screens/models.py`; рядок `plans/BACKLOG.md:18` про це застарів і має бути перевірений у фазі документів.
- **Canonical commands:**
  - Повний gate: `uv run bdo gate`; очікується код 0 і `GATE GREEN`.
  - Профілі: `uv run bdo gate secrets`, `uv run bdo gate docs`, `uv run bdo gate lint`, `uv run bdo gate types`.
  - Версія: `uv run bdo version`; `uv lock --check`; `git status --short`.
  - Читання БД: `sqlite3 "file:.bdo/bdo.sqlite?mode=ro" "SELECT ..."`; ніколи не відкривати базу на запис.
  - Браузерна звірка: лише `docs/WEB.md` і штатний канал Codex; окремий DEV-сервер підіймають з власними `BDO_ENV_FILE`, `DATA_DIR` і `BDO_WEB_PORT`.
- **Terms:**
  - `deferred` — рядок, який конвеєр лишив для повтору; після зміни схеми ключ включає `env`, `mode`, `identity_hash`.
  - `retryable reason` — причина з єдиного переліку `RETRY_DEFER_REASONS`: `ROW_FAILURES`, `missing_item`, тимчасові API-коди й `WAITABLE`, окремо від квоти.
  - `recovery round` — автоматичний наступний запуск тієї самої сесії/режиму з меншим `rows_per_batch`.
  - `salvage` — прийняття лише повністю провалідованих items із часткової відповіді моделі; решта лишається `deferred`/`missing_item`.
  - `translate all` — перемикач `include_deferred` на `/start` для активного патча без категорії.

## Assumptions and open questions

- Assumption: автовідновлення в межах P66 запускається лише для активного патча без категорії через `include_deferred`; ручний повтор може так само автоматично продовжувати свою чергу. Якщо власник захоче автопілот для всіх режимів корпусу, це окреме розширення.
- Assumption: автоматичне дроблення може опускатися до 1 рядка, навіть якщо ручний мінімум на `/start` лишається 5; це не змінює D-22 для ручного вибору.
- Assumption: після перезапуску сервера прогін не стартує сам для PROD-запису; безпечне продовження доступне кнопкою. Для `dry_run` і DEV автовідновлення може продовжитися в межах живого процесу.
- Assumption: ізольований DEV-сервер для браузерної звірки доступний через окремі `BDO_ENV_FILE`, `DATA_DIR` і `BDO_WEB_PORT`; якщо його немає, крок браузерної звірки стає `blocked`, а не `skipped`.
- Answer (власник, 2026-12-22): «мені максимально треба щоб перекладами займалась модель ... щоб це не робила людина» — так, автоматичний fallback дозволено: впорядкований ланцюжок лише з `go/*-free`, для всіх ролей однаковий, з перемиканням тільки після вичерпання спроб поточної моделі й збереженням того, яка модель обробила пачку. Step 6.1 фіксує це рішення в `docs/DECISIONS.md`; без правої моделі в списку платний fallback заборонений. 2026-12-22: рішення зафіксовано як D-71, кроки 6.2–6.3 розблоковані.
- Single package: усі фази змінюють спільний стан `Runner`, `Deferred`, `RunGoal` і браузерний екран `/run`; паралельні пакети створили б конфлікт за той самий журнал сесії й те саме SQLite-сховище.

## Instructions for the executor

Прочитай цей розділ і розділи вище перед першим кроком. Після переривання
перечитай його знову.

1. **Де почати.** Відкрий `tasks.md` поруч. Знайди перший крок, чий `Status`
   не `done` і не `skipped`. Прочитай `Progress log` у кінці `tasks.md` і
   `Notes` цього кроку. Починай лише коли `Status` у `plan.md` дорівнює
   `approved` або `in-progress`; перший виконаний крок запускає
   `python3 ~/.codex/plugins/cache/merely-harness/merely/1.0.0/skills/dev-standard/scripts/plan.py status --root . P66 in-progress`.
   Команда відмовить, якщо дерево має незакомічені зміни поза планом і
   реєстром; тоді зупинись і назви власнику шляхи. Після статусу закоміть
   `plan.md` разом із перегенерованим `plans/README.md` за правилами репо.
2. **Один крок за раз.** Спочатку прочитай весь крок. Виконуй чекбокси в
   порядку. Не починай наступний крок, поки поточний не `done`. Після `done`
   переходь до наступного кроку в тій самій сесії без проміжного звіту.
   Зупиняйся лише на stop condition, `blocked`, питанні з `Assumptions and
   open questions` або закритому плані. Субагент не комітить: статуси,
   реєстр, перевірки й Git тримає головна сесія.
3. **Статус кроку.** Став `in-progress` на старті, `done` коли всі чекбокси
   позначені й `Done when` виконано, `blocked` на stop condition, `skipped`
   лише коли крок доведено непотрібним із поясненням у `Notes`.
4. **Чекбокси.** Змінюй `- [ ]` на `- [x]` лише після дії та побаченого
   доказу: виводу команди, файлу, HTTP-відповіді або знімка. Ніколи не
   позначай наперед і не позначай за очікуванням.
5. **Notes.** Під `Notes` кроку додавай датований рядок для відхилення,
   знахідки, рішення, обхідного шляху, невдалої спроби або корисного
   результату: `- <YYYY-MM-DD>: <що сталося> — <що зроблено>`. Довгі логи й
   секрети не копіюй.
6. **Progress log.** Після завершення або блокування кроку додай один рядок
   у `Progress log` у кінці `tasks.md` і онови `Last updated` у `plan.md`.
7. **Перевірка обов'язкова.** Виконай кожну команду `Verify` дослівно й
   порівняй із `expected`. Без доказу крок не `done`.
8. **Коли не збігається.** Виконай одну дозволену виправу з `If it fails` і
   повтори перевірку. Якщо знову не збігається або файл, символ чи команда
   не такі, як у плані: `blocked`, точна помилка в `Notes`, зупинка. Не
   вигадуй інший підхід.
9. **Зупинись і спитай власника** перед зміною `Non-goals` або `Constraints`,
   новою залежністю, непоправною зміною API чи схеми, видаленням файлів або
   даних і будь-якою дією із секретами чи обліковими даними.
10. **Ніколи:** не вимикати й не послаблювати перевірки, не приховувати
    помилки, не правити `.bdo/` вручну, не читати тексти рядків або хеші в
    журнал, не позначати план `done`, поки Definition of Done неповний.
11. **Git.** Використовуй `git add` лише з поіменованими шляхами; заборонені
    `git add .`, `git add -A`, `git commit -a`, `--no-verify`, force-push,
    rebase, amend і теги. Повідомлення коміту — за `docs/COMMITS.md`:
    `Версія: X.Y.Z`, абзац зміни українською, порожній рядок, `Файли:` і
    перелік змінених шляхів. Версія в `pyproject.toml`,
    `src/bdo_translate/__init__.py` і `uv.lock` має зростати рівно на один
    PATCH у кожному коміті; після зміни версії виконай `uv lock`. Перед
    комітом покажи власнику точний список файлів, diff і повідомлення й
    дочекайся його явного дозволу на цей коміт. Push, теги й переписування
    історії робить власник, якщо він не дав окремого прямого дозволу.
12. **Завершення.** Спочатку виконай `Final verification`. Потім познач
    `Definition of Done` лише за наявності доказів. Перенеси довготривалі
    знання в постійні документи, а незавершені пункти в межах Scope, що
    блокують Definition of Done, — у `plans/BACKLOG.md` з причиною й
    конкретною `Готовність`. Закоміть фінальні файли плану з цими
    документами. Далі запусти
    `python3 ~/.codex/plugins/cache/merely-harness/merely/1.0.0/skills/dev-standard/scripts/plan.py close --root . P66`,
    виправ кожен `REF` і окремим комітом видали папку плану за `NEXT`
    командою, назвавши в повідомленні `P66`.

## Status legend

| Status | Meaning |
| --- | --- |
| `pending` | not started |
| `in-progress` | started, not finished |
| `done` | all checkboxes ticked, `Done when` holds, evidence seen |
| `blocked` | stopped on a stop condition; see `Notes` |
| `skipped` | proven unnecessary; reason in `Notes` |

---

## Final verification

- [x] Run `uv run bdo gate` from the repository root → exit code 0, output contains `GATE GREEN`.
- [x] Run `uv run bdo version` → version in `pyproject.toml`, `src/bdo_translate/__init__.py` and `uv.lock` is equal; run `uv lock --check` → exit code 0.
- [x] Run `git status --short` → only files changed by this plan and its documentation are present; `.bdo/`, `.env` and secrets are absent.
- [x] Run `rg -n "auto_recover|recovery_max_rounds|collect_session_diagnostic|RETRY_DEFER_REASONS" src/bdo_translate config docs` → hits confirm the shipped names; `rg -n "TB[D]|T[O]DO|\{\{" plans/P66-model-driven-translation/plan.md plans/P66-model-driven-translation/tasks.md` → no hits.
- [x] Browser check by `docs/WEB.md` on an isolated DEV server in `dry_run`: `/start` shows «перекласти все»; `/run` shows `run-auto-recovery`, `run-diagnostic`, `run-diagnostic-cause` and `run-diagnostic-next`; a real retryable failure or missing item produces a recovery round with smaller `rows_per_batch`; the next attempt continues without a manual «повторити відкладені» click; console has no `error` entries; network has no unexpected statuses ≥ 400 checked via the open Chrome tab or native app diagnostics (including the DEV server log), otherwise the step stays open; 3–5 screenshots are in `.bdo/browser/P66-*` or in the chat when the native channel cannot save files.
- [x] The browser evidence records the actual observed text and screenshot paths or chat message IDs in `Notes` of Step 5.4; `curl` and a green gate are not substitutes for the visual check.

## Rollback

Revert the plan's commits with `git revert` in reverse order. The `deferred` key migration preserves rows but is not reversed automatically: it recreates the table through `deferred_v4` (`DROP TABLE deferred` + rename) and bumps `PRAGMA user_version` to 4, a schema the pre-P66 code rejects. After a revert, restore schema 3 only by an explicit reverse migration in `store/db.py` (or a restored pre-P66 copy of `.bdo/bdo.sqlite`), never by raw SQL on `.bdo/`. Set `RunGoal.auto_recover` back to `False` in `run_start`/`run_retry_deferred` to disable automation without deleting data. A failed fallback experiment is disabled by removing the ordered model list; the primary active model remains untouched.

## Out of scope / follow-ups

- Автоматичне очікування скидання денної квоти й старт нового раунду через години; P66 показує час наступного повтору, а запуск лишає контрольованим.
- Автоматичний fallback на платні моделі або моделі поза явним списком `go/*-free`; якщо власник не схвалить Phase 6, окремий план не створюється.
- Повний обхід понад 100 відкритих пропозицій (`plans/BACKLOG.md:17`) і паралельні пачки (`plans/BACKLOG.md:5`).
- Довготривала ротація `.bdo/web.log` під час одного нескінченного процесу; P66 обмежується структурованими записами й перевіркою росту на restart.
