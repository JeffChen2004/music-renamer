# Third-party Notices

本文件沿用 Licensing Slice L1 的授權邊界及既有 Frozen Bundle 盤點，加入 L2B 已核對的授權文本子集。
它不是完整法律 SBOM、完整 License texts 集合或第三方合規簽核，也不表示已履行 Corresponding Source 義務。
版本指已驗證的內部 POC，不表示本文件已納入該 Bundle，亦不保證將來使用其他版本時條款相同。
建置版本參考 [requirements-build.txt](packaging/windows/requirements-build.txt)；實際分發內容仍須逐次對照 manifest。

Music Renamer 自有程式碼的 `GPL-3.0-only` 聲明不取代第三方原授權、copyright、notice 或例外。
下列「已確認」指證據已確認；「Pending verification」指尚缺的來源、通知或分發義務，不能當成已完成。
Source 交付與發行條件見 [原始碼分發契約](docs/source-distribution.md)。

本地原文、官方來源 revision、SHA-256、收錄範圍及轉換紀錄見 [第三方授權索引](LICENSES/third-party/INDEX.md)。
`License text verified` 表示指定文本已核對，不是 Distribution compliant；
`Partially verified` 表示僅有基礎文本，composite／nested notices 或 Source 對應仍不完整；
`Pending verification` 表示證據不足；`Not applicable` 只用於已確認不在本 payload 的項目。

## Mutagen

