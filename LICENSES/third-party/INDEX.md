# Third-party License Text Index

本索引收錄 Licensing Slice L2B 已核對的七個元件、九份原文／通知。它不是完整法律 SBOM、Distribution compliant 聲明或完整 Corresponding Source。
自有程式碼仍依 [專案 LICENSE](../../LICENSE) 採 GPL-3.0-only；下列第三方保留原授權及適用例外。另見 [Third-party Notices](../../THIRD-PARTY-NOTICES.md) 與 [Source 分發契約](../../docs/source-distribution.md)。

## 狀態與雜湊規則

- `License text verified`：指定版本與文本來源已核對；不表示所有來源交付／分發義務已完成。
- `Partially verified`：基礎原文已核對，但 composite build／nested notices／binary–source 對應仍有缺口。
- `Pending verification`：版本、權利或適用範圍證據不足，不建立占位 License 或假 hash。
- `Not applicable`：只對已由既有 Inventory 排除的 host-only／不存在項目使用，不用於未知項。
- 下表 SHA-256 以本輪實際收錄的檔案計算，為 UTF-8 無 BOM、LF。來源 SHA 是本輪 HTTP 取得後以 UTF-8 無 BOM 保存的文字快照，不冒稱 HTTP 傳輸封包 hash。
- 完整複製項與來源快照逐位元相同；擷取／空白正規化項的差異另列，不將它們宣稱為完整下載檔逐位元副本。沒有翻譯、插入說明或改寫法律條款。
- Git 可能依使用者既有換行設定轉成 CRLF；若實際工作副本／發行檔的 bytes 不同，應重新計算並記錄實際 hash，不能沿用下表宣稱一致。本輪不更改 Git 設定。

## 收錄清單

| Component | Version／source snapshot | License／原文件 | Local text | SHA-256（收錄檔） | Status |
| --- | --- | --- | --- | --- | --- |
| libjpeg-turbo | 3.2.0 | IJG AND BSD-3-Clause（保留原檔適用範圍說明） | [libjpeg-turbo-3.2.0-LICENSE.txt](libjpeg-turbo-3.2.0-LICENSE.txt) | `ba6bceebcba0fdd35488477c2cca8c4632ce82c74dbfbc87d886ce6fc4433579` | License text verified |
| libjpeg-turbo | 3.2.0 | IJG | [libjpeg-turbo-3.2.0-ijg-license.txt](libjpeg-turbo-3.2.0-ijg-license.txt) | `1cb448f5e2e6d3aca60943f4eee1a04675628dc0266a074a42bc1560ebc28d61` | License text verified |
| libjpeg-turbo | 3.2.0 | 原始 copyright／notice | [libjpeg-turbo-3.2.0-COPYRIGHT.txt](libjpeg-turbo-3.2.0-COPYRIGHT.txt) | `e5b349c6a98d997a8d0f5fcfe5cc900b1f76bbc32743674c52a70981498748c0` | License text verified |
| libpng | 1.6.58 | Libpng AND libpng-2.0 | [libpng-1.6.58-LICENSE.txt](libpng-1.6.58-LICENSE.txt) | `bdb0a645ea18c60507d0368379b1ac5474b92255fcc2d115e07486a7672ba526` | License text verified |
| bzip2/libbzip2 | 1.0.8 | bzip2-1.0.6（1.0.8 所附條款） | [bzip2-1.0.8-LICENSE.txt](bzip2-1.0.8-LICENSE.txt) | `67fc67381a47fe66f07b5f6705472d26314e6bcdf949f92c2cdde64521bbfdce` | License text verified |
| libmpdec | 2.5.1 | BSD-2-Clause | [libmpdec-2.5.1-LICENSE.txt](libmpdec-2.5.1-LICENSE.txt) | `b07528d8b1dbf1e2d2741052996f0876e23342ce2d30d0effa39c5457716c25a` | License text verified |
| PyInstaller bootloader zlib | 1.3.2 | Zlib | [pyinstaller-bootloader-zlib-1.3.2-LICENSE.txt](pyinstaller-bootloader-zlib-1.3.2-LICENSE.txt) | `f293edbac5cb1cc2f7801ce3f59cb79ba30b370f663ba8376b317bece2834aa6` | License text verified |
| LLVM 基礎條款 | 3.6.2 | NCSA；保留原檔列出的額外來源條款提示 | [LLVM-3.6.2-LICENSE.txt](LLVM-3.6.2-LICENSE.txt) | `e3bc36440fc927c62d5cc24efeefe225a14d4e34ffeb0c92e430625cce9ee444` | Partially verified |
| PDFium 基礎條款 | Qt third-party snapshot 5170777d28bee1ce92cc693a0dbf2ad01492e5cf | BSD-3-Clause 類條款及原檔 Apache-2.0 全文 | [PDFium-5170777d-LICENSE.txt](PDFium-5170777d-LICENSE.txt) | `1fe9dea718fbd75cf149adaf4d8a22a4335604d964ddb76d1b45383dec8668c9` | Partially verified |

## 來源、revision 與收錄範圍

### libjpeg-turbo-3.2.0-LICENSE.txt

