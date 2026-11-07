# Lean Edition：單一命名 Catalog

正式入口使用 `MainWindow`／`CatalogHost`。Catalog 是唯一正式的命名設定來源。
舊 Shared／Legacy 啟動模式與 Binding／Adoption GUI 已移除。舊資料仍可依下列方式明確匯入。

## 持久化與 activation

- 路徑：`%APPDATA%\Music Renamer\naming-settings.json`，不同於舊
  `%APPDATA%\Music Naming\naming-settings.json`。使用既有 `NamingLibrary` schema v1。
- Catalog 的 `default_template_id` 就是啟動及一般範本選擇的持久化選取。
  不另寫 Binding，也不猜測缺失 ID。Template／Alias／Cleanup 來自同一 observation。
- `NamingSession` 以明確 `library_path` 擁有 Library。
  Manager 的三個表單、combined validation、dirty state、Core CRUD、built-in 保護沿用原實作。
- 「保存變更」一次驗證並保存三頁修改。切換頁籤會保留輸入；重新讀取在詳細資訊區，
  核對、採用和接收結果的操作依目前狀態顯示。
- Store LOAD／INITIALIZE／SAVE 使用既有單工 Qt runner，在背景執行。首次 Missing
  不自動建立；使用者明確選擇建立預設值才 no-replace initialize。
- 草稿不套用。只有 accepted current COMMITTED，或沒有 dirty／unresolved 的正式 LOAD
  才一次更新 Controller 的 Catalog snapshot、格式與 normalization；Extraction 不變。
- 工作格式欄位僅當次使用。保存 Catalog 或重新讀取並採用時會恢復該 observation 的預設格式；
  一般範本切換若有臨時文字需明確確認放棄，保存成功後才切換。
- 原 revision/hash CAS、atomic publication、取消與 truthful terminal outcomes 不變。
  stale／UNKNOWN 保留 draft 與 reconciliation 並關閉命名 gate；重新讀取後須明確採用結果。
  readback 不證明原 write COMMITTED，不自動 retry。取消不能覆蓋真實 COMMITTED。
  首次建立結果未知且讀回確認檔案不存在時，沒有可採用的設定。仍可重新檢查或關閉，
  不能直接重新建立。
- 開啟管理器或 Catalog operation 期間，正式 GUI media handlers 不啟動新工作；
  Host 也拒絕 media busy 時修改／保存。既有 all-owner close protocol 保留，
  pending 僅請求取消並等待，dirty／UNKNOWN 仍需明確處理。

## 設定編輯的復原與重做

「管理命名設定」的「復原／重做」共用三頁的編輯順序，僅保留本次對話框內最近
50 個快照。涵蓋原始文字、範本 CRUD 與穩定 ID、Alias／Cleanup 列內容及順序。
同一欄位連續輸入合併為一步；離焦、切頁、切換欄位或保存會結束合併。
切頁與單純選取範本不增加一步。復原後的新編輯會清除重做分支。
新增／複製會立即在列表產生未保存項目並配置穩定 ID，選取該項目並聚焦名稱欄位。
空白新項目顯示「未命名範本（未保存）」；這只是提示，不是實際名稱，也仍算未保存修改。
每個項目的原始名稱與格式留在 GUI 暫存資料，包括空白、重複名稱或無效格式。
切換範本或頁籤不保存、不捨棄文字，也不需要捨棄確認。複製使用目前工作文字，
給予可修改的建議名稱；刪除後選取相鄰項目。內建範本仍不可直接修改或刪除。
刪除預設範本須明確選擇 Session draft 中已有的有效替代項，尚未驗證的新項目不在選單中。

GUI 暫存資料不是另一份持久化 Catalog。「保存變更」先收集所有暫存範本及兩頁規則，
由 Core 一次驗證完整候選；任一項無效時不改動 Session draft、不派送 SAVE，並指出問題範本與欄位。
全部有效後才更新一次 Session draft，並交既有背景 Runner 保存一次。
Session draft 是已驗證但尚未確認保存的記憶體資料；只有正式保存結果被接受且 Controller 套用後，
才表示新 Catalog 已生效。保存失敗時保留文字、ID 及歷史，可修正後再次保存，不重複新增同一 ID。

