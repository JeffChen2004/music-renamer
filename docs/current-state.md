# Music Renamer — Current State

狀態快照：2026-10-19；檢查基準為 `4cd14a2d71312f2d28670fbce6e19928b1052d80`（`main`）。這是新對話的壓縮上下文，不是 changelog、roadmap 或新的實作授權。開始工作前仍需重新確認 Git 狀態與相關實作；本文件不取代 authoritative references。

## 1. Purpose

Music Renamer 是可獨立使用的 metadata-aware 音樂檔案重新命名工具，包含可重用 Python Core 與選用 PySide6 GUI。從 embedded metadata 產生可檢視的 RenamePlan，在使用者核准後安全改名，並提供 same-session Undo；不修改音訊、內嵌 metadata 或封面。

Core 不依賴 Downloader source；metadata interoperability、Shared Naming contracts 與另一 repository 的 adapter integration 必須分開看。本快照未核對 Downloader checkout，不推定其 runtime integration 進度；本階段實作的是 Music Renamer Shared GUI，不是 Downloader integration。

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
```

Core `NamingLibrary` schema v1 管理 Template definitions、Alias、Cleanup；Windows Store 使用 revision + raw-byte SHA-256 CAS、persistent sidecar LockFileEx 與 atomic publication。App-local `NamingBinding` schema v1 保存 mode、Library absolute path、selected ID；Binding CAS 使用 path + raw-byte hash。Library／Binding 是獨立資源，不是跨檔案 atomic transaction。

Main Window 長期持有 `NamingApplicationHost` 與獨立的 `TemplateManagerHost`；各自使用 NamingSession／Runner，Manager 不保存正式 Binding，也不 parent 到短命 Dialog。Session 分開保存 confirmed observations、drafts、pending requests、terminal outcomes 與 reconciliation。Qt Runner 將 Store IO 放背景，單 worker thread，最多一筆 bounded successor handoff；不重疊 IO、不 blind retry。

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

Local `ApplicationSettings` 仍為 schema v3，保存 Alias、Cleanup 與 Extraction，Template working text 不在此 schema。Shared definitions／rules 在 Library v1，selection 在 Binding v1；不要為新入口自行合併或擴充 schema。`NormalizationConfigSnapshot`／`ScanRequest` 將有效配置送入 worker。

## 6. Current Feature Status

- **Metadata:** Mutagen OggOpus / MP4 reader；Opus tags case-insensitive、M4A UTF-8 freeform bytes 與 `trkn` representation 正規化。缺 optional metadata 可正常讀取；不做 title cleanup、artist verification、comment reconstruction 或 filename fallback。
- **Normalization:** explicit Artist Alias（NFC comparison、single-hop，拒絕 chains/cycles）與 ordered exact prefix/suffix Title Cleanup（NFC comparison，清理成空 title 時 error），只影響 planning values。
- **Template:** 20 registered placeholders、escaped literal braces、Unicode literals、independent non-nested `{% optional %}...{% endoptional %}`。Required `None` / `""` error；optional 任何欄位缺值省略整段。`[]` 是 literal；whitespace-only metadata 與 derived validation 的差異見 [templates.md](templates.md)。
- **Extraction:** GUI 仍只有 explicit opt-in `Artist「Title」` 與 `Title ⧸ Artist` toggles（固定 IDs `builtin.artist_quoted_title`、`builtin.title_slash_artist`），只產生 title／title_artist。Core 額外已有 opt-in `ExactCoverSuffixRule(rule_id)`：精確 `Title (Cover)` → title＋version=`Cover`；未接入 GUI settings/defaults，不代表 slash `cover ver.` 會拆 version。其他 derived fields 可由明確 context producer 提供。
- **Rename / Undo:** chain、swap、cycle、case-only rename；two-phase Windows no-replace moves，identity validation，best-effort rollback/compensation 與 structured outcomes。
- **GUI / persistence:** Format Editor、Alias / Cleanup / Extraction editors、provenance Preview、Copy、background Scan / preflight / Rename / Undo。Settings Save 寫 v3；v1/v2 backward-load 預設 extraction disabled，不自動 rewrite；未知 keys/future schema 整份拒絕，persistence failure 不更新 active config。
- **Shared GUI:** Phase 3 與 Slice 4A/4B/4C 已完成並提交：Selector、三分頁 Manager、combined-form atomic draft update、validation feedback lifecycle、Binding CAS selection、Manager COMMITTED → App Review → explicit Adoption、freshness/final admission guards、Readiness 與 multi-owner Close。Slice 4 獨立 Review/必要修復及 Windows 手動驗收完成；Slice 4C 使用者確認 6/6 通過，非本輪重新手測。正式切換／匯入／初始化入口未提供。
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
- 無 persistent UNKNOWN history／通用 blocked-source recovery UI／filesystem watcher；部分來源失敗需 restart。Freshness guard 只檢查已被 Manager 確認的 observation history，不能即時偵測尚未觀察到的外部更新。普通 Reload 不自動 discard/rebase draft；保留 working format 同時採用新 shared rules 的 atomic override 未實作。
- 同 App 的 Selector/Manager 互斥及 selected ID protection 不等於跨 App reference integrity。Dev GUI 仍具正式 Rename/Undo 能力，不是強制 Preview-only sandbox；不要選真實媒體。

## 8. Current Work

Slice 4A／4B／4C 已完成實作、獨立 Review、修復、Windows 手動驗收及本地 Commit。目前沒有進行中的功能實作；本輪僅做文件一致性與快照更新。Slice 5 尚未開始；Downloader Shared Naming integration 亦未開始，不以此推定另一 repository 既有 adapter 的狀態。

## 9. Recent Decisions

- v0.5.0 annotated release tag 固定；目前 Shared Naming／Exact Cover／dev smoke 是其後的 development HEAD，未建立新 release。
- Template legality 採 explicit catalog，Planner 正式 render resolved TemplateContext；不把 derived fields 併入 TrackMetadata。
- Extraction 在 Alias / Cleanup 後讀取 fixed effective title snapshot，再 render/sanitize；proposals 先收集再合併，不以先命中規則作優先權。
- Extraction explicit opt-in，settings v3 保留舊 schema compatibility 與 persistence-first state update。
- Library definitions/default、app-local selected ID、session working text 分開；Library Save、Binding Save、Review、Adoption 各有獨立語意，不是 save-all transaction。
- Shared Template/Alias/Cleanup 共用一份 Library draft 與完整文件 CAS；Save 不 activation。Slice 5 才規劃正式 Explicit Import／Initialize／Mode／Path Switching，開發測試 setup 與純 legacy conversion primitives 不替代該功能。
- 新 extraction pattern 先收集 positive/negative samples；不因單一 observation 放寬規則，亦不自動 logging/telemetry。
- Project context 入口由 `AGENTS.md` 規定：substantial planning / implementation 前閱讀本 snapshot 與相關 architecture / contract 文件。Snapshot 不高於 AGENTS、explicit contracts、source code 或 tests；遇到 stale/conflicting 資訊應回報，不默認它正確。

## 10. Repository Health

本輪更新前 working tree clean、index 空。2026-10-19 本輪僅做 pytest collection：**1973 cases**（依檔名分類：`test_gui_*.py` 1005、其他 tests 968）。Collection 不等於 passed，也不是本輪 Core/GUI suite 執行結果。使用 `-B`、停用 cacheprovider、外部 basetemp 與 process-local media-open audit guard；不執行 fixtures/test bodies，不讀取/複製音訊。

最近限定回歸（歷史執行，不是本輪重跑）：Slice 4C 最終 Review 在提交前相同程式/測試內容上執行新增 admission **12 passed**，以及包含這 12 cases 的 integration/Foundation/Manager/Close/Activation **174 passed**；另有 3 個唯讀 exception/nested/native-destruction probes 通過。修復階段 Core configuration subset **587 passed**，不是完整 Core-only suite。上述內容已納入 `4cd14a2`。

最近一次已回報 Full Suite 為 **1943 passed**：Slice 4B-2 UX/Validation Feedback 實作內容，後提交於 `50d9f3cbd0e286d2aaa351b867035a8a381efcaa`。此為過往驗證回報，未找到可核對的已追蹤原始測試 log；不能當成目前 HEAD 的完整測試結果。Slice 4C 新增 30 cases 後未以該歷史 Full Suite 證明全量通過；本輪亦不重跑媒體測試。Windows Slice 4 手動驗收以使用者確認為依據，非自動化測試或本輪重新手測。

主要測試群組涵蓋 metadata/container compatibility、template/optional/derived contracts、normalization/resolution/extraction conflicts、Planner errors/collisions/dependencies、identity/preflight、Rename/Undo failure recovery，以及 GUI stale results/settings/provenance/copy。參考檔案見末節。

既有 `.pytest_cache` ACL 例外保持不動，本輪 `-B`／停用 cacheprovider，未重新查 ACL。`.gitignore` 排除 `.venv/`、cache、bytecode、egg-info、build/dist、`test_samples/` 與 `.dev-shared-smoke/`；external smoke root 不屬於本 Git working tree，不宣稱受此 ignore 保護。

## 11. Git / Release State

- Branch：`main`；HEAD：`4cd14a2d71312f2d28670fbce6e19928b1052d80`，`fix(gui): guard shared rules adoption against stale review and close`。Slice 4A/4B/4C 均已本地提交；不是新的 release。
- Package authoritative version：`pyproject.toml` 的 `0.5.0`；README current release：`v0.5.0`。
- 最新既有 release tag `v0.5.0` 為 annotated，resolves to `d810e67d21f854a142bae005811ee21c074e0956`，`Prepare Music Renamer v0.5.0`；tag message：`Music Renamer v0.5.0`。Development HEAD 在此 tag 之後，不能把 README 的 release scope 當成全部 HEAD 能力。
- 既有 `v0.2.0`、`v0.3.0`、`v0.4.0` 亦為 annotated tags。此節是目前定位，不重述版本歷史；remote publication 不由本地 tag 存在推定。
- 本次 refresh 開始前 clean；完成後只修改 `docs/current-state.md`、`docs/naming-application.md`、`docs/naming-session.md`，index 空，文件保持 uncommitted。未建立 commit/tag 或 push；開始新工作前重新核對。

## 12. Open Questions

- Slice 5 Explicit Shared Initialization／Legacy Import／Mode & Path Switching 尚待 Read-only Planning Audit：需釐清明確同意、既有設定保留、獨立 Library/Binding 寫入失敗與 active-job/source ownership 等契約；尚無實作或已核准的新 migration flow。Downloader Shared Naming integration 另行規劃。
- 五筆 observations 的精確 source/channel、additional samples、negative samples 與使用者期望仍需補齊；不視為 accepted rules。
- Metadata schema §16 / §17 保存 schema 撰寫當時的 M4A validation 與 Core v0.1 scope；README / tests 描述較新現況。這是帶明確時間限定的舊狀態段落，不能用來判定目前只支援 dry-run 或 M4A 尚未驗證。是否另行更新該文件的歷史狀態段落，尚未授權；本次不修改或重新定義 contract。
- README v0.5.0 的「只有兩種 extraction／不支援 Cover」不代表 development HEAD：Core 已有 opt-in Exact Cover，GUI 仍只有兩個 toggles。Library/Binding 等文件的 Slice 1 開頭亦為分層／當時範圍說明，不能用來否定後續 GUI wiring。

## 13. Next Likely Step

**Slice 5 Read-only Planning Audit — Explicit Shared Initialization／Legacy Import／Mode & Path Switching。** 以現有 Library/Binding/Session/Host 與已完成的 Shared GUI 為基準，先釐清跨資源失敗與 ownership/consent 契約，不直接開始 implementation；Downloader integration 不混入本輪。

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
- Shared GUI source：[naming_application.py](../src/music_renamer_gui/naming_application.py)、[naming_session.py](../src/music_renamer_gui/naming_session.py)、[naming_store_runner.py](../src/music_renamer_gui/naming_store_runner.py)、[template_manager.py](../src/music_renamer_gui/template_manager.py)、[naming_close.py](../src/music_renamer_gui/naming_close.py)、[main_window.py](../src/music_renamer_gui/main_window.py)、[app.py](../src/music_renamer_gui/app.py)。
- Tests：[test_templates.py](../tests/test_templates.py)、[test_context_resolution.py](../tests/test_context_resolution.py)、[test_extraction.py](../tests/test_extraction.py)、[test_extraction_rules.py](../tests/test_extraction_rules.py)、[test_planner_extraction_integration.py](../tests/test_planner_extraction_integration.py)、[test_preflight.py](../tests/test_preflight.py)、[test_executor_failures.py](../tests/test_executor_failures.py)、[test_undo_failures.py](../tests/test_undo_failures.py)、[test_real_samples.py](../tests/test_real_samples.py)、[test_gui_extraction_settings.py](../tests/test_gui_extraction_settings.py)、[test_gui_extraction_configuration.py](../tests/test_gui_extraction_configuration.py)、[test_gui_provenance.py](../tests/test_gui_provenance.py)、[test_gui_preview_copy.py](../tests/test_gui_preview_copy.py)。
- Shared regressions：[test_gui_naming_activation.py](../tests/test_gui_naming_activation.py)、[test_gui_naming_startup.py](../tests/test_gui_naming_startup.py)、[test_gui_naming_selection.py](../tests/test_gui_naming_selection.py)、[test_gui_template_selector.py](../tests/test_gui_template_selector.py)、[test_gui_naming_foundation.py](../tests/test_gui_naming_foundation.py)、[test_gui_template_manager_integration.py](../tests/test_gui_template_manager_integration.py)、[test_gui_shared_smoke_environment.py](../tests/test_gui_shared_smoke_environment.py)。
- Slice 4：[shared_rules_editor.py](../src/music_renamer_gui/shared_rules_editor.py)、[test_gui_manager_rules_draft.py](../tests/test_gui_manager_rules_draft.py)、[test_gui_manager_combined_forms.py](../tests/test_gui_manager_combined_forms.py)、[test_gui_shared_rules_editor.py](../tests/test_gui_shared_rules_editor.py)、[test_gui_shared_rules_review_integration.py](../tests/test_gui_shared_rules_review_integration.py)。

若本快照與未來 code/tests/guidance 不一致，先核對並回報差異，不用本文件覆蓋較新的 contract。更新本快照時重查日期、Git baseline、Current Work、health evidence 與唯一下一步，不累積成版本歷史。
