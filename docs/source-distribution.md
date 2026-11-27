# 原始碼分發契約

本文件規定 Music Renamer 未來 Windows binary 發行的 Source 對應與交付流程。
自有程式碼採用 **GNU General Public License version 3 only**（`GPL-3.0-only`），見 [LICENSE](../LICENSE)；
第三方元件保留原授權與例外，見 [Third-party Notices](../THIRD-PARTY-NOTICES.md)。
此為流程契約，不是已完成 Source 交付或 Public Release 的證明。

## A. Scope

| 材料 | 定義與界線 |
| --- | --- |
| Repository Source | 供瀏覽／開發的版本控制內容；目前分支不必然等於某個 binary 的來源。 |
| Source archive | 與特定 binary 對應、版本固定且可取得的 Source 材料；須驗證內容與完整性。 |
| Frozen Bundle | EXE、Python／Qt runtime、plugins 等完整 One-folder payload；包含各自授權的第三方元件。 |
| Portable ZIP | 完整 Bundle 加上經確認的發行文件／通知等材料的壓縮交付；不代表設定放在程式旁。 |
| Third-party Sources／Notices | 依實際發行元件及選用條款提供的上游來源、適用修改、原授權、copyright 與 notices；不是專案根目錄 LICENSE 的替代品。 |

是否屬 Corresponding Source、System Libraries 或適用 Installation Information，須按授權及分發情境確認。
不能將 wheel、pyc、版本號或 Git SHA 單獨當成完整 Source，也不能把所有獨立第三方元件重新授權為專案 GPLv3-only。

## B. Binary／Source Version Matching

每個未來 binary 發行應保存可核對的版本／來源紀錄，至少包含：

- 專案版本及完整 application Git commit SHA。
- Packaging scripts 的版本／commit；若與 application Source 不同，分開記錄。
- 授權文件／組裝版本；不得把日後新增文件假稱為原 Bundle 建置時已包含。
- Windows 版本／架構、Python 與建置工具版本、Qt／PySide 版本等 build environment。
- 實際 dependencies／pins、取得來源與 hashes、適用 patches；不以寬鬆的 dependency range 取代實際建置版本。
- 對應的 spec／entry／runtime hooks／建置腳本及所需設定；保留可重建所需材料，不承諾位元完全可重現。
- 完整 Frozen Bundle manifest、EXE SHA-256、Portable ZIP SHA-256。
- Source archives／必要第三方材料的識別與 hashes，以及 binary–source 對應表。

Git SHA 是追溯依據，不能單獨取代 Corresponding Source 交付。
內部 POC 的既有 Source／Packaging 差異也必須保留，不可一律以 latest HEAD 冒充原始建置來源。

<a id="b1-r1-artifact-binding"></a>
## B1. R1 精確建置對應（R2A）

R2A 的唯一 runtime 配置是 R1 `internal-158-v1`。本表是既有內部 artifact 的已核對對應，不是新的 build 或對外下載承諾。

| 識別 | 已核對值／狀態 |
| --- | --- |
| 目前已提交的 R1 policy／P2 Commit | `11436a316cb95952734cd9c24f8e66037bf07a18` |
| 實際分析 artifact | R1-20261123-01／`build-01/dist/MusicRenamer`，0.5.0，158 runtime files |
| Application source HEAD | `2a7f19f254c11776259f0d93f0974960c5a5126a` |
| 建置時 Packaging | base HEAD 同上，加 `build-01/packaging-snapshot/` 未提交 inputs；逐檔 hashes 在 build-provenance.json，不冒稱 binary 已由 11436a3 重建 |
| EXE SHA-256 | `896ea7e6ab3ccc73da27087060b4caf0ca2a6dc0e6d77dfec9ffe952c964ff7c` |
| Manifest SHA-256 | `ae1e79f8b4cc9a178ed770f7e691811e189dccf7ba7b99fdc446df3d3574adfe` |
| Source archive | `build-01/source.tar`，SHA-256 `68c873c0f1ceecfdc5f64cd89777c8ee3652c4abf71a6d5e3a48ff5248533c79`，LOCAL_AVAILABLE；Git PAX Commit 可核對，Git EOL 轉換保留在 archive hash |
| 非 editable app wheel | `music_renamer_core-0.5.0-py3-none-any.whl`，SHA-256 `4399ee570bfd82fe9a3d4c6c973b31e50a4b9396ea74ffd0c033e23df6ac4179`；是 binary/package input，不取代 Source 交付 |
| 固定 build/runtime | Windows AMD64 Python 3.12.14、Qt／PySide／shiboken 6.11.2、Mutagen 1.48.1、PyInstaller 6.22.3、hooks-contrib 2026.9；完整 pins 見 requirements-build.txt |
| 驗證證據 | bundle-manifest、build-provenance、exclusions、reference-comparison、Analysis／COLLECT／PKG／PYZ TOCs；均屬本機既有 Evidence，尚未公開託管 |

