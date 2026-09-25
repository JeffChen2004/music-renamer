# Music Renamer

Music Renamer v0.3.0 是一套以 metadata 為基礎的音樂檔案重新命名工具。Core 可讀取 Opus 與 M4A 檔案的內嵌 metadata、建立安全的重新命名計畫，並在使用者核准後執行兩階段重新命名。選用的 PySide6 桌面 GUI 提供資料夾掃描、預覽、Rename 與同一 session 內的 Undo。

工具不會修改內嵌 metadata 或音訊內容。與 YouTube Audio Downloader 的 metadata 相容性 contract 記錄於 [`docs/downloader-metadata-schema.md`](docs/downloader-metadata-schema.md)；本專案不會 import 或依賴 Downloader 原始碼。

## Core 功能

- 透過 Mutagen 讀取 `.opus` 與 `.m4a` 的內嵌 metadata，並正規化為統一的 `TrackMetadata` model。
- 依 metadata 與 filename template 產生使用絕對路徑的 `RenamePlan`。
- 清理 Windows 不允許的檔名字元，同時保留原始副檔名。
- 建立來源檔案 identity snapshot，並在執行前驗證來源是否仍為規劃時的檔案。
- 提供不修改 filesystem 的 preflight validation。
- 偵測目的路徑 collision，並分析彼此獨立、chain、swap、cycle 與僅大小寫不同的重新命名 dependency。
- 使用同一資料夾內的兩階段 rename，安全處理 chain、swap、cycle 與 case-only rename。
- 所有檔案移動都採用 no-overwrite 行為，不會覆寫無關的既有檔案。
- 執行失敗時停止後續操作，並記錄 best-effort rollback 結果。
- 支援經 identity 驗證、限同一 process/session 使用的 Undo，以及失敗時的 best-effort compensation。
- 已使用 Downloader 實際產生的 Opus 與 M4A 檔案進行 integration test，包含正規化 metadata、內嵌 JPEG 封面與內容 hash 驗證。

## GUI 功能

- PySide6 桌面 GUI。
- 選擇單一資料夾。
- 非遞迴探索資料夾第一層的 `.opus` 與 `.m4a` 檔案。
- 編輯 filename template；預設為 `{artist} - {title}`。
- 在背景執行檔案探索與 rename planning，避免阻塞 GUI thread。
- 以 preview table 顯示原始檔名、新檔名、artist、title、status 與結構化 Reason。
- 顯示 `Ready`、`Warning`、`Error` 與 `Unchanged` 狀態。
- Rename 前重新執行 read-only preflight，並顯示確認對話框。
- 含 warning 的計畫需要使用者明確確認後才會執行。
- 只透過 Core 的 `RenameExecutor` 執行安全 Rename。
- Rename 或 Undo 完成後自動重新掃描 filesystem 並更新 preview。
- 提供最近一次成功 GUI Rename 的 same-session Undo。
- 對 Rename／Undo 失敗、回復不完整與無法確認的最終檔案位置提供結構化詳細資訊。

## 安裝、測試與執行

建立虛擬環境：

```powershell
py -m venv .venv
```

只安裝 Core；不需要 PySide6：

```powershell
.venv\Scripts\python -m pip install -e .
```

安裝 GUI：

```powershell
.venv\Scripts\python -m pip install -e ".[gui]"
```

安裝完整測試與開發 dependencies，包括 pytest、pytest-qt 與 PySide6：

```powershell
.venv\Scripts\python -m pip install -e ".[test]"
.venv\Scripts\python -m pytest
```

啟動 GUI：

```powershell
.venv\Scripts\python -m music_renamer_gui
```

基本使用流程：

1. 選擇包含音樂檔案的資料夾。
2. 確認或修改 filename template。
3. 按下 **Scan / Refresh Preview**。
4. 檢查每一列的 status 與 Reason。
5. 按下 **Rename**，閱讀確認資訊後決定是否執行。
6. 如有需要，使用 **Undo** 還原同一 session 內最近一次成功的 GUI Rename。

## 目前限制

- Filesystem mutation 目前僅支援 Windows。
- 所有 Rename 與 Undo 都限於相同資料夾、相同 filesystem。
- 僅支援 `.opus` 與 `.m4a`。
- GUI 掃描不會遞迴子資料夾。
- GUI 尚不支援逐列選取；可執行項目會以整批方式處理。
- 不提供 overwrite mode。
- 不支援 symlink 或 Windows reparse point。
- Undo 只存在於目前 process/session，且 GUI 只公開最近一次成功 Rename 的 Undo slot。
- 沒有 persistent Undo history、persistent journal、程式重啟後的 Undo 或 crash recovery。
- 批次 Rename、rollback、Undo 與 Undo compensation 都是 transaction-like 多檔案操作，不是 atomic 或 ACID filesystem transaction。
- Rollback 與 Undo compensation 都是 best-effort，可能無法完整恢復。
- Runtime identity 會在可用時使用 device/file ID，並搭配檔案大小與奈秒精度修改時間；尚未提供 SHA-256 runtime identity mode。
- 外部修改、移動、替換或刪除檔案可能使 Undo 被拒絕；原始來源路徑被無關檔案占用時也會拒絕 Undo。

## 尚未實作

- Metadata 品質評估
- 檔名 fallback parser
- Metadata correction/editor
- YouTube lookup
- AI resolver
- 與 YouTube Audio Downloader 直接整合
- 遞迴音樂庫管理
- Persistent settings
- Persistent Undo history
- Executable installer/package
- 長時間操作的 progress 顯示與 cancellation

