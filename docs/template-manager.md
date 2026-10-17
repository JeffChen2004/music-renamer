# Template Manager Dialog — Phase 3 / Slice 3A

GUI 元件為 `music_renamer_gui.template_manager`，已接入正式 Main Window；
Shared Mode 的 Manager Save 經 Application 自行 Review 後，由使用者明確 Adoption。
沒有 mode switching、
legacy import、Binding selection Save 或 Library Initialize。Dialog 現已提供 Shared
Alias/Cleanup editor；既有 Legacy local editors 與 local settings 保持獨立。
不改 settings v3、package version、Scan revision、Preview、Rename 或 Undo。

## Explicit context / ownership

`TemplateManagerHost(library_path=..., binding_path=..., protected_template_ids=..., runner=...)`
由 caller 在 GUI main thread 建立並長期持有，不 parent 到短命 Dialog。兩個 paths
都必須明確提供；建構不做 IO、不讀 APPDATA。預設 runner 是正式
`ThreadPoolStoreRunner`；注入 runner 也必須遵守其 main-thread delivery contract。

Host 建立正式 `NamingSession`，以 synthetic Binding draft 設定 Library resource cursor。
這不是 mode activation，也不代表已讀取或保存 Binding。此 Slice 不呼叫 Binding
Load/Save、Library Initialize；context 只管理既有 Library。

`protected_template_ids` 是 caller 明確提供的 immutable tuple：包含本 app 已保存的
selected ID 時禁止刪除；`()` 表示 caller 明確確認沒有需保護的 selection。
預設 `None` 表示未知，保守禁止所有刪除。它不證明外部 Binding 沒有改變，也不
保護其他 app 的 selection；本 Slice 不宣稱完成跨 app reference integrity。

## Four distinct states / CRUD

- 清單目前選取的 entry（不是 persisted selection）。
- 名稱/template 表單尚未套用的修改。
- Session 管理的 immutable Library draft 與其原 base token。
- Store confirmed Loaded Library observation。

新增使用 `custom.<UUID hex>`；Copy 也產生新 ID，Edit/Rename 保持 ID。所有操作
經正式 `TemplateDefinition` / `NamingLibrary` CRUD，沒有平行 parser。Built-ins
只能 Copy，不能 Edit/Rename/Delete。名稱、literal/Unicode spelling、Alias、Cleanup
及宣告順序保持；不 trim、不重排。刪除 default 必須明確選有效 replacement。
Template syntax validation 不等同實際檔案 metadata completeness validation。

切換 entry、Add/Copy/Delete 前，有未套用表單時提示放棄或留在原表單。名稱與
template 可以一起套用至草稿；Save 先驗證並套用當前表單，失敗不部分保存。
Save 不關閉 Dialog，也不 Apply Template；成功後仍可繼續編輯。

## Persistence / errors

### Rules draft API — Slice 4A

`TemplateManagerHost.update_rules(*, artist_aliases, title_cleanup_rules)` 接受
immutable typed tuples（`ArtistAliasRule` / `TitleCleanupRule`）。兩組必須明確提供；
只修改一組時，caller 傳入目前 Library draft 的另一組，不從舊 observation 重建。
API 經既有 `_draft()` admission，使用 `replace()` 從目前完整 Library 建立候選，
由正式 `NamingLibrary` 驗證全部欄位，成功後才經 `_apply()` 更新一次 Session draft。
不新增平行 validator，不使用 validators 的 normalized output 改寫原始字串。

驗證失敗保留原 Session state、draft/base token/generation，不發 changed 或 Store
operation；成功沿用 Session contract，draft generation 增加一次，Library revision
保持原值，原 CAS base 不變。未保存的 Template/default/其他規則與宣告順序完整保留。
`changed` 在完整 draft 更新後才發出，同步 observer 看不到只更新一組的中間狀態；
observer 後續合法編輯不會被原呼叫返回時覆寫。

Pending Save/Reload、closing/sealed、close reservation 與 owner-thread 限制沿用既有
Host/Session；stale/UNKNOWN 仍允許保留及編輯草稿，但 unresolved reconciliation
阻擋 Save，不能藉此更新 base、清除 outcome、盲目 retry 或自動 rebase。
本 API 不做 Store IO、Save/Reload、Controller activation 或媒體 planning；清理成空
歌曲標題仍由 planning-time validation 處理。這不是跨檔案 atomic transaction。
此 API 本身不新增 Main Window 接線、Legacy Import 或 Mode Switching。

### Combined-form draft API — Slice 4B-1

