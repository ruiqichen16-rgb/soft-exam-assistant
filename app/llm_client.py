# -*- coding: utf-8 -*-
"""内嵌大模型客户端：OpenAI 兼容接口（默认 OpenCode Go / deepseek-v4.1-flash / high 推理）。
不依赖 Hermes、不依赖第三方库，仅用标准库 urllib。
"""
import json, urllib.request, urllib.error, uuid, time, re, os
from pathlib import Path

DEFAULT_BASE = "https://opencode.ai/zen/go/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"


class LLMError(Exception):
    pass


def config_path(data_dir):
    return Path(data_dir) / "llm_config.json"


def load_config(data_dir):
    p = config_path(data_dir)
    cfg = {}
    if p.exists():
        try:
            cfg = json.load(open(p, encoding="utf-8"))
        except Exception:
            cfg = {}
    cfg.setdefault("base_url", DEFAULT_BASE)
    cfg.setdefault("model", DEFAULT_MODEL)
    cfg.setdefault("reasoning", "high")
    cfg.setdefault("api_key", "")
    cfg.setdefault("timeout", 180)
    cfg.setdefault("session_id", str(uuid.uuid4()))
    if os.environ.get("OPENCODE_GO_API_KEY") and not cfg.get("api_key"):
        cfg["api_key"] = os.environ["OPENCODE_GO_API_KEY"]
    return cfg


def save_config(data_dir, cfg):
    p = config_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = {"base_url": cfg.get("base_url", DEFAULT_BASE).rstrip("/"),
             "model": cfg.get("model", DEFAULT_MODEL),
             "reasoning": cfg.get("reasoning", "high"),
             "api_key": cfg.get("api_key", ""),
             "timeout": int(cfg.get("timeout", 180)),
             "session_id": cfg.get("session_id") or str(uuid.uuid4())}
    json.dump(clean, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass
    return clean


def mask_key(k):
    k = k or ""
    if len(k) <= 8:
        return "*" * len(k)
    return k[:4] + "…" + k[-4:]


def is_configured(cfg=None, data_dir=None):
    if cfg is None and data_dir is not None:
        cfg = load_config(data_dir)
    return bool(cfg and cfg.get("api_key"))


def chat(messages, cfg=None, data_dir=None, max_tokens=4096, temperature=0.3, timeout=None, reasoning=None):
    if cfg is None:
        cfg = load_config(data_dir)
    key = str(cfg.get("api_key") or "").strip()
    if not key:
        raise LLMError("尚未配置 API Key：请点右上角“API 设置”填入 OpenCode Go 密钥并保存。")
    url = cfg.get("base_url", DEFAULT_BASE).rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg.get("model", DEFAULT_MODEL),
        "messages": messages,
        "max_tokens": int(max_tokens),
        "temperature": float(temperature),
        "stream": False,
        "reasoning_effort": (reasoning or cfg.get("reasoning", "high") or "high"),
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "User-Agent": "Hermes-Embedded/1.0",
        "x-opencode-session": cfg.get("session_id") or str(uuid.uuid4()),
    })
    try:
        with urllib.request.urlopen(req, timeout=int(timeout or cfg.get("timeout", 180))) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        if e.code == 401:
            raise LLMError("API Key 无效或已过期（401）。请在“API 设置”更新密钥。")
        if e.code == 402:
            raise LLMError("账户额度不足（402）。")
        if e.code == 429:
            raise LLMError("请求过于频繁或额度受限（429），稍后再试。")
        raise LLMError(f"接口错误 HTTP {e.code}：{detail}")
    except Exception as e:
        raise LLMError(f"网络调用失败：{e}")
    try:
        j = json.loads(body)
        msg = j["choices"][0]["message"]
        content = (msg.get("content") or "").strip()
        if not content:
            fr = j["choices"][0].get("finish_reason")
            raise LLMError(f"模型未返回正文（finish_reason={fr}），可能输出被长度限制截断。")
        return content
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"响应解析失败：{e}; {body[:200]}")


def extract_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    m = re.search(r"\{.*\}", t, re.S)
    if m:
        return json.loads(m.group(0))
    raise ValueError("no json")


def chat_json(messages, cfg=None, data_dir=None, max_tokens=6000, temperature=0.2, retries=1, timeout=None, reasoning=None):
    msgs = list(messages)
    sys_hint = "只输出一个合法的 JSON 对象，不要 Markdown 代码块，不要额外解释。"
    if msgs and msgs[0].get("role") == "system":
        msgs[0] = {"role": "system", "content": msgs[0]["content"] + "\n" + sys_hint}
    else:
        msgs.insert(0, {"role": "system", "content": sys_hint})
    last = None
    for attempt in range(retries + 1):
        txt = chat(msgs, cfg=cfg, data_dir=data_dir, max_tokens=max_tokens, temperature=temperature, timeout=timeout, reasoning=reasoning)
        try:
            return extract_json(txt)
        except Exception as e:
            last = e
            msgs.append({"role": "assistant", "content": txt})
            msgs.append({"role": "user", "content": "上面的输出不是合法 JSON。请只输出合法 JSON 对象，不要解释。"})
    raise LLMError(f"模型 JSON 解析失败：{last}")


def test_connection(cfg=None, data_dir=None):
    cfg = cfg or load_config(data_dir)
    reply = chat([{"role": "user", "content": "只回复 CONNECT_OK"}], cfg=cfg, data_dir=data_dir,
                 max_tokens=300, temperature=0)
    return reply
