## Current Work

更新日期：2026-11-09（Asia/Taipei）。本文件是交接快照；長期規範見 `AGENTS.md`，不得以本文件取代 Source、Git 或正式契約。

- **已確認事實：** GUI「管理命名設定」UX Slice 1–3 已完成本地提交；HEAD 為 `ae0ca124a91847e5f02881049cb677bb0037c67b`。目前沒有未提交的 GUI UX 實作。本輪僅刷新此文件，保持未提交。證據：`git log -3`、更新前後 `git status --short`。
- **已確認事實：** 正式 GUI 使用 `MainWindow`／`CatalogHost`；Template、Artist Alias、Title Cleanup 共用唯一的 Renamer-owned Catalog。Extraction 保留獨立設定流程，B1 `--folder` 仍僅選取資料夾。證據：`docs/naming-catalog.md`、`src/music_renamer_gui/catalog.py`。
- **目前決策：** IME 原生崩潰調查已階段性收斂，維持 **Unresolved**；沒有確認到可直接修復的最小 Production 程式點，暫不修改 Production，也不繼續增加最小結構 Probe。證據：本次對話的 Manager editor／refresh lifecycle 唯讀調查結論。

## Recent Decisions

- **已確認事實：** 日常只使用「保存變更」；三頁修改及所有 GUI 暫存範本先完整驗證，成功後才更新一次 Session draft、派送一次 SAVE。任一表單無效時零 SAVE；只有正式結果被接受且 Controller 套用後才顯示成功。證據：`catalog.py::_apply_forms`、`template_manager.py::update_template_forms`、`docs/naming-catalog.md`。
- **已確認事實：** Reload／Readback、明確採用、未交付結果接收仍依狀態可達；UNKNOWN＋Missing readback 不會被當成已確認未提交，也不能直接重新初始化。證據：`docs/naming-catalog.md`、`catalog.py`。
- **已確認事實：** 三頁共用最多 50 筆設定編輯 Snapshot History；只還原 GUI／記憶體 draft，不寫 Store、不更新 Controller，不能撤銷已保存 Catalog，也不是媒體 Rename／Undo。證據：`catalog.py::capture_edit_snapshot`、`restore_edit_snapshot`、`docs/naming-catalog.md`。
- **已確認事實：** 新增／複製範本立即出現在列表，配置穩定 ID；每個 ID 保留原始名稱、格式及暫時無效文字。導航不保存、不捨棄；內建範本保護、預設範本替代選取仍保留。證據：`catalog.py`、UX Slice 3 commit、`docs/naming-catalog.md`。
- **已確認事實：** 繼續使用 `NamingLibrary` schema v1、`NamingLibraryStore` 與既有 Session／Runner，不另建持久化 Draft Model。Catalog 明確指定 `%APPDATA%\Music Renamer\naming-settings.json`，與舊 Shared Store 預設路徑分離；舊資料僅明確唯讀匯入。Extraction 仍由原 `ApplicationSettingsStore` schema v3 保存。證據：`docs/naming-catalog.md`。
- **建議／界線：** CAS、UNKNOWN、pending ownership、Close 與媒體安全不因 UX 簡化而變更；細節參閱 `docs/naming-session.md`、`docs/naming-library-store.md` 與 `AGENTS.md`，此處不重複規則。部分 `docs/template-manager.md` 尚有舊表單切換敘述，現行 UX 以 `docs/naming-catalog.md` 及 Source 為準；本輪不改其他文件。

## Repository Health

**歷史紀錄 — Focused regression，非本輪重新執行：**

| 範圍 | 已完成回報 | 證據來源／限制 |
| --- | --- | --- |
| UX Slice 1 | 307 focused PASS；P3 修復後 43 Catalog focused PASS | 前輪 Implementation／Review／Commit 回報；含 UNKNOWN＋Missing 狀態修正。 |
| UX Slice 2 | 325 focused PASS、82 Catalog／MainWindow PASS、Review 18 focused PASS；50 筆上限及 49 次 Undo／Redo 往返 probe PASS | 前輪回報；各組有重疊，不加總為唯一案例數。 |
| UX Slice 3 | Final Review 100 Catalog／MainWindow PASS；多範本保存失敗重試、銷毀後 callback probe PASS | 前輪 Review／Commit 回報；不等於完整原生 GUI／Release 穩定性驗證。 |

**已保存診斷證據 — 本輪只核對產物，未重新分析 Dump 或執行 GUI：**

調查根目錄（Repository 外）：
`D:\Codex\_acceptance\MusicRenamer-Manual-UX3-20261108\IME-Investigation-20261108`

- `OfflineDumpAnalysis/analysis-evidence.json`、`analysis-summary.md` 記錄指定 WER Dump 的 `0xC00000FD / STATUS_STACK_OVERFLOW`，有有效 exception context；完整展開約 14,797 frames、735 個 `QAbstractItemView::inputMethodEvent` frame sites。WinDbg 套件內除錯引擎顯示 Qt editor／focus 與 Windows TSF／文字服務原生重入；尚未定位 initiating defect 或特定 Python callback。
- Qt／PySide private PDB 不足、Dump 非完整 heap；不能僅依最終模組或 bucket 推斷根因，也不能與早期 Access Violation 直接視為同一事件。
- 三組人工 IME 證據如下；本輪核對 `result.json`／`exit.json`，原始事件已由前輪 review 確認，不重新測試：