## 對外應用程式 API

應用程式與未來的 UI layer 可以 import planning models 與 `RenamePlanner`、呼叫唯讀的 `preflight`、使用 `RenameExecutor` 執行已核准的計畫，並將成功的 `ExecutionResult` 傳給 `UndoExecutor`。Execution 與 Undo 會回傳 immutable、結構化的 result models；呼叫端不需要理解各容器特有的 metadata tags 或 Core 內部檔案移動 helper。

## Dry-run 範例

```python
from pathlib import Path

from music_renamer_core import RenamePlanner

planner = RenamePlanner(template="{artist} - {title}")
plan = planner.plan(
    [Path(r"D:\Music\abc.opus"), Path(r"D:\Music\xyz.m4a")]
)

for item in plan.items:
    print(item.status.value, item.source_path, "->", item.destination_path)
    print("metadata:", item.metadata)
    print("warnings:", item.warnings)
    print("errors:", item.errors)
```

假設 metadata 包含 `artist="YOASOBI"` 與 `title="アイドル"`，第一個預計產生的路徑會是 `D:\Music\YOASOBI - アイドル.opus`。系統會保留 `.opus` 副檔名，而且不會執行任何 filesystem rename。

## 檢視正規化 metadata

開發用 inspector 與 Core 使用相同的 `MutagenMetadataReader`：

```powershell
.venv\Scripts\python -m music_renamer_core.inspect_metadata `
    "test_samples\format-774.opus"
```

它會輸出所有 `TrackMetadata` 欄位，並將不存在的值顯示為 `None`。被 Git 忽略的 `test_samples/` 資料夾也可用於選用的真實檔案 integration tests。

## Identity-aware planning 與 preflight

每一份 plan 都包含絕對來源／目的路徑、UTC 建立時間、穩定的 plan/item ID，以及由 device ID、file ID、檔案大小與奈秒精度修改時間組成的來源 identity snapshot。

在執行 Rename 前使用唯讀 preflight：

```python
from music_renamer_core import preflight

result = preflight(plan)
if not result.is_valid:
    for issue in result.issues:
        print(issue.code, issue.path, issue.message)
```

Preflight 絕不會變更 filesystem。

## 兩階段 Rename

`RenameExecutor` 一定會重新執行正式 preflight，先將每一個可執行的來源檔案移至同一資料夾內、該 transaction 專屬且不重複的暫存路徑，再將暫存檔移至計畫中的目的地：

```python
from music_renamer_core import RenameExecutor, TransactionOutcome

result = RenameExecutor().execute(plan, allow_warnings=False)
if result.outcome is not TransactionOutcome.SUCCEEDED:
    for operation in result.operations:
        print(operation.forward_error, operation.rollback_error)
```

如有 warning，必須明確傳入 `allow_warnings=True` 才會執行。名稱未變的項目屬於 no-op。任何無效的 preflight 都會拒絕整個批次，而且不進行 mutation。

Executor 採用會拒絕既有目的路徑的 no-overwrite rename 行為，絕不覆寫無關檔案。Filesystem state 仍可能被其他 process 同時變更，因此執行錯誤會被記錄並觸發 best-effort rollback。多檔案批次僅具有 transaction-like 行為，不是 atomic、ACID、guaranteed-rollback 或 crash-safe 的 filesystem transaction。

## 同一 session 內的 Undo

只有 outcome 為 `SUCCEEDED` 的 `ExecutionResult` 才符合 Undo 資格。同一個 `UndoExecutor` instance 會記住目前 process 中已成功執行的 Undo；filesystem identity 與路徑驗證也能安全拒絕第二次嘗試：

```python
from music_renamer_core import UndoExecutor, UndoOutcome

undo_executor = UndoExecutor()
undo_result = undo_executor.undo(result)
if undo_result.outcome is not UndoOutcome.SUCCEEDED:
    for issue in undo_result.preflight_issues:
        print(issue.code, issue.path, issue.message)
```

Undo 會先在不進行 mutation 的情況下驗證完整批次。每一個記錄的目的檔案都必須仍是執行完成後捕捉的同一個 regular file；每一個原始來源路徑則必須是空的，或是該 transaction 的有效 dependency。若有外部修改、替換、移除，或原始來源路徑被無關檔案占用，整個 Undo 都會被拒絕。

通過驗證的批次會採用反向兩階段移動：先將目的檔案移至同一資料夾內不重複的 Undo 暫存路徑，再將暫存檔移回原始來源路徑。所有移動都使用與正向執行相同的 no-overwrite primitive。如果 Undo 失敗，系統會以 best-effort 的兩階段 compensation 嘗試恢復至成功重新命名後的狀態，並準確回報是否完整恢復。

## Release 前人工 smoke checklist

### Launch

- [ ] GUI 可以正常開啟。
- [ ] 預設 template 為 `{artist} - {title}`。
- [ ] 尚未建立 preview 時，Rename 與 Undo 按鈕都不可用。

### Preview

- [ ] 選擇資料夾並執行 scan。
- [ ] Preview 的檔名、status 與 Reason 正確。

### Rename

- [ ] 按下 Rename 後會顯示確認對話框。
- [ ] Rename 成功後，filesystem 與 preview 都會重新掃描。

### Undo

- [ ] 成功 Rename 後 Undo 會啟用。
- [ ] Undo 可還原原始檔名，完成後 preview 會再次重新掃描。

### Safety

- [ ] 目的路徑 collision 不會覆寫既有檔案。
- [ ] Rename 後若檔案被外部修改，Undo 會拒絕執行並顯示原因。
