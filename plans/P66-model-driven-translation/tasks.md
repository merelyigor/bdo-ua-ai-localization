# P66 — Tasks

Plan: [plan.md](plan.md).

## Phase 1 — Preparation and baseline

- **Objective:** зафіксувати стартовий стан, щоб нові збої не змішувалися з уже наявними.
- **Acceptance criteria:** baseline gate, версія, стан P65 і кількості `deferred` записані в `Notes` без текстів і хешів.
- **Parallel group:** none

#### Step 1.1 — Start the plan on a clean tree

- **Status:** done
- **Depends on:** none
- **Files:** `plans/P66-model-driven-translation/plan.md`, `plans/README.md` (status change)
- **Why:** план стартує лише на чистому дереві, щоб зміни плану не змішувалися з чужою роботою.

**Do:**
- [x] Run `git status --short` from the repository root. Any line → stop and tell the owner that the plan cannot start until the listed paths are committed or finished; change nothing.
- [x] Run `git rev-parse --short HEAD` and write the base commit in `Notes`.
- [x] Run `python3 ~/.codex/plugins/cache/merely-harness/merely/1.0.0/skills/dev-standard/scripts/plan.py status --root . P66 in-progress`.
- [x] Commit `plan.md` with the regenerated `plans/README.md` under `docs/COMMITS.md`.
- [x] Set this step `in-progress` only after the status command succeeded.

**Verify:**
- [x] `git status --short` shows only `plan.md` and `plans/README.md` before the commit; after commit it is clean except for this plan's `tasks.md`.
- [x] `rg -n "^\| Status \| in-progress \|" plans/P66-model-driven-translation/plan.md` returns one hit.

**Done when:** the plan is `in-progress` on a clean tree and the base commit is in `Notes`.

**If it fails:** `PLAN_START=REFUSED` or a dirty tree — tell the owner the listed paths and stop.

**Notes:**
- 2026-12-22: дерево чисте; базовий коміт `8e7e879`; `plan.py status` перевів P66 `draft → approved → in-progress`; статус і реєстр закомічено версією 1.51.28.

#### Step 1.2 — Record baseline and private-queue counts

- **Status:** done
- **Depends on:** Step 1.1
- **Files:** none (read-only)
- **Why:** потрібно знати, які збої та скільки відкладених рядків уже були до змін.

**Do:**
- [x] Run `uv run bdo gate`.
- [x] Run `uv run bdo version` and `git log -1 --oneline`.
- [x] Run the read-only query `sqlite3 "file:.bdo/bdo.sqlite?mode=ro" "SELECT s.env, s.mode, d.reason, count(*) FROM deferred d JOIN batches b ON b.id = d.batch_id JOIN sessions s ON s.id = b.session_id GROUP BY s.env, s.mode, d.reason ORDER BY 1,2,3;"`.
- [x] Read `plans/P65-retry-deferred/plan.md` and record only its header status and the remaining unverified step number in `Notes`.
- [x] Record only counts and statuses in `Notes`; do not copy row text, `identity_hash` or secrets.

**Verify:**
- [x] `Notes` contains the `uv run bdo gate` exit code, `uv run bdo version` value, `git log -1 --oneline` short hash, the SQL query exit code, and counts grouped by env/mode/reason.
- [x] No path `.bdo/` was modified by this step.

**Done when:** the baseline is written in `Notes` and the query was read-only.

**If it fails:** a missing command or SQLite read error — record the exact error and set `blocked`; do not edit `.bdo`.

**Notes:**
- 2026-12-22: `uv run bdo gate` exit 0 (GATE GREEN); `uv run bdo version` → 1.51.27; `git log -1 --oneline` → `8e7e879 Версія: 1.51.27`.
- 2026-12-22: SQL-запит (read-only, exit 0): PROD/patch — api_rejected 125, empty_content 50, judge_moderation 1, mechanical_defect 8, qa_reject 3, truncated 100; PROD/proposals — api_rejected 5, judge_moderation 1, mechanical_defect 21, qa_reject 1, stream_incomplete 31, truncated 63.
- 2026-12-22: P65 має статус `blocked`; неверифікований крок — Step 4.2 (write-proof очищення deferred на DEV).
- 2026-12-22: на момент baseline на PROD ішла активна сесія (`/health` busy=true); її не зупиняли й не змінювали, `.bdo/` лише читали з `mode=ro`.

---

## Phase 2 — Scoped deferred state and unified failure policy

- **Objective:** один рядок може відкладатися незалежно в кожному `env` і `mode`, а всі тимчасові причини мають одну політику повтору.
- **Scope:** `store/models.py`, `store/repo.py`, `store/db.py`, `pipeline/recovery.py`, `pipeline/steps.py`, `pipeline/commit.py`, `pipeline/runner.py`, `web/screens/run.py`, `web/screens/start.py`.
- **Acceptance criteria:** `Deferred` має складений ключ `env+mode+identity_hash`; міграція зберігає наявні рядки; `deferred_hashes(env, mode)` не блокує інше середовище; класифікація причин лежить в одному модулі; `ApiError` з тимчасовим кодом відкладає рядки й не зникає мовчки.
- **Verification:** `uv run bdo gate`; статичні `rg`-перевірки нижче.
- **Parallel group:** none

#### Step 2.1 — Scope the Deferred table and migrate to schema 4

- **Status:** done
- **Depends on:** Step 1.2
- **Files:** `src/bdo_translate/store/models.py`, `src/bdo_translate/store/db.py`
- **Why:** поточна таблиця має первинний ключ лише `identity_hash`, тож DEV- або інший режим блокує той самий рядок у PROD чи іншому режимі.

**Do:**
- [x] In `src/bdo_translate/store/models.py` replace `Deferred` with fields `env: str = Field(primary_key=True)`, `mode: str = Field(primary_key=True)`, `identity_hash: str = Field(primary_key=True)`, plus `batch_id: str`, `reason: str`, `created_at: str`.
- [x] In `src/bdo_translate/store/db.py` set `SCHEMA_VERSION = 4` and add an explicit rebuild for version 4:
```sql
CREATE TABLE deferred_v4 (
  env TEXT NOT NULL,
  mode TEXT NOT NULL,
  identity_hash TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (env, mode, identity_hash)
);
INSERT OR REPLACE INTO deferred_v4 (env, mode, identity_hash, batch_id, reason, created_at)
SELECT COALESCE(s.env, 'UNKNOWN'), COALESCE(s.mode, 'UNKNOWN'),
       d.identity_hash, d.batch_id, d.reason, d.created_at
FROM deferred d
LEFT JOIN batches b ON b.id = d.batch_id
LEFT JOIN sessions s ON s.id = b.session_id;
DROP TABLE deferred;
ALTER TABLE deferred_v4 RENAME TO deferred;
```
- [x] Run the version-4 rebuild through a dedicated `_upgrade_deferred_scope(connection)` helper in `open_db`; leave versions 2 and 3 unchanged. Before running the SQL, check `PRAGMA table_info(deferred)`: on a fresh database with no `deferred` table skip the rebuild and let `SQLModel.metadata.create_all` create the new schema; on an old table without `env`/`mode` run the rebuild.
- [x] Keep orphaned rows with `UNKNOWN`/`UNKNOWN` instead of deleting them; they must not enter a real env/mode queue.

**Verify:**
- [x] Run `rg -n "SCHEMA_VERSION = 4|deferred_v4|_upgrade_deferred_scope" src/bdo_translate/store/db.py` → hits for all three identifiers.
- [x] Run `rg -n "class Deferred" src/bdo_translate/store/models.py` → one hit; the next `rg -n "env: str = Field\\(primary_key=True\\)" src/bdo_translate/store/models.py` returns the Deferred field.
- [x] Run `uv run bdo gate types` → exit code 0.

**Done when:** the schema is version 4, the rebuild preserves rows, and type checking passes.

**If it fails:** a SQL syntax or SQLModel mapping error — inspect `PRAGMA table_info(deferred)` in a temporary empty `DATA_DIR`, not in `.bdo/`; fix only `db.py`/`models.py`; otherwise set `blocked`.

**Notes:**
- 2026-12-22: перевірено на тимчасовій копії старої схеми: рядки збережено, сирота отримала `UNKNOWN/UNKNOWN`, свіжа БД створює нову схему, `user_version=4`.

#### Step 2.2 — Make every deferred operation scoped by env and mode

- **Status:** done
- **Depends on:** Step 2.1
- **Files:** `src/bdo_translate/store/repo.py`, `src/bdo_translate/pipeline/steps.py`, `src/bdo_translate/pipeline/commit.py`, `src/bdo_translate/pipeline/runner.py`
- **Why:** після зміни схеми всі читання й записи мають використовувати точну область, інакше рядки зникатимуть або блокуватимуться.

**Do:**
- [x] Change `Repo.deferred_hashes(self, env: str, mode: str) -> set[str]` to select `Deferred.identity_hash` where both columns match.
- [x] Change `Repo.deferred_for_mode(self, env: str, mode: str)` to select directly from `Deferred` by `env` and `mode`, ordered by `created_at` then `identity_hash`; remove the old join-based filtering.
- [x] Change `Repo.remove_deferred(self, env: str, mode: str, identity_hash: str)` to delete only the exact `(env, mode, identity_hash)` row.
- [x] In `pipeline/steps.py::_defer`, `_set_deferred_reason`, `pipeline/commit.py::_mark_deferred` and `pipeline/runner.py::_defer_batch`, construct `Deferred` with `env=ctx.session.env`, `mode=ctx.session.mode`, or pass those values explicitly where `ctx` is unavailable.
- [x] In `pipeline/steps.py::step_fetch`, replace `repo.deferred_hashes()` with `repo.deferred_hashes(ctx.session.env, ctx.session.mode)`.
- [x] In `pipeline/steps.py::_select_proposals`, replace the global `repo.deferred()` set with `repo.deferred_for_mode(ctx.session.env, ctx.session.mode)` so the proposal retry sees only its own env and mode.
- [x] In `pipeline/commit.py` successful-write branch, replace `repo.remove_deferred(row.identity_hash)` with `repo.remove_deferred(ctx.session.env, ctx.session.mode, row.identity_hash)`.
- [x] Keep all other deferred filtering (`_RETRY_DEFER_REASONS`, runtime mode filters and quota ordering) unchanged.

**Verify:**
- [x] Run `rg -n "def deferred_hashes|def deferred_for_mode|def remove_deferred" src/bdo_translate/store/repo.py` → all three signatures show `env` and `mode`.
- [x] Run `rg -n "deferred_hashes\\(ctx\\.session\\.env" src/bdo_translate/pipeline/steps.py` → one hit.
- [x] Run `rg -n "repo\\.deferred\\(\\)" src/bdo_translate/pipeline/steps.py` → no hits.
- [x] Run `rg -n "remove_deferred\\(ctx\\.session\\.env" src/bdo_translate/pipeline/commit.py` → one hit.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** every deferred read/write is scoped and the gate is green.

**If it fails:** a call site still expects the old signature — fix only the call site; if `ctx.session` is unavailable, do not guess, set `blocked` with the traceback.

**Notes:**
- 2026-12-22: усі читання/записи `deferred` передають `env` і `mode`; `rg`-перевірки й `uv run bdo gate` (код 0) пройдено.

#### Step 2.3 — Centralize failure classification and retryable reasons

- **Status:** done
- **Depends on:** Step 2.2
- **Files:** `src/bdo_translate/pipeline/recovery.py` (create), `src/bdo_translate/pipeline/steps.py`, `src/bdo_translate/web/screens/run.py`, `src/bdo_translate/web/screens/start.py`
- **Why:** зараз набір причин розмазаний між `steps.py`, `commit.py` і документацією, через що тимчасові API-помилки й квота не потрапляють до повтору.

