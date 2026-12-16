---
name: omero-biomero-dev
description: Development runbook for the OMERO.biomero Django and React web plugin. Use when changing omero_biomero views, URLs, templates, settings, or tests; changing webapp React components, BlueprintJS/Tailwind UI, API calls, polling, state, or generated frontend assets; adding database-backed monitoring; updating configuration or deployment surfaces; or debugging OMERO.biomero integration with BIOMERO importer and converter services. Also use when drafting component release notes.
---

# OMERO.biomero Development

Read the [shared NL-BIOMERO engineering rules](https://github.com/NL-BioImaging/NL-BIOMERO/blob/master/.agents/skills/nl-biomero-engineering/SKILL.md)
first; they cover branches, pull requests, review, agent guidance and local
checkouts, and apply here. This skill adds only OMERO.biomero specifics.

Work from the repository root, the directory containing `.agents`. Inspect the
current branch, `git status`, and the nearest related implementation and tests
before editing. Match local conventions and make the smallest coherent change;
do not reformat or rewrite unrelated code.

Preserve supported APIs, configuration and deployment compatibility. Correct
faulty behavior by default; do not make a bug fix opt-in merely to preserve the
bug. Feature gates are for optional capabilities, not a substitute for testing
fixes in existing environments. Treat generated frontend bundles as
tracked deployment artifacts: frontend source and its production bundle must be
committed and published together.

## Workflow

1. Trace the behavior end to end: React caller, shared state/API service,
   Django URL/view, database or OMERO gateway access, tests, and deployment
   configuration.
2. Write a focused regression or behavior test and observe it fail when
   practical. If implementation and tests must be batched, temporarily disable
   the new behavior to prove the positive test goes red, then restore it.
3. Implement using the nearest established pattern. Extract shared code only
   when behavior genuinely repeats.
4. Run the narrowest useful checks while iterating. Read the repository
   README's Testing section before choosing commands. For a direct
   default-branch push or release, include its documented `python manage.py
   test` run; on a pull-request branch, focused backend tests may be followed by
   a prompt push so GitHub performs the full suite. For React behavior, run the
   focused `yarn test` selection described by the frontend reference.
5. Run Python installation and tests through the repository-local `venv`.
   Install the editable package and test requirements into that environment
   when imports are missing; never fall back to bare `python` or `pip`.
6. During local-only work, including local commits, do not start a competing
   frontend watcher, invoke `clear-assets` directly, or produce a release build;
   preserve the developer's watch/dev output. When the task includes pushing
   frontend changes, run `corepack yarn build` from `webapp` immediately before
   the final commit and push, verify the generated manifest and assets, and
   include them in the published commit. Do not publish frontend source with a
   stale bundle. Inspect the complete diff and run `git diff --check`.
7. During merges, treat conflicts under the generated frontend asset directory
   as disposable output, not source to reconcile manually. Resolve the actual
   frontend source first and choose either side's generated files only as needed
   to clear Git's conflicts. From the resulting merged source, run
   `corepack yarn build` in `webapp` and replace the chosen artifacts with that
   fresh output. Commit the regenerated assets in the merge commit or an
   immediate follow-up, and push the merge and asset update together.

## Reference Routing

Read only the references needed for the task:

- [references/frontend.md](references/frontend.md): React state and effects,
  BlueprintJS/Tailwind conventions, reusable UI, polling, accessibility,
  frontend tests, lint, and watcher-owned assets.
- [references/django-api-testing.md](references/django-api-testing.md): Django
  and OMERO view patterns, authentication and authorization, safe APIs and SQL,
  backend tests, and CI verification.
- [references/config-and-deployment.md](references/config-and-deployment.md):
  configuration/admin UI consistency, templates, dependencies, generated
  assets, and sibling deployment repositories.
- [references/importer-converter-debug.md](references/importer-converter-debug.md):
  Docker/Podman importer-converter debugging, logs, OMERO database checks, and
  physical-unit registration pitfalls.

## Documentation placement

Keep detailed administrator settings in NL-BIOMERO's dedicated admin guide.
The component README should give a short overview and link there, rather than
accumulating a new option-by-option manual for each feature.

General guides describe normal behavior, usage and configuration for their
intended audience. Explain deployment prerequisites in setup/admin guides when
needed to operate the product. Put version-to-version upgrade or migration
steps in dedicated upgrade documentation, and release-specific changes in
release notes. Keep investigation history, validation plans, PR dependencies
and release coordination in PRs or maintainer records. An unreleased feature
does not need an invented upgrade narrative; a bug fix does not automatically
need a new compatibility section in the user guide.

## Core Rules

- `[UI]` settings are OMERO.biomero defaults and preferences. Resolve them here
  before launch and pass normal typed OMERO script inputs, using keys from
  `biomero.constants`. Scripts and core must not read UI policy themselves.
  Preserve an explicitly supplied input, including `False`, rather than
  overwriting it with the UI default. Direct script calls retain their own
  declared defaults independently of the web configuration.
- Prefer BlueprintJS components, then existing Tailwind utilities. Add custom
  CSS only when neither expresses the required behavior.
- Keep feature-local state local. Put data in `AppContext` only when multiple
  independent consumers require the same source of truth.
- Treat effect dependencies, cleanup, request cancellation, stale responses,
  overlapping polling, inactive tabs, document visibility, stable keys, and
  loading/error/empty states as mandatory review points.
- Require authentication on plugin APIs and derive user scope from the OMERO
  connection, never from client-supplied identity. Validate inputs, parameterize
  SQL, preserve CSRF handling, encode generated links, and keep secrets and raw
  infrastructure errors out of responses.
- Every screen and API serves regular group members as well as admins; only
  admin-configuration views are admin-only. `admin_config` gives non-admins
  only the allowlisted settings (`USER_VISIBLE_UPLOADER_KEYS` and
  `USER_VISIBLE_UI_KEYS` in `admin_views.py`). When a feature reads a new
  setting in the frontend, decide whether users need it and add it to the
  allowlist; never add hosts, paths, SSH or credentials. Enforce every admin
  limit (batch size, allowed workflows, groups) on the server as well as in
  the browser. Tests cover the feature as a non-admin, not only as an admin.
- Reuse constants, API helpers, components, and derived state rather than
  duplicating values. Do not add global state merely to avoid passing a prop.
- Every admin setting needs an accurate Runtime or Slurm Init indicator, either
  on its label or a homogeneous group heading. Mixed sections must show both
  indicators and classify their fields/subgroups individually. Trace when the
  backend reads or installs the setting; do not classify from its section name.
  Keep hover explanations and NL-BIOMERO admin docs aligned. Runtime means new
  runs/requests after saving, not changes to an already running job. See the
  configuration reference for helper-image and deployment prerequisites.

## Release notes

Before drafting a stable or beta release body, read the current
[shared component release-note guide](https://github.com/NL-BioImaging/NL-BIOMERO/blob/master/.agents/skills/omero-biomero-expert/references/component-release-notes.md).
Keep the format in that single source; do not copy it into this repository.
