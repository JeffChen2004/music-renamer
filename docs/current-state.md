# Music Renamer — Current State

2026-11-03。Lean Stage 3 在 `refactor/lean-workflow` 工作樹中，尚未提交。

## 1. Purpose

Music Renamer 是可獨立使用的 metadata-aware 音樂檔案重新命名工具，包含可重用 Python Core 與選用 PySide6 GUI。從 embedded metadata 產生可檢視的 RenamePlan，在使用者核准後安全改名，並提供 same-session Undo；不修改音訊、內嵌 metadata 或封面。

Core 不依賴 Downloader source。兩套程式透過既有 metadata 與 B1 資料夾交接契約配合。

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

正式 GUI 由 MainWindow／Catalog Host 啟動。Catalog 保存範本、預設選擇、Alias 與 Cleanup，
Extraction 繼續由原 ApplicationSettings schema v3 保存。詳見 [Catalog](naming-catalog.md)。

## 3. Current User Workflow

1. 選擇資料夾，或以 B1 `--folder` 帶入。啟動不自動掃描或改名。
2. 在管理命名設定中初始化、明確匯入或保存 Catalog。標題擷取另行設定。
3. 掃描、預覽及確認後改名。同一 session 可復原已完成的作業。

## 4. Stable Contracts / Invariants

核心媒體安全規範見 [AGENTS.md](../AGENTS.md)。Catalog 的 CAS、取消與 UNKNOWN 契約見
[Naming Session](naming-session.md) 和 [Library Store](naming-library-store.md)。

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
| `NamingLibrary` / `TemplateDefinition` | immutable schema v1；revision、ordered Alias/Cleanup/custom templates、default ID；logical built-ins 不可偽造/edit/delete，Catalog 使用 default ID 保存選擇。 |
| `SessionState` / `StoreRequest` / `StoreResult` / `Reconciliation` | immutable observations/drafts、operation UUID/path/generations、READ_ONLY/COMMITTED/NOT_COMMITTED/UNKNOWN 與待核對來源；foreign/duplicate result 不釋放其他 pending。 |

Catalog 使用 Library v1 的 default ID 保存選取。原 ApplicationSettings v3 供 Extraction
讀寫並保留舊欄位。有效規則以 ScanRequest snapshot 交給 worker。

## 6. Current Feature Status

- **Metadata:** Mutagen OggOpus / MP4 reader；Opus tags case-insensitive、M4A UTF-8 freeform bytes 與 `trkn` representation 正規化。缺 optional metadata 可正常讀取；不做 title cleanup、artist verification、comment reconstruction 或 filename fallback。
- **Normalization:** explicit Artist Alias（NFC comparison、single-hop，拒絕 chains/cycles）與 ordered exact prefix/suffix Title Cleanup（NFC comparison，清理成空 title 時 error），只影響 planning values。
- **Template:** 20 registered placeholders、escaped literal braces、Unicode literals、independent non-nested `{% optional %}...{% endoptional %}`。Required `None` / `""` error；optional 任何欄位缺值省略整段。`[]` 是 literal；whitespace-only metadata 與 derived validation 的差異見 [templates.md](templates.md)。
- **Extraction:** GUI 仍只有 explicit opt-in `Artist「Title」` 與 `Title ⧸ Artist` toggles（固定 IDs `builtin.artist_quoted_title`、`builtin.title_slash_artist`），只產生 title／title_artist。Core 額外已有 opt-in `ExactCoverSuffixRule(rule_id)`：精確 `Title (Cover)` → title＋version=`Cover`；未接入 GUI settings/defaults，不代表 slash `cover ver.` 會拆 version。其他 derived fields 可由明確 context producer 提供。
- **Rename / Undo:** chain、swap、cycle、case-only rename；two-phase Windows no-replace moves，identity validation，best-effort rollback/compensation 與 structured outcomes。
- **GUI / persistence:** Format Editor、Catalog Manager、獨立 Extraction Editor、provenance Preview、Copy、background Scan / preflight / Rename / Undo。Settings Save 寫 v3；v1/v2 backward-load 預設 extraction disabled，不自動 rewrite；未知 keys/future schema 整份拒絕，persistence failure 不更新 active config。
- **Compatibility:** 真實 Downloader Opus/M4A metadata、JPEG cover、dry-run 與 copy-based Rename/Undo preservation tests；不推定另一 repository 的 adapter/UI 進度。

## 7. Known Limitations

