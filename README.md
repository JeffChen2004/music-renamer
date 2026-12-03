# Music Renamer

[![Windows tests](https://github.com/JeffChen2004/music-renamer/actions/workflows/tests-windows.yml/badge.svg?branch=main)](https://github.com/JeffChen2004/music-renamer/actions/workflows/tests-windows.yml)

Music Renamer is a Windows desktop application that turns inconsistent Opus and M4A filenames into names built from audio metadata and customizable templates. Scan a folder, preview the proposed changes, and confirm the batch when it looks right.

- **Workflow:** Scan one folder, review the old and proposed names and any blockers, then explicitly confirm Rename. The main window can undo its most recent successful batch within the same session and folder.
- **Naming settings:** Save reusable templates, exact-match artist aliases, and ordered title cleanup rules. Settings Undo/Redo changes edits in the naming manager. Media Undo in the main window reverses an eligible batch of file renames.
- **Backup and restore:** Export saved naming templates, artist aliases, and title cleanup rules as JSON. During initial setup, one import option accepts these backups (Library v1) and legacy Music Renamer settings v1–v3. Review the preview and choose a destination default template before confirming. Use a fixed local NTFS disk for import and export. Draft edits and other application settings are outside the backup scope. See the [backup and import instructions](docs/naming-catalog.md#命名設定備份與還原).
- **Technology:** Python separates planning and filesystem operations from the PySide6/Qt desktop interface. Mutagen reads embedded metadata without changing audio or tags.

[Run from source](#安裝測試與執行) · [Technical details](#架構與責任邊界) · [License](#license)

## Screenshots

Captured from the Windows Qt GUI using an isolated catalog and synthetic audio. The screenshots show the Traditional Chinese interface before backup and import preview were added.

**Scan and preview.** Review original and proposed names side by side. In this demo an artist alias and a title cleanup rule are applied to the proposed filenames.

![Music Renamer showing two original and proposed filenames in a ready preview](docs/screenshots/preview.png)

**Naming templates.** The manager lists built-in and custom templates and shows the selected filename format.

![Naming manager with built-in templates and two custom demo templates](docs/screenshots/naming-templates.png)

**Rule editing.** The Title Cleanup tab shows an ordered prefix-removal rule. Artist Aliases are edited in the adjacent tab.

![Title Cleanup tab showing a synthetic prefix-removal rule](docs/screenshots/title-cleanup.png)

## File safety

- **Read-only preview:** Scan and planning do not move files. Preflight checks the batch for collisions and invalid inputs before the first move.
- **File identity validation and no-overwrite:** Rename checks that sources still match the planned files. File moves refuse to overwrite an unrelated existing entry. Temporary names allow swaps, chains, and case-only renames within a folder.
- **Bounded recovery:** Media Undo validates the whole recorded batch before moving files. Undo is session-scoped, and rollback or compensation can fail. No persistent Undo or crash recovery is provided.

The repository includes tests for planning, collision handling, filesystem execution, and session Undo. This portfolio capture verified source GUI preview on two synthetic files and observed unchanged media hashes. The [packaging evidence and its limits](packaging/windows/README.md) are tracked separately.

## Windows CI

GitHub Actions runs pytest with Python 3.12 on Windows runners. Core and Store tests run in one job, and Qt tests run offscreen in a separate job. Each job uses isolated app-data and temporary directories for test settings and files.

The [first hosted run](https://github.com/JeffChen2004/music-renamer/actions/runs/45982352260) passed 1,052 Core and Store tests and 611 Qt Offscreen tests (1,663 total).

Native Windows IME testing and Clean Windows binary acceptance remain outside CI coverage.

## License

Music Renamer's own code is licensed under **GNU General Public License version 3 only** (`GPL-3.0-only`). See [LICENSE](LICENSE). Third-party components retain their original licenses, copyright notices, and applicable exceptions. See [Third-party Notices](THIRD-PARTY-NOTICES.md).

## Publication status

The source is public on GitHub. Windows binary distribution is **not approved**. The current one-folder package is an internal proof of concept. Clean Windows and external VC++ Runtime acceptance, and full Rename/Undo validation on the new R1 bundle, remain **NOT_VERIFIED**. Full binary notices and Corresponding Source delivery remain **Pending**. See the [packaging status](packaging/windows/README.md) and [source distribution plan](docs/source-distribution.md).

**Known issue:** Qt/Windows IME Stack Overflow remains **Unresolved**. A native stack overflow has terminated the GUI during Windows input-method use.

## Technical reference (Traditional Chinese)

工具不會修改內嵌 metadata 或音訊內容。與 YouTube Audio Downloader 的 metadata 相容性 contract 記錄於 [schema 說明](docs/downloader-metadata-schema.md)；本專案不會 import 或依賴 Downloader 原始碼。

## v0.5.0 更新摘要

- 新增 optional template segments、`DerivedTemplateFields` 與 `version`、`performer`、`media_type`、`title_artist` placeholders；optional segments 也可引用 derived fields。
- 新增兩條 deterministic title extraction 規則、GUI 啟用／停用設定與 provenance preview；目前 built-in rules 只提供 `title` 和 `title_artist`，不會自動擷取其他 derived fields。
- Planner 正式透過 `TemplateContextResolver` 取得 final metadata、derived values 與 provenance；應用程式設定使用 schema v3。
- 保留既有 Rename／Undo 安全邊界與 v1/v2 settings backward-load；extraction 預設停用，升級不會自動改變既有命名結果。

## Core 功能

- 透過 Mutagen 讀取 `.opus` 與 `.m4a` 的內嵌 metadata，並正規化為統一的 `TrackMetadata` model。
- 以 `MetadataNormalizationPipeline` 保留 raw metadata，並另外產生供規劃使用的 effective metadata 與 transformation trace。
- 支援明確、完全相符的 Artist Alias 規則，將 raw artist 對應至使用者指定的 canonical artist；不會進行模糊比對或自動移除 `- Topic`。
- 支援依宣告順序執行、完全相符的 Title Cleanup `Remove Prefix` 與 `Remove Suffix` 規則；未命中時維持原值，清理成空標題時則安全地將該項目標記為錯誤。
- 提供 Core-backed filename template validation，包含 required placeholder 與 optional segment；完整語法與欄位見 [`docs/templates.md`](docs/templates.md)。
- 透過 `TemplateContextResolution` 保留 final effective metadata 與 derived provenance；可選用兩條 conservative extraction rules，且不改寫 raw metadata。
- 依 effective metadata 與 filename template 產生使用絕對路徑的 `RenamePlan`，並保留原始音訊副檔名。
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
- 使用檔名格式編輯器輸入 template；預設為 `{artist} - {title}`，可點擊欄位按鈕插入 placeholder，並即時顯示 Core validation 結果。完整 template 行為見 [`docs/templates.md`](docs/templates.md)。
- 支援 Unicode 裝飾，例如 `【{artist}】 {title}`；副檔名由 Core 自動保留，不需也不應寫入 template。
- 「管理命名設定…」統一編輯與保存自訂範本、藝人別名、標題清理；範本選擇保存為下次啟動的預設值，內建範本只能複製。
- 工作格式可暫時編輯，不因鍵入就保存；格式範例與 Optional 說明可透過 ℹ 滑鼠提示或鍵盤啟動查看。
- 在背景執行檔案探索與 rename planning，避免阻塞 GUI thread。
- 以 preview table 顯示原始檔名、新檔名、effective artist、effective title、status 與結構化 Reason；Title tooltip 可呈現 Planner 提供的 raw → Cleanup → Extraction → final title，以及 ordered derived traces（欄位、值、rule ID、kind、來源值）。GUI 不重新擷取；「標題擷取…」可獨立啟用兩條既有 Core 規則。
- 顯示「就緒」、「警告」、「錯誤」與「不變」狀態。
- Rename 前重新執行 read-only preflight，並顯示確認對話框。
- 含 warning 的計畫需要使用者明確確認後才會執行。
- 只透過 Core 的 `RenameExecutor` 執行安全 Rename。
- Rename 或 Undo 完成後自動重新掃描 filesystem 並更新 preview。
- 提供最近一次成功 GUI Rename 的 same-session Undo。
- 對 Rename／Undo 失敗、回復不完整與無法確認的最終檔案位置提供結構化詳細資訊。

## 安裝、測試與執行

以下是在 Windows 上從原始碼執行的方式。請先安裝 Python 3.11 或更新版本，並在專案根目錄開啟 PowerShell。使用 `py` 建立環境須有 Windows Python Launcher；若只有 Python 在 PATH 上，可改用 `python -m venv .venv`。Frozen Bundle 的固定建置依賴另見 [Windows Packaging 指引](packaging/windows/README.md)。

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

安裝測試依賴，包括 pytest、pytest-qt 與 PySide6，並執行測試：

```powershell
.venv\Scripts\python -m pip install -e ".[test]"
.venv\Scripts\python -m pytest
```

需要本機真實音訊樣本的選用測試，在沒有對應樣本時會跳過。一般開發與測試不需取得這些音訊。

啟動 GUI：

```powershell
.venv\Scripts\python -m music_renamer_gui
```

也可以從檔案總管雙擊 repository 根目錄的 `啟動 Music Renamer.bat`。Launcher 會先切換至專案目錄，優先使用 `.venv\Scripts\python.exe`，不存在時才使用系統 `python`；啟動失敗時會保留視窗並顯示 exit code。

一般雙擊 `.bat` 維持無參數啟動；Batch 不接受參數。需要帶入資料夾時，請在
Windows PowerShell 5.1 或更新版本中直接呼叫 `.ps1`（不是 Batch bridge）：

```powershell
& '.\啟動 Music Renamer.ps1' -Folder 'D:\音樂下載\待整理 歌曲\'
```

`.ps1` 沒有 `-Folder` 時也只正常開啟 GUI。兩個入口沿用 checkout 的 `.venv`
Python，沒有該 interpreter 時才尋找 PATH 上的 `python`；不使用 Downloader 的
Core-only runtime。若 Execution Policy 阻擋直接執行，請依組織政策處理；允許時可在
目前 PowerShell session 使用 `Set-ExecutionPolicy -Scope Process Bypass`，不永久修改
系統政策。Group Policy 仍可能禁止執行。

路徑須為已存在的絕對資料夾；無效參數明確失敗，不建立資料夾或回退。此參數只選取
資料夾，不保存設定、不自動掃描或改名；仍由使用者按「掃描／重新整理預覽」並確認。
Python module 仍使用 `--folder`，但呼叫端必須正確編碼 Windows argv；不要以 cmd
轉呼叫 `powershell.exe -File ... -Folder ...` 假設可保留所有路徑。未來 Downloader
呼叫契約尚未實作，不能直接把路徑拼成 Batch／Shell 命令。

基本使用流程：

1. 選擇包含音樂檔案的資料夾。
2. 首次先在「管理命名設定…」建立或匯入 Catalog；之後選擇範本或臨時修改工作格式。藝人別名／標題清理由管理器保存，「標題擷取…」仍獨立設定（擷取預設停用）。
3. 按下 **掃描 / 重新整理預覽**。
4. 檢查每一列的狀態與原因；hover 藝人／標題欄查看 Alias、Cleanup 與 Extraction provenance。
5. 按下 **重新命名**，閱讀確認資訊後決定是否執行。
6. 如有需要，使用 **復原** 還原同一 session 內最近一次成功的 GUI Rename。

## v0.4 實際工作流程

假設檔案的 raw embedded metadata 是：

```text
artist = GIRLS BAND CRY Channel
title = 【Official Music Video】トゲナシトゲアリ「偽りの理」 - アニメ「ガールズバンドクライ」
```

設定 Artist Alias：

```text
GIRLS BAND CRY Channel → TOGENASHI TOGEARI
```

再依序設定 Title Cleanup：

```text
Remove Prefix: 【Official Music Video】
Remove Suffix:  - アニメ「ガールズバンドクライ」
```

使用檔名格式：

```text
【{artist}】 {title}
```

Opus preview 會是：

```text
【TOGENASHI TOGEARI】 トゲナシトゲアリ「偽りの理」.opus
```

Artist Alias 與 Title Cleanup 都是使用者明確建立的規則，只影響 planning 使用的 effective metadata；檔案內的 embedded artist/title 不會被改寫。預設不從引號中抽取標題；使用者在「標題擷取…」明確啟用 `Artist「Title」` 後，上例可產生 `【TOGENASHI TOGEARI】 偽りの理.opus`，但不會猜測藝人或改寫 embedded metadata。

明確啟用 `Title ⧸ Artist` 後，`名無声 ⧸ MyGO!!!!!` 可擷取成 `title = 名無声`、`title_artist = MyGO!!!!!`。若 embedded artist 是 `MyGO!!!!!`，同一 template 產生 `【MyGO!!!!!】 名無声.opus`。`title_artist` 只是標題中的藝人文字，不會覆寫 canonical artist。

## 應用程式設定

Lean Edition 的唯一有效命名來源為 Renamer-owned Catalog：

```text
%APPDATA%\Music Renamer\naming-settings.json
```

Catalog 重用 `NamingLibrary` schema v1、原子發佈與 revision/hash CAS。首次缺少檔案時，
請開啟「管理命名設定…」明確建立預設設定，或選擇匯入一種舊來源。未完成前不能掃描或改名。
範本、Alias、Cleanup 全部來自同一份已確認保存／載入的 Catalog；草稿及臨時工作格式不會自動保存。
保存失敗不套用草稿；stale／UNKNOWN 必須重新讀取並明確採用結果，不能盲目重送。
舊本機設定／Shared Library／Binding 均不自動遷移、合併、刪除或覆寫。
Shared 匯入只接受正式 Library 文件，且須明確選擇新 Catalog 的預設範本，不猜測舊 Binding 的選取。
詳見 [Catalog 契約與回退說明](docs/naming-catalog.md)。

標題擷取仍獨立保存在原應用程式設定：

```text
%APPDATA%\Music Renamer\settings.json
```

原 schema v3 與保存流程不變：舊 Alias／Cleanup 欄位保留，但不再作為有效命名來源；
「標題擷取…」仍只保存兩個既有 extraction 開關：

```json
"extraction_rules": {
  "artist_quoted_title": false,
  "title_slash_artist": false
}
```

新安裝及舊 schema v1/v2 載入時，兩條規則皆預設停用；載入不會重寫檔案，只有使用者儲存時才寫成 v3。v3 必須包含兩個已知 bool 開關，未知欄位、錯誤型別及未支援的未來版本會整份拒絕，不會靜默丟棄資料或覆寫檔案。啟動載入失敗時，GUI 顯示警告並停用擷取設定編輯；Catalog 不受舊 Alias／Cleanup 的有效值控制。

「標題擷取…」僅提供 `Artist「Title」` 與 `Title ⧸ Artist` 的獨立 checkbox；只在格式完全符合時套用。儲存完整設定成功後才更新 active config；設定有變時 revision 增加並清除預覽，需重新 Scan 才能 Rename，但 same-session Undo slot 保留。取消／儲存失敗不改 active config、revision 或預覽；儲存相同設定不增加 revision。

Scan 將開關保存於 immutable request snapshot，worker 不讀 GUI mutable state 或設定檔。兩條皆停用時使用 identity resolver；啟用時依固定順序建立 `JapaneseQuotedTitleRule("builtin.artist_quoted_title")`、`TitleSlashArtistRule("builtin.title_slash_artist")` 並交給 Core resolver。規則沒有 priority、stop-on-match、自訂 ID 或 reorder 功能，衝突仍由 Core 拒絕。

## 目前限制

- **Qt／Windows IME Stack Overflow（Unresolved）**：Windows 輸入法操作時曾發生原生堆疊溢位並使 GUI 結束，尚未確認修復。
- Filesystem mutation 目前僅支援 Windows。
- 所有 Rename 與 Undo 都限於相同資料夾、相同 filesystem。
- 僅支援 `.opus` 與 `.m4a`。
- GUI 掃描不會遞迴子資料夾。
- GUI 不支援只執行選取列的 Rename；可執行項目會以整批方式處理，table selection 僅供文字複製等 UI 操作。
- 不提供 overwrite mode。
- 不支援 symlink 或 Windows reparse point。
- Undo 只存在於目前 process/session，且 GUI 只公開最近一次成功 Rename 的 Undo slot。
- 沒有 persistent Undo history、persistent journal、程式重啟後的 Undo 或 crash recovery。
- 批次 Rename、rollback、Undo 與 Undo compensation 都是 transaction-like 多檔案操作，不是 atomic 或 ACID filesystem transaction。
- Rollback 與 Undo compensation 都是 best-effort，可能無法完整恢復。
- Runtime identity 會在可用時使用 device/file ID，並搭配檔案大小與奈秒精度修改時間；尚未提供 SHA-256 runtime identity mode。
- 外部修改、移動、替換或刪除檔案可能使 Undo 被拒絕；原始來源路徑被無關檔案占用時也會拒絕 Undo。
- Template 的 required placeholder 缺值時，該項目會成為錯誤；optional segment 內任一欄位缺值時則省略整段。Template 不會以空字串或其他欄位自動 fallback；完整規則見 [`docs/templates.md`](docs/templates.md)。
- Template engine 支援已註冊的 derived fields。`RenamePlanner(context_resolver=...)` 可選用 Core resolver 產生 final effective metadata 與 derived values；未提供 resolver 時預設為 identity，GUI 只有使用者明確啟用 extraction 規則後才提供 rule-based resolver。
- Core extraction API 提供 `JapaneseQuotedTitleRule(rule_id)`（單組 `Artist「Title」`）與 `TitleSlashArtistRule(rule_id)`（精確 `Title ⧸ Artist`，separator 左右各一個 ASCII space）。它們只向 `RuleBasedTemplateContextResolver` 提出 title 與 `title_artist`，保留 capture 原文與 provenance、不修改 metadata.artist；GUI 可明確啟用，不支援其他 separator、Cover/version 或任意 regex。
- Extraction 僅有上述兩種 conservative built-in patterns，預設停用；沒有 fuzzy matching、`Artist - Title`、`(Cover)`／version、`Official Music Video`／media type、`covered by X` 擷取或自訂使用者規則。這些文字可經明確設定的 Title Cleanup 處理，但不是 extraction pattern。
- 相同的 multi-source title-only proposals 可合併，但目前 `MetadataTransformation` 無法完整保存所有 source rule IDs；這是 provenance 的已知限制，不代表有 rule priority。
- Artist Alias 僅使用使用者建立的明確、完全相符規則；不提供模糊藝人比對，也不會自動清理 `- Topic`。
- Title Cleanup 僅支援完全相符的 prefix/suffix，並依宣告順序執行；不支援 regex、條件規則或 quoted-title extraction。
- Normalization 只影響重新命名規劃；不會改寫 embedded metadata。

## 未來 Roadmap

- 更豐富但仍可預測的標題 parsing／extraction。
- Metadata 品質評估與 filename fallback parser。
- 選用的 YouTube lookup 與 AI resolution。
- 與 YouTube Audio Downloader 共用核心邏輯或直接整合。
- Persistent transaction journal、跨程式重啟 Undo 與 crash recovery。
- 視需求擴充更多音訊格式、遞迴音樂庫管理、逐列選取、installer，以及長時間操作的 progress／cancellation。

上述 roadmap 能力尚未整合至目前 GUI；預設 Planner／GUI 不啟用 title extraction，亦不提供 YouTube lookup、AI 或 Downloader integration。

## 架構與責任邊界

Core 的正式 planning 流程為：

```text
Metadata Reader
→ raw TrackMetadata
→ MetadataNormalizationPipeline
   ├ ArtistAliasNormalizer
   └ TitleCleanupNormalizer
→ MetadataResolution / effective metadata
→ TemplateContextResolver（預設 IdentityTemplateContextResolver）
→ TemplateContextResolution / final metadata、derived values、traces
→ FilenameTemplate.render_context(context)
→ Windows filename sanitization
→ extension preservation / collision、dependency analysis / RenamePlan
→ preflight
→ RenameExecutor
```

GUI 的 planning 流程為：

```text
ApplicationSettings
→ Controller 的 immutable planning inputs
→ ScanRequest snapshot
→ background Worker
→ Core RenamePlanner
→ Preview
```

GUI 只負責收集設定、呈現 Core 結果與要求執行。正式的 metadata normalization、檔名 render、sanitization、collision 判定與音訊 filesystem rename 都由 Core 處理。

`RenamePlanItem.context_resolution` 保存成功 resolution 的 provenance（包括後續 rendering／collision 失敗的項目）；`metadata` 保留 raw reader object，`resolution`、`effective_metadata` 與 `transformations` 指向 final resolution。早期 metadata／normalization／resolver 失敗時不建立 fake context。此欄位只服務 preview／diagnostics，Executor／Undo 不使用 resolver 或重新計算檔名。Extraction structured errors 映射為單項 planning error，不中止其他項目的 planning；完整 plan 仍依既有安全檢查判定。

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
- [ ] 尚未建立 preview 時，「重新命名」與「復原」按鈕都不可用。

### Preview

- [ ] 選擇資料夾並執行 scan。
- [ ] Preview 的檔名、狀態與原因正確。

### Rename

- [ ] 按下「重新命名」後會顯示確認對話框。
- [ ] 重新命名成功後，filesystem 與 preview 都會重新掃描。

### Undo

- [ ] 成功重新命名後，「復原」會啟用。
- [ ] 復原可還原原始檔名，完成後 preview 會再次重新掃描。

### Safety

- [ ] 目的路徑 collision 不會覆寫既有檔案。
- [ ] 重新命名後若檔案被外部修改，復原會拒絕執行並顯示原因。