`TemplateManagerHost.update_forms(*, template_operation, artist_aliases,
title_cleanup_rules, template_id=None, name=None, template=None)` 提供跨表單的單次
draft 更新；`template_operation` 必須是本 GUI module 的 `TemplateFormOperation`：

- `UNCHANGED`：只更新兩組 Rules；禁止提供 template_id/name/template。
- `ADD`：新增一筆 custom Template；name/body 必須完整提供，template_id 未提供時
  沿用 `custom.<UUID hex>`。明確提供的非法 ID 不會被替換。
- `EDIT`：編輯一筆既有 custom Template；ID/name/body 必須完整提供。None ID 不
  表示 default，None name/body 亦不表示保留舊值；built-in 仍不可修改。

非法操作回 `NamingSessionError(invalid_template_operation)`；UNCHANGED 攜帶 Template
欄位回 `unexpected_template_fields`。Template/Rules admission errors 沿用正式
`TemplateDefinition` / `NamingLibrary` 的 structured errors，不建立另一套語意。
回傳新增/編輯的 Template ID；UNCHANGED 回 None。回傳值不是 active selection，
也不保證同步 observer 後續未再修改 draft。

API 從目前完整 Manager draft 建立 local candidate，透過 Core 純 add/edit CRUD
保留 ID/name uniqueness、built-in protection 與正式 validation；最後替換兩組 Rules。
這些中間 immutable models 不進 Session、不發通知。全部成功後才呼叫一次 `_apply()`，
draft generation 增加一次，原 CAS base/revision/default/其他 Templates 不變。
任一 Template 或 Rules 無效，Session state 完全不變且不發 changed。
Admission、reentrancy、stale/UNKNOWN 保留草稿及阻擋 Save 的政策與 4A 相同。

既有 add/edit/delete/update_rules/Save/Reload/Discard 不變。不接收任意完整 Library，
不提供刪除/變更 default/Binding/activation 的旁路。Dialog 的跨分頁操作使用此 API，
不以多次 setter 模擬完整更新。

### Shared Rules GUI — Slice 4B-2

同一個 Dialog 提供「範本」、「藝人別名」、「標題清理」三個分頁，共用一個
Host/Session/Library draft，以及 Apply/Save/Reload/Discard/Close。Alias 支援新增、
直接編輯、刪除；Cleanup 另有上移/下移與固定 prefix/suffix 類型。Widgets 只保存
working rows，不做 persistence、trim、NFC 改寫、排序或去重；正式驗證由 Core 負責。

未套用表單與已套用但未保存的 Library draft 分開顯示。隱藏分頁的修改也算 dirty。
切換/新增/複製/刪除 Template 只提示放棄目前 Template 表單，不丟棄 Rules working
rows；同時只允許一筆未套用 Template。Apply 與 dirty Save 將所有分頁一次傳入
`update_forms()`；Template 或任一 Rules 無效時，不更新 Session、不發中間通知、
不呼叫 Save。全部有效後單次更新 draft；Save 才進行正式背景 CAS。

「新增」會清空名稱/格式並聚焦名稱，顯示「正在新增自訂範本」及欄位 placeholder；
不建立空 Template 或變更 Session。空白表單的 Apply/Save availability 政策不變。
Alias 的 duplicate_source issue 以正式 field/code/rule_index 顯示中文衝突原因與
1-based 列號，其他 errors 保留 fallback 與技術 tooltip，不新增 validator。
本地 validation feedback 綁定 form generation/內容/來源 token 及 Session/result
identity；普通 refresh 保留同一份輸入的診斷，編輯、來源變更或新操作結果使其失效。
成功 Apply/Save 後不殘留舊 validation tooltip；不保留 exception traceback。

表單保留原來源 token 與 Rules baseline；Reload 不讓過時 working rows 直接取得新
token。Clean Reload 同步乾淨表單；dirty rows/draft 保留，必須明確採用已讀取結果，
不得 silent rebase。Stale/UNKNOWN 仍先 reconciliation read，再明確處理草稿。
Library Save 不等於 Application Review/Adoption，Dialog 不改 Controller active config。

所有確認保存完整跨頁 checkpoint、Session observation identity 與 monotonic edit
generation；即使輸入 A→B→A，舊同意也失效。確認期間阻止重入的 Dialog/Window
close；確認/套用 guard 均以 finally 解除。同步 changed observer 若編輯新表單或
改變 Session ownership，舊流程不清除新輸入、不追加 Save。Pending close 仍只要求
取消並等待正式 terminal result；不將已提交或 UNKNOWN 改成未提交。

