# Music Renamer — Current State

狀態快照：2026-10-05；檢查基準為 `cfadd498b17dfb318b872bdea9f1532045d68ccb`（`main`）。這是新對話的壓縮上下文，不是 changelog、roadmap 或新的實作授權。開始工作前仍需重新確認 Git 狀態與相關實作；本文件不取代 authoritative references。

## 1. Purpose

Music Renamer 是可獨立使用的 metadata-aware 音樂檔案重新命名工具，包含可重用 Python Core 與選用 PySide6 GUI。從 embedded metadata 產生可檢視的 RenamePlan，在使用者核准後安全改名，並提供 same-session Undo；不修改音訊、內嵌 metadata 或封面。

Downloader 相容性目前是音訊 metadata contract 與真實檔案測試，不是 Downloader runtime integration 或 source-code dependency。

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

## 3. Current User Workflow

1. 以 `python -m music_renamer_gui` 或根目錄 `啟動 Music Renamer.bat` 啟動。Launcher 切換到自身目錄，優先使用 `.venv\Scripts\python.exe`，否則使用系統 Python；失敗時保留錯誤視窗。
2. 選取單一資料夾；只掃描第一層 `.opus` / `.m4a` candidates，Core 再驗證 source safety。
3. 編輯 template（預設 `{artist} - {title}`），可插入 fields、括號與 optional segment；依需要設定 Artist Alias、Title Cleanup 與兩條 extraction 開關（預設皆 disabled）。
4. Scan / Refresh Preview；table 顯示 Core plan 的原始／新檔名、effective artist/title、status、reason。Tooltip 提供 transformation / derived provenance。
5. 可透過標準 Copy shortcut 或右鍵「複製」複製 selected display cells；同列 tab、跨列 newline，sparse selection 只輸出已選格，不附 header/tooltip，不改 controller state。
6. Rename 前 background preflight 與確認；warning 必須明確 acknowledgement，Executor 再驗證後才 mutation。GUI 執行整份可執行 batch，不是 selected-row Rename。
7. Rename / Undo 完成後重新掃描。GUI 提供最近一次成功 Rename 的 same-session Undo；變更 template 或 normalization config 會使 preview 失效但保留 Undo slot，切換資料夾會清除該 slot。

## 4. Stable Contracts / Invariants

安全規則以 [AGENTS.md](../AGENTS.md) 為準；這裡只摘要接續工作必須理解的邊界：

- Planning / preflight 不 mutation；invalid preflight 拒絕完整 batch，ERROR item 不能被忽略後部分執行。READY 可執行，WARNING 需 acknowledgement，UNCHANGED 是 no-op。
- 所有音訊 forward / rollback / Undo / compensation moves 都不得 overwrite unrelated entries；維持 identity、case-insensitive collision 與 dependency validation。
- 同目錄、同 filesystem；拒絕不支援的 symlink / reparse / non-regular sources。保留來源 extension（Planner 包含其原始大小寫）與檔案內容。
- Executor / Undo 不重新讀 metadata、render template 或決定 destination；使用已建立 plan / transaction record。
- Raw metadata 與 effective values、derived values 與 provenance 必須分開。Extraction 不覆寫 canonical `artist`，`title_artist` 不套用 Artist Alias。
- 多檔案 rename 是 transaction-like batch；two-phase rename、rollback 與 Undo compensation 不是 ACID、atomic batch、guaranteed recovery 或 crash-safe。
- Core imports 不依賴 GUI/test dependencies；Downloader 相容性不依賴其 source code。GUI background results 必須仍屬於目前 operation/inputs。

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

GUI `ApplicationSettings` 保存 Artist Alias、Title Cleanup 與 `ExtractionRuleConfig`；`NormalizationConfigSnapshot` 與 `ScanRequest` 將設定送入 worker。Template text 是 controller input，目前不在持久化 settings schema 中。

## 6. Current Feature Status

- **Metadata:** Mutagen OggOpus / MP4 reader；Opus tags case-insensitive、M4A UTF-8 freeform bytes 與 `trkn` representation 正規化。缺 optional metadata 可正常讀取；不做 title cleanup、artist verification、comment reconstruction 或 filename fallback。
- **Normalization:** explicit Artist Alias（NFC comparison、single-hop，拒絕 chains/cycles）與 ordered exact prefix/suffix Title Cleanup（NFC comparison，清理成空 title 時 error），只影響 planning values。
- **Template:** 20 registered placeholders、escaped literal braces、Unicode literals、independent non-nested `{% optional %}...{% endoptional %}`。Required `None` / `""` error；optional 任何欄位缺值省略整段。`[]` 是 literal；whitespace-only metadata 與 derived validation 的差異見 [templates.md](templates.md)。
- **Extraction:** 只有 `Artist「Title」`（單組 quotes、結尾 closing quote）與 `Title ⧸ Artist`（單個 U+29F8、左右各一 ASCII space）。固定 built-in IDs 為 `builtin.artist_quoted_title`、`builtin.title_slash_artist`；只提供 title 與 title_artist。其餘 derived fields 是 engine-supported，不代表 built-in rules 會產生。
- **Rename / Undo:** chain、swap、cycle、case-only rename；two-phase Windows no-replace moves，identity validation，best-effort rollback/compensation 與 structured outcomes。
- **GUI / persistence:** Format Editor、Alias / Cleanup / Extraction editors、provenance Preview、Copy、background Scan / preflight / Rename / Undo。Settings Save 寫 v3；v1/v2 backward-load 預設 extraction disabled，不自動 rewrite；未知 keys/future schema 整份拒絕，persistence failure 不更新 active config。
- **Compatibility:** 有真實 Downloader Opus/M4A metadata、JPEG cover、dry-run 與 copy-based Rename/Undo preservation tests。這與自動 Downloader integration 是兩件事。

