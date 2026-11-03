# Music Renamer — Current State

> Lean Stage 2 工作樹更新：正式入口已改用單一 Renamer-owned Catalog；最新契約見
> [naming-catalog.md](naming-catalog.md)。下文 Shared／Legacy 啟動與 GUI 描述是 Lean 前歷史快照，
> 不再描述正式入口；其中 HEAD／branch／驗收數字也不可當作目前 Git 狀態。

狀態快照：2026-11-02；GUI UX Slice 1–3 完成後，基準 HEAD 為 `9a2f73cf4e8fd2b4a2ca75bef2ce6b1a2939399f`（`main`）。這是新對話的壓縮上下文，不是 changelog、roadmap 或新的實作授權。已確認事實以 source／contracts／Git 查核為據；歷史驗收另行標示，建議工作不等於授權。開始工作前仍需重新確認 Git 狀態；本文件不取代 authoritative references。

## 1. Purpose

Music Renamer 是可獨立使用的 metadata-aware 音樂檔案重新命名工具，包含可重用 Python Core 與選用 PySide6 GUI。從 embedded metadata 產生可檢視的 RenamePlan，在使用者核准後安全改名，並提供 same-session Undo；不修改音訊、內嵌 metadata 或封面。

Core 不依賴 Downloader source；metadata interoperability、Shared Naming contracts 與另一 repository 的 adapter integration 必須分開看。本快照未核對 Downloader checkout，不推定其 runtime integration 進度；目前已完成 Music Renamer Shared GUI／UX，Downloader integration 尚未開始。

## 2. Current Architecture

正式資料流：

```text
MutagenMetadataReader → raw TrackMetadata
→ MetadataNormalizer / MetadataNormalizationPipeline
→ MetadataResolution（raw、effective、transformations）
→ TemplateContextResolver（預設 IdentityTemplateContextResolver）
→ TemplateContextResolution（final metadata、context、derived traces）
→ FilenameTemplate.render_context()
→ Windows stem sanitization → 原始 extension → collision/dependency validation
→ RenamePlan → read-only preflight → RenameExecutor → ExecutionResult
                                               └ successful result → UndoExecutor
```

Core 位於 `src/music_renamer_core/`，擁有 metadata interpretation、template/context semantics、planning、preflight、filesystem mutation 與 Undo safety。GUI 位於 `src/music_renamer_gui/`，只負責輸入、設定持久化、background orchestration、呈現與確認，不自行重新計算正式檔名或擷取 provenance。

GUI 的 `ScanRequest` 包含 immutable normalization/config snapshot；worker 執行 folder discovery 與正式 RenamePlanner。Controller 以 task ID、input revision、plan/transaction ID 接受相符結果，丟棄 obsolete results。GUI 音訊 mutation boundaries 是 worker 呼叫 `RenameExecutor.execute()` 與 `UndoExecutor.undo()`。

Shared naming 的持久化與 activation 是另一條流程：

```text
App-local Binding LOAD → Shared Library LOAD → committed NamingConfigurationSnapshot
→ Controller atomic activation → immutable media job snapshot

Manager Library SAVE → accepted COMMITTED notice → Application-owned Library LOAD
→ REVIEW_READY（Gate 關閉，非 activation）→ 明確 Adoption → atomic activation

New Library GUI → accepted Missing Preview → 明確 Initialize NamingLibrary()
→ no-replace COMMITTED → 新 UUID / child Candidate LOAD → fresh Preview

confirmed Missing / Legacy Binding → explicit Candidate Library LOAD / Preview
→ 明確 Template ID + connect consent → Binding CAS SAVE / COMMITTED
→ Application-owned Library LOAD / 新 Review UUID
→ 明確確認替換工作配置 → First Adoption → atomic activation
```

Core `NamingLibrary` schema v1 管理 Template definitions、Alias、Cleanup；Windows Store 使用 revision + raw-byte SHA-256 CAS、persistent sidecar LockFileEx 與 atomic publication。App-local `NamingBinding` schema v1 保存 mode、Library absolute path、selected ID；Binding CAS 使用 path + raw-byte hash。Library／Binding 是獨立資源，不是跨檔案 atomic transaction。

Main Window 長期持有 `NamingApplicationHost` 與獨立的 `TemplateManagerHost`；各自使用 NamingSession／Runner，Manager 不保存正式 Binding，也不 parent 到短命 Dialog。Session 分開保存 confirmed observations、drafts、pending requests、terminal outcomes 與 reconciliation。Qt Runner 將 Store IO 放背景，單 worker thread，最多一筆 bounded successor handoff；不重疊 IO、不 blind retry。

**已確認事實：** Shared-first 首次連接已有兩條正式 GUI 路徑：同一 `SharedLibraryDialog` 提供 Existing Library Preview，以及 New Missing Preview → `request_library_initialization()` → fresh Candidate handoff；之後共用 `request_library_connection()` → `adopt_library_connection()`。Host 是操作真相來源，Dialog 不建立獨立 Store／Session／Runner／Controller。Binding Save 與當次 Controller Adoption 分離；已保存的有效 Shared Binding 在下次 Startup 可直接啟用 Shared，不依賴舊 intent 或上次是否 Adoption。證據：`shared_library_dialog.py`、`naming_application.py`、`main_window.py`、[naming-application.md](naming-application.md) §5A–5D。

Manager 的 Template／Alias／Cleanup 三分頁共用同一 Library draft。`update_rules()` 提供兩組 Rules 的完整更新；`update_forms()` 以明確 UNCHANGED／ADD／EDIT operation 合併 Template 與 Rules，全部通過正式 Core validation 後才單次更新 Session draft/generation，保留原 CAS base、Library revision 與原始字串/順序。表單尚未 Apply 與 draft 尚未 Save 分開；跨頁 aggregate dirty/checkpoint 共同保護 Save／Reload／Discard／Close。

## 3. Current User Workflow