- Mutation Windows-only；same-directory / same-filesystem，無 overwrite mode、recursive GUI discovery 或 selected-row execution。
- 無 persistent Undo history/journal、restart Undo、crash recovery 或 SHA-256 runtime identity。Size/mtime/IDs 不等同內容 hash；preflight 不能保證稍後權限與 filesystem state 不變。
- 無 AI、YouTube lookup、metadata editing、filename fallback parser、arbitrary regex / generic extraction editor。
- 無 generic dash、slash Cover-aware/version、media-type 或 covered-by extraction；Exact Cover 只存在 Core opt-in API，不是 GUI 開關。Registered performer/media_type 仍需明確 context producer。
- 多個一致 title-only proposals 可合併，但 `MetadataTransformation` 未完整保存全部 source rule IDs；一致 derived proposals 則保留 ordered traces。此限制已接受延後，不能假裝 provenance 完整或有 priority。
- Slash capture `MyGO!!!!! cover ver.` 不拆 version；quoted-title capture 可將 `【Official Live Video】` 併入 title_artist，不做 canonicalization。五筆候選案例皆仍 `Needs more samples`，見 [extraction-observations.md](extraction-observations.md)。
- Real sample tests 依賴 ignored local `test_samples/`；缺 samples 時會 skip。測試覆蓋存在不等於所有 checkout 都會實際執行這些 cases。
- Library Store 僅 Windows fixed local NTFS/trusted private directory；拒絕不支援的 path aliases、reparse/hardlinks，不保證 network/cloud-sync、custom ACL preservation、power-loss safety 或跨文件 atomicity。
- 無 persistent UNKNOWN history／通用 blocked-source recovery UI／filesystem watcher；部分來源失敗需 restart。Manager freshness guard 檢查已確認的 observation history，不能即時偵測尚未觀察到的外部更新。普通 Reload 不自動 discard/rebase draft；
- **未知／待確認：** Qt6Core intermittent native crash 與 editable metadata drift 仍未解決，見 §10；GUI／安全回歸通過不等於 Release stability 或正式封裝已驗證。

## 8. Current Work

Lean Stage 3 移除舊 Shared／Legacy runtime、Binding writer、Adoption 與專用啟動工具。
明確匯入仍只讀取來源。舊使用者 settings／Library／Binding 留供相容與回退。

## 9. Recent Decisions

單一 Catalog 管理範本與命名規則。保留原 schema 與媒體安全演算法，分開保存 Extraction。

## 10. Repository Health

**歷史安裝驗證：** D2-B 對 `4fcedf5` 的 clean export fresh wheel／non-editable install PASS：0.5.0 metadata、18 Core＋23 GUI modules、imports 位於外部 site-packages、`pip check` PASS。D3 對該安裝環境（Qt 6.12.0）完成 Windows plugin smoke；Recovery 的 GUI Exit 0、Controller verification PASS，使用者歷史回報 D3 完成。證據：`D:\Codex\MusicRenamer-D2-Installation-20261031-01/evidence/resume-02/final-report.json` 與 D3 Recovery evidence。**此 wheel 不含後續 UX 1–3，不能稱為目前 HEAD 的安裝驗證，也不是 EXE／Installer 驗收。** D3 的 `manual-acceptance.json` 仍標 NOT_TESTED，與使用者完成回報的紀錄漂移保留，不用磁碟／exit 證據推定全部人工項目 PASS；另一次舊 Attempt 的 Exit Unknown 也未被補寫成成功。

**未知／待確認 — Native Crash：** `Qt6Core.dll 6.11.2.0`、exception `0xc0000005`，分類仍為 **Unresolved Intermittent Native Crash**。歷史 Diagnostic Slice 1 僅一次限定測試，1 passed／Exit 0，未重現且未確認 Production defect；決策 C 為暫停調查，不能視為 Fixed。證據：`D:\Codex\MusicRenamer-NativeDiagnostic-20261101-01/evidence/analysis-report.json`。

**未驗證：** UX Windows 證據限目前 96 DPI／100%；150%／200% DPI、Screen reader／Accessibility 仍為 NOT_TESTED。offscreen 回歸與 Windows GUI 證據分開，不是含媒體的 Full Suite 或 Release stability 保證。

**已確認差異／影響待評估 — Editable Metadata Drift：** source version 仍為 `0.5.0`；原開發 `.venv` 的 `0.2.0.dist-info`／editable `.pth` 尚未修復。歷史 Audit 亦記錄 `src` 的 `0.5.0.egg-info` 及 stale `SOURCES.txt`；UX launcher 已核對 runtime imports 指向目前 checkout，並非使用舊 Runtime。原開發 Qt 為 `6.11.2`。D2 fresh wheel 的 0.5.0 安裝成功沒有修復原環境，也未驗證含 UX 的新 wheel；仍無獨立 Windows distribution。本輪只讀核對 metadata 檔名與既有紀錄，不安裝、升級或更動版本。

## 11. Git / Release State

Renamer 基準為 Stage 2 commit `b99576eae3ea0fc4f779f3adca8cf8c51e303b84`。
Stage 3 仍在工作樹中，未建立新 commit 或 release。

## 12. Open Questions

Native Qt crash、DPI／Accessibility 與 editable metadata drift 仍待獨立驗證或處理。

## 13. Next Likely Step

Stage 3 Independent Review。

## 14. Authoritative References

- [Catalog 與匯入](naming-catalog.md)
- [Session、背景 IO 與取消](naming-session.md)
- [Template Manager 表單與關閉](template-manager.md)
- [Library schema](naming-library.md) 與 [Windows Store](naming-library-store.md)
- [範本與欄位](templates.md)、[Downloader metadata](downloader-metadata-schema.md)
