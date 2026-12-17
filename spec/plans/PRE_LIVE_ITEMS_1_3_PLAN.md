# Pre–go-live plan — items 1–3

**Plan status:** Active 2026-12-17 — STATUS rows `PL-W0`…`PL-W3C` on `docs/pre-live-status-dec17`. Profile code on **`main`** both repos; formal W3A/W3B sign-off after prod deploy + build **1.0.0+3**.

Checked against `puja_platform@0f2b7fa` (`main`) / `8d66924` (`dev`) and `PujaPlatformFlutter@34c2a04` (`main`; folder `mana_guruji_mobile`).

## How we track

| What | Where |
|---|---|
| Task status | `spec/plans/STATUS.md` **only**, using its own words: `PENDING`, `IN_PROGRESS`, `BLOCKED`, `COMPLETED` |
| Checkboxes, evidence, Execution log | `spec/plans/PRE_LIVE_ITEMS_1_3_PLAN.md` |

**Out of scope:** item 4 (paid muhurat consultation / waiver) · panchangam prod engine deploy (`PANCHANGAM_OPS.md`) · Play production promotion.

**Patches** (apply in this order): `1-release-signing.patch`, `2-emblem.patch`, `3-profile-api-backend.patch`, `4-profile-api-flutter-client.patch`.

While a wave is in recheck, STATUS stays `IN_PROGRESS` with "recheck" in Notes. STATUS rows: `PL-W0` … `PL-W3C`. Wave 2 also moves `C-PANCHANGAM-UI` and `C-FLUTTER-PANCHANGAM`.

**Order inside every wave:** topic branch from `dev` → implement → automated tests → PR → CI green **and tests run locally** → **merge to `dev`** → build from the merged commit → upload → recheck on the Play build → sign off.

**Hard rules**

1. The next wave starts only when the current one is `COMPLETED`. Wave 3C is separate: it blocks public release, not internal testing.
2. Build only with `tool/build_prod_aab.py`. A plain `flutter build appbundle` has no `APP_ENV` or `API_BASE_URL`, so the app would call `http://127.0.0.1:8000`.
3. Every upload needs a new, higher `versionCode` for that app. Bump **before** building.
4. An app build that needs a new API goes to Play only after that API is live on **prod**.
5. A failed recheck item means: fix on a branch, then repeat self-test and recheck.

**Rollback:** Play cannot go back to a lower `versionCode`. Revert the commit on `dev`, rebuild with the next number and upload. Backend: redeploy the previous git ref (Wave 3A has no migration).

## Implementation safety (all waves)

**Goal:** Ship items 1–3 only. Do **not** change booking, checkout, Razorpay, dispatch, partner offers/inbox, KYC, notifications, catalogue seeding, or admin behaviour unless a wave checklist explicitly requires it.

### Branch and commit hygiene

- Branch from latest `dev`; **one topic branch per wave** (patches 1→4 map to signing → emblem → backend → client — **separate commits**, not mixed with other laptop WIP).
- Each PR lists **allow-listed paths** for that wave. Reviewers reject drive-by edits (auth experiments, debug logging, tester spreadsheets, prod build script tweaks) in the same PR.
- Before `git apply` a patch: stash unrelated changes so only patch files land in that commit.

### Deny-list (diff must be empty unless the wave allows it)

| Risk | Do not touch in Waves 1–3 |
|------|---------------------------|
| Money | Razorpay, checkout quote/pay/confirm, `payment_verify`, booking payment breakdown logic |
| Operations | Dispatch, sweep, urgency flip, partner accept/reject flows |
| Data destruction | `DELETE`/`TRUNCATE` on prod; `bootstrap_catalog --force` on prod without ops sign-off; Wave 3C only for account tombstoning |
| Schema | **No new SQL migration** in Wave 3A — profile is `UPDATE users` only |
| Assets | `generate_brand_assets.py` with **no flags**, `--brand-kit`, or `--emblem-icon` when fixing the **header** emblem (Wave 1) |
| Secrets | Never commit `key.properties`, `.jks`, `.env`, or keystore passwords |

### Per-wave allow-list (typical)

