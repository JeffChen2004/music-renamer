# Filename templates

Music Renamer 的 filename template 只負責產生檔名的 **stem**（不含副檔名）。標準 `RenamePlanner` 會在 render 完成並套用 Windows filename sanitization 後，把來源檔案的原始副檔名（包含大小寫）接回去。

本文件描述目前 `FilenameTemplate`、template context 與標準 planning 流程的實際行為。預設 template 是：

```text
{artist} - {title}
```

## 基本語法

- Placeholder 使用 `{field_name}`。
- Placeholder 以外的文字會原樣保留，包括 Unicode 文字與裝飾符號。
- 使用 `{{` 與 `}}` 輸出 literal `{` 與 `}`。
- Template 至少必須包含一個已註冊的 placeholder；空白、空字串或只有 literal text 的 template 無效。
- 同一個 placeholder 可以出現多次。

例如：

```text
【{artist}】 {title}
{{demo}} {title}
```

第二個例子會把 `{{demo}}` render 成 `{demo}`。

## 可用欄位

欄位清單是明確註冊的 public catalog；新增 `TrackMetadata` attribute 不會自動讓它成為 template placeholder。

### Metadata fields

下列欄位直接取自 `TemplateContext.metadata`：

| Placeholder | Metadata attribute |
| --- | --- |
| `{title}` | `TrackMetadata.title` |
| `{artist}` | `TrackMetadata.artist` |
| `{album}` | `TrackMetadata.album` |
| `{track_number}` | `TrackMetadata.track_number` |
| `{date}` | `TrackMetadata.date` |
| `{youtube_id}` | `TrackMetadata.youtube_id` |
| `{source_url}` | `TrackMetadata.source_url` |
| `{playlist_title}` | `TrackMetadata.playlist_title` |
| `{playlist_index}` | `TrackMetadata.playlist_index` |
| `{playlist_id}` | `TrackMetadata.playlist_id` |
| `{source_format_id}` | `TrackMetadata.source_format_id` |
| `{source_codec}` | `TrackMetadata.source_codec` |
| `{source_abr}` | `TrackMetadata.source_abr` |
| `{source_client}` | `TrackMetadata.source_client` |
| `{source_quality}` | `TrackMetadata.source_quality` |
| `{download_date}` | `TrackMetadata.download_date` |

欄位已註冊只表示 template 可以引用它；個別檔案是否有值仍取決於 metadata reader 讀到的 embedded metadata。

### Derived fields

下列欄位取自 `TemplateContext.derived`，不是 `TrackMetadata` 的別名：

| Placeholder | 定義 |
| --- | --- |
| `{version}` | 標題中明確寫出的歌曲版本標籤；不從 video label 推測。 |
| `{performer}` | 標題中明確寫出的 performer；不是 uploader，也不推測 vocalist。 |
| `{media_type}` | 標題中明確寫出的呈現類型；不是 codec、container、MIME type、歌曲版本或發行格式。 |
| `{title_artist}` | 標題中的 artist 文字；不是 canonical artist，不套用 artist alias，也不會改寫 `metadata.artist`。 |

Derived value 必須由 context producer 明確提供。非 `None` 的值必須是非空、非全空白的字串，且不得包含 C0 control characters 或 DEL；其他 Unicode、空白與標點會保持原樣，直到後續 filename sanitization。

## Optional segments

唯一支援的條件式語法是：

```text
{% optional %}...{% endoptional %}
```

例如：

```text
{title}{% optional %} ({album}){% endoptional %}
【{artist}】 {title}{% optional %} ({version}){% endoptional %}
{title}{% optional %} [{title_artist}]{% endoptional %}
```

- Optional segment 內的所有 placeholder 都有值時，整段才會 render。
- 任一引用欄位是 `None` 或空字串 `""` 時，整段（包括其中的空白與標點）都會省略。
- 多個 optional segments 會各自獨立判斷。
- 一個 optional segment 可以引用多個欄位；其行為是 all-or-nothing。
- Optional segment 不可巢狀，且每段至少要有一個 placeholder。
- Template 必須在 optional segments 之外保留非空白 literal 或 required placeholder，確保所有 optional segments 省略後仍有穩定的 base。
- Directive 名稱周圍可使用 ASCII whitespace。

Missing-value 判斷只把 `None` 與 `""` 視為缺值。Metadata field 的 whitespace-only 字串會被視為存在；derived fields 則在建立 `DerivedTemplateFields` 時就拒絕 whitespace-only 值。

