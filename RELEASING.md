# Releasing Sonarr Analyzer

A release is a tag `vX.Y.Z` on `main`. Pushing the tag runs `.github/workflows/release.yml`, which builds and publishes everything; nobody pushes images by hand. The website's docs for the release go out right after it (see [Website](#website)).

## Versions

[Semantic versioning](https://semver.org). The people who depend on a version are self-hosters (the Docker image, `docker-compose.yml`, environment variables, the data volume) and the mobile apps (the API).

| Bump | When | Examples |
|---|---|---|
| **Patch** `0.7.2 → 0.7.3` | Fixes only. Nothing a user has to learn or change | A wrong label, a contrast fix, a crash, a security fix with no behaviour change |
| **Minor** `0.7.3 → 0.8.0` | New features, or behaviour a user will notice. Upgrading needs no action | A new Dashboard figure or warning, a reordered metric strip, a new optional env var, an additive API field |
| **Major** `0.x → 1.0`, later `1.x → 2.0` | Upgrading needs action, or something stops working | A renamed or removed env var, a data migration that can't be opened by the previous version, a removed page, an API change the apps can't read |

- **When unsure, take the bigger bump.** A surprise minor is cheaper than a user surprised by a patch.
- **While on 0.x**, minor releases may still need small upgrade steps. Every one of them goes in the release's *Upgrade notes*.
- **The mobile API has its own contract version**, `api_version` in `/api/v1/health`. A change the apps can't read bumps it and the app's major version together. Additive fields don't.
- **Database migrations only add.** A version must keep opening a database migrated by the next one (see `MIGRATIONS` in `storage.py` and `auth.py`), so going back to the previous tag stays possible.

## While developing: the changelog

Every user-visible change adds its entry to `CHANGELOG.md` under `## Unreleased`, **in the same PR as the change**. Group entries as Added / Changed / Fixed / Security / Deprecated / Removed, and write them for users: what changed for them and why, not which function moved.

```markdown
## Unreleased

### Changed
- 🔄 The Dashboard leads with the decision: …
```

## Cutting a release

1. **Pick the version** from the entries under `## Unreleased`, with the table above.
2. **Release PR**, titled `Version X.Y.Z`, from a branch `release/vX.Y.Z`:
   - `sonarr_analyzer/__init__.py`: `__version__ = "X.Y.Z"`.
   - `CHANGELOG.md`: rename `## Unreleased` to `## vX.Y.Z (YYYY-MM-DD)`. For a minor or major release, add a `> Upgrading from …` line if anything needs doing.
   - Any version strings the tests pin (`git grep -n "<old version>"`).
   - If the README changed since the last release, plan the Docker Hub description update (step 6).
3. **CI green, then merge.** `main` is protected: it only accepts PRs with `lint`, `test`, `audit` and `docker` passing.
4. **Tag the merge commit on `main`** and push the tag:
   ```bash
   git switch main && git pull
   git tag -a vX.Y.Z -m "Version X.Y.Z"
   git push origin vX.Y.Z
   ```
5. **Watch the Release workflow** (`gh run watch`). It runs CI again on the tagged commit, then:
   - checks the tag is on `main`, matches `__version__` and has a `## vX.Y.Z (` changelog section;
   - builds amd64 + arm64 and pushes `martitoci/sonarr-analyzer:vX.Y.Z`;
   - smoke-tests the published image over http and https (web app, API, scheduler);
   - only then moves `latest` to it and creates the GitHub release from the changelog section.

   If any step fails, `latest` and the GitHub release stay as they were. Fix it in a PR, delete the tag (`git push --delete origin vX.Y.Z && git tag -d vX.Y.Z`) and tag again.
6. **Check what users get:**
   - `docker buildx imagetools inspect martitoci/sonarr-analyzer:latest` shows the same digest as `:vX.Y.Z`;
   - the GitHub release has the right notes;
   - if the README changed, upload it as the Docker Hub description, with relative links made absolute.
7. **Website**: publish the release's docs (below).
8. **Public demo** (https://demo.sonarr-analyzer.dev): move it to the new image, pinned by its multi-arch digest, then open it and check it shows the example data. The steps are in the maintainer's private demos-server notes, not in this repo.

## Website

The site (`sonarr-analyzer-web`, https://sonarr-analyzer.dev) has no version of its own: it deploys every merge to its `main`. Docs for a release are prepared in a PR during development and **merged only after the GitHub release exists**, so the site never describes a version nobody can install. Its [RELEASING.md](https://github.com/chmedinap/sonarr-analyzer-web/blob/main/RELEASING.md) has the checklist.

## Hotfixes

`main` is always releasable, so a fix ships as a patch from `main` like any release. If `main` already holds unreleased features that shouldn't go out yet:

1. Branch `release/vX.Y` from the last tag (`git switch -c release/v0.8 v0.8.0`).
2. Fix it there, with its changelog entry, and release `vX.Y.Z+1` from that branch. The workflow's "on `main`" check also accepts `release/*` branches.
3. Bring the fix to `main` in a PR.

## Rolling back

- **Users**: pin the previous tag in their compose file (`image: martitoci/sonarr-analyzer:vX.Y.Z`). Their data keeps working, because migrations only add.
- **`latest`**: point it back at the previous release, then fix forward with a patch:
  ```bash
  docker buildx imagetools create -t martitoci/sonarr-analyzer:latest martitoci/sonarr-analyzer:vPREVIOUS
  ```
- **Never move or reuse a published version tag.** Fix with a new patch instead.
