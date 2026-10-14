# Phase 3 Shared GUI — 隔離開發手動測試

這不是正式 Legacy → Shared 切換或匯入功能。正式 launcher、Core、schemas、GUI
production code 都不修改。測試需 Windows 本機 NTFS，不需管理員權限；不要使用
network/cloud-sync、reparse 或 hardlink 路徑。不修 ACL。

## 啟動與隔離

雙擊根目錄 `啟動 Music Renamer - Shared 測試.bat`。它切換到自身 repository，
優先 `.venv\Scripts\python.exe`，否則系統 `python`，不需 activate。失敗會停留顯示
錯誤，成功則待 GUI 關閉後返回。再次雙擊即重用上次資料，不會覆寫自訂範本或選取。

`dev/shared_gui_smoke.py` 在自己的程序中暫時設定 APPDATA，結束後還原；batch 使用
`setlocal`，不修改 Windows 使用者環境設定。預設根目錄由 script 位置決定，不依賴 cwd：

```text
<repository>/.dev-shared-smoke/
  appdata/Music Naming/naming-settings.json
  appdata/Music Renamer/naming-binding.json
  appdata/Music Renamer/settings.json       # 缺檔時使用正式 defaults，setup 不強制寫入
```

Repository 內 root 只允許 `.dev-shared-smoke/` 本身或子目錄；repository 外可用獨立
隔離資料夾。Admission 先拒絕 `..` traversal 與 linked/reparse paths，再以 resolved
path containment 判斷，非字串前綴；`.dev-shared-smoke-other` 不是合法子目錄。
Invalid root 在 setup／Store IO／GUI launch 前停止，不建立檔案、不更改指定 root。
三個正式 path functions 都讀取程序 APPDATA；Binding 只允許參照這份隔離 Library。
原 APPDATA 的相同、上層、下層路徑與現有 linked/reparse test paths 都拒絕。Library／
Binding 使用正式 models 與 Store Load／Initialize／CAS Save。Local settings 使用正式
Store strict Load，不使用 startup warning fallback。Library/Binding 同時缺少才首次
初始化；只有一個缺少、corrupt、future schema、錯 path／selected ID 均停止，不 repair。
兩個檔案初始化不是 atomic batch；部分失敗需人工檢查，不會自動覆寫。

Library 含兩個正式 built-ins 與一個 `custom.shared-smoke` 括號範本，Binding 明確選取
該 custom ID。無 legacy import，Extraction 預設 disabled。Repository 內核准 root 的
JSON 與 lock sidecars 被 `.gitignore` 排除；repository 外 root 不屬於此 Git working
tree，不宣稱受到這份 `.gitignore` 保護。既有有效 local settings 不 rewrite。

GUI 呼叫原 `music_renamer_gui.app.main()`；dev process 暫時使用原 MainWindow 的 subclass
只增加 `[Shared 測試環境]` 與路徑標題，結束後還原 factory。不是另一套 GUI、writer
或 activation。正式 GUI Rename/Undo 能力仍存在；本測試不要按它們、不要選真實音訊
或下載目錄。Setup 不建立 seed 音檔，也不執行 media operations。

## 手動驗證

1. 確認標題有 `[Shared 測試環境]`、命名狀態為共享就緒；Selector／管理範本可用。
2. 切換 Selector 的 built-in/custom 範本，確認保存、Reload、啟用狀態；修改 working
   text 後切換，確認 Cancel 保留、Discard 明確放棄。Working text 不等於永久範本。
3. 按「管理範本…」，新增自訂範本、填名稱與合法 template，Apply／Save。
4. Save 後 App 自行 Review；不會自動 Adoption。關閉 Manager，再按「採用已核對的
   Library…」。Dirty 時可放棄並採用／暫不採用／取消，後兩項保持 gate 安全關閉。
5. 選取新範本，關閉並重開測試 launcher，確認範本與選取 ID 保留。
6. 不需音訊也能完成以上驗證。不要用正式 launcher 判斷測試設定是否生效。

進階隔離路徑（絕對路徑、無 `..`，不能與原 APPDATA 重疊；repository 內僅限
`.dev-shared-smoke/`，repository 外可使用獨立資料夾）：

```powershell
& ".\啟動 Music Renamer - Shared 測試.bat" --root "D:\Private Tests\Music Naming"
& ".\啟動 Music Renamer - Shared 測試.bat" --setup-only
```

## 安全清除（只由使用者手動執行）

1. 關閉所有使用這份測試 root 的 GUI，確定沒有 pending background operation。
2. 在 Explorer 核對實際完整路徑為 repository 下 `.dev-shared-smoke`，或你明確指定的
   test root；不要刪正式 `%APPDATA%`、repository 或其他資料夾。
3. 將該單一 test root 移至資源回收筒。不要只刪 Binding 而留下 Library。
4. 再次啟動測試 launcher，會明確重新建立全新隔離資料。此文件不執行任何刪除。