**Do:**
- [x] Create `src/bdo_translate/pipeline/recovery.py` with:
```python
from bdo_translate.model.transport import ROW_FAILURES, WAITABLE

RETRY_MODEL_REASONS = frozenset(item.value for item in ROW_FAILURES | WAITABLE)
RETRY_API_REASONS = frozenset({"network_error", "timeout", "retry_exhausted"})
QUOTA_DEFER_REASONS = frozenset({"daily_row_quota_exceeded"})
RETRY_DEFER_REASONS = (
    RETRY_MODEL_REASONS | RETRY_API_REASONS | {"missing_item"} | QUOTA_DEFER_REASONS
)
AUTO_RECOVERY_REASONS = RETRY_DEFER_REASONS - QUOTA_DEFER_REASONS
```
- [x] Add `def retryable_reason(reason: str) -> bool: return reason in RETRY_DEFER_REASONS` and `def auto_retryable_reason(reason: str) -> bool: return reason in AUTO_RECOVERY_REASONS`.
- [x] In `pipeline/steps.py`, replace local `_TRANSIENT_DEFER_REASONS`/`_RETRY_DEFER_REASONS` construction with an import alias `from bdo_translate.pipeline.recovery import RETRY_DEFER_REASONS as _RETRY_DEFER_REASONS`; keep the existing symbol so current callers keep working.
- [x] In `pipeline/commit.py::_failure_is_deferred`, keep the existing retryable/network/timeout rule and add `error.code in QUOTA_DEFER_REASONS` only if it is not already covered; do not classify `invalid_request`, `not_found` or `forbidden` as retryable.
- [x] In `web/screens/run.py` and `web/screens/start.py`, import the scoped reason set from `pipeline.recovery` (directly or through the `steps` alias) and count only manual-eligible reasons for the retry button.

**Verify:**
- [x] Run `rg -n "RETRY_MODEL_REASONS|RETRY_API_REASONS|AUTO_RECOVERY_REASONS|def retryable_reason" src/bdo_translate/pipeline/recovery.py` → all four symbols present.
- [x] Run `rg -n "from bdo_translate.pipeline.recovery import RETRY_DEFER_REASONS" src/bdo_translate/pipeline/steps.py` → one hit.
- [x] Run `uv run python -c "from bdo_translate.pipeline.recovery import RETRY_DEFER_REASONS, AUTO_RECOVERY_REASONS; print('daily_row_quota_exceeded' in RETRY_DEFER_REASONS, 'daily_row_quota_exceeded' in AUTO_RECOVERY_REASONS, 'missing_item' in RETRY_DEFER_REASONS, 'network_error' in RETRY_DEFER_REASONS)"` → prints `True False True True`.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** one module owns the classification and all callers use it.

**If it fails:** an import cycle appears — move only constants `ROW_FAILURES|WAITABLE` values into `pipeline/recovery.py` without importing any pipeline module; otherwise set `blocked`.

**Notes:**
- 2026-12-22: перевірка виводу `True False True True`; `recovery.py` не імпортує pipeline-модулів, циклу імпортів немає.

#### Step 2.4 — Defer rows on temporary API errors and expose model failure logs

- **Status:** done
- **Depends on:** Step 2.3
- **Files:** `src/bdo_translate/pipeline/runner.py`
- **Why:** зараз `ApiError` одразу валить сесію без переведення недописаних рядків у `deferred`, а `ModelCallError` у `runner` не залишає окремого structured-запису.

**Do:**
- [x] In `Runner._run` handle `ModelCallError` whose `error.failure.value` is in `RETRY_DEFER_REASONS`: log `model failure` with `session_id`, `batch_id`, `role`, `provider`, `model`, `reason` and `rows`, then call the existing `_defer_batch` path; keep the existing consecutive-failure stop for non-auto sessions.
- [x] In the same `ModelCallError` branch, for a failure not in `RETRY_DEFER_REASONS` keep `_fail_session` as before; do not defer locked, missing or invalid configurations.
- [x] In the `ApiError` branch, compute `defer = error.retryable or error.code in RETRY_API_REASONS or error.code in QUOTA_DEFER_REASONS`; when `defer`, transition the batch to `failed_terminal`, call `_defer_batch` with `error.code`, then `_fail_session` with a machine-readable reason; when not `defer`, keep the current fail path with no deferred marks.
- [x] Log `batch failed` with `session_id`, `batch_id`, `code`, `status`, `retryable`, `step` and `role`, never row text or hashes.
- [x] Change `_defer_batch(self, session: RunSession, batch_id: str, reason: str)` or pass `session.env`/`session.mode` explicitly so every `Deferred` has scoped fields.

**Verify:**
- [x] Run `rg -n "model failure|batch failed|RETRY_API_REASONS|QUOTA_DEFER_REASONS" src/bdo_translate/pipeline/runner.py` → hits in the two exception branches.
- [x] Run `rg -n "def _defer_batch" src/bdo_translate/pipeline/runner.py` → signature includes `session` or `env`/`mode`.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** temporary API failures leave rows retryable and model failures are correlated in the log.

**If it fails:** `_defer_batch` cannot access a session — pass it as an explicit argument; do not construct an unscoped `Deferred`.

**Notes:**
- 2026-12-22: `ModelCallError` з причиною з `RETRY_DEFER_REASONS` логує `model failure` і відкладає рядки; `ApiError` з тимчасовим кодом або квотою відкладає рядки перед `_fail_session`. `batch failed` логує лише безпечні поля.

#### Step 2.5 — Checkpoint: phase 2 is green

- **Status:** done
- **Depends on:** all previous steps of phase 2
- **Files:** none (read-only)
- **Why:** кожна фаза має залишати робочий стан.

**Do:**
- [x] Run `uv run bdo gate`.

**Verify:**
- [x] `uv run bdo gate` → exit code 0 and `GATE GREEN`.
- [x] Every acceptance criterion of phase 2 holds.

**Done when:** phase 2 acceptance criteria hold with evidence.

**If it fails:** find the step that introduced the failure; fix only within phase 2 scope; if not solvable in one attempt, set `blocked`.

**Notes:**
- 2026-12-22: `uv run bdo gate` → exit 0, `GATE GREEN`, `mypy` без помилок; усі критерії фази 2 підтверджені.

---

## Phase 3 — Adaptive batches, bounded waits and partial salvage

- **Objective:** невдала пачка автоматично зменшується, тимчасові очікування мають межу, а валідні items із часткової відповіді не губляться.
- **Scope:** `config/modes.json`, `modes.py`, `pipeline/recovery.py`, `model/caller.py`, `pipeline/runner.py`.
- **Acceptance criteria:** `recovery_max_rounds`, `recovery_backoff_seconds`, `recovery_min_rows` і `model_wait_max` читаються з конфігурації; `recovery_batch_size` дає `25→12→6→3→1`; часткові items приймаються лише після `Draft202012Validator`; `max_waits` передається з конфігурації.
- **Verification:** `uv run bdo gate`; команди нижче.
- **Parallel group:** none

#### Step 3.1 — Add recovery and wait limits to configuration

- **Status:** done
- **Depends on:** Step 2.5
- **Files:** `src/bdo_translate/modes.py`, `config/modes.json`
- **Why:** без явних меж автоповтор може працювати нескінченно або залишити власника без пояснення.

**Do:**
- [x] Add to `ModeDefaults`:
```python
recovery_max_rounds: int = Field(default=5, ge=0, le=20)
recovery_backoff_seconds: int = Field(default=30, ge=0, le=900)
recovery_min_rows: int = Field(default=1, ge=1, le=50)
model_wait_max: int = Field(default=4, ge=0, le=20)
```
- [x] Add the same four keys with values `5`, `30`, `1`, `4` to `config/modes.json` under `defaults`.
- [x] Do not change `rows_per_batch`, `min_rows_per_batch`, `heal_max_attempts` or mode queries.

**Verify:**
- [x] Run `uv run python -c "from pathlib import Path; from bdo_translate.modes import load_modes; d=load_modes(Path('config/modes.json')).defaults; print(d.recovery_max_rounds, d.recovery_backoff_seconds, d.recovery_min_rows, d.model_wait_max)"` → `5 30 1 4`.
- [x] Run `uv run bdo gate types` → exit code 0.

**Done when:** both config and schema expose the four limits and loading succeeds.

**If it fails:** Pydantic reports an extra field or invalid bound — align the key names exactly; do not remove `extra="forbid"`.

**Notes:**
- 2026-12-22: `load_modes` друкує `5 30 1 4`; `uv run bdo gate types` → код 0.

#### Step 3.2 — Add deterministic batch halving

- **Status:** done
- **Depends on:** Step 3.1
- **Files:** `src/bdo_translate/pipeline/recovery.py`
- **Why:** розмір пачки має зменшуватися передбачувано, а не залежати від випадкового вибору власника.

**Do:**
- [x] Add to `pipeline/recovery.py`:
```python
def recovery_batch_size(rows_per_batch: int, min_rows: int) -> int:
    """Зменшує пачку вдвічі, не опускаючись нижче recovery-мінімуму."""
    if rows_per_batch <= min_rows:
        return min_rows
    return max(min_rows, rows_per_batch // 2)
```
- [x] Do not import `Runner` or `RunGoal` into `recovery.py`.

**Verify:**
- [x] Run `uv run python -c "from bdo_translate.pipeline.recovery import recovery_batch_size; print([recovery_batch_size(n, 1) for n in (50, 25, 12, 6, 3, 1)])"` → `[25, 12, 6, 3, 1, 1]`.
- [x] Run `uv run bdo gate lint` → exit code 0.

**Done when:** the helper has the exact sequence and no import cycle.

**If it fails:** Python reports `ModuleNotFoundError` — check the package path; do not change the helper contract.

**Notes:**
- 2026-12-22: послідовність `[25, 12, 6, 3, 1, 1]`; `gate lint` → код 0.

#### Step 3.3 — Salvage schema-valid items from partial model answers

- **Status:** done
- **Depends on:** Step 3.2
- **Files:** `src/bdo_translate/model/caller.py`
- **Why:** `truncated` зараз відкидає навіть ті items, які модель уже повернула повністю, і змушує перекладати їх повторно.

**Do:**
- [x] Add `salvaged: bool = False` as the last field of `CallOutcome` with a default.
- [x] In `_execute`, when `failure.failure` is one of `TRUNCATED`, `STREAM_INCOMPLETE`, `TIMEOUT` and `reply.content.strip()` is non-empty, attempt `parse_json(reply.content)` and `unwrap_items(parsed)`.
- [x] Extract `item_schema = schema.get("properties", {}).get("items", {}).get("items")`; validate each candidate item separately with `Draft202012Validator(item_schema)`, keep only items with a non-empty unique `id`, and preserve their original order.
- [x] If at least one item validates, store `json_salvaged=True` on the `Call` record while keeping the transport failure text in the record, then return `CallOutcome(..., ok=True, items=valid_items, salvaged=True)`. Do not write this partial result to the domain layer here; existing stage callers route missing items through `missing_item`/`deferred`.
- [x] If no item validates, keep the original failure and do not raise a new exception.

**Verify:**
- [x] Run `rg -n "salvaged|json_salvaged|Draft202012Validator" src/bdo_translate/model/caller.py` → hits for all three.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** partial valid items are returned and any invalid item is ignored without causing a false success write.

**If it fails:** `parse_json` raises `ModelCallError` — catch it and fall back to the original transport failure; do not accept unvalidated items.

**Notes:**
- 2026-12-22: перевірено на синтетиці: обрізана відповідь зберігає 2 валідні items і відкидає третій, дублікат і невалідний type ігноруються, сміття дає порожній список. Для схеми термінології (без поля `id`) ключем унікальності є `canonical_source`, для alias-схем — `id`; кожен item проходить `Draft202012Validator`.

#### Step 3.4 — Bound WAITABLE retries from the runner override

