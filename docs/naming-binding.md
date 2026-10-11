# App-local Naming Binding — schema v1

Phase 3 Slice 1 提供 `music_renamer_gui.naming_binding` 的非 UI contract。
沒有 GUI startup wiring、shared mode activation、migration 或 Shared Library IO。
既有 settings v3、session Template、Preview / Rename / Undo 行為不變。

## Models / JSON

`NamingBinding`、`BindingToken`、`LoadedNamingBinding`、`MissingNamingBinding`
為 frozen/slots models，拒絕非法型別，不持有 mutable collections。

```json
{
  "schema_version": 1,
  "mode": "legacy_local",
  "library_path": null,
  "selected_template_id": null
}
```

```json
{
  "schema_version": 1,
  "mode": "shared",
  "library_path": "C:\\Users\\example\\AppData\\Roaming\\Music Naming\\naming-settings.json",
  "selected_template_id": "custom.brackets"
}
```

`parse_naming_binding(str)` 嚴格拒絕 duplicate keys（所有深度）、unknown/missing
fields、wrong types（含 bool schema）、malformed JSON 與 unsupported schema。
`serialize_naming_binding()` 固定欄位順序、Unicode JSON、兩格縮排、尾端 newline。
不 trim / NFC normalize / 展開 environment variables。

Legacy 的 path/ID 必須 null；Shared 必須有本機 absolute path 與明確 ID。
Path 使用 Core Store constructor 的 pure admission；ID 重用 Core 的 ID validator。
只驗證 path spelling 與 ID syntax；不讀 Library、不確認 volume 或 selected ID 存在。
未來 Store Bridge 必須做 native path admission、Load 與 resolve_template(explicit ID)。
不能以 None fallback 到 library default。

## Explicit persistence

`default_naming_binding_path()` 為 `%APPDATA%\Music Renamer\naming-binding.json`；
APPDATA missing/relative 為 path_unavailable，不依賴 cwd。
`NamingBindingStore(path=None)` 不做 IO，不建立使用者設定。

- `load()`：read-only，回 Loaded 或真正 Missing；不建 parents、sidecar、設定。
- `save(candidate, expected_token, *, timeout=5.0, cancel=None)`：existing 使用
  Loaded.token；首次建立必須傳入先前 Load 的 Missing result，不能省略 token。
  首次明確 Save 才可建立 parents；existing Save 不重建 missing 文件。

Token 是 canonical absolute path + 原始 bytes SHA-256（包含 whitespace），不是
Library revision，也不保存在 JSON。相同 bytes 回到原狀的 ABA 歷史不偵測；相同
內容的 Save 可回相同 token。不承諾識別曾經發生但已撤銷的外部編輯。

僅重用 Core Store 的 internal `_location`、`_windows`、`_lock`、`_publish` 等
filesystem primitives，不呼叫其 library Load/Save，不誤用 NamingLibrary models。
這是明確的 internal coupling；Core primitive 改動須同時執行 Binding regressions。
沒有新增 public Core API 或 generic persistence framework。

Windows fixed local NTFS/trusted private directory；native ancestors pinned、path alias /
reparse / hardlinks 等 fail closed。固定 `<binding filename>.lock`、LockFileEx bounded
wait，OS 釋放 crash owner lock，正常不刪 sidecar。讀 current、token compare、publication
及 verification 同在 exclusive lock 內；stale_binding 拒絕，不 last-writer-wins。
首次 publication 使用 Windows no-replace；existing 使用同目錄 temp/flush/fsync/replace。
不先 delete/truncate 正式檔，temp cleanup best-effort。Native lock tests 以程序 Event
同步，不能用 mocks 宣稱真實跨程序安全。

## Errors / safety boundary

`NamingBindingError` 提供 code、operation、path、cause。Codes 包括 invalid_document、
unsupported_schema、stale_binding、already_exists、missing、permission_denied、io_error、
commit_outcome_unknown，以及 Core primitives 的 path/platform/filesystem/busy/timeout/
cancellation errors。Missing Load 是 result，不是 corrupt fallback。

失敗前原 bytes 未改時才報一般 IO failure；publication 後不能確認或無法證明原狀
回 unknown。Unknown 必須 Reload，不 blind retry 或回寫舊 active config。UTF-8 failure
為 invalid_document，保留 cause，不 replacement/ignore。Cancellation 在 publication 前
有效，publication 後先驗證 outcome，不假裝未保存。

只保護合作 writers；不阻止忽略鎖的外部 editor。無 network/cloud-sync、hostile directory、
custom ACL preservation、ACID/power-loss/crash recovery 保證；與 Core Store 限制一致，
見 [naming-library-store.md](naming-library-store.md)。

不讀寫 settings v3、Shared Library、legacy imports 或 audio。未來 GUI 必須將可能
blocking IO 放背景工作，缺 selected ID / unavailable Store 不可 implicit mode fallback。
本 Slice 不提供任何 UI selection、active config 或 job lifecycle integration。