`[]` 只是 literal brackets，不是 optional syntax。最後一個例子有 `title_artist` 時會包含整段 ` [藝人文字]`，沒有值時整段省略，不留下 `[]`。`version` 範例不代表 built-in extraction 會產生 version；目前兩條規則只提供 `title_artist`。

## Required fields、缺值與 fallback

Optional segment 之外的 placeholder 是 required field。任何 required field 是 `None` 或 `""` 時，render 會失敗並回報 `Missing metadata: ...`；標準 Planner 會把該項目標記為 `filename_generation_failed`，而不是以空字串代替。

Template engine 沒有 implicit fallback、欄位別名或 filename parser。它不會自動以 uploader、來源檔名、其他 metadata field 或 derived field 補值。

例如 required template `{title} - {title_artist}` 在 extraction no-match、`title_artist` 缺值時仍是 planning error，不會 fallback 空字串。

## Validation rules

`validate_filename_template()` 會在不 render metadata 的情況下回傳結構化 validation result。`FilenameTemplate(...)` 對相同的無效 pattern 會 raise `TemplateError`。

目前拒絕下列 pattern：

- 空字串、全空白或沒有 placeholder 的 template；
- 未註冊的 placeholder；
- 不平衡或其他 malformed braces；
- format spec，例如 `{artist:>10}`；
- conversion，例如 `{artist!r}`；
- attribute access，例如 `{artist.name}`；
- index access，例如 `{artist[0]}`；
- 未知、未關閉或沒有 opening directive 的 optional syntax；
- nested optional segments；
- 沒有 placeholder 的 optional segment；
- optional-only、沒有穩定 base 的 template。

Validation result 的 `used_fields` 依第一次出現的順序列出欄位並去除重複。對無效 template，目前會使用下列 issue codes：

| Issue code | 含義 |
| --- | --- |
| `empty_template` | Template 是空字串或全空白。 |
| `no_placeholder` | Template 沒有已註冊 placeholder。 |
| `unknown_placeholder` | Placeholder 不在 public field catalog。 |
| `malformed_template` | 基本 brace/placeholder 語法無效。 |
| `unsupported_format_spec` | 使用了 format spec。 |
| `unsupported_conversion` | 使用了 conversion。 |
| `unsupported_attribute_access` | 使用了 attribute access。 |
| `unsupported_index_access` | 使用了 index access。 |
| `malformed_optional_syntax` | Optional directive 不完整或名稱不受支援。 |
| `unexpected_optional_end` | Closing directive 沒有對應的 opening directive。 |
| `nested_optional_not_supported` | Optional segments 發生巢狀。 |
| `unterminated_optional_segment` | Optional segment 沒有 closing directive。 |
| `optional_segment_no_placeholder` | Optional segment 內沒有 placeholder。 |
| `optional_template_has_no_base` | Optional segments 外沒有穩定 base。 |

## 與 metadata/context resolution 的關係

標準 planning 流程先執行 metadata normalization，再由 `TemplateContextResolver` 產生 final `TemplateContextResolution`，以其 `context` 作為正式 rendering source。因此 Artist Alias、Title Cleanup 與選用 extraction 的 final 結果可供 placeholders 使用；raw embedded metadata 仍保留在 resolution 中，template rendering 不會改寫音訊檔或 embedded metadata。

GUI 的「標題擷取…」可獨立啟用 `Artist「Title」` 與 `Title ⧸ Artist`；新安裝及 schema v1/v2 升級皆預設停用。開關透過 schema v3 保存，Scan 使用 immutable snapshot，由 worker 依固定順序建立既有 Core resolver；GUI 不解析 title 或重建 provenance。規則只提供 extracted `title` 與 `title_artist`，不會改變 `artist`，也不會自行提供其他 derived fields。兩條停用時維持 identity 行為。

`TemplateContextResolution` 是 context producer 的 provenance contract：context 必須引用該 resolution 的 effective metadata，而每個非 `None` 的 derived field 必須有相符的 `DerivedFieldTrace`。`RuleBasedTemplateContextResolver` 在 normalization 之後讀取固定 effective title snapshot、合併 proposals，並回傳 title transformation、derived values 與 traces。內建 `JapaneseQuotedTitleRule` 與 `TitleSlashArtistRule` 僅辨識精確 `Artist「Title」` 與 `Title ⧸ Artist`，提供 title 與 `title_artist`，不修改 metadata.artist。

