"""Talks to the free AI model that runs on this computer (Ollama).

ask(instructions, question, answer_format)   returns the AI's answer as data

One-time setup:
1. Install Ollama from https://ollama.com/download
2. Open a Command Prompt and run:  ollama pull qwen3:8b
"""
import json
import socket
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

MODEL = "qwen3:8b"  # with 8 GB of memory or less, use "qwen3:4b"
OLLAMA_URL = "http://127.0.0.1:11434"
CONTEXT_SIZE = 8192  # how much text the AI can take in at once; more needs more memory
TIMEOUT_SECONDS = 600  # a slow computer can need minutes for the first answer

# Talk to Ollama directly, also when the network uses a proxy
_open = build_opener(ProxyHandler({})).open


class AIError(Exception):
    """A problem with the AI, in words that can be shown to the user."""


def ask(instructions, question, answer_format, max_words=600):
    """Ask the AI and return its answer in the form given by answer_format."""
    answer = _call("/api/chat", {
        "model": _choose_model(),
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": question},
        ],
        "format": answer_format,
        "think": False,
        "stream": False,
        "keep_alive": "30m",  # makes the next answers faster
        "options": {"temperature": 0, "num_predict": int(max_words * 1.5), "num_ctx": CONTEXT_SIZE},
    })
    try:
        return json.loads(answer["message"]["content"])
    except (KeyError, TypeError, ValueError):
        raise AIError("The AI gave an unusable answer. Try again or word it differently.")


def _choose_model():
    """Use MODEL if it is installed, otherwise the first other local model."""
    installed = [m["name"] for m in _call("/api/tags").get("models") or []]
    if MODEL in installed:
        return MODEL
    local = [name for name in installed if not name.endswith("cloud") and "embed" not in name]
    if not local:
        raise AIError("No AI model is installed yet. Open a Command Prompt and run: ollama pull " + MODEL)
    return local[0]


def _call(path, content=None):
    body = json.dumps(content).encode("utf-8") if content else None
    request = Request(OLLAMA_URL + path, data=body, headers={"Content-Type": "application/json"})
    try:
        with _open(request, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response)
    except HTTPError as error:
        try:
            reason = json.load(error)["error"]
        except (KeyError, TypeError, ValueError):
            reason = "error %d" % error.code
        raise AIError("Ollama reported: %s" % reason)
    except (TimeoutError, socket.timeout):
        raise AIError("The AI took too long. Try a smaller model, such as qwen3:4b.")
    except (OSError, ValueError):
        raise AIError("Ollama isn't running. Start it from the Start menu, or install it from ollama.com/download")
