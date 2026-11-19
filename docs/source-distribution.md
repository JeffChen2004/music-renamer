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

## C1. L2B 授權文本子集與 L2C 缺口

已收錄文件見 [第三方授權索引](../LICENSES/third-party/INDEX.md)：七個元件、九份原文／copyright 通知，
包括完整複製檔、libmpdec／bootloader zlib 的完整授權註解擷取，以及有明確空白正規化紀錄的 bzip2 文本。
索引逐檔列出來源 URL／revision、來源快照與收錄檔的 SHA-256、範圍／轉換及未完成義務；
`License text verified` 或 `Partially verified` 都不等於 Distribution compliant。

完整 Source archives、patches、build inputs／instructions、binary–source 對應與適用 relink／replacement 材料仍未交付。
L2C 尚須處理 MSVC 發行者權利鏈、Mesa composite provenance／notices、PDFium nested dependencies／wheel build flags，
以及 TIFF／WebP／libffi／liblzma 等未證實的實際版本；不得將上游 default 改標為 binary 已確認。
正式發布前須核對該 payload 的實際元件、每份文本與 hash、缺失通知、可取得的完整適用 Source 材料及權利證據。
本次文件新增不修改既有 POC Bundle，不宣稱完整法律 SBOM、所有 GPL／LGPL 義務已履行或可直接公開 Portable ZIP。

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

授權文件狀態（L1／L2B）：

| 項目 | 狀態／限制 |
| --- | --- |
| 自有程式碼授權 | 已選定 GPL-3.0-only；法定 copyright 標示名稱未提供，本輪不猜補。 |
| Full third-party compliance | **NOT_VERIFIED**；見根目錄 notices 的 Pending verification。 |
| 完整 Corresponding Source 交付 | **NOT_VERIFIED**；目前只有契約與授權文本子集，未產生／驗證完整發行材料。 |
| Frozen acceptance | 既有內部 POC 曾完成限定範圍 smoke／2A／2B，屬歷史驗證；L1 未重跑，也不擴大為完整平台簽核。 |
| Clean Windows | **NOT_VERIFIED**。 |
| Qt／IME Native Stack Overflow | **Unresolved**；既有正常 Probe 不代表原始崩潰已修復。 |
| Public Stable Release | **尚未簽核**；目前尚未提供正式 Public Stable ZIP。 |

現有 One-folder POC 是內部測試產物。新增授權文件不會自動將它變成可對外分發的 Portable ZIP，亦不更新既有 Bundle 內容。

## F. Authorization

此文件只是未來流程約定，不授權 Codex 自行建立 GitHub Release、上傳 ZIP、推送 Commit、建立 Tag、變更公開狀態或進行任何發布。
實際組裝、Build、依賴／Bundle 調整、GUI／媒體驗收及 Git 寫入操作均須另行授權；不因本契約存在而自動開始。
