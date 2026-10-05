# Extraction Observation Log

這是手動維護的 development / design observation log，不是 user-facing feature documentation，也不是實作承諾。Observation 不等於 accepted requirement。

Music Renamer v0.5.0 目前只有兩種 conservative built-in extraction patterns：`Artist「Title」` 與 `Title ⧸ Artist`。兩條皆預設停用；精確限制與現行 semantics 見 [templates.md](templates.md)。其他案例先記錄，不急著擴充 rule。新 rule 應基於累積的真實樣本、false-positive 風險與明確 semantics 再設計。

以下 Current behavior 以提供的文字及現行規則判讀，不代表已取得或重新驗證每筆來源音訊。除非另有註記，假設沒有額外 Alias / Title Cleanup；extraction 停用時保留原 title。Possible result 是待評估提案，不是目前支援的輸出。

## 記錄格式與狀態

每筆記錄使用以下欄位，未知資訊明確標示待補，不猜測 source、metadata 或使用者需求：

```text
ID:
Source title:
Context / source:
Current behavior:
Desired or possible behavior:
Suspected pattern:
Candidate fields:
Ambiguities / risks:
Status:
Notes:
```

Status 僅使用 `Observed`、`Needs more samples`、`Candidate`、`Implemented`。這些是簡單記錄標籤，不建立審批 workflow；`Candidate` 也不代表已接受需求。

## 尚待評估的 observations

### OBS-001 — Ave Mujica

- **ID:** OBS-001
- **Source title:** `Ave Mujica - Ether (Official Music Video)`
- **Context / source:** 使用者提供的 Ave Mujica 官方／相關來源案例；精確 channel / URL 待補。
- **Current behavior:** 兩條現有 extraction rules 均 no-match，完整文字繼續作為 `{title}`。
- **Desired or possible behavior:**

  ```text
  title = Ether
  title_artist = Ave Mujica
  media_type = Official Music Video
  ```

- **Suspected pattern:** `Artist - Title (Media Type)`。
- **Candidate fields:** `title`、`title_artist`、`media_type`。
- **Ambiguities / risks:** `-` 是高度常見 separator，容易 false-positive；`(Official Music Video)` 是 media presentation，不一定是 music version。不能把 generic dash rule 做得過寬，也不能將 media type 當作 version。
- **Status:** `Needs more samples`
- **Notes:** 需更多正例與含 dash、但不是 Artist / Title 分隔的反例；尚無 generic dash 或 media-type extraction。

### OBS-002 — Cover suffix

- **ID:** OBS-002
- **Source title:** `君の神様になりたい。 (Cover)`
- **Context / source:** 使用者提供的 cover title；精確 channel / URL 待補。
- **Current behavior:** 兩條現有 extraction rules 均 no-match，完整文字繼續作為 `{title}`。
- **Desired or possible behavior:**

  ```text
  title = 君の神様になりたい。
  version = Cover
  ```

- **Suspected pattern:** `Title (Version)`。
- **Candidate fields:** `title`、`version`。
- **Ambiguities / risks:** 括號內容可能是 artist、anime、event、language 或其他附註，不一定是 version；不能看到括號就自動分類。
- **Status:** `Needs more samples`
- **Notes:** 需確認允許的 version vocabulary、大小寫及邊界；目前 built-in rules 不提供 `version`。

### OBS-003 — MyGO cover ver.

- **ID:** OBS-003
- **Source title:** `swim ⧸ MyGO!!!!! cover ver.`
- **Context / source:** 使用者提供的 MyGO cover 案例；精確 channel / URL 待補。
- **Current behavior:** extraction 停用時保留完整 title；啟用現有 exact `Title ⧸ Artist` rule 時，格式符合，得到 `title = swim`、`title_artist = MyGO!!!!! cover ver.`。Capture 保留原文，不拆 version，也不修改 metadata `artist` 或套用 Alias。
- **Desired or possible behavior:**

  ```text
  title = swim
  title_artist = MyGO!!!!!
  version = cover ver.
  ```

- **Suspected pattern:** `Title ⧸ Artist` 加上明確的 version suffix。
- **Candidate fields:** `title`、`title_artist`、`version`。
- **Ambiguities / risks:** `MyGO!!!!! cover ver.` 不能無條件視為 canonical artist；一般 suffix 可能本來就是名稱的一部分。`title_artist` 是從 title 捕捉的文字，不是 canonical artist。
- **Status:** `Needs more samples`
- **Notes:** 可能需要與 version suffix 組合設計，而不是放寬既有 slash rule。既有 rule 沒有 version 辨識能力，這份 log 不改變其行為。

### OBS-004 — covered by