1. 以 `python -m music_renamer_gui` 或根目錄 `啟動 Music Renamer.bat` 啟動。Launcher 切換到自身目錄，優先使用 `.venv\Scripts\python.exe`，否則使用系統 Python；失敗時保留錯誤視窗。
2. Startup 先 PENDING：Missing Binding／明確 `legacy_local` 進 Legacy；有效 Shared Binding 背景 Load Library，驗證明確 ID 後才 Shared-ready；來源錯誤／missing Library／missing ID 為 BLOCKED，不 fallback。正式 startup 不 Initialize、Import 或切換 Mode。
3. 選取單一資料夾；只掃描第一層 `.opus` / `.m4a` candidates，Core 再驗證 source safety。
4. Legacy 可編輯 session template（初始 `{artist} - {title}`）與本機 Alias／Cleanup；Shared 使用 Selector 的 stable ID、共享 Template／Alias／Cleanup，透過 Manager 編輯共享定義/規則，不能經本機 editors 保存。Extraction 保持 app-local。Format Editor 始終是 working text，改文字不等於保存 Template definition。
5. Shared-ready、media idle 才能開 Manager；Selector／Manager 互斥。三分頁提供 Template CRUD、Alias CRUD、Cleanup CRUD/重排；built-ins 只可 Copy，confirmed persisted selected ID 受到刪除保護，未知 context 禁止刪除。Apply/dirty Save 先完整驗證所有分頁，invalid input 不部分更新或保存。新增模式有明確提示；Alias 衝突顯示中文原因與 1-based 列號，同一未修改輸入的診斷不被 refresh 掩蓋，輸入/來源/結果改變或成功 Apply/Save 會清除過時診斷。Manager Save COMMITTED 後 App 自行 Review，不立即 activation；明確 Adoption 才啟用，正常使用流程先關閉 Manager。Dirty text 採用時可放棄並採用／暫不採用／取消，預設 Cancel；後兩項保留文字與關閉 Gate。
6. Scan / Refresh Preview；table 顯示 Core plan 的原始／新檔名、effective artist/title、status、reason。Tooltip 提供 transformation / derived provenance。可 Copy display cells，同列 tab、跨列 newline，不附 header/tooltip、不改 controller state。
7. Rename 前 background preflight 與確認；warning 必須明確 acknowledgement，Executor 再驗證後才 mutation。GUI 執行整份可執行 batch，不是 selected-row Rename。
8. Rename / Undo 完成後重新掃描（仍受 Gate 限制）。最近成功 Rename 提供 same-session Undo；命名變更／Review 失效 Preview／Preflight 但保留合法 Undo，切換資料夾清除該 slot。

手動開發驗證使用獨立 `啟動 Music Renamer - Shared 測試.bat`，不取代正式 launcher。其 dev-only setup 使用正式 Store APIs，在 `.dev-shared-smoke/appdata/` 建立 Library／Binding；重啟不覆寫，corrupt／partial／錯 ID/path fail closed。Repository 內 root 僅限 `.dev-shared-smoke/` 及子目錄；外部可用獨立 root，拒絕 `..`、APPDATA 重疊與 linked/reparse paths。測試標題明確標示環境，無音訊 seed／自動 Scan／Rename／Undo。它不是正式 Mode Switching；操作與安全清除見 [shared-gui-smoke.md](shared-gui-smoke.md)。

Missing／Legacy、media idle 的使用者可從主視窗「共享命名設定…」開啟唯一 WindowModal Dialog。Existing 路徑先取得正式 Preview；New 路徑需先確認 Missing，再獨立確認建立固定 `NamingLibrary()` seed，不匯入本機設定、不覆寫 existing/corrupt Library。COMMITTED 後由 Host fresh LOAD 呈現 catalog，ComboBox 初始 `-1`，必須明確選 ID。Binding persistence 與 First Adoption 各自獨立確認；Later 保留仍有效 Review，Cancel 撤銷 intent 並保留真實提交結果，pending Close 請求取消並等待 terminal。Shared-ready 仍使用 Selector／Manager，這個入口不是 Library A→B Switching 或通用 Legacy Recovery。Dev smoke launcher 不再是操作 Shared GUI 的唯一方式，但仍不是正式 migration。

## 4. Stable Contracts / Invariants

安全規則以 [AGENTS.md](../AGENTS.md) 為準；這裡只摘要接續工作必須理解的邊界：

