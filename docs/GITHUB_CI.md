# GitHub Actions CI

Workflows live in [`.github/workflows/`](../.github/workflows):

| Workflow | What it runs |
|---|---|
| `python-tests.yml` → `test` job | `pytest tests -q --ignore=tests/webapp --dist=worksteal -n auto --timeout=240 --timeout-method=thread --durations=20` (engine) |
| `python-tests.yml` → `webapp` job | `pytest n20-webapp/tests/webapp -q --dist=worksteal -n 1` |
| `js-tests.yml` | `npx jest` in `n20-webapp/` |

## Private submodules

Both CI jobs check out the private submodules (`n20-webapp`, `user_levels`)
with the composite action [`.github/actions/submodule-checkout/`](../.github/actions/submodule-checkout/action.yml),
which uses **per-repo read-only SSH deploy keys** stored as secrets:

- `N20_WEBAPP_SSH_KEY` → `jedld/n20-webapp` deploy key (read-only)
- `N20_CAMPAIGNS_SSH_KEY` → `jedld/n20-campaigns` deploy key (read-only)

Deploy keys are added under *Settings → Deploy keys* of each submodule repo.
A single account-wide key is deliberately not used (read-only blast radius per repo).
`user_levels` additionally runs `git lfs install && git -C user_levels lfs pull`
(campaign audio).

## Fork PRs and secrets (`pull_request_target`)

GitHub only passes repository **secrets** to a workflow run when the run has
the base repo's context. With the plain `pull_request` trigger, runs from
**forked** repositories receive only `GITHUB_TOKEN`, so the composite
submodule-checkout action wrote an **empty** SSH key
(`printf '%s\n' "" > ~/.ssh/id_n20_webapp`) and every job failed with
`Load key ...: error in libcrypto` at the first `git submodule` command
(see PR #25's CI run).

Both workflows therefore use the **`pull_request_target`** trigger:

- the run executes in the base repo's context and gets the deploy-key
  secrets even for fork PRs;
- `actions/checkout@v4` must pin `ref: ${{ github.event.pull_request.head.sha || github.ref }}`
  — under `pull_request_target` the default checkout is the **base** branch,
  and without the `ref` the tests would run the wrong code;
- push-event runs are unchanged (`github.event.pull_request` is absent, so
  `github.ref` is the pushed branch).

Trade-off (standard for private-repo submodules): PR code runs with access
to the secrets and can write workflow status. This repo is private and PRs
come from trusted collaborators (or the maintainer via a base-repo branch),
so unvetted-fork exposure is not a concern; the deploy keys are read-only.
`pull-requests: write` is deliberately not requested — CI only needs the
checkout and the secrets.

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

Note: Actions minutes on the **private** `n20-webapp` repo draw on the
account's paid/spending-limit plan. If payments fail or the spending limit
is hit, jobs fail in seconds with **zero steps** and the annotation
"The job was not started because recent account payments have failed or
your spending limit needs to be increased" — that is a billing condition
(*Settings → Billing and plans*), not a workflow bug. The public engine
repo's `webapp` job still covers the same test suite on free public minutes.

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