- **ID:** OBS-004
- **Source title:** `パメラ covered by 燈`
- **Context / source:** 使用者提供的 performer attribution 案例；精確 channel / URL 待補。
- **Current behavior:** 兩條現有 extraction rules 均 no-match，保留完整 title。
- **Desired or possible behavior:** 兩個選項都待使用者需求與樣本支持，不預先選定。

  A. 保留完整 title：

  ```text
  title = パメラ covered by 燈
  ```

  B. 未來選擇性 extraction：

  ```text
  title = パメラ
  performer = 燈
  ```

- **Suspected pattern:** `Title covered by Performer`。
- **Candidate fields:** `title`、`performer`。
- **Ambiguities / risks:** 使用者不一定希望移除 performer text；performer 與 canonical artist 語意不同。若未來支援，必須是 explicit opt-in rule。
- **Status:** `Needs more samples`
- **Notes:** 需記錄希望保留 attribution 的反例與真正想要的 filename；目前沒有 covered-by extraction。

### OBS-005 — Official Live Video / event context

- **ID:** OBS-005
- **Source title:** `【Official Live Video】MyGO!!!!!「Time Lapse」`
- **Context / source:** 使用者提供的 live-video 範例，可能附帶 `MyGO!!!!! 1st LIVE「僕たちはここで叫ぶ」より`；附帶文字所在位置（title / description / 其他欄位）與精確來源待補，不能假設是同一個完整 title。
- **Current behavior:** extraction 停用時保留完整 title。單獨對上述 Source title 啟用 quoted-title rule，會得到 `title = Time Lapse`、`title_artist = 【Official Live Video】MyGO!!!!!`，不會分類 media type。若 event 文字接在 title 後，含多組引號或不以 closing quote 結尾，現有 quoted-title rule 會 no-match。
- **Desired or possible behavior:**

  ```text
  title = Time Lapse
  title_artist = MyGO!!!!!
  media_type = Official Live Video
  ```

- **Suspected pattern:** Media presentation prefix + `Artist「Title」`，可能另外包含 event/source context。
- **Candidate fields:** `title`、`title_artist`、`media_type`。Event/source information 暫不建立正式 derived field。
- **Ambiguities / risks:** 前綴與演出活動名可能混入 artist capture；活動中的 quoted text 不一定是曲名。需區分歌曲、演出、媒體呈現與來源，不將它們混為 version。
- **Status:** `Needs more samples`
- **Notes:** 過去討論的 `related_work` 語意太寬；未來可能考慮更明確的 `source_event`，但目前不是正式 field 或 accepted requirement，需更多案例。

## Implemented patterns

此區避免重複建議已完成的 pattern。兩條均需明確啟用，只產生 `title` 與 `title_artist`，不改寫 embedded metadata 或 canonical `artist`。

### `Artist「Title」`

- **Status:** `Implemented`
- **Rule ID:** `builtin.artist_quoted_title`
- **Example:** `トゲナシトゲアリ「偽りの理」`
- **Result:**

  ```text
  title = 偽りの理
  title_artist = トゲナシトゲアリ
  ```

僅接受單組 `「」` 且 closing quote 位於結尾；capture 保留原文，不分類 artist 前綴中的 media context。

### `Title ⧸ Artist`

- **Status:** `Implemented`
- **Rule ID:** `builtin.title_slash_artist`
- **Example:** `名無声 ⧸ MyGO!!!!!`
- **Result:**

  ```text
  title = 名無声
  title_artist = MyGO!!!!!
  ```

僅接受單一 `⧸`（U+29F8），左右各一個 ASCII space，且不接受 separator 鄰接的額外空白；`/`、`／` 不等價。兩條規則的空值、全空白與控制字元 capture 仍受 semantic validation 限制，詳見 [templates.md](templates.md)。

## Future collection guidance

遇到新案例時，優先手動記錄：

- 原始 title（保留 Unicode、大小寫、空白與 punctuation）。
- Source / channel context；未知時標示待補。
- Renamer 現在輸出的 filename，以及 template、啟用的 Alias / Cleanup / Extraction 設定，讓結果可解釋。
- 使用者真正想要的 filename；不要把推測寫成已確認需求。
- 是否重複出現、有哪些相似案例。
- 哪些 derived fields 看起來合理，哪些語意仍有歧義。
- 可能 false-positive 的相似反例。

新增 rule 前應先收集多個 positive samples，以及至少一些可能 false-positive 的 negative samples。避免只因單一案例就設計 generic rule；需要先定義 match 邊界、capture semantics、opt-in 行為與與既有規則的互動。本 log 不授權擴充 schema、rule 或 UI。

## Privacy / automatic logging boundary

目前這只是手動維護的 repository design log。Music Renamer 與 Downloader 不應因這份文件而自動收集使用者 title、寫 diagnostic observation files、啟用 telemetry 或上傳資料。

若未來要做 automatic observation capture，必須另行設計並明確 opt-in。手動加入案例時也應避免記錄 Cookie、token、私人路徑或其他敏感資訊；收集公開 source context 不表示取得自動上傳資料的授權。