## 7. Known Limitations

- Mutation Windows-only；same-directory / same-filesystem，無 overwrite mode、recursive GUI discovery 或 selected-row execution。
- 無 persistent Undo history/journal、restart Undo、crash recovery 或 SHA-256 runtime identity。Size/mtime/IDs 不等同內容 hash；preflight 不能保證稍後權限與 filesystem state 不變。
- 無 AI、YouTube lookup、metadata editing、filename fallback parser、Downloader runtime integration、arbitrary regex / generic extraction editor。
- 無 generic dash、Cover/version、media-type 或 covered-by extraction；registered version/performer/media_type 必須由明確 context producer 提供。
- 多個一致 title-only proposals 可合併，但 `MetadataTransformation` 未完整保存全部 source rule IDs；一致 derived proposals 則保留 ordered traces。此限制已接受延後，不能假裝 provenance 完整或有 priority。
- Slash capture `MyGO!!!!! cover ver.` 不拆 version；quoted-title capture 可將 `【Official Live Video】` 併入 title_artist，不做 canonicalization。五筆候選案例皆仍 `Needs more samples`，見 [extraction-observations.md](extraction-observations.md)。
- Real sample tests 依賴 ignored local `test_samples/`；缺 samples 時會 skip。測試覆蓋存在不等於所有 checkout 都會實際執行這些 cases。

## 8. Current Work

Project context workflow 已完成：本 snapshot 已建立，`AGENTS.md` 已加入 `Project context` 閱讀入口；兩項文件變更仍未提交。目前沒有進行中的功能實作；Downloader integration architecture / contract analysis 是待開始的下一主線，而非已進行的 implementation。

## 9. Recent Decisions

- v0.5.0 已以 annotated local release tag 固定；後續 observation log 是獨立 development document，不是 feature promise。
- Template legality 採 explicit catalog，Planner 正式 render resolved TemplateContext；不把 derived fields 併入 TrackMetadata。
- Extraction 在 Alias / Cleanup 後讀取 fixed effective title snapshot，再 render/sanitize；proposals 先收集再合併，不以先命中規則作優先權。
- Extraction explicit opt-in，settings v3 保留舊 schema compatibility 與 persistence-first state update。
- 新 extraction pattern 先收集 positive/negative samples；不因單一 observation 放寬規則，亦不自動 logging/telemetry。
- Project context 入口由 `AGENTS.md` 規定：substantial planning / implementation 前閱讀本 snapshot 與相關 architecture / contract 文件。Snapshot 不高於 AGENTS、explicit contracts、source code 或 tests；遇到 stale/conflicting 資訊應回報，不默認它正確。

## 10. Repository Health

目前 working tree 只有 project context 文件變更，並非 clean；具體狀態見下一節。最近一次已記錄的唯讀快檢包含成功的 pytest collection（Core 662、GUI 328、合計 990 cases）、`pip check`、Core import isolation 與 whitespace check。Collection 不是 test execution；這些結果不是本次 snapshot 更新重新執行的結果。

最近已驗收的 release baseline 為 Core **662 passed**、GUI **328 passed**、Full **990 passed**，含 compileall、GUI/外部目錄 launcher smoke、Core isolation 與文件例子 smoke；這是已確認的先前驗證，不是本次重新執行結果。此次只有文件工作，沒有重跑完整 suite。

主要測試群組涵蓋 metadata/container compatibility、template/optional/derived contracts、normalization/resolution/extraction conflicts、Planner errors/collisions/dependencies、identity/preflight、Rename/Undo failure recovery，以及 GUI stale results/settings/provenance/copy。參考檔案見末節。

既有 `.pytest_cache` ACL 例外曾獲明確允許保留，不代表 Core bug；最近一次 collection 停用 cacheprovider、Python 使用 `-B`，未修 ACL、刪除或重建 cache。該 ACL 狀態此次未重新測試。`.gitignore` 排除 `.venv/`、cache、bytecode、egg-info、build/dist 與 `test_samples/`。

## 11. Git / Release State