- Planning / preflight 不 mutation；invalid preflight 拒絕完整 batch，ERROR item 不能被忽略後部分執行。READY 可執行，WARNING 需 acknowledgement，UNCHANGED 是 no-op。
- 所有音訊 forward / rollback / Undo / compensation moves 都不得 overwrite unrelated entries；維持 identity、case-insensitive collision 與 dependency validation。
- 同目錄、同 filesystem；拒絕不支援的 symlink / reparse / non-regular sources。保留來源 extension（Planner 包含其原始大小寫）與檔案內容。
- Executor / Undo 不重新讀 metadata、render template 或決定 destination；使用已建立 plan / transaction record。
- Raw metadata 與 effective values、derived values 與 provenance 必須分開。Extraction 不覆寫 canonical `artist`，`title_artist` 不套用 Artist Alias。
- 多檔案 rename 是 transaction-like batch；two-phase rename、rollback 與 Undo compensation 不是 ACID、atomic batch、guaranteed recovery 或 crash-safe。
- Core imports 不依賴 GUI/test dependencies；Downloader 相容性不依賴其 source code。GUI background results 必須仍屬於目前 operation/inputs。
- Naming Readiness 是 PENDING／LEGACY_READY／SHARED_READY／BLOCKED；所有正式 Scan／Preflight／Execution 入口受 Gate 與 Controller-owned naming generation 保護，不只 disable buttons。已開始的 Rename／Undo terminal outcomes 仍須如實接受。
- Activation 僅接受 confirmed Loaded Binding／Library：Template、Alias、Cleanup 來自同一 Library，Extraction app-local；完整驗證後一次套用，不逐欄位混合來源。persisted／candidate／active Template IDs 不混用。
- Library Save 不等於 Adoption；Review 保留 working text、關閉 Gate，obsolete／foreign／duplicate results 不更新新配置。Stale／UNKNOWN 不盲目重送、rollback 或假裝成功；reconciliation 是明確只讀核對，不證明歷史 write ownership。
- Candidate Preview 僅接受 confirmed Missing／Legacy Binding，保持唯讀，不建立 Binding draft、選取預設 Template 或修改 Controller。連接必須使用目前有效的 Host-owned Preview 與明確 Template ID；Missing／Loaded Legacy 使用原 observation／token 作 Binding CAS。
- New Library 只接受本 Host 正式 accepted Missing Preview 與嚴格布林確認；固定使用 `NamingLibrary()`、Store no-replace Initialize。COMMITTED／UNKNOWN 與 fresh child LOAD 分開，不自動 Connection／Adoption、不刪 Library。retained draft／UNKNOWN／handoff incomplete 可重開狀態頁，不授權 retry/discard/rebase；無支援的同 Session recovery 時需 restart。
- Dialog 的 path request 期間暫停來源授權；返回後核對原 owner／UUID／path／operation／request generations 才提交 UI intent。Failed path admission 不以新 mode 重新授權舊 Preview；同步通知、不同 UUID／generation 或 replacement 不得補授權舊來源。證據：`shared_library_dialog.py`、`test_gui_shared_library_initialization.py`。
- 首次 Adoption 必須有 accepted Binding SAVE／COMMITTED、目前 Application-owned LOAD／Review UUID 與嚴格布林確認；一次替換工作 Template／Alias／Cleanup，Extraction 保持 app-local。Binding token 必須與原 COMMITTED observation 一致；Candidate 與新 Review 的 Library token 可不同，但必須確認新 Review UUID。Same-token Reload 也建立新 UUID，A→B→A 不復活舊確認。
- NOT_COMMITTED／COMMITTED／UNKNOWN 保留各自真實語意；UNKNOWN matching readback 不能冒充原 Save COMMITTED，也不能 First Adoption。Later 保留工作配置及仍有效 Review；明確取消撤銷 intent，不回寫 Legacy、不 rollback Binding、不恢復 Legacy Ready。下次 Startup 獨立依實際 persisted Binding 啟動，不證明歷史 UNKNOWN ownership。
- First Adoption guard 先於 ownership callback；callback 後以原 identities、observations、tokens、revision／generations 作 callback-free final admission，再直接 Atomic Activation。Nested／Close／Cancel／obsolete／pending／reconciliation 拒絕過時採用；成功終結 intent、解除 guard 後才通知 observers。取消不丟失 terminal outcomes，舊 exception recovery 不覆寫較新 Controller 或補授權新 generation。
- Template/Rules 全部驗證成功後才單次更新 Manager draft；invalid form 不改 Session/generation/base。Dirty Reload 不 discard/rebase，跨頁確認 checkpoint 包含原始內容與 monotonic edit generation；Close veto/exception cleanup 後依當前狀態重算 actions，不無條件 enable。
- Manager-originated Review 使用 accepted terminal identity/full token checkpoint 與既有 bounded history。後續不同 token、Missing/failed LOAD、A→B→A 或 history expiration 拒絕舊 Review；same-token Reload 可接受。Application 可自行讀到較新外部版本，不要求兩個 Host token 相同。Adoption 在最後 ownership callback 後作 callback-free final admission；accepted Close 不可重新 activation，veto 不永久封鎖合法操作。
- Window Close 納入 App、Manager、實際 Dialog、media 與 retained unresolved outcomes：all-owner reservation → validation → callback-free final checks → sealing；veto 不永久封閉其他 owner。Pending 只請求 cancellation，UNKNOWN exit 需明確 consent。
- Dialog close guard 在任何 dirty／UNKNOWN confirmation 前建立，try/finally 解除；重入 reject/done 不再次 prompt/discard，Window Close 遇 active confirmation veto。Attempt counter 使舊 Close checkpoints 失效。

## 5. Current Data Model

主要 Core models 是 frozen dataclasses / tuples；具體欄位以 source 為準。

| Model | 目前用途 |
| --- | --- |
| `TrackMetadata` | 16 個 container-independent `str | None` fields：title、artist、album、track_number、date、youtube_id、source_url、playlist_title、playlist_index、playlist_id、source_format_id、source_codec、source_abr、source_client、source_quality、download_date。數字 tags 亦正規化為字串。 |
| `MetadataResolution` / `MetadataTransformation` | raw / effective metadata，以及 ordered field changes（before、after、kind、rule_key）。 |
| `TemplateFieldDefinition` / catalog | 明確 ordered catalog：16 metadata + 4 derived fields；新增 dataclass attribute 不會自動註冊 placeholder。 |
| `DerivedTemplateFields` / `TemplateContext` | version、performer、media_type、title_artist；context 包含 metadata 與 typed derived values，不接受任意 mapping injection。 |
| `TemplateContextResolution` / `DerivedFieldTrace` | final metadata resolution、context、ordered derived evidence；context.metadata 必須是同一 effective object，非空 derived value 需有一致 trace。 |
| `ExtractionProposal` / `DerivedValueProposal` | pure rule 提出的 title / derived values；resolver 合併一致 proposals，衝突拒絕，不以 rule order 決定 priority。 |
| `FileIdentitySnapshot` | device ID、file ID、size、mtime_ns；IDs 可 unavailable，並非 runtime content hash。 |
| `RenamePlan` / `RenamePlanItem` | UUID、UTC created time、absolute paths、source identity、status、warnings/errors/issues、raw metadata、final resolution/context，以及 dependencies。`is_safe` 只表示無 ERROR，不代替 execution preflight。 |
| `PreflightResult` / `ValidationIssue` | plan ID、checked time、structured code/message/path/item ID。 |
| `ExecutionResult` / `RenameOperationResult` | transaction/plan IDs、times、batch outcome、每項 forward/rollback states/errors、source/temp/destination、verified final location/path、post-execution identity。 |
| `UndoResult` / `UndoOperationResult` | undo/transaction IDs、times、outcome、每項 Undo/compensation states/errors 與 final location/path。 |
| `NamingLibrary` / `TemplateDefinition` | immutable schema v1；revision、ordered Alias/Cleanup/custom templates、default ID；logical built-ins 不可偽造/edit/delete，selected ID 不屬於 Library。 |
| `NamingBinding` / Loaded observations / tokens | immutable app-local schema v1；legacy_local 或 shared、Library path、selected ID；Library token 有 revision+hash，Binding token 有 hash，皆綁 canonical path。 |
| `NamingConfigurationSnapshot` | confirmed Binding／Library＋app-local Extraction；供 Controller 完整驗證後一次 activation，不能使用 Session drafts。 |
| `SessionState` / `StoreRequest` / `StoreResult` / `Reconciliation` | immutable observations/drafts、operation UUID/path/generations、READ_ONLY/COMMITTED/NOT_COMMITTED/UNKNOWN 與待核對來源；foreign/duplicate result 不釋放其他 pending。 |
| `SelectionObservation` / `ManagerTerminalNotice` | persisted/candidate/active IDs 與 phase；Manager notice 是 accepted result identity 的 projection，不是 draft 或 activation 資料。 |
| `CandidateLibraryPreview` / `ConnectionObservation` | immutable Host projections；前者沒有 selected ID／寫入授權，後者分開呈現 persisted Binding、COMMITTED Save、Review UUID/result/Library、token_changed、pending/reconciliation。保留的 projection 不是未來操作的 live authority。 |
| `InitializationObservation` | Initialize UUID/path、request/result、phase、child Candidate ID、failure/cancelled；建立結果不是 Preview、Binding persistence 或 Adoption 授權。 |