Load/Save 全部經 Session → observed runner adapter → 正式 background Runner/Store。
Adapter 先交給 `accept_result()` 驗證完整 operation identity/generations，再通知 view。
Foreign/duplicate results 不更新 host result；stale committed outcome 仍保留，不把
目前 draft 標為 clean。沒有直接 Store IO、JSON writer 或 Session private state 操作。

Reload 在 dirty 時先告知：**保留表單/草稿，不自動 rebase**。採用新的 Loaded
observation 是另一個明確的「採用讀取結果」操作；提示捨棄修改後，經 Session
public APIs discard/recreate draft。Missing/corrupt/unavailable 不變成空 Library。

`stale_save` / unknown 阻止再次 Save。Reload 使用原 operation 的 reconciliation
path；讀取成功仍不代表舊 draft 已提交。只有明確採用已核對 observation 時才
acknowledge、捨棄舊 draft 並建立新 base。沒有 auto merge、retry 或 compensation。
如果讀取失敗，草稿及 reconciliation 保留。

成功且屬於目前 inputs 的 Loaded result，在表單與 Library draft 均 clean 時，
同步目前 entry 的 name/template 與表單基準。若 entry 已不存在，清空表單並解除
selection，必須明確選擇其他項目，不能套用舊 entry 或 silent fallback。
Dirty form/draft 仍保留；尚未建立 Library draft 的 dirty form 另記來源 token，
Reload 後 token 已改變時，拒絕把舊表單套用至新 observation，需明確採用讀取結果。
已有 draft 的原 base token 不變，仍由正式 CAS 拒絕 stale Save。

UI 保留 error code，區分 validation、built-in/selection/default protection、busy、
Store admission/IO errors、lock_timeout、cancelled_before_commit、unknown 及
unexpected_error。Cause/validator issues 放 tooltip。Delivery exception 保留診斷及
terminal result；「重新交付結果」只再次執行 Session result acceptance，不重做 IO。

## Cancel / close / lifetime

Cancel、Escape、X 共用 `done()` guard。Pending 時只請求取消，拒絕關閉，保留
Dialog/host/event loop 到 terminal result；不 waitForDone、不 terminate、不假裝已取消。
Publication 後的 committed result 仍如實保留。使用者在 terminal 後再次確認關閉。

`close_in_progress` 是 Dialog-local readonly observation，不是 Host closing。
`done()` 在任何可能進入 nested event loop 的確認前同步建立 guard；整段關閉流程
以 `try/finally` 在成功、取消與例外時解除。重入的 `reject()`／`done()` 不再進入
確認、不 discard，也不解除外層 guard。Main Window 在 guard 存在時 veto Close，
不再次呼叫 Dialog `reject()`、不 seal 任何 Host。關閉 checkpoint 包含 guard 與
monotonic attempt counter；即使確認取消後 guard 回到 false，舊 checkpoint 亦失效。
Coordinator 將 active close flow 視為 veto，保留 reservation/final validation 契約。
Outer confirmation 完成後，下一次 Window Close 重新取得 fresh checkpoints。

Unknown 關閉需明確警告確認，host 繼續保留 reconciliation。Discard 提示明確說明
只丟棄未保存的表單/草稿，不撤銷已提交文件。Adapter 在 idle 時只 weak-reference
host，避免 Qt owner 的循環引用；pending callback 則強持有 host 到結果交付。
Dialog 關閉不使 outcome 消失。正式 Main Window 保留 Host、整合 multi-owner
close guard 並保持 event loop；不能用直接 delete/force detach 繞過此 policy。

Dialog 的 delivery action 使用 QObject-bound slot，不使用捕捉 Dialog 的 lambda；
預設確認 callback 僅在呼叫時取得，不在 instance 保存 bound self-reference。
Standalone 無 parent 的 Dialog，在合法 ordinary close 後由 caller 釋放最後 reference
即可銷毀 wrapper/native widgets，不依賴 pytest-qt teardown 的額外 deleteLater。
Caller 仍須在 GUI thread 管理 Qt references，並獨立持有需要保留 outcomes 的 Host。

## Verification boundary

Focused tests 使用獨立 Dialog/host harness、正式 Library CRUD、注入 Store 與正式
Qt Runner。Event 同步檢查背景 IO、UI heartbeat、取消/late commit、CAS error、unknown
reconciliation、dirty prompts、selection protection、callback ownership 與 delivery
recovery。原生 integration 以 repository 外隔離 Windows NTFS 目錄執行正式 Store
Load/Save/hash verification，無真實 APPDATA、Binding 或 audio writes，不修改 ACL。