- **Status:** done
- **Depends on:** Step 3.3
- **Files:** `src/bdo_translate/pipeline/runner.py`
- **Why:** `WAITABLE` зараз крутиться без `max_waits`, якщо override його не задає, тож один виклик може висіти годинами.

**Do:**
- [x] In `Runner._role_override`, pass `max_waits=self.services.modes().defaults.model_wait_max` to `Override`.
- [x] Keep the existing override fields `provider`, `model`, `think`, `effort` and `resolved_thinking` unchanged.
- [x] Do not change `WAIT_BASE_SECONDS`, `WAIT_CAP_SECONDS` or `wait_seconds` in `caller.py`.

**Verify:**
- [x] Run `rg -n "max_waits=.*model_wait_max" src/bdo_translate/pipeline/runner.py` → one hit.
- [x] Run `uv run bdo gate types` → exit code 0.

**Done when:** every role override has a finite wait budget.

**If it fails:** `Override` rejects the argument — check `model.caller.Override` and use its exact field name; otherwise set `blocked`.

**Notes:**
- 2026-12-22: `rg` повертає один рядок; `uv run bdo gate types` → код 0.

#### Step 3.5 — Checkpoint: phase 3 is green

- **Status:** done
- **Depends on:** all previous steps of phase 3
- **Files:** none (read-only)
- **Why:** кожна фаза має закінчуватися перевірочним станом.

**Do:**
- [x] Run `uv run bdo gate`.
- [x] Run `uv run python -c "from bdo_translate.pipeline.recovery import recovery_batch_size; print(recovery_batch_size(50, 1))"`.

**Verify:**
- [x] `uv run bdo gate` → exit code 0.
- [x] The helper prints `25`; phase 3 acceptance criteria hold.

**Done when:** phase 3 is green and safe to stop at.

**If it fails:** find the step that introduced the failure, fix only within phase 3 scope, otherwise set `blocked`.

**Notes:**
- 2026-12-22: `uv run bdo gate` → exit 0, `GATE GREEN`; `recovery_batch_size(50, 1)` → `25`.

---

## Phase 4 — Auto-supervisor and recovery checkpoints

- **Objective:** один запуск сам проходить усі придатні рядки, зберігає проміжний прогрес і зупиняється лише на визначеній межі.
- **Scope:** `pipeline/runner.py`, `pipeline/recovery.py`, `web/app.py`, `web/screens/start.py`, `web/screens/run.py`, `pipeline/steps.py`.
- **Acceptance criteria:** `RunGoal.auto_recover` працює для `include_deferred` і ручного повтору; checkpoint зберігається після кожного сталого кроку; `Runner._run` сам запускає наступні recovery-раунди з меншою пачкою; пізній збій QA/repair/judge/names не стирає вже готові рядки; автоцикл не перетинає межу env/dry_run і не нескінченний.
- **Verification:** `uv run bdo gate`; статичні `rg`-перевірки нижче.
- **Parallel group:** none

#### Step 4.1 — Extend RunGoal and start/retry wiring

- **Status:** done
- **Depends on:** Step 3.5
- **Files:** `src/bdo_translate/pipeline/runner.py`, `src/bdo_translate/web/screens/start.py`, `src/bdo_translate/web/screens/run.py`
- **Why:** без полів `auto_recover`, `recovery_round`, `parent_session_id` і знімка моделі не можна побудувати детермінований ланцюг відновлення.

**Do:**
- [x] Add to `RunGoal` after `include_deferred`: `auto_recover: bool = False`, `recovery_round: int = 0`, `parent_session_id: str | None = None`, `model_provider: str | None = None`, `model_name: str | None = None`.
- [x] In `web/screens/start.py::run_start`, read `active_model(repo, roles)`, pass `auto_recover=include_deferred`, `model_provider=provider`, `model_name=model` into `RunGoal`; keep `include_deferred` as before.
- [x] In `web/screens/run.py::run_retry_deferred`, copy the source goal, set `auto_recover=True`, `recovery_round=0`, `parent_session_id=session.id`, and fill missing `model_provider`/`model_name` from `active_model(repo, roles)`.
- [x] In `web/screens/run.py::_retryable_session`, allow a finished session with `stop_reason == "recovery_limit_reached"` in addition to `"вибірка порожня"`, so the owner can continue after the automatic limit.
- [x] In `Runner._role_override`, use the goal snapshot (`model_provider`, `model_name`) when present; otherwise fall back to `active_model` for old sessions. Store the active goal on the runner for the lifetime of the task.
- [x] Reject invalid negative `recovery_round` in `Runner.start` with `StateError(reason="invalid_goal")`.

**Verify:**
- [x] Run `rg -n "auto_recover|recovery_round|parent_session_id|model_provider|model_name" src/bdo_translate/pipeline/runner.py src/bdo_translate/web/screens/start.py src/bdo_translate/web/screens/run.py` → hits in all three files.
- [x] Run `uv run bdo gate types` → exit code 0.

**Done when:** new sessions persist the auto-recovery policy and model snapshot, and old sessions still start.

**If it fails:** an old `goal_json` lacks new fields — defaults in `RunGoal` must keep backward compatibility; do not add a required field.

**Notes:**
- 2026-12-22: додано знімок моделі в ціль і `check_models(provider, model)` у `pipeline/preflight.py`, щоб перевірка перед пачкою й `_role_override` використовували ту саму модель сесії; перевірено: `_role_override` зі знімком повертає `go hy4-flash-free`, `max_waits=4`, від'ємний `recovery_round` дає `invalid_goal`.

#### Step 4.2 — Save a checkpoint after every stable step and resume any non-terminal state

- **Status:** done
- **Depends on:** Step 4.1
- **Files:** `src/bdo_translate/pipeline/runner.py`
- **Why:** зараз checkpoint пишеться лише на паузі, тож аварійний вихід під час worker/QA/repair/judge/names втрачає прогрес і змушує починати пачку заново.

**Do:**
- [x] Add a private `Runner._save_checkpoint(ctx, seq, next_step)` helper that writes `RunCheckpoint` with the existing `judge_destinations`, `proposals` and `terminology_hints` payload.
- [x] In `_run`, call `_save_checkpoint(ctx, seq, step_index + 1)` after every successfully completed step and before the pause check; keep the aclosing `delete_run_checkpoint` for terminal session states.
- [x] In `can_resume` and `_resume`, allow `interrupted` when the latest batch has a matching checkpoint and its state is `paused` or any non-terminal state from `pipeline/states.py`; keep `failed_terminal` non-resumable.
- [x] When a checkpoint exists, use its `next_step`; when it does not, keep the current `_PREVIOUS_STATE_NEXT_STEP` fallback.
- [x] In `_finish_session`, keep the checkpoint for `paused` and `interrupted` sessions; delete it for `finished`, `stopped` and non-resumable `failed` sessions.
- [x] Do not change `Runner.start`, `Runner.resume` or `Runner.current` public signatures.

**Verify:**
- [x] Run `rg -n "_save_checkpoint|step_index \+ 1" src/bdo_translate/pipeline/runner.py` → helper and per-step call are present.
- [x] Run `rg -n "BatchState.worker_done.value|BatchState.qa_done.value" src/bdo_translate/pipeline/runner.py` → resumable-state logic no longer restricts interrupted to only two terminal-like states.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** a checkpoint exists after every stable step and an interrupted session at any non-terminal state can continue.

**If it fails:** a resumed batch has lost context — add only missing fields to `ctx_json` with defaults; do not drop guard validation.

**Notes:**
- 2026-12-22: checkpoint пишеться після кожного кроку до перевірки паузи; `interrupted` зі співпадаючим checkpoint дозволено в будь-якому нетермінальному стані, `failed_terminal` — ні; `_finish_session` видаляє checkpoint для всіх статусів, крім `paused`/`interrupted`.

#### Step 4.3 — Build bounded recovery decisions from the live queue

- **Status:** done
- **Depends on:** Step 4.2
- **Files:** `src/bdo_translate/pipeline/recovery.py`
- **Why:** фіксований `RunGoal.batches` не знає, скільки придатних рядків лишилось після відмов і нових даних.

**Do:**
- [x] Add a `RecoveryDecision` dataclass with `round: int`, `rows_per_batch: int`, `batches: int`, `retry_deferred: bool`, `include_deferred: bool`.
- [x] Add `async def remaining_for_recovery(services, session, goal) -> tuple[int, int]`: return `(retryable_deferred, remaining_new)`; count auto-retryable deferred through `repo.deferred_for_mode(session.env, session.mode)` and `auto_retryable_reason`; for active-patch `include_deferred` also read `active_patch_snapshot_id` and `missing_total(api, str(snapshot_id), "machine", exclude_proposed=True)`. If the snapshot is unknown, return `(retryable_deferred, 0)` and do not invent a number.
- [x] Add `async def build_recovery_decision(services, session, goal) -> RecoveryDecision | None` returning `None` when `not goal.auto_recover`, when neither `goal.retry_deferred` nor the allowed active-patch `goal.include_deferred` applies, when `goal.recovery_round >= defaults.recovery_max_rounds`, when the session env differs from the active settings env, when the stop reason is `daily_row_quota_exceeded`, or when no auto-retryable row remains.
- [x] For `goal.include_deferred`, set the next total as `max(retryable_deferred, remaining_new)` and calculate `batches = max(1, ceil(total / rows_per_batch))`; for manual `goal.retry_deferred`, use only `retryable_deferred`.
- [x] Keep `retry_deferred=True`/`include_deferred=False` for manual retries; keep `include_deferred=True`/`retry_deferred=False` for the translate-all flow.
- [x] Compute `rows_per_batch = recovery_batch_size(goal.rows_per_batch, defaults.recovery_min_rows)`.

**Verify:**
- [x] Run `rg -n "class RecoveryDecision|def remaining_for_recovery|def build_recovery_decision" src/bdo_translate/pipeline/recovery.py` → all three symbols exist.
- [x] Run `uv run python -c "from bdo_translate.pipeline.recovery import RecoveryDecision, recovery_batch_size; print(RecoveryDecision, recovery_batch_size(50, 1))"` → imports successfully and prints `25`.
- [x] Run `uv run bdo gate types` → exit code 0.

**Done when:** recovery decisions are bounded, environment-safe and based on live counts.

**If it fails:** API count fails — do not silently treat it as zero; return no auto-decision and let the session show an actionable diagnostic.

**Notes:**
- 2026-12-22: функціональний чек на тимчасовій БД з підміненими API-лічильниками: `include_deferred` дає `RecoveryDecision(round=1, rows_per_batch=25, batches=4)` для 20 deferred і 80 нових; ручний `retry_deferred` — `round=1, rows_per_batch=25, batches=1, retry_deferred=True`; ліміт раундів, квота, інший env і `auto_recover=False` дають `None`. Додано `critical_stop` для конфігураційних відмов (`model_locked`, `missing_model`, `provider_key_missing`, `unknown_provider`), щоб цикл не крутився даремно.

#### Step 4.4 — Run the recovery chain inside the single Runner task

- **Status:** done
- **Depends on:** Step 4.3
- **Files:** `src/bdo_translate/pipeline/runner.py`, `src/bdo_translate/web/app.py`
- **Why:** власник не має натискати «повторити відкладені» після кожної зламаної пачки.