- **Component／Version：** Mutagen 1.48.1；Core 實際 import MP4／OggOpus metadata reader，POC EXE 的 PYZ 收集了 48 個 Mutagen modules。
- **License：** 原始授權為 `GPL-2.0-or-later`。本專案的 GPLv3-only 結合路線使用其允許的 GPLv3 選項；不將 Mutagen 的原始授權重新標成 `GPL-3.0-only`。
- **Source／Provenance：** 已安裝 1.48.1 METADATA、COPYING、build TOC；[上游 1.48.1 原始碼與授權宣告](https://github.com/quodlibet/mutagen/blob/release-1.48.1/mutagen/__init__.py)、[COPYING](https://github.com/quodlibet/mutagen/blob/release-1.48.1/COPYING)。
- **Copyright／Notices：** 上述 `mutagen/__init__.py` 記載 `Copyright (C) 2005 Michael Urman`；這是已核對的單檔標示，不是全部作者清單。須保留各來源檔的其他原始標示及 COPYING。
- **Verification status：** 版本與 GPL-2.0-or-later 已確認。
- **Outstanding obligations：** **Pending verification**：完整分發 notices／條款、對應該 binary 的 Source、是否有適用修改及取得方式；目前連結供核對，不聲稱已交付完整 Source。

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

- **Component／Version：** Qt Virtual Keyboard 6.11.2；POC 含 `Qt6VirtualKeyboard.dll` 及 `platforminputcontexts/qtvirtualkeyboardplugin.dll`。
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
- **Outstanding obligations：** **Pending verification**：完整原始條款／歷史 notices、runtime 來源與修改、extensions 中實際內嵌元件的精確版本及各自通知。
  本輪已獨立收錄 bzip2／libmpdec 的原文，見下方子集；這不完成 Python 全部條款／extensions／Windows runtime 權利。

## PyInstaller

- **Component／Version：** PyInstaller 6.22.3；實際分發部分包括 bootloader、runtime hooks 與 helpers，不將所有 build-only dependencies 自動列為 runtime。
- **License：** bootloader 為 `GPL-2.0-or-later WITH Bootloader-exception`；已核對的 `pyi_rth_pyside6`、`_pyi_rth_utils` 等 runtime code 為 `Apache-2.0`，須按實際檔案分別處理。
- **Source／Provenance：** 已安裝來源 headers／build TOC；[6.22.3 COPYING.txt](https://github.com/pyinstaller/pyinstaller/blob/v6.22.3/COPYING.txt)、[官方 exception 說明](https://pyinstaller.org/en/stable/license.html)。
- **Copyright／Notices：** 已核對 `pyi_rth_pyside6.py` 的 `Copyright (c) 2021-2023, PyInstaller Development Team.`，及 `_pyi_rth_utils/__init__.py` 的 2023 年團隊標示；仍須保留其他實際檔案適用 notices。
- **Verification status：** 工具版本、bootloader exception 及上述 runtime headers 已確認。
- **Outstanding obligations：** **Pending verification**：實際發行 runtime code 的通知／條款整理與修改狀態。bootloader exception 不免除 Mutagen、Qt 或其他第三方義務；也不表示必須因使用 PyInstaller 而將所有元件改授權。

## L2B Verified License Texts／Notices

以下版本由實際 POC binary 識別與對應官方來源交叉核對，未使用上游 default 代替 binary 版本。
原始法律內容只收錄於各自文本；copyright、附帶條款與 disclaimers 均保留，索引記錄全文複製或完整區塊擷取方式。

| Component／Version | 原授權／本地文件 | Copyright／Notices 與適用範圍 | Status／未完成事項 |
| --- | --- | --- | --- |
| libjpeg-turbo 3.2.0 | IJG AND BSD-3-Clause（依原文件適用範圍）；[LICENSE](LICENSES/third-party/libjpeg-turbo-3.2.0-LICENSE.txt)、[IJG](LICENSES/third-party/libjpeg-turbo-3.2.0-ijg-license.txt)、[COPYRIGHT](LICENSES/third-party/libjpeg-turbo-3.2.0-COPYRIGHT.txt) | 三份原文完整保留各作者／年份；[IJG executable acknowledgement](LICENSES/third-party/INDEX.md#ijg-executable-documentation-acknowledgement) 已記錄，不宣稱此第三方為自有程式碼 | **License text verified**；完整 source archive／build provenance／整體發行義務仍 **Pending verification** |
| libpng 1.6.58 | Libpng AND libpng-2.0；[完整 LICENSE](LICENSES/third-party/libpng-1.6.58-LICENSE.txt) | 原 PNG Reference Library 及各作者 copyright／條件／disclaimer 見全文，未以摘要代替 | **License text verified**；QtGui／PDFium 等各副本的 build／Source mapping 未因此全部完成 |
| bzip2/libbzip2 1.0.8 | bzip2-1.0.6 license 家族，保留 1.0.8 所附 [LICENSE](LICENSES/third-party/bzip2-1.0.8-LICENSE.txt) | Julian R Seward 1996–2019 及原四項條件／disclaimer；文件致謝在原條款為 appreciated，非本專案新增強制條件 | **License text verified**；僅空白正規化，差異與 hash 見索引；完整 Source／runtime provenance 交付仍 Pending |
| libmpdec 2.5.1 | BSD-2-Clause；[完整原始授權 header](LICENSES/third-party/libmpdec-2.5.1-LICENSE.txt) | 原 Stefan Krah 2008–2020 copyright、兩項條件及 disclaimer 保留；從固定 CPython source header 擷取，非整份 source | **License text verified**；完整 Source archive／build inputs 尚未交付 |
| PyInstaller bootloader zlib 1.3.2 | Zlib；[完整原始授權 header](LICENSES/third-party/pyinstaller-bootloader-zlib-1.3.2-LICENSE.txt) | Jean-loup Gailly／Mark Adler 1995–2026 原標示及條款保留；這是 Frozen EXE 內嵌 runtime，非僅 build-only；不受 bootloader exception 豁免 | **License text verified**；不清掉其他 Qt／Python zlib 副本義務，Source／build 材料仍未完整交付 |
| LLVM 3.6.2 基礎條款 | NCSA 及原檔額外來源提示；[完整 LLVM LICENSE.TXT](LICENSES/third-party/LLVM-3.6.2-LICENSE.txt) | 原 University of Illinois／LLVM Team 標示、binary notice 條件及 nested source 提示完整保留；不套用新版 LLVM Apache 例外 | **Partially verified**；只確認基礎文本，Mesa composite、實際 linked subcomponents、Dinkumware 線索及權利仍 **Pending verification** |
| PDFium 基礎來源 | 原 BSD-style／Apache-2.0 文本；[完整來源 LICENSE](LICENSES/third-party/PDFium-5170777d-LICENSE.txt) | The PDFium Authors 2014 及原檔全部條款保留；來源為 Qt third-party commit `5170777d28bee1ce92cc693a0dbf2ad01492e5cf`，不是 binary 全部 build 已被證明 | **Partially verified**；nested notices、wheel build flags／patches、完整 Source 對應仍 **Pending verification** |

### Not applicable（目前 payload）

沿用既有 physical／PYZ inventory，Tcl/Tk、SQLite、獨立 libssl DLL、vc_redist installer、QtWebEngine browser binary 沒有被收集。
不因建置主機或 source tree 裡有這些名稱就列為 runtime；這也不排除 QtPdf 內嵌 PDFium 或實際 Microsoft DLL 的義務。

## Other Runtime Components — Pending verification

下表沿用實際 Bundle 盤點。元件辨識／版本線索與完整法律確認是不同狀態；原 copyright／notices 不得自行補造。

| Component／實際檔案或類別 | Version／Source／Provenance | License／Copyright／Notices | 缺少的證據與下一步 |
| --- | --- | --- | --- |
| OpenSSL：`libcrypto-3-x64.dll` | PE 3.5.8.0，來自 Python runtime，`_hashlib.pyd` imports | [上游 3.5.8 LICENSE](https://github.com/openssl/openssl/blob/openssl-3.5.8/LICENSE.txt) 為 Apache-2.0；此 build 的完整原 copyright／適用 NOTICE 待確認 | **Pending verification**：exact build source／patches，攜帶原條款及適用 notices。沒有據此聲稱另有 libssl DLL。 |
| libffi：`libffi-8.dll` | ABI 8、`_ctypes.pyd` imports；精確版本 Unknown | [上游授權](https://github.com/libffi/libffi/blob/master/LICENSE) 為 MIT-family；master 不是本 binary 的精確 notice 證明 | **Pending verification**：確切來源版本與原 copyright／permission notice。 |
| MSVC runtime DLLs | 已查 PE 14.44.35211.0；runtime／wheel 所附，存在同名副本 | Microsoft 專有分發條款，不得改標 GPL；[官方再分發說明](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170) | **Pending verification**：精確來源、發行者權利、適用 REDIST／條款；wheel 附帶不是權利確認。 |
| Software OpenGL：`opengl32sw.dll` | wheel RECORD 已對應；Mesa 11.2.2 及 LLVM 3.6.2 識別，精確 composite build Unknown | LLVM 基礎文本見上方；整份 DLL 的 license expression／copyright／notices 尚未確認 | **Partially verified** 僅限 LLVM 基礎文本；Mesa exact source／patches／flags／其他元件及 Dinkumware 線索範圍仍 **Pending verification**，不可直接移除或宣稱合規。 |
| Qt PDF／PDFium：`Qt6Pdf.dll`、`imageformats/qpdf.dll` | Qt 6.11.2；DLL 有 PDFium 識別字串，無獨立 pdfium.dll；已定位固定 upstream source snapshot | [Qt PDF exact-tag 授權](https://github.com/qt/qtwebengine/blob/v6.11.2/src/pdf/qpdfdocument.h) 與內嵌第三方分開；基礎 PDFium LICENSE 見上方 | **Partially verified** 僅限基礎文本；nested notices、實際 wheel build flags／patches／完整 binary–source 對應仍 **Pending verification**。 |
| Qt image codecs／plugins | gif、icns、ico、jpeg、pdf、svg、tga、tiff、wbmp、webp；Qt wheel 6.11.2 | plugin 本身與可能內嵌 codec 條款分開；不可由檔名推定完整 license／copyright | **Pending verification**：實際靜態／動態內嵌的來源、版本、build flags、原條款及 notices。 |
| Python extensions／壓縮與數值等內嵌元件 | `_bz2`、`_lzma`、`_decimal`、`unicodedata` 等；隨 3.12.14 runtime 收集 | 各元件可能有自己的條款；Python 主授權不是完整第三方通知 | **Pending verification**：實際 bzip2／LZMA／decimal／Unicode 等適用來源、版本、原標示及分發要求。 |
| 其他 Qt plugins／96 個翻譯資源 | 實際 wheel RECORD／hash；動態用途及每檔條款未全部確認 | 原 Qt／第三方權利不變；完整 copyright／翻譯 notices 待確認 | **Pending verification**：逐項對照來源與條款，不因無直接 app import 就視為不需通知。 |

## Distribution status

- 完整第三方合規及 Source availability：**NOT_VERIFIED**。
- L2B 已收錄有證據的 License texts／notices 子集；尚未組裝／驗證完整 License texts／Source 發行材料，不得把子集當作所有通知義務的替代品。
- 現有 One-folder POC 為內部測試產物，不能只附上這份 L1 文件就視為可對外發行。
- 本文件不授權替換依賴、裁剪 Bundle 或建立 Release。後續必須另行確認適用條款、補齊證據並驗收。