- Branch：`main`；檢查基準 HEAD：`cfadd498b17dfb318b872bdea9f1532045d68ccb`，`Add extraction observation log`。
- Package authoritative version：`pyproject.toml` 的 `0.5.0`；README current release：`v0.5.0`。
- Annotated tag `v0.5.0` resolves to `d810e67d21f854a142bae005811ee21c074e0956`，`Prepare Music Renamer v0.5.0`；tag message：`Music Renamer v0.5.0`。HEAD 在它之後一個 documentation-only commit，非新的 release。
- 既有 `v0.2.0`、`v0.3.0`、`v0.4.0` 亦為 annotated tags。此節是目前定位，不重述版本歷史；remote publication 不由本地 tag 存在推定。
- 目前實際 working tree：` M AGENTS.md`（新增 Project context section）、`?? docs/current-state.md`（untracked snapshot）；無 staged files，其他 tracked 檔案無變更。Context workflow 已完成但尚未 commit；開始新工作前應重查此狀態。

## 12. Open Questions

- 下一主線 Downloader integration 的入口、呼叫方式、user confirmation 與具體 scope 尚未形成此 repository 的已接受實作 contract；不得將其推定為自動改名或共享 source code。
- 五筆 observations 的精確 source/channel、additional samples、negative samples 與使用者期望仍需補齊；不視為 accepted rules。
- Metadata schema §16 / §17 保存 schema 撰寫當時的 M4A validation 與 Core v0.1 scope；README / tests 描述較新現況。這是帶明確時間限定的舊狀態段落，不能用來判定目前只支援 dry-run 或 M4A 尚未驗證。是否另行更新該文件的歷史狀態段落，尚未授權；本次不修改或重新定義 contract。

## 13. Next Likely Step

**Downloader integration 的 architecture / contract analysis。** 這是使用者已確認準備開始的下一主線方向，不是已接受的實作規格；先界定現有 Downloader metadata contract 與 Renamer public API 的接合方式及安全邊界。此次不開始分析或實作，也不擴充 extraction patterns。

## 14. Authoritative References

- [AGENTS.md](../AGENTS.md)：repository-wide architecture / safety / concurrency guidance。
- [README.md](../README.md)、[pyproject.toml](../pyproject.toml)：目前使用流程、能力/限制、package version 與 dependency constraints。
- [templates.md](templates.md)：template catalog、required/optional semantics、derived/context/extraction 與 sanitization 邊界。
- [downloader-metadata-schema.md](downloader-metadata-schema.md)：container tag interoperability contract；末尾歷史 scope/status 不當作最新 release 狀態。
- [extraction-observations.md](extraction-observations.md)：手動候選案例，不是 accepted requirements 或 automatic logging 設計。
- Core：[models.py](../src/music_renamer_core/models.py)、[metadata.py](../src/music_renamer_core/metadata.py)、[normalization.py](../src/music_renamer_core/normalization.py)、[templates.py](../src/music_renamer_core/templates.py)、[context_resolution.py](../src/music_renamer_core/context_resolution.py)、[extraction.py](../src/music_renamer_core/extraction.py)、[planner.py](../src/music_renamer_core/planner.py)、[preflight.py](../src/music_renamer_core/preflight.py)、[executor.py](../src/music_renamer_core/executor.py)、[undo.py](../src/music_renamer_core/undo.py)、[filesystem.py](../src/music_renamer_core/filesystem.py)、[identity.py](../src/music_renamer_core/identity.py)。Public imports 見 [__init__.py](../src/music_renamer_core/__init__.py)。
- GUI：[controller.py](../src/music_renamer_gui/controller.py)、[workers.py](../src/music_renamer_gui/workers.py)、[settings.py](../src/music_renamer_gui/settings.py)、[table_model.py](../src/music_renamer_gui/table_model.py)、[format_editor.py](../src/music_renamer_gui/format_editor.py)、[preview_table.py](../src/music_renamer_gui/preview_table.py)。
- Tests：[test_templates.py](../tests/test_templates.py)、[test_context_resolution.py](../tests/test_context_resolution.py)、[test_extraction.py](../tests/test_extraction.py)、[test_extraction_rules.py](../tests/test_extraction_rules.py)、[test_planner_extraction_integration.py](../tests/test_planner_extraction_integration.py)、[test_preflight.py](../tests/test_preflight.py)、[test_executor_failures.py](../tests/test_executor_failures.py)、[test_undo_failures.py](../tests/test_undo_failures.py)、[test_real_samples.py](../tests/test_real_samples.py)、[test_gui_extraction_settings.py](../tests/test_gui_extraction_settings.py)、[test_gui_extraction_configuration.py](../tests/test_gui_extraction_configuration.py)、[test_gui_provenance.py](../tests/test_gui_provenance.py)、[test_gui_preview_copy.py](../tests/test_gui_preview_copy.py)。

若本快照與未來 code/tests/guidance 不一致，先核對並回報差異，不用本文件覆蓋較新的 contract。更新本快照時重查日期、Git baseline、Current Work、health evidence 與唯一下一步，不累積成版本歷史。