| Wave | Intended files |
|------|----------------|
| 0–1 signing | `android/app/build.gradle.kts`, `tool/build_prod_aab.py` |
| 1 emblem | `assets/brand/brand_emblem_only.png`, `tool/generate_brand_assets.py`, `assets/brand/README.md`, splash overlay if in patch — **not** `mipmap-*` / launcher unless owner asks |
| 2 ribbon | `panchangam_ribbon.dart`, its tests, `spec/**/*.md` (spec PR) — **not** `panchangam_controller` API URL logic |
| 3A API | `me_profile.py`, `exceptions.py`, `API_CONTRACTS.md`, exported `openapi.json`, `tests/test_me_account.py` |
| 3B UI | Account screens/providers, l10n, `generate_api.py` / generated client — **not** checkout or offer screens |

### Data integrity (profile)

- `PUT /v1/me` updates **only** `users.full_name` and `users.email` for the logged-in user.
- **Phone is read-only** on this API (login identity). Pujari **display** names stay on `pujaris`; `name_locked` blocks customer-app renames for verified partners.
- Mobile **must** call `putMe` with **changed keys only** — never `MeUpdateRequest.toJson()` for a partial edit (`email: null` clears email; omitted fields must stay omitted).
- Email is **storage only** until a verification flow exists — no login or receipts switched to email in this wave.

### API compatibility

- `GET /v1/me` is **additive** (`account` block). Existing `partner` JSON unchanged. Older app builds ignore unknown fields.
- Panchangam **API unchanged** in Wave 2 — ribbon is **display-only**; backend still returns all fields.

### Global review gate (every PR)

- [ ] **S.G1** Deny-list paths absent from diff (or explained in PR)
- [ ] **S.G2** Wave tests run locally (`flutter test` / `pytest tests/test_me_account.py`) — GitHub CI alone is not enough
- [ ] **S.G3** Smoke: login → catalogue or offer path → Account (W1.R4 or wave-specific)
- [ ] **S.G4** No binary secrets in git

### Execution log

