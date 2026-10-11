# Template Manager Dialog — Phase 3 / Slice 3A

獨立 GUI 元件為 `music_renamer_gui.template_manager`。**尚未接入正式 Main
Window、Startup、Template Selector 或 Controller activation**。沒有 mode switching、
legacy import、Binding selection Save、Library Initialize 或 Shared Alias/Cleanup editor。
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

Unknown 關閉需明確警告確認，host 繼續保留 reconciliation。Discard 提示明確說明
只丟棄未保存的表單/草稿，不撤銷已提交文件。Adapter 在 idle 時只 weak-reference
host，避免 Qt owner 的循環引用；pending callback 則強持有 host 到結果交付。
Dialog 關閉不使 outcome 消失。未來正式 application host 必須整合 Main Window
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

這些是 standalone integration，不是正式 Template Manager/Main Window activation。
Store 的 NTFS/CAS/atomic-publication 與 failure guarantees 仍以
[naming-library-store.md](naming-library-store.md) 為準；Session contract 見
[naming-session.md](naming-session.md)，Library CRUD 見 [naming-library.md](naming-library.md)。