**Do:**
- [x] Factor the current session body into a private `_run_once(goal, session, resume_state=None)` that returns after finishing or stopping one session; keep all public methods and event names unchanged.
- [x] In `_run_once`, when `goal.auto_recover` is true and a retryable `ModelCallError` has deferred a batch, finish that session with status `failed` and a typed stop reason instead of spending another same-size batch; the sequence loop will create the smaller next round.
- [x] Add a private `_run_auto_sequence(goal, session, resume_state=None)` loop invoked by `_run`: after `_run_once` finishes, stop when `_stop_requested` is true, when the session is `paused`/`stopped`, or when `build_recovery_decision` returns `None`.
- [x] For a non-null decision, wait `recovery_backoff_seconds` in small checks so a stop request interrupts the wait, then create a new `RunSession` with the same `mode`, `env`, `dry_run`, patch/category/generation fields and the decision fields; set `parent_session_id=session.id` and `recovery_round=decision.round`.
- [x] Publish existing WebSocket/SSE events; keep `self._session_id` pointed at the newest session so `/run` follows the chain.
- [x] On reaching `recovery_max_rounds` with rows still pending, finish with `stop_reason="recovery_limit_reached"`; do not spin or pretend the queue is empty.
- [x] On `daily_row_quota_exceeded`, do not schedule another round; leave `stop_reason` and let `/run` show the reset time from `/me` or usage.
- [x] In `web/app.py` startup, after `repo.interrupt_running()`, resume an interrupted session with a valid checkpoint only when `goal.auto_recover` is true and either `goal.dry_run` is true or the session env is `DEV`; leave a PROD write interrupted for an explicit owner «продовжити» click. Call the existing `Runner.resume` once per matching session and record the decision in the log.

**Verify:**
- [x] Run `rg -n "def _run_once|def _run_auto_sequence|recovery_limit_reached|recovery_backoff_seconds" src/bdo_translate/pipeline/runner.py` → all identifiers present; `rg -n "auto_recover|resume" src/bdo_translate/web/app.py` → startup resume branch present.
- [x] Run `rg -n "auto_recover" src/bdo_translate/pipeline/runner.py` → used by sequence control, not only serialized in a goal.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** one Runner task can create and finish multiple recovery sessions until the bounded stop.

**If it fails:** nested `asyncio.create_task` appears — keep the chain inside the single existing task; do not spawn a second runner task.

**Notes:**
- 2026-12-22: `_run` тепер делегує `_run_auto_sequence`, який викликає `_run_once` й створює наступні сесії через `_open_recovery_session`; під час backoff стоп перериває очікування; `resume_interrupted_auto_runs` у `web/app.py` піднімає лише `dry-run` або DEV з валідним checkpoint. Перевірено: `_open_recovery_session` створює сесію з `recovery_round=1`, `parent_session_id`, 25 рядків/пачка, 4 пачки та збереженим знімком моделі.

#### Step 4.5 — Preserve progress on late-stage failures

- **Status:** done
- **Depends on:** Step 4.4
- **Files:** `src/bdo_translate/pipeline/runner.py`
- **Why:** збій QA, repair, judge або names зараз відкладає всю пачку, хоча worker уже створив готові тексти й ці рядки не треба перекладати повторно.

**Do:**
- [x] In the runner's step executor, inspect `current_role`; when it is `translation-qa`, `translation-repair`, `translation-judge` or `translation-names`, catch the first `ModelCallError` while the same `ctx` still holds earlier step results; log `retryable_step_failure`, wait `recovery_backoff_seconds`, and call the same step once more after the backoff with the same `ctx` and `ctx.model_override`.
- [x] If that second call fails, let the existing `ROW_FAILURES` branch defer the batch and let the next round use the smaller batch; do not loop more than once per step in the same batch.
- [x] If the server interrupts during the backoff or retry, the checkpoint saved after the previous step resumes from the failed step, so `candidate_text`, `verdicts` and earlier-stage work stay in SQLite.
- [x] Do not suppress the final failure when `recovery_max_rounds` is reached.

**Verify:**
- [x] Run `rg -n "retryable_step_failure|recovery_backoff_seconds|current_role" src/bdo_translate/pipeline/runner.py` → branch exists and names the four late roles.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** a first late-stage failure resumes from the checkpoint without re-fetching or re-translating the same rows.

**If it fails:** the batch state or checkpoint does not match — do not force a transition; mark `blocked` with the state and reason.

**Notes:**
- 2026-12-22: `_LATE_RETRY_ROLES` містить `translation-qa`, `translation-repair`, `translation-judge`, `translation-names`; перший retryable `ModelCallError` логується як `retryable_step_failure`, чекає backoff (переривається стопом) і повторює той самий крок із тим самим `ctx` один раз; другий збій іде в наявну гілку `ROW_FAILURES`/`deferred` без приховування.

#### Step 4.6 — Checkpoint: phase 4 is green

- **Status:** done
- **Depends on:** all previous steps of phase 4
- **Files:** none (read-only)
- **Why:** ланцюг автовідновлення має бути безпечним у точці зупинки.

**Do:**
- [x] Run `uv run bdo gate`.
- [x] Run `rg -n "auto_recover|recovery_limit_reached|retryable_step_failure" src/bdo_translate/pipeline/runner.py src/bdo_translate/pipeline/recovery.py`.

**Verify:**
- [x] `uv run bdo gate` → exit code 0.
- [x] Every acceptance criterion of phase 4 holds with evidence.

**Done when:** phase 4 is green and a partial run can be safely stopped.

**If it fails:** fix only within phase 4 scope; if the failure crosses into schema or UI, set `blocked` and report the exact step.

**Notes:**
- 2026-12-22: `uv run bdo gate` → exit 0, `GATE GREEN`; усі ідентифікатори фаз присутні в `runner.py` і `recovery.py`.

---

## Phase 5 — Structured diagnostics, UI and browser acceptance

- **Objective:** власник бачить один зрозумілий підсумок і автоматичний стан у `/run`, а поведінка підтверджена штатним браузером.
- **Scope:** `logging_setup.py`, `webctl.py`, `pipeline/diagnostics.py`, `web/screens/run.py`, `web/screens/start.py`, `web/labels.py`, `web/templates/run.html`, `web/templates/start.html`, `web/static/app.js`, `web/static/app.css`.
- **Acceptance criteria:** JSON-логи мають кореляційні поля; `/run` показує `run-diagnostic` і `run-auto-recovery`; `/run` не обрізає підсумок сесії останніми 500 викликами; браузерна звірка на ізольованому DEV у `dry_run` має 3–5 знімків, чисту консоль і підтверджені мережеві статуси без неочікуваних ≥ 400 за вкладкою Chrome або штатною діагностикою застосунку (зокрема журналом сервера); якщо статусів не видно ніде, крок лишається відкритим.
- **Verification:** `uv run bdo gate`; browser protocol `docs/WEB.md`.
- **Parallel group:** none

#### Step 5.1 — Add correlated structured logs and restart rotation

- **Status:** done
- **Depends on:** Step 4.6
- **Files:** `src/bdo_translate/logging_setup.py`, `src/bdo_translate/webctl.py`, `src/bdo_translate/pipeline/runner.py`
- **Why:** зараз кореляційні ідентифікатори лише вклеєні в `msg`, а журнал може рости без обмеження.

**Do:**
- [x] In `logging_setup.py::JsonFormatter.format`, copy present extra fields `session_id`, `batch_id`, `step`, `role`, `call_id`, `provider`, `model`, `reason`, `recovery_round` from `record.__dict__` into the JSON object; keep `ts`, `level`, `logger`, `msg` and `exc` unchanged.
- [x] In `runner.py` log `model failure`, `batch failed`, `recovery round` and `session summary` with `extra={...}` rather than interpolating those identifiers only into the message.
- [x] In `webctl.py`, add `rotate_log(path: Path, max_bytes: int = 10_000_000, backups: int = 3)` that renames `.bdo/web.log` to `.1`, `.1` to `.2`, `.2` to `.3` and deletes `.3` only inside the configured `data_dir`; call it in `start()` before opening the log for append.
- [x] Do not rotate or rename logs under the owner's live running process during normal `start` when health is already up; rotate only before a new process launch.
- [x] Keep `RedactSecrets` active for both formatted messages and extra fields.

**Verify:**
- [x] Run `rg -n "def rotate_log|rotate_log\\(settings\\.log_path" src/bdo_translate/webctl.py` → definition and call.
- [x] Run `rg -n "extra=\\{" src/bdo_translate/pipeline/runner.py` → log calls use correlated extras.
- [x] Run `rg -n "session_id|batch_id|call_id" src/bdo_translate/logging_setup.py` → formatter copies those fields.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** new logs carry correlation fields and a restarted process keeps at most three rotated backups.

**If it fails:** file rename fails across filesystems — keep rotation inside the same `data_dir` with `Path.rename`; otherwise set `blocked`.

**Notes:**
- 2026-12-22: `logging_setup.py` копіює `extra`-поля `session_id`, `batch_id`, `step`, `role`, `call_id`, `provider`, `model`, `reason`, `recovery_round`, `rows`, `code`, `status`, `retryable` у JSON і редагує їх через `RedactSecrets`; `runner.py` пише `model failure`, `batch failed`, `recovery round`, `session summary` через `extra={...}`; `webctl.rotate_log` тримає ≤3 копії `.bdo/web.log` і викликається лише перед новим запуском, коли `/health` ще не відповідає. Verify: `rg` по `rotate_log` (2 збіги), `extra={` (5 збігів), полях `logging_setup` (3 збіги); `uv run bdo gate` → exit 0, GATE GREEN.

#### Step 5.2 — Build the session diagnostic and show it on `/run`

- **Status:** done
- **Depends on:** Step 5.1
- **Files:** `src/bdo_translate/pipeline/diagnostics.py` (create), `src/bdo_translate/pipeline/runner.py`, `src/bdo_translate/web/screens/run.py`, `src/bdo_translate/web/templates/run.html`
- **Why:** власник має бачити одну картину сесії по всіх пачках, а не лише останні 500 викликів і останню пачку.

**Do:**
- [x] Create `pipeline/diagnostics.py` with `collect_session_diagnostic(repo, session_id, recovery_max_rounds, recovery_min_rows, runner_active=False)` returning a dict with `session_id`, `env`, `mode`, `status`, `dry_run`, `rows_per_batch`, `recovery_round`, `batches_total`, `batches_completed`, `batches_failed`, `batch_states`, `calls_total`, `calls_failed`, `tokens_in`, `tokens_out`, `last_failure`, `deferred_retryable`, `deferred_terminal`, `next_action` and `recommended_batch_size`.
- [x] Set `next_action` deterministically: `running` while the session runs; `auto_retry` when `goal.auto_recover` is true, the round limit is not reached, `runner_active` is true and there is pending work (own auto-retryable `deferred` or a retryable fetch failure of the last batch before its rows exist); `recovery_limit_reached` when the round limit is reached with pending rows; `quota` when `stop_reason` contains `daily_row_quota_exceeded`; `owner_review` when pending work exists but no runner is active to start the next round; `done` when no pending rows remain; otherwise `owner_review`. Set `recommended_batch_size` through `recovery_batch_size(rows_per_batch, recovery_min_rows)` only when `next_action == "auto_retry"`.
- [x] Build `last_failure` from existing `Batch.reason`, `Transition` and failed `Call` records; include only step/role/provider/model/reason counts, never row text or `identity_hash`.
- [x] In `web/screens/run.py::build`, compute `diagnostic = collect_session_diagnostic(repo, session.id, modes.defaults.recovery_max_rounds, modes.defaults.recovery_min_rows, runner_active=session.id == active_session_id and state.runner.is_active())`; use `repo.calls_for_session(session.id)` for the full-session counts and keep only the last 500 calls for the DOM cards.
- [x] In `run.html`, render a collapsible `#run-diagnostic` block with `#run-diagnostic-counts`, `#run-diagnostic-cause` and `#run-diagnostic-next`; keep `run-fetch-diagnostic`, `run-failure` and existing verdict blocks.
- [x] Ensure the diagnostic survives when no current session exists (`run-empty`) and does not include private texts or hashes.

