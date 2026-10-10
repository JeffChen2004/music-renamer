# Shared Naming Library Store — Windows / local NTFS

此文件是 Phase 2 Slice 1 persistence contract，不是 GUI、Downloader 或 migration
啟用。Pure models / schema v1 仍以 [naming-library.md](naming-library.md) 為準。

## Public API / explicit activation

`NamingLibraryStore(path=None)` 不做 IO。Explicit override 必須是本機 drive 的
absolute path；default 為 `%APPDATA%\Music Naming\naming-settings.json`。APPDATA
缺失或 relative 時報 `path_unavailable`，不使用 cwd/repository fallback。
import 不載入 Win32 DLL、不建立目錄、sidecar 或設定；操作時才載入 stdlib ctypes。

- `load() -> LoadedNamingLibrary | MissingNamingLibrary`：完全 read-only，不取得
  sidecar 鎖、不建立任何檔案/目錄。真正 absent 才回 Missing；corrupt/future/IO
  failure 不回空 library。一次 read handle 讀入原 bytes，再 hash/decode/parse。
- `initialize(candidate, *, timeout=5.0, cancel=None)`：唯一可建立 parents 的操作。
  Candidate revision 必須為 0，鎖內確認 absent；Windows no-replace publication。
  Existing file（即使 corrupt）拒絕，不進行 legacy import 或自動初始化。
- `save(candidate, expected_token, *, timeout=5.0, cancel=None)`：鎖內讀 current、
  比 token、驗證 candidate、增加 revision、寫 temp、publish、回讀驗證。
  Missing 時報錯，不重新初始化。不做 stale draft merge。

`LibraryToken(path, revision, sha256)`、`LoadedNamingLibrary(library, token)` 與
`MissingNamingLibrary(path)` 是 frozen/slots models；拒絕非法型別或不一致 revision。
Token path 是經 Windows handle 驗證、保留 native Unicode spelling 的 canonical absolute path；SHA-256
對原始 bytes 計算，包含格式/whitespace，不是 reserialized model 的 hash。
這不是媒體 runtime SHA-256 identity，也不是 authentication token。

## Paths / filesystem boundary

僅 Windows fixed local NTFS。操作先以 volume API 核對，再以 directory handles
固定既有 ancestors（不 share delete），核對 `GetFinalPathNameByHandleW` 與
`GetFileInformationByHandle`；目錄另檢查 `FILE_CASE_SENSITIVE_INFO`。

拒絕 UNC/device/ADS、relative、reserved/trailing-dot-space names、reparse
entries、non-regular targets、hardlinks、case-sensitive directories、8.3/SUBST
等實際 path alias。不以純 string resolve 假裝驗證 physical identity。不能驗證
的 Windows API/path 狀態 fail closed；不提供 POSIX 或簡化鎖 fallback。
不同大小寫的正常 NTFS path 共用 canonical token / sidecar。

必須使用 trusted private directory。不同帳號 APPDATA 不視為同一份設定。
不修改使用者 ACL；temp 繼承 parent ACL，不保證保留 custom target file ACL。
Network share、cloud-sync concurrency、hostile directory mutation 不在保證內。

## Lock / conditional save

固定 `<filename>.lock` sidecar，`CreateFileW(OPEN_ALWAYS)`，同步、non-inheritable
handle，READ/WRITE sharing、不 share DELETE。以 `LockFileEx` 鎖定 byte 0 長度 1，
EXCLUSIVE + FAIL_IMMEDIATELY；只有 ERROR_LOCK_VIOLATION 才 bounded wait。
monotonic deadline，timeout 有限且非負（0 表示立即嘗試）；等待時查 cancel。
首次立即嘗試不受 deadline 檢查阻擋；後續 retry 必須先確認 deadline 尚未到期。
`cancel` 為無參數 callable，回 true 請求取消；不得有媒體操作或其他副作用。

正常結束 Unlock + CloseHandle；exception 仍 CloseHandle；程序終止由 OS 釋鎖。
sidecar 正常流程不刪除、不替換，不使用 PID、mtime 或存在性作 stale-lock 判斷。
Waiters 也持有防刪 handle；同名 file object 不得分裂成不同鎖。沒有 fairness 或
recursive-lock 保證。外部刪除 idle sidecar 不代表設定被重設。

