# H3 Prompt Studio

把**中文想法**变成 **MiniMax H3（海螺 H3）参考生视频的六段式英文提示词**的桌面小工具。

左边写中文，点一下，右边流式输出一段可以直接粘进 ComfyUI H3 节点的提示词——正文全英文、台词保留你写的原语言、段落时长按你指定的秒数排好。

![界面截图](docs/screenshot.png)

## 下载

| 方式 | 说明 |
| --- | --- |
| [**Releases 里下 exe**](https://github.com/prossonandvencento-art/h3-prompt-studio/releases/latest) | Windows 单文件，双击即用，不需要装 Python |
| 源码运行 | 需要 Python 3.9+，`python rh_app.pyw` |


## 为什么会有这个东西

ComfyUI 里那些带 `prompt_optimizer` 的 H3 节点，会在节点内部偷偷调一次大模型，把用户的描述改写成英文提示词。问题在于：**这次调用被写死了 60 秒超时**。

于是只要选一个带推理的模型（比如 grok-4.5），改写任务超过 60 秒，节点就报 `HTTP 504`——但上游其实跑完了、也计费了，结果却拿不回来。换成不带推理的模型又浪费能力。

这个工具把这次 LLM 调用**挪到节点外面**：自己控制超时（默认 900 秒）、流式输出、可换模型，写好提示词再粘回节点。60 秒的限制就绕过去了。

## 功能

- 🖼 参考图上传，最多 6 张，缩略图排一排，按上传顺序自动映射成 `<Picture 1..N>`（需读图模型，见下方）
- 🖱 图形界面，双击即用，不装 Python（用打包好的 exe 时）
- 🇨🇳 中文进 → H3 六段式英文出，流式逐字显示
- 🕒 顶部可选视频时长 5–15 秒，提示词里的镜头时间戳会自动按这个秒数排
- 🗣 台词保留原语言，只加 `<d>[Chinese] …</d>` / `<d>[English] …</d>` 标签，不翻译不音译
- 🔀 两种输出格式：`h3`（六段式）/ `plain`（通用英文提示词）
- 💾 结果自动复制到剪贴板，同时在 `输出/` 存一份带时间戳的 txt
- ⚙️ 设置面板可改接口地址、模型、max_tokens、超时；配置写在 `config.json`
- 🔌 接口是 OpenAI 兼容的，不只 RunningHub，任何兼容网关都能接

## 快速开始

### 方式一：直接用 exe（自己打包一次）

```bat
pip install -r requirements-dev.txt
build_exe.bat
```

产物在 `dist\` 下，双击运行。首次启动 Windows 安全中心会扫几秒，属正常。

### 方式二：源码运行

需要 Python 3.9+（tkinter 是标准库，不用额外装）。

```bat
python rh_app.pyw
```

也可以纯命令行：

```bat
python rh_prompt.py            :: 读 prompt_in.txt，写 prompt_out_*.txt
python rh_prompt.py --check    :: 只测连通性与耗时
run.bat --format plain         :: 换通用格式
```

## 配置

| 项 | 默认值 | 说明 |
| --- | --- | --- |
| `base` | `https://llm.runninghub.ai/v1` | OpenAI 兼容接口地址（换 `api.x.ai/v1`、`api.openai.com/v1` 也行） |
| `model` | `xai/grok-4.5` | 模型 slug，按你的网关命名 |
| `max_tokens` | 4000 | 输出上限 |
| `temperature` | 0.9 | — |
| `timeout` | 900 | 单次请求超时（秒） |
| `format` | `h3` | `h3` 六段式 / `plain` 通用 |
| `seconds` | 10 | 目标视频时长，5–15 |

**API key 不写进代码**：程序依次找环境变量 `RUNNINGHUB_KEY`、当前目录 `key.txt`、上一级 `rh_key.txt`。图形界面里也可以在「设置」中填，会写回 `key.txt`。

> `key.txt` 已在 `.gitignore` 里，不会被提交。

### 换成别的 API（不止 RunningHub）

接口只要是 OpenAI 兼容的 `/chat/completions` 就能用，在「设置」里改 `base`、`model`、key 三项即可：

| 服务 | base | 模型举例 |
| --- | --- | --- |
| RunningHub（默认） | `https://llm.runninghub.ai/v1` | `xai/grok-4.5` |
| OpenAI 官方 | `https://api.openai.com/v1` | `gpt-5.4`、`gpt-5.4-mini` |
| xAI 官方 | `https://api.x.ai/v1` | `grok-4.5` |
| DeepSeek 官方 | `https://api.deepseek.com/v1` | `deepseek-chat` |
| 本地 Ollama | `http://localhost:11434/v1` | `qwen3:8b`（key 随便填） |
| 本地 LM Studio | `http://localhost:1234/v1` | 当前加载的模型名 |

注意三点：

- `base` 末尾要带 `/v1`，程序会自己拼 `/chat/completions`
- 换服务商要同时换 `key.txt` 里的 key（目前只存一份；想做「多套配置一键切换」可以提 Issue）
- Anthropic Claude 官方接口不是 OpenAI 格式，需要走中转/兼容网关

## 输出的六段格式

| 段落 | 内容 |
| --- | --- |
| `subject_definitions` | 每个角色/场景/道具/音频一个标签：`<Subject N>`、`<Picture N>`、`<Video N>`、`<Audio N>` |
| `summary` | 方括号任务类型前缀（`[reference generation + audio reference]`）+ 总时长 + 每段素材的分工 |
| `retention_analysis` | 视觉保留强度 `fully_preserved` / `partially_preserved` / `attribute_transfer` / `weak_reference`；音频另一套 `fully_copy` / `partially_copy` / `reference` / `weak_reference` |
| `detailed_description` | 首行整体风格与光线色板，之后 `[Shot1] …`、`[Shot2] At 00:04.000, cut to …`；台词写成 `<Subject 1> (S1) says in …, <d>[English] line</d>` |
| `overall_soundscape` | 场景内真实声音：环境声、脚步、道具、布料 |
| `non_diegetic_music` | 只有观众能听到的配乐；不需要就写 `N/A` |

完整示例见 [examples/example_h3_output.txt](examples/example_h3_output.txt)，对应的中文输入见 [examples/prompt_in_teahouse.txt](examples/prompt_in_teahouse.txt)。

## 参考图与「读图模型」

点「＋ 添加参考图」可以一次选最多 6 张图（png/jpg/webp/bmp）。图片会在本地压到长边 1568px 再发出去，省 token；界面里排成一排显示缩略图，点一下缩略图就删掉。顺序就是 `<Picture 1>`、`<Picture 2>`……提示词里会据此写 `subject_definitions` 和 `retention_analysis`。

**注意：不是所有模型都能读图。** 我用一张写着 `SECRET CODE 7391` 的红图实测过 RunningHub 这条线路（2026-12-06）：

| 模型 | 读图 | 备注 |
| --- | --- | --- |
| `xai/grok-4.7` | ✅ | 读得准、推理强，改写一段 15 秒提示词约 35 秒 |
| `xai/grok-4.6` | ✅ | 同上，稍快 |
| `xai/grok-4.3` | ✅ | 最快（约 17 秒），性价比最好 |
| `openai/gpt-5.4` / `gpt-5.4-mini` | ✅ | |
| `bytedance/doubao-seed-2.1-turbo` | ✅ | 慢一些 |
| `glm/glm-5.3-flash` | ✅ | |
| `xai/grok-4.5` | ❌ | 图其实传进去了（prompt_tokens +311），但它这条路由外面套了约 3000 token 的验证码/审核式系统提示，会把图当成点选验证码乱答，或判为有害内容直接拒答 |
| `google/gemini-3.7-flash` / `gemini-3.5-flash` | ❌ | 返回瞎编 |
| `qwen/qwen3.8-flash-next` | ❌ | 返回瞎编 |

判断方法很简单：同一句话发两次（纯文字 / 文字+图），看 `usage.prompt_tokens` 是否明显变大。图真送进去的话大概会多 300 token 左右；没变化就是被中间层丢了。

所以加了参考图时，程序会**自动把模型切到 `xai/grok-4.7`**；想要快就手动切 `xai/grok-4.3`。纯文字任务继续用 grok-4.5 没问题（但注意它每次光外层就吃 3000 输入 token，纯写字用 4.3 其实更划算）。

## 常见问题

**Q：还是报 504？**
说明请求链路还在某处被 60 秒截断。先跑 `python rh_prompt.py --check` 看耗时；如果 check 很快但长任务 504，把 `timeout` 调大、确认中间没有别的反代。

**Q：能换成本地模型吗？**
接口是 OpenAI 兼容的，任何提供 `/chat/completions` 的服务都行（vLLM、LM Studio、Ollama 的兼容层）。

**Q：为什么不干脆把超时改到节点里？**
节点是别人写死并跑在云端的，用户改不了它的代码。把调用挪出来是唯一不依赖平台改动的方法。

**Q：这个项目不是做什么的？**
它只做「中文描述 → H3 提示词格式」的转换，不提供任何绕过内容审核或写违规内容的能力。

## 目录结构

```
h3-prompt-studio/
├─ rh_app.pyw            图形界面（tkinter）
├─ rh_prompt.py          核心：系统提示词、请求、流式解析、命令行入口
├─ run.bat               命令行模式入口
├─ build_exe.bat         一键打包 exe
├─ icon.ico              应用图标
├─ docs/screenshot.png   截图
└─ examples/             输入与输出示例
```

## 开发

- 无第三方运行时依赖（标准库 tkinter + urllib）
- 打 exe 才需要 `pyinstaller`
- 自检：`pyinstaller` 产物支持 `--selftest`，会输出一份 JSON 校验核心模块、key、格式与时长约束

## Roadmap

- [ ] 历史记录列表（回看/复用旧结果）
- [x] 参考图上传（最多 6 张，自动映射 `<Picture N>`）
- [ ] 参考图拖拽进来、音频参考
- [ ] 场景模板（雪山、茶馆、市井…）
- [ ] 批量生成

## License

MIT，见 [LICENSE](LICENSE)。

---

### English TL;DR

A desktop tool that turns a Chinese idea into a **MiniMax H3 six-section English video prompt** (subject definitions / summary / retention analysis / detailed description / soundscape / music), streamed from any OpenAI-compatible endpoint, with configurable video duration (5–15 s) and original-language dialogue preserved. It exists because H3 nodes in ComfyUI hard-code a 60 s timeout for their built-in prompt optimizer, which breaks with reasoning models; moving that call outside the node removes the limit. Stdlib only, MIT licensed.