| `MinimalQtProbe/runs/` 下目錄 | 覆蓋 | IME／退出結果 |
| --- | --- | --- |
| `20261108-161250-B-a2e04ead` | Editor-first：先有 QExpandingLineEdit 焦點 | VERIFIED，非空 preedit＋commit，exit 0。 |
| `20261108-161422-C-a001fe1b` | View-first：首次 preedit 時 table focus、無 editor | VERIFIED，table → editor → commit → focus transfer，exit 0。 |
| `20261108-165735-Cleanup-c0e3be31` | ComboBox＋文字欄，首次 preedit 為 `(0,1)`／View-first | VERIFIED，組字期間 ComboBox 未取焦點，exit 0。 |

以上只證明各次組字路徑完成、未重現崩潰；沒有證明 Qt／IME 問題已修復或排除。

**已確認程式行為與條件式風險：**

- `template_manager.py::refresh` 在 `rules_dirty == False` 時呼叫 `_sync_rules`；`shared_rules_editor.py::set_rules` 清除並重建列，即使輸入內容沒有改變。
- `rules_dirty` 只讀取表格 item 值；editor 存活／未提交 preedit 不一定為 dirty。同步入口沒有直接檢查 active editor 或 composition。
- History shortcut 只依 QLineEdit 焦點避讓原生文字 Undo；View-first preedit 可保留 table 焦點。若快捷鍵實際交付 Manager 且 admission 成立，可能進入 restore／set_rules；IME 是否先消耗快捷鍵或結束組字，未驗證。
- **尚未確認：** 上述路徑與未提交組字的實際重疊、原始崩潰參與關係，以及修正它們能否防止 Stack Overflow。不能列為已確認根因或已完成修復。證據：前輪限定 `catalog.py`、`template_manager.py`、`shared_rules_editor.py` 的 lifecycle review。

**其他保留限制：**

- 原生 Qt crash：**Known Issue / Unresolved**；早期 native AV 與本次 stack overflow 的關係未知。
- NTFS hardlink／junction fixtures：歷史 **ENVIRONMENT-BLOCKED / NOT_VERIFIED**，不改標 PASS。
- 150%／200% DPI、screen reader／Accessibility：**NOT_TESTED**。
- Editable metadata drift：**Unresolved**；Source `0.5.0` 不表示舊 `.venv` metadata 已修復，本輪未重新盤點或修改環境。
- 舊 wheel／安裝證據不含目前 UX HEAD，不能稱為本版 Packaging／Installer／Release 驗收。
- 本輪只做文件及證據一致性檢查；沒有重跑 focused／完整 suite、GUI、IME、媒體 Rename／Undo。

## Git / Release State

- **已確認事實：** Repository：`D:\Codex\批量音檔改名工具`；branch `main`；HEAD `ae0ca124a91847e5f02881049cb677bb0037c67b`；Source version `0.5.0`（`pyproject.toml`）。
- **更新前：** working tree clean、staging 空。**本輪更新後：** 僅 `docs/current-state.md` unstaged modified；staging 空、無 untracked 實作檔案；沒有建立新 commit。
- **最近三個 UX commits（新到舊，`git log -3`）：**

| Slice | Commit | Subject |
| --- | --- | --- |
| 3 | `ae0ca124a91847e5f02881049cb677bb0037c67b` | `feat(gui): improve naming template list editing` |
| 2 | `2f77015926b0a4ec89a48f2dcb05d60fd5a26bac` | `feat(gui): add naming settings undo redo history` |
| 1 | `9604e7a0e02c32ef1ee195e7bed0b47e4be0f5e0` | `refactor(gui): simplify naming settings save workflow` |

- **已確認本地狀態：** 有 `v0.2.0`、`v0.3.0`、`v0.4.0`、`v0.5.0` tags；沒有 tag 指向目前 HEAD。本地未設定 remote，也沒有 remote-tracking refs。證據：`git show-ref --tags`、`git tag --points-at HEAD`、`git remote -v`、`git for-each-ref refs/remotes`。
- **未知／待確認：** 本地資訊不能證明歷史上從未 Push 或對外發布；遠端 refs／GitHub Release 狀態未查詢，不推定已同步或已發布。此次沒有 Git 網路操作，也沒有 Stage／Commit／Push／Tag／Release。
- Downloader 本輪只核對 working tree clean，未修改；其遠端與發布狀態不在本次範圍。

## Next Likely Step

- **建議：** 暫停沒有新證據的 IME 專項調查，不再增加結構 Probe；尚未開始任何 Production 修復。
- **建議：** 可恢復隔離環境中的非 IME GUI 手動驗收，保留原生崩潰風險與必要停止條件；這不是本輪已執行的驗收。
- **條件式下一步：** 若崩潰再次自然發生，先保存退出碼、精確操作時間線及新診斷證據，再決定是否另行授權正式 Manager 的最小時序觀測（refresh、set_rules、History restore 與被動 IME／focus／editor 狀態）。不要直接重複觸發崩潰或先套用推測修復。
- **對外 Release 前：** 必須評估尚未解決的原生 GUI 崩潰風險，並分開處理本 HEAD 的安裝／原生驗收、DPI／Accessibility 與其他未驗證項；目前快照不構成 Release readiness 簽核。