- Component／revision：libjpeg-turbo；`qt/qtbase v6.11.2`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/qt/qtbase/v6.11.2/src/3rdparty/libjpeg/LICENSE)。
- 來源快照 SHA-256：`ba6bceebcba0fdd35488477c2cca8c4632ce82c74dbfbc87d886ce6fc4433579`。
- 收錄範圍：完整來源檔案。
- 轉換紀錄：無；與本輪 UTF-8 來源快照逐位元相同。

### libjpeg-turbo-3.2.0-ijg-license.txt

- Component／revision：libjpeg-turbo；`qt/qtbase v6.11.2`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/qt/qtbase/v6.11.2/src/3rdparty/libjpeg/ijg-license.txt)。
- 來源快照 SHA-256：`1cb448f5e2e6d3aca60943f4eee1a04675628dc0266a074a42bc1560ebc28d61`。
- 收錄範圍：完整來源檔案。
- 轉換紀錄：無；與本輪 UTF-8 來源快照逐位元相同。

### libjpeg-turbo-3.2.0-COPYRIGHT.txt

- Component／revision：libjpeg-turbo；`qt/qtbase v6.11.2`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/qt/qtbase/v6.11.2/src/3rdparty/libjpeg/COPYRIGHT.txt)。
- 來源快照 SHA-256：`e5b349c6a98d997a8d0f5fcfe5cc900b1f76bbc32743674c52a70981498748c0`。
- 收錄範圍：完整來源檔案。
- 轉換紀錄：無；與本輪 UTF-8 來源快照逐位元相同。

### libpng-1.6.58-LICENSE.txt

- Component／revision：libpng；`qt/qtbase v6.11.2`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/qt/qtbase/v6.11.2/src/3rdparty/libpng/LICENSE)。
- 來源快照 SHA-256：`bdb0a645ea18c60507d0368379b1ac5474b92255fcc2d115e07486a7672ba526`。
- 收錄範圍：完整來源檔案。
- 轉換紀錄：無；與本輪 UTF-8 來源快照逐位元相同。

### bzip2-1.0.8-LICENSE.txt

- Component／revision：bzip2/libbzip2；`python/cpython-source-deps ref bzip2-1.0.8`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/python/cpython-source-deps/bzip2-1.0.8/LICENSE)。
- 來源快照 SHA-256：`c6dbbf828498be844a89eaa3b84adbab3199e342eb5cb2ed2f0d4ba7ec0f38a3`。
- 收錄範圍：完整來源檔案。
- 轉換紀錄：只去除第 15、16、17、23、24 行的行尾空白及檔尾多餘空行；保留分行、所有條款、copyright、版本與聯絡原文；非逐位元相同。

### libmpdec-2.5.1-LICENSE.txt

- Component／revision：libmpdec；`python/cpython v3.12.14`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/python/cpython/v3.12.14/Modules/_decimal/libmpdec/mpdecimal.h)。
- 來源快照 SHA-256：`ea0b9c6b296c13aed6ecaa50b463e39a9c1bdc059b84f50507fd8247b2e660f9`。
- 收錄範圍：來源第 1–26 行，第一個完整 C 授權註解區塊（含 /* 與 */）；附一個 LF。
- 轉換紀錄：僅擷取完整區塊；區塊文字未改寫，非完整來源檔案的 byte-for-byte 副本。

### pyinstaller-bootloader-zlib-1.3.2-LICENSE.txt

- Component／revision：PyInstaller bootloader zlib；`pyinstaller/pyinstaller v6.22.3`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/pyinstaller/pyinstaller/v6.22.3/bootloader/zlib/zlib.h)。
- 來源快照 SHA-256：`818667d6ab6a37fe7469cb06a7f0cb2c2cb2f2c948a03e5accf1a4a74bf3020a`。
- 收錄範圍：來源第 1–29 行，第一個完整 C 授權註解區塊（含 /* 與 */）；附一個 LF。
- 轉換紀錄：僅擷取完整區塊；區塊文字未改寫，非完整來源檔案的 byte-for-byte 副本。

### LLVM-3.6.2-LICENSE.txt

- Component／revision：LLVM 基礎條款；`llvm/llvm-project llvmorg-3.6.2`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-3.6.2/llvm/LICENSE.TXT)。
- 來源快照 SHA-256：`e3bc36440fc927c62d5cc24efeefe225a14d4e34ffeb0c92e430625cce9ee444`。
- 收錄範圍：完整來源檔案。
- 轉換紀錄：無；與本輪 UTF-8 來源快照逐位元相同。

### PDFium-5170777d-LICENSE.txt