`payload-reference.json` 保存的是歷史 158-file 對照；實際 R1 build 的 18 檔 hash 與歷史不同（14 PE 僅 certificate/checksum、stdlib ZIP 容器、新 EXE、兩份 metadata）。
不能把 Release Readiness 的舊 CSV hashes 或 reference hashes直接當作此 artifact 的 manifest。R2A 以新 Manifest／TOC 對照檔案與元件，158 不是完整內嵌 SBOM 的證明。

11436a3 的 P2 修復是建置終態控制，既有 EXE 尚未用它重建；R1 source.tar 單獨也沒有當時 dirty Packaging 的所有內容。
要交付這份 binary 的 build 材料，必須另含當時 snapshot、entry／spec／runtime hook、bundle_policy／payload-reference／requirements、wrapper與版本／差異說明。
若未來改用 11436a3 或更後的已提交 Packaging 建立 RC，必須為新 artifact 產生自己的 manifest／provenance／Source mapping，不修改舊證據或冒用其 smoke PASS。

| 材料 | 已有程度 | 交付／驗證狀態 |
| --- | --- | --- |
| 自有 app Source | 指定 HEAD 的完整本機 Git export／source.tar 已有 | 公開 Source archive／可取得 URL 與下載核對 PENDING；不是全部 Corresponding Source 完成 |
| 必要 build files | Repository 有正式 R1，舊 artifact 有完整 snapshot 及逐檔 hash | 必須選定實際 artifact，連同差異／取得來源與建置說明交付；公開 bundle PENDING |
| Mutagen 1.48.1 | source tag／installed source／PYZ 名稱與 COPYING 已核對 | 完整匹配 Source archive、適用修改／notices／交付 PENDING |
| Qt／PySide／shiboken／VK 6.11.2 | wheel provenance、RECORD／hash、來源版本線索已定位 | 各 retained module／plugin／translation 原文、適用分支、supplier patches、Source/build inputs PENDING |
| CPython 3.12.14 | runtime 版本／TOC、固定 upstream LICENSE 已核對 | supplier runtime build／patches、完整 Source、各 extension／內嵌函式庫 mapping PENDING |
| PyInstaller 6.22.3 | exact COPYING／exception／Apache、實際 loaders／hooks 名稱與 source headers 已有 | 依 exception／實際檔案範圍交付必要 notices／修改說明；不要求因使用 bootloader 就將全部 app 改授權；適用材料完整性 PENDING |
| JPEG／PNG／bzip2／libmpdec／bootloader zlib | 精確版文本／來源線索已核對 | 全部適用 Source／build mapping／notices 仍未齊，不以 license header 當 Source archive |
| OpenSSL／libffi／liblzma／TIFF／WebP／Unicode 等 retained components | 有已列的證據與未知，見 Notices | 無法確認的版本／provider／原 notices／Source 一律 PENDING；本輪停止該項新增文本，不猜測 |

`SOURCE_LOCATED`（URL／tag 已定位）、`LOCAL_AVAILABLE`（材料在本機）、`TEXT_VERIFIED`（指定原文核對）、
`SOURCE_COMPLETE_FOR_ARTIFACT`（完整所需材料已對應）與 `DISTRIBUTION_CLEARED`（適用義務完成）是不同狀態。
本輪只確認前三類的明列子集，後兩類未整體通過。法律適用如 Source 範圍、System Libraries／Installation Information、
LGPL 替換或重新連結條件不能由本表自動判定；疑義列 `NEEDS_LEGAL_REVIEW`。

## C. Source Delivery Strategy

