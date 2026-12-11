# Zotero 全文双语 PDF

在 Windows x64 版 Zotero 10 中，右键英文论文即可生成双语 PDF 或仅中文版 PDF，也可以同时保存两份。双语版每页左侧保留英文原页，右侧显示同一页的简体中文译文。中文版按原纸张尺寸保存译页。可以单篇翻译，也可以多选后逐篇处理。插件使用你自己的 DeepSeek、OpenAI 或其他兼容 Chat Completions 的 API。

[看翻译效果](#效果展示) · [安装插件](#安装) · [填写 API 密钥](#设置翻译服务) · [翻译第一篇](#翻译第一篇) · [仅中文版](#仅中文版) · [批量翻译](#批量翻译) · [常见问题](#常见问题)

## 效果展示

下面的图片截自插件实际导出的 PDF。英文样稿、体模图像和测量数据都是为本教程制作的，示例译文由本地测试接口提供。使用自己的模型时，中文措辞会有所不同。点击图片可查看大图。

**整页对照**　左侧是原始英文页，右侧是中文。可以把两边的三幅体模图和青绿色圆圈逐一对应，再对照阅读图注与结果。

[![整页双语效果。左右两页均保留三幅模拟体模图，正文、图注和数据表可逐项对照。](docs/images/bilingual-phantom.png)](docs/images/bilingual-phantom.png)

**表格细节**　`Averages` 和 `Mean signal` 在右侧变为「平均次数」和「平均信号」。`SD`、`SNR` 保持完整，最后一行的 `16`、`133.1`、`4.5` 和 `29.68` 仍在对应列。

[![表格放大图。中文表头与原文各列对齐，SD 和 SNR 没有换行，三行数值均可左右核对。](docs/images/table-detail.png)](docs/images/table-detail.png)

**英文扫描页**　样稿第二页的英文印在图片里。插件先在本机进行英文 OCR，再把识别出的文字交给翻译服务。下图截取了原扫描页与译页的同一段。

[![扫描页局部。左侧图像中的 Acquisition note 在右侧显示为“采集记录”，下方两句说明也有对应译文。](docs/images/scanned-page.png)](docs/images/scanned-page.png)

**仅中文版**　新版可以导出单宽页面，方便在窄屏阅读或按原纸张大小打印。图、表和译文都在同一页上。

[![仅中文版 PDF 的首页。中文正文、三幅体模图和保留缩写与数字的表格排在一张原尺寸页面上。](docs/images/chinese-only.png)](docs/images/chinese-only.png)

## 安装

教程以 **Windows x64、Zotero 10 和插件 v1.4.2** 为例。引擎自带 Python 运行时，首次安装会下载并校验约 579 MiB 的引擎压缩包，另有英文 OCR 数据。

1. **下载两个文件。** 打开发布页，在 **Assets** 下下载 `bilingual-paper-1.4.2.xpi` 和 `install-engine.ps1`，放进一个容易找到的文件夹。XPI 用于安装 Zotero 插件，PS1 用于安装本机排版引擎。[最新版本下载页](https://github.com/wwqmovie/zotero-bilingual-pdf/releases/latest)
2. **打开下载目录的 PowerShell。** 在 Windows 文件资源管理器中打开刚才的文件夹，点击顶部地址栏，输入 `powershell` 并按回车。新窗口会从这个目录开始运行。
3. **安装引擎。** 在 PowerShell 中依次执行下面两行。等到出现 `Bilingual PDF engine ready in` 和安装路径，再关闭窗口。当前版本的引擎目录是 `%USERPROFILE%\.zotero-bilingual-pdf\engine`。

   ```powershell
   Unblock-File -LiteralPath .\install-engine.ps1
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\install-engine.ps1
   ```

4. **安装 XPI。** 在 Zotero 中点「工具 → 插件」，将刚下载的 `.xpi` 拖入插件管理窗口并确认安装。列表里出现并启用「全文双语 PDF」后，打开「编辑 → 设置 → 全文双语 PDF」。

## 设置翻译服务

**以 DeepSeek 为例。** 登录 DeepSeek 开放平台，创建一把 API 密钥并复制。在 Zotero 的「全文双语 PDF」设置中，按下表填写。[DeepSeek 密钥管理](https://platform.deepseek.com/api_keys)

| Zotero 设置项 | DeepSeek | OpenAI |
| --- | --- | --- |
| 翻译服务 | 选择 `DeepSeek` | 选择 `OpenAI` |
| API 地址 | 自动填入 `https://api.deepseek.com` | 自动填入 `https://api.openai.com/v1` |
| 模型 | 插件预填 `deepseek-flash` | 插件预填 `gpt-4.1-mini` |
| API 密钥 | 粘贴到「DeepSeek API 密钥」 | 粘贴到「OpenAI API 密钥」 |

点 **「测试连接并启用」**。插件会发送一句短文，成功时显示「DeepSeek 已返回中文译文。设置已保存并启用。」使用 OpenAI 时，先从其 API 平台创建密钥，再以相同方式测试。模型栏可以改成你的 API 账户有权调用的模型名。[OpenAI 密钥管理](https://platform.openai.com/api-keys)

**使用其他兼容服务。** 在「翻译服务」中选「添加自定义 API…」，填写服务商提供的 Chat Completions 基础地址、模型名和密钥，再点「测试连接并启用」。远程服务使用 HTTPS。本机服务可填 `http://127.0.0.1:8000/v1` 这样的地址，把端口换成你实际使用的端口。

**切换服务或更换密钥。** 插件按地址保存密钥和模型。切回已配置的服务时，密钥栏留空，点「保存并启用」即可。要替换同一地址的密钥，在密钥栏粘贴新密钥，再点「测试连接并启用」。设置顶部会显示当前启用的服务和模型。

PDF 解析、英文 OCR 和双语排版都在本机完成。待翻译的文字会发给选定的 API 服务，费用按该 API 账户的规则结算。密钥保存在 Zotero 的密码管理器中。

## 翻译第一篇

1. **找一份可以打开的英文 PDF。** 可以选自己的论文，也可以下载本教程的两页样稿并拖入 Zotero 的「我的文库」。第一页带图表，第二页可用于测试英文 OCR。[下载英文练习 PDF](https://github.com/wwqmovie/zotero-bilingual-pdf/raw/refs/heads/main/docs/examples/phantom-demo-en.pdf)
2. **在文库列表中右键。** 选中带 PDF 附件的论文，点「翻译整篇 PDF（左英右中）」。如果一篇论文有正文和补充材料，展开论文左侧的小三角，直接右键想翻译的 PDF 附件，就能指定文件。
3. **打开结果。** 完成后 Zotero 会选中译本。普通论文的译本保存在原条目下面，附件标题以「双语对照（左英右中）」开头，文件名以 `-EN-ZH.pdf` 结尾。双击即可对照阅读和批注。单独拖进文库的 PDF 会在相同分类生成译本，原件和译本也会出现在彼此的「相关」条目里。

## 仅中文版

在文库列表中右键**英文原件**，点「翻译整篇 PDF（仅中文版）」。完成后 Zotero 会选中以「中文版」开头的附件，文件名以 `-ZH-only.pdf` 结尾。中文版每页和英文原页等宽，保留译页的图、表、页序和可用目录。表格中的数值、专业缩写和图中的原有标注可能仍会保留。

想一次拿到两份文件，点「翻译整篇 PDF（双语及中文版）」。插件只翻译一遍，分别保存双语版和中文版。原件、API 地址和模型都匹配时，再选同一种格式会直接打开已有附件。已有 v1.3.2 生成的匹配双语版时，插件可以在本机从它生成中文版。两个版本均可单独打开和批注。

## 批量翻译

1. 在文库列表中按住 **Ctrl** 逐篇点选，或先点第一篇，再按住 **Shift** 点最后一篇以连续多选。
2. 右键选中的条目，从 **「批量翻译所选 PDF」** 的三个选项中选择「左英右中」「仅中文版」或「双语及中文版」。只选论文条目时，插件使用它的首选原始 PDF。同时选中论文和它的某个原始附件时，以明确选中的附件为准，同一个 PDF 只排队一次。
3. 进度面板会逐篇显示「等待中」「翻译中」「已保存」或「已复用」。点 **「打开双语版」** 或 **「打开中文版」** 可直接阅读。个别文件失败时，原因会显示在该行，后面的论文继续处理。
4. 点 **「收起」** 可以继续使用 Zotero，之后在文库右键点「查看批量翻译进度与结果」即可找回面板。点 **「停止后续任务」** 会等当前篇完成后停止，其余显示「未开始」。再次选中这些原件即可继续，已经保存的匹配译本会自动复用。

一批任务使用启动时选定的服务和模型。需要给下一批换模型时，在设置中切换并启用后再开始。

## 常见问题

| 遇到的情况 | 可以怎么做 |
| --- | --- |
| 提示找不到引擎，或测试连接时提示引擎不可用 | 用当前 Windows 账户重新执行安装步骤 2、3，等到完成提示。下方命令可检查引擎文件。 |
| 右键时找不到翻译菜单 | 回到文库条目列表，确认插件已启用，并选中原始 PDF 或含 PDF 的论文。单选显示单篇菜单，多选且包含可翻译 PDF 时显示批量菜单。 |
| 提示原 PDF 不在本机 | 先在 Zotero 中双击原附件，让它完成同步下载。链接附件可通过 Zotero 重新定位文件，再执行翻译。 |
| 密钥验证失败、提示模型不存在或无权调用 | 核对密钥所属服务、API 基础地址和模型名，以及该账户的模型权限，然后再点「测试连接并启用」。 |
| 提示余额不足或请求受限 | 查看所选 API 账户的可用余额、额度和速率限制。解除限制后，可以只对失败的论文重试。 |
| 旧译本正文有 `<b89>` 一类排版标记 | 安装 v1.4.1 后右键英文原件，再选所需输出。插件会核对已有译本的排版标记，发现问题时另存排版修订版。 |
| 有编号的参考文献叠在一起 | 安装 v1.4.2 后，右键英文原件，用原来的模型再选输出格式。能与原文编号对应的参考文献会在本机重新排版。如果条目无法装进原有行数或数值无法核对，该条会沿用原文。 |
| 有的图中文字还是英文，或提示核对某几页 | 打开相应页与左侧原文对照。整页英文扫描件会尝试 OCR。嵌在图里的标记、模糊文字和复杂表格可能保留原文，表头太窄时也可能保留英文。 |

在 PowerShell 中运行下面的检查。返回 `True` 表示当前用户主目录里已有该版本的引擎程序。

```powershell
Test-Path "$env:USERPROFILE\.zotero-bilingual-pdf\engine\2.10.2\pdf2zh\runtime\python.exe"
```

## 更新与源码

已装好 2.10.2 引擎的电脑可以直接下载并安装新版 XPI。在 GitHub 的 Releases 可以查看各次发布，更早的 1.0.0 至 1.3.1 安装包收录在历史下载页。[最新版本](https://github.com/wwqmovie/zotero-bilingual-pdf/releases/latest) · [全部发布](https://github.com/wwqmovie/zotero-bilingual-pdf/releases) · [历史版本](https://github.com/wwqmovie/zotero-bilingual-pdf/releases/tag/historical-builds)

开发者可在仓库根目录运行 `python build.py`，生成的 XPI 位于 `dist/`。排版使用 BabelDOC，英文 OCR 使用 Tesseract 语言数据。[PDFMathTranslate-next 发布包](https://github.com/PDFMathTranslate-next/PDFMathTranslate-next/releases/tag/v2.10.2) · [BabelDOC](https://github.com/funstory-ai/BabelDOC) · [英文 OCR 数据](https://github.com/tesseract-ocr/tessdata_fast)
