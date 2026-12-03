## Current Work

更新日期：2026-12-03（Asia/Taipei）。此交接快照以 Git、Source、正式契約與驗收證據為準。長期工作規則見 [AGENTS.md](../AGENTS.md)。

- **已確認事實：** 命名設定備份與還原 Slice 1–3 已提交。目前工作為文件收尾與工作流程改善，尚未選定下一項產品功能。證據：`git log -3`。
- **已確認功能：** Slice 1（`9a1d7a9`）將已保存的範本、預設範本選取、Alias 與有序 Cleanup 匯出為 Library v1 JSON。Slice 2（`8fa2c50`）統一首次匯入入口，辨識 Library v1／匯出檔及 Music Renamer 舊設定 v1–v3。Slice 3（`f530b0a`）整合匯入預覽、明確選擇目的預設範本及確認，長來源名稱與完整 ID 可捲動，並補上不支援來源位置的 NTFS 指引。證據：[操作與契約](naming-catalog.md)、`git log -3`。

## Recent Decisions

- **已確認事實：** 備份限已保存的命名資料。草稿、標題擷取與其他應用程式設定保留於各自流程。匯入來源與匯出目的地均須位於固定本機 NTFS 磁碟。證據：`naming_export.py`、`naming_import.py`、[操作說明](naming-catalog.md#命名設定備份與還原)。
- **已確認事實：** 匯入限尚未初始化的 Catalog，預覽及初始化共用同一份已驗證快照。預設為取消，確認前須明確選擇目的範本。目的 revision 從 `0` 開始，保留既有 no-replace、CAS、UNKNOWN 與視窗生命週期契約。證據：`src/music_renamer_gui/catalog.py`、[Store 契約](naming-library-store.md)。

## Repository Health

| 歷史驗收 | 結果與證據 |
| --- | --- |
| Windows CI · Slice 3 `f530b0a` | **1,755 passed**，Core／Store 1,052，Qt Offscreen 703。[Run #47053142657](https://github.com/JeffChen2004/music-renamer/actions/runs/47053142657) |
| Slice 1 原生 GUI | **USER_REPORTED_MANUAL_PASS**，隔離環境以原生 Save File Dialog 匯出，驗收記錄另有來源、備份及目的 Catalog 核對。證據：Repository 外 `Native-Export-Acceptance-Closeout.md`。 |
| Slice 2 自主原生 GUI | **AUTOMATED_NATIVE_GUI_PASS**，驗收首次初始化、預設建立、Library／Export JSON 與 Legacy v3 匯入、取消及無效 JSON。證據：Repository 外 Slice 2 `Native-Import-Acceptance-Results.md`。 |
| Slice 3 自主原生 GUI | **AUTOMATED_NATIVE_GUI_PASS**，A–D 涵蓋 Library／Legacy v3 預覽與匯入、四種取消路徑、1,918 字元來源名稱與 256 個範本。證據：Repository 外 Slice 3 `Native-Import-Acceptance-Results.md`。 |

- **未解決：** Qt Access Violation：**UNRESOLVED**。Qt／Windows IME Stack Overflow：**UNRESOLVED**。兩者關聯：**UNKNOWN**。證據：Slice 2 Risk-Based Independent Review 與 Slice 3 原生驗收紀錄。
- **未驗證：** Slice 3「不支援來源位置」提示的原生案例 **NOT_VERIFIED**，既有 Qt Offscreen 定向回歸覆蓋兩種錯誤碼。證據：Slice 3 Focused Re-review、`test_import_unsupported_locations_show_ntfs_hint`。
- **本輪：** 檢查文件一致性、連結、UTF-8、EOF、whitespace 與 `git diff --check`。上表是歷史驗收證據，本輪未重跑 pytest 或 GUI。

## Git / Release State

- **已確認事實：** `main`、HEAD 與本地 `origin/main` 均為 `f530b0a145b2a8c495850196fffcb8ad31b9a078`。目前僅 `AGENTS.md`、`README.md`、`docs/current-state.md` 與 `docs/naming-catalog.md` 有未暫存修改，staging 空，無 untracked 檔案。證據：`git rev-parse HEAD origin/main`、`git status --short`。
- **已確認本地版本：** `pyproject.toml` 為 `0.5.0`。本地 tags 為 `v0.2.0`、`v0.3.0`、`v0.4.0`、`v0.5.0`，均未指向目前 HEAD。證據：`git tag --list`、`git tag --points-at HEAD`。
- **發布狀態：** GitHub 為 source-only。Windows Binary Public Release：**NOT APPROVED**。Clean Windows、外部 VC++ Runtime 與新 R1 Bundle 的完整 Rename／Undo 仍未驗證，第三方 Binary Notices／Corresponding Source 仍待完成。證據：[README](../README.md#publication-status)、[Windows Packaging](../packaging/windows/README.md)、[Source Distribution](source-distribution.md)。

## Next Likely Step

- **建議：** 重新評估下一個產品開發目標。目前尚未選定新功能，也未開始實作。
- **可選待辦：** README 截圖可在日後補上匯出按鈕與匯入預覽。既有圖仍可用於展示範本與規則編輯。
