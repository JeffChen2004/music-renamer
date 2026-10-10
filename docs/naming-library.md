# Shared Naming Library — pure contract (schema v1)

本功能只有 Core 純資料契約；不啟用共享設定、不讀寫檔案、不建立 APPDATA
目錄／locks、不改兩個 GUI 的啟動 defaults 或現有 settings schemas。
`music_renamer_core.naming_library` 不依賴 GUI 或 Downloader source。

## Models / authority

- `TemplateDefinition(id, display_name, template)`、`NamingLibrary` 是 frozen,
  slots dataclasses；collections 必須是 typed tuples。
- Library 包含 schema_version、revision、artist_aliases、title_cleanup_rules、
  custom templates、default_template_id。不含 selected ID、extraction、enabled、
  warning acknowledgement、runtime 或 session state。
- Revision 初始為 0；合法範圍 0..2**63-1，bool 不合法。純 CRUD 不增加 revision；
  未來 persistence owner 才負責成功提交的 revision。沒有 CAS 或 concurrency 保證。
- IDs 是 1..128 個 ASCII 字元，第一字元為英數，後續允許英數、`.`、`_`、`-`。
  Caller 建立 custom ID（例如 UUID），之後 edit/rename 保持 ID。不由名稱派生 ID。
- Display name 非空／非全空白，依 NFC + casefold 比較唯一，包含 catalog names。
  不 trim 或正規化保存值；` Song ` 和 `Song` 是不同名稱。

## Built-ins / CRUD / selection

固定 `BUILTIN_NAMING_TEMPLATES` 提供 logical entries，不在 JSON 重複保存：

| ID | Name | Template |
| --- | --- | --- |
| `builtin.music-renamer` | Music Renamer | `{artist} - {title}` |
| `builtin.downloader` | Downloader | `{artist} - {title} [{youtube_id}]` |

整個 `builtin.` namespace 保留給程式碼；custom entries 不可偽造其 IDs，JSON
也不接受 `is_builtin`。不能 edit/rename/delete catalog entries，可 `copy_template`
為 caller 提供的不同 custom ID/name。`available_templates` 依 catalog order 再接
custom declaration order。

`add_template`、`edit_template`、`delete_template`、`copy_template` 回傳新 Library，
不改原物件。刪除 custom default 必須提供有效的 `replacement_default_id`。
其他 app 的 selected ID 不在 Library 內，上層負責 explicit replacement selection。

`resolve_template(id)` 回傳 definition；Planner 使用其 `.template`。
只有 `resolve_template(None)` 明確選擇 library default。空字串／missing ID
會報錯，不 silent fallback。Library default 初始為 `builtin.music-renamer`；
Downloader caller 應明確選 `builtin.downloader`，不能把這個 shared default 偷套入
目前 GUI。此階段沒有任何 caller wiring 或 selection persistence。

## Validation / JSON

Template 使用現有 `validate_filename_template()`，參考 [templates.md](templates.md)。
只做 syntax validation，不讀 metadata、不 render、不 sanitize、不補 extension。
Required metadata missing 和 optional omission 仍屬正式 rendering semantics。

Alias／Cleanup 重用現有 Core validators：NFC comparison、single-hop、chains/cycles/
conflicting aliases 拒絕，相同 Alias 重複維持既有 admission。Shared layer 額外拒絕
whitespace-only Alias source/target；不改既有 Core validator。Cleanup 使用 kind/text，
保持 ordered prefix/suffix、duplicate validation 與有意義 whitespace。
Validation 不把 validator 的 NFC normalized output 寫回 Library；原始文字完整保存，
實際 normalization 仍由既有 normalizers 負責。

`parse_naming_library(str)` 嚴格拒絕 missing/unknown root/nested fields、wrong types、
future schema、duplicate IDs/names、protected IDs、invalid defaults/rules/templates。
所有深度的 duplicate JSON object keys 均拒絕，包含相同值的重複 keys；NaN/Infinity
不是 JSON，亦拒絕。不接受 BOM-prefixed JSON；serializer 產生 Unicode JSON string，
不包含 BOM。`serialize_naming_library` 固定欄位順序、兩格縮排與尾端 newline，
array order 與原始文字不變。

`NamingLibraryError` 提供 `code`、`field`、`issues`。Core validator issues（如
unknown_placeholder、alias_chain、duplicate_rule）保留於 issues；不做 runtime fallback。
沒有 persistence failure API，因為此階段沒有 persistence。

有效範例（只示意，沒有建立 settings file）：

```json
{
  "schema_version": 1,
  "revision": 0,
  "artist_aliases": [],
  "title_cleanup_rules": [],
  "templates": [
    {"id": "custom.brackets", "display_name": "括號格式", "template": "【{artist}】 {title}"}
  ],
  "default_template_id": "builtin.music-renamer"
}
```

## Explicit legacy conversion, not migration

`convert_legacy_naming_settings(text, LegacyNamingSource)` 只處理一份明確來源：
Downloader schema v1 或 Music Renamer GUI v1/v2/v3。不讀來源檔、不自動啟動、不合併。
Legacy JSON 一樣 strict，unknown/future/malformed/type-invalid 資料整份拒絕。

回傳 `LegacyNamingConversion(library, retained_application_json)`：

- Alias／Cleanup 進入候選 Library，Renamer type/text 轉為 kind/text，順序不變。
- Downloader template 原樣成為 custom entry（預設 ID `imported.downloader`、name
  `Imported Downloader`；caller 可明確提供），並成為候選 Library default。
- Renamer 沒有 persisted template，因此只提供 built-in catalog，不捏造歷史 session。
- Downloader schema_version/enabled/warning_acknowledged/extraction 與 Renamer
  schema_version/extraction_rules 保留在不可變 JSON string；不塞進 shared Library。
  舊 v1/v2 未宣告 extraction 的事實也保持，不發明已保存的 toggles。

Retained JSON 是 app-only 剩餘資料，**不是可直接取代原 app settings 的文件**。
後續 migration 必須處理這份資料、來源選擇、app-local selection 及 explicit approval。
本 API 不宣稱完成 migration，也不會 silent discard unsupported keys。