Local `ApplicationSettings` 仍為 schema v3，保存 Alias、Cleanup 與 Extraction，Template working text 不在此 schema。Shared definitions／rules 在 Library v1，selection 在 Binding v1；不要為新入口自行合併或擴充 schema。`NormalizationConfigSnapshot`／`ScanRequest` 將有效配置送入 worker。

## 6. Current Feature Status

- **Metadata:** Mutagen OggOpus / MP4 reader；Opus tags case-insensitive、M4A UTF-8 freeform bytes 與 `trkn` representation 正規化。缺 optional metadata 可正常讀取；不做 title cleanup、artist verification、comment reconstruction 或 filename fallback。
- **Normalization:** explicit Artist Alias（NFC comparison、single-hop，拒絕 chains/cycles）與 ordered exact prefix/suffix Title Cleanup（NFC comparison，清理成空 title 時 error），只影響 planning values。
- **Template:** 20 registered placeholders、escaped literal braces、Unicode literals、independent non-nested `{% optional %}...{% endoptional %}`。Required `None` / `""` error；optional 任何欄位缺值省略整段。`[]` 是 literal；whitespace-only metadata 與 derived validation 的差異見 [templates.md](templates.md)。
- **Extraction:** GUI 仍只有 explicit opt-in `Artist「Title」` 與 `Title ⧸ Artist` toggles（固定 IDs `builtin.artist_quoted_title`、`builtin.title_slash_artist`），只產生 title／title_artist。Core 額外已有 opt-in `ExactCoverSuffixRule(rule_id)`：精確 `Title (Cover)` → title＋version=`Cover`；未接入 GUI settings/defaults，不代表 slash `cover ver.` 會拆 version。其他 derived fields 可由明確 context producer 提供。
- **Rename / Undo:** chain、swap、cycle、case-only rename；two-phase Windows no-replace moves，identity validation，best-effort rollback/compensation 與 structured outcomes。
- **GUI / persistence:** Format Editor、Alias / Cleanup / Extraction editors、provenance Preview、Copy、background Scan / preflight / Rename / Undo。Settings Save 寫 v3；v1/v2 backward-load 預設 extraction disabled，不自動 rewrite；未知 keys/future schema 整份拒絕，persistence failure 不更新 active config。
- **Shared GUI:** Phase 3 與 Slice 4A/4B/4C 已完成並提交：Selector、三分頁 Manager、combined-form atomic draft update、validation feedback lifecycle、Binding CAS selection、Manager COMMITTED → App Review → explicit Adoption、freshness/final admission guards、Readiness 與 multi-owner Close。Slice 4 獨立 Review/必要修復及 Windows 手動驗收完成；Slice 4C 使用者確認 6/6 通過，屬歷史紀錄。Shared A→B Switching／Legacy Import／通用 Legacy Recovery 未提供。
- **First Shared connection（已確認事實）：** 5A Candidate Preview、5B-1 Connection／Binding CAS／Review、5B-2 First Adoption、5C Initialize／Candidate Handoff、5D-1 Existing Library GUI、5D-2 New Library GUI 全部已提交。兩條正式首次連接 GUI 共用既有 Host pipeline；不等於完整 Shared Library lifecycle／雙向 Mode Switching。證據：Git history、`naming_application.py`、`shared_library_dialog.py` 與對應 tests；歷史驗收見 §10。
- **GUI UX（已確認事實）：** Slice 1–3 已提交：Shared「管理範本與規則…」入口／Title、以 Controller 已啟用 Snapshot 比較的工作格式 Clean／Dirty 提示、持續可見的 Undo 使用範圍，以及保留 structured code／terminal outcome 的繁體中文錯誤指引。這些都是 presentation，不新增 persistence、Adoption、Recovery 或 Undo history。證據：`main_window.py`、`naming_application.py`、`template_manager.py`、`shared_library_dialog.py` 與 §14 UX tests。
- **Dev smoke environment:** 已提交隔離 launcher/script/root policy 與 30 個 tests；可重啟驗證測試設定 persistence，不是正式 Shared Mode 啟用或 migration。
- **Compatibility:** 真實 Downloader Opus/M4A metadata、JPEG cover、dry-run 與 copy-based Rename/Undo preservation tests；不推定另一 repository 的 adapter/UI 進度。

## 7. Known Limitations

