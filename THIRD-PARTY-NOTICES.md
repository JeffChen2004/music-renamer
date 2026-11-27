# Third-party Notices

本文件以 **R1 internal-158-v1** 為唯一目前目標；不是歷史 171-file Bundle 的隨附元件清單。
目前 R1 Policy Commit 為 `11436a316cb95952734cd9c24f8e66037bf07a18`；本輪文件未提交，並未加入既有 Bundle。
實際核對的 R1 build-01 是 2026-11-23 的 0.5.0 內部產物：EXE SHA-256
`896ea7e6ab3ccc73da27087060b4caf0ca2a6dc0e6d77dfec9ffe952c964ff7c`，158-file Manifest SHA-256
`ae1e79f8b4cc9a178ed770f7e691811e189dccf7ba7b99fdc446df3d3574adfe`。
其 application source HEAD 為 `2a7f19f254c11776259f0d93f0974960c5a5126a`，Packaging 是當時的未提交 snapshot，
不是由較新的 R1 Commit 重新建置；見 [Binary–Source 對應](docs/source-distribution.md#b1-r1-artifact-binding)。

本文件是已確認證據與仍需完成的交付索引，不是完整法律 SBOM、所有 License texts／Notices 或 Corresponding Source 已交付的聲明。
`VERIFIED`／`License text verified` 只適用明列的文字、版本或來源範圍；整體分發義務未閉合者保持 `PENDING`。
固定依賴見 [requirements-build.txt](packaging/windows/requirements-build.txt)，配置參考見 [payload-reference.json](packaging/windows/payload-reference.json)；
後者是歷史 reference，不能把其 hashes 當作 R1 新建置 hashes。
Music Renamer 自有程式碼的 `GPL-3.0-only` 聲明不取代第三方原授權、copyright、notice 或例外。
下列「已確認」指證據已確認；「Pending verification」指尚缺的來源、通知或分發義務，不能當成已完成。
Source 交付與發行條件見 [原始碼分發契約](docs/source-distribution.md)。

本地原文、官方來源 revision、SHA-256、收錄範圍及轉換紀錄見 [第三方授權索引](LICENSES/third-party/INDEX.md)。
`License text verified` 表示指定文本已核對，不是 Distribution compliant；
`Partially verified` 表示僅有基礎文本，composite／nested notices 或 Source 對應仍不完整；
`Pending verification` 表示證據不足；`Not applicable` 只用於已確認不在本 payload 的項目。

## R1 實際 Payload 與非 Payload 邊界

實際 Manifest 與 `COLLECT-00.toc` 的 158 個目的地一致；下表是實體載體分類，不等於全部內嵌程式碼已完整識別。

| 實體分類 | 檔案數 | 已確認版本／範圍 |
| --- | ---: | --- |
| MusicRenamer.exe | 1 | app 0.5.0；包含 PYZ、loader／hooks／bootloader 等多個授權元件 |
| CPython runtime／stdlib／extensions | 13 | Python 3.12.14；個別內嵌函式庫版本分開確認 |
| libcrypto-3-x64.dll | 1 | PE 3.5.8.0；不是另有 libssl.dll |
| libffi-8.dll | 1 | ABI 8，精確來源版本 PENDING |
| music_renamer_core-0.5.0.dist-info | 6 | 專案 metadata，非六個第三方套件 |
| PySide6 bindings | 5 | 6.11.2 |
| shiboken6 bindings | 2 | 6.11.2 |
| 其他 Qt libraries／plugins | 31 | Qt 6.11.2；模組與內嵌 third parties 條款分開 |
| Qt Virtual Keyboard library／plugin | 2 | 6.11.2，仍保留 |
| Qt translations | 96 | 6.11.2 wheel；各資源原通知範圍 PENDING |
| **合計** | **158** | 原 Manifest 的 path／size／SHA-256 為準 |

R1 `PYZ-00.toc` 確認 Mutagen 48 modules、PySide6 3 modules、shiboken6 1 module、`_pyi_rth_utils` 2 modules；
這些嵌入 EXE，不另加到 158 個實體檔案數。`PKG-00.toc` 另有 `struct`、`pyimod01_archive`、`pyimod02_importers`、
`pyimod03_ctypes`、`pyimod04_pywin32`、`pyiboot01_bootstrap`、`pyi_rth_inspect`、`pyi_rth_pyside6`，
以及本專案的 entry／runtime_diagnostics。bootloader／stdlib／DLL 內嵌 code 的完整授權集合仍 PENDING；不得因 TOC module 名稱數量已知就宣稱完整。

build、pip、setuptools、wheel、altgraph、packaging、pefile、pyproject_hooks、colorama、pywin32-ctypes、hooks-contrib 是既有建置環境材料；
沒有因出現在 pins 就全部當成隨附 runtime。PyInstaller 必須分為 build tool 與實際出貨的 bootloader／loader／hooks，不能整項當 build-only。
依既有與 R1 TOC 對照，Tcl/Tk、SQLite、獨立 libssl、vc_redist installer、QtWebEngine browser 不在目標；不以建置主機存在與否推定出貨。

## Mutagen

- **Component／Version：** Mutagen 1.48.1；Core 實際 import MP4／OggOpus metadata reader，R1 EXE 的 PYZ 收集了 48 個 Mutagen modules。
- **License：** 原始授權為 `GPL-2.0-or-later`。本專案的 GPLv3-only 結合路線使用其允許的 GPLv3 選項；不將 Mutagen 的原始授權重新標成 `GPL-3.0-only`。
- **Source／Provenance：** 已安裝 1.48.1 METADATA、COPYING、build TOC；[上游 1.48.1 原始碼與授權宣告](https://github.com/quodlibet/mutagen/blob/release-1.48.1/mutagen/__init__.py)、[COPYING](https://github.com/quodlibet/mutagen/blob/release-1.48.1/COPYING)。
- **Copyright／Notices：** 上述 `mutagen/__init__.py` 記載 `Copyright (C) 2005 Michael Urman`；這是已核對的單檔標示，不是全部作者清單。須保留各來源檔的其他原始標示及 COPYING。
- **Verification status：** 版本與 GPL-2.0-or-later 已確認。
- **Local text：** [Mutagen 1.48.1 COPYING 全文](LICENSES/third-party/Mutagen-1.48.1-COPYING.txt) 已核對；COPYING 為 GPLv2 全文，`or-later` 選項來自原 source header，不能只看全文封面改成 GPL-2.0-only。
- **Outstanding obligations：** **PENDING**：完整分發 notices、對應該 binary 的 Source、是否有適用修改及取得方式；目前連結供核對，不聲稱已交付完整 Source。

## PySide6／Qt／shiboken6

- **Component／Version：** PySide6、PySide6_Essentials、PySide6_Addons、shiboken6 均為 6.11.2；已驗證 Qt runtime 為 6.11.2。
- **License：** 這些 Python packages 的 metadata 列出 `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`。個別 Qt 模組、plugin、翻譯及內嵌第三方可能不同，不能把整個 Qt runtime 概括為 LGPL 或單一 GPL 條款。
- **GPLv3 路線：** 僅對逐項證實允許 GPLv3 的 covered code 使用該選項，保留原授權選項及 notices。若某項採 LGPL 分支，仍須履行其適用通知、Source、重新連結／替換等義務，不能因專案開源就略過。
- **Source／Provenance：** 實際 wheel METADATA／RECORD、來源 SHA-256 及 Bundle manifest；[Qt for Python licensing](https://doc.qt.io/qtforpython-6/licenses.html)、[Qt 6.11.2 Core 原始檔授權示例](https://github.com/qt/qtbase/blob/v6.11.2/src/corelib/kernel/qobject.h)。一般說明頁不作精確 binary 版本證明。
- **Copyright／Notices：** 已核對 `PySide6/support/deprecated.py` 的 `Copyright (C) 2022 The Qt Company Ltd.`；其他檔案有各自標示，完整集合 **Pending verification**，不得只用此單檔代替。
- **Verification status：** package 版本、metadata 授權選項與 wheel 來源對照已確認；逐元件選項及完整第三方 attribution 尚未全部確認。
- **Outstanding obligations：** **Pending verification**：每個發行元件的適用 license branch、原始條款／notices、exact Source／patches／必要建置材料，以及選 LGPL 路線時的替換或重新連結條件。
- **Commercial：** 商業授權是另一路權利；wheel 中存在商業 license 文件不代表本專案已取得商業授權。

### Qt Virtual Keyboard

- **Component／Version：** Qt Virtual Keyboard 6.11.2；R1 保留 `Qt6VirtualKeyboard.dll` 及 `platforminputcontexts/qtvirtualkeyboardplugin.dll`。
- **License：** `LicenseRef-Qt-Commercial OR GPL-3.0-only`，不是泛稱 LGPL。本專案的 GPLv3 路線可使用其 GPLv3-only 選項；未聲稱取得 Commercial 權利。
- **Source／Provenance：** 實際 wheel RECORD／PE dependency 證據；[6.11.2 上游原始檔](https://github.com/qt/qtvirtualkeyboard/blob/v6.11.2/src/virtualkeyboard/qvirtualkeyboardinputcontext.h)。
- **Copyright／Notices：** 該上游原始檔記載 `Copyright (C) 2016 The Qt Company Ltd.`；完整模組及其第三方 notices 仍須保留，單檔標示不是完整通知集合。
- **Verification status：** 版本、收集鏈與上述授權選項已確認；它是可選 plugin 的相依元件／裁剪候選，不是已驗證可安全刪除的檔案。
- **Outstanding obligations：** **Pending verification**：精確 module Source、plugin Source、適用修改與完整 notices。本輪保留既有 Bundle，不修改輸入流程、不裁剪；與 Windows 原生 IME 為不同可選路徑，不表示原生崩潰已修復。

## Python Runtime

- **Component／Version：** CPython 3.12.14，含 interpreter DLL、stdlib、base_library.zip 與收集的 extensions。
- **License：** PSF License Version 2／Python 歷史授權及個別第三方條款；不是把 Python 改成 Music Renamer 的 GPLv3-only。
- **Source／Provenance：** 已驗證 runtime 版本、TOC 來源及本機 runtime LICENSE.txt；[CPython v3.12.14 LICENSE](https://github.com/python/cpython/blob/v3.12.14/LICENSE)。本機 runtime 的完整 build／patch provenance 仍須核對。
- **Copyright／Notices：** PSF 及歷史權利人的標示見完整 Python LICENSE；本文件不截取或猜補年份，也不能用 PSF 名稱代替全部條款。
- **Verification status：** runtime 版本與主要授權來源已確認。
- **Local text：** [CPython v3.12.14 LICENSE 全文](LICENSES/third-party/CPython-3.12.14-LICENSE.txt) 已核對；包含 PSF／歷史條款，不是 extensions／vendor 全部附加通知的替代品。
- **Outstanding obligations：** **PENDING**：supplier runtime 的精確 build／patches、其他必要 notices、extensions 中實際內嵌元件的精確版本及各自通知。
  本輪已獨立收錄 bzip2／libmpdec 的原文，見下方子集；這不完成 Python 全部條款／extensions／Windows runtime 權利。

## PyInstaller

- **Component／Version：** PyInstaller 6.22.3；實際分發部分包括 bootloader、runtime hooks 與 helpers，不將所有 build-only dependencies 自動列為 runtime。
- **License：** bootloader 為 `GPL-2.0-or-later WITH Bootloader-exception`；已核對的 `pyi_rth_pyside6`、`_pyi_rth_utils` 等 runtime code 為 `Apache-2.0`，須按實際檔案分別處理。
- **Source／Provenance：** 已安裝來源 headers／build TOC；[6.22.3 COPYING.txt](https://github.com/pyinstaller/pyinstaller/blob/v6.22.3/COPYING.txt)、[官方 exception 說明](https://pyinstaller.org/en/stable/license.html)。
- **Local text：** [PyInstaller 6.22.3 COPYING 全文](LICENSES/third-party/PyInstaller-6.22.3-COPYING.txt) 已核對，完整保留 GPL、Bootloader Exception 與 Apache-2.0 及其檔案範圍說明；不是取消 exception 或宣稱應用程式必須改授權。
- **Copyright／Notices：** 已核對 `pyi_rth_inspect.py`／`pyi_rth_pyside6.py` 的 `Copyright (c) 2021-2023, PyInstaller Development Team.`，及 `_pyi_rth_utils/__init__.py` 的 2023 年團隊標示；仍須保留其他實際檔案適用 notices。
- **Verification status：** 工具版本、bootloader exception 及上述 runtime headers 已確認。
- **Outstanding obligations：** **Pending verification**：實際發行 runtime code 的通知／條款整理與修改狀態。bootloader exception 不免除 Mutagen、Qt 或其他第三方義務；也不表示必須因使用 PyInstaller 而將所有元件改授權。

## Retained Runtime — 已核對的授權文本子集

以下版本由實際 POC binary 識別與對應官方來源交叉核對，未使用上游 default 代替 binary 版本。
原始法律內容只收錄於各自文本；copyright、附帶條款與 disclaimers 均保留，索引記錄全文複製或完整區塊擷取方式。

| Component／Version | 原授權／本地文件 | Copyright／Notices 與適用範圍 | Status／未完成事項 |
| --- | --- | --- | --- |
| libjpeg-turbo 3.2.0 | IJG AND BSD-3-Clause（依原文件適用範圍）；[LICENSE](LICENSES/third-party/libjpeg-turbo-3.2.0-LICENSE.txt)、[IJG](LICENSES/third-party/libjpeg-turbo-3.2.0-ijg-license.txt)、[COPYRIGHT](LICENSES/third-party/libjpeg-turbo-3.2.0-COPYRIGHT.txt) | 三份原文完整保留各作者／年份；[IJG executable acknowledgement](LICENSES/third-party/INDEX.md#ijg-executable-documentation-acknowledgement) 已記錄，不宣稱此第三方為自有程式碼 | **License text verified**；完整 source archive／build provenance／整體發行義務仍 **Pending verification** |
| libpng 1.6.58 | Libpng AND libpng-2.0；[完整 LICENSE](LICENSES/third-party/libpng-1.6.58-LICENSE.txt) | 原 PNG Reference Library 及各作者 copyright／條件／disclaimer 見全文，未以摘要代替 | **License text verified**；R1 QtGui 的 build／Source mapping 未因此完成；已排除的 PDF 副本另列歷史，不當成本次出貨 |
| bzip2/libbzip2 1.0.8 | bzip2-1.0.6 license 家族，保留 1.0.8 所附 [LICENSE](LICENSES/third-party/bzip2-1.0.8-LICENSE.txt) | Julian R Seward 1996–2019 及原四項條件／disclaimer；文件致謝在原條款為 appreciated，非本專案新增強制條件 | **License text verified**；僅空白正規化，差異與 hash 見索引；完整 Source／runtime provenance 交付仍 Pending |
| libmpdec 2.5.1 | BSD-2-Clause；[完整原始授權 header](LICENSES/third-party/libmpdec-2.5.1-LICENSE.txt) | 原 Stefan Krah 2008–2020 copyright、兩項條件及 disclaimer 保留；從固定 CPython source header 擷取，非整份 source | **License text verified**；完整 Source archive／build inputs 尚未交付 |
| PyInstaller bootloader zlib 1.3.2 | Zlib；[完整原始授權 header](LICENSES/third-party/pyinstaller-bootloader-zlib-1.3.2-LICENSE.txt) | Jean-loup Gailly／Mark Adler 1995–2026 原標示及條款保留；這是 Frozen EXE 內嵌 runtime，非僅 build-only；不受 bootloader exception 豁免 | **License text verified**；不清掉其他 Qt／Python zlib 副本義務，Source／build 材料仍未完整交付 |

### R2A 新增完整原文（不是完整 Source 交付）

| 元件／版本 | 本地原文 | 已核對的範圍 | 仍 PENDING |
| --- | --- | --- | --- |
| Mutagen 1.48.1 | [COPYING](LICENSES/third-party/Mutagen-1.48.1-COPYING.txt) | 官方 release tag 與 installed wheel 的原文 bytes 相同；保留原 GPL-2.0-or-later 宣告 | 其他 source 檔 notices、完整版本 Source／修改／交付 |
| CPython 3.12.14 | [LICENSE](LICENSES/third-party/CPython-3.12.14-LICENSE.txt) | 官方固定 tag 的完整 PSF／歷史原文 | supplier build／patches、extensions 各自條款及 source mapping |
| PyInstaller 6.22.3 | [COPYING](LICENSES/third-party/PyInstaller-6.22.3-COPYING.txt) | 官方 tag 與 installed distribution 原文相同；本地僅明示空白正規化，完整 exception／Apache 文字保留 | 實際 embedded files 全部 notices／修改狀態與適用材料 |

來源 URL、source／local hashes 與轉換詳見 [INDEX](LICENSES/third-party/INDEX.md)。原文的 copyright 以全文為準，不以本表單一作者代替全部。
PyInstaller 的 exception 允許對適用 bootloader／loader 組合採用其他授權，不因此要求應用程式一律採 GPL，
也不豁免 Mutagen、Qt 或 Apache runtime hooks 自己的義務。商業／LGPL／GPL 分支適用範圍不明者為 `NEEDS_LEGAL_REVIEW`，不是自動取得商業權利。

### Not applicable（R1 未收集）

沿用既有 physical／PYZ inventory，Tcl/Tk、SQLite、獨立 libssl DLL、vc_redist installer、QtWebEngine browser binary 沒有被收集。
不因建置主機或 source tree 裡有這些名稱就列為 runtime；舊 Bundle 中 PDFium／Microsoft DLL 的歷史義務另列下方，不套用成 R1 實體隨附清單。

## Other Runtime Components — Pending verification

下表沿用實際 Bundle 盤點。元件辨識／版本線索與完整法律確認是不同狀態；原 copyright／notices 不得自行補造。

| Component／實際檔案或類別 | Version／Source／Provenance | License／Copyright／Notices | 缺少的證據與下一步 |
| --- | --- | --- | --- |
| OpenSSL：`libcrypto-3-x64.dll` | PE 3.5.8.0，來自 Python runtime，`_hashlib.pyd` imports | [上游 3.5.8 LICENSE](https://github.com/openssl/openssl/blob/openssl-3.5.8/LICENSE.txt) 為 Apache-2.0；此 build 的完整原 copyright／適用 NOTICE 待確認 | **Pending verification**：exact build source／patches，攜帶原條款及適用 notices。沒有據此聲稱另有 libssl DLL。 |
| libffi：`libffi-8.dll` | ABI 8、`_ctypes.pyd` imports；精確版本 Unknown | [上游授權](https://github.com/libffi/libffi/blob/master/LICENSE) 為 MIT-family；master 不是本 binary 的精確 notice 證明 | **Pending verification**：確切來源版本與原 copyright／permission notice。 |
| Qt image codecs／plugins | gif、icns、ico、jpeg、svg、tga、tiff、wbmp、webp（R1 沒有 pdf plugin）；Qt wheel 6.11.2 | plugin 本身與可能內嵌 codec 條款分開；不可由檔名推定完整 license／copyright | **Pending verification**：實際靜態／動態內嵌的來源、版本、build flags、原條款及 notices。 |
| Python extensions／壓縮與數值等內嵌元件 | `_bz2`、`_lzma`、`_decimal`、`unicodedata` 等；隨 3.12.14 runtime 收集；bzip2 1.0.8／libmpdec 2.5.1 版本與文本已核對 | 各元件保留自己的條款；Python 主授權不是完整第三方通知 | **PENDING**：完整 supplier build／Source mapping；liblzma／Unicode 等尚未確認的精確來源、版本、原通知與適用分發要求。 |
| 其他 Qt plugins／96 個翻譯資源 | 實際 wheel RECORD／hash；動態用途及每檔條款未全部確認 | 原 Qt／第三方權利不變；完整 copyright／翻譯 notices 待確認 | **Pending verification**：逐項對照來源與條款，不因無直接 app import 就視為不需通知。 |

## 已排除 Runtime 的歷史範圍（不是目前實體隨附元件）

R1 policy 精確排除以下 **13 個 DLL**；舊文本／證據保留，不在本輪重新研究或重新裁剪。

- `_internal/VCRUNTIME140.dll`、`_internal/VCRUNTIME140_1.dll`。
- `_internal/PySide6/MSVCP140.dll`、`MSVCP140_1.dll`、`MSVCP140_2.dll`、`VCRUNTIME140.dll`、`VCRUNTIME140_1.dll`（同一 PySide6 目錄）。
- `_internal/shiboken6/MSVCP140.dll`、`VCRUNTIME140.dll`、`VCRUNTIME140_1.dll`（同一 shiboken6 目錄）。
- `_internal/PySide6/opengl32sw.dll`。
- `_internal/PySide6/plugins/imageformats/qpdf.dll`、`_internal/PySide6/Qt6Pdf.dll`。

外部 VC++ Runtime 是部署前提，不是本 Payload 隨附的十個 DLL；若未來改成附帶 Runtime installer，須另行處理權利，不能沿用「由使用者自行取得」的結論。
沒有其他已確認的 PDFium／Mesa occurrence；有限盤點不證明所有剝除識別的靜態 code 絕對不存在。QtGui、其他 codecs 等 retained copies 的原義務仍存在。

下列兩份 L2B 文本僅保留歷史來源核對，不代表整個 composite／nested 法律閉合，也不將它們重新列為 R1 目標元件：

| 歷史元件 | 原授權文本 | 原核對範圍／未完成事項 |
| --- | --- | --- |
| LLVM 3.6.2 | [基礎 LICENSE](LICENSES/third-party/LLVM-3.6.2-LICENSE.txt) | 舊 opengl32sw 的 NCSA 基礎條款已核對，composite／nested 義務未完成；不重標成新版 LLVM Apache 例外 |
| PDFium 固定 Qt snapshot | [基礎 LICENSE](LICENSES/third-party/PDFium-5170777d-LICENSE.txt) | 舊 Qt6Pdf 的 BSD-style／Apache-2.0 原文；nested／wheel build／Source 對應未完成，不能據此聲稱整體合規 |

## Distribution status

- 完整第三方合規及 Source availability：**NOT_VERIFIED**。
- L2B／R2A 已收錄有證據的 License texts／notices 子集；尚未組裝／驗證完整 License texts／Source 發行材料，不得把子集當作所有通知義務的替代品。
- 現有 One-folder POC 為內部測試產物，不能只附上這份 L1 文件就視為可對外發行。
- 必要行動與是否阻擋公開 Binary／自有 Source 見 [發布阻擋清單](docs/source-distribution.md#release-blocking-checklist)。
- 本文件不授權替換依賴、裁剪 Bundle 或建立 Release。後續必須另行確認適用條款、補齊證據並驗收。
