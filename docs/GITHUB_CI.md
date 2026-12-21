# GitHub Actions CI

Workflows live in [`.github/workflows/`](../.github/workflows):

| Workflow | What it runs |
|---|---|
| `python-tests.yml` → `test` job on upstream `push` | `pytest tests -q --ignore=tests/webapp --dist=worksteal -n auto --timeout=240 --timeout-method=thread --durations=20` (full engine suite) |
| `python-tests.yml` → `test` job on `pull_request` or a fork | public engine subset listed in the workflow; no campaign checkout |
| `python-tests.yml` → `webapp` job | `pytest n20-webapp/tests/webapp -q --dist=worksteal -n 1` on upstream `push` only |
| `js-tests.yml` | `npx jest` in `n20-webapp/` |

## Submodules

`jedld/natural_20.py` and `jedld/n20-webapp` are public. `user_levels`
(`jedld/n20-campaigns`) stays private.

Upstream **push** jobs check out both submodules with the composite action
[`.github/actions/submodule-checkout/`](../.github/actions/submodule-checkout/action.yml),
which uses **per-repo read-only SSH deploy keys** stored as secrets:

- `N20_WEBAPP_SSH_KEY` → `jedld/n20-webapp` deploy key (read-only)
- `N20_CAMPAIGNS_SSH_KEY` → `jedld/n20-campaigns` deploy key (read-only)

Deploy keys are added under *Settings → Deploy keys* of each submodule repo.
A single account-wide key is deliberately not used (read-only blast radius per repo).
`user_levels` additionally runs `git lfs install && git -C user_levels lfs pull`
(campaign audio).

## Pull requests and public checks

GitHub now blocks `pull_request_target` on public repositories by default, so
those runs failed at startup before a runner began. Both workflows use the
plain **`pull_request`** trigger with `permissions: contents: read` and
`persist-credentials: false`.

PR runs and pushes to forks do **not** receive the deploy-key secrets, and
they never check out `user_levels`. The JS job fetches the pinned public
`n20-webapp` gitlink over HTTPS. The Python job runs a public engine subset
that only needs `templates/` and `tests/fixtures`. Upstream pushes keep the
full engine and webapp suites, including the private campaigns.

This keeps untrusted PR code away from the campaign deploy key. The public
subset is intentionally smaller than the push suite; campaign-backed failures
still show up on the next upstream push.

## Standalone `n20-webapp` repo CI

The `n20-webapp` repo runs its own `python-tests.yml` / `js-tests.yml`
(the engine repo's `webapp` job above is the same suite from the monorepo
side). Both standalone workflows **reproduce the monorepo layout** instead
of checking this repo out at the workspace root:

- the **public engine** (`jedld/natural_20.py`, default token; override via
  the `NATURAL20_ENGINE_REPO` Actions variable) is checked out into
  `natural_20.py/` **first**, and
- this repo is checked out into `natural_20.py/n20-webapp/`, and
- the **private campaigns repo** into `natural_20.py/user_levels/` via its
  own read-only deploy key secret `N20_CAMPAIGNS_SSH_KEY` (a *separate* key
  from the engine repo's secret of the same name; LFS enabled).

Tests then run exactly like the parent repo's jobs (`pytest
n20-webapp/tests/webapp` with CWD = `natural_20.py/`, `TEMPLATE_DIR`
pointed at the engine `templates/`; `npm ci && npm run ci:test` in
`natural_20.py/n20-webapp/`). This matters because `tests/webapp` modules
resolve engine fixtures and campaigns several ways: cwd-relative
(`Session(root_path='tests/fixtures')`, `Session(root_path='templates')`,
`Session(root_path='user_levels/wild_sheep_chase')`) **and**
`dirname(tests/webapp/x.py)/../../..` (the parent of the webapp root, which
in a monorepo checkout is the engine root). A flat standalone checkout
breaks all of these at once: the engine `tests/fixtures` and `templates/`
are missing, and the webapp's own `templates/` (Jinja) and `user_levels/`
shadow the engine-root detection in `test_campaign_config` and
`campaign_config.py`. `path_compute.test.js` likewise probes
`../../../tests/fixtures/path_compute_vectors.json` from
`webapp/static/`. If the campaigns checkout is missing,
`test_entity_rag_handler`, `test_stack_path_resolution`, `test_legendary_phase`
and friends fail (only `test_approach_through_door` and `test_campaign_config`
guard with skips).

Note: `n20-webapp` is public, so its standalone workflows use public Actions
minutes. The engine repo's `webapp` job still covers the same test suite from
the monorepo side on upstream pushes.

## Engine job sizing

The engine suite is wide (~2700 tests, no single test over ~60 s) and GitHub
runner speed varies a lot between runs: pytest wall time has ranged from
~31 min to ~47 min on the 4-vCPU `ubuntu-latest` runners. For that reason:

- The job runs with **60 min** `timeout-minutes` (observed worst case + margin).
- `OMP_NUM_THREADS`/`OPENBLAS_NUM_THREADS`/`MKL_NUM_THREADS`/`NUMEXPR_NUM_THREADS`
  are pinned to `1`: without it, each of the 4 xdist workers spawns a
  multi-threaded OpenBLAS pool and the thread pools thrash the 4 vCPUs
  (~25% wall-time cut locally when pinned).
- `pytest-timeout` is in `requirements.txt` and the run passes
  `--timeout=240 --timeout-method=thread --durations=20`, so a pathologically
  slow test fails **by name with a traceback** instead of silently burning the
  whole job timeout, and the slowest tests are listed on completion.

## Webapp job / env determinism

CI runners have no `n20-webapp/webapp/.env`, while developer machines do
(`webapp/app.py` calls `load_dotenv` at import). The test harness pins the
relevant differences in `n20-webapp/tests/webapp/conftest.py`:

- `TTS_ENABLED=1` is set before the per-test env snapshot: the committed
  route-inventory / endpoint-name baselines include the `tts.*` routes, and
  `webapp.app` only registers the TTS blueprint when the flag is set at
  *import* time (a parity test setting it later is too late — other modules
  already imported the app). `TTS_PROVIDER`/`TTS_DEVICE` stay unpinned;
  `app.py` already defaults to the mock provider/cpu and `test_tts_manager`
  asserts those library defaults.
- The `conftest` snapshots the shell env before any test module import and
  restores it around every test, so a local `.env` cannot leak into tests.
- `test_cosyvoice_provider` skips its reference-audio test when
  `third_party/CosyVoice` is not checked out: that checkout is a **local,
  untracked** directory (not in git), so clean CI runners never have it.

Related docs: `GITLAB_CI.md` (legacy self-hosted GitLab pipeline),
`WEBAPP_BLUEPRINTS.md` (parity harness + `scripts/generate_baseline_artifacts.py`).
