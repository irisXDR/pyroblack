# PyroBlack Engineering Roadmap

**Audit snapshot:** PyroBlack `main` at `960ff31f52dc6f16e1c4e9a8e14f832ba12b689f` (`V3.0.8`, 2026-10-25).
**Scope:** research and planning only. This document intentionally proposes changes but does not implement them.
**Evidence convention:** line numbers refer to the audited checkout at the snapshot above. “Confirmed” means either directly reproduced locally or unambiguously established from source. “Risk” means a credible failure mode whose runtime trigger or impact still needs a targeted test.

---

## 1. Executive Summary

PyroBlack is already much more than a cosmetic Pyrogram fork. Since the PyroTGFork rebase it has acquired a current-ish Layer 228 schema, persistent media-session pools, parallel transfer lanes, native `TgCrypto-pyroblack` fast paths, monotonic server-synchronized message ids, adaptive upload/download pacing primitives, transfer byte accounting, and a meaningful compatibility layer for pre-3.x callers. The existing test suite in a clean build copy passes (`222 passed in 3.47s`), and bounded live smoke tests successfully exercised user and bot uploads/downloads, obfuscated transport, concurrent uploads, and update delivery.

The audit conclusion is nevertheless clear: **PyroBlack is not yet a mature, dependable, high-performance successor to Pyrogram**. Its most serious problems are not missing convenience methods. They are correctness and lifecycle defects in the transfer engine, unbounded buffering, update-state recovery gaps, fragile storage, cancellation/order races, and incomplete hardening of the MTProto pipeline. Several of these defects can silently produce truncated downloads, deadlock transfers, grow memory without bound, or lose update history under realistic failure conditions.

The highest-priority engineering program should therefore be:

1. **Rebuild the download engine around correctness-first streaming**: propagate failures, wake consumers when workers exit, use `Session.invoke` or an equivalent recovery path, bound buffered chunks independent of byte budget configuration, validate completion size, and never promote a partial file to success.
2. **Make every queue and task lifecycle bounded and owned**: download read-ahead, dispatcher queue, pending session updates, packet tasks, progress tasks, worker cleanup, and client shutdown all need explicit bounds, strong references, cancellation propagation, and deadlines.
3. **Create an ordered network/crypto pipeline**: the current obfuscated transports mutate shared CTR state in a shared executor before taking the TCP write lock. Encryption parallelism must never reorder frames or concurrently mutate stream state.
4. **Persist and recover update state correctly**: store `pts` and `qts`, prevent regression, enqueue before acknowledging state, handle `UpdatesTooLong`/`UpdateChannelTooLong` through gap recovery, and converge the duplicate `recover_gaps` implementations.
5. **Modernize storage without breaking sessions**: adopt asynchronous SQLite I/O, batched commits, cross-process locking, endpoint persistence, and crash-safe migration tests. PyroBlack currently depends on `aiosqlite-black` but still uses synchronous `sqlite3` in a one-thread executor.
6. **Fix lifecycle and event-loop ownership**: a `Client` constructed before `asyncio.run()` currently retains a non-running loop (`loop_matches_running False` in a direct local check). This contaminates task creation throughout sessions, media pools, and transfer workers.
7. **Upgrade schema support deliberately**: move first to a stable Layer 234-compatible schema and high-level wrappers; treat Layer 235-237/preview material as a separate compatibility branch until constructors are validated live. Do not repeat DzGram's approach of shipping preview constructors under a lower layer header without explicit isolation.
8. **Replace marketing with reproducible performance evidence**: the README claim of “3x faster” is unsupported by a benchmark harness. PyroBlack needs a permanent benchmark suite with workload shape, environment, account type, transport mode, commit hash, and raw metrics published per run.

If executed in the order below, PyroBlack can plausibly become the best-maintained Pyrogram-lineage client: PyroTGFork/Pyrofork API freshness, WZGram-style networking and storage discipline, selected DzGram transfer hardening, and PyroBlack's compatibility focus — without importing experimental or unnecessarily aggressive behavior wholesale.

---

## 2. Methodology, Evidence, and Limitations

### 2.1 What was inspected

The audit inspected actual source and commit history for:

| Repository | Commit audited | Role |
|---|---|---|
| [`pyrogram/pyrogram`](https://github.com/pyrogram/pyrogram) | `30de1e21e3e8b5949971ba0bba56bb818ba43b71` | upstream baseline |
| [`Mayuri-Chan/pyrofork`](https://github.com/Mayuri-Chan/pyrofork) | `6bbff464174ea80336e2352ce7679324d6acad09` | PyroBlack's pre-rebase feature ancestor |
| [`TelegramPlayground/PyroTGFork`](https://github.com/TelegramPlayground/PyroTGFork) | `a6f9112c1dad32a7ad5db38d53f34e91f15fbb27` | schema/API rebase source |
| [`rjriajul/wzgram`](https://github.com/rjriajul/wzgram) | `1ad0f39af5eba3ccaac11191271f609f72ca6fa0` | networking/storage/update-architecture reference |
| [`DownloaderZone/DzGram`](https://github.com/DownloaderZone/DzGram) | `e20cfb291d4d7e6c60e9aeb6510638d057576b22` | transfer-hardening and experimental-schema reference |
| [`eyMarv/pyroblack`](https://github.com/eyMarv/pyroblack) / [`irisXDR/pyroblack`](https://github.com/irisXDR/pyroblack) | `960ff31f52dc6f16e1c4e9a8e14f832ba12b689f` | target repository |

Generated raw modules are build artifacts (`hatch_build.py:28-40`), so tests were run against a temporary copied build tree (removed after use); the protected source checkout remained clean. No sub-agents were used. The requested `maxmode` skill was not available in this environment; the investigation was performed directly in this session.

### 2.2 Tests and measurements actually performed

* Existing test suite in copied build tree: `222 passed in 3.47s`.
* Live Telegram tests were deliberately small and bounded. They used the supplied bot token, API credentials, and premium user session string. Secrets are not reproduced here.
* Live smoke outcomes (single observations, **not benchmark claims**):
  * premium user connect: about `1.18s`;
  * 2 MiB upload: `2.03s` (about `0.98 MiB/s` on that run);
  * 2 MiB download integrity: true, `1.42s`;
  * 16 MiB upload: `4.97s` (about `3.22 MiB/s` on that run);
  * 16 MiB download integrity: true, `2.61s`;
  * 8 MiB upload over obfuscated mode 3: success in `3.46s`;
  * bot 8 MiB `save_file`: 16 parts in `3.20s` (about `2.50 MiB/s`);
  * two concurrent bot 8 MiB uploads: 32 total parts in `5.15s` (about `3.10 MiB/s` aggregate);
  * bot/user update delivery smoke: success.
* A deterministic fake-media-session repro proved the two most important download failure modes:
  * worker exception after first chunk produced `TRUNCATED_SUCCESS True` — a 1 MiB file was installed as successful even though 3 MiB were expected;
  * with fewer redundant workers the same failure produced `HANDLE_TIMEOUT_DEADLOCK` and an unretrieved worker exception.
* Manual serialization spot checks verified `_serialize_file_part()` output equality with generic TL serialization for sampled `SaveFilePart` and `SaveBigFilePart` values.

### 2.3 What was not proven

No sustained hundreds-of-gigabytes benchmark, 24-hour soak test, high-update-volume flood test, or cross-fork throughput comparison was run. This document therefore does **not** claim that PyroBlack, WZGram, or DzGram is faster than any other fork. Performance recommendations are architectural hypotheses until validated by the benchmark program in Section 13.

Live Telegram behavior under repeated `FloodWait`, DC migration, CDN re-upload, file-reference expiry, endpoint blackholing, or long-running process churn remains unverified. These are exactly the cases the roadmap tests must cover.

---

## 3. Repository Inventory

### 3.1 Snapshot comparison

| Repository | Observed head / date | Schema layer | Approx. constructors in `main_api.tl` | Test files / test functions (source count) | Architectural center of gravity |
|---|---:|---:|---:|---:|---|
| Pyrogram | `30de1e21`, 2024-12-23 | 158 | 1,619 | 3 / 35 | Original stable API; unmaintained core |
| Pyrofork | `6bbff464`, 2025-12-11 | 220 | 2,268 | 3 / 35 | API continuity and Bot API feature additions |
| PyroTGFork | `a6f9112c`, 2026-12-11 | 237 | 2,712 | 5 / 53 | Newest official schema/API surface |
| WZGram | `1ad0f39a`, 2026-11-22 | 234 | 2,630 | 34 / 1,130 | Networking, storage, update-state discipline, tests |
| DzGram | `e20cfb29`, 2026-12-12 | 234 header with 237 preview material | 2,721 | 26 / 222 | aggressive transfer hardening, broad API coverage, experimental schema |
| PyroBlack | `960ff31f`, 2026-10-25 | 228 | 2,457 | 8 / 169 source functions; 222 collected tests | compatibility plus WZGram-derived transfer/network architecture |

Constructor counts are raw TL-source counts, not proof of complete high-level wrappers. Test-function counts omit parametrization expansion and do not prove that fork test suites pass; only PyroBlack's suite was executed here.

### 3.2 Lineage and divergence

* PyroBlack and Pyrofork share merge-base `bf94b9e21` (2024-01-24); Pyrofork ultimately descends from Pyrogram `efac17198`/v2.0.106-era code.
* WZGram shares the final Pyrogram history through `30de1e21` (2024-12-23), then jumps directly to Layer 227 in 2026 and evolves rapidly afterward.
* PyroTGFork evolves directly from older Pyrogram history and emphasizes Bot API/schema freshness.
* DzGram starts as a squashed/rebranded PyroTGFork derivative (`c2feec6c`, 2026-08-07); it has no useful ordinary merge-base with the others because of history rewriting/squashing.
* PyroBlack began as a Pyrofork continuation, was rebuilt on PyroTGFork in `ee60e8f6` (2026-07-09), then selectively ported WZGram networking/upload design in `eb61cd2d` (2026-07-11) and much more extensively in `960ff31f` (`V3.0.8`, 2026-10-25).

This mixed ancestry is an opportunity, but also the central maintainability risk: PyroBlack currently contains architectural fragments with different invariants. The roadmap must unify those invariants rather than continue cherry-picking large divergent subsystems.

---

## 4. Historical Commit Analysis

### 4.1 PyroBlack evolution

Significant PyroBlack commits verified in the target repository:

| Commit | Date | Importance |
|---|---:|---|
| `330a431a` | 2026-05-10 | `PyroBlack v2.7.6 — parallel media sessions & network optimizations`; pre-rebase compatibility baseline |
| `ee60e8f6` | 2026-07-09 | `pyroblack v2.8.0 — Rebuilt on PyroTGFork Layer 227`; very large schema/API rebase |
| `477271e3` | 2026-07-10 | restored `FileStorage`, `MemoryStorage`, and dependency compatibility after the rebase |
| `0eefa483` | 2026-07-10 | attempted fix for `Session.start()` retry behavior on RPC errors |
| `e7a3059f` | 2026-07-11 | recognized that reconnect throttling stalled active uploads |
| `6522313b` | 2026-07-11 | hardened session-start retries with backoff/fail-fast intent |
| `eb61cd2d` | 2026-07-11 | major WZGram-inspired rearchitecture of session networking and uploads |
| `fe29c2f4` | 2026-07-14 | crypto executor injection/lifecycle work |
| `e526a0ad` | 2026-07-14 | configurable transport connection mode |
| `b50ec438` | 2026-07-16 | native MTProto packing and TCP throughput work |
| `fd128c59` | 2026-07-16 | reverted to a single-worker crypto executor after contention/ordering concerns |
| `eda408fc` | 2026-07-17 | `TgCrypto-pyroblack` integration and crypto fast paths |
| `2fe51dd2` | 2026-07-22 | Layer 228 community/ephemeral raw-schema support |
| `8aa317d8` | 2026-07-23 | increased TCP connect timeout to 10 minutes — now identified as a harmful availability regression |
| `192453ed` | 2026-07-24 | bounded retry backoff in session start |
| `69878417` | 2026-09-21 | added shared download byte budget and range iterator |
| `960ff31f` | 2026-10-25 | `V3.0.8`; largest networking/session/upload modernization commit, porting much of the WZGram model |

Historical observations:

1. **The rebase was necessary but lossy.** `ee60e8f6` modernized the schema at the cost of compatibility regressions that later commits had to repair. Future schema upgrades need the same compatibility test discipline from the start, not as follow-up patches.
2. **Transfer architecture changed faster than its invariants were encoded in tests.** `eb61cd2d` and `960ff31f` added parallelism, pools, pacing, and native crypto, but the current suite still lacks deterministic failure-injection tests for worker death, cancellation, transport ordering, storage loss, or partial completion.
3. **Some fixes treated symptoms rather than lifecycle causes.** `8aa317d8` increased connect timeout to 600 seconds; because `Connection.connect()` retries up to three times, a blackholed endpoint can occupy a session for roughly half an hour before outer logic can help (`pyrogram/connection/transport/tcp/tcp.py:66,135-143`). The correct fix is endpoint rotation, bounded deadlines, and cancellation — not longer blocking.
4. **Compatibility is a differentiator.** The v2.7.6 shims and tests are valuable, but one confirmed semantic defect remains: `raw.objects` legacy aliases are registered as strings after the generated object map has already been resolved to classes (`pyrogram/raw/_v276_compat.py:103`, `tests/test_compat_v276.py:219-225`). In v2.7.6 the map values were classes; current tests encode the wrong behavior.

### 4.2 WZGram evolution relevant to PyroBlack

WZGram is the most important architectural reference. Representative commits:

| Commit | Date | Relevance |
|---|---:|---|
| `eb551c71` | 2026-06-29 | jump to Layer 227 |
| `5440803a` | 2026-07-03 | broad crypto/CI/MTProto update |
| `51d32aff` | 2026-07-04 | aria2c-style dynamic parallel download queue |
| `e80d7c33` | 2026-07-05 | async `aiosqlite` storage with WAL |
| `e44599e1` | 2026-07-05 | session-string endpoint persistence |
| `1b3dd187` | 2026-07-17 | rate limiting/flood mitigation |
| `d3a89c2a` | 2026-07-18 | SQLite rewrite and many correctness fixes |
| `81f3f183`, `0c05879e` | 2026-07-24 | account-scaled upload pools and pacing |
| `0fe1d2a3` | 2026-08-05 | shared crypto pool/session hardening |
| `e22d045a` | 2026-08-13 | server-time synchronization for message ids |
| `abda01b4` | 2026-08-13 | commit peer/username/update-state writes for crash survival |
| `4d5b8da3` | 2026-08-13 | CDN downloads use redirected DC/auth correctly |
| `89a0fe95`, `a2c26040` | 2026-09-26 | recover missed updates, remember qts, never regress state |
| `acb31bf0` | 2026-10-06 | bound update batches waiting for handlers |
| `d3dfe87a` | 2026-10-07 | fetch missed updates after too-long notifications |
| `19396e4b` | 2026-10-31 | do not start update watchdog with `no_updates` |
| `6b68928c` | 2026-11-01 | channel-difference timeout must not drop a batch |
| `69c9f309` | 2026-11-22 | Layer 234 |

WZGram's implementations are not perfect — ordinary obfuscated transports still have the same stream-crypto ordering hazard, and its premium transfer defaults may be too aggressive — but its storage, update-state, bounded queueing, and test discipline are substantially ahead of PyroBlack.

### 4.3 DzGram evolution relevant to PyroBlack

DzGram's short history is dense and sometimes experimental. Representative commits:

| Commit | Date | Relevance |
|---|---:|---|
| `c2feec6c` | 2026-08-07 | forked/rebranded PyroTGFork as DzGram |
| `8e114bdb` | 2026-08-19 | parallel downloads and faster/reliable uploads |
| `047516f0` | 2026-08-30 | persistent per-DC upload session pool |
| `4eb09219` | 2026-09-08 | session lifecycle hardening/rate limiting |
| `5c82cd1e` to `8f4fcf73` | 2026-10-11/12 | transfer startup, bot concurrency, prefetch, first-byte latency work |
| `977d63d7` | 2026-10-13 | Layer 230 and auth-key handling correction |
| `eebcacaf` | 2026-10-16 | stop silent upload failures and refresh salts |
| `bbfca674` | 2026-10-30 | broken-pipe stall recovery and per-connection in-flight bounds |
| `5a83e7ac` | 2026-10-31 | never publish half-open transport during restart |
| `42c29bd0` | 2026-11-02 | restart sessions before retrying download failures |
| `168e54c7` | 2026-11-13 | transfer throughput, storage caching, dispatcher concurrency work |
| `d21322d9` | 2026-11-25 | audit fixes and Bot API 10.5 / Layer 235 work |
| `2ae998ef` | 2026-11-25 | rotate across Telegram-published DC IPs when default blackholes |
| `e20cfb29` | 2026-12-12 | Layer 237 preview material under Layer 234 header |

The most valuable DzGram contributions for PyroBlack are selective: file-reference refresh, flood-aware stall accounting, bounded worker cleanup, alternate-session retry for idempotent upload parts, explicit upload-part validation, endpoint rotation, and strong fake-transfer tests. The Layer 237-preview-under-234-header approach should **not** be copied as a default because even DzGram's own tests acknowledge that some preview RPC ids are rejected live (`tests/test_layer_234.py`, share-theme test comments).

### 4.4 Pyrofork and PyroTGFork evolution

Pyrofork's value is incremental compatibility and Bot API feature continuity: Layers 167-220, folders, stars/paid media, to-do/checklist APIs, and a security fix for path traversal (`2f2d5155`, 2025-12-11). PyroBlack already includes the path-traversal sanitization in `download_media.py:300-308` but is missing several later methods.

PyroTGFork's value is schema freshness and Bot API naming fidelity. It currently reaches Layer 237 (`a6f9112c`, 2026-12-11). PyroBlack should track stable schema changes from PyroTGFork, but not assume that raw schema presence implies safe high-level API design.


---

## 5. Cross-Fork Feature Comparison

### 5.1 Core architecture matrix

| Capability | Pyrogram | Pyrofork | PyroTGFork | WZGram | DzGram | PyroBlack |
|---|---|---|---|---|---|---|
| Current schema freshness | stale | moderately current | newest | current | current/experimental | behind |
| Persistent per-DC media-session pools | no | no | no | yes | yes | yes |
| Parallel upload pipeline | no | limited/legacy | no | yes | yes | yes |
| Parallel download pipeline | no | no | no | yes, bounded | yes | yes, but defective |
| Async SQLite storage | no | no | no | yes | no | no |
| Cross-process storage lock | no | no | no | yes | no | no |
| Server endpoint persistence in session storage | no | no | no | yes | partial/yes | no |
| Bounded dispatcher queue | no | no | no | yes (`maxsize=256`) | no | no |
| Bounded pending session updates | no | no | no | yes | no | no |
| pts+qts-aware update recovery | no | no | no | yes | partial/unclear | no |
| Dynamic loop ownership fix | no | no | no | yes | partial/unclear | no |
| Ordered stream-crypto guarantee | no | no | no | no | partial hardening | no |
| File-reference refresh during downloads | no | no | no | no | yes | no |
| DC endpoint rotation from config | no | no | no | yes/partial | yes | no |
| Broad fake-transfer fault tests | no | no | no | yes | yes | no |

This matrix is architectural, not a benchmark ranking. “Yes” means a serious implementation exists in source, not that it is correct under every workload.

### 5.2 High-level API comparison

Static AST comparison of public methods under `pyrogram/methods` found approximately 498 public method names in PyroBlack. Important gaps relative to the modern forks are grouped below. These are **high-level wrapper gaps**; some raw constructors already exist in PyroBlack's Layer 228 schema.

**Versus WZGram, major missing families:**

* stickers: `add_favorite_sticker`, `add_recent_sticker`, `change_sticker_set`, `clear_recent_stickers`, `create_new_sticker_set`, `delete_sticker_from_set`, `delete_sticker_set`, `get_favorite_stickers`, `get_owned_sticker_sets`, `get_recent_stickers`, `get_suggested_sticker_set_name`, `remove_favorite_sticker`, `remove_recent_sticker`, `reorder_installed_sticker_sets`, `replace_sticker_in_set`, `search_sticker_sets`, `search_stickers`, `set_custom_emoji_sticker_set_thumbnail`, `set_sticker_emoji_list`, `set_sticker_keywords`, `set_sticker_mask_position`, `set_sticker_position_in_set`, `set_sticker_set_thumbnail`, `set_sticker_set_title`, `upload_sticker_file`;
* chats/forum: `close_general_forum_topic`, `edit_folder`, `edit_general_forum_topic`, `hide_general_forum_topic`, `pin_forum_topic`, `reopen_general_forum_topic`, `set_chat_accent_color`, `set_chat_ttl`, `toggle_forum`, `toggle_slow_mode`, `unhide_general_forum_topic`, `unpin_all_forum_topic_messages`, `unpin_all_general_forum_topic_messages`, `unpin_forum_topic`, `update_channel_color`;
* messages/polls/widgets: `delete_participant_reaction`, `delete_participant_reactions`, `delete_scheduled_messages`, `edit_fact_check`, `edit_message_widget_data`, `edit_shared_widget_data`, `get_poll_results`, `get_poll_stats`, `get_rich_message`, `send_scheduled_messages`, `send_shared_widget`, `send_widget`, `summarize_text`;
* decorators: business connection/message/deletion/edit handlers, reaction/reaction-count handlers, message-generation-stopped, purchased-paid-media, shared-widget/query, TON wallet state;
* ephemeral messaging: send/edit/delete/welcome-message family;
* TON wallet/share-theme/no-paid-message/widget experimental families.

**Versus Pyrofork:** PyroBlack still lacks `add_task_to_todo`, `delete_scheduled_messages`, `send_todo`, `set_todo_tasks_completion`, `convert_gift`, `get_stars_transactions`, `get_stars_transactions_by_id`, `on_purchased_paid_media`, and `remove_error_handler`.

**Versus PyroTGFork:** the direct public-method diff is small (`get_chat_administrators`, `get_user_personal_chat_messages_count`), but raw schema freshness is six to nine layers ahead of PyroBlack depending on whether preview material is counted.

### 5.3 A-E adoption classification

**A — essential, adopt/fix first**

1. Correct download failure propagation, bounded read-ahead, completion validation, worker wakeups, and invoke/recovery semantics.
2. Ordered transport encryption/write pipeline with immutable or per-frame crypto state.
3. Bounded dispatcher/session-update queues and strong task ownership.
4. pts/qts-aware update-state persistence and recovery.
5. Async, crash-safe, endpoint-aware SQLite storage with locking and migration tests.
6. Cancellation-safe upload/download lifecycle with deadlines.
7. Auth-key validation ordering and native/pure-Python crypto equivalence tests.
8. Stable schema upgrade path with compatibility tests.

**B — valuable, adopt selectively after core correctness**

1. File-reference refresh using source-message context (DzGram `client.py:1746-1778`, `download_media.py:267-273`).
2. Endpoint rotation/config-driven DC selection (DzGram `2ae998ef`, WZGram `get_dc_option`/`get_session` design).
3. CDN hash caching/validation corrections and reuse of initial hashes.
4. Respectful adaptive pacing for all account types, including premium, with explicit opt-in tuning rather than unpaced defaults.
5. Ephemeral message high-level API — raw constructors already exist in PyroBlack (`compiler/api/source/main_api.tl:3132-3136`).
6. Forum-topic management, reaction/business update decorators, scheduled-message management, poll result/stat APIs.
7. MTProxy/fake-TLS/WEB relay proxy support, treated as compatibility/accessibility rather than performance.
8. Hybrid/persistent storage engines after base SQLite correctness is fixed.

**C — optional, evaluate only with explicit demand and stable upstream evidence**

1. Rich-message widgets, shared widgets, AI compose/transcription, share themes, no-paid-message tokens.
2. TON wallet state/operations. These are financially sensitive and should be isolated behind explicit APIs and tests.
3. Community/feed APIs not yet stable across official schema releases.
4. Alternative crypto backends such as `warpcrypto`; benchmark and contract-test before replacing `TgCrypto-pyroblack`.
5. Custom session-string encodings. They may help diagnostics but create migration/interoperability risk.

**D — unnecessary duplication or low priority**

1. Singular/plural convenience aliases where a Pyrogram-compatible plural method already exists.
2. Public rate-limiter micromanagement APIs if internal adaptive gates can provide the same protection with less surface area.
3. Blindly increasing session counts, worker counts, burst sizes, or inflight limits without measured bottleneck analysis.
4. Copying WZGram's current upload implementation wholesale; PyroBlack already contains most of it. Further differentiation should come from correctness fixes and selected DzGram hardening.

**E — harmful or unsafe as currently designed; reject or redesign**

1. Unpaced premium upload behavior. PyroBlack computes `rate_limit=300` for premium but then sets `_paced = is_bot or not is_premium`, so premium is effectively unpaced (`save_file.py:254-263,306-312`). This conflicts with the goal of avoiding unnecessary Telegram API pressure.
2. Language/design treating additional connections as a way to “bypass” shaping. Multiple media connections are legitimate when bounded and consistent with Telegram client behavior, but PyroBlack must not market or tune them as safeguard bypasses.
3. Shipping preview Layer 237 constructors under a Layer 234 header without an explicit experimental namespace or feature flag.
4. Unbounded queues/read-ahead under the rationale of speed. They convert network or handler slowness into memory failure.
5. Long blocking timeouts as availability fixes.

---

## 6. PyroBlack Architecture Assessment

### 6.1 Strengths worth preserving

1. **Persistent media pools:** `_media_pool()` aggregates demand and reuses sessions instead of rebuilding TCP/auth handshakes per file (`client.py:460-477`, pool implementation around `client.py:2051+`). This is architecturally correct when bounded and leased properly.
2. **Upload serialization fast path:** `_serialize_file_part()` avoids double serialization for 512 KiB parts (`session/session.py:56-83`) and sampled outputs match generic TL serialization.
3. **Native crypto fast path:** `pyrogram/crypto/mtproto.py` uses native `pack_message`/`unpack_message` when available with a pure-Python fallback.
4. **Server-synchronized monotonic msg ids:** `session/internals/msg_id.py` uses monotonic time, server synchronization, and reset-on-rejection logic broadly aligned with WZGram.
5. **Transfer pacing primitives exist:** `AdaptiveBucket`, `RequestGate`, `ByteBudget`, and `ReadAhead` in `streaming.py` are useful building blocks.
6. **Read/write separation and bounded inflight media invokes:** media invokes are capped by `_invoke_semaphore` inside `Session.invoke` (`session/session.py` constants at `106-124`, invoke path at `864+`).
7. **Compatibility ambition:** legacy kwargs, storage migration, raw constructor aliases, and `preload` compatibility reduce user migration friction.

### 6.2 Architectural weaknesses

1. **No single transfer-owner abstraction.** Uploads, downloads, pools, reapers, byte budgets, pacing, and cancellation are coordinated by ad-hoc closures inside large methods. This makes invariants hard to test and explains the worker-death and memory bugs.
2. **Task ownership is diffuse.** Fire-and-forget tasks exist in session packet handling, update handling, dispatcher registration, `stop(block=False)`, `download_media(block=False)`, and worker startup. There is no equivalent of WZGram's `utils.run_in_background` strong-reference lifecycle helper.
3. **Client loop binding is wrong for a common asyncio pattern.** The constructor assigns `self.loop = utils.get_event_loop()` (`client.py:525`). A direct local check constructing a client before `asyncio.run()` showed the stored loop is not the running loop and is not running at all.
4. **The public transport factory is dead API.** `Client.__init__` accepts `protocol_factory` (`client.py:372-374`) and stores it (`client.py:420-421`), but no session or connection construction path reads it. Users cannot actually inject a custom TCP transport through this parameter.
5. **Connection-mode implementation is mode number based and partially undocumented.** Numeric modes 1-5 are hard to reason about and interact with stream crypto correctness. Transport selection should be explicit, typed, tested, and documented.
6. **Storage and networking have incompatible lifecycle assumptions.** Sessions can restart while storage is closed, media reapers can stop sessions still logically leased, and `terminate()` has no global deadline.

---

## 7. Detailed Core Subsystem Audit

### 7.1 MTProto session and networking

**Relevant files:** `pyrogram/session/session.py`, `pyrogram/session/auth.py`, `pyrogram/connection/connection.py`, `pyrogram/connection/transport/tcp/*.py`.

#### Confirmed defects

1. **Obfuscated transport stream-crypto race.** `tcp_abridged_o.py:77-87` and `tcp_intermediate_o.py` encrypt `data` in the shared executor before calling the superclass send lock. `aes.ctr256_encrypt` mutates the shared CTR `iv`/`state` (`crypto/aes.py`). With native crypto available, the shared executor has multiple workers. Concurrent sends can therefore:
   * mutate the same CTR state concurrently; and/or
   * acquire the TCP write lock in completion order rather than invocation order.

   This is a confirmed design race in modes 3/4. Live corruption was not observed in the bounded smoke test; treat runtime frequency as unknown. The fact that one 8 MiB mode-3 upload succeeded does not refute the race.
2. **Connect timeout is operationally dangerous.** `TCP.CONNECT_TIMEOUT = 600` (`tcp.py:66`). `Connection.connect()` retries up to three times, so a blackholed endpoint can pin a session for roughly 30 minutes before outer retry logic gets control.
3. **All `RPCError` subclasses are retried together during session start.** `Session.start()` (`session/session.py:223-344`) does not adequately separate fatal auth errors, FloodWait, and transient network failures. This can delay correct failure surfacing or repeatedly invoke operations that should not be retried blindly.
4. **Updates are fire-and-forget.** `session.py:609` uses `self.client.loop.create_task(self.client.handle_updates(msg.body))` with no bound, strong task reference, ordering guarantee, or exception ownership.
5. **Packet handling can reorder side effects.** `session.py:730` creates concurrent `_handle_packet_wrapper` tasks. Individual result futures are keyed by msg id, so RPC replies remain correct, but update dispatch order and connection-state transitions can interleave.
6. **Transport 429 is not handled as a first-class pressure signal.** `TRANSPORT_ERRORS` includes 429 (`session.py:134-136`), but the invoke/path integration is incomplete compared with RPC FloodWait handling.
7. **`protocol_factory` is dead API**, as noted above.

#### High-confidence risks

1. **No frame-size cap.** WZGram uses a maximum frame guard (`MAX_FRAME_SIZE = 0xFFFFFF * 4`); PyroBlack does not. Malformed length prefixes could cause excessive allocation or hangs.
2. **No proactive future-salts refresh.** `BadServerSalt` is adopted and a `FutureSalts` response can satisfy a request, but the session never proactively invokes `GetFutureSalts`; this can degrade long-running session resynchronization.
3. **No endpoint rotation.** Sessions use static DC endpoints rather than config-provided alternatives. DzGram's `2ae998ef` is directly relevant.
4. **Slow consumers can monopolize event-loop crypto/serialization.** Inline crypto below 32 KiB is sensible, but large packets still involve serialization/copying work that should be bounded and measured.

### 7.2 Cryptography and authorization-key creation

**Relevant files:** `pyrogram/session/auth.py`, `pyrogram/crypto/aes.py`, `pyrogram/crypto/mtproto.py`.

1. **DH security checks happen later than they should.** In `auth.py`, `SetClientDHParams` is sent and key material is computed before the section labeled “Security checks” (`auth.py:214-236`). Because `g_b` is a public Diffie-Hellman value this is not automatically a key leak, but validation is still happening after commitment instead of before state acceptance. DH prime, `g_a`, `g_b`, response type, nonce, and hash validation should be ordered so invalid input is rejected before any derived key is accepted or used.
2. **`delta_time` is computed but not meaningfully used.** Time synchronization during auth should feed the same server-offset mechanism used by msg ids.
3. **`pack()` writes data twice.** This is wasteful and indicates insufficient contract coverage.
4. **Server-DH failure alternatives are not explicit.** DzGram validates `DhGenOk`/`new_nonce_hash1`; WZGram validates response type but not fully the hash. PyroBlack should implement complete validation once, with tests.
5. **Native crypto contract tests are insufficient.** The native and pure-Python implementations must agree exactly on valid packets, truncated packets, tampered auth-key ids, tampered msg keys, seqno/msgid invalidity, and exception types. Current WZGram tests are broader than PyroBlack's but still do not prove full tamper equivalence.

### 7.3 Upload engine

**Relevant file:** `pyrogram/methods/advanced/save_file.py`.

#### Strengths

* persistent media-session pool reuse;
* bounded queue sized by workers (`save_file.py:294-300`);
* process/loop-wide read-ahead slots (`save_file.py:296`);
* upload-specific manual serialization;
* account-aware nominal pool sizing;
* adaptive token bucket;
* progress based on acknowledged parts rather than queued parts (`save_file.py:429-432`);
* stall detection when the queue remains full (`save_file.py:387-409`);
* workers drain queued parts before sessions are released.

#### Confirmed or high-confidence defects

1. **Read buffering bypasses memory accounting.** `read_batch()` reads up to `min(PART_SIZE*n_workers, MAX_BATCH)` (`save_file.py:201-207`) and the loop prefetches the next batch before consuming the current one (`save_file.py:343-347`). At default concurrency, as much as roughly 8 MiB per upload can sit outside `ReadAhead` accounting. With `MAX_CONCURRENT_TRANSMISSIONS = 16` (`client.py:291`), this alone can approach 128 MiB before queue payloads, network buffers, object copies, and application memory.
2. **Premium upload is nominally limited but actually unpaced.** Rate limit 300 parts/s is computed but `_paced` is false for premium (`save_file.py:254-263,306-312`). This is both inconsistent and unnecessarily aggressive.
3. **Cancellation can wait for workers inside sleeps/retries.** `_stop_workers()` tries sentinel delivery and then awaits all workers (`save_file.py:66-93`). A worker may be inside repeated FloodWait sleeps (`save_file.py:191-199`) or session recovery. Cancellation of the outer upload does not necessarily propagate promptly to those sleeps, so shutdown/cancellation can stall far beyond user expectations.
4. **Stall accounting is not flood-aware.** DzGram tracks flood time and prevents the stall clock from expiring while the server explicitly directed a cooldown. PyroBlack's `STALL_TIMEOUT` can fire even when behavior is compliant with FloodWait.
5. **Missing-part semantics are under-validated.** DzGram validates `file_part` ranges and distinguishes refused parts. PyroBlack can make ambiguous progress/failure decisions for invalid part uploads.
6. **Retry policy treats many unlike failures alike.** Idempotent part resend on an alternate ready session is valuable; permanent boolean false/refusal and auth failure should fail fast instead of consuming the same retry budget.
7. **No upload-specific public telemetry.** Operators cannot inspect queue depth, acknowledged parts, flood seconds, per-session failures, or current paced rate without patching internals.

#### Memory model estimate

At default settings, `MAX_READ_AHEAD_CHUNKS=64` caps queued 512 KiB parts at about 32 MiB process/loop-wide (`client.py:312-314`). This is good but incomplete. Add unaccounted batch buffers (up to roughly 8 MiB per active upload), socket/crypto copies, and application objects. A safe redesign must account for **all** payload lifecycle stages: file buffer → queued RPC bytes → encrypted frame → socket buffer.

#### Sustained and concurrent-upload behavior

`save_file_semaphore` allows up to `MAX_CONCURRENT_TRANSMISSIONS=16` concurrent uploads per client (`client.py:291,484`). The media-session pool demand is aggregate and capped at 16 sessions, but pacing is **not** aggregate: every upload constructs its own `AdaptiveBucket` (`save_file.py:306-312`). Thus 16 bot uploads can each admit up to the bot default of 32 parts/s before feedback, for a nominal aggregate far above the per-account rate any single upload was designed to respect. The read-ahead semaphore is shared, but it bounds memory, not request rate. This is a significant API-pressure design gap for sustained bots.

Sustained operation also amplifies lifecycle weaknesses:

* sessions may remain in use while appearing idle during FloodWait sleeps;
* worker retry budgets are per part and per upload, not coordinated account-wide;
* every upload prefetches independently, so memory scales with transfer count even when the shared part queue is bounded;
* pool growth is demand-based, but there is no feedback path that shrinks concurrency when FloodWait frequency rises across the account;
* progress reflects acknowledged parts, which is correct, but operators cannot observe the difference between queued, inflight, flood-sleeping, and failed parts.

A correct sustained-upload design needs one account/DC upload gate shared by all transfers, separate from per-transfer fairness scheduling. Per-file progress can remain independent; FloodWait feedback and request admission cannot.

### 7.4 Download engine

**Relevant file:** `pyrogram/client.py`, especially `handle_download()` and `get_file()`.

This is currently the weakest core subsystem.

#### Confirmed defects

1. **Truncated download can be reported as success.** `get_file()` catches broad exceptions and only logs them (`client.py:1920-1923`). The generator can therefore terminate normally after an internal failure. `handle_download()` then moves the temporary file into place as if complete (`client.py:1397+`). The deterministic fake-session repro produced a 1 MiB output for an expected 3 MiB file and printed `TRUNCATED_SUCCESS True`.
2. **Parallel worker failure can deadlock the consumer.** Workers are started at `client.py:1785-1788` without done callbacks that set `data_ready`. If the last active worker fails while the needed offset is absent, the consumer can sleep forever at `client.py:1791-1803`; the repro printed `HANDLE_TIMEOUT_DEADLOCK`.
3. **Workers bypass `Session.invoke`.** They call `s.send(..., timeout=30)` directly (`client.py:1734-1741`). This bypasses invoke-level retry/recovery, `_invoke_semaphore`, `_wait_started()` semantics, sleep-threshold policy, and consistent error classification.
4. **A failed start wait is suppressed and then the session is used anyway.** `client.py:1727-1732` suppresses `asyncio.TimeoutError` while waiting `s.is_started`; there is no substitute recovery path before `s.send`.
5. **Buffered download memory is unbounded by default.** All remaining chunk offsets are inserted into `work` at once (`client.py:1693-1699`). Workers greedily fill `received` (`client.py:1701,1779`) regardless of consumer speed. The process-wide `ByteBudget` exists but defaults to disabled (`streaming.py:190`). A slow consumer can therefore buffer an entire multi-GB file in memory.
6. **Even when enabled, byte budget is not a complete ordering/read-ahead abstraction.** It tracks bytes but not chunk count/order/ownership. WZGram's `ReadAhead` slot pattern is clearer and should be combined with bytes.
7. **No file-reference refresh.** DzGram captures `(chat.id, message.id)` in `download_media` and refreshes expired references. PyroBlack has no equivalent.
8. **No completion checksum/size contract.** At minimum exact received byte count must equal expected size when known; for resumable/ranged downloads the completion contract must be explicit.
9. **CDN path is inefficient and potentially incorrect at boundary conditions.** PyroBlack re-fetches hashes per chunk and does not cache/reuse initial hash sets. Its hash slicing assumes contiguous responses rather than honoring each hash's explicit offset as WZGram does.
10. **Parallel lane selection is static.** Fixed session assignment does not react to a dead lane or rebalance work. This amplifies worker failure and reaper interactions.

#### Required design direction

The download engine should be rewritten as a small explicit state machine:

* one producer scheduler owns offsets and lane assignment;
* bounded per-stream read-ahead is mandatory even if process byte budget is disabled;
* every worker has a done callback waking the consumer;
* any worker exception is terminal unless a retry policy explicitly reassigns that offset;
* all invokes use the normal session recovery path or a documented media-invoke equivalent;
* a transfer either yields exactly the requested byte range or raises;
* temporary files are promoted only after size/integrity validation;
* cancellation releases reservations even if workers do not exit cleanly.

### 7.5 Media-session pool and reaper

`MEDIA_POOL_CAP=16`, idle timeout 300s, reap interval 60s (`client.py:299-310`). Uploads participate in `_media_pool` leases; downloads call `_get_media_session_pool` directly. The reaper preserves sessions with pending `session.results`, active restart, or recent `last_used`.

High-confidence risk: during long or repeated FloodWait sleeps, a worker can logically own a session while `results` is empty and `last_used` becomes old. The reaper may stop that session after about 300 seconds even though a transfer lane is still alive. The lease model must be unified across uploads/downloads, with explicit lane ownership tokens independent of transient RPC state.

Additional pool issues:

* no global cross-client connection budget;
* no telemetry exposing pool size/age/lease state;
* no clear separation between main-account media auth and foreign-DC exported auth invariants;
* CDN sessions are created independently rather than managed as first-class pooled sessions;
* `_media_pool_auth_key` clones keys without the endpoint-selection and locking discipline of WZGram's unified `get_session`.

### 7.6 Update processing and dispatcher

**Relevant files:** `pyrogram/client.py`, `pyrogram/dispatcher.py`, `pyrogram/session/session.py`, `pyrogram/methods/advanced/recover_gaps.py`.

1. **Dispatcher queue is unbounded** (`dispatcher.py:156`). WZGram uses `asyncio.Queue(maxsize=256)` plus timeout/drop semantics.
2. **State is persisted before dispatch.** `handle_updates` stores update state before putting updates into the dispatcher queue. A crash after the write but before handler execution loses updates permanently.
3. **`qts` is discarded.** Current update-state handling passes/stores `None` or uses `qts=0` in difference recovery. Secret-chat/encrypted-message sequencing is therefore incorrect or at least not durable.
4. **Too-long updates are only logged.** `UpdatesTooLong` and `UpdateChannelTooLong` should trigger bounded gap recovery. WZGram implements `_recover_too_long` and per-channel state logic.
5. **Duplicate divergent recovery implementations.** `methods/advanced/recover_gaps.py` and the later `Client.recover_gaps` in `client.py` have different stale-error behavior. One catches stale timestamp errors and continues indefinitely; the other breaks. This must be converged into one tested implementation.
6. **`GetDifference` uses `qts=0`.** This is a correctness bug for qts-bearing streams.
7. **No regression prevention.** WZGram refuses to move stored pts/qts backwards; PyroBlack does not.
8. **Watchdog starts even when `no_updates=True`.** `initialize.py:58` creates `updates_watchdog_task` unconditionally; WZGram fixed this in `19396e4b`.
9. **Dispatcher shutdown can hang.** `stop()` enqueues sentinels and awaits workers without a timeout (`dispatcher.py:399+`). `add_handler`/`remove_handler` are fire-and-forget tasks (`dispatcher.py:418,435`), so registration state is race-prone across restart.
10. **Cross-worker ordering is not guaranteed.** Multiple dispatcher workers mean updates for the same peer can be processed out of order. Either document group ordering or implement keyed/sequential lanes.

### 7.7 Storage and session persistence

**Relevant file:** `pyrogram/storage/sqlite_storage.py`.

1. **Synchronous SQLite despite async dependency.** PyroBlack depends on `aiosqlite-black` but uses `sqlite3` in a single-thread executor. WZGram's `aiosqlite` implementation is the right direction.
2. **No cross-process lock.** Two processes opening the same session can corrupt state or race migrations. WZGram uses a lock file with `fcntl.flock`; PyroBlack should implement equivalent semantics with documented portability and fail-fast behavior.
3. **No server endpoint persistence.** `server_address`/`port` are absent. Session strings/files can reconnect to inappropriate endpoints after migration, IPv6 changes, or config changes.
4. **No multi-DC auth-key persistence model.** Media/CDN auth state is recreated rather than managed as durable per-DC material.
5. **`open()` blocks the event loop.** `sqlite_storage.py:464` calls `.result()` synchronously on executor submission.
6. **Every open runs `VACUUM` (`sqlite_storage.py:187`).** This is expensive and unnecessary on routine startup.
7. **Fragile accessor dispatch.** `inspect.stack()[2].function` at `sqlite_storage.py:634,645` is brittle and hard to audit.
8. **Sentinel misuse.** `_update_state_impl(self, value: tuple = object)` uses the `object` class rather than a unique instance sentinel.
9. **Write batching/crash semantics are weak.** Peer, username, and update-state writes need explicit commit/batching policy with tests for crash windows.

### 7.8 Client lifecycle and async architecture

1. **Wrong-loop ownership** is confirmed for clients constructed before `asyncio.run()`.
2. **`terminate()` has no bounded global deadline.** Dispatcher stop, media pool close, watchdog cancellation, and session stop can compose into an indefinite shutdown.
3. **`stop(block=False)` creates an untracked task.** Failure or hangs are invisible.
4. **Restart semantics are fragile.** Handler groups can be cleared or duplicated depending on path; media sessions, storage state, and in-flight invokes need a single ownership model.
5. **Fire-and-forget downloads.** `download_media(block=False)` uses `create_task` (`download_media.py:358-361`) without exposing the task or retaining it. Exceptions can become “never retrieved”.
6. **`updates_watchdog` starts even when updates are disabled**, as noted above.
7. **Constructor API contains dead or misleading arguments.** `protocol_factory` is dead; `max_download_workers` is stored only for compatibility and not internally read; comments around media pool/session reuse sometimes overstate what is implemented.

### 7.9 Schema, compatibility, and public API

1. **Schema is behind.** PyroBlack is Layer 228 while WZGram is 234, PyroTGFork 237, and DzGram contains 237-preview material. The gap affects raw constructors, high-level wrappers, entity parsing, and Bot API behavior.
2. **Raw compatibility alias defect is confirmed.** `raw.objects[0xF40C0224]` currently returns a string. Generated entries resolve to classes. Direct runtime output: `<class 'str'> pyrogram.raw.functions.channels.CreateForumTopic`, while ordinary entries are `<class 'type'>`.
3. **Python version metadata conflicts with syntax.** `pyproject.toml` declares `requires-python = ">=3.9"`, but runtime-evaluated PEP 604 annotations exist in files without `from __future__ import annotations` (`types/user_and_chats/chat_photo.py`, `session/internals/msg_factory.py`). Either drop 3.9 honestly or add future annotations/compatible types everywhere.
4. **README performance claim is unsupported.** “3x faster” must be removed or tied to reproducible benchmark artifacts.
5. **No documented migration matrix.** Users need exact behavior for Pyrogram 2.0, PyroBlack 2.7.x, Pyrofork, Kurigram, WZGram, session strings/files, raw constructor lookups, renamed kwargs, and storage migration.


---

## 8. Performance Opportunities

These are opportunities, not proven speedups. Each must be validated by the benchmark program before any performance claim is documented.

### 8.1 Correct ordered parallelism in crypto/network path

Current design chooses between inline crypto and unordered offload. A better design is a **per-connection ordered pipeline**:

1. assign monotonic frame sequence numbers at invocation;
2. serialize/encrypt in worker slots only if the encryption context is independent per frame or stream state is advanced deterministically under one owner;
3. hand completed frames to a single writer in sequence order;
4. cap reordering buffers;
5. property-test ordering and CTR equivalence under randomized completion order.

For CTR modes, the safest initial implementation is one crypto owner per connection. Parallelism can still be achieved across independent connections without corrupting a stream. Batching multiple already-serialized MTProto messages into one encryption/write unit is safer than encrypting arbitrary concurrent frames independently.

### 8.2 Memory-aware streaming

* Make per-stream download read-ahead mandatory, not dependent on process budget configuration.
* Account file-read prefetch, queued RPC payloads, encrypted frames, received chunks, and user-visible buffers in one transfer memory model.
* Expose `transfer_memory_bytes`, queue depth, inflight count, and flood-cooldown metrics.
* Use sane defaults first (for example tens of MiB per process, not unbounded), then tune with measurements.

### 8.3 Pool sizing and connection efficiency

Persistent pools avoid repeated TCP/auth setup, but more sockets are not inherently better. Implement adaptive pool sizing based on measured throughput, RTT, FloodWait frequency, and failure rate. Set hard process/per-client ceilings. Treat premium as a higher budget, not an exemption from pacing.

### 8.4 Reduce serialization/copy overhead

* Extend manual serialization coverage only where profiles show benefit.
* Contract-test every manual serializer against generic TL output across boundary lengths (0, 1, 252, 253, 254, 255, 512 KiB-1, 512 KiB).
* Evaluate `memoryview`/bytes lifetime before introducing zero-copy complexity. Correctness and reference lifetime clarity matter more than small allocation savings.

### 8.5 Storage write batching

WZGram's `_AUTO_COMMIT_INTERVAL`/`_AUTO_COMMIT_SECONDS` pattern can reduce SQLite overhead while preserving crash windows. Batching must be explicit: update state commits only after enqueue durability requirements are satisfied; peer/cache writes can be loss-tolerant, auth/state writes cannot.

### 8.6 Update processing

High update volume currently creates unbounded tasks/queues and can reorder work. A bounded ingestion path with keyed ordering and overload telemetry may improve both latency stability and memory behavior. Handler execution can remain concurrent across independent keys.

---

## 9. Bug and Edge-Case Inventory

### 9.1 Confirmed defects

| ID | Severity | Defect | Evidence | Required fix |
|---|---|---|---|---|
| C1 | Critical | Truncated download can be promoted as successful | broad swallow `client.py:1920-1923`; deterministic repro `TRUNCATED_SUCCESS True` | propagate terminal failure; validate byte count; promote temp file only after complete |
| C2 | Critical | Parallel download worker failure can deadlock consumer | no worker done wakeups `client.py:1785-1803`; repro `HANDLE_TIMEOUT_DEADLOCK` | done callbacks/event wakeup plus terminal error propagation |
| C3 | Critical | Download memory unbounded by default | all work queued `client.py:1693-1699`; `received` grows `1701,1779`; budget disabled `streaming.py:190` | mandatory bounded read-ahead slots plus byte budget |
| C4 | Critical | Obfuscated transport stream crypto can race/reorder | executor encryption before write lock `tcp_abridged_o.py:77-87`; mutable CTR state in `crypto/aes.py` | ordered per-connection crypto/write pipeline |
| C5 | High | Client constructed before `asyncio.run()` binds wrong/non-running loop | constructor `client.py:525`; direct check `loop_matches_running False` | dynamic running-loop resolution like WZGram; remove stale loop reuse |
| C6 | High | `protocol_factory` constructor argument is dead | accepted/stored `client.py:372-374,420-421`; no usage in session/connection | implement or deprecate/remove with migration note |
| C7 | High | `raw.objects` legacy aliases are strings, unlike v2.7.6/classes | `_v276_compat.py:103`; runtime type check; wrong assertion `tests/test_compat_v276.py:219-225` | register alias classes after generated resolution; fix tests |
| C8 | High | qts not persisted/used; `GetDifference` uses `qts=0` | update handling in `client.py` around 920-1172 | qts-aware state schema and recovery |
| C9 | High | too-long updates only logged, not recovered | `client.py` update handling | invoke bounded gap recovery as WZGram does |
| C10 | High | update state stored before dispatch | `client.py` `handle_updates` ordering | enqueue/durably sequence before acknowledging state; define crash semantics |
| C11 | Medium | DH security validation occurs after key exchange send/key computation | `session/auth.py:214-236` | validate response type, nonce hashes, DH parameters before accepting derived key state |
| C12 | High | update watchdog starts with `no_updates=True` | `initialize.py:58`; WZGram fix `19396e4b` | conditional watchdog startup |
| C13 | Medium | direct parallel-download `Session.send` bypasses recovery/backpressure | `client.py:1734-1741` | use media-aware `invoke` path or equivalent controlled primitive |
| C14 | Medium | suppressed `is_started` timeout still uses session | `client.py:1727-1732` | fail/restart lane rather than continue |
| C15 | Medium | download path re-fetches CDN hashes and does not honor explicit hash offsets robustly | CDN branch in `client.py`; compare WZGram hash helpers | cache and validate coverage by offset |
| C16 | Medium | Python >=3.9 metadata conflicts with PEP 604 syntax in some modules | `pyproject.toml`; `chat_photo.py`; `msg_factory.py` | choose >=3.10 or add compatible annotations |
| C17 | Medium | premium upload pacing setting is computed but bypassed | `save_file.py:254-263,306-312` | pace all accounts; expose opt-in tuning |
| C18 | Medium | README “3x faster” unsupported | `README.md` | remove or replace with reproducible benchmark data |
| C19 | High | concurrent uploads each have independent pacers, so account-wide upload pressure is uncoordinated | per-upload bucket `save_file.py:306-312`; up to 16 transmissions `client.py:291,484` | shared account/DC upload admission gate plus per-transfer fairness |

### 9.2 High-confidence risks requiring targeted tests

| ID | Severity | Risk | Evidence | Test needed |
|---|---|---|---|---|
| R1 | High | media reaper can stop a logically leased session during long FloodWait | reaper uses `results`/`last_used`; sleeps can leave both idle-looking | fake FloodWait >300s with reaper clock injection |
| R2 | High | blackholed endpoint can stall session for roughly 30 minutes | `CONNECT_TIMEOUT=600` and 3 connection attempts | blackhole connect test with clock/timeout measurement |
| R3 | High | update order can reorder through packet tasks/dispatcher workers | fire-and-forget tasks `session.py:609,730`; multiple workers | sequenced fake packets and keyed ordering assertions |
| R4 | High | cancellation of upload can hang in worker retry/FloodWait cleanup | `_stop_workers` `save_file.py:66-93`; sleep loop `191-199` | cancellation during injected flood sleep |
| R5 | High | future salts are not proactively refreshed | no `GetFutureSalts` call in session recovery | protocol-unit test with bad salt/future-salts sequence |
| R6 | Medium | malformed TCP frame length can allocate/hang without frame cap | no equivalent max frame guard | malicious frame fuzz test |
| R7 | Medium | transport-429 pressure not treated coherently | constant exists but policy unclear | fake transport error test |
| R8 | Medium | packet handler concurrency may reorder connection-state transitions | `_packet_semaphore` task fanout | chaos ordering test |
| R9 | Medium | upload stall timeout can fire during legitimate server-directed cooldown | no `_last_flood` equivalent | fake repeated FloodWait test |
| R10 | Medium | CDN hash validation may reject/accept incorrectly at non-aligned or sparse ranges | slicing by index rather than explicit offsets | synthetic CDN hash-chain boundary tests |
| R11 | Medium | `raw.objects` compatibility may affect downstream dynamic constructors even though dead constructor ids are not server-accepted | confirmed type mismatch | downstream compatibility fixture |
| R12 | Medium | fire-and-forget task exceptions become “never retrieved” throughout lifecycle | several create_task call sites | global task owner with exception callbacks |

### 9.3 Edge cases needing explicit behavior

* zero-length and unknown-length downloads;
* exact chunk-boundary EOF;
* offset downloads starting/ending inside a chunk;
* file smaller than one chunk;
* file reference expires mid-download;
* CDN reupload request mid-stream;
* session stopped by reaper while a worker is sleeping;
* worker completion order inversion;
* FloodWait longer than configured cap;
* transport reset immediately after a server ack;
* process crash after update-state write but before handler completion;
* two processes opening same `.session` file;
* session file migrated from v2/v4/v6 schemas;
* client constructed in one loop and started in another;
* `stop()` called while `start()` or `restart()` is in progress;
* download cancellation while workers hold byte reservations;
* media file names that are empty, `.`, `..`, contain NULs, or use platform-specific separators;
* IPv6 literal endpoints in exported/imported session strings.

---

## 10. Missing Features and Integration Opportunities

### 10.1 Stable high-level feature families worth adding after core fixes

1. **Ephemeral messages** — send/edit/delete/report/callback answer/welcome-message management. Raw Layer 228 support already exists, so wrappers and parsing are the main work.
2. **Forum management** — pin/unpin, close/reopen, hide/unhide general topic, toggle forum/slow mode, edit folder/topic metadata.
3. **Business/reaction update surface** — decorators and parser support for business connections/messages, reaction and reaction-count updates, purchased paid media.
4. **Scheduled messages** — delete and send-due operations.
5. **Poll state** — poll results/statistics where officially exposed.
6. **Modern sticker-set administration** — WZGram's broader method family, while preserving PyroBlack/Pyrogram-compatible legacy names.
7. **To-do/checklist and stars transaction gaps from Pyrofork** — small API parity work.
8. **Proxy expansion** — MTProxy/fake-TLS/WEB relay support as accessibility features, with secrets never logged.

### 10.2 Schema features requiring staged treatment

Layer 229-234 stable additions should be inventoried constructor-by-constructor during implementation. Priority should be driven by mainstream client/bot utility, not raw count. Layer 235-237 preview material belongs behind explicit experimental generation/feature flags until validated against live Telegram behavior.

### 10.3 Features not to copy blindly

* TON wallet and financial operations: isolate, threat-model, and implement only after stable core/schema support.
* AI compose/transcription/share-theme/widget APIs: useful but not core; unstable semantics and sparse upstream validation make them poor early priorities.
* DzGram's custom preview-layer packaging: avoid because it can produce methods that fail live with `INPUT_METHOD_INVALID`.
* Aggressive auto-tuners that increase connection/request concurrency after superficially successful transfers. They can create FloodWait feedback loops and unfair API pressure.


---

## 11. Implementation Roadmap

The phases are ordered by dependency and risk. P0 means “do before additional feature work”; it does not mean all items are equally small. Suggested sizes are coarse engineering sizes: S (days), M (one to two weeks), L (multi-week project). They are not commitments.

### P0 — Correctness, data integrity, and lifecycle foundations

#### P0.1 Rewrite download transfer ownership (L)

**Goals**

* eliminate C1-C3, C13-C15;
* preserve useful `iter_download`, range-download, parallel-lane, and byte-budget features;
* adopt WZGram's invocation/bounded-buffer model while keeping PyroBlack API compatibility.

**Design requirements**

1. Introduce an explicit `DownloadTransfer` object owning state: file id, size, offset range, chunk queue, lanes, workers, reservations, errors, cancellation, and completion.
2. Use normal media-aware `Session.invoke` semantics. If raw `send` remains necessary for sub-threshold FloodWait visibility, encapsulate it in a media-invoke wrapper that preserves recovery, in-flight caps, start waiting, and error classification.
3. Add per-stream read-ahead slots independent of global byte budget. Global bytes remain a second dimension of control.
4. Every worker completion/failure wakes the consumer. Worker exceptions are terminal unless the scheduler explicitly retries the same offset under a bounded policy.
5. Yield ordered chunks only. Track bytes yielded, bytes expected, chunk count, and lane statistics.
6. Raise on unexpected EOF, missing offsets, invalid response type, oversize/undersize final state, or premature worker exit.
7. `handle_download` may atomically promote temp output only after exact completion. On failure it must preserve or delete partial output according to explicit documented policy.
8. Add a cancellation test proving reservations and workers are released even if a worker is inside FloodWait.

**Acceptance evidence**

* repeat of the existing fake-worker repro now raises rather than returns truncated success;
* no deadlock when all workers exit;
* memory remains below configured cap for slow consumers on synthetic multi-hundred-MiB streams;
* live small-file and ranged-download integrity tests pass.

#### P0.2 Ordered stream-crypto/write pipeline (M-L)

**Goals**

* eliminate C4 without sacrificing ordinary throughput;
* make transport behavior explainable and testable.

**Design requirements**

1. Separate datagram-like MTProto message encryption from stream obfuscation state.
2. For TCP modes 3/4, serialize stream encryption and writes through one ordered owner per connection.
3. If parallelism is retained, use immutable per-connection crypto state snapshots with strict sequence ownership — do not mutate shared `iv/state` concurrently.
4. Add frame-size caps and malformed-frame fuzz tests.
5. Add a deterministic randomized-completion test that proves write order equals invocation/sequence order.
6. Benchmark modes 1, 3, and 4 separately after correctness.

#### P0.3 Bound ingestion, tasks, and memory globally (M)

**Goals**

* eliminate unbounded update/session queues and fire-and-forget ownership;
* make overload behavior explicit.

**Design requirements**

1. Port/adapt WZGram's bounded `MAX_PENDING_UPDATES`, dispatcher `maxsize`, enqueue timeout/drop policy, and `run_in_background` strong-reference helper.
2. Decide and document whether dispatcher ordering is global, per-group, or per-peer key. Implement keyed sequencing if compatibility permits.
3. Track lifecycle tasks created by `stop(block=False)`, `download_media(block=False)`, session update handling, and handler registration.
4. Every background task needs an owner, cancellation path, and exception callback.
5. Expose counters: queued updates, dropped updates, pending packets, transfer memory, active workers, flood cooldown seconds.

#### P0.4 Update-state correctness and recovery (M)

**Goals**

* eliminate C8-C10 and converge duplicate recovery logic.

**Design requirements**

1. Persist `pts`, `qts`, `date`, and `seq` with regression prevention.
2. Define exact ordering: validate/parse batch → enqueue accepted updates → commit state. If the process crashes before commit, replay is acceptable; losing an update after commit is not.
3. Implement `_recover_too_long` behavior for `UpdatesTooLong` and `UpdateChannelTooLong`.
4. Use stored qts in `GetDifference`; never default to 0 except for an explicitly uninitialized state.
5. Bound stale-timestamp retry loops; isolate per-channel failures; preserve final-state flags.
6. Remove or unify the duplicate mixin/class `recover_gaps` implementations.
7. Add deterministic fake-update tests for pts gaps, qts gaps, too-long, timeout during channel difference, duplicate replay, regression attempts, and crash-before-commit semantics.

#### P0.5 Event-loop and lifecycle correctness (M)

**Goals**

* eliminate C5/C12 and shutdown hangs.

**Design requirements**

1. Resolve the running loop lazily, as WZGram does; never assume constructor-loop equals runtime-loop.
2. Detect cross-loop use and fail with a clear error rather than silently scheduling into a dead loop.
3. Make `initialize`/`terminate` cancellation-safe with bounded parallel cleanup and a global deadline.
4. Do not start watchdog when `no_updates=True`.
5. Preserve intentionally registered handlers across restart or document/implement explicit ownership groups.
6. Convert `stop(block=False)` and other detached operations into managed task handles.

#### P0.6 Storage correctness baseline (M)

**Goals**

* prevent concurrent-process corruption and crash-window state loss;
* retain migration compatibility.

**Design requirements**

1. Move SQLite operations to true async I/O (`aiosqlite` or equivalent), not blocking `.result()`.
2. Add cross-process locking with fail-fast diagnostics; document platform behavior.
3. Persist server address, port, dc id, auth key, test mode, user id, bot flag, and per-DC media auth material needed for correct reconnection.
4. Replace fragile `inspect.stack` dispatch and sentinel misuse.
5. Remove unconditional `VACUUM` from normal open.
6. Add migration tests for every supported historical version and corruption/failure cases.
7. Define commit classes: auth/state writes immediate or tightly bounded; cache writes batchable.

### P1 — Protocol hardening and reliability

#### P1.1 Auth/crypto hardening (M)

* order DH validation so invalid input is rejected before derived key state is accepted or used;
* validate `DhGenOk` and `new_nonce_hash1` explicitly;
* handle server-DH failure alternatives deterministically;
* use server time delta consistently;
* build native/pure-Python equivalence tests including tamper cases;
* benchmark native crypto after correctness is proven.

#### P1.2 Session recovery and endpoint selection (M)

* reduce connect timeout to a bounded operational value and rely on endpoint rotation/retry policy;
* use Telegram config DC options, including IPv6 and media/CDN distinctions;
* implement proactive future-salts refresh;
* classify fatal auth errors separately from transient RPC/network errors;
* expose structured restart/failure metrics;
* port DzGram's “never publish half-open transport” invariant.

#### P1.3 Upload hardening (M)

* pace all account types through a shared account/DC admission gate; premium can have a higher adaptive ceiling but not an unpaced default;
* include batch prefetch memory in accounting;
* flood-aware stall deadlines;
* bounded cancellation and worker shutdown;
* validate `file_part` and missing-part invariants;
* retry idempotent parts on alternate healthy sessions;
* distinguish permanent refusal from transient failure;
* surface queue/ack/flood telemetry.

#### P1.4 CDN and file-reference reliability (M)

* cache CDN hashes and validate by explicit offsets;
* reuse initial hash sets;
* implement `FILE_REFERENCE_EXPIRED` refresh using source-message context;
* test reference refresh races across parallel workers;
* implement correct CDN auth/DC separation.

#### P1.5 Stable schema upgrade to Layer 234 (L)

* generate schema in a reproducible CI step;
* inventory constructor changes and migration impacts;
* update parsers/types/methods incrementally;
* maintain v2.7.6 compatibility tests;
* do not conflate stable Layer 234 with preview 235-237 material;
* add live smoke tests for every newly exposed high-level family.

### P2 — API completeness and developer experience

1. Implement stable high-level wrappers listed in Section 10.1, in demand order.
2. Add reaction/business decorators and update parser types.
3. Expand proxy support with careful secret redaction.
4. Add structured transfer progress metadata without breaking the existing `(current,total)` callback contract.
5. Improve errors: typed transfer errors should distinguish partial download, worker failure, flood exhaustion, cancellation, invalid size, file-reference failure, and storage lock conflict.
6. Fix `raw.objects` compatibility semantics.
7. Decide Python version floor. Recommended: require Python 3.10+ unless there is a compelling need for 3.9.
8. Update docs and examples for asyncio.run, `async with Client`, `Client.run`, multiple clients, transfer cancellation, memory budgeting, and proxy configuration.

### P3 — Optional/advanced features

1. Experimental Layer 235-237 schema branch behind explicit feature flags.
2. Rich-message/widget/share-theme/no-paid-message APIs after stable demand is established.
3. TON wallet APIs only after security review and stable upstream semantics.
4. Hybrid storage engines and alternative crypto backends after base correctness.
5. Advanced adaptive throughput tuning backed by benchmark data.

---

## 12. Recommended Architectural Improvements

### 12.1 Introduce explicit transfer/session ownership types

Large closures in `save_file` and `get_file` should become small state machines with explicit invariants:

* `UploadTransfer`: owns file reader, part scheduler, workers, pool lease, pacer, memory accounting, progress, cancellation;
* `DownloadTransfer`: owns offset scheduler, lanes, workers, ordered consumer, memory accounting, reference refresh, completion;
* `MediaPoolLease`: owns sessions independent of transient `results` state;
* `BackgroundTasks`: owns fire-and-forget tasks and reports exceptions;
* `UpdateStateMachine`: owns pts/qts/date/seq, batching, recovery, and persistence ordering.

These types make fake-transport tests much easier and reduce the temptation to patch symptoms inside 300-line methods.

### 12.2 Define backpressure in one place

Every producer must answer: what happens when the consumer is slow? Acceptable answers are wait, drop with metrics (only for non-critical updates), or fail. “Allocate more memory” is never acceptable. The policy should be consistent across:

* TCP frames;
* upload parts;
* downloaded chunks;
* incoming updates;
* user handlers;
* storage writes.

### 12.3 Make Telegram pressure adaptation conservative by default

Adaptive pacing should react to FloodWait and latency pressure, but it must not become a safeguard-evasion mechanism. Defaults should resemble responsible official-client behavior. Advanced users may raise ceilings explicitly after reading documentation; the library should not silently do so.

### 12.4 Treat schema generation as a release artifact with provenance

Generated raw modules should record source schema hash/layer, generation time, compiler version, and whether preview constructors are enabled. CI should fail if generated output and `main_api.tl` are out of sync.

### 12.5 Build observability before aggressive tuning

Expose counters and structured logs for:

* connect/restart counts and durations;
* per-DC session pool size and lease count;
* inflight invokes and packet queue depth;
* upload/download active parts, buffered bytes, throughput;
* FloodWait count/seconds by method and DC;
* update queue depth/drop count;
* storage commit latency/failures.

Without these, users cannot distinguish Telegram throttling, local memory pressure, dead workers, and endpoint failure.

---

## 13. Testing and Benchmarking Strategy

### 13.1 Unit/contract tests

Add or port tests covering:

1. TL/manual serialization equivalence at boundary lengths;
2. msg id monotonicity, reset behavior, skew handling, and cross-thread safety;
3. seq_no correctness for content/non-content messages;
4. native vs pure-Python pack/unpack equivalence for valid and tampered packets;
5. CTR stream ordering under randomized worker completion;
6. storage schema migrations and crash-window behavior;
7. raw compatibility aliases returning classes, not strings;
8. parser round trips for new schema types;
9. update-state regression prevention;
10. auth DH validation ordering.

Use WZGram's `test_session.py`, `crypto/test_mtproto.py`, `crypto/test_msg_id.py`, `test_transfers.py`, `test_stability.py`, `test_storage.py`, and DzGram's `test_transfer_integrity.py`/`test_session_auth.py` as references, but do not assume they are sufficient.

### 13.2 Deterministic fault-injection matrix

Use fake sessions/transports, not live Telegram, for the majority of failure tests:

| Fault | Expected behavior |
|---|---|
| first chunk succeeds, later parallel worker raises | download raises; no partial success; workers wake/exit |
| all workers exit before requested offset | immediate terminal error, no deadlock |
| FloodWait exceeds stall threshold | flood-aware waiting, then bounded explicit failure |
| cancellation during FloodWait | prompt cancellation and release of memory/pool leases |
| session stopped by reaper mid-transfer | lease prevents it or transfer fails explicitly and retries safely |
| malformed/oversize frame | connection closes without huge allocation/hang |
| update batch pts gap | bounded gap recovery; no duplicate state regression |
| channel difference timeout | batch not silently dropped |
| storage locked by another process | clear fail-fast error |
| process crash after enqueue before state write | replay acceptable; no loss-after-ack |
| CDN missing hash coverage | explicit integrity failure/retry, never silent corruption |
| file reference expired | refresh context fetched once per generation, bounded attempts |

### 13.3 Live integration tests

Keep live tests small by default and opt-in for larger runs. Suggested tiers:

* **smoke:** 1-16 MiB upload/download round trips, bot and premium user, transport modes 1/3/4, update delivery, foreign-DC media if available;
* **integration:** concurrent uploads/downloads, cancellation, reconnect after network drop, session-file reuse, DC migration where safely testable;
* **soak:** hours-long client idle/update session with induced reconnects; optional and clearly marked.

Never commit credentials. Tests should read secrets from environment variables or local untracked files.

### 13.4 Benchmark matrix

Separate local synthetic measurements from live Telegram-dependent measurements.

| Workload | Sizes/counts | Measurements |
|---|---|---|
| small-file transfer | 64 KiB, 1 MiB, 8 MiB | latency to first byte, total time, CPU, memory |
| large-file transfer | 128 MiB, 512 MiB, 1-2 GiB opt-in | throughput, memory high-water mark, CPU, failure/recovery |
| sustained transfer | repeated files to configurable total (start with 10 GiB, not hundreds) | throughput distribution, FloodWait seconds, error count, memory drift |
| concurrent transfers | 1, 4, 8, 16 files | aggregate throughput, fairness, connection count, queue depth |
| high RPC volume | small idempotent/control RPCs at bounded rate | latency percentiles, error rate, inflight cap behavior |
| high update volume | synthetic dispatcher batches; live only if safe | handler lag, drop count, ordering, memory |
| reconnect/endpoints | blackhole/reset/proxy failure injection | recovery time, duplicate sends, failure surfacing |
| storage | peer/update write bursts | commit latency, db size, corruption/migration behavior |
| long-running session | 6-24h opt-in soak | memory drift, task leaks, pool leaks, reconnect count |

Every run must record: commit hash, Python version, OS/CPU count, crypto backend, transport mode, account type, proxy/no-proxy, DC, file sizes, chunk sizes, pool sizes, pacing settings, byte budget, and random seed where relevant. Output machine-readable JSON plus a human summary. Do not publish comparative claims from single runs.

### 13.5 Performance gates

Before calling a release performance-stable:

* no transfer is reported complete unless exact bytes are delivered;
* memory remains inside configured bounds under slow-consumer tests;
* no unhandled task exceptions or deadlocks in fault matrix;
* no persistent goroutine/task/session/pool leak after repeated transfers;
* flood seconds and retry counts are reported, not hidden;
* benchmark artifacts are reproducible by an independent runner.

---

## 14. Compatibility and Migration Plan

### 14.1 Public API compatibility

1. Preserve Pyrogram-style method names and callback signatures wherever possible.
2. Keep v2.7.6 aliases/kwargs behind explicit compatibility shims, but correct incorrect semantics rather than enshrining them in tests.
3. Deprecate dead or misleading arguments (`protocol_factory` if not implemented, compatibility-only `max_download_workers`) with documented replacements.
4. Do not silently change `block=False` semantics; if managed task handles are introduced, offer a migration path or additive API.
5. Maintain session-file/session-string compatibility across Pyrogram/Pyrofork/PyroBlack formats, with explicit export tests.

### 14.2 Storage migration

* never destructively rewrite old schemas without backup/rollback;
* test upgrades from v2/v4/v6 and corrupted/partially migrated databases;
* define behavior when two processes open the same database: fail fast, do not silently share;
* document whether endpoint changes invalidate cached media sessions (they should not invalidate the main auth key).

### 14.3 Schema migration

* perform Layer 234 upgrade as a sequence of generated-schema, parser, high-level wrapper, and compatibility commits;
* keep old constructor aliases where harmless, but do not preserve dead wire ids in a way that implies server support;
* publish a raw-breaking-change list per release.

### 14.4 Versioning and documentation

* remove unsupported speed claims until benchmark artifacts exist;
* document memory defaults and pressure behavior prominently;
* document transport modes and their security/correctness tradeoffs;
* provide migration examples for Pyrogram, Pyrofork, WZGram, and DzGram users;
* use semantic versioning and a changelog that distinguishes security, correctness, schema, performance, and compatibility changes.

---

## 15. Risks and Dependencies

1. **Telegram behavior is partly undocumented.** Flood thresholds, CDN behavior, file-reference lifetimes, and preview constructors require careful bounded live validation.
2. **Schema instability.** Layer 235-237 material may change or be rejected live. Isolate preview support.
3. **Native crypto dependency risk.** `TgCrypto-pyroblack` improves speed but must have exact behavioral parity and maintained wheels for supported Python versions.
4. **Cross-platform locking.** `fcntl` is POSIX-only. Storage locking needs a Windows decision: portable lock primitive, documented POSIX-only guarantee, or best-effort fallback with clear errors.
5. **Multi-connection fairness.** Media parallelism is legitimate but can create API pressure if defaults are too aggressive. Benchmark and conservative defaults are mandatory.
6. **Compatibility tension.** Fixing broken v2.7.6 shim semantics can technically break users who adapted to the broken behavior. This should be called out explicitly in release notes.
7. **Large diff risk.** A wholesale rebase on WZGram or DzGram would destroy PyroBlack's compatibility work and import new defects. Prefer modular ports with tests.
8. **Async migration risk.** Moving storage, tasks, and lifecycle primitives simultaneously can introduce subtle deadlocks. Sequence storage after or alongside fake-test infrastructure, not before it.
9. **Test environment variability.** Telegram throughput varies by account, DC, network, time of day, and server load. Single-run benchmark numbers must never be used for marketing.

---

## 16. Final Recommendations

### Immediate direction

PyroBlack should explicitly position its next development cycle as a **correctness and reliability hardening cycle**, not a feature race. The project already has enough schema and parallelism surface to be useful; what it lacks is invariant enforcement under failure.

### Priority order

1. Fix download integrity/deadlock/memory first. These are critical user-data defects.
2. Fix ordered stream crypto and bounded ingestion second. These are protocol/process correctness foundations.
3. Fix update-state recovery and storage third. These determine long-running client correctness.
4. Harden upload cancellation, flood accounting, and memory accounting fourth.
5. Only then upgrade stable schema/API surface and add high-level features.
6. Publish benchmark methodology and results only after the correctness gates pass.

### What to copy from each fork

* **WZGram:** bounded update/dispatcher queues, update-state recovery, async storage design, endpoint-aware session model, strong task ownership, broad test style.
* **DzGram:** file-reference refresh, bounded transfer cleanup, endpoint rotation, upload flood accounting, fake-transfer integrity tests, auth validation ideas.
* **Pyrofork:** selected Bot API feature parity and compatibility conservatism.
* **PyroTGFork:** stable schema tracking and Bot API naming alignment.
* **Original Pyrogram:** public API familiarity and conservative migration behavior.

### Success definition

PyroBlack should be considered mature only when:

* the fault-injection matrix passes deterministically;
* update recovery survives gaps, crashes, restarts, and channel differences;
* upload/download memory remains bounded under slow consumers and cancellation;
* no transfer can silently truncate;
* stable schema support is current;
* storage survives concurrent-process and migration tests;
* performance claims are backed by reproducible benchmark artifacts;
* users can migrate without learning a new programming model.

---

## Appendix A. Key Evidence Index

### PyroBlack source evidence

* upload constants/pool/pacer/read-ahead: `pyrogram/methods/advanced/save_file.py:46-56,201-207,254-312`;
* upload stall/queue/cleanup: `pyrogram/methods/advanced/save_file.py:66-93,387-409,465-473`;
* session constants: `pyrogram/session/session.py:101-124`;
* fire-and-forget updates/packet tasks: `pyrogram/session/session.py:609,730`;
* send/invoke: `pyrogram/session/session.py:735-996`;
* TCP connect timeout/write lock: `pyrogram/connection/transport/tcp/tcp.py:66,135-143,184+`;
* obfuscated crypto-before-lock: `pyrogram/connection/transport/tcp/tcp_abridged_o.py:77-87`;
* parallel-download worker path: `pyrogram/client.py:1693-1810`;
* broad download swallow: `pyrogram/client.py:1920-1923`;
* media pool constants: `pyrogram/client.py:291-314`;
* disabled default byte budget: `pyrogram/streaming.py:190`;
* dispatcher unbounded queue: `pyrogram/dispatcher.py:156`;
* storage open/vacuum/fragile accessors: `pyrogram/storage/sqlite_storage.py:187,464,634,645`;
* compatibility alias registration: `pyrogram/raw/_v276_compat.py:103`;
* schema provenance: `compiler/api/source/main_api.tl`; ephemeral constructors at `3132-3136`.

### Reference implementation evidence

* WZGram bounded dispatcher: [`rjriajul/wzgram@1ad0f39a:pyrogram/dispatcher.py`](https://github.com/rjriajul/wzgram/blob/1ad0f39af5eba3ccaac11191271f609f72ca6fa0/pyrogram/dispatcher.py) (`maxsize=256`);
* WZGram pending-update bound: [`rjriajul/wzgram@1ad0f39a:pyrogram/session/session.py`](https://github.com/rjriajul/wzgram/blob/1ad0f39af5eba3ccaac11191271f609f72ca6fa0/pyrogram/session/session.py) (`MAX_PENDING_UPDATES`);
* WZGram qts/state regression/recovery: [`client.py`](https://github.com/rjriajul/wzgram/blob/1ad0f39af5eba3ccaac11191271f609f72ca6fa0/pyrogram/client.py), [`recover_gaps.py`](https://github.com/rjriajul/wzgram/blob/1ad0f39af5eba3ccaac11191271f609f72ca6fa0/pyrogram/methods/advanced/recover_gaps.py);
* WZGram aiosqlite/locking/storage batching: [`sqlite_storage.py`](https://github.com/rjriajul/wzgram/blob/1ad0f39af5eba3ccaac11191271f609f72ca6fa0/pyrogram/storage/sqlite_storage.py);
* DzGram file-reference refresh: [`client.py:1746-1778`](https://github.com/DownloaderZone/DzGram/blob/e20cfb291d4d7e6c60e9aeb6510638d057576b22/pyrogram/client.py#L1746-L1778), [`download_media.py:267-273`](https://github.com/DownloaderZone/DzGram/blob/e20cfb291d4d7e6c60e9aeb6510638d057576b22/pyrogram/methods/messages/download_media.py#L267-L273);
* DzGram transfer integrity tests: [`test_transfer_integrity.py`](https://github.com/DownloaderZone/DzGram/blob/e20cfb291d4d7e6c60e9aeb6510638d057576b22/tests/test_transfer_integrity.py);
* DzGram auth tests: [`test_session_auth.py`](https://github.com/DownloaderZone/DzGram/blob/e20cfb291d4d7e6c60e9aeb6510638d057576b22/tests/test_session_auth.py).

### Local repro output excerpts

```text
HANDLE_RESULT /tmp/.../partial.bin
FINAL_EXISTS True SIZE 1048576 EXPECTED 3145728
TRUNCATED_SUCCESS True
```

```text
HANDLE_TIMEOUT_DEADLOCK
Task exception was never retrieved
```

These were deterministic fake-session results. They prove local control-flow defects, not Telegram network behavior.

## Appendix B. Smoke Observations

These single observations are useful sanity checks only. They are not statistically valid throughput measurements and must not be quoted in marketing.

| Scenario | Outcome |
|---|---|
| premium user connect | success, about 1.18s |
| premium 2 MiB upload/download round trip | upload 2.03s; download integrity true in 1.42s |
| premium 16 MiB upload/download round trip | upload 4.97s; download integrity true in 2.61s |
| premium 8 MiB obfuscated mode 3 upload | success in 3.46s |
| bot 8 MiB `save_file` | 16 parts, success in 3.20s |
| two concurrent bot 8 MiB uploads | 32 total parts, success in 5.15s |
| bot/user update delivery | success |

## Appendix C. Explicit Non-Goals for Implementation

* Do not implement bypasses for Telegram flood control, account restrictions, or safety systems.
* Do not make parallelism unbounded in pursuit of benchmark maxima.
* Do not copy preview schema constructors into stable APIs without live validation.
* Do not rewrite history or discard PyroBlack compatibility work.
* Do not claim speedups without reproducible benchmark artifacts.

