# Naming Session / Background Store Bridge — internal contract

Catalog Host 與唯讀匯入 reader 透過 Session／Runner 使用明確 Library path。
建構不執行 IO。持久化契約見 [Library Store](naming-library-store.md)，
正式接線見 [Naming Catalog](naming-catalog.md)。

## Ownership / data

`NamingSession` 為 Qt-independent owner-thread coordinator；以 `get_ident()`
拒絕其他 thread 的修改。`state` 回傳 frozen `SessionState`；observations、
drafts、requests、results、diagnostics 使用 frozen models / tuples。

- `library`：Loaded、真正 Missing、Unavailable 或尚未讀取的 None。
- `library_draft`：候選 Library、來源 path、原始 base token。
- `draft_generation`：draft edit/discard 時增加；採保守的 session-wide guard。
- `pending`：唯一 immutable StoreRequest；取消是獨立 Event，不在 request 內。
- `outcomes`：最近 32 筆 terminal outcomes，含 stale writes；不持久化。
- `reconciliations`：未解決的 unknown/CAS conflicts 不因 history eviction 消失。

Persisted observations、drafts、candidate selection、Controller active config 與
in-flight media snapshot 分離。本層只管理前兩者與操作結果。

Path 透過正式 Store constructor 作 pure spelling admission；native identity 與
canonicalization 在背景 Store operation 內驗證。明確傳入 absolute Library path，
不因 session 建構讀取 APPDATA 或使用 cwd fallback。

## Explicit operations

注入 runner protocol：`submit(request, cancellation, on_result)`。開始方法回傳
StoreRequest，其中有 UUID、resource、operation、path、draft generation、candidate、
expected token 與有限非負 timeout。

| Session API | 正式 Store call |
| --- | --- |
| `load_library()` | Library Store `load()` |
| `initialize_library()` | Library Store `initialize()`，明確 Missing + revision 0 draft |
| `save_library()` | Library Store `save()`，draft 保持 base revision |

Load 不自動建立 draft、初始化或保存。只有明確的 Missing observation 與 revision 0 draft
可以初始化。Reload 不會丟棄或 rebase draft，後續 edit 保留原 base token。
Pending 時不接收新 Store operation。Pending write 禁止 draft edit/discard，
pending read 的結果須符合 draft generation 才能更新 observation。

## Completion / reconciliation

`accept_result()` 先比對完整 owned request，記錄 terminal result、釋放 pending，
再比對 draft generation/path。Foreign／duplicate result 不釋放另一操作。Stale result
不更新目前 observations/drafts，但其 confirmed write／unknown outcome 仍可查詢。

Outcome 分 `READ_ONLY`、`COMMITTED`、`NOT_COMMITTED`、`UNKNOWN`。StoreFailure
保留 code、operation、path；immutable ErrorDetail chain 保留 exception type/message、
domain code/field 與 issue repr，不攜帶可變 exception objects。
Write failure code 為 `commit_outcome_unknown` 時，result 必須是 `UNKNOWN`；
constructor 拒絕將它標為 `NOT_COMMITTED`，不自動更正或重試。

失敗保留 draft。Store structured errors 按正式 contract 分類；unexpected writer
exception 無法證明 publication 未發生時回 UNKNOWN。Read error 不冒充 Missing。
CAS conflict / unknown 阻擋同 resource/path 的下一次 write，不 blind retry。

`reconcile(operation_id)` 背景只讀原 operation 的 path。
成功結果保存於 reconciliation record；不 rebase draft。Caller 在檢視 observation
後明確 `acknowledge_reconciliation()`，必要時 discard/reapply draft，才開始新的
write。普通 Reload 不自動 acknowledgement；Reload 不能證明過去的 write ownership。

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
reconciliation state 仍保留。Main Window 協調 Catalog Host、匯入 reader 與 Dialog
的 close checkpoint，保持 event loop 至 terminal delivery。沒有 thread terminate 或
main-thread waitForDone。

## Verification / future boundary

Focused tests 涵蓋 owner thread、queued delivery、Event/barrier UI heartbeat、stale
callbacks、draft/base preservation、cancel/close harness、partial completion、CAS
與 unknown reconciliation。Native tests 使用 repository / 真實 APPDATA 外的隔離
NTFS directory；故障注入不替換實際 publication/locking。既有 multiprocess Store
tests 仍是原生跨程序 locking/CAS regression authority。

Session/Runner 本層不觸發 Scan/Rename/Undo、不增加 media BusyTask、不直接變更
Controller revision/Preview/Undo slot。Catalog Host 只套用已確認且符合目前來源的結果，
並保留合法 Undo。重新讀取不會把過往 UNKNOWN 改成 COMMITTED。
