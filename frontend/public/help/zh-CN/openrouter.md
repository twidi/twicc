**OpenRouter**是一个在线服务。一个账户和一个 API 密钥可以访问许多AI 模型。 TwiCC 可以使用它作为少数地方的选用引擎。 TwiCC 从来没有需要它来完成其他功能。

## 在哪里TwiCC使用它

| 地点 | OpenRouter 做什么 |
|---|---|
| **Settings → Text to Speech** | 以 **OpenRouter 配置** 大声读取信息。它还会在阅读前对文本进行修改。 |
| **Settings → Summaries** | 撰写信件和选择的摘要。 |
| **Settings → Titles** | 推荐会话的标题。 重命名对话框也可以尝试一个标题。 |

关于适应、摘要和标题，TwiCC使用快速文本模式：今天，Cerebras为Quen3.8 27B服务。

对于演讲，你可选择演讲模式和**设置 → 文本转语音** 中的声音。 TwiCC 在你需要时，你可从 OpenRouter 上传模型和声音的清单。见[文字换语言](help/text-to-speech)。

## 打开它

1. 在 [开路器](https://openrouter.ai) 上创建账户并添加信用额。
2. 在 [键页](https://openrouter.ai/settings/keys) 中创建 API 密钥。
3. 添加行 `TWICC_OPENROUTER_API_KEY=your-key` 联合国 `.env` 你的文件 TwiCC 数据目录 (`~/.twicc/.env` 默认).

4. 重新开始 TwiCC。每次你更改密钥时都重新启动它。

钥匙留在服务器上。 TwiCC 从不发送到浏览器。

没有密钥，OpenRouter 选项将被禁用。 TwiCC 保留你的选择，当设定密钥时再次应用它。

## 隐私和费用

- TwiCC 将文字发送至OpenRouter：演讲和摘要电文，标题用户电文。
- 你支付你的 OpenRouter 账户。 在设置中显示的价格是 OpenRouter 列表价格，实际成本可能有所不同。
- OpenRouter 有它自己的条件和数据政策。在使用前先读读它们。

## 当OpenRouter失败时

关于适应、摘要和标题，一个启用的智能体接管：Claude 首先，然后Codex。如果没有智能体可以运行，该功能显示错误，或文字读作书面文本。
使用 OpenRouter 的语句配置没有后退。 请在 **设置 → 文本转语音** 中测试以查看错误。