- Mutation Windows-only；same-directory / same-filesystem，無 overwrite mode、recursive GUI discovery 或 selected-row execution。
- 無 persistent Undo history/journal、restart Undo、crash recovery 或 SHA-256 runtime identity。Size/mtime/IDs 不等同內容 hash；preflight 不能保證稍後權限與 filesystem state 不變。
- 無 AI、YouTube lookup、metadata editing、filename fallback parser、arbitrary regex / generic extraction editor；本階段不實作 Downloader adapter。
- 無 generic dash、slash Cover-aware/version、media-type 或 covered-by extraction；Exact Cover 只存在 Core opt-in API，不是 GUI 開關。Registered performer/media_type 仍需明確 context producer。
- 多個一致 title-only proposals 可合併，但 `MetadataTransformation` 未完整保存全部 source rule IDs；一致 derived proposals 則保留 ordered traces。此限制已接受延後，不能假裝 provenance 完整或有 priority。
- Slash capture `MyGO!!!!! cover ver.` 不拆 version；quoted-title capture 可將 `【Official Live Video】` 併入 title_artist，不做 canonicalization。五筆候選案例皆仍 `Needs more samples`，見 [extraction-observations.md](extraction-observations.md)。
- Real sample tests 依賴 ignored local `test_samples/`；缺 samples 時會 skip。測試覆蓋存在不等於所有 checkout 都會實際執行這些 cases。
- Shared Store 僅 Windows fixed local NTFS/trusted private directory；拒絕不支援的 path aliases、reparse/hardlinks，不保證 network/cloud-sync、custom ACL preservation、power-loss safety 或跨 Library/Binding atomicity。
- 無 persistent UNKNOWN history／通用 blocked-source recovery UI／filesystem watcher；部分來源失敗需 restart。Manager freshness guard 檢查已確認的 observation history，不能即時偵測尚未觀察到的外部更新。普通 Reload 不自動 discard/rebase draft；保留 working format 同時採用新 shared rules 的 atomic override 未實作。
- 5E Shared Library A→B Switching 尚未開始；沒有完整雙向 Mode Switching、Legacy Import Wizard 或通用 Legacy Recovery。First Adoption 的 Binding token 一旦不同於原 COMMITTED token 就拒絕，不自動 rebase；connection Review freshness 只針對已接受的 LOAD／UUID，不提供即時檔案監控。首次連接完成不消除這些邊界。
- **未知／待確認：** Qt6Core intermittent native crash 與 editable metadata drift 仍未解決，見 §10；GUI／安全回歸通過不等於 Release stability 或正式封裝已驗證。
- 同 App 的 Selector/Manager 互斥及 selected ID protection 不等於跨 App reference integrity。Dev GUI 仍具正式 Rename/Undo 能力，不是強制 Preview-only sandbox；不要選真實媒體。

## 8. Current Work

**已確認事實：** 5A–5D 的 Host-level／正式 GUI First Connection，以及 GUI UX Slice 1–3，均已完成 Review、驗收與本地提交。小型 GUI UX 改善階段結束，目前沒有正在進行或未提交的 GUI UX Implementation；本輪只更新這份快照。證據：Git history、§6 source／tests 與 §10 歷史驗收。

**Deferred／Proposed：** 5E、完整雙向 Mode Switching、Legacy Import 與通用 Legacy Recovery 尚未提供。命名／擷取品質及 Downloader 跨專案整合是下一階段候選，不代表已核准實作。Renamer 單獨 Installer 暫緩，共同 Installer 留待 Downloader 整合後規劃；本輪未核對另一 Repository。具體前置條件見 §13。

## 9. Recent Decisions

- v0.5.0 annotated release tag 固定；目前 Shared Naming／Exact Cover／dev smoke／首次連接是其後的 development HEAD，package 仍為 0.5.0，不推定已發布新 Release。
- Template legality 採 explicit catalog，Planner 正式 render resolved TemplateContext；不把 derived fields 併入 TrackMetadata。
- Extraction 在 Alias / Cleanup 後讀取 fixed effective title snapshot，再 render/sanitize；proposals 先收集再合併，不以先命中規則作優先權。
- Extraction explicit opt-in，settings v3 保留舊 schema compatibility 與 persistence-first state update。
- Library definitions/default、app-local selected ID、session working text 分開；Library Save、Binding Save、Review、Adoption 各有獨立語意，不是 save-all transaction。
- Shared Template/Alias/Cleanup 共用一份 Library draft 與完整文件 CAS；Library Save 不 activation，Binding CAS Save 亦不代表當次 Controller 已 Adoption。
- Shared-first，保留 Missing／Legacy Startup 相容。首次 Adoption 明確確認替換整份工作命名配置，沒有 Legacy Import；已保存 Binding 可在下次 Startup 自動啟用 Shared。UNKNOWN reconciliation 不證明原 SAVE COMMITTED。
- UX Slice 1：Shared Manager 入口與狀態文字涵蓋 Template／Alias／Cleanup；工作格式僅與 Controller 已啟用 Snapshot 的明確 Template ID／內容比較，不使用較新 Candidate、Session observation 或 Manager draft。工作文字不自動保存，Binding Save／Library Save／Adoption 仍分開。證據：`main_window.py::_render_working_format_status()`。
- UX Slice 2：Undo 提示持續說明 same-session、目前資料夾與最近一次成功改名的限制；可用性沿用 Controller 與既有 Dialog guard。Shared BLOCKED 不必然禁止獨立 Undo，提示不承諾 preflight 一定成功。證據：`main_window.py::render_state()`、`controller.py::derive_ui_state()`。
- UX Slice 3：依 structured code、正式 request／terminal outcome 呈現 operation-specific 中文原因與安全下一步。UNKNOWN 仍可能已寫入，COMMITTED 不被後續 handoff／Review failure 或 Cancel 否定；舊診斷隨來源／intent 更新失效，不新增 retry／recovery。證據：`shared_library_dialog.py`。
- 小型 GUI 改善優先採 focused／相鄰自動回歸及隔離 Windows platform GUI 自動驗收，避免重複要求完整人工清單；無法可靠自動確認的 DPI／Accessibility 等項目保持 NOT_TESTED。這是驗證方式的決策，不是取消正式安全確認。歷史證據見 §10。
- 5E／獨立 Installer 暫緩；不規劃完整 Legacy↔Shared 雙向切換，Legacy Import Wizard 不是近期目標。共同 Installer 待 Downloader 整合後再規劃；dev setup 不替代正式流程或授權後續功能。
- 新 extraction pattern 先收集 positive/negative samples；不因單一 observation 放寬規則，亦不自動 logging/telemetry。
- Project context 入口由 `AGENTS.md` 規定：substantial planning / implementation 前閱讀本 snapshot 與相關 architecture / contract 文件。Snapshot 不高於 AGENTS、explicit contracts、source code 或 tests；遇到 stale/conflicting 資訊應回報，不默認它正確。

## 10. Repository Health

**本輪實際查核：** 核對 Git baseline／commits／tags、目前 UX source／tests、相關 contracts 與外部驗收 JSON／logs；只執行文件結構、相對連結與 diff／whitespace 檢查。**未執行 pytest、collection、build、安裝或 GUI**，不以歷史數字推定目前 Full Suite 規模。

