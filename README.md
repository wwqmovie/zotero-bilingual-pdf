# Zotero 全文双语 PDF

在 Windows x64 版 Zotero 10 中，用自己的 OpenAI 或兼容 Chat Completions 的 API 翻译整篇英文论文。每一页左边保留原页，右边显示同页的简体中文译文。排版、英文扫描页 OCR 和 PDF 合成在本机执行。翻译文字会发送至你配置的 API。

## 安装

1. 在发布页的 **Assets** 中下载同一版本的插件安装包 `bilingual-paper-版本号.xpi` 和引擎安装脚本 `install-engine.ps1`。[下载最新版本](https://github.com/wwqmovie/zotero-bilingual-pdf/releases/latest)
2. 在下载目录中打开 PowerShell，运行下面两行。脚本会下载并校验约 579 MiB 的排版引擎和英文 OCR 数据。安装位置为 `%USERPROFILE%\.zotero-bilingual-pdf\engine`。

   ```powershell
   Unblock-File -LiteralPath .\install-engine.ps1
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\install-engine.ps1
   ```

3. 打开 Zotero 的「工具 → 插件」，把下载的 `.xpi` 拖入插件窗口并确认安装。以后更新时可从同一发布页下载新版。

需要安装旧版时，可以按版本号下载原始 XPI。[历史版本下载页](https://github.com/wwqmovie/zotero-bilingual-pdf/releases/tag/historical-builds)

## 第一次翻译

1. 在 Zotero 的「编辑 → 设置 → 全文双语 PDF」选择 DeepSeek 或 OpenAI，在对应的密钥框中填写该平台的 API 密钥。DeepSeek 默认用 `deepseek-flash`，OpenAI 默认用 `gpt-4.1-mini`。还可以选择「添加自定义 API…」，填写兼容 Chat Completions 的地址和模型名。
2. 点「测试连接并启用」，用一句短文验证所选服务能够返回中文。各个地址分别保存密钥和模型。以后切换已配置的服务，选中它并点「保存并启用」即可。
3. 在文献库右键原始 PDF 或含有 PDF 的论文，选「翻译整篇 PDF（左英右中）」。翻译完成后，Zotero 会选中新生成的双语附件。双击即可阅读和批注。多份 PDF 的论文可以直接右键指定附件。

同一原件、同一模型及服务地址再次执行时，会优先选中已有结果。删除该双语附件或更换模型后可重新翻译。独立 PDF 的译本放在相同分类，并与原件互设为相关条目。对于检测到较多英文、但译本未检出中文的页面，插件会在完成提示中列出页码。图片清晰度、手写文字和复杂版式会影响 OCR 与翻译效果。

按 Ctrl 逐项多选或用 Shift 连选论文及附件，右键选择「批量翻译所选 PDF（左英右中）」。插件按所选顺序逐篇处理。只选论文时使用首选原文 PDF，同时选中论文和其附件时优先处理明确选中的原始 PDF。进度面板会列出每篇的结果，已有译本可直接打开。收起后可在文库右键选择「查看批量翻译进度与结果」。点「停止后续任务」会在当前篇完成后停止。重新选择整批并运行，会复用已经保存的译本。

密钥按服务地址存入 Zotero 密码管理器，通过标准输入交给本机翻译进程。翻译费用由所选服务按你的 API 账户计费。

对于能提取文字的表格，插件按原始单元格的位置排入中文表头和行标签，保留原表的数字、对齐方式和英文缩写。宽度不足时会保留原文。旧版生成的双语附件再次翻译时，插件会复用相同模型的已有正文，另存表格修订版，原附件和批注可继续使用。

## 从源码构建

在仓库根目录运行 `python build.py`，生成的 XPI 位于 `dist/`。插件使用独立的 Python 运行时和 BabelDOC 排版引擎，英文 OCR 使用 Tesseract 语言数据。[PDFMathTranslate-next 发布包](https://github.com/PDFMathTranslate-next/PDFMathTranslate-next/releases/tag/v2.10.2) · [BabelDOC](https://github.com/funstory-ai/BabelDOC) · [英文 OCR 数据](https://github.com/tesseract-ocr/tessdata_fast)