鎖涵蓋 current read、完整 token 比對、candidate validation、temp 與 publication、
verification。Candidate 必須保持 loaded revision；Store 產生 next revision，
每個成功 save（即使內容相同）增加 1，上限 `2**63 - 1`；到上限拒絕。
Models/parser/serializer 都重用 Phase 1，未另寫 Template/Alias/Cleanup validation。

Writer 在同目錄 exclusive-create `.naming-library-*.tmp`，寫 UTF-8、flush、fsync，
關閉後再次檢查 cancel。Init 使用 Windows `os.rename`（目標存在即失敗）；Save
使用 `os.replace`。不先刪除正式檔、不 truncate、不 cross-filesystem fallback。
Load read handle 允許 READ/DELETE sharing，不允許 in-place WRITE；可能讀到完整
舊版或新版，sharing conflict 如實回報 busy。Save 回讀確認 published byte hash。

CAS 僅保護合作 writers（未來兩個 GUI 均呼叫同一 Core Store API）。Hash 可偵測
重新讀取時存在的 external bytes change，即使 revision 不變；不阻止忽略 sidecar
的 editor 在最後檢查後覆寫，也不偵測改動後恢復完全相同 bytes 的歷史。

## Errors / cancellation / recovery

`NamingLibraryStoreError` 提供 `code`、`operation`、`path`、`cause`。
Domain cause 保留正式 `NamingLibraryError` / issues，不 silent fallback。
共用 serialization / UTF-8 encoding 邊界的 `UnicodeError` 回報 `invalid_document`、
operation `validate`，保留原始 cause；不替換或忽略不可編碼字元，也不 publish。

| Code | Meaning |
| --- | --- |
| `missing` | Save target 已不存在；Load 本身回 Missing result |
| `already_exists` | Init 不得覆蓋 existing entry |
| `invalid_document` / `unsupported_schema` | parser/candidate admission failure |
| `stale_save` | token path/revision/raw hash 不一致 |
| `lock_timeout` | bounded exclusive lock 無法取得 |
| `cancelled_before_commit` | 尚未 publish 時接受取消 |
| `permission_denied` / `busy` / `io_error` | 真實 OS failure |
| `revision_overflow` | revision 已達上限 |
| `commit_outcome_unknown` | publication 後不能確認 bytes，或錯誤後無法確認原狀 |
| `unsupported_path` / `unsupported_filesystem` / `unsupported_platform` / `path_unavailable` | 不支援或無法取得的來源 |

非法 timeout/cancel/model constructor arguments 為 ValueError/TypeError。
IO error 後只有重新讀取確認仍等於原狀，才回報一般未提交 IO failure；不能確認
則 unknown。Init OS no-replace collision 可直接回 already_exists。

Publish 後 cancellation 不再回報未提交，先回讀並回報實際 outcome。Unknown 後
caller 必須 Reload 再決策，不能 blind retry 或回寫舊 active config。Draft 不被修改。
本次 temp best-effort cleanup；cleanup failure 可能留下 temp。Crash 遺留 temp
不自動 restore/delete，sidecar 亦持續保留。不修改 legacy settings。

同目錄單步 replacement 是 publication 邊界，不是完整 ACID、power-loss safety、
durability guarantee 或 crash recovery。未提供 journal、automatic backup/restore。
這裡的 settings replacement 不影響既有 audio no-overwrite / Undo semantics。

## Verification

Windows focused tests 必須指定 repository / 真實 APPDATA 外唯一 `--basetemp`，
停用 cacheprovider 與 bytecode。真實子程序以 Event 同步 Init/CAS、lock owner、
timeout/cancel/crash；不以固定 sleep 推測競態。另驗證 sharing、readonly/isolated
ACL、hardlink/junction、short alias（volume 不提供 8.3 時明確 skip）、故障注入、
unknown outcome、immutability、media/legacy preservation 與 Core import isolation。
Native locks/publication 不能由 mock 或非 Windows tests 替代。
