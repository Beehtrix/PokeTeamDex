# .github/workflows/

GitHub Actions CI/CD. These workflows cover all automated build, deploy, and release tasks.

---

## deploy-web.yml — Web deploy

**Trigger:** push to `main` or any `v*.*.*` tag

Builds the Flutter web target and deploys to Firebase Hosting at **https://poketeamdex.web.app**. Uses a `concurrency` group so a fast follow-up push cancels the in-progress run rather than queuing behind it.

> Runs `actions/setup-node@v4` pinned to Node 20 before the deploy step. `action-hosting-deploy@v0` shells out to `npx firebase-tools@latest deploy`, which resolves `node`/`npx` from the runner's system default (Node 24 since 2026-06-16), not from whatever Node version the Actions runtime itself used to execute the action's entrypoint — so `ACTIONS_ALLOW_USE_UNSECURE_NODE_VERSION` does *not* fix this; the PATH itself must be changed. Node 24 has a node-fetch/`http.Agent` regression ([nodejs/node#63989](https://github.com/nodejs/node/issues/63989)) that throws a false-positive "Premature close" on keep-alive socket reuse; firebase-tools retries on that error, but the retried "create release" call is non-idempotent, so it fails with `FAILED_PRECONDITION` ("... is the current active version") even though the original call already succeeded and the site was actually deployed. Remove the `setup-node` step once `action-hosting-deploy`/firebase-tools tolerate Node 24.

**Secrets required:** `FIREBASE_SERVICE_ACCOUNT_JSON`

---

## deploy-backend.yml — Backend Docker image

**Trigger:** push to `main` when any file under `backend/` changes; also manually dispatchable via `workflow_dispatch`

Builds the FastAPI Docker image and pushes it to GHCR as `ghcr.io/kwasiasante/poketeamdex-backend:latest`.

> This workflow publishes the image only — it does **not** deploy to the server. Pull and restart manually on the server:
> ```bash
> docker compose -f docker-compose.prod.yml down && docker compose -f docker-compose.prod.yml up -d
> ```

---

## deploy-backup.yml — Backup runner Docker image

**Trigger:** push to any branch when any file under `backend/backup/` (or this workflow) changes (`deploy-backend.yml` ignores that folder); also manually dispatchable via `workflow_dispatch`

Builds the Neon → local Postgres backup runner (#323) and pushes it to GHCR as `ghcr.io/kwasiasante/poketeamdex-backup:latest`. A push on any other branch tags the image with the branch name instead (e.g. `feat-neon-local-backup`) for testing before merge.

> Publishes only. On the server: `cd ~/docker/services/poketeamdex-backup && docker compose pull && docker compose up -d`. See `backend/SETUP.md` → Backups.

---

## deploy-sprites.yml — Sprite service Docker image

**Trigger:** push to any branch when any file under `sprites/` (or this workflow) changes; also manually dispatchable via `workflow_dispatch`

Runs the sprite service's pytest suite, then builds the self-hosted sprite service (#244) and pushes it to GHCR as `ghcr.io/kwasiasante/poketeamdex-sprites:latest`. A push on any other branch tags the image with the branch name instead (e.g. `feat-sprite-service-skeleton`) for testing before merge. The image isn't pushed if the tests fail.

> Publishes only. On the server: `docker compose pull sprites && docker compose up -d sprites`. See `backend/SETUP.md` → Sprite service.

---

## release.yml — Release builds

**Trigger:** push of any `v*.*.*` tag

Creates a GitHub Release, then runs 4 build jobs in parallel, followed by a notify job:

| Job | Output | Notes |
|-----|--------|-------|
| `build-android` | `PokeTeamDex-vX.Y.Z.apk` | Signed with release keystore from Secrets |
| `build-windows` | `PokeTeamDex-vX.Y.Z-Setup.msi` + `PokeTeamDex-vX.Y.Z-Setup.exe` | WiX v4.0.5 (MSI) + Inno Setup (EXE); see known issue #96 for MSI launch bug |
| `build-linux` | `PokeTeamDex-vX.Y.Z-linux-x64.tar.gz` + `PokeTeamDex-vX.Y.Z-x86_64.AppImage` + `PokeTeamDex-vX.Y.Z.flatpak` | tar.gz/AppImage bundle `tray_manager`'s native libs (ayatana-appindicator3 et al.) copied from the runner; Flatpak builds the same libs from source via the `linux/flatpak/shared-modules` submodule instead, to avoid glib ABI mismatches with the Flatpak runtime. See root README's [Linux — tar.gz, AppImage, Flatpak](../../README.md#linux--targz-appimage-flatpak) section for manual build steps |
| `build-backend-docker` | GHCR image tagged `vX.Y.Z` + `latest` | Same Dockerfile as `deploy-backend.yml` but version-tagged |
| `notify-backend` | — | Runs after all 4 build jobs; POSTs to `/admin/notify-update` so the backend can surface the new version for in-app update checks |

All build artifacts are uploaded directly to the GitHub Release via `gh release upload`.

**Secrets required:** `KEYSTORE_BASE64`, `KEY_STORE_PASSWORD`, `KEY_ALIAS`, `KEY_PASSWORD`, `NOTIFY_UPDATE_SECRET`  
**Variables required:** `BACKEND_URL`

> **Why `notify-backend` is in `release.yml` and not a separate workflow:** GitHub Actions blocks cross-workflow triggers fired by `GITHUB_TOKEN`. The notify step must run in the same workflow as the release creation to avoid the permission restriction.
