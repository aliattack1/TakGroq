# Myket First-Publish Checklist — TakGroq

Status of every requirement, then the panel steps. The app side is DONE;
the ⬜ items are yours (account/panel actions).

## App-side (done ✅)

| Requirement | Status |
|---|---|
| Signed release APK | ✅ CI signs with `takgroq.keystore` + `apksigner verify` |
| versionCode strictly increasing | ✅ CI uses `github.run_number` — every upload is higher |
| versionName matches app version | ✅ 1.11.1 (pyproject ↔ `APP_VERSION` aligned this release) |
| Package name | ✅ `com.takgroq.takgroq` — flet `{org}.{project-slug}`; Myket intents (`myket://check-update?id=…`) point at it (fixed this release) |
| Minimal permissions | ✅ only `INTERNET` + `ACCESS_NETWORK_STATE` — nothing to justify in review |
| No Google-services dependencies | ✅ pure Flet/Flutter + stdlib HTTPS |
| minSdk 24 / targetSdk 34 | ✅ Myket-compatible range |
| App icon (1024 + 512 store) | ✅ 1024 in repo; 512 exported to the publish kit |
| Screenshots | ✅ 6 fresh screens in `download/v1.11.1-screens/` |
| Persian store listing | ✅ `docs/myket-listing.md` — paste-ready |
| Privacy policy (FA+EN) | ✅ `docs/PRIVACY.md` — host it as a URL (GitHub Pages works) |
| Works offline-first, no crash on boot | ✅ E2E verified: onboarding → chat → send → streamed reply → stop button |
| Persian UI (v1.12) | ✅ full fa translation + RTL + Vazirmatn + Jalali dates; picker at first run |
| Regression suite | ✅ 161 tests + serialization + 33/33 template checks, CI green |

## Your steps ⬜

1. **Developer account** — register at developer.myket.ir (needs an
   Iranian mobile number + national ID for verification; approval is
   usually fast).
2. **Host the privacy policy** — push `docs/PRIVACY.md` somewhere with a
   public URL (GitHub Pages: `<user>.github.io/takgroq-privacy/` or a
   page on your site). Myket requires a working link.
3. **New app → "برنامه اندروید"** — fill the form:
   - Title / category / descriptions: copy from `docs/myket-listing.md`
   - Upload `download/TakGroq-v1.11.1.apk`
   - Icon 512: `myket/icon-512.png`
   - Screenshots: the PNGs in `download/v1.11.1-screens/`
   - Content rating: "مناسب برای همه"
   - Privacy policy URL from step 2; support email
4. **Submit for review** — Myket review typically takes ~1–3 days. If
   they ask for changes, bump `APP_VERSION` + pyproject version, push;
   CI produces a new APK with a higher versionCode (auto via run number).
5. **After approval** — the in-app Myket card (Settings → Myket) starts
   working: check-update, rate, and developer-apps deep links.

## Updating later

1. Edit code, run `python3 -m pytest tests/ -q` locally.
2. Bump BOTH version places: `main.py` `APP_VERSION` **and** `pyproject.toml`
   `[project] version` (they must match — that's what bit us this time).
3. Push to `main` → CI builds & signs → download the artifact → upload.
