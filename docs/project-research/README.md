# Drifty Project Research Knowledge Base

This directory is the persistent architectural memory for work on Drifty, with a focus on
Linux portability and cross-platform feature parity. It exists so that a future developer or
AI agent does not have to rediscover the same architecture, constraints and dead ends.

**Research snapshot:** 2026-12-18.
**Repository baseline:** `main` = `414b8f90` at `/home/arch/Projects/drifty`.
**Existing Linux work:** a separate checkout at `/home/arch/Projects/StayCool/drifty`,
branch `pr/linux-browser-extension` = `5d561155`, plus its stacked `pr/linux-*` branches.

> Nothing in this directory is generated truth. Code wins over these documents. If a document
> and the code disagree, verify the code, then update the document.

---

## Documents

| Document | Answers | Authority |
| --- | --- | --- |
| [PROJECT_ARCHITECTURE.md](PROJECT_ARCHITECTURE.md) | How the product is put together: components, startup, data flow, storage, frontend, build. | Authoritative for the as-built architecture of `main`. |
| [CROSS_PLATFORM_FEATURE_MATRIX.md](CROSS_PLATFORM_FEATURE_MATRIX.md) | Which tracking features exist on Windows, macOS, Linux, with status and evidence. | Authoritative for feature status, not for design intent. |
| [LINUX_TECHNOLOGY_RESEARCH.md](LINUX_TECHNOLOGY_RESEARCH.md) | What each Linux API/desktop technology provides and does not provide. | Authoritative for external platform capabilities and citations. |
| [BROWSER_INTEGRATION.md](BROWSER_INTEGRATION.md) | How browser URL/tab/window/private data is obtained and associated with OS windows. | Authoritative for the browser design. |
| [EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md) | What Linux work already exists, where, and what it is worth. | Authoritative inventory of existing Linux work. |
| [LINUX_IMPLEMENTATION_ROADMAP.md](LINUX_IMPLEMENTATION_ROADMAP.md) | The recommended sequence of small PRs with acceptance criteria. | Authoritative for planned work. |
| [DECISIONS_AND_OPEN_QUESTIONS.md](DECISIONS_AND_OPEN_QUESTIONS.md) | Decisions taken, reasons, rejected options, unresolved questions. | Authoritative for decisions; supersedes prose elsewhere when they conflict. |

---

## Implementation status (2026-12-18)

The Linux portability work is being integrated on branch `agent/linux-portability`
(pushed to the project's origin when remote access is available). It starts from the
existing `pr/linux-*` stack and current `origin/main`.

| Area | Status |
| --- | --- |
| Existing Linux foundation (Tauri shell, pet, autostart, notifications, keyring, X11/Hyprland capture) | Integrated |
| Session honesty (no X11 fallback under Wayland, no macOS fallthrough) | Implemented and tested |
| Linux identity (`bundle_id`, desktop names, `/proc` start time, Flatpak/Snap/AppImage IDs) | Implemented and tested |
| Browser bridge v2 (per-process snapshots, bounds, incognito, sequence) and conservative association | Implemented and tested; no real-browser end-to-end run |
| Desktop adapters | Hyprland, X11, Sway, niri, GNOME extension; KWin not implemented |
| Idle | X11, GNOME, KDE paths; Hyprland measured unreliable and left unavailable by default |
| Linux bundle config, sidecar build, CI | Implemented; no installer was produced in this environment |
| Page content context, screen context/Memory | Not implemented on Linux |

Details and exact evidence are in [EXISTING_LINUX_IMPLEMENTATION.md](EXISTING_LINUX_IMPLEMENTATION.md)
and [LINUX_IMPLEMENTATION_ROADMAP.md](LINUX_IMPLEMENTATION_ROADMAP.md).

## Reading order

1. **This file.**
2. **PROJECT_ARCHITECTURE.md** - understand the product before touching a platform.
3. **EXISTING_LINUX_IMPLEMENTATION.md** - know what already exists and where.
4. **CROSS_PLATFORM_FEATURE_MATRIX.md** - know which features are actually missing.
5. **LINUX_TECHNOLOGY_RESEARCH.md** and **BROWSER_INTEGRATION.md** - know what the OS can
   and cannot provide.
6. **LINUX_IMPLEMENTATION_ROADMAP.md** - know what to do next.
7. **DECISIONS_AND_OPEN_QUESTIONS.md** - know what has already been decided and what still
   needs measurement.

---

## How future agents must maintain this base

1. Read this README and the relevant documents before investigating from scratch.
2. Verify every referenced file path, branch and commit still exists before relying on it.
3. When code changes invalidate a claim, update the document in the same change that
   invalidates it - do not leave both versions.
4. Record a new architectural decision in `DECISIONS_AND_OPEN_QUESTIONS.md` instead of
   silently choosing a different approach.
5. Mark evidence honestly:
   - **Verified** - exercised by code plus a test, or observed on a real system.
   - **Implemented but not fully verified** - code exists, tests are mocked/partial.
   - **Hypothesis** - inferred from code or documentation, not measured.
6. Never paste raw activity (window titles, URLs, app data) or credentials into this
   directory. Use invented fixtures.
7. Add a date and commit to any new claim that can go stale.
8. Do not duplicate a long explanation across documents; link to the one that owns it.

---

## Scope boundaries

- Drifty Cloud server, the iPhone app and the external memory engine are not in this
  repository; do not treat their behavior as local truth.
- The Linux work described here lives outside the main checkout. Never move, merge, rebase
  or delete it without the owner's explicit instruction.
- Wayland capabilities differ per compositor and version. A statement such as "Wayland
  supports X" is only acceptable with a compositor and version.