1. GitHub Repository 作為一般原始碼瀏覽入口；公開網址須在實際確認後才填入，不在本文件虛構 URL 或已發布紀錄。
2. 每次 binary Release 對應版本固定、可下載的 Source archive，並提供清楚的版本／hash 對應資訊。
3. 網路分發優先按 [GPLv3 §6(d)](https://www.gnu.org/licenses/gpl-3.0.html#section6) 規劃：binary 下載處提供等價、無額外費用的 Corresponding Source 存取；若位於不同伺服器，須在 binary 旁提供清楚指引，並維持所需可用性。
4. Source 材料包含實際適用的自有程式碼、必要建置／安裝腳本、版本設定，以及依所採條款須提供的第三方完整來源、適用修改／patches、建置或重新連結材料。
5. 保留原條款、copyright、notices、版本與修改資訊；若某元件採 LGPL 分支，須另外確認其 Source／替換或重新連結等要求。不能僅因專案開源就推定全部義務已完成。
6. 發行前實際下載並核對材料的完整性與 binary 對應，確認不是只有未固定的 branch、upstream 首頁或無法取得的依賴。

GitHub 自動產生的 Source ZIP 必須檢查內容；不能直接宣稱它涵蓋全部 GPLv3 §6 義務。
某些元件需要額外 sources、patches、生成輸入、build／relink 或適用安裝資訊，具體範圍仍以條款與實際結合／分發方式確認。
目前尚未驗證完整 Source 交付；本流程不代替法律確認，也不保證只要列出來源連結便已符合條件。

## C1. R2A 授權文本與仍需補齊的材料

[第三方授權索引](../LICENSES/third-party/INDEX.md) 保留 L2B 九份原文／copyright 通知，新增 Mutagen、CPython、PyInstaller 三份完整上游原文。
共 12 份文件，其中 LLVM／PDFium 兩份是已排除 DLL 的歷史依據；十份 runtime 相關文本仍不是完整授權集合。
每份都有 source URL／version 或 revision、source hash、local hash 與全文／擷取／空白轉換說明；`TEXT_VERIFIED` 不等於公開 Binary 已獲准。

Mutagen 的 GPL-2.0-or-later、Qt／PySide／shiboken 原授權選項、VK 的 GPL-3.0-only／Commercial、PyInstaller Bootloader Exception／Apache scope 等全部保留；不以自有 GPL-3.0-only 重新授權第三方。
R1 未隨附十個 MSVC DLL、opengl32sw、qpdf／Qt6Pdf，不再以它們的舊來源缺口自動阻擋此 payload；其他 retained copies／notices／source mapping 仍要對應。
外部 Runtime 只作部署前提，未驗證缺失與恢復；如未來決定附帶 installer，須另行處理權利，不在本輪默認允許。

未完成的 Source archives／適用 patches／build inputs／instructions、各 retained 元件通知與實際版本、可下載交付與 binary 對應皆保持 PENDING。
本輪不建立 ZIP、不重新 Build、不修改 policy；文件不是完整法律 SBOM 或對外發行批准。

## C2. Portable 發行文件 Layout／組裝契約

未來的發行目錄預期如下；本輪只定義契約，不產生空白占位檔或正式封裝：

```text
MusicRenamer/
  MusicRenamer.exe
  _internal/
  README.txt
  LICENSE
  THIRD-PARTY-NOTICES.md
  LICENSES/third-party/
  build-info.json
```

158 指 runtime 檔案集合；加入必要發行文件後總數可增加，須分別記錄 runtime manifest 與完整 RC manifest，不能刪檔湊數。
README 必須有 x64／外部官方 VC++ Runtime 前提、啟動方法、APPDATA 路徑、更新保留資料方法、已知 IME 風險、診斷／支援與實際 Source 取得指引。
本輪沒有已驗證的公開 Source URL 或缺 Runtime 恢復結果，這些不能用空白模板冒充完成。

R1 spec 的內部 metadata 配置沒有收集 owned dist-info/licenses/LICENSE；其原文在 source archive 與 build evidence。
公開交付時仍必須加入根 LICENSE、必要 Third-party texts／notices 與適用 Source 指引；內部排除不是對外省略它們的許可。
組裝時應將 `LICENSES/third-party/` 放在同一相對位置，保留 Notices／INDEX／Source 文件連結，或在單獨可取得的文件集中提供等價、經驗證的對照。
若複製 Notices／INDEX 中的 docs 連結，須一併提供對應 docs（包含本 Source 契約），不能發出失效連結。

build-info 至少需填入實際 app HEAD、Packaging Commit／snapshot hashes、licensing files 版本／hashes、package version、Python／Qt／Mutagen／PyInstaller／hooks、
EXE／runtime manifest／Source archives／完整 RC manifest hashes、功能驗收與 release gate 狀態。組裝 ZIP 後另算 ZIP 自身 SHA-256，不把 ZIP hash 循環寫入 ZIP 內來宣稱自我一致。

不得隨附 APPDATA、Catalog／GUI settings、合成媒體、Build venv、私人 PATH／帳號、原始 logs／Crash Dump。
build-provenance.json 是內部來源證據，含機器路徑；對外 build-info 應只取必要版本／hash，公開前另核對隱私，不直接整檔複製。
必要文件、license、Source 取得位置或 hash 不完整時，公開 Binary 檢查為 BLOCKED；不建立空文件、不以 TODO／PENDING 文字替代交付完成。

## D. Update／Rollback

- 新版本以新的程式目錄部署完整 Bundle；不將不同版本的 DLL、Qt plugins 或 `_internal` 內容混搭。
- Portable ZIP 不等於 Portable Settings。正式 GUI 的 Catalog 仍使用 `%APPDATA%\Music Renamer\naming-settings.json`；GUI／Extraction 設定為 `%APPDATA%\Music Renamer\settings.json`。
- 底層 Shared Store 的預設路徑為 `%APPDATA%\Music Naming\naming-settings.json`；正式 GUI 明確選用 Renamer-owned Catalog。此路徑紀錄不表示跨工具 Shared Store E2E 已通過。
- 解壓新版本不應覆寫、重設或隨附正式 APPDATA／Catalog；使用者資料不放入發行 payload。
- 舊版／新版共用 Catalog／Store 的 schema、讀寫與並行相容性必須獨立驗證，不得靜默遷移或覆寫未知資料。
- 回退舊版 EXE 不代表可安全讀取新版資料格式；未確認相容性時不得承諾可直接回退，應先制定另行驗證的資料保留／恢復方案。

## E. Release Gate

下列條件須針對實際發行版本確認，不以歷史 Core 測試或開發機 smoke 代替：

- 自有程式碼授權與所需正式標示、第三方適用條款／原 notices／License texts 均已閉合。
- 第三方 Source availability、適用修改與必要材料均可取得；Pending／Unknown 不標為合規完成。
- 完整 binary／source 版本對應、manifest、hashes 及實際下載核對。
- 該 Frozen payload 的必要功能／資料安全 acceptance；改變 runtime 或裁剪後不能直接沿用舊 Bundle 的 PASS。
- 乾淨 Windows、無 Python／checkout 的執行驗證。
- 已知 Qt／IME 原生崩潰與其他未驗證風險的發布評估；Public Stable 需有可信修復或經驗證的控制方式及相應驗收。

<a id="release-blocking-checklist"></a>
### Release blocking checklist（R1／R2A）

只依 retained payload 排序。P0 是已確認的必要授權／交付缺口；P1 是需閉合的具體證據或部署／資料安全 gate；P2 依支援承諾排程，並非所有 Unknown 都推定違法。
「公開自有 Source」指不隨附第三方 binary／sources 的 Repository 展示；若實際夾帶第三方或以不同組合散布，須重新確認條件。

| Component／Requirement | Current evidence | Missing evidence | Severity | Required next action | 阻擋公開 Binary | 阻擋公開自有 Source |
| --- | --- | --- | --- | --- | --- | --- |
| [ ] Retained Qt／PySide／shiboken／VK | R1 TOC／版本／license 選項線索；VK 保留 | 全部適用原文／notices、Source／patches／分支對應 | P0 | 依現有矩陣補交付；法律分支疑義 NEEDS_LEGAL_REVIEW | 是 | 非自動；實際夾帶／組合時檢查 |
| [ ] Mutagen 1.48.1 | GPL-2.0-or-later／COPYING 已 TEXT_VERIFIED，PYZ 48 modules | 完整匹配 Source、各檔 notices／適用修改與取得方式 | P0 | 固定 source archive／原 notices、GPLv3 結合交付對應 | 是 | 非自動；保留 GPL 與依賴告知，不將第三方改標自有 |
| [ ] Retained Python／PyInstaller／codecs | upstream LICENSE／COPYING 與 L2B 子集已有 | supplier runtime、nested notices／適用 source 材料未齊 | P0（已知必要交付） | 收集精確原文與實際適用交付；保留 exception | 是 | 非自動；若隨 Source 再分發相關材料需原條件 |
| [ ] libffi／liblzma／TIFF／WebP／Unicode／OpenSSL mapping | 既有版本線索／binary identity | 部分精確版本、provider、notice 或 Source 對應 PENDING | P1（證據閉合） | 只補 retained occurrence；無法確認則該項停止，NEEDS_LEGAL_REVIEW 僅用法律疑義 | 相關義務未閉合前是 | 非自動，不猜成已有授權衝突 |
| [ ] Binary–Source／build 材料 | B1 的 app archive／wheel／Packaging snapshot hashes 已有 | release Source archive、必要 inputs／patches／說明及可下載對應 | P0 | 綁定實際 artifact、交付並實際下載核對；不只列 SHA | 是 | 自有 Source 須提供其實際內容與授權；不必先通過 Binary smoke |
| [ ] Source／Notices 公開範圍 | 自有 GPL-3.0-only，第三方邊界已記錄 | 發行內容／敏感資料與歷史檢查、實際 URL、權利／授權確認 | P1 | 公開前確認內容與授權範圍；必要法律疑義另行確認 | 是 | 是，實際公開操作須另行授權 |
| [ ] Clean Windows／外部 Runtime | 既有開發主機 startup PASS | 乾淨 x64 無 Python／checkout、自然 Runtime 狀態／恢復 | P1（部署 gate） | 現成隔離環境另授權驗證；不改主機製造缺失 | 是（本專案 gate） | 否 |
| [ ] 新 R1 Frozen 資料安全 | R1 8/8 startup 歷史 smoke | 本 artifact 完整 Rename／Undo／必要 Store 驗收 | P1（功能 gate） | 限合成副本另授權驗收，不能移植 171-file PASS | 是（本專案 gate） | 否 |
| [ ] Qt／IME Stack Overflow | WER 0xC00000FD、調查與正常 Probe；仍 Unresolved | 可信修復或已驗證控制；Preview 風險決策 | P1（穩定性） | Preview 前明確風險決策／限制；Stable 前可信修復或已驗證控制及回歸 | Stable 是；Preview 需決策且仍須其他 gate | 否，應揭露已知問題 |
| [ ] 支援環境／DPI／Accessibility | 有限定 UX 人工／原生觀測 | 完整承諾範圍未驗證 | P2 | 先定支援承諾，再補必要環境案例 | 視承諾，不一律 P0 | 否 |
| [ ] Portable 文件／RC 完整性 | C2 layout／R1 runtime Manifest 已有 | 完整 README、license／Source 文件、build-info、RC manifest／ZIP hash | P1 | 必要材料齊後另授權組裝與解壓 hash 檢查 | 是 | ZIP 檢查不阻擋純 Source 展示 |

不再開啟 Qt PDF／Mesa／MSVC 排除 POC。對已排除 artifacts 保留歷史索引，不要求先完成其全部來源研究才能處理本 payload。

授權文件狀態（R2A）：

| 項目 | 狀態／限制 |
| --- | --- |
| 自有程式碼授權 | 已選定 GPL-3.0-only；法定 copyright 標示名稱未提供，本輪不猜補。 |
| Full third-party compliance | **NOT_VERIFIED**；見根目錄 notices 的 Pending verification。 |
| 完整 Corresponding Source 交付 | **NOT_VERIFIED**；已有精確內部 app archive／build materials 對應與 12 份文本；完整 retained third-party／公開交付仍未齊。 |
| Frozen acceptance | 既有內部 POC 曾完成限定範圍 smoke／2A／2B，屬歷史驗證；R1 新產物只有 8/8 startup smoke，未驗證完整 Rename／Undo，不跨 payload 移植 PASS。 |
| Clean Windows | **NOT_VERIFIED**。 |
| Qt／IME Native Stack Overflow | **Unresolved**；既有正常 Probe 不代表原始崩潰已修復。 |
| Public Stable Release | **尚未簽核**；目前尚未提供正式 Public Stable ZIP。 |

現有 One-folder POC 是內部測試產物。新增授權文件不會自動將它變成可對外分發的 Portable ZIP，亦不更新既有 Bundle 內容。

## F. Authorization

此文件只是未來流程約定，不授權 Codex 自行建立 GitHub Release、上傳 ZIP、推送 Commit、建立 Tag、變更公開狀態或進行任何發布。
實際組裝、Build、依賴／Bundle 調整、GUI／媒體驗收及 Git 寫入操作均須另行授權；不因本契約存在而自動開始。