| Wave | Branch | PR | Commit | Staging | Prod API | Customer version | Partner version | Signed off by / date |
|---|---|---|---|---|---|---|---|---|
| 0–2 (Flutter) | `feature/pre-live-internal-build` → `dev` | [#18](https://github.com/svasthol/PujaPlatformFlutter/pull/18) | `3d19a01` | staging APK OK for profile | `https://api.managuruji.in` | **1.0.0+2** Play internal | partner not uploaded | 2026-12-16 AAB; W2 ribbon data still ops |
| 3A (API) | `feature/customer-me-profile` | [#68](https://github.com/svasthol/puja_platform/pull/68) | `8d66924` | `api-stg` profile save OK | pending deploy @ `0f2b7fa` | — | — | merge [#69](https://github.com/svasthol/puja_platform/pull/69) to `main` 2026-12-17 |
| 3B (UI) | pre-live + `bug/account-profile-*` | [#19](https://github.com/svasthol/PujaPlatformFlutter/pull/19) [#20](https://github.com/svasthol/PujaPlatformFlutter/pull/20) | `dfc95f6` / `main` `34c2a04` via [#21](https://github.com/svasthol/PujaPlatformFlutter/pull/21) | staging Save OK | after 3A prod | **+3** planned | — | 2026-12-17 staging sign-off; prod build deferred |

---

## Wave 0 — Release base

### Implementation
- [ ] W0.1 Commit this file and the STATUS rows on a docs branch (the draft was never committed)
- [ ] W0.2 **Repo security.** `puja_platform` is public. `main` still contains `_qa_tmp/`, with a hard-coded local DB password in `db_check.py` and `db_check2.py`. The cleanup is already merged to `dev` (PR #67), so what remains is: make the repo private, promote `dev` → `main`, and change that password anywhere it was reused. Deleting the file does not remove it from git history
- [ ] W0.3 Back up the upload keystore and `android/key.properties` outside the laptop; enrol both apps in Play App Signing. Upload certificate SHA-256 used on 16 Dec: `89:E6:D5:D0:DF:9E:7C:AC:C5:C7:23:BB:26:F4:24:C5:0C:84:1B:C2:82:A9:3A:25:06:6C:B9:54:B9:35:72:B5`. **If Play already accepted an upload with it, never recreate the keystore**
- [ ] W0.4 Apply `1-release-signing.patch` to the working tree that already has the keystore block. `build.gradle.kts` was rewritten at 09:29 on 16 Dec, **after** that day's AABs were built, and now says `signingConfigs.getByName("debug")`. The next AAB would be rejected
- [ ] W0.5 Add both SHA-256 fingerprints (upload key and Play App Signing key) to Firebase for both apps
- [ ] W0.6 Play Console: create both apps, the internal testing track and the tester list. Record the highest `versionCode` already used per app. Both 16 Dec AABs are `1.0.0 (1)` and contain the broken emblem, so the next build is at least `2`
- [ ] W0.7 Check the developer account type. A **personal** account created after 13 Nov 2023 also needs a **closed** test with 12 testers opted in for 14 days in a row before production access. Internal testing does not count, so start that clock now
- [ ] W0.8 App content forms: privacy policy URL, Data safety, reviewer test login (OTP apps need one), and the foreground-service declaration. `FOREGROUND_SERVICE_LOCATION` is in the manifest of **both** apps: remove it if unused, otherwise declare it
- [ ] W0.9 Add CI to the Flutter repo (it has none): `flutter analyze`, `flutter test`, `check_openapi_sync.py`, `generate_brand_assets.py --check-emblem`
- [ ] W0.10 Prod Admin: save the default relationship manager. `GET /v1/app-config` is public, so use a business number

### Self-test
- [ ] W0.11 `GET https://api.managuruji.in/health` shows DB and Redis OK and sweep not stale
- [ ] W0.12 **Real OTP SMS arrives on prod** with `DEBUG=false`, on two different mobile networks. STATUS still has `P-SMS-DLT` = `BLOCKED`; correct it or stop here, because without SMS nobody can log in
- [ ] W0.13 `GET /v1/app-config` shows `muhurat_help_contact` with a phone
- [ ] W0.14 `GET /v1/panchangam?city=Hyderabad` returns today's row for `te` **and** `en` (needs `P-PANCHANGAM-DEPLOY`, currently `PENDING`)
- [ ] W0.15 `tool/build_prod_aab.py` builds both apps; the certificate it prints matches W0.3; both upload to internal testing

### Recheck gate
- [ ] W0.R1 Both apps **installed from Play** on one physical device; OTP login works in both
- [ ] W0.R2 Customer home loads the catalogue; muhurat banner opens the RM sheet
- [ ] W0.R3 Item 4 is not in scope for Waves 1–3

### Sign-off
- [ ] W0.S Execution log filled; `PL-W0` = `COMPLETED`

---

## Wave 1 — Brand emblem (item 2)

**Branch:** `bug/pre-live-brand-emblem` · **Repo:** Flutter

**Root cause:** the crop box in `generate_brand_assets.py` lands on the sheet's "Transparent Effect" caption instead of the emblem. Re-running `--brand-kit` recreates the same bad image **and overwrites the launcher icons**. With no flags, the script replaces the icons with placeholders.

### Implementation
- [ ] W1.1 Apply `2-emblem.patch`; the emblem is rebuilt from `emblem_icon_source.png` (1024 px). No new art is needed
- [ ] W1.2 If it ever needs regenerating: `python tool/generate_brand_assets.py --emblem-only`. **Never** run with no flags, and do not use `--emblem-icon` for this: that flag rewrites the launcher icons and leaves the header emblem broken
- [ ] W1.3 Owner approves the emblem on ivory `#F6F1E7`. The sun's lens flare hid two rays in the source, so they were redrawn
- [ ] W1.4 Splash fallback uses the saffron icon (in the patch); the peacock emblem would be invisible on the peacock background
- [ ] W1.5 PR with before/after screenshot → CI green → merge to `dev`

### Self-test
- [ ] W1.6 `--check-emblem` passes; `git diff` shows no launcher icon changed
- [ ] W1.7 `flutter analyze` and `flutter test`: no new failures
- [ ] W1.8 Choose the next `versionCode` for each app, **then** build: `python tool/build_prod_aab.py --flavor customer --build-name X.Y.Z --build-number N`, then `--flavor partner`
- [ ] W1.9 Upload both to internal testing; paste the script's output line into the Execution log

### Recheck gate (Play build, not a sideloaded APK)
- [ ] W1.R1 Customer home header shows the full emblem; screenshot archived
- [ ] W1.R2 Cold start: splash → home, emblem correct, on one Android 7–11 and one Android 13+ device
- [ ] W1.R3 Partner app opens its shell without a crash; launcher icons unchanged in both apps
- [ ] W1.R4 Smoke: log in → open a puja → reach the checkout quote → bookings list → Account → back
- [ ] W1.R5 No API contract or generated-client change in the PR

### Sign-off
- [ ] W1.S Execution log filled; `PL-W1` = `COMPLETED`

---

## Wave 2 — Panchangam ribbon trim (item 1)

**Branch:** `feature/pre-live-panchangam-ribbon` · **Repos:** Flutter code + `puja_platform` **spec files only**

**Display contract** (update the Hide column only after **W2.D1** / **W2.D2** owner sign-off)

| Show | Hide |
|---|---|
| "Today's Panchangam" + date + **weekday (vaaram)** | Yoga |
| Drik/Vakya chip | Rahu kalam, Yama gandam *(or keep — see W2.D1)* |
| Tithi, Nakshatram | Brahma muhurtam, Amrita ghadiyalu |
| Sunrise, Sunset | "Ends …" lines under tithi and nakshatram |
| **Disclaimer footer** (the launch gate requires it) | |

### Decide first
- [ ] W2.D1 **Owner signs off hiding Rahu kalam and Yama gandam.** The approved spec requires them on the home ribbon, and many Telugu users check them daily. Middle option: keep these two and hide the rest
- [ ] W2.D2 **Owner signs off hiding "Ends …".** Tithi and nakshatram are the values **at sunrise** and can change during the day. Without the end time, an evening user may see one that has already ended. Minimum fix: label them "at sunrise"

### Implementation
- [ ] W2.1 Spec PR first: amend `SPEC_AMENDMENTS.md` §23.6, `CUSTOMER.md` C-PANCHANGAM, `LAUNCH_POLICY.md`, `API_CONTRACTS.md`, `MOBILE_FLUTTER.md`. Wording: the API still **returns** every field; the ribbon **shows** a subset
- [ ] W2.2 Edit `_ReadyBody` in `lib/features/customer/widgets/panchangam_ribbon.dart`. Delete helpers that become unused (`_MuhuratTag`, `_PeacockEyeMark`, `_PeacockEyePainter`, `_TimeMetric`, `_MetricTone`) or `flutter analyze` will warn
- [ ] W2.3 Loading, not-found, error and Retry behaviour unchanged
- [ ] W2.4 Tests: keep the sample data full and assert hidden items with `findsNothing`. Only deleting the old expectations would let the rows stay and still pass
- [ ] W2.5 Add tests: Telugu locale, disclaimer visible, narrow 320 px screen with 1.3× text and no overflow
- [ ] W2.6 PR with EN + TE screenshots → CI green → merge to `dev`

### Self-test
- [ ] W2.7 Full `flutter test`, including `panchangam_ribbon_test.dart` and `panchangam_controller_test.dart`
- [ ] W2.8 Run against staging with real data: the ribbon matches the contract
- [ ] W2.9 Retry state: widget tests for 404 **and** network error, plus airplane mode on a device. Do not empty the prod cache; the API also refills on a miss, so "no cache" is not a stable state to test
- [ ] W2.10 Build and upload the **customer** AAB with a new `versionCode`. No partner upload: the partner app has no panchangam

### Recheck gate (Play build)
- [ ] W2.R1 Telugu and English both show exactly the contract fields; toggling on home reloads the ribbon
- [ ] W2.R2 Tithi, nakshatram, sunrise and sunset match the printed Venkatrama calendar for today
- [ ] W2.R3 Pull-to-refresh: no overflow
- [ ] W2.R4 Leave the app open past midnight IST and resume: the date must be today's
- [ ] W2.R5 Catalogue, muhurat banner and bottom nav unchanged
- [ ] W2.R6 `puja_platform` diff touches `spec/**/*.md` only

### Sign-off
- [ ] W2.S Execution log filled; `PL-W2` and the `C-*PANCHANGAM*` rows updated, with `PANCHANGAM_STATUS_SNAPSHOT.md` in the same PR. `P-PANCHANGAM-LAUNCH-GATE` stays open until its own checklist passes

---

## Wave 3A — Profile API (item 3 backend)

**Branch:** `feature/customer-me-profile` · **Repo:** `puja_platform` · **Patch:** `3-profile-api-backend.patch` (includes the OpenAPI `PUT` and schemas)

**Contract** (additive; no migration)

- `GET /v1/me` returns the same `account` block in both apps: `{full_name, phone, email, name_locked}`. `full_name` is null while it is still the signup placeholder "New User". The `partner` block is unchanged.
- `PUT /v1/me` takes `{full_name?, email?}`. Omitted = unchanged; `email: null` clears it.

| Case | Result |
|---|---|
| `phone` or any unknown key; empty body; blank, placeholder or digits-only name; bad email | 422 |
| Email used by another account, in any letter case | 409 `EMAIL_IN_USE` |
| Name change by anyone with a `pujaris` row, from **either** app | 409 `PROFILE_NAME_LOCKED` |

**Why the name lock:** one `users` row serves both apps. Without the lock, a verified pujari could rename himself in the **customer** app, and customers would see the new name beside the verified tick.

### Implementation
- [ ] W3A.1 Apply the patch; review `me_profile.py`, `exceptions.py`, `API_CONTRACTS.md`
- [ ] W3A.2 `spec/openapi.json` comes from `python scripts/export_openapi.py`, never edited by hand
- [ ] W3A.3 Agree how support changes a locked name: re-KYC or an audited admin action
- [ ] W3A.4 Email is **unverified**: never use it for login, recovery or receipts until a verification step exists
- [ ] W3A.5 PR → CI green → merge to `dev` (this auto-deploys staging)

### Self-test
- [ ] W3A.6 `pytest tests/test_me_account.py`: 22 pass. **Run it yourself: backend CI checks imports only and never runs pytest**
- [ ] W3A.7 Full `pytest`: no new failures against a baseline taken on the same machine
- [ ] W3A.8 Staging, customer token: `GET` → `PUT` → `GET` persists; a Telugu name round-trips
- [ ] W3A.9 Staging, partner token: `account` and `partner` both present; name change returns 409

### Recheck gate
- [ ] W3A.R1 Repeat with a second user; duplicate email with different letter case returns 409
- [ ] W3A.R2 The same phone in both apps: a name change from the customer app returns 409 for a pujari
- [ ] W3A.R3 OpenAPI diff: only `/v1/me`, `MeResponse`, `AccountBlock`, `MeUpdateRequest` changed; nothing removed
- [ ] W3A.R4 The currently installed app builds still work against staging
- [ ] W3A.R5 No booking, payment or dispatch file in the diff

### Release to prod (Wave 3B Play upload blocked until this is done)
- [ ] W3A.P1 PR `dev` → `main`, then run Deploy prod
- [ ] W3A.P2 Prod smoke with a test account: `GET` and `PUT /v1/me`
- [ ] W3A.P3 Do not rely on the "Deploy Flutter" workflow's preflight: it downloads `/openapi.json`, which is off when `DEBUG=false`. Fix it to use the committed spec

### Sign-off
- [ ] W3A.S Execution log filled, including the prod column; `PL-W3A` = `COMPLETED`

---

## Wave 3B — Profile UI (item 3 mobile)

**Branch:** `feature/pre-live-account-profile-ui` · **Repo:** Flutter · **Patch:** `4-profile-api-flutter-client.patch` — API client and generator only; **the screens below still have to be built**

### Implementation
- [ ] W3B.1 Apply the patch (it already extends `generate_api.py`, so regenerating keeps `putMe`). Running `sync_openapi.ps1` alone does **not** create a `PUT` method: API methods are a hand-written template inside `generate_api.py`
- [ ] W3B.2 Send only the changed keys through `putMe(...)`. The generated `toJson()` sends null for untouched fields, which would clear the email or return 422
- [ ] W3B.3 `customerMeProvider` + profile card on `customer_account_screen.dart`; show "Add your name" when `full_name` is null
- [ ] W3B.4 Partner Account entry + card (reuse `partner_me_provider.dart`); hide name editing when `name_locked` is true, in **both** apps
- [ ] W3B.5 **Clear both profile providers on sign-out.** `partnerMeProvider` is never reset today, so the next person to log in on that phone sees the previous user's details until the refresh succeeds
- [ ] W3B.6 Errors: check the email format in the form, and map 422 by status with `messageFromDio(byStatus: …)`. For FastAPI's 422 list, the current code shows raw Dio text. Map `EMAIL_IN_USE` and `PROFILE_NAME_LOCKED` with `byCode`
- [ ] W3B.7 EN + TE strings for all new text; delete the unused `customerAccountSoon`
- [ ] W3B.8 Widget tests: placeholder name, locked name, 409, 422, sign-out then a different user
- [ ] W3B.9 PR → CI green → merge to `dev`

### Self-test
- [ ] W3B.10 Customer: view, edit name and email, clear email; phone read-only; sign out
- [ ] W3B.11 Partner: account fields visible, name locked, KYC hub opens
- [ ] W3B.12 Addresses flow unchanged; keyboard does not cover Save on a small phone
- [ ] W3B.13 Slow or no network: Save shows an error, keeps the typed text and allows retry; a double tap sends one request
- [ ] W3B.14 Build and upload both AABs with new `versionCode`s — **only after W3A.P2 prod smoke passes**

### Recheck gate (Play build)
- [ ] W3B.R1 Fresh install → OTP login → profile loads
- [ ] W3B.R2 Edit email → kill the app → reopen → value kept
- [ ] W3B.R3 Invalid and duplicate email show readable messages in EN and TE
- [ ] W3B.R4 Same phone number in both apps: correct context in each; name locked in both
- [ ] W3B.R5 User A signs out, user B logs in: nothing from A is visible
- [ ] W3B.R6 Update over the Wave 2 build (not a fresh install): still logged in, no crash
- [ ] W3B.R7 Smoke: home, checkout quote, bookings list
- [ ] W3B.R8 No Razorpay or checkout payment change in the diff; no dev diagnostics on Account

### Sign-off
- [ ] W3B.S Execution log filled; `PL-W3B` = `COMPLETED`

---

## Wave 3C — Account deletion

**Scope:** not needed for internal testing or to close items 1–3. Required before the production track. Finish it before a **closed** test too, if W0.7 says you need one.

Google Play requires apps with account creation to offer deletion inside the app **and** on a web page. Neither exists in the two repos today. An in-app link to the web page is acceptable.

- [ ] W3C.1 Web page on managuruji.in: request deletion, verify by OTP, name both apps, state what is deleted, what is kept and for how long
- [ ] W3C.2 "Delete account" on the Account screen of both apps, opening that page
- [ ] W3C.3 Process: refuse or settle while a booking is active; then blank name and email, replace the phone with a tombstone value, revoke sessions, delete device tokens, remove KYC files per policy. Bookings and payments reference the user, so anonymise the row instead of deleting it. Confirm retention periods with your CA and lawyer
- [ ] W3C.4 Add the URL to the Data safety form for **both** apps; declare name, email, phone, address and location
- [ ] W3C.R1 A test account goes through end to end; the same phone can sign up again as a new user
- [ ] W3C.S `PL-W3C` = `COMPLETED`

---

## Before public launch

- [ ] Every wave `COMPLETED`, including 3C; Execution log complete
- [ ] `MVP_GO_NO_GO_CHECKLIST.md` P0 rows signed. These waves do **not** replace it
- [ ] Release builds stop allowing plain HTTP: `network_security_config.xml` currently permits it everywhere. Keep that for dev builds only
- [ ] Item 4 noted as deferred

## Agent: marking COMPLETED

Walk every `W*.R*` item with evidence (command output, screenshot or link). Device and Play Console items are ticked by a person, never by the agent. Then fill the Execution log, set the STATUS row, and start the next wave.

## PR template

```markdown
## Summary
- Wave N: …
## Tests run locally
- [ ] command + result
## Screens (UI waves)
- before / after
## Risk
- No payment or dispatch change
```

## First action

W0.4 before anyone builds again. Then W0.2, W0.7 and W0.12, which can cost days.