另有正式 Main Window integration tests，涵蓋獨立 App Review、明確 Adoption、
Close Coordination 與隔離路徑的 native Store round-trip。
Store 的 NTFS/CAS/atomic-publication 與 failure guarantees 仍以
[naming-library-store.md](naming-library-store.md) 為準；Session contract 見
[naming-session.md](naming-session.md)，Library CRUD 見 [naming-library.md](naming-library.md)。

## Integration foundation — 3B-3B2a

`ManagerTerminalNotice` 是 frozen、typed 的 Session outcome projection，包含
readonly owner ID、原 StoreResult 與 operation ID/path/kind/outcome projections。
`confirmed_committed` 只表示原 outcome 為 COMMITTED，不代表 Controller activation。
`terminal` signal 在 Session acceptance 與 Host observation 完成後才發出；duplicate/
foreign delivery 不發出新通知。`terminal_notices` 直接投影 Session 的最近 32 筆
outcomes，不增加第二套結果資料庫；unresolved reconciliation 仍由 Session 保留。
同步 submission rejection 亦提供原 NOT_COMMITTED 通知，不偽裝保存成功。

Constructor 本身不是來源證明。`owns_terminal_notice()` 核對 owner、原結果 object
identity、Session history、generation/resource path。外部 caller 必須先以 Application
Host 的 `register_template_manager()` 登記目前來源，再處理新的 confirmed SAVE。
Notification receiver 不直接使用可能是 draft 的 `host.library` activation；Application
自行背景 LOAD 並保留 dirty working text，review 後仍需明確 adoption。
UNKNOWN/stale 不會變成 COMMITTED；reconciliation 仍只讀取，不重送原 Save。

Host 的 `close_preflight(dialog=...)` 與 Dialog 的 `close_preflight()` 是無副作用的
checkpoint。Open Dialog 必須參與，否則 Host 無法知道尚未套用的 form edits。
Dialog 已關閉時，只核對 retained Host 仍可看到 pending/draft/unresolved state；
ordinary Dialog close 不封閉 Host，因此仍可獨立保留或處理既有 terminal outcomes。

`commit_naming_close()` 先為全部 participating Hosts 建立同一個短暫 reservation，
才呼叫可能同步重入的 ownership validation。取得 reservation 只操作已支援 Host
的普通欄位，不呼叫外部 predicate、不發 signal、不處理 event loop。Reservation
與永久 closing/seal 分開；期間 Host CRUD/Save/Reload 等新 admission 被拒絕。
Nested close 不會偷取或解除外層 reservation，也不會先永久關閉某個 owner。
Dialog 的 ordinary close 在 reservation 期間亦拒絕，不開 prompt、不捨棄 form/draft；
reservation 解除後恢復原有 dirty/UNKNOWN confirmation policy。

最後再以 callback-free 的 local checkpoints 核對全部 owners，之後才 sealing；
final validation 至 seal 間不執行外部 callback。任一 dirty/pending/UNKNOWN 等 veto 不會先把
其他 owner 永久 closing。Pending 只提出 cancellation；late COMMITTED 保持原 outcome。
Reservation 在正常、veto 與 exception 路徑均由 `finally` 解除，不能留下虛假的 busy。
既有 terminal callback 仍可交付結果；validation 期間的 outcome/state 變更會使
checkpoint 失效、拒絕 close，但不丟棄 COMMITTED/UNKNOWN 或 reconciliation。
已封閉 Host 的 CRUD/Save/Reload 被拒絕。明確 `allow_unresolved=True` 是 exit warning
consent，不會清除 reconciliation。Close checkpoint 只 weak-reference QObject owners/
Dialog，不新增 lifetime cycle；pending callback 仍持有 Host 到正式 terminal delivery。

正式 Main Window 已提供 Manager entry、adoption UI 與 exit enforcement。
Window 列出所有 owner，納入實際 Dialog，完成 dirty/UNKNOWN consent 後，再
取得 fresh checks 一次核對封閉；不是把 Manager Session 加入原 close-owner list。
Dialog 使用 WindowModal `open()`，關閉後釋放 Dialog，但保留 Manager/Runner 及
terminal/reconciliation。Selector 與 Manager 互斥，persisted selected ID 由 confirmed
Binding 保護，失效 context 使用 `None` 禁止刪除。Library Save 不保存 Binding，
不直接更新 Controller；App 自行 Load 後仍須明確 Adoption。Shared Alias/Cleanup
editor 已在相同 Manager 內提供；Initialize、Legacy Import、Mode/Path Switching 未加入。
詳細 Application seam 與 UI policy 見 [naming-application.md](naming-application.md)。