**歷史紀錄（實作／Reviewer／使用者已驗收回報；非本輪重跑）：**

| 階段／對應 Commit | 限定安全回歸／Review | Windows GUI／持久化驗收 |
| --- | --- | --- |
| 5D-1 / `a40f304` | Implementation 最終 700 passed；Independent Review 回報 137 passed（執行結果，非唯一 case 總數）。 | 使用者 A–K 11/11 PASS；Existing Library Binding／Restart／Library 與 Legacy hash 核對完成。 |
| 5D-2 / `88aabae` | Narrow Fix 最終 762 passed；Independent Narrow Re-review 370 passed（含 13 個 narrow regressions）；原 Medium Finding CLOSED。 | 使用者 A–L 12/12 PASS；Initial／Created／Connected 三階段檢查通過，H-created 與最終 Library SHA-256 相同，Legacy bytes 保留。 |
| UX 1 / `5fd86dc` | 21 個新 focused cases；Independent Review 390 passed／390 唯一 node IDs。 | 隔離 Windows 自動驗收：4 個程序 Exit 0、20 張截圖，100% DPI；Fixture bytes 保留。 |
| UX 2 / `571575e` | 13 focused＋41 相鄰＝54 個不同案例；Independent Review 58 passed／58 唯一 IDs（含 4 probes）。 | Windows 自動驗收：8 張截圖、Exit 0；使用空 operations 結果模型，未執行實際 Rename／Undo。 |
| UX 3 / `9a2f73c` | 22 focused＋141 相鄰＝163 個不同案例；Independent Review 167 passed／167 唯一 IDs（含 4 probes），0 findings。 | Windows 自動驗收：4 張截圖、Exit 0，安全讀取錯誤與 Missing Preview；未刻意製造 UNKNOWN／並行寫入故障。 |

UX 1／2／3 獨立 Review 均無 findings、無 Required Before Commit，已各自提交。各輪測試集合重疊，**不得跨列相加當成唯一 suite 數量**。外部證據位於 `D:\Codex\_acceptance` 下的 `MusicRenamer-UX1-20261101-01/automated-windows-20261102-01/`、`MusicRenamer-UX2-20261102-01/`、`MusicRenamer-UX2-Review-20261102-01/`、`MusicRenamer-UX3-20261102-01/` 與 `MusicRenamer-UX3-Review-20261102-01/`；UX 1 Review 另在 `D:\Codex\MusicRenamer-UX1-Review-20261101-01/evidence/`。summary／collection／result 與截圖為歷史證據，不是本輪重新執行。100% DPI 的自動量測／截圖不代表其他 DPI 或輔助工具已驗證。

**歷史安裝驗證：** D2-B 對 `4fcedf5` 的 clean export fresh wheel／non-editable install PASS：0.5.0 metadata、18 Core＋23 GUI modules、imports 位於外部 site-packages、`pip check` PASS。D3 對該安裝環境（Qt 6.12.0）完成 Windows plugin smoke；Recovery 的 GUI Exit 0、Controller verification PASS，使用者歷史回報 D3 完成。證據：`D:\Codex\MusicRenamer-D2-Installation-20261031-01/evidence/resume-02/final-report.json` 與 D3 Recovery evidence。**此 wheel 不含後續 UX 1–3，不能稱為目前 HEAD 的安裝驗證，也不是 EXE／Installer 驗收。** D3 的 `manual-acceptance.json` 仍標 NOT_TESTED，與使用者完成回報的紀錄漂移保留，不用磁碟／exit 證據推定全部人工項目 PASS；另一次舊 Attempt 的 Exit Unknown 也未被補寫成成功。

歷史安全回歸使用隔離設定/temp、`-B`、停用 pytest cache、offscreen Qt；**不是含媒體的 Full Suite**。GUI 人工 PASS 與 disk observation 是不同證據：hash／Binding 不能證明 live Controller Adoption 或零 IO。5D-2 的 `created.json` 記錄先建立 Library、Binding 尚 missing；前次快照只讀核對其 H-created `e223e28375865c17398519736fa602ec9d39117b9b2480be518fdff501ca0810` 與當時 Library 相同，Legacy hash 為 `079c5b5d8170670c7e2ad1650d28813d5e09311dcfb5cb4e5278655dd346d6d6`，Binding 為 shared／該次隔離 path／`builtin.downloader`。來源：外部 `MusicRenamer-5D2-20261030-d75428b3` 驗收工作區；本輪不重演 GUI。

較早 5B-2 Review 的 535 passed（64 個 First Adoption cases，含 10 個 native Store／Restart）與 3 個 public-API probes 為歷史證據，對應 `1802f63`；不與後續集合相加計算唯一 cases。永久 tests 見 §14。

**未知／待確認 — Native Crash：** `Qt6Core.dll 6.11.2.0`、exception `0xc0000005`，分類仍為 **Unresolved Intermittent Native Crash**。歷史 Diagnostic Slice 1 僅一次限定測試，1 passed／Exit 0，未重現且未確認 Production defect；決策 C 為暫停調查，不能視為 Fixed。證據：`D:\Codex\MusicRenamer-NativeDiagnostic-20261101-01/evidence/analysis-report.json`。原 Runner event-loop 事故的 dump／Event 證據保留；本輪未操作 dump 或重新調查。

**未驗證：** UX Windows 證據限目前 96 DPI／100%；150%／200% DPI、Screen reader／Accessibility 仍為 NOT_TESTED。offscreen 回歸與 Windows GUI 證據分開，不是含媒體的 Full Suite 或 Release stability 保證。

**已確認差異／影響待評估 — Editable Metadata Drift：** source version 仍為 `0.5.0`；原開發 `.venv` 的 `0.2.0.dist-info`／editable `.pth` 尚未修復。歷史 Audit 亦記錄 `src` 的 `0.5.0.egg-info` 及 stale `SOURCES.txt`；UX launcher 已核對 runtime imports 指向目前 checkout，並非使用舊 Runtime。原開發 Qt 為 `6.11.2`。D2 fresh wheel 的 0.5.0 安裝成功沒有修復原環境，也未驗證含 UX 的新 wheel；仍無獨立 Windows distribution。本輪只讀核對 metadata 檔名與既有紀錄，不安裝、升級或更動版本。

