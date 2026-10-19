# Naming Session / Background Store Bridge — internal contract

Phase 3 Slice 2 最初提供獨立的 `naming_session.py` 與 `naming_store_runner.py`。
Slice 3B-2 已透過 [Application Host](naming-application.md) 接入 application startup、
Controller 與 Main Window；Template Manager 入口亦已接線，三分頁共用的 Library draft
經 Manager Save → Application-owned Review → explicit Adoption，詳見
[Template Manager](template-manager.md)。Import／建立 session／runner 本身不讀寫設定、
不建立 APPDATA、不啟用 shared mode。

權威持久化契約仍是 [Library](naming-library.md)、
[Library Store](naming-library-store.md) 與 [Binding](naming-binding.md)。
本層不實作 JSON、validation、CAS、locking、Windows path canonicalization，
也不變更 schema 或現有媒體流程。

## Ownership / data

`NamingSession` 為 Qt-independent owner-thread coordinator；以 `get_ident()`
拒絕其他 thread 的修改。`state` 回傳 frozen `SessionState`；observations、
drafts、requests、results、diagnostics 使用 frozen models / tuples。

- `library` / `binding`：Loaded、真正 Missing、Unavailable 或尚未讀取的 None。
- `library_draft`：候選 Library、來源 path、原始 base token。
- `binding_draft`：候選 Binding、原始 Loaded／Missing observation。
- `binding_generation`：每次明確變更 Binding intent 時增加。
- `draft_generation`：draft edit/discard 時增加；採保守的 session-wide guard。
- `pending`：唯一 immutable StoreRequest；取消是獨立 Event，不在 request 內。
- `outcomes`：最近 32 筆 terminal outcomes，含 stale writes；不持久化。
- `reconciliations`：未解決的 unknown/CAS conflicts 不因 history eviction 消失。

Persisted observations、drafts、candidate selection、Controller active config 與
in-flight media snapshot 分離。本層只管理前兩者及 candidate template resolution。

Path 透過正式 Store constructor 作 pure spelling admission；native identity 與
canonicalization 在背景 Store operation 內驗證。明確傳入 absolute Binding path，
不因 session 建構讀取 APPDATA 或使用 cwd fallback。

## Explicit operations

注入 runner protocol：`submit(request, cancellation, on_result)`。開始方法回傳
StoreRequest，其中有 UUID、resource、operation、path、generations、candidate、
expected token／Missing observation 與有限非負 timeout。

| Session API | 正式 Store call |
| --- | --- |
| `load_library()` / `reload(Resource.LIBRARY)` | Library Store `load()` |
| `initialize_library()` | Library Store `initialize()`，明確 Missing + revision 0 draft |
| `save_library()` | Library Store `save()`，draft 保持 base revision |
| `load_binding()` / `reload(Resource.BINDING)` | Binding Store `load()` |
| `save_binding()` | Binding Store `save()`，Loaded token 或明確 Missing observation |

Load 不自動建立 draft、選取 Binding、初始化或 Save。Caller 明確以
`set_binding_draft(loaded.binding)` 設定候選 mode/path/selection，不代表 GUI activation。
初次讀取為 Missing 時，可明確建立 Library draft 再 Initialize；不能因 Load
failure 使用空 Library。Binding draft 必須具有正式 Load observation 才能保存。

Draft 已存在時，後續 edit 保持原 base。Reload 成功只更新 observations，不丟棄
或 rebase draft。若 draft 在第一次 Load 前建立而沒有 base，必須明確
`discard_draft()` 後再建立，不能默默附加新 token。Path 切換保留舊 Library draft
及其 path/token；不同 path 的 draft 不能 Save 到新 path，須先明確處理／discard。

Single-flight：pending 時新操作報 busy，沒有無界 queue／retry。Pending write
禁止相關 resource 的 draft edit/discard；另一 resource 的 intent 仍可改變，
completion 因而可能 stale。Store 負責 committed revision，不由 caller 遞增。

## Completion / reconciliation

`accept_result()` 先比對完整 owned request，記錄 terminal result、釋放 pending，
再比對 generations/path。Foreign／duplicate result 不釋放另一操作。Stale result
不更新目前 observations/drafts，但其 confirmed write／unknown outcome 仍可查詢。

