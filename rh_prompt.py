"""RunningHub LLM 提示词工具（OpenAI 兼容 / 直连，无 60 秒限制）

用法：
  1. 把要改写的中文描述贴进同目录的 prompt_in.txt（可多行）
  2. 双击 run.bat（或命令行 python rh_prompt.py）
  3. 结果写进 prompt_out_*.txt，并自动复制到剪贴板，直接粘进 ComfyUI 节点

可选参数：
  --check              只做连通性自检（发一条 1 token 的请求，看耗时）
  --model 模型名       默认读 CONFIG 里的 MODEL
  --max-tokens N       默认 4000
  --stream / --no-stream  默认流式（长回答更稳）
  --out-dir 目录       结果输出目录
  --in 文件            改用别的输入文件
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

# ============================ CONFIG ============================
BASE = "https://llm.runninghub.ai/v1"
MODEL = "xai/grok-4.5"
MAX_TOKENS = 4000
TEMPERATURE = 0.9
TIMEOUT = 900          # 秒；这个脚本没有 60 秒限制
STREAM = True
COPY_CLIPBOARD = True
SYSTEM_FILE = os.path.join(HERE, "system.txt")   # 可选：系统提示词，空/不存在就不发
RETRIES = 2            # 502/503/504/429 时自动重试次数
# H3 专属格式（MiniMax H3 / Hailuo 3 参考生视频 Ref2VA 六段式）——默认输出格式
H3_SYSTEM = (
    "You are a prompt engineer for MiniMax H3 (Hailuo 3) reference-to-video generation "
    "(Ref2VA: reference images / videos / audio plus one text prompt; the model produces ONE clip).\n"
    "Rewrite the user's text into ONE H3 prompt in the official six-part structure.\n"
    "Output ONLY the prompt: no greetings, no explanations, no markdown code fences. "
    "LANGUAGE: the description is English only (translate names and onomatopoeia), "
    "BUT spoken dialogue keeps the language the user wrote it in - Chinese lines stay Chinese, "
    "English lines stay English, never translate a line of dialogue (see the dialogue rule below).\n\n"
    "Required six sections, this exact order, lowercase header each on its own line:\n"
    "subject_definitions:\nsummary:\nretention_analysis:\ndetailed_description:\n"
    "overall_soundscape:\nnon_diegetic_music:\n\n"
    "1) subject_definitions: define each reusable element with a label, one per line:\n"
    "<Subject N> is <person/animal/object/scene/action>, whose <identity / appearance / motion> "
    "comes from <Picture N> or <Video N>. <Picture N> is the <composition / appearance> reference "
    "for [ShotN]. <Video N> supplies <whole-clip camera movement / editing rhythm / continuation>. "
    "<Audio N> supplies <voice timbre / delivery / rhythm / acoustic style>.\n"
    "Label numbering: <Subject N> tracks reusable content; <Picture N>, <Video N>, <Audio N> are "
    "numbered independently in upload order. Map the user's 图像1/音频1/视频1 to <Picture 1>/"
    "<Audio 1>/<Video 1>. Delete labels the user has no asset for - never invent empty ones.\n"
    "ATTACHED REFERENCE IMAGES: the user may attach images with the request. Treat them as "
    "<Picture 1>..<Picture N> in attachment order, numbered independently of any 图像N mentioned in "
    "the text (the text wins for intent, the order of labels follows the attachments). For each "
    "attached image, name what it actually shows - subject identity, face, hair, outfit, prop, set, "
    "composition - in subject_definitions, and give it a retention marker in retention_analysis. "
    "Describe only what is visible in the image; never invent details the image does not show.\n\n"
    "2) summary: open with a bracketed task-type prefix using ONLY these types joined by +: "
    "reference generation, keyframe completion, video editing, video continuation, audio reuse, "
    "audio reference. For reference-to-video start with [reference generation]; add [audio reference] "
    "or [audio reuse] only when audio assets are involved. Then: [reference generation] Create a "
    "<N>-second video showing <subject, setting, core event>. <Picture 1> supplies <one explicit "
    "job>. Every uploaded asset gets exactly one job.\n\n"
    "3) retention_analysis: one line per tracked subject, naming the concrete features to keep or "
    "change. Visual markers (pick one per subject): fully_preserved, partially_preserved, "
    "attribute_transfer, weak_reference. Audio markers are a DIFFERENT set: fully_copy, "
    "partially_copy, reference, weak_reference. Example: <Subject 1> (appears in [Shot 1], "
    "[Shot 2]): fully_preserved - retain <face, hair, clothing, proportions>. <Audio 1>: reference "
    "- follow <timbre and pace>; do not copy its words.\n\n"
    "4) detailed_description: first line states one overall visual style with lighting, palette and "
    "texture. Then shots, one per line:\n"
    "[Shot1] A <shot size> shows <composition>. <Subject 1> is at <position>. <One main action>. "
    "<Visible state change: expression, posture, light or object>. The camera <movement, or 'is "
    "completely static'>. <Diegetic sound or dialogue in this shot>.\n"
    "Give every later shot an absolute start time: [Shot2] At 00:04.000, cut to ... The timestamp "
    "marks the cut, not the action duration. One main action per shot; keep each action physically "
    "possible inside its interval. End the last shot on a specific final-frame state.\n"
    "Dialogue keeps its speaker ID AND its original language: <Subject 1> (S1) says in a low, "
    "tired voice, <d>[Chinese] 你要去哪儿？</d> for a Chinese line, "
    "<d>[English] Where are you going?</d> for an English line. The tag inside <d> must match the "
    "language of that line: Chinese stays Chinese, English stays English, Japanese stays Japanese, "
    "Tibetan stays Tibetan. Use the exact words the user wrote - never translate, romanise or "
    "paraphrase a dialogue line. Never summarise dialogue.\n\n"
    "5) overall_soundscape: diegetic sound only - room tone, weather, footsteps, cloth, props, "
    "impacts. Name specific sounds; keep dialogue out of this section.\n\n"
    "6) non_diegetic_music: audience-only score - instrument, tempo, mood, mix level, where it "
    "changes; write N/A if the user wants no music.\n\n"
    "Other rules: respect the user's stated clip length exactly (one clip). If the user gives timed "
    "segments, convert them into [ShotN] entries whose start times match. Keep every explicitly "
    "requested beat, action, line and reference asset; fill only production-level gaps (camera, "
    "lighting, sound) with sensible cinematic choices instead of asking back."
)

# 通用英文输出（--format plain 时使用）
PLAIN_SYSTEM = (
    "You are a top-tier AI video prompt engineer. Rewrite the user's text into a production-ready "
    "video generation prompt.\n"
    "Rules:\n"
    "1. OUTPUT LANGUAGE: English for all description. Spoken dialogue is the exception: keep every "
    "dialogue line in the language the user wrote it (Chinese line stays Chinese, English stays "
    "English) and tag it, e.g. <d>[Chinese] 你要去哪儿？</d>. Never translate dialogue.\n"
    "2. Output ONLY the prompt itself: no greetings, no explanations, no markdown code fences.\n"
    "3. Preserve the user's intent, shots, durations, and reference indices "
    "(图像1/音频1 → image 1 / audio 1).\n"
    "4. Keep the user's segment structure, e.g. 'Segment 1 (6-8s): ...' with camera, framing, action, "
    "lighting, wardrobe, material, atmosphere, audio cues.\n"
    "5. If details are missing, fill them in with a reasonable cinematic choice instead of asking back."
)

FORMATS = {"h3": H3_SYSTEM, "plain": PLAIN_SYSTEM}
DEFAULT_FORMAT = "h3"
# ================================================================


def find_key() -> str:
    """依次找：环境变量 -> 本目录 key.txt -> 上一级 rh_key.txt"""
    k = os.environ.get("RUNNINGHUB_KEY", "").strip()
    if k:
        return k
    for p in (os.path.join(HERE, "key.txt"),
              os.path.join(os.path.dirname(HERE), "rh_key.txt")):
        if os.path.isfile(p):
            t = open(p, encoding="utf-8-sig").read().strip()
            if t:
                return t
    return ""


def read_optional(path: str) -> str:
    if os.path.isfile(path):
        return open(path, encoding="utf-8-sig").read().strip()
    return ""


def build_body(prompt: str, model: str, max_tokens: int, stream: bool,
               sys_txt: str) -> bytes:
    msgs = []
    if not sys_txt:
        sys_txt = read_optional(SYSTEM_FILE) or FORMATS[DEFAULT_FORMAT]
    if sys_txt:
        msgs.append({"role": "system", "content": sys_txt})
    msgs.append({"role": "user", "content": prompt})
    body = {"model": model, "messages": msgs, "max_tokens": max_tokens,
            "temperature": TEMPERATURE, "stream": stream}
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def post(payload: bytes, key: str):
    req = urllib.request.Request(
        BASE.rstrip("/") + "/chat/completions",
        data=payload,
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def read_stream(resp) -> str:
    parts = []
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if not line or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            obj = json.loads(data)
            ch = obj.get("choices") or []
            if not ch:
                continue
            delta = ch[0].get("delta") or {}
            piece = delta.get("content")
            if piece is None:
                piece = (ch[0].get("message") or {}).get("content")
            if piece:
                parts.append(piece)
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def ask(prompt: str, model: str, max_tokens: int, stream: bool,
        fmt: str = DEFAULT_FORMAT) -> tuple[str, float]:
    key = find_key()
    if not key:
        raise SystemExit("找不到 API key：请把 key 存到本目录 key.txt（或上一级 rh_key.txt），"
                         "或设置环境变量 RUNNINGHUB_KEY。")
    sys_txt = read_optional(SYSTEM_FILE) or FORMATS.get(fmt) or FORMATS[DEFAULT_FORMAT]
    payload = build_body(prompt, model, max_tokens, stream, sys_txt)
    last_err = None
    for attempt in range(RETRIES + 1):
        t0 = time.time()
        try:
            resp = post(payload, key)
            if stream:
                txt = read_stream(resp)
            else:
                txt = json.loads(resp.read())["choices"][0]["message"]["content"]
            resp.close()
            if not txt:
                raise RuntimeError("返回为空（模型没吐内容）")
            return txt, time.time() - t0
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            last_err = "HTTP %s：%s" % (e.code, body)
            if e.code in (429, 500, 502, 503, 504) and attempt < RETRIES:
                wait = 2 * (attempt + 1)
                print("  [重试 %d/%d] %s，%ds 后再来" % (attempt + 1, RETRIES, last_err, wait))
                time.sleep(wait)
                continue
            raise RuntimeError(last_err)
        except Exception as e:  # 网络层/超时
            last_err = "%s: %s" % (type(e).__name__, e)
            if attempt < RETRIES:
                print("  [重试 %d/%d] %s" % (attempt + 1, RETRIES, last_err))
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(last_err)
    raise RuntimeError(last_err or "未知错误")


def copy_clip(text: str) -> bool:
    if not COPY_CLIPBOARD:
        return False
    try:
        subprocess.run(["clip"], input=text.encode("utf-16-le"),
                       check=True, shell=False)
        return True
    except Exception:
        return False


def do_check(model: str, fmt: str = DEFAULT_FORMAT) -> int:
    print("自检中：%s  模型=%s  格式=%s" % (BASE, model, fmt))
    try:
        txt, cost = ask("回复一个字：好", model, 128, False, fmt)
        print("  连通 OK，耗时 %.1fs，返回：%r" % (cost, txt[:20]))
        return 0
    except Exception as e:
        print("  失败：%s" % e)
        return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    ap.add_argument("--in", dest="infile", default=os.path.join(HERE, "prompt_in.txt"))
    ap.add_argument("--out-dir", default=HERE)
    ap.add_argument("--format", choices=sorted(FORMATS), default=DEFAULT_FORMAT,
                    help="h3 = MiniMax H3 六段式（默认）；plain = 通用英文提示词")
    ap.add_argument("--stream", dest="stream", action="store_true", default=STREAM)
    ap.add_argument("--no-stream", dest="stream", action="store_false")
    args = ap.parse_args()

    if args.check:
        return do_check(args.model, args.format)

    if not os.path.isfile(args.infile):
        with open(args.infile, "w", encoding="utf-8") as f:
            f.write("把你想要的中文描述贴在这里（可多行），保存后运行 run.bat。\n")
        print("已生成输入模板：%s\n填好内容后再运行一次。" % args.infile)
        return 0

    prompt = open(args.infile, encoding="utf-8-sig").read().strip()
    if not prompt or prompt.startswith("把你想要的"):
        print("输入文件还是空的：%s\n请先填入内容。" % args.infile)
        return 0

    print("请求中… 模型=%s  格式=%s  输入 %d 字  最长等 %ds"
          % (args.model, args.format, len(prompt), TIMEOUT))
    try:
        txt, cost = ask(prompt, args.model, args.max_tokens, args.stream, args.format)
    except Exception as e:
        print("失败：%s" % e)
        return 1

    os.makedirs(args.out_dir, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.join(args.out_dir, "prompt_out_%s.txt" % stamp)
    with open(out, "w", encoding="utf-8") as f:
        f.write(txt)

    copied = copy_clip(txt)
    print("\n完成：%.1fs，输出 %d 字" % (cost, len(txt)))
    print("已保存：%s" % out)
    print("已复制到剪贴板：%s" % ("是，直接 Ctrl+V 粘进节点" if copied else "否，请手动打开上面的文件复制"))
    print("\n----- 输出预览（前 300 字）-----")
    print(txt[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
