# 聊天语境解读工作台

这是一个本地 V2 原型，用来把微信、飞书、企业微信等聊天截图转成文本，再结合双方关系、沟通态度、上下文、大模型、PDF 参考规则卡片和反馈样本，解读某一句话更可能在表达什么。

## 功能

- 上传聊天截图并尝试 OCR。
- OCR 后的聊天文本可人工校正。
- 输入双方关系、沟通态度/氛围、要解读的目标句。
- 自动从 PDF 知识库生成“沟通判断规则卡片”。
- OCR 后把聊天拆成说话人、时间顺序、目标句和前后文。
- 识别双方关系、对话目标、压力点、情绪氛围、谁在推进谁在回避。
- 根据上下文、语境画像和可选大模型输出判断；PDF 和规则卡片只作为参考，不是硬性判断依据。
- 可以点击“准/不准”保存反馈，后续分析会读取相似反馈作为校准样本。

## V2 分析链路

```text
截图 OCR
→ 聊天结构化器
→ 语境分析器
→ PDF 规则卡片检索
→ 意图推理器
→ 反馈学习
```

V2 不再直接按关键词猜测目标句，也不会完全按 PDF 内容套结论。它会先判断这句话在当前对话中的功能，例如延迟承诺、软拒绝、选择权回抛、礼貌缓冲、追问反压、短回复等，再结合关系和前文压力输出概率性判断。PDF 和规则卡片用于校准、反例提醒和术语辅助；如果和当前上下文不匹配，应以聊天上下文为准。

## 启动

```powershell
py chat_intent_app.py
```

打开：

```text
http://127.0.0.1:7860
```

首次启动会读取下面两个 PDF 并生成本地知识库缓存：

- `D:\谷歌下载\魔鬼聊天术-电子版-下载.pdf`
- `D:\谷歌下载\2023-03《魔鬼沟通学》.pdf`

知识库缓存位于 `data/kb/chunks.json`，规则卡缓存位于 `data/rules/rule_cards.json`，反馈样本位于 `data/feedback/`，都不会提交到 git。

## OCR 说明

默认优先调用 Windows 内置 OCR，脚本在 `scripts/windows_ocr.ps1`。现在会优先做“聊天分段识别”：先按截图里的聊天气泡/内容块裁剪，再逐块 OCR，最后用空行合并，尽量保留原图的对话分段。识别不到足够内容块时，才退回长图切片识别。

分段识别会比整图 OCR 慢，但对长截图更完整，排版也更接近原对话。可以通过环境变量调整：

```powershell
$env:OCR_BLOCK_MODE="1"
$env:OCR_MAX_BLOCKS="120"
$env:OCR_SLICE_MAX_HEIGHT="1600"
$env:OCR_SLICE_OVERLAP="180"
py chat_intent_app.py
```

如果当前 Windows 没有安装中文 OCR 语言包，或者截图过糊、字体太小、背景复杂，仍可能识别不完整。失败时可以直接把聊天文本粘贴到输入框继续分析。

如要使用兼容 OpenAI Chat Completions 的视觉模型做 OCR，可以设置：

```powershell
$env:OCR_PROVIDER="openai_compatible"
$env:OPENAI_API_KEY="你的 key"
$env:OPENAI_BASE_URL="https://api.openai.com/v1"
$env:OPENAI_VISION_MODEL="你的视觉模型"
py chat_intent_app.py
```

## LLM 分析

没有配置模型时，系统会使用 `v2_local_reasoner`，能跑完整 V2 流程，但复杂暧昧关系、隐喻、长期前史仍会受限。要让输出更接近真实产品效果，建议设置兼容 Chat Completions 的文本模型。配置后会走 `v2_llm_reasoner`，并且会优先根据聊天上下文、关系、态度、压力点和情绪变化判断；PDF 只作为参考资料：

```powershell
$env:OPENAI_API_KEY="你的 key"
$env:OPENAI_BASE_URL="https://api.openai.com/v1"
$env:OPENAI_MODEL="你的文本模型"
py chat_intent_app.py
```

## 产品边界

这个工具只能给出概率性解读，不能证明对方真实想法。可靠性主要取决于四件事：截图 OCR 是否完整、上下文是否足够、双方关系/态度是否填写、规则卡片和实际关系场景是否匹配。