Ctrl+Z／Ctrl+Y 在對話框內操作設定歷史；文字欄位或表格文字編輯器有焦點時，
快捷鍵交給原生文字編輯器，即使原生復原已用完也不轉成跨頁復原。
按鈕的提示明確區分設定編輯與主視窗媒體 Rename／Undo。

快照只有可編輯資料，不含 Store revision、CAS token、path、owner、pending 或
結果記錄。還原經現有 Host／Session API 更新記憶體 draft，保留當前基準並推進
generation；不派送 Store 操作、不更新 Controller。暫時無效的表單文字也可還原。
Dirty 與關閉提示仍取決於實際表單及 draft，不取決於歷史索引。

pending、未交付結果、核對、匯入、關閉確認與媒體忙碌時停用歷史還原。
保存失敗、stale／UNKNOWN 及讀回保留歷史。明確採用並成功套用，或當前 COMMITTED
已由 Session 接受且 Controller 確認套用後，才重設基準。
若重新讀取改變了 observation，舊歷史保留但禁止跨基準還原，須明確採用後重新開始。
歷史不持久化，也不能解除 UNKNOWN 或撤銷已保存設定。

## 明確匯入與回退

只有新 Catalog 已確認 Missing 且沒有草稿時提供匯入；不覆蓋 existing／invalid Catalog。
一次只讀一種來源，不合併：

1. 舊本機 `settings.json`：重用 `convert_legacy_naming_settings(MUSIC_RENAMER)`，
   驗證 v1/v2/v3，取得 Alias／Cleanup；不匯入 extraction 開關。
2. 舊 Shared Library：使用正式 `NamingLibraryStore.load()` 驗證 Template／Rules／schema。
   不把 Binding 當 Library，不推定 Binding 中可能缺失的 selected ID。

讀取在背景執行；完成後使用者明確選擇新 Catalog 的預設範本並確認，才建立 revision 0 candidate，
交正式 Store 初始化。取消 picker、取消確認、無效來源或讀取期間取消都不初始化。
來源讀到的 snapshot 不宣稱仍是外部檔案的最新版本；匯入不建立長期共享關係。
來源檔案從未被寫入。舊設定、Library、Binding 留在原處；回退程式版本可重新讀取舊來源，
但不會自動反向同步 Catalog 的新修改。沒有跨檔案交易／自動 rollback／crash recovery 保證。

## Extraction、B1 與 GUI

「標題擷取…」維持獨立 Dialog、原 `ApplicationSettingsStore` schema v3 及保存流程；
Catalog 匯入／保存不寫此資源。既有兩條規則、順序、ScanRequest snapshot、preview invalidation 不變。
B1 `--folder` 仍只呼叫公開 `select_folder()`，不 Scan／Rename／Undo／Save。
首次 Catalog setup 需使用者操作，不因 folder handoff 自動初始化。

主畫面保留資料夾、一般範本選擇、工作格式、管理命名設定、獨立擷取、Preview／Rename／Undo。
舊 Shared／Adoption 與本機 Alias／Cleanup 按鈕不再呈現。
ℹ 保留原格式範例與 Optional 說明，提供 hover tooltip 與鍵盤聚焦後 Space 啟動。

## 驗證與未完成項

`tests/test_gui_catalog.py` 驗證正式 lean shell、背景 Store、保存／重啟、CRUD、失敗／stale／UNKNOWN、
snapshot isolation、匯入取消／拒絕、close cancellation、Extraction 隔離與 Help。
`tests/startup_folder_probe.py` 的 fake read observation 改為 Catalog，保留原生 B1 argv／folder／no-op 驗收。
Session／Runner／Manager 仍有 CAS、UNKNOWN、pending close、late delivery 與多 owner checkpoint 回歸。
沒有啟動速度／封裝大小量測或改善宣稱。
Native crash、DPI／Accessibility、editable metadata drift 與 Packaging 不在此 Slice 解決範圍。