主要測試群組涵蓋 metadata/container compatibility、template/optional/derived contracts、normalization/resolution/extraction conflicts、Planner errors/collisions/dependencies、identity/preflight、Rename/Undo failure recovery，以及 GUI stale results/settings/provenance/copy。參考檔案見末節。

既有 `.pytest_cache` ACL 例外保持不動，本輪未執行 pytest 或重新查 ACL。`.gitignore` 排除 `.venv/`、cache、bytecode、egg-info、build/dist、`test_samples/` 與 `.dev-shared-smoke/`；external smoke root 不屬於本 Git working tree，不宣稱受此 ignore 保護。

## 11. Git / Release State

- **已確認事實：** Branch `main`；HEAD `9a2f73cf4e8fd2b4a2ca75bef2ce6b1a2939399f`。Slice 4、5A–5D 與 GUI UX 1–3 均已本地提交，未另建功能 Tag／Release。
- UX 1：`5fd86dc02d844307c72ac17435e773f6825263af` — `feat(gui): clarify shared rules and working format status`。
- UX 2：`571575eb35acd3defd005ec76a987c3230c88335` — `feat(gui): clarify undo availability and scope`。
- UX 3：`9a2f73cf4e8fd2b4a2ca75bef2ce6b1a2939399f` — `feat(gui): clarify shared library error guidance`。
- 5A（Git history 核對）：`90abd0e6ff7b7ef1e9185025ca8b0bbf5fa2cc4d` — `feat(gui): add read-only shared library candidate preview`。
- 5B-1：`cd5b823ac1d4aa8b07548288770cbc7d783d02be` — `feat(gui): add shared library connection and binding review`。
- 5B-2：`1802f63aaef276edb0621c9f688e0c458b98d77a` — `feat(gui): add first shared library connection adoption`。
- 5C：`5d03731b187af6e4c2302c5f41dbbbc4a127643d` — `feat(gui): add shared library initialization and candidate handoff`。
- 5D-1：`a40f304314c89de6e7c7f36bf94ba6fa6d8013db` — `feat(gui): add first shared library connection dialog`。
- 5D-2：`88aabae921a1ecfa80b9bd28115710c58a451108` — `feat(gui): add new shared library initialization flow`。
- Package authoritative version：`pyproject.toml` 的 `0.5.0`；README current release：`v0.5.0`。
- 最新既有 release tag `v0.5.0` 為 annotated，resolves to `d810e67d21f854a142bae005811ee21c074e0956`，`Prepare Music Renamer v0.5.0`；tag message：`Music Renamer v0.5.0`。Development HEAD 在此 tag 之後，不能把 README 的 release scope 當成全部 HEAD 能力。
- 既有 `v0.2.0`、`v0.3.0`、`v0.4.0` 亦為 annotated tags。此節是目前定位，不重述版本歷史；remote publication 不由本地 tag 存在推定。
- 本次功能的提交紀錄為 local-only、未 Push／Tag／Release；本輪 `git remote -v` 與 remote-tracking refs 為空，沒有 Git 網路或發布系統查核，不推定新的遠端 Release。
- D1 文件修正已於 `4fcedf5cd78ff63053a4a02688a7524792bdade8` 提交。此次快照更新前 working tree clean；更新後僅 `docs/current-state.md` unstaged，index 空，沒有未提交功能修改。本輪未 Commit／Push／Tag／Release；版本仍為 `0.5.0`。

## 12. Open Questions

- 5E 的 Shared A→B ownership、Manager dirty draft、候選 path／相同 Template ID、Binding CAS／UNKNOWN、Review／Adoption 與 close 政策需先 Read-only Audit；尚無實作授權。通用 Legacy Recovery 與完整雙向切換不因 First Connection 完成而自動納入。
- Native crash 根因仍未知；一次限定診斷未確認 defect，調查目前暫停。原 editable metadata drift 尚未修復，含目前 UX HEAD 的 fresh installation／共同封裝也未驗證（§10）。
- 五筆 observations 的精確 source/channel、additional samples、negative samples 與使用者期望仍需補齊；不視為 accepted rules。
- Metadata schema §16 / §17 保存 schema 撰寫當時的 M4A validation 與 Core v0.1 scope；README / tests 描述較新現況。這是帶明確時間限定的舊狀態段落，不能用來判定目前只支援 dry-run 或 M4A 尚未驗證。是否另行更新該文件的歷史狀態段落，尚未授權；本次不修改或重新定義 contract。
- README v0.5.0 的「只有兩種 extraction／不支援 Cover」不代表 development HEAD：Core 已有 opt-in Exact Cover，GUI 仍只有兩個 toggles。Library/Binding 等文件的 Slice 1 開頭亦為分層／當時範圍說明，不能用來否定後續 GUI wiring。

## 13. Next Likely Step

**建議／尚未開始，需另行授權：**

GUI UX 小型改善階段已結束，目前沒有新的 UX Slice 進行中。以下是候選方向，不是 Implementation 授權：

1. **命名／擷取品質：** 先唯讀盤點需求、既有 observations 與正／反例，釐清實際品質缺口，再決定最小 Slice；不把候選 pattern 當成 accepted rule。
2. **Downloader 跨專案整合：** 先核對雙方實際 contracts／source，再規劃 adapter／E2E。開始跨 Repository 整合或 E2E 前，須切換至同時具備兩個 Repository 權限的 Codex Workspace；本輪未核對 Downloader。
3. **交付與安裝：** 暫緩 Renamer 單獨 Installer；共同 Installer 留待 Downloader 整合後規劃。含 UX HEAD 的 fresh wheel、原 editable metadata 一致性與 Release stability 仍待獨立驗證／授權，不把 D2／D3 舊版本 PASS 當成已完成。
4. **Deferred：** 5E Shared A→B Switching 與 Native Crash Investigation 均未恢復；若日後重啟，先定義有界 Audit／Diagnostic 範圍，保留既有證據。

## 14. Authoritative References