`RenamePlanner(..., context_resolver=resolver)` 正式在 normalization 後呼叫 resolver，並只將其 `context` 傳給 `render_context()`。未指定 resolver 時使用 `IdentityTemplateContextResolver`；GUI 兩條 extraction 規則皆停用時也維持此 identity 行為：

- metadata placeholders 可在 Planner/GUI 正常使用；
- identity default 中，required derived placeholder 會因缺值而使項目成為錯誤；optional segment 內的 derived placeholder 會讓該段省略；
- caller 注入有效 resolver 時，Planner 可正式 render 其 derived values，仍沿用相同 required／optional semantics；
- plan item 的 `context_resolution` 保存 provenance，`resolution`／`effective_metadata`／`transformations` 使用同一份 final resolution，`metadata` 仍為 raw reader object。成功 resolution 後的 rendering／collision failure 也保留 context，早期失敗則為 `None`。

`render(metadata)` 也是建立 metadata-only context 的 convenience method，不會自行產生 derived values。這個界線表示「derived placeholder 是受支援的 template syntax」，但不表示目前 GUI 會自動從標題產生 derived values。

## Built-in title extraction

兩條規則皆採 exact／conservative matching，不進行 fuzzy matching 或 artist canonicalization；GUI 預設停用，需使用者明確啟用。

- `Artist「Title」`：僅接受單組 `「」`，closing quote 必須位於結尾。例如 `トゲナシトゲアリ「偽りの理」` 提供 `title = 偽りの理`、`title_artist = トゲナシトゲアリ`。
- `Title ⧸ Artist`：僅接受單一 `⧸`（U+29F8），separator 左右各一個 ASCII space，鄰接的額外空白不接受。例如 `名無声 ⧸ MyGO!!!!!` 提供 `title = 名無声`、`title_artist = MyGO!!!!!`；`/`、`／` 或多個 `⧸` 不視為同一格式。

Capture 保留原文，不修剪或做 Unicode normalization；全空白／空值或含不允許控制字元的 capture 會被 semantic validation 拒絕。`title_artist` 不套用 Alias，也不覆寫 canonical `artist`。Extraction 發生於 Alias／Cleanup 之後、template rendering 與 sanitization 之前。

啟用 slash rule 時，`{title}{% optional %} [{title_artist}]{% endoptional %}` 可產生 `名無声 [MyGO!!!!!].opus`；no-match 的 `Plain Song` 則產生 `Plain Song.opus`。

目前沒有 `Artist - Title`、Cover／version、`Official Music Video`／media type、`covered by X` extraction，也沒有 arbitrary regex 或 GUI custom user rules。`version`、`performer`、`media_type` 是可供 context producer 明確提供的 template fields，不是已實作的 built-in extraction 能力。

相同的 multi-source title-only proposals 可正確合併，但 `MetadataTransformation` 尚無法完整保存全部 source rule IDs；多個一致的 derived proposals 仍保留各自的 ordered traces。Rule order 不是 priority，衝突會整份拒絕 resolution。

## Filename sanitization 邊界

Template rendering 本身不會清理輸出。標準 Planner 會在完整 stem render 完成後呼叫 Windows sanitization：

- 將 `< > : " / \\ | ? *` 與 U+0000–U+001F 替換成 `_`；
- 移除 stem 尾端的空白與句點；
- 對不分大小寫的 Windows reserved device stem（`CON`、`PRN`、`AUX`、`NUL`、`COM1`–`COM9`、`LPT1`–`LPT9`，也包括這些名稱後接句點的形式）附加 `_`；
- sanitization 後為空時，filename generation 失敗；
- stem 被調整時，Planner 會產生 Windows compatibility warning；
- sanitization 完成後才接回來源檔案的原始副檔名。

Sanitizer 不會做 Unicode normalization、一般 whitespace trimming、大小寫轉換或長度截斷。Template 應只描述 stem；若把 `.opus` 或 `.m4a` 寫進 template，Planner 仍會再接上來源副檔名。

## 不支援的行為

除了 optional segment 以外，template language 不支援一般條件式、boolean expressions、loops、functions、format specs、conversions、attribute/index access 或 fallback expressions。Template rendering 也不執行 metadata normalization、title extraction、artist alias、title cleanup、filename discovery 或 filesystem mutation；這些責任分屬 planning 流程中的其他元件。