- Component／revision：PDFium 基礎條款；`qt/qtwebengine-chromium commit 5170777d28bee1ce92cc693a0dbf2ad01492e5cf`。
- 官方來源：[原始檔案](https://raw.githubusercontent.com/qt/qtwebengine-chromium/5170777d28bee1ce92cc693a0dbf2ad01492e5cf/chromium/third_party/pdfium/LICENSE)。
- 來源快照 SHA-256：`1fe9dea718fbd75cf149adaf4d8a22a4335604d964ddb76d1b45383dec8668c9`。
- 收錄範圍：完整來源檔案。
- 轉換紀錄：無；與本輪 UTF-8 來源快照逐位元相同。

## 適用範圍、通知與未完成事項

| Component | Binary／版本證據 | 必要通知與適用範圍 | 尚未完成 |
| --- | --- | --- | --- |
| libjpeg-turbo 3.2.0 | 既有 qjpeg.dll 的 libjpeg-turbo 3.2.0 識別、來源 wheel RECORD 與 Qt v6.11.2 attribution 相符 | 保留三份原文件的 copyright、IJG／BSD 條款與原文件適用範圍；下方提供 IJG executable acknowledgement | 完整 Source archive／build provenance 及整體 binary source 交付仍 Pending |
| libpng 1.6.58 | QtGui／QtPdf 內 1.6.58 識別與 exact Qt attribution 相符 | 原 LICENSE 保留 Libpng／PNG Reference Library v2 及各 copyright／disclaimer | 不據此推定 PDFium 與 QtGui 的每個副本具有相同 build；Source／patch mapping 尚缺 |
| bzip2 1.0.8 | _bz2.pyd 自報 1.0.8 日期、CPython source-deps ref 與可信 runtime 內的 license block 相符 | 完整原 copyright、四項條件及 disclaimer；1.0.8 所附條款對應 bzip2-1.0.6 license 家族；文件致謝為 appreciated，非額外強制要求 | 完整 source archive／發行材料仍未提供；不把整個 Python runtime 清為合規 |
| libmpdec 2.5.1 | _decimal.pyd 識別與 v3.12.14 header 的 MPD_VERSION 相符 | 完整 BSD-2-Clause header，含 Stefan Krah 原 copyright／條件／disclaimer | 原始碼擷取不是完整 libmpdec Source；完整 build／source delivery Pending |
| bootloader zlib 1.3.2 | Frozen EXE 的 1.3.2／Mark Adler 識別、bootloader/zlib/zlib.h 的版本及建置來源相符 | EXE 實際內嵌元件，獨立保留 Zlib 原條款；PyInstaller exception 不豁免它；binary acknowledgement 非原條款的強制要求 | 完整匹配 Source／patch／build inputs 尚未交付；不據此清除其他 Qt／Python zlib 副本 |
| LLVM 3.6.2 | opengl32sw.dll 內 llvm-mc (based on LLVM 3.6.2) 識別 | 只收錄舊版 NCSA 基礎條款及原檔額外來源提示，不套用新版 LLVM Apache 例外 | Mesa composite、實際 linked subcomponents、patches、Dinkumware 線索與權利仍 Pending；整個 DLL 不能標單一 NCSA |
| PDFium 基礎來源 | Qt v6.11.2 的 third-party snapshot 為 5170777d28bee1ce92cc693a0dbf2ad01492e5cf；該 DEPS 指向 upstream PDFium 1afaa1a380fcd06cec420f3e5b6ec1d2ccb920dc；實際 Qt6Pdf.dll 有 PDFium 識別 | 原檔 BSD-style notices 與 Apache-2.0 全文均保留；這不是整個 QtPdf 或全部 nested dependency 的單一 license | wheel build flags、nested notices、完整 Source 與 byte/source mapping 仍 Pending；snapshot revision 不冒充 binary 完整 build 已證實 |

### IJG executable documentation acknowledgement

This software is based in part on the work of the Independent JPEG Group.

此句依收錄的 IJG executable distribution 條件提供；不把第三方程式碼宣稱為本專案原創。其餘條件、copyright 與 disclaimer 見原文。
上游 LICENSE 內的 `README.ijg` 引用，對應本索引所收錄的 `libjpeg-turbo-3.2.0-ijg-license.txt`；保留來源 LICENSE 的原始引用文字，不改寫條款或建立重複占位檔案。

## 仍須保留的發行 gate

- MSVC：實際 wheel／runtime 的再分發條件與發行者權利鏈尚未閉合，沒有在此新增推定授權。
- Mesa／LLVM：取得 NCSA 基礎條款不完成 Mesa composite provenance；Dinkumware 字串範圍仍未知。
- PDFium：基礎 LICENSE 不完成 nested notices 或 wheel build flags／Source 對應。
- TIFF、WebP、libffi、liblzma：上游預設版本仍不能取代實際 binary 證據，本索引不建立占位或 approved-for-binary 記錄。
- Mutagen、Qt／PySide／shiboken、Virtual Keyboard、Python、PyInstaller 的其他義務仍依原 Notices；沒有藉本索引重新授權。
- 完整 Source archives、patches、build inputs、適用 relink／replacement 材料與 binary–source 對應仍未提供。
- host-only Tcl/Tk／SQLite、不存在的獨立 libssl／vc_redist installer／QtWebEngine browser 不因主機或 source tree 中出現而變成 bundled runtime；QtPdf 內嵌 PDFium 仍需其原義務。
- 原始 POC Bundle 沒有因新增這些文件而改動；完整合規、Clean Windows 與 Public Stable 未簽核，Qt／IME Stack Overflow 仍 Unresolved。