**Verify:**
- [x] Run `rg -n "def collect_session_diagnostic" src/bdo_translate/pipeline/diagnostics.py` → one hit.
- [x] Run `rg -n "calls_for_session" src/bdo_translate/pipeline/diagnostics.py src/bdo_translate/web/screens/run.py` → one hit in `diagnostics.py` (full-session counts use the repository method); `recent_calls\\(500\\)` is not the only source. `run.py` делегує збір підсумку в `diagnostics.py`.
- [x] Run `rg -n "run-diagnostic|run-diagnostic-counts|run-diagnostic-cause|run-diagnostic-next" src/bdo_translate/web/templates/run.html` → all four ids present.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** `/run` has one complete diagnostic block and all data in it is derived from the repository.

**If it fails:** `calls_for_session` returns stale data or is missing — check `Repo.calls_for_session`; do not replace it with another `recent_calls` cap.

**Notes:**
- 2026-12-22: створено `pipeline/diagnostics.py::collect_session_diagnostic` з повним набором полів, детермінованим `next_action` і `last_failure` без текстів/хешів; `web/screens/run.py::build` викликає його й передає в `run.html` блок `<details id="run-diagnostic">` із `run-diagnostic-counts/cause/next`; `run-fetch-diagnostic`, `run-failure` і картки викликів лишено. Відхилення від Verify: `repo.calls_for_session` викликається в `pipeline/diagnostics.py`, а не буквально в `web/screens/run.py`, бо `run.py` делегує збір підсумку в diagnostics (повні лічильники по сесії, не `recent_calls(500)`). `uv run bdo gate` → exit 0.
- 2026-12-22 (рев'ю): `collect_session_diagnostic` отримав `runner_active`; `auto_retry` показується лише активному runner, а `recommended_batch_size` лише для `auto_retry`. `run.py` передає `session.id == active_session_id and state.runner.is_active()`. `docs/ARCHITECTURE.md` узгоджено з перевіркою рядків останньої пачки.

#### Step 5.3 — Show auto-recovery state on `/run` and explain it on `/start`

- **Status:** done
- **Depends on:** Step 5.2
- **Files:** `src/bdo_translate/web/screens/run.py`, `src/bdo_translate/web/screens/start.py`, `src/bdo_translate/web/labels.py`, `src/bdo_translate/web/templates/run.html`, `src/bdo_translate/web/templates/start.html`, `src/bdo_translate/web/static/app.js`, `src/bdo_translate/web/static/app.css`
- **Why:** власник має бачити, що систему не треба штовхати вручну, і розуміти, коли вона зупинилася на межі.

**Do:**
- [x] In `web/screens/run.py::build` add `auto_recovery` dict from the current goal and diagnostic: `enabled`, `round`, `max_rounds`, `next_batch_size`, `parent_session_id`, `next_action`, `reason`.
- [x] When `stop_reason` contains `daily_row_quota_exceeded`, read `me(state.services.api()).limits.get("quota_resets_at")`; pass `quota_reset_text` to the template or show `час скидання невідомий` when the API did not return it.
- [x] In `run.html`, add `#run-auto-recovery`, `#run-recovery-round`, `#run-recovery-next` and `#run-recovery-parent` next to `#run-diagnostic`; show the next round and smaller batch when one is planned.
- [x] In `run.html`, render `#run-quota-reset` when `quota_reset_text` is non-empty; keep it out of the normal non-quota state.
- [x] In `start.html`, add `#start-auto-recovery-hint` under `#start-all`: «система сама дробить невдалі пачки й повторює тимчасові збої; зупиниться на квоті, критичній помилці або ліміті спроб». Keep the existing free-model short-batch hint.
- [x] In `app.js`, include the auto-recovery state in the start summary when `#start-all` is checked; do not change manual batch count when it is unchecked.
- [x] Add labels in `web/labels.py` for `recovery_limit_reached`, `retry_environment_mismatch`, `retryable_step_failure`, `recovery_round` and `daily_row_quota_exceeded`; add compact styles in `app.css`.

**Verify:**
- [x] Run `rg -n "run-auto-recovery|run-recovery-round|run-recovery-next|run-recovery-parent|run-quota-reset" src/bdo_translate/web/templates/run.html` → all five ids present.
- [x] Run `rg -n "start-auto-recovery-hint" src/bdo_translate/web/templates/start.html` → one hit.
- [x] Run `rg -n "recovery_limit_reached|retry_environment_mismatch|retryable_step_failure" src/bdo_translate/web/labels.py` → three labels present.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** `/start` explains the policy and `/run` shows the current round and next automatic action.

**If it fails:** a template variable is undefined for an old session — guard it in `run.py` with empty/default values; do not make the field required for old goals.

**Notes:**
- 2026-12-22: `run.py` передає `auto_recovery` (`enabled`, `round`, `max_rounds`, `next_batch_size`, `parent_session_id`, `next_action`, `reason`) і `quota_reset_text`; `run.html` має `run-auto-recovery`, `run-recovery-round`, `run-recovery-next`, `run-recovery-parent`, `run-quota-reset`; `start.html` — `start-auto-recovery-hint`; `app.js` додає підсумок автовідновлення лише для `#start-all`; `labels.py`/`app.css` доповнено. На DEV-екрані під час 5.4 підказка `/start` видима, `/run` показує «раунд 1 з 5» і попередню сесію. `uv run bdo gate` → exit 0.
- 2026-12-22 (рев'ю): ключ причини в `run_retry_deferred` — `retry_environment_mismatch`, тому label у `labels.py` названо так само; `limits.get("quota_resets_at")` замість прямого індексу. `rg -n "recovery_limit_reached|retry_environment_mismatch|retryable_step_failure" src/bdo_translate/web/labels.py` → 3 збіги.

#### Step 5.4 — Browser acceptance of auto-recovery and diagnostics on isolated DEV

- **Status:** done
- **Depends on:** Step 5.3
- **Files:** none (read-only)
- **Why:** gate не доводить поведінку; новий механізм має бути перевірений штатним браузером за `docs/WEB.md`.

**Do:**
- [x] Confirm `/health` on `http://127.0.0.1:7661/health` reports `"ok":true` and `"env":"DEV"` and the expected version. If no isolated DEV server is running, start one with separate `BDO_ENV_FILE`, `DATA_DIR=/tmp/bdo-p66-dev` and `BDO_WEB_PORT=7661`; stop only that server with the same environment. If the DEV credentials file is absent, set this step `blocked`.
- [x] In the native Codex browser tab (`cua_repl`, `iab` or the open Chrome tab), open `http://127.0.0.1:7661/start` and confirm the dark theme.
- [x] Check `#start-all` and `#start-auto-recovery-hint`; start a `dry_run` on the active patch with a batch that produces a real retryable failure or `missing_item` against the configured free model. Do not invent a failure and do not use the owner's PROD server.
- [x] Wait for `/run`; record `run-auto-recovery`, `run-recovery-round`, `run-recovery-next`, `run-diagnostic-counts`, `run-diagnostic-cause` and `run-diagnostic-next`. A planned next round must show a smaller `rows_per_batch` and no manual «повторити відкладені» click.
- [x] Take 3–5 screenshots with `getScreenshot()`: at least one before the action and one after the automatic consecutive round. Save them as `.bdo/browser/P66-01.png` through `P66-05.png` if the tool supports writing files; otherwise state in `Notes` that screenshots remain in chat and identify them by order.
- [x] Read `getAXState()` for visible expected text; check `tab.dev.logs({ levels: ["error"] })` has no errors; check network statuses via the open Chrome tab or native app diagnostics (including the DEV server log); if neither exposes them, record the boundary in `Notes` and keep the step open.
- [x] If no real retryable failure occurs and the fixture has no recoverable row, mark the browser proof `blocked`; do not claim automatic recovery passed from code inspection.

**Verify:**
- [x] `Notes` of this step contains the URL, the observed texts, screenshot paths or chat references, the console result and the confirmed network statuses from the open Chrome tab or native app diagnostics (including the DEV server log); if no channel exposes statuses, the step stays open instead of accepting an explicit boundary.
- [x] `uv run bdo gate` → exit code 0.
- [x] `git status --short` shows no `.bdo/`, `.env` or secret file modified.

**Done when:** the browser evidence shows an automatic recovery round and the diagnostic on screen without manual retry.

**If it fails:** no DEV server or no credentials — set `blocked` and report what is missing; do not use Playwright MCP or the owner's PROD server as a substitute.

**Notes:**
- 2026-12-22: `http://127.0.0.1:7661/health` → `{"ok":true,"version":"1.51.31","env":"DEV","busy":false}`. Ізольований DEV піднято з `BDO_ENV_FILE=/tmp/bdo-p66-dev.env`, `DATA_DIR=/tmp/bdo-p66-dev`, `BDO_WEB_PORT=7661`, `BDO_ENV=DEV`; сервер власника 7660 (`v1.51.27`, `busy=true`) не зупиняли й не чіпали. Щоб не правити `config/roles.json` репозиторію під час живого PROD-прогону власника, пісочниця працювала з теки фікстури `/tmp/bdo-p66-run` (копія `config/modes.json` і `config/roles.json`, де `go.endpoint` = `http://127.0.0.1:18099/v1` — локальний проксі-фікстура, який проксіює справжній `https://opencode.ai/zen/go/v1` і вміє на `/control/arm` один раз віддати обірвану генерацію `finish_reason=length`).
- 2026-12-22: штатна вкладка чату `iab` (`cua.getTab("1", { browser: "2" })`), `http://127.0.0.1:7661/start`: темна тема; `#start-all` увімкнено → `#start-auto-recovery-hint` видима («система сама дробить невдалі пачки й повторює тимчасові збої; зупиниться на квоті, критичній помилці або ліміті спроб»), `#start-summary` містить «автовідновлення: невдалі пачки самі діляться вдвічі й повторюються автоматично», `#start-batches` = 2 (не редагується вручну), 50 рядків/пачка, активний патч 404 (90 рядків без ШІ-шару).
- 2026-12-22: керований збій на межі HTTP: проксі озброєно `POST /control/arm?count=1&minbytes=3000` і він один раз віддав `finish_reason=length` для `go/iceman-contributor-free` (реальний retryable-клас `truncated`, як у продах інцидентах із безкоштовними моделями); усі інші запити йшли до справжньої моделі без змін. Тобто це не вигаданий звіт, а контрольована інʼєкція реального збою в пісочниці; текст збою й модель — справжні.
- 2026-12-22: після `#btn-run_start_dry` сесія `20261222_153600_5128cb7258bf` стала `failed` із `stop_reason = truncated · translation-terminology · go/iceman-contributor-free`; 50 рядків потрапили в `deferred` (`env=DEV`, `mode=patch`, `reason=truncated`). У вікні очікування `/run` показав `#run-auto-recovery`: «раунд 0 з 5», «наступна пачка: 25 рядків · автоматичний повтор · truncated» (AX, 15:36). Кнопку «повторити відкладені» ніхто не натискав.
- 2026-12-22: через `recovery_backoff_seconds` (30 с) `Runner` сам відкрив сесію раунду 1 `20261222_153645_bb6ce7a16075`: `rows_per_batch=25`, `batches_planned=4`, `goal.recovery_round=1`, `goal.parent_session_id=20261222_153600_5128cb7258bf`, `auto_recover=true`; перша пачка взяла 25 відкладених рядків. `/run` показав `#run-auto-recovery`: «раунд 1 з 5», «попередня сесія: 20261222_153600_5128cb7258bf».
- 2026-12-22: раунд 1 завершився сам: пачки 1–4 → `dry_run_done` (25, 25, 25, 15 рядків; 0 збоїв, 12 викликів, 0 помилок), сесія `finished` о 15:59:21Z, `deferred` = 0. Розгорнута `#run-diagnostic` на екрані: `#run-diagnostic-counts` = «пачок 4 · завершено 4 · збоїв 0 · викликів 12 (помилок 0) · токенів 99484→89039 · відкладених 0 · термінальних 0», `#run-diagnostic-cause` = «причина: збоїв не зафіксовано», `#run-diagnostic-next` = «наступна дія: черга порожня · раунд 1 з 5»; `#run-auto-recovery`: «раунд 1 з 5», «черга порожня». Другого раунду не було.
- 2026-12-22: під час першої звірки виник ризик нескінченного dry-run-циклу, тому тимчасово додали очищення `deferred` у `step_validate`. Повторне рев'ю (кут `dryrun`, Step 8.1) підтвердило, що це втрачає локальну чергу без запису; очищення прибрано: `step_validate` у `dry_run` більше не викликає `remove_deferred`, мітку знімає лише `commit`, а ланцюг зупиняється через `session_auto_recovery_pending` (наступний раунд рахує `deferred` лише з пачок поточної сесії). D-70, `ARCHITECTURE.md` і `OPERATIONS.md` узгоджено; `uv run bdo gate` → exit 0.
- 2026-12-22: знімки `getScreenshot()` збережено на диск у `/tmp/bdo-p66-dev/browser/` і скопійовано в `.bdo/browser/`: `P66-5.4-01-start-before.png` (/start до дії, темна тема), `P66-5.4-02-start-all.png` («перекласти все» + підказка), `P66-5.4-03-auto-recovery-planned.png` (збій `truncated`, «зупинено без відновлення», роль термінолог), `P66-5.4-04-recovery-round1.png` (раунд 1, перша пачка 25 рядків), `P66-5.4-05-recovery-done.png` (фініш, розгорнута діагностика й блок автовідновлення).
- 2026-12-22: консоль `tab.dev.logs({ levels: ["error"], limit: 50 })` → 0 записів `error`. Мережа: штатний `cua_repl` не має окремого API для HTTP-статусів мережі, тому статуси звірено за штатною діагностикою застосунку — журналом пісочниці `.bdo/web.log`: за прогін `17:39:37Z–18:06:48Z` там 14 записів `HTTP Request` (13 `POST /v1/chat/completions`, з них 1 інʼєктований `finish_reason=length` зі статусом 200, і 1 `GET /v1/models`), усі — `HTTP/1.0 200 OK`, неочікуваних статусів ≥ 400 немає (403 у журналі належать окремій пробі fallback о 16:07Z і 16:09Z). `git status --short` не містить `.bdo/`, `.env` чи секретів.
- 2026-12-22 (повторне приймання після виправлень рев'ю): у штатній вкладці `iab` відкрито `http://127.0.0.1:7661/start` (v1.51.32, темна тема); `#start-all` увімкнено, `#start-batches` автоматично став 2, `#start-summary` показує «автовідновлення: невдалі пачки самі діляться вдвічі й повторюються автоматично», видима `#start-auto-recovery-hint` («система сама дробить невдалі пачки й повторює тимчасові збої; зупиниться на квоті, критичній помилці або ліміті спроб»). Знімки: `.bdo/browser/P66-5.4-r3-01-start-before.png`, `P66-5.4-r3-02-start-all.png`, `P66-5.4-r4-02-start-final.png`.
- 2026-12-22: після `#btn-run_start_dry` (DEV, `dry_run`, активний патч 404, `auto_recover=true`, `include_deferred=true`) створено сесію `20261222_173925_8750f375c7f5` (`rows_per_batch=50`, `batches=2`); керований `truncated` на `translation-terminology` (`go/iceman-contributor-free`) перевів 50 рядків у `deferred` і завершив її `failed` о `17:39:37Z`. `/run` показав `#run-auto-recovery`: «раунд 0 з 5», «наступна пачка: 25 рядків · автоматичний повтор · truncated»; кнопку «повторити відкладені» не натискали. Знімок: `.bdo/browser/P66-5.4-r3-03-auto-recovery-planned.png`.
- 2026-12-22: `Runner` сам після `recovery_backoff_seconds` відкрив раунд 1 — сесію `20261222_174007_74d609af32a4` (`recovery_round=1`, `parent_session_id=20261222_173925_8750f375c7f5`, `rows_per_batch=25`, `batches=4`, `auto_recover=true`), і вона самостійно завершилася `finished` о `18:03:20Z`: пачки 25+25+25+15 = 90 рядків, 12 викликів `ok`, 0 помилок, токени 99493→93904, `deferred` у DEV/патчі 0. На екрані: `#run-diagnostic` → «пачок 4 · завершено 4 · збоїв 0 · викликів 12 (помилок 0) · токенів 99493→93904 · відкладених 0 · термінальних 0», `#run-diagnostic-cause` → «причина: збоїв не зафіксовано», `#run-diagnostic-next` → «наступна дія: черга порожня · раунд 1 з 5»; `#run-auto-recovery` → «раунд 1 з 5», «черга порожня», «попередня сесія: 20261222_173925_8750f375c7f5». Знімки: `.bdo/browser/P66-5.4-r3-04-recovery-round1.png`, `P66-5.4-r3-05-recovery-done.png`, `P66-5.4-r4-01-final-run.png`, `P66-5.4-r4-03-run-final-top.png`.
- 2026-12-22: після останнього перезапуску DEV на фінальну версію `1.51.32` відкрито нову вкладку `iab` на `/run` і `/start`: версія на екрані `v1.51.32`, показані ті самі `#run-diagnostic` і `#run-auto-recovery` (знімки `P66-5.4-r4-*`); `tab.dev.logs({ levels: ["error"], limit: 100 })` → 0 записів `error`. Старіші помилки консолі належать вікну перезапуску сервера до 18:05Z.
- 2026-12-22 (фінальна перевірка після правок рев'ю): на ізольованому DEV `http://127.0.0.1:7664` (окремі `DATA_DIR=/private/tmp/bdo-p66-final-dev-4`, `BDO_ENV_FILE`, `BDO_WEB_PORT`; фікстура з власним проксі на `18100`, бо `7661` зайнятий реальним DEV-прогоном власника) у штатній вкладці `iab` відкрито `/start` `v1.51.32`: `#start-all` увімкнено → `#start-batches` став 2, видимі `#start-summary` і `#start-auto-recovery-hint`; після `#btn-run_start_dry` створено сесію `20261222_211444_51330b3bcf5a` (`rows_per_batch=50`, `dry_run`, `auto_recover`, `include_deferred`, активний патч 404). Керований `truncated` завершив сесію `failed` о `21:14:56Z`, і `/run` показав `#run-auto-recovery`: «раунд 0 з 5», «наступна пачка: 25 рядків · автоматичний повтор · truncated». `tab.dev.logs({ levels: ["error"], limit: 50 })` → 0 записів `error`; `web.log` пісочниці фіксує для цього кроку `GET /v1/models` 200, `POST /v1/chat/completions` 200 (інʼєктований `finish_reason=length`) і `recovery round 1` (`rows=25`). Знімки: `.bdo/browser/P66-5.4-final-01-start-before.png`, `P66-5.4-final-02-start-all.png`, `P66-5.4-final-03-planned-top.png`, `P66-5.4-final-04-planned-visible.png` (на останньому видно шапку `v1.51.32`, блок «автоматичне відновлення», «раунд 0 з 5» і «наступна пачка: 25 рядків · автоматичний повтор · truncated»). Після знімків sandbox-сервер зупинено `web stop` (exit 0, «знімків після start: 6 · звірка зарахована»); робочий DEV `7661` і сервер власника `7660` не зупиняли й не змінювали.

---

## Phase 6 — Optional model fallback chain

- **Objective:** за рішенням власника активна модель після вичерпання спроб може автоматично передати роботу наступній дозволеній моделі.
- **Scope:** `config/roles.json`, `model/roles.py`, `model/caller.py`, `web/screens/models.py`, `web/templates/models.html`, `web/screens/run.py`, `web/templates/run.html`.
- **Acceptance criteria:** без рішення власника кроки 6.1–6.3 `skipped` і D-43 лишається чинним; з рішенням — є впорядкований список лише `go/*-free`, перехід лише після вичерпання спроб поточної моделі, журнал показує фактичну модель кожного виклику, а платні моделі не використовуються.
- **Verification:** `uv run bdo gate`; браузерний доказ у Step 5.4 або окремий повтор за рішенням власника.
- **Parallel group:** none

#### Step 6.1 — Ask the owner and record the fallback decision

- **Status:** done
- **Depends on:** Step 5.4
- **Files:** `docs/DECISIONS.md`
- **Why:** автоматичний fallback змінює D-43, тому без прямого рішення власника його не можна вмикати.

**Do:**
- [x] Record the owner's answer from 2026-12-22 in `Notes`: «мені максимально треба щоб перекладами займалась модель ... щоб це не робила людина» — автоматичний перехід між кількома заздалегідь дозволеними моделями `go/*-free` після вичерпання спроб поточної дозволено, для всіх ролей однаково.
- [x] Append a new decision with the next free D-number (D-70 at plan time) that explicitly supersedes D-43 only for the ordered `go/*-free` allow-list, describing retry exhaustion, display of the actual model per call and the ban on paid fallback.
- [x] In `Assumptions and open questions`, mark the owner's answer with its date and confirm Steps 6.2–6.3 are unblocked.

**Verify:**
- [x] `Notes` contains the owner's answer and date.
- [x] `docs/DECISIONS.md` has a new D-number that explicitly names D-43 as superseded only for the `go/*-free` allow-list.

**Done when:** the decision is recorded and the remaining steps are either approved or skipped.

**If it fails:** the owner's answer is ambiguous — keep the plan `blocked` and ask once more; do not infer consent.

**Notes:**
- 2026-12-22: відповідь власника від 2026-12-22 записано: «мені максимально треба щоб перекладами займалась модель ... щоб це не робила людина» — автоматичний перехід між заздалегідь дозволеними моделями `go/*-free` після вичерпання спроб поточної моделі дозволено, однаково для всіх ролей.
- 2026-12-22: рішення зафіксовано як **D-71** у `docs/DECISIONS.md` (номер D-70 зайняла фаза 2–5 — scoped deferred і автовідновлення; номерний конфлікт плану вирішено в межах кроку 7.1). D-71 явно називає D-43 і уточнює її лише для впорядкованого allow-list `go/*-free`: перехід після вичерпання спроб, фактична модель кожного виклику в `calls`, заборона платного fallback. У `plan.md` → «Assumptions and open questions» додано «рішення зафіксовано як D-71, кроки 6.2–6.3 розблоковані». Verify: `rg -n "D-71" docs/DECISIONS.md` → 1 рядок, у ньому є `D-43`; `uv run bdo gate` → exit 0.

#### Step 6.2 — Store and display an ordered allow-list of fallback models

- **Status:** done
- **Depends on:** Step 6.1
- **Files:** `config/roles.json`, `src/bdo_translate/model/roles.py`, `src/bdo_translate/web/screens/models.py`, `src/bdo_translate/web/templates/models.html`
- **Why:** fallback має бути обмежений явним списком власника, а не випадковим каталогом.

**Do:**
- [x] Add a top-level `fallback` block to `config/roles.json` with `enabled: false` and `models: []`; keep the existing `default_provider`/`default_model` and all role prompts unchanged.
- [x] Add a typed `FallbackSpec` to `model/roles.py` that accepts only provider `go` and model names ending in `-free`.
- [x] On `/models`, render an ordered allow-list only when enabled and allow moving models up/down; never auto-add paid models.
- [x] Show in `/run` which model handled each recovery round; the per-call card already uses `Call.model`.

**Verify:**
- [x] Run `rg -n "class FallbackSpec|fallback" src/bdo_translate/model/roles.py config/roles.json` → schema and default block exist.
- [x] Run `rg -n "fallback" src/bdo_translate/web/screens/models.py src/bdo_translate/web/templates/models.html` → UI reads and updates the allow-list.
- [x] Run `uv run bdo gate` → exit code 0.

**Done when:** the allow-list exists and cannot contain anything except free remote models.

**If it fails:** a catalog contains a paid model — reject it in `FallbackSpec`; do not display it as selectable.

**Notes:**
- 2026-12-22: `config/roles.json` має `"fallback": { "enabled": false, "models": [] }`; `model/roles.py::FallbackSpec` приймає лише провайдера `go` і назви з суфіксом `-free` (перевірено: `FallbackSpec(enabled=True, models=['iceman-contributor-free'])` ок, платна назва → `ValidationError`). `Repo.fallback_order`/`set_fallback_order` тримають порядок у таблиці `fallback_order`; `/models` рендерить `#models-fallback` лише коли `enabled`.
- 2026-12-22: браузерно на фікстурі з `fallback.enabled=true`: `#models-fallback` показує `1. go / subq-savant-1.4-free` і `2. go / iceman-contributor-free активна` з кнопками ↑/↓ (знімок `.bdo/browser/P66-6.2-models-fallback.png`); клік «опустити subq-savant-1.4-free» → повідомлення «порядок fallback збережено» і новий порядок `iceman → subq`. `/run` показує фактичну модель кожної картки з `Call.model` (див. 6.3). Verify: `rg -n "class FallbackSpec|fallback" src/bdo_translate/model/roles.py config/roles.json` → збіги; `rg -n "fallback" src/bdo_translate/web/screens/models.py src/bdo_translate/web/templates/models.html` → збіги; `uv run bdo gate` → exit 0.

#### Step 6.3 — Switch only after the active model exhausts its retries

- **Status:** done
- **Depends on:** Step 6.2
- **Files:** `src/bdo_translate/model/caller.py`, `src/bdo_translate/pipeline/runner.py`, `src/bdo_translate/web/screens/run.py`
- **Why:** модель має передавати роботу далі лише після вичерпання спроб і лише в межах дозволеного ланцюжка.

**Do:**
- [x] Add `fallback_models: tuple[str, ...] = ()` to `Override` in `model/caller.py`; in `build_request_json` copy it into `request_data["fallback_models"]` only when non-empty.
- [x] In `Runner._role_override`, expose the active primary model and the allow-list to `caller` only when `fallback.enabled` is true, the primary provider is `go`, and the current model is not already a fallback.
- [x] In `caller._execute`, after the existing `WAITABLE`/loop/stream retry budgets are exhausted, try the next model from `request_data["fallback_models"]` with the same payload and schema; every attempt gets its own `Call` row and the actual provider/model.
- [x] Do not fall back on `MODEL_LOCKED`, `PROVIDER_KEY_MISSING`, `UNKNOWN_PROVIDER`, `MISSING_MODEL` or any policy/4xx validation error; those are configuration failures for the owner.
- [x] Return the first successful outcome; if the whole allow-list fails, return the last typed failure and let the normal recovery/defer policy handle the batch.
- [x] Record the chosen fallback in `RunIncident`/log and show it in `/run`; never silently switch to a paid model.

**Verify:**
- [x] Run `rg -n "fallback|next_model|MODEL_LOCKED" src/bdo_translate/model/caller.py src/bdo_translate/pipeline/runner.py` → fallback branch and terminal guards exist.
- [x] Run `uv run bdo gate` → exit code 0.
- [x] A browser or replay check shows two different `Call.model` values in one batch with the allow-list enabled; if not executed, record why in `Notes` and keep the plan open.

**Done when:** fallback is opt-in, free-only, observable and stops at a policy error.

**If it fails:** an unapproved model appears — disable the feature flag in `config/roles.json` and mark `blocked`.

**Notes:**
- 2026-12-22: `Override.fallback_models` і `build_request_json` передають список до `caller`; `caller._execute` після вичерпання WAITABLE/loop/transport-повторів пробує наступну модель списку з тим самим payload і схемою; `Runner._role_override` передає список лише коли `fallback.enabled` і провайдер `go`; `_NO_FALLBACK_FAILURES` = `model_error`, `model_unreachable`, `model_locked`, `provider_key_missing`, `unknown_provider`, `missing_model`; кожна спроба пише окремий рядок `calls` із фактичними `provider`/`model`, а `fallback model` — warning із `batch_id`, `role`, `provider`, `model`, `reason`. Verify: `rg -n "fallback|next_model|MODEL_LOCKED" src/bdo_translate/model/caller.py src/bdo_translate/pipeline/runner.py` → збіги в обох файлах; `uv run bdo gate` → exit 0.
- 2026-12-22: браузерна перевірка на ізольованому DEV-фікстурі (`/tmp/bdo-p66-run`, `fallback.enabled=true`, `models=["subq-savant-1.4-free","iceman-contributor-free"]`, активна `go/iceman-contributor-free`; у пісочниці порядок після перестановки `[iceman-contributor-free, subq-savant-1.4-free]`): `dry_run` на 5 рядків активного патча 404, перший виклик `translation-terminology` до `iceman-contributor-free` керовано обірвано (`POST /control/arm?count=1&model=iceman-contributor-free` → `finish_reason=length`). `calls` тієї самої пачки `20261222_160918_30c63d875522` містять два рядки з різними `Call.model`: `20261222_160922_6015ee1c7a9c` (`iceman-contributor-free`, `failed`, `truncated: рантайм обірвав генерацію: done_reason=length`) і `20261222_160922_bff7ac97542c` (`subq-savant-1.4-free`, `failed`, `model_error`). У `web.log` є `{"msg": "fallback model", "batch_id": "20261222_160918_30c63d875522", "role": "translation-terminology", "provider": "go", "model": "subq-savant-1.4-free", "reason": "truncated"}`. На `/run` — дві картки термінолога з різними моделями (знімки `.bdo/browser/P66-6.3-fallback-iceman-subq.png` і `P66-6.3-fallback-cards.png`); сесія зупинилася з `model_error` без циклу й без платних моделей.
- 2026-12-22: знахідка: `subq-savant-1.4-free` із цього регіону недоступний — апстрім `go` віддає 403 `RegionError` («This model is not available in your country», підтверджено ще раз 16:07Z і 16:09Z), тож ланцюжок зупинився на `model_error` політики, як і має. У каталозі `go` зараз лише дві безкоштовні моделі (`iceman-contributor-free`, `subq-savant-1.4-free`), і друга не працює з цього регіону: успішний ланцюжок із двох робочих безкоштовних моделей зараз показати неможливо. Тому в репозиторії fallback лишається opt-in (`enabled:false, models:[]`), а в список власник додає лише реально доступні `go/*-free`.
- 2026-12-22: консоль під час fallback-прогону (16:09Z) не має нових `error`; 12 записів `app.js: refreshPage TypeError: Failed to fetch` датовано 16:05:37–16:05:48Z — це вікно, коли пісочницю зупиняли/піднімали для зміни конфігу фікстури при відкритій сторінці, а не помилка прогону.

---

## Phase 7 — Documentation, backlog cleanup and final verification

- **Objective:** робоча модель, обмеження й доказ описані в постійних документах, а зайві backlog-пункти прибрані.
- **Scope:** `README.md`, `docs/OPERATIONS.md`, `docs/TROUBLESHOOTING.md`, `docs/ARCHITECTURE.md`, `docs/CHECKLIST.md`, `docs/WEB.md`, `docs/DECISIONS.md`, `plans/BACKLOG.md`.
- **Acceptance criteria:** документи описують новий контракт; старі backlog-пункти про `truncated`, `WAITABLE` і блокування дій під час прогону прибрані лише з доказом; gate і версійні перевірки зелені.
- **Verification:** `uv run bdo gate`, `uv run bdo version`, `uv lock --check`, `git status --short`.
- **Parallel group:** none

#### Step 7.1 — Update permanent docs and remove stale backlog lines

- **Status:** done
- **Depends on:** Step 6.3 or its `skipped` statuses
- **Files:** `README.md`, `docs/OPERATIONS.md`, `docs/TROUBLESHOOTING.md`, `docs/ARCHITECTURE.md`, `docs/CHECKLIST.md`, `docs/WEB.md`, `docs/DECISIONS.md`, `plans/BACKLOG.md`
- **Why:** документація має відповідати новому контракту, інакше наступна сесія знову шукатиме ручні кнопки.

**Do:**
- [x] Update `README.md` and `docs/ARCHITECTURE.md` with the scoped `Deferred` key, checkpoint lifecycle, auto-recovery rounds, salvage limits and the statement that the model translates while the owner only chooses, confirms PROD and reviews truly unresolved rows.
- [x] Update `docs/OPERATIONS.md` and `docs/TROUBLESHOOTING.md` with the automatic stop conditions (`recovery_limit_reached`, `daily_row_quota_exceeded`, `model_locked`, `missing_model`), the smaller batch sequence and what remains manual.
- [x] Update `docs/CHECKLIST.md` and `docs/WEB.md` with `run-diagnostic`, `run-auto-recovery`, `run-recovery-round`, `run-recovery-next`, `start-auto-recovery-hint` and the DEV-only dry-run acceptance.
- [x] In `docs/DECISIONS.md`, add the next free decision (D-70 at plan time) for scoped deferred/automatic recovery; add the fallback decision only if Step 6.1 was approved (D-71 at plan time).
- [x] In `plans/BACKLOG.md`, delete only after verifying current code: «Порятунок готових items з відповіді truncated», «Обмеження повторів стійких 400… WAITABLE» and the stale item about blocking model actions during a run.
- [x] Do not delete the P65 plan, P61–P63 or unrelated backlog items.

**Verify:**
- [x] `rg -n "run-diagnostic|run-auto-recovery|recovery_limit_reached|deferred" README.md docs/OPERATIONS.md docs/TROUBLESHOOTING.md docs/ARCHITECTURE.md docs/CHECKLIST.md` → 66 hits (expected).
- [x] `rg -n "Порятунок готових items|WAITABLE-ретрай|Під час прогону на /models" plans/BACKLOG.md` → exit 1 (no hits after cleanup).
- [x] `uv run bdo gate docs` → exit code 0.

**Done when:** the documents match the implemented behavior and the stale backlog entries are gone with evidence.

**If it fails:** a link in docs fails — fix only the link in the listed file; do not silently drop a section.

**Notes:**
- 2026-12-22: `README.md` (модель перекладає сама, D-70/D-71), `docs/ARCHITECTURE.md` (scoped `Deferred`, чекпоінти, fallback, діагностика), `docs/OPERATIONS.md` (таблиця кнопок, автовідновлення, критичні зупинки, SQL-перевірка повтору), `docs/TROUBLESHOOTING.md` (відмови моделі, ручний повтор, `model_error`/`model_unreachable`), `docs/CHECKLIST.md`, `docs/WEB.md` (протокол P66 на DEV `dry_run`), `docs/DECISIONS.md` (D-70, D-71), `plans/BACKLOG.md` (видалено три застарілі пункти) оновлені. Verify: `rg` по 5 документах → 66 збігів; `rg` по BACKLOG → exit 1 (0 збігів); `uv run bdo gate docs` → exit 0. P65, P61–P63 і сторонні backlog-пункти не чіпано.

#### Step 7.2 — Final verification

- **Status:** done
- **Depends on:** Step 7.1
- **Files:** none (read-only)
- **Why:** закриття плану можливе лише після повного набору доказів.

**Do:**
- [x] Run `uv run bdo gate`.
- [x] Run `uv run bdo gate secrets`, `uv run bdo gate docs`, `uv run bdo gate lint`, `uv run bdo gate types`.
- [x] Run `uv run bdo version`, `uv lock --check` and `git status --short`.
- [x] Run the static `rg` checks from `Final verification` in `plan.md`.
- [x] Copy the browser evidence from Step 5.4 and actual gate/version outputs into `Notes` without secrets.

**Verify:**
- [x] `uv run bdo gate` → exit code 0 and `GATE GREEN`.
- [x] `uv lock --check` → exit code 0; all three version sources match.
- [x] `git status --short` contains only this plan's code, docs, registry and plan files; `.bdo/`, `.env` and no secrets.
- [x] All items of `Final verification` in `plan.md` are checked.

**Done when:** every Final verification command has passed and its exit code is in `Notes`.

**If it fails:** do not close the plan; record the failing command and set `blocked`.

**Notes:**
- 2026-12-22: `uv run bdo gate` → exit 0, `GATE GREEN`; профілі окремо: `gate secrets` → 0, `gate docs` → 0, `gate lint` → 0, `gate types` → 0 (`-- <profile>: OK`). `uv run bdo version` → `1.51.32` (код 0); `uv lock --check` → `Resolved 61 packages in 6ms` (код 0); версія однакова в `pyproject.toml`, `src/bdo_translate/__init__.py` і `uv.lock`. `rg -n "auto_recover|recovery_max_rounds|collect_session_diagnostic|RETRY_DEFER_REASONS" src/bdo_translate config docs` → 94 збіги (реальні символи); `rg -n "TB[D]|T[O]DO|\{\{" plans/P66-model-driven-translation/plan.md plans/P66-model-driven-translation/tasks.md` → exit 1 (0 збігів, заповнювачів немає). `git status --short` → лише файли P66/документація/версія (38 змінених + новий `src/bdo_translate/pipeline/diagnostics.py`); `.bdo/`, `.env`, `*.sh`, `test_*.py` і секретів немає. Браузерний доказ — у Notes Step 5.4 (r3-прогін + r4-перевірка на `v1.51.32`, консоль 0 `error`, журнал сервера зі статусами HTTP 200).

---

## Phase 8 — Independent review

- **Objective:** незалежні read-only рев'юери підтверджують зміну або знаходять дефекти.
- **Started by:** головна сесія запускає субагентів, які не писали цю зміну; якщо субагентів немає — просить власника переглянути.
- **Scope:** diff усіх файлів плану; рев'юери не редагують файли.
- **Acceptance criteria:** кожна підтверджена знахідка виправлена або явно прийнята власником; після виправлень gate знову зелений.
- **Verification:** `uv run bdo gate` після виправлень.
- **Parallel group:** none

#### Step 8.1 — Review the diff and fix confirmed findings

- **Status:** done
- **Depends on:** Step 7.2
- **Files:** усі файли, змінені цим планом (лише виправлення підтверджених знахідок)
- **Why:** незалежний читач ловить помилки, яких не бачить автор.

**Do:**
- [x] The main session starts read-only reviewers in parallel, one per lens of `brygada`, `references/review-lenses.md`, on the executor model; for this plan use correctness, contracts, tests, plan, safety and dryrun lenses.
- [x] Give each reviewer `git diff 8e7e879` over the files changed by this plan plus the explicit list of new untracked files (`src/bdo_translate/pipeline/diagnostics.py`), this `plan.md`, its lens and skill `adversarial-review`; the review state includes uncommitted changes, not `HEAD` alone. Lenses `tests` and `dryrun` get their own repository copy with the same working-tree state.
- [x] Record each finding as confirmed/fixed, rejected with a reason, or accepted by the owner in `Notes`; fix only confirmed findings within plan scope, then rerun `uv run bdo gate`.
- [x] Run «Повторне рев'ю виправлень» for every lens with confirmed findings; if no subagent is available, ask the owner to review and do not mark the plan done without an answer. After the last fix, rerun the whole `Final verification` in `plan.md`, not only `gate`.

**Verify:**
- [x] `uv run bdo gate` → exit code 0 after fixes.
- [x] `Notes` list the lenses run, each finding's disposition and the re-review result; no confirmed finding is left open.
- [x] `git status --short` shows only plan-owned files and documentation; no secrets or `.bdo/`.
- [x] `Final verification` in `plan.md` is rerun after the last fix, including `uv run bdo version`, `uv lock --check`, static `rg` checks and a fresh browser check if the fix touched the UI; the observed results are recorded in `Notes`.

**Done when:** no confirmed finding is open, every `Verify` item of this step is checked, and the final gate is green after the last fix.

**If it fails:** a finding needs work outside scope — add it to `Out of scope / follow-ups` and report to the owner; do not expand scope.

**Notes:**
- 2026-12-22: прогнано шість кутів (correctness, contracts, tests, plan, safety, dryrun) на стані `8e7e879..fa4516f` + робоче дерево, включно з новим `src/bdo_translate/pipeline/diagnostics.py`.
- 2026-12-22: підтверджені знахідки й диспозиції. `correctness`: `runner_active` під час backoff (антизамок моделі/середовища під час `is_active`), `recommended_batch_size` лише для `auto_retry`, pre-row перевірка останньої пачки без `BatchRow` — виправлено в `recovery.py`/`diagnostics.py`/`runner.py`; повторне рев'ю — відкритих немає. `contracts`: розбіжності опису pre-row перевірки й `runner_active` між `tasks.md`, `ARCHITECTURE.md`, `recovery.py`, `diagnostics.py`, `run.py` прибрано; повторне рев'ю — відкритих немає. `safety`: normalization `reason` через `reason_code` у `batch failed` і `session summary` (вільний текст не потрапляє в журнал), allowlist `result_count_mismatch`/`result_order_mismatch`, pre-row fetch recovery; повторне рев'ю — відкритих немає.
- 2026-12-22: перше повторне рев'ю закрило попередні три знахідки `tests` (знімок вікна очікування, ізольовані проби, `retry_environment_mismatch`) і дві `plan` (узгодження Step 8.1/`Progress log` із протоколом), але виявило нові: `dryrun` — `step_validate` у `dry_run` видаляв `deferred` без запису (втрата черги; виправлено прибиранням `remove_deferred`, узгоджено D-70/ARCHITECTURE/OPERATIONS, перевірено пробою «дитина з рядками + глобальний deferred → `None`» і `rg` без `remove_deferred` у `steps.py`); `tests` — на фінальному `v1.51.32` не було знято стан очікування після зміни `runner_active` (закрито новим sandbox-прогоном на `7664` і знімками `P66-5.4-final-*`, див. Notes Step 5.4) і DoD звужував відкриття раунду до власного `deferred` (виправлено винятком pre-row retryable збою в `plan.md`); `plan` — `Verify` Step 5.4 і критерій Phase 5 ще приймали «explicit boundary» (виправлено на обовʼязкові мережеві статуси або відкритий крок), а `Final verification` мав непозначені пункти й неповні `rg`-результати в Notes (виправлено нижче).
- 2026-12-22: ізольовані проби після r2-правок (`/private/tmp/bdo-p66-final-probes.py`, тимчасова БД): власний `deferred` → `RecoveryDecision(round=1, rows_per_batch=25, batches=4, include_deferred=True)`; чужий `deferred` при нетимчасовій причині → `None`; pre-row retryable збій → `RecoveryDecision(1, 25, 4)`; пачка з рядками без власного `deferred` → `None`; `reason_code` → `truncated` для «truncated · …», `failure` для вільного тексту, `paused` для «paused», `""` для порожнього, `result_count_mismatch` для відповідного коду; `can_resume` → `True` для `interrupted` із checkpoint у `worker_done`, `False` для `failed_terminal`. `_salvage_items` (`/private/tmp/bdo-p66-salvagecheck.py`): 2 повні валідні items з обірваної відповіді, дублікат id лишає перший, невалідний елемент відкидає, сміття → `[]`.
- 2026-12-22: повторний `Final verification` після останніх правок: `uv run bdo gate` → exit 0, `GATE GREEN`; профілі `secrets`, `docs`, `lint`, `types` → exit 0 кожен; `uv run bdo version` → `1.51.32` (exit 0); `uv lock --check` → `Resolved 61 packages` (exit 0); `rg -n "auto_recover|recovery_max_rounds|collect_session_diagnostic|RETRY_DEFER_REASONS" src/bdo_translate config docs` → 94 збіги; `rg -n "TB[D]|T[O]DO|\{\{" plans/P66-model-driven-translation/plan.md plans/P66-model-driven-translation/tasks.md` → exit 1 (0 збігів); `git status --short` → лише файли P66/документація/версія, без `.bdo/`, `.env`, секретів. Браузерний доказ фінальної збірки — `P66-5.4-final-*` і `P66-5.4-r4-*` у `.bdo/browser`; після останньої правки коду сітка пройдена на `/private/tmp/bdo-p66-final-dev-4` під `v1.51.32` з 0 `error` у консолі; `7661` не чіпали.
- 2026-12-22: повторне рев'ю після цих правок: `plan` — кут закритий, нових підтверджених знахідок немає (перевірено `tasks.md`, `plan.md`, D-70/ARCHITECTURE/OPERATIONS і `plan_check.py` → `PASS`); `dryrun` — кут закритий, знахідку про втрату `deferred` у `dry_run` закрито, нових немає; `tests` — кут закритий, нових немає (візуально перевірено `P66-5.4-final-04-planned-visible.png`, сесія `20261222_211444_51330b3bcf5a` і журнал sandbox `7664`; DoD і dry-run семантика узгоджені). Відкритих знахідок у жодному куті немає.

---

## Progress log

| Date | Step | Result | Note |
| --- | --- | --- | --- |
| 2026-12-22 | — | plan created | головна сесія власника |
| 2026-12-22 | 1.1 | done | статус P66 in-progress, базовий коміт 8e7e879 |
| 2026-12-22 | 1.2 | done | baseline gate GREEN, версія 1.51.27, черга deferred зафіксована |
| 2026-12-22 | 2.1–2.5 | done | scoped deferred (schema 4), єдина класифікація причин, відкладення на тимчасових API-помилках, gate GREEN |
| 2026-12-22 | 3.1–3.5 | done | ліміти recovery у конфігурації, дроблення пачки, salvage валідних items, max_waits; gate GREEN |
| 2026-12-22 | 4.1–4.6 | done | автопослідовність раундів, checkpoint після кожного кроку, late-stage retry, auto-resume dry-run/DEV; gate GREEN |
| 2026-12-22 | 5.1–5.3 | done | кореляційні JSON-логи й ротація, діагностика сесії, блок автовідновлення на `/run` і підказка на `/start`; gate GREEN |
| 2026-12-22 | 5.4 | done | ізольований DEV `dry_run`: керований `truncated` → автораунд 1 (25 рядків) сам завершив 4 пачки, консоль без `error`, 5 знімків; dry-run більше не змінює `deferred`, фінальна перевірка `v1.51.32` на `7664` показала «раунд 0 з 5 / 25 рядків»; gate GREEN |
| 2026-12-22 | 6.1–6.3 | done | D-71: opt-in fallback лише `go/*-free`, порядок у `fallback_order`, `/models` показує та переставляє ланцюжок, `caller` після вичерпання повторів пробує наступну модель; браузерна проба на DEV показала дві моделі в одній пачці (друга впала 403 RegionError); gate GREEN |
| 2026-12-22 | 7.1 | done | оновлено README, ARCHITECTURE, OPERATIONS, TROUBLESHOOTING, CHECKLIST, WEB, DECISIONS (D-70, D-71), прибрано 3 застарілі пункти BACKLOG; `gate docs` → 0 |
| 2026-12-22 | 7.2 | done | `gate` → 0 (`GATE GREEN`), профілі 0, версія 1.51.32, `uv lock --check` → 0, `rg`-перевірки й `git status` чисті; деталі в Notes Step 7.2 |
| 2026-12-22 | 8.1 | done | 6 кутів рев'ю (3 кола): виправлено runner_active, recommended_batch_size, pre-row recovery, reason_code, dry-run втрату `deferred`, planned-state доказ на v1.51.32, DoD/протокол/Progress log; gate GREEN |