Outcome 分 `READ_ONLY`、`COMMITTED`、`NOT_COMMITTED`、`UNKNOWN`。StoreFailure
保留 code、operation、path；immutable ErrorDetail chain 保留 exception type/message、
domain code/field 與 issue repr，不攜帶可變 exception objects。
Write failure code 為 `commit_outcome_unknown` 時，result 必須是 `UNKNOWN`；
constructor 拒絕將它標為 `NOT_COMMITTED`，不自動更正或重試。

失敗保留 draft。Store structured errors 按正式 contract 分類；unexpected writer
exception 無法證明 publication 未發生時回 UNKNOWN。Read error 不冒充 Missing。
CAS conflict / unknown 阻擋同 resource/path 的下一次 write，不 blind retry。

`reconcile(operation_id)` 背景只讀原 operation 的 path，即使已切換 path。
成功結果保存於 reconciliation record；不 rebase draft。Caller 在檢視 observation
後明確 `acknowledge_reconciliation()`，必要時 discard/reapply draft，才開始新的
write。普通 Reload 不自動 acknowledgement；Reload 不能證明過去的 write ownership。

Library／Binding 獨立保存，每次結果各自記錄；沒有 save_all、跨檔案 atomicity、
自動補償、active config fallback 或 activation。

## Qt / cancellation / lifetime

`ThreadPoolStoreRunner` 在 QApplication main thread 建構／submit。背景 QRunnable
只呼叫正式 Stores；QObject slot 以明確 QueuedConnection 在 main thread 交付。
QThreadPool 維持一條 worker thread。第一筆 dispatch 使用 `tryStart`；確認前一筆
terminal outcome 已交付後，若原 QRunnable 尚未退出，可透過 `start` 交接一筆
successor。它保持 active ownership，其他 submit 仍報 busy，因此最多一筆等待的
successor；pool 在原 runnable 返回後才執行它，不重疊 Store IO。不使用 timer、
sleep、retry 或增加 thread concurrency。Terminal outcome 不等同 runnable 已退出；
等待中的 successor 仍是 pending，可取消，不能當作已執行或已提交。

SubmissionRejected 表示確認尚未啟動，coordinator 記錄失敗並清除 pending。
未知 dispatch exception 不假裝未啟動：提出 cancellation 並保留 ownership，等待
terminal result。若 runtime 根本無法再交付 completion，close policy 仍拒絕關閉；
不提供 unsafe force-detach／retry。

Runner 保留 active runnable，pending runner 另有 process-local lifetime retention。
不能 parent 到短命 dialog 或在等待 IO 時手動 delete runner；future host 必須讓
application/event loop 持續到 terminal delivery。Callback exception 不轉成 Store
failure：`last_result` / `delivery_failure` 可供 caller 明確重新交付到 session；
不自動 retry 寫入。

`cancel()` / `request_close()` 只設定 Event；pending 不立刻結束。Write 的取消與
提交結論由 Store 決定，不在成功 publication 後用 Event 改寫結果。Load 無 native
interrupt API，只能 dispatch 前／讀完後檢查；`cancelled_read` 不聲稱中斷了 native IO。
本層沒有 publication-stage telemetry。

`request_close()` pending 時回 False 並提出取消；terminal 後回 True，unknown
reconciliation state 仍保留。Slice 2 提供的是 nonblocking policy API；Slice 3B-2
已透過 Application Host 接入正式 Main Window closeEvent 的 pending close guard，
詳見 [Naming Application](naming-application.md)。Template Manager 的 Main Window
入口與 multi-owner close 已接線；live Dialog 的跨頁 dirty/checkpoint 亦參與核對。
沒有 thread terminate 或 main-thread waitForDone。

## Verification / future boundary

Focused tests 涵蓋 owner thread、queued delivery、Event/barrier UI heartbeat、stale
callbacks、draft/base preservation、cancel/close harness、partial completion、CAS
與 unknown reconciliation。Native tests 使用 repository / 真實 APPDATA 外的隔離
NTFS directory；故障注入不替換實際 publication/locking。既有 multiprocess Store
tests 仍是原生跨程序 locking/CAS regression authority。

Session/Runner 本層不觸發 Scan/Rename/Undo、不增加 media BusyTask、不直接變更
Controller revision/Preview/Undo slot。上層 Application Host 已提供 confirmed-source
Review 與 explicit Adoption：完整配置驗證後主執行緒一次套用、失效舊 plan/preflight、
保留合法 Undo，後續新 Scan 仍走 readiness gate；不將 Library Save 自動視為 activation。