- [AGENTS.md](../AGENTS.md)：repository-wide architecture / safety / concurrency guidance。
- [README.md](../README.md)、[pyproject.toml](../pyproject.toml)：目前使用流程、能力/限制、package version 與 dependency constraints。
- [templates.md](templates.md)：template catalog、required/optional semantics、derived/context/extraction 與 sanitization 邊界。
- [downloader-metadata-schema.md](downloader-metadata-schema.md)：container tag interoperability contract；末尾歷史 scope/status 不當作最新 release 狀態。
- [extraction-observations.md](extraction-observations.md)：手動候選案例，不是 accepted requirements 或 automatic logging 設計。
- [naming-library.md](naming-library.md)、[naming-library-store.md](naming-library-store.md)、[naming-binding.md](naming-binding.md)：純資料、Windows CAS/publication 與 app-local selection contracts。
- [naming-session.md](naming-session.md)、[naming-activation.md](naming-activation.md)、[naming-application.md](naming-application.md)、[template-manager.md](template-manager.md)：ownership、readiness、combined draft、feedback、selection/review/adoption、freshness 與 Dialog/Close contracts；分層文件的 Slice 開頭不是目前全專案能力清單。
- [shared-gui-smoke.md](shared-gui-smoke.md)、[dev/shared_gui_smoke.py](../dev/shared_gui_smoke.py)：dev-only 隔離啟動/root policy，不是正式 Mode Switching。
- Core：[models.py](../src/music_renamer_core/models.py)、[metadata.py](../src/music_renamer_core/metadata.py)、[normalization.py](../src/music_renamer_core/normalization.py)、[templates.py](../src/music_renamer_core/templates.py)、[context_resolution.py](../src/music_renamer_core/context_resolution.py)、[extraction.py](../src/music_renamer_core/extraction.py)、[planner.py](../src/music_renamer_core/planner.py)、[preflight.py](../src/music_renamer_core/preflight.py)、[executor.py](../src/music_renamer_core/executor.py)、[undo.py](../src/music_renamer_core/undo.py)、[filesystem.py](../src/music_renamer_core/filesystem.py)、[identity.py](../src/music_renamer_core/identity.py)。Public imports 見 [__init__.py](../src/music_renamer_core/__init__.py)。
- GUI：[controller.py](../src/music_renamer_gui/controller.py)、[workers.py](../src/music_renamer_gui/workers.py)、[settings.py](../src/music_renamer_gui/settings.py)、[table_model.py](../src/music_renamer_gui/table_model.py)、[format_editor.py](../src/music_renamer_gui/format_editor.py)、[preview_table.py](../src/music_renamer_gui/preview_table.py)。
- Shared GUI source：[naming_application.py](../src/music_renamer_gui/naming_application.py)、[naming_session.py](../src/music_renamer_gui/naming_session.py)、[naming_store_runner.py](../src/music_renamer_gui/naming_store_runner.py)、[template_manager.py](../src/music_renamer_gui/template_manager.py)、[naming_close.py](../src/music_renamer_gui/naming_close.py)、[shared_library_dialog.py](../src/music_renamer_gui/shared_library_dialog.py)、[main_window.py](../src/music_renamer_gui/main_window.py)、[app.py](../src/music_renamer_gui/app.py)。
- Tests：[test_templates.py](../tests/test_templates.py)、[test_context_resolution.py](../tests/test_context_resolution.py)、[test_extraction.py](../tests/test_extraction.py)、[test_extraction_rules.py](../tests/test_extraction_rules.py)、[test_planner_extraction_integration.py](../tests/test_planner_extraction_integration.py)、[test_preflight.py](../tests/test_preflight.py)、[test_executor_failures.py](../tests/test_executor_failures.py)、[test_undo_failures.py](../tests/test_undo_failures.py)、[test_real_samples.py](../tests/test_real_samples.py)、[test_gui_extraction_settings.py](../tests/test_gui_extraction_settings.py)、[test_gui_extraction_configuration.py](../tests/test_gui_extraction_configuration.py)、[test_gui_provenance.py](../tests/test_gui_provenance.py)、[test_gui_preview_copy.py](../tests/test_gui_preview_copy.py)。
- Shared regressions：[test_gui_naming_activation.py](../tests/test_gui_naming_activation.py)、[test_gui_naming_startup.py](../tests/test_gui_naming_startup.py)、[test_gui_naming_selection.py](../tests/test_gui_naming_selection.py)、[test_gui_template_selector.py](../tests/test_gui_template_selector.py)、[test_gui_naming_foundation.py](../tests/test_gui_naming_foundation.py)、[test_gui_template_manager_integration.py](../tests/test_gui_template_manager_integration.py)、[test_gui_shared_smoke_environment.py](../tests/test_gui_shared_smoke_environment.py)。
- Slice 5A–5D contracts／regressions：[naming-application.md](naming-application.md) 對應章節、[test_gui_naming_candidate.py](../tests/test_gui_naming_candidate.py)、[test_gui_naming_connection.py](../tests/test_gui_naming_connection.py)、[test_gui_naming_first_adoption.py](../tests/test_gui_naming_first_adoption.py)、[test_gui_naming_initialization.py](../tests/test_gui_naming_initialization.py)、[test_gui_shared_library_dialog.py](../tests/test_gui_shared_library_dialog.py)、[test_gui_shared_library_initialization.py](../tests/test_gui_shared_library_initialization.py)。
- Slice 4：[shared_rules_editor.py](../src/music_renamer_gui/shared_rules_editor.py)、[test_gui_manager_rules_draft.py](../tests/test_gui_manager_rules_draft.py)、[test_gui_manager_combined_forms.py](../tests/test_gui_manager_combined_forms.py)、[test_gui_shared_rules_editor.py](../tests/test_gui_shared_rules_editor.py)、[test_gui_shared_rules_review_integration.py](../tests/test_gui_shared_rules_review_integration.py)。
- GUI UX：[test_gui_working_format_status.py](../tests/test_gui_working_format_status.py)、[test_gui_undo_scope_status.py](../tests/test_gui_undo_scope_status.py)、[test_gui_shared_library_error_guidance.py](../tests/test_gui_shared_library_error_guidance.py)。

若本快照與未來 code/tests/guidance 不一致，先核對並回報差異，不用本文件覆蓋較新的 contract。更新本快照時重查日期、Git baseline、Current Work、health evidence 與最可能下一步，不累積成版本歷史。
